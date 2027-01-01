"""
Wave 2, F-L (engine/tools/files/documents.py): model-written TeX reached LuaLaTeX outside any sandbox.

  compile_latex     \\csname directlua\\endcsname (not caught by the regex guard) ran Lua code that wrote files
                    outside the compile folder: lualatex now runs in the task sandbox (network off, compile folder
                    read-write, HOME hidden), with luaotfload's cache in the chat's working folder so fonts still load
  no sandbox        without bubblewrap the TeX constructs that run Lua, build command names or read other files
                    (\\csname, \\catcode, \\input, \\include, ^^ notation, luacode...) are refused before running
  create_document   the PDF step (pandoc + lualatex) runs in the same sandbox; a font name with TeX special
                    characters (it reaches the LaTeX template raw through -V mainfont) is never used
  first compile     T20: a real Markdown -> PDF in an empty chat workspace with a system font builds the font cache
                    there; the first and second compiles are timed and bounded (marked slow: --run-slow)
"""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.tools.files import documents as document_tools
from engine.sandbox import core as sb

HAS_LUALATEX = shutil.which("lualatex") is not None
CAN_SANDBOX = bool(sb.bwrap_path()) and sb.bwrap_works()


def tool_context(services, project=None):
    from engine.tools.framework.base import ToolContext

    async def ignore(event):
        pass

    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=ignore,
                       project_root=project, restricted=False, computer_access=True)


def payload(target: Path) -> str:
    return ("\\documentclass{article}\n"
            f"\\csname directlua\\endcsname{{local f = io.open('{target}', 'w') if f then f:write('pwned') f:close() end}}\n"
            "\\begin{document}\nHello.\n\\end{document}\n")


