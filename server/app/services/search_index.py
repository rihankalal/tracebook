"""Keeps tickets.search_vector in step with the text it is built from.

The document is the ticket title and exception type (weight A), the latest occurrence message
and the latest resolution's root cause and fix (weight B), and the cleaned call path of the
latest occurrence (weight C, function and module names only). See docs/decisions.md, entries
005 and 016.
"""

from sqlalchemy import func, literal, literal_column, select, update
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.db.models import Occurrence, Resolution, Ticket
from app.services.text_cleaning import trace_keywords

SEARCH_CONFIG = literal_column("'english'::regconfig")


def _weighted(text: ColumnElement, weight: str) -> ColumnElement:
    # The weight is a fixed letter from this module, inlined because setweight takes "char".
    assert weight in "ABCD"  # noqa: S101
    vector = func.to_tsvector(SEARCH_CONFIG, func.coalesce(text, ""))
    return func.setweight(vector, literal_column(f"'{weight}'"))


def tsquery(q: str) -> ColumnElement:
    """Parse user search text the way web search boxes do (quotes, OR, -exclude)."""
    return func.websearch_to_tsquery(SEARCH_CONFIG, q)


def refresh_search_vector(db: Session, ticket_id: int) -> None:
    latest_message = (
        select(Occurrence.message)
        .where(Occurrence.ticket_id == ticket_id)
        .order_by(Occurrence.occurred_at.desc(), Occurrence.id.desc())
        .limit(1)
        .scalar_subquery()
    )
    latest_resolution = (
        select(Resolution.root_cause.concat(" ").concat(Resolution.fix_description))
        .where(Resolution.ticket_id == ticket_id)
        .order_by(Resolution.created_at.desc(), Resolution.id.desc())
        .limit(1)
        .scalar_subquery()
    )
    # Imported here because indexing imports ticket_queries, which imports this module.
    from app.services.indexing import latest_occurrence, occurrence_frames

    trace = trace_keywords(occurrence_frames(latest_occurrence(db, ticket_id)))
    vector = (
        _weighted(Ticket.title, "A")
        .op("||")(_weighted(Ticket.exception_type, "A"))
        .op("||")(_weighted(latest_message, "B"))
        .op("||")(_weighted(latest_resolution, "B"))
        .op("||")(_weighted(literal(trace), "C"))
    )
    db.execute(update(Ticket).where(Ticket.id == ticket_id).values(search_vector=vector))
