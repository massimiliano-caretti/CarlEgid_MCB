"""
Speaker diarization, the parts that need no engine: speech segments + turns -> speakers, names (user, enrolled voices,
context suggestions never applied), anonymisation, voiceprints per user, every export format, and the engine choice /
install hints / forced offline mode with sherpa-onnx and pyannote mocked (neither is installed here).
"""

from __future__ import annotations

import io
import json
import os
import sys
import types
import xml.etree.ElementTree as ET
import zipfile
from types import SimpleNamespace

import numpy as np
import pytest

from engine.assistant.speech.diarization import backends, exports
from engine.assistant.speech.diarization.transcript import (SpeakerTranscript, anonymize, apply_voice_matches, assign_speakers,
                                                  match_voices, raw_speaker_map, rename, suggest_names)
from engine.assistant.speech.diarization.voiceprints import VoiceError, VoiceprintStore

# Two people: 0-4.35 s speaker A (raw 7), 4.35-8 s speaker B (raw 3), 8-10 s A again
TURNS = [(0.0, 4.35, 7), (4.35, 8.0, 3), (8.0, 10.0, 7)]
SEGMENTS = [
    (0.0, 3.8, "Good morning, my name is Anna.", None),
    # one segment over the change of speaker: split between the words
    (3.9, 7.9, "Thanks Anna. Hello everyone.", [(3.9, 4.3, " Thanks"), (4.3, 4.6, " Anna."), (4.7, 5.5, " Hello"),
                                                  (5.5, 7.9, " everyone.")]),
    (8.1, 9.9, "Thank you, Marco.", None),
]


def transcript() -> SpeakerTranscript:
    return assign_speakers(SEGMENTS, TURNS, source="talk.wav", backend="sherpa-onnx")


# --------------------------------------------------------------------------- #
# Assignment and names
# --------------------------------------------------------------------------- #

def test_words_go_to_the_overlapping_turn_and_speakers_are_numbered_by_first_appearance():
    result = transcript()
    assert [s.label for s in result.speakers] == ["Speaker 1", "Speaker 2"]
    assert [(u.speaker, u.text) for u in result.utterances] == [
        ("S1", "Good morning, my name is Anna."), ("S1", "Thanks"), ("S2", "Anna. Hello everyone."),
        ("S1", "Thank you, Marco.")]
    assert result.duration_s == pytest.approx(10.0)
    assert raw_speaker_map(result, TURNS) == {7: "S1", 3: "S2"}
    # a segment far from every turn has no speaker; near one it joins it
    lonely = assign_speakers([(30.0, 31.0, "late")], TURNS)
    assert lonely.utterances[0].speaker == "" and not lonely.speakers
    near = assign_speakers([(10.5, 11.0, "near")], TURNS)
    assert near.utterances[0].speaker == "S1"


def test_json_round_trip_and_refuses_other_json():
    result = transcript()
    back = SpeakerTranscript.from_json(result.to_json())
    assert back.to_dict() == result.to_dict()
    with pytest.raises(ValueError):
        SpeakerTranscript.from_json(json.dumps({"hello": 1}))
    with pytest.raises(ValueError):
        SpeakerTranscript.from_json("{nope")


def test_rename_by_label_id_number_or_old_name():
    result = transcript()
    assert rename(result, {"Speaker 1": "Interviewer", "2": "Guest", "Speaker 9": "x"}) == ["Speaker 9"]
    assert [s.shown for s in result.speakers] == ["Interviewer", "Guest"]
    assert rename(result, {"interviewer": "Anna"}) == [] and result.speakers[0].name_source == "user"
    assert result.find("S2").name == "Guest"


