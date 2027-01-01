"""
T42: MIDI rendered by the real fluidsynth with the MuseScore General SoundFont, and a DjVu text layer read by the real
djvutxt. Each test is skipped, with the reason, when its programs are missing (they live in the carlegid_tools conda
environment that engine/core/platform/program_paths.py searches; the test suite turns that search off, these tests
turn it back on for themselves).

MIDI (engine/formats/midi/render.py, engine/tools/media/midi.py, GET /api/files/{id}/midi.wav):
  - create_midi with a drum track and three instruments (piano chords, finger bass, flute) renders its WAV with
    fluidsynth inside the task sandbox and says so; the WAV is not silent, lasts the score plus the release tail,
    and never clips;
  - each track rendered alone (the same fluidsynth, outside the sandbox: a measuring device) gives the per-instrument
    levels, all inside one dB window and close to each other; the drum track alone is a drum kit (channel 10): sharp
    onsets on the beat grid and real energy above 5 kHz, which none of the pitched tracks has (the same notes on
    channel 1 measured about 29 dB less onset contrast and 1e-6 of the high-band energy: docs/research);
  - the mix is the sum of the tracks (fluidsynth is deterministic and linear: residual measured at -48 dB), so the
    drum channel is in the mix at its own level;
  - the "Play" path (the web player's route) renders an uploaded .mid with fluidsynth too (stereo, the built-in
    synthesizer is mono), and serves the second request from its cache (its PCM was measured identical to the
    create_midi WAV of the same score).
DjVu (engine/knowledge/loaders/ebooks.py, engine/formats/common/programs.py): a four-page bundled DjVu built with the
real DjVuLibre (cjb2 for the bitonal pages, c44 for a colour page, djvused set-txt for the text layers, djvm to
bundle): text, no text, text, no text. It is read by djvutxt: extractor "djvutxt", both pages' text under their own
page numbers, pages 2 and 4 listed as pages without text. (The plain djvutxt output writes nothing for a page
without text, so the third page was read as "page 2" and no page was listed without text: fixed with
djvutxt -detail=page.)

Set CARLEGID_T42_LISTEN_DIR to a folder to keep the WAVs for listening (the owner's guided page).
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pytest

from engine.core.platform import program_paths
from engine.formats.common import programs as format_programs

BPM = 112
SCORE = {"title": "Groove", "tempo": BPM, "time_signature": "4/4", "key": "A minor", "tracks": [
    {"name": "Piano", "instrument": "piano", "velocity": 80, "notes": [
        {"chord": "Am", "start": 0, "duration": 4}, {"chord": "F", "start": 4, "duration": 4},
        {"chord": "C", "start": 8, "duration": 4}, {"chord": "G", "start": 12, "duration": 4}]},
    {"name": "Bass", "instrument": "electric bass (finger)", "velocity": 95,
     "sequence": "A2:2 A2:2 F2:2 F2:2 C3:2 C3:2 G2:2 G2:2"},
    {"name": "Lead", "instrument": "flute", "velocity": 90,
     "sequence": "E5:1 C5:1 A4:2 F4:1 A4:1 C5:2 G4:1 C5:1 E5:2 D5:1 B4:1 G4:2"},
    {"name": "Drums", "instrument": "drums", "notes": [{"pattern": "beat", "repeat": 4}]},
], "patterns": {"beat": [{"pitch": "kick", "start": 0}, {"pitch": "snare", "start": 1}, {"pitch": "kick", "start": 2},
                         {"pitch": "snare", "start": 3}] + [{"pitch": "hihat", "start": i / 2, "duration": 0.5}
                                                            for i in range(8)]}}
SCORE_SECONDS = 16 * 60 / BPM               # 16 beats
TAIL_MAX_S = 4.0                            # fluidsynth renders until the last voice has faded (measured 2.2-2.9 s)
LEVEL_WINDOW_DB = (-45.0, -15.0)            # RMS of each track alone, dBFS (measured -37.0 .. -27.0 at 22050 Hz)
LEVEL_SPREAD_DB = 15.0                      # loudest minus quietest track (measured 10.0)
CLIP = 32767


def _real_programs(monkeypatch) -> None:
    """The program search of a real installation (PATH, the carlegid_tools environment, the SoundFont folders)."""
    monkeypatch.setenv("CARLEGID_PROGRAM_AUTODETECT", "1")
    monkeypatch.setattr(program_paths, "_tools_settings", lambda: ([], "carlegid_tools"))
    program_paths.clear_cache()
    format_programs._found.clear()


@pytest.fixture()
def fluidsynth_gm(monkeypatch):
    """(SoundFont, fluidsynth) found by CarlEgid's own search; skipped unless fluidsynth and MuseScore General are."""
    from engine.core.settings import MidiSettings
    from engine.formats.midi import render

    _real_programs(monkeypatch)
    soundfont, program = render.fluidsynth_setup(MidiSettings())
    if not (soundfont and program):
        pytest.skip("fluidsynth or a SoundFont is not installed here")
    if "musescore_general" not in soundfont.name.lower():
        pytest.skip(f"the levels are calibrated on MuseScore General; the SoundFont found is {soundfont.name}")
    yield soundfont, program
    program_paths.clear_cache()
    format_programs._found.clear()


