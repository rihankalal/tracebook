"""Public API: init(), capture_exception(), @track, TracebookHandler, flush().

Every public function here swallows its own errors. Reporting a bug must never cause one.
"""

import atexit
import contextlib
import functools
import inspect
import logging
import os
import sys
import threading
from collections.abc import Callable, Iterable
from types import TracebackType
from typing import Any, TypeVar, overload

from tracebook_client.event import build_exception_event, build_log_event
from tracebook_client.transport import (
    DEFAULT_TIMEOUT,
    MAX_TIMEOUT,
    BackgroundWorker,
    Sender,
    http_sender,
)

logger = logging.getLogger("tracebook_client")

F = TypeVar("F", bound=Callable[..., Any])

# Set on an exception once it has been reported, so a re-raise from @track is not sent twice
# when it reaches sys.excepthook.
_REPORTED_ATTR = "__tracebook_reported__"


class Client:
    def __init__(
        self,
        *,
        send: Sender,
        project_root: str | None,
        environment: str | None,
        context: dict[str, Any] | None,
        sensitive_keys: Iterable[str],
        timeout: float,
        max_queue: int,
    ) -> None:
        self.project_root = project_root
        self.environment = environment
        self.context = dict(context or {})
        self.sensitive_keys = tuple(sensitive_keys)
        self.timeout = timeout
        self.worker = BackgroundWorker(send, max_queue=max_queue)

    def capture_exception(
        self, exc: BaseException, *, handled: bool, context: dict[str, Any] | None = None
    ) -> bool:
        if getattr(exc, _REPORTED_ATTR, False):
            return False
        event = build_exception_event(
            exc,
            project_root=self.project_root,
            environment=self.environment,
            context={**self.context, **(context or {})},
            handled=handled,
            extra_keys=self.sensitive_keys,
        )
        # Some exception types refuse new attributes; then a duplicate report is possible.
        with contextlib.suppress(Exception):
            setattr(exc, _REPORTED_ATTR, True)
        return self.worker.submit(event)

    def capture_log(self, record: logging.LogRecord) -> bool:
        event = build_log_event(
            logger_name=record.name,
            level=record.levelname,
            message=record.getMessage(),
            message_template=str(record.msg),
            pathname=record.pathname,
            function=record.funcName,
            lineno=record.lineno,
            project_root=self.project_root,
            environment=self.environment,
            context=self.context,
            extra_keys=self.sensitive_keys,
        )
        return self.worker.submit(event)


_client: Client | None = None
_hooks_installed = False
_atexit_registered = False
_previous_excepthook = sys.excepthook
_previous_threading_excepthook = threading.excepthook


def init(
    api_url: str | None = None,
    api_key: str | None = None,
    *,
    environment: str | None = None,
    project_root: str | None = None,
    context: dict[str, Any] | None = None,
    sensitive_keys: Iterable[str] = (),
    capture_uncaught: bool = True,
    timeout: float = DEFAULT_TIMEOUT,
    max_queue: int = 100,
    transport: Sender | None = None,
) -> bool:
    """Start reporting to Tracebook. Returns True if reporting is active.

    ``api_url`` and ``api_key`` fall back to the TRACEBOOK_URL and TRACEBOOK_API_KEY
    environment variables. If neither is set, the client stays disabled and every other call
    is a no-op, so the same code runs with or without Tracebook.

    ``project_root`` decides which frames count as your code and makes their paths relative,
    so fingerprints do not depend on where the project is checked out. It defaults to
    TRACEBOOK_PROJECT_ROOT, then the current working directory.

    ``transport`` replaces the HTTP sender (used by tests).
    """
    global _client
    try:
        api_url = api_url or os.environ.get("TRACEBOOK_URL")
        api_key = api_key or os.environ.get("TRACEBOOK_API_KEY")
        timeout = min(max(timeout, 0.1), MAX_TIMEOUT)
        if transport is None:
            if not api_url or not api_key:
                logger.warning("Tracebook is disabled: no api_url/api_key given")
                _client = None
                return False
            transport = http_sender(api_url, api_key, timeout)
        root = project_root or os.environ.get("TRACEBOOK_PROJECT_ROOT") or os.getcwd()
        _client = Client(
            send=transport,
            project_root=os.path.abspath(root),
            environment=environment or os.environ.get("TRACEBOOK_ENVIRONMENT"),
            context=context,
            sensitive_keys=sensitive_keys,
            timeout=timeout,
            max_queue=max_queue,
        )
        if capture_uncaught:
            _install_hooks()
        return True
    except Exception:
        logger.warning("Tracebook init failed; reporting is disabled", exc_info=True)
        _client = None
        return False


def is_enabled() -> bool:
    return _client is not None


