"""The spreadsheet's charts, conditional formats and frozen panes in the .xlsx export, reopened with openpyxl: real
charts linked to the cells (columns, horizontal bars, line, pie, area, scatter) in the page's colours, the legend
below, axes shown; the printed page fitted to the paper with the frozen rows repeated; read back the same way."""

from __future__ import annotations

import io
import json
import zipfile

import pytest

from engine.assistant.artifacts.kinds import sheet_xlsx_charts, spreadsheet
from engine.assistant.artifacts.kinds.sheet_extras import clean_extras
from engine.assistant.artifacts.kinds.theme import LIGHT_COLOURS

openpyxl = pytest.importorskip("openpyxl")

CELLS = {"A1": {"v": "Month"}, "B1": {"v": "North"}, "C1": {"v": "South"}, "D1": {"v": "West"},
         **{f"A{r}": {"v": m} for r, m in zip(range(2, 8), ("Jan", "Feb", "Mar", "Apr", "May", "Jun"))},
         **{f"B{r}": {"v": 100 + r * 7} for r in range(2, 8)}, **{f"C{r}": {"v": 80 + r * 9} for r in range(2, 8)},
         **{f"D{r}": {"v": 60 + r * 3} for r in range(2, 8)}}


def _book(**sheet) -> dict:
    return {"sheets": [{"name": "Sales", "cells": CELLS, **sheet}], "active": 0}


def _opened(book: dict):
    result = spreadsheet.EXPORTS["xlsx"].run({"sheet.json": json.dumps(book).encode()}, "Sales")
    assert result.ok
    return openpyxl.load_workbook(io.BytesIO(result.content))["Sales"], result.content


def test_every_chart_type_is_a_real_linked_chart_in_the_page_colours():
    charts = [{"type": kind, "range": "A1:C7", "title": f"T {kind}", "at": f"F{2 + i * 18}", "w": 420, "h": 260}
              for i, kind in enumerate(("bar", "barh", "line", "pie", "area", "scatter"))]
    sheet, data = _opened(_book(charts=charts))
    made = sheet._charts
    assert [type(chart).__name__ for chart in made] == ["BarChart", "BarChart", "LineChart", "PieChart", "AreaChart",
                                                        "ScatterChart"]
    assert [made[0].type, made[1].type] == ["col", "bar"]
    first = LIGHT_COLOURS["s1"].lstrip("#").upper()
    assert made[0].series[0].graphicalProperties.solidFill.srgbClr == first
    assert made[2].series[1].graphicalProperties.line.solidFill.srgbClr == LIGHT_COLOURS["s2"].lstrip("#").upper()
    assert len(made[3].series) == 1 and len(made[3].series[0].dPt) == 6        # a pie: one series, a colour per slice
    for chart in made:
        refs = chart.series[0].val or chart.series[0].yVal
        assert refs.numRef.f.startswith("'Sales'!$B$2") or refs.numRef.f.startswith("Sales!$B$2")
        assert chart.legend is not None and chart.legend.position == "b"
    with zipfile.ZipFile(io.BytesIO(data)) as files:                  # axes written as shown (Excel hides unset ones)
        xml = [files.read(name).decode() for name in sorted(files.namelist()) if name.startswith("xl/charts/chart")]
    assert len(xml) == 6
    assert all(text.count('<delete val="0"/>') == 2 for text in xml if "<pieChart>" not in text)


def test_charts_read_back_with_type_series_title_and_stacking():
    charts = [{"type": "barh", "range": "A1:D7", "title": "Regions", "at": "F2", "w": 400, "h": 280, "stacked": True},
              {"type": "line", "range": "A1:D7", "series": ["D"], "at": "F20", "w": 400, "h": 240}]
    _, data = _opened(_book(charts=charts))
    from engine.assistant.artifacts.kinds.sheet_xlsx import xlsx_to_book
    back = xlsx_to_book(data)["sheets"][0]["charts"]
    assert back[0] == {"type": "barh", "range": "A1:D7", "title": "Regions", "at": "F2", "w": 400, "h": 280,
                       "stacked": True}
    assert back[1]["type"] == "line" and back[1]["series"] == ["D"] and back[1]["range"] == "A1:D7"
    single = openpyxl.load_workbook(io.BytesIO(data))["Sales"]._charts[1]
    assert single.legend is None                                    # one series: no legend, as in the page
    cat = single.series[0].cat
    assert (cat.numRef or cat.strRef).f.endswith("$A$2:$A$7")       # the categories kept with a chosen series


def test_conditional_formats_and_frozen_panes_reach_the_xlsx_and_its_printed_page():
    cf = [{"range": "B2:B7", "type": "gt", "value": 130, "fill": "#c8f0d8", "color": "#14532d", "b": True},
          {"range": "C2:C7", "type": "scale", "colors": ["#ffffff", "#fde68a", "#b45309"]},
          {"range": "D2:D7", "type": "bar", "color": "#2a78d6"},
          {"range": "A2:A7", "type": "text", "text": "a"}, {"range": "B2:D7", "type": "top", "n": 3}]
    sheet, data = _opened(_book(cf=cf, freeze=1, freezeCols=1,
                                charts=[{"type": "bar", "range": "A1:C7", "at": "F2", "w": 480, "h": 300}]))
    assert sheet.freeze_panes == "B2"
    types = sorted(rule.type for found in sheet.conditional_formatting for rule in found.rules)
    assert types == ["cellIs", "colorScale", "dataBar", "expression", "top10"]
    assert sheet.print_title_rows == "$1:$1" and sheet.print_title_cols == "$A:$A"
    assert sheet.sheet_properties.pageSetUpPr.fitToPage and sheet.page_setup.fitToWidth == 1
    assert sheet.page_setup.orientation == "landscape"               # cells and chart wider than a portrait page
    from engine.assistant.artifacts.kinds.sheet_xlsx import xlsx_to_book
    back = xlsx_to_book(data)["sheets"][0]
    assert back["freeze"] == 1 and back["freezeCols"] == 1
    assert [rule["type"] for rule in back["cf"]] == ["gt", "scale", "bar", "text", "top"]
    assert back["cf"][0]["fill"] == "#c8f0d8" and back["cf"][0]["b"] is True
    assert back["cf"][1]["colors"] == ["#ffffff", "#fde68a", "#b45309"]


def test_a_long_sheet_breaks_pages_before_a_chart_rather_than_through_it():
    sheet = {"cells": {f"A{r}": {"v": r} for r in range(1, 200)},
             "charts": [{"type": "line", "range": "A1:B9", "at": "C30", "w": 400, "h": 300}]}
    assert sheet_xlsx_charts._chart_breaks(clean_extras(sheet) | {"cells": sheet["cells"]}, 900) == [29]
    assert sheet_xlsx_charts._chart_breaks({"charts": [{"at": "C2", "h": 300}]}, 900) == []


def test_horizontal_bars_are_cleaned_from_the_words_a_model_writes():
    found = clean_extras({"charts": [{"type": "orizzontale", "range": "a1:b5", "stacked": True},
                                     {"type": "column", "range": "A1:B5"}]})["charts"]
    assert [(chart["type"], chart.get("stacked")) for chart in found] == [("barh", True), ("bar", None)]
