from weblogs.parse import Record
from weblogs.report import render
from weblogs.stats import p95, p95_latency_by_path, top_paths, visitors_per_day


def rec(day, ip, path, ms):
    return Record(f"2026-06-{day:02d}T08:00:00Z", ip, "GET", path, 200, ms)


RECORDS = [rec(2, "a", "/z", 5), rec(1, "b", "/y", 7), rec(1, "a", "/z", 9), rec(3, "c", "/x", 1),
           rec(1, "a", "/y", 3), rec(2, "b", "/x", 4), rec(2, "a", "/w", 100)] + \
          [rec(1, f"ip{i}", "/many", i) for i in range(1, 41)]


def test_top_paths_ties_and_limit():
    assert top_paths(RECORDS, 4) == [("/many", 40), ("/x", 2), ("/y", 2), ("/z", 2)]
    assert top_paths(RECORDS, 0) == []
    assert top_paths([], 3) == []


def test_p95_first_appearance_order():
    assert list(p95_latency_by_path(RECORDS)) == ["/z", "/y", "/x", "/w", "/many"]
    assert p95_latency_by_path(RECORDS) == {"/z": 9, "/y": 7, "/x": 4, "/w": 100, "/many": 38}
    assert p95_latency_by_path(RECORDS, min_requests=2) == {"/z": 9, "/y": 7, "/x": 4, "/many": 38}
    assert p95([3, 1, 2]) == 3 and p95(list(range(1, 101))) == 95


def test_visitors_in_date_order():
    assert visitors_per_day(RECORDS) == [("2026-06-01", 42), ("2026-06-02", 2), ("2026-06-03", 1)]
    assert visitors_per_day([]) == []


def test_report_text():
    text = render(RECORDS)
    assert text.startswith("Top paths:\n       40  /many\n")
    assert "p95 latency (ms):\n       38  /many\n" in text
    assert text.endswith("Visitors per day:\n  2026-06-01  42\n  2026-06-02  2\n  2026-06-03  1\n")