def test_context_suggestions_are_listed_never_applied():
    result = transcript()
    suggestions = suggest_names(result)
    pairs = {(s["label"], s["name"]) for s in suggestions}
    # "my name is Anna" names the speaker who says it
    assert ("Speaker 1", "Anna") in pairs
    # "Thank you, Marco." said by Speaker 1 thanks the previous other speaker: Speaker 2
    assert ("Speaker 2", "Marco") in pairs
    assert all(not s.name for s in result.speakers)                # nothing applied
    assert all(s["evidence"] and isinstance(s["time"], float) for s in suggestions)
    # Common capitalised words are not names
    other = assign_speakers([(0, 1, "Allora."), (1, 2, "Grazie Tutti. Ciao Ragazzi."), (2, 3, "Ok.")],
                            [(0, 1, 0), (1, 2, 1), (2, 3, 0)])
    assert len(other.speakers) == 2 and suggest_names(other) == []
    # Italian forms, and a name already given is not suggested again
    italian = assign_speakers([(0, 1, "Buongiorno."), (1, 2, "Grazie Giulia, mi chiamo Paolo.")],
                              [(0, 1, 0), (1, 2, 1)])
    assert {(s["label"], s["name"]) for s in suggest_names(italian)} == {("Speaker 1", "Giulia"), ("Speaker 2", "Paolo")}
    rename(italian, {"Speaker 2": "Paolo"})
    assert [s["name"] for s in suggest_names(italian)] == ["Giulia"]


def test_voice_matching_is_one_to_one_above_the_threshold():
    rng = np.random.default_rng(0)
    anna, marco, stranger = (rng.normal(size=64) for _ in range(3))
    centroids = {"S1": marco + rng.normal(scale=0.1, size=64), "S2": anna + rng.normal(scale=0.1, size=64),
                 "S3": stranger}
    voices = {"Anna": anna, "Marco": marco}
    matches = match_voices(centroids, voices, threshold=0.5)
    assert {k: v[0] for k, v in matches.items()} == {"S1": "Marco", "S2": "Anna"}
    assert all(0.5 <= score <= 1.0 for _, score in matches.values())
    assert match_voices(centroids, voices, threshold=0.9999) == {}
    result = assign_speakers([(0, 1, "a"), (1, 2, "b"), (2, 3, "c")], [(0, 1, 0), (1, 2, 1), (2, 3, 2)])
    result.speakers[1].name, result.speakers[1].name_source = "Given", "user"
    apply_voice_matches(result, matches)
    assert result.speaker("S1").name == "Marco" and result.speaker("S1").name_source == "voice"
    assert result.speaker("S2").name == "Given"                     # a name given by the user wins


def test_anonymize_replaces_names_in_speakers_and_text():
    result = transcript()
    rename(result, {"Speaker 1": "Anna", "Speaker 2": "Marco"})
    mapping = anonymize(result, extra_names=["Lucia"])
    assert mapping["Anna"] == "Person A" and mapping["Marco"] == "Person B" and mapping["Lucia"] == "Person C"
    text = " ".join(u.text for u in result.utterances)
    assert "Anna" not in text and "Marco" not in text and "Person A" in text and "Person B" in text
    assert result.anonymized and not result.suggestions
    # custom pseudonyms; an unnamed speaker becomes a pseudonym too
    other = transcript()
    rename(other, {"Speaker 1": "Anna"})
    custom = anonymize(other, {"Anna": "Interviewee 1"})
    assert other.speakers[0].name == "Interviewee 1" and other.speakers[1].name.startswith("Person ")
    assert custom["Speaker 2"] == other.speakers[1].name


# --------------------------------------------------------------------------- #
# Voiceprints
# --------------------------------------------------------------------------- #

def test_voiceprints_per_user_per_model_and_replace(tmp_path):
    store = VoiceprintStore(tmp_path)
    store.enroll(None, "Anna Rossi", "m1", np.ones(4), 12.0)
    store.enroll("a" * 32, "Bob", "m1", np.zeros(4) + 2, 8.0)
    assert list(store.voices(None, "m1")) == ["Anna Rossi"] and list(store.voices("a" * 32, "m1")) == ["Bob"]
    assert store.voices(None, "other-model") == {}                  # other models are never compared
    with pytest.raises(VoiceError):
        store.enroll(None, "Anna Rossi", "m1", np.ones(4), 5.0)     # already there: needs replace
    store.enroll(None, "Anna Rossi", "m1", np.ones(4) * 3, 5.0, replace=True)
    assert store.voices(None, "m1")["Anna Rossi"][0] == pytest.approx(3.0)
    store.enroll(None, "Anna Rossi", "m2", np.ones(4), 5.0)
    assert store.listing(None)[0]["models"] == ["m1", "m2"]
    with pytest.raises(VoiceError):
        store.enroll(None, "   ", "m1", np.ones(4), 5.0)
    assert store.forget(None, "Anna Rossi") and not store.forget(None, "Anna Rossi")
    assert store.listing("a" * 32)[0]["name"] == "Bob"             # the other user's voice is untouched


