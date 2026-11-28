from decimal import Decimal

from crm import Client, load_clients
from crm.billing import invoice_amount, invoice_header
from crm.reports import vip_names


def test_behaviour(tmp_path):
    path = tmp_path / "c.csv"
    path.write_text("code,name,city,vip\nC1,Rossi,Roma,YES\nC2,Verdi,Roma,no\nC3,Neri,Bari,yes\n", encoding="utf-8")
    clients = load_clients(path)
    assert [c.display_name for c in clients] == ["Rossi (Roma) *", "Verdi (Roma)", "Neri (Bari) *"]
    assert vip_names(clients) == ["Neri", "Rossi"]
    assert invoice_amount(Client("C2", "Verdi", "Roma"), Decimal("10")) == Decimal("10.00")
    assert invoice_header(Client("C9", "Gialli", "Pisa")) == "Invoice for Gialli (Pisa) [C9]"
