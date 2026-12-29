"""The schema as it was before migrations existed.

Databases created by the old create_all() already have these tables, so each one is created only
if it is missing. That lets existing databases adopt migrations without losing data.
"""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())

    if "incidents" not in existing:
        op.create_table(
            "incidents",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("source", sa.String(32), nullable=False),
            sa.Column("service", sa.String(128)),
            sa.Column("raw_logs", sa.Text(), nullable=False),
            sa.Column("status", sa.String(32), nullable=False),
            sa.Column("diagnosis", sa.JSON()),
            sa.Column("error", sa.Text()),
            sa.Column("warnings", sa.JSON(), nullable=False),
            sa.Column("attempts", sa.Integer(), nullable=False),
            sa.Column("model", sa.String(64)),
            sa.Column("input_tokens", sa.Integer()),
            sa.Column("output_tokens", sa.Integer()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
    if "action_decisions" not in existing:
        op.create_table(
            "action_decisions",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            _incident_fk(),
            sa.Column("action_id", sa.String(16), nullable=False),
            sa.Column("decision", sa.String(8), nullable=False),
            sa.Column("reviewer", sa.String(100), nullable=False),
            sa.Column("justification", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_action_decisions_incident_id", "action_decisions", ["incident_id"])
    if "agent_runs" not in existing:
        op.create_table(
            "agent_runs",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            _incident_fk(),
            sa.Column("attempt", sa.Integer(), nullable=False),
            sa.Column("agent", sa.String(32), nullable=False),
            sa.Column("status", sa.String(16), nullable=False),
            sa.Column("provider", sa.String(32)),
            sa.Column("model", sa.String(64)),
            sa.Column("latency_ms", sa.Integer()),
            sa.Column("input_tokens", sa.Integer()),
            sa.Column("output_tokens", sa.Integer()),
            sa.Column("finding", sa.JSON()),
            sa.Column("error", sa.Text()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_agent_runs_incident_id", "agent_runs", ["incident_id"])


def _incident_fk() -> sa.Column:
    return sa.Column(
        "incident_id",
        sa.Uuid(),
        sa.ForeignKey("incidents.id", ondelete="CASCADE"),
        nullable=False,
    )


def downgrade() -> None:
    raise NotImplementedError("Downgrading past the baseline would delete every incident.")
