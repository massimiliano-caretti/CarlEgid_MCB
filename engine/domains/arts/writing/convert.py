"""
Document conversions for writers through the existing program paths (engine/formats/common/programs.py: every
program sandboxed, no network, time and output limits, never installed by CarlEgid):

  pandoc       Markdown, DOCX, ODT, RTF, HTML, LaTeX, EPUB, reStructuredText, Org, JATS, DocBook, FB2, Textile ->
               Markdown, DOCX, ODT, RTF, HTML, LaTeX, EPUB, JATS, DocBook, plain text (found next to the agent's
               Python, like create_document's, or on the PATH)
  libreoffice  DOC, DOCX, ODT, RTF, WPD, Pages... -> PDF, DOCX, ODT, RTF, TXT (headless, macros disabled)
  calibre      EPUB, MOBI, AZW3, FB2, PDF, DOCX, TXT, HTMLZ -> EPUB, MOBI, AZW3, PDF, DOCX, TXT, FB2 (ebook-convert)

choose_program() picks one when the caller does not: e-book targets (epub from an e-book, mobi, azw3, fb2) ->
Calibre; PDF -> LibreOffice for office documents, Calibre for e-books; everything Pandoc reads and writes -> Pandoc;
the rest -> LibreOffice. The output file is new (never over an existing one); the source is never changed.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

from engine.core.platform.program_paths import env_program_dirs, which

PANDOC_FROM = {".md": "markdown", ".markdown": "markdown", ".docx": "docx", ".odt": "odt", ".rtf": "rtf",
               ".html": "html", ".htm": "html", ".tex": "latex", ".epub": "epub", ".rst": "rst", ".org": "org",
               ".xml": "jats", ".dbk": "docbook", ".fb2": "fb2", ".textile": "textile", ".txt": "markdown"}
PANDOC_TO = {"md": "markdown", "docx": "docx", "odt": "odt", "rtf": "rtf", "html": "html", "tex": "latex",
             "epub": "epub3", "xml": "jats", "jats": "jats", "dbk": "docbook", "txt": "plain"}
LIBREOFFICE_FROM = {".doc", ".docx", ".odt", ".rtf", ".wpd", ".pages", ".fodt", ".txt", ".html", ".htm", ".wps", ".sxw"}
LIBREOFFICE_TO = {"pdf", "docx", "odt", "rtf", "txt"}
EBOOK_FROM = {".epub", ".mobi", ".azw3", ".azw", ".fb2", ".pdf", ".docx", ".txt", ".htmlz", ".lit", ".pdb", ".odt",
              ".rtf"}
EBOOK_TO = {"epub", "mobi", "azw3", "pdf", "docx", "txt", "fb2"}
EBOOK_SUFFIXES = {".epub", ".mobi", ".azw3", ".azw", ".fb2", ".htmlz", ".lit", ".pdb"}
PROGRAMS = ("pandoc", "libreoffice", "calibre")


class ConversionUnavailable(ValueError):
    """No installed program can do this conversion (the text names what to install)."""


def find_pandoc(settings=None) -> str | None:
    python = getattr(getattr(settings, "agent", None), "python_executable", None)
    if python:
        folders = [Path(python).parent]
        if sys.platform.startswith("win"):          # conda on Windows: python.exe at the root, pandoc in Library\bin
            folders += [folder for folder in env_program_dirs(Path(python).parent) if folder not in folders]
        for folder in folders:
            for name in ("pandoc", "pandoc.exe"):
                candidate = folder / name
                if candidate.is_file():
                    return str(candidate)
    found = which("pandoc")
    return str(found) if found else None


def can_convert(program: str, source: Path, target: str) -> bool:
    suffix = source.suffix.lower()
    if program == "pandoc":
        return suffix in PANDOC_FROM and target in PANDOC_TO
    if program == "libreoffice":
        return suffix in LIBREOFFICE_FROM and target in LIBREOFFICE_TO
    if program == "calibre":
        return suffix in EBOOK_FROM and target in EBOOK_TO
    return False


def choose_program(source: Path, target: str, available: dict[str, bool]) -> str:
    suffix = source.suffix.lower()
    if target in ("mobi", "azw3", "fb2") or (target == "epub" and suffix in EBOOK_SUFFIXES) or \
            (suffix in EBOOK_SUFFIXES and target in EBOOK_TO):
        order = ["calibre", "pandoc"]
    elif target == "pdf":
        order = ["libreoffice", "calibre"]
    else:
        order = ["pandoc", "libreoffice", "calibre"]
    possible = [name for name in order if can_convert(name, source, target)]
    for name in possible:
        if available.get(name):
            return name
    if possible:
        raise ConversionUnavailable(f"{source.suffix} -> .{target} needs " + " or ".join(possible) +
                                    ", not installed on this computer")
    raise ConversionUnavailable(f"no converter handles {source.suffix} -> .{target}")


def convert(source: Path, target_path: Path, program: str, settings=None) -> Path:
    """Runs the conversion; target_path must not exist (the caller picks a free name)."""
    from engine.formats.common.programs import conversion_timeout, ebook_convert, libreoffice_convert, run_program

    target = target_path.suffix.lstrip(".").lower()
    if target_path.exists():
        raise ValueError(f"{target_path} already exists")
    if not can_convert(program, source, target):
        raise ConversionUnavailable(f"{program} does not convert {source.suffix} -> .{target}")
    with tempfile.TemporaryDirectory(prefix="carlegid-convert-") as folder:
        work = Path(folder)
        if program == "pandoc":
            pandoc = find_pandoc(settings)
            if not pandoc:
                raise ConversionUnavailable("Pandoc is not installed")
            out = work / "out"
            out.mkdir()
            produced = out / f"result.{target}"
            run_program([pandoc, "-f", PANDOC_FROM[source.suffix.lower()], "-t", PANDOC_TO[target], "--standalone",
                         "--sandbox", str(source.resolve()), "-o", str(produced)], work,
                        timeout_s=conversion_timeout(source), readable=[source.resolve()])
        elif program == "libreoffice":
            produced = libreoffice_convert(source, target, work)
        else:
            produced = ebook_convert(source, work, f".{target}")
        if not produced.is_file():
            raise ValueError(f"{program} produced no file")
        target_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(produced, target_path)
    return target_path
