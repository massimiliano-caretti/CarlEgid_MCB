"""
The document's closed HTML subset (kinds/doc_markup.py, assets/doc_markup.js): text colour, highlight colour and a
block's alignment. The sanitizer keeps only what is allowed (hostile HTML leaves nothing live), the Python and the
JavaScript sanitizers give the same answers (node), the presets read in both themes, and the subset survives the
round trips: page -> editor's Markdown, .md, .html, .pdf's page, .docx (LibreOffice) -> Markdown again.
"""

from __future__ import annotations

import io
import json
import re
import shutil
import subprocess
import zipfile

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds import doc_markup, document
from engine.assistant.artifacts.kinds.base import ASSETS
from engine.assistant.artifacts.kinds.doc_markup import (DARK_BG, DARK_INK, LIGHT_BG, LIGHT_INK, PRESETS, align, clean,
                                                         color, contrast, style, tag, variants)
from engine.assistant.artifacts.kinds.markdown import render_markdown
from engine.assistant.artifacts.kinds.office import missing_office
from tests.unit.assistant.artifacts.kinds.conftest import parse

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
needs_office = pytest.mark.skipif(missing_office() is not None, reason="LibreOffice is not installed")

SAMPLE = """# Report <span style="color: #c5221f">red</span>

<div align="center">

## Centred <span style="color: #1a5fb4">blue</span>

Para **b <span style="background-color: #fef7c3">hl</span>** end.

</div>

<div align="right">

right one

</div>

> <div align="justify">
>
> quoted and justified
>
> </div>

Plain <span style="color: #123456; background-color: #e6f4ea">both</span>, ==mark== and \\<span> typed.
"""

HOSTILE = [
    '<script>alert(1)</script>',
    '<span style="color: red" onclick="alert(1)" onmouseover=alert(2)>a</span>',
    '<span style="background: url(javascript:alert(1))">b</span>',
    '<span style="color: expression(alert(1))">c</span>',
    '<span style="color: red; background-image: url(http://x/y.png); position: fixed">d</span>',
    '<span style="color:red;color:url(x)">e</span>',
    '<span style="color: var(--x)">f</span>',
    '<span style="color: #c5221f !important">g</span>',
    '<span style="col/**/or: red">h</span>',
    '<span style="color: re\\64">i</span>',
    '<span style="color&#58;red">j</span>',
    '<span style="color: red"><span style="font-size: 90px; color: blue">nested</span></span>',
    '<span style=\'color: red\' style="color: blue">k</span>',
    '<span style="color: red" style="background: url(x)">l</span>',
    '<SPAN STYLE="COLOR: RGB(1, 2, 3)">m</SPAN>',
    '<span style="color: rgb(300, 0, 0)">n</span>',
    '<span style="color: rgba(1, 2, 3, .5)">o</span>',
    '<span style="color: #12">p</span>',
    '<span style="color: javascript:alert(1)">q</span>',
    '<span style=color:red>r</span>',
    '<span style="color: red">unclosed',
    'closed only</span>',
    '<div align="center" onclick="x" style="text-align: right">s</div>',
    '<div style="text-align: center; behavior: url(x.htc)">t</div>',
    '<div align="left">u</div>',
    '<div align="middle">v</div>',
    '<p align="justify">w</p>',
    '<p>x</p>',
    '<img src=x onerror=alert(1)>',
    '<a href="javascript:alert(1)">y</a>',
    '<iframe src="https://evil.test"></iframe>',
    '<svg onload=alert(1)><circle/></svg>',
    '<style>body{background:url(x)}</style>',
    '<span style="color: red"/>',
    '<span\nstyle="color:\tred">z</span>',
    '<span style="color: red" <script>>aa</span>',
    '<span style="color: red">`code</span>`',
    '`<span style="color: red">` <span style="color: red">bb</span>',
    '```\n<span style="color: red">fenced</span>\n```',
    '\\<span style="color: red">escaped</span>',
    '\\\\<span style="color: red">not escaped</span>',
    '<span style="color: red"><div align="center">cross</span></div>',
    '<ſpan style="color: red">long s</ſpan>',
    '<span style="color: ʀed">small capital</span>',
    '<span style="color: #c5221f ">nbsp</span>',
    '<span style="color: \x0bred">vtab</span>',
    '<span style="background-color: YELLOW; color: Teal">cc</span>',
    '<span style="color: #ABC">dd</span>',
    '<span style="background-color:#fde68a">ee</span>',
    '<span style="color: #c5221f; --tc-dark: url(x)">ff</span>',
    '<div align="center">\n\n<span style="color: blue">in a block</span>\n\n</div>',
    '<span style="color: ' + "a" * 3000 + '">long</span>',
    "<span " + 'x="1" ' * 400 + ">many</span>",
]
SAFE_STYLE = re.compile(r"^(?:color: #[0-9a-f]{6}|background-color: #[0-9a-f]{6}|--(?:tc|hl)-(?:light|dark): #[0-9a-f]{6}"
                        r"|text-align:(?:center|right|justify)|(?:; )+)+$")


