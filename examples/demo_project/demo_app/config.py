SETTINGS = {"debug": False, "database_url": "postgresql://demo:hunter2@localhost/demo"}


def get_setting(name: str) -> object:
    # Bug: no default for settings that are not configured.
    return SETTINGS[name]
