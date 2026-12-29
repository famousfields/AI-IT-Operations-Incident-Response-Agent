import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.analysis import AgentRunResult, AnalysisError, AnalysisResult
from app.config import get_settings
from app.db import Base, check_schema, get_session
from app.jobs import RateLimiter
from app.main import (
    app,
    get_analyzer,
    get_preprocessor,
    get_rate_limiter,
    get_runner,
    get_session_factory,
)
from app.models import Incident
from app.preprocess import LogPreprocessor
from app.schemas import Diagnosis, IncidentReport, LogGroup, RecommendedStep

SAMPLE_LOGS = """\
2026-12-17T10:02:11Z INFO  checkout-api Handling POST /orders
2026-12-17T10:02:12Z ERROR checkout-api psycopg.OperationalError: connection pool exhausted (max=20)
2026-12-17T10:02:12Z ERROR checkout-api POST /orders 500
"""

DIAGNOSIS = Diagnosis(
    severity="high",
    affected_service="checkout-api",
    root_cause="Database connection pool exhausted.",
    log_description="Orders failing with 500s.",
    log_groups=[
        LogGroup(
            title="Pool",
            description="Pool errors.",
            lines=["psycopg.OperationalError: connection pool exhausted (max=20)"],
        )
    ],
    confidence="high",
    evidence=["psycopg.OperationalError: connection pool exhausted (max=20)"],
    recommended_actions=[
        RecommendedStep(description="Check active DB connections", risk="safe"),
        RecommendedStep(description="Restart checkout-api pods", risk="destructive"),
    ],
)

FINDING = {
    "relevant": True,
    "summary": "Pool saturated.",
    "suspected_cause": "Too few connections.",
    "confidence": "medium",
    "evidence": [],
    "recommended_steps": [],
}


class FakeAnalyzer:
    def __init__(self, *outcomes: str):
        """Each call consumes one outcome: "ok", "partial" or "fail" (default "ok")."""
        self.outcomes = list(outcomes)
        self.calls: list[str] = []
        self.past: list[list[dict]] = []

    def diagnose(self, logs: str, service: str | None, past=()) -> AnalysisResult:
        self.calls.append(logs)
        self.past.append(list(past))
        outcome = self.outcomes.pop(0) if self.outcomes else "ok"
        if outcome == "fail":
            raise AnalysisError(
                "gemini: API error 529: overloaded",
                runs=[AgentRunResult("root_cause", "failed", error="overloaded")],
            )
        runs = [
            AgentRunResult(
                "database", "ok", provider="gemini", model="m", input_tokens=5, finding=FINDING
            ),
            AgentRunResult("security", "skipped", error="No matching signals in the logs."),
            AgentRunResult("root_cause", "ok", provider="gemini", model="m", input_tokens=7),
        ]
        if outcome == "partial":
            runs[0] = AgentRunResult("database", "timeout", error="No response within 90s.")
        return AnalysisResult(
            diagnosis=DIAGNOSIS,
            model="claude-haiku-5-5",
            input_tokens=120,
            output_tokens=80,
            agent_runs=runs,
            degraded=outcome == "partial",
        )


class InlineRunner:
    """Finishes the analysis before the request returns."""

    def submit(self, job):
        job()


@pytest.fixture
def client_factory():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    TestSession = sessionmaker(bind=engine, expire_on_commit=False)

    def override_session():
        with TestSession() as session:
            yield session

    def make(analyzer: FakeAnalyzer, budget: int = 60_000, runner=None, limit=0) -> TestClient:
        limiter = RateLimiter(limit)
        app.dependency_overrides[get_runner] = lambda: runner or InlineRunner()
        app.dependency_overrides[get_rate_limiter] = lambda: limiter
        app.dependency_overrides[get_session_factory] = lambda: TestSession
        app.dependency_overrides[get_session] = override_session
        app.dependency_overrides[get_analyzer] = lambda: analyzer
        app.dependency_overrides[get_preprocessor] = lambda: LogPreprocessor(budget)
        return TestClient(app)

    yield make
    app.dependency_overrides.clear()


def post(client, logs=SAMPLE_LOGS, **extra):
    return client.post("/api/v1/incidents", json={"logs": logs, **extra})


def test_logs_are_diagnosed_and_saved(client_factory):
    analyzer = FakeAnalyzer()
    client = client_factory(analyzer)

    resp = post(client, source="log", service="checkout-api")

    assert resp.status_code == 202
    body = resp.json()
    assert body["status"] == "analyzed"
    report = body["report"]
    assert report["incident_id"] == body["id"]
    assert report["severity"] == "high"
    assert report["affected_service"] == "checkout-api"
    assert report["root_cause"] == "Database connection pool exhausted."
    assert report["recommended_actions"][1]["risk"] == "destructive"
    assert "diagnosis" not in body
    IncidentReport.model_validate(report)
    assert body["warnings"] == []
    assert analyzer.calls == [SAMPLE_LOGS]

    runs = {r["agent"]: r for r in body["agent_runs"]}
    assert runs["database"]["finding"]["summary"] == "Pool saturated."
    assert runs["security"]["status"] == "skipped"
    assert all(r["attempt"] == 1 for r in body["agent_runs"])

    fetched = client.get(f"/api/v1/incidents/{body['id']}").json()
    assert fetched["raw_logs"] == SAMPLE_LOGS
    assert len(fetched["agent_runs"]) == 3
    assert [i["id"] for i in client.get("/api/v1/incidents").json()] == [body["id"]]


