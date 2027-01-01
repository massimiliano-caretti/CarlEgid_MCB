import logging

from tool.importer import import_rows


def test_warns(caplog):
    with caplog.at_level(logging.WARNING):
        assert import_rows([{"id": 1}, {}, {}]) == [{"id": 1}]
    assert any("2" in r.getMessage() and r.name.startswith("tool.") for r in caplog.records)
