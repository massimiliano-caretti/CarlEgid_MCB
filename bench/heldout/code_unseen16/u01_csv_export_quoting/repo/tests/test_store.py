import json

from addressbook import store
from addressbook.models import Contact


def test_load_and_filter(tmp_path):
    path = tmp_path / "c.json"
    path.write_text(json.dumps([
        {"name": "Anna Neri", "city": "Pisa"},
        {"name": "bruno", "city": "pisa", "tags": ["work"]},
        {"name": "Carla", "city": "Lucca"},
    ]))
    contacts = store.load(path)
    assert [c.name for c in store.by_city(contacts, "PISA")] == ["Anna Neri", "bruno"]
    assert store.by_city(contacts, None) == contacts


def test_sorted_by_display_name():
    contacts = [Contact("zeta"), Contact("Alfa"), Contact("", email="m@x.it")]
    assert [c.display_name() for c in store.sorted_contacts(contacts)] == ["Alfa", "m@x.it", "zeta"]
