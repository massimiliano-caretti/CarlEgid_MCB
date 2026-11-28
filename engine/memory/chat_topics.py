"""
Topics and one-line summary of every chat (shown as chips in the chat archive, and searched).

Computed in the BACKGROUND only, never on the path of a turn:
  - a periodic system job (engine/main.py) calls ChatTopics.refresh() when CarlEgid is idle;
  - only the chats changed since the last computation are processed (signature = last visible seq + count),
    a few per run (batched);
  - first the deterministic keyword fallback (TF-IDF of the chat against all the messages, through the FTS5
    vocabulary) is written at once for every changed chat, so chips exist even without any model;
  - then, while idle, the fast model (settings.ollama.title_model) upgrades them to model topics + summary;
    with a residency policy the model is used only if it does not evict the loaded one (otherwise the resident
    model, already in memory, writes them). A model failure keeps the keywords for that version of the chat.
"""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import math
import re
import unicodedata
from collections import Counter
from typing import Any

from engine.core.ids import utc_now_iso
from engine.llm.residency.side_calls import SideCallYielded
from engine.storage.database import Database

logger = logging.getLogger(__name__)

MAX_TOPICS = 5
KEYWORD_BATCH = 120             # changed chats that get keyword topics per run (cheap, no model)
MODEL_BATCH = 6                 # chats upgraded with the model per run
TRANSCRIPT_CHARS = 3500         # what the model reads of a chat
SUMMARY_CHARS = 140

SOURCE_MODEL = "model"
SOURCE_KEYWORDS = "keywords"    # deterministic fallback, waiting for the model
SOURCE_FALLBACK = "fallback"    # the model was tried on this version of the chat and failed: keywords are final

TOPICS_PROMPT = """Read this conversation and describe it for an index of past chats.
Reply ONLY with JSON: {{"topics": ["...", "..."], "summary": "..."}}
- topics: 2 to 5 short topics actually discussed (1-3 words each, most important first, no generic words like "chat" or "help")
- summary: ONE line (max 20 words) saying what the conversation was about and its outcome
Write in the language of the conversation.

TITLE: {title}
CONVERSATION:
{transcript}"""

# --------------------------------------------------------------------------- #
# Words: normalisation, tokens, stop words (the 9 interface languages)
# --------------------------------------------------------------------------- #

# frozen: is_stopword caches its answers
STOPWORDS = frozenset("""
a about above after again against all also am an and any are as at be because been before being below between both but by
can could did do does doing done down during each few for from further had has have having he her here hers him his how i if
in into is it its itself just me more most my no nor not now of off on once only or other our out over own same she should so
some such than that the their them then there these they this those through to too under until up very was we were what when
where which while who whom why will with would you your yours yes ok okay please thanks thank like get got make made use using
want need one two let lets see know think also still well much many way thing things something anything really sure
add put start try give take keep tell show answer question asked
il lo la i gli le un uno una di da del della dei delle degli dello al alla ai alle agli allo dal dalla dai dalle nel nella nei
nelle negli con su sul sulla sui per tra fra che chi cui non come dove quando perché perche quale quali questo questa questi
queste quello quella quelli quelle sono sei siamo siete era erano essere stato stata ho hai abbiamo avete hanno avere anche
ancora più piu meno molto poco tutto tutti tutta tutte mio mia miei mie tuo tua suo sua nostro vostro loro se ma però pero
oppure ed già gia qui qua così cosi fare fatto fai faccio può puo posso puoi vorrei voglio grazie ciao allora poi solo
le la les un une des du de et en au aux ce cet cette ces qui que quoi dont où ou mais donc car ni ne pas plus moins très tres
je tu il elle nous vous ils elles mon ma mes ton ta tes son sa ses notre votre leur leurs est sont être etre avoir ai as avons
avez ont fait faire pour par sur dans avec sans sous comme aussi bien tout tous toute toutes merci bonjour peut veux voudrais
el la los las un una unos unas de del al y o pero que qué en con por para sin sobre como cómo es son ser estar está están
fue era hay mi mis tu tus su sus nuestro este esta estos estas ese esa eso muy más mas menos también tambien todo todos
gracias hola puedo quiero puede hacer hecho
der die das den dem des ein eine einer einem einen und oder aber nicht kein keine ist sind war waren sein haben hat habe
ich du er sie es wir ihr mein meine dein deine sein seine mit von zu zum zur bei für fur auf aus nach über uber unter wie
was wer wo wann warum auch noch nur sehr mehr schon dann denn dass daß hier dort kann können konnen möchte mochte will
danke bitte hallo machen gemacht
o a os as um uma uns umas de do da dos das no na nos nas em com por para sem sobre como que é são ser estar está foi era
há meu minha seu sua nosso este esta isso muito mais menos também todo todos obrigado olá ola posso quero pode fazer feito
и в во не что он на я с со как а то все она так его но да ты к у же вы за бы по только ее мне было вот от меня еще нет о из
ему теперь когда даже ну вдруг ли если уже или ни быть был него до вас нибудь опять уж вам ведь там потом себя ничего ей
может они тут где есть надо ней для мы тебя их чем была сам чтоб без будто чего раз тоже себе под будет ж тогда кто этот
того потому этого какой совсем ним здесь этом один почти мой тем чтобы нее сейчас были куда зачем всех никогда можно при
спасибо привет это эта эти
chat conversation conversazione conversation conversación gespräch conversa разговор
""".split())

