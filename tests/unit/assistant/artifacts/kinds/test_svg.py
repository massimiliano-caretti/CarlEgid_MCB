"""The svg kind: the sanitiser (scripts, handlers, external addresses, foreignObject, animations), the page, exports."""

from __future__ import annotations

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds import svg
from tests.support.kind_pages import whole

HEAD = ('<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        'viewBox="0 0 10 10">')


def clean(body: str) -> str:
    return svg.sanitize(HEAD + body + "</svg>")[0]


def test_a_plain_drawing_is_kept():
    out = clean('<g><rect width="5" height="5" fill="url(#g)"/><text x="1">a &amp; b</text></g>'
                '<defs><linearGradient id="g"><stop offset="0"/></linearGradient></defs>')
    assert '<rect width="5" height="5" fill="url(#g)"></rect>' in out and "a &amp; b" in out
    assert out.startswith('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">')   # no unused xlink


@pytest.mark.parametrize("body, banned", [
    ("<script>alert(1)</script>", "alert"),
    ('<rect onclick="alert(1)" width="1"/>', "onclick"),
    ('<svg:rect xmlns:svg="http://www.w3.org/2000/svg" ONLOAD="x()"/>', "ONLOAD"),
    ('<foreignObject><div xmlns="http://www.w3.org/1999/xhtml">x</div></foreignObject>', "foreignObject"),
    ('<a href="http://evil.example/"><text>t</text></a>', "evil"),
    ('<a xlink:href="javascript:alert(1)"><text>t</text></a>', "javascript"),
    ('<a href="java\tscript:alert(1)"><text>t</text></a>', "script:"),
    ('<use xlink:href="other.svg#x"/>', "other.svg"),
    ('<image href="http://evil.example/a.png"/>', "evil"),
    ('<image href="data:image/svg+xml;base64,PHN2Zz4="/>', "data:image/svg"),
    ('<set attributeName="href" to="javascript:alert(1)"/>', "javascript"),
    ('<animate attributeName="xlink:href" values="#a;http://evil.example/"/>', "evil"),
    ('<style>@import url(http://evil.example/x.css); rect { fill: url(http://evil.example/p) }</style>', "evil"),
    ('<circle r="1" style="fill: url(http://evil.example/p)"/>', "evil"),
    ('<desc><img xmlns="http://www.w3.org/1999/xhtml" src="x" onerror="alert(1)"/>words</desc>', "img"),
    ('<iframe xmlns="http://www.w3.org/1999/xhtml" src="http://evil.example/"/>', "iframe"),
    ('<g xml:base="http://evil.example/"><rect/></g>', "evil"),
    ('<sodipodi:namedview xmlns:sodipodi="http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd"/>', "namedview"),
])
def test_dangerous_content_is_removed(body, banned):
    out, removed = svg.sanitize(HEAD + body + "</svg>")
    assert banned not in out and removed >= 1


def test_text_after_a_removed_element_stays_and_internal_links_survive():
    out = clean('<desc><b xmlns="http://www.w3.org/1999/xhtml">x</b>words</desc><a xlink:href="#top"><text>t</text>'
                '</a><image href="data:image/png;base64,AAAA"/>')
    assert "<desc>words</desc>" in out and 'xlink:href="#top"' in out and "data:image/png;base64,AAAA" in out
    assert 'xmlns:xlink="http://www.w3.org/1999/xlink"' in out


def test_entities_and_non_svg_are_refused():
    assert "image.svg" in svg.validate({"index.html": "x"})[0]
    assert svg.validate({"image.svg": "<html><body/></html>"})
    bomb = '<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY a "aaaa">]><svg xmlns="http://www.w3.org/2000/svg">&a;</svg>'
    assert svg.validate({"image.svg": bomb})
    assert svg.validate({"image.svg": HEAD + "<rect/></svg>"}) == []


def test_render_inlines_only_the_sanitised_svg(parse_html):
    files = kinds.render("svg", {"image.svg": HEAD + '<script>x()</script><circle r="4" onload="y()"/></svg>'},
                         title="Dot")
    assert {path for path in files if not path.startswith("_vendor/carlegid-svg.")} == {"index.html", "image.svg"}
    page = parse_html(whole(files))                                        # its kind code inline
    assert page.self_contained() and page.count("circle") == 1
    assert page.count("main", **{"class": "svg-viewer bg-check"}) == 1
    drawing = files["index.html"].decode().split('<div class="svg-frame">', 1)[1].split("</main>", 1)[0]
    assert "script" not in drawing and "onload" not in drawing      # the page's own viewer only, outside the drawing


def test_exports(monkeypatch):
    source = {"image.svg": HEAD + '<script>x()</script><rect width="10" height="10" fill="#e34948"/></svg>'}
    exported = kinds.export("svg", "svg", source, "Box")
    assert exported.ok and b"script" not in exported.content and exported.filename == "Box.svg"
    from engine.formats.graphics.svg import render as svg_render

    async def no_browser(*args, **kwargs):
        raise ImportError("no browser in this test")
    monkeypatch.setattr(svg_render, "render_with_browser", no_browser)
    png = kinds.export("svg", "png", source, "Box")
    assert png.ok and png.content.startswith(b"\x89PNG") and png.media_type == "image/png"
