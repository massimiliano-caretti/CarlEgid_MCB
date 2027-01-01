from weblogs.parse import parse_line, parse_lines
from weblogs.stats import p95, p95_latency_by_path, top_paths, visitors_per_day

LINES = """2026-05-04T10:00:01Z 10.0.0.1 GET /a 200 10ms
2026-05-04T10:00:02Z 10.0.0.2 GET /b?x=1 200 30ms
2026-05-04T10:00:03Z 10.0.0.1 GET /a 200 20ms
garbage line
2026-05-05T09:00:00Z 10.0.0.3 GET /b 500 90ms
""".splitlines()


def test_parse():
    assert parse_line("x") is None
    assert len(list(parse_lines(LINES))) == 4


def test_stats():
    records = list(parse_lines(LINES))
    assert top_paths(records) == [("/a", 2), ("/b", 2)]
    assert p95_latency_by_path(records) == {"/a": 20, "/b": 90}
    assert visitors_per_day(records) == [("2026-05-04", 2), ("2026-05-05", 1)]
    assert p95([5]) == 5
