"""
Review round 10, engine/formats/health: exact statistics for signals with a large offset, EDF+ time-keeping TALs that also
carry annotations, the free-text recording field of a plain EDF masked, hostile WFDB / HL7 headers refused cleanly,
and a long ECG window drawn as generic traces instead of a gigantic ECG-paper image.
"""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from engine.formats.health.edf import read_edf, write_edf
from engine.formats.health.hl7v2 import describe_hl7, parse_messages
from engine.formats.health.plot import plot_recording
from engine.formats.health.signals import Channel, Recording, SignalError, channel_stats, describe_recording
from engine.formats.health.wfdb import read_wfdb, write_wfdb


def test_standard_deviation_is_exact_with_a_large_offset():
    rng = np.random.default_rng(1)
    values = 1e9 + rng.normal(0.0, 1.0, 200_000)
    recording = Recording("test", [Channel("x", "", 100.0, values.size)], values.size / 100.0,
                          read=lambda index, start, count: values[start:start + count])
    stats = channel_stats(recording, 0)
    assert stats["sd"] == pytest.approx(float(np.std(values)), rel=1e-6)
    assert stats["mean"] == pytest.approx(float(np.mean(values)), rel=1e-12)


def _signals(seconds=4):
    t = np.arange(0, seconds, 1 / 64)
    return [("Fp1", "uV", 64, 40 * np.sin(2 * np.pi * 5 * t))]


def test_edf_plus_timekeeping_tal_with_an_annotation_keeps_the_record_start(tmp_path):
    path = write_edf(tmp_path / "d.edf", _signals())
    data = bytearray(path.read_bytes())
    data[192:197] = b"EDF+D"
    old = b"+3\x14\x14\x00\x00\x00\x00"
    position = bytes(data).rindex(old)
    data[position:position + 12] = b"+3\x14\x14Spk\x14\x00\x00\x00\x00"     # same length: padding consumed
    path.write_bytes(bytes(data))
    recording = read_edf(path)
    assert recording.duration_s == 4                     # the start of the last record is kept
    assert [(a.onset, a.text) for a in recording.annotations] == [(3.0, "Spk")]


def test_plain_edf_recording_field_is_masked(tmp_path):
    path = write_edf(tmp_path / "plain.edf", _signals(), patient="Mario Rossi 1970",
                     recording="Ospedale X cartella 123456 Mario Rossi 12.03.2024")
    data = bytearray(path.read_bytes())
    data[192:236] = b" " * 44                           # plain EDF, not EDF+
    path.write_bytes(bytes(data))
    text = describe_recording(read_edf(path), "plain.edf")
    assert "123456" not in text and "Rossi" not in text
    assert "recording identification present (masked)" in text
    shown = describe_recording(read_edf(path), "plain.edf", show_identifiers=True)
    assert "cartella 123456" in shown


def test_wfdb_zero_samples_per_frame_is_refused(tmp_path):
    header = write_wfdb(tmp_path, "z", [("MLII", np.zeros(100))], 100)
    header.write_text(header.read_text().replace("z.dat 16 ", "z.dat 16x0 "))
    with pytest.raises(SignalError, match="zero samples per frame"):
        read_wfdb(header)


def test_hl7_short_encoding_characters_do_not_crash():
    messages = parse_messages("MSH|^|APP|FAC|||20240101||ORU^R01|1|P|2.5\r"
                              "PID|1||123~456||Rossi^Mario\rOBX|1|NM|GLU^Glucose||5.5|mmol/L|3.9-5.5|N|||F")
    assert messages[0].separators == "|^~\\&"
    text = describe_hl7(messages, "m.hl7")
    assert "Glucose (GLU) = 5.5 mmol/L" in text and "Rossi" not in text


def test_long_ecg_window_is_drawn_as_generic_traces(tmp_path):
    fs, seconds = 50, 600
    t = np.arange(0, seconds, 1 / fs)
    record = read_wfdb(write_wfdb(tmp_path, "long", [("MLII", np.sin(2 * np.pi * t))], fs))
    image = Image.open(plot_recording(record, tmp_path / "long.png", [0], 0, seconds, 1600, "long"))
    assert image.size[0] == 1600
    assert image.convert("RGB").getpixel((5, 5)) == (255, 255, 255)        # white: not ECG paper
    short = Image.open(plot_recording(record, tmp_path / "short.png", [0], 0, 10, 1600, "short"))
    assert short.convert("RGB").getpixel((2, 2)) == (255, 250, 250)         # a short window keeps the ECG paper
