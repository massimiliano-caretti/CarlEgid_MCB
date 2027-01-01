"""The slides kind's model and editor: layouts and directives read from slides.md / slides.json, the outline written
back by the page's own writer (assets/slides_model.js in node) and read again the same, the edited regions' HTML back
to Markdown (md_convert.js), the presentation keys, the themes, and the pptx / png exports."""

from __future__ import annotations

import importlib.util
import io
import json
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds import slides_png
from engine.assistant.artifacts.kinds.base import ASSETS
from engine.assistant.artifacts.kinds.slides_layouts import THEME_COLOURS, on_colour, region_html, theme_css
from engine.assistant.artifacts.kinds.slides_model import (LAYOUTS, clean_image, deck_json, deck_markdown, read)
from engine.assistant.artifacts.kinds.slides_page import page_data

DATA = Path(__file__).resolve().parents[5] / "tests" / "fixtures" / "artifacts"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
needs_pptx = pytest.mark.skipif(importlib.util.find_spec("pptx") is None, reason="python-pptx is not installed")

DECK = """# Launch plan
Spring 2026
<!-- theme: dark; accent: #2a78d6 -->

Notes: welcome **everyone**

---

# Goals
- Site by **March**
  - newsletter in April

---

# Before and after
<!-- layout: two-column -->
Today

<!-- column -->

- By June

---

# Photo
<!-- layout: image-text; align: center; size: 2 -->
![The team](team.png)

Our *people*

---

<!-- layout: quote -->
> Simplicity is the ultimate sophistication.

— Leonardo

---

# Growth
<!-- layout: big-number -->
+42%

visits in the pilot month

---

# Questions
"""


def _node(runner: str, payload: dict):
    done = subprocess.run(["node", str(DATA / runner), str(ASSETS)], input=json.dumps(payload), capture_output=True,
                          text=True, timeout=60, check=True)
    return json.loads(done.stdout)


def _regions(deck):
    return [(slide.layout, {k: v for k, v in slide.regions.items() if v}, slide.image, slide.align, slide.size,
             slide.notes) for slide in deck.slides]


def test_layouts_and_directives_from_markdown():
    deck = read({"slides.md": DECK})
    assert deck.theme == "dark" and deck.accent == "#2a78d6" and deck.format == "md"
    assert [slide.layout for slide in deck.slides] == ["title", "content", "two-column", "image-text", "quote",
                                                       "big-number", "section"]
    assert deck.slides[0].regions == {"title": "Launch plan", "subtitle": "Spring 2026"}
    assert deck.slides[0].notes == "welcome **everyone**"
    assert deck.slides[2].regions == {"title": "Before and after", "left": "Today", "right": "- By June"}
    photo = deck.slides[3]
    assert (photo.image, photo.image_alt, photo.align, photo.size) == ("team.png", "The team", "center", 2)
    assert photo.regions["body"] == "Our *people*"
    assert deck.slides[4].regions == {"quote": "Simplicity is the ultimate sophistication.", "attribution": "Leonardo"}
    assert deck.slides[5].regions == {"title": "Growth", "number": "+42%", "caption": "visits in the pilot month"}


def test_markdown_written_back_reads_the_same():
    deck = read({"slides.md": DECK})
    again = read({"slides.md": deck_markdown(deck)})
    assert _regions(again) == _regions(deck) and (again.theme, again.accent) == (deck.theme, deck.accent)
    as_json = read({"slides.json": json.dumps(deck_json(deck))})
    assert _regions(as_json) == _regions(deck) and as_json.format == "json"


def test_json_slides_get_a_layout_from_what_they_hold():
    source = {"slides.json": json.dumps({"title": "T", "theme": "nope", "accent": "red", "slides": [
        {"title": "Cover"}, {"title": "A", "bullets": ["x", "y"]}, {"quote": "Q", "author": "Ann"},
        {"stat": "12", "caption": "units"}, {"title": "C", "columns": ["l", "r"]},
        {"title": "I", "image": "../secret.png", "body": "b"}, {"title": "J", "image": "javascript:alert(1)"},
        {"layout": "Two Columns", "left": "a"}]})}
    deck = read(source)
    assert deck.theme == "warm" and deck.accent == ""                     # unknown theme, a named colour refused
    assert [slide.layout for slide in deck.slides] == ["title", "content", "quote", "big-number", "two-column",
                                                       "content", "content", "two-column"]
    assert deck.slides[1].regions["body"] == "- x\n- y" and deck.slides[2].regions["attribution"] == "Ann"
    assert deck.slides[5].image == "" and deck.slides[6].image == ""