# --------------------------------------------------------------------------- #
# Exports
# --------------------------------------------------------------------------- #

@pytest.fixture
def named():
    result = transcript()
    rename(result, {"Speaker 1": "Anna", "Speaker 2": "Marco Bianchi"})
    return result


def test_text_markdown_json(named):
    txt = exports.to_txt(named)
    assert txt.startswith("[00:00:00] Anna: Good morning, my name is Anna. Thanks\n\n[00:00:04] Marco Bianchi: Anna.")
    assert "**Marco Bianchi** [00:00:04]" in exports.to_markdown(named)
    assert SpeakerTranscript.from_json(exports.render(named, "json")).speakers[1].name == "Marco Bianchi"


def test_docx(named):
    from docx import Document

    document = Document(io.BytesIO(exports.to_docx(named)))
    texts = [p.text for p in document.paragraphs]
    assert any(t.startswith("[00:00:04] Marco Bianchi: Anna.") for t in texts)


def test_subtitles_with_speaker_names(named):
    from engine.formats.subtitles import parse_subtitles, validate

    srt = exports.to_subtitles(named, "srt")
    cues = parse_subtitles(srt).cues
    assert cues[0].text.startswith("Anna: Good morning") and any(c.text.startswith("Marco Bianchi: ") for c in cues)
    assert not [i for i in validate(cues) if i.level == "error"]
    vtt = exports.to_subtitles(named, "vtt")
    assert vtt.startswith("WEBVTT") and "<v Marco Bianchi>Anna. Hello everyone." in vtt


def test_elan_eaf_one_tier_per_speaker(named, tmp_path):
    media = tmp_path / "talk.wav"
    root = ET.fromstring(exports.to_eaf(named, str(media)))
    assert root.tag == "ANNOTATION_DOCUMENT" and root.get("FORMAT") == "3.0"
    descriptor = root.find("HEADER/MEDIA_DESCRIPTOR")
    assert descriptor.get("MEDIA_URL") == media.as_uri() and descriptor.get("MIME_TYPE") == "audio/x-wav"
    slots = {s.get("TIME_SLOT_ID"): int(s.get("TIME_VALUE")) for s in root.iter("TIME_SLOT")}
    tiers = {t.get("TIER_ID"): t for t in root.iter("TIER")}
    assert set(tiers) == {"Anna", "Marco Bianchi"} and tiers["Anna"].get("PARTICIPANT") == "Anna"
    marco = tiers["Marco Bianchi"].find("ANNOTATION/ALIGNABLE_ANNOTATION")
    assert slots[marco.get("TIME_SLOT_REF1")] == 4300 and slots[marco.get("TIME_SLOT_REF2")] == 7900
    assert marco.find("ANNOTATION_VALUE").text == "Anna. Hello everyone."
    assert len(tiers["Anna"].findall("ANNOTATION")) == 2
    assert root.find("LINGUISTIC_TYPE").get("TIME_ALIGNABLE") == "true"


def test_praat_textgrid_tiers_cover_the_whole_time(named):
    text = exports.to_textgrid(named)
    assert text.startswith('File type = "ooTextFile"\nObject class = "TextGrid"')
    assert "size = 2" in text and 'name = "Marco Bianchi"' in text
    # every tier: intervals contiguous from 0 to xmax
    blocks = text.split("    item [")[1:]
    for block in blocks:
        mins = [float(line.split("=")[1]) for line in block.splitlines() if line.strip().startswith("xmin")][1:]
        maxs = [float(line.split("=")[1]) for line in block.splitlines() if line.strip().startswith("xmax")][1:]
        assert mins[0] == 0 and all(a == pytest.approx(b) for a, b in zip(maxs, mins[1:]))
        assert maxs[-1] == pytest.approx(10.0)
    quoted = assign_speakers([(0, 1, 'He said "hi"')], [(0, 1, 0)])
    assert 'text = "He said ""hi"""' in exports.to_textgrid(quoted)