def read_wav(path: Path) -> tuple[np.ndarray, int, int]:
    """(int16 frames x channels, sample rate, channels)."""
    with wave.open(str(path)) as handle:
        channels, rate = handle.getnchannels(), handle.getframerate()
        assert handle.getsampwidth() == 2
        samples = np.frombuffer(handle.readframes(handle.getnframes()), dtype="<i2").reshape(-1, channels)
    return samples, rate, channels


def mono(samples: np.ndarray) -> np.ndarray:
    return samples.astype(np.float64).mean(axis=1) / 32768


def rms_db(signal: np.ndarray) -> float:
    return float(20 * np.log10(np.sqrt(np.mean(signal ** 2)) + 1e-12))


def high_band_share(signal: np.ndarray, rate: int, cut_hz: float = 5000) -> float:
    """The share of the energy above cut_hz: hi-hats and snares have it, pitched notes of this score do not."""
    spectrum = np.abs(np.fft.rfft(signal)) ** 2
    return float(spectrum[np.fft.rfftfreq(len(signal), 1 / rate) >= cut_hz].sum() / spectrum.sum())


def onset_contrast_db(signal: np.ndarray, rate: int) -> float:
    """Level of the 30 ms after each eighth-note hit over the 30 ms before it (a drum kit: sharp attacks)."""
    width, eighth = int(0.03 * rate), 30 / BPM
    after, before = [], []
    for hit in range(1, 32):
        start = int(hit * eighth * rate)
        after.append(np.sqrt(np.mean(signal[start:start + width] ** 2)))
        before.append(np.sqrt(np.mean(signal[start - width:start] ** 2)))
    return float(20 * np.log10(np.mean(after) / (np.mean(before) + 1e-12)))


def keep_for_listening(*files: Path) -> None:
    folder = os.environ.get("CARLEGID_T42_LISTEN_DIR", "").strip()
    if folder:
        Path(folder).mkdir(parents=True, exist_ok=True)
        for file in files:
            shutil.copyfile(file, Path(folder) / file.name)


# --------------------------------------------------------------------------- #
# create_midi through fluidsynth, and the tracks one by one
# --------------------------------------------------------------------------- #

