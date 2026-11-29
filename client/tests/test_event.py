import os
import sys

from tracebook_client.event import (
    build_exception_event,
    build_log_event,
    classify_path,
    exception_type_name,
)


def _raise_key_error() -> None:
    settings = {"region": "eu"}
    settings["zone"]


def _caught(fn) -> BaseException:
    try:
        fn()
    except Exception as exc:
        return exc
    raise AssertionError("expected an exception")


def test_project_paths_are_relative_and_in_app(tmp_path) -> None:
    path = os.path.join(str(tmp_path), "app", "views.py")
    assert classify_path(path, str(tmp_path)) == ("app/views.py", True)


def test_site_packages_are_not_in_app(tmp_path) -> None:
    path = os.path.join(str(tmp_path), ".venv", "lib", "site-packages", "requests", "api.py")
    assert classify_path(path, str(tmp_path)) == ("requests/api.py", False)


def test_stdlib_is_not_in_app() -> None:
    import json

    display, in_app = classify_path(json.__file__, os.getcwd())
    assert not in_app
    assert display.endswith("json/__init__.py")


def test_special_filenames_are_not_in_app() -> None:
    assert classify_path("<frozen importlib._bootstrap>", None) == (
        "<frozen importlib._bootstrap>",
        False,
    )


def test_exception_type_names() -> None:
    import json

    assert exception_type_name(KeyError) == "KeyError"
    assert exception_type_name(json.JSONDecodeError) == "json.decoder.JSONDecodeError"


def test_exception_event_shape() -> None:
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    exc = _caught(_raise_key_error)
    event = build_exception_event(
        exc,
        project_root=root,
        environment="test",
        context={"password": "x", "request_id": 7},
        handled=True,
    )
    assert event["kind"] == "exception"
    assert event["exception_type"] == "KeyError"
    assert event["message"] == "'zone'"
    assert "Traceback (most recent call last)" in event["stack_trace"]
    assert event["environment"] == "test"
    assert event["context"]["password"] == "[REDACTED]"
    assert event["context"]["request_id"] == 7
    assert event["context"]["python"]

    innermost = event["frames"][-1]
    assert innermost == {
        "filename": "tests/test_event.py",
        "function": "_raise_key_error",
        "lineno": innermost["lineno"],
        "in_app": True,
        "context_line": 'settings["zone"]',
    }


def test_long_messages_are_truncated() -> None:
    exc = ValueError("x" * 50_000)
    event = build_exception_event(
        exc, project_root=None, environment=None, context=None, handled=True
    )
    assert len(event["message"]) <= 4_000


def test_unserialisable_context_becomes_repr() -> None:
    exc = ValueError("bad")
    event = build_exception_event(
        exc, project_root=None, environment=None, context={"obj": object()}, handled=True
    )
    assert event["context"]["obj"].startswith("<object object")


def test_log_event_keeps_the_template() -> None:
    event = build_log_event(
        logger_name="app",
        level="ERROR",
        message="payment 42 failed for token=abc",
        message_template="payment %s failed for token=abc",
        pathname=__file__,
        function="pay",
        lineno=10,
        project_root=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        environment=None,
        context=None,
    )
    assert event["kind"] == "log"
    assert event["exception_type"] == "log.ERROR"
    assert event["message_template"] == "payment %s failed for token=[REDACTED]"
    assert "abc" not in event["message"]
    assert event["frames"][0]["filename"] == "tests/test_event.py"
    assert event["context"]["logger"] == "app"
    assert sys.version_info >= (3, 11)