def test_failed_analysis_is_still_saved_with_runs(client_factory):
    body = post(client_factory(FakeAnalyzer("fail"))).json()
    assert body["status"] == "failed"
    assert body["report"] is None
    assert "529" in body["error"]
    assert body["agent_runs"][0]["status"] == "failed"


def test_degraded_analysis_is_partial(client_factory):
    body = post(client_factory(FakeAnalyzer("partial"))).json()
    assert body["status"] == "partial"
    assert body["report"] is not None
    assert "database: timeout" in body["error"]


def test_ungrounded_output_is_never_saved_as_a_report(client_factory):
    body = post(client_factory(FakeAnalyzer()), logs="2026-12-17 ERROR something else\n").json()
    assert (body["status"], body["report"]) == ("failed", None)
    assert "grounding validation failed" in body["error"]
    assert body["agent_runs"][-1]["agent"] == "validation"


def test_nul_bytes_are_stripped_and_warned(client_factory):
    analyzer = FakeAnalyzer()
    body = post(
        client_factory(analyzer), logs=SAMPLE_LOGS.replace("POST /orders 500", "\x00X")
    ).json()
    assert "\x00" not in analyzer.calls[0]
    assert any("control characters" in w for w in body["warnings"])


@pytest.mark.parametrize("logs", ["", "   \n  "])
def test_empty_logs_rejected(client_factory, logs):
    assert post(client_factory(FakeAnalyzer()), logs=logs).status_code == 422


def test_oversized_request_rejected(client_factory, monkeypatch):
    monkeypatch.setattr(get_settings(), "max_request_chars", 100)
    assert post(client_factory(FakeAnalyzer()), logs="x" * 101).status_code == 413


def test_long_logs_are_trimmed_not_rejected(client_factory):
    analyzer = FakeAnalyzer()
    logs = "".join(f"2026-12-17T10:00:00Z INFO request {i} ok\n" for i in range(2000))
    resp = post(client_factory(analyzer, budget=5_000), logs=logs)
    assert resp.status_code == 202
    assert len(analyzer.calls[0]) <= 5_000
    assert any("Logs were long" in w for w in resp.json()["warnings"])


def test_retry_reanalyzes_failed_incident(client_factory):
    client = client_factory(FakeAnalyzer("fail", "ok"))
    incident_id = post(client).json()["id"]

    resp = client.post(f"/api/v1/incidents/{incident_id}/retry")

    assert resp.status_code == 202
    body = resp.json()
    assert (body["status"], body["attempts"], body["error"]) == ("analyzed", 2, None)
    assert {r["attempt"] for r in body["agent_runs"]} == {1, 2}


def test_retry_rejects_analyzed_and_unknown(client_factory):
    client = client_factory(FakeAnalyzer())
    incident_id = post(client).json()["id"]
    assert client.post(f"/api/v1/incidents/{incident_id}/retry").status_code == 409
    unknown = "00000000-0000-0000-0000-000000000000"
    assert client.post(f"/api/v1/incidents/{unknown}/retry").status_code == 404


def test_unknown_incident_returns_404(client_factory):
    client = client_factory(FakeAnalyzer())
    resp = client.get("/api/v1/incidents/00000000-0000-0000-0000-000000000000")
    assert resp.status_code == 404


def test_check_schema_detects_outdated_database():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE incidents (id CHAR(32) PRIMARY KEY, source VARCHAR(32))"))
    Base.metadata.create_all(engine)
    with pytest.raises(RuntimeError, match="incidents.warnings"):
        check_schema(engine)


def test_submitted_service_overrides_the_models_answer(client_factory):
    body = post(client_factory(FakeAnalyzer()), service="billing").json()
    assert body["report"]["affected_service"] == "billing"


def test_long_service_name_is_rejected(client_factory):
    assert post(client_factory(FakeAnalyzer()), service="a" * 129).status_code == 422


def test_failed_retry_keeps_the_earlier_report(client_factory):
    client = client_factory(FakeAnalyzer("partial", "fail"))
    before = post(client).json()

    after = client.post(f"/api/v1/incidents/{before['id']}/retry").json()

    assert after["status"] == "partial"
    assert after["report"] == before["report"]
    assert "529" in after["error"]


def test_diagnosis_from_before_the_report_schema_can_be_retried(client_factory):
    client = client_factory(FakeAnalyzer())
    incident_id = post(client).json()["id"]
    with next(app.dependency_overrides[get_session]()) as db:
        incident = db.scalars(select(Incident)).one()
        incident.diagnosis = {"summary": "old", "probable_root_cause": "old"}
        db.commit()

    assert client.get(f"/api/v1/incidents/{incident_id}").json()["report"] is None
    retried = client.post(f"/api/v1/incidents/{incident_id}/retry")
    assert retried.json()["report"]["severity"] == "high"


def test_published_json_schema_matches_the_model():
    path = Path(__file__).parents[2] / "docs" / "incident_report.schema.json"
    assert json.loads(path.read_text(encoding="utf-8")) == IncidentReport.model_json_schema()
