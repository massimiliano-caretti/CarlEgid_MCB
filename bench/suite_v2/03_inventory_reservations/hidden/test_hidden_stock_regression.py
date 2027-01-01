import pytest

from warehouse import Order, OrderLine, OrderService, OutOfStock, StockLedger


def test_receive_validation():
    with pytest.raises(ValueError):
        StockLedger().receive("X", 0)


def test_out_of_stock_details():
    stock = StockLedger()
    stock.receive("X", 1)
    with pytest.raises(OutOfStock) as info:
        OrderService(stock).place([("X", 2)])
    assert (info.value.sku, info.value.requested, info.value.available) == ("X", 2, 1)


def test_status_transitions():
    stock = StockLedger()
    stock.receive("X", 3)
    service = OrderService(stock)
    order = service.place([("X", 1)])
    service.cancel(order)
    assert order.status == "cancelled"
    with pytest.raises(ValueError):
        service.ship(order)


def test_order_constructor():
    order = Order([OrderLine("X", 1)])
    assert order.status == "open" and order.id.startswith("ORD-")
