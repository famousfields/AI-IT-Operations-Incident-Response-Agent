"""Recurring incidents, resolution, and the audit log."""

import sqlalchemy as sa
from alembic import op

from app.signature import error_signature

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("incidents", sa.Column("severity", sa.String(16)))
    op.add_column("incidents", sa.Column("error_signature", sa.Text()))
    op.add_column("incidents", sa.Column("fingerprint", sa.String(64)))
    op.add_column(
        "incidents", sa.Column("occurrences", sa.Integer(), nullable=False, server_default="1")
    )
    op.add_column("incidents", sa.Column("last_seen_at", sa.DateTime(timezone=True)))
    op.add_column("incidents", sa.Column("resolved_at", sa.DateTime(timezone=True)))
    op.add_column("incidents", sa.Column("resolved_by", sa.String(100)))
    op.add_column("incidents", sa.Column("resolution_notes", sa.Text()))
    op.create_index("ix_incidents_fingerprint", "incidents", ["fingerprint"])

    op.create_table(
        "audit_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "incident_id",
            sa.Uuid(),
            sa.ForeignKey("incidents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("event", sa.String(32), nullable=False),
        sa.Column("actor", sa.String(100), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_audit_events_incident_id", "audit_events", ["incident_id"])
    _backfill()


def _backfill() -> None:
    """Make incidents saved before this migration searchable too."""
    incidents = sa.table(
        "incidents",
        sa.column("id", sa.Uuid()),
        sa.column("raw_logs", sa.Text()),
        sa.column("diagnosis", sa.JSON()),
        sa.column("severity", sa.String()),
        sa.column("error_signature", sa.Text()),
        sa.column("fingerprint", sa.String()),
        sa.column("last_seen_at", sa.DateTime(timezone=True)),
        sa.column("created_at", sa.DateTime(timezone=True)),
    )
    bind = op.get_bind()
    bind.execute(incidents.update().values(last_seen_at=incidents.c.created_at))
    for incident_id in bind.scalars(sa.select(incidents.c.id)).all():
        row = bind.execute(
            sa.select(incidents.c.raw_logs, incidents.c.diagnosis).where(
                incidents.c.id == incident_id
            )
        ).one()
        diagnosis = row.diagnosis or {}
        signature, fingerprint = error_signature(row.raw_logs)
        bind.execute(
            incidents.update()
            .where(incidents.c.id == incident_id)
            .values(
                # Diagnoses older than the report format have no root_cause to show.
                severity=diagnosis.get("severity") if diagnosis.get("root_cause") else None,
                error_signature=signature,
                fingerprint=fingerprint,
            )
        )


def downgrade() -> None:
    op.drop_table("audit_events")
    op.drop_index("ix_incidents_fingerprint", "incidents")
    for column in (
        "resolution_notes",
        "resolved_by",
        "resolved_at",
        "last_seen_at",
        "occurrences",
        "fingerprint",
        "error_signature",
        "severity",
    ):
        op.drop_column("incidents", column)
