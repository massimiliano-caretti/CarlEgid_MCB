"""Comparing two versions word by word and writing the redline document."""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


from engine.formats.legal_documents.docx_revisions.package import (
    DocxError,
    DocxPackage,
    IdSource,
    REVISION_TAGS,
    W_DEL,
    W_INS,
    W_P,
    W_PPR,
    W_RPR,
    now_stamp,
    w,
)
from engine.formats.legal_documents.docx_revisions.revisions import (
    accept_all,
    reject_all,
    top_paragraphs,
    view_paragraphs,
)
from engine.formats.legal_documents.docx_revisions.edits import _revision_element, _text_runs


# --------------------------------------------------------------------------- #
# Redline: word-level comparison of two versions
# --------------------------------------------------------------------------- #

TOKEN = re.compile(r"\w+|\s+|[^\w\s]", re.UNICODE)


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def version_paragraphs(path: Path | None = None, text: str | None = None) -> tuple[list[str], str]:
    """(non-empty paragraphs, note) of a .docx (revisions accepted) or of a text file / text."""
    note = ""
    if path is not None:
        from engine.formats.legal_documents import is_docx

        if is_docx(path):
            report_package = DocxPackage(path)
            body = report_package.root(report_package.main)
            pending = sum(1 for _ in body.iter(*REVISION_TAGS))
            if pending:
                note = f"{Path(path).name} has {pending} tracked changes: compared with them accepted"
            paragraphs = view_paragraphs(top_paragraphs(body), accept_all)
        else:
            raw = Path(path).read_bytes()
            if b"\x00" in raw[:4096]:
                raise DocxError(f"{Path(path).name} is not a text file or a .docx")
            paragraphs = raw.decode("utf-8", errors="replace").splitlines()
    else:
        paragraphs = (text or "").splitlines()
    return [c for c in (_clean(p) for p in paragraphs) if c], note


@dataclass
class RedlineParagraph:
    ops: list[tuple[str, str]]            # ("=" | "-" | "+", text)
    whole: str = "="                      # "=" paired / changed paragraph, "-" removed, "+" added


@dataclass
class Redline:
    paragraphs: list[RedlineParagraph]
    words_inserted: int = 0
    words_deleted: int = 0
    changed: int = 0
    added: int = 0
    removed: int = 0

    def marked(self) -> list[str]:
        lines = []
        for paragraph in self.paragraphs:
            if paragraph.whole == "-":
                lines.append(f"[-{paragraph.ops[0][1]}-] [-¶-]")
            elif paragraph.whole == "+":
                lines.append(f"{{+{paragraph.ops[0][1]}+}} {{+¶+}}")
            else:
                lines.append("".join(t if op == "=" else f"[-{t}-]" if op == "-" else f"{{+{t}+}}"
                                     for op, t in paragraph.ops))
        return lines

    def summary(self) -> str:
        return (f"{self.words_deleted} words deleted, {self.words_inserted} words inserted; paragraphs: "
                f"{self.changed} changed, {self.added} added, {self.removed} removed")


def _words(text: str) -> int:
    return len(re.findall(r"\w+", text))


def word_diff(a: str, b: str) -> list[tuple[str, str]]:
    ta, tb = TOKEN.findall(a), TOKEN.findall(b)
    ops: list[tuple[str, str]] = []

    def add(op: str, text: str) -> None:
        if not text:
            return
        if ops and ops[-1][0] == op:
            ops[-1] = (op, ops[-1][1] + text)
        else:
            ops.append((op, text))

    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, ta, tb, autojunk=False).get_opcodes():
        if tag == "equal":
            add("=", "".join(ta[i1:i2]))
        else:
            add("-", "".join(ta[i1:i2]))
            add("+", "".join(tb[j1:j2]))
    return ops


def redline(a: list[str], b: list[str]) -> Redline:
    result = Redline([])
    matcher = difflib.SequenceMatcher(None, a, b, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            result.paragraphs += [RedlineParagraph([("=", text)]) for text in a[i1:i2]]
            continue
        olds, news = a[i1:i2], b[j1:j2]
        pairs = min(len(olds), len(news)) if tag == "replace" else 0
        for k in range(pairs):
            ratio = difflib.SequenceMatcher(None, TOKEN.findall(olds[k]), TOKEN.findall(news[k]), autojunk=False).ratio()
            if ratio >= 0.3:
                ops = word_diff(olds[k], news[k])
                result.paragraphs.append(RedlineParagraph(ops))
                result.changed += 1
                result.words_deleted += sum(_words(t) for op, t in ops if op == "-")
                result.words_inserted += sum(_words(t) for op, t in ops if op == "+")
            else:
                result.paragraphs.append(RedlineParagraph([("-", olds[k])], "-"))
                result.paragraphs.append(RedlineParagraph([("+", news[k])], "+"))
                result.removed += 1
                result.added += 1
                result.words_deleted += _words(olds[k])
                result.words_inserted += _words(news[k])
        for text in olds[pairs:]:
            result.paragraphs.append(RedlineParagraph([("-", text)], "-"))
            result.removed += 1
            result.words_deleted += _words(text)
        for text in news[pairs:]:
            result.paragraphs.append(RedlineParagraph([("+", text)], "+"))
            result.added += 1
            result.words_inserted += _words(text)
    return result


def write_redline_docx(result: Redline, output: Path, author: str = "CarlEgid comparison",
                       title: str = "") -> None:
    """A .docx whose tracked changes turn version A into version B (removed paragraphs: deleted paragraph marks)."""
    import docx
    from lxml import etree

    document = docx.Document()
    body = document.element.body
    for child in list(body):
        if child.tag == W_P:
            body.remove(child)
    section = body.find(w("sectPr"))
    date = now_stamp()
    ids = IdSource()
    properties = document.core_properties          # not the template's own "python-docx" author and dates
    properties.author = properties.last_modified_by = author
    properties.title = title
    properties.created = properties.modified = datetime.now(timezone.utc).replace(tzinfo=None)
    properties.revision = 1

    def paragraph_element(ops: list[tuple[str, str]], mark: str | None):
        p = etree.Element(W_P)
        if mark is not None:
            ppr = etree.SubElement(p, W_PPR)
            rpr = etree.SubElement(ppr, W_RPR)
            rpr.append(_revision_element(W_DEL if mark == "-" else W_INS, ids, author, date))
        for op, text in ops:
            if op == "=":
                for run in _text_runs(text, None):
                    p.append(run)
            else:
                wrapper = _revision_element(W_DEL if op == "-" else W_INS, ids, author, date)
                for run in _text_runs(text, None, deleted=op == "-"):
                    wrapper.append(run)
                p.append(wrapper)
        return p

    for paragraph in result.paragraphs:
        element = paragraph_element(paragraph.ops, None if paragraph.whole == "=" else paragraph.whole)
        if section is not None:
            section.addprevious(element)
        else:
            body.append(element)
    output.parent.mkdir(parents=True, exist_ok=True)
    document.save(str(output))


def verify_redline(output: Path, a: list[str], b: list[str]) -> list[str]:
    """Reopens a redline .docx: accept-all must give version B, reject-all version A."""
    package = DocxPackage(output)
    paragraphs = top_paragraphs(package.root(package.main))
    accepted = [c for c in (_clean(t) for t in view_paragraphs(paragraphs, accept_all)) if c]
    rejected = [c for c in (_clean(t) for t in view_paragraphs(paragraphs, reject_all)) if c]
    return [f"accept-all gives the new version: {'yes' if accepted == b else 'NO'}",
            f"reject-all gives the old version: {'yes' if rejected == a else 'NO'}"]