def test_image_sources_are_checked():
    assert clean_image("photos/a.png") == "photos/a.png" and clean_image("a.svg") == "a.svg"
    assert clean_image("/a/abc/_assets/def") == "/a/abc/_assets/def"
    assert clean_image("data:image/png;base64,iVBORw0KGgo=") == "data:image/png;base64,iVBORw0KGgo="
    for bad in ("../x.png", "http://x/y.png", "data:text/html;base64,PHA+", "javascript:x", "a/../b.png", "a.exe"):
        assert clean_image(bad) == "", bad


def test_page_carries_every_slide_region_and_the_themes(parse_html):
    files = kinds.render("slides", {"slides.md": DECK, "team.png": b"\x89PNG\r\n\x1a\n"})
    parsed = parse_html(files["index.html"])
    html = files["index.html"].decode()
    assert parsed.count("section", **{"class": "slide"}) == 7
    assert parsed.count("figure", **{"data-region": "image"}) == 1 and parsed.count("img", src="team.png") == 1
    assert 'class="sl-root sl-theme-dark"' in html and "--sl-accent: #2a78d6" in html
    island = json.loads(next(script for script in parsed.scripts if script.startswith('{"title"')))
    assert island["images"] == ["team.png"] and island["themes"] == ["warm", "dark", "minimal", "bold", "academic"]
    assert set(island["layouts"]) == set(LAYOUTS) and island["placeholders"]["title"] == "Click to add a title"
    assert all(f".sl-theme-{name} " in theme_css() for name in THEME_COLOURS)


def test_contrast_of_the_accent_ink():
    assert on_colour("#ffffff") == "#1a1714" and on_colour("#1f4e8c") == "#ffffff" and on_colour("#ffd400") == "#1a1714"


@needs_node
def test_the_pages_writer_round_trips_through_the_kind():
    deck = read({"slides.md": DECK})
    data = page_data(deck, ())
    out = _node("slides_runner.mjs", {"deck": data})
    assert _regions(read({"slides.md": out["markdown"]})) == _regions(deck)
    assert _regions(read({"slides.json": json.dumps(out["json"])})) == _regions(deck)
    assert out["markdown"] == deck_markdown(deck)                          # one writer's rules, in both languages


@needs_node
def test_edits_and_layout_changes_keep_the_text():
    data = page_data(read({"slides.md": DECK}), ())
    out = _node("slides_runner.mjs", {"deck": data, "edits": [[1, "title", "Goals **now**"]],
                                      "layouts": [[1, "two-column"], [2, "content"], [4, "content"]]})
    again = read({"slides.md": out["markdown"]})
    assert again.slides[1].layout == "two-column" and again.slides[1].regions["title"] == "Goals **now**"
    assert again.slides[1].regions["left"].startswith("- Site by **March**")           # body -> left
    assert again.slides[2].layout == "content" and again.slides[2].regions["body"] == "Today"   # left -> body
    assert again.slides[4].regions["body"] == "Simplicity is the ultimate sophistication."


@needs_node
def test_edited_region_html_comes_back_as_its_markdown():
    regions = [("body", "- Site by **March**\n  - newsletter in *April*"), ("title", "Plan `v2` for **2026**"),
               ("quote", "Two lines\nof a quote"), ("caption", "a [link](https://example.org)")]
    pages = [region_html(name, text) for name, text in regions]
    done = subprocess.run(["node", str(DATA / "md_runner.mjs"), str(ASSETS)], input=json.dumps(pages),
                          capture_output=True, text=True, timeout=60, check=True)
    back = [text.strip() for text in json.loads(done.stdout)]
    assert back[0] == "- Site by **March**\n  - newsletter in *April*"
    assert back[1] == "Plan `v2` for **2026**" and back[3] == "a [link](https://example.org)"


