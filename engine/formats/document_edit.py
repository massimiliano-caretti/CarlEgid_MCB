"""
Editing a word-processing document CarlEgid cannot write in its own format (owner 2026-11-11: "voglio che carlegid
possa anche aprire leggere e modificare i file pages"): Apple Pages above all, also Word, OpenDocument and the older
formats LibreOffice reads.

  edit_document(source, edits, ...)   a NEW Word copy next to the source with the edits made; the source is only read

HOW
  1. the source as a .docx: a .docx is used as it is; any other format is converted by LibreOffice (headless,
     sandboxed: engine/formats/common/programs.libreoffice_convert) into a temporary folder. No free program writes
     the Pages format (Apple's IWA: protobuf parts; LibreOffice's libetonyek only imports it), so a Pages edit gives
     a .docx, which Pages on the Mac, the iPad and iCloud opens and saves again as .pages.
  2. the edits (find + replace / delete / insert_after / insert_before, a comment) as tracked changes, verified by
     reopening (engine/formats/legal_documents/docx_revisions.apply_edits: rejecting them gives back the text,
     accepting them gives the new one).
  3. plain edits (tracked False, the default): CarlEgid's own changes accepted (each w:del of ours dropped, each w:ins
     unwrapped), changes already in the document left as they were; checked again: the clean copy's text is the
     accepted text of step 2 and none of our revisions is left.
  4. on a Mac with Pages installed (and as_pages True): Pages itself opens the copy and saves it as a real .pages next
     to the .docx (osascript); anywhere else the .docx is the result. NOT verified on a Mac yet (none here).

The output name is free (stem_edited.docx, stem_edited_2.docx...): an existing file, the source above all, is never
replaced. A converted source is told: its text, headings, lists and tables come through, its free layout (text boxes,
some styles, decorative images) may differ.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

# Formats read and converted to .docx (LibreOffice's Writer filters); .docx family used as it is
DOCX_SUFFIXES = (".docx", ".docm", ".dotx", ".dotm")
CONVERTED_SUFFIXES = (".pages", ".odt", ".ott", ".fodt", ".doc", ".dot", ".rtf", ".wpd", ".wps", ".sxw", ".lwp", ".abw")
EDITABLE_SUFFIXES = DOCX_SUFFIXES + CONVERTED_SUFFIXES
PAGES_APP = Path("/Applications/Pages.app")
MAC_SAVE_TIMEOUT_S = 120
LAYOUT_NOTE = ("converted by LibreOffice: the text, headings, lists and tables come through; free text boxes, some "
               "styles and decorative images may look different")


@dataclass
class DocumentEdit:
    output: Path | None = None
    pages_copy: Path | None = None
    applied: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    checks: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    verified: bool = False


def editable(path: Path) -> bool:
    return path.suffix.lower() in EDITABLE_SUFFIXES


def as_docx(source: Path, work: Path) -> Path:
    """The source as a .docx inside `work` (a .docx itself, else LibreOffice's conversion)."""
    from engine.formats.common.programs import libreoffice_convert

    if source.suffix.lower() in DOCX_SUFFIXES:
        return source
    return libreoffice_convert(source, "docx", work)


def accept_ours(tracked: Path, output: Path, ours: set[str]) -> None:
    """`output`: the tracked copy with only CarlEgid's own revisions (ids in `ours`) accepted."""
    from engine.formats.legal_documents.docx_revisions import (DELETED_TAGS, INSERTED_TAGS, DocxPackage, serialize,
                                                               w, write_package)

    package = DocxPackage(tracked)
    body = package.root(package.main)
    for element in list(body.iter(*DELETED_TAGS)):
        if element.get(w("id")) in ours:
            element.getparent().remove(element)
    for element in list(body.iter(*INSERTED_TAGS)):
        if element.get(w("id")) in ours:
            parent, index = element.getparent(), element.getparent().index(element)
            for offset, child in enumerate(list(element)):
                parent.insert(index + offset, child)
            parent.remove(element)
    write_package(package, output, {package.main: serialize(body)})


def check_clean(tracked: Path, clean: Path, ours: set[str]) -> list[str]:
    """Problems of the clean copy ([] = it holds the accepted text and none of our revisions)."""
    from engine.formats.legal_documents.docx_revisions import (REVISION_TAGS, DocxPackage, accept_all, top_paragraphs,
                                                               view_paragraphs, w)

    def text(path: Path) -> tuple[list[str], set[str]]:
        package = DocxPackage(path)
        body = package.root(package.main)
        ids = {element.get(w("id")) for element in body.iter(*REVISION_TAGS)}
        return view_paragraphs(top_paragraphs(body), accept_all), ids

    expected, _ = text(tracked)
    found, ids = text(clean)
    problems = []
    if found != expected:
        problems.append("its text differs from the accepted edits")
    if ids & ours:
        problems.append(f"{len(ids & ours)} of CarlEgid's revisions left")
    return problems


def applescript_text(path: Path) -> str:
    return '"' + str(path).replace("\\", "\\\\").replace('"', '\\"') + '"'


def save_as_pages(docx: Path, target: Path) -> str:
    """Pages (macOS) opens `docx` and saves it as `target`; "" when done, else why not."""
    if sys.platform != "darwin" or not PAGES_APP.is_dir():
        return "Pages is not installed here (only on a Mac)"
    program = shutil.which("osascript")
    if program is None:
        return "osascript is missing"
    script = (f'tell application "Pages"\nset theDocument to open (POSIX file {applescript_text(docx)})\n'
              f'save theDocument in (POSIX file {applescript_text(target)})\nclose theDocument saving no\nend tell')
    try:
        done = subprocess.run([program, "-e", script], capture_output=True, text=True, timeout=MAC_SAVE_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"Pages did not answer ({exc})"
    if done.returncode != 0 or not target.exists():
        return f"Pages could not save it ({(done.stderr or '').strip()[-200:] or 'no file'})"
    return ""


def free_name(folder: Path, stem: str, suffix: str) -> Path:
    from engine.storage.output_names import unique_output

    return unique_output(folder, stem, suffix, fallback="document", limit=100)


def edit_document(source: Path, edits: list[dict], tracked: bool = False, author: str = "CarlEgid",
                  as_pages: bool = True, folder: Path | None = None) -> DocumentEdit:
    """A new .docx (in `folder`, default the source's own) with the edits; the source is never written."""
    from engine.formats.legal_documents.docx_revisions import apply_edits

    result = DocumentEdit()
    converted = source.suffix.lower() not in DOCX_SUFFIXES
    target_folder = folder or source.parent
    with tempfile.TemporaryDirectory(prefix="carlegid-docedit-") as tmp:
        work = Path(tmp)
        docx = as_docx(source, work)
        staged = work / "tracked.docx"
        outcome = apply_edits(docx, edits, staged, author)
        result.applied, result.skipped, result.checks = outcome.applied, outcome.skipped, list(outcome.checks)
        if outcome.output is None:
            return result
        final = staged
        if not tracked:
            final = work / "clean.docx"
            accept_ours(staged, final, outcome.created_ids)
            problems = check_clean(staged, final, outcome.created_ids)
            result.checks.append("plain copy (CarlEgid's changes accepted): " + ("; ".join(problems) or "ok"))
            outcome.verified = outcome.verified and not problems
        result.verified = outcome.verified
        result.output = free_name(target_folder, f"{source.stem}_edited", ".docx")
        shutil.copyfile(final, result.output)
    if converted:
        result.notes.append(f"{source.name} {LAYOUT_NOTE}")
    if source.suffix.lower() == ".pages" and as_pages:
        pages = free_name(target_folder, f"{source.stem}_edited", ".pages")
        why = save_as_pages(result.output, pages)
        if why:
            result.notes.append(f"kept as Word: {why}; Pages opens the .docx and saves it as .pages")
        else:
            result.pages_copy = pages
    return result


__all__ = ["EDITABLE_SUFFIXES", "DocumentEdit", "editable", "edit_document"]
