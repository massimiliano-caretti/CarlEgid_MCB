"""The dashboard kind: data files and chart specs drawn as inline SVG, untrusted data kept inert, the page script
given every chart (its rows, the connector sources, the filters), the new marks (area, stacked bars, trend line, KPI
tiles, grouped values) and the capabilities a connector source needs."""

from __future__ import annotations

import json

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds.dashboard import KIND, needed_capabilities
from engine.assistant.artifacts.kinds.dashboard_data import aggregate, kpi_value, number, read_rows, sources_of
from engine.assistant.artifacts.kinds.dashboard_svg import cell, chart_body, nice_ticks, pie_slices, trend_line
from tests.support.kind_pages import whole

CSV = "month;revenue;cost\nJan;120;80\nFeb;150;95\nMar;90;70\n"
CHARTS = [{"type": "bar", "title": "Bars", "data": "data/sales.csv", "x": "month", "y": ["revenue", "cost"]},
          {"type": "line", "title": "Line", "data": "data/sales.csv", "x": "month", "y": "revenue"},
          {"type": "scatter", "data": "data/sales.csv", "x": "cost", "y": "revenue"},
          {"type": "pie", "data": "data/sales.csv", "x": "month", "y": "revenue"},
          {"type": "table", "data": "data/sales.csv", "columns": ["month", "cost"]}]


def source(charts=CHARTS, data=CSV, **spec):
    return {"dashboard.json": json.dumps({"title": "Sales", "charts": charts, **spec}), "data/sales.csv": data}


def test_svg_contains_every_series(parse_html):
    files = kinds.render("dashboard", source())
    parsed = parse_html(whole(files))
    assert parsed.count("figure") == 5 and parsed.count("svg") == 4 and parsed.self_contained()
    assert parsed.count("path", **{"class": "series-1"}) == 3 + 1 + 1          # bars, the line, a pie slice
    assert parsed.count("path", **{"class": "series-2"}) == 3 + 1
    assert parsed.count("circle", **{"class": "line"}) == 0
    assert parsed.count("circle", **{"class": "dot"}) == 3 + 3                  # line markers + scatter points
    html = files["index.html"].decode()
    assert "<title>revenue · Feb: 150</title>" in html and "<title>cost · Mar: 70</title>" in html
    assert parsed.count("ul", **{"class": "legend"}) == 2                       # two series, and the pie
    island = next(json.loads(script) for script in parsed.scripts if script.startswith('{"charts"'))
    assert [chart["type"] for chart in island["charts"]] == ["bar", "line", "scatter", "pie", "table"]
    assert island["rows"]["data/sales.csv"][0] == {"month": "Jan", "revenue": 120, "cost": 80}
    assert island["sources"] == [] and island["filters"] == [] and island["refresh"] == 0
    assert parsed.count("table", **{"class": "data-table"}) == 1                # the data view of data/sales.csv
    assert any("data-filter" in script for script in parsed.scripts)          # its sort / filter script
    assert files["data/sales.csv"] == CSV.replace(";", ",").encode()            # rewritten as plain CSV


def test_untrusted_data_is_escaped(parse_html):
    data = 'month,revenue\n"</script><script>alert(1)</script>",5\n"<img src=x onerror=alert(1)>",3\n'
    charts = [{"type": "bar", "title": "<b>t</b>", "data": "data/sales.csv", "x": "month", "y": "revenue"},
              {"type": "table", "data": "data/sales.csv"},
              {"type": "line", "collection": "</script><script>alert(2)</script>", "x": "month", "y": "revenue"}]
    parsed = parse_html(whole(kinds.render("dashboard", source(charts, data, description="<i>d</i>"))))
    assert parsed.count("img") == 0 and parsed.count("b") == 0 and parsed.count("i") == 0
    code = [script for script in parsed.scripts if not script.startswith("{")]
    assert len(code) == 1                                                 # the kind's scripts, the JSON islands aside
    island = next(json.loads(script) for script in parsed.scripts if script.startswith('{"charts"'))
    assert island["charts"][2]["collection"] == "</script><script>alert(2)</script>"


