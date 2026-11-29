"""The server's scrubber is a copy of the client's. These must stay identical in behaviour."""

import pytest

from app.services import scrubber as server_scrubber

client_scrubber = pytest.importorskip("tracebook_client.scrubber")

SAMPLES = [
    "password=hunter2 user=bob",
    '{"api_key": "abc123", "region": "eu"}',
    "Authorization: Bearer abcdefghijklmnop",
    "postgresql://app:s3cr3t@db:5432/x",
    "tb_0123abcd_" + "x" * 43,
    "AKIAIOSFODNN7EXAMPLE",
    "ghp_" + "a" * 36,
    "sk-" + "b" * 40,
    "KeyError: 'region' for author bob",
]


@pytest.mark.parametrize("text", SAMPLES)
def test_text_rules_match(text: str) -> None:
    assert server_scrubber.scrub_text(text) == client_scrubber.scrub_text(text)


def test_key_rules_match() -> None:
    data = {"password": "x", "author": "y", "headers": {"Cookie": "z"}, "items": [{"token": 1}]}
    assert server_scrubber.scrub(data) == client_scrubber.scrub(data)


def test_source_is_identical_below_the_docstring() -> None:
    import inspect

    def body(module) -> str:
        return inspect.getsource(module).split('"""', 2)[2]

    assert body(server_scrubber) == body(client_scrubber)