def test_rttm_standard_lines(named):
    lines = exports.to_rttm(named, "talk").splitlines()
    assert lines[0] == "SPEAKER talk 1 0.000 4.300 <NA> <NA> Anna <NA> <NA>"
    assert lines[1] == "SPEAKER talk 1 4.300 3.600 <NA> <NA> Marco_Bianchi <NA> <NA>"
    assert all(len(line.split()) == 10 for line in lines)


def test_refi_qda_project(named):
    archive = zipfile.ZipFile(io.BytesIO(exports.to_qdpx(named)))
    names = archive.namelist()
    assert "project.qde" in names and any(n.startswith("sources/") and n.endswith(".txt") for n in names)
    ns = {"q": "urn:QDA-XML:project:1.0"}
    root = ET.fromstring(archive.read("project.qde"))
    codes = {c.get("guid"): c.get("name") for c in root.iterfind("q:CodeBook/q:Codes/q:Code", ns)}
    assert set(codes.values()) == {"Speaker: Anna", "Speaker: Marco Bianchi"}
    source = root.find("q:Sources/q:TextSource", ns)
    plain = archive.read(f"sources/{source.get('guid')}.txt").decode("utf-8")
    assert source.get("plainTextPath") == f"internal://{source.get('guid')}.txt"
    for selection in source.iterfind("q:PlainTextSelection", ns):
        start, end = int(selection.get("startPosition")), int(selection.get("endPosition"))
        code = codes[selection.find("q:Coding/q:CodeRef", ns).get("targetGUID")]
        line = next(line for line in plain.split("\n") if plain[start:end] in line)
        assert line.split("] ", 1)[1].startswith(code.removeprefix("Speaker: ") + ": ")
        assert plain[start:end] and not plain[start:end].startswith("[")


def test_iramuteq_one_text_per_speaker(named):
    named.utterances[0].text += " a * star"
    corpus = exports.to_iramuteq(named)
    texts = corpus.strip().split("\n\n")
    assert texts[0].startswith("**** *speaker_Anna\n") and texts[1].startswith("**** *speaker_Marco_Bianchi\n")
    assert "*" not in texts[0].split("\n", 1)[1]
    assert exports.iramuteq_variable("Élise d'Arco") == "Elise_d_Arco"


def test_write_never_replaces_and_reports_unknown_formats(named, tmp_path):
    first, problems = exports.write(named, tmp_path, "talk_speakers", ["json", "txt", "bogus", "iramuteq", "textgrid"])
    assert [p.name for p in first] == ["talk_speakers.json", "talk_speakers.txt", "talk_speakers_iramuteq.txt",
                                       "talk_speakers.TextGrid"]
    assert problems and "bogus" in problems[0]
    second, _ = exports.write(named, tmp_path, "talk_speakers", ["json"])
    assert second[0].name == "talk_speakers_2.json" and first[0].read_text() == second[0].read_text()


# --------------------------------------------------------------------------- #
# Engines: choice, install hints, offline, sherpa-onnx / pyannote mocked
# --------------------------------------------------------------------------- #

def settings_for(tmp_path, **speech):
    return SimpleNamespace(speech=SimpleNamespace(**speech), paths=SimpleNamespace(data_dir=tmp_path),
                           agent=SimpleNamespace(python_executable=sys.executable))


@pytest.fixture(autouse=True)
def fresh_engines():
    from engine.domains.framework import dependencies

    dependencies.clear_cache()
    backends.clear_engines()
    yield
    dependencies.clear_cache()
    backends.clear_engines()


@pytest.mark.parametrize("os_name", ["linux", "windows", "macos"])
def test_every_dependency_has_an_install_hint_and_licence_for_each_os(tmp_path, os_name):
    from engine.domains.framework import dependencies

    for dep in backends.dependencies_for(settings_for(tmp_path)):
        message = dependencies.missing_message(dep, os_name)
        assert dep.licence and "is not installed" in message and "Do not install it yourself" in message
        assert dependencies.install_command(dep, os_name), dep.key
    models = {d.key: d for d in backends.dependencies_for(settings_for(tmp_path))}
    assert str(tmp_path / "models" / "diarization") in dependencies.install_command(models["segmentation_model"], os_name)
    assert backends.SEGMENTATION_URL in dependencies.install_command(models["segmentation_model"], os_name)
    assert "pip install sherpa-onnx" in dependencies.install_command(models["sherpa_onnx"], os_name)


