"""
Voice personalities (personas) and animated companions: persona store, prompt/sampling composition,
speech synthesis with persona voice settings (speed, pitch, saved voices with consent),
the persistent saved-voice worker, the API routes and the expression heuristic of the avatar.
"""

import asyncio
import io
import json
import shutil
import subprocess
import sys
import textwrap
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from engine.assistant.style.behavior_profiles import BehaviorProfileStore
from engine.assistant.style.personas import (
    COMPANION_GUARD_DIRECTIVES, DEFAULT_PERSONA_ID, SPOKEN_STYLE_DIRECTIVES, PersonaStore, clean_voice,
    effective_profile, voice_settings,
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

def test_builtin_personas_and_custom_ones_per_user(tmp_path):
    store = PersonaStore(tmp_path / "personas.json")
    ids = {p.id for p in store.list(None)}
    assert {"assistant", "storyteller", "teacher", "coach", "calm-guide", "comedian", "debate-partner"} <= ids
    assert all(p.builtin for p in store.list(None))

    mine = store.upsert({"label": "Space explorer", "directives": "You love stars.", "speed": 9, "pitch": 0.1,
                         "expressiveness": 3, "avatar": {"character": "dragon", "color": "red"},
                         "options": {"temperature": 0.7, "evil": 1}}, "alice")
    assert mine.id == "space-explorer" and mine.owner == "alice"
    assert (mine.speed, mine.pitch, mine.expressiveness) == (2.0, 0.7, 1.0)          # clamped
    assert mine.avatar == {"character": "orb", "color": "#10a37f"}                     # unknown values replaced
    assert mine.options == {"temperature": 0.7}
    # Another user neither sees nor changes nor deletes it
    assert store.get(mine.id, "bob") is None
    assert mine.id not in {p.id for p in store.list("bob")}
    with pytest.raises(ValueError):
        store.upsert({"id": mine.id, "label": "Hijack"}, "bob")
    assert not store.delete(mine.id, "bob")
    # Same name again: a new id, not an overwrite
    assert store.upsert({"label": "Space explorer"}, "alice").id == "space-explorer-2"
    # Saved to disk and reloaded
    reloaded = PersonaStore(tmp_path / "personas.json")
    assert reloaded.get("space-explorer", "alice").directives == "You love stars."
    # Built-ins cannot be changed or deleted
    with pytest.raises(ValueError):
        store.upsert({"id": "coach", "label": "Coach"}, None)
    assert not store.delete("coach", None)
    assert store.delete(mine.id, "alice")
    assert store.delete_user("alice") == 1
    assert "space-explorer-2" not in {p.id for p in store.list("alice")}


def test_voice_references_are_sanitised():
    assert clean_voice("saved:My Voice!") == "saved:my_voice"
    assert clean_voice("saved:") == ""
    assert clean_voice("paola") == "paola"
    assert clean_voice("../../etc/passwd") == "....etcpasswd"     # never a path: only a name to look up


# --------------------------------------------------------------------------- #
# Composition with the behaviour profile
# --------------------------------------------------------------------------- #

def test_effective_profile_applies_persona_and_spoken_style(tmp_path):
    profiles = BehaviorProfileStore(tmp_path / "profiles.json")
    personas = PersonaStore(tmp_path / "personas.json")

    # No persona (or the default one): the chat's profile unchanged
    assert effective_profile(profiles, personas, "concise", None, None) is profiles.get("concise")
    assert effective_profile(profiles, personas, "concise", DEFAULT_PERSONA_ID, None) is profiles.get("concise")

    # A persona: its directives and the companion guard are appended, its options on top
    storyteller = effective_profile(profiles, personas, "concise", "storyteller", None)
    assert profiles.get("concise").directives in storyteller.directives
    assert "storyteller" in storyteller.directives and COMPANION_GUARD_DIRECTIVES in storyteller.directives
    assert storyteller.options["temperature"] == 0.95
    assert profiles.get("concise").directives == "Answer as briefly as possible: no preambles, no final recaps."   # not mutated

    # A persona with its own base profile replaces the chat's one
    teacher = effective_profile(profiles, personas, "creative", "teacher", None)
    assert profiles.get("precise").directives in teacher.directives
    assert profiles.get("creative").directives not in teacher.directives

    # Voice conversation: spoken style, also without a persona
    spoken = effective_profile(profiles, personas, "balanced", None, None, voice_mode=True)
    assert SPOKEN_STYLE_DIRECTIVES in spoken.directives

    # Another user's persona is ignored
    personas.upsert({"label": "Pirate", "directives": "Talk like a pirate."}, "alice")
    assert "pirate" not in effective_profile(profiles, personas, "balanced", "pirate", "bob").directives.lower()
    assert voice_settings(None) == {"voice": "", "speed": 1.0, "pitch": 1.0, "expressiveness": 0.5}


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


def register(client, username):
    response = client.post("/api/auth/register", json={"username": username, "password": "segreta123-test-passphrase", "display_name": username})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def test_persona_routes(client):
    alice = register(client, "alice")
    bob = register(client, "bobby")
    listed = client.get("/api/personas", headers=alice).json()
    assert any(p["id"] == "storyteller" and p["builtin"] for p in listed)

    created = client.post("/api/personas", headers=alice, json={
        "label": "Robo friend", "directives": "Beep politely.", "avatar": {"character": "robot", "color": "#336699"},
        "speed": 1.1}).json()
    assert created["avatar"] == {"character": "robot", "color": "#336699"}
    assert created["id"] not in {p["id"] for p in client.get("/api/personas", headers=bob).json()}
    assert client.delete(f"/api/personas/{created['id']}", headers=bob).json() == {"deleted": False}

    # Saved voice without consent: refused
    response = client.post("/api/personas", headers=alice, json={"label": "Clone", "voice": "saved:someone"})
    assert response.status_code == 400
    voices = client.get("/api/personas/voices", headers=alice).json()
    assert "robot" in voices["characters"] and isinstance(voices["builtin"], list)
    assert client.delete(f"/api/personas/{created['id']}", headers=alice).json() == {"deleted": True}


def test_synthesis_uses_the_persona_voice_settings(client, monkeypatch):
    services = client.app.state.services
    calls = []

    def fake_synthesize(text, voice=None, speed=1.0, pitch=1.0):
        calls.append((text, voice, speed, pitch))
        return make_wav()

    monkeypatch.setattr(services.tts, "synthesize", fake_synthesize)
    monkeypatch.setattr(services.tts, "available_voices", lambda: ["paola"])
    response = client.post("/api/speech/synthesize", json={"text": "Once upon a time", "voice": "paola", "persona": "storyteller"})
    assert response.status_code == 200 and response.headers["content-type"] == "audio/wav"
    assert calls[-1] == ("Once upon a time", "paola", 0.92, 0.97)
    # Editor preview: explicit overrides
    client.post("/api/speech/synthesize", json={"text": "Hi", "voice": "paola", "speed": 1.5, "pitch": 1.1})
    assert calls[-1] == ("Hi", "paola", 1.5, 1.1)
    # Without persona: natural voice as before
    client.post("/api/speech/synthesize", json={"text": "Hi", "voice": "paola"})
    assert calls[-1] == ("Hi", "paola", 1.0, 1.0)


def test_saved_voice_persona_falls_back_to_piper(client, monkeypatch, isolated_settings):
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
    monkeypatch.setattr("engine.api.routes.integrations.personas.any_installed", lambda: True)
    monkeypatch.setattr(services.tts, "synthesize", lambda text, voice=None, speed=1.0, pitch=1.0: make_wav())

    assert client.get("/api/personas/voices").json()["saved"] == [{"id": "saved:me", "name": "me"}]
    persona = client.post("/api/personas", json={"label": "Me", "voice": "saved:me", "expressiveness": 0.8}).json()
    response = client.post("/api/speech/synthesize", json={"text": "**Hello**", "persona": persona["id"], "language": "it"})
    assert response.headers.get("x-voice") == "saved" and response.headers.get("x-voice-engine") == "chatterbox"
    assert worker.seen == ("Hello", "me.wav", "it", 0.8)
    response = client.post("/api/speech/synthesize", json={"text": "Broken worker", "persona": persona["id"]})
    assert response.status_code == 200 and response.headers.get("x-voice-fallback") == "1"


def test_chat_request_carries_persona_and_conversation_remembers_it(services):
    from engine.agents.chat.runner import ChatTurnRequest
    from engine.api.routes.chat.chat import ChatBody

    request = ChatTurnRequest(**ChatBody(message="hi", persona="coach", voice_mode=True).model_dump())
    assert request.persona == "coach" and request.voice_mode
    chat = services.conversations.create_conversation(model="m")
    updated = services.conversations.update_conversation(chat["id"], persona="coach")
    assert updated["persona"] == "coach"
    assert services.conversations.get_conversation(chat["id"])["persona"] == "coach"


# --------------------------------------------------------------------------- #
# Interface: expression heuristic (pure module, run with node)
# --------------------------------------------------------------------------- #

@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_companion_expression_heuristic():
    module = (PROJECT_ROOT / "interface" / "js" / "components" / "companion_mood.js").as_uri()
    script = (f'import {{ detectExpression }} from "{module}";\n'
              'const cases = ["Great, well done! 🎉", "I am sorry, unfortunately it failed.", "Wow, that is incredible!?",'
              ' "Hmm, it depends on the context.", "The file is in the folder.", "Mi dispiace, purtroppo no.", ""];\n'
              'console.log(JSON.stringify(cases.map(detectExpression)));')
    result = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == ["happy", "sad", "surprised", "thoughtful", "neutral", "sad", "neutral"]
