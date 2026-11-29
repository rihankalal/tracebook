"""Every way the demo fails, and the tickets Tracebook should make from them.

15 error events, 9 unique bugs. EXPECTED_TICKETS lists one entry per bug with how many times
it fires in a single run, so the gate test (server/tests/test_demo_gate.py) can check the
deduplication end to end.
"""

import contextlib

import tracebook_client as tracebook
from demo_app import config, orders, stats, users, worker

# (exception_type, title starts with, occurrences per run)
EXPECTED_TICKETS = [
    ("KeyError", "KeyError: 'region'", 2),  # config lookup, two different missing keys
    ("ZeroDivisionError", "ZeroDivisionError: division by zero", 3),
    ("KeyError", "KeyError: 'name'", 2),  # users.load_user, first lookup
    ("KeyError", "KeyError: 'email'", 1),  # users.load_user, second lookup
    ("ValueError", "ValueError: Order 1001 has negative quantity", 2),
    ("log.ERROR", "log.ERROR: Payment gateway timeout for order 1001", 2),
    ("json.decoder.JSONDecodeError", "json.decoder.JSONDecodeError: Expecting value", 1),
    ("RuntimeError", "RuntimeError: inventory service returned 503", 1),
    ("ConnectionError", "ConnectionError: database unreachable", 1),  # the final crash
]


def _handled(fn, *args) -> None:
    try:
        fn(*args)
    except Exception as exc:
        tracebook.capture_exception(exc)


def run_handled_failures() -> None:
    """Everything except the final crash. Each failure is reported and the demo carries on."""
    _handled(config.get_setting, "region")
    _handled(config.get_setting, "timeout")  # same bug, different key

    for _ in range(3):
        _handled(stats.average, [])

    _handled(users.load_user, {})  # missing name
    _handled(users.load_user, {"email": "a@example.com"})  # missing name again
    _handled(users.load_user, {"name": "ada"})  # missing email: a different bug

    for order_id, quantity in ((1001, -2), (1002, -7)):
        with contextlib.suppress(ValueError):  # @track has already reported it
            orders.process_order(order_id, quantity)

    orders.charge(1001, 30_000)
    orders.charge(1002, 30_412)
    orders.parse_webhook("not json")

    worker.run_background_sync()


def crash() -> None:
    raise ConnectionError("database unreachable at 10.0.0.5:5432")