def test_nothing_installed_gives_the_commands_and_off_is_off(tmp_path):
    with pytest.raises(backends.DiarizationUnavailable) as error:
        backends.choose(settings_for(tmp_path))
    text = str(error.value)
    assert "sherpa-onnx is not installed" in text and "pip install sherpa-onnx" in text and "pyannote" in text
    with pytest.raises(backends.DiarizationUnavailable, match="turned off"):
        backends.choose(settings_for(tmp_path, diarization_backend="off"))
    with pytest.raises(backends.DiarizationUnavailable, match="pyannote"):
        backends.choose(settings_for(tmp_path, diarization_backend="pyannote"))
    with pytest.raises(backends.DiarizationUnavailable):
        backends.embedder_for(settings_for(tmp_path))


def install_fake_sherpa(monkeypatch, tmp_path, turns):
    """A fake sherpa_onnx module + the two model files on disk."""
    created = {}

    class Config:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)

        def validate(self):
            return True

    class Result:
        def __init__(self, rows):
            self.rows = rows

        def sort_by_start_time(self):
            return [SimpleNamespace(start=s, end=e, speaker=k) for s, e, k in sorted(self.rows)]

    class Diarizer:
        def __init__(self, config):
            created["config"] = config

        def process(self, samples):
            created["samples"] = samples.size
            return Result(turns)

    class Stream:
        def accept_waveform(self, sample_rate, waveform):
            self.level = float(np.mean(waveform))

        def input_finished(self):
            pass

    class Extractor:
        def __init__(self, config):
            created["extractor"] = config

        def create_stream(self):
            return Stream()

        def compute(self, stream):                  # synthetic embedding: the mean level picks the direction
            return [1.0, 0.0] if stream.level > 0 else [0.0, 1.0]

    module = types.ModuleType("sherpa_onnx")
    for name in ("OfflineSpeakerDiarizationConfig", "OfflineSpeakerSegmentationModelConfig",
                 "OfflineSpeakerSegmentationPyannoteModelConfig", "SpeakerEmbeddingExtractorConfig", "FastClusteringConfig"):
        setattr(module, name, Config)
    module.OfflineSpeakerDiarization = Diarizer
    module.SpeakerEmbeddingExtractor = Extractor
    monkeypatch.setitem(sys.modules, "sherpa_onnx", module)
    folder = tmp_path / "models" / "diarization"
    (folder / backends.SEGMENTATION_ARCHIVE).mkdir(parents=True)
    (folder / backends.SEGMENTATION_ARCHIVE / "model.onnx").write_bytes(b"x")
    (folder / backends.EMBEDDING_FILE).write_bytes(b"x")
    from engine.domains.framework import dependencies
    real = dependencies._engine_module
    monkeypatch.setattr(dependencies, "_engine_module", lambda name: name == "sherpa_onnx" or real(name))
    return created


def test_sherpa_runs_offline_on_the_cpu_with_synthetic_embeddings(monkeypatch, tmp_path):
    created = install_fake_sherpa(monkeypatch, tmp_path, [(2.0, 4.0, 1), (0.0, 2.0, 0)])
    settings = settings_for(tmp_path, diarization_threads=3)
    choice = backends.choose(settings)
    assert (choice.backend, choice.embedder) == (backends.SHERPA, backends.SHERPA) and "CPU" in choice.note
    samples = np.concatenate([np.full(32000, 0.5, dtype=np.float32), np.full(32000, -0.5, dtype=np.float32)])
    result = backends.diarize(samples, settings, num_speakers=2, with_embeddings=True)
    assert result.turns == [(0.0, 2.0, 0), (2.0, 4.0, 1)] and created["samples"] == 64000
    assert created["config"].clustering.num_clusters == 2 and created["config"].embedding.num_threads == 3
    assert np.allclose(result.centroids[0], [1, 0]) and np.allclose(result.centroids[1], [0, 1])
    assert result.embedding_model == f"sherpa-onnx:{backends.EMBEDDING_FILE}"
    embedder = backends.embedder_for(settings)
    assert np.allclose(embedder.embed(np.full(16000, 0.3, dtype=np.float32)), [1, 0])
    # unknown number of speakers: the clustering threshold decides
    backends.diarize(samples, settings_for(tmp_path), None)
    assert created["config"].clustering.num_clusters == -1


