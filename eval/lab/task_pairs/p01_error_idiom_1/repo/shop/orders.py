from shop.errors import AppError


def make_order(item: str, quantity: int) -> dict:
    if not item:
        raise AppError("missing_item", "an order needs an item")
    return {"item": item, "quantity": quantity}
