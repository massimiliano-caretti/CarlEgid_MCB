from shop.prices import price_of
from shop.store import save


def place_order(show, seats):
    total = price_of(show) * seats
    if seats >= 10:
        total = total * 0.9
    return save(show, seats, total)
