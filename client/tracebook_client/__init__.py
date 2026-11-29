"""Tracebook client: captures exceptions and sends them to a Tracebook server.

Phase 1 ships only the package skeleton. Phase 2 adds ``init(api_url, api_key)``, the
``@track`` decorator, a ``logging.Handler``, the ``sys.excepthook`` hook and the scrubber.
"""

__version__ = "0.1.0"
