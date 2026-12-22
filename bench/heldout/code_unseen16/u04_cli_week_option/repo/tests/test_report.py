from datetime import date

from worklog import report
from worklog.store import Entry, parse_line


def test_parse_line():
    assert parse_line("# comment") is None
    assert parse_line("2026-03-02, website, 90, home, page") == Entry(date(2026, 3, 2), "website", 90, "home, page")


def test_totals_sorted_and_filtered():
    entries = [Entry(date(2026, 3, 1), "b", 30), Entry(date(2026, 3, 2), "a", 30), Entry(date(2026, 3, 3), "c", 90),
               Entry(date(2026, 2, 1), "c", 600)]
    rows = report.totals(entries, since=date(2026, 3, 1))
    assert [(r.project, r.minutes, r.entries) for r in rows] == [("c", 90, 1), ("a", 30, 1), ("b", 30, 1)]
