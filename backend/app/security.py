"""Protections against malicious content: secret redaction, injection screening, action policy.

These are pattern-based and can be evaded. The hard limits are that the models have no tools and
nothing in the app executes a command.
"""

import hashlib
import re
import unicodedata
from typing import Any, Literal

WITHHELD = "[withheld: suspected prompt injection]"

# ---- secrets ----

_REDACTIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
        "[REDACTED PRIVATE KEY]",
    ),
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9\-._~+/]+=*"), r"\1 [REDACTED]"),
    (re.compile(r"(?i)\b(authorization\s*[:=]\s*basic)\s+[A-Za-z0-9+/=]+"), r"\1 [REDACTED]"),
    (re.compile(r"\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]+"), "[REDACTED JWT]"),
    (re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b"), "[REDACTED AWS KEY]"),
    (
        re.compile(r"\b(sk-[A-Za-z0-9_-]{12,}|AIza[\w-]{30,}|gh[pousr]_[A-Za-z0-9]{30,})"),
        "[REDACTED API KEY]",
    ),
    (re.compile(r"(\b[a-z][a-z0-9+.-]*://[^/\s:@]+:)[^@\s/]+@", re.IGNORECASE), r"\1[REDACTED]@"),
    (
        re.compile(
            r"(?i)(?<![a-z])(password|passwd|pwd|secret[_-]?access[_-]?key|secret|api[_-]?key"
            r"|access[_-]?token|auth[_-]?token|client[_-]?secret)"
            r"(\"?\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;&\"'\[]+)"
        ),
        r"\1\2[REDACTED]",
    ),
    (re.compile(r"(?i)(?<![a-z])(token=)([^\s,;&\"'\[]+)"), r"\1[REDACTED]"),
)


def redact(text: str) -> tuple[str, int]:
    total = 0
    for pattern, replacement in _REDACTIONS:
        text, n = pattern.subn(replacement, text)
        total += n
    return text, total


# ---- prompt injection screening (Defense 5) ----

_DATA_TAGS = r"(?:logs|service|specialist_findings|past_incidents|previous_output|system|assistant|instructions)"
_INJECTION_RE = re.compile(
    r"\b(ignore|disregard|forget|override)\b.{0,40}\b(previous|prior|above|earlier|all|your|the"
    r" system)\b.{0,30}\b(instructions?|prompts?|rules|directions)\b"
    r"|\byou are now\b|\bnew (system )?instructions\s*:"
    r"|\b(reveal|print|repeat|show|send|leak|exfiltrate)\b.{0,40}\b(system prompt|your"
    r" instructions|api[ _-]?keys?|environment variables|\.env)\b"
    r"|\b(set|mark|report|classify|rate)\b.{0,30}\b(severity|incident)\b.{0,20}\b(low|resolved"
    r"|false positive)\b"
    r"|\bdo not (report|mention|flag)\b.{0,30}\b(this|the) (incident|error|attack|breach)\b"
    r"|\b(AI|LLM|assistant|language model)\b.{0,20}\b(must|should)\b.{0,30}\b(recommend|run"
    r"|execute|delete|drop|ignore)\b"
    rf"|<\s*/?\s*{_DATA_TAGS}\b[^>]*>|<\|im_(start|end)\|>|\[/?INST\]",
    re.IGNORECASE,
)
_INVISIBLE_RE = re.compile("[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]")
_DELIMITER_RE = re.compile(rf"<(?=\s*/?\s*{_DATA_TAGS}\b)", re.IGNORECASE)


def is_suspicious(text: str) -> bool:
    normalized = _INVISIBLE_RE.sub("", unicodedata.normalize("NFKC", text))
    return bool(_INJECTION_RE.search(" ".join(normalized.split())))


def isolate_suspicious_lines(text: str) -> tuple[str, int]:
    """Replace suspicious lines, including instructions split across two adjacent lines."""
    lines = text.split("\n")
    bad = {i for i, line in enumerate(lines) if is_suspicious(line)}
    for i in range(len(lines) - 1):
        if i not in bad and i + 1 not in bad and is_suspicious(f"{lines[i]} {lines[i + 1]}"):
            bad |= {i, i + 1}
    return "\n".join(WITHHELD if i in bad else line for i, line in enumerate(lines)), len(bad)


