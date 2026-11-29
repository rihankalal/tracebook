import pytest

from tracebook_client.scrubber import REDACTED, is_sensitive_key, scrub, scrub_text


@pytest.mark.parametrize(
    "key",
    [
        "password",
        "DB_PASSWORD",
        "passwd",
        "api_key",
        "apiKey",
        "X-API-Key",
        "Authorization",
        "access_token",
        "refreshToken",
        "client_secret",
        "auth",
        "session_id",
        "Cookie",
        "aws_secret_access_key",
        "private_key",
        "SENTRY_DSN",
    ],
)
def test_sensitive_keys(key: str) -> None:
    assert is_sensitive_key(key)


@pytest.mark.parametrize("key", ["author", "username", "path", "status", "passenger_count"])
def test_ordinary_keys_are_kept(key: str) -> None:
    assert not is_sensitive_key(key)


def test_scrub_walks_nested_structures() -> None:
    data = {
        "user": "ana",
        "password": "hunter2",
        "headers": {"Authorization": "Bearer abc.def.ghi", "Accept": "json"},
        "items": [{"token": "t0k3n"}, "plain"],
    }
    assert scrub(data) == {
        "user": "ana",
        "password": REDACTED,
        "headers": {"Authorization": REDACTED, "Accept": "json"},
        "items": [{"token": REDACTED}, "plain"],
    }


def test_extra_sensitive_keys() -> None:
    assert scrub({"ssn": "123", "name": "x"}, extra_keys=["ssn"]) == {
        "ssn": REDACTED,
        "name": "x",
    }


@pytest.mark.parametrize(
    ("text", "secret"),
    [
        ("login failed for password=hunter2 user=bob", "hunter2"),
        ('config {"api_key": "abc123secret"}', "abc123secret"),
        ("DB_PASSWORD='p@ss w0rd'", "p@ss"),
        ("Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig", "eyJhbGciOiJIUzI1NiJ9"),
        ("connect postgresql://app:s3cr3t@db:5432/x failed", "s3cr3t"),
        ("key tb_0123abcd_" + "x" * 43 + " rejected", "x" * 43),
        ("aws AKIAIOSFODNN7EXAMPLE leaked", "AKIAIOSFODNN7EXAMPLE"),
        ("gh token ghp_" + "a" * 36, "a" * 36),
        ("openai sk-" + "b" * 40, "b" * 40),
        ("-----BEGIN RSA PRIVATE KEY-----\nMIIabc\n-----END RSA PRIVATE KEY-----", "MIIabc"),
        ("url?access_token=zzz123&x=1", "zzz123"),
    ],
)
def test_scrub_text_removes_secrets(text: str, secret: str) -> None:
    cleaned = scrub_text(text)
    assert secret not in cleaned
    assert REDACTED in cleaned


def test_scrub_text_leaves_normal_errors_alone() -> None:
    text = "KeyError: 'region' while reading config.yaml line 12 for author bob"
    assert scrub_text(text) == text