def test_live_chart_gets_the_bridge_script(parse_html):
    charts = [{"type": "bar", "collection": "sales", "x": "month", "y": "revenue"}]
    parsed = parse_html(whole(kinds.render("dashboard", source(charts))))
    island = next(json.loads(script) for script in parsed.scripts if script.startswith('{"charts"'))
    assert island["charts"] == [{"index": 0, "type": "bar", "collection": "sales", "x": "month", "y": "revenue"}]
    assert island["rows"] == {} and island["cache"] == "_dashboard_cache"
    code = "".join(parsed.scripts)
    assert "window.carlegid.db" in code and "connectors.call" in code and "CarlEgidDashboardDraw" in code
    assert "No data yet" in "".join(parsed.text) and "db · sales" in "".join(parsed.text)


def test_validate_names_the_problems():
    assert KIND.validate({}) == ["a dashboard needs dashboard.json or data.csv (with a line like chart: bar x=month "
                                 "y=revenue)"]
    assert KIND.validate(source()) == []
    found = KIND.validate(source([{"type": "bar", "data": "data/sales.csv", "x": "month", "y": "profit"},
                                  {"type": "radar", "data": "nope.csv", "x": "m"}]))
    assert len(found) == 4 and found[-1] == "(and 1 more)"                     # at most 3, short
    assert any("type must be one of" in problem for problem in found)
    assert not any("nope.csv" in problem for problem in found)               # repaired: the only data file
    assert any("column profit is not in data/sales.csv" in problem for problem in found)


def test_data_reading():
    assert read_rows(CSV, "a.csv")[0] == {"month": "Jan", "revenue": 120.0, "cost": 80.0}
    assert read_rows('{"columns": ["a", "b"], "rows": [[1, 2]]}', "x.json") == [{"a": 1, "b": 2}]
    assert read_rows('[{"a": 1}, 3]', "x.json") == [{"a": 1}]
    assert read_rows("{", "x.json") == []
    assert number("1e3") == 1000.0 and number("abc") is None and number(True) is None and number("nan") is None


def test_pie_folds_a_ninth_slice_into_other():
    rows = [{"k": f"p{i}", "v": 10 - i} for i in range(10)]
    slices = pie_slices(rows, "k", "v")
    assert len(slices) == 8 and slices[-1] == ("Other", 3 + 2 + 1)


def test_ticks_cover_the_domain():
    ticks = nice_ticks(0, 183)
    assert ticks[0] == 0 and ticks[-1] >= 183 and len(ticks) <= 8
    assert nice_ticks(5, 5)[0] <= 5 <= nice_ticks(5, 5)[-1]


def test_exports():
    assert kinds.export("dashboard", "json", source()).content.startswith(b'{"title"')
    assert kinds.export("dashboard", "html", source()).ok


def test_csv_export_of_a_stored_version():
    """A stored version holds bytes: the CSV export used to call .encode on them (HTTP 500)."""
    stored = {path: text.encode("utf-8") for path, text in source().items()}
    result = kinds.export("dashboard", "csv", stored)
    assert result.ok and result.content == CSV.replace(";", ",").encode("utf-8")      # normalized to commas
    assert kinds.export("dashboard", "csv", source()).content == result.content


