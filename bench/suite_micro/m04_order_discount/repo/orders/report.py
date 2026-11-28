from .model import Order


def summary(orders: list[Order]) -> dict:
    """Number of orders and grand total (rounded to 2 decimals)."""
    return {"count": len(orders), "total": round(sum(o.total() for o in orders), 2)}
