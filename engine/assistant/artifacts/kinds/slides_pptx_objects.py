"""
A slide's charts and shapes in the .pptx, native (slides_pptx_build.py calls it; python-pptx is there): a chart is a
real PowerPoint chart (clustered, stacked or 100% stacked column or bar, line with markers, pie, doughnut) with its
data inside and its own axis titles, so it is edited in PowerPoint, LibreOffice or Keynote; rect, rounded and ellipse
are auto shapes with their text, turned by their rot (the shape's own rotation, about its middle as in the page); a
line or an arrow is a straight connector (an arrow has its triangle end). Placed where the page puts them, in the theme's
colours (the accent, then slides_layouts.series_colours; ink, muted, surface as the theme has them).

  draw(page, objects, colours, theme)
"""

from __future__ import annotations

from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Pt

from engine.assistant.artifacts.kinds.slides_layouts import series_colours
from engine.assistant.artifacts.kinds.slides_objects import LINES, number, on_colour

WIDE, HIGH = 12192000, 6858000                    # the slide in EMU (slides_pptx_build.WIDE / HIGH)
TYPES = {"column": XL_CHART_TYPE.COLUMN_CLUSTERED, "bar": XL_CHART_TYPE.BAR_CLUSTERED,
         "line": XL_CHART_TYPE.LINE_MARKERS, "pie": XL_CHART_TYPE.PIE, "donut": XL_CHART_TYPE.DOUGHNUT,
         ("column", "normal"): XL_CHART_TYPE.COLUMN_STACKED, ("column", "percent"): XL_CHART_TYPE.COLUMN_STACKED_100,
         ("bar", "normal"): XL_CHART_TYPE.BAR_STACKED, ("bar", "percent"): XL_CHART_TYPE.BAR_STACKED_100}
SHAPES = {"rect": MSO_SHAPE.RECTANGLE, "rounded": MSO_SHAPE.ROUNDED_RECTANGLE, "ellipse": MSO_SHAPE.OVAL}
UNIT_PT = 13.333 * 72 / 1600                      # a slide unit (1600 across) in points: 22 units ~ 13 pt


def _rgb(hex_colour: str) -> RGBColor:
    text = hex_colour.lstrip("#")
    if len(text) == 3:
        text = "".join(char * 2 for char in text)
    return RGBColor.from_string(text.upper())


def _colour(paint: str, colours: dict) -> str | None:
    """A paint (accent, ink, muted, surface, none or #hex) as #hex in this deck; None for none."""
    named = {"accent": colours["accent"], "ink": colours["ink"], "muted": colours["ink2"], "surface": colours["surface"]}
    return None if paint == "none" else named.get(paint, paint)


def _emu(percent: float, whole: int) -> Emu:
    return Emu(int(round(percent / 100 * whole)))


