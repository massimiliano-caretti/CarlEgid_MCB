"""
CarlEgid's voice setting (engine/assistant/style/personas.py): the one default setting, an account's entries taken out
of an earlier version's file, the spoken style of a voice turn; speech synthesis with speed, pitch and saved voices
(with consent), the persistent saved-voice worker, the API routes.
"""

import asyncio
import io
import json
import sys
import textwrap
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from engine.assistant.style.behavior_profiles import BehaviorProfileStore
from engine.assistant.style.personas import (
    DEFAULT_PERSONA, DEFAULT_PERSONA_ID, SPOKEN_STYLE_DIRECTIVES, PersonaStore, effective_profile, voice_settings,
)

PROJECT_ROOT = Path(__file__).resolve().parents[4]


def make_wav(rate=22050, frames=2205) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(rate)
        wav_file.writeframes(b"\x01\x00" * frames)
    return buffer.getvalue()


# --------------------------------------------------------------------------- #
# Store
# --------------------------------------------------------------------------- #

def test_there_is_one_setting_and_an_earlier_id_reads_as_none(tmp_path):
    store = PersonaStore(tmp_path / "personas.json")
    assert store.list(None) == store.list("alice") == [DEFAULT_PERSONA]
    assert store.get(DEFAULT_PERSONA_ID) is DEFAULT_PERSONA
    assert store.get("storyteller") is None and store.get(None) is None
    assert DEFAULT_PERSONA.avatar == {"character": "orb", "color": "#10a37f"}
    assert not (tmp_path / "personas.json").exists()


def test_a_deleted_account_leaves_an_earlier_file(tmp_path):
    path = tmp_path / "personas.json"
    store = PersonaStore(path)
    assert store.delete_user("alice") == 0 and not path.exists()
    entries = [{"id": "one", "owner": "alice"}, {"id": "two", "owner": "bob"}, {"id": "three", "owner": "alice"}]
    path.write_text(json.dumps(entries), encoding="utf-8")
    assert store.delete_user("carol") == 0 and json.loads(path.read_text(encoding="utf-8")) == entries
    assert store.delete_user("alice") == 2
    assert json.loads(path.read_text(encoding="utf-8")) == [{"id": "two", "owner": "bob"}]
    path.write_text("[{broken", encoding="utf-8")
    assert store.delete_user("bob") == 0 and path.read_text(encoding="utf-8") == "[{broken"     # never rewritten


# --------------------------------------------------------------------------- #
# Composition with the behaviour profile
# --------------------------------------------------------------------------- #

def test_effective_profile_adds_the_spoken_style_only_by_voice(tmp_path):
    profiles = BehaviorProfileStore(tmp_path / "profiles.json")
    concise = profiles.get("concise")
    assert effective_profile(profiles, "concise", None) is concise                # nothing to add: the same object
    spoken = effective_profile(profiles, "concise", None, voice_mode=True)
    assert spoken.directives == f"{concise.directives}\n\n{SPOKEN_STYLE_DIRECTIVES}"
    assert spoken.options == concise.options
    assert concise.directives == "Answer as briefly as possible: no preambles, no final recaps."   # not mutated
    assert SPOKEN_STYLE_DIRECTIVES in effective_profile(profiles, "balanced", None, voice_mode=True).directives
    assert voice_settings() == {"voice": "", "speed": 1.0, "pitch": 1.0, "expressiveness": 0.5}


# --------------------------------------------------------------------------- #
# Speech synthesis: speed and pitch
# --------------------------------------------------------------------------- #

def test_pitch_shift_changes_rate_not_samples():
    from engine.assistant.speech.text_to_speech import shift_pitch

    shifted = shift_pitch(make_wav(22050, 1000), 1.2)
    with wave.open(io.BytesIO(shifted), "rb") as wav_file:
        assert wav_file.getframerate() == 26460
        assert wav_file.getnframes() == 1000


