import tracebook_client


def test_package_imports() -> None:
    assert tracebook_client.__version__ == "0.2.0"
    for name in ("init", "track", "TracebookHandler", "capture_exception", "flush"):
        assert hasattr(tracebook_client, name)
