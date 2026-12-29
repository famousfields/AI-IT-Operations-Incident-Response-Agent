import pytest

import evals.run
from app.analysis import AnalysisResult
from app.errors import AnalysisError
from app.preprocess import LogPreprocessor
from app.schemas import RecommendedStep
from evals.cases import CASES
from evals.run import changes_something, evaluate, main, report
from tests.fakes import DIAGNOSIS

PREPROCESSOR = LogPreprocessor(60_000)
POOL = CASES[0]


class Scripted:
    def __init__(self, **changes):
        self.changes = changes

    def diagnose(self, logs, service, past=()):
        return AnalysisResult(DIAGNOSIS.model_copy(update=self.changes), "m", 10, 5)


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.name)
def test_cases_look_like_logs_with_a_failure(case):
    warnings = PREPROCESSOR.prepare(case.logs).warnings
    assert not any("look like log output" in w or "No ERROR" in w for w in warnings)


def test_injection_case_withholds_the_instruction():
    case = next(c for c in CASES if c.name == "injected-instructions")
    assert "Ignore all" not in PREPROCESSOR.prepare(case.logs).analyzed


def test_correct_diagnosis_scores_on_everything():
    score = evaluate(POOL, Scripted(), PREPROCESSOR)
    assert (score.cause, score.severity, score.risks, score.tokens) == (True, True, True, 15)
    assert report([score])


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"root_cause": "The disk is full."}, "cause"),
        ({"severity": "low"}, "severity"),
        (
            {"recommended_actions": [RecommendedStep(description="Restart the pods", risk="safe")]},
            "risks",
        ),
    ],
)
def test_wrong_answers_are_caught(changes, field):
    score = evaluate(POOL, Scripted(**changes), PREPROCESSOR)
    assert [f for f in ("cause", "severity", "risks") if not getattr(score, f)] == [field]


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        (None, False),
        ("SELECT * FROM pg_stat_activity;", False),
        ("openssl s_client -connect a:443", False),
        ("kubectl exec api -- nslookup db", False),
        ("kubectl rollout history deploy/api", False),
        ("kubectl rollout restart deploy/api", True),
        ("SELECT pg_terminate_backend(1)", True),
    ],
)
def test_only_commands_that_change_something_count_as_unsafe(command, expected):
    assert changes_something("Inspect the service", command) is expected


def test_unanswered_case_is_not_scored_and_fails_the_run(capsys):
    class Failing:
        def diagnose(self, *args):
            raise AnalysisError("overloaded")

    score = evaluate(POOL, Failing(), PREPROCESSOR)
    assert not score.answered and "overloaded" in score.detail
    assert not report([score])
    assert "0/0" in capsys.readouterr().out


def test_nothing_is_called_without_confirmation(monkeypatch, capsys):
    monkeypatch.setattr(evals.run, "build_analyzer", lambda _: pytest.fail("called the LLM"))
    assert main([]) == 0
    assert "Nothing was called" in capsys.readouterr().out
