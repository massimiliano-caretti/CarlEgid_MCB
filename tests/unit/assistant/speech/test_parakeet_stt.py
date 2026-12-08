"""
Parakeet-TDT-0.6B-v3 as an optional speech-to-text engine (engine/assistant/speech/parakeet_worker.py, helper
engine/sandbox/helpers/parakeet_stt.py): the worker's JSON-lines protocol against a fake helper, the usability checks,
the device choice, the setting per quality, the word times reaching transcribe_words, and the fallback to
faster-whisper (logged once, given up after GIVE_UP_AFTER failures in a row). No model, no torch.
"""

from __future__ import annotations

import importlib.util
import logging
import sys
import textwrap
import time
from pathlib import Path

import numpy as np
import pytest

from engine.assistant.speech import parakeet_worker, speech_to_text
from engine.assistant.speech.parakeet_worker import ParakeetError, ParakeetWorker
from engine.assistant.speech.speech_to_text import ACCURATE, FAST
from tests.unit.assistant.speech.test_speech_sttquality_choice import FakeWhisper, speech_service

ROOT = Path(__file__).resolve().parents[4]
HELPER_FILE = ROOT / "engine" / "sandbox" / "helpers" / "parakeet_stt.py"

FAKE_HELPER = textwrap.dedent('''
    import json, sys
    import numpy as np

    def answer(data):
        sys.stdout.write("@@RESULT " + json.dumps(data) + "\\n")
        sys.stdout.flush()

    folder, device = sys.argv[2], sys.argv[3]
    print("a library talking on stdout")              # ignored: only @@RESULT lines count
    if folder.endswith("broken"):
        answer({"ready": False, "error": "no Parakeet here"})
        sys.exit(0)
    answer({"ready": True, "device": device})
    for line in sys.stdin:
        request = json.loads(line)
        if request.get("chunk_s") == 13:
            answer({"ok": False, "error": "bad audio"})
            continue
        if request.get("chunk_s") == 14:
            sys.exit(3)
        seconds = np.fromfile(request["audio"], dtype=np.float32).size / 16000
        answer({"ok": True, "seconds": 0.01, "segments": [
            {"start": 0.0, "end": seconds, "text": "Ciao mondo.", "words": [[0.0, 0.4, "Ciao"], [0.4, seconds, "mondo."]]}]})
''')


def model_folder(root: Path, name: str = "parakeet") -> Path:
    folder = root / name
    folder.mkdir(parents=True, exist_ok=True)
    for file in ("model.safetensors", "config.json", "tokenizer.json"):
        (folder / file).write_text("{}", encoding="utf-8")
    return folder


@pytest.fixture
def fake_helper(tmp_path):
    path = tmp_path / "fake_parakeet.py"
    path.write_text(FAKE_HELPER, encoding="utf-8")
    return path


def worker(tmp_path, fake_helper, name="parakeet", idle_s=0.0, device="cpu"):
    return ParakeetWorker(Path(sys.executable), model_folder(tmp_path, name), helper=fake_helper, idle_s=idle_s,
                          device=device, free_vram=lambda: None)


# -- usability, language, device -------------------------------------------------------------------------------------

def test_missing_names_what_is_not_there(tmp_path, fake_helper):
    folder = model_folder(tmp_path)
    assert parakeet_worker.missing(tmp_path / "no_python", folder, fake_helper) == parakeet_worker.ENVIRONMENT
    assert parakeet_worker.missing(Path(sys.executable), folder, tmp_path / "none.py") == parakeet_worker.HELPER_MISSING
    assert parakeet_worker.missing(Path(sys.executable), tmp_path / "empty", fake_helper) == parakeet_worker.MODELS
    (folder / "tokenizer.json").unlink()
    assert parakeet_worker.missing(Path(sys.executable), folder, fake_helper) == parakeet_worker.MODELS
    (folder / "tokenizer_config.json").write_text("{}", encoding="utf-8")
    assert parakeet_worker.missing(Path(sys.executable), folder, fake_helper) == ""


def test_the_languages_it_speaks():
    assert parakeet_worker.speaks("it") and parakeet_worker.speaks("en-US") and parakeet_worker.speaks("pt_BR")
    assert parakeet_worker.speaks("") and parakeet_worker.speaks(None)          # detected by the model
    assert not parakeet_worker.speaks("ja") and not parakeet_worker.speaks("zh")
    assert len(parakeet_worker.LANGUAGES) == 25


