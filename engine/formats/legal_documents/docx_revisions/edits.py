"""Applying edits as tracked changes, and checking them."""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from pathlib import Path


from engine.formats.legal_documents.docx_revisions.package import (
    DELETED_TAGS,
    DocxError,
    DocxPackage,
    IdSource,
    REVISION_TAGS,
    W_DEL,
    W_DELTEXT,
    W_INS,
    W_MOVEFROM,
    W_MOVETO,
    W_P,
    W_R,
    W_RPR,
    W_T,
    XML_NS,
    _ensure_comments_part,
    now_stamp,
    serialize,
    w,
    write_package,
)
from engine.formats.legal_documents.docx_revisions.revisions import (
    accept_all,
    element_text,
    owner_paragraph,
    top_paragraphs,
    view_paragraphs,
)


def _revision_element(tag: str, ids: IdSource, author: str, date: str):
    from lxml import etree

    element = etree.Element(tag)
    element.set(w("id"), ids.take())
    element.set(w("author"), author)
    element.set(w("date"), date)
    return element


def _text_runs(text: str, rpr, deleted: bool = False) -> list:
    """Runs carrying text (w:t or w:delText), with w:tab / w:br for tabs and new lines; rPr copied."""
    from lxml import etree

    runs = []
    for piece in re.split(r"(\t|\n)", text):
        if piece == "":
            continue
        run = etree.Element(W_R)
        if rpr is not None:
            properties = copy.deepcopy(rpr)
            for change in properties.findall(w("rPrChange")):
                properties.remove(change)
            run.append(properties)
        if piece == "\t":
            etree.SubElement(run, w("tab"))
        elif piece == "\n":
            etree.SubElement(run, w("br"))
        else:
            node = etree.SubElement(run, W_DELTEXT if deleted else W_T)
            node.text = piece
            node.set(f"{{{XML_NS}}}space", "preserve")
        runs.append(run)
    return runs


# --------------------------------------------------------------------------- #
# A copy with tracked changes from a list of edits
# --------------------------------------------------------------------------- #

@dataclass
class EditOutcome:
    applied: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    created_ids: set[str] = field(default_factory=set)
    expected_inserts: list[str] = field(default_factory=list)
    output: Path | None = None
    checks: list[str] = field(default_factory=list)
    verified: bool = False


def _visible_pieces(p) -> list[tuple]:
    """(text node, run, text) of the editable text of a paragraph (not deleted, not in nested paragraphs)."""
    pieces = []
    for node in p.iter(W_T, w("tab"), w("br"), w("cr")):
        run = node.getparent()
        if run is None or run.tag != W_R or owner_paragraph(node) is not p:
            continue
        if any(a.tag in DELETED_TAGS for a in _ancestors_until(node, p)):
            continue
        text = (node.text or "") if node.tag == W_T else ("\t" if node.tag == w("tab") else "\n")
        pieces.append((node, run, text))
    return pieces


def _ancestors_until(node, stop):
    for ancestor in node.iterancestors():
        if ancestor is stop:
            return
        yield ancestor


def _normalize_runs(p) -> None:
    """Every editable run holds one piece of content (copies of its rPr), so a run can be split or wrapped alone."""
    from lxml import etree

    content_tags = {W_T, w("tab"), w("br"), w("cr")}
    for _node, run, _text in _visible_pieces(p):
        content = [c for c in run if isinstance(c.tag, str) and c.tag != W_RPR]
        if len(content) <= 1 or not all(c.tag in content_tags for c in content):
            continue
        rpr = run.find(W_RPR)
        anchor = run
        for child in content[1:]:
            holder = etree.Element(W_R)
            if rpr is not None:
                holder.append(copy.deepcopy(rpr))
            holder.append(child)            # moves the child out of the original run
            anchor.addnext(holder)
            anchor = holder


def _single_text_run(run) -> bool:
    content = [c for c in run if isinstance(c.tag, str) and c.tag != W_RPR]
    return len(content) == 1 and content[0].tag == W_T


def _split_at(p, offset: int) -> None:
    """Splits the w:t that spans the character offset so that a run boundary falls exactly there."""
    position = 0
    for node, run, text in _visible_pieces(p):
        end = position + len(text)
        if position < offset < end and node.tag == W_T and _single_text_run(run):
            cut = offset - position
            second = copy.deepcopy(run)
            node.text = text[:cut]
            node.set(f"{{{XML_NS}}}space", "preserve")
            second_text = second.find(W_T)
            second_text.text = text[cut:]
            second_text.set(f"{{{XML_NS}}}space", "preserve")
            run.addnext(second)
            return
        position = end


