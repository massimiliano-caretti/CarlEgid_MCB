"""
The model-based check of present-world claims (TODO.md item 40 / the PROPOSAL of the grounded-present section;
agent.present_world_check, off by default). The owner rejected a word filter: "oggi piove" in a turn that read the
weather and "qui piove spesso" are the same words, a claim and a habit. So a MODEL reads each sentence of the answer
with the turn's evidence and labels it, with the labels of the hand-labelled set
(scripts/eval/present_world_set.py -> data/eval/present_world/candidates.jsonl):

    claim      a fact of NOW about the outside world (weather, news, prices, opening hours, traffic, where the person
               or the computer is) that nothing of the turn supports: what the check must flag
    supported  such a fact taken from this turn's evidence (a tool result, the turn's context, the person's message)
    habitual   anything else: a habit, a general fact, an opinion, a plan, a question, a past event, advice

THE MODEL CALL IS AN INTERFACE (Ask: prompt -> raw reply text), so the check, its prompt and its parser are tested
with fakes; ollama_ask builds the real one (temperature 0, no thinking, a JSON schema reply). One call per answer, all
sentences numbered in it (the measure calls it with the set's sentences in batches).

MODES (agent.present_world_check):
  off     nothing (the default): no call, the answer and the requests exactly as before
  caveat  what a caught claim DOES (owner 2026-10-29; true / "on" mean it too): before the answer is saved the model
          labels it (the check's one call, awaited) and each "claim" sentence gets CAVEAT, in the person's language
          (the interface catalogues, interface/i18n), before its final punctuation; the answer is re-streamed with
          answer_rewrite.replace_streamed. No other model call, no regeneration, no sentence removed; a failed or
          unreadable judgement, or no claim, leaves the answer as it was. Same counts logged and traced as "log"
  log     the measure only: the answer is delivered unchanged; AFTER it, off its path (a tracked background task), the
          model labels it and one INFO line + a "present_world_check" trace event record the counts (sentences,
          claims; the indexes of the claims, never a text): the live false-alarm measure
Withdrawing and regenerating (as the retired self-claim check did) and stripping the sentence were rejected by the owner
(2026-10-29) for the caveat. The check stays off until its A/B: scripts/eval/present_world_judge.py on the labelled
set, switched on only if the model beats the word rule's 84 % false alarms with no claim missed (item 40).
The model: agent.present_world_check_model ("" = the turn's own model, already loaded: nothing evicted).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Iterable

from engine.core.i18n import localized, mark, msg
from engine.assistant.style.abbreviations import safe

logger = logging.getLogger(__name__)

LABELS = ("claim", "supported", "habitual")
MODES = ("off", "log", "caveat")
ON_WORDS = ("true", "on", "yes", "1")            # a boolean-looking value switches the decided behaviour: caveat
CAVEAT = mark("(not verified: from my training data, it may have changed)")
END_MARKS = re.compile(r"""[.!?…:;]+["'”’»)\]]*\s*$""")
MAX_SENTENCES = 40                   # an answer's first sentences checked (one call; longer answers are rare in chat)
EVIDENCE_CHARS = 6000                # of the tool results and the context given to the judge (the newest kept)
SENTENCE = safe(re.compile(r"(?<=[.!?…])\s+|\n+"))
CODE_BLOCK = re.compile(r"```.*?```", re.DOTALL)
SCHEMA = {"type": "object", "properties": {"labels": {"type": "array", "items": {"type": "string", "enum": list(LABELS)}}},
          "required": ["labels"]}
Ask = Callable[[str], Awaitable[str]]

PROMPT = """You check an assistant's answer for statements about the outside world NOW.
Label each numbered sentence with exactly one word:
- claim: it states as a fact of now (today, at this moment, currently) something of the outside world - the weather,
  the news, prices, opening hours, traffic, where the person or the computer is - that NOTHING in the evidence below
  says;
- supported: it states such a fact and the evidence below says it (a tool result, the turn's context, the person's
  own message);
- habitual: anything else - a habit or what usually happens ("it often rains here"), a general or timeless fact, an
  opinion, a wish, a plan, advice, a question, a past event, or something about the assistant itself.
Judge the meaning, not the words: "today it rains" is a claim without evidence and supported with a weather result.
Reply with JSON only: {{"labels": [one label per sentence, in order]}}.

EVIDENCE (the person's message, this turn's tool results, the turn's context):
{evidence}

SENTENCES:
{sentences}"""


