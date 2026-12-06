"""Aggregate queries for the dashboard: GET /stats/overview and GET /stats/insights.

Everything is computed in Postgres with fixed, parameterised queries; the dashboard only draws
the result. Days and hours are in UTC.

Two caveats the numbers carry, by design of ingest:

- ``occurrence_count`` on a ticket counts every report. The occurrences table keeps only the
  newest 50 per ticket and drops repeats within one second, so per-day and per-hour charts
  (which need timestamps) count *stored* occurrences and undercount very noisy bugs.
- Mean time to resolve is ``resolved_at - opened_at`` of tickets that are Resolved or Closed
  now. A ticket that regressed and is open again has no resolved_at and is left out.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import Date, Integer, cast, func, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.db.models import ChatLog, ChatMode, Occurrence, Project, Ticket, TicketStatus

OPEN_STATUSES = (TicketStatus.NEW.value, TicketStatus.INVESTIGATING.value)
TOP_N = 10


@dataclass(frozen=True)
class Window:
    """The period the time-based parts of a report cover: ``days`` days up to ``now``."""

    now: datetime
    days: int

    @property
    def start(self) -> datetime:
        today = self.now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        return today - timedelta(days=self.days - 1)


def _project_filter(column: Any, project_id: int | None) -> list[ColumnElement[bool]]:
    return [] if project_id is None else [column == project_id]


def _utc(column: Any) -> Any:
    return func.timezone("UTC", column)


def _resolve_seconds() -> Any:
    return func.extract("epoch", Ticket.resolved_at - Ticket.opened_at)


def status_counts(db: Session, project_id: int | None) -> dict[str, int]:
    rows = db.execute(
        select(Ticket.status, func.count())
        .where(*_project_filter(Ticket.project_id, project_id))
        .group_by(Ticket.status)
    ).tuples()
    counts = {status.value: 0 for status in TicketStatus}
    counts.update(dict(rows.all()))
    return counts


def resolution_time(db: Session, project_id: int | None) -> tuple[int, float | None, float | None]:
    """(tickets resolved, mean seconds, median seconds)."""
    seconds = _resolve_seconds()
    count, mean, median = db.execute(
        select(func.count(), func.avg(seconds), func.percentile_cont(0.5).within_group(seconds))
        .where(Ticket.resolved_at.is_not(None))
        .where(*_project_filter(Ticket.project_id, project_id))
    ).one()
    return (
        int(count),
        None if mean is None else float(mean),
        (None if median is None else float(median)),
    )


def project_rows(db: Session, project_id: int | None) -> list[dict[str, Any]]:
    is_open = Ticket.status.in_(OPEN_STATUSES)
    seconds = _resolve_seconds()
    query = (
        select(
            Project.id,
            Project.name,
            func.count(Ticket.id),
            func.count(Ticket.id).filter(is_open),
            func.count(Ticket.id).filter(Ticket.regression_count > 0),
            func.coalesce(func.sum(Ticket.occurrence_count), 0),
            func.avg(seconds).filter(Ticket.resolved_at.is_not(None)),
            func.max(Ticket.last_seen),
        )
        .outerjoin(Ticket, Ticket.project_id == Project.id)
        .where(*_project_filter(Project.id, project_id))
        .group_by(Project.id, Project.name)
        .order_by(func.count(Ticket.id).filter(is_open).desc(), Project.name)
    )
    return [
        {
            "project_id": pid,
            "name": name,
            "tickets": int(total),
            "open": int(open_),
            "regressed": int(regressed),
            "occurrences": int(occurrences),
            "mean_time_to_resolve_seconds": None if mttr is None else float(mttr),
            "last_seen": last_seen,
        }
        for pid, name, total, open_, regressed, occurrences, mttr, last_seen in db.execute(query)
    ]


def top_recurring(db: Session, project_id: int | None, limit: int = TOP_N) -> list[dict[str, Any]]:
    rows = db.execute(
        select(Ticket, Project.name)
        .join(Project, Project.id == Ticket.project_id)
        .where(*_project_filter(Ticket.project_id, project_id))
        .order_by(Ticket.occurrence_count.desc(), Ticket.last_seen.desc(), Ticket.id)
        .limit(limit)
    ).tuples()
    return [
        {
            "id": t.id,
            "project_id": t.project_id,
            "project_name": name,
            "title": t.title,
            "exception_type": t.exception_type,
            "status": t.status,
            "severity": t.severity,
            "occurrence_count": t.occurrence_count,
            "regression_count": t.regression_count,
            "last_seen": t.last_seen,
        }
        for t, name in rows.all()
    ]


def errors_per_day(db: Session, project_id: int | None, window: Window) -> list[dict[str, Any]]:
    """Stored occurrences and newly opened tickets per UTC day, with empty days filled in."""
    day = cast(_utc(Occurrence.occurred_at), Date)
    occurrences = dict(
        db.execute(
            select(day, func.count())
            .join(Ticket, Ticket.id == Occurrence.ticket_id)
            .where(Occurrence.occurred_at >= window.start, Occurrence.occurred_at <= window.now)
            .where(*_project_filter(Ticket.project_id, project_id))
            .group_by(day)
        )
        .tuples()
        .all()
    )
    opened_day = cast(_utc(Ticket.first_seen), Date)
    opened = dict(
        db.execute(
            select(opened_day, func.count())
            .where(Ticket.first_seen >= window.start, Ticket.first_seen <= window.now)
            .where(*_project_filter(Ticket.project_id, project_id))
            .group_by(opened_day)
        )
        .tuples()
        .all()
    )
    first: date = window.start.date()
    return [
        {
            "day": first + timedelta(days=i),
            "occurrences": int(occurrences.get(first + timedelta(days=i), 0)),
            "new_tickets": int(opened.get(first + timedelta(days=i), 0)),
        }
        for i in range(window.days)
    ]


def busiest_hours(db: Session, project_id: int | None, window: Window) -> list[dict[str, int]]:
    hour = cast(func.extract("hour", _utc(Occurrence.occurred_at)), Integer)
    counts = dict(
        db.execute(
            select(hour, func.count())
            .join(Ticket, Ticket.id == Occurrence.ticket_id)
            .where(Occurrence.occurred_at >= window.start, Occurrence.occurred_at <= window.now)
            .where(*_project_filter(Ticket.project_id, project_id))
            .group_by(hour)
        )
        .tuples()
        .all()
    )
    return [{"hour": h, "occurrences": int(counts.get(h, 0))} for h in range(24)]


def category(exception_type: str) -> str:
    """``requests.exceptions.ConnectionError`` and ``ConnectionError`` share a category."""
    return exception_type.strip().rsplit(".", 1)[-1] or exception_type


def categories(db: Session, project_id: int | None, limit: int = TOP_N) -> list[dict[str, Any]]:
    rows = db.execute(
        select(Ticket.exception_type, func.count(), func.sum(Ticket.occurrence_count))
        .where(*_project_filter(Ticket.project_id, project_id))
        .group_by(Ticket.exception_type)
    ).tuples()
    merged: dict[str, dict[str, int]] = {}
    for exception_type, tickets, occurrences in rows.all():
        entry = merged.setdefault(category(exception_type), {"tickets": 0, "occurrences": 0})
        entry["tickets"] += int(tickets)
        entry["occurrences"] += int(occurrences or 0)
    ordered = sorted(merged.items(), key=lambda kv: (-kv[1]["tickets"], -kv[1]["occurrences"]))
    return [{"category": name, **counts} for name, counts in ordered[:limit]]


def severity_counts(db: Session, project_id: int | None) -> dict[str, int]:
    rows = db.execute(
        select(Ticket.severity, func.count())
        .where(*_project_filter(Ticket.project_id, project_id))
        .group_by(Ticket.severity)
    ).tuples()
    return dict(rows.all())


def regressions(db: Session, project_id: int | None, limit: int = TOP_N) -> dict[str, Any]:
    filters = [Ticket.regression_count > 0, *_project_filter(Ticket.project_id, project_id)]
    tickets, reopens = db.execute(
        select(func.count(), func.coalesce(func.sum(Ticket.regression_count), 0)).where(*filters)
    ).one()
    top = db.scalars(
        select(Ticket)
        .where(*filters)
        .order_by(Ticket.regression_count.desc(), Ticket.last_seen.desc(), Ticket.id)
        .limit(limit)
    ).all()
    return {
        "tickets": int(tickets),
        "reopens": int(reopens),
        "top": [
            {
                "id": t.id,
                "title": t.title,
                "status": t.status,
                "regression_count": t.regression_count,
                "last_seen": t.last_seen,
            }
            for t in top
        ],
    }


def chat_feedback(db: Session, window: Window) -> dict[str, Any]:
    """Chat logs are not tied to a project, so this part ignores the project filter."""
    in_window = [ChatLog.created_at >= window.start, ChatLog.created_at <= window.now]
    questions, with_feedback, up, history = db.execute(
        select(
            func.count(),
            func.count(ChatLog.feedback),
            func.count().filter(ChatLog.feedback == 1),
            func.count().filter(ChatLog.mode == ChatMode.HISTORY.value),
        ).where(*in_window)
    ).one()
    questions, with_feedback, up = int(questions), int(with_feedback), int(up)
    return {
        "questions": questions,
        "with_feedback": with_feedback,
        "thumbs_up": up,
        "thumbs_down": with_feedback - up,
        "feedback_rate": with_feedback / questions if questions else None,
        "positive_rate": up / with_feedback if with_feedback else None,
        "history_answers": int(history),
    }
