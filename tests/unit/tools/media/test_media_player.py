"""
Media player next to the chat: instant commands, player state note, search adapters (fake HTTP), the
play_media / media_control tools, the chat runner fast path over several turns, the API route and the
interface logic (Node).
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from engine.assistant import media_player as mp
from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.llm.catalogue.model_registry import ModelInfo
from engine.tools.media import media_sources as ms
from engine.tools.framework.base import ToolContext
from engine.tools.media.player import MediaControlTool, PlayMediaTool
from engine.tools.web.rss import parse_feed

INTERFACE_JS = Path(__file__).resolve().parents[4] / "interface" / "js"
MODEL = "m-test"
STATE = {"title": "Bohemian Rhapsody", "provider": "youtube", "source_url": "https://www.youtube.com/watch?v=fJ9rUzIMcZQ",
         "position": 83.4, "duration": 355, "playing": True, "volume": 80, "muted": False,
         "queue": ["Next song"], "queue_index": 0, "queue_length": 2}


# --------------------------------------------------------------------------- #
# Instant commands
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text, action, value", [
    ("pausa", "pause", None), ("Pausa!", "pause", None), ("stop", "pause", None), ("metti in pausa", "pause", None),
    ("pause", "pause", None), ("CarlEgid, pausa", "pause", None), ("ok stop please", "pause", None),
    ("riprendi", "resume", None), ("resume", "resume", None), ("play", "resume", None), ("weiter", "resume", None),
    ("più forte", "volume", "+15"), ("Louder please", "volume", "+15"), ("abbassa il volume", "volume", "-15"),
    ("quieter", "volume", "-15"), ("volume 40", "volume", "40"), ("leiser", "volume", "-15"),
    ("rimettilo dall'inizio", "restart", None), ("dall'inizio", "restart", None), ("from the beginning", "restart", None),
    ("start over", "restart", None), ("avanti di 30 secondi", "seek", "+30"), ("skip 30 seconds", "seek", "+30"),
    ("indietro 10", "seek", "-10"), ("back 15 seconds", "seek", "-15"),
    ("prossimo", "next", None), ("next", "next", None), ("skip", "next", None), ("precedente", "previous", None),
    ("previous", "previous", None), ("muto", "mute", None), ("mute", "mute", None), ("unmute", "unmute", None),
    ("riattiva l'audio", "unmute", None), ("chiudi il player", "close", None), ("close the player", "close", None),
    ("plus fort", "volume", "+15"), ("sube el volumen", "volume", "+15"), ("暂停", "pause", None),
])
def test_short_commands_are_recognised(text, action, value):
    assert mp.match_command(text) == {"action": action, "value": value}


@pytest.mark.parametrize("text", [
    "", "metti una canzone di Vasco", "play despacito", "stop the server now please ok", "pausa pranzo alle 13 domani?",
    "what is the volume of a sphere", "next week I have a meeting", "continua la storia del drago", "riprendi il codice di ieri",
])
def test_other_messages_go_to_the_model(text):
    assert mp.match_command(text) is None


def test_state_is_validated_and_described():
    assert mp.normalize_state(None) is None and mp.normalize_state({}) is None and mp.normalize_state("x") is None
    state = mp.normalize_state({**STATE, "provider": "evil", "volume": 999, "position": "nan", "title": "a" * 500,
                                "queue": ["x"] * 20 + [3]})
    assert state["provider"] == "video" and state["volume"] == 100 and state["position"] is None
    assert len(state["title"]) == mp.MAX_TITLE_CHARS and len(state["queue"]) == mp.MAX_QUEUE_TITLES
    note = mp.state_note(mp.normalize_state(STATE))
    assert note.startswith("Media player: 'Bohemian Rhapsody' (youtube), playing, 1:23 / 5:55, volume 80%")
    assert "queue item 1 of 2" in note and "media_control" in note
    assert mp.state_note(None) == ""
    paused = mp.describe_state(mp.normalize_state({**STATE, "playing": False, "muted": True, "queue_length": 1}))
    assert "paused" in paused and "muted" in paused and "queue" not in paused


def test_instant_command_needs_an_open_player_and_a_plain_message():
    base = dict(conversation_id="c", message="pausa", media_state=STATE)
    assert mp.instant_command(ChatTurnRequest(**base)) == {"action": "pause", "value": None}
    assert mp.instant_command(ChatTurnRequest(**{**base, "media_state": None})) is None
    assert mp.instant_command(ChatTurnRequest(**base, regenerate=True)) is None
    assert mp.instant_command(ChatTurnRequest(**base, attachment_ids=["f1"])) is None


# --------------------------------------------------------------------------- #
# Sources (fake HTTP)
# --------------------------------------------------------------------------- #

PODCAST_FEED = """<?xml version="1.0"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"><channel><title>Daily Tech</title>
<item><title>Episode 2</title><link>https://example.com/2</link><pubDate>Tue, 06 Oct 2026 08:00:00 GMT</pubDate>
<enclosure url="https://cdn.example.com/ep2.mp3" type="audio/mpeg" length="1"/><itunes:duration>1:02:03</itunes:duration></item>
<item><title>Episode 1</title><link>https://example.com/1</link><pubDate>Mon, 05 Oct 2026 08:00:00 GMT</pubDate>
<enclosure url="https://cdn.example.com/ep1.mp3" type="audio/mpeg" length="1"/></item>
<item><title>Notes only</title><link>https://example.com/n</link></item>
</channel></rss>"""


@pytest.fixture()
def fake_http(monkeypatch):
    """Routes every request of media_sources to a handler; records the requested URLs."""
    seen: list[httpx.URL] = []
    routes: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        for prefix, answer in routes.items():
            if str(request.url).startswith(prefix):
                if isinstance(answer, str):
                    return httpx.Response(200, text=answer)
                return httpx.Response(200, json=answer)
        return httpx.Response(404)

    monkeypatch.setattr(ms, "TRANSPORT", httpx.MockTransport(handler))
    return SimpleNamespace(seen=seen, routes=routes)


def test_feed_parser_reads_enclosures():
    feed = parse_feed(PODCAST_FEED)
    assert feed.items[0].enclosure == "https://cdn.example.com/ep2.mp3"
    assert feed.items[0].enclosure_type == "audio/mpeg" and feed.items[0].duration == "1:02:03"
    assert feed.items[2].enclosure == ""
    atom = parse_feed('<feed xmlns="http://www.w3.org/2005/Atom"><title>A</title><entry><title>E</title>'
                      '<link rel="enclosure" href="https://x.org/v.mp4" type="video/mp4"/></entry></feed>')
    assert atom.items[0].enclosure == "https://x.org/v.mp4" and atom.items[0].enclosure_type == "video/mp4"


def test_podcast_search_plays_the_latest_episode(fake_http):
    fake_http.routes["https://itunes.apple.com/search"] = {"results": [
        {"collectionName": "Daily Tech", "artistName": "Ann", "feedUrl": "https://feeds.example.com/tech.xml"},
        {"collectionName": "Other", "artistName": "Bob", "feedUrl": "https://feeds.example.com/other.xml"},
        {"collectionName": "No feed"}]}
    fake_http.routes["https://feeds.example.com/tech.xml"] = PODCAST_FEED
    pick = asyncio.run(ms.search_podcasts("tech news", restricted=False))
    first = pick.items[0]
    assert len(pick.items) == 1
    assert (first["provider"], first["url"], first["title"], first["subtitle"]) == (
        "audio", "https://cdn.example.com/ep2.mp3", "Episode 2", "Daily Tech")
    assert first["duration"] == 3723
    assert any("ep1.mp3" in line for line in pick.others) and any("Other" in line for line in pick.others)
    search = next(url for url in fake_http.seen if url.host == "itunes.apple.com")
    assert search.params["media"] == "podcast" and search.params["term"] == "tech news"


def test_podcast_search_skips_a_broken_feed(fake_http):
    fake_http.routes["https://itunes.apple.com/search"] = {"results": [
        {"collectionName": "Broken", "feedUrl": "https://feeds.example.com/broken.xml"},
        {"collectionName": "Daily Tech", "feedUrl": "https://feeds.example.com/tech.xml"}]}
    fake_http.routes["https://feeds.example.com/tech.xml"] = PODCAST_FEED
    pick = asyncio.run(ms.search_podcasts("tech", restricted=False))
    assert pick.items[0]["url"].endswith("ep2.mp3")


def test_no_podcast_found(fake_http):
    fake_http.routes["https://itunes.apple.com/search"] = {"results": []}
    with pytest.raises(ms.MediaError):
        asyncio.run(ms.search_podcasts("nothing", restricted=False))


ARCHIVE_METADATA = {"metadata": {"title": "Live 1977", "mediatype": "audio"}, "files": [
    {"name": "02 Second.mp3", "format": "VBR MP3", "track": "2", "title": "Second", "length": "200.5"},
    {"name": "01 First.mp3", "format": "VBR MP3", "track": "1", "title": "First", "length": "3:10"},
    {"name": "01 First.flac", "format": "Flac", "track": "1"},
    {"name": "cover.jpg", "format": "JPEG"}]}


def test_internet_archive_search_queues_the_album(fake_http):
    fake_http.routes["https://archive.org/advancedsearch.php"] = {"response": {"docs": [
        {"identifier": "gd1977", "title": "Live 1977", "mediatype": "audio"},
        {"identifier": "other_film", "title": "A film", "mediatype": "movies"}]}}
    fake_http.routes["https://archive.org/metadata/gd1977"] = ARCHIVE_METADATA
    pick = asyncio.run(ms.search_archive("grateful dead 1977", restricted=False))
    assert [entry["title"] for entry in pick.items] == ["First", "Second"]          # album order, MP3 only
    assert pick.items[0]["url"] == "https://archive.org/download/gd1977/01%20First.mp3"
    assert pick.items[0]["duration"] == 190 and pick.items[1]["subtitle"] == "Live 1977"
    assert any("other_film" in line for line in pick.others)
    search = next(url for url in fake_http.seen if url.path == "/advancedsearch.php")
    assert "mediatype:(audio OR movies)" in search.params["q"] and search.params["output"] == "json"


def test_archive_movies_and_links(fake_http):
    fake_http.routes["https://archive.org/metadata/night_film"] = {"metadata": {"mediatype": "movies", "title": "Night"},
                                                                    "files": [{"name": "night.ogv"}, {"name": "night.mp4", "format": "h.264"}]}
    pick = asyncio.run(ms.resolve_url("https://archive.org/details/night_film", restricted=False))
    assert [(entry["provider"], entry["url"]) for entry in pick.items] == [
        ("video", "https://archive.org/download/night_film/night.mp4")]
    with pytest.raises(ms.MediaError):
        asyncio.run(ms.resolve_url("https://archive.org/details/..%2Fetc", restricted=False))


def test_links_are_classified():
    youtube = ms.classify_url("https://youtu.be/fJ9rUzIMcZQ", "Song")
    assert (youtube["provider"], youtube["media_id"], youtube["title"]) == ("youtube", "fJ9rUzIMcZQ", "Song")
    assert ms.classify_url("https://vimeo.com/76979871")["media_id"] == "76979871"
    assert ms.classify_url("https://www.dailymotion.com/video/x8abc12")["provider"] == "dailymotion"
    cloud = ms.classify_url("https://soundcloud.com/artist/track-name?si=1")
    assert cloud["provider"] == "soundcloud" and cloud["media_id"] == "https://soundcloud.com/artist/track-name"
    assert ms.classify_url("https://x.org/a/song.flac")["provider"] == "audio"
    assert ms.classify_url("https://x.org/clip.webm")["provider"] == "video"
    assert ms.classify_url("https://example.com/article") is None
    assert ms.classify_url("javascript:alert(1)") is None


def test_feed_and_apple_podcast_links(fake_http):
    fake_http.routes["https://itunes.apple.com/lookup"] = {"results": [{"feedUrl": "https://feeds.example.com/tech.xml"}]}
    fake_http.routes["https://feeds.example.com/tech.xml"] = PODCAST_FEED
    pick = asyncio.run(ms.resolve_url("https://podcasts.apple.com/it/podcast/daily-tech/id12345", restricted=False))
    assert pick.items[0]["url"].endswith("ep2.mp3")
    assert asyncio.run(ms.resolve_url("https://feeds.example.com/tech.xml", restricted=False)).items[0]["title"] == "Episode 2"
    with pytest.raises(ms.MediaError):
        asyncio.run(ms.resolve_url("https://example.com/article", restricted=False))


def test_video_search_keeps_only_embeddable_results(monkeypatch):
    from engine.tools.web import web as web_tools

    monkeypatch.setattr(web_tools, "search_with_fallback", lambda query, kind, limit, language: [
        {"title": "Not a video page", "url": "https://example.com/x"},
        {"title": "The video", "url": "https://www.youtube.com/watch?v=fJ9rUzIMcZQ"},
        {"title": "Other", "url": "https://vimeo.com/123456"}])
    pick = asyncio.run(ms.search_videos("queen", "it"))
    assert pick.items[0]["media_id"] == "fJ9rUzIMcZQ" and pick.items[0]["title"] == "The video"
    assert pick.others == ["Other - https://vimeo.com/123456"]


def test_local_files_and_folders(tmp_path):
    album = tmp_path / "album"
    album.mkdir()
    for name in ("b.mp3", "a.flac", "cover.jpg", ".hidden.mp3"):
        (album / name).write_bytes(b"x")
    registered = []

    def register(path):
        registered.append(path)
        return {"id": f"f{len(registered)}", "url": f"/api/files/f{len(registered)}", "path": str(path)}

    pick = ms.local_items(str(album), register)
    assert [entry["title"] for entry in pick.items] == ["a", "b"] and all(entry["local"] for entry in pick.items)
    assert pick.items[0]["url"] == "/api/files/f1" and pick.items[0]["provider"] == "audio"
    with pytest.raises(ms.MediaError):
        ms.local_items(str(album / "cover.jpg"), register)
    with pytest.raises(ms.MediaError):
        ms.local_items(str(tmp_path / "missing.mp3"), register)


# --------------------------------------------------------------------------- #
# Tools
# --------------------------------------------------------------------------- #

def tool_context(state=None, restricted=False):
    events = []

    async def emit(event):
        events.append(event)

    files = SimpleNamespace(register=lambda conversation_id, path, origin="": {"id": "f1", "url": "/api/files/f1",
                                                                                "path": str(path)})
    context = ToolContext(conversation_id="c1", model_name="m", services=SimpleNamespace(files=files), emit=emit,
                          restricted=restricted)
    context.media_state = mp.normalize_state(state)
    return context, events


def test_play_media_returns_a_media_preview(fake_http):
    fake_http.routes["https://archive.org/metadata/gd1977"] = ARCHIVE_METADATA
    context, _ = tool_context()
    result = asyncio.run(PlayMediaTool().run({"url": "https://archive.org/details/gd1977"}, context))
    assert result.ok, result.output
    assert result.preview["preview_kind"] == "media" and len(result.preview["items"]) == 2
    assert result.preview["queue"] is False and result.preview["title"] == "First"
    assert "Playing in the player" in result.output and "1 more item" in result.output
    assert context.media_state["title"] == "First" and context.media_state["queue_length"] == 2
    # in the same turn media_control finds the player that was just started
    control = asyncio.run(MediaControlTool().run({"action": "pause"}, context))
    assert control.ok and context.media_state["playing"] is False


def test_play_media_queue_and_errors(tmp_path):
    context, _ = tool_context(STATE)
    result = asyncio.run(PlayMediaTool().run({"url": "https://youtu.be/fJ9rUzIMcZQ", "queue": True, "title": "Song"}, context))
    assert result.preview["queue"] is True and "Added to the queue" in result.output
    assert context.media_state["queue_length"] == 3 and context.media_state["title"] == "Bohemian Rhapsody"
    assert not asyncio.run(PlayMediaTool().run({}, context)).ok
    assert not asyncio.run(PlayMediaTool().run({"url": "https://example.com/page"}, context)).ok
    song = tmp_path / "song.mp3"
    song.write_bytes(b"x")
    remote, _ = tool_context(restricted=True)
    refused = asyncio.run(PlayMediaTool().run({"path": str(song)}, remote))
    assert not refused.ok and "owner" in refused.output
    local, _ = tool_context()
    played = asyncio.run(PlayMediaTool().run({"path": str(song)}, local))
    assert played.ok and played.preview["items"][0]["url"] == "/api/files/f1"


def test_play_media_reads_paths_with_the_file_permission_rules(tmp_path):
    tool = PlayMediaTool()
    context, _ = tool_context()
    assert tool.path_scope == "file_read"
    assert tool.target_paths({"path": str(tmp_path / "a.mp3")}, context) == [tmp_path / "a.mp3"]
    assert tool.target_paths({"query": "jazz"}, context) == []


def test_media_control_sends_commands(fake_http):
    context, events = tool_context(STATE)
    result = asyncio.run(MediaControlTool().run({"action": "seek", "value": "-10"}, context))
    assert result.ok and "Before the command: Media player: 'Bohemian Rhapsody'" in result.output
    assert [(e.type, e.data["action"], e.data["value"]) for e in events] == [("media", "seek", "-10")]
    assert events[0].data["id"]
    asyncio.run(MediaControlTool().run({"action": "restart"}, context))
    assert context.media_state["position"] == 0 and context.media_state["playing"]
    assert not asyncio.run(MediaControlTool().run({"action": "seek", "value": "soon"}, context)).ok
    assert not asyncio.run(MediaControlTool().run({"action": "volume", "value": "loud"}, context)).ok
    assert not asyncio.run(MediaControlTool().run({"action": "explode"}, context)).ok
    queue = asyncio.run(MediaControlTool().run({"action": "show_queue"}, context))
    assert "1. Next song" in queue.output
    asyncio.run(MediaControlTool().run({"action": "close"}, context))
    assert context.media_state is None
    closed = asyncio.run(MediaControlTool().run({"action": "pause"}, context))
    assert not closed.ok and "play_media" in closed.output
    assert asyncio.run(MediaControlTool().run({"action": "status"}, context)).output == "No media player is open."


def test_media_tools_have_policies_and_keyword_routing():
    import re

    from engine.agents.tool_choice.tool_selector import KEYWORD_TOOLS
    from engine.core.settings import get_settings

    policies = get_settings().agent.permissions
    assert policies["play_media"] == "auto" and policies["media_control"] == "auto"

    def routed(text):
        return {tool for pattern, tools in KEYWORD_TOOLS if re.search(pattern, text.lower()) for tool in tools}
    for text in ("metti un podcast di storia", "play some jazz", "rimettilo dall'inizio", "alza il volume",
                 "ascolta questa canzone", "listen to the latest episode"):
        assert {"play_media", "media_control"} <= routed(text), text


# --------------------------------------------------------------------------- #
# Chat runner: state note, tool, instant commands over several turns
# --------------------------------------------------------------------------- #

class ScriptedModel:
    def __init__(self, scripts):
        self.scripts = list(scripts)
        self.calls: list[list[dict]] = []

    def __call__(self, model, messages, tools=None, think=None, options=None):
        self.calls.append(messages)
        script = self.scripts.pop(0) if self.scripts else [{"message": {"content": "Done."}, "done": True}]

        async def stream():
            for chunk in script:
                yield chunk
        return stream()


def offline(services, scripts):
    model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=8192)
    scripted = ScriptedModel(scripts)
    offered = []

    async def get_model(name):
        return model if name == MODEL else None

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": 8192}

    async def select(*args, **kwargs):
        return [services.tools.get("read_file")]

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    def chat_stream(model_name, messages, tools=None, think=None, options=None):
        offered.append([tool["function"]["name"] for tool in tools or []])
        return scripted(model_name, messages, tools, think, options)

    services.models.get = get_model
    services.models.list_models = nothing
    services.long_term_memory.search = nothing
    services.memory_planner.options_for = options_for
    services.tool_selector.select = select
    services.location.current = location
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.recall = None
    services.skills = None
    services.ollama.chat_stream = chat_stream
    services.ollama.embed = nothing
    scripted.offered = offered
    return scripted


async def drain(stream):
    return [json.loads(sse[6:]) for sse in [item async for item in stream]]


def tool_call_chunk(name, arguments):
    return {"message": {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]}, "done": True}


def text(message):
    return message.get("content") or ""


def test_player_turns_through_the_chat_runner(services):
    scripted = offline(services, [
        [tool_call_chunk("media_control", {"action": "restart"})],
        [{"message": {"content": "Restarted."}, "done": True}],
        [{"message": {"content": "It is a Queen song."}, "done": True}],
    ])
    runner = ChatRunner(services)

    def request(message, conversation_id=None, state=STATE):
        return ChatTurnRequest(conversation_id=conversation_id, message=message, model=MODEL, effort="fast",
                               language="it", media_state=state)

    async def scenario():
        first = await drain(runner.stream_turn(request("rimettilo dall'inizio per favore, grazie mille")))
        await asyncio.sleep(0)
        conversation_id = first[0]["conversation"]["id"]
        second = await drain(runner.stream_turn(request("pausa", conversation_id)))
        await asyncio.sleep(0)
        third = await drain(runner.stream_turn(request("che canzone è?", conversation_id)))
        await asyncio.sleep(0)
        return conversation_id, first, second, third

    conversation_id, first, second, third = asyncio.run(scenario())

    # Turn 1: the model sees the player as a step note after the request, gets media_control, uses it
    first_request = scripted.calls[0]
    user_index = max(i for i, m in enumerate(first_request) if "rimettilo" in text(m))
    notes = [m for m in first_request[user_index + 1:] if "Media player: 'Bohemian Rhapsody'" in text(m)]
    assert notes and "1:23 / 5:55" in text(notes[0])
    assert "Media player" not in "".join(text(m) for m in first_request[:user_index + 1])   # never in the prefix
    assert "media_control" in scripted.offered[0]
    media = [e for e in first if e["type"] == "media"]
    assert [(e["action"], e["value"]) for e in media] == [("restart", None)]
    assert scripted.calls[1][:len(first_request)] == first_request                     # prefix extension in the turn

    # Turn 2: instant command, no model call, the interface gets the command, the chat keeps a card
    assert len(scripted.calls) == 3                                                  # 2 calls in turn 1 + 1 in turn 3
    assert [(e["action"], e["value"]) for e in second if e["type"] == "media"] == [("pause", None)]
    assert second[-1]["type"] == "done" and not [e for e in second if e["type"] == "error"]
    cards = [e["file"] for e in second if e["type"] == "attachment"]
    assert cards and cards[0]["kind"] == "media_command" and cards[0]["action"] == "pause"
    messages = services.conversations.list_messages(conversation_id)
    assert [m["role"] for m in messages[-4:]] == ["user", "assistant", "user", "assistant"]
    pause_answer = next(m for m in messages if (m.get("attachments") or [{}])[0].get("kind") == "media_command")
    assert pause_answer["content"] == ""

    # Turn 3: a normal question; the model sees the instant command in the history and the answer arrives
    third_request = scripted.calls[2]
    assert any("[Media player command done instantly: pause]" in text(m) for m in third_request)
    assert any(e["type"] == "token" for e in third)
    assert messages[-1]["content"] == "It is a Queen song."


def test_no_player_means_no_note_and_no_fast_path(services):
    scripted = offline(services, [[{"message": {"content": "Ok."}, "done": True}]])
    runner = ChatRunner(services)

    async def scenario():
        return await drain(runner.stream_turn(ChatTurnRequest(conversation_id=None, message="pausa", model=MODEL,
                                                              effort="fast", language="it")))

    events = asyncio.run(scenario())
    assert len(scripted.calls) == 1 and not [e for e in events if e["type"] == "media"]
    assert not any("Media player" in text(m) for m in scripted.calls[0])
    assert "media_control" not in scripted.offered[0]


# --------------------------------------------------------------------------- #
# API
# --------------------------------------------------------------------------- #

def test_command_route(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        assert client.post("/api/media/command", json={"text": "più forte"}).json() == {
            "command": {"action": "volume", "value": "+15"}}
        assert client.post("/api/media/command", json={"text": "write me a poem"}).json() == {"command": None}
        assert client.post("/api/media/command", json={"text": "x" * 500}).status_code == 422


# --------------------------------------------------------------------------- #
# Interface logic (Node, browser objects replaced by stubs)
# --------------------------------------------------------------------------- #

NODE_SCRIPT = r"""
const store = {};
globalThis.localStorage = { getItem: (k) => store[k] ?? null, setItem: (k, v) => { store[k] = String(v); }, removeItem: (k) => { delete store[k]; } };
const player = await import("./components/media_player.js");
const r = {};
r.ts = [player.parseTimestamp("1:23"), player.parseTimestamp("1:02:03"), player.parseTimestamp("90"), player.parseTimestamp("soon")];
r.seek = [player.resolveSeek("+30", 100, 120), player.resolveSeek("-30", 10, 120), player.resolveSeek("1:00", 5, 300),
          player.resolveSeek("bad", 5, 300), player.resolveSeek("0", 50, null)];
