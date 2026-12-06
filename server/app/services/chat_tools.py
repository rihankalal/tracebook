"""Fixed, read-only SQL tools for chat questions about counts and trends.

"What are my most frequent errors in project X this month?" is a question for the database,
not for text retrieval. The spec's rule is that these tools are fixed queries, never
model-written SQL. Tracebook goes one step further: the model does not choose the tool either.
A deterministic router matches the question against a few patterns and extracts typed
arguments (a project id resolved against the projects table, a period from a fixed list, a
ticket number). Each tool is a SQLAlchemy SELECT with bound parameters, and its answer is
formatted from the rows without an LLM, so the numbers cannot be misquoted. See
docs/decisions.md, entry 019.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.db.models import Project, Ticket, TicketStatus

Period = Literal["today", "week", "month", "30d", "year", "all"]
ToolName = Literal["top_errors", "open_tickets", "regressions", "resolution_time"]
MAX_ROWS = 10

OPEN_STATUSES = (TicketStatus.NEW.value, TicketStatus.INVESTIGATING.value)

_TICKET_REF = re.compile(r"\bticket\s*(?:number\s*|no\.?\s*)?#?\s*(\d+)\b|(?<![\w&])#(\d+)\b", re.I)
_PATTERNS: tuple[tuple[ToolName, re.Pattern[str]], ...] = (
    (
        "resolution_time",
        re.compile(
            r"\b(?:mean|average|avg|median)\s+time\s+to\s+(?:resolve|fix|resolution)\b|\bmttr\b"
            r"|\bhow\s+(?:long|quickly|fast)\b.*\b(?:resolve|fix)",
            re.I,
        ),
    ),
    ("regressions", re.compile(r"\bregress(?:ion|ions|ed)?\b|\breopen(?:ed|s)?\b", re.I)),
    (
        "top_errors",
        re.compile(
            r"\b(?:most\s+(?:frequent|common|often|recurring)|top|frequent|recurring|noisiest)\b"
            r".*\b(?:errors?|bugs?|exceptions?|tickets?|issues?|crash(?:es)?)\b",
            re.I,
        ),
    ),
    (
        "open_tickets",
        re.compile(
            r"\b(?:open|unresolved|outstanding|pending)\s+(?:errors?|bugs?|tickets?|issues?)\b"
            r"|\bwhat(?:'s| is)\s+(?:still\s+)?open\b",
            re.I,
        ),
    ),
)
_PERIODS: tuple[tuple[Period, re.Pattern[str]], ...] = (
    ("today", re.compile(r"\btoday\b", re.I)),
    ("week", re.compile(r"\b(?:this|past|last)\s+week\b|\blast\s+7\s+days\b", re.I)),
    ("30d", re.compile(r"\b(?:last|past)\s+(?:30\s+days|month)\b", re.I)),
    ("month", re.compile(r"\bthis\s+month\b", re.I)),
    ("year", re.compile(r"\bthis\s+year\b|\b(?:last|past)\s+(?:12\s+months|year)\b", re.I)),
)
_PERIOD_TEXT: dict[Period, str] = {
    "today": "today",
    "week": "in the last 7 days",
    "month": "this month",
    "30d": "in the last 30 days",
    "year": "in the last year",
    "all": "overall",
}


@dataclass
class ToolCall:
    name: ToolName
    project_id: int | None = None
    project_name: str | None = None
    period: Period = "all"


@dataclass
class ToolResult:
    name: ToolName
    answer: str
    ticket_ids: list[int] = field(default_factory=list)


def ticket_reference(question: str) -> int | None:
    """The ticket number in "explain ticket 42" or "what about #42?", if any."""
    match = _TICKET_REF.search(question)
    if not match:
        return None
    return int(match.group(1) or match.group(2))


def detect_period(question: str) -> Period:
    for period, pattern in _PERIODS:
        if pattern.search(question):
            return period
    return "all"


def period_start(period: Period, now: datetime) -> datetime | None:
    today = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "today":
        return today
    if period == "week":
        return now - timedelta(days=7)
    if period == "month":
        return today.replace(day=1)
    if period == "30d":
        return now - timedelta(days=30)
    if period == "year":
        return now - timedelta(days=365)
    return None


def find_project(db: Session, question: str) -> Project | None:
    """The project whose name appears in the question, longest name first."""
    lowered = question.lower()
    projects = sorted(db.scalars(select(Project)), key=lambda p: -len(p.name))
    for project in projects:
        name = re.escape(project.name.lower())
        if re.search(rf"(?<![\w-]){name}(?![\w-])", lowered):
            return project
    return None


def route(db: Session, question: str, project_id: int | None = None) -> ToolCall | None:
    """Pick a tool for the question, or None to answer by retrieval."""
    for name, pattern in _PATTERNS:
        if pattern.search(question):
            call = ToolCall(name=name, period=detect_period(question))
            project = db.get(Project, project_id) if project_id is not None else None
            project = project or find_project(db, question)
            if project is not None:
                call.project_id, call.project_name = project.id, project.name
            return call
    return None


def _scope(call: ToolCall) -> str:
    where = f" in {call.project_name}" if call.project_name else " across all projects"
    return f"{where} {_PERIOD_TEXT[call.period]}"


def _filtered(query: Select, call: ToolCall, since: datetime | None, column: Any) -> Select:
    if call.project_id is not None:
        query = query.where(Ticket.project_id == call.project_id)
    if since is not None:
        query = query.where(column >= since)
    return query


def top_errors(db: Session, call: ToolCall, now: datetime) -> ToolResult:
    since = period_start(call.period, now)
    rows = db.scalars(
        _filtered(select(Ticket), call, since, Ticket.last_seen)
        .order_by(Ticket.occurrence_count.desc(), Ticket.last_seen.desc(), Ticket.id)
        .limit(MAX_ROWS)
    ).all()
    if not rows:
        return ToolResult(call.name, f"No errors were seen{_scope(call)}.")
    lines = [f"Most frequent errors{_scope(call)} (by total occurrences):"]
    lines += [
        f"{i}. [#{t.id}] {t.title}: {t.occurrence_count} occurrences, {t.status}"
        for i, t in enumerate(rows, start=1)
    ]
    return ToolResult(call.name, "\n".join(lines), [t.id for t in rows])


def open_tickets(db: Session, call: ToolCall, now: datetime) -> ToolResult:
    since = period_start(call.period, now)
    base = _filtered(select(Ticket), call, since, Ticket.opened_at).where(
        Ticket.status.in_(OPEN_STATUSES)
    )
    counts = dict(
        db.execute(
            _filtered(
                select(Ticket.status, func.count()).where(Ticket.status.in_(OPEN_STATUSES)),
                call,
                since,
                Ticket.opened_at,
            ).group_by(Ticket.status)
        )
        .tuples()
        .all()
    )
    total = sum(counts.values())
    if total == 0:
        return ToolResult(call.name, f"There are no open tickets{_scope(call)}.")
    rows = db.scalars(base.order_by(Ticket.last_seen.desc(), Ticket.id).limit(MAX_ROWS)).all()
    lines = [
        f"{total} open tickets{_scope(call)}: {counts.get('new', 0)} new, "
        f"{counts.get('investigating', 0)} investigating. Most recently seen:"
    ]
    lines += [f"- [#{t.id}] {t.title} ({t.status}, {t.severity})" for t in rows]
    return ToolResult(call.name, "\n".join(lines), [t.id for t in rows])


def regressions(db: Session, call: ToolCall, now: datetime) -> ToolResult:
    since = period_start(call.period, now)
    rows = db.scalars(
        _filtered(select(Ticket), call, since, Ticket.last_seen)
        .where(Ticket.regression_count > 0)
        .order_by(Ticket.regression_count.desc(), Ticket.last_seen.desc(), Ticket.id)
        .limit(MAX_ROWS)
    ).all()
    if not rows:
        return ToolResult(call.name, f"No tickets have regressed{_scope(call)}.")
    lines = [f"Tickets that came back after being resolved{_scope(call)}:"]
    lines += [
        f"- [#{t.id}] {t.title}: reopened {t.regression_count} time(s), now {t.status}"
        for t in rows
    ]
    return ToolResult(call.name, "\n".join(lines), [t.id for t in rows])


def _duration(seconds: float) -> str:
    hours = seconds / 3600
    return f"{hours:.1f} hours" if hours < 48 else f"{hours / 24:.1f} days"


def resolution_time(db: Session, call: ToolCall, now: datetime) -> ToolResult:
    since = period_start(call.period, now)
    seconds = func.extract("epoch", Ticket.resolved_at - Ticket.opened_at)
    count, mean, median = db.execute(
        _filtered(
            select(
                func.count(),
                func.avg(seconds),
                func.percentile_cont(0.5).within_group(seconds),
            ).where(Ticket.resolved_at.is_not(None)),
            call,
            since,
            Ticket.resolved_at,
        )
    ).one()
    if not count:
        return ToolResult(call.name, f"No tickets were resolved{_scope(call)}.")
    answer = (
        f"{count} tickets resolved{_scope(call)}. Mean time to resolve: "
        f"{_duration(float(mean))}; median: {_duration(float(median))}."
    )
    return ToolResult(call.name, answer)


TOOLS: dict[ToolName, Callable[[Session, ToolCall, datetime], ToolResult]] = {
    "top_errors": top_errors,
    "open_tickets": open_tickets,
    "regressions": regressions,
    "resolution_time": resolution_time,
}


def run_tool(db: Session, call: ToolCall, now: datetime | None = None) -> ToolResult:
    return TOOLS[call.name](db, call, now or datetime.now(UTC))
