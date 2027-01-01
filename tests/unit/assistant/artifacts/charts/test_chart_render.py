"""
RG-1 readable charts in the render paths: the dashboard's and the infographic's given colours are used only when they
pass, else replaced by the theme's checked palette with a small note; no colour is ever cycled (8 categories, then
"Other"); every Vetrina example passes without a replacement.
"""

from __future__ import annotations

import json
import re

import pytest

from engine.assistant.artifacts.charts import check, palette
from engine.assistant.artifacts.examples import EXAMPLES, source
from engine.assistant.artifacts.kinds import dashboard, infographic, timeline
from engine.assistant.artifacts.kinds.dashboard_data import aggregate

GREENS = ["#2e7d32", "#388e3c", "#43a047", "#4caf50", "#66bb6a"]
CSV = "month,a,b,c,d,e\nJan,5,4,3,2,1\nFeb,6,5,4,3,2\nMar,7,6,5,4,3\n"


def _dashboard(spec: dict, csv: str = CSV) -> str:
    return dashboard.render_dashboard({"dashboard.json": json.dumps(spec), "d.csv": csv})


def _figures(html: str) -> list[str]:
    return re.findall(r"<figure[^>]*>.*?</figure>", html, re.S)


# --------------------------------------------------------------------------- #
# Dashboard
# --------------------------------------------------------------------------- #

def test_dashboard_bad_palette_is_replaced_with_a_note():
    html = _dashboard({"colors": GREENS, "charts": [
        {"type": "bar", "title": "Five greens", "data": "d.csv", "x": "month", "y": ["a", "b", "c", "d", "e"]}]})
    figure = _figures(html)[0]
    assert "--s1:" not in figure                                   # the theme's own --s1..--s8 draw it
    assert 'class="chart-note"' in figure and "too alike" in figure and check.NOTE in figure


def test_dashboard_good_palette_is_kept_on_its_card_only():
    html = _dashboard({"charts": [
        {"type": "line", "data": "d.csv", "x": "month", "y": ["a", "b"], "colours": "#1f6fd1, #c2410c"},
        {"type": "bar", "data": "d.csv", "x": "month", "y": "c"}]})
    first, second = _figures(html)
    assert 'style="--s1:#1f6fd1;--s2:#c2410c"' in first and 'class="chart-note"' not in first
    assert "style=" not in second.split(">", 1)[0]


def test_dashboard_chart_colours_win_over_the_dashboards():
    html = _dashboard({"colors": GREENS, "charts": [
        {"type": "bar", "data": "d.csv", "x": "month", "y": ["a", "b"], "palette": ["#1f6fd1", "#c2410c"]}]})
    assert "--s1:#1f6fd1" in html and 'class="chart-note"' not in html


def test_dashboard_pie_checks_its_ring_and_tables_have_no_colours():
    rows = "k,v\nA,5\nB,4\nC,3\n"
    html = dashboard.render_dashboard({"dashboard.json": json.dumps({"charts": [
        {"type": "pie", "data": "d.csv", "x": "k", "y": "v", "colors": ["#2a78d6", "#eb6834", "#2b7bd8"]},
        {"type": "table", "data": "d.csv", "colors": GREENS}]}), "d.csv": rows})
    pie, table = _figures(html)
    assert 'class="chart-note"' in pie and "#2b7bd8" in pie and 'class="chart-note"' not in table


def test_more_than_eight_series_fold_into_other():
    columns = [f"c{i}" for i in range(11)]
    rows = [{"x": "a", **{column: i + 1 for i, column in enumerate(columns)}}]
    shown, ys = aggregate(rows, {"type": "line", "x": "x", "y": columns})
    assert ys == [*columns[:7], "Other"] and shown[0]["Other"] == sum(range(8, 12))
    assert aggregate(rows, {"type": "scatter", "x": "x", "y": columns})[1] == columns     # points are not summed
    html = _dashboard({"charts": [{"type": "scatter", "data": "d.csv", "x": "a", "y": ["b", "c", "d", "e"] * 3}]})
    assert "series-9" not in html and html.count("<li><span class=\"swatch") == 8


def test_kpi_delta_text_keeps_the_ink():
    html = _dashboard({"charts": [{"type": "kpi", "data": "d.csv", "y": "a", "agg": "last"}]})
    assert '<span class="kpi-arrow">▲</span>' in html


# --------------------------------------------------------------------------- #
# Infographic and timeline
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("accent", list(infographic.SERIES))
def test_every_theme_accent_passes(accent):
    assert infographic.accent_problems(accent) == []


def test_infographic_unreadable_accent_is_replaced_with_a_note():
    page = infographic.render_page({"infographic.md": "# Sun\naccent: #ffe680\nstat: 5 | things\n"})
    assert "--ig-accent:var(--s1)" in page and 'class="chart-note"' in page and "4.5:1" in page
    kept = infographic.render_page({"infographic.md": "# Sun\naccent: #1f6fd1\nstat: 5 | things\n"})
    assert "--ig-accent:#1f6fd1" in kept and 'class="chart-note"' not in kept


def test_infographic_share_keeps_seven_parts_and_other():
    lines = "\n".join(f"share: Part {i} | {20 - i}" for i in range(12))
    page = infographic.render_page({"infographic.md": f"# Split\n{lines}\n"})
    legend = re.findall(r"<li><i style=\"--c:(var\(--s\d\))\"></i>([^<]*)", page)
    assert len(legend) == 8 and len({value for value, _ in legend}) == 8 and legend[-1][1].startswith("Other")


def test_timeline_categories_never_cycle():
    assert [timeline.slot(index, 10) for index in range(10)] == [1, 2, 3, 4, 5, 6, 7, 8, 8, 8]
    assert [timeline.slot(index, 8) for index in range(8)] == list(range(1, 9))


# --------------------------------------------------------------------------- #
# The Vetrina: every example of a charting kind passes as shipped
# --------------------------------------------------------------------------- #

CHARTING = [example for example in EXAMPLES if example.kind in ("dashboard", "infographic", "timeline")]


@pytest.mark.parametrize("example", CHARTING, ids=lambda example: example.name)
def test_vetrina_examples_pass(example):
    from engine.assistant.artifacts import kinds

    files = kinds.render(example.kind, source(example.name), title=example.title)
    page = files["index.html"].decode("utf-8")
    assert 'class="chart-note"' not in page
    used = sorted({int(n) for n in re.findall(r"(?:series-|tl-c|var\(--s)(\d)", page) if int(n)})
    assert used and max(used) <= palette.SLOTS
    for mode in palette.MODES:
        colours = [palette.categorical(mode)[n - 1] for n in used]
        assert check.check(colours, palette.surfaces(mode)["surface"], mode=mode).problems == [] or len(used) == 1
        assert all(mark["ok"] for mark in check.check(colours, palette.surfaces(mode)["bg"], mode=mode).marks)
    if example.kind == "infographic":
        assert infographic.accent_problems(infographic.load(source(example.name))["accent"]) == []
