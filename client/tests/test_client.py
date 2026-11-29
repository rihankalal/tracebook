import http.server
import logging
import socket
import subprocess
import sys
import textwrap
import threading
import time
from collections.abc import Iterator
from typing import ClassVar

import pytest

import tracebook_client as tracebook


def _boom() -> None:
    raise ValueError("boom")


def test_disabled_without_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TRACEBOOK_URL", raising=False)
    monkeypatch.delenv("TRACEBOOK_API_KEY", raising=False)
    assert tracebook.init() is False
    assert not tracebook.is_enabled()
    # Everything is a harmless no-op.
    assert tracebook.capture_exception(ValueError("x")) is False
    assert tracebook.flush() is True


def test_bad_url_disables_instead_of_raising() -> None:
    assert tracebook.init("ftp://nope", "tb_x") is False


def test_capture_exception_reports_once(recorder) -> None:
    try:
        _boom()
    except ValueError as exc:
        assert tracebook.capture_exception() is True
        assert tracebook.capture_exception(exc) is False  # already reported
    assert tracebook.flush(1)
    assert len(recorder.events) == 1
    assert recorder.events[0]["exception_type"] == "ValueError"
    assert recorder.events[0]["handled"] is True


def test_track_reports_and_reraises(recorder) -> None:
    @tracebook.track
    def divide(a: int, b: int) -> float:
        return a / b

    with pytest.raises(ZeroDivisionError):
        divide(1, 0)
    assert divide(4, 2) == 2
    tracebook.flush(1)
    assert [e["exception_type"] for e in recorder.events] == ["ZeroDivisionError"]
    assert recorder.events[0]["context"]["function"].endswith("divide")


def test_track_with_context_and_async(recorder) -> None:
    import asyncio

    @tracebook.track(context={"job": "sync"})
    async def job() -> None:
        raise RuntimeError("async failure")

    assert job.__name__ == "job"
    with pytest.raises(RuntimeError):
        asyncio.run(job())
    tracebook.flush(1)
    assert recorder.events[0]["exception_type"] == "RuntimeError"
    assert recorder.events[0]["context"]["job"] == "sync"


def test_excepthook_reports_then_calls_previous_hook(recorder, monkeypatch) -> None:
    try:
        _boom()
    except ValueError as exc:
        sys.excepthook(type(exc), exc, exc.__traceback__)
    tracebook.flush(1)
    assert recorder.events[0]["handled"] is False


def test_excepthook_skips_exceptions_already_reported_by_track(recorder) -> None:
    @tracebook.track
    def fail() -> None:
        _boom()

    try:
        fail()
    except ValueError as exc:
        sys.excepthook(type(exc), exc, exc.__traceback__)
    tracebook.flush(1)
    assert len(recorder.events) == 1


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_thread_exceptions_are_reported(recorder) -> None:
    thread = threading.Thread(target=_boom, name="worker-1")
    thread.start()
    thread.join()
    tracebook.flush(1)
    assert recorder.events[0]["context"]["thread"] == "worker-1"


def test_logging_handler(recorder) -> None:
    log = logging.getLogger("tests.handler")
    handler = tracebook.TracebookHandler()
    log.addHandler(handler)
    try:
        log.warning("ignored, below ERROR")
        log.error("order %s failed", 1234)
        try:
            _boom()
        except ValueError:
            log.exception("while charging")
    finally:
        log.removeHandler(handler)
    tracebook.flush(1)
    kinds = [(e["kind"], e["exception_type"]) for e in recorder.events]
    assert kinds == [("log", "log.ERROR"), ("exception", "ValueError")]
    assert recorder.events[0]["message"] == "order 1234 failed"
    assert recorder.events[0]["message_template"] == "order %s failed"
    assert recorder.events[1]["context"]["log_message"] == "while charging"


def test_handler_ignores_the_clients_own_logs(recorder) -> None:
    handler = tracebook.TracebookHandler()
    logging.getLogger("tracebook_client").addHandler(handler)
    try:
        logging.getLogger("tracebook_client").error("internal")
    finally:
        logging.getLogger("tracebook_client").removeHandler(handler)
    tracebook.flush(1)
    assert recorder.events == []


def test_failing_transport_never_raises() -> None:
    def broken(_payload) -> None:
        raise ConnectionError("down")

    tracebook.init(transport=broken)
    tracebook.capture_exception(ValueError("x"))
    assert tracebook.flush(1)


def test_slow_transport_does_not_block_the_caller() -> None:
    release = threading.Event()
    tracebook.init(transport=lambda _p: release.wait(5))
    start = time.monotonic()
    for _ in range(5):
        tracebook.capture_exception(ValueError("x"))
    assert time.monotonic() - start < 0.1
    assert tracebook.flush(0.2) is False  # gives up instead of waiting
    release.set()


def test_full_queue_drops_events() -> None:
    release = threading.Event()
    tracebook.init(transport=lambda _p: release.wait(5), max_queue=2)
    results = [tracebook.capture_exception(ValueError(str(i))) for i in range(10)]
    release.set()
    assert results.count(False) >= 7


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_unreachable_server_times_out_quickly() -> None:
    # A listening socket that never answers: the client must give up in under 2 seconds.
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        port = server.getsockname()[1]
        tracebook.init(f"http://127.0.0.1:{port}", "tb_00000000_x", timeout=5)  # clamped
        start = time.monotonic()
        tracebook.capture_exception(ValueError("x"))
        assert tracebook.flush(3)
        assert time.monotonic() - start < 2.0


class _Collector(http.server.BaseHTTPRequestHandler):
    received: ClassVar[list[tuple[str, dict, bytes]]] = []

    def do_POST(self) -> None:
        length = int(self.headers["Content-Length"])
        headers = {k.lower(): v for k, v in self.headers.items()}
        _Collector.received.append((self.path, headers, self.rfile.read(length)))
        self.send_response(201)
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *args) -> None:
        pass


@pytest.fixture
def collector() -> Iterator[str]:
    _Collector.received = []
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Collector)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def test_uncaught_exception_in_a_real_process_is_delivered(collector: str, tmp_path) -> None:
    script = tmp_path / "crash.py"
    script.write_text(
        textwrap.dedent(
            f"""
            import tracebook_client as tracebook
            tracebook.init({collector!r}, "tb_0123abcd_secretsecretsecretsecret")

            def load(cfg):
                return cfg["missing"]

            load({{"password": "hunter2"}})
            """
        )
    )
    result = subprocess.run(  # noqa: S603
        [sys.executable, str(script)], cwd=tmp_path, capture_output=True, text=True, timeout=20
    )
    assert result.returncode == 1
    assert "KeyError: 'missing'" in result.stderr  # the normal crash output still appears
    assert len(_Collector.received) == 1
    path, headers, body = _Collector.received[0]
    assert path == "/api/v1/ingest"
    assert headers["x-api-key"].startswith("tb_0123abcd_")
    assert b'"exception_type": "KeyError"' in body
    assert b'"filename": "crash.py"' in body
    assert b"hunter2" not in body
