"""Paired tracebacks: the same bug must match, different bugs must not."""

import importlib.util
import sys
import textwrap
from pathlib import Path

import pytest

from app.services.fingerprint import (
    Frame,
    compute_fingerprint,
    normalize_message,
    select_frames,
)
from app.services.traceback_parser import parse_frames


def fp_from_text(exception_type: str, traceback_text: str) -> str:
    return compute_fingerprint(exception_type, parse_frames(traceback_text))


# --- Raw traceback pairs -------------------------------------------------------------------

SAME_BUG_PAIRS = {
    "line numbers shifted": (
        "KeyError",
        """Traceback (most recent call last):
  File "/srv/app/main.py", line 40, in <module>
    main()
  File "/srv/app/main.py", line 31, in main
    region = get_setting("region")
  File "/srv/app/config.py", line 12, in get_setting
    return SETTINGS[name]
KeyError: 'region'""",
        """Traceback (most recent call last):
  File "/srv/app/main.py", line 58, in <module>
    main()
  File "/srv/app/main.py", line 47, in main
    region = get_setting("region")
  File "/srv/app/config.py", line 19, in get_setting
    return SETTINGS[name]
KeyError: 'timeout'""",
    ),
    "different library frames underneath": (
        "requests.exceptions.ConnectionError",
        """Traceback (most recent call last):
  File "/srv/app/sync.py", line 10, in pull
    return requests.get(url, timeout=5)
  File "/venv/lib/python3.12/site-packages/requests/api.py", line 73, in get
    return request("get", url, params=params, **kwargs)
  File "/venv/lib/python3.12/site-packages/requests/adapters.py", line 519, in send
    raise ConnectionError(e, request=request)
requests.exceptions.ConnectionError: HTTPSConnectionPool(host='a', port=443)""",
        """Traceback (most recent call last):
  File "/srv/app/sync.py", line 14, in pull
    return requests.get(url, timeout=5)
  File "/venv/lib/python3.13/site-packages/requests/api.py", line 80, in get
    return request("get", url, params=params, **kwargs)
  File "/venv/lib/python3.13/site-packages/requests/sessions.py", line 589, in request
    resp = self.send(prep, **send_kwargs)
  File "/venv/lib/python3.13/site-packages/requests/adapters.py", line 700, in send
    raise ConnectionError(e, request=request)
requests.exceptions.ConnectionError: HTTPSConnectionPool(host='b', port=443)""",
    ),
    "python 3.11+ caret markers and different numbers in message": (
        "ZeroDivisionError",
        """Traceback (most recent call last):
  File "/srv/app/stats.py", line 3, in average
    return sum(values) / len(values)
           ~~~~~~~~~~~~^~~~~~~~~~~~~
ZeroDivisionError: division by zero""",
        """Traceback (most recent call last):
  File "/srv/app/stats.py", line 9, in average
    return sum(values) / len(values)
ZeroDivisionError: division by zero""",
    ),
    "deep stack: only the last 5 project frames count": (
        "ValueError",
        """Traceback (most recent call last):
  File "/srv/app/a.py", line 1, in one
    two()
  File "/srv/app/b.py", line 1, in two
    three()
  File "/srv/app/c.py", line 1, in three
    four()
  File "/srv/app/d.py", line 1, in four
    five()
  File "/srv/app/e.py", line 1, in five
    six()
  File "/srv/app/f.py", line 1, in six
    raise ValueError("x")
ValueError: x""",
        """Traceback (most recent call last):
  File "/srv/app/cli.py", line 7, in entry
    one()
  File "/srv/app/b.py", line 4, in two
    three()
  File "/srv/app/c.py", line 4, in three
    four()
  File "/srv/app/d.py", line 4, in four
    five()
  File "/srv/app/e.py", line 4, in five
    six()
  File "/srv/app/f.py", line 4, in six
    raise ValueError("x")
ValueError: y""",
    ),
}

DIFFERENT_BUG_PAIRS = {
    "same function, different exception type": (
        ("KeyError", "ValueError"),
        """Traceback (most recent call last):
  File "/srv/app/parse.py", line 5, in parse_score
    return int(raw["score"])
KeyError: 'score'""",
        """Traceback (most recent call last):
  File "/srv/app/parse.py", line 5, in parse_score
    return int(raw["score"])
ValueError: invalid literal for int() with base 10: 'abc'""",
    ),
    "same function, same type, different failing line": (
        ("KeyError", "KeyError"),
        """Traceback (most recent call last):
  File "/srv/app/users.py", line 3, in load_user
    name = record["name"]
KeyError: 'name'""",
        """Traceback (most recent call last):
  File "/srv/app/users.py", line 4, in load_user
    email = record["email"]
KeyError: 'email'""",
    ),
    "same type, different function": (
        ("TypeError", "TypeError"),
        """Traceback (most recent call last):
  File "/srv/app/billing.py", line 10, in total
    return price * qty
TypeError: unsupported operand""",
        """Traceback (most recent call last):
  File "/srv/app/billing.py", line 10, in subtotal
    return price * qty
TypeError: unsupported operand""",
    ),
    "same function name, different file": (
        ("KeyError", "KeyError"),
        """Traceback (most recent call last):
  File "/srv/app/orders/views.py", line 8, in detail
    return ORDERS[order_id]
KeyError: 1""",
        """Traceback (most recent call last):
  File "/srv/app/users/views.py", line 8, in detail
    return ORDERS[order_id]
KeyError: 1""",
    ),
}


@pytest.mark.parametrize("case", SAME_BUG_PAIRS)
def test_same_bug_matches(case: str) -> None:
    exc_type, first, second = SAME_BUG_PAIRS[case]
    assert fp_from_text(exc_type, first) == fp_from_text(exc_type, second)