def test_simple_sources_of_a_small_model():
    sloppy = "```csv\n# chart: linee x=Mese y=entrate;uscite title=Andamento\nMese;Entrate;Uscite\nGen;4.200,50;3100\nFeb;3900;3.300\n```"
    files, removed = kinds.render_parts("dashboard", {"data.csv": sloppy})
    spec = json.loads(files["dashboard.json"])
    assert files["data.csv"].decode() == "Mese,Entrate,Uscite\nGen,4200.5,3100\nFeb,3900,3300\n" and removed == []
    assert spec["charts"] == [{"type": "line", "data": "data.csv", "title": "Andamento", "x": "Mese",
                               "y": ["Entrate", "Uscite"]}]
    hinted, removed = kinds.render_parts("dashboard", {"vendite.csv": "zona,pezzi\nnord,5\nsud,7\n",
                                                       "dashboard.txt": "chart: torta x=zona y=pezzi\ntabella"})
    assert removed == ["dashboard.txt"] and [c["type"] for c in json.loads(hinted["dashboard.json"])["charts"]] == [
        "pie", "table"]
    auto = json.loads(kinds.render("dashboard", {"data.csv": "city,people\nRome,3\nMilan,2\n"})["dashboard.json"])
    assert auto["charts"] == [{"type": "bar", "data": "data.csv", "x": "city", "y": "people"}]
    written = kinds.render("dashboard", {"data.csv": "a,b\nx,1\n", "dashboard.json": "chart: bar x=A y=B"})
    assert json.loads(written["dashboard.json"])["charts"][0]["x"] == "a"
    fenced = '```json\n{"charts": [{"type": "bar", "data": "data.csv", "x": "A", "y": "B",},]}\n```'
    assert KIND.validate({"data.csv": "a,b\nx,1\n", "dashboard.json": fenced}) == []


def test_content_with_chart_lines_and_the_csv_together():
    text = "chart: barre x=prodotto y=vendite\nprodotto;vendite\nmele;12,5\npere;7\n"
    files = kinds.render("dashboard", {"dashboard.json": text})
    assert files["data.csv"] == b"prodotto,vendite\nmele,12.5\npere,7\n"
    assert json.loads(files["dashboard.json"])["charts"] == [{"type": "bar", "data": "data.csv", "x": "prodotto",
                                                              "y": "vendite"}]


SOURCES = [{"id": "tasks", "connector": "Todoist", "operation": "list_tasks", "args": {"filter": "today"}}]


def test_a_connector_source_is_drawn_by_the_page_and_named_under_its_chart(parse_html):
    charts = [{"type": "bar", "title": "By project", "source": "tasks", "x": "project", "agg": "count"},
              {"type": "kpi", "title": "Open", "source": "tasks", "agg": "count"}]
    spec = source(charts, sources=SOURCES, filters=[{"type": "date", "column": "due"}, {"type": "bogus"}],
                  refresh=300)
    assert KIND.validate(spec) == []
    parsed = parse_html(kinds.render("dashboard", spec)["index.html"])
    island = next(json.loads(script) for script in parsed.scripts if script.startswith('{"charts"'))
    assert island["sources"] == [{"id": "tasks", "connector": "todoist", "operation": "list_tasks",
                                  "args": {"filter": "today"}, "path": ""}]
    assert island["filters"] == [{"type": "date", "column": "due", "label": ""}] and island["refresh"] == 300
    text = "".join(parsed.text)
    assert 'todoist · list_tasks {"filter": "today"} count' in text                  # the query, on demand
    assert parsed.count("div", **{"class": "kpis"}) == 1                              # the KPI tile row
    assert KIND.validate(source([{"type": "bar", "source": "nope", "x": "a"}], sources=SOURCES))[0].endswith(
        "source nope is not among the sources")


def test_the_capabilities_a_source_needs():
    files = {"dashboard.json": json.dumps({"charts": [{"type": "kpi", "source": "tasks"}], "sources": SOURCES})}
    assert needed_capabilities(files) == {"connectors": ["todoist"], "db": True}
    assert needed_capabilities({"dashboard.json": json.dumps({"charts": [{"type": "bar", "collection": "c"}]})}) == {
        "db": True}
    assert needed_capabilities({"data.csv": "a,b\nx,1\n"}) == {} and needed_capabilities({"dashboard.json": "{"}) == {}
    assert kinds.declared("dashboard", {"connectors": ["github"]}, files) == {"connectors": ["github", "todoist"],
                                                                              "db": True}
    assert kinds.declared("dashboard", None, {"data.csv": "a,b\nx,1\n"}) is None
    assert sources_of({"sources": [{"id": "bad id", "connector": "x", "operation": "y"}, "z"]}) == {}


