"""Office files for the document and slides kinds: the editor's HTML -> Markdown converter (node, a round trip through
the kind's own renderer), docx / odt / rtf / pdf / odp exports through LibreOffice (run only where soffice is
installed), Word and PowerPoint files read back into Markdown, and every kind's blank."""

from __future__ import annotations

import io
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds.base import ASSETS
from engine.assistant.artifacts.kinds.blanks import BLANKS
from engine.assistant.artifacts.kinds.markdown import render_markdown
from engine.assistant.artifacts.kinds import office
from engine.assistant.artifacts.kinds.office import missing_office

DATA = Path(__file__).resolve().parents[5] / "tests" / "fixtures" / "artifacts"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
needs_office = pytest.mark.skipif(missing_office() is not None, reason="LibreOffice is not installed")

MARKDOWN = r"""# Launch plan

Para with **bold**, *italic*, ~~gone~~, ++under++, ==marked==, `code`, [a link](https://example.org/a_b) and $x^2$.
A hard\
break, a_snake and 5 * 3 < 4 | pipe.

## Goals

- [ ] write
- [x] measure
  - nested *item*

1. one
2. two

> a quote
> continued

```python
def roi(gain, cost):
    return (gain - cost) / cost
```

| Phase | Start | Who |
|---|:-:|--:|
| Research | 3 March | CarlEgid |
| Build | **17** March | Max |

$$
E=mc^2
$$

![chart](images/chart.png)

---

### End
"""


def _normal(html: str) -> str:
    """The rendered page with soft line breaks inside a paragraph read as spaces (the same text for a reader)."""
    return re.sub(r"(?<=[^>])\n(?=[^<])", " ", html)


