"""Clean error text for retrieval: queries, and the stack trace summary in each ticket document.

Retrieval step 1 in the spec: strip paths and numbers, keep the exception type and message.
File paths, line numbers, addresses and ids differ between two occurrences of the same bug (and
between your machine and a server), so they add noise to both keyword and vector search.
"""

import re
from collections.abc import Sequence

from app.services.fingerprint import Frame, normalize_function, select_frames

SUMMARY_FRAMES = 4
MAX_QUERY_CHARS = 2_000

_FRAME_LINE = re.compile(r'^\s*File "[^"]*", line \d+(?:, in .*)?$')
# The line that names the raised exception, e.g. "KeyError: 'region'" or
# "requests.exceptions.ConnectionError: ...". Used to pick it out of a pasted traceback.
_EXCEPTION_LINE = re.compile(r"^(?:[A-Za-z_][\w]*\.)*[A-Z][\w]*(?:Error|Exception|Exit|Warning)\b")
_URL = re.compile(r"\b[a-zA-Z][a-zA-Z0-9+.-]*://\S+")
# Unix and Windows paths with at least one separator, or bare file names with an extension.
_PATH = re.compile(
    r"(?:[A-Za-z]:)?(?:[\\/][\w.@~+-]+){2,}[\\/]?|(?:[\w.-]+[\\/])+[\w.-]+|\b[\w-]+\.(?:py|pyc|"
    r"pyx|so|txt|csv|json|ya?ml|toml|ini|cfg|log|db|sqlite|parquet|pkl|pt|ckpt|h5|onnx)\b"
)
_UUID = re.compile(r"\b[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}\b")
_HEX = re.compile(r"\b0x[0-9a-fA-F]+\b|\b[0-9a-fA-F]{12,}\b")
_NUMBER = re.compile(r"(?<![A-Za-z_])[-+]?\d+(?:[.,:]\d+)*(?![A-Za-z_])")
_LINE_REF = re.compile(r"\bline\s+\d+\b", re.IGNORECASE)
_WHITESPACE = re.compile(r"\s+")


def _raised_lines(text: str) -> str | None:
    """From a pasted traceback, keep only the final exception line(s)."""
    lines = [line.rstrip() for line in text.splitlines() if line.strip()]
    if not any(line.lstrip().startswith("Traceback (most recent call last)") for line in lines):
        return None
    for index in range(len(lines) - 1, -1, -1):
        if _EXCEPTION_LINE.match(lines[index].strip()):
            return " ".join(line.strip() for line in lines[index:])
    return lines[-1].strip() if lines else None


def strip_noise(text: str) -> str:
    """Remove paths, URLs, ids, addresses and numbers; collapse whitespace."""
    text = "\n".join(line for line in text.splitlines() if not _FRAME_LINE.match(line))
    text = _URL.sub(" ", text)
    text = _UUID.sub(" ", text)
    text = _PATH.sub(" ", text)
    text = _LINE_REF.sub(" ", text)
    text = _HEX.sub(" ", text)
    text = _NUMBER.sub(" ", text)
    return _WHITESPACE.sub(" ", text).strip()


def clean_query(text: str) -> str:
    """Prepare an error or question for retrieval.

    A pasted traceback is reduced to its exception line. Everything is then stripped of
    paths and numbers. If cleaning would leave nothing (the query was only a path, say), the
    original whitespace-collapsed text is returned so search still has something to work with.
    """
    text = text[:MAX_QUERY_CHARS]
    raised = _raised_lines(text)
    cleaned = strip_noise(raised if raised is not None else text)
    return cleaned or _WHITESPACE.sub(" ", text).strip()


def _module(path: str) -> str:
    name = path.replace("\\", "/").rsplit("/", 1)[-1]
    return name[:-3] if name.endswith(".py") else name


def trace_summary(frames: Sequence[Frame], limit: int = SUMMARY_FRAMES) -> str:
    """The last few in-app frames as "function (module)", innermost last, plus the failing code.

    Paths are reduced to module names: "users.load_profile" means the same thing on every
    machine, while "/home/me/proj/app/users.py" does not.
    """
    chosen = select_frames(frames, limit=limit)
    if not chosen:
        return ""
    calls = " > ".join(f"{normalize_function(f.function)} ({_module(f.filename)})" for f in chosen)
    code = chosen[-1].context_line
    summary = f"Call path: {calls}"
    if code:
        summary += f"\nFailing code: {_WHITESPACE.sub(' ', code).strip()}"
    return summary


def trace_keywords(frames: Sequence[Frame], limit: int = SUMMARY_FRAMES) -> str:
    """Function and module names plus the failing code, without labels, for the keyword index."""
    chosen = select_frames(frames, limit=limit)
    words = [f"{normalize_function(f.function)} {_module(f.filename)}" for f in chosen]
    if chosen and chosen[-1].context_line:
        words.append(chosen[-1].context_line)
    return " ".join(words)
