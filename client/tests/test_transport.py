import http.server
import threading
import urllib.error
from collections.abc import Iterator
from typing import ClassVar

import pytest

from tracebook_client.transport import http_sender

API_KEY = "tb_0123abcd_secretsecretsecretsecret"


class _KeepAlive(http.server.BaseHTTPRequestHandler):
    """HTTP/1.1 server that records which connection each request arrived on."""

    protocol_version = "HTTP/1.1"
    connections: ClassVar[list[int]] = []
    status: ClassVar[int] = 201
    close_after_each: ClassVar[bool] = False

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers["Content-Length"]))
        _KeepAlive.connections.append(id(self.connection))
        body = b"{}"
        self.send_response(_KeepAlive.status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        if _KeepAlive.close_after_each:
            # Close without a Connection: close header, as a server dropping an idle
            # kept-alive connection would.
            self.close_connection = True

    def log_message(self, *args) -> None:
        pass


@pytest.fixture
def server() -> Iterator[str]:
    _KeepAlive.connections = []
    _KeepAlive.status = 201
    _KeepAlive.close_after_each = False
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _KeepAlive)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def test_events_reuse_one_connection(server: str) -> None:
    send = http_sender(server, API_KEY, timeout=1.5)
    for i in range(5):
        send({"n": i})
    assert len(_KeepAlive.connections) == 5
    assert len(set(_KeepAlive.connections)) == 1


def test_a_dropped_idle_connection_is_retried_once(server: str) -> None:
    _KeepAlive.close_after_each = True
    send = http_sender(server, API_KEY, timeout=1.5)
    for i in range(3):
        send({"n": i})
    assert len(_KeepAlive.connections) == 3


def test_an_error_status_raises_http_error(server: str) -> None:
    _KeepAlive.status = 401
    send = http_sender(server, API_KEY, timeout=1.5)
    with pytest.raises(urllib.error.HTTPError) as info:
        send({"n": 1})
    assert info.value.code == 401


def test_rejects_a_url_without_http_scheme() -> None:
    with pytest.raises(ValueError):
        http_sender("localhost:8000", API_KEY, timeout=1.5)
