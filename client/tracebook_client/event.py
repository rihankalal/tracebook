"""Turn an exception (or an ERROR log record) into the JSON payload sent to /api/v1/ingest.

The client only describes what happened. The fingerprint that decides "same bug or new bug"
is computed on the server from ``exception_type`` and ``frames``, so the algorithm can improve
without touching installed clients.
"""

import linecache
import os
import platform
import sys
import sysconfig
import traceback
from collections.abc import Iterable
from datetime import UTC, datetime
from types import TracebackType
from typing import Any

from tracebook_client.scrubber import scrub, scrub_text

MAX_FRAMES = 50
MAX_MESSAGE_CHARS = 4_000
MAX_STACK_TRACE_CHARS = 32_000
MAX_CONTEXT_VALUE_CHARS = 1_000

_CLIENT_DIR = os.path.dirname(os.path.abspath(__file__))
_LIBRARY_DIRS = tuple(
    os.path.normcase(os.path.abspath(path))
    for name in ("stdlib", "platstdlib")
    if (path := sysconfig.get_paths().get(name))
)
_THIRD_PARTY_MARKERS = ("site-packages", "dist-packages")


def _is_under(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([path, root]) == root
    except ValueError:  # different drives on Windows
        return False


def classify_path(filename: str, project_root: str | None) -> tuple[str, bool]:
    """Return (display path, in_app) for a frame's file.

    In-app paths are made relative to the project root, so fingerprints do not depend on where
    the project is checked out. Third-party paths are cut down to the part after site-packages.
    """
    if filename.startswith("<") and filename.endswith(">"):
        return filename, False  # <frozen ...>, <string>, <stdin>

    abs_path = os.path.normcase(os.path.abspath(filename))
    parts = abs_path.replace("\\", "/").split("/")
    for marker in _THIRD_PARTY_MARKERS:
        if marker in parts:
            index = len(parts) - 1 - parts[::-1].index(marker)
            return "/".join(parts[index + 1 :]), False
    if _is_under(abs_path, os.path.normcase(_CLIENT_DIR)):
        return "tracebook_client/" + os.path.basename(abs_path), False
    for lib in _LIBRARY_DIRS:
        if _is_under(abs_path, lib):
            return os.path.relpath(abs_path, lib).replace("\\", "/"), False

    if project_root:
        root = os.path.normcase(os.path.abspath(project_root))
        if _is_under(abs_path, root):
            return os.path.relpath(abs_path, root).replace("\\", "/"), True
    return abs_path.replace("\\", "/"), True


def exception_type_name(exc_type: type[BaseException]) -> str:
    module = exc_type.__module__
    if module in ("builtins", "__main__", None):
        return exc_type.__qualname__
    return f"{module}.{exc_type.__qualname__}"


def _frame_dict(
    filename: str, function: str, lineno: int | None, project_root: str | None
) -> dict[str, Any]:
    path, in_app = classify_path(filename, project_root)
    context_line = linecache.getline(filename, lineno).strip() if lineno else ""
    return {
        "filename": path,
        "function": function,
        "lineno": lineno,
        "in_app": in_app,
        "context_line": scrub_text(context_line)[:500] or None,
    }


def frames_from_traceback(
    tb: TracebackType | None, project_root: str | None
) -> list[dict[str, Any]]:
    """Frames oldest first, innermost (where the error was raised) last."""
    summary = traceback.extract_tb(tb)
    frames = [_frame_dict(f.filename, f.name, f.lineno, project_root) for f in summary]
    return frames[-MAX_FRAMES:]


def _truncate(text: str, limit: int, keep: str = "head") -> str:
    if len(text) <= limit:
        return text
    marker = "\n... [truncated] ...\n"
    if keep == "tail":
        return marker + text[-(limit - len(marker)) :]
    return text[: limit - len(marker)] + marker


def _jsonable(value: Any, depth: int = 0) -> Any:
    """Best-effort conversion of user context into JSON-safe values."""
    if depth > 5:
        return "[TRUNCATED]"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return _truncate(value, MAX_CONTEXT_VALUE_CHARS)
    if isinstance(value, dict):
        return {str(k)[:200]: _jsonable(v, depth + 1) for k, v in list(value.items())[:100]}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(v, depth + 1) for v in list(value)[:100]]
    try:
        text = repr(value)
    except Exception:
        text = f"<unrepresentable {type(value).__name__}>"
    return _truncate(text, MAX_CONTEXT_VALUE_CHARS)


def runtime_context() -> dict[str, str]:
    from tracebook_client import __version__

    return {
        "python": platform.python_version(),
        "platform": sys.platform,
        "client": f"tracebook-client/{__version__}",
    }


def build_exception_event(
    exc: BaseException,
    *,
    project_root: str | None,
    environment: str | None,
    context: dict[str, Any] | None,
    handled: bool,
    extra_keys: Iterable[str] = (),
) -> dict[str, Any]:
    tb = exc.__traceback__
    stack_trace = "".join(traceback.format_exception(type(exc), exc, tb))
    message = str(exc)
    return {
        "kind": "exception",
        "exception_type": exception_type_name(type(exc)),
        "message": scrub_text(_truncate(message, MAX_MESSAGE_CHARS)),
        "stack_trace": scrub_text(_truncate(stack_trace, MAX_STACK_TRACE_CHARS, keep="tail")),
        "frames": frames_from_traceback(tb, project_root),
        "occurred_at": datetime.now(UTC).isoformat(),
        "environment": environment,
        "handled": handled,
        "level": "error",
        "context": scrub(_jsonable({**runtime_context(), **(context or {})}), extra_keys),
    }


def build_log_event(
    *,
    logger_name: str,
    level: str,
    message: str,
    message_template: str,
    pathname: str,
    function: str,
    lineno: int,
    project_root: str | None,
    environment: str | None,
    context: dict[str, Any] | None,
    extra_keys: Iterable[str] = (),
) -> dict[str, Any]:
    """An ERROR log record without an exception attached.

    The server fingerprints these by the call site plus the message *template* (the format
    string before arguments are filled in), so ``log.error("user %s failed", uid)`` is one
    ticket no matter which user it was.
    """
    frame = _frame_dict(pathname, function, lineno, project_root)
    stack_trace = f'  File "{frame["filename"]}", line {lineno}, in {function}\n{level}: {message}'
    return {
        "kind": "log",
        "exception_type": f"log.{level}",
        "message": scrub_text(_truncate(message, MAX_MESSAGE_CHARS)),
        "message_template": scrub_text(_truncate(message_template, MAX_MESSAGE_CHARS)),
        "stack_trace": scrub_text(stack_trace),
        "frames": [frame],
        "occurred_at": datetime.now(UTC).isoformat(),
        "environment": environment,
        "handled": True,
        "level": level.lower(),
        "context": scrub(
            _jsonable({**runtime_context(), "logger": logger_name, **(context or {})}),
            extra_keys,
        ),
    }
