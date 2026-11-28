"""
Legal document checks: technical checks of the files lawyers and offices exchange - never legal advice.

  docx_revisions   Word tracked changes (insertions, deletions, moves, formatting changes, paragraph marks, table
                   rows) with author and date; comments with replies, ranges and the "done" flag; the document with the
                   revisions marked, and the accept-all / reject-all views; a word-level redline between two versions
                   (.docx or text), also written as a .docx with tracked changes; a copy with tracked changes made from
                   a list of edits, validated by reopening it.
  pdf_redaction    PDF redaction and metadata check: text still present under dark boxes or redaction-looking
                   annotations, unapplied Redact annotations, hidden layers, white / invisible / off-page text,
                   metadata (Info, XMP), incremental-update history, embedded files and JavaScript; and a cleaned NEW
                   copy (the original is never touched): true redaction (the glyphs removed from the content streams),
                   metadata, attachments and JavaScript removed, verified by re-extracting.
  pdf_content      the content-stream interpreter both use (glyph boxes, fills, images, layers) and the rewriting.

short_description() is the one-line review note of an uploaded .docx / PDF (legaldocs.describe_attachments, off by
default).
"""

from __future__ import annotations

from pathlib import Path

NOT_LEGAL_ADVICE = "Technical check, not legal advice."

DOCX_SUFFIXES = (".docx", ".docm", ".dotx", ".dotm")


def is_docx(path: Path) -> bool:
    return Path(path).suffix.lower() in DOCX_SUFFIXES


def is_pdf(path: Path) -> bool:
    return Path(path).suffix.lower() == ".pdf"


def short_description(path: Path, max_pdf_pages: int = 500) -> str:
    """One line for an uploaded .docx / PDF: what a reviewer should know before sending it ("" = nothing to say)."""
    path = Path(path)
    if is_docx(path):
        from engine.formats.legal_documents.docx_revisions import DocxReport

        report = DocxReport.read(path)
        if not report.revisions and not report.comments and not report.hidden_text:
            return ""
        authors = ", ".join(report.authors())
        parts = [f"Word document with {len(report.revisions)} tracked changes" + (f" by {authors}" if authors else ""),
                 f"{len(report.comments)} comments"]
        if report.hidden_text:
            parts.append(f"hidden text in {len(report.hidden_text)} paragraphs")
        return "; ".join(parts) + " (word_revisions shows them). " + NOT_LEGAL_ADVICE
    if is_pdf(path):
        from engine.formats.legal_documents.pdf_redaction import check_pdf

        report = check_pdf(path, max_pdf_pages)
        parts = []
        if report.covered:
            parts.append(f"text still extractable under black boxes / annotations on "
                         f"{len({f.page for f in report.covered})} pages")
        if report.redact_annotations:
            parts.append(f"{len(report.redact_annotations)} unapplied Redact annotations")
        if report.hidden:
            parts.append("hidden text (" + ", ".join(sorted({f.kind for f in report.hidden})) + ")")
        if report.revisions > 1:
            parts.append(f"{report.revisions} revisions (incremental updates)")
        if report.attachments:
            parts.append(f"{len(report.attachments)} embedded files")
        if report.javascript:
            parts.append("JavaScript")
        author = report.metadata.get("Author") or report.xmp.get("author")
        if author:
            parts.append(f"metadata author {author!r}")
        if not parts:
            return ""
        return "PDF check: " + "; ".join(parts) + " (pdf_redaction_check cleans a copy). " + NOT_LEGAL_ADVICE
    return ""


def unique_output(folder: Path, stem: str, suffix: str) -> Path:
    """folder/stem.suffix, or stem_2, stem_3...: an existing file (the original above all) is never replaced."""
    from engine.storage.output_names import unique_output as free_output

    return free_output(folder, stem, suffix, fallback="document", limit=100)