def test_create_midi_renders_drums_and_three_instruments_with_fluidsynth(services, fluidsynth_gm, tmp_path):
    from engine.formats.midi import render, smf
    from engine.formats.midi.theory import DRUM_CHANNEL
    from engine.tools.framework.base import ToolContext
    from engine.tools.media.midi import CreateMidiTool

    soundfont, program = fluidsynth_gm

    async def emit(event):
        return None

    context = ToolContext(conversation_id="t42", model_name="m", services=services, emit=emit)
    result = asyncio.run(CreateMidiTool().run({"score": SCORE, "filename": "groove"}, context))
    assert result.ok, result.output
    midi_path, _, wav_path = map(Path, result.files)
    assert f"WAV rendered by fluidsynth with the SoundFont {soundfont.name}." in result.output, result.output
    assert "Drums = drums (channel 10)" in result.output

    samples, rate, channels = read_wav(wav_path)
    assert rate == services.settings.midi.sample_rate and channels == 2          # fluidsynth: stereo
    seconds = len(samples) / rate
    assert SCORE_SECONDS <= seconds <= SCORE_SECONDS + TAIL_MAX_S, seconds
    mix = mono(samples)
    assert rms_db(mix) > -40, rms_db(mix)                                        # not silent (measured -23.6)
    assert int(np.abs(samples.astype(np.int32)).max()) < CLIP                    # no clipping (peak measured 0.47)

    # Each track alone, as the same file with only the tempo track and that track (rendered in parallel)
    midi = smf.read_midi(midi_path)
    names = [track.name for track in midi.tracks[1:]]
    assert names == ["Piano", "Bass", "Lead", "Drums"]
    drum_channels = {e.channel for e in midi.tracks[4].events if e.type == "note_on"}
    assert drum_channels == {DRUM_CHANNEL}

    def render_track(index: int) -> Path:
        alone = smf.MidiFile(format=1, division=midi.division, tracks=[midi.tracks[0], midi.tracks[index]])
        path = smf.write_midi(alone, tmp_path / f"groove_{midi.tracks[index].name.lower()}.mid")
        target = path.with_suffix(".wav")
        ok, output = render.render_with_fluidsynth(program, soundfont, path, target, rate, 120)
        assert ok, output
        return target

    with ThreadPoolExecutor(max_workers=4) as pool:
        stem_files = list(pool.map(render_track, range(1, 5)))
    stems = {name: read_wav(file)[0] for name, file in zip(names, stem_files)}

    levels = {name: rms_db(mono(stem)) for name, stem in stems.items()}
    assert all(LEVEL_WINDOW_DB[0] <= level <= LEVEL_WINDOW_DB[1] for level in levels.values()), levels
    assert max(levels.values()) - min(levels.values()) <= LEVEL_SPREAD_DB, levels
    assert all(int(np.abs(stem.astype(np.int32)).max()) < CLIP for stem in stems.values())

    # The drum track is a drum kit on channel 10; the pitched tracks are not
    drums = mono(stems["Drums"])
    assert onset_contrast_db(drums, rate) > 15, onset_contrast_db(drums, rate)       # measured 33.1
    assert high_band_share(drums, rate) > 1e-2, high_band_share(drums, rate)         # measured 0.084
    for name in ("Piano", "Bass", "Lead"):
        pitched = mono(stems[name])
        assert onset_contrast_db(pitched, rate) < 10 and high_band_share(pitched, rate) < 1e-3, name

    # The mix is the sum of the tracks: every channel, drums included, is in it at its own level
    length = min(len(samples), *(len(stem) for stem in stems.values()))
    total = sum(stem[:length].astype(np.float64) for stem in stems.values())
    residual = samples[:length].astype(np.float64) - total
    residual_db = 10 * np.log10(np.mean(residual ** 2) / np.mean(samples[:length].astype(np.float64) ** 2))
    assert residual_db < -30, residual_db                                             # measured -47.6
    keep_for_listening(midi_path, wav_path, *stem_files)


# --------------------------------------------------------------------------- #
# "Play": the web player's rendering of an uploaded .mid
# --------------------------------------------------------------------------- #

