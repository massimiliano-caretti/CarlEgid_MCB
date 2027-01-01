"""
The DECISIONS of a coding session and their reasons, kept by rules when its older part is folded (agent.compaction_decisions,
on by default; off = nothing here runs and every prompt is byte-identical to before).

WHY
  A coding chat that outgrows num_ctx folds its oldest messages: across turns into the progressive summary of the short-term
  memory (written by a small model, engine/memory/short_term_memory.py), inside a turn into the task state built from the
  tool log (engine/agents/loop/task_state_compactor.py, the deterministic mode). Both keep WHAT happened (files, commands,
  tests); the REASONS go: what the user asked to keep or avoid mid-session, the root cause found, what was tried and given
  up, what the user answered to a question, the plan that was approved. The next turns then redo rejected approaches.

WHAT IT KEEPS (rules only, no model call; rebuilt from the folded messages, the same input gives the same text)
  - rule       what the person asked to keep, avoid or respect: a short message that says it, whole; of a longer one, the
               sentences that say it and that the cut would lose;
  - user       the person's other messages word for word up to USER_CHARS, longer ones cut; the first request is always a
               candidate, and a bare go-ahead ("ok", "continue") never is: eight of them pushed out the request that the
               whole session was about;
  - cause      the assistant's stated root cause / hypothesis / diagnosis lines ("Root cause: parser.py:41 ...");
  - not done   the "Not done" lines of the assistant's final reports;
  - asked      an ask_user question with the person's answer (the answer is not repeated as a user line);
  - abandoned  an approach given up: undo_changes run, an edit_file reverted by a later one, a tool that failed
               repeatedly (the loop's "failed N times in a row" warning), the assistant's "same approach failed" lines;
  - plan       an approved plan (its first line).
  Per kind the newest MAX_PER_KIND[kind] items; deduplicated (case and spaces ignored); high-confidence secrets redacted
  (engine/coding/verification/security/secret_scan.py); the whole record within PIN_TOKENS, filled round by round (the
  newest item of every kind in PRIORITY order, then the next newest...), then rendered in the conversation's order.

WHERE IT GOES (the prompt-cache contract)
  - for_summary(): after the conversation summary in the stable prompt (transcripts.prepare_summary), coding and plan turns
    only, with PIN_TOKENS reserved in the window's budget. Fixed per cut: the text chosen when the window's cut moves is
    kept until the cut moves again (a model refinement that arrives later waits for the next cut, decisions_why.py).
  - lines(): the decisions section of the mid-turn task state (fallback_summary), fixed at that documented trim point.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Iterable

from engine.llm.context.context_builder import TURN_NOTE_LABEL, estimate_text_tokens

logger = logging.getLogger(__name__)

SETTING = "compaction_decisions"
PIN_TOKENS = 400                         # room of the record in the stable prompt (reserved only on coding/plan turns)
USER_CHARS = 280                         # a person's message up to this long is kept word for word
LINE_CHARS = 240                         # any other kept line
MAX_PER_KIND = {"rule": 10, "user": 8, "cause": 4, "not done": 4, "asked": 4, "abandoned": 4, "plan": 2}
PRIORITY = ("rule", "user", "cause", "asked", "abandoned", "plan", "not done")    # filled first when the room is short
MAX_TRACKED = 256
MAX_READ_CHARS = 20_000                  # of one message, when its binding sentences are looked for

RECORD_TITLE = ("### Decisions and their reasons from the earlier part of this coding session (kept by rules, word for "
                "word; when the summary above differs or is silent, these are right)")
LABELS = {"rule": "the user's rule", "user": "the user said", "cause": "root cause", "not done": "not done", "asked": "asked",
          "abandoned": "abandoned", "plan": "plan approved"}

CAUSE_LINE = re.compile(r"^\W*(?:the\s+)?(?:root[\s-]cause|cause|hypothesis|diagnosis|causa(?:\s+principale)?|ipotesi|"
                        r"diagnosi)\b\W*[:：-]\s*\S", re.I)
NOT_DONE_LINE = re.compile(r"^\W*(?:not\s+done|non\s+fatto|still\s+open|left\s+open|da\s+fare)\b\W*[:：-]", re.I)
SAME_APPROACH = re.compile(r"same approach (?:failed|fails)|failed twice|fallit[oa] due volte|stesso approccio", re.I)
REPEATED_FAILURE = re.compile(r"failed (\d+) times in a row", re.I)
# A message that is only this carries nothing for a later step ("ok, continua", "sì grazie", "vai avanti")
_GO_AHEAD = (r"ok(?:ay)?|yes|yep|sure|please|go(?:\s+(?:on|ahead))?|continue|proceed|good|great|perfect|fine|thanks?(?:\s+you)?|"
             r"s[iì]|certo|bene|va\s+bene|benissimo|perfetto|ottimo|continua|prosegui|procedi|vai(?:\s+(?:avanti|pure))?|avanti|"
             r"pure|grazie(?:\s+mille)?|ciao|hello|hi")
GO_AHEAD = re.compile(rf"^\W*(?:(?:{_GO_AHEAD})\b\W*)+$", re.I)
# A sentence that binds the steps to come (added to the kinds of requirement in RULE_KINDS)
RULE = re.compile(r"\b(?:must(?:n'?t)?|never|always|do\s+not|don'?t|avoid|without|no\s+(?:new|external|more)|at\s+(?:most|least)|"
                  r"dev(?:e|ono|i)|mai|sempre|evita(?:re)?|senza|nessun[ao]?|vietat[oaie]|obbligatori[oaie]|al\s+(?:massimo|minimo)|"
                  r"non\s+(?:usare|toccare|cambiare|modificare|aggiungere|rimuovere|cancellare|installare|creare|fare|voglio))\b"
                  r"|^\W*(?:use|keep|usa|mantieni|conserva)\b", re.I)
RULE_KINDS = ("scope", "keep_api", "protected", "keep_type", "only_when")
BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+\S")
APPROVED_PLAN = "[Approved plan]"
SYSTEM_NOTE = "["                        # the engine's notes in user role start with a bracketed label
# ... or with one of these headings (the initial analysis became "[the user said] ## Your initial ...")
SYSTEM_HEADINGS = ("## Your initial analysis", "## Requirements of this request")
SENT_AT = re.compile(r"^\[[^\]\n]{0,32}\d{1,2}:\d{2}\]\s*")   # the window's "[Mon 05/01/2026 09:30] " of a message
TARGET_KEYS = ("path", "command", "checkpoint_id", "action", "target", "name")


@dataclass(frozen=True)
class Decision:
    kind: str
    text: str


# --------------------------------------------------------------------------- #
# Reading the messages (stored or rendered: content, tool_calls, role, step_note)
# --------------------------------------------------------------------------- #

def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), SETTING, False))


def applies(settings: Any, coding: bool, plan: bool) -> bool:
    """The setting on and a coding or plan turn (a personal chat keeps the situation model instead)."""
    return enabled(settings) and bool(coding or plan)


def _one_line(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit].rstrip() + " [...]"


def _user_text(message: dict) -> str:
    content = str(message.get("content") or "")
    return SENT_AT.sub("", content.split(TURN_NOTE_LABEL, 1)[0].strip(), count=1)


def _binds(sentence: str) -> bool:
    from engine.agents.modes.requirements import classify

    return bool(RULE.search(sentence)) or classify(sentence) in RULE_KINDS


def _said(text: str) -> list[Decision]:
    """A person's message: whole when short; cut when long, followed by the binding sentences the cut would lose."""
    from engine.agents.modes.requirements import whole_sentences

    shown = _one_line(text, USER_CHARS)
    if len(" ".join(text.split())) <= USER_CHARS:
        return [Decision("rule" if _binds(text) else "user", shown)]
    lost = [sentence for sentence in whole_sentences(text[:MAX_READ_CHARS]) if sentence not in shown and _binds(sentence)]
    return [Decision("user", shown), *(Decision("rule", _one_line(sentence, LINE_CHARS)) for sentence in lost)]