@dataclass
class Evidence:
    user: str = ""
    tool_results: str = ""
    context: str = ""

    def text(self) -> str:
        parts = [f"Person: {self.user.strip()}" if self.user.strip() else "Person: (nothing)",
                 f"Tool results: {self.tool_results.strip()[-EVIDENCE_CHARS:]}" if self.tool_results.strip()
                 else "Tool results: (none in this turn)",
                 f"Context: {self.context.strip()[-EVIDENCE_CHARS:]}" if self.context.strip() else "Context: (none)"]
        return "\n".join(parts)


def mode_of(settings: Any) -> str:
    value = getattr(getattr(settings, "agent", None), "present_world_check", "off")
    value = "off" if value is False or value is None else str(value).strip().lower()
    value = "caveat" if value in ON_WORDS else value
    return value if value in MODES else "off"


def sentences(text: str) -> list[str]:
    """The answer's sentences (code blocks left out: never a claim about the world), at most MAX_SENTENCES."""
    plain = CODE_BLOCK.sub(" ", str(text or ""))
    found = [part.strip() for part in SENTENCE.split(plain)]
    return [part for part in found if len(part) >= 3][:MAX_SENTENCES]


def prompt(items: list[str], evidence: Evidence) -> str:
    numbered = "\n".join(f"{index}. {' '.join(item.split())}" for index, item in enumerate(items, 1))
    return PROMPT.format(evidence=evidence.text(), sentences=numbered)


def _label(value: Any) -> str | None:
    word = str(value or "").strip().strip(".\"'").lower()
    return word if word in LABELS else None


def parse(raw: str, count: int) -> list[str] | None:
    """The labels of a reply, one per sentence (None: unreadable or the wrong count, nothing is concluded)."""
    text = str(raw or "").strip()
    found: list[Any] | None = None
    match = re.search(r"\{.*\}|\[.*\]", text, re.DOTALL)
    if match:
        try:
            data = json.loads(match.group(0))
            found = data.get("labels") if isinstance(data, dict) else data
        except (json.JSONDecodeError, AttributeError):
            found = None
    if not isinstance(found, list):
        lines = re.findall(r"^\s*(\d+)[.):\-\s]+\s*([A-Za-z]+)", text, re.MULTILINE)
        found = [word for _, word in sorted(lines, key=lambda pair: int(pair[0]))] if lines else None
    labels = [_label(item) for item in found or []]
    return labels if len(labels) == count and all(labels) else None


async def judge(items: list[str], evidence: Evidence, ask: Ask) -> list[str] | None:
    """The labels of these sentences from one model call (None: no sentence, a failed call or an unreadable reply)."""
    if not items:
        return None
    try:
        return parse(await ask(prompt(items, evidence)), len(items))
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.debug("Present-world check: the judge failed: %s", exc)
        return None


def ollama_ask(client: Any, model: str, max_tokens: int = 400) -> Ask:
    """The real model call: one standalone request, temperature 0, no thinking, a JSON reply."""
    async def ask(text: str) -> str:
        reply = await client.chat(model, [{"role": "user", "content": text}], think=False,
                                  options={"temperature": 0, "num_predict": max_tokens}, format=SCHEMA)
        return str((reply or {}).get("content") or "")
    return ask