def test_play_route_renders_an_uploaded_midi_with_fluidsynth(isolated_settings, fluidsynth_gm, tmp_path):
    from fastapi.testclient import TestClient

    from engine.formats.midi import score as sc
    from engine.formats.midi import smf
    from engine.main import create_app

    midi_bytes = smf.write_midi_bytes(sc.score_to_midi(sc.parse_score(SCORE)))
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        response = client.post("/api/auth/register", json={"username": "owner", "password": "segreta123-test-passphrase",
                                                            "display_name": "owner"})
        assert response.status_code == 200, response.text
        headers = {"Authorization": f"Bearer {response.json()['token']}"}
        chat = client.post("/api/conversations", json={}, headers=headers).json()
        uploaded = client.post("/api/files/upload", data={"conversation_id": chat["id"]},
                               files={"file": ("groove.mid", midi_bytes)}, headers=headers)
        assert uploaded.status_code == 200, uploaded.text
        url = f"/api/files/{uploaded.json()['id']}/midi.wav"
        response = client.get(url, headers=headers)
        assert response.status_code == 200, response.text
        assert client.get(url, headers=headers).content == response.content        # the cache serves it again
    target = tmp_path / "groove_play.wav"
    target.write_bytes(response.content)
    samples, rate, channels = read_wav(target)
    assert channels == 2 and rate == isolated_settings.midi.sample_rate          # fluidsynth (the built-in synth is mono)
    assert SCORE_SECONDS <= len(samples) / rate <= SCORE_SECONDS + TAIL_MAX_S
    mix = mono(samples)
    assert rms_db(mix) > -40 and int(np.abs(samples.astype(np.int32)).max()) < CLIP
    assert high_band_share(mix, rate) > 1e-3                                       # the drum kit is in the mix
    keep_for_listening(target)


# --------------------------------------------------------------------------- #
# DjVu through djvutxt
# --------------------------------------------------------------------------- #

PAGE_TEXTS = ("The first page of the scanned report talks about rivers and their deltas.",
              "Second page: mountains and lakes, described with enough words to count.")


def _djvu_tools(monkeypatch) -> dict[str, str]:
    _real_programs(monkeypatch)
    found = {name: program_paths.which(name) for name in ("djvutxt", "cjb2", "c44", "djvused", "djvm")}
    missing = [name for name, path in found.items() if not path]
    if missing:
        pytest.skip(f"DjVuLibre programs not installed here: {', '.join(missing)}")
    return found  # type: ignore[return-value]


def test_djvu_text_layer_read_by_the_real_djvutxt(tmp_path, monkeypatch):
    from PIL import Image, ImageDraw

    from engine.knowledge.loaders.documents import load_document_full

    tools = _djvu_tools(monkeypatch)
    work = tmp_path / "build"
    work.mkdir()

    def run(*command: str) -> None:
        subprocess.run(command, cwd=work, check=True, capture_output=True, timeout=60)

    # page 1: bitonal (cjb2) with text; page 2: bitonal, no text layer (an image plate); page 3: colour (c44) with
    # text; page 4: bitonal, no text layer
    bitonal = Image.new("1", (600, 400), 1)
    ImageDraw.Draw(bitonal).text((40, 40), "A scanned page", fill=0)
    for page in (1, 2, 4):
        bitonal.save(work / f"p{page}.pbm")
        run(tools["cjb2"], f"p{page}.pbm", f"p{page}.djvu")
    colour = Image.new("RGB", (600, 400), (200, 220, 240))
    ImageDraw.Draw(colour).text((40, 40), "A colour page", fill=(0, 0, 0))
    colour.save(work / "p3.ppm")
    run(tools["c44"], "p3.ppm", "p3.djvu")
    (work / "t1.txt").write_text(f'(page 0 0 600 400 "{PAGE_TEXTS[0]}")\n')
    (work / "t3.txt").write_text(f'(page 0 0 600 400 (line 0 0 600 200 "{PAGE_TEXTS[1]}"))\n')
    run(tools["djvused"], "p1.djvu", "-e", "select 1; set-txt t1.txt", "-s")
    run(tools["djvused"], "p3.djvu", "-e", "select 1; set-txt t3.txt", "-s")
    book = tmp_path / "report.djvu"
    run(tools["djvm"], "-c", str(book), "p1.djvu", "p2.djvu", "p3.djvu", "p4.djvu")

    document = load_document_full(book)
    assert document.extractor == "djvutxt"
    assert [section.location for section in document.sections] == ["page 1", "page 3"]
    assert [section.text for section in document.sections] == list(PAGE_TEXTS)
    assert document.pages_without_text == [2, 4]
