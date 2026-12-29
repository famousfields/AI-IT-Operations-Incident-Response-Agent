"""Error signatures: what an incident's error lines have in common with those of earlier ones."""

import hashlib
import re

_ERROR_RE = re.compile(
    r"\b(error|fatal|critical|severe|panic)\b|\w(Error|Exception)\b|OOMKilled|OutOfMemory",
    re.IGNORECASE,
)
_MASKS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^\s*\[?\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d[.,\d]*(Z|[+-]\d\d:?\d\d)?\]?\s*"), ""),
    (re.compile(r"\b[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}\b", re.IGNORECASE), "#"),
    # Generated suffixes such as Kubernetes pod names: api-7c9d6f5b4-x2x9z
    (re.compile(r"-(?=[a-z]*\d)(?=\d*[a-z])[a-z0-9]{5,10}\b"), "-#"),
    (re.compile(r"\b(?=[a-f]*\d)[0-9a-f]{8,}\b", re.IGNORECASE), "#"),
    # Every number except a standalone HTTP error status.
    (re.compile(r"(?<![\w.:=])([45]\d\d)(?![\w.])|\d+"), lambda m: m[1] or "#"),
    (re.compile(r"\s+"), " "),
)
_MAX_STORED_CHARS = 4000
_WORD_RE = re.compile(r"[a-z][a-z_]{2,}")
_COMMON_WORDS = frozenset(
    [
        "error",
        "fatal",
        "critical",
        "severe",
        "panic",
        "warn",
        "info",
        "the",
        "and",
        "for",
        "from",
        "with",
        "was",
        "not",
        "failed",
        "failure",
        "exception",
        "level",
        "message",
        "msg",
        "time",
        "timestamp",
        "caused",
    ]
)


def error_signature(logs: str) -> tuple[str | None, str | None]:
    """(signature, fingerprint) of the distinct error lines, or (None, None) without any.

    The fingerprint covers all of them, so two incidents that merely share one generic line
    such as "POST /orders 500" are not treated as the same problem.
    """
    lines = sorted({_mask(line) for line in logs.split("\n") if _ERROR_RE.search(line)})
    if not lines:
        return None, None
    text = "\n".join(lines)
    return text[:_MAX_STORED_CHARS], hashlib.sha256(text.encode()).hexdigest()


def similarity(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def signature_words(signature: str, service: str | None) -> set[str]:
    """Words to compare. The service name is on most lines and says nothing about the failure."""
    ignored = _COMMON_WORDS | set(_WORD_RE.findall((service or "").lower()))
    return set(_WORD_RE.findall(signature.lower())) - ignored


def _mask(line: str) -> str:
    for pattern, replacement in _MASKS:
        line = pattern.sub(replacement, line)
    return line.strip()