@pytest.mark.parametrize("case", DIFFERENT_BUG_PAIRS)
def test_different_bugs_do_not_match(case: str) -> None:
    (type_a, type_b), first, second = DIFFERENT_BUG_PAIRS[case]
    assert fp_from_text(type_a, first) != fp_from_text(type_b, second)


# --- Real tracebacks from real code ---------------------------------------------------------

client_event = pytest.importorskip("tracebook_client.event")


def _run_module(tmp_path: Path, name: str, source: str, call: str):
    """Write ``source`` to <tmp>/<name>.py, import it, run ``call`` and return the event."""
    path = tmp_path / name / "service.py"
    path.parent.mkdir()
    path.write_text(textwrap.dedent(source))
    spec = importlib.util.spec_from_file_location(f"pairs_{name}", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    try:
        eval(call, {"m": module})  # noqa: S307 - test-controlled expression
    except Exception as exc:
        return client_event.build_exception_event(
            exc, project_root=str(path.parent), environment=None, context=None, handled=True
        )
    raise AssertionError("expected the call to fail")


def _fp(event: dict) -> str:
    frames = [
        Frame(f["filename"], f["function"], f["in_app"], f["context_line"]) for f in event["frames"]
    ]
    return compute_fingerprint(event["exception_type"], frames)


V1 = """
def get_setting(settings, name):
    return settings[name]

def handler(name):
    return get_setting({}, name)
"""

V2 = """
import logging  # a new import moves every line down

log = logging.getLogger(__name__)


def get_setting(settings, name):
    # a comment added above the bug
    return settings[name]


def handler(name):
    log.debug("looking up %s", name)
    return get_setting({}, name)
"""

TWO_BUGS = """
def load_user(record):
    name = record["name"]
    email = record["email"]
    return name, email
"""


def test_real_code_same_bug_after_edit_matches(tmp_path: Path) -> None:
    first = _run_module(tmp_path, "v1", V1, "m.handler('region')")
    second = _run_module(tmp_path, "v2", V2, "m.handler('timeout')")
    assert first["frames"][-1]["lineno"] != second["frames"][-1]["lineno"]
    assert _fp(first) == _fp(second)


def test_real_code_two_bugs_in_one_function_do_not_match(tmp_path: Path) -> None:
    missing_name = _run_module(tmp_path, "a", TWO_BUGS, "m.load_user({})")
    missing_email = _run_module(tmp_path, "b", TWO_BUGS, "m.load_user({'name': 'x'})")
    assert missing_name["exception_type"] == missing_email["exception_type"] == "KeyError"
    assert _fp(missing_name) != _fp(missing_email)


# --- Unit rules -----------------------------------------------------------------------------


def test_fingerprint_is_16_hex_chars() -> None:
    fp = compute_fingerprint("KeyError", [Frame("a.py", "f")])
    assert len(fp) == 16
    int(fp, 16)


def test_library_frames_are_ignored_when_project_frames_exist() -> None:
    project = Frame("app/x.py", "f", True, "go()")
    with_lib = [project, Frame("requests/api.py", "get", False)]
    assert compute_fingerprint("E", [project]) == compute_fingerprint("E", with_lib)


def test_library_only_traces_still_fingerprint_by_library_frames() -> None:
    a = [Frame("sqlalchemy/engine.py", "execute", False)]
    b = [Frame("sqlalchemy/pool.py", "connect", False)]
    assert compute_fingerprint("E", a) != compute_fingerprint("E", b)


def test_select_frames_keeps_last_five_in_app() -> None:
    frames = [Frame(f"m{i}.py", "f", True) for i in range(8)]
    assert [f.filename for f in select_frames(frames)] == [f"m{i}.py" for i in range(3, 8)]


def test_windows_paths_and_whitespace_normalise() -> None:
    a = [Frame("app\\config.py", "get", True, "return  SETTINGS[name]")]
    b = [Frame("./app/config.py", "get", True, "return SETTINGS[name]")]
    assert compute_fingerprint("KeyError", a) == compute_fingerprint("KeyError", b)


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("user 17 not found", "user 4242 not found"),
        (
            "job 3f1b2c3d-1111-4222-8333-123456789abc failed",
            "job 9a8b7c6d-aaaa-4bbb-8ccc-ddddeeeeffff failed",
        ),
        ("object at 0x7f3a2b1c not ready", "object at 0x10ab not ready"),
        ("timeout at 2026-11-29T06:45:01Z", "timeout at 2026-12-01 09:00:00"),
        ("checksum 9f86d081884c7d65 mismatch", "checksum aa1d0f3e22c94b10 mismatch"),
    ],
)
def test_message_normalisation(first: str, second: str) -> None:
    assert normalize_message(first) == normalize_message(second)


def test_log_templates_separate_different_messages() -> None:
    frames = [Frame("app/pay.py", "charge", True)]
    a = compute_fingerprint("log.ERROR", frames, "Payment timeout for order %s")
    b = compute_fingerprint("log.ERROR", frames, "Payment timeout for order %s")
    c = compute_fingerprint("log.ERROR", frames, "Card declined for order %s")
    assert a == b != c


def test_chained_tracebacks_use_the_last_exception() -> None:
    text = """Traceback (most recent call last):
  File "/srv/app/db.py", line 3, in fetch
    cursor.execute(sql)
sqlite3.OperationalError: locked

The above exception was the direct cause of the following exception:

Traceback (most recent call last):
  File "/srv/app/repo.py", line 9, in load
    raise RepoError("load failed") from exc
RepoError: load failed"""
    assert [f.filename for f in parse_frames(text)] == ["/srv/app/repo.py"]
