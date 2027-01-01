"""
Tools of the "Academic Research & Publishing" domain agent (engine/domains/science/academic/agent.py; the logic is in
engine/domains/science/academic). They exist only in the agent's runs, except academic_doi (one DOI / arXiv id -> its record, its
BibTeX and its retraction status), a keyword-only main-loop read. Every number, count, match and verdict they return
is computed by code; a reference with no record is NOT FOUND, never completed by guessing.

  academic_search       literature search on OpenAlex, Crossref, arXiv, Semantic Scholar, DBLP, PubMed
                        (deduplicated, citation counts), one work, its references / cited-by (the snowball)
  academic_references   BibTeX / BibLaTeX / RIS / CSL-JSON / EndNote XML: clean, convert, verify every entry online
  academic_zotero       the user's Zotero library on this computer: local API, Better BibTeX, zotero.sqlite read-only
  academic_latex_check  the sources and the .log (citations, labels, overfull boxes, undefined references with their
                        line, chktex), the venue rules on the source and on the PDF (pages, fonts, figures, anonymity)
  academic_build        LaTeX build with the bibliography (latexmk -norc, or the passes with bibtex / biber) in the
                        TeX sandbox of compile_latex; DOCX through pandoc --citeproc
  academic_paper        a venue skeleton, a booktabs table from a data file, a figure with its script kept
  academic_matrix       the literature-review matrix: only quotes found in the source text (page checked)
  academic_integrity    the claim check (numbers traced to tables / logs / data), the overlap with the user's own
                        earlier texts (local)
  academic_review       a self-review form with the paper's measured facts, the response letter point by point
  academic_venue        the venue's rules and checklist, deadlines in AoE / UTC / local time with an .ics, WikiCFP calls

Writes: only NEW files in the chat's outputs folder (never an existing file, never a deletion), plus the auxiliary
files of a LaTeX build next to the paper (as compile_latex) and, when asked, new figure / table files in a folder of
the open project with free names. Owner only. Online: the declared public scholarly APIs (no account, no consent
needed: only the search words / identifiers are sent); Zotero is on this computer.
"""

from __future__ import annotations

# Split by responsibility into: common, build, integrity, latex_check, matrix, paper, references, review, search,
# venue, zotero, catalog, doi. Every name of the old module stays importable from here: its imports, then its
# definitions (re-exports).
# Each name is imported from its own module only when it is first read (engine/domains/framework/lazy_exports.py,
# I217 M2 g): loading one tool class loads that tool's module, not every tool of the agent.
from engine.domains.framework.lazy_exports import lazy_exports

__getattr__, __dir__ = lazy_exports(__name__, {
    "pathlib": ("Path",),
    "engine.domains.science.academic": (
        "bibliography", "evidence", "figures", "latex", "review", "scholarly", "venues", "zotero",
    ),
    "engine.domains.framework": ("dependencies", "online"),
    "engine.coding.workspace.paths": ("is_freely_writable", "resolve_code_path"),
    "engine.tools.framework.base": (
        "PATH_SCOPE_READ", "PATH_SCOPE_WRITE", "Tool", "ToolContext", "ToolResult", "path_list", "truncate",
    ),
    "engine.tools.files.files": ("is_sensitive_path",),
    "engine.tools.media.subtitles": ("unique_output",),
    "engine.domains.science.academic.tools.common": (
        "_Declared", "_agent", "_bib_keys", "_file", "_finish", "_output", "_program", "_register_sources",
        "_services", "_session", "academic_settings", "_class_installed",
    ),
    "engine.domains.science.academic.tools.build": ("AcademicBuildTool",),
    "engine.domains.science.academic.tools.integrity": (
        "AcademicIntegrityTool", "MAX_OVERLAP_FILES", "OVERLAP_SUFFIXES",
    ),
    "engine.domains.science.academic.tools.latex_check": ("AcademicLatexCheckTool",),
    "engine.domains.science.academic.tools.matrix": ("AcademicMatrixTool",),
    "engine.domains.science.academic.tools.paper": ("AcademicPaperTool",),
    "engine.domains.science.academic.tools.references": ("AcademicReferencesTool", "MAX_VERIFY"),
    "engine.domains.science.academic.tools.review": ("AcademicReviewTool",),
    "engine.domains.science.academic.tools.search": ("AcademicSearchTool", "S2_KEY_ENV", "S2_KEY_FILE", "_s2_key"),
    "engine.domains.science.academic.tools.venue": ("AcademicVenueTool",),
    "engine.domains.science.academic.tools.zotero": ("AcademicZoteroTool",),
    "engine.domains.science.academic.tools.catalog": ("AGENT_TOOLS",),
    "engine.domains.science.academic.tools.doi": ("AcademicDoiTool",),
}, modules=("asyncio", "os", "re", "shutil"))
