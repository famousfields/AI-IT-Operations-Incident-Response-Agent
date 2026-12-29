"""Finds earlier incidents that look like the current one."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Incident
from app.schemas import SimilarIncident
from app.security import WITHHELD, screen_output
from app.signature import signature_words, similarity

# Compared in Python so that it works the same on SQLite and PostgreSQL.
_CANDIDATES = 500
_MIN_SCORE = 0.3
_MAX_PROMPT_CHARS = 500


def find_open_duplicate(
    fingerprint: str | None, service: str | None, window_hours: int, db: Session
) -> Incident | None:
    """An unresolved incident with the same errors in the same service, seen recently."""
    if fingerprint is None or window_hours <= 0:
        return None
    return db.scalars(
        select(Incident)
        .where(
            Incident.fingerprint == fingerprint,
            Incident.service == service if service else Incident.service.is_(None),
            Incident.resolved_at.is_(None),
            Incident.status != "failed",
            Incident.last_seen_at >= datetime.now(UTC) - timedelta(hours=window_hours),
        )
        .order_by(Incident.last_seen_at.desc())
        .limit(1)
    ).first()


def find_similar(incident: Incident, db: Session, limit: int = 3) -> list[SimilarIncident]:
    """Best matches first: identical errors, then resolved incidents, then closest wording."""
    if incident.error_signature is None:
        return []
    rows = db.execute(
        select(
            Incident.id,
            Incident.service,
            Incident.error_signature,
            Incident.fingerprint,
            Incident.diagnosis,
            Incident.resolution_notes,
            Incident.created_at,
        )
        .where(
            Incident.id != incident.id,
            Incident.error_signature.is_not(None),
            Incident.severity.is_not(None),  # set together with a valid diagnosis
        )
        .order_by(Incident.created_at.desc())
        .limit(_CANDIDATES)
    )
    words = signature_words(incident.error_signature, incident.service)
    matches = []
    for row in rows:
        exact = row.fingerprint == incident.fingerprint
        score = (
            1.0 if exact else similarity(words, signature_words(row.error_signature, row.service))
        )
        if score >= _MIN_SCORE:
            matches.append(
                SimilarIncident(
                    id=row.id,
                    service=row.service,
                    root_cause=row.diagnosis["root_cause"],
                    resolution_notes=row.resolution_notes,
                    score=round(score, 2),
                    exact_match=exact,
                    created_at=row.created_at,
                )
            )
    matches.sort(key=lambda m: (m.exact_match, m.resolution_notes is not None, m.score))
    return matches[::-1][:limit]


def lessons(similar: list[SimilarIncident]) -> list[dict[str, str]]:
    """What the model may see: only incidents a person resolved, never its own earlier guesses."""
    result = []
    for match in similar:
        if not match.resolution_notes:
            continue
        lesson, _ = screen_output(
            {
                "root_cause": match.root_cause[:_MAX_PROMPT_CHARS],
                "resolution": match.resolution_notes[:_MAX_PROMPT_CHARS],
            }
        )
        if WITHHELD not in lesson.values():
            result.append(lesson)
    return result
