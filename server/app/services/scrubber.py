"""Server-side secret scrubbing.

The client already scrubs before sending, but the server cannot trust that every sender runs
an up-to-date client, so ingest runs the same rules again before anything is stored. This is a
copy of ``tracebook_client/scrubber.py`` (the client has no dependencies and the server does
not depend on the client); ``tests/test_scrubber_parity.py`` fails if the two drift apart.
"""

import re
from collections.abc import Iterable
from typing import Any

REDACTED = "[REDACTED]"

# A key is sensitive if its normalised form contains one of these...
_SENSITIVE_SUBSTRINGS = (
    "password",
    "passwd",
    "passphrase",
    "secret",
    "token",
    "apikey",
    "api_key",
    "authorization",
    "cookie",
    "credential",
    "private_key",
    "access_key",
    "session_id",
    "sessionid",
    "signature",
)
# ...or has one of these as a whole underscore-separated segment ("auth" but not "author").
_SENSITIVE_SEGMENTS = frozenset({"pwd", "pass", "auth", "dsn", "jwt", "session", "csrf"})

_TEXT_KEY = (
    r"[\w-]*(?:password|passwd|passphrase|pwd|secret|token|api[_-]?key|apikey|access[_-]?key"
    r"|private[_-]?key|authorization|credential|session[_-]?id)[\w-]*"
)

# Order matters: whole blocks and known token shapes first, then key=value pairs.
_TEXT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL
        ),
        REDACTED,
    ),
    # Authorization header values.
    (re.compile(r"(?i)\b(bearer|basic|token)\s+[A-Za-z0-9._~+/=-]{8,}"), rf"\1 {REDACTED}"),
    # Credentials inside URLs: scheme://user:password@host
    (re.compile(r"(\b[a-zA-Z][a-zA-Z0-9+.-]*://[^:/\s@]+:)[^@\s/]+(@)"), rf"\1{REDACTED}\2"),
    # JSON Web Tokens.
    (re.compile(r"\beyJ[\w-]{5,}\.eyJ[\w-]{5,}\.[\w-]+"), REDACTED),
    # Tracebook project keys, AWS access keys, GitHub, Slack and sk- style API keys.
    (re.compile(r"\btb_[0-9a-f]{8}_[A-Za-z0-9_-]{16,}"), REDACTED),
    (re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), REDACTED),
    (re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})"), REDACTED),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"), REDACTED),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"), REDACTED),
    # key=value, key: value, "key": "value", key='value'
    (
        re.compile(
            rf"""(?ix)
            (["']?\b{_TEXT_KEY}["']?\s*[:=]\s*)   # the key and separator
            (["']?)                               # optional opening quote
            (?!\[REDACTED\])[^\s"',;&)}}\]]+      # the value
            """
        ),
        rf"\1\2{REDACTED}",
    ),
)

_MAX_DEPTH = 8


def _normalise_key(key: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", key.lower()).strip("_")


def is_sensitive_key(key: object, extra_keys: Iterable[str] = ()) -> bool:
    """True if a mapping key names something that should never leave the process."""
    if not isinstance(key, str):
        return False
    norm = _normalise_key(key)
    if not norm:
        return False
    if any(sub in norm for sub in _SENSITIVE_SUBSTRINGS):
        return True
    if _SENSITIVE_SEGMENTS.intersection(norm.split("_")):
        return True
    return any(_normalise_key(extra) in norm for extra in extra_keys if extra)


def scrub_text(text: str) -> str:
    """Redact credentials found in free text such as messages and stack traces."""
    for pattern, replacement in _TEXT_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def scrub(value: Any, extra_keys: Iterable[str] = (), _depth: int = 0) -> Any:
    """Return a scrubbed copy of ``value`` (dicts, lists, tuples and strings are walked)."""
    extra = tuple(extra_keys)
    if _depth > _MAX_DEPTH:
        return "[TRUNCATED]"
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, dict):
        return {
            key: REDACTED if is_sensitive_key(key, extra) else scrub(item, extra, _depth + 1)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple, set, frozenset)):
        return [scrub(item, extra, _depth + 1) for item in value]
    return value
