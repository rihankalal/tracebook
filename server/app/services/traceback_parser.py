"""Recover frames from a plain-text Python traceback.

tracebook-client sends structured frames. Anything else that reports to /ingest (a curl call,
a log shipper, an old client) may send only the stack trace text; parsing it lets those events
be fingerprinted the same way instead of all collapsing into one ticket per exception type.
"""

import re

from app.services.fingerprint import Frame

_FRAME_LINE = re.compile(r'^\s*File "(?P<file>[^"]+)", line (?P<line>\d+), in (?P<func>.+?)\s*$')
_LIBRARY_PATH = re.compile(
    r"(?:^|/)(?:site-packages|dist-packages)/|(?:^|/)lib/python\d+(?:\.\d+)?/|^<"
)
_CAUSE_SEPARATORS = (
    "The above exception was the direct cause of the following exception:",
    "During handling of the above exception, another exception occurred:",
)


def _last_traceback(text: str) -> str:
    """With chained exceptions, the last block is the one that was actually raised."""
    for separator in _CAUSE_SEPARATORS:
        if separator in text:
            text = text.rsplit(separator, 1)[1]
    return text


def parse_frames(stack_trace: str) -> list[Frame]:
    frames: list[Frame] = []
    lines = _last_traceback(stack_trace).splitlines()
    for index, line in enumerate(lines):
        match = _FRAME_LINE.match(line)
        if not match:
            continue
        path = match["file"].replace("\\", "/")
        code = None
        if index + 1 < len(lines) and not _FRAME_LINE.match(lines[index + 1]):
            candidate = lines[index + 1].strip()
            # Skip the ^^^^ marker lines Python 3.11+ prints under the code.
            if candidate and not set(candidate) <= set("^~ "):
                code = candidate
        frames.append(
            Frame(
                filename=path,
                function=match["func"],
                in_app=_LIBRARY_PATH.search(path) is None,
                context_line=code,
            )
        )
    return frames