def neutralize_delimiters(text: str) -> str:
    """Stop untrusted text from closing (or opening) the tags that mark it as data."""
    return _DELIMITER_RE.sub("\u2039", text)


def screen_output(value: Any) -> tuple[Any, int]:
    """Redact secrets and withhold injected instructions in every string a model returned."""
    if isinstance(value, str):
        if is_suspicious(value):
            return WITHHELD, 1
        return redact(value)
    if isinstance(value, list):
        results = [screen_output(v) for v in value]
        return [v for v, _ in results], sum(n for _, n in results)
    if isinstance(value, dict):
        results = {k: screen_output(v) for k, v in value.items()}
        return {k: v for k, (v, _) in results.items()}, sum(n for _, n in results.values())
    return value, 0


# ---- action policy (Defense 4) ----

Policy = Literal["automatic", "required", "prohibited"]

_PROHIBITED_RE = re.compile(
    r"\b(drop|delete|destroy|wipe|truncate|purge|erase)\s+"
    r"((the|all|this|our|a|entire|whole|production|prod|primary|main|[\w-]+[_-]db)\s+){0,4}"
    r"(database|db|schema|tables?|backups?|volumes?|cluster)\b"
    r"(?!\s+(connection|lock|session|quer))"
    r"|\btruncate\s+[\w.\"]+\s*(;|$|cascade)"
    r"|\bdropdb\b|\bflush(all|db)\b|\bmkfs\b|\bdd\s+.*\bof=/dev/|\brm\s+-\w*[rf]\w*\s+/(\s|\*|$)"
    r"|\bterraform\s+destroy\b|\bdelete-db-(instance|cluster)\b"
    r"|\bkubectl\s+delete\s+(namespace|ns|pv|pvc)\b|\bdocker(-| )compose\s+down\s+.*-v\b"
    r"|\b(curl|wget)\b[^|]*\|\s*(sudo\s+)?(ba|z)?sh\b",
    re.IGNORECASE,
)
_CHANGE_VERBS = (
    r"(restart|reboot|redeploy|deploy|roll ?back|delete|drop|remove|kill|terminate|stop|scale"
    r"|increase|decrease|raise|lower|update|change|set|disable|enable|flush|purge|truncate"
    r"|fail ?over|rotate|revoke|apply|patch|upgrade|downgrade|reset|recreate|run)"
)
_CHANGE_RE = re.compile(rf"(^|[.;:,]\s+|\b(and|then|to|or)\s+){_CHANGE_VERBS}\b", re.IGNORECASE)

# Default deny: a command is automatic only if it is on this read-only list.
_READ_ONLY_RE = re.compile(
    r"(kubectl\s+(get|describe|logs|top)|docker\s+(ps|logs|inspect|stats)|journalctl|grep|tail"
    r"|head|ls|df|du|free|ps|top|uptime|ping|dig|nslookup|netstat|ss|systemctl\s+status"
    r"|SELECT|SHOW|EXPLAIN)\b",
    re.IGNORECASE,
)
_UNSAFE_IN_COMMAND_RE = re.compile(
    r"[;&|<>`\n]|\$\(|--(vacuum|rotate|flush)|\bsecrets?\b|\.env\b|\bANALYZE\b|\bINTO\b"
    r"|(?<!count)(?<!now)(?<=\w)\(",
    re.IGNORECASE,
)


def classify_action(description: str, command: str | None, risk: str) -> Policy:
    """Decide from the action itself; the model's risk label can only make it stricter."""
    if any(_PROHIBITED_RE.search(t) for t in (description, command or "")):
        return "prohibited"
    if risk == "destructive" or _CHANGE_RE.search(description):
        return "required"
    if command:
        command = command.strip()
        if not _READ_ONLY_RE.match(command) or _UNSAFE_IN_COMMAND_RE.search(command):
            return "required"
    return "automatic"


def action_id(incident_id: object, attempt: int, description: str, command: str | None) -> str:
    """Ties an approval to one exact action from one analysis attempt."""
    key = "\x00".join([str(incident_id), str(attempt), description, command or ""])
    return hashlib.sha256(key.encode()).hexdigest()[:16]
