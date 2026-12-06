from datetime import date, datetime

from pydantic import BaseModel, Field

from app.db.models import Severity, TicketStatus


class StatusCounts(BaseModel):
    new: int
    investigating: int
    resolved: int
    closed: int
    open: int = Field(description="new plus investigating")


class ResolutionTime(BaseModel):
    resolved_tickets: int
    mean_seconds: float | None
    median_seconds: float | None


class ProjectStats(BaseModel):
    project_id: int
    name: str
    tickets: int
    open: int
    regressed: int = Field(description="Tickets that came back after being resolved.")
    occurrences: int = Field(description="Sum of occurrence_count over the project's tickets.")
    mean_time_to_resolve_seconds: float | None
    last_seen: datetime | None


class RecurringTicket(BaseModel):
    id: int
    project_id: int
    project_name: str
    title: str
    exception_type: str
    status: TicketStatus
    severity: Severity
    occurrence_count: int
    regression_count: int
    last_seen: datetime


class DayCount(BaseModel):
    day: date
    occurrences: int = Field(description="Stored occurrences that day (UTC).")
    new_tickets: int = Field(description="Tickets first seen that day (UTC).")


class Overview(BaseModel):
    """GET /stats/overview: what the dashboard's Overview page draws."""

    generated_at: datetime
    project_id: int | None
    days: int
    status: StatusCounts
    time_to_resolve: ResolutionTime
    projects: list[ProjectStats] = Field(description="Most open tickets first.")
    top_recurring: list[RecurringTicket] = Field(description="Top 10 by occurrence count.")
    errors_per_day: list[DayCount]


class HourCount(BaseModel):
    hour: int = Field(ge=0, le=23, description="Hour of day, UTC.")
    occurrences: int


class CategoryCount(BaseModel):
    category: str = Field(description="Exception class name without its module.")
    tickets: int
    occurrences: int


class RegressedTicket(BaseModel):
    id: int
    title: str
    status: TicketStatus
    regression_count: int
    last_seen: datetime


class RegressionStats(BaseModel):
    tickets: int
    reopens: int
    top: list[RegressedTicket]


class ChatFeedback(BaseModel):
    questions: int
    with_feedback: int
    thumbs_up: int
    thumbs_down: int
    feedback_rate: float | None = Field(description="Share of answers that got a thumb.")
    positive_rate: float | None = Field(description="Share of thumbs that were up.")
    history_answers: int = Field(description="Answers grounded in your history.")


class Insights(BaseModel):
    """GET /stats/insights: what the dashboard's Insights page draws."""

    generated_at: datetime
    project_id: int | None
    days: int
    regressions: RegressionStats
    busiest_hours: list[HourCount]
    categories: list[CategoryCount]
    severity: dict[str, int]
    chat: ChatFeedback = Field(description="Across all projects: chat is not per project.")