r.volume = [player.resolveVolume("+15", 80), player.resolveVolume("-15", 10), player.resolveVolume("40", 80), player.resolveVolume("x", 80)];
r.time = [player.formatTime(83), player.formatTime(3723), player.formatTime(null)];
r.isMedia = [player.isMediaPreview({ preview_kind: "media" }), player.isMediaPreview({ preview_kind: "video_embed" }), player.isMediaPreview({ preview_kind: "webpage" })];
r.fromOld = player.itemsFromPreview({ preview_kind: "video_embed", embed_url: "https://www.youtube-nocookie.com/embed/abcDEF12345?autoplay=1", title: "Old" });
r.fromFile = player.itemsFromPreview({ preview_kind: "video_file", video_url: "https://x.org/a.mp4", title: "F" });
r.fromMedia = player.itemsFromPreview({ preview_kind: "media", items: [
  { provider: "audio", url: "/api/files/f1", title: "Local", local: true },
  { provider: "audio", url: "javascript:alert(1)" },
  { provider: "soundcloud", media_id: "https://evil.example/x" },
  { provider: "flash", url: "https://x.org/a.swf" }] });
r.embed = player.embedUrl({ provider: "youtube", media_id: "abcDEF12345" }, "http://localhost:8781", { autoplay: false, start: 61.7 });
r.embedVimeo = player.embedUrl({ provider: "vimeo", media_id: "123" }, "", {});
r.embedCloud = player.embedUrl({ provider: "soundcloud", media_id: "https://soundcloud.com/a/b" }, "", {});
r.cmdYoutube = player.providerCommand("youtube", "seek", 30).map((m) => JSON.parse(m));
r.cmdVimeo = player.providerCommand("vimeo", "volume", 50).map((m) => JSON.parse(m));
r.cmdCloud = player.providerCommand("soundcloud", "seek", 2.5).map((m) => JSON.parse(m));
r.cmdNone = player.providerCommand("audio", "play");
r.msgYoutube = player.parseProviderMessage("youtube", JSON.stringify({ event: "infoDelivery", info: { currentTime: 12.5, duration: 200, playerState: 1, videoData: { title: "T" } } }));
r.msgYoutubeEnd = player.parseProviderMessage("youtube", JSON.stringify({ event: "onStateChange", info: 0 }));
r.msgVimeo = player.parseProviderMessage("vimeo", JSON.stringify({ event: "timeupdate", data: { seconds: 5, duration: 60 } }));
r.msgCloud = player.parseProviderMessage("soundcloud", JSON.stringify({ method: "playProgress", value: { currentPosition: 4000 } }));
r.msgDaily = player.parseProviderMessage("dailymotion", "event=timeupdate&time=7.5");
r.msgJunk = [player.parseProviderMessage("youtube", "not json"), player.parseProviderMessage("vimeo", JSON.stringify({ event: "other" }))];
const queue = new player.MediaQueue();
queue.add([{ provider: "audio", url: "https://x.org/1.mp3", title: "one" }]);
queue.add([{ provider: "audio", url: "https://x.org/2.mp3", title: "two" }]);
queue.playNow([{ provider: "audio", url: "https://x.org/3.mp3", title: "three" }]);
r.queue = [queue.items.map((i) => i.title), queue.current.title, queue.next()?.title, queue.next(), queue.previous()?.title];
r.snapshot = player.engineSnapshot({ title: "", position: 12.4, duration: 99.6, playing: true, volume: 70, muted: false }, queue);
queue.clearUpcoming();
r.cleared = queue.items.map((i) => i.title);

