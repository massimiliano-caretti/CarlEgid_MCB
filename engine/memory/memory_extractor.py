"""
Memory consolidation agent.

After every user/assistant exchange, in the background (without slowing the
answer), it decides whether the exchange contains LASTING facts to move into
long-term memory, following the same rules as Claude's memory:

  - user      who the user is (role, skills, preferences)
  - feedback  guidance on how to work: corrections AND confirmed approaches,
              always with "Why" and "How to apply"
  - project   work in progress, goals, constraints; relative dates -> absolute
  - reference pointers to external resources (URLs, paths, documents)

What is ephemeral or can be found elsewhere is not saved; a fact already known
is updated (same `name`) instead of duplicated.

Curated learning: a "feedback" rule is saved directly only when the user's message carries an explicit durable
instruction ("from now on", "always/never", "remember that": correction_learner.detect_correction). A rule the model
only INFERRED from the exchange becomes a proposal the user confirms (memory/proposals.py, memory panel), when the
proposal store is set (`proposals`); without it, inferred feedback is not saved.

Confirmation (P24): the facts the extractor INFERS are saved unconfirmed (confirmed=0) with a "why" and a review date;
the memory panel asks the user to confirm them (they are still used in the prompts, labelled as unconfirmed). Facts the
user explicitly asked to remember ("remember that...", "ricordati che...") are saved confirmed, like the remember tool.

Origin (SR26-32): a fact whose words come from a tool result or a document excerpt of the turn as stored (the last user
message's turn note and the tool results after it: memory_origin.stored_turn_corpus, read once at the first fact) and
not from the user is saved "document": unconfirmed, never a rule, marked when recalled, like the remember tool's.
Nothing is extracted from temporary chats, frozen-memory (evaluation) turns or automation / scheduled-task chats.

Junk (memory.skip_junk, audit 2026-10-30: `kebab-case-slug`, the prompt's own example, sat in the prompt in 6 of 36
turns; a memory named "user" held "Alex"): junk_reason refuses placeholder names, the prompt's placeholders,
a content that repeats the list of known memories and a one-word name with a one-word content.

The assistant's own words (memory.skip_self_statements, engine/memory/self_statements.py): what the ASSISTANT says
about itself (its alertness, feelings, body, sleep) and a place found from the computer's IP are never saved as facts
about the user; an item without a valid type is never saved as "user" by default. memory.self_statement_rule writes
the same rule in the extraction prompt (off: the prompt as before).
Nor is its own ANSWER to a question of the user (memory.skip_answer_claims, engine/memory/answer_claims.py), nor a
fact whose names only its own words hold (memory.skip_answer_names, engine/memory/plan_dates.py: live 2026-11-17, its
question "your research at <a university>?" became "The user works at <the university>").

Dated plans (memory.plan_dates, engine/memory/plan_dates.py): the prompt asks every date the user gave to be kept and a
plan written as a plan; an item that writes no date while a clause of the user's message dates the same thing in the
future gets those dates written back, in its description and its content (a plan never becomes the present).

Someone's home (memory.home_place, engine/memory/home_place.py): "casa di X" in the user's message never turns the
person X into a place (live 2026-11-06: "lunch near <a relative>"); the prompt says so too. The legacy profile names
(memory.skip_persons_as_relations, memory.persons_rule; engine/memory/person_memories.py) are retired: off since
2026-12-07, CarlEgid has no persons (true = as before, the home rule then inside the persons rule).

Residency: the extraction model runs only if it does not evict the loaded model
(engine/llm/residency/residency.py); otherwise the extraction waits until CarlEgid is idle.
"""

from __future__ import annotations

import inspect
import json
import logging
import re
import threading
from datetime import date

from engine.llm.backends.ollama_client import OllamaClient
from engine.memory.answer_claims import answer_claim
from engine.memory.long_term_memory import LongTermMemory, why_from_content
from engine.memory.long_term_memory.helpers import ORIGIN_DOCUMENT
from engine.memory.long_term_memory.history import ACTOR_EXTRACTOR
from engine.memory.memory_dates import calendar, fix_weekdays, today_line
from engine.memory.home_place import RULE as HOME_RULE, home_place
from engine.memory.person_memories import persons_as_relations, persons_rule
from engine.memory.plan_dates import PLAN_RULE, dropped, names_from_answer, restore
from engine.memory.self_statements import SELF_RULE, self_statement

logger = logging.getLogger(__name__)

