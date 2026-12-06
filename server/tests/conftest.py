"""Test fixtures.

Tests run against a real Postgres with pgvector (the same image as Docker Compose and CI).
Set TEST_DATABASE_URL to point at it; the schema is rebuilt with Alembic once per session,
and every test runs inside a transaction that is rolled back afterwards.
"""

import os
from collections.abc import Iterator
from contextlib import nullcontext

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_db, get_session_factory
from app.main import create_app
from app.services.embeddings import HashingEmbedder, get_embedder
from app.services.llm import get_llm
from tests.fakes import FakeLLM

SERVER_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://postgres:postgres@localhost:5432/tracebook_test",
)


def alembic_config(url: str) -> Config:
    config = Config(os.path.join(SERVER_DIR, "alembic.ini"))
    config.set_main_option("script_location", os.path.join(SERVER_DIR, "app/db/migrations"))
    config.set_main_option("sqlalchemy.url", url)
    return config


@pytest.fixture(scope="session")
def engine() -> Iterator[Engine]:
    engine = create_engine(TEST_DATABASE_URL)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    command.upgrade(alembic_config(TEST_DATABASE_URL), "head")
    yield engine
    engine.dispose()


@pytest.fixture
def connection(engine: Engine) -> Iterator[Connection]:
    with engine.connect() as conn:
        trans = conn.begin()
        yield conn
        trans.rollback()


@pytest.fixture
def db(connection: Connection) -> Iterator[Session]:
    # Commits inside the app become savepoints, so the outer rollback undoes everything.
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    yield session
    session.close()


@pytest.fixture
def embedder() -> HashingEmbedder:
    return HashingEmbedder()


@pytest.fixture
def llm() -> FakeLLM:
    return FakeLLM()


@pytest.fixture
def client(db: Session, embedder: HashingEmbedder, llm: FakeLLM) -> Iterator[TestClient]:
    get_settings.cache_clear()
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    # Background jobs open their own session in production; in tests they share the test
    # transaction so their writes are visible and rolled back with everything else.
    app.dependency_overrides[get_session_factory] = lambda: lambda: nullcontext(db)
    app.dependency_overrides[get_embedder] = lambda: embedder
    app.dependency_overrides[get_llm] = lambda: llm
    with TestClient(app) as test_client:
        yield test_client
    get_settings.cache_clear()


@pytest.fixture
def project(client: TestClient) -> dict:
    """A registered project: {"id", "name", "api_key", "headers"}."""
    body = client.post("/api/v1/projects", json={"name": "test-project"}).json()
    body["headers"] = {"X-API-Key": body["api_key"]}
    return body