def test_lines_of_a_small_model_name_sources_filters_and_the_new_charts():
    text = ("source: tasks connector=todoist operation=list_tasks filter=today\n"
            "chart: barre source=tasks x=project agg=conta title=Per progetto\n"
            "chart: kpi source=tasks agg=count title=Aperti\n"
            "filter: date column=due\nchart: aree x=mese y=entrate\nchart: impilate x=mese y=entrate,uscite\n"
            "chart: trend x=uscite y=entrate\nmese;entrate;uscite\ngen;10;4\nfeb;12;5\n")
    files = kinds.render("dashboard", {"dashboard.json": text})
    spec = json.loads(files["dashboard.json"])
    assert spec["sources"] == [{"id": "tasks", "connector": "todoist", "operation": "list_tasks",
                                "args": {"filter": "today"}}]
    assert spec["filters"] == [{"type": "date", "column": "due"}]
    assert spec["charts"][0] == {"type": "bar", "source": "tasks", "agg": "count", "title": "Per progetto",
                                 "x": "project"}
    assert spec["charts"][1] == {"type": "kpi", "source": "tasks", "agg": "count", "title": "Aperti"}
    assert [c["type"] for c in spec["charts"][2:]] == ["area", "bar", "scatter"]
    assert spec["charts"][3]["stacked"] is True and spec["charts"][4]["trend"] is True
    assert files["data.csv"] == b"mese,entrate,uscite\ngen,10,4\nfeb,12,5\n"


def test_new_marks_and_whole_numbers():
    rows = [{"m": "a", "r": 4200, "c": -5}, {"m": "b", "r": 10.5, "c": 3}]
    stacked = chart_body({"type": "bar", "x": "m", "y": ["r", "c"], "stacked": True}, rows)
    assert stacked.count('class="bar series-') == 4
    assert chart_body({"type": "area", "x": "m", "y": "r"}, rows).count('<path class="area series-1"') == 1
    assert chart_body({"type": "scatter", "x": "c", "y": "r", "trend": True}, rows).count(
        '<line class="trend series-1"') == 1
    table = chart_body({"type": "table"}, [{"v": 4200.0, "w": 0.1 + 0.2}])
    assert "<td>4200</td>" in table and "4200.0" not in table and "<td>0.3</td>" in table
    assert cell(3.0) == "3" and cell(None) == "" and cell("x") == "x"
    kpi = chart_body({"type": "kpi", "y": "r", "agg": "last", "unit": "€"}, rows)
    assert ">10.5<" in kpi and "kpi-delta down" in kpi and "€" in kpi
    assert read_rows("a,b\n4200,1.0\n", "x.csv") == [{"a": 4200, "b": 1.0}]
    assert isinstance(read_rows("a\n4200\n", "x.csv")[0]["a"], int)


def test_grouping_kpis_and_trend():
    rows = [{"p": "x", "v": 1}, {"p": "y", "v": 2}, {"p": "x", "v": 3}]
    assert aggregate(rows, {"type": "bar", "x": "p", "y": "v", "agg": "sum"}) == ([{"p": "x", "v": 4.0},
                                                                                  {"p": "y", "v": 2.0}], ["v"])
    assert aggregate(rows, {"type": "pie", "x": "p", "agg": "count"})[0] == [{"p": "x", "count": 2.0},
                                                                            {"p": "y", "count": 1.0}]
    assert aggregate(rows, {"type": "bar", "x": "p", "y": "v"}) == (rows, ["v"])
    assert kpi_value(rows, {"y": "v", "agg": "avg"}) == (2.0, None)
    assert kpi_value(rows, {"y": "v", "agg": "last"}) == (3.0, 2.0) and kpi_value(rows, {}) == (3.0, None)
    assert trend_line([0, 1, 2], [1, 3, 5]) == (2.0, 1.0) and trend_line([1, 1], [1, 2]) is None


def test_the_trend_line_is_cut_at_the_plot_edges_keeping_its_slope():
    from engine.assistant.artifacts.kinds.dashboard_svg import clipped
    (ax, ay), (bx, by) = clipped((2.0, 0.0), (0.0, 10.0), (0.0, 10.0))
    assert (ax, ay, bx, by) == (0.0, 0.0, 5.0, 10.0)                     # leaves through the top at x = 5
    assert clipped((0.0, 20.0), (0.0, 1.0), (0.0, 10.0)) is None
