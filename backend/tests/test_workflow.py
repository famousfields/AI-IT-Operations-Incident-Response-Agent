import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.analysis import AnalysisError, AnalysisResult
from app.db import Base, get_session
from app.main import app, get_analyzer
from app.schemas import Diagnosis, RecommendedStep

SAMPLE_LOGS = """\
2026-12-17T10:02:11Z INFO  checkout-api Handling POST /orders
2026-12-17T10:02:12Z ERROR checkout-api psycopg.OperationalError: connection pool exhausted (max=20)
2026-12-17T10:02:12Z ERROR checkout-api POST /orders 500
"""


class FakeAnalyzer:
    def __init__(self, fail: bool = False):
        self.fail = fail
        self.calls: list[str] = []

    def diagnose(self, logs: str, service: str | None) -> AnalysisResult:
        self.calls.append(logs)
        if self.fail:
            raise AnalysisError("Claude API error 529: overloaded")
        return AnalysisResult(
            diagnosis=Diagnosis(
                summary="Orders failing with 500s.",
                probable_root_cause="Database connection pool exhausted.",
                confidence="high",
                evidence=["psycopg.OperationalError: connection pool exhausted (max=20)"],
                recommended_steps=[
                    RecommendedStep(description="Check active DB connections", risk="safe"),
                    RecommendedStep(description="Restart checkout-api pods", risk="destructive"),
                ],
            ),
            model="claude-haiku-5-5",
            input_tokens=120,
            output_tokens=80,
        )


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

    def make(analyzer: FakeAnalyzer) -> TestClient:
        app.dependency_overrides[get_session] = override_session
        app.dependency_overrides[get_analyzer] = lambda: analyzer
        return TestClient(app)

    yield make
    app.dependency_overrides.clear()


def test_logs_are_diagnosed_and_saved(client_factory):
    analyzer = FakeAnalyzer()
    client = client_factory(analyzer)

    resp = client.post(
        "/api/v1/incidents", json={"source": "log", "service": "checkout-api", "logs": SAMPLE_LOGS}
    )

    assert resp.status_code == 201
    body = resp.json()
    assert body["status"] == "analyzed"
    assert body["diagnosis"]["probable_root_cause"] == "Database connection pool exhausted."
    assert body["diagnosis"]["recommended_steps"][1]["risk"] == "destructive"
    assert analyzer.calls == [SAMPLE_LOGS]

    # Saved: retrievable by id and in the list.
    fetched = client.get(f"/api/v1/incidents/{body['id']}").json()
    assert fetched["raw_logs"] == SAMPLE_LOGS
    assert [i["id"] for i in client.get("/api/v1/incidents").json()] == [body["id"]]


def test_failed_analysis_is_still_saved(client_factory):
    client = client_factory(FakeAnalyzer(fail=True))

    resp = client.post("/api/v1/incidents", json={"logs": SAMPLE_LOGS})

    assert resp.status_code == 201
    body = resp.json()
    assert body["status"] == "failed"
    assert body["diagnosis"] is None
    assert "529" in body["error"]


def test_empty_logs_rejected(client_factory):
    client = client_factory(FakeAnalyzer())
    assert client.post("/api/v1/incidents", json={"logs": ""}).status_code == 422


def test_unknown_incident_returns_404(client_factory):
    client = client_factory(FakeAnalyzer())
    resp = client.get("/api/v1/incidents/00000000-0000-0000-0000-000000000000")
    assert resp.status_code == 404
