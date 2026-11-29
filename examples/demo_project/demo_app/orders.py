import json
import logging

import tracebook_client as tracebook

log = logging.getLogger("demo_app.orders")


@tracebook.track
def process_order(order_id: int, quantity: int) -> dict:
    if quantity < 0:
        raise ValueError(f"Order {order_id} has negative quantity {quantity}")
    return {"order_id": order_id, "quantity": quantity}


def charge(order_id: int, elapsed_ms: int) -> None:
    # Reported through the logging handler: a plain ERROR log with no exception.
    log.error("Payment gateway timeout for order %s after %d ms", order_id, elapsed_ms)


def parse_webhook(body: str) -> dict:
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        # Reported through the logging handler, as the exception it carries.
        log.exception("Could not parse webhook body")
        return {}
