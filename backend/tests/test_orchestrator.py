import threading

import pytest

from app.agents.orchestrator import Orchestrator, build_analyzer
from app.agents.prompts import ROOT_CAUSE_PROMPT, SYSTEM_PROMPT
from app.agents.specialists import DATABASE, DOMAIN_SPECIALISTS, PERFORMANCE, SECURITY
from app.config import Settings
from app.errors import AnalysisError, LLMError
from app.schemas import Diagnosis, SpecialistFinding
from tests.fakes import DIAGNOSIS, FakeLLM, finding

DB_LOGS = "ERROR psycopg.OperationalError: connection pool exhausted"
ALL_LOGS = DB_LOGS + "\nWARN request timed out after 5000ms\nERROR 401 Unauthorized: invalid token"


def boom(provider="fake"):
    return LLMError("overloaded", provider=provider, retryable=False)


def handler(specialist=None, synth=None):
    """Default: every specialist returns a relevant finding, synthesis returns DIAGNOSIS."""

    def handle(system, user, schema):
        if schema is SpecialistFinding:
            return specialist(system) if specialist else finding(system[:20])
        return synth(system, user) if synth else DIAGNOSIS

    return handle


def by_agent(result):
    return {r.agent: r for r in result.agent_runs}


def test_triage_selects_only_matching_specialists():
    llm = FakeLLM(handler())
    runs = by_agent(Orchestrator(llm).diagnose(DB_LOGS, "svc"))
    assert runs["database"].status == "ok"
    assert runs["performance"].status == "ok"  # "exhausted" is a saturation signal
    assert runs["security"].status == "skipped"
    assert runs["root_cause"].status == "ok"


def test_triggers():
    assert SECURITY.is_relevant("javax.net.ssl.SSLHandshakeException")
    assert PERFORMANCE.is_relevant("container killed: OOMKilled")
    assert DATABASE.is_relevant("deadlock detected")
    assert not SECURITY.is_relevant(DB_LOGS)


def test_run_all_runs_every_specialist():
    llm = FakeLLM(handler())
    runs = by_agent(
        Orchestrator(llm, run_all=True).diagnose(DB_LOGS.replace("psycopg", "hello"), None)
    )
    assert all(runs[s.name].status == "ok" for s in DOMAIN_SPECIALISTS)


def test_specialists_run_concurrently():
    barrier = threading.Barrier(3, timeout=2)

    def specialist(system):
        barrier.wait()  # deadlocks (BrokenBarrierError) if run one at a time
        return finding()

    result = Orchestrator(FakeLLM(handler(specialist=specialist))).diagnose(ALL_LOGS, None)
    assert result.degraded is False


def test_root_cause_receives_relevant_findings_only():
    def specialist(system):
        if system == SECURITY.system_prompt:
            return finding("nothing here", relevant=False)
        return finding("db saturated")

    llm = FakeLLM(handler(specialist=specialist))
    Orchestrator(llm).diagnose(ALL_LOGS, "svc")

    system, user, schema = llm.calls[-1]
    assert (system, schema) == (ROOT_CAUSE_PROMPT, Diagnosis)
    assert "<logs>" in user and "<specialist_findings>" in user
    assert "db saturated" in user and "nothing here" not in user


def test_failed_specialist_degrades_but_still_synthesizes():
    def specialist(system):
        return boom() if system == DATABASE.system_prompt else finding()

    result = Orchestrator(FakeLLM(handler(specialist=specialist))).diagnose(ALL_LOGS, None)
    runs = by_agent(result)
    assert result.degraded is True
    assert runs["database"].status == "failed" and "overloaded" in runs["database"].error
    assert runs["root_cause"].status == "ok"
    assert result.diagnosis == DIAGNOSIS


def test_hanging_specialist_times_out():
    release = threading.Event()

    def specialist(system):
        if system == PERFORMANCE.system_prompt:
            release.wait(5)
        return finding()

    try:
        result = Orchestrator(
            FakeLLM(handler(specialist=specialist)), specialist_timeout_s=0.2
        ).diagnose(ALL_LOGS, None)
    finally:
        release.set()
    assert by_agent(result)["performance"].status == "timeout"
    assert result.degraded is True


def test_synthesis_failure_falls_back_to_specialist_findings():
    llm = FakeLLM(handler(synth=lambda *_: boom()))
    result = Orchestrator(llm).diagnose(DB_LOGS, None)
    assert result.degraded is True
    assert result.diagnosis.confidence == "low"
    assert result.diagnosis.log_description.startswith("Root-cause synthesis unavailable")
    assert result.diagnosis.evidence == ["connection pool exhausted"]
    assert result.diagnosis.severity == "high"
    assert result.diagnosis.log_groups[0].lines == ["connection pool exhausted"]
    assert by_agent(result)["root_cause"].status == "failed"


def test_total_failure_raises_with_runs():
    llm = FakeLLM(lambda *_: boom())
    with pytest.raises(AnalysisError) as exc:
        Orchestrator(llm).diagnose(DB_LOGS, None)
    assert {r.agent for r in exc.value.runs} >= {"database", "root_cause"}


def test_single_mode_makes_one_call_with_classic_prompt():
    llm = FakeLLM(handler())
    result = Orchestrator(llm, specialists=()).diagnose(ALL_LOGS, None)
    assert len(llm.calls) == 1 and llm.calls[0][0] == SYSTEM_PROMPT
    assert [r.agent for r in result.agent_runs] == ["root_cause"]


def test_token_totals_are_summed():
    result = Orchestrator(FakeLLM(handler())).diagnose(ALL_LOGS, None)
    assert (result.input_tokens, result.output_tokens) == (40, 20)  # 3 specialists + synthesis


def test_build_analyzer_respects_mode():
    single = build_analyzer(Settings(analysis_mode="single", _env_file=None))
    assert single._specialists == ()
    assert build_analyzer(Settings(_env_file=None))._specialists == DOMAIN_SPECIALISTS
