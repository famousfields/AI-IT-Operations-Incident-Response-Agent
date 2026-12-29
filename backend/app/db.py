from collections.abc import Iterator
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, inspect
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings

_ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"


class Base(DeclarativeBase):
    pass


def _make_engine(url: str):
    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    return create_engine(url, connect_args=connect_args, pool_pre_ping=True)


engine = _make_engine(get_settings().database_url)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def get_session() -> Iterator[Session]:
    with SessionLocal() as session:
        yield session


def upgrade_schema(bind: Engine) -> None:
    """Run every pending migration."""
    config = Config(_ALEMBIC_INI)
    with bind.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")


def prepare_schema(bind: Engine) -> None:
    """Create the tables in an empty database. One that holds data is only checked, never changed."""
    if inspect(bind).get_table_names():
        check_schema(bind)
    else:
        upgrade_schema(bind)


def check_schema(bind: Engine) -> None:
    """Fail at startup, with instructions, instead of on the first query."""
    inspector = inspect(bind)
    tables = set(inspector.get_table_names())
    missing = []
    for table in Base.metadata.sorted_tables:
        if table.name not in tables:
            missing.append(table.name)
            continue
        existing = {c["name"] for c in inspector.get_columns(table.name)}
        missing += [f"{table.name}.{c.name}" for c in table.columns if c.name not in existing]
    if missing:
        raise RuntimeError(
            f"Database schema is out of date (missing: {', '.join(missing)}). "
            "Your data is kept: run `python -m alembic upgrade head` in backend/, then restart."
        )