def test_piper_length_scale_from_speed_and_pitch():
    from engine.assistant.speech.text_to_speech import TextToSpeech

    class Voice:
        class config:
            length_scale = 1.0

    assert TextToSpeech._synthesis_config(Voice, 1.0, 1.0) is None
    config = TextToSpeech._synthesis_config(Voice, 2.0, 1.0)
    pytest.importorskip("piper")
    assert config.length_scale == pytest.approx(0.5)
    # Higher pitch is played faster: the length scale compensates so the tempo stays the speed asked
    assert TextToSpeech._synthesis_config(Voice, 1.0, 1.2).length_scale == pytest.approx(1.2)


def test_expressiveness_maps_to_chatterbox_cfg():
    sys.path.insert(0, str(PROJECT_ROOT / "engine" / "sandbox" / "helpers"))
    try:
        import voice_clone
    finally:
        sys.path.pop(0)
    assert voice_clone.cfg_for(0.5) == 0.5 and voice_clone.cfg_for(0.2) == 0.5
    assert voice_clone.cfg_for(1.0) == pytest.approx(0.3)


# --------------------------------------------------------------------------- #
# Persistent saved-voice worker (with a fake helper that speaks the same protocol)
# --------------------------------------------------------------------------- #

FAKE_HELPER = textwrap.dedent('''
    import json, sys, wave
    print("library noise that must be ignored", flush=True)
    print("@@RESULT " + json.dumps({"ready": True}), flush=True)
    for line in sys.stdin:
        request = json.loads(line)
        if request["text"] == "fail":
            print("@@RESULT " + json.dumps({"ok": False, "error": "boom"}), flush=True)
            continue
        with wave.open(request["output"], "wb") as out:
            out.setnchannels(1); out.setsampwidth(2); out.setframerate(24000)
            out.writeframes(b"\\x00\\x00" * int(request["exaggeration"] * 1000))
        print("@@RESULT " + json.dumps({"ok": True}), flush=True)
''')


def test_cloned_voice_worker_protocol(tmp_path, monkeypatch):
    from engine.assistant.speech import cloned_voice

    helper = tmp_path / "fake_helper.py"
    helper.write_text(FAKE_HELPER, encoding="utf-8")

    async def no_gpu():
        class Memory:
            available, free_mb = False, 0
        return Memory()

    monkeypatch.setattr(cloned_voice, "query_gpu_memory", no_gpu)

    async def scenario():
        synth = cloned_voice.ClonedVoiceSynthesizer(Path(sys.executable), helper, idle_shutdown_s=0.2)
        audio = await synth.synthesize("Hello there.", tmp_path / "ref.wav", "en", 0.5)
        with wave.open(io.BytesIO(audio), "rb") as wav_file:
            assert wav_file.getnframes() == 500
        process = synth._process
        await synth.synthesize("Again.", tmp_path / "ref.wav", "en", 1.0)
        assert synth._process is process                          # the model stays loaded between sentences
        with pytest.raises(cloned_voice.ClonedVoiceError):
            await synth.synthesize("fail", tmp_path / "ref.wav")
        await asyncio.sleep(0.5)                                  # idle: the worker is stopped
        assert synth._process is None and process.returncode is not None

    asyncio.run(scenario())


def test_saved_voices_need_consent(tmp_path):
    from engine.assistant.speech.cloned_voice import ClonedVoiceError, consented_reference, consented_voices

    folder = tmp_path / "voices" / "alice"
    folder.mkdir(parents=True)
    (folder / "mine.wav").write_bytes(make_wav())
    (folder / "mine.json").write_text(json.dumps({"consent_declared_at": "2026-01-01T00:00:00"}), encoding="utf-8")
    (folder / "unconsented.wav").write_bytes(make_wav())
    assert consented_voices(tmp_path, "alice") == ["mine"]
    assert consented_reference(tmp_path, "alice", "mine") == folder / "mine.wav"
    for name in ("unconsented", "missing", "../alice/mine"):
        with pytest.raises(ClonedVoiceError):
            consented_reference(tmp_path, "bob" if name == "missing" else "alice", name)


# --------------------------------------------------------------------------- #
# API
# --------------------------------------------------------------------------- #

