"""
Regressions of the science defects fixed in the review of 2026-10-29: the protein / nucleotide call of a large FASTA,
nested LaTeX inputs and figures resolved against the main file's folder, old-style arXiv ids from OpenAlex, and the
NOT FOUND detail that named OpenAlex when it was not asked.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.domains.science.academic import latex, scholarly
from engine.domains.science.bioinformatics.formats import sequences
from engine.formats.scientific_files.textio import Budget


def test_large_protein_fasta_is_protein_and_large_dna_keeps_gc(tmp_path: Path):
    protein = tmp_path / "proteins.fa"
    protein.write_text("".join(f">p{i}\nMKTLLILAVLAAALAEQPFIW\n" for i in range(20000)))
    text = sequences.describe(protein, Budget())
    assert "Alphabet: protein" in text and "GC content" not in text
    dna = tmp_path / "dna.fa"
    dna.write_text("".join(f">d{i}\nACGTGGCCAT\n" for i in range(20000)))
    text = sequences.describe(dna, Budget())
    assert "Alphabet: nucleotide" in text and "GC content 60.00%" in text


def test_nested_input_and_figure_resolve_against_the_main_folder(tmp_path: Path):
    (tmp_path / "chapters").mkdir()
    (tmp_path / "figures").mkdir()
    (tmp_path / "main.tex").write_text("\\documentclass{article}\\begin{document}\n\\input{chapters/one}\n"
                                       "\\end{document}\n")
    (tmp_path / "chapters" / "two.tex").write_text("Two.\n")
    (tmp_path / "figures" / "plot.png").write_bytes(b"png")
    (tmp_path / "chapters" / "local.tex").write_text("Local.\n")
    (tmp_path / "chapters" / "one.tex").write_text("\\input{chapters/two}\n\\input{local}\n"
                                                   "\\includegraphics{figures/plot}\n")
    project = latex.read_project(tmp_path / "main.tex")
    assert project.missing_inputs == []
    assert any("Two." in text for _f, _n, text in project.lines)
    assert any("Local." in text for _f, _n, text in project.lines)          # the containing folder: a fallback
    assert latex.source_report(project, None)["figures_missing"] == []


def test_openalex_keeps_the_whole_arxiv_id():
    def arxiv(url: str) -> str:
        return scholarly.parse_openalex({"locations": [{"landing_page_url": url}]})["arxiv"]

    assert arxiv("https://arxiv.org/abs/hep-th/9711200") == "hep-th/9711200"
    assert arxiv("https://arxiv.org/abs/math.AG/0601001v1") == "math.AG/0601001"
    assert arxiv("https://arxiv.org/pdf/solv-int/9901001.pdf") == "solv-int/9901001"
    assert arxiv("https://arxiv.org/pdf/2101.01234v2") == "2101.01234"


def test_not_found_names_openalex_only_when_asked():
    class Missing:
        status = 404

    class Session:
        async def get(self, *args, **kwargs):
            return Missing()

    async def only_crossref(service: str) -> str:
        return "" if service == "crossref" else "refused"

    result = asyncio.run(scholarly.verify(Session(), {"key": "k", "doi": "10.1000/xyz123"}, online_ok=only_crossref))
    assert result["status"] == "NOT FOUND"
    assert "OpenAlex not consulted" in result["detail"] and "neither" not in result["detail"]