def _calls(message: dict) -> list[tuple[str, dict]]:
    """(name, arguments) of an assistant message's tool calls, arguments parsed when they are JSON text."""
    found = []
    for call in message.get("tool_calls") or []:
        function = (call.get("function") or call) if isinstance(call, dict) else {}
        arguments = function.get("arguments") or {}
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except ValueError:
                arguments = {}
        found.append((str(function.get("name") or "?"), arguments if isinstance(arguments, dict) else {}))
    return found


def _target(arguments: dict) -> str:
    parts = [f"{key}={arguments[key]}" for key in TARGET_KEYS if arguments.get(key) not in (None, "")]
    return _one_line(", ".join(parts), 120)


def _report_lines(content: str) -> list[tuple[str, str]]:
    """(kind, line) of an assistant text: cause lines, "same approach failed" lines, a "Not done" line or its bullets."""
    found: list[tuple[str, str]] = []
    lines = str(content or "").splitlines()
    for index, line in enumerate(lines):
        if CAUSE_LINE.match(line):
            found.append(("cause", line))
        elif NOT_DONE_LINE.match(line):
            head = line.split(":", 1)[1].strip() if ":" in line else ""
            if head and head.strip("*_ "):
                found.append(("not done", head.strip("*_ ")))
            for following in lines[index + 1:index + 4]:          # "Not done:" followed by its bullets
                if not BULLET.match(following):
                    break
                found.append(("not done", following))
        elif SAME_APPROACH.search(line):
            found.append(("abandoned", line))
    return found