_WORD = re.compile(r"[^\W\d_][\w'’]*[^\W_]|[^\W\d_]", re.UNICODE)
_CJK = re.compile(r"[぀-ヿ㐀-鿿가-힯]+")
_CODE_FENCE = re.compile(r"```.*?(?:```|$)", re.DOTALL)
_URL = re.compile(r"https?://\S+")


@functools.lru_cache(maxsize=65536)     # a pure function of the word: the words of a chat repeat (~3x faster)
def fold(text: str) -> str:
    """Lowercase without accents: the same normalisation as the FTS5 tokenizer (remove_diacritics)."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


@functools.lru_cache(maxsize=65536)
def is_stopword(word: str) -> bool:
    lowered = word.lower()
    return lowered in STOPWORDS or fold(lowered) in STOPWORDS


def words(text: str) -> list[str]:
    """Words of a text (letters only; CJK runs become overlapping pairs of characters)."""
    tokens: list[str] = []
    for piece in _CJK.split(text):
        tokens += [w.strip("'’-") for w in _WORD.findall(piece)]
    for run in _CJK.findall(text):
        tokens += [run] if len(run) <= 2 else [run[i:i + 2] for i in range(len(run) - 1)]
    return [t for t in tokens if t]


def plain_text(text: str) -> str:
    """Prose of a message: code blocks and links removed (they make poor topics)."""
    return _URL.sub(" ", _CODE_FENCE.sub(" ", text or ""))


# --------------------------------------------------------------------------- #
# Deterministic fallback: TF-IDF keywords
# --------------------------------------------------------------------------- #

def _document_frequencies(database: Database, keys: list[str]) -> tuple[dict[str, int], int]:
    """How many indexed messages contain each word (FTS5 vocabulary) and how many messages there are."""
    if not keys or not getattr(database, "message_fts", False):
        return {}, 0
    try:
        total = database.query("SELECT COUNT(*) FROM messages_fts")[0][0]
        frequencies: dict[str, int] = {}
        for start in range(0, len(keys), 400):
            chunk = keys[start:start + 400]
            rows = database.query(f"SELECT term, doc FROM messages_fts_vocab WHERE term IN ({','.join('?' * len(chunk))})",
                                  tuple(chunk))
            frequencies.update({row["term"]: row["doc"] for row in rows})
        return frequencies, total
    except Exception as exc:                                  # vocabulary not available: plain term frequency
        logger.debug("FTS vocabulary not available: %s", exc)
        return {}, 0


def keyword_topics(database: Database, texts: list[str], limit: int = MAX_TOPICS) -> list[str]:
    """The words (and frequent pairs of words) that characterise these texts against all the messages."""
    counts: Counter = Counter()
    surfaces: dict[str, Counter] = {}
    pairs: Counter = Counter()
    for text in texts:
        previous = None
        for word in words(plain_text(text)):
            if len(word) < 3 and not _CJK.match(word) or is_stopword(word):
                previous = None
                continue
            key = fold(word)
            counts[key] += 1
            surfaces.setdefault(key, Counter())[word if not word.isupper() or len(word) <= 5 else word.lower()] += 1
            if previous:
                pairs[(previous, key)] += 1
            previous = key
    if not counts:
        return []
    frequencies, total = _document_frequencies(database, list(counts))

    def idf(key: str) -> float:
        return math.log((total + 1) / (frequencies.get(key, 0) + 1)) + 1 if total else 1.0

    def surface(key: str) -> str:
        return surfaces[key].most_common(1)[0][0]

    scored: list[tuple[float, str, set[str]]] = []
    for key, count in counts.items():
        scored.append(((1 + math.log(count)) * idf(key), surface(key), {key}))
    for (first, second), count in pairs.items():
        if count >= 2 and first != second:
            score = (1 + math.log(count)) * (idf(first) + idf(second)) / 2 * 1.6
            scored.append((score, f"{surface(first)} {surface(second)}", {first, second}))
    scored.sort(key=lambda item: (-item[0], item[1]))
    chosen: list[str] = []
    used: set[str] = set()
    for _, label, keys in scored:
        if keys & used:
            continue                                          # "docker compose" makes "docker" redundant
        chosen.append(label)
        used |= keys
        if len(chosen) >= limit:
            break
    return chosen


def fallback_summary(messages: list[dict[str, Any]]) -> str:
    """The first request of the chat, on one line."""
    first = next((m["content"] for m in messages if m["role"] == "user" and (m["content"] or "").strip()), "")
    line = " ".join(plain_text(first).split())
    return line if len(line) <= SUMMARY_CHARS else line[:SUMMARY_CHARS - 1].rsplit(" ", 1)[0] + "…"


# --------------------------------------------------------------------------- #
# Model topics
# --------------------------------------------------------------------------- #

def transcript_for(messages: list[dict[str, Any]], max_chars: int = TRANSCRIPT_CHARS) -> str:
    """The beginning and the end of the chat (what it was about and how it ended), within max_chars."""
    lines = [f"{'USER' if m['role'] == 'user' else 'ASSISTANT'}: {' '.join(plain_text(m['content']).split())[:600]}"
             for m in messages if (m["content"] or "").strip()]
    text = "\n".join(lines)
    if len(text) <= max_chars:
        return text
    head, tail = "\n".join(lines[:4])[:max_chars // 2], "\n".join(lines[-4:])[-max_chars // 2:]
    return f"{head}\n[...]\n{tail}"


def parse_topics_reply(raw: str) -> tuple[list[str], str] | None:
    """(topics, summary) from the model reply (JSON, possibly inside a code block or with chatter), None if unusable."""
    match = re.search(r"\{.*\}", raw or "", re.DOTALL)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return None
    topics = data.get("topics") if isinstance(data, dict) else None
    if not isinstance(topics, list):
        return None
    clean = []
    for topic in topics:
        if isinstance(topic, str):
            label = " ".join(topic.strip(" #.,;:\"'").split())[:40]
            if label and label.lower() not in {t.lower() for t in clean}:
                clean.append(label)
    summary = " ".join(str(data.get("summary") or "").split())[:SUMMARY_CHARS * 2]
    return (clean[:MAX_TOPICS], summary) if clean else None


# --------------------------------------------------------------------------- #
# Store + background refresh
# --------------------------------------------------------------------------- #

class ChatTopics:
    def __init__(self, database: Database, client, model: str):
        self._db = database
        self._client = client
        self._model = model
        self.residency = None             # ResidencyPolicy (set by the services); None = always the fast model

    # ------------------------------------------------------------------ reading
    def get_many(self, conversation_ids: list[str]) -> dict[str, dict[str, Any]]:
        found: dict[str, dict[str, Any]] = {}
        for start in range(0, len(conversation_ids), 500):
            chunk = conversation_ids[start:start + 500]
            rows = self._db.query(f"SELECT * FROM chat_topics WHERE conversation_id IN ({','.join('?' * len(chunk))})",
                                  tuple(chunk))
            for row in rows:
                try:
                    topics = json.loads(row["topics"])
                except ValueError:
                    topics = []
                found[row["conversation_id"]] = {"topics": topics, "summary": row["summary"], "source": row["source"],
                                                 "signature": row["signature"]}
        return found

    # ------------------------------------------------------------------ what changed
    def stale(self, limit: int, include_upgrades: bool = True) -> list[dict[str, Any]]:
        """Chats whose topics are missing or older than their messages (and, optionally, those waiting for the model)."""
        upgrade = f"OR t.source = '{SOURCE_KEYWORDS}'" if include_upgrades else ""
        rows = self._db.query(
            f"""SELECT s.id, s.signature, t.signature AS done, t.source FROM (
                    SELECT c.id, c.updated_at, MAX(m.seq) || ':' || COUNT(m.seq) AS signature
                    FROM conversations c JOIN messages m ON m.conversation_id = c.id
                    WHERE c.temporary = 0 AND m.hidden = 0 AND m.role IN ('user', 'assistant')
                    GROUP BY c.id) s
                LEFT JOIN chat_topics t ON t.conversation_id = s.id
                WHERE t.signature IS NULL OR t.signature != s.signature {upgrade}
                ORDER BY s.updated_at DESC LIMIT ?""", (limit,))
        return [dict(row) for row in rows]

    def _messages(self, conversation_id: str) -> list[dict[str, Any]]:
        rows = self._db.query("""SELECT role, content FROM messages WHERE conversation_id = ? AND hidden = 0
                                 AND role IN ('user', 'assistant') AND content != '' ORDER BY seq""", (conversation_id,))
        return [dict(row) for row in rows]

    def _save(self, conversation_id: str, topics: list[str], summary: str, source: str, signature: str) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                """INSERT INTO chat_topics (conversation_id, topics, summary, source, signature, computed_at)
                   SELECT ?, ?, ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM conversations WHERE id = ?)
                   ON CONFLICT(conversation_id) DO UPDATE SET topics = excluded.topics, summary = excluded.summary,
                       source = excluded.source, signature = excluded.signature, computed_at = excluded.computed_at""",
                (conversation_id, json.dumps(topics, ensure_ascii=False), summary, source, signature, utc_now_iso(),
                 conversation_id))

    # ------------------------------------------------------------------ computing
    def compute_keywords(self, conversation_id: str, signature: str) -> dict[str, Any]:
        """Deterministic topics (no model): written at once, upgraded later by the model."""
        messages = self._messages(conversation_id)
        title = self._db.query("SELECT title FROM conversations WHERE id = ?", (conversation_id,))
        texts = [m["content"] for m in messages] + ([title[0]["title"]] if title else [])
        topics, summary = keyword_topics(self._db, texts), fallback_summary(messages)
        self._save(conversation_id, topics, summary, SOURCE_KEYWORDS, signature)
        return {"topics": topics, "summary": summary}

    async def _compute_with_model(self, conversation_id: str, signature: str, model: str, options: dict) -> bool:
        messages = await asyncio.to_thread(self._messages, conversation_id)
        if not messages:
            return False
        titles = await asyncio.to_thread(self._db.query, "SELECT title FROM conversations WHERE id = ?",
                                         (conversation_id,))
        title = (titles or [{"title": ""}])[0]["title"]
        reply = await self._client.chat(
            model, [{"role": "user", "content": TOPICS_PROMPT.format(title=title, transcript=transcript_for(messages))}],
            think=False, options={**(options or {}), "temperature": 0.2, "num_predict": 200})
        parsed = parse_topics_reply(reply.get("content") or "")
        if not parsed:
            # This version of the chat keeps its keywords (no retry until the chat changes)
            with self._db.transaction() as conn:
                conn.execute("UPDATE chat_topics SET source = ? WHERE conversation_id = ? AND signature = ?",
                             (SOURCE_FALLBACK, conversation_id, signature))
            return False
        topics, summary = parsed
        self._save(conversation_id, topics, summary or fallback_summary(messages), SOURCE_MODEL, signature)
        return True

    def _busy(self) -> bool:
        return self.residency is not None and self.residency.turn_active

    async def refresh(self, keyword_batch: int = KEYWORD_BATCH, model_batch: int = MODEL_BATCH,
                      use_model: bool = True) -> dict[str, int]:
        """One background run in every chat space (storage.chat_spaces; one without the router)."""
        from engine.storage import space_routing
        from engine.storage.chat_spaces import chat_space

        if not space_routing.routed(self._db):
            return await self._refresh_here(keyword_batch, model_batch, use_model)
        done = {"keywords": 0, "model": 0}
        for space in self._db.spaces():
            with chat_space(space):
                found = await self._refresh_here(keyword_batch, model_batch, use_model)
            done = {key: done[key] + found.get(key, 0) for key in done}
        return done

    async def _refresh_here(self, keyword_batch: int, model_batch: int, use_model: bool) -> dict[str, int]:
        """One background run: keywords for the changed chats, then (idle, residency permitting) model topics."""
        done = {"keywords": 0, "model": 0}
        # In a thread: 22 of the 237 latest stalls stood here, on the loop (the database's lock makes each query safe)
        for row in await asyncio.to_thread(self.stale, keyword_batch, include_upgrades=False):
            if self._busy():
                return done
            await asyncio.to_thread(self.compute_keywords, row["id"], row["signature"])
            done["keywords"] += 1
        if not use_model or not self._model or model_batch <= 0:
            return done
        pending = await asyncio.to_thread(self.stale, model_batch)      # waiting for the model (keywords written above)
        if not pending:
            return done
        choice_model, options = self._model, {}
        if self.residency is not None:
            if not self.residency.is_idle():
                return done
            from engine.llm.residency.residency import USE_RESIDENT
            choice = await self.residency.choose(self._model, USE_RESIDENT)
            holds = getattr(self.residency, "holds_chat_cache", None)
            if not choice.runnable or (holds is not None and holds(choice.model)):
                return done                                 # D86: never over an active chat's cached prompt
            choice_model, options = choice.model, choice.options
        for row in pending:
            if self._busy():
                break                                       # a turn started: the model is needed there
            if row.get("done") != row["signature"]:
                await asyncio.to_thread(self.compute_keywords, row["id"], row["signature"])
            try:
                compute = self._compute_with_model(row["id"], row["signature"], choice_model, options)
                calls = getattr(self.residency, "side_calls", None)
                if await (calls.run(choice_model, lambda: compute) if calls is not None else compute):
                    done["model"] += 1
            except SideCallYielded:
                break                                       # a turn came in: the row stays stale, retried later
            except Exception as exc:                        # Ollama not reachable: the keywords stay, retried later
                logger.info("Chat topics with the model not computed: %s", exc)
                break
        return done
