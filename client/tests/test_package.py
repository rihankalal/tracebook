import tracebook_client


def test_package_imports() -> None:
    assert tracebook_client.__version__ == "0.1.0"
