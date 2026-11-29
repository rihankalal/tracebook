"""Project API keys.

A key looks like ``tb_<prefix>_<secret>``. The prefix is not secret: it is stored in plain
text so the server can find the project row with an indexed lookup. Only the SHA-256 hash of
the full key is stored, and the check against it uses a constant-time comparison.

SHA-256 (rather than bcrypt or argon2) is enough here because keys are 256-bit random values,
not human-chosen passwords, so they cannot be brute-forced from the hash. See
docs/decisions.md.
"""

import hashlib
import hmac
import secrets
from dataclasses import dataclass

KEY_PREFIX = "tb"
PREFIX_BYTES = 4  # 8 hex characters
SECRET_BYTES = 32  # 256 bits of entropy


@dataclass(frozen=True)
class GeneratedKey:
    key: str
    prefix: str
    hash: str


def hash_api_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def generate_api_key() -> GeneratedKey:
    prefix = secrets.token_hex(PREFIX_BYTES)
    key = f"{KEY_PREFIX}_{prefix}_{secrets.token_urlsafe(SECRET_BYTES)}"
    return GeneratedKey(key=key, prefix=prefix, hash=hash_api_key(key))


def parse_prefix(key: str) -> str | None:
    """Return the lookup prefix of a key, or None if the key is malformed."""
    parts = key.split("_", 2)
    if len(parts) != 3 or parts[0] != KEY_PREFIX or len(parts[1]) != PREFIX_BYTES * 2:
        return None
    return parts[1]


def verify_api_key(key: str, stored_hash: str) -> bool:
    return hmac.compare_digest(hash_api_key(key), stored_hash)


def tokens_match(given: str, expected: str) -> bool:
    return hmac.compare_digest(given.encode("utf-8"), expected.encode("utf-8"))
