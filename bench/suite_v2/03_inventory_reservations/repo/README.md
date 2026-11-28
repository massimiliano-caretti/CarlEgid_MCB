# warehouse

Stock ledger with order reservations.

- `StockLedger.receive(sku, qty)` adds stock
- `OrderService.place(lines)` reserves the quantities of a new order
- `OrderService.cancel(order)` releases them, `OrderService.ship(order)` removes them from stock
