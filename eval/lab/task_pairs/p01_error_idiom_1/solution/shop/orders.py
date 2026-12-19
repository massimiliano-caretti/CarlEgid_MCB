from shop.errors import AppError


def make_order(item: str, quantity: int) -> dict:
    if not item:
        raise AppError("missing_item", "an order needs an item")
    if quantity <= 0:
        raise AppError("bad_quantity", "the quantity must be positive")
    return {"item": item, "quantity": quantity}
