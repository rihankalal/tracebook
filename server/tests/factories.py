"""Builders for ingest payloads used across the tests."""

from datetime import UTC, datetime, timedelta
from typing import Any

BASE_TIME = datetime(2026, 11, 1, 12, 0, 0, tzinfo=UTC)


def frame(filename: str, function: str, line: int, code: str | None = None, in_app: bool = True):
    return {
        "filename": filename,
        "function": function,
        "lineno": line,
        "in_app": in_app,
        "context_line": code,
    }


def event(
    exception_type: str = "KeyError",
    message: str = "'region'",
    frames: list[dict] | None = None,
    seconds: float = 0,
    **extra: Any,
) -> dict[str, Any]:
    if frames is None:
        frames = [
            frame("app/main.py", "main", 10, "run()"),
            frame("app/config.py", "get_setting", 5, "return SETTINGS[name]"),
        ]
    payload = {
        "exception_type": exception_type,
        "message": message,
        "stack_trace": f"Traceback (most recent call last):\n...\n{exception_type}: {message}",
        "frames": frames,
        "occurred_at": (BASE_TIME + timedelta(seconds=seconds)).isoformat(),
        "environment": "test",
        "context": {},
    }
    payload.update(extra)
    return payload