// Player without a DOM: loading and the embed messages are stubbed; commands, dedupe, gesture, queue
const p = new player.MediaPlayer({ client: {}, toast: () => {} });
const loads = [], posts = [];
p.load = function ({ autoplay = true } = {}) { loads.push([this.queue.current.title, autoplay]); this.blocked = !autoplay; };
p.post = (action, arg) => posts.push([action, arg ?? null]);
p.frame = {};
r.inactive = p.command("pause");
const preview = { id: "pv1", preview_kind: "media", items: [{ provider: "youtube", media_id: "abcDEF12345", title: "Song" }] };
p.handlePreviewEvent(preview);
p.handlePreviewEvent(preview);                         // replayed by a reconnection: ignored
r.loads = loads.slice();
r.snapshotOpen = p.snapshot().title;
p.state.position = 100; p.state.duration = 300;
p.command("seek", "-30"); p.command("volume", "+15"); p.command("pause"); p.command("restart");
p.handleEvent({ id: "e1", action: "mute" });
p.handleEvent({ id: "e1", action: "mute" });
r.posts = posts;
p.playPreview({ preview_kind: "media", queue: true, items: [{ provider: "audio", url: "https://x.org/q.mp3", title: "Queued" }] });
r.queued = p.queue.items.map((i) => i.title);
p.command("next");
r.afterNext = loads[loads.length - 1];
r.saved = JSON.parse(store["carlegid.mediaPlayer"]).items.length;
r.handled = JSON.parse(store["carlegid.mediaPlayer.handled"]);
console.log(JSON.stringify(r));
"""


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js not installed")
def test_interface_player_logic():
    completed = subprocess.run(["node", "--input-type=module", "-e", NODE_SCRIPT], cwd=INTERFACE_JS,
                               capture_output=True, text=True, timeout=60)
    assert completed.returncode == 0, completed.stderr
    r = json.loads(completed.stdout.strip().splitlines()[-1])
    assert r["ts"] == [83, 3723, 90, None]
    assert r["seek"] == [119, 0, 60, None, 0]
    assert r["volume"] == [95, 0, 40, None]
    assert r["time"] == ["1:23", "1:02:03", "--:--"]
    assert r["isMedia"] == [True, True, False]
    assert r["fromOld"][0]["provider"] == "youtube" and r["fromOld"][0]["media_id"] == "abcDEF12345"
    assert r["fromFile"][0]["provider"] == "video" and r["fromFile"][0]["url"] == "https://x.org/a.mp4"
    assert [item["title"] for item in r["fromMedia"]] == ["Local"]                    # unsafe items dropped
    assert r["embed"].startswith("https://www.youtube-nocookie.com/embed/abcDEF12345?enablejsapi=1&origin=http%3A%2F%2Flocalhost%3A8781")
    assert "autoplay=0" in r["embed"] and r["embed"].endswith("&start=61")
    assert r["embedVimeo"].startswith("https://player.vimeo.com/video/123?api=1&dnt=1&autoplay=1")
    assert "url=https%3A%2F%2Fsoundcloud.com%2Fa%2Fb" in r["embedCloud"]
    assert r["cmdYoutube"] == [{"event": "command", "func": "seekTo", "args": [30, True]}]
    assert r["cmdVimeo"] == [{"method": "setVolume", "value": 0.5}]
    assert r["cmdCloud"] == [{"method": "seekTo", "value": 2500}]
    assert r["cmdNone"] == []
    assert r["msgYoutube"] == {"position": 12.5, "duration": 200, "playing": True, "title": "T"}
    assert r["msgYoutubeEnd"] == {"playing": False, "ended": True}
    assert r["msgVimeo"] == {"position": 5, "duration": 60}
    assert r["msgCloud"] == {"position": 4}
    assert r["msgDaily"] == {"position": 7.5}
    assert r["msgJunk"] == [None, None]
    assert r["queue"] == [["one", "three", "two"], "three", "two", None, "three"]
    assert r["snapshot"]["title"] == "three" and r["snapshot"]["position"] == 12 and r["snapshot"]["duration"] == 100
    assert r["snapshot"]["queue"] == ["two"] and r["snapshot"]["queue_length"] == 3 and r["snapshot"]["queue_index"] == 1
    assert r["cleared"] == ["three"]
    assert r["inactive"] is False                                       # nothing loaded: commands are ignored
    assert r["loads"] == [["Song", False]]                              # no user gesture yet: "click to play"
    assert r["snapshotOpen"] == "Song"
    assert r["posts"] == [["seek", 70], ["volume", 95], ["pause", None], ["seek", 0], ["play", None], ["mute", 95]]
    assert r["queued"] == ["Song", "Queued"]
    assert r["afterNext"] == ["Queued", True]
    assert r["saved"] == 2 and r["handled"] == ["pv1", "e1"]
