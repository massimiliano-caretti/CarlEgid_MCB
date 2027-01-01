"""
The R language pack: R packages (DESCRIPTION), renv projects, RStudio projects and folders of R / R Markdown /
Quarto code. The note says the package, renv, testthat and the documents; the pack's tools run lintr, styler (dry run)
and a parse check of the .R files. Heavy statistics stay with the social-science agent's R tools.
"""

from __future__ import annotations

import re
from pathlib import Path

from engine.coding.language_packs import SearchSpec
from engine.coding.language_packs.pack_kit import make_pack, read_text


def facts(root: Path) -> list[str]:
    from engine.coding.language_packs.toolchains import project_files

    text = read_text(root / "DESCRIPTION")
    package = re.search(r"^Package:\s*(\S+)", text, re.MULTILINE)
    version = re.search(r"^Version:\s*(\S+)", text, re.MULTILINE)
    parts = [f"R package {package.group(1)} {version.group(1) if version else ''}".strip() if package else "R code"]
    parts.append("renv (renv.lock)" if (root / "renv.lock").exists() else "no renv")
    if (root / "tests" / "testthat").is_dir():
        parts.append("testthat tests")
    documents = project_files(root, (".rmd", ".qmd"), 50)
    if documents:
        parts.append(f"{len(documents)} R Markdown / Quarto documents")
    return ["; ".join(parts) + "."]


RULES = (
    "Vectorised code, no objects grown in loops; testthat for tests (devtools::test()); renv::restore / "
    "install.packages only with the user's OK; numbers and plots come from running R, never estimated.",
)

SEARCH = SearchSpec("r", "r", ("cran.r-project.org", "rdocumentation.org"), "cran")

PACK = make_pack("r", "R", facts, RULES, search=SEARCH)