# ----- the sanitizer ------------------------------------------------------------------------------------------------

def test_colours_alignments_and_tags():
    assert color("red") == "#c5221f" and color("red", highlight=True) == "#fce8e6"
    assert color(" #ABC ") == "#aabbcc" and color("rgb(26, 95, 180)") == "#1a5fb4" and color("#1A5FB4") == "#1a5fb4"
    for bad in ("rgb(256, 0, 0)", "#12345", "inherit", "transparent", "url(x)", "var(--x)", "red !important", "",
                "expression(alert(1))", "#c5221f;", " #c5221f"):
        assert color(bad) is None, bad
    assert style("COLOR: Red; font-size: 40px; background-color: rgb(254, 247, 195); behavior: url(x)") == \
        "color: #c5221f; background-color: #fef7c3"
    assert style("position: fixed") == "" and style("color: blue; color: nope") == "color: #1a5fb4"
    assert align(" Center ") == "center" and align("left") == "" and align("middle") == ""
    assert tag('<span style="color: red" onclick="x">') == '<span style="color: #c5221f">'
    assert tag("<span onclick=x>") == "" and tag("</span>") == "</span>" and tag("</span x>") is None
    assert tag('<p align="justify">') == '<div align="justify">' and tag("<p>") == "" and tag("</p>") == "</div>"
    assert tag('<div style="text-align: right; text-align: bogus">') == '<div align="right">'
    assert tag("<script>") is None and tag("<pre>") is None and tag("<span style=\"color: red\"") is None


def test_hostile_html_leaves_nothing_live(parse_html):
    for markdown in HOSTILE:
        once = clean(markdown)
        assert clean(once) == once, markdown                                      # canonical: stable
        html, _ = render_markdown(markdown, rich=True)
        page = parse_html(f"<!doctype html><html><body><main>{html}</main></body></html>")
        allowed = {"html", "body", "main", "p", "span", "code", "pre", "h1", "h2", "blockquote", "a", "strong", "em",
                   "mark", "del", "ins", "br"}
        for name, attributes in page.tags:
            assert name in allowed, (markdown, name)
            assert not {key for key in attributes if key.startswith("on")}, markdown
            assert set(attributes) <= {"style", "class", "id", "href", "rel"}, (markdown, attributes)
            if "style" in attributes:
                assert SAFE_STYLE.match(attributes["style"]), (markdown, attributes["style"])
        live = " ".join(re.findall(r"<[a-z/][^<>]*>", html)).lower()            # the tags, not the text shown
        for word in ("<script", "<iframe", "<svg", "<img", "<style", "javascript:", "url(", "expression(", "var(--x"):
            assert word not in live, (markdown, word)


def test_the_canonical_markup_kept_and_the_rest_left_alone():
    assert clean('<span style="color:red" onclick="x">a</span>') == '<span style="color: #c5221f">a</span>'
    assert clean("<span>plain</span> <p>para</p>") == "plain para"
    assert clean('<p align="center">t</p>') == '<div align="center">t</div>'
    assert clean('`<span style="color:red">` and \\<span style="color: red">x</span>') == \
        '`<span style="color:red">` and \\<span style="color: red">x</span>'
    assert clean('<span style="color: red">open') == '<span style="color: red">open'          # unpaired: as written
    assert clean("<script>x</script>") == "<script>x</script>"           # not ours: text, the renderer escapes it
    html, _ = render_markdown('a <span style="color: red">b</span> <script>c</script>', rich=True)
    assert html == ('<p>a <span style="color: #c5221f; --tc-dark: #f28b82">b</span> &lt;script&gt;c&lt;/script&gt;</p>')
    plain, _ = render_markdown('a <span style="color: red">b</span>')                # slides and chats: text, as before
    assert "&lt;span" in plain


# ----- the two sanitizers agree ---------------------------------------------------------------------------------------

