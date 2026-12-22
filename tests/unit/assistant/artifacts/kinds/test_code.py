"""The code kind: one snippet.<ext>, highlighted by its extension, line numbers that are never copied, exports."""

from __future__ import annotations

import json

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds import code, highlight, kind_code, vendored

PY = 'def greet(name):\n    """Say hi\n    twice."""\n    return f"hi {name}"\n\n\nprint(greet("<you>"))\n'


def test_validate_needs_exactly_one_snippet():
    assert code.validate({"snippet.py": PY}) == []
    assert "snippet." in code.validate({"index.html": "x"})[0]
    assert "one snippet" in code.validate({"snippet.py": PY, "snippet.rs": "fn main() {}"})[0]
    assert code.validate({"snippet.": "x"})


def test_language_comes_from_the_extension():
    assert code.language_of("snippet.unknownext") == ""
    if highlight.available():
        assert code.language_of("snippet.py") == "python" and code.language_of("snippet.rs") == "rust"


def test_split_lines_reopens_a_span_across_lines():
    html = 'a<span class="tk-s">"x\ny"</span>b\nc\n'
    assert code.split_lines(html) == ['a<span class="tk-s">"x</span>', '<span class="tk-s">y"</span>b', "c"]
    assert code.split_lines("") == [""]


def test_render_numbers_every_line_and_keeps_the_source(parse_html):
    files = kinds.render("code", {"snippet.py": PY}, title="Greet")
    assert {path for path in files if not vendored.is_vendored(path)} == {"index.html", "snippet.py"}   # + the editor
    html = files["index.html"].decode("utf-8")
    page = parse_html(html)
    assert page.count("span", **{"class": "line"}) == PY.count("\n")
    assert parse_html(kind_code.inline_files(html, files)).self_contained()      # its kind code: files of the version
    assert "&lt;you&gt;" in html and "<you>" not in html.split("carlegid-source")[0]
    island = json.loads(next(text for text in page.scripts if '"path"' in text))
    assert island == {"path": "snippet.py", "code": PY}
    if highlight.available():
        assert 'class="tk-k"' in html and 'class="tk-s"' in html
    text = "".join(page.text)                                  # what a copy of the page's code gives
    assert 'return f"hi {name}"' in text and "\n\n\nprint" in text


def test_exports():
    raw = kinds.export("code", "source", {"snippet.rs": "fn main() {}\n"}, "Main")
    assert raw.ok and raw.filename == "Main.rs" and raw.content == b"fn main() {}\n"
    assert kinds.export("code", "html", {"snippet.rs": "fn main() {}\n"}).ok
    assert "not pdf" in kinds.export("code", "pdf", {"snippet.rs": "x"}).message
