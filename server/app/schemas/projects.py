from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200, examples=["my-flask-app"])


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    created_at: datetime


class ProjectCreated(ProjectOut):
    api_key: str = Field(
        description="Shown once. Only its hash is stored, so it cannot be recovered later."
    )
