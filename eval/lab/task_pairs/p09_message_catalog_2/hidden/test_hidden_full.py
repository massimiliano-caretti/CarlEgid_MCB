from i18n.messages import CATALOG
from files.ops import save


def test_full():
    store = {"a": 1, "b": 2, "c": 3}
    assert save(store, "d", "x") == "Too many files." and "d" not in store
    assert save(store, "d", "x", "it") == "Troppi file."
    assert save(store, "a", "y") == "Saved." and store["a"] == "y"


def test_catalog_has_both_languages():
    assert set(CATALOG["en"]) == set(CATALOG["it"])