def capture_exception(
    exc: BaseException | None = None, *, context: dict[str, Any] | None = None
) -> bool:
    """Report a handled exception. With no argument, reports the one being handled now."""
    try:
        if _client is None:
            return False
        if exc is None:
            exc = sys.exc_info()[1]
            if exc is None:
                return False
        return _client.capture_exception(exc, handled=True, context=context)
    except Exception:
        logger.debug("capture_exception failed", exc_info=True)
        return False


def flush(timeout: float | None = None) -> bool:
    """Wait (at most ``timeout`` seconds, default the client timeout) for queued events."""
    try:
        if _client is None:
            return True
        return _client.worker.flush(_client.timeout if timeout is None else timeout)
    except Exception:
        return False


def shutdown() -> None:
    """Flush and disable the client. Restores the previous exception hooks."""
    global _client, _hooks_installed
    try:
        flush()
    finally:
        _client = None
        if _hooks_installed:
            sys.excepthook = _previous_excepthook
            threading.excepthook = _previous_threading_excepthook
            _hooks_installed = False


@overload
def track(func: F) -> F: ...
@overload
def track(*, context: dict[str, Any] | None = None) -> Callable[[F], F]: ...


def track(func: Callable[..., Any] | None = None, *, context: dict[str, Any] | None = None):
    """Report any exception raised by the decorated function, then re-raise it.

    Works on plain and async functions, as ``@track`` or ``@track(context={...})``.
    """

    def decorate(fn: Callable[..., Any]) -> Callable[..., Any]:
        extra = {"function": getattr(fn, "__qualname__", repr(fn)), **(context or {})}

        if inspect.iscoroutinefunction(fn):

            @functools.wraps(fn)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                try:
                    return await fn(*args, **kwargs)
                except Exception as exc:
                    capture_exception(exc, context=extra)
                    raise

            return async_wrapper

        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            try:
                return fn(*args, **kwargs)
            except Exception as exc:
                capture_exception(exc, context=extra)
                raise

        return wrapper

    if func is not None:
        return decorate(func)
    return decorate


class TracebookHandler(logging.Handler):
    """Send ERROR and CRITICAL log records to Tracebook.

    A record with exception info (``logger.exception(...)``) is reported as that exception.
    A plain ``logger.error("...")`` is reported as a log event.
    """

    _local = threading.local()

    def __init__(self, level: int = logging.ERROR) -> None:
        super().__init__(level=max(level, logging.ERROR))

    def emit(self, record: logging.LogRecord) -> None:
        # Never report our own log lines, and never recurse.
        if record.name.startswith("tracebook_client") or getattr(self._local, "busy", False):
            return
        self._local.busy = True
        try:
            if _client is None:
                return
            if record.exc_info and record.exc_info[1] is not None:
                _client.capture_exception(
                    record.exc_info[1],
                    handled=True,
                    context={"logger": record.name, "log_message": record.getMessage()},
                )
            else:
                _client.capture_log(record)
        except Exception:
            logger.debug("TracebookHandler.emit failed", exc_info=True)
        finally:
            self._local.busy = False


def _excepthook(
    exc_type: type[BaseException], exc: BaseException, tb: TracebackType | None
) -> None:
    try:
        if _client is not None and not issubclass(exc_type, KeyboardInterrupt):
            if exc.__traceback__ is None and tb is not None:
                exc = exc.with_traceback(tb)
            _client.capture_exception(exc, handled=False)
    except Exception:  # noqa: S110 - never interfere with the normal crash output
        pass
    _previous_excepthook(exc_type, exc, tb)


def _threading_excepthook(args: threading.ExceptHookArgs) -> None:
    try:
        if (
            _client is not None
            and args.exc_value is not None
            and not issubclass(args.exc_type, KeyboardInterrupt | SystemExit)
        ):
            thread = args.thread.name if args.thread is not None else None
            _client.capture_exception(args.exc_value, handled=False, context={"thread": thread})
    except Exception:  # noqa: S110
        pass
    _previous_threading_excepthook(args)


def _flush_at_exit() -> None:
    # Uncaught exceptions are reported just before the interpreter exits; give the worker a
    # bounded moment to deliver them.
    flush()


def _install_hooks() -> None:
    global _hooks_installed, _atexit_registered
    global _previous_excepthook, _previous_threading_excepthook
    if _hooks_installed:
        return
    _previous_excepthook = sys.excepthook
    _previous_threading_excepthook = threading.excepthook
    sys.excepthook = _excepthook
    threading.excepthook = _threading_excepthook
    _hooks_installed = True
    if not _atexit_registered:
        atexit.register(_flush_at_exit)
        _atexit_registered = True
