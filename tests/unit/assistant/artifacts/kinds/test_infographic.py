"""The infographic kind (kinds/infographic.py, infographic_text.py) and the page pictures / videos (page_media.py)."""

from __future__ import annotations

import json
import subprocess

from engine.assistant.artifacts import kinds, rendering
from engine.assistant.artifacts.kinds import page_media
from engine.assistant.artifacts.kinds.infographic_text import normalize, parse, to_text
from tests.support.kind_pages import whole

TEXT = """# Coffee in numbers
What a cup is made of
accent: green

stat: 2.25 bn | cups a day | worldwide
stat: 70% | arabica

## Top producers
unit: %
bar: Brazil | 37
bar: Vietnam | 17

share: Arabica | 70
share: Robusta | 30

## How it is made
step: Harvest | the cherries are picked
step: Roast | at about 200 °C

fact: Coffee is a seed
quote: Life is too short for bad coffee | a barista
A plain line becomes text.
source: an invented example
"""


def test_the_lines_make_blocks_with_their_headings_and_units():
    data = parse(TEXT)
    assert data["title"] == "Coffee in numbers" and data["subtitle"] == "What a cup is made of"
    assert data["accent"] == "green" and data["source"] == "an invented example"
    kinds_of = [(block["type"], block["title"]) for block in data["blocks"]]
    assert kinds_of == [("stats", ""), ("bars", "Top producers"), ("share", ""), ("steps", "How it is made"),
                        ("facts", ""), ("quote", ""), ("text", "")]
    stats, bars = data["blocks"][0], data["blocks"][1]
    assert stats["items"][0] == {"value": "2.25 bn", "label": "cups a day", "note": "worldwide"}
    assert bars["unit"] == "%" and bars["items"] == [{"label": "Brazil", "value": 37.0}, {"label": "Vietnam", "value": 17.0}]
    assert data["blocks"][2]["unit"] == ""                                     # a unit belongs to one block
    assert parse(to_text(data)) == data


def test_normalize_is_forgiving_and_checks_the_accent():
    data = normalize({"title": "T", "accent": "url(javascript:x)", "sections": [
        {"type": "bar", "items": {"a": 3, "b": "4,5"}}, {"type": "stat", "items": [{"number": 9, "name": "n"}]},
        {"type": "nonsense"}, {"type": "quote"}, {"text": "free text"}]})
    assert data["accent"] == "blue"
    assert [block["type"] for block in data["blocks"]] == ["bars", "stats", "text"]
    assert data["blocks"][0]["items"][1]["value"] == 4.5
    assert normalize({"accent": "#12ab9f"})["accent"] == "#12ab9f"


def test_the_page_is_escaped_self_contained_with_no_script(parse_html):
    html = whole(kinds.render("infographic", {"infographic.md": TEXT.replace("Brazil", "<i>Brazil</i>")}))
    page = parse_html(html)
    assert page.self_contained() and "&lt;i&gt;Brazil&lt;/i&gt;" in html
    assert page.count("script") == 1 and "edit_boot" not in html and 'id="ce-edit"' in html    # only the editor's boot
    exported = kinds.export("infographic", "html", {"infographic.md": TEXT}).content.decode()
    assert parse_html(exported).count("script") == 0
    assert "--ig-accent:var(--s3)" in html and "--w:100.00%" in html and "--w:45.95%" in html     # bars scaled to the top
    assert page.count("section", **{"class": "ig-block"}) == 7 and "70%" in html and "prefers-reduced-motion" in html


def test_kept_as_md_validate_blank_and_exports():
    files = kinds.render("infographic", {"infographic.json": TEXT})
    assert "infographic.md" in files and "infographic.json" not in files
    assert kinds.KINDS["infographic"].validate({}) and not kinds.KINDS["infographic"].validate(kinds.blank("infographic"))
    assert sorted(kinds.KINDS["infographic"].exports) == ["html", "json", "md", "mp4", "pdf", "png", "png-square",
                                                          "png-story"]
    assert len(json.loads(kinds.export("infographic", "json", {"infographic.md": TEXT}).content)["blocks"]) == 7


def test_a_page_and_an_svg_export_mp4():
    assert rendering.formats("page") == ["html", "mp4"] and "mp4" in rendering.formats("svg")


def test_missing_tools_are_named(monkeypatch):
    monkeypatch.setattr(page_media, "_browser", lambda: None)
    assert page_media.page_mp4({"index.html": b"<p>x</p>"}, "a.mp4").message == page_media.NO_BROWSER
    assert page_media.page_png({"index.html": b"<p>x</p>"}, "a.png").message == page_media.NO_BROWSER
    monkeypatch.setattr(page_media, "_browser", lambda: "/usr/bin/true")
    monkeypatch.setattr(page_media, "_ffmpeg", lambda: None)
    result = page_media.page_mp4({"index.html": b"<p>x</p>"}, "a.mp4")
    assert not result.ok and "needs ffmpeg" in result.message


def test_page_export_reads_every_file_of_the_page(monkeypatch):
    seen = {}

    def fake(files, filename, **_):
        seen.update(files=files, filename=filename)
        return page_media.ExportResult(True, filename, "video/mp4", b"mp4")

    monkeypatch.setattr(rendering, "page_mp4", fake)
    manifest = {"index.html": {"sha256": "a"}, "style.css": {"sha256": "b"}}
    result = rendering.export("page", "mp4", manifest, lambda path, entry: path.encode(), title="My page")
    assert result.ok and seen == {"files": {"index.html": b"index.html", "style.css": b"style.css"},
                                  "filename": "My_page.mp4"}


def test_encode_falls_back_to_mpeg4(tmp_path):
    calls = []

    def runner(command, **_):
        calls.append(command)
        if "libx264" in command:
            return subprocess.CompletedProcess(command, 1, b"", b"Unknown encoder 'libx264'")
        (tmp_path / "out.mp4").write_bytes(b"video")
        return subprocess.CompletedProcess(command, 0, b"", b"")

    assert page_media._encode("ffmpeg", tmp_path, 24, tmp_path / "out.mp4", runner) is None
    assert "mpeg4" in calls[1] and "-framerate" in calls[0]

    def broken(command, **_):
        return subprocess.CompletedProcess(command, 1, b"", b"first\nlast line")
    assert page_media._encode("ffmpeg", tmp_path, 24, tmp_path / "none.mp4", broken) == "last line"
