"""
Chat archive: an index of the user's chats (by creation date) with a hybrid search.

search_archive() answers GET /api/conversations/archive. One query box understands:
  - dates in natural language, in the 9 interface languages ("ieri", "last week", "a marzo", "5 ottobre", "2025"):
    they become a period filter and leave the text query (engine/memory/archive_dates.py); explicit from/to win;
  - words, ranked by where they are found:
      title (strongest)  >  topics/summary  ~  message text (SQLite FTS5, LIKE without it)  >  meaning (embeddings
      of the exchanges, conversation_recall.py; skipped when the embedding model would evict the loaded one).
Filters: project, has code/files/images, pinned, archived. Visibility follows list_conversations: the user's own
chats, plus every chat of a project shared with them when that project is chosen.
Every result carries its topics and one-line summary (engine/memory/chat_topics.py) and the matching passages
(snippet + highlight ranges, in code points) to open the chat at the right message.
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
from array import array
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo

import numpy as np

from engine.storage import space_routing
from engine.storage.chat_spaces import chat_space
from engine.core.service_views import ChatContext, ChatMemory, ConversationStorage
from engine.llm.backends import embedding_prompts
from engine.memory.archive_dates import parse_date_query
from engine.memory.chat_topics import fold, is_stopword, words

logger = logging.getLogger(__name__)

TITLE_WEIGHT = 10.0            # every query word in the title (the strongest signal)
TITLE_PHRASE_BONUS = 3.0       # the whole query, as typed, inside the title
TOPIC_WEIGHT = 3.0
SUMMARY_WEIGHT = 1.0
CONTENT_WEIGHT = 4.0           # message text (coverage of the query words, plus a little for many hits)
SEMANTIC_WEIGHT = 2.0          # meaning only: always below a full text match
SEMANTIC_MIN = 0.5             # cosine below which an exchange is not "about" the query
SEMANTIC_MARGIN = 0.15         # ...nor when far below the best one
SEMANTIC_TIMEOUT_S = 8.0
MAX_TEXT_HITS = 4000
MATCHES_PER_CHAT = 3
SNIPPET_CHARS = 180
DEFAULT_LIMIT = 50
MAX_LIMIT = 200
HAS_FILTERS = ("code", "files", "images")
SORTS = ("created", "activity", "relevance")
_CJK = re.compile(r"[぀-ヿ㐀-鿿가-힯]")


# --------------------------------------------------------------------------- #
# Query: dates, words, filters
# --------------------------------------------------------------------------- #

def _now(tz: str | None) -> datetime:
    if tz:
        try:
            return datetime.now(ZoneInfo(tz))
        except Exception as exc:
            logger.debug("Time zone %r not usable, using the local one: %s", tz, exc)
    return datetime.now().astimezone()


def _utc(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


def _explicit_bound(value: str | None, now: datetime, end: bool) -> datetime | None:
    """'2026-10-06' = that whole local day (inclusive for `to`); a full ISO date-time is taken as it is."""
    if not value:
        return None
    def local(naive: datetime) -> datetime:
        # A zone gives each date its own offset; the system fallback (fixed offset of today) would be an hour
        # off across a daylight saving change: astimezone() of a naive time uses the offset of that date
        return naive.replace(tzinfo=now.tzinfo) if isinstance(now.tzinfo, ZoneInfo) else naive.astimezone()
    try:
        if len(value) <= 10:
            day = datetime.fromisoformat(value)
            return local(day + timedelta(days=1)) if end else local(day)
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return moment if moment.tzinfo else local(moment)
    except ValueError:
        return None


def query_terms(text: str) -> list[str]:
    """Folded words of the query; stop words are dropped unless the query has nothing else."""
    found = [fold(w) for w in words(text)]
    found = [w for w in found if len(w) >= 2 or _CJK.match(w)]
    meaningful = [w for w in found if not is_stopword(w)]
    unique: list[str] = []
    for word in meaningful or found:
        if word not in unique:
            unique.append(word)
    return unique[:12]


def _fts_query(terms: list[str]) -> str:
    return " OR ".join('"' + t.replace('"', '""') + '"*' for t in terms)


# --------------------------------------------------------------------------- #
# Snippets with highlight ranges
# --------------------------------------------------------------------------- #

def _folded_with_map(text: str) -> tuple[str, list[int]]:
    """Folded text and, for every folded character, the index of the original character it comes from."""
    out: list[str] = []
    positions: list[int] = []
    for index, char in enumerate(text):
        folded = fold(char)
        out.append(folded)
        positions += [index] * len(folded)
    return "".join(out), positions


def _clean(text: str) -> str:
    text = re.sub(r"```\w*", " ", text)
    text = re.sub(r"[*_#>`|]+", " ", text)
    return " ".join(text.split())


def term_ranges(text: str, terms: list[str]) -> list[list[int]]:
    """[start, end) of every word of `text` that starts with a query term (accent and case insensitive)."""
    if not terms:
        return []
    folded, positions = _folded_with_map(text)
    ranges = []
    for term in terms:
        boundary = "" if _CJK.match(term) else r"(?<!\w)"
        for match in re.finditer(boundary + re.escape(term) + (r"" if _CJK.match(term) else r"\w*"), folded):
            if match.end() > match.start():
                ranges.append([positions[match.start()], positions[match.end() - 1] + 1])
    ranges.sort()
    merged: list[list[int]] = []
    for start, end in ranges:
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def make_snippet(content: str, terms: list[str], width: int = SNIPPET_CHARS) -> dict[str, Any]:
    """A short passage around the first hit, with the ranges of the hits in it (code points)."""
    raw = content or ""
    first = term_ranges(raw[:20000], terms)
    center = first[0][0] if first else 0
    window = raw[max(0, center - width): center + width * 2]
    text = _clean(window)
    hits = term_ranges(text, terms)
    start = max(0, (hits[0][0] if hits else 0) - width // 3)
    if start:
        space = text.find(" ", start)
        start = space + 1 if 0 <= space < (hits[0][0] if hits else len(text)) else start
    end = min(len(text), start + width)
    if end < len(text):
        space = text.rfind(" ", start, end)
        end = space if space > start + width // 2 else end
    snippet = text[start:end]
    prefix = "…" if start > 0 or center - width > 0 else ""
    suffix = "…" if end < len(text) or center + width * 2 < len(raw) else ""
    shift = len(prefix) - start
    ranges = [[s + shift, min(e, end) + shift] for s, e in hits if s >= start and s < end]
    return {"snippet": prefix + snippet + suffix, "highlights": ranges}


# --------------------------------------------------------------------------- #
# Candidates (visibility + filters)
# --------------------------------------------------------------------------- #

def _candidates(services: ConversationStorage, user_id: str | None, project: str | None, has: list[str], pinned: bool | None,
                archived: bool | None, start: datetime | None, end: datetime | None) -> list[dict[str, Any]]:
    clauses = ["c.temporary = 0", "EXISTS (SELECT 1 FROM messages m0 WHERE m0.conversation_id = c.id AND m0.hidden = 0)"]
    params: list[Any] = []
    if project == "none":
        clauses += ["c.project_id IS NULL", "c.user_id IS ?"]
        params.append(user_id)
    elif project:
        record = services.projects.get(project)
        if not services.projects.can_use(record, user_id):
            return []
        clauses.append("c.project_id = ?")
        params.append(project)
        shared = record["user_id"] != user_id or bool(services.projects.members(project))
        if not shared:
            clauses.append("c.user_id IS ?")
            params.append(user_id)
    else:
        clauses.append("c.user_id IS ?")
        params.append(user_id)
    if pinned is not None:
        clauses.append("c.pinned = ?")
        params.append(int(pinned))
    if archived is not None:
        clauses.append("c.archived = ?")
        params.append(int(archived))
    if "code" in has:
        clauses.append("""(c.code_folder IS NOT NULL OR EXISTS (SELECT 1 FROM messages mc WHERE mc.conversation_id = c.id
                           AND mc.hidden = 0 AND mc.role = 'assistant' AND mc.content LIKE '%```%'))""")
    if "files" in has:
        clauses.append("EXISTS (SELECT 1 FROM files f WHERE f.conversation_id = c.id AND COALESCE(f.kind, '') != 'image')")
    if "images" in has:
        clauses.append("EXISTS (SELECT 1 FROM files fi WHERE fi.conversation_id = c.id AND fi.kind = 'image')")
    if start or end:
        low, high = _utc(start) if start else "", _utc(end) if end else "9999"
        # in the period: created then, or worked on then (a message written in the period)
        clauses.append("""((c.created_at >= ? AND c.created_at < ?) OR EXISTS (SELECT 1 FROM messages md
                            WHERE md.conversation_id = c.id AND md.hidden = 0 AND md.created_at >= ? AND md.created_at < ?))""")
        params += [low, high, low, high]
    rows = services.database.query(
        f"""SELECT c.id, c.title, c.created_at, c.updated_at, c.project_id, c.pinned, c.archived, c.user_id
            FROM conversations c WHERE {' AND '.join(clauses)}""", tuple(params))
    return [dict(row) for row in rows]


# --------------------------------------------------------------------------- #
# Text and meaning hits
# --------------------------------------------------------------------------- #

def _text_hits(services: ConversationStorage, ids_json: str, terms: list[str]) -> list[dict[str, Any]]:
    database = services.database
    base = """SELECT m.seq, m.id, m.conversation_id, m.role, m.content {rank} FROM {source}
              WHERE m.hidden = 0 AND m.role IN ('user', 'assistant')
                AND m.conversation_id IN (SELECT value FROM json_each(?)) AND {condition}
              ORDER BY {order} LIMIT ?"""
    full_text = bool(getattr(database, "message_fts", False))
    # FTS5 (unicode61) does not split CJK text into words: those terms, and everything without FTS5, use LIKE
    fts_terms = [t for t in terms if not _CJK.search(t)] if full_text else []
    like_terms = [t for t in terms if _CJK.search(t)] if full_text else list(terms)
    hits: dict[int, dict[str, Any]] = {}
    if fts_terms:
        try:
            rows = database.query(base.format(rank=", bm25(messages_fts) AS rank",
                                              source="messages_fts JOIN messages m ON m.seq = messages_fts.rowid",
                                              condition="messages_fts MATCH ?", order="rank"),
                                  (ids_json, _fts_query(fts_terms), MAX_TEXT_HITS))
            hits.update({row["seq"]: {**dict(row), "rank": -float(row["rank"])} for row in rows})
        except Exception as exc:                       # FTS problem: LIKE for every term
            logger.debug("FTS search failed (%s): falling back to LIKE", exc)
            like_terms = list(terms)
    if like_terms:
        condition = "(" + " OR ".join("m.content LIKE ?" for _ in like_terms) + ")"
        rows = database.query(base.format(rank="", source="messages m", condition=condition, order="m.seq DESC"),
                              (ids_json, *[f"%{t}%" for t in like_terms], MAX_TEXT_HITS))
        for row in rows:
            hits.setdefault(row["seq"], {**dict(row), "rank": 1.0})
    return list(hits.values())


async def _meaning_hits(services: ChatContext, ids_json: str, text: str) -> tuple[list[dict[str, Any]], str]:
    """Exchanges close in meaning to the query: ([{conversation_id, seq, id, content, cosine}], status)."""
    recall = getattr(services, "recall", None)
    if recall is None or len(text.strip()) < 3:
        return [], "off"
    database = services.database
    rows = database.query(
        """SELECT e.conversation_id, e.embedding, m.seq, m.id, m.content FROM conversation_exchanges e
           JOIN messages m ON m.conversation_id = e.conversation_id AND m.seq = e.user_seq AND m.hidden = 0
           WHERE e.conversation_id IN (SELECT value FROM json_each(?))""", (ids_json,))
    if not rows:
        return [], "empty"
    model = services.settings.memory.embedding_model
    residency = getattr(services, "residency", None)
    try:
        if residency is not None and not await residency.fits_alongside(model):
            return [], "skipped"                      # the embedding model would evict the loaded one
        query = embedding_prompts.query_text(model, text[:2000])
        vectors = await asyncio.wait_for(services.ollama.embed(model, [query]), SEMANTIC_TIMEOUT_S)
    except Exception as exc:
        logger.info("Archive search without meaning: %s", exc)
        return [], "unavailable"
    if not vectors:
        return [], "unavailable"
    query = np.array(vectors[0], dtype=np.float32)
    query /= np.linalg.norm(query) + 1e-9
    stored = [np.frombuffer(row["embedding"], dtype=np.float32) for row in rows]
    usable = [i for i, vector in enumerate(stored) if vector.shape == query.shape]
    if not usable:
        return [], "unavailable"                      # vectors of another embedding model (migration pending)
    matrix = np.array([stored[i] for i in usable])
    matrix /= np.linalg.norm(matrix, axis=1, keepdims=True) + 1e-9
    scores = matrix @ query
    best = float(scores.max())
    threshold = max(SEMANTIC_MIN, best - SEMANTIC_MARGIN)
    hits = [{**{k: rows[usable[i]][k] for k in ("conversation_id", "seq", "id", "content")}, "cosine": float(scores[i])}
            for i in range(len(usable)) if scores[i] >= threshold]
    return hits, "used"


# --------------------------------------------------------------------------- #
# Search
# --------------------------------------------------------------------------- #

def _coverage(text: str, terms: list[str]) -> float:
    if not terms or not text:
        return 0.0
    folded = fold(text)
    found = sum(1 for t in terms if (t in folded if _CJK.match(t) else re.search(r"(?<!\w)" + re.escape(t), folded)))
    return found / len(terms)


async def _scored(services: ChatContext, user_id, project, has_list, pinned, archived, start, end, text: str,
                  terms: list[str]):
    """The candidate chats of the current space scored by the query: (results, hits, meaning hits, semantic)."""
    candidates = _candidates(services, user_id, project, has_list, pinned, archived, start, end)
    by_id = {c["id"]: c for c in candidates}
    topics = services.chat_topics.get_many(list(by_id)) if terms and getattr(services, "chat_topics", None) else {}
    hits_by_chat: dict[str, list[dict[str, Any]]] = {}
    meaning_by_chat: dict[str, list[dict[str, Any]]] = {}
    semantic = "off"
    if terms and candidates:
        import json
        ids_json = json.dumps(list(by_id))
        for hit in _text_hits(services, ids_json, terms):
            hits_by_chat.setdefault(hit["conversation_id"], []).append(hit)
        meaning, semantic = await _meaning_hits(services, ids_json, text)
        for hit in meaning:
            meaning_by_chat.setdefault(hit["conversation_id"], []).append(hit)
        phrase = " ".join(fold(text).split())
        results = []
        for chat in candidates:
            title_score = TITLE_WEIGHT * _coverage(chat["title"], terms)
            if title_score and len(terms) > 1 and phrase and phrase in " ".join(fold(chat["title"]).split()):
                title_score += TITLE_PHRASE_BONUS
            info = topics.get(chat["id"]) or {}
            topic_score = (TOPIC_WEIGHT * _coverage(" · ".join(info.get("topics") or []), terms)
                           + SUMMARY_WEIGHT * _coverage(info.get("summary") or "", terms))
            text_hits = hits_by_chat.get(chat["id"], [])
            content_score = 0.0
            if text_hits:
                coverage = _coverage(" ".join(h["content"][:20000] for h in text_hits[:50]), terms)
                content_score = CONTENT_WEIGHT * (0.75 * coverage + 0.25 * min(1.0, math.log1p(len(text_hits)) / math.log(10)))
            meaning = meaning_by_chat.get(chat["id"], [])
            semantic_score = 0.0
            if meaning:
                best = max(h["cosine"] for h in meaning)
                semantic_score = SEMANTIC_WEIGHT * min(1.0, max(0.0, (best - SEMANTIC_MIN) / (1 - SEMANTIC_MIN)) + 0.25)
            score = title_score + topic_score + content_score + semantic_score
            if score > 0:
                results.append({**chat, "score": round(score, 3),
                                "score_parts": {"title": round(title_score, 3), "topics": round(topic_score, 3),
                                                "content": round(content_score, 3), "meaning": round(semantic_score, 3)}})
    else:
        results = candidates
    return results, hits_by_chat, meaning_by_chat, semantic


def _spaces(services: ConversationStorage) -> list:
    database = getattr(services, "database", None)
    return database.spaces() if space_routing.routed(database) else [None]


def _in(space):
    return chat_space(space) if space is not None else nullcontext()


def _enrich_each(services: ChatMemory, user_id, page, terms, hits_by_chat, meaning_by_chat, space_of) -> list[dict[str, Any]]:
    """_enrich of each space's chats in its own space, in the page's order."""
    if len(set(space_of.get(row["id"]) for row in page)) <= 1:
        with _in(space_of.get(page[0]["id"]) if page else None):
            return _enrich(services, user_id, page, terms, hits_by_chat, meaning_by_chat)
    items = {}
    for space in dict.fromkeys(space_of.get(row["id"]) for row in page):
        with _in(space):
            mine = [row for row in page if space_of.get(row["id"]) == space]
            items.update((item["id"], item) for item in _enrich(services, user_id, mine, terms, hits_by_chat,
                                                                 meaning_by_chat))
    return [items[row["id"]] for row in page]


async def search_archive(services: ChatContext, user_id: str | None, *, q: str = "", date_from: str | None = None,
                         date_to: str | None = None, project: str | None = None, has: str | list[str] | None = None,
                         pinned: bool | None = None, archived: bool | None = None, sort: str | None = None,
                         limit: int = DEFAULT_LIMIT, offset: int = 0, tz: str | None = None,
                         language: str | None = None, keep: Callable[[Any, list], list] | None = None) -> dict[str, Any]:
    now = _now(tz)
    dates = parse_date_query(q or "", now, language)
    start, end = dates.start, dates.end
    explicit_start, explicit_end = _explicit_bound(date_from, now, False), _explicit_bound(date_to, now, True)
    if explicit_start or explicit_end:
        start, end = explicit_start, explicit_end          # explicit from/to win over a date written in the query
    text = dates.text
    terms = query_terms(text)
    has_list = [h for h in (has.split(",") if isinstance(has, str) else (has or [])) if h in HAS_FILTERS]
    limit = max(1, min(int(limit or DEFAULT_LIMIT), MAX_LIMIT))
    offset = max(0, int(offset or 0))
    sort = sort if sort in SORTS else ("relevance" if terms else "created")

    results, hits_by_chat, meaning_by_chat, semantic, space_of = [], {}, {}, "off", {}
    for space in _spaces(services):                   # every chat space (storage.chat_spaces); one without the router
        with _in(space):
            found, hits, meaning, used = await _scored(services, user_id, project, has_list, pinned, archived, start,
                                                       end, text, terms)
        if keep is not None:                          # one side's chats only (CHS-1: interlocutors.keeps_side)
            found = keep(space, found)
        results += found
        hits_by_chat.update(hits)
        meaning_by_chat.update(meaning)
        semantic = used if semantic == "off" else semantic
        space_of.update((chat["id"], space) for chat in found)

    if sort == "relevance" and terms:
        results.sort(key=lambda r: (r.get("score", 0), r["updated_at"]), reverse=True)
    elif sort == "activity":
        results.sort(key=lambda r: r["updated_at"], reverse=True)
    else:
        results.sort(key=lambda r: r["created_at"], reverse=True)
    total = len(results)
    page = results[offset:offset + limit]
    items = _enrich_each(services, user_id, page, terms, hits_by_chat, meaning_by_chat, space_of)
    return {
        "items": items, "total": total, "offset": offset, "limit": limit, "sort": sort,
        "query": {"text": text, "terms": terms, "date_phrase": dates.phrase,
                  "from": _utc(start) if start else None, "to": _utc(end) if end else None},
        "semantic": semantic, "full_text": bool(getattr(services.database, "message_fts", False)),
    }


def _enrich(services: ChatMemory, user_id, page, terms, hits_by_chat, meaning_by_chat) -> list[dict[str, Any]]:
    database = services.database
    ids = [r["id"] for r in page]
    counts: dict[str, int] = {}
    if ids:
        rows = database.query(
            f"""SELECT conversation_id, COUNT(*) AS n FROM messages WHERE conversation_id IN ({','.join('?' * len(ids))})
                AND hidden = 0 AND role IN ('user', 'assistant') GROUP BY conversation_id""", tuple(ids))
        counts = {row["conversation_id"]: row["n"] for row in rows}
    topics_store = getattr(services, "chat_topics", None)
    topics = topics_store.get_many(ids) if topics_store else {}
    if topics_store:
        # Chats never described yet: deterministic keywords at once (cheap; the model upgrades them when idle)
        missing = [r["id"] for r in page if r["id"] not in topics][:8]
        if missing:
            for row in topics_store.stale(200, include_upgrades=False):
                if row["id"] in missing:
                    topics[row["id"]] = topics_store.compute_keywords(row["id"], row["signature"])
    project_names: dict[str, str] = {}
    owner_names: dict[str | None, str] = {}
    items = []
    for row in page:
        project = None
        if row["project_id"]:
            if row["project_id"] not in project_names:
                record = services.projects.get(row["project_id"])
                project_names[row["project_id"]] = record["name"] if record else ""
            project = {"id": row["project_id"], "name": project_names[row["project_id"]]}
        info = topics.get(row["id"]) or {}
        text_hits = sorted(hits_by_chat.get(row["id"], []), key=lambda h: -h["rank"])
        matches = []
        for hit in text_hits[:MATCHES_PER_CHAT]:
            matches.append({"seq": hit["seq"], "message_id": hit["id"], "role": hit["role"], "kind": "text",
                            "score": round(hit["rank"], 3), **make_snippet(hit["content"], terms)})
        seen = {m["seq"] for m in matches}
        for hit in sorted(meaning_by_chat.get(row["id"], []), key=lambda h: -h["cosine"]):
            if len(matches) >= MATCHES_PER_CHAT + 1 or hit["seq"] in seen:
                continue
            matches.append({"seq": hit["seq"], "message_id": hit["id"], "role": "user", "kind": "meaning",
                            "score": round(hit["cosine"], 3), **make_snippet(hit["content"], terms)})
            seen.add(hit["seq"])
        item = {
            "id": row["id"], "title": row["title"], "created_at": row["created_at"], "updated_at": row["updated_at"],
            "project": project, "pinned": bool(row["pinned"]), "archived": bool(row["archived"]),
            "message_count": counts.get(row["id"], 0), "topics": info.get("topics") or [], "summary": info.get("summary") or "",
            "matches": matches, "match_count": len(hits_by_chat.get(row["id"], [])) + (0 if hits_by_chat.get(row["id"]) else
                                                                                       len(meaning_by_chat.get(row["id"], []))),
        }
        if "score" in row:
            item["score"], item["score_parts"] = row["score"], row["score_parts"]
        if row["user_id"] != user_id:                 # chat of another member of a shared project: read only
            if row["user_id"] not in owner_names:
                owner = services.users.get(row["user_id"]) if row["user_id"] else None
                owner_names[row["user_id"]] = owner["display_name"] if owner else ""
            item["read_only"], item["owner_name"] = True, owner_names[row["user_id"]]
        items.append(item)
    return items


def vector_bytes(vector: list[float]) -> bytes:
    """Embedding as stored in conversation_exchanges (used by the tests)."""
    return array("f", vector).tobytes()
