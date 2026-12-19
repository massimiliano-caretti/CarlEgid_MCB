from i18n.messages import CATALOG
from files.ops import load


def test_load():
    assert load({"a": "x"}, "a") == "x"
    assert load({}, "b") == "Not found."
    assert load({}, "b", "it") == "Non trovato."


def test_catalog_has_both_languages():
    assert set(CATALOG["en"]) == set(CATALOG["it"])
    assert len(CATALOG["en"]) >= 2
