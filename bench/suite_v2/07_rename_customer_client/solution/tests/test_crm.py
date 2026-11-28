from decimal import Decimal

from crm import Client, load_clients
from crm.billing import invoice_amount, invoice_header
from crm.reports import clients_by_city


def test_load(tmp_path):
    path = tmp_path / "c.csv"
    path.write_text("code,name,city,vip\nC1,Rossi,Roma,yes\nC2,Bianchi,Milano,no\n", encoding="utf-8")
    clients = load_clients(path)
    assert clients[0] == Client("C1", "Rossi", "Roma", True)
    assert clients_by_city(clients) == {"Milano": 1, "Roma": 1}


def test_billing():
    client = Client("C1", "Rossi", "Roma", True)
    assert invoice_amount(client, Decimal("100")) == Decimal("90.00")
    assert invoice_header(client) == "Invoice for Rossi (Roma) * [C1]"
