"""Tracked changes and comments of a document: segments, revisions, accept / reject views."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable


from engine.formats.legal_documents.docx_revisions.package import (
    CHANGE_KINDS,
    DELETED_TAGS,
    FORMAT_NAMES,
    INSERTED_TAGS,
    OFF_VALUES,
    REVISION_TAGS,
    RUN_TEXT,
    W_DEL,
    W_DELTEXT,
    W_INS,
    W_MOVEFROM,
    W_MOVETO,
    W_P,
    W_PPR,
    W_R,
    W_RPR,
    W_TR,
    W_TRPR,
    w,
)


# --------------------------------------------------------------------------- #
# Text of paragraphs: segments with their revision state
# --------------------------------------------------------------------------- #

@dataclass
class Segment:
    text: str
    inserted: object = None          # the nearest w:ins / w:moveTo around the text (None = not inserted)
    deleted: object = None           # the nearest w:del / w:moveFrom (or a w:delText): None = not deleted
    hidden: bool = False


def owner_paragraph(element):
    for ancestor in element.iterancestors(W_P):
        return ancestor
    return None


def top_paragraphs(root) -> list:
    """Paragraphs of a story in order (table cells included), not the ones nested in text boxes."""
    return [p for p in root.iter(W_P) if owner_paragraph(p) is None]


def _is_on(element) -> bool:
    return (element.get(w("val")) or "true").lower() not in OFF_VALUES


def segments(p) -> list[Segment]:
    out: list[Segment] = []
    for element in p.iter(*RUN_TEXT):
        run = element.getparent()
        if run is None or run.tag != W_R or owner_paragraph(element) is not p:
            continue
        mapped = RUN_TEXT[element.tag]
        text = (element.text or "") if mapped is None else mapped
        inserted = deleted = None
        for ancestor in element.iterancestors():
            if ancestor is p:
                break
            if ancestor.tag in INSERTED_TAGS and inserted is None:
                inserted = ancestor
            elif ancestor.tag in DELETED_TAGS and deleted is None:
                deleted = ancestor
        if element.tag == W_DELTEXT and deleted is None:
            deleted = element
        rpr = run.find(W_RPR)
        vanish = rpr.find(w("vanish")) if rpr is not None else None
        out.append(Segment(text, inserted, deleted, vanish is not None and _is_on(vanish)))
    return out


def mark_revision(p):
    """The w:ins / w:del / w:moveFrom / w:moveTo of a paragraph mark (None when the mark is unchanged)."""
    ppr = p.find(W_PPR)
    rpr = ppr.find(W_RPR) if ppr is not None else None
    if rpr is None:
        return None
    for child in rpr:
        if child.tag in REVISION_TAGS:
            return child
    return None


def row_revision(p):
    for row in p.iterancestors(W_TR):
        trpr = row.find(W_TRPR)
        if trpr is not None:
            for child in trpr:
                if child.tag in (W_INS, W_DEL):
                    return child
        return None
    return None


Decide = Callable[[object], bool]          # revision element -> accepted?


def accept_all(_element) -> bool:
    return True


def reject_all(_element) -> bool:
    return False


def _kept(segment: Segment, decide: Decide) -> bool:
    if segment.inserted is not None and not decide(segment.inserted):
        return False
    if segment.deleted is not None:
        target = segment.deleted if segment.deleted.tag in DELETED_TAGS else None
        return target is not None and not decide(target)
    return True


def view_paragraphs(paragraphs: list, decide: Decide) -> list[str]:
    """Text of the paragraphs once the revisions are accepted (decide True) or rejected (False)."""
    out: list[str] = []
    carry = ""
    for p in paragraphs:
        row = row_revision(p)
        if row is not None and ((row.tag == W_DEL and decide(row)) or (row.tag == W_INS and not decide(row))):
            continue
        text = carry + "".join(s.text for s in segments(p) if _kept(s, decide))
        mark = mark_revision(p)
        if mark is not None and ((mark.tag in DELETED_TAGS and decide(mark)) or (mark.tag in INSERTED_TAGS and not decide(mark))):
            carry = text
            continue
        out.append(text)
        carry = ""
    if carry:
        out.append(carry)
    return out


def marked_paragraph(p, numbers: dict) -> str:
    """A paragraph with its revisions marked: [-deleted-](R2) {+inserted+}(R3); moves and paragraph marks too."""
    parts: list[str] = []
    state, buffer = None, []

    def flush() -> None:
        if not buffer:
            return
        text = "".join(buffer)
        if state is None:
            parts.append(text)
        elif state[0] == "hidden":
            parts.append(f"[hidden: {text}]")
        else:
            kind, element = state
            ref = f"(R{numbers[element]})" if element in numbers else ""
            moved = "moved: " if element.tag in (W_MOVEFROM, W_MOVETO) else ""
            parts.append(f"[-{moved}{text}-]{ref}" if kind == "del" else f"{{+{moved}{text}+}}{ref}")
        buffer.clear()

    for segment in segments(p):
        if segment.deleted is not None:
            current = ("del", segment.deleted)
        elif segment.inserted is not None:
            current = ("ins", segment.inserted)
        elif segment.hidden:
            current = ("hidden", None)
        else:
            current = None
        if current != state:
            flush()
            state = current
        buffer.append(segment.text)
    flush()
    mark = mark_revision(p)
    if mark is not None:
        ref = f"(R{numbers[mark]})" if mark in numbers else ""
        parts.append(f" [-¶-]{ref}" if mark.tag in DELETED_TAGS else f" {{+¶+}}{ref}")
    row = row_revision(p)
    if row is not None:
        parts.insert(0, "[row deleted] " if row.tag == W_DEL else "[row inserted] ")
    return "".join(parts)


def element_text(element) -> str:
    parts = []
    for node in element.iter(*RUN_TEXT):
        parent = node.getparent()
        if parent is not None and parent.tag == W_R:
            mapped = RUN_TEXT[node.tag]
            parts.append((node.text or "") if mapped is None else mapped)
    return "".join(parts)


def _properties(container) -> dict[str, dict]:
    """{local tag: attributes} of a w:rPr / w:pPr (change records and nested properties left out)."""
    found = {}
    if container is None:
        return found
    for child in container:
        if not isinstance(child.tag, str) or child.tag in CHANGE_KINDS or child.tag in REVISION_TAGS:
            continue
        local = child.tag.split("}", 1)[-1]
        if local in ("rPr", "sectPr"):
            continue
        if local in ("b", "i", "u", "strike", "dstrike", "caps", "smallCaps", "vanish", "bCs", "iCs") and not _is_on(child) \
                and local != "u":
            continue
        if local == "u" and (child.get(w("val")) or "single").lower() == "none":
            continue
        found[local] = {k.split("}", 1)[-1]: v for k, v in child.attrib.items()}
    return found


def format_difference(current, previous) -> str:
    """What a formatting change did: "bold added, size changed (22 -> 28)"."""
    now, before = _properties(current), _properties(previous)
    notes = []
    for name in now:
        label = FORMAT_NAMES.get(name, name)
        if name not in before:
            value = now[name].get("val")
            notes.append(f"{label} added" + (f" ({value})" if value and name not in ("b", "i") else ""))
        elif now[name] != before[name]:
            old, new = before[name].get("val"), now[name].get("val")
            notes.append(f"{label} changed" + (f" ({old} -> {new})" if old and new else ""))
    for name in before:
        if name not in now:
            notes.append(f"{FORMAT_NAMES.get(name, name)} removed")
    return ", ".join(notes) or "properties changed"


# --------------------------------------------------------------------------- #
# The report
# --------------------------------------------------------------------------- #

@dataclass
class Revision:
    number: int
    kind: str
    author: str
    date: str
    text: str
    part: str
    paragraph: int | None = None
    detail: str = ""
    rev_id: str = ""


@dataclass
class Comment:
    comment_id: str
    author: str
    date: str
    initials: str
    text: str
    anchor: str = ""
    paragraph: int | None = None
    parent: str | None = None
    done: bool = False
    para_id: str = ""