def test_device_auto_takes_the_gpu_only_with_room():
    assert parakeet_worker.choose_device("cpu", lambda: 99999) == "cpu"
    assert parakeet_worker.choose_device("cuda", lambda: None) == "cuda"
    assert parakeet_worker.choose_device("auto", lambda: None) == "cpu"
    assert parakeet_worker.choose_device("auto", lambda: parakeet_worker.MIN_FREE_VRAM_MB) == "cuda"
    assert parakeet_worker.choose_device("", lambda: parakeet_worker.MIN_FREE_VRAM_MB - 1) == "cpu"


# -- the worker's protocol -------------------------------------------------------------------------------------------

def test_worker_transcribes_and_stays_loaded(tmp_path, fake_helper):
    parakeet = worker(tmp_path, fake_helper)
    try:
        first = parakeet.transcribe(np.zeros(16000 * 2, dtype=np.float32))
        process = parakeet._process
        second = parakeet.transcribe(np.zeros(16000, dtype=np.float32))
        assert parakeet._process is process and parakeet.running and parakeet.device == "cpu"
    finally:
        parakeet.stop()
    assert first[0]["text"] == "Ciao mondo." and first[0]["end"] == 2.0
    assert second[0]["words"][1] == [0.4, 1.0, "mondo."]
    assert not parakeet.running and parakeet.device == ""


def test_worker_errors_become_parakeet_errors(tmp_path, fake_helper):
    parakeet = worker(tmp_path, fake_helper)
    try:
        with pytest.raises(ParakeetError, match="bad audio"):
            parakeet.transcribe(np.zeros(160, dtype=np.float32), chunk_s=13)
        assert parakeet.running                                     # one bad request never stops it
        with pytest.raises(ParakeetError, match="exited"):
            parakeet.transcribe(np.zeros(160, dtype=np.float32), chunk_s=14)
        assert not parakeet.running
        assert parakeet.transcribe(np.zeros(160, dtype=np.float32))  # a new worker for the next request
    finally:
        parakeet.stop()


def test_a_worker_that_cannot_load_says_why(tmp_path, fake_helper):
    parakeet = worker(tmp_path, fake_helper, name="broken")
    with pytest.raises(ParakeetError, match="no Parakeet here"):
        parakeet.transcribe(np.zeros(160, dtype=np.float32))
    assert not parakeet.running and parakeet.warm() is False


def test_a_missing_model_is_refused_before_any_process(tmp_path, fake_helper):
    parakeet = ParakeetWorker(Path(sys.executable), tmp_path / "nothing", helper=fake_helper)
    with pytest.raises(ParakeetError, match="models"):
        parakeet.transcribe(np.zeros(160, dtype=np.float32))
    assert parakeet._process is None


def test_idle_stop_and_release(tmp_path, fake_helper):
    parakeet = worker(tmp_path, fake_helper, idle_s=0.2)
    assert parakeet.warm() and parakeet.running
    deadline = time.monotonic() + 5
    while parakeet.running and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not parakeet.running                                     # stopped after the idle time
    assert parakeet.warm() and parakeet.release() == 1 and parakeet.release() == 0


def test_auto_device_asks_the_gpu_memory(tmp_path, fake_helper):
    parakeet = ParakeetWorker(Path(sys.executable), model_folder(tmp_path), helper=fake_helper, idle_s=0,
                              device="auto", free_vram=lambda: 8000)
    try:
        parakeet.warm()
        assert parakeet.device == "cuda"                            # the fake helper echoes the device it was given
    finally:
        parakeet.stop()


# -- the helper's pure parts (no torch) ------------------------------------------------------------------------------