def _to_markdown(pages: list[str]) -> list[str]:
    done = subprocess.run(["node", str(DATA / "md_runner.mjs"), str(ASSETS)], input=json.dumps(pages),
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@needs_node
def test_html_to_markdown_round_trip():
    html, _ = render_markdown(MARKDOWN)
    back = _to_markdown([html])[0]
    assert _normal(render_markdown(back)[0]) == _normal(html)
    assert "- [x] measure" in back and "| :-: |" in back and "```python" in back and "$$\nE=mc^2\n$$" in back
    assert "++under++" in back and "a\\_snake" in back and "3 < 4" in back


@needs_node
def test_html_from_the_contenteditable_editor():
    edited = ('<h2>Title <b>bold</b></h2><div>loose <i>text</i><br>next</div><p><span style="font-weight: 700">'
              'heavy</span> <u>under</u> <strike>old</strike></p><ul class="checklist"><li><input type="checkbox" '
              'checked> done</li></ul><ol start="3"><li>three</li><li>four<ol><li>deep</li></ol></li></ol>'
              '<p># not a heading</p><table><tbody><tr><td>a</td><td>b</td></tr><tr><td>1</td><td>2</td></tr>'
              '</tbody></table><script>alert(1)</script><button>x</button>')
    back = _to_markdown([edited])[0]
    assert back.splitlines()[:3] == ["## Title **bold**", "", "loose *text*\\"]
    assert "**heavy** ++under++ ~~old~~" in back and "- [x] done" in back
    assert "3. three\n4. four\n   1. deep" in back and "\\# not a heading" in back
    assert "| a | b |\n| --- | --- |\n| 1 | 2 |" in back and "alert" not in back and "x\n" not in back


@needs_node
def test_html_the_browser_makes_while_editing():
    """Chrome's <p><ul>..</ul></p>, <br> lines in a code block, the inline code caret helper (U+200B)."""
    edited = ('<p><ul><li>alpha</li><li>beta</li></ul></p><pre>x = 1<br>y = 2<br><br></pre>'
              '<p>call <code>fn\u200b</code>\u200b now [^1] <i>raw</i> &lt;b&gt;</p><p>2026. ok</p>'
              '<p><img src="a b.png" alt="pic" title="The &quot;title&quot;"></p>')
    back = _to_markdown([edited])[0]
    assert back == ('- alpha\n- beta\n\n```\nx = 1\ny = 2\n```\n\ncall `fn` now [^1] *raw* <b>\n\n2026\\. ok\n\n'
                    "![pic](a%20b.png \"The 'title'\")\n")


@needs_office
@pytest.mark.parametrize("fmt, magic", [("docx", b"PK"), ("odt", b"PK"), ("rtf", b"{\\rtf")])
def test_document_office_exports(fmt, magic):
    result = kinds.export("document", fmt, {"index.md": MARKDOWN}, "Launch")
    assert result.ok, result.message
    assert result.filename == f"Launch.{fmt}" and result.content.startswith(magic)


@needs_office
def test_docx_export_reads_back():
    pytest.importorskip("docx")
    from engine.assistant.artifacts.kinds.doc_import import docx_to_markdown

    result = kinds.export("document", "docx", {"index.md": MARKDOWN}, "Launch")
    markdown, _ = docx_to_markdown(result.content)
    assert "Launch plan" in markdown and "**bold**" in markdown and "| Phase | Start | Who |" in markdown


def test_checklists_keep_their_ticks_for_the_office_files():
    from engine.assistant.artifacts.kinds.document import office_html

    html = office_html("# List\n\n- [x] booked\n- [ ] paid\n- plain\n")
    assert "<li>☑ booked</li>" in html and "<li>☐ paid</li>" in html and 'type="checkbox"' not in html


@needs_office
@pytest.mark.parametrize("fmt", ["docx", "odt", "rtf"])
def test_checklist_state_reaches_the_office_files(fmt):
    result = kinds.export("document", fmt, {"index.md": "# List\n\n- [x] booked\n- [ ] paid\n"}, "List")
    assert result.ok, result.message
    text = office.convert(result.content, f".{fmt}", "txt").decode("utf-8", "replace")
    assert "☑" in text and "booked" in text and "☐" in text and "paid" in text, text


def test_docx_import():
    docx = pytest.importorskip("docx")
    document = docx.Document()
    document.add_heading("Report", level=1)
    paragraph = document.add_paragraph("Plain ")
    paragraph.add_run("bold").bold = True
    paragraph.add_run(" and ")
    paragraph.add_run("italic").italic = True
    document.add_paragraph("first", style="List Bullet")
    document.add_paragraph("second", style="List Bullet 2")
    document.add_paragraph("step", style="List Number")
    document.add_paragraph("wise words", style="Quote")
    table = document.add_table(rows=2, cols=2)
    for cell, text in zip(table._cells, ("a", "b|c", "1", "2")):
        cell.text = text
    document.add_paragraph("# not a heading")
    out = io.BytesIO()
    document.save(out)
    from engine.assistant.artifacts.kinds.doc_import import docx_to_markdown

    markdown, images = docx_to_markdown(out.getvalue())
    assert markdown.splitlines() == [
        "# Report", "", "Plain **bold** and *italic*", "", "- first", "  - second", "", "1. step", "",
        "> wise words", "", "| a | b\\|c |", "| --- | --- |", "| 1 | 2 |", "", "\\# not a heading"]
    assert images == {}


def test_pptx_import_reads_the_export_back():
    pytest.importorskip("pptx")
    from engine.assistant.artifacts.kinds.slides_pptx import pptx_to_markdown

    deck = "# Opening\n\n- first\n  - deeper\n\nNote: say hello\n\n---\n\n# Second\n\nPlain line\n"
    made = kinds.export("slides", "pptx", {"slides.md": deck}, "Deck")
    assert made.ok
    markdown = pptx_to_markdown(made.content)
    assert markdown == "# Opening\n\n- first\n  - deeper\n\nNote: say hello\n\n---\n\n# Second\n\n- Plain line\n"
    assert kinds.KINDS["slides"].validate({"slides.md": markdown}) == []


@needs_office
def test_slides_odp_and_pdf():
    pytest.importorskip("pptx")
    odp = kinds.export("slides", "odp", {"slides.md": "# One\n\n- a\n"}, "Deck")
    assert odp.ok, odp.message
    assert odp.filename == "Deck.odp" and b"opendocument.presentation" in odp.content[:200]


@pytest.mark.parametrize("name", sorted(set(kinds.KINDS) | set(BLANKS)))
def test_every_kind_has_a_valid_blank(name):
    files = kinds.blank(name, "My <thing>")
    assert files and all(isinstance(text, str) for text in files.values())
    if name == "page":
        assert "My &lt;thing&gt;" in files["index.html"]
        return
    assert kinds.KINDS[name].validate(files) == []
    assert kinds.render(name, files, "My thing")["index.html"].startswith(b"<!doctype html>")


def test_blanks_speak_the_interface_language():
    """The sample words of a blank follow the language the interface sends (English when none or unknown)."""
    deck = kinds.blank("slides", "Mazzo", "it")["slides.md"]
    assert "Sottotitolo" in deck and "Primo punto" in deck and "Subtitle" not in deck
    sheet = json.loads(kinds.blank("spreadsheet", "", "it")["sheet.json"])
    assert sheet["sheets"][0]["name"] == "Foglio1"
    board = kinds.blank("dashboard", "", "it")
    assert board["data.csv"].startswith("Etichetta,Valore\n") and '"Valori"' in board["dashboard.json"]
    assert kinds.KINDS["dashboard"].validate(board) == []
    assert kinds.blank("document", "", "it")["index.md"] == "# Senza titolo\n\n"
    assert "Subtitle" in kinds.blank("slides", "Deck")["slides.md"]
    assert "Subtitle" in kinds.blank("slides", "Deck", "xx")["slides.md"]


def test_blank_of_an_unknown_kind():
    with pytest.raises(ValueError, match="unknown artifact kind"):
        kinds.blank("poster")


def test_a_fenced_document_is_unwrapped():
    files = kinds.render("document", {"index.md": "```markdown\n# Note\n\nText.\n```"})
    assert files["index.md"] == b"# Note\n\nText." and b"<h1 id=\"note\">Note</h1>" in files["index.html"]
