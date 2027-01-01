"""
GRK-15, the transcript in step with the player: each chunk keeps the times of its segments when the speech model
gives them (engine/assistant/speech/recording.py), the timeline is pure (record_timeline.py), the two routes serve
it and the chunk's own audio only to the recording's owner (404 to anyone else), and the player lights the piece
being played by binary search (interface/js/components/record_player.js).
"""

from __future__ import annotations

import asyncio
import time

from engine.assistant.speech.record_timeline import timeline
from engine.assistant.speech.recording import RecordingService
from tests.interface.test_review_interface import JS, needs_node, run_node
from tests.unit.assistant.speech.test_record_record_mode import (FakeOllama, FakeStt, app_clients,  # noqa: F401
                                                                 fake_services)


class TimedStt(FakeStt):
    def transcribe_segments(self, data, language=None, quality="fast"):
        self.calls.append((data, quality))
        return [(0.0, 1.5, "hello"), (1.5, 3.25, data.decode())]


def test_timeline_prefers_words_then_timed_segments_then_one_segment_per_chunk():
    chunks = [
        {"index": 0, "status": "done", "file": "0.webm", "text": "a b",
         "segments": [[0.0, 2.0, "a b", [[0.0, 1.0, "a"], [1.0, 2.0, "b"]]]]},
        {"index": 1, "status": "done", "file": "1.webm", "text": "c d", "timed": [[0.0, 1.0, "c"], [1.0, 2.5, " d "]]},
        {"index": 2, "status": "done", "file": "", "text": "older chunk"},
        {"index": 3, "status": "pending", "file": "3.webm", "text": ""},
    ]
    out = timeline(chunks, 30.0)
    assert out[0]["segments"][0]["words"] == [[0.0, 1.0, "a"], [1.0, 2.0, "b"]] and out[0]["audio"] is True
    assert [s["text"] for s in out[1]["segments"]] == ["c", "d"] and out[1]["segments"][1]["end"] == 2.5
    assert out[2]["segments"] == [{"start": 0.0, "end": 30.0, "text": "older chunk", "words": []}]
    assert out[2]["audio"] is False and out[3]["segments"] == [] and out[3]["status"] == "pending"


def test_a_chunk_keeps_its_segment_times_when_the_model_gives_them(tmp_path):
    async def run():
        services = fake_services(tmp_path)
        services.stt = TimedStt(accurate_on_disk=False)
        service = RecordingService(services, busy_recheck_s=0.02)
        recording = service.start("c" * 32, None, "en")
        service.add_chunk(recording, 0, b"world", "audio/webm")
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and service.store.get(recording["id"])["chunks"][0]["status"] != "done":
            await asyncio.sleep(0.02)
        return service.store.get(recording["id"])["chunks"][0]

    chunk = asyncio.run(run())
    assert chunk["text"] == "hello world" and chunk["timed"] == [[0.0, 1.5, "hello"], [1.5, 3.25, "world"]]


def test_timeline_and_chunk_audio_are_served_only_to_the_owner(app_clients):  # noqa: F811
    local, network, mario, services = app_clients
    services.stt = TimedStt(accurate_on_disk=False)
    chat = services.conversations.create_conversation(user_id=None)
    rid = local.post("/api/record/start", json={"conversation_id": chat["id"], "consent": True, "language": "en"}).json()["id"]
    assert local.post(f"/api/record/{rid}/chunk", data={"index": "0"},
                      files={"audio": ("chunk-0.webm", b"world", "audio/webm")}).status_code == 200
    deadline, body = time.monotonic() + 10, {}
    while time.monotonic() < deadline:
        body = local.get(f"/api/record/{rid}/timeline").json()
        if body["chunks"] and body["chunks"][0]["status"] == "done":
            break
        time.sleep(0.05)
    assert body["chunk_s"] == services.settings.speech.record_chunk_s
    assert [s["text"] for s in body["chunks"][0]["segments"]] == ["hello", "world"]
    audio = local.get(f"/api/record/{rid}/chunks/0/audio")
    assert audio.status_code == 200 and audio.content == b"world" and audio.headers["content-type"] == "audio/webm"
    assert "private" in audio.headers["cache-control"]
    assert local.get(f"/api/record/{rid}/chunks/7/audio").status_code == 404
    for path in (f"/api/record/{rid}/timeline", f"/api/record/{rid}/chunks/0/audio"):
        assert network.get(path, headers=mario).status_code == 404, path


@needs_node
def test_the_player_finds_the_piece_being_played():
    out = run_node("""
const M = await import("__JS__/components/record_player.js");
const chunk = { segments: [{ start: 0, end: 2, text: "a b", words: [[0, 1, " a"], [1, 2, "b"]] },
                           { start: 2, end: 4, text: "c", words: [] }, { start: 4, end: 5, text: "", words: [] }] };
const pieces = M.piecesOf(chunk);
const times = pieces.map((p) => [p.start, p.end]);
console.log(JSON.stringify({ pieces, at: [-1, 0, 0.5, 1, 3.9, 9].map((s) => M.activeIndex(times, s)) }));
""")
    assert [p["text"] for p in out["pieces"]] == ["a", "b", "c"]
    assert out["at"] == [-1, 0, 0, 1, 2, 2]


def test_the_player_is_opened_from_the_end_of_a_recording_and_lazily():
    mode = (JS / "components" / "record_mode.js").read_text(encoding="utf-8")
    assert 'import("./record_player.js")' in mode and "Listen with the transcript" in mode
