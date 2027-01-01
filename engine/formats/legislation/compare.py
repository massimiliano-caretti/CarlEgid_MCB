"""
Article-level comparison of two versions of a law (engine/formats/legislation/model.py documents, any mix of Akoma Ntoso
and NIR).

Articles are matched by their number ("Art. 2-bis" = "articolo 2 bis"), the paragraphs and points inside them by
theirs. An article whose text is the same is unchanged; one present only in the new version is added, only in the
old one removed (or repealed: kept with "abrogato" / status repealed); a removed and an added article with the same
text are reported as renumbered. A changed article lists what changed: the heading, each paragraph / point added,
removed or reworded, with a word-level diff ([-old words-] {+new words+}). The two versions are put in date order
(expression date / latest vigenza) when both have one, so "old" and "new" never depend on the order given.
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass, field

from engine.formats.legislation.model import LegalDocument, Unit, article_key, normalize_space, unit_key

MAX_DIFF_WORDS = 80                     # words of context kept around the changes of one paragraph
MAX_CHANGES_SHOWN = 200


@dataclass
class ArticleChange:
    status: str                         # added | removed | changed | repealed | renumbered
    key: str
    old: Unit | None = None
    new: Unit | None = None
    details: list[str] = field(default_factory=list)

    def title(self) -> str:
        unit = self.new or self.old
        return unit.label() if unit is not None else self.key


@dataclass
class Comparison:
    old: LegalDocument
    new: LegalDocument
    changes: list[ArticleChange]
    unchanged: int
    swapped: bool = False               # the versions were given newest first

    def counts(self) -> dict[str, int]:
        found: dict[str, int] = {}
        for change in self.changes:
            found[change.status] = found.get(change.status, 0) + 1
        return found


def word_diff(old: str, new: str, context: int = 6) -> str:
    """'... same words [-removed-] {+inserted+} same ...' with only `context` words kept around each change."""
    a, b = normalize_space(old).split(), normalize_space(new).split()
    opcodes = difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes()
    pieces: list[str] = []
    for number, (tag, i1, i2, j1, j2) in enumerate(opcodes):
        if tag == "equal":
            words = a[i1:i2]
            first, last = number == 0, number == len(opcodes) - 1
            if first and len(words) > context:
                words = ["..."] + words[-context:]
            elif last and len(words) > context:
                words = words[:context] + ["..."]
            elif len(words) > 2 * context:
                words = words[:context] + ["..."] + words[-context:]
            pieces.append(" ".join(words))
            continue
        if i2 > i1:
            pieces.append(f"[-{' '.join(a[i1:i2])}-]")
        if j2 > j1:
            pieces.append(f"{{+{' '.join(b[j1:j2])}+}}")
    words = " ".join(p for p in pieces if p).split()
    return " ".join(words[:MAX_DIFF_WORDS * 3]) + (" ..." if len(words) > MAX_DIFF_WORDS * 3 else "")


def _keyed(units: list[Unit]) -> dict[str, Unit]:
    keyed: dict[str, Unit] = {}
    for position, unit in enumerate(units, 1):
        key = unit_key(unit.num) or unit.eid or f"#{position}"
        while key in keyed:
            key += "'"
        keyed[key] = unit
    return keyed


def _unit_details(old: Unit, new: Unit, prefix: str = "") -> list[str]:
    details: list[str] = []
    if normalize_space(old.heading) != normalize_space(new.heading):
        details.append(f"{prefix}heading: \"{old.heading}\" -> \"{new.heading}\"")
    if normalize_space(old.text) != normalize_space(new.text):
        details.append(f"{prefix}text: {word_diff(old.text, new.text)}")
    if old.status != new.status and new.status:
        details.append(f"{prefix}now {new.status}")
    before, after = _keyed(old.children), _keyed(new.children)
    for key, unit in after.items():
        name = f"{prefix}{unit.kind} {unit.num or key}"
        if key not in before:
            details.append(f"{name} added: {normalize_space(unit.full_text())[:400]}")
        elif before[key].full_text() != unit.full_text():
            details += _unit_details(before[key], unit, f"{name}: ")
    for key, unit in before.items():
        if key not in after:
            details.append(f"{prefix}{unit.kind} {unit.num or key} removed: {normalize_space(unit.full_text())[:200]}")
    return details


def _articles(doc: LegalDocument) -> dict[str, Unit]:
    keyed: dict[str, Unit] = {}
    for position, article in enumerate(doc.articles(), 1):
        key = article_key(article.num) if article.num else (article.eid or f"#{position}")
        while key in keyed:
            key += "'"
        keyed[key] = article
    return keyed


def _repealed(unit: Unit) -> bool:
    return unit.status == "repealed"


def compare_versions(first: LegalDocument, second: LegalDocument) -> Comparison:
    """The article-level changes from the older to the newer of two versions."""
    swapped = bool(first.version_date and second.version_date and first.version_date > second.version_date)
    old, new = (second, first) if swapped else (first, second)
    before, after = _articles(old), _articles(new)
    changes: list[ArticleChange] = []
    unchanged = 0
    for key, article in after.items():
        previous = before.get(key)
        if previous is None:
            changes.append(ArticleChange("added", key, new=article))
        elif previous.full_text() == article.full_text() and previous.status == article.status:
            unchanged += 1
        elif _repealed(article) and not _repealed(previous):
            changes.append(ArticleChange("repealed", key, old=previous, new=article))
        else:
            changes.append(ArticleChange("changed", key, old=previous, new=article,
                                         details=_unit_details(previous, article)))
    for key, article in before.items():
        if key not in after:
            changes.append(ArticleChange("removed", key, old=article))
    # a removed and an added article with the same words: renumbered; the same for an article whose number now holds
    # the words of a removed one (art. 3 repealed and art. 4 became art. 3: the old art. 3 is the removed one)
    removed = {c.old.full_text(): c for c in changes if c.status == "removed" and c.old.full_text()}
    for change in [c for c in changes if c.status in ("added", "changed")]:
        twin = removed.pop(change.new.full_text(), None)
        if twin is None:
            continue
        changes.remove(twin)
        if change.status == "changed":
            changes.append(ArticleChange("removed", change.key, old=change.old))
        change.status, change.old, change.details = "renumbered", twin.old, []
    order = {key: position for position, key in enumerate(list(after) + [k for k in before if k not in after])}
    changes.sort(key=lambda c: order.get(c.key, len(order)))       # a dict: a code of 3000 articles stays fast
    return Comparison(old, new, changes, unchanged, swapped)


def _version_line(name: str, doc: LegalDocument) -> str:
    parts = [doc.title[:120] or "(untitled)", doc.fmt_label]
    if doc.version_date:
        parts.append(f"version {doc.version_date}")
    if doc.expression:
        parts.append(doc.expression)
    return f"{name}: " + "; ".join(parts)


def render_comparison(comparison: Comparison) -> str:
    counts = comparison.counts()
    lines = [_version_line("Old", comparison.old), _version_line("New", comparison.new)]
    if comparison.swapped:
        lines.append("(The versions were given newest first: compared in date order.)")
    summary = [f"{counts[s]} {s}" for s in ("changed", "added", "removed", "repealed", "renumbered") if counts.get(s)]
    lines.append("Articles: " + (", ".join(summary) or "no changes") + f", {comparison.unchanged} unchanged")
    symbols = {"changed": "~", "added": "+", "removed": "-", "repealed": "x", "renumbered": ">"}
    for change in comparison.changes[:MAX_CHANGES_SHOWN]:
        head = f"{symbols[change.status]} {change.title()}"
        if change.status == "renumbered":
            lines.append(f"{head}: renumbered (was {change.old.label()}, same text)")
        elif change.status == "added":
            lines.append(f"{head}: added. {normalize_space(change.new.full_text())[:600]}")
        elif change.status == "removed":
            lines.append(f"{head}: removed. Was: {normalize_space(change.old.full_text())[:300]}")
        elif change.status == "repealed":
            lines.append(f"{head}: repealed. {normalize_space(change.new.full_text())[:200]}")
        else:
            lines.append(f"{head}: changed")
            lines += [f"    {detail}" for detail in change.details[:30]]
            if len(change.details) > 30:
                lines.append(f"    ... {len(change.details) - 30} more differences")
    if len(comparison.changes) > MAX_CHANGES_SHOWN:
        lines.append(f"... {len(comparison.changes) - MAX_CHANGES_SHOWN} more changed articles")
    return "\n".join(lines)
