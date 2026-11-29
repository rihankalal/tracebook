"""Tracebook client: captures exceptions and sends them to a Tracebook server.

    import tracebook_client as tracebook

    tracebook.init("http://localhost:8000", "tb_...")   # hooks sys.excepthook

    @tracebook.track                                    # report and re-raise
    def handler(): ...

    logging.getLogger().addHandler(tracebook.TracebookHandler())   # ERROR logs

Sending happens on a background thread with a timeout under two seconds. The client never
raises, and secrets are scrubbed before anything leaves the process.
"""

__version__ = "0.2.0"

from tracebook_client.client import (
    TracebookHandler,
    capture_exception,
    flush,
    init,
    is_enabled,
    shutdown,
    track,
)
from tracebook_client.scrubber import scrub, scrub_text

__all__ = [
    "TracebookHandler",
    "__version__",
    "capture_exception",
    "flush",
    "init",
    "is_enabled",
    "scrub",
    "scrub_text",
    "shutdown",
    "track",
]
