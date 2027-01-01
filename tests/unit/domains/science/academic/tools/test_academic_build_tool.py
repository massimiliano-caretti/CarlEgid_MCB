"""
L5.3c - the academic_build tool (engine/domains/science/academic/tools/build.py) with TeX, latexmk, biber and pandoc
faked (no program starts; the fake writes the .log / .pdf / .docx they would write):

  - to 'pdf' with latexmk, or engine + bibtex / biber + engine twice; the log summarised (undefined citations,
    overfull boxes, rerun); a failed build lists the log errors; bibtex failing; biber or TeX missing;
  - unsafe TeX refused always, sandbox-only constructs refused when no sandbox is available, the sandboxed runner used
    when it is;
  - to 'docx' with pandoc --citeproc (bibliographies and a CSL style passed), pandoc failing or missing; bad paths.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.domains.framework import dependencies
from engine.domains.science.academic.tools import build

LOG = r"""This is LuaHBTeX
(./paper.tex
LaTeX Warning: Citation `knuth84' on page 1 undefined on input line 12.
Overfull \hbox (12.5pt too wide) in paragraph at lines 20--22
LaTeX Warning: Label(s) may have changed. Rerun to get cross-references right.
)
"""
ERROR_LOG = "(./paper.tex\n! Undefined control sequence.\nl.7 \\foo\n)\n"


class Tex:
    """Fakes every program run: records argv, writes the files a successful run leaves."""

    def __init__(self, codes=None, log=LOG, write_target=True):
        self.calls, self.codes, self.log, self.write_target = [], dict(codes or {}), log, write_target

    async def __call__(self, argv, cwd, timeout, extra_env=None):
        self.calls.append(argv)
        name = Path(argv[0]).name
        code = self.codes.get(name, 0)
        if name in ("lualatex", "pdflatex", "latexmk"):
            (Path(cwd) / "paper.log").write_text(self.log, encoding="utf-8")
            if code == 0:
                (Path(cwd) / "paper.pdf").write_bytes(b"%PDF")
        elif name == "pandoc" and code == 0 and self.write_target:
            Path(argv[argv.index("-o") + 1]).write_bytes(b"PK")
        return code, f"{name} output"


@pytest.fixture
def paper(tmp_path):
    folder = tmp_path / "paper"
    folder.mkdir()
    main = folder / "paper.tex"
    main.write_text("\\documentclass{article}\\begin{document}Hi \\cite{knuth84}\n\\bibliography{refs}\\end{document}\n",
                    encoding="utf-8")
    (folder / "refs.bib").write_text("@book{knuth84, title={TeX}}\n", encoding="utf-8")
    return main


@pytest.fixture
def env(tmp_path, monkeypatch):
    """A light context, the declared programs found or not per `env.found`, no sandbox unless asked."""
    from engine.tools.code import execution
    from engine.tools.files import documents

    state = SimpleNamespace(found={"latexmk": "", "biber": "/usr/bin/biber", "pandoc": "/usr/bin/pandoc"},
                            missing=set(), sandbox=None, tex=Tex())
    settings = SimpleNamespace(agent=SimpleNamespace(max_tool_output_chars=20000))
    state.context = SimpleNamespace(services=SimpleNamespace(settings=settings), workspace=tmp_path / "ws",
                                    project_root=None)
    (tmp_path / "ws" / "outputs").mkdir(parents=True)

    def fake_file(raw, context, what="file"):
        path = Path(str(raw or ""))
        if not str(raw or "").strip():
            raise FileNotFoundError(f"give the path of the {what}")
        if not path.is_file():
            raise FileNotFoundError(f"file not found: {path}")
        return path

    monkeypatch.setattr(build, "_file", fake_file)
    monkeypatch.setattr(build, "_program", lambda context, key: state.found.get(key, ""))
    monkeypatch.setattr(dependencies, "require",
                        lambda agent, keys, settings: "; ".join(f"{k} is not installed: ask the user"
                                                                for k in keys if k in state.missing))
    monkeypatch.setattr(documents, "tex_sandbox", lambda context, folder, readable: state.sandbox)
    monkeypatch.setattr(documents, "tex_environment", lambda context: {"openout_any": "p"})
    monkeypatch.setattr(execution, "run_process", lambda *a, **k: state.tex(*a, **k))

    async def sandboxed(plan, argv, cwd, timeout, extra_env=None, workspace=None, label=""):
        code, output = await state.tex(argv, cwd, timeout, extra_env)
        return SimpleNamespace(code=code, output=output)

    monkeypatch.setattr("engine.sandbox.core.runner.run_sandboxed", sandboxed)   # read through the package
    return state


def run(arguments, env):
    return asyncio.run(build.AcademicBuildTool().run(arguments, env.context))


def test_pdf_with_bibtex_and_the_log_summary(env, paper):
    result = run({"path": str(paper)}, env)
    assert result.ok and result.files == [paper.with_suffix(".pdf")]
    assert [Path(c[0]).name for c in env.tex.calls] == ["lualatex", "bibtex", "lualatex", "lualatex"]
    assert env.tex.calls[1] == ["bibtex", "paper"] and "-no-shell-escape" in env.tex.calls[0]
    assert "PDF built with lualatex + bibtex" in result.output
    assert "1 undefined references / citations, 1 overfull boxes >= 1.0 pt; LaTeX asks for another run" in \
        result.output
    assert "- undefined citation 'knuth84' at paper.tex:12" in result.output
    assert "- overfull 12.5 pt at paper.tex:20-22" in result.output


def test_pdf_with_biber_and_pdflatex(env, paper):
    paper.with_suffix(".bcf").write_text("<bcf/>", encoding="utf-8")
    result = run({"path": str(paper), "engine": "pdflatex"}, env)
    assert result.ok and [Path(c[0]).name for c in env.tex.calls] == ["pdflatex", "biber", "pdflatex", "pdflatex"]
    env.found["biber"] = ""
    env.missing.add("biber")
    missing = run({"path": str(paper)}, env)
    assert not missing.ok and "biber is not installed" in missing.output


def test_pdf_without_bibliography_and_without_log(env, tmp_path):
    main = tmp_path / "paper.tex"
    main.write_text("\\documentclass{article}\\begin{document}x\\end{document}\n", encoding="utf-8")

    class NoLog(Tex):
        async def __call__(self, argv, cwd, timeout, extra_env=None):
            self.calls.append(argv)
            return 0, ""

    env.tex = NoLog()
    result = run({"path": str(main)}, env)
    assert result.ok and result.files == [] and result.output == f"PDF built with lualatex: {main.with_suffix('.pdf')}"
    assert len(env.tex.calls) == 3


def test_pdf_with_latexmk(env, paper):
    env.found["latexmk"] = "/usr/bin/latexmk"
    result = run({"path": str(paper)}, env)
    assert result.ok and "PDF built with latexmk -norc" in result.output and len(env.tex.calls) == 1
    argv = env.tex.calls[0]
    assert argv[:3] == ["/usr/bin/latexmk", "-norc", "-lualatex"] and argv[-1] == "paper.tex"
    assert argv[3].startswith("-lualatex=lualatex -no-shell-escape")
    run({"path": str(paper), "engine": "pdflatex"}, env)
    assert env.tex.calls[1][2] == "-pdf" and env.tex.calls[1][3].startswith("-pdflatex=pdflatex")


def test_failed_build_lists_the_log_errors(env, paper):
    env.tex = Tex(codes={"lualatex": 1}, log=ERROR_LOG)
    result = run({"path": str(paper)}, env)
    assert not result.ok and len(env.tex.calls) == 1
    assert "build failed (lualatex):\npaper.tex:7: Undefined control sequence." in result.output
    assert result.output.rstrip().endswith("lualatex output")


def test_bibtex_failure(env, paper):
    env.tex = Tex(codes={"bibtex": 2})
    result = run({"path": str(paper)}, env)
    assert not result.ok and "bibtex failed:\nbibtex output" in result.output


def test_tex_missing_and_unsafe_sources(env, paper):
    env.missing.add("tex")
    assert "tex is not installed" in run({"path": str(paper)}, env).output
    env.missing.clear()
    paper.write_text("\\directlua{os.execute('x')}\n", encoding="utf-8")
    refused = run({"path": str(paper)}, env)
    assert not refused.ok and "\\directlua" in refused.output and env.tex.calls == []
    paper.write_text("\\input{other}\n", encoding="utf-8")
    risky = run({"path": str(paper)}, env)
    assert not risky.ok and "without a sandbox: \\input" in risky.output


def test_sandboxed_build_allows_input(env, paper):
    (paper.parent / "other.tex").write_text("Body\n", encoding="utf-8")
    paper.write_text("\\documentclass{article}\\begin{document}\\input{other}\\end{document}\n", encoding="utf-8")
    env.sandbox = object()
    result = run({"path": str(paper)}, env)
    assert result.ok and len(env.tex.calls) == 3


def test_docx_with_bibliography_and_csl(env, paper):
    style = paper.parent / "apa.csl"
    style.write_text("<style/>", encoding="utf-8")
    result = run({"path": str(paper), "to": "docx", "csl": str(style)}, env)
    argv = env.tex.calls[0]
    assert result.ok and result.files[0].name == "paper.docx" and result.files[0].parent.name == "outputs"
    assert argv[:4] == ["/usr/bin/pandoc", "paper.tex", "--citeproc", "-o"]
    assert "--bibliography=refs.bib" in argv and f"--csl={style}" in argv
    assert "pandoc said:\npandoc output" in result.output
    second = run({"path": str(paper), "to": "docx"}, env)
    assert second.files[0].name == "paper_2.docx"                         # never replaces the first


def test_docx_failures(env, paper):
    assert "file not found" in run({"path": str(paper), "to": "docx", "csl": "/no/style.csl"}, env).output
    env.tex = Tex(write_target=False)
    failed = run({"path": str(paper), "to": "docx"}, env)
    assert not failed.ok and "pandoc failed:\npandoc output" in failed.output
    env.missing.add("pandoc")
    assert "pandoc is not installed" in run({"path": str(paper), "to": "docx"}, env).output


def test_bad_paths_and_target_paths(env, tmp_path, monkeypatch):
    assert run({"path": ""}, env).output.endswith("give the path of the main .tex")
    assert "file not found" in run({"path": str(tmp_path / "missing.tex")}, env).output
    tool = build.AcademicBuildTool()
    assert tool.target_paths({"path": "  "}, env.context) == []
    monkeypatch.setattr(build, "resolve_code_path", lambda raw, context: tmp_path / raw)
    assert tool.target_paths({"path": "paper/paper.tex"}, env.context) == [tmp_path.resolve() / "paper/paper.tex"]
