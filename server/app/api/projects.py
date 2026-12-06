from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.deps import require_admin_token
from app.core.security import generate_api_key
from app.db.models import Project
from app.db.session import DbSession
from app.schemas.common import ErrorResponse
from app.schemas.projects import ProjectCreate, ProjectCreated, ProjectOut

router = APIRouter(prefix="/projects", tags=["projects"])


@router.post(
    "",
    response_model=ProjectCreated,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin_token)],
    responses={401: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
)
def create_project(payload: ProjectCreate, db: DbSession) -> ProjectCreated:
    """Register a project and get its API key. The key is returned only in this response."""
    name = payload.name.strip()
    if db.scalar(select(Project.id).where(Project.name == name)) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Project '{name}' already exists")

    key = generate_api_key()
    project = Project(name=name, api_key_prefix=key.prefix, api_key_hash=key.hash)
    db.add(project)
    try:
        db.commit()
    except IntegrityError:
        # Two requests raced to register the same name.
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, f"Project '{name}' already exists") from None
    db.refresh(project)
    return ProjectCreated(
        id=project.id, name=project.name, created_at=project.created_at, api_key=key.key
    )


@router.get(
    "",
    response_model=list[ProjectOut],
    dependencies=[Depends(require_admin_token)],
    responses={401: {"model": ErrorResponse}},
)
def list_projects(db: DbSession) -> list[Project]:
    """All registered projects, by name. API keys are never returned after registration."""
    return list(db.scalars(select(Project).order_by(Project.name)))
