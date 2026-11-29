from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, inspect

from app.db.base import Base


def test_migrations_match_models(engine: Engine) -> None:
    """The Alembic history must produce exactly the schema the models describe."""
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == []


def test_spec_indexes_exist(engine: Engine) -> None:
    indexes = {ix["name"]: ix for ix in inspect(engine).get_indexes("tickets")}
    assert indexes["uq_tickets_project_id_fingerprint"]["unique"]
    assert indexes["uq_tickets_project_id_fingerprint"]["column_names"] == [
        "project_id",
        "fingerprint",
    ]
    assert indexes["ix_tickets_project_id_status_last_seen"]["column_names"] == [
        "project_id",
        "status",
        "last_seen",
    ]
    assert indexes["ix_tickets_search_vector"]["dialect_options"]["postgresql_using"] == "gin"
    assert indexes["ix_tickets_embedding_hnsw"]["dialect_options"]["postgresql_using"] == "hnsw"


def test_all_six_tables_exist(engine: Engine) -> None:
    tables = set(inspect(engine).get_table_names())
    assert {
        "projects",
        "tickets",
        "occurrences",
        "ticket_events",
        "resolutions",
        "chat_logs",
    } <= tables
