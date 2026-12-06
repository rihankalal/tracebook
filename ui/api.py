"""Thin HTTP client for the Tracebook API. The dashboard holds no logic of its own."""

import os
from typing import Any

import requests

API_URL = os.environ.get("API_URL", "http://localhost:8000").rstrip("/")
PREFIX = "/api/v1"
TIMEOUT_SECONDS = 10
# Chat can wait on the local model; the API itself times the model out after 60 seconds.
CHAT_TIMEOUT_SECONDS = 90


class ApiError(Exception):
    """The API could not be reached or answered with an error."""


def _headers() -> dict[str, str]:
    token = os.environ.get("ADMIN_TOKEN", "")
    return {"X-Admin-Token": token} if token else {}


def _request(method: str, path: str, *, timeout: float = TIMEOUT_SECONDS, **kwargs: Any) -> Any:
    url = f"{API_URL}{PREFIX}{path}"
    try:
        response = requests.request(method, url, headers=_headers(), timeout=timeout, **kwargs)
    except requests.RequestException as exc:
        raise ApiError(f"API unreachable at {API_URL}: {exc}") from exc
    if response.status_code >= 400:
        try:
            message = response.json()["error"]["message"]
        except (ValueError, KeyError, TypeError):
            message = response.text[:300]
        raise ApiError(f"{response.status_code}: {message}")
    return response.json()


def _params(**values: Any) -> dict[str, Any]:
    return {k: v for k, v in values.items() if v not in (None, "", [])}


def health() -> dict[str, Any]:
    return _request("GET", "/health", timeout=3)


def projects() -> list[dict[str, Any]]:
    return _request("GET", "/projects")


def overview(project_id: int | None, days: int) -> dict[str, Any]:
    return _request("GET", "/stats/overview", params=_params(project_id=project_id, days=days))


def insights(project_id: int | None, days: int) -> dict[str, Any]:
    return _request("GET", "/stats/insights", params=_params(project_id=project_id, days=days))


def tickets(**filters: Any) -> dict[str, Any]:
    return _request("GET", "/tickets", params=_params(**filters))


def ticket(ticket_id: int) -> dict[str, Any]:
    return _request("GET", f"/tickets/{ticket_id}")


def similar(ticket_id: int, include_weak: bool = False) -> dict[str, Any]:
    params = {"include_weak": "true"} if include_weak else {}
    return _request("GET", f"/tickets/{ticket_id}/similar", params=params)


def update_ticket(ticket_id: int, **changes: Any) -> dict[str, Any]:
    return _request("PATCH", f"/tickets/{ticket_id}", json=_params(**changes))


def resolve(ticket_id: int, root_cause: str, fix: str, commit_ref: str | None) -> dict[str, Any]:
    body = _params(root_cause=root_cause, fix_description=fix, commit_ref=commit_ref)
    return _request("POST", f"/tickets/{ticket_id}/resolution", json=body)


def chat(question: str, project_id: int | None) -> dict[str, Any]:
    body = _params(question=question, project_id=project_id)
    return _request("POST", "/chat", json=body, timeout=CHAT_TIMEOUT_SECONDS)


def feedback(chat_id: int, rating: str) -> dict[str, Any]:
    return _request("POST", f"/chat/{chat_id}/feedback", json={"rating": rating})
