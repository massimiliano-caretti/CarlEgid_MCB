from logscan.parse import parse


def test_parse_line():
    record = parse("2026-01-02T10:00:00 WARNING [db] pool almost full\n")
    assert (record.level, record.component, record.message) == ("WARNING", "db", "pool almost full")


def test_garbage_is_skipped():
    assert parse("Traceback (most recent call last):") is None
