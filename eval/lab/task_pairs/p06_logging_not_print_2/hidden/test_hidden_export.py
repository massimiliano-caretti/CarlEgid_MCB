import logging

from tool.exporter import export_rows


def test_warns(caplog):
    with caplog.at_level(logging.WARNING):
        assert export_rows([{"id": 1}, {"id": 2, "name": "b"}, {"id": 3}]) == ["1", "2", "3"]
    assert any("2" in r.getMessage() and r.name.startswith("tool.") for r in caplog.records)
