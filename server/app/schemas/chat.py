from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.db.models import ChatMode, TicketStatus


class ChatRequest(BaseModel):
    question: str = Field(
        min_length=1,
        max_length=4_000,
        examples=["How did I fix CUDA out of memory last time?"],
    )
    project_id: int | None = Field(
        default=None, description="Limit retrieval and SQL tools to one project."
    )


class ChatSource(BaseModel):
    id: int
    title: str
    status: TicketStatus
    url: str = Field(description="API link to the ticket, to verify the answer.")
    confidence: float | None = Field(
        default=None, description="Retrieval confidence, when the ticket was retrieved."
    )
    cited: bool = Field(description="True if the answer cites this ticket.")


class ChatResponse(BaseModel):
    id: int = Field(description="Chat log id, for POST /chat/{id}/feedback.")
    mode: ChatMode
    label: str = Field(
        examples=["From your ticket history", "General suggestion, not from your history"]
    )
    answer: str
    cited_ticket_ids: list[int]
    sources: list[ChatSource]
    tool: str | None = Field(
        default=None, description="The fixed read-only SQL tool that answered, if any."
    )
    llm_used: bool = Field(description="False when the answer was built without the model.")


class FeedbackRequest(BaseModel):
    rating: Literal["up", "down"]


class FeedbackResponse(BaseModel):
    id: int
    feedback: Literal["up", "down"]
    feedback_at: datetime
