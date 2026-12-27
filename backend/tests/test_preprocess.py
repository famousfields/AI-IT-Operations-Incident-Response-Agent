import pytest

from app.errors import InvalidLogsError
from app.preprocess import LogPreprocessor, unverified_evidence

LOGS = """\
2026-12-17T10:02:11Z INFO  checkout-api Handling POST /orders
2026-12-17T10:02:12Z ERROR checkout-api psycopg.OperationalError: connection pool exhausted
"""


def prep(raw, budget=60_000):
    return LogPreprocessor(budget).prepare(raw)


def test_clean_logs_pass_through_unchanged():
    result = prep(LOGS)
    assert result.stored == result.analyzed == LOGS
    assert result.warnings == []


@pytest.mark.parametrize("raw", ["   \n\t  ", "\x00\x00\x01"])
def test_empty_or_binary_input_rejected(raw):
    with pytest.raises(InvalidLogsError):
        prep(raw)


def test_binary_input_rejected():
    with pytest.raises(InvalidLogsError, match="binary"):
        prep("PK\x03\x04\x00\x00\x08\x00" * 20 + "some text")


def test_ansi_nul_and_crlf_are_cleaned_with_warning():
    raw = "\x1b[31m2026-12-17T10:00:00Z ERROR boom\x1b[0m\r\nnext\x00 line\r\n"
    result = prep(raw)
    assert result.stored == "2026-12-17T10:00:00Z ERROR boom\nnext line\n"
    assert any("control characters" in w for w in result.warnings)


def test_prose_is_warned_not_rejected():
    prose = "\n".join(["The quick brown fox jumps over the lazy dog."] * 3 + ["Lorem ipsum."] * 3)
    result = prep(prose)
    assert any("doesn't look like log output" in w for w in result.warnings)
    assert any("No ERROR/WARN" in w for w in result.warnings)


def test_repeated_lines_collapse_in_analyzed_only():
    raw = "".join(f"2026-12-17T10:00:{i % 60:02d}Z ERROR retrying\n" for i in range(500))
    result = prep(raw)
    assert result.analyzed.count("ERROR retrying") == 1
    assert "repeated 499 more times" in result.analyzed
    assert result.stored == raw


def test_secrets_redacted_everywhere():
    raw = (
        "ERROR auth failed Authorization: Bearer abc.def.ghi\n"
        "WARN connecting to postgresql://app:hunter2@db:5432/x password=s3cret\n"
        "key AKIAABCDEFGHIJKLMNOP\n"
    )
    result = prep(raw)
    for secret in ("abc.def.ghi", "hunter2", "s3cret", "AKIAABCDEFGHIJKLMNOP"):
        assert secret not in result.stored and secret not in result.analyzed
    assert any("Redacted 4" in w for w in result.warnings)


def test_long_logs_keep_head_tail_and_error_context():
    filler = [f"2026-12-17T10:00:00Z INFO request {i} ok" for i in range(5000)]
    lines = (
        ["FIRST LINE"]
        + filler[:2500]
        + ["Traceback (most recent call last):", '  File "app.py", line 3, in main']
        + filler[2500:]
        + ["LAST LINE"]
    )
    raw = "\n".join(lines)
    budget = 20_000
    result = prep(raw, budget)

    assert len(result.analyzed) <= budget
    for expected in ("FIRST LINE", "LAST LINE", "Traceback", 'File "app.py"'):
        assert expected in result.analyzed
    assert "lines omitted" in result.analyzed
    assert any("analyzed" in w for w in result.warnings)
    assert result.stored == raw


def test_unverified_evidence_ignores_whitespace():
    logs = "ERROR   pool  exhausted\nINFO ok"
    assert unverified_evidence(["ERROR pool exhausted", "made up line"], logs) == ["made up line"]
