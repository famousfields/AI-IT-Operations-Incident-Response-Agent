import re
from dataclasses import dataclass

from app.agents.prompts import DATABASE_PROMPT, PERFORMANCE_PROMPT, SECURITY_PROMPT

ROOT_CAUSE = "root_cause"


@dataclass(frozen=True)
class Specialist:
    name: str
    title: str
    system_prompt: str
    triggers: re.Pattern[str]

    def is_relevant(self, logs: str) -> bool:
        return self.triggers.search(logs) is not None


def _triggers(*patterns: str) -> re.Pattern[str]:
    return re.compile("|".join(patterns), re.IGNORECASE)


SECURITY = Specialist(
    name="security",
    title="Security",
    system_prompt=SECURITY_PROMPT,
    triggers=_triggers(
        r"\b(401|403)\b",
        r"unauthori[sz]ed|forbidden|permission denied|access denied",
        r"authenticat|invalid (token|credentials|signature)|\bjwt\b|oauth|csrf|\bxss\b",
        r"injection|brute.?force|CVE-\d|suspicious",
        r"\bssl|\btls\b|certificat|handshake",
    ),
)

PERFORMANCE = Specialist(
    name="performance",
    title="Performance",
    system_prompt=PERFORMANCE_PROMPT,
    triggers=_triggers(
        r"time(d)? ?out|deadline exceeded|latency|\bslow\b|\d{4,}\s?ms\b",
        r"out of memory|\boom|heap|\bgc\b|garbage collect|memory usage",
        r"\bcpu\b|throttl|saturat|backpressure|exhausted|too many (requests|open files)",
        r"\b(502|503|504)\b|thread pool|queue (full|depth)",
    ),
)

DATABASE = Specialist(
    name="database",
    title="Database",
    system_prompt=DATABASE_PROMPT,
    triggers=_triggers(
        r"psycopg|postgres|mysql|mariadb|sqlite|mongo|redis|\bsql|sqlstate|ORA-\d",
        r"deadlock|lock wait|connection pool|db pool|too many connections|\bquery\b",
        r"replica|replication|migration|constraint|duplicate key|does not exist",
        r":(5432|3306|6379|27017)\b",
    ),
)

DOMAIN_SPECIALISTS: tuple[Specialist, ...] = (SECURITY, PERFORMANCE, DATABASE)
