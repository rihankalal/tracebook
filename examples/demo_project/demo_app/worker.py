import threading


def _sync_inventory() -> None:
    raise RuntimeError("inventory service returned 503")


def run_background_sync() -> None:
    # An uncaught exception in a thread is reported through threading.excepthook.
    thread = threading.Thread(target=_sync_inventory, name="inventory-sync")
    thread.start()
    thread.join()
