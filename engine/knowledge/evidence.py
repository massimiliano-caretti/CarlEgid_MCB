"""
Evidence of a document answer: what was searched, what came back and why.

Every search of a turn (search_documents calls and the automatic excerpts put in the turn note) is recorded per
chat; at the end of the turn the record becomes an "evidence" card attached to the answer:
  - the queries and sub-questions, the filters, the time of each search;
  - every excerpt with its ranks (dense, BM25, exact terms, fused position, reranked position: KnowledgeIndex.search
    fills them in a trace dict), its score, document date and author;
  - the reranker that reordered the candidates ("" = none), the grounding result (sentences checked / unsupported);
  - the citations the [n] numbers of the answer point to (file, position, page, chunk), so the interface links them;
  - the documents that look like versions of the same one (same title, different dates): the newest is named;
  - knowledge.value_conflicts (EV-5): the excerpts giving different values for the same subject, both with their
    sources, unresolved (engine/knowledge/value_conflicts.py; recorded by the search, none when the switch is off).
Nothing here calls a model: it is bookkeeping of what the retrieval did.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

from engine.core.ids import new_id

KIND_TOOL, KIND_AUTOMATIC = "tool", "automatic"
PAGE_LOCATION = re.compile(r"\b(?:page|p\.)\s*(\d+)", re.IGNORECASE)
MAX_EXCERPT_CHARS = 300
MAX_RECORDS = 12


@dataclass
class SearchRecord:
    kind: str                                   # KIND_TOOL | KIND_AUTOMATIC
    query: str
    subqueries: list[str] = field(default_factory=list)
    hits: list[dict] = field(default_factory=list)       # hit_entry() of every excerpt returned
    reranker: str = ""                          # backend:model that reordered the candidates ("" = none)
    filters: dict = field(default_factory=dict)
    seconds: float = 0.0
    conflicts: list[dict] = field(default_factory=list)  # value_conflicts.entries() of its excerpts (EV-5; [] = off)


def page_of(location: str) -> int | None:
    """The page number of a citation position ("page 3", "page 3 (OCR)"); None for lines, slides, sheets."""
    match = PAGE_LOCATION.search(location or "")
    return int(match.group(1)) if match else None


def hit_entry(number: int, hit, trace: dict | None = None) -> dict:
    """One excerpt as the card shows it: number, document, position, score, ranks of the retrieval stages."""
    ranks = (trace or {}).get("ranks", {}).get(getattr(hit, "chunk_id", ""), {})
    return {
        "n": number, "path": hit.path, "name": Path(hit.path).name, "location": hit.location, "page": page_of(hit.location),
        "title": getattr(hit, "title", "") or "", "date": getattr(hit, "date", "") or "", "author": getattr(hit, "author", "") or "",
        "score": hit.score, "ranks": dict(ranks), "excerpt": (hit.text or "")[:MAX_EXCERPT_CHARS],
        "chunk": getattr(hit, "chunk_id", "") or "",
    }


def _version_key(entry: dict) -> str:
    """Documents that are versions of the same one share a title once years, numbers and punctuation are removed."""
    base = entry.get("title") or Path(entry.get("path") or "").stem
    return re.sub(r"[\W_]+", " ", re.sub(r"\d+", "", base.lower())).strip()


def versions(entries: list[dict]) -> list[dict]:
    """Groups of excerpts from different dated versions of the same document, with the newest named."""
    groups: dict[str, dict[str, dict]] = {}
    for entry in entries:
        key = _version_key(entry)
        if key and entry.get("date"):
            groups.setdefault(key, {}).setdefault(entry["path"], entry)      # one item per document
    result = []
    for key, by_path in groups.items():
        items = sorted(by_path.values(), key=lambda e: e["date"])
        if len(items) >= 2 and len({e["date"] for e in items}) >= 2:
            result.append({"title": key, "items": [{"n": e["n"], "name": e["name"], "path": e["path"], "date": e["date"]} for e in items],
                           "newest": items[-1]["n"]})
    return result


def version_note(groups: list[dict]) -> str:
    """One line for the model after the excerpts: which excerpts are versions of the same document, and the newest."""
    lines = []
    for group in groups:
        numbers = ", ".join(f"[{item['n']}] ({item['date']})" for item in group["items"])
        lines.append(f"Note: {numbers} look like versions of the same document; the newest is [{group['newest']}].")
    return "\n".join(lines)


def citations(records: list[SearchRecord]) -> list[dict]:
    """
    What the [n] numbers of the answer point to: the excerpts of the last search tool call (its numbering is the
    one the model saw last), else the automatic excerpts of the turn note.
    """
    tool_records = [record for record in records if record.kind == KIND_TOOL and record.hits]
    chosen = tool_records[-1] if tool_records else next((r for r in records if r.hits), None)
    if chosen is None:
        return []
    return [{"n": entry["n"], "path": entry["path"], "name": entry["name"], "location": entry["location"],
             "page": entry["page"], "excerpt": entry["excerpt"], "chunk": entry.get("chunk", "")}
            for entry in chosen.hits]


def evidence_card(records: list[SearchRecord], grounding: dict | None = None, documents_only: bool = False) -> dict | None:
    """The card attached to the answer (None when nothing was searched)."""
    if not records:
        return None
    entries = [entry for record in records for entry in record.hits]
    documents = sorted({entry["path"] for entry in entries})
    return {
        "id": new_id(), "kind": "evidence", "name": "evidence",
        "searches": [asdict(record) for record in records[:MAX_RECORDS]],
        "excerpts": len(entries), "documents": len(documents),
        "citations": citations(records), "versions": versions(entries),
        "conflicts": [conflict for record in records for conflict in record.conflicts][:MAX_RECORDS],
        "grounding": grounding, "documents_only": bool(documents_only),
    }


class EvidenceRegistry:
    """The searches of the turn in progress, per chat (recorded by the tool and the turn context, taken at the end)."""

    def __init__(self):
        self._records: dict[str, list[SearchRecord]] = {}

    def record(self, conversation_id: str | None, record: SearchRecord) -> None:
        if conversation_id:
            self._records.setdefault(conversation_id, []).append(record)

    def take(self, conversation_id: str | None) -> list[SearchRecord]:
        """The records of the turn, removed (the next turn starts clean)."""
        return self._records.pop(conversation_id, []) if conversation_id else []

    def end_turn(self, conversation_id: str | None) -> None:
        self._records.pop(conversation_id, None)


def record_search(registry: EvidenceRegistry, conversation_id: str | None, kind: str, query: str, subqueries: list[str],
                  hits: list, trace: dict | None, filters: dict | None = None, seconds: float = 0.0,
                  conflicts: bool = False) -> SearchRecord:
    """Records one search (hits numbered from 1, as the model sees them) and returns the record. conflicts:
    knowledge.value_conflicts on, the conflicting values of its excerpts are recorded with it (EV-5)."""
    found: list[dict] = []
    if conflicts and len(hits) >= 2:
        from engine.knowledge import value_conflicts

        found = value_conflicts.entries(value_conflicts.conflicts(hits))
    record = SearchRecord(kind, query, list(subqueries or []),
                          [hit_entry(number, hit, trace) for number, hit in enumerate(hits, 1)],
                          str((trace or {}).get("reranker") or ""), dict(filters or {}), round(float(seconds), 3),
                          found)
    registry.record(conversation_id, record)
    return record


def grounding_summary(report: Any, documents_only: bool = False) -> dict | None:
    """The grounding result for the card: sentences checked and the unsupported ones (None = not checked)."""
    if report is None:
        return None
    summary = {"checked": int(getattr(report, "checked", 0)),
               "unsupported": list(getattr(report, "unsupported", []) or []), "documents_only": bool(documents_only)}
    if getattr(report, "nli", ""):                 # RAG-NLI ran (knowledge.claim_nli): its status and its verdicts
        summary["nli"] = str(report.nli)
        summary["nli_verdicts"] = dict(getattr(report, "nli_verdicts", {}) or {})
    return summary
