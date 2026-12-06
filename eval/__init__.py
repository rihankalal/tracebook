"""Retrieval and deduplication evaluation for Tracebook. Run with ``python -m eval.run``.

The harness reuses the server's own code (``app``) and its seed data (``scripts``), so it
measures exactly what the API runs. ``scripts`` is not part of the installed server package,
so the server directory is put on the import path here.
"""

import sys
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parent.parent / "server"
if SERVER_DIR.is_dir() and str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))
