"""Maintenance commands.

    python -m app.cli close-resolved   # close Resolved tickets quiet for 7 days

Run it from cron (or a scheduled container) once a day.
"""

import argparse
import sys

from app.db.session import get_sessionmaker
from app.services.lifecycle import close_stale_resolved


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("close-resolved", help="Close Resolved tickets with no recurrence for 7 days")
    args = parser.parse_args(argv)

    if args.command == "close-resolved":
        with get_sessionmaker()() as db:
            closed = close_stale_resolved(db)
        print(f"Closed {closed} ticket(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
