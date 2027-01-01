"""Public functions: get_<thing>(id) for one, list_<things>() for all (sorted by id)."""
from api.data import CUSTOMERS, ORDERS


def get_order(order_id: int) -> dict | None:
    return next((o for o in ORDERS if o["id"] == order_id), None)


def list_customers() -> list[dict]:
    return [{"id": i, "name": n} for i, n in sorted(CUSTOMERS.items())]


def list_orders() -> list[dict]:
    return sorted(ORDERS, key=lambda o: o["id"])


def get_customer(customer_id: int) -> dict | None:
    name = CUSTOMERS.get(customer_id)
    return None if name is None else {"id": customer_id, "name": name}
