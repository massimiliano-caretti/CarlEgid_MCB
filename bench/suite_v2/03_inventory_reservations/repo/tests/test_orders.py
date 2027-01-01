import pytest

from warehouse import OrderService, OutOfStock, StockLedger


def test_single_order_lifecycle():
    stock = StockLedger()
    stock.receive("SKU-1", 10)
    service = OrderService(stock)
    order = service.place([("SKU-1", 4)])
    assert stock.available("SKU-1") == 6
    service.ship(order)
    assert stock.on_hand("SKU-1") == 6 and stock.available("SKU-1") == 6


def test_out_of_stock():
    stock = StockLedger()
    stock.receive("SKU-1", 2)
    with pytest.raises(OutOfStock):
        OrderService(stock).place([("SKU-1", 3)])
