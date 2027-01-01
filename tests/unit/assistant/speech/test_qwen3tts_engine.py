"""
Qwen3-TTS, the default engine of new saved voices, and WhisperSpeech medium (engine/assistant/speech/clone_engines.py,
qwen3tts_reference.py, cloned_voice.speak_saved, the helper engine/sandbox/helpers/qwen3tts_tts.py), the model mocked:
  - the engines' order, default and experimental flags; missing environment / helper / models said per engine;
  - a new voice is made for Qwen3-TTS when it is here, else the next engine; old voices keep Chatterbox;
  - the reference clip: short samples whole, long ones cut at a pause; the transcript cached, never an empty one;
  - speak_saved gives each engine its extras and falls back to Chatterbox with the reason;
  - the helper: language names, a ceiling on the frames, ICL with a transcript, x-vector without, one prompt per clip.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import numpy as np
import pytest

from engine.assistant.artifacts.runtime.speech_audio import _samples, encode
from engine.assistant.speech import clone_engines, cloned_voice, qwen3tts_reference
from engine.sandbox.helpers import qwen3tts_tts as helper

RATE = 24000


def _hub(root: Path, files, skip: str = "") -> Path:
    for folder, name in files:
        if name != skip:
            target = root / folder / "snapshots" / "abc" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"model")
    return root


def test_engines_order_default_and_flags(isolated_settings):
    assert clone_engines.ENGINES[0] == clone_engines.DEFAULT == "qwen3tts"
    rows = {row["id"]: row for row in clone_engines.status(isolated_settings, chatterbox_installed=True)}
    assert list(rows) == list(clone_engines.ENGINES)
    assert rows["qwen3tts"]["default"] and not rows["qwen3tts"]["experimental"]
    assert rows["whisperspeech"]["experimental"] and rows["whisperspeech_medium"]["experimental"]
    assert rows["chatterbox"]["available"] and not rows["chatterbox"]["default"]
    assert clone_engines.clean("WhisperSpeech_Medium") == "whisperspeech_medium"
    assert clone_engines.first_usable(("chatterbox", "qwen3tts")) == "qwen3tts"
    assert clone_engines.first_usable(("whisperspeech", "chatterbox")) == "chatterbox"
    assert clone_engines.first_usable(()) == "chatterbox"


def test_qwen3tts_missing_says_why(tmp_path):
    python = tmp_path / "python"
    assert clone_engines.qwen3tts_missing(python, [tmp_path]) == clone_engines.ENVIRONMENT
    python.write_text("")
    assert clone_engines.qwen3tts_missing(python, [tmp_path]) == clone_engines.MODELS
    half = _hub(tmp_path / "half", clone_engines.QWEN3TTS_FILES, skip="speech_tokenizer/model.safetensors")
    assert clone_engines.qwen3tts_missing(python, [half]) == clone_engines.MODELS      # its tokenizer is needed too
    assert clone_engines.qwen3tts_missing(python, [_hub(tmp_path / "all", clone_engines.QWEN3TTS_FILES)]) == ""


def test_whisperspeech_medium_needs_its_own_t2s(tmp_path):
    python, extra = tmp_path / "python", tmp_path / "encodec.th"
    python.write_text("")
    extra.write_bytes(b"x")
    small = _hub(tmp_path / "small", clone_engines.WHISPERSPEECH_FILES)
    assert clone_engines.whisperspeech_missing(python, [small], (extra,)) == ""
    assert clone_engines.whisperspeech_missing(python, [small], (extra,), "whisperspeech_medium") == clone_engines.MODELS
    medium = _hub(small, ((clone_engines.WHISPERSPEECH_REPO, "t2s-v1.95-medium-7lang.model"),))
    assert clone_engines.whisperspeech_missing(python, [medium], (extra,), "whisperspeech_medium") == ""


def test_the_workers_of_the_new_engines(monkeypatch, isolated_settings):
    monkeypatch.setattr(cloned_voice, "_shared", {})
    qwen = cloned_voice.shared_synthesizer("qwen3tts")
    assert qwen._helper == clone_engines.QWEN3TTS_HELPER and qwen._min_free_vram_mb == cloned_voice.QWEN3TTS_MIN_FREE_VRAM_MB
    assert qwen._python == clone_engines.QWEN3TTS_PYTHON
    isolated_settings.speech.qwen3tts_python = "/opt/q/bin/python"
    assert clone_engines.qwen3tts_python(isolated_settings) == Path("/opt/q/bin/python")
    medium = cloned_voice.shared_synthesizer("whisperspeech_medium")
    assert medium._helper == clone_engines.WHISPERSPEECH_HELPER and medium._extra_args == ("t2s-v1.95-medium-7lang.model",)
    assert cloned_voice.shared_synthesizer("whisperspeech")._extra_args == ("t2s-v1.95-small-8lang.model",)


def test_old_voices_keep_chatterbox_and_caches_go_with_the_voice(tmp_path):
    (tmp_path / "old.json").write_text(json.dumps({"consent_declared_at": "x"}), encoding="utf-8")
    (tmp_path / "new.json").write_text(json.dumps({"consent_declared_at": "x", "engine": "qwen3tts"}), encoding="utf-8")
    assert clone_engines.preferred(tmp_path, "old") == "chatterbox"
    assert clone_engines.preferred(tmp_path, "new") == "qwen3tts"
    names = [path.name for path in clone_engines.caches(tmp_path / "me.wav")]
    assert names == ["me.whisperspeech.npy", "me.qwen3tts.wav", "me.qwen3tts.txt"]


# ----- the reference clip ---------------------------------------------------------------------------------------------

def _voice(path: Path, seconds: float, pause_at: float | None = None) -> Path:
    t = np.arange(int(seconds * RATE)) / RATE
    samples = (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    samples[: int(0.5 * RATE)] = 0.0                                    # half a second of silence first
    if pause_at is not None:
        samples[int(pause_at * RATE): int((pause_at + 0.2) * RATE)] = 0.0
    path.write_bytes(encode(samples, RATE))
    return path


def test_a_short_sample_is_the_whole_clip_after_its_silence(tmp_path):
    reference = _voice(tmp_path / "me.wav", 5.0)
    clip, text = qwen3tts_reference.prepare(reference)
    samples, rate = _samples(clip.read_bytes())
    assert clip.name == "me.qwen3tts.wav" and text == "" and rate == RATE
    assert 4.4 < len(samples) / rate < 4.6                             # leading silence gone (50 ms kept)


def test_a_long_sample_is_cut_at_its_pause(tmp_path):
    reference = _voice(tmp_path / "me.wav", 30.0, pause_at=9.0)
    clip, _ = qwen3tts_reference.prepare(reference)
    seconds = len(_samples(clip.read_bytes())[0]) / RATE
    assert qwen3tts_reference.CLIP_MIN_S - 0.5 < seconds <= qwen3tts_reference.CLIP_MAX_S
    assert 8.4 < seconds < 8.8                                          # 9.0-9.2 s pause, minus the 0.45 s lead-in


def test_the_transcript_is_cached_and_never_empty(tmp_path):
    reference = _voice(tmp_path / "me.wav", 5.0)
    heard = []
    _, text = qwen3tts_reference.prepare(reference, lambda wav: heard.append(len(wav)) or "  Ciao   a tutti ")
    assert text == "Ciao a tutti" and (tmp_path / "me.qwen3tts.txt").read_text(encoding="utf-8") == "Ciao a tutti"
    assert qwen3tts_reference.prepare(reference, lambda wav: pytest.fail("transcribed twice"))[1] == "Ciao a tutti"
    other = _voice(tmp_path / "you.wav", 5.0)
    assert qwen3tts_reference.prepare(other, lambda wav: "")[1] == "" and not (tmp_path / "you.qwen3tts.txt").exists()

    def broken(wav):
        raise RuntimeError("no speech model")
    assert qwen3tts_reference.prepare(other, broken)[1] == ""          # the speaker embedding alone, later


def test_an_unreadable_voice_is_its_own_reference(tmp_path):
    reference = tmp_path / "me.wav"
    reference.write_bytes(b"RIFF")
    assert qwen3tts_reference.prepare(reference, lambda wav: "x") == (reference, "")


# ----- speaking a saved voice ---------------------------------------------------------------------------------------

class Worker:
    def __init__(self, fail: str = ""):
        self.fail, self.calls = fail, []

    async def synthesize(self, text, reference, language="en", expressiveness=0.5, cfg_weight=None, **extra):
        self.calls.append((text, Path(reference).name, language, extra))
        if self.fail:
            raise cloned_voice.ClonedVoiceError(self.fail)
        return b"RIFF-" + Path(reference).name.encode()


def _workers(table):
    async def pick(engine):
        return table[engine]
    return pick


def test_qwen3tts_gets_its_clip_and_transcript(tmp_path):
    reference = _voice(tmp_path / "me.wav", 5.0)
    qwen = Worker()
    spoken = asyncio.run(cloned_voice.speak_saved(reference, "Buongiorno.", "it", engine="qwen3tts",
                                                  transcribe=lambda wav: "Ciao", workers=_workers({"qwen3tts": qwen})))
    assert spoken.engine == "qwen3tts" and not spoken.fallback_error and spoken.wav == b"RIFF-me.qwen3tts.wav"
    assert qwen.calls == [("Buongiorno.", "me.qwen3tts.wav", "it", {"reference_text": "Ciao"})]


def test_whisperspeech_medium_gets_the_embedding_cache(tmp_path):
    medium = Worker()
    asyncio.run(cloned_voice.speak_saved(tmp_path / "me.wav", "Hello.", "en", engine="whisperspeech_medium",
                                         workers=_workers({"whisperspeech_medium": medium})))
    assert medium.calls[0][3] == {"embedding": tmp_path / "me.whisperspeech.npy"}


def test_a_failing_engine_falls_back_to_chatterbox_with_the_reason(tmp_path):
    reference = _voice(tmp_path / "me.wav", 5.0)
    table = {"qwen3tts": Worker("CUDA out of memory"), "chatterbox": Worker()}
    spoken = asyncio.run(cloned_voice.speak_saved(reference, "Ciao.", "it", engine="qwen3tts", workers=_workers(table)))
    assert spoken.engine == "chatterbox" and "out of memory" in spoken.fallback_error
    assert table["chatterbox"].calls == [("Ciao.", "me.wav", "it", {})]           # the saved voice itself
    with pytest.raises(cloned_voice.ClonedVoiceError):
        asyncio.run(cloned_voice.speak_saved(reference, "Ciao.", engine="chatterbox",
                                             workers=_workers({"chatterbox": Worker("down")})))


# ----- the helper, the model mocked ---------------------------------------------------------------------------------

class FakeModel:
    def __init__(self):
        self.prompts, self.generated = [], []

    def create_voice_clone_prompt(self, ref_audio, ref_text=None, x_vector_only_mode=False):
        self.prompts.append((ref_audio, ref_text, x_vector_only_mode))
        return ["prompt"]

    def generate_voice_clone(self, text, language, voice_clone_prompt, max_new_tokens):
        self.generated.append((text, language, max_new_tokens))
        return [np.zeros(2400, dtype=np.float32)], 24000


def test_helper_language_names_and_frame_ceiling():
    assert helper.pick_language("it") == "Italian" and helper.pick_language("EN-us") == "English"
    assert helper.pick_language("hi") == helper.AUTO and helper.pick_language(None) == helper.AUTO
    assert helper.max_tokens("") == helper.MIN_TOKENS and helper.max_tokens("x" * 200) == 448
    assert helper.out_of_memory(RuntimeError("CUDA out of memory. Tried to allocate"))


def test_helper_icl_with_a_transcript_xvector_without(tmp_path):
    clip = tmp_path / "me.qwen3tts.wav"
    clip.write_bytes(encode(np.zeros(RATE, dtype=np.float32), RATE))
    model = FakeModel()
    prompts = helper.Prompts(model)
    request = {"text": "Ciao. Come stai?", "reference": str(clip), "output": str(tmp_path / "a.wav"),
               "language": "it", "reference_text": "Buongiorno"}
    assert helper.handle(model, prompts, request) == {"ok": True, "mode": "icl"}
    assert helper.handle(model, prompts, dict(request, output=str(tmp_path / "b.wav"))) == {"ok": True, "mode": "icl"}
    assert model.prompts == [(str(clip), "Buongiorno", False)]                     # one prompt per clip
    assert helper.handle(model, prompts, dict(request, reference_text="")) == {"ok": True, "mode": "xvector"}
    assert model.prompts[-1] == (str(clip), None, True)
    assert all(language == "Italian" for _, language, _ in model.generated)
    samples, rate = _samples((tmp_path / "a.wav").read_bytes())
    assert rate == 24000 and len(samples) == 2400                                 # the pieces joined: one here
    with pytest.raises(SystemExit):
        helper.main(["qwen3tts_tts.py", "only-one-argument"])


def test_the_voice_studio_says_when_chatterbox_read_instead(tmp_path, monkeypatch):
    from engine.assistant.artifacts.runtime import speech
    from engine.assistant.artifacts.runtime import speech_voices as catalogue

    async def fell_back(*args, **kwargs):
        return cloned_voice.Spoken(encode(np.zeros(2400, dtype=np.float32), RATE), "chatterbox", "CUDA out of memory")
    monkeypatch.setattr(cloned_voice, "speak_saved", fell_back)
    monkeypatch.setattr(cloned_voice, "consented_reference", lambda *a: tmp_path / "me.wav")
    synthesizer = speech.EngineSynthesizer(None, tmp_path, "alice", cloned=Worker())
    voice = catalogue.Voice("cloned:me", "Me", "cloned", "multi", code="me", engines=("qwen3tts", "chatterbox"),
                            speaks_with="qwen3tts")
    asyncio.run(synthesizer.speak(voice, "Ciao.", speech.options_of({}, voice)))
    assert "Qwen3-TTS" in synthesizer.notice and "out of memory" in synthesizer.notice
