"""
I57 biosignal readers (engine/formats/health): EDF / EDF+ / BDF, WFDB (.hea/.dat formats 16, 61, 80, 160, 212, 24, 32 and
.atr annotations), HL7 aECG XML, statistics and the plotted traces. Every file is crafted in the test.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from PIL import Image

from engine.formats.health import is_biosignal_file, read_biosignal
from engine.formats.health.aecg import write_aecg
from engine.formats.health.edf import parse_tals, read_edf, write_edf
from engine.formats.health.plot import plot_recording
from engine.formats.health.privacy import NOT_A_MEDICAL_DEVICE
from engine.formats.health.signals import SignalError, channel_stats, describe_recording, select_channels, short_description
from engine.formats.health.wfdb import read_annotations, read_wfdb, write_annotations, write_wfdb

PATIENT = "MCH-0234567 F 02-MAY-1951 Haagse_Harry"
RECORDING = "Startdate 02-MAR-2002 PSG-1234/2002 NN Telemetry03"


def eeg_signals(seconds=12):
    t = np.arange(0, seconds, 1 / 256)
    return [("Fp1", "uV", 256, 50 * np.sin(2 * np.pi * 10 * t)), ("Fp2", "uV", 256, 30 * np.sin(2 * np.pi * 4 * t)),
            ("ECG", "mV", 128, np.sin(2 * np.pi * 1.2 * t[::2]))]


def ecg_wave(fs=360, seconds=20):
    t = np.arange(0, seconds, 1 / fs)
    return np.exp(-((t % 0.8) - 0.4) ** 2 / 0.0005) - 0.1


# --------------------------------------------------------------------------- #
# EDF / BDF
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("bdf", [False, True])
def test_edf_and_bdf_round_trip_with_scaling_and_annotations(tmp_path, bdf):
    signals = eeg_signals()
    path = write_edf(tmp_path / ("rec.bdf" if bdf else "rec.edf"), signals, patient=PATIENT, recording=RECORDING,
                     annotations=[(1.5, 2.0, "Lights off"), (10, None, "Arousal")], bdf=bdf)
    assert is_biosignal_file(path)
    recording = read_edf(path)
    assert recording.format == ("BDF+C" if bdf else "EDF+C")
    assert [c.name for c in recording.channels] == ["Fp1", "Fp2", "ECG"]       # the annotation signal is not a channel
    assert [c.fs for c in recording.channels] == [256, 256, 128]
    assert recording.duration_s == 12 and recording.channels[2].samples == 12 * 128
    tolerance = 1e-4 if bdf else 3e-3                                           # 24 bits vs 16 bits of resolution
    for index, (_, _, _, values) in enumerate(signals):
        read = recording.read(index, 0, len(values))
        assert np.max(np.abs(read - values)) < tolerance * max(1, np.max(np.abs(values)))
        part = recording.read(index, 300, 50)                                    # a window across a record boundary
        assert np.allclose(part, read[300:350])
    assert [(a.onset, a.duration, a.text) for a in recording.annotations] == [(1.5, 2.0, "Lights off"),
                                                                             (10.0, None, "Arousal")]
    text = describe_recording(recording, path.name)
    assert text.startswith(NOT_A_MEDICAL_DEVICE)
    assert "Haagse" not in text and "MCH-0234567" not in text and "1951" not in text and "PSG-1234" not in text
    assert "name present (masked)" in text and "birth date present (masked)" in text
    assert "Sex: female" in text and "Equipment: Telemetry03" in text and "Recorded: 2002 (day and month masked)" in text
    assert "Lights off" in text and "Fp1 (256 Hz, uV): min -50" in text
    shown = describe_recording(recording, path.name, show_identifiers=True)
    assert "Haagse Harry" in shown and "MCH-0234567" in shown and "02-MAY-1951" in shown


def test_edf_plain_header_truncated_file_and_unknown_record_count(tmp_path):
    path = write_edf(tmp_path / "plain.edf", eeg_signals(5), patient="John Smith 123", recording="any")
    data = bytearray(path.read_bytes())
    data[192:236] = b" " * 44                                                    # plain EDF (no "EDF+C")
    data[236:244] = b"-1      "                                                  # still recording: from the size
    path.write_bytes(bytes(data[:-100]))                                         # last record cut
    recording = read_edf(path)
    assert recording.format == "EDF" and recording.duration_s == 4
    text = describe_recording(recording, "plain.edf")
    assert "John Smith" not in text and "identification present (masked)" in text
    data[236:244] = b"9       "
    path.write_bytes(bytes(data))
    recording = read_edf(path)
    assert any("announces 9 data records" in n for n in recording.notes) and recording.duration_s == 5


def test_edf_plus_discontinuous_uses_record_times(tmp_path):
    path = write_edf(tmp_path / "d.edf", eeg_signals(4))
    data = bytearray(path.read_bytes())
    data[192:197] = b"EDF+D"
    path.write_bytes(bytes(data))
    recording = read_edf(path)
    assert recording.format == "EDF+D" and recording.duration_s == 4
    assert any("Discontinuous" in n for n in recording.notes)


@pytest.mark.parametrize("damage", ["short", "version", "count", "number"])
def test_damaged_edf_headers_are_refused(tmp_path, damage):
    path = write_edf(tmp_path / "x.edf", eeg_signals(2))
    data = bytearray(path.read_bytes())
    if damage == "short":
        data = data[:100]
    elif damage == "version":
        data[0:8] = b"9       "
    elif damage == "count":
        data[252:256] = b"99  "
    else:
        data[244:252] = b"abc     "
    path.write_bytes(bytes(data))
    with pytest.raises(SignalError):
        read_edf(path)


def test_tal_parsing():
    raw = b"+0\x14\x14\x00+12.5\x1530\x14Sleep stage W\x14Lights\x14\x00-1.0\x14\x14\x00\x00\x00"
    assert parse_tals(raw) == [(0.0, None, []), (12.5, 30.0, ["Sleep stage W", "Lights"]), (-1.0, None, [])]


# --------------------------------------------------------------------------- #
# WFDB
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("fmt", [16, 61, 80, 212])
def test_wfdb_formats_decode_to_physical_values(tmp_path, fmt):
    wave = ecg_wave()
    gain = 50 if fmt == 80 else 200
    header = write_wfdb(tmp_path, f"r{fmt}", [("MLII", wave), ("V5", wave * 0.5)], 360, fmt=fmt, gain=gain,
                        comments=["Age: 69 Sex: M", "Name: John Smith"], date="01/02/2003")
    recording = read_wfdb(header)
    assert recording.format == "WFDB" and recording.ecg
    assert [c.name for c in recording.channels] == ["MLII", "V5"] and recording.channels[0].fs == 360
    assert recording.duration_s == pytest.approx(20)
    step = 1 / gain
    assert np.max(np.abs(recording.read(0, 0, wave.size) - wave)) <= step
    assert np.max(np.abs(recording.read(1, 1001, 77) - wave[1001:1078] * 0.5)) <= step       # odd start (212 pairs)
    text = describe_recording(recording, header.name)
    assert "John Smith" not in text and "comment present (masked)" in text and "Age: 69 Sex: M" in text
    assert "Recorded: 2003 (day and month masked)" in text
    assert is_biosignal_file(header) and is_biosignal_file(header.with_suffix(".dat"))
    assert read_biosignal(header.with_suffix(".dat")).channels[0].name == "MLII"           # opened from the .dat


def test_wfdb_other_formats_and_invalid_samples(tmp_path):
    values = np.array([0, 100, -200, 300, -32768, 5], dtype=np.int64)
    for fmt, raw in ((24, b"".join(int(v).to_bytes(3, "little", signed=True) for v in values)),
                     (32, values.astype("<i4").tobytes()), (160, (values + 32768).astype("<u2").tobytes())):
        (tmp_path / f"f{fmt}.dat").write_bytes(raw)
        (tmp_path / f"f{fmt}.hea").write_text(f"f{fmt} 1 100 6\nf{fmt}.dat {fmt} 100/mV 16 0 0 0 0 ECG\n")
        read = read_wfdb(tmp_path / f"f{fmt}.hea").read(0, 0, 6)
        assert np.allclose(read[:4], [0, 1, -2, 3]) and read[5] == 0.05
        if fmt == 160:
            assert math.isnan(read[4])                                           # the invalid sample = no data
    (tmp_path / "f8.dat").write_bytes(np.array([1, 2, -1, 0], dtype=np.int8).tobytes())
    (tmp_path / "f8.hea").write_text("f8 1 10 4\nf8.dat 8 10 8 0 5 0 0 x\n")
    assert np.allclose(read_wfdb(tmp_path / "f8.hea").read(0, 0, 4), [0.6, 0.8, 0.7, 0.7])


def test_wfdb_annotations_counted_and_rhythm_text_kept(tmp_path):
    fs = 360
    header = write_wfdb(tmp_path, "100", [("MLII", ecg_wave())], fs)
    beats = [(int((0.4 + 0.8 * i) * fs), 5 if i % 5 == 0 else 1, "") for i in range(24)]
    write_annotations(tmp_path / "100.atr", beats + [(int(19.9 * fs), 28, "(AFIB")] + [(fs * 4000, 1, "")])
    items, counts = read_annotations(tmp_path / "100.atr", fs)
    assert counts["N (normal beat)"] == 20 and counts["V (premature ventricular contraction)"] == 5
    assert items[-1].onset == pytest.approx(4000)                                 # SKIP of a long interval
    recording = read_wfdb(header)
    assert [a.text for a in recording.annotations] == ["rhythm change: (AFIB"]
    assert len(recording.markers) == 25
    text = describe_recording(recording, "100.hea")
    assert "Annotated beats: 25" in text and "rhythm change: (AFIB" in text and "Annotation file: 100.atr" in text


def test_wfdb_unsafe_or_unsupported_headers(tmp_path):
    (tmp_path / "out.hea").write_text("out 1 250 10\n../secret.dat 16 200 12 0 0 0 0 x\n")
    with pytest.raises(SignalError, match="outside"):
        read_wfdb(tmp_path / "out.hea")
    (tmp_path / "multi.hea").write_text("multi/2 1 250 10\nseg1 5\nseg2 5\n")
    with pytest.raises(SignalError, match="multi-segment"):
        read_wfdb(tmp_path / "multi.hea")
    (tmp_path / "f310.dat").write_bytes(b"\0" * 12)
    (tmp_path / "f310.hea").write_text("f310 1 250 4\nf310.dat 310 200 12 0 0 0 0 x\n")
    with pytest.raises(SignalError, match="310"):
        read_wfdb(tmp_path / "f310.hea")
    (tmp_path / "gone.hea").write_text("gone 1 250 4\ngone.dat 16 200 12 0 0 0 0 x\n")
    with pytest.raises(SignalError, match="not found"):
        read_wfdb(tmp_path / "gone.hea")


# --------------------------------------------------------------------------- #
# HL7 aECG
# --------------------------------------------------------------------------- #

def test_aecg_leads_scaling_annotations_and_masked_subject(tmp_path):
    fs = 500
    wave = ecg_wave(fs, 10)
    path = write_aecg(tmp_path / "ecg.xml", [(lead, wave * k) for lead, k in (("I", 1), ("II", 2), ("AVR", -1))],
                      fs, subject_id="SUBJ-42", name="Jane Doe", birth="19600101",
                      annotations=[("MDC_ECG_TIME_PD_QT", 400, "ms")])
    assert is_biosignal_file(path)
    recording = read_biosignal(path)
    assert recording.format == "HL7 aECG" and recording.ecg
    assert [c.name for c in recording.channels] == ["I", "II", "aVR"] and recording.channels[0].unit == "uV"
    assert recording.duration_s == pytest.approx(10)
    assert np.max(np.abs(recording.read(1, 0, 5000) / 1000 - wave * 2)) < 0.001
    text = describe_recording(recording, "ecg.xml")
    assert "Jane" not in text and "SUBJ-42" not in text and "19600101" not in text
    assert "subject id present (masked)" in text and "TIME_PD_QT = 400 ms" in text and "Sex: female" in text


def test_aecg_hostile_or_foreign_xml_refused(tmp_path):
    bomb = tmp_path / "bomb.xml"
    bomb.write_text('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]>'
                    '<AnnotatedECG xmlns="urn:hl7-org:v3">&a;</AnnotatedECG>')
    with pytest.raises(SignalError, match="entity"):
        read_biosignal(bomb)
    other = tmp_path / "other.xml"
    other.write_text("<root><AnnotatedECG/></root>")
    assert not is_biosignal_file(other)
    empty = tmp_path / "empty.xml"
    empty.write_text('<AnnotatedECG xmlns="urn:hl7-org:v3"><component><series/></component></AnnotatedECG>')
    with pytest.raises(SignalError, match="without leads"):
        read_biosignal(empty)


# --------------------------------------------------------------------------- #
# Statistics, selection, plots
# --------------------------------------------------------------------------- #

def test_statistics_and_clipping(tmp_path):
    flat = np.concatenate([np.linspace(-1, 1, 512), np.ones(512)])          # half of it stuck at the maximum
    path = write_edf(tmp_path / "clip.edf", [("EMG", "mV", 256, flat)])
    recording = read_edf(path)
    stats = channel_stats(recording, 0)
    assert stats["max"] == pytest.approx(1, abs=1e-3) and stats["n"] == 1024 and stats["at_limits"] > 0.4
    assert "possible clipping" in describe_recording(recording, "clip.edf")
    assert select_channels(recording, ["emg"]) == [0] and select_channels(recording, ["1"]) == [0]
    with pytest.raises(SignalError):
        select_channels(recording, ["nope"])


def test_plots_generic_and_ecg_paper(tmp_path):
    edf = read_edf(write_edf(tmp_path / "eeg.edf", eeg_signals(), annotations=[(2, None, "Arousal")]))
    generic = plot_recording(edf, tmp_path / "eeg.png", [0, 1, 2], 1, 5, 1200, "eeg")
    image = Image.open(generic)
    assert image.size[0] == 1200 and image.size[1] > 3 * 80
    assert image.getpixel((5, 5)) == (255, 255, 255)                          # white background: not ECG paper
    only_ecg = plot_recording(edf, tmp_path / "ecg_only.png", [2], 0, 10, 1200, "ecg")
    assert Image.open(only_ecg).getpixel((2, 2)) == (255, 250, 250)            # the ECG channel alone: ECG paper
    wfdb = read_wfdb(write_wfdb(tmp_path, "w", [("MLII", ecg_wave())], 360))
    paper = Image.open(plot_recording(wfdb, tmp_path / "w.png", [0], 0, 10, 1600, "w")).convert("RGB")
    colours = set(paper.getdata())
    assert (240, 160, 160) in colours and (250, 215, 215) in colours           # 5 mm and 1 mm grid lines
    long = plot_recording(wfdb, tmp_path / "long.png", [0], 0, 20, 400, "long")  # dense: min/max envelope
    assert Image.open(long).size[0] >= 400


def test_short_description_has_no_identifiers(tmp_path):
    path = write_edf(tmp_path / "s.edf", eeg_signals(), patient=PATIENT, recording=RECORDING)
    line = short_description(read_edf(path), "s.edf")
    assert line.startswith("EDF+C recording: 3 channels (Fp1, Fp2, ECG)") and "Haagse" not in line
    assert NOT_A_MEDICAL_DEVICE in line