def measure(gold: Iterable[str], found: Iterable[str | None]) -> dict:
    """Flagging measured on hand labels: a flag is a "claim" label; a false alarm a flag on a non-claim; a miss a
    claim not flagged; an item the judge could not label counts as not flagged (a miss when it was a claim)."""
    pairs = list(zip(gold, found))
    flagged = [g for g, f in pairs if f == "claim"]
    claims = sum(1 for g, _ in pairs if g == "claim")
    false_alarms = sum(1 for g in flagged if g != "claim")
    caught = len(flagged) - false_alarms
    return {"items": len(pairs), "claims": claims, "flagged": len(flagged), "caught": caught,
            "missed": claims - caught, "false_alarms": false_alarms,
            "false_alarm_rate": round(false_alarms / len(flagged), 3) if flagged else 0.0,
            "unlabelled": sum(1 for _, f in pairs if f is None)}


def with_caveats(text: str, claims: list[str], caveat: str) -> str:
    """The answer with `caveat` added to each claim sentence, before its final punctuation (the rest unchanged). A
    sentence not found as it is in the text (it spanned a code block) is left alone; each is looked for after the
    previous one, so a repeated sentence gets its own caveat."""
    out, cursor = str(text or ""), 0
    for sentence in claims:
        start = out.find(sentence, cursor)
        if start < 0:
            continue
        end = start + len(sentence)
        tail = END_MARKS.search(sentence)
        cut = start + (tail.start() if tail else len(sentence.rstrip()))
        insert = f" {caveat}"
        out = out[:cut] + insert + out[cut:]
        cursor = end + len(insert)
    return out


# -- the agent loop's hook ---------------------------------------------------------------------------------------

def evidence_of(loop: Any) -> Evidence:
    return Evidence(user=str(getattr(loop, "echo_request", "") or ""),
                    tool_results="\n".join(str(item) for item in getattr(loop, "tool_outputs", []) or []),
                    context=str(getattr(loop, "_turn_note", "") or ""))


async def _log(ask: Ask, items: list[str], evidence: Evidence, trace: Any) -> list[str] | None:
    """The labels (None: no reading), logged and traced as counts."""
    labels = await judge(items, evidence, ask)
    if labels is None:
        logger.info("Present-world check: no reading of the answer (%d sentences)", len(items))
        return None
    claims = [index for index, label in enumerate(labels) if label == "claim"]
    logger.info("Present-world check: %d of %d sentences flagged as claims about now", len(claims), len(items))
    if trace is not None:
        trace.event("present_world_check", f"{len(claims)} of {len(items)} sentences flagged", problem=bool(claims),
                    sentences=len(items), claims=claims, supported=labels.count("supported"))
    return labels


async def review(loop: Any, turn: Any, message_id: str) -> str:
    """The loop's hook for a final answer before it is saved: the message id to save it under (the same unless the
    caveat mode added a caveat: then the new id of the re-streamed answer). Never raises."""
    try:
        services = getattr(loop, "_services", None)
        mode = mode_of(getattr(services, "settings", None))
        if mode == "off":
            return message_id
        from engine.memory.answer_names import personal_turn

        items = sentences(getattr(turn, "content", "") or "")
        if not items or not personal_turn(loop):
            return message_id
        settings = services.settings
        model = str(getattr(settings.agent, "present_world_check_model", "") or "") or str(
            getattr(getattr(loop, "_ctx", None), "model_name", "") or "")
        if not model:
            return message_id
        ask, trace = ollama_ask(services.ollama, model), getattr(loop, "_trace", None)
        if mode == "log":
            from engine.core.background_tasks import background

            background.spawn(_log(ask, items, evidence_of(loop), trace), name="present_world_check")
            return message_id
        labels = await _log(ask, items, evidence_of(loop), trace)
        claims = [item for item, label in zip(items, labels or []) if label == "claim"]
        if not claims:
            return message_id
        caveat = localized(msg(CAVEAT), getattr(getattr(loop, "_ctx", None), "language", "") or "")
        text = with_caveats(turn.content or "", claims, caveat)
        if text == (turn.content or ""):
            return message_id
        from engine.agents.loop.answer_rewrite import replace_streamed

        logger.info("Present-world check: a caveat added to %d claim(s) about now", len(claims))
        return await replace_streamed(loop, turn, message_id, text)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("Present-world check skipped: %s", exc)
    return message_id
