from collections.abc import Iterator
from typing import Any

import pytest

import tracebook_client


class Recorder:
    """A transport that keeps events in memory instead of posting them."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def __call__(self, payload: dict[str, Any]) -> None:
        self.events.append(payload)


@pytest.fixture
def recorder(tmp_path) -> Iterator[Recorder]:
    rec = Recorder()
    tracebook_client.init(transport=rec, project_root=str(tmp_path.parent.parent))
    yield rec
    tracebook_client.shutdown()


@pytest.fixture(autouse=True)
def _reset_client() -> Iterator[None]:
    yield
    tracebook_client.shutdown()
