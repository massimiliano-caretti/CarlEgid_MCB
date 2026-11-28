"""
Plain conversation (agent.plain_conversation, off by default; the owner's decisions A and B1-B4 of 2026-10-18: "the
conversation sounds very fake"). In the owner's personal chats a small model answered in a lyrical register: an
analogy in almost every answer, the same image again and again, 10-15 lines to one line, a ritual "how are you?" at
the end, the owner's own interests told as hers. Personal turns only (assistant_identity.personal_turn: never
coding, plan, a custom agent, autonomous or a network user). Off = nothing here runs: prompts, notes, the voice's
state and its events byte-identical.

  A   the voice line (voice_style.py) of a personal turn: no analogy by default (a concrete example only if it
      helps; an analogy stays possible when the owner asks for a creative work), the concision from the owner's
      message (asked(): "ample" when he asks for an explanation, a story or a list, or writes >= LONG_WORDS words;
      else "lean", worded "about as long as their message"), no anecdote in a lean answer.
  B   RULES, appended to the personal-identity field of the stable prompt (the same place as PERSONAL_IDENTITY: cache
      stable across the turns of a chat, never in a coding prompt): B1 plain words, B2 no image or phrase twice,
      B3 no ritual closing question, B4 his things stay his.
  B2/B3 after the answer, rules only (review(), the loop's hook, after the greeting trim): a repeated turn of phrase
      (repeated(): a pair of content words, at most GAP words apart, that one of her previous answers in this chat
      already used and the owner never wrote) is DETECTED and logged; a ritual closing question (ritual_close(): the
      last sentence is only a "how are you? / and you?" of RITUAL_QUESTION, with a lead word or the person's name) is
      removed when something is left, unless the owner's own message asked how she is (asking back is then natural).
      Event "plain.check" {repeated, ritual, action} (counts and kinds only, never a text).
  B2  PREVENTED too (2026-10-19, the cheaper and safer of the two options): used_note() puts in the TURN NOTE (the
      dynamic part of the prompt, never the stable block: the prompt cache holds) of a personal turn one short line
      naming the few turns of phrase she already used in this chat ("already said: ..."): the pairs of repeated()
      that appear in two or more of her previous answers first (a habit forming: the owner's "the same image again
      and again"), then those of her last RECENT answers, most recent first, never a phrase the owner wrote, one
      phrase per word, at most USED_MAX phrases of at most USED_CHARS characters each (the words as she wrote them,
      gap words included). Nothing on her first answer of a chat. Removing a repeated sentence after the answer was
      NOT chosen: a near-verbatim sentence may be what he asked for ("say that again", a reminder), and a rewrite
      withdraws an answer he already saw streaming; detection after the answer is unchanged.
  B4  the self-claim check (self_claims.py kind "owner_interest") reads owner_topics(): the content words of the
      owner's messages in this chat and of the memories about him in the turn's context, minus her own interests.

  asked(text, services)              -> "lean" | "ample"       the concision of A (the voice's hook); a program
                                                                request is "ample" (style/program_content.py)
  rules_for(services, personal)      -> the B rules or ""      the prompt's hook (assistant_identity.py)
  repeated(text, previous, owner)    -> [phrase]
  ritual_close(text, names, asked)   -> (text, found)
  used_note(services, request, coding, plan, agent, conversation_id) -> the B2 line of the turn note or ""
  owner_topics(loop, mind)           -> set of words
  review(loop, turn, message_id)     -> message id             the loop's hook
"""

from __future__ import annotations

import asyncio
import functools
import logging
import re
import time
from typing import Any

from engine.core.i18n import mark
from engine.core.service_views import ConversationStorage, SettingsView
from engine.assistant.style.abbreviations import safe

logger = logging.getLogger(__name__)

RULES = """## How you talk in this conversation
- Plain spoken words: no metaphors or poetic phrasing unless they ask (a poem, a story, a work of yours).
- About as long as their message (one line from them: 1-3 lines from you) unless they ask for an explanation, a
  story or a list; a concrete example only if it helps.
- Never reuse an image or a phrase from earlier in this chat.
- No ritual closing question ("how are you?", "and you?"): ask only specific questions about what they said.
- Their interests, work, projects, tastes and memories are theirs, never yours (you may say you like hearing about
  them)."""
