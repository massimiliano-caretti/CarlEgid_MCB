"""Review r12: the Markdown of the browser extension keeps a loose ordered list as one list (numbers 1, 2, 3)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

EXTENSION = Path(__file__).resolve().parents[2] / "integrations" / "browser-carlegid"
SCRIPTS = [EXTENSION / "markdown_lite.js", EXTENSION / "markdown.js"]        # the panel's order (panel.html)


def render(text: str) -> str:
    if not shutil.which("node"):
        pytest.skip("node not installed")
    program = (
        "const vm = require('vm'); const fs = require('fs'); const context = {};"
        + "".join(f"vm.runInNewContext(fs.readFileSync({json.dumps(str(script))}, 'utf8'), context);" for script in SCRIPTS)
        + f"process.stdout.write(context.renderMarkdown({json.dumps(text)}));"
    )
    return subprocess.run(["node", "-e", program], capture_output=True, text=True, check=True, timeout=30).stdout


def test_loose_ordered_list_is_one_list():
    html = render("Steps:\n\n1. Read\n\n2. Change\n\n3. Test\n\nDone.")
    assert html.count("<ol") == 1, html
    assert html.count("<li>") == 3
    assert html.endswith("<p>Done.</p>")


def test_loose_bullet_list_is_one_list_and_other_text_still_closes_it():
    assert render("- a\n\n- b").count("<ul>") == 1
    assert render("1. a\n\ntext\n\n- b") == "<ol>\n<li>a</li>\n</ol>\n<p>text</p>\n<ul>\n<li>b</li>\n</ul>"


def test_ordered_list_keeps_its_first_number_after_a_code_block():
    html = render("1. one\n```\nx\n```\n2. two")
    assert '<ol start="2">' in html, html
    assert render("1. a\n2. b").startswith("<ol>\n")
