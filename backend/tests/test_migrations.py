import os

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text

from app.db import Base, check_schema, prepare_schema, upgrade_schema

POSTGRES_URL = os.environ.get("TEST_POSTGRES_URL")

# What create_all() built before migrations existed.
LEGACY_SCHEMA = """
CREATE TABLE incidents (
    id CHAR(32) NOT NULL,
    source VARCHAR(32) NOT NULL,
    service VARCHAR(128),
    raw_logs TEXT NOT NULL,
    status VARCHAR(32) NOT NULL,
    diagnosis JSON,
    error TEXT,
    warnings JSON NOT NULL,
    attempts INTEGER NOT NULL,
    model VARCHAR(64),
    input_tokens INTEGER,
    output_tokens INTEGER,
    created_at DATETIME NOT NULL,
    PRIMARY KEY (id)
);
CREATE TABLE action_decisions (
    id INTEGER NOT NULL,
    incident_id CHAR(32) NOT NULL,
    action_id VARCHAR(16) NOT NULL,
    decision VARCHAR(8) NOT NULL,
    reviewer VARCHAR(100) NOT NULL,
    justification TEXT NOT NULL,
    created_at DATETIME NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(incident_id) REFERENCES incidents (id) ON DELETE CASCADE
);
CREATE INDEX ix_action_decisions_incident_id ON action_decisions (incident_id);
CREATE TABLE agent_runs (
    id INTEGER NOT NULL,
    incident_id CHAR(32) NOT NULL,
    attempt INTEGER NOT NULL,
    agent VARCHAR(32) NOT NULL,
    status VARCHAR(16) NOT NULL,
    provider VARCHAR(32),
    model VARCHAR(64),
    latency_ms INTEGER,
    input_tokens INTEGER,
    output_tokens INTEGER,
    finding JSON,
    error TEXT,
    created_at DATETIME NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(incident_id) REFERENCES incidents (id) ON DELETE CASCADE
);
CREATE INDEX ix_agent_runs_incident_id ON agent_runs (incident_id);
"""


def legacy_engine(path):
    engine = create_engine(f"sqlite:///{path}")
    with engine.begin() as conn:
        for statement in LEGACY_SCHEMA.split(";"):
            if statement.strip():
                conn.execute(text(statement))
        conn.execute(
            text(
                "INSERT INTO incidents (id, source, raw_logs, status, diagnosis, warnings,"
                " attempts, created_at) VALUES ('0123456789abcdef0123456789abcdef', 'log',"
                " 'ERROR old', 'analyzed', '{\"severity\": \"high\", \"root_cause\": \"x\"}', '[]', 1,"
                " '2026-12-01 10:00:00')"
            )
        )
    return engine


def differences(engine):
    with engine.connect() as conn:
        return compare_metadata(MigrationContext.configure(conn), Base.metadata)


def test_empty_database_is_created_to_match_the_models(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'new.sqlite'}")
    prepare_schema(engine)
    assert differences(engine) == []
    prepare_schema(engine)  # a restart is a no-op


def test_existing_database_keeps_its_incidents(tmp_path):
    engine = legacy_engine(tmp_path / "old.sqlite")
    upgrade_schema(engine)
    check_schema(engine)
    assert differences(engine) == []
    with engine.connect() as conn:
        row = conn.execute(text("SELECT * FROM incidents")).one()
    assert (row.raw_logs, row.severity, row.occurrences) == ("ERROR old", "high", 1)
    assert row.last_seen_at == row.created_at
    assert row.error_signature == "ERROR old" and row.fingerprint


@pytest.mark.skipif(not POSTGRES_URL, reason="TEST_POSTGRES_URL is not set")
def test_migrations_match_the_models_on_postgres():
    engine = create_engine(POSTGRES_URL)
    assert inspect(engine).get_table_names() == [], "refusing to use a database that has tables"
    prepare_schema(engine)
    try:
        assert differences(engine) == []
    finally:
        with engine.begin() as conn:
            Base.metadata.drop_all(conn)
            conn.execute(text("DROP TABLE alembic_version"))
