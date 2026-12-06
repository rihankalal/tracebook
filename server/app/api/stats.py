from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.deps import require_admin_token
from app.db.models import Project
from app.db.session import DbSession
from app.schemas.common import ErrorResponse
from app.schemas.stats import (
    ChatFeedback,
    Insights,
    Overview,
    RegressionStats,
    ResolutionTime,
    StatusCounts,
)
from app.services import stats

router = APIRouter(
    prefix="/stats",
    tags=["stats"],
    dependencies=[Depends(require_admin_token)],
    responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)

ProjectFilter = Annotated[int | None, Query(description="Only this project (default: all)")]
Days = Annotated[int, Query(ge=1, le=365, description="Days covered by the time series")]


def _check_project(db: DbSession, project_id: int | None) -> None:
    if project_id is not None and db.get(Project, project_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Project {project_id} not found")


@router.get("/overview", response_model=Overview)
def overview(db: DbSession, project_id: ProjectFilter = None, days: Days = 30) -> Overview:
    """Open count, mean time to resolve, top recurring errors and errors per day, per project."""
    _check_project(db, project_id)
    window = stats.Window(datetime.now(UTC), days)
    counts = stats.status_counts(db, project_id)
    resolved, mean, median = stats.resolution_time(db, project_id)
    return Overview(
        generated_at=window.now,
        project_id=project_id,
        days=days,
        status=StatusCounts(**counts, open=counts["new"] + counts["investigating"]),
        time_to_resolve=ResolutionTime(
            resolved_tickets=resolved, mean_seconds=mean, median_seconds=median
        ),
        projects=stats.project_rows(db, project_id),
        top_recurring=stats.top_recurring(db, project_id),
        errors_per_day=stats.errors_per_day(db, project_id, window),
    )


@router.get("/insights", response_model=Insights)
def insights(db: DbSession, project_id: ProjectFilter = None, days: Days = 30) -> Insights:
    """Regressions, busiest hours, error categories and chat feedback rate."""
    _check_project(db, project_id)
    window = stats.Window(datetime.now(UTC), days)
    return Insights(
        generated_at=window.now,
        project_id=project_id,
        days=days,
        regressions=RegressionStats(**stats.regressions(db, project_id)),
        busiest_hours=stats.busiest_hours(db, project_id, window),
        categories=stats.categories(db, project_id),
        severity=stats.severity_counts(db, project_id),
        chat=ChatFeedback(**stats.chat_feedback(db, window)),
    )
