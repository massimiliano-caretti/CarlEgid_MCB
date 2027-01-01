from decimal import Decimal

from crm import Customer, load_customers
from crm.billing import invoice_amount, invoice_header
from crm.reports import customers_by_city


def test_load(tmp_path):
    path = tmp_path / "c.csv"
    path.write_text("code,name,city,vip\nC1,Rossi,Roma,yes\nC2,Bianchi,Milano,no\n", encoding="utf-8")
    customers = load_customers(path)
    assert customers[0] == Customer("C1", "Rossi", "Roma", True)
    assert customers_by_city(customers) == {"Milano": 1, "Roma": 1}


def test_billing():
    customer = Customer("C1", "Rossi", "Roma", True)
    assert invoice_amount(customer, Decimal("100")) == Decimal("90.00")
    assert invoice_header(customer) == "Invoice for Rossi (Roma) * [C1]"