def test_pyannote_preferred_when_installed_and_on_disk_and_forced_offline(monkeypatch, tmp_path):
    install_fake_sherpa(monkeypatch, tmp_path, [])
    seen = {}

    class Annotation:
        def itertracks(self, yield_label=False):
            seen["offline"] = os.environ.get("HF_HUB_OFFLINE")
            yield SimpleNamespace(start=0.0, end=1.5), "t", "SPEAKER_01"
            yield SimpleNamespace(start=1.5, end=3.0), "t", "SPEAKER_00"

    class Pipeline:
        @staticmethod
        def from_pretrained(name):
            seen["loaded"] = (name, os.environ.get("HF_HUB_OFFLINE"), os.environ.get("TRANSFORMERS_OFFLINE"))
            return Pipeline()

        def to(self, device):
            seen["device"] = str(device)

        def __call__(self, audio, **options):
            seen["options"] = options
            seen["rate"] = audio["sample_rate"]
            return Annotation()

    pyannote = types.ModuleType("pyannote")
    audio = types.ModuleType("pyannote.audio")
    audio.Pipeline = Pipeline
    pyannote.audio = audio
    torch = types.ModuleType("torch")
    torch.from_numpy = lambda array: np.asarray(array)
    torch.device = lambda name: name
    torch.cuda = SimpleNamespace(is_available=lambda: False)
    for name, module in (("pyannote", pyannote), ("pyannote.audio", audio), ("torch", torch)):
        monkeypatch.setitem(sys.modules, name, module)
    local = tmp_path / "pipeline"
    local.mkdir()
    (local / "config.yaml").write_text("pipeline: {}")
    from engine.domains.framework import dependencies
    monkeypatch.setattr(dependencies, "_engine_module", lambda name: name in ("sherpa_onnx", "pyannote.audio"))
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    settings = settings_for(tmp_path, diarization_pyannote_pipeline=str(local))
    choice = backends.choose(settings)
    assert choice.backend == backends.PYANNOTE and choice.embedder == backends.SHERPA
    result = backends.diarize(np.zeros(48000, dtype=np.float32), settings, num_speakers=2, choice=choice)
    assert result.turns == [(0.0, 1.5, 0), (1.5, 3.0, 1)]
    assert seen["loaded"] == (str(local), "1", "1")                      # loaded with the hub forced offline
    assert seen["options"] == {"num_speakers": 2} and seen["rate"] == 16000 and seen["device"] == "cpu"
    assert "HF_HUB_OFFLINE" not in os.environ                            # restored after the run
    # sherpa-onnx forced by the setting even with pyannote ready
    assert backends.choose(settings_for(tmp_path, diarization_backend="sherpa-onnx",
                                        diarization_pyannote_pipeline=str(local))).backend == backends.SHERPA
    # the pipeline name not in the local cache: not ready (never fetched)
    assert not backends.pyannote_on_disk("someone/not-downloaded-pipeline")


def test_forced_offline_sets_and_restores_the_hub_constant(monkeypatch):
    constants = types.ModuleType("huggingface_hub.constants")
    constants.HF_HUB_OFFLINE = False
    monkeypatch.setitem(sys.modules, "huggingface_hub.constants", constants)
    monkeypatch.setenv("TRANSFORMERS_OFFLINE", "0")
    with backends.forced_offline():
        assert constants.HF_HUB_OFFLINE is True and os.environ["HF_HUB_OFFLINE"] == "1"
        assert os.environ["TRANSFORMERS_OFFLINE"] == "1"
    assert constants.HF_HUB_OFFLINE is False and os.environ["TRANSFORMERS_OFFLINE"] == "0"
