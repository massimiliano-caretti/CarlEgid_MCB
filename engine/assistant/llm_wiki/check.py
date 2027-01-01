"""
The health check of a wiki (docs/LLM_WIKI.md "Check"): deterministic, no model, the same wiki always gives the same
report. What it looks for, each a list of findings:

  contradictions   two pages stating different values for one (subject, attribute) (claims.py)
  gaps             [[links]] to pages that do not exist, the most wanted first (a concept named but not written)
  orphans          pages no other page links to (an overview or an answer is not an orphan: nothing has to link it)
  stale            pages citing a source that has a newer version, or a page that was revised after they cited it
  altered          pages citing a source whose text no longer has the hash they recorded (a source edited by hand)
  unsourced        pages resting only on other pages, never on a source (an error repeated cannot be traced back)
  drift            pages rewritten more than `rewrite_limit` times since they were written or last rebuilt: rebuild
                   them from their sources (rebuild.py, wiki_add kind "rebuild")
  old              pages not rewritten for `stale_days` days
"""

from __future__ import annotations

from datetime import datetime, timedelta

from engine.assistant.llm_wiki import claims as claim_rules
from engine.assistant.llm_wiki.pages import Record, digest
from engine.assistant.llm_wiki.rebuild import generation
from engine.assistant.llm_wiki.store import Wiki, base_of

SECTIONS = ("contradictions", "gaps", "orphans", "stale", "altered", "unsourced", "drift", "old")
NOT_ORPHANS = ("overview", "answer")
MAX_LISTED = 50


def run(wiki: Wiki, rewrite_limit: int = 8, stale_days: int = 365, sections: tuple[str, ...] = SECTIONS) -> dict:
    """{section: [finding...]} plus "counts" ({section: n}); every list capped at MAX_LISTED, the counts are whole."""
    wiki.load()
    with wiki.lock:
        pages = dict(wiki.pages)
        report = {}
        if "contradictions" in sections:
            report["contradictions"] = _contradictions(pages)
        if "gaps" in sections or "orphans" in sections:
            gaps, orphans = _links(pages)
            report.update({key: value for key, value in (("gaps", gaps), ("orphans", orphans)) if key in sections})
        if "stale" in sections or "altered" in sections:
            stale, altered = _provenance(wiki, pages)
            report.update({key: value for key, value in (("stale", stale), ("altered", altered)) if key in sections})
        if "unsourced" in sections:
            report["unsourced"] = [{"page": slug} for slug, record in pages.items()
                                   if not record.meta.get("sources") and record.meta.get("pages")]
        if "drift" in sections:
            report["drift"] = [{"page": slug, "revision": int(record.meta.get("revision") or 1),
                                "rewrites": generation(record.meta)}
                               for slug, record in pages.items() if generation(record.meta) > rewrite_limit]
        if "old" in sections:
            report["old"] = _old(pages, stale_days)
    counts = {key: len(value) for key, value in report.items()}
    return {**{key: value[:MAX_LISTED] for key, value in report.items()}, "counts": counts,
            "pages": len(pages), "sources": len(wiki.sources)}


# --------------------------------------------------------------------------- #
# The sections
# --------------------------------------------------------------------------- #

def _contradictions(pages: dict[str, Record]) -> list[dict]:
    found = []
    every = [claim for record in pages.values() for claim in claim_rules.claims_of(record)]
    for first, second in claim_rules.contradictions(every):
        found.append({"subject": first.subject, "attribute": first.attribute,
                      "pages": [first.page, second.page], "values": [first.value, second.value],
                      "lines": [first.line[:200], second.line[:200]]})
    return found


def _links(pages: dict[str, Record]) -> tuple[list[dict], list[dict]]:
    inbound: dict[str, int] = {}
    wanted: dict[str, list[str]] = {}
    for slug, record in pages.items():
        for target in record.links:
            if target == slug:
                continue
            if target in pages:
                inbound[target] = inbound.get(target, 0) + 1
            else:
                wanted.setdefault(target, []).append(slug)
    gaps = [{"missing": target, "linked_from": sorted(sources)[:10], "count": len(sources)}
            for target, sources in sorted(wanted.items(), key=lambda item: (-len(item[1]), item[0]))]
    orphans = [{"page": slug} for slug, record in pages.items()
               if not inbound.get(slug) and record.meta.get("kind") not in NOT_ORPHANS]
    return gaps, orphans


def _provenance(wiki: Wiki, pages: dict[str, Record]) -> tuple[list[dict], list[dict]]:
    stale, altered = [], []
    verified: dict[str, bool] = {}                 # source id -> its text still has the recorded hash
    for slug, record in pages.items():
        newer, revised = [], []
        for ref in record.meta.get("sources") or []:
            source_id = str(ref.get("id") or "")
            latest = wiki.latest(source_id)
            if latest != source_id and base_of(latest) == base_of(source_id):
                newer.append({"cited": source_id, "latest": latest})
            if source_id not in verified:
                verified[source_id] = _intact(wiki, source_id, str(ref.get("sha256") or ""))
            if not verified[source_id]:
                altered.append({"page": slug, "source": source_id})
        for ref in record.meta.get("pages") or []:
            cited = pages.get(str(ref.get("slug") or ""))
            if cited is not None and int(cited.meta.get("revision") or 1) > int(ref.get("revision") or 1):
                revised.append({"page": cited.slug, "cited_revision": ref.get("revision"),
                                "now": cited.meta.get("revision")})
        if newer or revised:
            stale.append({"page": slug, **({"newer_sources": newer} if newer else {}),
                          **({"revised_pages": revised} if revised else {})})
    return stale, altered


def _intact(wiki: Wiki, source_id: str, cited: str) -> bool:
    """The source's text (read once per check) still hashes to what it recorded, and to what the page cited."""
    record = wiki.source_text(source_id)
    if record is None:
        return False
    recorded = str(record.meta.get("sha256") or "")
    return digest(record.body) == recorded and (not cited or cited == recorded)


def _old(pages: dict[str, Record], days: int) -> list[dict]:
    limit = datetime.now().astimezone() - timedelta(days=max(1, days))
    found = []
    for slug, record in pages.items():
        written = (record.meta.get("written") or {}).get("at") if isinstance(record.meta.get("written"), dict) else None
        try:
            at = datetime.fromisoformat(str(written))
        except ValueError:
            continue
        if at.tzinfo is None:
            at = at.astimezone()
        if at < limit:
            found.append({"page": slug, "written": str(written)})
    return found
