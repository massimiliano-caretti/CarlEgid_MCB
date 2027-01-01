"""
Chat archive: index + hybrid search of the chats (engine/memory/chat_archive.py), natural-language dates
(archive_dates.py), topics and summaries computed in the background (chat_topics.py), named new chats.

  - date parsing table in several languages relative to a fixed "now";
  - the FTS5 index follows every write path (add, edit/branch, answer versions, delete, cascade, raw UPDATE);
  - ranking sanity: title > text > meaning; isolation between users and shared projects;
  - topics: deterministic keyword fallback, model topics, no retry storm, only changed chats recomputed;
  - a name given at creation is never replaced by the automatic title;
  - API shapes (GET /api/conversations/archive is not shadowed by /{conversation_id});
  - MULTI-TURN chat through the real chat runner: the archive finds it by topic, word and date, then a new turn works.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from engine.memory.archive_dates import parse_date_query
from engine.memory.chat_archive import make_snippet, query_terms, search_archive, term_ranges, vector_bytes
from engine.memory.chat_topics import SOURCE_FALLBACK, SOURCE_KEYWORDS, SOURCE_MODEL, keyword_topics, parse_topics_reply

ROME = ZoneInfo("Europe/Rome")
NOW = datetime(2026, 10, 6, 15, 30, tzinfo=ROME)          # a Tuesday


def search(services, user_id=None, **kwargs):
    return asyncio.run(search_archive(services, user_id, **kwargs))


def fts_rows(services, conversation_id):
    return {row[0] for row in services.database.query(
        "SELECT f.rowid FROM messages_fts f JOIN messages m ON m.seq = f.rowid WHERE m.conversation_id = ?", (conversation_id,))}


@pytest.fixture()
def offline(services):
    """No Ollama: no residency probes, no embeddings unless a test provides them."""
    services.residency = None
    services.title_generator.residency = None
    services.chat_topics.residency = None

    async def no_embeddings(model, texts):
        raise RuntimeError("no embedding model in the tests")

    services.ollama.embed = no_embeddings
    return services


# --------------------------------------------------------------------------- #
# Dates
# --------------------------------------------------------------------------- #

DATE_CASES = [
    # query, language, expected start (local date), expected end (exclusive), remaining text
    ("ieri", "it", "2026-10-05", "2026-10-06", ""),
    ("chat di ieri su python", "it", "2026-10-05", "2026-10-06", "chat su python"),
    ("settimana scorsa", "it", "2026-09-28", "2026-10-05", ""),
    ("docker la settimana scorsa", "it", "2026-09-28", "2026-10-05", "docker"),
    ("a marzo", "it", "2026-03-01", "2026-04-01", ""),
    ("5 ottobre", "it", "2026-10-05", "2026-10-06", ""),
    ("10 ottobre", "it", "2025-10-10", "2025-10-11", ""),                 # never in the future
    ("dicembre", "it", "2025-12-01", "2026-01-01", ""),
    ("l'altro ieri", "it", "2026-10-04", "2026-10-05", ""),
    ("ultimi 7 giorni", "it", "2026-09-30", "2026-10-07", ""),
    ("2025", None, "2025-01-01", "2026-01-01", ""),
    ("ricetta marzo 2025", "it", "2025-03-01", "2025-04-01", "ricetta"),
    ("yesterday", "en", "2026-10-05", "2026-10-06", ""),
    ("last week", "en", "2026-09-28", "2026-10-05", ""),
    ("in March", "en", "2026-03-01", "2026-04-01", ""),
    ("October 5", "en", "2026-10-05", "2026-10-06", ""),
    ("3 days ago", "en", "2026-10-03", "2026-10-04", ""),
    ("this month invoices", "en", "2026-10-01", "2026-11-01", "invoices"),
    ("letzte Woche", "de", "2026-09-28", "2026-10-05", ""),
    ("gestern", "de", "2026-10-05", "2026-10-06", ""),
    ("im Mai", "de", "2026-05-01", "2026-06-01", ""),
    ("5. Oktober 2025", "de", "2025-10-05", "2025-10-06", ""),
    ("vor 2 Wochen", "de", "2026-09-21", "2026-09-28", ""),
    ("hier", "fr", "2026-10-05", "2026-10-06", ""),
    ("la semaine dernière", "fr", "2026-09-28", "2026-10-05", ""),
    ("en mars", "fr", "2026-03-01", "2026-04-01", ""),
    ("il y a 3 jours", "fr", "2026-10-03", "2026-10-04", ""),
    ("ayer", "es", "2026-10-05", "2026-10-06", ""),
    ("la semana pasada", "es", "2026-09-28", "2026-10-05", ""),
    ("5 de octubre", "es", "2026-10-05", "2026-10-06", ""),
    ("el mes pasado", "es", "2026-09-01", "2026-10-01", ""),
    ("ontem", "pt", "2026-10-05", "2026-10-06", ""),
    ("вчера", "ru", "2026-10-05", "2026-10-06", ""),
    ("в марте", "ru", "2026-03-01", "2026-04-01", ""),
    ("昨天", "zh", "2026-10-05", "2026-10-06", ""),
    ("10月5日", "ja", "2026-10-05", "2026-10-06", ""),
    ("2025-03-14", None, "2025-03-14", "2025-03-15", ""),
]


@pytest.mark.parametrize("query, language, start, end, rest", DATE_CASES)
def test_date_expressions_become_periods(query, language, start, end, rest):
    parsed = parse_date_query(query, NOW, language)
    assert parsed.found, query
    assert parsed.start.date().isoformat() == start and parsed.end.date().isoformat() == end, (query, parsed)
    assert parsed.start.tzinfo == ROME and parsed.start.hour == 0
    assert parsed.text == rest


@pytest.mark.parametrize("query, language", [
    ("non compare mai", "it"),          # "mai" = never in Italian, May in French/German
    ("hier ist der Fehler", "de"),      # "hier" = here in German, yesterday in French
    ("python 3.12", None), ("error 404", None), ("del mar", "es"), ("march of the penguins", "en"),
    ("port 8080", None), ("1984 novel", None),
])
def test_words_that_are_not_dates_stay_words(query, language):
    parsed = parse_date_query(query, NOW, language)
    assert not parsed.found and parsed.text == query


# --------------------------------------------------------------------------- #
# Full-text index kept in sync by every write path
# --------------------------------------------------------------------------- #

def test_fts_follows_add_branch_variants_delete_and_cascade(offline):
    store = offline.conversations
    chat = store.create_conversation()["id"]
    question = store.add_message(chat, "user", "How do I tune the zeppelin ballast?")
    answer = store.add_message(chat, "assistant", "Adjust the zeppelin ballast tanks slowly.")
    store.add_message(chat, "tool", "zeppelin tool output", tool_name="x")              # tools are not indexed
    assert len(fts_rows(offline, chat)) == 2

    def found(word):
        return [m["seq"] for item in search(offline, q=word)["items"] for m in item["matches"]]

    assert sorted(found("ballast")) == [question["seq"], answer["seq"]]
    # Answer versions: the hidden version is not a match, the new one is
    store.archive_answer_variant(chat, question)
    store.add_message(chat, "assistant", "Use the trim pumps instead.")
    assert found("ballast") == [question["seq"]] and found("pumps")
    # Edit of the question = branch: the old branch is hidden (kept), the new text is searchable at once
    store.archive_branch(chat, question["id"])
    edited = store.add_message(chat, "user", "How do I tune the airship gondola?")
    assert found("ballast") == [] and found("gondola") == [edited["seq"]]
    # Switching back to the first branch makes its text searchable again
    assert store.select_branch(chat, edited, 1)
    assert question["seq"] in found("ballast")
    # A raw UPDATE of the content (outside the store) is followed by the trigger too
    with offline.database.transaction() as conn:
        conn.execute("UPDATE messages SET content = 'quokka facts' WHERE id = ?", (question["id"],))
    assert found("quokka") == [question["seq"]] and question["seq"] not in found("ballast")
    # Regenerate/edit that deletes the tail removes it from the index
    store.delete_messages_from(chat, question["id"])
    assert found("quokka") == [] and not {question["seq"], answer["seq"]} & fts_rows(offline, chat)
    # Deleting the chat (cascade) empties its rows
    store.add_message(chat, "user", "last words about walruses")
    store.delete_conversation(chat)
    assert offline.database.query("SELECT COUNT(*) FROM messages_fts")[0][0] == 0


def test_rename_is_searchable_and_fts_rebuilds_for_existing_databases(offline, tmp_path):
    store = offline.conversations
    chat = store.create_conversation()["id"]
    store.add_message(chat, "user", "hello there")
    assert search(offline, q="Narwhal")["total"] == 0
    store.update_conversation(chat, title="Narwhal migration notes")
    assert [i["id"] for i in search(offline, q="narwhal")["items"]] == [chat]
    # A database created before the archive (no FTS rows, no meta flag) is indexed once at start
    from engine.storage.database import MESSAGE_FTS_KEY, Database
    with offline.database.transaction() as conn:
        conn.execute("DELETE FROM messages_fts")
        conn.execute("DELETE FROM meta WHERE key = ?", (MESSAGE_FTS_KEY,))
    offline.database.backup_to(tmp_path / "copy.db")
    reopened = Database(tmp_path / "copy.db")
    assert reopened.message_fts
    assert reopened.query("SELECT COUNT(*) FROM messages_fts")[0][0] == 1
    reopened.close()


def test_like_fallback_without_fts(offline):
    store = offline.conversations
    chat = store.create_conversation()["id"]
    store.add_message(chat, "user", "Il gatto mangia la pappa")
    offline.database.message_fts = False
    result = search(offline, q="pappa")
    assert result["full_text"] is False and [i["id"] for i in result["items"]] == [chat]
    assert result["items"][0]["matches"][0]["highlights"]


# --------------------------------------------------------------------------- #
# Ranking, isolation, filters
# --------------------------------------------------------------------------- #

def unit(*values):
    return list(values)


def add_exchange(services, conversation_id, user_message, vector, user_id=None):
    with services.database.transaction() as conn:
        conn.execute("""INSERT INTO conversation_exchanges (id, conversation_id, user_id, user_seq, text, embedding, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)""",
                     (f"e-{user_message['seq']}", conversation_id, user_id, user_message["seq"], user_message["content"],
                      vector_bytes(vector), "2026-01-01T00:00:00+00:00"))


def test_ranking_title_beats_text_beats_meaning(offline):
    store = offline.conversations
    titled = store.create_conversation(title="Sourdough starter")["id"]
    store.add_message(titled, "user", "feeding schedule please")
    text = store.create_conversation(title="Kitchen questions")["id"]
    store.add_message(text, "user", "my sourdough is flat, why?")
    meaning_chat = store.create_conversation(title="Bread troubles")["id"]
    meaning_msg = store.add_message(meaning_chat, "user", "the levain does not rise")
    unrelated = store.create_conversation(title="Taxes")["id"]
    unrelated_msg = store.add_message(unrelated, "user", "income declaration deadline")
    add_exchange(offline, meaning_chat, meaning_msg, unit(1.0, 0.1, 0.0))
    add_exchange(offline, unrelated, unrelated_msg, unit(0.0, 0.0, 1.0))

    async def embed(model, texts):
        return [unit(1.0, 0.0, 0.0)]

    offline.ollama.embed = embed
    result = search(offline, q="sourdough")
    order = [item["id"] for item in result["items"]]
    assert order == [titled, text, meaning_chat], result
    assert result["semantic"] == "used" and result["sort"] == "relevance"
    by_id = {item["id"]: item for item in result["items"]}
    assert by_id[meaning_chat]["matches"][0]["kind"] == "meaning"
    assert by_id[text]["matches"][0]["kind"] == "text" and by_id[text]["matches"][0]["highlights"]
    assert by_id[titled]["score"] > by_id[text]["score"] > by_id[meaning_chat]["score"]

    # The embedding model would evict the loaded one: no meaning search, the rest works
    offline.residency = SimpleNamespace(fits_alongside=lambda model: _false())
    skipped = search(offline, q="sourdough")
    assert skipped["semantic"] == "skipped" and [i["id"] for i in skipped["items"]] == [titled, text]


async def _false():
    return False


def test_index_order_filters_and_date_from_query(offline):
    store, db = offline.conversations, offline.database
    old = store.create_conversation(title="Old chat")["id"]
    store.add_message(old, "user", "about llamas")
    new = store.create_conversation(title="New chat about code")["id"]
    store.add_message(new, "assistant", "```python\nprint(1)\n```")
    empty = store.create_conversation()["id"]                              # no messages: never listed
    temporary = store.create_conversation(temporary=True)["id"]
    store.add_message(temporary, "user", "secret llamas")
    with db.transaction() as conn:
        conn.execute("UPDATE conversations SET created_at = '2025-03-10T10:00:00+00:00', updated_at = '2025-03-11T10:00:00+00:00' WHERE id = ?", (old,))
        conn.execute("UPDATE messages SET created_at = '2025-03-10T10:00:00+00:00' WHERE conversation_id = ?", (old,))
    index = search(offline)
    assert [i["id"] for i in index["items"]] == [new, old] and index["sort"] == "created"
    assert empty not in str(index) and temporary not in str(index)
    assert [i["id"] for i in search(offline, q="marzo 2025", language="it")["items"]] == [old]
    in_march = search(offline, q="llamas in March 2025", language="en")
    assert [i["id"] for i in in_march["items"]] == [old] and in_march["query"]["date_phrase"] == "in March 2025"
    # explicit from/to win over the date in the text
    assert search(offline, q="llamas marzo 2025", date_from="2026-01-01", language="it")["total"] == 0
    assert [i["id"] for i in search(offline, has="code")["items"]] == [new]
    store.update_conversation(old, pinned=True)
    store.update_conversation(new, archived=True)
    assert [i["id"] for i in search(offline, pinned=True)["items"]] == [old]
    assert [i["id"] for i in search(offline, archived=True)["items"]] == [new]
    with db.transaction() as conn:
        later = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()   # after any other chat's activity
        conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (later, old))
    assert [i["id"] for i in search(offline, sort="activity")["items"]] == [old, new]          # last activity first
    assert [i["id"] for i in search(offline, sort="created")["items"]] == [new, old]
    page = search(offline, limit=1, offset=1)
    assert page["total"] == 2 and [i["id"] for i in page["items"]] == [old]


def test_isolation_and_shared_projects(offline):
    users, store, projects = offline.users, offline.conversations, offline.projects
    anna = users.register("anna", "password123-test-passphrase")["id"]
    bruno = users.register("bruno", "password123-test-passphrase")["id"]
    mine = store.create_conversation(title="Anna walrus", user_id=anna)["id"]
    store.add_message(mine, "user", "walrus facts")
    theirs = store.create_conversation(title="Bruno walrus", user_id=bruno)["id"]
    store.add_message(theirs, "user", "walrus facts")
    guest = store.create_conversation(title="Guest walrus")["id"]
    store.add_message(guest, "user", "walrus facts")
    assert [i["id"] for i in search(offline, anna, q="walrus")["items"]] == [mine]
    assert [i["id"] for i in search(offline, None, q="walrus")["items"]] == [guest]
    project = projects.create(bruno, "Zoo")
    shared_chat = store.create_conversation(title="Zoo walrus", user_id=bruno, project_id=project["id"])["id"]
    store.add_message(shared_chat, "user", "walrus enclosure")
    assert search(offline, anna, q="walrus", project=project["id"])["total"] == 0        # not a member
    projects.add_member(project["id"], anna)
    shared = search(offline, anna, q="walrus", project=project["id"])["items"]
    assert [i["id"] for i in shared] == [shared_chat] and shared[0]["read_only"] and shared[0]["project"]["name"] == "Zoo"
    assert shared_chat not in str(search(offline, anna, q="walrus"))                     # without the project: own chats only
    assert [i["id"] for i in search(offline, bruno, q="walrus", project="none")["items"]] == [theirs]


def test_snippets_and_highlights():
    terms = query_terms("perché Città")
    assert terms == ["citta"]                                      # stop words dropped, accents folded
    assert term_ranges("Una città bella, CITTADINI", terms) == [[4, 9], [17, 26]]
    long = ("word " * 200) + "the needle is here " + ("tail " * 200)
    snippet = make_snippet(long, ["needle"])
    text = snippet["snippet"]
    assert text.startswith("…") and text.endswith("…") and len(text) < 260
    start, end = snippet["highlights"][0]
    assert text[start:end] == "needle"


# --------------------------------------------------------------------------- #
# Topics and summaries
# --------------------------------------------------------------------------- #

def test_keyword_fallback_and_model_upgrade(offline):
    store, topics = offline.conversations, offline.chat_topics
    chat = store.create_conversation(title="Server setup")["id"]
    store.add_message(chat, "user", "Configure nginx as a reverse proxy for docker compose. The nginx config fails.")
    store.add_message(chat, "assistant", "Put nginx in docker compose, then reload nginx. Docker compose restarts it.")
    other = store.create_conversation(title="Cooking")["id"]
    store.add_message(other, "user", "Carbonara with guanciale, no cream.")
    assert asyncio.run(topics.refresh(use_model=False)) == {"keywords": 2, "model": 0}
    info = topics.get_many([chat])[chat]
    assert info["source"] == SOURCE_KEYWORDS and "nginx" in [t.lower() for t in info["topics"]]
    assert any("docker compose" == t.lower() for t in info["topics"])
    assert info["summary"].startswith("Configure nginx")
    # Unchanged chats are not recomputed
    assert asyncio.run(topics.refresh(use_model=False)) == {"keywords": 0, "model": 0}

    prompts = []

    async def chat_reply(model, messages, **kwargs):
        prompts.append(messages[0]["content"])
        if "Carbonara" in messages[0]["content"]:
            return {"content": "Sorry, I cannot."}
        return {"content": '```json\n{"topics": ["Nginx reverse proxy", "Docker Compose"], "summary": "Set up nginx in front of docker."}\n```'}

    offline.ollama.chat = chat_reply
    done = asyncio.run(topics.refresh())
    assert done["model"] == 1 and len(prompts) == 2
    assert topics.get_many([chat])[chat] == {"topics": ["Nginx reverse proxy", "Docker Compose"],
                                             "summary": "Set up nginx in front of docker.", "source": SOURCE_MODEL,
                                             "signature": topics.get_many([chat])[chat]["signature"]}
    assert topics.get_many([other])[other]["source"] == SOURCE_FALLBACK
    # A failed reply is not retried until the chat changes
    asyncio.run(topics.refresh())
    assert len(prompts) == 2
    store.add_message(other, "assistant", "Use pecorino too.")
    asyncio.run(topics.refresh(use_model=False))
    assert topics.get_many([other])[other]["source"] == SOURCE_KEYWORDS
    # Searching a topic finds the chat even if the word is in no title or message
    assert [i["id"] for i in search(offline, q="reverse proxy")["items"]][0] == chat


def test_topics_wait_while_a_turn_is_active(offline):
    store, topics = offline.conversations, offline.chat_topics
    chat = store.create_conversation()["id"]
    store.add_message(chat, "user", "Planning a trip to Lisbon with trams")
    topics.residency = SimpleNamespace(turn_active=True, is_idle=lambda: False)
    assert asyncio.run(topics.refresh()) == {"keywords": 0, "model": 0}
    topics.residency = SimpleNamespace(turn_active=False, is_idle=lambda: False)
    assert asyncio.run(topics.refresh()) == {"keywords": 1, "model": 0}           # keywords only: not idle


def test_topic_helpers():
    assert parse_topics_reply('noise {"topics": ["A", "a", " B. "], "summary": "x"} tail') == (["A", "B"], "x")
    assert parse_topics_reply("no json") is None and parse_topics_reply('{"topics": []}') is None
    db = SimpleNamespace(message_fts=False)
    assert keyword_topics(db, ["the and of"]) == []
    assert keyword_topics(db, ["学习 机器学习 机器学习"])                         # CJK text gives topics too


# --------------------------------------------------------------------------- #
# API
# --------------------------------------------------------------------------- #

@pytest.fixture()
def client(isolated_settings, monkeypatch):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    async def no_refresh(self, *args, **kwargs):
        return {"keywords": 0, "model": 0}

    monkeypatch.setattr("engine.memory.chat_topics.ChatTopics.refresh", no_refresh)     # no model calls in the tests
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as test_client:
        test_client.app.state.services.residency = None         # no Ollama probes (/api/ps) from the archive
        yield test_client


def test_api_shapes_and_named_creation(client):
    named = client.post("/api/conversations", json={"title": "  Kitchen   budget  "}).json()
    assert named["title"] == "Kitchen budget"
    plain = client.post("/api/conversations", json={}).json()
    assert plain["title"] == "New chat"
    empty = client.get("/api/conversations/archive").json()
    assert empty["items"] == [] and empty["total"] == 0 and empty["sort"] == "created"
    assert set(empty) >= {"items", "total", "offset", "limit", "sort", "query", "semantic", "full_text"}
    services = client.app.state.services
    services.conversations.add_message(named["id"], "user", "tiles and cabinets for the kitchen")
    result = client.get("/api/conversations/archive", params={"q": "cabinets oggi", "lang": "it", "tz": "Europe/Rome"}).json()
    assert result["query"]["date_phrase"] == "oggi" and result["query"]["terms"] == ["cabinets"]
    [item] = result["items"]
    assert set(item) >= {"id", "title", "created_at", "updated_at", "project", "pinned", "archived", "message_count",
                         "topics", "summary", "matches", "match_count"}
    assert item["title"] == "Kitchen budget" and item["message_count"] == 1 and item["topics"]
    match = item["matches"][0]
    assert set(match) >= {"seq", "message_id", "role", "snippet", "highlights", "score"}
    start, end = match["highlights"][0]
    assert match["snippet"][start:end] == "cabinets"
    # another user does not see it
    token = client.post("/api/auth/register", json={"username": "luca", "password": "segreta123-test-passphrase"}).json()["token"]
    other = client.get("/api/conversations/archive", params={"q": "cabinets"}, headers={"Authorization": f"Bearer {token}"})
    assert other.status_code == 200 and other.json()["total"] == 0
    assert client.get("/api/conversations/archive", params={"limit": 10000}).json()["limit"] == 200


# --------------------------------------------------------------------------- #
# MULTI-TURN through the real chat runner
# --------------------------------------------------------------------------- #

MODEL = "m-test"


def offline_runner(services):
    from engine.agents.chat.runner import ChatRunner
    from engine.llm.catalogue.model_registry import ModelInfo

    model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=8192)
    replies: list[str] = []
    calls: list[list[dict]] = []

    def chat_stream(model_name, messages, tools=None, think=None, options=None):
        calls.append(messages)
        last = str(messages[-1]["content"]) if messages else ""
        content = "Analysis: answer directly." if last.startswith("[Before using the tools]") else (
            replies.pop(0) if replies else "Done.")

        async def stream():
            yield {"message": {"content": content}, "done": True}
        return stream()

    async def chat(model_name, messages, tools=None, think=None, options=None, **kwargs):
        prompt = str(messages[0].get("content"))
        if "index of past chats" in prompt and "enguin" in prompt:
            return {"content": '{"topics": ["Penguins"], "summary": "Where penguins live."}'}
        if "index of past chats" in prompt:
            return {"content": '{"topics": ["Kitchen renovation", "Appliances"], "summary": "Budget for the new kitchen."}'}
        return {"content": ""}

    async def get_model(name):
        return model if name == MODEL else None

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": 8192}

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Automatic title"

    services.models.get = get_model
    services.models.list_models = nothing
    services.long_term_memory.search = nothing
    services.memory_planner.options_for = options_for
    services.tool_selector.select = nothing
    services.location.current = location
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.recall = None
    services.skills = None
    services.lessons = None
    services.ollama.chat_stream = chat_stream
    services.ollama.chat = chat
    services.ollama.embed = nothing
    return ChatRunner(services), replies, calls


async def drain(stream):
    return [json.loads(sse[6:]) async for sse in stream]


def test_multi_turn_chat_is_found_by_topic_word_and_date_then_continues(offline):
    from engine.agents.chat.runner import ChatTurnRequest

    runner, replies, calls = offline_runner(offline)
    named = offline.conversations.create_conversation(title="Kitchen budget")["id"]
    unnamed = offline.conversations.create_conversation()["id"]

    async def turn(conversation_id, text, answer):
        replies.append(answer)
        events = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation_id, message=text,
                                                                model=MODEL, language="en")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"], [e for e in events if e["type"] == "error"]
        return events

    async def first_part():
        await turn(named, "Help me plan the renovation with tiles and cabinets.", "Start with the cabinets, then the tiles.")
        await turn(named, "What about the oven and the dishwasher?", "A built-in dishwasher costs about 600 euros.")
        await turn(unnamed, "Tell me about penguins.", "Penguins live in the southern hemisphere.")
        await offline.chat_topics.refresh()

    asyncio.run(first_part())
    # The name given at creation is kept; the unnamed chat got its automatic title
    assert offline.conversations.get_conversation(named)["title"] == "Kitchen budget"
    assert offline.conversations.get_conversation(unnamed)["title"] != "New chat"
    # Found by topic (model topics), by a word of the second turn, by date, and listed in the index
    by_topic = search(offline, q="appliances")
    assert [i["id"] for i in by_topic["items"]] == [named] and by_topic["items"][0]["topics"] == ["Kitchen renovation", "Appliances"]
    by_word = search(offline, q="dishwasher")["items"]
    assert [i["id"] for i in by_word] == [named]
    hit = by_word[0]["matches"][0]
    assert hit["role"] in {"user", "assistant"} and "dishwasher" in hit["snippet"].lower()
    assert {i["id"] for i in search(offline, q="today", language="en")["items"]} == {named, unnamed}
    assert search(offline, q="yesterday", language="en")["total"] == 0
    assert search(offline, q="dishwasher today", language="en")["items"][0]["id"] == named
    assert by_word[0]["message_count"] == 4
    # Reopen and continue: the history includes the earlier turns and the new turn is searchable
    calls_before = len(calls)

    async def continue_chat():
        await turn(named, "And the fridge?", "A fridge freezer combo fits under the counter.")

    asyncio.run(continue_chat())
    new_calls = calls[calls_before:]
    assert any("dishwasher" in json.dumps(call) for call in new_calls)
    assert [i["id"] for i in search(offline, q="freezer")["items"]] == [named]
    assert offline.conversations.get_conversation(named)["title"] == "Kitchen budget"