EVENT = "plain.check"
LONG_WORDS = 60                       # a message this long gets room to explain (signatures.LONG_MESSAGE)
GAP = 2                               # words allowed between the two content words of a repeated phrase
MIN_WORD = 5                          # a content word: at least this many letters and not a FUNCTION word
PREVIOUS = 30                         # her previous answers of the chat that are compared
OWNER_MESSAGES = 40
RECENT = 2                            # B2 prevention: her last answers whose phrases are named (after the repeated ones)
USED_MAX = 6                          # ...at most this many phrases
USED_CHARS = 40                       # ...each at most this long
USED_LINE = ("Turns of phrase you already used in this chat (say it in other words, or leave it out; never reuse "
             "them): {phrases}.")
# Asking for a longer answer (English; each catalog has its own list). Explanations and stories: voice_words.task_of
MORE_REQUEST = mark("list|a list|make a list|give me a list|step by step|in detail|in depth|tell me more|explain|"
                    "tell me a story|tell me about|describe|summarize|summarise|all the|ideas for")
# A ritual closing question, whole (after a lead word and the person's name are removed)
RITUAL_QUESTION = mark("how are you|how are you doing|how are you feeling|how do you feel|how about you|"
                       "what about you|and you|you|how is your day|how is your day going|how's your day|"
                       "how's your day going|how was your day|how is it going|how's it going|how are things|"
                       "anything else|anything else i can do for you|can i do anything else for you|"
                       "how can i help you")
RITUAL_LEAD = mark("and|so|but|well|by the way|tell me|now")
# 5+ letter function words of the main Latin-script languages (not cue phrases: no catalog)
FUNCTION = frozenset((
    "about after again always among another because before being between could doing during every first having "
    "might never other really should since their there these thing things those though through under until where "
    "which while would yours "
    "allora ancora anche avere avete dalla dalle degli delle della dello dentro dopo essere fatto fare forse "
    "infatti invece loro molto molta nella nelle negli nello niente ogni oggi perché però piace poco poi "
    "proprio quale quando quanto quella quelle quelli quello questa queste questi questo qualcosa sempre senza "
    "sono stata stato stai stare sulla sulle sugli tanto tutta tutte tutti tutto vorrei adesso grazie "
    "cuando donde porque sobre todos todas entre desde hasta mucho tiene tengo estar estoy puede quiero "
    "aussi avant avec cette comme depuis encore entre leurs notre votre toujours quand quelque "
    "nicht immer schon wieder einen einem einer eines haben werden diese dieser dieses "
    "ainda depois entre muito sobre também quando onde porque").split())
WORD = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)?")
# Multilingual model-input data: a sentence of his that speaks to HER ("i tuoi hobby", "your favourite") is about her,
# so its words are not his topics (found live 2026-10-23: "uno dei tuoi hobby preferito" made "il mio hobby preferito"
# an owner_interest claim, and she denied her own hobby)
TO_HER = re.compile(r"\b(?:tu|te|ti|tuo|tua|tuoi|tue|you|your|yours|yourself|du|dich|dir|dein\w*|toi|ton|tes|vous|"
                    r"votre|vos|tú|usted|tus?)\b", re.IGNORECASE)
SENTENCES = safe(re.compile(r"[^.!?\n]+"))
SENTENCE = safe(re.compile(r"[^.!?…。！？\n]+[.!?…。！？]*"))
TRAILING = re.compile(r"[\s\U0001F300-\U0001FAFF☀-➿️‍]+$")          # white space and emoji at the end
MEMORY_HEADING = re.compile(r"^### .*\[(?:user|about the user|project)\]", re.IGNORECASE)


def enabled(services: SettingsView | None) -> bool:
    return bool(getattr(getattr(getattr(services, "settings", None), "agent", None), "plain_conversation", False))