EXTRACTION_PROMPT = """You are the long-term memory module of a personal assistant. Today is {today}.
The next days: {calendar} (a weekday the user names means its next date in this list).
Read the exchange and identify ONLY lasting facts useful in FUTURE conversations. Allowed types:
- user: who the user is, role, skills, personal preferences
- feedback: how the user wants the assistant to work (corrections or confirmed approaches).
  In the content add "Why: ..." and "How to apply: ..."
- project: ongoing work, goals, constraints, deadlines (convert relative dates into absolute dates).
  In the content add "Why: ..." and "How to apply: ..."
- reference: where to find external resources (URLs, folder/file paths, tools)

Do NOT save: occasional questions, generic knowledge, details valid only for this chat,
things already present among the known memories (to update one, reuse exactly its name).
Write description and content in the user's language (the language the user writes in).{self_rule}{persons_rule}{home_rule}{plan_rule}

Known memories:
{known}

Exchange:
USER: {user}
ASSISTANT: {assistant}

Answer ONLY with JSON:
{{"memories": [{{"name": "kebab-case-slug", "type": "user|feedback|project|reference", "description": "one line", "content": "the fact", "why": "why it is worth remembering (short)"}}]}}
If there is nothing to remember: {{"memories": []}}"""

MAX_FACTS_PER_EXCHANGE = 4
INFERRED_WHY = "inferred from the conversation"
EXPLICIT_WHY = "the user asked to remember it"

# What the model copies from the prompt instead of writing a memory (junk_reason)
PLACEHOLDER_NAMES = {"", "slug", "name", "memory", "memories", "fact", "facts", "user", "feedback", "project",
                     "reference", "example", "placeholder", "unknown", "none", "null", "todo", "test", "string", "item", "note"}
PLACEHOLDER_TEXTS = {"the fact", "one line", "fact", "description", "content", "none", "n/a"}
KNOWN_LIST_LINE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)+ \[(?:user|feedback|project|reference)\]:")

# Chats of the automations / scheduled tasks (registered by the scheduler before their turn runs): never learned from
_automation_chats: set[str] = set()
_automation_lock = threading.Lock()


def mark_automation_conversation(conversation_id: str | None) -> None:
    """The scheduler runs an unattended turn in this chat: nothing said there becomes a memory of the user."""
    if conversation_id:
        with _automation_lock:
            _automation_chats.add(str(conversation_id))


def learning_blocked(database, conversation_id: str | None) -> bool:
    """
    True for chats nothing may be learned from: temporary chats and the chats of automations / scheduled tasks
    (registered in this process, or linked to a scheduled task in the database). Frozen-memory turns are excluded
    by the caller (ChatRunner passes learn=False).
    """
    if not conversation_id:
        return False
    with _automation_lock:
        if str(conversation_id) in _automation_chats:
            return True
    if database is None:
        return False
    try:
        if database.query("SELECT 1 FROM scheduled_tasks WHERE conversation_id = ? LIMIT 1", (conversation_id,)):
            return True
        rows = database.query("SELECT temporary FROM conversations WHERE id = ?", (conversation_id,))
        return bool(rows and rows[0]["temporary"])
    except Exception as exc:                       # a missing table (old or test database): nothing blocked
        logger.debug("Learning check skipped: %s", exc)
        return False


def explicit_remember_request(user_text: str) -> bool:
    """The user explicitly asked to remember something ("remember that...", "from now on...")."""
    from engine.memory.correction_learner import detect_correction
    signal = detect_correction(user_text)
    return signal is not None and signal.kind == "explicit"


def parse_memories(text: str) -> list[dict]:
    """Extracts the list of memories from the model's JSON (tolerant of extra text)."""
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        return []
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return []
    items = data.get("memories") if isinstance(data, dict) else None
    return [
        m for m in (items or [])
        if isinstance(m, dict) and str(m.get("content", "")).strip() and str(m.get("description", "")).strip()
    ]


def junk_reason(item: dict) -> str:
    """Why an extracted item is not a memory ("" when it may be one)."""
    name = re.sub(r"[^a-z0-9]+", "-", str(item.get("name") or "").lower()).strip("-")
    content, description = (" ".join(str(item.get(key) or "").split()) for key in ("content", "description"))
    if "kebab-case" in name or name in PLACEHOLDER_NAMES:
        return "placeholder name"
    if content.lower().rstrip(".") in PLACEHOLDER_TEXTS or description.lower().rstrip(".") in PLACEHOLDER_TEXTS:
        return "the prompt's placeholder"
    if len(KNOWN_LIST_LINE.findall(content)) >= 2:
        return "the list of known memories"
    if "-" not in name and len(content.split()) <= 1:
        return "one-word memory"
    return ""


