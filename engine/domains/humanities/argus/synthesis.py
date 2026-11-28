"""
Pass 4, the critical synthesis: framing, narrative, omissions, section assessments, recommendations. Its quotes pass
the verbatim gate too (an actor whose quote is not in the text loses the quote; an unverifiable framing quote is
dropped). A failed call leaves the deterministic parts of the report in place.
"""

from __future__ import annotations

import json

from engine.domains.humanities.argus import prompts, quotes, schemas
from engine.domains.humanities.argus.findings import Finding
from engine.domains.humanities.argus.gateway import Gateway
from engine.domains.humanities.argus.lexical import LexicalProfile
from engine.domains.humanities.argus.passes import Context, Tally

FULL_TEXT_WORDS = 1500        # longer texts reach the synthesis as their chunk digests


def _measures(lexical: LexicalProfile) -> str:
    ratio = lexical.emotional_rational()
    rates = {family: rate for family, rate in lexical.rates.items() if rate}
    return json.dumps({"words": lexical.words, "rates_per_100_words": rates, "emotional_share": ratio["emotional_share"],
                       "pronouns": lexical.polarisation(), "exclamations": lexical.exclamations,
                       "repeated": [hits[0].text for _, _, hits in lexical.repeated[:3]]}, ensure_ascii=False)


def _findings_list(findings: list[Finding]) -> str:
    rows = [f"- {item.technique} ({item.legitimacy}, {item.confidence:.2f}): \"{item.quotes[0].text[:160]}\""
            for item in sorted(findings, key=lambda f: -f.confidence)[:20]]
    return "\n".join(rows) or "- none"


def _verified(raw: object, context: Context) -> dict | None:
    found = quotes.locate(str(raw or ""), context.text, 0, context.mapped)
    return found.to_dict() if found else None


def _roles(items: object, context: Context) -> list[dict]:
    rows = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or not str(item.get("actor") or "").strip():
            continue
        rows.append({"actor": str(item["actor"]).strip(), "quote": _verified(item.get("quote"), context)})
    return rows


def clean(data: dict, context: Context) -> dict:
    """The synthesis with every quote verified (unverifiable ones removed)."""
    framing = dict(data.get("framing") or {})
    framing["quotes"] = [q for q in (_verified(raw, context) for raw in framing.get("quotes") or []) if q]
    framing.setdefault("salience", framing.get("foregrounded", ""))
    narrative = dict(data.get("narrative") or {})
    for role in ("heroes", "villains", "victims"):
        narrative[role] = _roles(narrative.get(role), context)
    discourse = dict(data.get("discourse") or {})
    agency = []
    for item in discourse.get("agency") or []:
        if isinstance(item, dict) and str(item.get("actor") or "").strip():
            agency.append({"actor": str(item["actor"]).strip(), "role": str(item.get("role") or ""),
                           "quote": _verified(item.get("quote"), context)})
    discourse["agency"] = agency
    data = dict(data)
    data["framing"], data["narrative"], data["discourse"] = framing, narrative, discourse
    return data


async def synthesise(gateway: Gateway, lexical: LexicalProfile, findings: list[Finding],
                     section_spans: list[tuple[int, int]], context: Context, tally: Tally,
                     score: int = 0, band: str = "") -> dict | None:
    if lexical.words <= FULL_TEXT_WORDS:
        body = context.text
    else:
        body = "\n".join(f"[chunk {i}] {digest}" for i, digest in enumerate(tally.digests, 1) if digest)
    listing = "\n".join(f"{index}. \"{context.text[start:end].strip()[:90]}...\"" for index, (start, end)
                        in enumerate(section_spans, 1))
    data = await gateway.ask("synthesis", prompts.system(context.language, context.tag), prompts.SYNTHESIS.format(
        language=prompts.language_name(context.language), findings=_findings_list(findings), score=score, band=band,
        reading="\n".join(digest for digest in tally.digests if digest) or "(none)",
        measures=_measures(lexical), sections=listing, nonce=context.tag, text=prompts.fenced(body, context.tag)),
        schemas.SYNTHESIS_SCHEMA, max_tokens=1500)
    if data is None:
        tally.failures.append("synthesis failed: the report keeps its computed parts")
        return None
    return clean(data, context)