def _chart(page, item: dict, colours: dict, theme: str) -> None:
    header, rows = (item["data"][0], item["data"][1:]) if item["data"] else ([], [])
    if len(header) < 2 or not rows:
        return
    pie = item["chart"] in ("pie", "donut")
    data = CategoryChartData()
    data.categories = [row[0] for row in rows]
    for at, name in enumerate(header[1:2] if pie else header[1:]):
        data.add_series(name or f"{at + 1}", [number(row[at + 1]) for row in rows])
    stacked = item.get("stacked", "")
    kind = TYPES[(item["chart"], stacked) if stacked else item["chart"]]
    frame = page.shapes.add_chart(kind, _emu(item["x"], WIDE), _emu(item["y"], HIGH),
                                  _emu(item["w"], WIDE), _emu(item["h"], HIGH), data)
    chart = frame.chart
    palette = [colours["accent"], *series_colours(theme)]
    ink, muted = _rgb(colours["ink"]), _rgb(colours["ink2"])
    chart.font.size = Pt(22 * UNIT_PT)
    chart.font.color.rgb = muted
    chart.has_title = bool(item["title"])
    if item["title"]:
        chart.chart_title.text_frame.text = item["title"]
        run = chart.chart_title.text_frame.paragraphs[0].runs[0]
        run.font.size, run.font.bold, run.font.color.rgb = Pt(28 * UNIT_PT), True, ink
    chart.has_legend = pie or len(header) > 2
    if chart.has_legend:
        chart.legend.position = XL_LEGEND_POSITION.BOTTOM
        chart.legend.include_in_layout = False
    plot = chart.plots[0]
    if pie:
        for at, point in enumerate(plot.series[0].points):
            point.format.fill.solid()
            point.format.fill.fore_color.rgb = _rgb(palette[at % len(palette)])
            point.format.line.color.rgb = _rgb(colours["bg"])
        return
    for at, series in enumerate(plot.series):
        colour = _rgb(palette[at % len(palette)])
        if item["chart"] == "line":
            series.format.line.color.rgb = colour
            series.format.line.width = Pt(4 * UNIT_PT)
            series.smooth = False
            series.marker.format.fill.solid()
            series.marker.format.fill.fore_color.rgb = colour
        else:
            series.format.fill.solid()
            series.format.fill.fore_color.rgb = colour
    if item["chart"] in ("column", "bar"):
        plot.gap_width = 32
        plot.overlap = 100 if stacked else -8 if len(plot.series) > 1 else 0
    if item["chart"] == "bar":                     # the first category on top, as in the page
        chart.category_axis.reverse_order = True
    value_axis = chart.value_axis
    value_axis.has_major_gridlines = True
    value_axis.major_gridlines.format.line.color.rgb = _rgb(colours["surface"])
    value_axis.format.line.fill.background()
    across, upright = ((value_axis, chart.category_axis) if item["chart"] == "bar"
                       else (chart.category_axis, value_axis))           # x_title: the horizontal axis's
    for axis, title in ((across, item.get("x_title")), (upright, item.get("y_title"))):
        if title:
            axis.has_title = True
            axis.axis_title.text_frame.text = title
            run = axis.axis_title.text_frame.paragraphs[0].runs[0]
            run.font.size, run.font.bold, run.font.color.rgb = Pt(22 * UNIT_PT), True, muted


def _arrow_end(connector) -> None:
    line = connector.line._get_or_add_ln()
    for old in line.findall(qn("a:tailEnd")):
        line.remove(old)
    line.append(line.makeelement(qn("a:tailEnd"), {"type": "triangle", "w": "med", "len": "med"}))


def _shape(page, item: dict, colours: dict) -> None:
    stroke = _colour(item["stroke"], colours)
    if item["shape"] in LINES:
        connector = page.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, _emu(item["x"], WIDE), _emu(item["y"], HIGH),
                                              _emu(item["x"] + item["w"], WIDE), _emu(item["y"] + item["h"], HIGH))
        connector.line.width = Pt(5 * UNIT_PT)
        if stroke:
            connector.line.color.rgb = _rgb(stroke)
        else:
            connector.line.fill.background()
        if item["shape"] == "arrow":
            _arrow_end(connector)
        return
    made = page.shapes.add_shape(SHAPES[item["shape"]], _emu(item["x"], WIDE), _emu(item["y"], HIGH),
                                 _emu(item["w"], WIDE), _emu(item["h"], HIGH))
    if item["shape"] == "rounded":
        made.adjustments[0] = .18
    if item.get("rot"):
        made.rotation = item["rot"]                # clockwise about its middle, as the page's rotate()
    fill = _colour(item["fill"], colours)
    if fill:
        made.fill.solid()
        made.fill.fore_color.rgb = _rgb(fill)
    else:
        made.fill.background()
    if stroke:
        made.line.color.rgb = _rgb(stroke)
        made.line.width = Pt(4 * UNIT_PT)
    else:
        made.line.fill.background()
    made.shadow.inherit = False
    frame = made.text_frame
    frame.word_wrap = True
    frame.vertical_anchor = MSO_ANCHOR.MIDDLE
    ink = {"accent": colours["on_accent"], "ink": colours["bg"], "muted": colours["bg"]}.get(
        item["fill"], colours["ink"] if item["fill"] in ("surface", "none") else on_colour(item["fill"]))
    for at, line in enumerate(item["text"].split("\n") if item["text"] else []):
        paragraph = frame.paragraphs[0] if at == 0 else frame.add_paragraph()
        paragraph.alignment = PP_ALIGN.CENTER
        run = paragraph.add_run()
        run.text = line
        run.font.size, run.font.color.rgb = Pt(18), _rgb(ink)


def draw(page, objects: list[dict], colours: dict, theme: str) -> None:
    for item in objects:
        if "chart" in item:
            _chart(page, item, colours, theme)
        else:
            _shape(page, item, colours)
