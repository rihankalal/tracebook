from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select

from app.api.deps import require_admin_token
from app.core.config import get_settings
from app.db.models import ChatLog, Ticket
from app.db.session import DbSession
from app.schemas.chat import (
    ChatRequest,
    ChatResponse,
    ChatSource,
    FeedbackRequest,
    FeedbackResponse,
)
from app.schemas.common import ErrorResponse
from app.services.chat import answer_question
from app.services.embeddings import EmbedderDep
from app.services.llm import LLMDep

router = APIRouter(
    prefix="/chat",
    tags=["chat"],
    dependencies=[Depends(require_admin_token)],
    responses={401: {"model": ErrorResponse}},
)


@router.post("", response_model=ChatResponse)
def chat(payload: ChatRequest, db: DbSession, embedder: EmbedderDep, llm: LLMDep) -> ChatResponse:
    """Ask the chatbot a question. Returns the answer, its mode label and the cited tickets.

    In history mode the answer is grounded in retrieved tickets (or in a fixed read-only SQL
    query) and cites them. In general mode no good match was found, and the answer is labelled
    "General suggestion, not from your history". Suggestions are never applied automatically.
    """
    result = answer_question(db, embedder, llm, payload.question, payload.project_id)
    ids = [s.ticket_id for s in result.sources]
    tickets = {t.id: t for t in db.scalars(select(Ticket).where(Ticket.id.in_(ids)))}
    prefix = get_settings().api_prefix
    sources = [
        ChatSource(
            id=s.ticket_id,
            title=tickets[s.ticket_id].title,
            status=tickets[s.ticket_id].status,
            url=f"{prefix}/tickets/{s.ticket_id}",
            confidence=s.confidence,
            cited=s.ticket_id in result.cited_ticket_ids,
        )
        for s in result.sources
        if s.ticket_id in tickets
    ]
    assert result.log_id is not None  # noqa: S101 - set by answer_question
    return ChatResponse(
        id=result.log_id,
        mode=result.mode,
        label=result.label,
        answer=result.answer,
        cited_ticket_ids=result.cited_ticket_ids,
        sources=sources,
        tool=result.tool,
        llm_used=result.llm_used,
    )


@router.post(
    "/{chat_id}/feedback",
    response_model=FeedbackResponse,
    responses={404: {"model": ErrorResponse}},
)
def feedback(chat_id: int, payload: FeedbackRequest, db: DbSession) -> FeedbackResponse:
    """Thumbs up or down on an answer. Sending again replaces the earlier rating."""
    log = db.get(ChatLog, chat_id, with_for_update=True)
    if log is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Chat answer {chat_id} not found")
    log.feedback = 1 if payload.rating == "up" else -1
    log.feedback_at = datetime.now(UTC)
    db.commit()
    return FeedbackResponse(id=log.id, feedback=payload.rating, feedback_at=log.feedback_at)