def _runs_between(p, start: int, end: int) -> list:
    runs, position = [], 0
    for _node, run, text in _visible_pieces(p):
        piece_end = position + len(text)
        if start <= position and piece_end <= end and len(text) > 0:
            runs.append(run)
        position = piece_end
    return runs


def _top_container(element, p):
    """The element itself or its w:ins / w:moveTo ancestor: a new w:ins never goes inside another revision."""
    current = element
    while current.getparent() is not None and current.getparent() is not p and current.getparent().tag in (
            W_INS, W_MOVETO, W_DEL, W_MOVEFROM):
        current = current.getparent()
    return current


def _wrap_deleted(runs: list, ids: IdSource, author: str, date: str, created: set) -> list:
    """Wraps runs (consecutive siblings share one w:del) and turns their w:t into w:delText."""
    wrappers = []
    current = None
    for run in runs:
        for node in run.iter(W_T):
            node.tag = W_DELTEXT
        if current is not None and run.getprevious() is current:
            current.append(run)
            continue
        current = _revision_element(W_DEL, ids, author, date)
        created.add(current.get(w("id")))
        run.addprevious(current)
        current.append(run)
        wrappers.append(current)
    return wrappers


def _matches(p, find: str) -> list[int]:
    text = "".join(piece[2] for piece in _visible_pieces(p))
    found, start = [], 0
    while True:
        index = text.find(find, start)
        if index < 0:
            return found
        found.append(index)
        start = index + max(len(find), 1)


