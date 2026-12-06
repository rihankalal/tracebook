import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import authenticate_project
from app.core.config import get_settings
from app.db.models import Project


def test_create_project_returns_key_and_stores_only_hash(client: TestClient, db: Session) -> None:
    response = client.post("/api/v1/projects", json={"name": "demo"})
    assert response.status_code == 201
    body = response.json()
    assert body["name"] == "demo"
    api_key = body["api_key"]
    assert api_key.startswith("tb_")

    project = db.scalar(select(Project).where(Project.id == body["id"]))
    assert project is not None
    assert project.api_key_hash != api_key
    assert api_key not in project.api_key_hash
    assert len(project.api_key_hash) == 64


def test_issued_key_authenticates_its_project(client: TestClient, db: Session) -> None:
    first = client.post("/api/v1/projects", json={"name": "one"}).json()
    second = client.post("/api/v1/projects", json={"name": "two"}).json()

    assert authenticate_project(db, first["api_key"]).id == first["id"]
    assert authenticate_project(db, second["api_key"]).id == second["id"]


@pytest.mark.parametrize(
    "transform",
    [
        lambda k: k + "x",  # right prefix, wrong secret
        lambda k: k[:-1] + ("A" if k[-1] != "A" else "B"),
        lambda k: "tb_00000000_" + k.split("_", 2)[2],  # unknown prefix
        lambda k: "not-a-key",
        lambda k: "",
    ],
)
def test_wrong_keys_are_rejected(client: TestClient, db: Session, transform) -> None:
    key = client.post("/api/v1/projects", json={"name": "demo"}).json()["api_key"]
    assert authenticate_project(db, transform(key)) is None


def test_duplicate_name_conflicts(client: TestClient) -> None:
    assert client.post("/api/v1/projects", json={"name": "dup"}).status_code == 201
    response = client.post("/api/v1/projects", json={"name": "dup"})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conflict"


def test_validation_errors_use_the_common_format(client: TestClient) -> None:
    response = client.post("/api/v1/projects", json={"name": ""})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert error["details"][0]["loc"] == ["body", "name"]


def test_admin_token_guards_registration(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ADMIN_TOKEN", "s3cret")
    get_settings.cache_clear()

    assert client.post("/api/v1/projects", json={"name": "a"}).status_code == 401
    wrong = client.post("/api/v1/projects", json={"name": "a"}, headers={"X-Admin-Token": "no"})
    assert wrong.status_code == 401
    ok = client.post("/api/v1/projects", json={"name": "a"}, headers={"X-Admin-Token": "s3cret"})
    assert ok.status_code == 201


def test_list_projects_never_returns_keys(client):
    client.post("/api/v1/projects", json={"name": "zeta"})
    client.post("/api/v1/projects", json={"name": "alpha"})
    body = client.get("/api/v1/projects").json()
    assert [p["name"] for p in body] == ["alpha", "zeta"]
    assert all(set(p) == {"id", "name", "created_at"} for p in body)