def rules_for(services: SettingsView | None, personal: bool) -> str:
    """The B rules of a personal turn ("" when off or on any other turn: the prompt as before)."""
    return RULES if personal and enabled(services) else ""


# -- A: the concision of the voice line --------------------------------------------------------------------------------

def asked(text: str, services: SettingsView | None = None) -> str:
    """The concision the owner's message asks for: "ample" (explanation, story, list, a long message, or with
    `services` a program request: style/program_content.py) or "lean"."""
    from engine.assistant.language import self_claim_words as words
    from engine.assistant.language.voice_words import task_of
    from engine.assistant.style import program_content

    text = str(text or "")
    if services is not None and program_content.frees_text(services, text):
        return "ample"
    more = words.find(MORE_REQUEST, words.normalized(text))
    long = len(WORD.findall(text)) >= LONG_WORDS
    return "ample" if more or long or task_of(text) in ("explain", "creative") else "lean"


# -- B2: a repeated turn of phrase -------------------------------------------------------------------------------------

@functools.lru_cache(maxsize=512)      # a pure function of the text: her previous answers are read again every turn
def _pairs(text: str) -> frozenset[tuple[str, str]]:
    """The pairs of content words of a text, at most GAP words apart, inside one sentence."""
    found: set[tuple[str, str]] = set()
    for sentence in SENTENCE.findall(str(text or "").replace("’", "'").lower()):
        tokens = WORD.findall(sentence)
        content = [(index, token) for index, token in enumerate(tokens)
                   if len(token) >= MIN_WORD and token not in FUNCTION]
        for (i, first), (j, second) in zip(content, content[1:]):
            if j - i - 1 <= GAP and first != second:
                found.add((first, second))
    return frozenset(found)


def _spans(text: str) -> dict[tuple[str, str], str]:
    """Each pair of _pairs() with the words as written between and including them (the first occurrence)."""
    found: dict[tuple[str, str], str] = {}
    for sentence in SENTENCE.findall(str(text or "").replace("’", "'")):
        tokens = WORD.findall(sentence)
        content = [(index, token.lower()) for index, token in enumerate(tokens)
                   if len(token) >= MIN_WORD and token.lower() not in FUNCTION]
        for (i, first), (j, second) in zip(content, content[1:]):
            if j - i - 1 <= GAP and first != second:
                found.setdefault((first, second), " ".join(tokens[i:j + 1]))
    return found


def used(previous: list[str], owner: list[str]) -> list[str]:
    """The turns of phrase of her `previous` answers (oldest first) to name in the turn note (see B2 PREVENTED)."""
    his = set().union(*(_pairs(item) for item in owner)) if owner else set()
    seen: dict[tuple[str, str], list] = {}                # pair -> [answers using it, last index, order, text]
    for index, answer in enumerate(previous):
        for order, (pair, text) in enumerate(_spans(answer).items()):
            if pair in his:
                continue
            entry = seen.setdefault(pair, [0, index, order, text])
            entry[0], entry[1], entry[2] = entry[0] + 1, index, order
    recent = len(previous) - RECENT
    ranked = sorted((item for item in seen.items() if item[1][0] >= 2 or item[1][1] >= recent),
                    key=lambda item: (-min(item[1][0], 2), -item[1][1], item[1][2]))
    chosen, words_used = [], set()
    for (first, second), (_, _, _, text) in ranked:
        if first in words_used or second in words_used or len(text) > USED_CHARS:
            continue
        chosen.append(text)
        words_used.update((first, second))
        if len(chosen) >= USED_MAX:
            break
    return chosen


