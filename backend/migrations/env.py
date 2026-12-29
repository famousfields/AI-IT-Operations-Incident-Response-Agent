from alembic import context

import app.models  # noqa: F401 - registers the tables on Base.metadata
from app.db import Base, engine


def run(connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        render_as_batch=connection.dialect.name == "sqlite",
    )
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    raise SystemExit("Offline (--sql) migrations are not supported.")

# app.db.upgrade_schema() passes a connection; the alembic command line does not.
provided = context.config.attributes.get("connection")
if provided is not None:
    run(provided)
else:
    with engine.connect() as conn:
        run(conn)
        conn.commit()
