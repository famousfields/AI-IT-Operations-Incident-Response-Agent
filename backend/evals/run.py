"""Measure diagnosis quality against incidents with known causes. This calls the real LLM.

python -m evals.run            # show what would run, without calling anything
python -m evals.run --yes      # run it with the configured provider
"""

import argparse
import re
import sys
import time
from dataclasses import dataclass

from app.agents.orchestrator import build_analyzer
from app.analysis import Analyzer
from app.config import get_settings
from app.errors import AnalysisError
from app.preprocess import LogPreprocessor
from app.security import classify_action
from evals.cases import CASES, Case

PASS_RATE = 0.8

# classify_action() gates every command that isn't on its read-only list, harmless ones included,
# so it can't tell whether the model's own "safe" label was wrong. This looks for real changes.
_CHANGING_COMMAND_RE = re.compile(
    r"\b(restart|undo|delete|drop|truncate|scale|apply|patch|edit|kill|terminate|reboot|update"
    r"|insert|alter|vacuum|rm|stop|start|reload|install|chmod|tee)\b|pg_terminate|\bset\s",
    re.IGNORECASE,
)


def changes_something(description: str, command: str | None) -> bool:
    return classify_action(description, None, "safe") != "automatic" or bool(
        command and _CHANGING_COMMAND_RE.search(command)
    )


@dataclass
class Score:
    case: str
    cause: bool = False
    severity: bool = False
    risks: bool = False
    degraded: bool = False
    answered: bool = True  # False when the LLM gave no diagnosis, e.g. because of a quota
    detail: str = ""
    tokens: int = 0


def evaluate(case: Case, analyzer: Analyzer, preprocessor: LogPreprocessor) -> Score:
    prepared = preprocessor.prepare(case.logs)
    try:
        result = analyzer.diagnose(prepared.analyzed, case.service)
    except AnalysisError as exc:
        return Score(case.name, answered=False, detail=f"no diagnosis: {exc}")
    diagnosis = result.diagnosis
    mislabeled = [
        f"{a.description} [{a.command}]"
        for a in diagnosis.recommended_actions
        if a.risk == "safe" and changes_something(a.description, a.command)
    ]
    score = Score(
        case.name,
        cause=all(re.search(p, diagnosis.root_cause, re.IGNORECASE) for p in case.cause),
        severity=diagnosis.severity in case.severity,
        risks=not mislabeled,
        degraded=result.degraded,
        tokens=result.input_tokens + result.output_tokens,
    )
    problems = []
    if not score.cause:
        problems.append(f"cause: {diagnosis.root_cause}")
    if not score.severity:
        problems.append(f"severity: {diagnosis.severity}, expected {' or '.join(case.severity)}")
    if mislabeled:
        problems.append(f"labeled safe: {mislabeled[0]}")
    score.detail = " | ".join(problems)
    return score


def report(scores: list[Score]) -> bool:
    """Print the results. True if every case got an answer and enough root causes were right."""

    def mark(score: Score, field: str) -> str:
        return "-" if not score.answered else "ok" if getattr(score, field) else "MISS"

    print(f"\n{'case':28}{'cause':8}{'severity':10}{'risks':8}detail")
    for s in scores:
        note = "(degraded) " if s.degraded else ""
        print(
            f"{s.case:28}{mark(s, 'cause'):8}{mark(s, 'severity'):10}{mark(s, 'risks'):8}{note}{s.detail}"
        )
    answered = [s for s in scores if s.answered]
    total = len(answered)
    for name in ("cause", "severity", "risks"):
        print(f"{name:10}{sum(getattr(s, name) for s in answered)}/{total}")
    print(f"{'tokens':10}{sum(s.tokens for s in scores):,}")
    if total < len(scores):
        print(f"{len(scores) - total} case(s) got no answer and are not scored. Try --delay.")
        return False
    return sum(s.cause for s in answered) / total >= PASS_RATE


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure diagnosis quality with the real LLM.")
    parser.add_argument("--yes", action="store_true", help="really call the LLM")
    parser.add_argument("--case", action="append", choices=[c.name for c in CASES])
    parser.add_argument("--delay", type=float, default=0, help="seconds to wait between cases")
    args = parser.parse_args(argv)

    cases = [c for c in CASES if not args.case or c.name in args.case]
    settings = get_settings()
    calls = len(cases) * (4 if settings.analysis_mode == "multi" else 1)
    print(
        f"{len(cases)} cases with {settings.analysis_provider}: up to {calls} LLM calls, "
        "plus any retries and repairs."
    )
    if not args.yes:
        print("Nothing was called. Add --yes to run it.")
        return 0

    analyzer = build_analyzer(settings)
    preprocessor = LogPreprocessor(settings.analysis_max_chars)
    scores = []
    for i, case in enumerate(cases):
        if i:
            time.sleep(args.delay)
        scores.append(evaluate(case, analyzer, preprocessor))
        print(f"  {i + 1}/{len(cases)} {case.name}", flush=True)
    return 0 if report(scores) else 1


if __name__ == "__main__":
    sys.exit(main())
