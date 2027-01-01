"""
The "academic" domain agent: Academic Research & Publishing, from the literature to the camera-ready paper
(engine/domains/science/academic, the tools in engine/domains/science/academic/tools/).

It searches the literature on the public scholarly APIs (arXiv, Semantic Scholar, OpenAlex, Crossref, DBLP, PubMed)
with the snowball, builds the review matrix only from quotes found in the sources, cleans and verifies the
references (Zotero on this computer, BibTeX / BibLaTeX / RIS / CSL-JSON / EndNote XML; a reference with no record
is NOT FOUND), checks and builds the LaTeX paper against the venue's rules (CEUR-ART, IEEEtran, acmart, LNCS,
Elsevier, arXiv), keeps the figure scripts next to the paper, traces every number of the paper to its source, writes
the self-review and the point-by-point response letter, and puts the deadlines in the calendar.

Offered on demand only (engine/domains/framework/on_demand.py): the words of research publishing (BibTeX, arXiv, peer review,
camera-ready, call for papers...), the file formats of LaTeX and of reference managers, or "@academic". The prose
style belongs to the Writing agent, which it may call (nested delegation, depth 1); the experiments and their
registry belong to the AI / ML Research agent, which writes the results this agent turns into tables and figures.
academic_doi (one DOI / arXiv id -> record, BibTeX, retraction) stays in the main loop as a keyword-only read.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import ENGINE, PROGRAM, PYTHON, Dependency, OnlineService
from engine.domains.science.academic.tools import AGENT_TOOLS, AcademicDoiTool  # noqa: F401  (main_tools: the .md)

PUBLIC = "Public scholarly data, anonymous request: only the search words / identifiers are sent"
SERVICES = {
    "openalex": OnlineService("openalex", "OpenAlex (online)", "works, citation counts, references and cited-by",
                              consent=False, note=PUBLIC + " (and academic.contact_email when you set it)."),
    "crossref": OnlineService("crossref", "Crossref (online)", "DOI records, reference verification, retraction "
                              "notices", consent=False, note=PUBLIC + " (and academic.contact_email when you set it)."),
    "arxiv": OnlineService("arxiv", "arXiv API (online)", "preprints and their metadata", consent=False,
                           note=PUBLIC + "; one request every 3 seconds."),
    "semantic_scholar": OnlineService("semantic_scholar", "Semantic Scholar (online)", "papers and citation counts",
                                      consent=False, note=PUBLIC + "; an optional free key goes in "
                                                                   "data/secrets/semantic_scholar_key."),
    "dblp": OnlineService("dblp", "DBLP (online)", "computer-science publications", consent=False, note=PUBLIC + "."),
    "pubmed": OnlineService("pubmed", "PubMed / NCBI E-utilities (online)", "biomedical literature", consent=False,
                            note=PUBLIC + "."),
    "wikicfp": OnlineService("wikicfp", "WikiCFP (online)", "calls for papers and their deadlines", consent=False,
                             note=PUBLIC + "; dates to confirm on the venue's own page."),
}

TEX_INSTALL = {"linux": "sudo apt install texlive-latex-extra texlive-luatex texlive-bibtex-extra latexmk",
               "windows": "winget install MiKTeX.MiKTeX", "macos": "brew install --cask mactex-no-gui"}

AGENT = load_agent(
    Path(__file__).with_name("academic.md"),
    agent_tools=AGENT_TOOLS,
    dependencies=(
        Dependency("tex", "TeX distribution (TeX Live / MiKTeX / MacTeX)", PROGRAM, "lualatex|pdflatex",
                   "builds the paper (LuaLaTeX / pdfLaTeX, BibTeX)", "LPPL / GPL (free)", TEX_INSTALL,
                   url="https://www.tug.org/texlive/"),
        Dependency("latexmk", "latexmk", PROGRAM, "latexmk", "runs the LaTeX passes and the bibliography in the "
                   "right order (-norc: no rc file is read)", "GPL-2.0+",
                   {"linux": "sudo apt install latexmk", "windows": "MiKTeX includes latexmk (it needs Perl: "
                    "winget install StrawberryPerl.StrawberryPerl)", "macos": "sudo tlmgr install latexmk   "
                    "(included in MacTeX)"}, url="https://ctan.org/pkg/latexmk"),
        Dependency("biber", "Biber", PROGRAM, "biber", "the BibLaTeX bibliography backend", "Artistic-2.0",
                   {"linux": "sudo apt install biber", "windows": "MiKTeX includes biber (or: mpm --install=biber)",
                    "macos": "sudo tlmgr install biber   (included in MacTeX)"}, url="https://ctan.org/pkg/biber"),
        Dependency("chktex", "ChkTeX", PROGRAM, "chktex", "LaTeX lint (typographic and syntax warnings)", "GPL-2.0+",
                   {"linux": "sudo apt install chktex", "windows": "MiKTeX includes chktex (or: mpm --install=chktex)",
                    "macos": "brew install chktex"}, url="https://www.nongnu.org/chktex/"),
        Dependency("pandoc", "Pandoc", PROGRAM, "pandoc", "the paper as DOCX with citeproc (journal Word templates)",
                   "GPL-2.0+", {"linux": "sudo apt install pandoc", "windows": "winget install JohnMacFarlane.Pandoc",
                                "macos": "brew install pandoc"}, url="https://pandoc.org"),
        Dependency("quarto", "Quarto", PROGRAM, "quarto", "Quarto .qmd papers and reports (optional)", "MIT",
                   {"linux": "download the .deb from https://quarto.org/docs/get-started/ and run: sudo apt install "
                             "./quarto-*-linux-amd64.deb", "windows": "winget install Posit.Quarto",
                    "macos": "brew install --cask quarto"}, url="https://quarto.org"),
        Dependency("pdffonts", "Poppler utilities (pdffonts)", PROGRAM, "pdffonts", "the fonts of the PDF: embedded? "
                   "Type 3? (pypdf is used without it)", "GPL-2.0+",
                   {"linux": "sudo apt install poppler-utils", "macos": "brew install poppler",
                    "windows": "download Poppler for Windows from https://github.com/oschwartz10612/poppler-windows/"
                               "releases and add its Library\\bin folder to PATH"},
                   url="https://poppler.freedesktop.org"),
        Dependency("pdfimages", "Poppler utilities (pdfimages)", PROGRAM, "pdfimages", "the resolution (dpi) of every "
                   "image in the PDF", "GPL-2.0+",
                   {"linux": "sudo apt install poppler-utils", "macos": "brew install poppler",
                    "windows": "download Poppler for Windows from https://github.com/oschwartz10612/poppler-windows/"
                               "releases and add its Library\\bin folder to PATH"},
                   url="https://poppler.freedesktop.org"),
        Dependency("pypdf", "pypdf", ENGINE, "pypdf", "PDF text per page, page count and sizes, fonts", "BSD-3-Clause",
                   {"any": "pip install pypdf (in CarlEgid's engine environment)"}, url="https://pypdf.readthedocs.io"),
        Dependency("matplotlib", "Matplotlib", PYTHON, "matplotlib", "the figure scripts kept next to the paper",
                   "Matplotlib licence (PSF-based, BSD-compatible)",
                   {"any": "pip install matplotlib (in the agent's Python environment, agent.python_executable)"},
                   url="https://matplotlib.org"),
        Dependency("zotero", "Zotero", PROGRAM, "zotero", "the reference library (local API on this computer; "
                   "Better BibTeX plugin for stable citation keys)", "AGPL-3.0",
                   {"linux": "flatpak install flathub org.zotero.Zotero   (or the tarball from "
                             "https://www.zotero.org/download/)", "windows": "winget install DigitalScholar.Zotero",
                    "macos": "brew install --cask zotero"}, url="https://www.zotero.org"),
    ),
    online=tuple(SERVICES.values()),
)
