"""Maintenance commands.

    python -m app.cli close-resolved   # close Resolved tickets quiet for 7 days
    python -m app.cli reindex [--all]  # embed tickets missing an embedding (or all of them)

Run close-resolved from cron (or a scheduled container) once a day. Run reindex after a
failed background embedding, or with --all after changing the embedding model.
"""

import argparse
import sys

from app.db.session import get_sessionmaker
from app.services.embeddings import get_embedder
from app.services.indexing import reindex
from app.services.lifecycle import close_stale_resolved


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("close-resolved", help="Close Resolved tickets with no recurrence for 7 days")
    reindex_parser = sub.add_parser("reindex", help="Embed tickets that have no embedding")
    reindex_parser.add_argument("--all", action="store_true", help="Re-embed every ticket")
    args = parser.parse_args(argv)

    if args.command == "close-resolved":
        with get_sessionmaker()() as db:
            closed = close_stale_resolved(db)
        print(f"Closed {closed} ticket(s)")
    elif args.command == "reindex":
        with get_sessionmaker()() as db:
            count = reindex(db, get_embedder(), only_missing=not args.all)
        print(f"Embedded {count} ticket(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
