from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.db.models import Severity, TicketStatus


class FrameIn(BaseModel):
    filename: str = Field(max_length=1000, examples=["app/billing.py"])
    function: str = Field(max_length=500, examples=["charge"])
    lineno: int | None = None
    in_app: bool = True
    context_line: str | None = Field(default=None, max_length=2000)


class IngestEvent(BaseModel):
    """One error report from tracebook-client (or anything that speaks this format).

    Long text fields are accepted and truncated on the server rather than rejected, so a huge
    stack trace is never the reason an error goes unrecorded.
    """

    kind: Literal["exception", "log"] = "exception"
    exception_type: str = Field(min_length=1, max_length=200, examples=["KeyError"])
    message: str = Field(default="", max_length=100_000, examples=["'region'"])
    message_template: str | None = Field(default=None, max_length=100_000)
    stack_trace: str = Field(default="", max_length=1_000_000)
    frames: list[FrameIn] = Field(default_factory=list, max_length=500)
    occurred_at: datetime | None = Field(
        default=None, description="When the error happened (client clock). Defaults to now."
    )
    environment: str | None = Field(default=None, max_length=100, examples=["production"])
    handled: bool = True
    level: str | None = Field(default=None, max_length=20, examples=["error"])
    severity: Severity | None = Field(
        default=None, description="Used only when this event creates a new ticket."
    )
    context: dict[str, Any] = Field(default_factory=dict)


class IngestResult(BaseModel):
    ticket_id: int
    fingerprint: str
    action: Literal["created", "updated", "reopened"]
    status: TicketStatus
    occurrence_count: int
    regression: bool = Field(description="True when this event reopened a resolved ticket.")
    occurrence_stored: bool = Field(
        description="False when the occurrence was counted but not stored, because the same "
        "bug was already stored within the same second."
    )
