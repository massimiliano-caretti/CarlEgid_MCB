"""The design kind: shapes checked (colours, numbers, fonts), design tokens and references, a design system's sheet,
the static canvas and the editor page, saving contract, the exports (json, svg, html, png, pdf, zip)."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds import design_tokens
from engine.assistant.artifacts.kinds.base import ASSETS
from engine.assistant.artifacts.kinds.design import KIND, colour, load, saved
from engine.assistant.artifacts.kinds.pdf import missing_pdf_tool
from tests.support.kind_pages import whole

DATA = Path(__file__).resolve().parents[5] / "tests" / "fixtures" / "artifacts"
TOKENS = {"colors": {"primary": "#ae5630", "ink": "#28251f", "bad": "red;}"}, "fonts": {"heading": "Georgia, serif",
          "evil": "x;}</style>"}, "radii": {"md": 12}, "spacing": {"lg": 40}, "sizes": {"title": 48, "huge": 1e9}}

SHAPES = [{"type": "rect", "x": 10, "y": 10, "w": 100, "h": 50, "fill": "#ff0000", "radius": 6},
          {"type": "ellipse", "x": 200, "y": 20, "w": 80, "h": 80},
          {"type": "line", "x": 0, "y": 0, "w": 50, "h": -30, "stroke": "var(--s2)"},
          {"type": "text", "x": 5, "y": 200, "text": "Hi </script><script>alert(1)</script>\nthere", "size": 30},
          {"type": "triangle"}]


def source(**extra):
    return {"design.json": json.dumps({"width": 800, "height": 600, "shapes": SHAPES, **extra})}


def test_renders_canvas_and_editor(parse_html):
    files = KIND.render(source())                     # render itself drops the unknown shape
    parsed = parse_html(whole(files))                 # its kind code inline, the labels in its script
    assert parsed.count("rect", **{"data-id": "s1"}) == 1 and parsed.count("ellipse") == 1
    assert parsed.count("line") == 1 and parsed.count("tspan") == 2
    assert parsed.self_contained() and len(parsed.scripts) == 2          # the design, the code (with the labels)
    design = json.loads(parsed.scripts[0])
    assert [shape["type"] for shape in design["shapes"]] == ["rect", "ellipse", "line", "text"]
    assert "CarlEgidOffice" in parsed.scripts[1] and "design.json" in parsed.scripts[1]
    assert "CarlEgidDesignTokens" in parsed.scripts[1] and parsed.count("section", **{"class": "tk-sheet"}) == 0
    assert "alert(1)" in "".join(parsed.text) and "<script>alert" not in files["index.html"].decode()


def test_attribute_injection_is_refused(parse_html):
    bad = [{"type": "rect", "fill": 'red" onload="alert(1)', "stroke": "url(javascript:x)", "x": "1e9",
            "w": "nan", "id": '"><svg onload=x>'}]
    design = load({"design.json": json.dumps({"shapes": bad, "background": "expression(x)"})})
    shape = design["shapes"][0]
    assert shape["fill"] == "#2a78d6" and shape["stroke"] == "none" and shape["x"] == 10000 and shape["w"] == 160
    assert shape["id"] == "svgonloadx" and design["background"] == "#ffffff"
    parse_html(kinds.render("design", {"design.json": json.dumps({"shapes": bad})})["index.html"])


def test_colours():
    assert colour("#abc", "x") == "#abc" and colour("rgba(1, 2, 3, .5)", "x") == "rgba(1, 2, 3, .5)"
    assert colour("var(--s1)", "x") == "var(--s1)" and colour("red;x", "x") == "x" and colour(5, "x") == "x"


def test_validate_and_exports():
    assert KIND.validate({}) and KIND.validate(source()) == ["shape 5: type must be one of rect, ellipse, line, text, image"]
    assert KIND.validate({"design.json": '{"shapes": []}'}) == []
    svg = kinds.export("design", "svg", source())
    assert svg.ok and svg.content.startswith(b"<svg") and svg.media_type == "image/svg+xml"
    assert len(json.loads(kinds.export("design", "json", source()).content)["shapes"]) == 4


def test_tokens_are_checked_and_references_resolved():
    shapes = [{"type": "rect", "fill": "{colors.primary}", "radius": "{radii.md}", "x": "{spacing.lg}"},
              {"type": "text", "text": "T", "color": "{colors.ink}", "font": "{fonts.heading}", "size": "{sizes.title}"},
              {"type": "rect", "fill": "{colors.missing}", "radius": "{colors.primary}"},
              {"type": "text", "text": "x", "font": "a;b{}"}]
    design = load({"design.json": json.dumps({"tokens": TOKENS, "background": "{colors.ink}", "shapes": shapes})})
    assert design["tokens"] == {"colors": {"primary": "#ae5630", "ink": "#28251f"}, "fonts": {"heading": "Georgia, serif"},
                                "radii": {"md": 12}, "spacing": {"lg": 40}, "sizes": {"title": 48}}
    first, text, broken, font = design["shapes"]
    assert (first["fill"], first["radius"], first["x"]) == ("#ae5630", 12, 40)
    assert first["refs"] == {"fill": "{colors.primary}", "radius": "{radii.md}", "x": "{spacing.lg}"}
    assert (text["color"], text["font"], text["size"]) == ("#28251f", "Georgia, serif", 48)
    assert broken["fill"] == "#2a78d6" and broken["radius"] == 0 and "refs" not in broken     # unknown / wrong group
    assert font["font"] == "" and design["background"] == "#28251f"
    kept = saved(design)
    assert kept["background"] == "{colors.ink}" and kept["shapes"][0]["fill"] == "{colors.primary}"
    assert kept["shapes"][1]["font"] == "{fonts.heading}" and "refs" not in kept["shapes"][0]
    svg = kinds.export("design", "svg", {"design.json": json.dumps({"tokens": TOKENS, "shapes": shapes})}).content
    assert b'font-family="Georgia, serif"' in svg and b'fill="#ae5630"' in svg and b"{colors" not in svg


def test_a_design_system_shows_its_token_sheet(parse_html):
    files = kinds.render("design", {"design.json": json.dumps({"role": "system", "tokens": TOKENS, "shapes": []})})
    parsed = parse_html(files["index.html"])
    assert parsed.count("section", **{"class": "tk-sheet"}) == 1
    assert parsed.count("input", **{"data-group": "colors"}) == 2 and parsed.count("input", **{"data-group": "fonts"}) == 1
    assert parsed.count("button", **{"class": "tk-swatch"}) == 2
    assert "</style>" not in json.dumps(design_tokens.clean(TOKENS))


def test_imported_system_tokens_come_from_the_snapshot():
    snapshot = design_tokens.snapshot_bytes("sys1", "Brand", {"colors": {"primary": "#123456", "accent": "#00aa00"}})
    own = {"system": "sys1", "tokens": {"colors": {"accent": "#ff0000"}},
           "shapes": [{"type": "rect", "fill": "{colors.primary}"}, {"type": "ellipse", "fill": "{colors.accent}"}]}
    source = {"design.json": json.dumps(own), design_tokens.SYSTEM_FILE: snapshot}
    design = load(source)
    assert [shape["fill"] for shape in design["shapes"]] == ["#123456", "#ff0000"]        # its own win
    assert design["system_title"] == "Brand" and design["imported"] == {"colors": {"primary": "#123456",
                                                                                   "accent": "#00aa00"}}
    other = {"design.json": json.dumps({**own, "system": "sys2"}), design_tokens.SYSTEM_FILE: snapshot}
    assert load(other)["shapes"][0]["fill"] == "#2a78d6"                    # a snapshot of another system: unused
    deck = {"slides.json": json.dumps({"system": "sys1", "slides": [{"title": "A"}]}), design_tokens.SYSTEM_FILE: snapshot}
    assert "--sl-accent: #00aa00" in kinds.render("slides", deck)["index.html"].decode()


def test_zip_png_pdf_exports():
    made = kinds.export("design", "zip", {"design.json": json.dumps({"tokens": TOKENS, "shapes": SHAPES[:2]})}, "Card")
    assert made.ok and made.filename == "Card.zip" and made.media_type == "application/zip"
    archive = zipfile.ZipFile(io.BytesIO(made.content))
    assert sorted(archive.namelist()) == ["design.json", "design.svg", "index.html", "tokens.json"]
    assert json.loads(archive.read("tokens.json"))["radii"] == {"md": 12}
    png = kinds.export("design", "png", source(), "Card")
    assert png.ok and png.content.startswith(b"\x89PNG") and png.filename == "Card.png"
    if missing_pdf_tool() is None:
        pdf = kinds.export("design", "pdf", source(), "Card")
        assert pdf.ok and pdf.content.startswith(b"%PDF")


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_pages_writer_keeps_references():
    design = load({"design.json": json.dumps({"tokens": TOKENS, "role": "system",
                                              "shapes": [{"type": "rect", "fill": "{colors.primary}"}]})})
    done = subprocess.run(["node", str(DATA / "slides_runner.mjs"), str(ASSETS)], input=json.dumps({"design": design}),
                          capture_output=True, text=True, timeout=60, check=True)
    out = json.loads(done.stdout)
    assert out["design"] == saved(design) and out["resolved"] == "#ae5630" and out["wrongKind"] is None
