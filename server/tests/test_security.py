import hashlib

from app.core.security import (
    generate_api_key,
    hash_api_key,
    parse_prefix,
    verify_api_key,
)


def test_generated_key_has_prefix_and_matching_hash() -> None:
    key = generate_api_key()
    assert key.key.startswith(f"tb_{key.prefix}_")
    assert key.hash == hashlib.sha256(key.key.encode()).hexdigest()
    assert key.key not in key.hash


def test_keys_are_unique() -> None:
    keys = {generate_api_key().key for _ in range(100)}
    assert len(keys) == 100


def test_verify_api_key() -> None:
    key = generate_api_key()
    assert verify_api_key(key.key, key.hash)
    assert not verify_api_key(key.key + "x", key.hash)
    assert not verify_api_key("", key.hash)


def test_parse_prefix_rejects_malformed_keys() -> None:
    assert parse_prefix("tb_0123abcd_secret") == "0123abcd"
    assert parse_prefix("tb_0123abcd_secret_with_underscores") == "0123abcd"
    for bad in ["", "tb_", "xx_0123abcd_secret", "tb_short_secret", "no-underscores"]:
        assert parse_prefix(bad) is None


def test_hash_is_hex_sha256() -> None:
    assert len(hash_api_key("anything")) == 64
