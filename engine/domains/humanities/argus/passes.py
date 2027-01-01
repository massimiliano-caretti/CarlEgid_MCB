"""
The model passes over one chunk (1 extraction, 2 classification, or both at once in the fast depth) and the sceptic
review (3b) over all findings. Every quote a model returns goes through the verbatim gate (quotes.locate) before it
becomes evidence; what fails is counted, never shown as a finding.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from engine.domains.humanities.argus import prompts, quotes, schemas
from engine.domains.humanities.argus.chunking import Chunk
from engine.domains.humanities.argus.findings import NORMALISED, Finding, Quote, clamp
from engine.domains.humanities.argus.gateway import Gateway
from engine.domains.humanities.argus.lexical import LexicalProfile
from engine.domains.humanities.argus.taxonomy import CATALOGUE, resolve

NORMALISED_FACTOR = 0.85          # a quote found only after normalising whitespace / quote marks / case
DOWNGRADE_FACTOR = 0.6            # the sceptic's "downgrade"
MAX_SCEPTIC = 20                  # findings reviewed in one sceptic call (the most confident first)
SURE = 0.7                        # a model finding the rules also found, this confident, is not reviewed again


@dataclass
class Tally:
    proposed: int = 0             # quotes the model proposed
    unverified: int = 0           # dropped by the verbatim gate
    rejected: int = 0             # dropped by the sceptic
    failures: list[str] = field(default_factory=list)
    digests: list[str] = field(default_factory=list)
    arguments: dict = field(default_factory=dict)    # argument pass: verdict -> arguments laid out


@dataclass(frozen=True)
class Context:
    text: str                     # the whole original text
    mapped: tuple                 # quotes.normal_map(text)
    language: str                 # output language
    tag: str                      # the fence nonce
    max_spans: int


def _hints(lexical: LexicalProfile, chunk: Chunk) -> str:
    found = []
    for family, hits in lexical.hits.items():
        inside = [hit.text for hit in hits if chunk.start <= hit.start < chunk.end]
        if inside and family not in ("us", "them", "report_neutral", "causal", "evidence", "hedges"):
            found.append(f"{family}: " + "; ".join(dict.fromkeys(inside))[:160])
    return " | ".join(found[:12]) or "none"


def locate(raw: str, chunk: Chunk, context: Context, tally: Tally) -> Quote | None:
    tally.proposed += 1
    found = quotes.locate(raw, context.text, chunk.start, context.mapped)
    if found is None or not (chunk.start - 200 <= found.start <= chunk.end + 200):
        tally.unverified += 1
        return None
    return found


def _finding(item: dict, quote: Quote, chunk: Chunk, allowed: set[str]) -> Finding | None:
    entry = resolve(str(item.get("technique") or ""))
    if entry is None or entry.id not in allowed:
        return None
    confidence = clamp(item.get("confidence"), default=0.5)
    if quote.match == NORMALISED:
        confidence *= NORMALISED_FACTOR
    legitimacy = str(item.get("legitimacy") or "questionable")
    alternative = resolve(str(item.get("alternative") or ""))
    return Finding(entry.id, round(confidence, 3), [quote], str(item.get("reasoning") or "").strip(),
                   legitimacy if legitimacy in ("legitimate", "questionable", "manipulative") else "questionable",
                   chunk=chunk.index, verdict="downgraded" if quote.match == NORMALISED else "kept",
                   alternatives=[alternative.id] if alternative and alternative.id != entry.id else [])


async def extract_and_classify(gateway: Gateway, chunk: Chunk, total: int, lexical: LexicalProfile,
                               context: Context, tally: Tally) -> list[Finding]:
    """Passes 1 and 2 on one chunk."""
    system = prompts.system(context.language, context.tag)
    body = prompts.fenced(chunk.text, context.tag)
    language = prompts.language_name(context.language)
    reading = await gateway.ask("reading", system, prompts.READING.format(
        chunk=chunk.index + 1, chunks=total, language=language, nonce=context.tag, text=body),
        schemas.READING_SCHEMA, max_tokens=700)                       # step 1: before any judgement
    digest = str((reading or {}).get("digest") or "").strip()
    if reading is None:
        tally.failures.append(f"chunk {chunk.index + 1}: neutral reading failed")
    tally.digests.append(digest)
    extracted = await gateway.ask("extract", system, prompts.EXTRACT.format(
        chunk=chunk.index + 1, chunks=total, families=prompts.families_line(), max_spans=context.max_spans,
        language=language, hints=_hints(lexical, chunk), nonce=context.tag, digest=digest or "(none)",
        text=body), schemas.extract_schema(context.max_spans), max_tokens=1400)
    if extracted is None:
        tally.failures.append(f"chunk {chunk.index + 1}: extraction failed")
        return []
    candidates: list[tuple[Quote, str]] = []
    for span in extracted.get("spans") or []:
        if isinstance(span, dict) and (found := locate(str(span.get("quote") or ""), chunk, context, tally)):
            candidates.append((found, str(span.get("family") or "")))
    if not candidates:
        return []
    lines, ids = prompts.catalogue(None)        # the whole catalogue: a span put in the wrong family keeps its true id
    listing = "\n".join(f"{index}. [{family}] \"{quote.text}\"" for index, (quote, family) in enumerate(candidates, 1))
    classified = await gateway.ask("classify", system, prompts.CLASSIFY.format(
        language=prompts.language_name(context.language), catalogue=lines, candidates=listing, nonce=context.tag,
        confusable=prompts.CONFUSABLE,
        text=body), schemas.classify_schema(ids), max_tokens=1300)
    if classified is None:
        tally.failures.append(f"chunk {chunk.index + 1}: classification failed")
        return []
    found: list[Finding] = []
    for item in classified.get("findings") or []:
        index = item.get("span") if isinstance(item, dict) else None
        if isinstance(index, int) and 1 <= index <= len(candidates):
            finding = _finding(item, candidates[index - 1][0], chunk, set(ids))
            if finding is not None:
                found.append(finding)
    return found


async def fast_pass(gateway: Gateway, chunk: Chunk, total: int, lexical: LexicalProfile, context: Context,
                    tally: Tally) -> list[Finding]:
    """The fast depth: one call per chunk (extraction and classification together)."""
    lines, ids = prompts.catalogue(None)
    data = await gateway.ask("fast", prompts.system(context.language, context.tag), prompts.FAST.format(
        language=prompts.language_name(context.language), max_spans=context.max_spans,
        hints=_hints(lexical, chunk), catalogue=lines, confusable=prompts.CONFUSABLE, nonce=context.tag,
        text=prompts.fenced(chunk.text, context.tag)),
        schemas.fast_schema(ids, context.max_spans), max_tokens=1800)
    if data is None:
        tally.failures.append(f"chunk {chunk.index + 1}: analysis failed")
        return []
    tally.digests.append(str(data.get("digest") or "").strip())
    found = []
    for item in data.get("findings") or []:
        if isinstance(item, dict) and (quote := locate(str(item.get("quote") or ""), chunk, context, tally)):
            if (finding := _finding(item, quote, chunk, set(ids))) is not None:
                found.append(finding)
    return found


def _excerpt(text: str, findings: list[Finding], limit: int = 9000) -> str:
    """The source for the sceptic: whole when short, else the sentences around each finding."""
    if len(text) <= limit:
        return text
    parts, budget = [], limit
    for finding in findings:
        quote = finding.quotes[0]
        piece = text[max(0, quote.start - 300):quote.end + 300]
        if budget - len(piece) < 0:
            break
        parts.append(piece)
        budget -= len(piece)
    return "\n[...]\n".join(parts)


async def sceptic(gateway: Gateway, findings: list[Finding], context: Context, tally: Tally) -> list[Finding]:
    """Pass 3b: the devil's advocate keeps, downgrades or rejects the model findings. The rules' own findings (they
    already weigh half) and the model findings the rules confirm with confidence >= SURE are not reviewed."""
    reviewed = sorted((item for item in findings if item.source == "model" and not (item.backed and item.confidence >= SURE)),
                      key=lambda item: -item.confidence)[:MAX_SCEPTIC]
    if not reviewed:
        return findings
    listing = "\n".join(
        f"{index}. {item.technique} ({CATALOGUE[item.technique].definition}) conf {item.confidence:.2f}, "
        f"{item.legitimacy}: \"{item.quotes[0].text[:200]}\" - {item.explanation[:120]}"
        for index, item in enumerate(reviewed, 1))
    data = await gateway.ask("sceptic", prompts.system(context.language, context.tag), prompts.SCEPTIC.format(
        language=prompts.language_name(context.language), findings=listing, nonce=context.tag,
        text=prompts.fenced(_excerpt(context.text, reviewed, 4000), context.tag)), schemas.SCEPTIC_SCHEMA,
        max_tokens=900)
    if data is None:
        tally.failures.append("sceptic review failed: findings kept as classified")
        return findings
    rejected: set[int] = set()
    for review in data.get("reviews") or []:
        index = review.get("finding") if isinstance(review, dict) else None
        if not isinstance(index, int) or not 1 <= index <= len(reviewed):
            continue
        item, verdict = reviewed[index - 1], str(review.get("verdict") or "keep")
        benign = str(review.get("benign_reading") or "").strip()
        if verdict == "reject" and item.technique != "analyser_injection":
            rejected.add(id(item))
            continue
        if benign:
            item.benign_reading = benign
        if verdict == "downgrade":
            item.confidence = round(min(item.confidence * DOWNGRADE_FACTOR,
                                        clamp(review.get("confidence"), default=item.confidence)), 3)
            item.verdict = "downgraded"
        elif verdict == "keep" and review.get("confidence") is not None:
            item.confidence = round((item.confidence + clamp(review.get("confidence"), default=item.confidence)) / 2, 3)
    tally.rejected += len(rejected)
    return [item for item in findings if id(item) not in rejected]