def used_note(services: ConversationStorage, request: Any, coding: bool, plan: bool, agent_definition: Any,
              conversation_id: str | None) -> str:
    """The turn note's B2 line of a personal turn with the rules on ("" otherwise, or with nothing to name)."""
    try:
        from engine.assistant.style.assistant_identity import personal_turn

        if not enabled(services) or not conversation_id or not personal_turn(request, coding, plan, agent_definition):
            return ""
        messages = list(services.conversations.list_messages(conversation_id) or [])
        mine = [str(item.get("content") or "") for item in messages if item.get("role") == "assistant"][-PREVIOUS:]
        his = [str(item.get("content") or "") for item in messages if item.get("role") == "user"][-OWNER_MESSAGES:]
        phrases = used(mine, his)
        return USED_LINE.format(phrases=", ".join(f'"{phrase}"' for phrase in phrases)) if phrases else ""
    except Exception as exc:                              # an extra: the turn never waits on it
        logger.debug("Plain conversation: used phrases not read: %s", exc)
        return ""


def repeated(text: str, previous: list[str], owner: list[str]) -> list[str]:
    """Her turns of phrase of `text` already used in one of her `previous` answers and never written by the owner."""
    before = set().union(*(_pairs(item) for item in previous)) if previous else set()
    his = set().union(*(_pairs(item) for item in owner)) if owner else set()
    return sorted(f"{first} {second}" for first, second in (_pairs(text) & before) - his)


# -- B3: the ritual closing question -----------------------------------------------------------------------------------

def _phrases(template: str) -> tuple[str, ...]:
    from engine.core.i18n import cue_phrases
    return cue_phrases(template)