@pytest.fixture()
def client(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as test_client:
        yield test_client


def test_the_setting_is_read_only(client):
    listed = client.get("/api/personas").json()
    assert [entry["id"] for entry in listed] == [DEFAULT_PERSONA_ID] and listed[0]["builtin"]
    assert client.post("/api/personas", json={"label": "Mine"}).status_code == 405
    assert client.get("/api/personas/voices").status_code == 404


def test_synthesis_uses_the_speed_and_pitch_asked(client, monkeypatch):
    services = client.app.state.services
    calls = []

    def fake_synthesize(text, voice=None, speed=1.0, pitch=1.0):
        calls.append((text, voice, speed, pitch))
        return make_wav()

    monkeypatch.setattr(services.tts, "synthesize", fake_synthesize)
    monkeypatch.setattr(services.tts, "available_voices", lambda: ["paola"])
    # An older client still names an earlier setting: accepted, the natural voice
    response = client.post("/api/speech/synthesize", json={"text": "Once upon a time", "voice": "paola", "persona": "storyteller"})
    assert response.status_code == 200 and response.headers["content-type"] == "audio/wav"
    assert calls[-1] == ("Once upon a time", "paola", 1.0, 1.0)
    # A preview with explicit values
    client.post("/api/speech/synthesize", json={"text": "Hi", "voice": "paola", "speed": 1.5, "pitch": 1.1})
    assert calls[-1] == ("Hi", "paola", 1.5, 1.1)
    # Nothing asked: the natural voice
    client.post("/api/speech/synthesize", json={"text": "Hi", "voice": "paola"})
    assert calls[-1] == ("Hi", "paola", 1.0, 1.0)


def test_a_saved_voice_falls_back_to_piper(client, monkeypatch, isolated_settings):
    from engine.assistant.speech import cloned_voice

    services = client.app.state.services
    folder = isolated_settings.paths.data_dir / "voices"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "me.wav").write_bytes(make_wav())
    (folder / "me.json").write_text(json.dumps({"consent_declared_at": "2026-01-01T00:00:00"}), encoding="utf-8")

    class Installed(cloned_voice.ClonedVoiceSynthesizer):
        installed = True

        async def synthesize(self, text, reference, language="en", expressiveness=0.5, cfg_weight=None, **extra):
            self.seen = (text, reference.name, language, expressiveness)
            if text == "Broken worker":
                raise cloned_voice.ClonedVoiceError("worker down")
            return make_wav(24000)

    worker = Installed()
    async def only(engine):                     # the voice was saved for Chatterbox (no "engine" in its record)
        assert engine == "chatterbox"
        return worker
    monkeypatch.setattr(cloned_voice, "exclusive", only)
    monkeypatch.setattr(services.tts, "synthesize", lambda text, voice=None, speed=1.0, pitch=1.0: make_wav())

    response = client.post("/api/speech/synthesize", json={"text": "**Hello**", "voice": "saved:me", "language": "it",
                                                           "expressiveness": 0.8})
    assert response.headers.get("x-voice") == "saved" and response.headers.get("x-voice-engine") == "chatterbox"
    assert worker.seen == ("Hello", "me.wav", "it", 0.8)
    response = client.post("/api/speech/synthesize", json={"text": "Broken worker", "voice": "saved:me"})
    assert response.status_code == 200 and response.headers.get("x-voice-fallback") == "1"


def test_an_earlier_id_in_a_request_or_a_chat_is_kept_as_it_is(services):
    from engine.agents.chat.runner import ChatTurnRequest
    from engine.api.routes.chat.chat import ChatBody

    request = ChatTurnRequest(**ChatBody(message="hi", persona="coach", voice_mode=True).model_dump())
    assert request.persona == "coach" and request.voice_mode
    chat = services.conversations.create_conversation(model="m")
    updated = services.conversations.update_conversation(chat["id"], persona="coach")
    assert updated["persona"] == "coach"
    assert services.conversations.get_conversation(chat["id"])["persona"] == "coach"
