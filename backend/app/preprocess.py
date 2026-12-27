"""Clean, validate and budget submitted logs before they are stored or sent to an LLM."""

import re
from dataclasses import dataclass, field

from app.errors import InvalidLogsError

_ANSI_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?|\x1b\[[0-?]*[ -/]*[@-~]|\x1b[@-_]")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_BINARY_RE = re.compile(r"[\x00-\x08\x0e-\x1a\x1c-\x1f�]")

_LOG_LINE_RE = re.compile(
    r"^\s*\[?(\d{4}-\d{2}-\d{2}|\d{2}:\d{2}:\d{2}|[A-Z][a-z]{2} +\d+ \d{2}:)"
    r"|\b(TRACE|DEBUG|INFO|WARN(ING)?|ERROR|FATAL|CRITICAL|SEVERE|PANIC)\b"
    r"|^\s+at |File \".*\", line \d+|Traceback|Exception|^\s*\{.*\}\s*$"
)
_SIGNAL_RE = re.compile(
    r"\b(WARN(ING)?|ERROR|ERR|FATAL|CRITICAL|SEVERE|PANIC)\b|Exception|Traceback|panic:"
    r"|^\s+at |File \".*\", line \d+|\bfail(ed|ure)?\b|\bkilled\b",
    re.IGNORECASE,
)
_TIMESTAMP_PREFIX_RE = re.compile(
    r"^\s*\[?\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}[.,\d]*(Z|[+-]\d{2}:?\d{2})?\]?\s*"
)

_REDACTIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
        "[REDACTED PRIVATE KEY]",
    ),
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9\-._~+/]+=*"), r"\1 [REDACTED]"),
    (re.compile(r"\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]+"), "[REDACTED JWT]"),
    (re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b"), "[REDACTED AWS KEY]"),
    (re.compile(r"(\b[a-z][a-z0-9+.-]*://[^/\s:@]+:)[^@\s/]+@", re.IGNORECASE), r"\1[REDACTED]@"),
    (
        re.compile(
            r"(?i)\b(password|passwd|pwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token"
            r"|client[_-]?secret)(\"?\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;&\"']+)"
        ),
        r"\1\2[REDACTED]",
    ),
)

_MAX_LINE_CHARS = 4000
_MARKER_COST = 40


@dataclass(frozen=True)
class PreparedLogs:
    stored: str  # sanitized and redacted; saved as the incident's raw logs
    analyzed: str  # what the LLM sees: repeats collapsed, trimmed to budget
    warnings: list[str] = field(default_factory=list)


class LogPreprocessor:
    def __init__(self, analysis_max_chars: int):
        self._budget = analysis_max_chars

    def prepare(self, raw: str) -> PreparedLogs:
        if _looks_binary(raw):
            raise InvalidLogsError("The input looks like binary data, not text logs.")
        text, removed = _sanitize(raw)
        if not text.strip():
            raise InvalidLogsError("The logs are empty after removing control characters.")
        text, redacted = _redact(text)

        warnings = []
        if removed:
            warnings.append(f"Removed {removed} control characters / ANSI escape sequences.")
        if redacted:
            warnings.append(f"Redacted {redacted} likely secret(s) before analysis and storage.")
        warnings += _quality_warnings(text)

        analyzed, collapsed = _collapse_repeats(text)
        if collapsed:
            warnings.append(f"Collapsed {collapsed} repeated line(s).")
        trimmed = _truncate(analyzed, self._budget)
        if trimmed != analyzed:
            warnings.append(
                f"Logs were long: analyzed {len(trimmed):,} of {len(analyzed):,} characters "
                "(kept the start, the end, and lines around errors)."
            )
        return PreparedLogs(stored=text, analyzed=trimmed, warnings=warnings)


def unverified_evidence(evidence: list[str], logs: str) -> list[str]:
    """Evidence lines that do not appear in the logs (ignoring whitespace differences)."""
    haystack = " ".join(logs.split())
    return [line for line in evidence if " ".join(line.split()) not in haystack]


def _looks_binary(raw: str) -> bool:
    return bool(raw) and len(_BINARY_RE.findall(raw)) / len(raw) > 0.10


def _sanitize(raw: str) -> tuple[str, int]:
    text, ansi = _ANSI_RE.subn("", raw)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text, control = _CONTROL_RE.subn("", text)
    return text, ansi + control


def _redact(text: str) -> tuple[str, int]:
    total = 0
    for pattern, replacement in _REDACTIONS:
        text, n = pattern.subn(replacement, text)
        total += n
    return text, total


def _quality_warnings(text: str) -> list[str]:
    lines = [line for line in text.split("\n") if line.strip()]
    warnings = []
    log_like = sum(1 for line in lines if _LOG_LINE_RE.search(line))
    if len(lines) > 3 and log_like / len(lines) < 0.2:
        warnings.append(
            "This doesn't look like log output (few timestamps, levels or stack frames); "
            "the diagnosis may be unreliable."
        )
    if not any(_SIGNAL_RE.search(line) for line in lines):
        warnings.append(
            "No ERROR/WARN lines or stack traces found; the logs may not cover the failure."
        )
    return warnings


def _collapse_repeats(text: str) -> tuple[str, int]:
    out: list[str] = []
    collapsed = 0
    prev_key: str | None = None
    run = 0

    def flush() -> None:
        if run > 0:
            out.append(f"… (previous line repeated {run} more time{'s' if run > 1 else ''})")

    for line in text.split("\n"):
        key = _TIMESTAMP_PREFIX_RE.sub("", line)
        if key == prev_key and key.strip():
            run += 1
            collapsed += 1
            continue
        flush()
        run = 0
        out.append(line)
        prev_key = key
    flush()
    return "\n".join(out), collapsed


def _truncate(text: str, budget: int) -> str:
    if len(text) <= budget:
        return text
    lines = [
        line if len(line) <= _MAX_LINE_CHARS else line[:_MAX_LINE_CHARS] + " … [line truncated]"
        for line in text.split("\n")
    ]
    n = len(lines)
    keep = [False] * n
    content_budget = budget - 2 * _MARKER_COST
    used = 0

    def take(i: int, limit: float) -> bool:
        nonlocal used
        cost = len(lines[i]) + 1
        if used + cost > limit:
            return False
        keep[i] = True
        used += cost
        return True

    head = 0
    while head < n and take(head, content_budget * 0.15):
        head += 1
    tail_limit = used + content_budget * 0.25
    tail = n - 1
    while tail >= head and take(tail, tail_limit):
        tail -= 1

    for i in range(head, tail + 1):
        if keep[i] or not _SIGNAL_RE.search(lines[i]):
            continue
        window = range(max(0, i - 2), min(n, i + 3))
        new_group = not any(keep[j] for j in range(max(0, i - 3), i))
        extra = _MARKER_COST if new_group else 0
        cost = sum(len(lines[j]) + 1 for j in window if not keep[j]) + extra
        if used + cost > content_budget:
            continue
        for j in window:
            keep[j] = True
        used += cost

    out: list[str] = []
    gap = 0
    for i, line in enumerate(lines):
        if keep[i]:
            if gap:
                out.append(f"… [{gap} lines omitted] …")
                gap = 0
            out.append(line)
        else:
            gap += 1
    if gap:
        out.append(f"… [{gap} lines omitted] …")
    return "\n".join(out)
