from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.db.models import Severity, TicketStatus


class TicketSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    fingerprint: str
    title: str
    exception_type: str
    status: TicketStatus
    severity: Severity
    opened_at: datetime
    resolved_at: datetime | None
    first_seen: datetime
    last_seen: datetime
    occurrence_count: int
    regression_count: int


class TicketPage(BaseModel):
    items: list[TicketSummary]
    total: int
    limit: int
    offset: int


class OccurrenceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    occurred_at: datetime
    message: str
    stack_trace: str
    environment: str | None
    context: dict[str, Any]


class TicketEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    event_type: str
    old_value: str | None
    new_value: str | None
    note: str | None
    created_at: datetime


class ResolutionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    root_cause: str
    fix_description: str
    commit_ref: str | None
    created_at: datetime


class TicketDetail(TicketSummary):
    project_name: str
    time_to_resolve_seconds: float | None = Field(
        description="resolved_at minus opened_at, while the ticket is resolved or closed."
    )
    resolution: ResolutionOut | None = Field(description="The most recent resolution note.")
    occurrences: list[OccurrenceOut] = Field(description="Newest first, at most 50 are kept.")
    events: list[TicketEventOut] = Field(description="Audit trail, oldest first.")


class TicketUpdate(BaseModel):
    """Change status or severity, or add a note. Use POST /resolution to resolve."""

    status: Literal["new", "investigating", "closed"] | None = None
    severity: Severity | None = None
    note: str | None = Field(default=None, min_length=1, max_length=10_000)

    @model_validator(mode="after")
    def _not_empty(self) -> "TicketUpdate":
        if self.status is None and self.severity is None and self.note is None:
            raise ValueError("Provide at least one of status, severity or note")
        return self


class ResolutionCreate(BaseModel):
    root_cause: str = Field(min_length=1, max_length=20_000)
    fix_description: str = Field(min_length=1, max_length=20_000)
    commit_ref: str | None = Field(default=None, max_length=200, examples=["a1b2c3d"])


class SimilarTicket(BaseModel):
    id: int
    project_id: int
    title: str
    exception_type: str
    status: TicketStatus
    score: float = Field(description="Reciprocal rank fusion score, lowered for unresolved.")
    confidence: float = Field(description="0 to 1, from vector similarity and term overlap.")
    has_resolution: bool
    resolution: ResolutionOut | None
    keyword_rank: int | None
    vector_rank: int | None
    similarity: float | None = Field(description="Cosine similarity of the embeddings.")
    keyword_coverage: float | None = Field(
        description="Share of the query's search terms found in the ticket."
    )


class SimilarTickets(BaseModel):
    ticket_id: int
    query: str = Field(description="The cleaned query that was searched.")
    threshold: float
    match: bool = Field(description="False when no ticket clears the confidence threshold.")
    message: str | None = None
    items: list[SimilarTicket]