@needs_node
def test_presentation_keys():
    keys = [["ArrowRight", 5, ""], [" ", 5, ""], ["PageUp", 5, ""], ["Home", 5, ""], ["End", 5, ""], ["3", 5, ""],
            ["9", 5, ""], ["1", 12, ""], ["2", 12, "1"], ["Enter", 12, "1"], ["0", 5, ""], ["n", 5, ""],
            ["F", 5, ""], ["p", 5, ""], ["Escape", 5, ""], ["x", 5, ""]]
    out = _node("slides_runner.mjs", {"keys": keys, "clock": [5, 65, 3725]})
    assert out["keys"] == [{"go": "next"}, {"go": "next"}, {"go": "prev"}, {"go": "first"}, {"go": "last"},
                           {"go": 2}, {"go": 4}, {"wait": "1"}, {"go": 11}, {"go": 0}, None,
                           {"toggle": "notes"}, {"toggle": "full"}, {"toggle": "presenter"}, {"toggle": "exit"}, None]
    assert out["clock"] == ["00:05", "01:05", "1:02:05"]


@needs_pptx
def test_pptx_draws_layouts_notes_theme_and_images():
    from pptx import Presentation
    png = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x02\x00\x00\x00\x01\x08\x02\x00\x00\x00\x7b\x40\xe8"
           b"\xdd\x00\x00\x00\x0cIDATx\x9cc```\x00\x00\x00\x04\x00\x01\xf6\x178U\x00\x00\x00\x00IEND\xaeB`\x82")
    made = kinds.export("slides", "pptx", {"slides.md": DECK, "team.png": png}, "Deck")
    assert made.ok, made.message
    deck = Presentation(io.BytesIO(made.content))
    assert len(deck.slides) == 7 and deck.slide_width == 12192000
    assert deck.slides[0].shapes.title.text == "Launch plan"
    assert str(deck.slides[0].background.fill.fore_color.rgb) == "1F1D1A"            # the dark theme
    assert deck.slides[0].notes_slide.notes_text_frame.text == "welcome everyone"
    goals = [shape for shape in deck.slides[1].shapes if shape.has_text_frame and shape.text_frame.text.startswith("Site")]
    assert [paragraph.level for paragraph in goals[0].text_frame.paragraphs] == [0, 1]
    assert any(shape.shape_type == 13 for shape in deck.slides[3].shapes)              # the picture
    assert deck.slides[4].shapes.title is None                                         # a quote has no title
    texts = " ".join(shape.text_frame.text for shape in deck.slides[5].shapes if shape.has_text_frame)
    assert "+42%" in texts and "visits in the pilot month" in texts


def test_png_zip_with_a_browser(monkeypatch):
    seen = []

    def runner(command, **_):
        seen.append(command)
        target = next(part.split("=", 1)[1] for part in command if part.startswith("--screenshot="))
        Path(target).write_bytes(b"\x89PNG fake " + command[-1].encode())
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(slides_png, "_browser", lambda: "/usr/bin/chrome")
    page = kinds.KINDS["slides"].exports["html"].run({"slides.md": DECK}, "Deck").content.decode()
    made = slides_png.slides_zip(page, 7, "Deck", runner=runner)
    assert made.ok and made.filename == "Deck_slides.zip"
    names = zipfile.ZipFile(io.BytesIO(made.content)).namelist()
    assert names == [f"slide-{n:02d}.png" for n in range(1, 8)]
    assert all("--proxy-server=127.0.0.1:9" in command for command in seen)
    assert sorted(command[-1].rsplit("#", 1)[1] for command in seen) == sorted(f"png-{n}" for n in range(1, 8))
    monkeypatch.setattr(slides_png, "_browser", lambda: None)
    assert kinds.export("slides", "png", {"slides.md": DECK}).message == slides_png.NO_BROWSER


@pytest.mark.skipif(slides_png.missing_browser() is not None, reason="no headless browser")
def test_png_zip_for_real():
    made = kinds.export("slides", "png", {"slides.md": "# One\n\n---\n\n# Two\n\n- a\n"}, "Real")
    assert made.ok, made.message
    archive = zipfile.ZipFile(io.BytesIO(made.content))
    assert archive.namelist() == ["slide-01.png", "slide-02.png"]
    first = archive.read("slide-01.png")
    assert first.startswith(b"\x89PNG") and int.from_bytes(first[16:20], "big") == 1600


def test_export_page_carries_its_images():
    png = b"\x89PNG\r\n\x1a\nrest"
    html = kinds.export("slides", "html", {"slides.md": "# A\n<!-- layout: image-text -->\n![x](a.png)\n",
                                           "a.png": png}, "D").content.decode()
    assert 'src="data:image/png;base64,' in html and "CarlEgidSlideShow.standalone" in html
    assert "slides_editor" not in html and "CarlEgidSlideEditor" not in html