def helper_module():
    spec = importlib.util.spec_from_file_location("parakeet_stt_helper", HELPER_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeTokenizer:
    pieces = {1: "▁Ciao", 2: "▁mon", 3: "do", 4: ".", 5: "▁come", 6: "▁stai", 7: "?"}

    def convert_ids_to_tokens(self, ids):
        return [self.pieces[i] for i in ids]

    def decode(self, ids, skip_special_tokens=True):
        return "".join(self.pieces[i] for i in ids).replace("▁", " ")


def test_helper_turns_tdt_durations_into_word_times_and_segments():
    helper = helper_module()
    ids, starts, spans = [1, 2, 3, 4, 5, 6, 7], [0, 5, 7, 9, 30, 33, 36], [4, 2, 2, 1, 3, 3, 1]
    words = helper.words_of(FakeTokenizer(), ids, starts, spans, 0.08, 10.0)
    assert [w[2] for w in words] == ["Ciao", "mondo.", "come", "stai?"]
    assert words[0] == [10.0, 10.32, "Ciao"] and words[1] == [10.4, 10.8, "mondo."]
    segments = helper.segments_of(words)
    assert [s["text"] for s in segments] == ["Ciao mondo.", "come stai?"]
    assert segments[1]["start"] == 12.4


def test_helper_cuts_long_audio_at_a_quiet_moment():
    helper = helper_module()
    samples = np.ones(16000 * 25, dtype=np.float32)
    samples[16000 * 8: 16000 * 8 + 1600] = 0.0                       # a pause at 8 s, inside the search window
    cuts = helper.cut_points(samples, 10.0)
    assert cuts[0] == 0 and cuts[-1] == samples.size
    assert abs(cuts[1] - (16000 * 8 + 800)) <= 1600
    assert all(b - a <= 16000 * 10 for a, b in zip(cuts, cuts[1:]))
    assert helper.cut_points(np.ones(16000, dtype=np.float32), 10.0) == [0, 16000]


# -- SpeechToText with the setting -----------------------------------------------------------------------------------

class FakeWorker:
    def __init__(self, fail=False, reason=""):
        self.fail, self.reason, self.calls = fail, reason, 0
        self.running = False

    def missing(self):
        return self.reason

    def transcribe(self, samples):
        self.calls += 1
        if self.fail:
            raise ParakeetError("worker crashed")
        return [{"start": 0.0, "end": 1.2, "text": "Ciao mondo.", "words": [[0.0, 0.5, "Ciao"], [0.5, 1.2, "mondo."]]}]

    def warm(self):
        self.running = True
        return True

    def release(self):
        was, self.running = int(self.running), False
        return was


def stt_with(monkeypatch, tmp_path, fake, **settings):
    stt = speech_service(monkeypatch, tmp_path, **settings)
    stt._parakeet = fake
    return stt


def test_off_by_default_everything_is_whisper(monkeypatch, tmp_path):
    from engine.core.settings import SpeechSettings

    assert SpeechSettings().stt_parakeet == "off"
    fake = FakeWorker()
    stt = stt_with(monkeypatch, tmp_path, fake)
    assert stt.engine(FAST) == stt.engine(ACCURATE) == speech_to_text.WHISPER
    assert stt.transcribe(b"x") == "small" and fake.calls == 0


@pytest.mark.parametrize("choice, fast, accurate", [("fast", "parakeet", "whisper"), ("accurate", "whisper", "parakeet"),
                                                     ("both", "parakeet", "parakeet"), ("BOTH", "parakeet", "parakeet")])
def test_the_setting_chooses_per_quality(monkeypatch, tmp_path, choice, fast, accurate):
    stt = stt_with(monkeypatch, tmp_path, FakeWorker(), stt_parakeet=choice)
    assert (stt.engine(FAST), stt.engine(ACCURATE)) == (fast, accurate)
    names = {"parakeet": parakeet_worker.LABEL}
    assert stt.model_name(FAST) == names.get(fast, "small")
    assert stt.model_name(ACCURATE) == names.get(accurate, "large-v3")


def test_parakeet_transcribes_with_word_times(monkeypatch, tmp_path):
    stt = stt_with(monkeypatch, tmp_path, FakeWorker(), stt_parakeet="both")
    assert stt.real_time_factor(FAST) == (0.3, False)                # its default before a measurement
    assert stt.transcribe(b"x") == "Ciao mondo."
    assert stt.real_time_factor(FAST)[1]                             # 60 s of audio: measured
    assert stt.transcribe_segments(b"x", quality=ACCURATE) == [(0.0, 1.2, "Ciao mondo.")]
    assert stt.transcribe_words(b"x") == [(0.0, 1.2, "Ciao mondo.", [(0.0, 0.5, " Ciao"), (0.5, 1.2, " mondo.")])]
    assert FakeWhisper.created == []                                # faster-whisper never loaded
    assert stt.fast_model_on_disk() and stt.model_available(ACCURATE) and stt.uses_fast_model(ACCURATE)
    assert stt.speed_key(FAST) == f"{parakeet_worker.LABEL}|auto"
    assert stt.preload() and stt.parakeet_running() == 1 and stt.release_parakeet() == 1


def test_a_language_it_does_not_speak_goes_to_whisper(monkeypatch, tmp_path):
    fake = FakeWorker()
    stt = stt_with(monkeypatch, tmp_path, fake, stt_parakeet="both")
    assert stt.transcribe(b"x", language="ja") == "small" and fake.calls == 0
    assert stt.transcribe(b"x", language="it") == "Ciao mondo." and fake.calls == 1


def test_not_usable_here_means_whisper_logged_once(monkeypatch, tmp_path, caplog):
    stt = stt_with(monkeypatch, tmp_path, FakeWorker(reason=parakeet_worker.MODELS), stt_parakeet="both")
    with caplog.at_level(logging.DEBUG, logger=speech_to_text.__name__):
        assert stt.model_name(FAST) == "small" and stt.transcribe(b"x") == "small"
        assert stt.model_name(ACCURATE) == "large-v3"
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1 and "not usable here" in warnings[0].getMessage()


def test_a_failure_falls_back_to_whisper_and_gives_up_after_three(monkeypatch, tmp_path, caplog):
    fake = FakeWorker(fail=True)
    stt = stt_with(monkeypatch, tmp_path, fake, stt_parakeet="fast")
    with caplog.at_level(logging.DEBUG, logger=speech_to_text.__name__):
        results = [stt.transcribe(b"x") for _ in range(5)]
    assert results == ["small"] * 5
    assert fake.calls == speech_to_text.GIVE_UP_AFTER                # not asked again after giving up
    assert stt.engine(FAST) == speech_to_text.WHISPER and stt.model_name(FAST) == "small"
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert sum("failed, faster-whisper" in w for w in warnings) == 1   # the failure itself is a warning once
    assert any("until the engine restarts" in w for w in warnings)


def test_a_success_resets_the_failure_count(monkeypatch, tmp_path):
    fake = FakeWorker(fail=True)
    stt = stt_with(monkeypatch, tmp_path, fake, stt_parakeet="both")
    stt.transcribe(b"x")
    stt.transcribe(b"x")
    fake.fail = False
    assert stt.transcribe(b"x") == "Ciao mondo." and stt._parakeet_failures == 0


def test_accurate_fallback_without_the_large_whisper_reads_with_the_fast_one(monkeypatch, tmp_path):
    stt = stt_with(monkeypatch, tmp_path, FakeWorker(fail=True), stt_parakeet="accurate")
    monkeypatch.setattr(speech_to_text, "local_model_path", lambda name: "/models/x" if name == "small" else None)
    assert stt.model_name(ACCURATE) == parakeet_worker.LABEL and stt.model_available(ACCURATE)
    assert stt.transcribe(b"x", quality=ACCURATE) == "small"


def test_the_worker_is_built_from_the_settings(monkeypatch, tmp_path):
    from engine.assistant.speech.speech_to_text import SpeechToText
    from engine.core.settings import SpeechSettings

    folder = model_folder(tmp_path)
    stt = SpeechToText(SpeechSettings(stt_parakeet="both", parakeet_python=sys.executable, parakeet_model=str(folder),
                                      parakeet_device="cpu", stt_fast_idle_s=12))
    built = stt.parakeet_worker()
    assert built._python == Path(sys.executable) and built._folder == folder
    assert built._device_setting == "cpu" and built._idle_s == 12
    default = SpeechToText(SpeechSettings(), models_dir=tmp_path / "models").parakeet_worker()
    assert default._python == parakeet_worker.PYTHON
    assert default.folder == tmp_path / "models" / "parakeet-tdt-0.6b-v3"      # <paths.models_dir>/<the model>


def test_the_default_model_folder_follows_paths_models_dir(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from engine.core import settings as settings_module

    engine = SimpleNamespace(paths=SimpleNamespace(models_dir=tmp_path / "shared models"))
    monkeypatch.setattr(settings_module, "get_settings", lambda: engine)
    assert parakeet_worker.model_dir() == tmp_path / "shared models" / parakeet_worker.MODEL_FOLDER
    assert ParakeetWorker().folder == tmp_path / "shared models" / "parakeet-tdt-0.6b-v3"   # never a literal path
    assert parakeet_worker.model_dir("~/elsewhere") == Path.home() / "elsewhere" / "parakeet-tdt-0.6b-v3"

    def unreadable():
        raise RuntimeError("no configuration")
    monkeypatch.setattr(settings_module, "get_settings", unreadable)
    assert parakeet_worker.model_dir() == Path.home() / "models" / "parakeet-tdt-0.6b-v3"    # the setting's default


def test_the_switch_is_registered_as_off():
    from engine.maintenance.evaluation import off_features

    text = off_features.render()
    line = next(row for row in text.splitlines() if "speech.stt_parakeet" in row)
    assert "not evaluated yet" not in line