class MemoryExtractor:
    def __init__(self, client: OllamaClient, model: str, long_term: LongTermMemory, settings=None):
        self._settings = settings      # MemorySettings (skip_self_statements, self_statement_rule); None = the defaults
        self._client = client
        self._model = model
        self._long_term = long_term
        self.residency = None          # ResidencyPolicy (set by the services); None = always the extraction model
        self.proposals = None          # ProposalStore (memory/proposals.py): inferred feedback becomes a proposal

    async def consolidate(self, conversation_id: str, user_text: str, assistant_text: str, user_id: str | None = None,
                          main_model: str | None = None, skip_types: set[str] | None = None) -> list[dict]:
        """
        Extracts and saves the lasting facts. Returns the memories saved or updated.
        skip_types: memory types not saved from this exchange (e.g. "feedback" when the correction learner handled it).
        """
        from engine.memory.correction_learner import clean_user_text
        user_text = clean_user_text(user_text)          # a channel's note is the engine's, never a fact of his
        if len(user_text.strip()) < 8:
            return []
        if learning_blocked(getattr(self._long_term, "database", None), conversation_id):
            return []
        skip = set(skip_types or ())
        if self.residency is None:
            return await self._consolidate(conversation_id, user_text, assistant_text, user_id, self._model, {}, skip)

        async def run(choice) -> list[dict]:
            return await self._consolidate(conversation_id, user_text, assistant_text, user_id, choice.model, choice.options,
                                           skip, choice=choice)

        try:
            # extendable: on the chat's model it continues the chat's prompt (D86 (a)) or waits until the chat is quiet
            return await self.residency.run_aux(self._model, run, main_model=main_model, extendable=True,
                                               yields=True) or []
        except Exception as exc:
            logger.warning("Memory consolidation failed: %s", exc)
            return []

    def _propose_feedback(self, item: dict, user_id: str | None, conversation_id: str) -> None:
        if self.proposals is None:
            return
        try:
            from engine.memory.proposals import KIND_RULE
            rule = " ".join(str(item["description"]).split())[:220]
            if self.proposals.find_pending(user_id, KIND_RULE, rule) is None:
                why = re.search(r"Why:\s*(.+)", str(item.get("content") or ""))
                how = re.search(r"How to apply:\s*(.+)", str(item.get("content") or ""))
                self.proposals.create(KIND_RULE, user_id, conversation_id, rule, why=why.group(1).strip() if why else "",
                                      how=how.group(1).strip() if how else "", scope="",
                                      reason="inferred from the conversation")
        except Exception as exc:                  # a help: never breaks the consolidation
            logger.warning("Feedback proposal not created: %s", exc)

    async def _known_memories(self, user_text: str, user_id: str | None) -> list[dict]:
        """Memories already saved and similar to the request (looking them up is not a "use" of them)."""
        search = self._long_term.search
        extra = {"mark_used": False} if "mark_used" in inspect.signature(search).parameters else {}
        return await search(user_text, top_k=10, min_similarity=0.4, user_id=user_id, **extra)

    async def _consolidate(self, conversation_id: str, user_text: str, assistant_text: str, user_id: str | None,
                           model: str, extra_options: dict, skip: set[str] | None = None, choice=None) -> list[dict]:
        from engine.llm.residency.residency import AuxChoice, PrefixNotUsable, side_chat

        try:
            known = await self._known_memories(user_text, user_id)
            persons_on = getattr(self._settings, "persons_rule", False)            # retired (memory.persons_rule)
            homes_on = getattr(self._settings, "home_place", True)
            prompt = EXTRACTION_PROMPT.format(
                today=today_line(date.today()), calendar=calendar(date.today()),
                known="\n".join(f"- {m['name']} [{m['type']}]: {m['description']}" for m in known) or "(none)",
                user=user_text[:3000],
                assistant=assistant_text[:3000],
                self_rule=SELF_RULE if getattr(self._settings, "self_statement_rule", False) else "",
                persons_rule=persons_rule() if persons_on else "",
                home_rule=HOME_RULE if homes_on and not persons_on else "",      # the persons rule holds it already
                plan_rule=PLAN_RULE if getattr(self._settings, "plan_dates", True) else "",
            )
            reply = await side_chat(self._client, choice or AuxChoice(model, extra_options, "standalone"), prompt,
                                    {"temperature": 0.1})
            if choice is not None and getattr(choice, "prefix", None) is not None and not re.search(r"\{.*\}", reply.get("content") or "",
                                                                                  re.DOTALL):
                raise PrefixNotUsable("no JSON in the answer")
            saved = []
            explicit = explicit_remember_request(user_text)
            corpus = None                            # the turn's tool results, read at the first fact (SR26-32)
            for item in parse_memories(reply.get("content") or "")[:MAX_FACTS_PER_EXCHANGE]:
                if str(item.get("type") or "").lower() in (skip or set()):
                    continue
                junk = junk_reason(item) if getattr(self._settings, "skip_junk", True) else ""
                if junk:
                    logger.info("Long-term memory: item %r not saved (%s)", str(item.get("name") or "")[:60], junk)
                    continue
                why_not = self_statement(item, user_text, assistant_text) if getattr(
                    self._settings, "skip_self_statements", True) else ""
                if why_not:                          # the assistant's own words: never a fact about the user
                    logger.info("Long-term memory: item %r not saved (%s)", str(item.get("name") or "")[:60], why_not)
                    continue
                why_not = answer_claim(item, user_text, assistant_text) if getattr(
                    self._settings, "skip_answer_claims", True) else ""
                if why_not:                          # its answer to the user's question: its claim, never a user's fact
                    logger.info("Long-term memory: item %r not saved (%s)", str(item.get("name") or "")[:60], why_not)
                    continue
                why_not = names_from_answer(item, user_text, assistant_text) if getattr(
                    self._settings, "skip_answer_names", True) else ""
                if why_not:                          # its question named it, the user did not: never a user's fact
                    logger.info("Long-term memory: item %r not saved (%s)", str(item.get("name") or "")[:60], why_not)
                    continue
                if getattr(self._settings, "skip_persons_as_relations", False):       # retired: off since 2026-12-07
                    why_not = persons_as_relations(item, user_text)
                    if why_not:                      # a profile's name: never someone of his life (person_memories)
                        logger.info("Long-term memory: item %r not saved (%s)", str(item.get("name") or "")[:60], why_not)
                        continue
                if homes_on:                         # "casa di X": X stays a person, never a place (home_place.py)
                    for owner, field in home_place(item, user_text):
                        logger.info("Long-term memory: %s's home kept a home in the %s, not a place", owner, field)
                for field in ("content", "description"):          # a weekday that contradicts its date (memory_dates)
                    item[field], changed = fix_weekdays(str(item.get(field) or ""), date.today())
                    for wrong, right in changed:
                        logger.info("Long-term memory: date %r corrected to %r (its weekday)", wrong, right)
                lost = dropped(item, user_text, date.today()) if getattr(self._settings, "plan_dates", True) else []
                if lost:                             # a plan keeps the dates its source gave (plan_dates)
                    item = restore(item, lost, user_text, date.today())
                    logger.info("Long-term memory: item %r had lost the dates of its message: %s written back",
                                str(item.get("name") or "")[:60], ", ".join(day.isoformat() for day in lost))
                if corpus is None:
                    from engine.memory.memory_origin import source_of, stored_turn_corpus
                    corpus = stored_turn_corpus(getattr(self._long_term, "database", None), conversation_id)
                # words of a tool result or a document of the turn, not the user's: "document", behind its gates
                document = bool(corpus) and bool(source_of(f"{item.get('description', '')}\n{item.get('content', '')}",
                                                           [user_text], corpus))
                if str(item.get("type") or "").lower() == "feedback" and not document:
                    from engine.memory.correction_learner import detect_correction, is_greeting, save_feedback
                    if is_greeting(user_text):                # a greeting passed on is nobody's rule, not even inferred
                        continue
                    signal = detect_correction(user_text)
                    if signal is None or signal.kind != "explicit":
                        self._propose_feedback(item, user_id, conversation_id)    # inferred: the user decides
                        continue
                    # Same merge rule as the correction learner: one memory per rule (embedding similarity)
                    learned = await save_feedback(self._long_term, item["description"], item["content"], user_id,
                                                  conversation_id, description=item["description"])   # a correction
                    saved.append(learned.memory)
                    continue
                memory_type = str(item.get("type") or "user").lower()
                why = (" ".join(str(item.get("why") or "").split())[:300] or why_from_content(str(item["content"]))
                       or (EXPLICIT_WHY if explicit else INFERRED_WHY))
                saved.append(await self._long_term.save(
                    content=item["content"], description=item["description"],
                    memory_type=item.get("type"), name=item.get("name"),
                    source_conversation_id=conversation_id, user_id=user_id,
                    # Inferred facts wait for the user's confirmation; asked-for ones are confirmed at once
                    why=why,
                    scope="project" if memory_type == "project" else "user",
                    confirmed=explicit,
                    actor=ACTOR_EXTRACTOR,
                    **({"origin": ORIGIN_DOCUMENT} if document else {}),
                ))
            if saved:
                logger.info("Long-term memory: %d memories saved/updated", len(saved))
            return saved
        except PrefixNotUsable:
            raise                                   # run_aux defers it to a standalone prompt
        except Exception as exc:
            logger.warning("Memory consolidation failed: %s", exc)
            return []
