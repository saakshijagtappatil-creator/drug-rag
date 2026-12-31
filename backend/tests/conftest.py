import os
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import URL, Engine, create_engine, text
from sqlalchemy.exc import OperationalError

from app.config import get_settings
from app.db import Base


def alembic_config(url: URL) -> Config:
    config = Config(Path(__file__).parents[1] / "alembic.ini")
    config.attributes["url"] = url
    return config


@pytest.fixture(scope="session")
def empty_database() -> Iterator[URL]:
    """A new database with a random name, so tests never touch real data."""
    server = get_settings().database_url()
    admin = create_engine(server, isolation_level="AUTOCOMMIT")
    name = f"test_{uuid4().hex}"
    try:
        with admin.connect() as connection:
            connection.execute(text(f"CREATE DATABASE {name}"))
    except OperationalError:
        if os.environ.get("CI"):
            raise
        pytest.skip("Postgres is not running. Start it with `make up`.")
    yield server.set(database=name)
    with admin.connect() as connection:
        connection.execute(text(f"DROP DATABASE {name} WITH (FORCE)"))
    admin.dispose()


@pytest.fixture(scope="session")
def migrated(empty_database: URL) -> Iterator[Engine]:
    command.upgrade(alembic_config(empty_database), "head")
    engine = create_engine(empty_database)
    yield engine
    engine.dispose()


@pytest.fixture
def engine(migrated: Engine) -> Iterator[Engine]:
    yield migrated
    langgraph = ["checkpoints", "checkpoint_blobs", "checkpoint_writes"]
    tables = ", ".join([*(table.name for table in Base.metadata.sorted_tables), *langgraph])
    with migrated.begin() as connection:
        connection.execute(text(f"TRUNCATE {tables} CASCADE"))