# --------------------------------------------------------------------------- #
# Extraction: every candidate of the folded messages, in order
# --------------------------------------------------------------------------- #

def extract(messages: Iterable[dict], exclude: Iterable[str] = ()) -> list[Decision]:
    """The candidates of the messages in their order (not capped: see select). exclude: texts already shown elsewhere."""
    skip = {_key(SENT_AT.sub("", text.strip(), count=1)) for text in exclude if text}
    found: list[Decision] = []
    question: str | None = None                  # an ask_user question waiting for the person's answer
    edits: dict[str, list[tuple[str, str]]] = {}  # path -> (old_text, new_text) of its edits so far
    for message in messages or []:
        role = message.get("role")
        if message.get("step_note"):
            continue
        if role == "user":
            text = _user_text(message)
            if not text:
                continue
            if text.startswith(APPROVED_PLAN):
                body = text.split("\n\n", 1)[1] if "\n\n" in text else ""
                first = next((line for line in body.splitlines() if line.strip()), "")
                found.append(Decision("plan", _one_line(first or "(the plan above)", LINE_CHARS)))
            elif text.startswith(SYSTEM_NOTE) or text.startswith(SYSTEM_HEADINGS):
                continue
            elif question is not None:
                found.append(Decision("asked", f"{_one_line(question, LINE_CHARS // 2)} -> the answer: "
                                               f"{_one_line(text, USER_CHARS)}"))
            elif _key(text) not in skip and not GO_AHEAD.match(text):
                found += _said(text)
            question = None
        elif role == "assistant":
            for kind, line in _report_lines(message.get("content")):
                found.append(Decision(kind, _one_line(line.replace("**", "").strip(" -*•"), LINE_CHARS)))
            for name, arguments in _calls(message):
                if name == "ask_user" and arguments.get("question"):
                    question = str(arguments["question"])
                elif name == "undo_changes" and str(arguments.get("action") or "list") != "list":
                    found.append(Decision("abandoned", f"the changes were undone (undo_changes "
                                                       f"{_target(arguments)})"))
                elif name == "edit_file" and arguments.get("path"):
                    path = str(arguments["path"])
                    pair = (str(arguments.get("old_text") or ""), str(arguments.get("new_text") or ""))
                    if pair[0] and (pair[1], pair[0]) in edits.get(path, []):
                        found.append(Decision("abandoned", f"an edit of {path} was reverted"))
                    edits.setdefault(path, []).append(pair)
        elif role == "tool":
            repeated = REPEATED_FAILURE.search(str(message.get("content") or "")[-600:])
            if repeated:
                tool = message.get("tool_name") or "a tool"
                found.append(Decision("abandoned", f"{tool} failed {repeated.group(1)} times in a row with "
                                                   f"the same approach"))
    return found


def _key(text: str) -> str:
    return " ".join(str(text).lower().split())


