"""
The analysis of one text, start to end (docs/ARGUS.md section 3):

    report = await analyse(text, gateway, config=ArgusConfig(), depth="full", language="it", title="...")

  lexical layer -> rule findings -> chunks -> pass 1+2 (or fast) per chunk -> verbatim gate -> pass 3b sceptic ->
  merge with the rule findings -> pass 4 synthesis -> scores -> the report object (schema/argus_report.schema.json).
  depth "lexical" (or no gateway) skips every model call. Never raises on a model failure: it is in method.failures.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timezone

from engine.domains.humanities.argus import guards, quotes, report, rules, scoring
from engine.domains.humanities.argus.arguments import argument_pass
from engine.domains.humanities.argus.chunking import chunks as split
from engine.domains.humanities.argus.findings import Finding, budget, merge
from engine.domains.humanities.argus.gateway import Gateway, timings
from engine.domains.humanities.argus.lexical import LexicalProfile, profile
from engine.domains.humanities.argus.passes import Context, Tally, extract_and_classify, fast_pass, sceptic
from engine.domains.humanities.argus.prompts import PROCESS, nonce
from engine.domains.humanities.argus.report_parts import sections
from engine.domains.humanities.argus.synthesis import synthesise

VERSION = "1.0"
DEPTHS = ("full", "fast", "lexical")


class TextTooLong(ValueError):
    pass


@dataclass(frozen=True)
class ArgusConfig:
    chunk_words: int = 450
    max_words: int = 12_000
    max_spans: int = 12
    sceptic: bool = True
    synthesis: bool = True        # False (benchmarks only): steps 3-6 by the rules alone, no synthesis call
    model_only_per_100: float = 2.0   # model findings no rule backs, counted per 100 words; the rest: possible signals
    argument_pass: bool = False   # arguments.py: each argument laid out and checked (one more call per chunk); off until its A/B
    surface_guard: bool = True    # guards.surface: model-only surface markers no rule backs -> possible signals
    mention_guard: bool = True    # guards.mention: a technique NAMED near its quote is discussed, not used -> possible signal

    @classmethod
    def from_settings(cls, settings) -> "ArgusConfig":
        section = getattr(settings, "argus", None)
        if section is None:
            return cls()
        per_100 = getattr(section, "model_only_per_100", 2.0)
        return cls(int(getattr(section, "chunk_words", 450) or 450), int(getattr(section, "max_words", 12_000) or 12_000),
                   int(getattr(section, "max_spans", 12) or 12), bool(getattr(section, "sceptic", True)),
                   model_only_per_100=float(2.0 if per_100 is None else per_100),
                   argument_pass=bool(getattr(section, "argument_pass", False)),
                   surface_guard=bool(getattr(section, "surface_guard", True)),
                   mention_guard=bool(getattr(section, "mention_guard", True)))


def output_language(requested: str, text_language: str) -> str:
    requested = (requested or "").strip().lower()[:2]
    return requested if requested in ("it", "en") else text_language


async def model_findings(gateway: Gateway, text: str, lexical: LexicalProfile, depth: str, config: ArgusConfig,
                         language: str, tally: Tally, rule_found: list[Finding] = ()) -> tuple[list[Finding], int]:
    """Passes 1-3 over the chunks, merged with the rules' findings BEFORE the sceptic (so it skips what both found
    with confidence); (verified findings, number of chunks)."""
    parts = split(text, config.chunk_words)
    context = Context(text, quotes.normal_map(text), language, nonce(), config.max_spans)
    found: list[Finding] = []
    for chunk in parts:
        run = fast_pass if depth == "fast" else extract_and_classify
        found += await run(gateway, chunk, len(parts), lexical, context, tally)
        if config.argument_pass:
            found += await argument_pass(gateway, chunk, context, tally)
    found = merge(found + list(rule_found))
    if depth == "full" and config.sceptic and found:
        found = await sceptic(gateway, found, context, tally)
    return found, len(parts)


def settle(found: list[Finding], lexical: LexicalProfile, text: str, config: ArgusConfig) -> tuple[list[Finding], list[Finding]]:
    """After the model passes (and the sceptic): the guards, then the budget of model-only findings; (counted, held
    back as possible signals). scripts/eval/argus_rescore.py runs the same on saved reports."""
    held: list[Finding] = []
    if config.surface_guard:           # before the budget: the surface is the rules' job, so the room goes to the rest
        found, guarded = guards.surface(found)
        held += guarded
    if config.mention_guard:
        found, guarded = guards.mention(found, text)
        held += guarded
    found, over = budget(found, lexical.words, config.model_only_per_100)
    return found, held + over


async def analyse(text: str, gateway: Gateway | None, *, config: ArgusConfig | None = None, depth: str = "full",
                  language: str = "", title: str = "", source: dict | None = None) -> dict:
    """The full report object of `text` (see the module docstring)."""
    config = config or ArgusConfig()
    started, clock = datetime.now(timezone.utc), time.monotonic()
    text = (text or "").replace("\r\n", "\n")
    lexical = profile(text)
    if lexical.words > config.max_words:
        raise TextTooLong(f"the text has {lexical.words:,} words; Argus reads at most {config.max_words:,} "
                          "(argus.max_words): analyse it in parts")
    language = output_language(language, lexical.language)
    depth = depth if depth in DEPTHS else "full"
    if gateway is None:
        depth = "lexical"
    tally = Tally()
    found = rules.findings(lexical)
    chunk_count, synthesis, held = 1, None, []
    if depth != "lexical" and lexical.words:
        found, chunk_count = await model_findings(gateway, text, lexical, depth, config, language, tally, found)
        found, held = settle(found, lexical, text, config)
    spans = sections(text, [(c.start, c.end) for c in split(text, config.chunk_words)])
    if depth != "lexical" and lexical.words and config.synthesis:    # steps 3-6, the step-5 score computed first
        context = Context(text, quotes.normal_map(text), language, nonce(), config.max_spans)
        score, _ = scoring.overall(found, lexical, held)
        synthesis = await synthesise(gateway, lexical, found, spans, context, tally, score, scoring.band(score))
    calls = timings(gateway) if depth != "lexical" else {}
    method = {
        "argus_version": VERSION, "depth": depth, "model": getattr(gateway, "model", "") if depth != "lexical" else "",
        "passes": _passes(depth, config), "chunks": chunk_count, "chunk_words": config.chunk_words,
        "text_language": lexical.language, "output_language": language, "words": lexical.words,
        "characters": len(text), "started_at": started.isoformat(timespec="seconds"),
        "seconds": round(time.monotonic() - clock, 2), "calls": calls, "failures": tally.failures,
        "proposed_quotes": tally.proposed, "dropped_unverified": tally.unverified, "rejected_by_sceptic": tally.rejected,
        "held_back_model_only": len(held), "model_only_per_100_words": config.model_only_per_100,
        "guards": {"surface": config.surface_guard, "mention": config.mention_guard},
        "score_formula": scoring.FORMULA,
        **({"arguments": dict(tally.arguments)} if config.argument_pass and depth != "lexical" else {}),
        "process": [{"step": step, "what": what, "done_by": by if depth != "lexical" or by.startswith(("rules", "scoring"))
                     else "not run (lexical depth)"} for step, what, by in PROCESS],
    }
    failed = sum(int(row["failed"]) for row in calls.values())
    total = sum(int(row["calls"]) for row in calls.values())
    faithful = " ".join(digest for digest in tally.digests if digest)
    return report.assemble(text, lexical, found, synthesis, spans, method, language, title=title, source=source,
                           failed_calls=failed, total_calls=total, faithful_summary=faithful, held_back=held)


def _passes(depth: str, config: ArgusConfig) -> list[str]:
    if depth == "lexical":
        return ["lexical"]
    arguments = ["arguments"] if config.argument_pass else []
    if depth == "fast":
        return ["lexical", "reading+extract+classify", *arguments, "verify (verbatim)", "scoring"] + (
            ["synthesis"] if config.synthesis else [])
    return (["lexical", "reading", "extract", "classify", *arguments, "verify (verbatim)"]
            + (["sceptic"] if config.sceptic else [])
            + ["scoring"] + (["synthesis"] if config.synthesis else []))
