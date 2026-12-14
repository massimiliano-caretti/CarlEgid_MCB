"""The kinds registry the artifact core calls, and the kinds' page scripts (syntax-checked when node is there)."""

from __future__ import annotations

import shutil
import subprocess

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds.base import ASSETS, Kind


def test_registry_lists_the_kinds():
    assert set(kinds.KINDS) == {"document", "slides", "dashboard", "design", "react", "mermaid", "svg", "code", "quiz",
                                 "spreadsheet", "whiteboard", "voice", "tracker", "infographic",
                                 "conceptmap", "timeline", "form", "board", "projectmap", "audiosummary",
                                 "explainer", "notebook"}
    for name, kind in kinds.KINDS.items():
        assert isinstance(kind, Kind) and kind.name == name and kind.entry and kind.exports
        assert "html" in kind.exports
    assert kinds.kind("page") is None


def test_render_refuses_unknown_or_invalid_sources():
    with pytest.raises(ValueError, match="unknown artifact kind"):
        kinds.render("poster", {})
    with pytest.raises(ValueError, match="index.md"):
        kinds.render("document", {})


def test_export_answers_unknown_formats():
    assert "not docx" in kinds.export("slides", "docx", {"slides.md": "# a"}).message
    assert not kinds.export("poster", "html", {}).ok


def test_missing_tool_short_circuits(monkeypatch):
    from engine.assistant.artifacts.kinds import office, pdf
    monkeypatch.setattr(office, "missing_office", lambda: "LibreOffice is not installed")
    monkeypatch.setattr(pdf, "_find_browser", lambda: None)
    monkeypatch.setattr(pdf, "_find_wkhtmltopdf", lambda: None)
    result = kinds.export("document", "pdf", {"index.md": "# a"})
    assert not result.ok and result.content == b""


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("script", sorted(path.name for path in ASSETS.glob("*.js")))
def test_page_scripts_parse(script):
    done = subprocess.run(["node", "--check", str(ASSETS / script)], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
