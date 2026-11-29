"""Shared route dependencies: admin token and project API key checks."""

from typing import Annotated

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.security import parse_prefix, tokens_match, verify_api_key
from app.db.models import Project
from app.db.session import DbSession


def require_admin_token(
    settings: Annotated[Settings, Depends(get_settings)],
    x_admin_token: Annotated[str | None, Header()] = None,
) -> None:
    """Guard project registration when ADMIN_TOKEN is configured."""
    if settings.admin_token is None:
        return
    expected = settings.admin_token.get_secret_value()
    if not expected:
        return
    if x_admin_token is None or not tokens_match(x_admin_token, expected):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or missing admin token")


def authenticate_project(db: Session, api_key: str) -> Project | None:
    """Return the project that owns this key, or None.

    The row is found by the key's non-secret prefix, then the full key's hash is compared
    in constant time.
    """
    prefix = parse_prefix(api_key)
    if prefix is None:
        return None
    project = db.scalar(select(Project).where(Project.api_key_prefix == prefix))
    if project is None or not verify_api_key(api_key, project.api_key_hash):
        return None
    return project


def get_current_project(
    db: DbSession,
    x_api_key: Annotated[str | None, Header()] = None,
) -> Project:
    """Dependency for routes that need the X-API-Key header (ingest, from phase 2)."""
    project = authenticate_project(db, x_api_key) if x_api_key else None
    if project is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Invalid or missing API key",
            headers={"WWW-Authenticate": "X-API-Key"},
        )
    return project