def _bare(sentence: str, names: list[str]) -> str:
    """A question without punctuation, emoji, the person's names and its lead words, lower case."""
    text = " ".join(re.sub(r"[\"«»“”*_~.,;:!?¡¿？！…\U0001F300-\U0001FAFF☀-➿️‍]", " ",
                           sentence.replace("’", "'").lower()).split())
    for name in sorted({part.lower() for name in names for part in (name, *name.split()) if part}, key=len,
                       reverse=True):
        text = " ".join(re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", " ", text).split())
    leads = sorted(_phrases(RITUAL_LEAD), key=len, reverse=True)
    changed = True
    while changed and text:
        changed = False
        for lead in leads:
            if text.startswith(lead + " "):
                text, changed = text[len(lead) + 1:], True
    return text


def ritual_close(text: str, names: list[str] = (), owner_asked: bool = False) -> tuple[str, bool]:
    """(the answer without its ritual closing question, whether it had one). Unchanged when nothing would be left, or
    when the owner's message itself asked how she is (`owner_asked`: asking back is natural, not a ritual)."""
    body = TRAILING.sub("", str(text or ""))
    sentences = list(SENTENCE.finditer(body))
    if not sentences or ("?" not in sentences[-1].group(0) and "？" not in sentences[-1].group(0)):
        return text, False
    last = sentences[-1]
    if _bare(last.group(0), list(names)) not in _phrases(RITUAL_QUESTION):
        return text, False
    rest = body[:last.start()].rstrip()
    if owner_asked or not WORD.search(rest):
        return text, True
    return rest, True


# -- B4: the owner's own topics for the self-claim check ---------------------------------------------------------------

def _messages(loop: Any) -> list[dict]:
    services, context = getattr(loop, "_services", None), getattr(loop, "_ctx", None)
    conversation = getattr(context, "conversation_id", None)
    store = getattr(services, "conversations", None)
    if not conversation or store is None:
        return []
    try:
        return list(store.list_messages(conversation) or [])
    except Exception as exc:
        logger.debug("Plain conversation: messages not read: %s", exc)
        return []


def memory_texts(prompt: str) -> list[str]:
    """The memories about the person (and their projects) in a prompt: each heading and body, as text."""
    found, current = [], None
    for line in str(prompt or "").splitlines():
        if line.startswith("#"):
            if current is not None:
                found.append("\n".join(current))
            current = [line.replace("-", " ")] if MEMORY_HEADING.match(line) else None
        elif current is not None:
            current.append(line)
    if current is not None:
        found.append("\n".join(current))
    return found


def topic_words(texts: list[str]) -> set[str]:
    """The content words of texts, lower case: MIN_WORD letters and not a FUNCTION word, or an acronym ("NMR")."""
    return {token.lower() for text in texts for token in WORD.findall(str(text or "").replace("’", "'"))
            if (len(token) >= MIN_WORD and token.lower() not in FUNCTION) or (len(token) >= 3 and token.isupper())}


def owner_topics(loop: Any, mind: Any = None, messages: list[dict] | None = None) -> set[str]:
    """The owner's words: his messages of this chat and the memories about him in the turn, minus her interests."""
    messages = _messages(loop) if messages is None else messages
    his = [sentence for item in [m for m in messages if m.get("role") == "user"][-OWNER_MESSAGES:]
           for sentence in SENTENCES.findall(str(item.get("content") or "")) if not TO_HER.search(sentence)]
    his += memory_texts(f"{getattr(loop, '_stable_prompt', '') or ''}\n{getattr(loop, '_turn_note', '') or ''}")
    interests = getattr(getattr(mind, "curiosity", None), "interests", None) or {}
    hers = topic_words([str(getattr(item, "topic", item)).replace("_", " ") for item in interests.values()]) \
        if isinstance(interests, dict) else set()
    return topic_words(his) - hers


# -- the loop's hook ---------------------------------------------------------------------------------------------------

def applies(loop: Any) -> bool:
    """A personal turn with the rules in its prompt (assistant_identity decided it) and the main streamed loop."""
    from engine.memory.answer_names import personal_turn

    return RULES in str(getattr(loop, "_stable_prompt", "") or "") and personal_turn(loop)


async def _log(loop: Any, event: dict) -> None:
    logger.info("Plain conversation: %s (repeated %d, ritual %s)", event["action"], event["repeated"], event["ritual"])
    trace = getattr(loop, "_trace", None)
    if trace is not None:
        trace.event("plain_conversation", f"{event['action']}: repeated {event['repeated']}, ritual {event['ritual']}",
                    problem=bool(event["repeated"]))
    runtime = getattr(getattr(loop, "_services", None), "personality", None)
    if runtime is not None and getattr(runtime, "active", False):
        try:
            await runtime.log_events([event], event["at"])   # the runtime's saves (drained by the stop)
        except Exception as exc:                         # the measure is an extra: the answer never waits on it
            logger.warning("Plain-conversation event not saved: %s", exc)


async def review(loop: Any, turn: Any, message_id: str) -> str:
    """The loop's hook for a final answer before it is saved: the message id to save it under. Never raises."""
    try:
        if not enabled(getattr(loop, "_services", None)) or not applies(loop):
            return message_id
        from engine.assistant.style.program_content import frees_loop
        if frees_loop(loop):                             # a program's answer: its length is the program's
            return message_id
        from engine.agents.chat.continuity import _names
        from engine.assistant.language.voice_words import GREETING

        messages = _messages(loop)
        mine = [str(item.get("content") or "") for item in messages if item.get("role") == "assistant"][-PREVIOUS:]
        his = [str(item.get("content") or "") for item in messages if item.get("role") == "user"]
        text = turn.content or ""
        phrases = repeated(text, mine, his)
        trimmed, ritual = ritual_close(text, _names(loop), bool(his and GREETING.search(his[-1])))
        if trimmed != text:                              # what is left ends on a whole thought (24 November)
            from engine.assistant.style.sentence_cut import mended
            trimmed = mended(trimmed) or trimmed
        if not (phrases or ritual):
            return message_id
        action = "stripped" if trimmed != text else "logged"
        await _log(loop, {"kind": EVENT, "at": time.time(), "repeated": len(phrases), "ritual": ritual,
                          "action": action})
        if action == "stripped":
            from engine.agents.loop.answer_rewrite import replace_streamed
            return await replace_streamed(loop, turn, message_id, trimmed)
        return message_id
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("Plain-conversation check skipped: %s", exc)
        return message_id


__all__ = ["RULES", "EVENT", "MORE_REQUEST", "RITUAL_QUESTION", "RITUAL_LEAD", "enabled", "rules_for", "asked",
           "repeated", "used", "used_note", "ritual_close", "memory_texts", "topic_words", "owner_topics", "applies", "review"]
