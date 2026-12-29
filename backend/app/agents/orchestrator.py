"""Lead agent: triage -> domain specialists (concurrent) -> root-cause synthesis."""

import re
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor, wait
from functools import partial

from app.agents.prompts import (
    ROOT_CAUSE_PROMPT,
    SYSTEM_PROMPT,
    build_user_content,
    with_findings,
    with_past_incidents,
)
from app.agents.specialists import DOMAIN_SPECIALISTS, ROOT_CAUSE, Specialist
from app.analysis import AgentRunResult, AnalysisResult
from app.config import Settings
from app.errors import AnalysisError
from app.llm import LLMClient, build_llm_client
from app.schemas import Diagnosis, LogGroup, RecommendedStep, Severity, SpecialistFinding
from app.security import screen_output
from app.validation import validate_output

_CONFIDENCE_RANK = {"low": 0, "medium": 1, "high": 2}

# Only used when no model could write the report; checked from most to least severe.
_SEVERITY_SIGNALS: tuple[tuple[Severity, re.Pattern[str]], ...] = (
    ("critical", re.compile(r"\b(FATAL|CRITICAL|PANIC)\b|panic:|OOMKilled|OutOfMemory")),
    ("high", re.compile(r"\b(ERROR|SEVERE)\b|Exception|Traceback")),
    ("medium", re.compile(r"\bWARN(ING)?\b")),
)


class Orchestrator:
    def __init__(
        self,
        llm: LLMClient,
        specialists: Sequence[Specialist] = DOMAIN_SPECIALISTS,
        *,
        run_all: bool = False,
        max_workers: int = 3,
        specialist_timeout_s: float = 90.0,
        clock: Callable[[], float] = time.perf_counter,
    ):
        self._llm = llm
        self._specialists = tuple(specialists)
        self._run_all = run_all
        self._max_workers = max(1, max_workers)
        self._timeout = specialist_timeout_s
        self._clock = clock

    def diagnose(
        self, logs: str, service: str | None, past: Sequence[dict[str, str]] = ()
    ) -> AnalysisResult:
        user = build_user_content(logs, service)
        validate = partial(validate_output, logs=logs, service=service)
        selected, runs = self._triage(logs)
        runs += self._run_specialists(selected, user, validate)
        degraded = any(r.status in ("failed", "timeout") for r in runs)
        findings = self._relevant_findings(runs)
        # Only the lead sees past incidents, so specialists judge the logs independently.
        user = with_past_incidents(user, past)

        start = self._clock()
        try:
            if findings:
                payload = [{"specialist": s.title, **f.model_dump()} for s, f in findings]
                response = self._llm.generate(
                    ROOT_CAUSE_PROMPT, with_findings(user, payload), Diagnosis, validate
                )
            else:
                response = self._llm.generate(SYSTEM_PROMPT, user, Diagnosis, validate)
        except AnalysisError as exc:
            runs.append(
                AgentRunResult(ROOT_CAUSE, "failed", latency_ms=self._ms(start), error=str(exc))
            )
            diagnosis = _fallback_diagnosis(findings, logs, service)
            if diagnosis is None:
                raise AnalysisError(_failure_summary(runs), runs=runs) from exc
            model = next((r.model for r in runs if r.status == "ok"), None) or "fallback"
            degraded = True
        else:
            runs.append(
                AgentRunResult(
                    ROOT_CAUSE,
                    "ok",
                    provider=response.provider,
                    model=response.model,
                    latency_ms=self._ms(start),
                    input_tokens=response.input_tokens,
                    output_tokens=response.output_tokens,
                )
            )
            diagnosis, model = response.parsed, response.model

        return AnalysisResult(
            diagnosis=diagnosis,
            model=model,
            input_tokens=sum(r.input_tokens for r in runs),
            output_tokens=sum(r.output_tokens for r in runs),
            agent_runs=runs,
            degraded=degraded,
        )

    def _triage(self, logs: str) -> tuple[list[Specialist], list[AgentRunResult]]:
        selected, skipped = [], []
        for spec in self._specialists:
            if self._run_all or spec.is_relevant(logs):
                selected.append(spec)
            else:
                skipped.append(
                    AgentRunResult(spec.name, "skipped", error="No matching signals in the logs.")
                )
        return selected, skipped

    def _run_specialists(
        self, selected: list[Specialist], user: str, validate: Callable
    ) -> list[AgentRunResult]:
        if not selected:
            return []
        start = self._clock()
        executor = ThreadPoolExecutor(
            max_workers=min(self._max_workers, len(selected)), thread_name_prefix="specialist"
        )
        futures = {
            spec.name: executor.submit(self._run_one, spec, user, validate) for spec in selected
        }
        done, _ = wait(futures.values(), timeout=self._timeout)
        # Threads can't be killed; a straggler ends when its SDK call times out.
        executor.shutdown(wait=False, cancel_futures=True)

        runs = []
        for spec in selected:
            future = futures[spec.name]
            if future in done:
                runs.append(future.result())
            else:
                runs.append(
                    AgentRunResult(
                        spec.name,
                        "timeout",
                        latency_ms=self._ms(start),
                        error=f"No response within {self._timeout:g}s.",
                    )
                )
        return runs

    def _run_one(self, spec: Specialist, user: str, validate: Callable) -> AgentRunResult:
        start = self._clock()
        try:
            response = self._llm.generate(spec.system_prompt, user, SpecialistFinding, validate)
        except Exception as exc:  # noqa: BLE001 - one specialist must never sink the analysis
            return AgentRunResult(spec.name, "failed", latency_ms=self._ms(start), error=str(exc))
        return AgentRunResult(
            spec.name,
            "ok",
            provider=response.provider,
            model=response.model,
            latency_ms=self._ms(start),
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
            # A specialist's output is derived from untrusted logs, so screen it too.
            finding=screen_output(response.parsed.model_dump())[0],
        )

    def _relevant_findings(
        self, runs: list[AgentRunResult]
    ) -> list[tuple[Specialist, SpecialistFinding]]:
        by_name = {s.name: s for s in self._specialists}
        findings = []
        for run in runs:
            if run.status == "ok" and run.finding:
                finding = SpecialistFinding.model_validate(run.finding)
                if finding.relevant:
                    findings.append((by_name[run.agent], finding))
        return findings

    def _ms(self, start: float) -> int:
        return int((self._clock() - start) * 1000)


