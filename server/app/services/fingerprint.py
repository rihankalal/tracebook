"""Fingerprinting: decide whether two error reports are the same bug.

The fingerprint is built from things that stay the same each time a bug fires, and leaves out
everything that changes between occurrences:

1. The exception type (``KeyError``, ``requests.exceptions.ConnectionError``).
2. The last few frames of *your* code (``in_app``), as ``path:function``. Library frames are
   skipped because the same library call sits underneath many unrelated bugs. Line numbers are
   left out, so adding a line above the bug does not create a new ticket.
3. The source text of the innermost in-app frame (``context_line``), whitespace-collapsed. This
   is what separates two different bugs in the same function, such as two different dictionary
   lookups that both raise ``KeyError``, without relying on line numbers.
4. For log events (``logger.error(...)`` with no exception), the message *template* with
   numbers, UUIDs, hex addresses and timestamps replaced by placeholders.

The parts are joined, hashed with SHA-256, and the first 16 hex characters are stored.
"""

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass

FINGERPRINT_LENGTH = 16
MAX_FRAMES = 5

_UUID = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_HEX_ADDRESS = re.compile(r"\b0x[0-9a-fA-F]+\b")
_ISO_TIMESTAMP = re.compile(
    r"\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?\b"
)
_LONG_HEX = re.compile(r"\b[0-9a-fA-F]{12,}\b")
_NUMBER = re.compile(r"(?<![A-Za-z_])[-+]?\d+(?:\.\d+)?")
_WHITESPACE = re.compile(r"\s+")


@dataclass(frozen=True)
class Frame:
    filename: str
    function: str
    in_app: bool = True
    context_line: str | None = None


def normalize_message(message: str) -> str:
    """Replace the parts of a message that change between occurrences of one bug."""
    text = _UUID.sub("<uuid>", message)
    text = _ISO_TIMESTAMP.sub("<time>", text)
    text = _HEX_ADDRESS.sub("<addr>", text)
    text = _LONG_HEX.sub("<hex>", text)
    text = _NUMBER.sub("<n>", text)
    return _WHITESPACE.sub(" ", text).strip()


def normalize_path(path: str) -> str:
    path = path.replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    if path.endswith(".pyc"):
        path = path[:-1]
    return path


def normalize_function(name: str) -> str:
    # Generated names can embed addresses, e.g. "<lambda at 0x7f...>".
    return _HEX_ADDRESS.sub("<addr>", name).strip()


def normalize_code(line: str) -> str:
    return _WHITESPACE.sub(" ", line).strip()


def select_frames(frames: Sequence[Frame], limit: int = MAX_FRAMES) -> list[Frame]:
    """The last ``limit`` in-app frames, or the last library frames if there are none."""
    in_app = [frame for frame in frames if frame.in_app]
    return list((in_app or list(frames))[-limit:])


def fingerprint_parts(
    exception_type: str,
    frames: Sequence[Frame],
    message_template: str | None = None,
) -> list[str]:
    parts = [f"type:{exception_type.strip()}"]
    chosen = select_frames(frames)
    parts.extend(
        f"frame:{normalize_path(frame.filename)}:{normalize_function(frame.function)}"
        for frame in chosen
    )
    if chosen and chosen[-1].context_line:
        parts.append(f"code:{normalize_code(chosen[-1].context_line)}")
    if message_template is not None:
        parts.append(f"message:{normalize_message(message_template)}")
    return parts


def compute_fingerprint(
    exception_type: str,
    frames: Sequence[Frame],
    message_template: str | None = None,
) -> str:
    joined = "\n".join(fingerprint_parts(exception_type, frames, message_template))
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:FINGERPRINT_LENGTH]
