"""Dashboard tests run the real Streamlit pages with the API client replaced by canned data."""

import sys
from pathlib import Path

import pytest

UI_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(UI_DIR))

import api  # noqa: E402

NOW = "2026-12-06T10:00:00Z"
TICKET = {
    "id": 7,
    "project_id": 1,
    "fingerprint": "abcdef0123456789",
    "title": "KeyError: 'region'",
    "exception_type": "KeyError",
    "status": "new",
    "severity": "medium",
    "opened_at": NOW,
    "resolved_at": None,
    "first_seen": NOW,
    "last_seen": NOW,
    "occurrence_count": 3,
    "regression_count": 1,
}


class FakeApi:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def health(self):
        return {"status": "ok", "database": "ok", "version": "test"}

    def projects(self):
        return [{"id": 1, "name": "web-api", "created_at": NOW}]

    def overview(self, project_id, days):
        return {
            "status": {"new": 1, "investigating": 0, "resolved": 2, "closed": 0, "open": 1},
            "time_to_resolve": {
                "resolved_tickets": 2,
                "mean_seconds": 7200,
                "median_seconds": 3600,
            },
            "projects": [
                {
                    "project_id": 1,
                    "name": "web-api",
                    "tickets": 3,
                    "open": 1,
                    "regressed": 1,
                    "occurrences": 5,
                    "mean_time_to_resolve_seconds": None,
                    "last_seen": NOW,
                }
            ],
            "top_recurring": [TICKET | {"project_name": "web-api"}],
            "errors_per_day": [
                {"day": "2026-12-05", "occurrences": 2, "new_tickets": 1},
                {"day": "2026-12-06", "occurrences": 3, "new_tickets": 0},
            ],
        }

    def insights(self, project_id, days):
        return {
            "regressions": {"tickets": 1, "reopens": 1, "top": [TICKET]},
            "busiest_hours": [{"hour": h, "occurrences": h % 3} for h in range(24)],
            "categories": [{"category": "KeyError", "tickets": 2, "occurrences": 4}],
            "severity": {"medium": 3},
            "chat": {
                "questions": 2,
                "with_feedback": 1,
                "thumbs_up": 1,
                "thumbs_down": 0,
                "feedback_rate": 0.5,
                "positive_rate": 1.0,
                "history_answers": 1,
            },
        }

    def tickets(self, **filters):
        self.calls.append(("tickets", filters))
        return {"items": [TICKET], "total": 1, "limit": 50, "offset": 0}

    def ticket(self, ticket_id):
        return TICKET | {
            "project_name": "web-api",
            "time_to_resolve_seconds": None,
            "resolution": None,
            "occurrences": [
                {
                    "id": 1,
                    "occurred_at": NOW,
                    "message": "'region'",
                    "stack_trace": "Traceback...\nKeyError: 'region'",
                    "environment": "production",
                    "context": {},
                }
            ],
            "events": [
                {
                    "id": 1,
                    "event_type": "created",
                    "old_value": None,
                    "new_value": "new",
                    "note": None,
                    "created_at": NOW,
                }
            ],
        }

    def similar(self, ticket_id, include_weak=False):
        return {"match": False, "threshold": 0.35, "message": "No good match.", "items": []}

    def update_ticket(self, ticket_id, **changes):
        self.calls.append(("update", ticket_id, changes))
        return {}

    def resolve(self, *args):
        self.calls.append(("resolve", *args))
        return {}

    def chat(self, question, project_id):
        self.calls.append(("chat", question))
        return {
            "id": 11,
            "mode": "history",
            "label": "From your ticket history",
            "answer": "Fixed by adding REGION [#7].",
            "cited_ticket_ids": [7],
            "sources": [
                {
                    "id": 7,
                    "title": "KeyError: 'region'",
                    "status": "resolved",
                    "url": "/api/v1/tickets/7",
                    "confidence": 0.8,
                    "cited": True,
                }
            ],
            "tool": None,
            "llm_used": True,
        }

    def feedback(self, chat_id, rating):
        self.calls.append(("feedback", chat_id, rating))
        return {}


@pytest.fixture
def fake_api(monkeypatch) -> FakeApi:
    fake = FakeApi()
    for name in (
        "health",
        "projects",
        "overview",
        "insights",
        "tickets",
        "ticket",
        "similar",
        "update_ticket",
        "resolve",
        "chat",
        "feedback",
    ):
        monkeypatch.setattr(api, name, getattr(fake, name))
    return fake
