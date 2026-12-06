"""Background delivery.

Events go into a bounded in-memory queue and a daemon thread posts them, so the code being
monitored never waits on the network. When the queue is full, new events are dropped. When
Tracebook is down, failures are logged locally (rate-limited) and the event is discarded.
"""

import http.client
import json
import logging
import queue
import threading
import time
import urllib.error
import urllib.parse
from collections.abc import Callable
from typing import Any

logger = logging.getLogger("tracebook_client")

# The spec requires the client to give up in under two seconds.
MAX_TIMEOUT = 1.9
DEFAULT_TIMEOUT = 1.5
WARN_INTERVAL_SECONDS = 60.0

Sender = Callable[[dict[str, Any]], None]


def http_sender(api_url: str, api_key: str, timeout: float) -> Sender:
    """Return a function that POSTs one event to ``{api_url}/api/v1/ingest``.

    The connection is kept open and reused, so a burst of events pays for one TCP connect, not
    one each. That matters on Windows, where ``localhost`` resolves to IPv6 first and a refused
    IPv6 connect costs about a second before the IPv4 fallback. Only the worker thread calls
    the returned function, so the connection is never shared between threads.
    """
    from tracebook_client import __version__

    url = api_url.rstrip("/") + "/api/v1/ingest"
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"api_url must start with http:// or https://, got {api_url!r}")
    connection_class = (
        http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    )
    path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
    headers = {
        "Content-Type": "application/json",
        "X-API-Key": api_key,
        "User-Agent": f"tracebook-client/{__version__}",
    }
    state: dict[str, http.client.HTTPConnection | None] = {"conn": None}

    def post(body: bytes) -> tuple[int, str, bytes]:
        conn = state["conn"]
        if conn is None:
            conn = connection_class(parsed.hostname, parsed.port, timeout=timeout)
            state["conn"] = conn
        try:
            conn.request("POST", path, body=body, headers=headers)
            response = conn.getresponse()
            data = response.read()
        except Exception:
            conn.close()
            state["conn"] = None
            raise
        if response.will_close:
            conn.close()
            state["conn"] = None
        return response.status, response.reason, data

    def send(payload: dict[str, Any]) -> None:
        body = json.dumps(payload, default=str).encode("utf-8")
        reused = state["conn"] is not None
        try:
            status, reason, _ = post(body)
        except ConnectionError:  # includes RemoteDisconnected, reset, aborted, broken pipe
            if not reused:
                raise
            # The server closed an idle kept-alive connection; retry once on a fresh one.
            status, reason, _ = post(body)
        if status >= 400:
            raise urllib.error.HTTPError(url, status, reason, None, None)  # type: ignore[arg-type]

    return send


class BackgroundWorker:
    def __init__(self, send: Sender, max_queue: int = 100) -> None:
        self._send = send
        self._queue: queue.Queue[dict[str, Any] | None] = queue.Queue(maxsize=max_queue)
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._last_warning: float | None = None
        self.sent = 0
        self.failed = 0
        self.dropped = 0

    def _ensure_thread(self) -> None:
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(
                    target=self._run, name="tracebook-client", daemon=True
                )
                self._thread.start()

    def submit(self, payload: dict[str, Any]) -> bool:
        """Queue an event without blocking. Returns False if it was dropped."""
        try:
            self._queue.put_nowait(payload)
        except queue.Full:
            self.dropped += 1
            self._warn("Tracebook queue is full; dropping an event")
            return False
        self._ensure_thread()
        return True

    def flush(self, timeout: float = DEFAULT_TIMEOUT) -> bool:
        """Wait up to ``timeout`` seconds for queued events. True if the queue drained."""
        deadline = time.monotonic() + max(0.0, timeout)
        with self._queue.all_tasks_done:
            while self._queue.unfinished_tasks:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._queue.all_tasks_done.wait(remaining)
        return True

    def _run(self) -> None:
        while True:
            payload = self._queue.get()
            try:
                if payload is None:
                    return
                self._send(payload)
                self.sent += 1
            except urllib.error.HTTPError as exc:
                self.failed += 1
                self._warn(f"Tracebook rejected an event: HTTP {exc.code}")
            except Exception as exc:
                self.failed += 1
                self._warn(f"Could not send an event to Tracebook: {exc!r}")
            finally:
                self._queue.task_done()

    def _warn(self, message: str) -> None:
        # One warning a minute at most, so a Tracebook outage does not flood the app's logs.
        now = time.monotonic()
        if self._last_warning is None or now - self._last_warning >= WARN_INTERVAL_SECONDS:
            self._last_warning = now
            logger.warning(message)
        else:
            logger.debug(message)