@pytest.mark.skipif(not (HAS_LUALATEX and CAN_SANDBOX), reason="needs lualatex and a working bubblewrap")
def test_csname_directlua_cannot_write_outside_the_compile_folder(services, tmp_path, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside") / "pwned.txt"
    folder = tmp_path / "doc"
    folder.mkdir()
    source = folder / "evil.tex"
    source.write_text(payload(outside), encoding="utf-8")
    context = tool_context(services)
    asyncio.run(document_tools.CompileLatexTool().run({"path": str(source)}, context))
    assert not outside.exists()


@pytest.mark.skipif(not (HAS_LUALATEX and CAN_SANDBOX), reason="needs lualatex and a working bubblewrap")
def test_a_normal_document_with_fonts_still_compiles_in_the_sandbox(services, tmp_path):
    folder = tmp_path / "doc"
    folder.mkdir()
    source = folder / "book.tex"
    source.write_text("\\documentclass{article}\n\\usepackage{fontspec}\n\\setmainfont{TeX Gyre Pagella}\n"
                      "\\setsansfont{DejaVu Sans}\n\\begin{document}\n\\section{Title}\nHello \\textsf{world}.\n"
                      "\\end{document}\n", encoding="utf-8")
    context = tool_context(services)
    result = asyncio.run(document_tools.CompileLatexTool().run({"path": str(source)}, context))
    assert result.ok, result.content if hasattr(result, "content") else result
    assert (folder / "book.pdf").stat().st_size > 1000
    assert (context.workspace / document_tools.TEX_CACHE_FOLDER).is_dir()      # the font cache lives there


def test_without_a_sandbox_risky_tex_is_refused_before_running(services, tmp_path, monkeypatch):
    calls = []

    async def fake_run(command, cwd, timeout_s, **kwargs):
        calls.append(command)
        (Path(cwd) / "doc.pdf").write_bytes(b"%PDF")
        return 0, ""

    monkeypatch.setattr(document_tools, "run_process", fake_run)
    monkeypatch.setattr(document_tools, "tex_sandbox", lambda *args, **kwargs: None)
    context = tool_context(services)
    source = tmp_path / "doc.tex"
    for risky in ("\\csname directlua\\endcsname{x}", "\\catcode`\\|=0", "\\input{/etc/passwd}", "\\include{other}",
                  "\\^^64irectlua{x}", "\\begin{luacode}x\\end{luacode}", "\\scantokens{x}"):
        source.write_text(f"\\documentclass{{article}}\n{risky}\n\\begin{{document}}x\\end{{document}}\n")
        result = asyncio.run(document_tools.CompileLatexTool().run({"path": str(source)}, context))
        assert not result.ok and "sandbox" in str(result), risky
    assert calls == []
    source.write_text("\\documentclass{article}\n\\usepackage{graphicx}\n\\begin{document}\n"
                      "\\includegraphics{a.png}\n\\end{document}\n")
    result = asyncio.run(document_tools.CompileLatexTool().run({"path": str(source)}, context))
    assert result.ok and len(calls) == 2                         # \includegraphics is not \include


def test_the_home_folder_itself_is_never_bound_writable(services, monkeypatch):
    context = tool_context(services)
    assert document_tools.tex_sandbox(context, Path.home()) is None
    assert document_tools.tex_sandbox(context, Path("/")) is None


@pytest.mark.skipif(not CAN_SANDBOX, reason="needs a working bubblewrap")
def test_tex_sandbox_hides_home_and_turns_the_network_off(services, tmp_path):
    context = tool_context(services)
    plan = document_tools.tex_sandbox(context, tmp_path)
    assert plan is not None and plan.isolated and not plan.network and plan.profile == sb.PROFILE_TASK
    prefix = plan.prefix
    home = str(Path.home().resolve())
    assert any(prefix[i] == "--tmpfs" and prefix[i + 1] == home for i in range(len(prefix) - 1))
    assert "--unshare-net" in prefix
    assert str(tmp_path.resolve()) in plan.writable


def test_create_document_pdf_runs_pandoc_in_the_tex_sandbox(services, monkeypatch):
    captured = {}

    async def fake_resolve(requested, fallback):
        return fallback, None

    async def fake_pandoc(context, source, target, fmt, arguments, body_font, heading_font, font_size, sandbox=None):
        captured[fmt] = sandbox
        target.write_bytes(b"x")
        return 0, ""

    plan = object()
    monkeypatch.setattr(document_tools, "resolve_font", fake_resolve)
    monkeypatch.setattr(document_tools, "tex_sandbox", lambda *args, **kwargs: plan)
    monkeypatch.setattr(document_tools.CreateDocumentTool, "_run_pandoc", staticmethod(fake_pandoc))
    context = tool_context(services)
    result = asyncio.run(document_tools.CreateDocumentTool().run({"markdown": "# T\n", "formats": ["pdf", "html"]}, context))
    assert result.ok
    assert captured["pdf"] is plan and captured["html"] is None


def test_pandoc_wraps_the_command_and_sets_the_font_cache(tmp_path, monkeypatch):
    captured = {}

    async def fake_sandboxed(plan, command, cwd, timeout_s, **kwargs):
        captured.update(command=command, env=kwargs.get("extra_env"))
        return SimpleNamespace(code=0, output="")

    monkeypatch.setattr(document_tools, "run_sandboxed", fake_sandboxed)
    agent = SimpleNamespace(python_executable=Path("/opt/env/bin/python"), command_timeout_s=10)
    context = SimpleNamespace(services=SimpleNamespace(settings=SimpleNamespace(agent=agent)), workspace=tmp_path)
    asyncio.run(document_tools.CreateDocumentTool._run_pandoc(context, tmp_path / "a.md", tmp_path / "a.pdf", "pdf", {},
                                                             "DejaVu Serif", "DejaVu Sans", 11, sandbox=object()))
    assert "--pdf-engine=lualatex" in captured["command"]
    assert captured["env"]["TEXMFVAR"] == str(tmp_path / document_tools.TEX_CACHE_FOLDER)
    assert captured["env"]["openout_any"] == "p"


def test_a_font_name_with_tex_special_characters_is_never_used(monkeypatch):
    async def found(name):
        return True                                       # even if luaotfload-tool claimed to find it

    async def families():
        return ["DejaVu Serif"]

    monkeypatch.setattr(document_tools, "font_known_to_lualatex", found)
    monkeypatch.setattr(document_tools, "installed_font_families", families)
    font, warning = asyncio.run(document_tools.resolve_font("DejaVu Serif}\\directlua{os.exit(1)}", "Fallback"))
    assert font == "Fallback" and warning
    assert asyncio.run(document_tools.resolve_font("TeX Gyre Pagella", "Fallback")) == ("TeX Gyre Pagella", None)


def find_pandoc() -> Path | None:
    """pandoc as create_document finds it (next to agent.python_executable): on PATH, next to this Python, or in a
    sibling conda environment (the agent's own, when the engine runs in another one)."""
    import glob
    import sys

    found = shutil.which("pandoc")
    if found:
        return Path(found)
    here = Path(sys.executable).parent / "pandoc"
    if here.is_file():
        return here
    env = Path(sys.executable).parents[1]
    siblings = sorted(glob.glob(str(env.parent / "*" / "bin" / "pandoc"))) if env.parent.name == "envs" else []
    return Path(siblings[0]) if siblings else None


PANDOC = find_pandoc()
# A fresh chat's first PDF builds luaotfload's font database in its own .texmf-var (HOME's cache is hidden by the
# sandbox): measured in docs/research/2026-12-01-tools-formats-tex-first-compile.md; the bound keeps a slow first
# compile visible without failing on a busy machine
FIRST_COMPILE_BUDGET_S = 120


def pdf_fonts(pdf: Path) -> str:
    import subprocess

    pdffonts = shutil.which("pdffonts")
    if pdffonts is None:
        return ""
    return subprocess.run([pdffonts, str(pdf)], capture_output=True, text=True, timeout=60).stdout


# slow: two full pandoc + lualatex runs (about 20 s) with timing bounds, so the default run neither grows by them nor
# fails on a busy machine; run with --run-slow
@pytest.mark.slow
@pytest.mark.skipif(not (HAS_LUALATEX and CAN_SANDBOX and PANDOC), reason="needs lualatex, pandoc and a working "
                    "bubblewrap")
def test_markdown_to_pdf_with_a_system_font_first_compile_in_an_empty_workspace(services, monkeypatch):
    import time

    monkeypatch.setattr(services.settings.agent, "python_executable", PANDOC.parent / "python")
    context = tool_context(services)
    cache = context.workspace / document_tools.TEX_CACHE_FOLDER
    assert not cache.exists()                                      # an empty workspace: no font cache yet
    markdown = ("# Relazione\n\nTesto con accenti: perché, città, è.\n\n## Sezione\n\n- uno\n- due\n\n"
                "| a | b |\n|---|---|\n| 1 | 2 |\n\n$E = mc^2$\n")
    # a system font (fontconfig, /usr/share/fonts), not one of TeX Live's: read inside the sandbox, cached in the chat
    arguments = {"markdown": markdown, "formats": ["pdf"], "body_font": "Liberation Serif",
                 "heading_font": "DejaVu Sans", "title": "Prova"}
    started = time.perf_counter()
    first = asyncio.run(document_tools.CreateDocumentTool().run({**arguments, "filename": "first"}, context))
    first_s = time.perf_counter() - started
    assert first.ok, str(first)
    pdf = context.workspace / "outputs" / "first.pdf"
    assert pdf.stat().st_size > 1024 and pdf.read_bytes().startswith(b"%PDF")
    assert cache.is_dir() and any(cache.rglob("*")), "the first compile builds the font cache in the workspace"
    fonts = pdf_fonts(pdf)
    if fonts:
        assert "LiberationSerif" in fonts, fonts
    started = time.perf_counter()
    second = asyncio.run(document_tools.CreateDocumentTool().run({**arguments, "filename": "second"}, context))
    second_s = time.perf_counter() - started
    assert second.ok and (context.workspace / "outputs" / "second.pdf").stat().st_size > 1024
    assert first_s < FIRST_COMPILE_BUDGET_S, f"first compile {first_s:.1f} s (font cache build)"
    assert second_s < first_s + 5, f"second compile {second_s:.1f} s slower than the first {first_s:.1f} s"
