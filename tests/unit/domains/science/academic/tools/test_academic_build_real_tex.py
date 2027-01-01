"""
F090: a document with a bibliography really compiles (pdflatex + bibtex, no fake) and its citations are checked
against the bibliography: the entry cited and present is typeset, the key cited and missing is reported from the
real log and by the source report (engine/domains/science/academic/tools/build.py, latex.source_report).
Skipped where TeX is not installed.
"""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.domains.framework import dependencies
from engine.domains.science.academic import bibliography, latex
from engine.domains.science.academic.tools import build

pytestmark = pytest.mark.skipif(not (shutil.which("pdflatex") and shutil.which("bibtex")),
                                reason="pdflatex and bibtex are not installed")

PAPER = r"""\documentclass{article}
\begin{document}
Typesetting is described by Knuth~\cite{knuth84}; a lost work~\cite{ghost2099}.
\bibliographystyle{plain}
\bibliography{refs}
\end{document}
"""
REFS = "@book{knuth84, author={Donald E. Knuth}, title={The TeXbook}, publisher={Addison-Wesley}, year={1984}}\n" \
       "@article{unused2020, author={A. Nobody}, title={Never cited}, journal={J}, year={2020}}\n"


@pytest.fixture
def context(tmp_path, monkeypatch):
    from engine.tools.files import documents

    monkeypatch.setattr(build, "_file", lambda raw, context, what="file": Path(str(raw)))
    monkeypatch.setattr(build, "_program", lambda context, key: shutil.which(key) if key != "latexmk" else "")
    monkeypatch.setattr(dependencies, "require", lambda agent, keys, settings: "")
    monkeypatch.setattr(documents, "tex_sandbox", lambda context, folder, readable: None)
    monkeypatch.setattr(documents, "tex_environment", lambda context: {"openout_any": "p"})
    (tmp_path / "ws" / "outputs").mkdir(parents=True)
    settings = SimpleNamespace(agent=SimpleNamespace(max_tool_output_chars=20000))
    return SimpleNamespace(services=SimpleNamespace(settings=settings), workspace=tmp_path / "ws", project_root=None)


def test_a_paper_with_its_bibliography_compiles_and_its_citations_are_checked(tmp_path, context):
    folder = tmp_path / "paper"
    folder.mkdir()
    main = folder / "paper.tex"
    main.write_text(PAPER, encoding="utf-8")
    (folder / "refs.bib").write_text(REFS, encoding="utf-8")
    result = asyncio.run(build.AcademicBuildTool().run({"path": str(main), "engine": "pdflatex"}, context))
    assert result.ok, result.output
    pdf = main.with_suffix(".pdf")
    assert pdf.is_file() and pdf.read_bytes().startswith(b"%PDF") and "pdflatex + bibtex" in result.output
    bbl = main.with_suffix(".bbl").read_text(encoding="utf-8")
    assert "knuth84" in bbl and "TeXbook" in bbl                                     # the cited entry is typeset
    assert "unused2020" not in bbl
    assert "undefined citation 'ghost2099'" in result.output                        # from the real log
    keys = {entry["key"] for entry in bibliography.parse_bibtex(REFS)}
    report = latex.source_report(latex.read_project(main), keys)
    assert list(report["missing_keys"]) == ["ghost2099"] and report["unused_entries"] == ["unused2020"]