def apply_edits(path: Path, edits: list[dict], output: Path, author: str = "CarlEgid",
                date: str | None = None) -> EditOutcome:
    """Writes `output`: a copy of the .docx with the edits as tracked changes (+ comments), then verifies it."""
    from lxml import etree

    if not edits:
        raise DocxError("no edits given")
    package = DocxPackage(path)
    body = package.root(package.main)
    original_text = view_paragraphs(top_paragraphs(body), accept_all)
    date = date or now_stamp()
    author = (author or "CarlEgid").strip()[:100] or "CarlEgid"
    comments_root = package.root(package.part("comments.xml"))
    ids = IdSource(body)
    comment_ids = IdSource(comments_root)
    outcome = EditOutcome()
    replaced: dict[str, bytes] = {}
    for number, edit in enumerate(edits, 1):
        if not isinstance(edit, dict):
            outcome.skipped.append(f"edit {number}: not an object")
            continue
        find = str(edit.get("find") or "")
        if not find:
            outcome.skipped.append(f"edit {number}: 'find' (the text to change or the anchor) is missing")
            continue
        if "\n" in find:
            outcome.skipped.append(f"edit {number}: 'find' spans several paragraphs (give one paragraph's text)")
            continue
        mode, new_text = "comment", ""
        if edit.get("delete"):
            mode = "replace"
        elif "replace" in edit and edit.get("replace") is not None:
            mode, new_text = "replace", str(edit["replace"])
        elif edit.get("insert_after") is not None:
            mode, new_text = "after", str(edit["insert_after"])
        elif edit.get("insert_before") is not None:
            mode, new_text = "before", str(edit["insert_before"])
        comment_text = str(edit.get("comment") or "").strip()
        if mode == "comment" and not comment_text:
            outcome.skipped.append(f"edit {number}: give replace, delete, insert_after, insert_before or comment")
            continue
        occurrence = edit.get("occurrence", 1)
        every = str(occurrence).lower() == "all"
        try:
            wanted = None if every else max(1, int(occurrence))
        except (TypeError, ValueError):
            outcome.skipped.append(f"edit {number}: occurrence must be a number or 'all'")
            continue
        # the matches, in document order, then the chosen ones processed from the last (offsets stay valid)
        targets, seen = [], 0
        for p in top_paragraphs(body):
            for index in _matches(p, find):
                seen += 1
                if every or seen == wanted:
                    targets.append((p, index))
        if not targets:
            outcome.skipped.append(f"edit {number}: {find!r} not found" + (
                f" (occurrence {wanted}, found {seen})" if seen else ""))
            continue
        for p, index in reversed(targets):
            _normalize_runs(p)
            _split_at(p, index + len(find))
            _split_at(p, index)
            runs = _runs_between(p, index, index + len(find))
            if not runs or "".join(element_text(run) for run in runs) != find:
                outcome.skipped.append(f"edit {number}: {find!r} could not be isolated in its runs")
                continue
            rpr = runs[0].find(W_RPR)
            first_element, last_element = runs[0], runs[-1]
            if mode == "replace":
                wrappers = _wrap_deleted(runs, ids, author, date, outcome.created_ids)
                first_element, last_element = wrappers[0], wrappers[-1]
            if new_text and mode in ("replace", "after", "before"):
                inserted = _revision_element(W_INS, ids, author, date)
                outcome.created_ids.add(inserted.get(w("id")))
                for run in _text_runs(new_text, rpr):
                    inserted.append(run)
                if mode == "before":
                    _top_container(first_element, p).addprevious(inserted)
                    first_element = inserted
                else:
                    _top_container(last_element, p).addnext(inserted)
                    last_element = inserted
                outcome.expected_inserts.append(new_text)
            if comment_text:
                if comments_root is None:
                    comments_root, _ = _ensure_comments_part(package, replaced)
                    comment_ids = IdSource(comments_root)
                cid = comment_ids.take()
                start = etree.Element(w("commentRangeStart"))
                start.set(w("id"), cid)
                end = etree.Element(w("commentRangeEnd"))
                end.set(w("id"), cid)
                _top_container(first_element, p).addprevious(start)
                container = _top_container(last_element, p)
                container.addnext(end)
                reference_run = etree.Element(W_R)
                reference = etree.SubElement(reference_run, w("commentReference"))
                reference.set(w("id"), cid)
                end.addnext(reference_run)
                comment = etree.SubElement(comments_root, w("comment"))
                comment.set(w("id"), cid)
                comment.set(w("author"), author)
                comment.set(w("date"), date)
                comment.set(w("initials"), "".join(part[0] for part in author.split()[:3]).upper() or "G")
                for line in comment_text.split("\n"):
                    paragraph = etree.SubElement(comment, W_P)
                    for run in _text_runs(line, None):
                        paragraph.append(run)
            what = {"replace": f"replaced with {new_text!r}" if new_text else "deleted",
                    "after": f"{new_text!r} inserted after", "before": f"{new_text!r} inserted before",
                    "comment": "commented"}[mode]
            outcome.applied.append(f"edit {number}: {find!r} {what}" + (f" + comment {comment_text!r}"
                                                                         if comment_text and mode != "comment" else ""))
    if not outcome.applied:
        return outcome
    replaced[package.main] = serialize(body)
    if comments_root is not None:
        replaced[package.part("comments.xml")] = serialize(comments_root)
    write_package(package, output, replaced)
    outcome.output = output
    verify_edits(output, original_text, outcome)
    return outcome


def verify_edits(output: Path, original_text: list[str], outcome: EditOutcome) -> None:
    """Reopens the written copy: it opens, every revision made is there, rejecting them gives back the original."""
    try:
        import docx

        docx.Document(str(output))
        outcome.checks.append("opens in python-docx: yes")
        opened = True
    except Exception as exc:                 # noqa: BLE001 - any failure of the package is the finding
        outcome.checks.append(f"opens in python-docx: NO ({exc})")
        opened = False
    package = DocxPackage(output)
    body = package.root(package.main)
    paragraphs = top_paragraphs(body)
    present = {element.get(w("id")) for element in body.iter(*REVISION_TAGS)}
    missing = outcome.created_ids - present
    outcome.checks.append(f"tracked changes made: {len(outcome.created_ids)}, found when reopened: "
                          f"{len(outcome.created_ids - missing)}")
    ours = outcome.created_ids

    def reject_ours(element) -> bool:
        return element.get(w("id")) not in ours

    restored = view_paragraphs(paragraphs, reject_ours) == original_text
    outcome.checks.append("rejecting these changes gives back the original text: " + ("yes" if restored else "NO"))
    accepted = "\n".join(view_paragraphs(paragraphs, accept_all))
    inserts_ok = all(text in accepted for text in outcome.expected_inserts)
    outcome.checks.append("accepting them gives the new text: " + ("yes" if inserts_ok else "NO"))
    outcome.verified = opened and not missing and restored and inserts_ok
