"""
The argument pass (argus.argument_pass, OFF until its A/B): one model call per chunk that lays out each argument
(conclusion and premises as exact quotes), names its inference kind and abstract form, puts that kind's checks to it
and returns the failed ones as findings of the catalogue. The theory and the kinds: taxonomy/inferences.py.

Why a pass of its own: the surface reading (fast / extract + classify) finds loaded words well but misses the
fallacies that live in the STEP between reasons and conclusion (night run 2026-11-20: circular reasoning 0 of 6,
straw man 0 of 7, relevance 1 of 10). Every quote goes through the same verbatim gate; a "weak" verdict stays below
medium confidence (a possible signal, never a strong claim); a "sound" argument is counted as legitimate persuasion.
"""

from __future__ import annotations

from engine.domains.humanities.argus import prompts, schemas
from engine.domains.humanities.argus.chunking import Chunk
from engine.domains.humanities.argus.findings import NORMALISED, Finding, clamp
from engine.domains.humanities.argus.gateway import Gateway
from engine.domains.humanities.argus.passes import Context, Tally, locate
from engine.domains.humanities.argus.taxonomy.inferences import FAILURE_IDS, INFERENCES, KINDS, checklist

MAX_ARGUMENTS = 6                 # arguments laid out per chunk
WEAK_CEILING = 0.4                # a doubtful check: below medium confidence (0.45)
OFF_KIND_FACTOR = 0.85            # a failure id that is not one of the stated kind's failures
NORMALISED_FACTOR = 0.85
FAILURES_OF = {item.name: set(item.failures) for item in INFERENCES}


def _quote(item: dict, chunk: Chunk, context: Context, tally: Tally):
    """The flaw's own quote, else the conclusion, else a premise: the first one found verbatim."""
    candidates = [item.get("quote"), item.get("conclusion"), *(item.get("premises") or [])]
    for raw in candidates:
        if isinstance(raw, str) and raw.strip() and (found := locate(raw, chunk, context, tally)):
            return found
    return None


def _finding(item: dict, chunk: Chunk, context: Context, tally: Tally) -> Finding | None:
    technique, verdict = str(item.get("technique") or "none"), str(item.get("verdict") or "sound")
    if verdict == "sound" or technique not in FAILURE_IDS:
        return None
    quote = _quote(item, chunk, context, tally)
    if quote is None:
        return None
    confidence = clamp(item.get("confidence"), default=0.5)
    if verdict == "weak":
        confidence = min(confidence, WEAK_CEILING)
    if technique not in FAILURES_OF.get(str(item.get("inference") or ""), FAILURE_IDS):
        confidence *= OFF_KIND_FACTOR
    if quote.match == NORMALISED:
        confidence *= NORMALISED_FACTOR
    legitimacy = str(item.get("legitimacy") or "questionable")
    argument = {key: item.get(key) for key in ("conclusion", "premises", "inference", "form", "failed_check")
                if item.get(key)}
    return Finding(technique, round(confidence, 3), [quote], str(item.get("reasoning") or "").strip(),
                   legitimacy if legitimacy in ("legitimate", "questionable", "manipulative") else "questionable",
                   chunk=chunk.index, verdict="downgraded" if quote.match == NORMALISED else "kept", argument=argument)


async def argument_pass(gateway: Gateway, chunk: Chunk, context: Context, tally: Tally) -> list[Finding]:
    """The failed arguments of one chunk as findings; the counts of every verdict go to tally.arguments."""
    data = await gateway.ask("argument", prompts.system(context.language, context.tag), prompts.ARGUMENT.format(
        max_arguments=MAX_ARGUMENTS, language=prompts.language_name(context.language), checklist=checklist(),
        nonce=context.tag, text=prompts.fenced(chunk.text, context.tag)),
        schemas.argument_schema(KINDS, FAILURE_IDS, MAX_ARGUMENTS), max_tokens=1600)
    if data is None:
        tally.failures.append(f"chunk {chunk.index + 1}: argument pass failed")
        return []
    found = []
    for item in data.get("arguments") or []:
        if not isinstance(item, dict):
            continue
        verdict = str(item.get("verdict") or "sound")
        tally.arguments[verdict] = tally.arguments.get(verdict, 0) + 1
        if (finding := _finding(item, chunk, context, tally)) is not None:
            found.append(finding)
    return found
