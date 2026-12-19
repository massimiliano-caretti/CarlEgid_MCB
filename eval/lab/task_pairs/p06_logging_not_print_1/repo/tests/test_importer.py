from tool.importer import import_rows


def test_import():
    assert import_rows([{"id": 1}, {}]) == [{"id": 1}]
