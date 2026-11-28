import importlib
import inspect
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_new_names():
    from crm import Client, load_clients
    from crm.client import Client as Direct
    assert Client is Direct
    assert callable(load_clients)


def test_old_module_and_names_gone():
    assert not (ROOT / "crm" / "customer.py").exists()
    with pytest.raises(ImportError):
        importlib.import_module("crm.customer")
    import crm
    assert not hasattr(crm, "Customer") and not hasattr(crm, "load_customers")


def test_no_old_name_left():
    files = list((ROOT / "crm").rglob("*.py")) + list((ROOT / "tests").rglob("*.py")) + [ROOT / "README.md"]
    for path in files:
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"\bCustomer\b|load_customers|crm\.customer\b", text), f"old name in {path.name}"


def test_parameters_renamed():
    from crm.billing import invoice_amount, invoice_header
    assert "client" in inspect.signature(invoice_amount).parameters
    assert "client" in inspect.signature(invoice_header).parameters
