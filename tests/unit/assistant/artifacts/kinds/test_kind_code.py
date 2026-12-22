"""A kind's page-independent code as shared files of the version (kind_code.py): the spreadsheet and CodiCEBook pages
carry their own data only, every page of the kind ships the same two files, the artifacts origin serves the current
ones at its one shared address, and the standalone .html export stays one self-contained file."""

from __future__ import annotations

import json

import pytest

from engine.assistant.artifacts import kinds, serving
from engine.assistant.artifacts.examples import FOLDER
from engine.assistant.artifacts.kinds import kind_code, notebook, spreadsheet
from engine.formats import ipynb

SHEET = {"sheet.csv": "item,qty\nbolts,4\n"}


def _example(name: str) -> dict[str, bytes]:
    folder = FOLDER / name
    return {str(path.relative_to(folder)): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def _other_notebook() -> dict[str, str]:
    data = json.loads(ipynb.blank("python"))
    data["cells"] = [{"cell_type": "markdown", "metadata": {}, "source": ["# Other"]}]
    return {"notebook.ipynb": ipynb.dumps(data)}


@pytest.mark.parametrize(("kind", "first", "second", "limit"), [
    ("spreadsheet", _example("party_budget"), SHEET, 40_000),             # was 425,876 bytes inline
    ("notebook", _example("culture_growth"), _other_notebook(), 120_000),   # was 743,184 bytes inline
])
def test_the_page_carries_its_own_data_and_the_kind_code_is_shared(kind, first, second, limit):
    one, two = kinds.render(kind, first, "One"), kinds.render(kind, second, "Two")
    shared = sorted(path for path in one if path.startswith(f"_vendor/carlegid-{kind}."))
    assert len(shared) == 2 and {path.rsplit(".", 1)[1] for path in shared} == {"js", "css"}
    assert all(one[path] == two[path] for path in shared)                  # the same bytes for every page of the kind
    assert len(one["index.html"]) < limit and len(two["index.html"]) < limit
    html = one["index.html"].decode("utf-8")
    assert html.index('<link rel="stylesheet"') < html.index("</head>")
    assert html.rindex('<script src="_vendor/carlegid-') > html.rindex('type="application/json"')   # after the data
    assert 'id="carlegid-texts"' not in html                               # the labels ride in the shared script
    script = next(one[path] for path in shared if path.endswith(".js")).decode("utf-8")
    assert script.startswith('(function (d) { if (d.getElementById("carlegid-texts")) return;')
    texts = json.loads(json.loads(script.split("s.textContent = ", 1)[1].split(";\n", 1)[0]))
    assert texts["it"] and "Save" in texts["it"]


@pytest.mark.parametrize("kind", ["spreadsheet", "notebook"])
def test_the_artifacts_origin_serves_the_current_kind_code(kind):
    module = {"spreadsheet": spreadsheet, "notebook": notebook}[kind]
    code = module.page_code()
    for path, data in kind_code.files(code).items():
        name = path.removeprefix("_vendor/")
        found = serving.shared_vendor_file(name)
        assert found == (data, "text/css" if name.endswith(".css") else "text/javascript")
        assert serving.is_shared(name)
    old = f"carlegid-{kind}.0123456789abcdef.js"                              # a page of an older CarlEgid
    assert serving.shared_vendor_file(old) is None and not serving.is_shared(old)
    page = (f'<link rel="stylesheet" href="{code.style[0]}"><script src="{code.script[0]}"></script>'
            f'<script src="_vendor/{old}"></script><script src="_vendor/react.production.min.js"></script>')
    pointed = serving.shared_vendor(page)
    assert f'href="{serving.SHARED_VENDOR}{code.style[0].removeprefix("_vendor/")}"' in pointed
    assert f'src="{serving.SHARED_VENDOR}{code.script[0].removeprefix("_vendor/")}"' in pointed
    assert f'src="_vendor/{old}"' in pointed                                 # its own copy, from its version
    assert f'src="{serving.SHARED_VENDOR}react.production.min.js"' in pointed
    assert serving.shared_vendor_file("carlegid-nothing.0123456789abcdef.js") is None


def test_the_standalone_exports_inline_the_kind_code(parse_html):
    for kind, source in (("spreadsheet", SHEET), ("notebook", _other_notebook())):
        page = kinds.export(kind, "html", source, "Alone").content.decode("utf-8")
        parsed = parse_html(page)
        assert parsed.self_contained() and "_vendor/" not in page, kind
        assert "carlegid-texts" in page and "</head>" in page


def test_attach_and_inline_keep_the_order():
    code = kind_code.build("spreadsheet", "window.X = 1;", "p { color: red }", ())
    html = "<!doctype html>\n<html><head><style>a{}</style>\n</head>\n<body>\n<p>x</p>\n</body>\n</html>\n"
    attached = kind_code.attach(html, code)
    assert attached.index("<style>a{}") < attached.index("<link") < attached.index("</head>")
    assert attached.index("<p>x</p>") < attached.index("<script src=") < attached.index("</body>")
    alone = kind_code.inline(attached, code)
    assert "<script>\nwindow.X = 1;\n</script>" in alone and "<style>\np { color: red }</style>" in alone
    assert "<link" not in alone and "src=" not in alone
    assert "<\\/script>" in kind_code.inline(kind_code.attach(html, kind_code.build("spreadsheet", "'</script>'")),
                                            kind_code.build("spreadsheet", "'</script>'"))


def test_a_stored_page_printed_alone_gets_its_kind_code_inline(parse_html):
    """The channels' PDF snapshot prints index.html alone: the version's kind code is written into it first."""
    for kind, source in (("spreadsheet", SHEET), ("notebook", _other_notebook())):
        files = kinds.render(kind, source, "Printed")
        html = files["index.html"].decode("utf-8")
        alone = kind_code.inline_files(html, files)
        assert "carlegid-texts" in alone and kind_code.linked(alone) == [], kind
        # what a page loads only on use (the spreadsheet's editing tools) stays named, not fetched by a print
        assert "_vendor/carlegid-" not in alone.replace(f'data-tools="{spreadsheet.tools()[0]}"', ""), kind
        assert kind_code.inline_files(html, {}) == html
        if kind == "spreadsheet":                   # the notebook loads its libraries (_vendor/) besides
            assert parse_html(alone).self_contained()
