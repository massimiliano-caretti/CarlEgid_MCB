from warehouse import OrderService, StockLedger


def _setup():
    stock = StockLedger()
    stock.receive("SKU-1", 10)
    stock.receive("SKU-2", 5)
    return stock, OrderService(stock)


def test_two_orders_same_sku():
    stock, service = _setup()
    a = service.place([("SKU-1", 3)])
    b = service.place([("SKU-1", 2)])
    assert a.id != b.id
    assert stock.available("SKU-1") == 5
    service.cancel(a)
    assert stock.available("SKU-1") == 8
    service.ship(b)
    assert stock.on_hand("SKU-1") == 8 and stock.available("SKU-1") == 8


def test_many_orders_unique_ids():
    _, service = _setup()
    ids = {service.place([("SKU-2", 1)]).id for _ in range(5)}
    assert len(ids) == 5


def test_failed_order_does_not_release_others():
    stock, service = _setup()
    service.place([("SKU-1", 6)])
    try:
        service.place([("SKU-1", 3), ("SKU-2", 9)])
    except Exception:
        pass
    assert stock.available("SKU-1") == 4
    assert stock.available("SKU-2") == 5