RUNNER = """
import { readFileSync } from "node:fs";
import vm from "node:vm";
const context = vm.createContext({});
vm.runInContext(readFileSync(process.argv[2], "utf8"), context);
const M = context.CarlEgidDocMarkup, cases = JSON.parse(readFileSync(0, "utf8"));
console.log(JSON.stringify({
  color: cases.values.map((v) => [M.color(v, false), M.color(v, true)]),
  style: cases.values.map((v) => M.style(v)),
  align: cases.values.map((v) => M.align(v)),
  tag: cases.tags.map((v) => M.tag(v)),
  clean: cases.texts.map((v) => M.clean(v)),
  variants: cases.hexes.map((v) => [M.variants(v, false), M.variants(v, true)]),
  presets: M.PRESETS }));
"""


@needs_node
def test_python_and_javascript_sanitizers_agree(tmp_path):
    values = ["red", "Red", " #ABC ", "#abcd", "rgb(1,2,3)", "rgb( 255 , 0 , 9 )", "rgb(256,0,0)", "inherit", "",
              "url(x)", "color: red", "color: red; background-color: blue; color: #00ff00", "background-color:yellow",
              "COLOR:TEAL;BACKGROUND-COLOR:#FFF", "color: red !important", "color: red", "color:\x0bred",
              "color: ʀed", "text-align: center", " justify", "CENTER", "constructor", "__proto__", "hasOwnProperty",
              "toString", "color: constructor", "pink", "color: rgb(1, 2, 3); color: rgb(4, 5)"]
    tags = [piece for text in HOSTILE for piece in re.findall(r"</?[^<>]*>", text)] + [
        '<span style="color: red" title="x" style="color: blue">', "<span style>", "<span style=''>",
        "<div align=CENTER>", "<P ALIGN='right'>", "<span constructor=1 style='color:red'>", "<span style='x'>",
        "<div __proto__='x' align=center>", "<span style=\"color: red\"/>"]
    texts = HOSTILE + [SAMPLE, "a ``<span style='color:red'>`` b <span style='color:red'>c</span>",
                       "x\n\n`a\n\nb` <span style='color:red'>d</span>", "~~~\n<p>x</p>\n~~~~\n<p align=center>y</p>",
                       "<div align=center><div align=right>in</div></div>", "</div><div align=center>"]
    hexes = [values[0] for values in PRESETS.values()] + [values[2] for values in PRESETS.values()] + [
        "#000000", "#ffffff", "#ffff00", "#000080", "#777777", "#123456", "#fde68a", "#808080", "#00ff00", "#ff00ff"]
    script = tmp_path / "markup_runner.mjs"
    script.write_text(RUNNER, encoding="utf-8")
    cases = {"values": values, "tags": tags, "texts": texts, "hexes": hexes}
    done = subprocess.run(["node", str(script), str(ASSETS / "doc_markup.js")], input=json.dumps(cases),
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    js = json.loads(done.stdout)
    assert js["color"] == [[color(v), color(v, True)] for v in values]
    assert js["style"] == [style(v) for v in values]
    assert js["align"] == [align(v) for v in values]
    assert js["tag"] == [tag(v) for v in tags]
    assert js["clean"] == [clean(v) for v in texts]
    assert js["variants"] == [[list(variants(v)), list(variants(v, True))] for v in hexes]
    assert js["presets"] == {name: list(values) for name, values in PRESETS.items()}


# ----- readable in both themes ------------------------------------------------------------------------------------

def test_presets_and_any_colour_read_in_both_themes():
    for name, (text, text_dark, fill, fill_dark) in PRESETS.items():
        assert contrast(text, LIGHT_BG) >= 4.5 and contrast(text, "#ffffff") >= 4.5, name
        assert contrast(text_dark, DARK_BG) >= 4.5 and contrast(text_dark, "#0d0d0d") >= 4.5, name
        assert contrast(fill, LIGHT_INK) >= 4.5 and contrast(fill, "#0b0b0b") >= 4.5, name
        assert contrast(fill_dark, DARK_INK) >= 4.5 and contrast(fill_dark, "#f0efec") >= 4.5, name
        assert variants(text) == (text, text_dark) and variants(fill, True) == (fill, fill_dark)
    for hex_colour in ("#ffff00", "#000080", "#777777", "#ffffff", "#000000", "#00ff00"):
        light, dark = variants(hex_colour)
        assert contrast(light, LIGHT_BG) >= 4.5 and contrast(dark, DARK_BG) >= 4.5
        light, dark = variants(hex_colour, True)
        assert contrast(light, LIGHT_INK) >= 4.5 and contrast(dark, DARK_INK) >= 4.5
    assert doc_markup.rendered_span("color: #ffff00") == '<span style="color: #ffff00; --tc-light: #737300; ' \
                                                          '--tc-dark: #ffff00">'


# ----- the round trips --------------------------------------------------------------------------------------------

def _to_markdown(pages: list[str]) -> list[str]:
    from pathlib import Path
    runner = Path(__file__).resolve().parents[5] / "tests" / "fixtures" / "artifacts" / "md_runner.mjs"
    done = subprocess.run(["node", str(runner), str(ASSETS)], input=json.dumps(pages), capture_output=True, text=True,
                          timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@needs_node
def test_the_page_back_to_markdown_is_the_same_document():
    html, _ = render_markdown(SAMPLE, rich=True)
    back = _to_markdown([html])[0]
    assert back == clean(SAMPLE)
    assert render_markdown(back, rich=True)[0] == html
    edited = ('<p style="text-align: center;">a <span style="color: rgb(197, 34, 31); --tc-dark: #f28b82;">red</span> '
              '<font color="#00ff00">green</font> <span style="background-color: rgb(253, 230, 138);">mark</span> '
              '<span style="color: inherit; --tc-dark: #f28b82;">gone</span> &lt;span&gt; typed</p>'
              '<div style="text-align: right;"><p>r1</p><h2>r2</h2></div><ul><li style="text-align: center">item</li></ul>')
    assert _to_markdown([edited])[0] == (
        '<div align="center">\n\na <span style="color: #c5221f">red</span> <span style="color: #00ff00">green</span> '
        '==mark== gone \\<span> typed\n\n</div>\n\n<div align="right">\n\nr1\n\n## r2\n\n</div>\n\n- item\n')


def test_the_source_and_the_exports_keep_the_subset():
    hostile = '# T\n\n<span style="color: red" onclick="x">a</span> <p align=center>b</p>\n'
    files = kinds.render("document", {"index.md": hostile}, "T")
    assert files["index.md"].decode() == '# T\n\n<span style="color: #c5221f">a</span> <div align="center">b</div>\n'
    markdown = kinds.export("document", "md", {"index.md": hostile}, "T").content.decode()
    assert markdown == files["index.md"].decode()
    page = kinds.export("document", "html", {"index.md": SAMPLE}, "Report").content.decode()
    assert '<span style="color: #c5221f; --tc-dark: #f28b82">red</span>' in page
    assert '<h2 id="centred-blue" style="text-align:center">' in page and '<p style="text-align:right">' in page
    assert "--tc-dark" in document.DOCUMENT_CSS and "data-act" not in page            # the reader's page, no editor


def test_the_pdf_is_printed_from_the_coloured_page(monkeypatch):
    seen = {}

    def printer(html, name):
        seen["html"] = html
        return kinds.base.ExportResult(True, name, "application/pdf", b"%PDF-1.4")
    monkeypatch.setattr(document, "html_to_pdf", printer)
    monkeypatch.setattr(document, "pdf_printer", lambda: "chrome")
    assert kinds.export("document", "pdf", {"index.md": SAMPLE}, "Report").ok
    assert 'style="color: #1a5fb4; --tc-dark: #8ab4f8"' in seen["html"] and 'style="text-align:justify"' in seen["html"]
    assert "@media screen and (prefers-color-scheme: dark)" in seen["html"]       # the print keeps the light colours


@needs_office
def test_word_gets_real_colours_shading_and_alignment_and_reads_them_back():
    result = kinds.export("document", "docx", {"index.md": SAMPLE}, "Report")
    assert result.ok, result.message
    xml = zipfile.ZipFile(io.BytesIO(result.content)).read("word/document.xml").decode()
    assert '<w:color w:val="1A5FB4"/>' in xml and '<w:color w:val="C5221F"/>' in xml
    assert re.search(r'<w:shd w:fill="FEF7C3"[^>]*/>', xml) and re.search(r'<w:shd w:fill="E6F4EA"[^>]*/>', xml)
    for value in ("center", "end", "both"):
        assert f'<w:jc w:val="{value}"/>' in xml, value
    pytest.importorskip("docx")
    from engine.assistant.artifacts.kinds.doc_import import docx_to_markdown
    back, _ = docx_to_markdown(result.content)
    assert '<div align="center">\n\n## Centred <span style="color: #1a5fb4">blue</span>' in back
    assert '<span style="background-color: #fef7c3">**hl**</span>' in back
    assert '<div align="right">\n\nright one\n\n</div>' in back
    assert '<span style="color: #123456; background-color: #e6f4ea">both</span>' in back
    html, _ = render_markdown(back, rich=True)
    assert 'style="text-align:center"' in html and "--hl-dark: #5c4f0e" in html
