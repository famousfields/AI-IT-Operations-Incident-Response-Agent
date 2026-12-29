import threading

from sqlalchemy import select

from app.jobs import RateLimiter, ThreadJobRunner
from app.main import app, get_session_factory
from app.models import Incident
from app.workflow import recover_interrupted
from tests.test_workflow import FakeAnalyzer, client_factory, post  # noqa: F401


class HeldRunner:
    def __init__(self):
        self.jobs = []

    def submit(self, job):
        self.jobs.append(job)

    def run_all(self):
        while self.jobs:
            self.jobs.pop(0)()


def test_submission_returns_before_the_analysis_runs(client_factory):  # noqa: F811
    runner, analyzer = HeldRunner(), FakeAnalyzer()
    client = client_factory(analyzer, runner=runner)

    created = post(client)
    assert created.status_code == 202
    assert (created.json()["status"], created.json()["report"]) == ("queued", None)
    assert analyzer.calls == []

    runner.run_all()
    url = f"/api/v1/incidents/{created.json()['id']}"
    assert client.get(url).json()["status"] == "analyzed"


def test_incident_is_marked_analyzing_while_the_model_works(client_factory):  # noqa: F811
    seen = []

    class Watching(FakeAnalyzer):
        def diagnose(self, *args, **kwargs):
            seen.append(client.get("/api/v1/incidents").json()[0]["status"])
            return super().diagnose(*args, **kwargs)

    client = client_factory(Watching())
    post(client)
    assert seen == ["analyzing"]


def test_a_second_retry_is_refused_while_one_is_in_progress(client_factory):  # noqa: F811
    runner = HeldRunner()
    client = client_factory(FakeAnalyzer("fail"), runner=runner)
    url = f"/api/v1/incidents/{post(client).json()['id']}/retry"
    assert client.post(url).status_code == 409  # the first analysis is still queued
    runner.run_all()

    assert client.post(url).json()["status"] == "queued"
    assert client.post(url).status_code == 409
    assert len(runner.jobs) == 1


def test_a_crash_never_leaves_an_incident_in_progress(client_factory):  # noqa: F811
    class Crashing(FakeAnalyzer):
        def diagnose(self, *args, **kwargs):
            raise RuntimeError("secret internals")

    body = post(client_factory(Crashing())).json()
    assert (body["status"], body["error"]) == ("failed", "Internal error during analysis.")


def test_interrupted_analyses_are_recovered_at_startup(client_factory):  # noqa: F811
    runner = HeldRunner()
    client = client_factory(FakeAnalyzer(), runner=runner)
    post(client)
    with app.dependency_overrides[get_session_factory]()() as db:
        assert recover_interrupted(db) == 1
        incident = db.scalars(select(Incident)).one()
        assert incident.status == "failed" and "interrupted" in incident.error
        assert recover_interrupted(db) == 0


def test_thread_runner_does_not_block_the_caller():
    runner, release, done = ThreadJobRunner(1), threading.Event(), threading.Event()
    runner.submit(lambda: (release.wait(5), done.set()))
    assert not done.is_set()
    release.set()
    assert done.wait(5)
    runner.shutdown()


def test_rate_limiter_window_slides_per_client():
    now = [0.0]
    limiter = RateLimiter(2, window_s=60, clock=lambda: now[0])
    assert [limiter.retry_after("a") for _ in range(3)] == [None, None, 60]
    assert limiter.retry_after("b") is None
    now[0] = 60.0
    assert limiter.retry_after("a") is None


def test_rate_limited_submission_is_refused_without_analysis(client_factory):  # noqa: F811
    analyzer = FakeAnalyzer()
    client = client_factory(analyzer, limit=1)
    assert post(client).status_code == 202
    refused = post(client)
    assert refused.status_code == 429 and int(refused.headers["Retry-After"]) > 0
    assert len(analyzer.calls) == 1
