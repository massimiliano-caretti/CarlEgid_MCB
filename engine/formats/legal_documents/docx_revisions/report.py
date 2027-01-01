"""The report of the tracked changes and comments of a document (DocxReport)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path


from engine.formats.legal_documents.docx_revisions.package import (
    CHANGE_KINDS,
    DELETED_TAGS,
    DocxPackage,
    MAX_LISTED,
    REVISION_TAGS,
    RUN_KINDS,
    RUN_TEXT,
    SNIPPET,
    W14_NS,
    W15_NS,
    W_DEL,
    W_DELTEXT,
    W_INS,
    W_MOVEFROM,
    W_MOVETO,
    W_P,
    W_PPR,
    W_R,
    W_RPR,
    W_TRPR,
    w,
)
from engine.formats.legal_documents.docx_revisions.revisions import (
    Comment,
    Revision,
    _is_on,
    accept_all,
    element_text,
    format_difference,
    marked_paragraph,
    owner_paragraph,
    reject_all,
    segments,
    top_paragraphs,
    view_paragraphs,
)


@dataclass
class DocxReport:
    name: str
    revisions: list[Revision] = field(default_factory=list)
    comments: list[Comment] = field(default_factory=list)
    marked: list[str] = field(default_factory=list)
    accepted: list[str] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)
    properties: dict[str, str] = field(default_factory=dict)
    track_changes_on: bool = False
    hidden_text: list[str] = field(default_factory=list)

    # ------------------------------------------------------------------ reading
    @classmethod
    def read(cls, path: Path) -> "DocxReport":
        package = DocxPackage(path)
        report = cls(Path(path).name)
        report._read_properties(package)
        settings = package.root(package.part("settings.xml"))
        if settings is not None:
            flag = settings.find(w("trackRevisions"))
            report.track_changes_on = flag is not None and _is_on(flag)
        numbers: dict = {}                  # revision element -> R number (the elements stay alive in it)
        for part in package.story_parts():
            report._read_revisions(package, part, numbers)
        body = package.root(package.main)
        paragraphs = top_paragraphs(body)
        report.marked = [marked_paragraph(p, numbers) for p in paragraphs]
        report.accepted = view_paragraphs(paragraphs, accept_all)
        report.rejected = view_paragraphs(paragraphs, reject_all)
        for p in paragraphs:
            hidden = "".join(s.text for s in segments(p) if s.hidden and s.deleted is None)
            if hidden.strip():
                report.hidden_text.append(hidden.strip())
        report._read_comments(package, paragraphs)
        return report

    def _read_properties(self, package: DocxPackage) -> None:
        names = {"creator": "author", "lastModifiedBy": "last modified by", "revision": "revision number",
                 "created": "created", "modified": "modified", "lastPrinted": "last printed", "title": "title",
                 "Application": "application", "Company": "company", "TotalTime": "editing time (minutes)",
                 "Template": "template", "Manager": "manager"}
        for part in ("docProps/core.xml", "docProps/app.xml"):
            try:
                root = package.root(part)
            except ValueError:                         # a damaged properties part: the document is still read
                root = None
            if root is None:
                continue
            for child in root:
                if not isinstance(child.tag, str):
                    continue
                local = child.tag.split("}", 1)[-1]
                if local in names and (child.text or "").strip():
                    self.properties[names[local]] = child.text.strip()

    def _read_revisions(self, package: DocxPackage, part: str, numbers: dict) -> None:
        root = package.root(part)
        if root is None:
            return
        paragraphs = top_paragraphs(root)       # kept alive: lxml elements are dictionary keys below
        paragraph_index = {p: n for n, p in enumerate(paragraphs, 1)} if part == package.main else {}
        short = part.rsplit("/", 1)[-1]
        for element in root.iter(*REVISION_TAGS, *CHANGE_KINDS):
            parent = element.getparent()
            detail = ""
            if element.tag in REVISION_TAGS:
                if parent is not None and parent.tag == W_RPR and parent.getparent() is not None \
                        and parent.getparent().tag == W_PPR:
                    kind = {W_INS: "paragraph mark inserted (paragraphs split)", W_DEL: "paragraph mark deleted "
                            "(paragraphs joined)", W_MOVEFROM: "paragraph mark moved from",
                            W_MOVETO: "paragraph mark moved to"}[element.tag]
                    text = ""
                elif parent is not None and parent.tag == W_TRPR:
                    kind = "table row inserted" if element.tag == W_INS else "table row deleted"
                    row = parent.getparent()
                    text = " | ".join(element_text(cell) for cell in row.iter(w("tc"))) if row is not None else ""
                elif parent is not None and parent.tag == W_RPR:
                    continue            # a revision mark inside run properties of numbering: no text of its own
                else:
                    kind = RUN_KINDS[element.tag]
                    text = element_text(element)
            else:
                kind = CHANGE_KINDS[element.tag]
                text = ""
                previous = next((c for c in element if isinstance(c.tag, str)), None)
                if element.tag in (w("rPrChange"), w("pPrChange")):
                    detail = format_difference(parent, previous)
                    if element.tag == w("rPrChange") and parent is not None:
                        run = parent.getparent()
                        if run is not None and run.tag == W_R:
                            text = element_text(run)
            owner = owner_paragraph(element) if element.tag != W_P else element
            while owner is not None and owner_paragraph(owner) is not None:
                owner = owner_paragraph(owner)
            number = len(self.revisions) + 1
            numbers[element] = number
            self.revisions.append(Revision(
                number, kind, element.get(w("author")) or "unknown", element.get(w("date")) or "", text,
                short, paragraph_index.get(owner) if owner is not None else None, detail, element.get(w("id")) or ""))

    def _read_comments(self, package: DocxPackage, paragraphs: list) -> None:
        from lxml import etree

        root = package.root(package.part("comments.xml"))
        if root is None:
            return
        by_para: dict[str, Comment] = {}
        by_id: dict[str, Comment] = {}
        for node in root.iter(w("comment")):
            paras = top_paragraphs(node) or []
            text = "\n".join(view_paragraphs(paras, accept_all)).strip()
            comment = Comment(node.get(w("id")) or "", node.get(w("author")) or "unknown", node.get(w("date")) or "",
                              node.get(w("initials")) or "", text)
            if paras:
                comment.para_id = paras[-1].get(f"{{{W14_NS}}}paraId") or ""
                if comment.para_id:
                    by_para[comment.para_id] = comment
            by_id[comment.comment_id] = comment
            self.comments.append(comment)
        extended = package.root(package.part("commentsExtended.xml"))
        if extended is not None:
            for entry in extended.iter(f"{{{W15_NS}}}commentEx"):
                comment = by_para.get(entry.get(f"{{{W15_NS}}}paraId") or "")
                if comment is None:
                    continue
                parent = by_para.get(entry.get(f"{{{W15_NS}}}paraIdParent") or "")
                if parent is not None and parent is not comment:
                    comment.parent = parent.comment_id
                comment.done = (entry.get(f"{{{W15_NS}}}done") or "0") in ("1", "true")
        # anchored text: everything between commentRangeStart and commentRangeEnd, in document order
        body = package.root(package.main)
        index = {p: n for n, p in enumerate(paragraphs, 1)}
        active: list[str] = []
        anchors: dict[str, list[str]] = {}
        start_tag, end_tag, ref_tag = w("commentRangeStart"), w("commentRangeEnd"), w("commentReference")
        for _event, element in etree.iterwalk(body, events=("start",)):
            tag = element.tag
            if tag == start_tag:
                cid = element.get(w("id")) or ""
                active.append(cid)
                anchors.setdefault(cid, [])
                comment = by_id.get(cid)
                if comment is not None and comment.paragraph is None:
                    owner = owner_paragraph(element)
                    while owner is not None and owner_paragraph(owner) is not None:
                        owner = owner_paragraph(owner)
                    comment.paragraph = index.get(owner) if owner is not None else None
            elif tag == end_tag:
                cid = element.get(w("id")) or ""
                if cid in active:
                    active.remove(cid)
            elif tag == ref_tag:
                comment = by_id.get(element.get(w("id")) or "")
                if comment is not None and comment.paragraph is None:
                    owner = owner_paragraph(element)
                    while owner is not None and owner_paragraph(owner) is not None:
                        owner = owner_paragraph(owner)
                    comment.paragraph = index.get(owner) if owner is not None else None
            elif tag == W_P and active:
                for cid in active:
                    if anchors[cid]:
                        anchors[cid].append("\n")
            elif tag in RUN_TEXT and tag != W_DELTEXT and active:
                parent = element.getparent()
                if parent is not None and parent.tag == W_R and not any(
                        a.tag in DELETED_TAGS for a in element.iterancestors(*DELETED_TAGS)):
                    mapped = RUN_TEXT[tag]
                    text = (element.text or "") if mapped is None else mapped
                    for cid in active:
                        anchors[cid].append(text)
        for cid, pieces in anchors.items():
            if cid in by_id:
                by_id[cid].anchor = "".join(pieces).strip()
        # replies without a range of their own share the anchor of the comment they answer
        for comment in self.comments:
            if comment.parent and not comment.anchor and comment.parent in by_id:
                comment.anchor = by_id[comment.parent].anchor
                comment.paragraph = comment.paragraph or by_id[comment.parent].paragraph

    # ------------------------------------------------------------------ description
    def authors(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for revision in self.revisions:
            counts[revision.author] = counts.get(revision.author, 0) + 1
        return counts

    def summary_lines(self) -> list[str]:
        kinds: dict[str, int] = {}
        for revision in self.revisions:
            kinds[revision.kind] = kinds.get(revision.kind, 0) + 1
        lines = [f"Word document {self.name}: {len(self.revisions)} tracked changes, {len(self.comments)} comments "
                 f"({sum(1 for c in self.comments if c.parent)} replies, {sum(1 for c in self.comments if c.done)} "
                 f"resolved); track changes is {'ON' if self.track_changes_on else 'off'} in the document settings."]
        if kinds:
            lines.append("Kinds: " + ", ".join(f"{k} {n}" for k, n in sorted(kinds.items(), key=lambda kv: -kv[1])))
        if self.revisions:
            lines.append("Authors: " + ", ".join(f"{a} ({n})" for a, n in self.authors().items()))
            dates = sorted(r.date for r in self.revisions if r.date)
            if dates:
                lines.append(f"Dates: from {dates[0]} to {dates[-1]}")
        if self.properties:
            lines.append("Properties: " + "; ".join(f"{k}: {v}" for k, v in self.properties.items()))
        if self.hidden_text:
            lines.append(f"Hidden text (w:vanish) in {len(self.hidden_text)} paragraphs, e.g. "
                         f"{_snip(self.hidden_text[0], 120)!r}")
        return lines

    def revision_lines(self, limit: int = MAX_LISTED) -> list[str]:
        lines = []
        for revision in self.revisions[:limit]:
            where = f"paragraph {revision.paragraph}" if revision.paragraph else revision.part
            text = f": {_snip(revision.text)!r}" if revision.text else ""
            detail = f" ({revision.detail})" if revision.detail else ""
            lines.append(f"R{revision.number} {revision.kind}{detail} by {revision.author}"
                         f"{' on ' + revision.date if revision.date else ''}, {where}{text}")
        if len(self.revisions) > limit:
            lines.append(f"... {len(self.revisions) - limit} more revisions")
        return lines

    def comment_lines(self, limit: int = MAX_LISTED) -> list[str]:
        lines = []
        replies: dict[str, list[Comment]] = {}
        for comment in self.comments:
            if comment.parent:
                replies.setdefault(comment.parent, []).append(comment)
        shown = 0
        for comment in self.comments:
            if comment.parent and comment.parent in {c.comment_id for c in self.comments}:
                continue
            if shown >= limit:
                lines.append(f"... {len(self.comments) - shown} more comments")
                break
            shown += 1
            where = f", paragraph {comment.paragraph}" if comment.paragraph else ""
            anchor = f" on {_snip(comment.anchor, 100)!r}" if comment.anchor else ""
            lines.append(f"C{comment.comment_id} {comment.author}{' ' + comment.date if comment.date else ''}"
                         f"{where}{anchor}{' [resolved]' if comment.done else ''}: {_snip(comment.text, 300)}")
            for reply in replies.get(comment.comment_id, []):
                shown += 1
                lines.append(f"    reply C{reply.comment_id} {reply.author}{' ' + reply.date if reply.date else ''}"
                             f"{' [resolved]' if reply.done else ''}: {_snip(reply.text, 300)}")
        return lines

    def describe(self, view: str = "marked", max_chars: int = 8000) -> str:
        lines = self.summary_lines()
        if self.revisions:
            lines += ["", "Tracked changes:"] + self.revision_lines()
        if self.comments:
            lines += ["", "Comments:"] + self.comment_lines()
        title = {"marked": "Text with the revisions marked ([-deleted-] {+inserted+}, (Rn) = revision number)",
                 "accept": "Text with every revision ACCEPTED", "reject": "Text with every revision REJECTED"}[view]
        paragraphs = {"marked": self.marked, "accept": self.accepted, "reject": self.rejected}[view]
        lines += ["", title + ":"]
        lines.append(_bounded_text(paragraphs, max_chars))
        return "\n".join(lines)


def _snip(text: str, limit: int = SNIPPET) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _bounded_text(paragraphs: list[str], max_chars: int) -> str:
    out, used = [], 0
    for n, text in enumerate(paragraphs):
        if not text.strip():
            continue
        if used + len(text) > max_chars:
            out.append(f"... ({len(paragraphs) - n} more paragraphs)")
            break
        out.append(text)
        used += len(text) + 1
    return "\n".join(out)