def select(candidates: list[Decision], max_tokens: int) -> list[Decision]:
    """
    Deduplicated, the newest MAX_PER_KIND of each kind (the first request always among them, right after the newest
    message), filled round by round within max_tokens; in their order.
    """
    seen: set[str] = set()
    unique: list[tuple[int, Decision]] = []
    for index in range(len(candidates) - 1, -1, -1):     # the newest copy of a repeated line wins
        key = _key(candidates[index].text)
        if key not in seen:
            seen.add(key)
            unique.append((index, candidates[index]))
    by_kind = {kind: [pair for pair in unique if pair[1].kind == kind] for kind in PRIORITY}
    if len(by_kind["user"]) > 2:
        by_kind["user"].insert(1, by_kind["user"].pop())
    by_kind = {kind: pairs[:MAX_PER_KIND[kind]] for kind, pairs in by_kind.items()}
    used = estimate_text_tokens(RECORD_TITLE) + 8
    chosen: list[tuple[int, Decision]] = []
    for rank in range(max(MAX_PER_KIND.values())):       # round by round: the newest of every kind first
        for kind in PRIORITY:
            if rank < len(by_kind[kind]):
                index, item = by_kind[kind][rank]
                cost = estimate_text_tokens(_rendered(item)) + 1
                if used + cost <= max_tokens:
                    chosen.append((index, item))
                    used += cost
    return [item for _, item in sorted(chosen, key=lambda pair: pair[0])]


def _rendered(item: Decision) -> str:
    return f"- [{LABELS[item.kind]}] {item.text}"


def _redacted(text: str) -> str:
    from engine.coding.verification.security.secret_scan import redact_secrets

    return redact_secrets(text)[0]


# --------------------------------------------------------------------------- #
# The record: the stable prompt (across turns) and the mid-turn task state
# --------------------------------------------------------------------------- #

def room(messages: list[dict], budget: int) -> int:
    """
    The tokens to keep for the record in a window of `budget`: PIN_TOKENS only when the history does not fit it
    anyway (something is folded, so the record has content); 0 when everything fits, so a short chat keeps the window
    it had before the record existed.
    """
    import json

    from engine.llm.context.context_builder import estimate_text_tokens

    used = estimate_text_tokens("\n".join(str(m.get("content") or "") + (json.dumps(m["tool_calls"]) if m.get("tool_calls")
                                                                        else "") for m in messages))
    return PIN_TOKENS if used > budget else 0


def record(messages: list[dict], max_tokens: int = PIN_TOKENS, exclude: Iterable[str] = ()) -> str:
    """The record of the folded messages under RECORD_TITLE ("" = nothing to keep)."""
    chosen = select(extract(messages, exclude), max_tokens)
    if not chosen:
        return ""
    return _redacted("\n".join([RECORD_TITLE, *(_rendered(item) for item in chosen)]))


def lines(messages: list[dict], max_tokens: int = PIN_TOKENS // 2, exclude: Iterable[str] = ()) -> list[str]:
    """The kept lines alone (the decisions section of the mid-turn task state)."""
    return [_redacted(_rendered(item)) for item in select(extract(messages, exclude), max_tokens)]


def digest(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


# chat -> (stamp of the folded part, text chosen for it): the text stays until the cut moves
_fixed: "OrderedDict[str, tuple[tuple, str]]" = OrderedDict()


def _stamp(messages: list[dict]) -> tuple:
    first, last = messages[0], messages[-1]
    return len(messages), first.get("seq"), last.get("seq"), last.get("id")


def for_summary(conversation_id: str, dropped: list[dict], max_tokens: int = PIN_TOKENS) -> str:
    """
    The text after the conversation summary for the messages the window dropped: the record by rules, or its "Why" list
    when the model refinement (decisions_why.py) has written one for exactly this record. Fixed per cut.
    """
    if not dropped:
        return ""
    stamp = _stamp(dropped)
    known = _fixed.get(conversation_id)
    if known and known[0] == stamp:
        return known[1]
    text = record(dropped, max_tokens)
    if text:
        from engine.agents.virtual_context.decisions_why import refined

        text = refined(conversation_id, text) or text
    _fixed[conversation_id] = (stamp, text)
    _fixed.move_to_end(conversation_id)
    while len(_fixed) > MAX_TRACKED:
        _fixed.popitem(last=False)
    return text


def forget(conversation_id: str | None = None) -> None:
    """Drops the fixed texts (one chat, or all: tests)."""
    if conversation_id is None:
        _fixed.clear()
    else:
        _fixed.pop(conversation_id, None)