def _fallback_diagnosis(
    findings: list[tuple[Specialist, SpecialistFinding]], logs: str, service: str | None
) -> Diagnosis | None:
    """Deterministic, no-LLM diagnosis from specialist findings when synthesis fails."""
    if not findings:
        return None
    spec, best = max(findings, key=lambda sf: _CONFIDENCE_RANK[sf[1].confidence])
    evidence = list(dict.fromkeys(line for _, f in findings for line in f.evidence))
    steps: dict[str, RecommendedStep] = {}
    for _, f in findings:
        for step in f.recommended_steps:
            steps.setdefault(step.description, step)
    return Diagnosis(
        severity=next((level for level, rx in _SEVERITY_SIGNALS if rx.search(logs)), "low"),
        affected_service=service or "unknown",
        root_cause=best.suspected_cause or best.summary,
        log_description="Root-cause synthesis unavailable; based on the "
        f"{spec.title} specialist, with severity estimated from log levels. {best.summary}",
        log_groups=[
            LogGroup(title=f"{s.title} findings", description=f.summary, lines=f.evidence[:5])
            for s, f in findings
            if f.evidence
        ],
        confidence="low",
        evidence=evidence,
        recommended_actions=list(steps.values())
        or [RecommendedStep(description="Review the quoted log lines", risk="safe")],
    )


def _failure_summary(runs: list[AgentRunResult]) -> str:
    failed = [r for r in runs if r.status in ("failed", "timeout")]
    return "; ".join(f"{r.agent}: {r.error}" for r in failed) or "Analysis failed."


def build_analyzer(settings: Settings) -> Orchestrator:
    return Orchestrator(
        build_llm_client(settings),
        specialists=() if settings.analysis_mode == "single" else DOMAIN_SPECIALISTS,
        run_all=settings.agents_run_all,
        max_workers=settings.agent_max_concurrency,
        specialist_timeout_s=settings.specialist_timeout_s,
    )
