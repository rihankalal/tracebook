"""Run the demo: report a batch of handled errors, then crash on purpose.

    export TRACEBOOK_URL=http://localhost:8000
    export TRACEBOOK_API_KEY=tb_...
    python run_demo.py            # ends with an uncaught ConnectionError (exit code 1)
    python run_demo.py --no-crash

Run it twice: the second run adds occurrences to the same 9 tickets instead of making new ones.
"""

import logging
import os
import sys

from demo_app import scenarios

import tracebook_client as tracebook

HERE = os.path.dirname(os.path.abspath(__file__))


def main() -> None:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    enabled = tracebook.init(project_root=HERE, environment="demo")
    if not enabled:
        print("Set TRACEBOOK_URL and TRACEBOOK_API_KEY first (see README.md).", file=sys.stderr)
        sys.exit(2)
    logging.getLogger().addHandler(tracebook.TracebookHandler())

    scenarios.run_handled_failures()
    tracebook.flush(15)  # generous: a slow first connect must not cut the batch short
    print("Reported the handled failures.")

    if "--no-crash" not in sys.argv:
        print("Now crashing on purpose...")
        scenarios.crash()  # uncaught: reported by sys.excepthook, delivered at exit


if __name__ == "__main__":
    main()
