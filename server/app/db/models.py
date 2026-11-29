"""SQLAlchemy models for the six Tracebook tables.

A ticket is one unique bug (one fingerprint per project); an occurrence is each time it
happens. Keeping them apart is what makes deduplication and the opened/resolved dates work.
"""

from datetime import datetime
from enum import StrEnum
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

# all-MiniLM-L6-v2 produces 384-dimensional embeddings.
EMBEDDING_DIM = 384


class TicketStatus(StrEnum):
    NEW = "new"
    INVESTIGATING = "investigating"
    RESOLVED = "resolved"
    CLOSED = "closed"


class Severity(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


def _in_values(column: str, enum: type[StrEnum]) -> str:
    values = ", ".join(f"'{member.value}'" for member in enum)
    return f"{column} IN ({values})"


def _now() -> Any:
    return func.now()


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    # Non-secret part of the key, used to find the row before the constant-time hash check.
    api_key_prefix: Mapped[str] = mapped_column(String(16), unique=True)
    api_key_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_now())

    tickets: Mapped[list["Ticket"]] = relationship(back_populates="project")


class Ticket(Base):
    __tablename__ = "tickets"
    __table_args__ = (
        # Fast dedup lookups: one ticket per (project, fingerprint).
        Index("uq_tickets_project_id_fingerprint", "project_id", "fingerprint", unique=True),
        # Dashboard queries: open tickets per project, most recently seen first.
        Index("ix_tickets_project_id_status_last_seen", "project_id", "status", "last_seen"),
        # Keyword search over title, message and resolution text.
        Index("ix_tickets_search_vector", "search_vector", postgresql_using="gin"),
        # Vector search with cosine distance.
        Index(
            "ix_tickets_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        CheckConstraint(_in_values("status", TicketStatus), name="status_valid"),
        CheckConstraint(_in_values("severity", Severity), name="severity_valid"),
        CheckConstraint("occurrence_count >= 1", name="occurrence_count_positive"),
        CheckConstraint("regression_count >= 0", name="regression_count_non_negative"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    fingerprint: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(500))
    exception_type: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), server_default=TicketStatus.NEW.value)
    severity: Mapped[str] = mapped_column(String(20), server_default=Severity.MEDIUM.value)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_now())
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    occurrence_count: Mapped[int] = mapped_column(Integer, server_default="1")
    # How many times a Resolved or Closed ticket was reopened by a new occurrence.
    regression_count: Mapped[int] = mapped_column(Integer, server_default="0")
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM))
    # Maintained by the application from title, latest message and resolution text,
    # because those live in three tables and a generated column can only read its own row.
    search_vector: Mapped[Any | None] = mapped_column(TSVECTOR)

    project: Mapped[Project] = relationship(back_populates="tickets")
    occurrences: Mapped[list["Occurrence"]] = relationship(
        back_populates="ticket", cascade="all, delete-orphan", passive_deletes=True
    )
    events: Mapped[list["TicketEvent"]] = relationship(
        back_populates="ticket", cascade="all, delete-orphan", passive_deletes=True
    )
    resolutions: Mapped[list["Resolution"]] = relationship(
        back_populates="ticket", cascade="all, delete-orphan", passive_deletes=True
    )


class Occurrence(Base):
    __tablename__ = "occurrences"
    __table_args__ = (
        # Newest-first per ticket: used to show recent events and prune to the last 50.
        Index("ix_occurrences_ticket_id_occurred_at", "ticket_id", "occurred_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    message: Mapped[str] = mapped_column(Text)
    stack_trace: Mapped[str] = mapped_column(Text)
    environment: Mapped[str | None] = mapped_column(String(100))
    context: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")

    ticket: Mapped[Ticket] = relationship(back_populates="occurrences")


class TicketEvent(Base):
    __tablename__ = "ticket_events"
    __table_args__ = (Index("ix_ticket_events_ticket_id_created_at", "ticket_id", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"))
    # e.g. created, status_changed, severity_changed, comment, reopened, regression
    event_type: Mapped[str] = mapped_column(String(50))
    old_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_now())

    ticket: Mapped[Ticket] = relationship(back_populates="events")


class Resolution(Base):
    __tablename__ = "resolutions"
    __table_args__ = (Index("ix_resolutions_ticket_id", "ticket_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"))
    root_cause: Mapped[str] = mapped_column(Text)
    fix_description: Mapped[str] = mapped_column(Text)
    commit_ref: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_now())

    ticket: Mapped[Ticket] = relationship(back_populates="resolutions")


class ChatMode(StrEnum):
    HISTORY = "history"
    GENERAL = "general"


class ChatLog(Base):
    __tablename__ = "chat_logs"
    __table_args__ = (
        CheckConstraint("feedback IN (-1, 1)", name="feedback_valid"),
        CheckConstraint(_in_values("mode", ChatMode), name="mode_valid"),
        Index("ix_chat_logs_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    question: Mapped[str] = mapped_column(Text)
    retrieved_ticket_ids: Mapped[list[int]] = mapped_column(ARRAY(Integer), server_default="{}")
    answer: Mapped[str] = mapped_column(Text)
    # -1 thumbs down, 1 thumbs up, NULL no feedback yet.
    feedback: Mapped[int | None] = mapped_column(SmallInteger)
    # history: grounded in retrieved tickets or a fixed SQL tool; general: not from history.
    mode: Mapped[str] = mapped_column(String(20), server_default=ChatMode.GENERAL.value)
    # Name of the fixed read-only SQL tool that answered, if one did.
    tool: Mapped[str | None] = mapped_column(String(50))
    # The retrieved tickets the answer actually cited.
    cited_ticket_ids: Mapped[list[int]] = mapped_column(ARRAY(Integer), server_default="{}")
    feedback_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_now())
