"""The chatbot: route a question, gather evidence, ask the LLM, check citations, log it.

Three kinds of question (spec, "Chatbot capabilities"):

- "Explain ticket 42 and suggest next steps": the ticket plus its similar past tickets.
- "What are my most frequent errors in project X this month?": a fixed read-only SQL tool
  answers from the database (services/chat_tools.py), with no LLM call.
- Anything else, such as "How did I fix CUDA out of memory last time?": hybrid retrieval.
  With a match above the confidence threshold the answer may use only those tickets and must
  cite them (history mode). Otherwise the model answers from general knowledge and the reply
  is labelled "General suggestion, not from your history".

Retrieval picks the evidence and the model only writes the answer. If the model is down, the
history answer falls back to listing the matched tickets and their fixes, so the feature still
works without it. Every exchange is stored in chat_logs, with the question redacted.
"""

import logging
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import ChatLog, ChatMode, Ticket
from app.services import chat_tools
from app.services.embeddings import Embedder
from app.services.indexing import ticket_text
from app.services.llm import LLM, LLMError
from app.services.prompting import (
    GENERAL_LABEL,
    HISTORY_LABEL,
    Fence,
    TicketContext,
    check_citations,
    explain_prompt,
    general_prompt,
    history_prompt,
)
from app.services.retrieval import Hit, retrieve
from app.services.scrubber import scrub_text
from app.services.suggestions import similar_tickets

logger = logging.getLogger(__name__)

MAX_EVIDENCE = 5
UNAVAILABLE = "The language model is unavailable right now"


@dataclass
class Source:
    ticket_id: int
    confidence: float | None = None


@dataclass
class ChatAnswer:
    mode: ChatMode
    answer: str
    sources: list[Source] = field(default_factory=list)
    cited_ticket_ids: list[int] = field(default_factory=list)
    tool: str | None = None
    llm_used: bool = False
    log_id: int | None = None

    @property
    def label(self) -> str:
        return HISTORY_LABEL if self.mode == ChatMode.HISTORY else GENERAL_LABEL


def _context(db: Session, ticket: Ticket) -> TicketContext:
    text = ticket_text(db, ticket)
    return TicketContext(
        id=ticket.id,
        title=text.title,
        exception_type=text.exception_type,
        status=ticket.status,
        message=text.message,
        trace=text.trace,
        root_cause=text.root_cause,
        fix=text.fix,
    )


def _contexts(db: Session, hits: list[Hit]) -> list[TicketContext]:
    ids = [h.ticket_id for h in hits]
    tickets = {t.id: t for t in db.scalars(select(Ticket).where(Ticket.id.in_(ids)))}
    return [_context(db, tickets[i]) for i in ids if i in tickets]


def _fallback(contexts: list[TicketContext]) -> str:
    """A history answer built without the model: the matched tickets and their fixes."""
    lines = [f"{UNAVAILABLE}, so here are the closest past tickets and how they were fixed:"]
    for ctx in contexts:
        fix = ctx.fix or "no resolution recorded yet"
        lines.append(f"- [#{ctx.id}] {ctx.title}: {fix}")
    return "\n".join(lines)


def _explain(
    db: Session, embedder: Embedder, llm: LLM, question: str, ticket_id: int, fence: Fence
) -> ChatAnswer:
    ticket = db.get(Ticket, ticket_id)
    if ticket is None:
        return ChatAnswer(ChatMode.GENERAL, f"There is no ticket #{ticket_id}.")
    target = _context(db, ticket)
    hits = similar_tickets(db, embedder, ticket).matches[: MAX_EVIDENCE - 1]
    similar = _contexts(db, hits)
    sources = [Source(ticket.id)] + [Source(h.ticket_id, h.confidence) for h in hits]
    allowed = [s.ticket_id for s in sources]
    try:
        raw = llm.complete(explain_prompt(question, target, similar, fence))
    except LLMError:
        answer = _fallback([target, *similar])
        return ChatAnswer(ChatMode.HISTORY, answer, sources, allowed, tool="explain_ticket")
    answer, cited = check_citations(raw, allowed)
    return ChatAnswer(
        ChatMode.HISTORY, answer, sources, cited, tool="explain_ticket", llm_used=True
    )


def _retrieve_and_answer(
    db: Session,
    embedder: Embedder,
    llm: LLM,
    question: str,
    project_id: int | None,
    fence: Fence,
) -> ChatAnswer:
    result = retrieve(
        db,
        embedder,
        question,
        threshold=get_settings().retrieval_min_confidence,
        project_id=project_id,
        question=True,
    )
    matches = result.matches[:MAX_EVIDENCE]
    if matches:
        contexts = _contexts(db, matches)
        sources = [Source(h.ticket_id, h.confidence) for h in matches]
        allowed = [s.ticket_id for s in sources]
        try:
            raw = llm.complete(history_prompt(question, contexts, fence))
        except LLMError:
            return ChatAnswer(ChatMode.HISTORY, _fallback(contexts), sources, allowed)
        answer, cited = check_citations(raw, allowed)
        return ChatAnswer(ChatMode.HISTORY, answer, sources, cited, llm_used=True)

    try:
        raw = llm.complete(general_prompt(question, fence))
    except LLMError:
        return ChatAnswer(
            ChatMode.GENERAL,
            f"No similar ticket was found in your history. {UNAVAILABLE}, so there is no "
            "general suggestion either.",
        )
    answer, _ = check_citations(raw, [])
    return ChatAnswer(ChatMode.GENERAL, answer, llm_used=True)


def answer_question(
    db: Session,
    embedder: Embedder,
    llm: LLM,
    question: str,
    project_id: int | None = None,
) -> ChatAnswer:
    """Answer one question and store it in chat_logs. Commits."""
    question = question.strip()
    fence = Fence()
    ticket_id = chat_tools.ticket_reference(question)
    call = chat_tools.route(db, question, project_id)

    if ticket_id is not None and call is None:
        result = _explain(db, embedder, llm, question, ticket_id, fence)
    elif call is not None:
        tool = chat_tools.run_tool(db, call)
        result = ChatAnswer(
            ChatMode.HISTORY,
            tool.answer,
            [Source(i) for i in tool.ticket_ids],
            list(tool.ticket_ids),
            tool=tool.name,
        )
    else:
        result = _retrieve_and_answer(db, embedder, llm, question, project_id, fence)

    log = ChatLog(
        question=scrub_text(question),
        retrieved_ticket_ids=[s.ticket_id for s in result.sources],
        cited_ticket_ids=result.cited_ticket_ids,
        answer=result.answer,
        mode=result.mode.value,
        tool=result.tool,
    )
    db.add(log)
    db.commit()
    result.log_id = log.id
    return result
