"""
Statistical files: the pure-Python SPSS reader (engine/sandbox/helpers/pylib/carlegid_spss.py) and the description
carlegid_data builds from it, on .sav/.zsav files written by a tiny writer below (no pyreadstat):

  - uncompressed, bytecode-compressed (bias 100) and zlib-compressed (.zsav) data, little- and big-endian;
  - variable labels, value labels (record 3/4 and subtype 21 for long strings), discrete and range missing values,
    measurement levels (subtype 11), long variable names (13), a very long string (14), the encoding (20),
    documents (6), the weight variable and the file label;
  - corrupt files fail with SpssFormatError (never a hang or a crash);
  - when PSPP is installed: our files are read back by PSPP, and files PSPP writes (.sav, .zsav) are read by us;
  - when R with foreign is installed: the Rscript backend (also for .por files made by PSPP).
"""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path

import pytest

PYLIB = Path(__file__).resolve().parents[5] / "engine" / "sandbox" / "helpers" / "pylib"
sys.path.insert(0, str(PYLIB))
import carlegid_data  # noqa: E402
import carlegid_spss  # noqa: E402

C_LOCALE = {**os.environ, "LC_ALL": "C", "LANG": "C"}          # PSPP parses numbers with the locale
needs_pspp = pytest.mark.skipif(not shutil.which("pspp-convert") or not shutil.which("pspp"), reason="PSPP not installed")


def r_has_foreign() -> bool:
    if not shutil.which("Rscript"):
        return False
    done = subprocess.run(["Rscript", "--vanilla", "-e", "cat(requireNamespace('foreign', quietly=TRUE))"],
                          capture_output=True, text=True, timeout=60)
    return done.stdout.strip().endswith("TRUE")


needs_r_foreign = pytest.mark.skipif(not r_has_foreign(), reason="R with the foreign package not installed")


# --------------------------------------------------------------------------- #
# A tiny SPSS system-file writer (test data only)
# --------------------------------------------------------------------------- #

SYSMIS = -1.7976931348623157e308
COMMENT_TAIL = "END"
LONG_COMMENT = "x" * 260 + COMMENT_TAIL          # a very long string: 300 bytes, two segments


def fmt(kind: int, width: int, decimals: int = 0) -> int:
    return (kind << 16) | (width << 8) | decimals


# name, width, label, print format, missing (count, values), segments of a very long string
VARIABLES = [
    ("ID", 0, "Identifier", fmt(5, 8, 0), (0, [])),
    ("SEX", 0, "Sex of the respondent", fmt(5, 1, 0), (1, [9.0])),
    ("INCOME", 0, "Monthly income (€)", fmt(5, 8, 2), (-2, [-99.0, -1.0])),
    ("CITY", 12, "Città", fmt(1, 12, 0), (0, [])),
    ("QLONGNAM", 0, "", fmt(5, 4, 0), (0, [])),
    ("BIRTH", 0, "Birth date", fmt(20, 11, 0), (0, [])),
]
ROWS = [
    [1.0, 1.0, 1500.5, "Rome", 3.0, 13_000_000_000.0, LONG_COMMENT],
    [2.0, 2.0, -5.0, "Milano", None, None, "short"],
    [3.0, 9.0, 2000.0, "Città", 1000.0, 13_100_000_000.0, ""],
    [4.0, 1.0, 3000.0, "", 120.0, 13_200_000_000.0, "z" * 252],
]


def write_sav(path: Path, compression: int = 0, endian: str = "<", zlib_block: int = 64) -> Path:
    """An SPSS system file with the dictionary above (compression 0 none, 1 bytecode, 2 zlib .zsav)."""
    def i32(*values):
        return struct.pack(endian + f"{len(values)}i", *values)

    def f64(*values):
        return struct.pack(endian + f"{len(values)}d", *values)

    def name8(text: str) -> bytes:
        return text.encode("ascii").ljust(8)

    records = b""
    slots: list[tuple[str, int]] = []                   # (kind, width) per slot: numeric / string segment
    display = []
    for name, width, label, print_format, (missing_count, missing_values) in VARIABLES:
        raw_label = label.encode("utf-8")
        records += i32(2, width, 1 if raw_label else 0, missing_count, print_format, print_format) + name8(name)
        if raw_label:
            records += i32(len(raw_label)) + raw_label.ljust((len(raw_label) + 3) // 4 * 4, b" ")
        records += f64(*missing_values)
        span = 1 if width == 0 else (width + 7) // 8
        slots.append(("n" if width == 0 else "s", width))
        for _ in range(span - 1):
            records += i32(2, -1, 0, 0, 0, 0) + b" " * 8
            slots.append(("c", 0))
        display.append({"SEX": 1, "CITY": 1}.get(name, 3))
    # The very long string COMMENT (300 bytes): segment 1 width 255 (32 slots), segment 2 width 48 (6 slots)
    for short_name, width in (("COMMENT", 255), ("COMME0", 48)):
        records += i32(2, width, 0, 0, fmt(1, width), fmt(1, width)) + name8(short_name)
        slots.append(("s", width))
        for _ in range((width + 7) // 8 - 1):
            records += i32(2, -1, 0, 0, 0, 0) + b" " * 8
            slots.append(("c", 0))
        display.append(1)
    case_size = len(slots)

    # value labels of SEX (dictionary index 2, 1-based)
    labels = [(1.0, "Male"), (2.0, "Female"), (9.0, "No answer")]
    records += i32(3, len(labels))
    for value, text in labels:
        raw = text.encode("utf-8")
        records += f64(value) + bytes([len(raw)]) + raw.ljust(((len(raw) + 1 + 7) // 8) * 8 - 1, b" ")
    records += i32(4, 1, 2)
    # documents
    records += i32(6, 1) + "Survey 2026, wave 1".encode().ljust(80)
    # extensions: machine integers (code page 65001), floats, display, long names, very long string, encoding
    records += i32(7, 3, 4, 8) + i32(1, 0, 0, -1, 1, 1, 2 if endian == "<" else 1, 65001)
    records += i32(7, 4, 8, 3) + f64(SYSMIS, 1.7976931348623157e308, -1.7976931348623157e308)
    display_ints = [n for measure in display for n in (measure, 8, 1)]
    records += i32(7, 11, 4, len(display_ints)) + i32(*display_ints)
    long_names = "ID=ID\tSEX=sex\tINCOME=income\tCITY=city\tQLONGNAM=question_with_a_long_name\tBIRTH=birth\t" \
                 "COMMENT=comment".encode()
    records += i32(7, 13, 1, len(long_names)) + long_names
    very_long = b"COMMENT=00300\x00\t"
    records += i32(7, 14, 1, len(very_long)) + very_long
    records += i32(7, 20, 1, 5) + b"UTF-8"
    # value labels of a long string (subtype 21): city "Rome" = "Capital"
    entry = i32(len(b"city")) + b"city" + i32(12, 1) + i32(12) + b"Rome".ljust(12) + i32(7) + b"Capital"
    records += i32(7, 21, 1, len(entry)) + entry
    records += i32(999, 0)

    product = b"@(#) SPSS DATA FILE CarlEgid test writer".ljust(60)
    file_label = "Test survey ä".encode().ljust(64)
    header = (b"$FL3" if compression == 2 else b"$FL2") + product + i32(2, case_size, compression, 1, len(ROWS)) \
        + f64(100.0) + b"08 Oct 26" + b"12:00:00" + file_label + b"\x00" * 3
    assert len(header) == 176

    # case slots
    raw_slots: list[list[bytes | None]] = []
    for row in ROWS:
        values: list[bytes | None] = []
        cells = iter(row)
        index = 0
        text_comment = None
        while index < len(slots):
            kind, width = slots[index]
            if kind == "n":
                value = next(cells)
                values.append(None if value is None else f64(value))
                index += 1
            else:
                if width in (255, 48):                       # the COMMENT segments
                    if text_comment is None:
                        text_comment = next(cells).encode()
                        data = text_comment[:255].ljust(256)
                    else:
                        data = text_comment[255:].ljust(48)
                        data = data.ljust((48 + 7) // 8 * 8)
                else:
                    data = next(cells).encode().ljust((width + 7) // 8 * 8)
                for k in range(0, len(data), 8):
                    values.append(data[k:k + 8])
                index += len(data) // 8
        assert len(values) == case_size
        raw_slots.append(values)

    if compression == 0:
        data = b"".join((v if v is not None else f64(SYSMIS)) for row in raw_slots for v in row)
    else:
        stream = bytearray()
        codes, extra = [], b""

        def flush():
            nonlocal codes, extra
            stream.extend(bytes(codes + [0] * (8 - len(codes))) + extra)
            codes, extra = [], b""

        for row in raw_slots:
            for position, value in enumerate(row):
                kind = slots[position][0]
                if value is None:
                    code, raw = 255, b""
                elif kind == "n" and struct.unpack(endian + "d", value)[0].is_integer() \
                        and 1 <= struct.unpack(endian + "d", value)[0] + 100 <= 251:
                    code, raw = int(struct.unpack(endian + "d", value)[0] + 100), b""
                elif kind != "n" and value == b" " * 8:
                    code, raw = 254, b""
                else:
                    code, raw = 253, value
                codes.append(code)
                extra += raw
                if len(codes) == 8:
                    flush()
        codes.append(252)
        flush()
        data = bytes(stream)
        if compression == 2:
            start = len(header) + len(records)
            blocks = [data[k:k + zlib_block] for k in range(0, len(data), zlib_block)]
            compressed = [zlib.compress(block) for block in blocks]
            body_offset = start + 24
            trailer_offset = body_offset + sum(len(c) for c in compressed)
            entries, uncompressed_offset, compressed_offset = b"", start, body_offset
            for block, packed in zip(blocks, compressed):
                entries += struct.pack(endian + "qqii", uncompressed_offset, compressed_offset, len(block), len(packed))
                uncompressed_offset += len(block)
                compressed_offset += len(packed)
            trailer = struct.pack(endian + "qqii", -100, 0, zlib_block, len(blocks)) + entries
            data = struct.pack(endian + "3q", start, trailer_offset, len(trailer)) + b"".join(compressed) + trailer
    path.write_bytes(header + records + data)
    return path


# --------------------------------------------------------------------------- #
# The reader
# --------------------------------------------------------------------------- #

def check_dictionary(sav: carlegid_spss.SavFile) -> None:
    names = [v.name for v in sav.variables]
    assert names == ["ID", "sex", "income", "city", "question_with_a_long_name", "birth", "comment"]
    by_name = {v.name: v for v in sav.variables}
    assert sav.encoding == "utf-8"
    assert sav.case_count == 4
    assert sav.file_label == "Test survey ä"
    assert sav.documents == ["Survey 2026, wave 1"]
    assert sav.weight == "ID"
    assert by_name["income"].label == "Monthly income (€)"
    assert by_name["income"].missing_range == (-99.0, -1.0)
    assert by_name["income"].print_format == "F8.2"
    assert by_name["sex"].missing == [9.0]
    assert by_name["sex"].value_labels == {1.0: "Male", 2.0: "Female", 9.0: "No answer"}
    assert by_name["sex"].measure == "nominal" and by_name["income"].measure == "scale"
    assert by_name["city"].width == 12 and by_name["city"].label == "Città"
    assert by_name["city"].value_labels == {"Rome": "Capital"}
    assert by_name["comment"].width == 300 and len(by_name["comment"].segments) == 2
    assert by_name["birth"].format_type == "DATE"


def check_cases(sav: carlegid_spss.SavFile) -> None:
    rows = list(sav.cases())
    assert len(rows) == 4
    assert rows[0][:5] == [1.0, 1.0, 1500.5, "Rome", 3.0]
    assert rows[0][6] == LONG_COMMENT
    assert rows[1][4] is None and rows[1][5] is None and rows[1][6] == "short"
    assert rows[2][3] == "Città" and rows[2][4] == 1000.0
    assert rows[3][3] == "" and rows[3][6] == "z" * 252
    assert list(sav.cases(limit=2)) == rows[:2]


@pytest.mark.parametrize("compression", [0, 1, 2])
@pytest.mark.parametrize("endian", ["<", ">"])
def test_reader_reads_every_compression_and_byte_order(tmp_path, compression, endian):
    path = write_sav(tmp_path / ("data.zsav" if compression == 2 else "data.sav"), compression, endian)
    sav = carlegid_spss.SavFile(str(path))
    check_dictionary(sav)
    check_cases(sav)
    assert sav.compression == compression


def test_spss_dates_are_seconds_since_1582():
    assert carlegid_spss.spss_datetime(13_000_000_000.0).year == 1994
    assert carlegid_spss.spss_datetime(None) is None


@pytest.mark.parametrize("cut", [10, 200, 400, 900])
def test_truncated_or_corrupt_files_fail_cleanly(tmp_path, cut):
    good = write_sav(tmp_path / "good.sav", 1).read_bytes()
    bad = tmp_path / "bad.sav"
    bad.write_bytes(good[:cut])
    with pytest.raises(carlegid_spss.SpssFormatError):
        list(carlegid_spss.SavFile(str(bad)).cases())


def test_not_a_system_file(tmp_path):
    path = tmp_path / "fake.sav"
    path.write_bytes(b"hello world" * 40)
    with pytest.raises(carlegid_spss.SpssFormatError):
        carlegid_spss.SavFile(str(path))


def test_implausible_counts_are_refused(tmp_path):
    good = bytearray(write_sav(tmp_path / "good.sav").read_bytes())
    # the first variable label length -> huge
    good[176 + 32:176 + 36] = struct.pack("<i", 2_000_000_000)
    bad = tmp_path / "bad.sav"
    bad.write_bytes(bytes(good))
    with pytest.raises(carlegid_spss.SpssFormatError):
        carlegid_spss.SavFile(str(bad))


def test_encoding_fallback_when_unknown(tmp_path):
    data = write_sav(tmp_path / "a.sav").read_bytes().replace(b"UTF-8", b"XX-99")
    path = tmp_path / "b.sav"
    path.write_bytes(data)
    sav = carlegid_spss.SavFile(str(path))
    assert sav.encoding == "cp1252" and any("unknown encoding" in w for w in sav.warnings)
    assert sav.variables[0].name == "ID"


# --------------------------------------------------------------------------- #
# The description (inspect_file / summarize_document), pure Python
# --------------------------------------------------------------------------- #

def test_describe_shows_dictionary_rows_and_statistics(tmp_path, monkeypatch):
    monkeypatch.setattr(carlegid_data, "has_module", lambda name: False)        # no pyreadstat here
    text = carlegid_data.describe(str(write_sav(tmp_path / "survey.sav", 1)))
    assert "SPSS system file (bytecode-compressed)" in text and "carlegid_spss" in text
    assert "Cases (rows): 4   Variables: 7" in text
    assert "File label: Test survey ä" in text and "Weight variable: ID" in text
    assert 'sex  "Sex of the respondent"  numeric  format F1  measure nominal  missing 9' in text
    assert "labels {1=Male; 2=Female; 9=No answer}" in text
    assert "missing -99 thru -1" in text
    assert "question_with_a_long_name" in text
    assert "First rows:" in text and "Rome" in text
    # statistics: income 1500.5, 2000, 3000 (-5 is user-missing); sex 9 is user-missing
    assert "income: n=3 mean=2167 sd=763.5 min=1500.5 max=3000 missing=1 wmean=2438" in text   # weight: ID
    assert "sex: n=3 missing=1 frequencies 1 (Male): 2; 2 (Female): 1" in text
    assert "carlegid_data.load(path)" in text


def test_describe_is_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(carlegid_data, "has_module", lambda name: False)
    monkeypatch.setattr(carlegid_data, "DESCRIBE_VARIABLES", 2)
    monkeypatch.setattr(carlegid_data, "STATS_CELLS", 2)
    monkeypatch.setattr(carlegid_data, "stats_rows", lambda count: 2)
    text = carlegid_data.describe(str(write_sav(tmp_path / "survey.sav")))
    assert "... and 5 more variables" in text
    assert "(statistics and preview over the first 2 cases)" in text


def test_file_inspector_routes_spss_files(tmp_path):
    path = write_sav(tmp_path / "survey.zsav", 2)
    helper = PYLIB.parent / "file_inspector.py"
    done = subprocess.run([sys.executable, "-I", str(helper), str(path)], capture_output=True, text=True, timeout=120, env=C_LOCALE)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "zlib-compressed" in done.stdout and "question_with_a_long_name" in done.stdout


# --------------------------------------------------------------------------- #
# Cross-checks with PSPP (an independent implementation), when installed
# --------------------------------------------------------------------------- #

def pspp_csv(path: Path, tmp_path: Path) -> str:
    target = tmp_path / f"{path.stem}_{path.suffix[1:]}.csv"
    done = subprocess.run(["pspp-convert", str(path), str(target)], capture_output=True, text=True, timeout=120, env=C_LOCALE)
    assert done.returncode == 0, done.stderr
    return target.read_text(encoding="utf-8", errors="replace")


@needs_pspp
@pytest.mark.parametrize("compression", [0, 1, 2])
def test_pspp_reads_our_test_files(tmp_path, compression):
    """The writer of these tests is right (so the reader is tested against the real format)."""
    path = write_sav(tmp_path / ("w.zsav" if compression == 2 else "w.sav"), compression)
    text = pspp_csv(path, tmp_path)
    assert "question_with_a_long_name" in text.splitlines()[0]
    assert "Rome" in text and LONG_COMMENT in text and "Città" in text


PSPP_SYNTAX = """
DATA LIST LIST /id (F8.0) score (F8.2) group (F1.0) name (A20).
BEGIN DATA
1 10.5 1 "Anna"
2 20.25 2 "Bruno"
3 -9 1 "Carla"
END DATA.
VARIABLE LABELS score 'Test score' /group 'Group'.
VALUE LABELS group 1 'Control' 2 'Treatment'.
MISSING VALUES score (-9).
VARIABLE LEVEL group (NOMINAL) /score (SCALE).
"""


def pspp_make(tmp_path: Path, command: str, target: Path) -> Path:
    syntax = tmp_path / "make.sps"
    syntax.write_text(PSPP_SYNTAX + command.replace("TARGET", f"'{target}'") + "\n", encoding="utf-8")
    done = subprocess.run(["pspp", "-b", str(syntax)], capture_output=True, text=True, timeout=120, cwd=tmp_path,
                          env=C_LOCALE)
    assert target.exists(), done.stdout + done.stderr
    return target


@needs_pspp
@pytest.mark.parametrize("extension, compress_flag", [("sav", None), ("sav", "/COMPRESSED"), ("zsav", "/ZCOMPRESSED")])
def test_we_read_files_written_by_pspp(tmp_path, extension, compress_flag):
    target = pspp_make(tmp_path, f"RENAME VARIABLES (name = participant_full_name).\n"
                                 f"SAVE OUTFILE=TARGET {compress_flag or '/UNCOMPRESSED'}.", tmp_path / f"pspp.{extension}")
    sav = carlegid_spss.SavFile(str(target))
    by_name = {v.name: v for v in sav.variables}
    assert list(by_name) == ["id", "score", "group", "participant_full_name"]
    assert by_name["score"].label == "Test score" and by_name["score"].missing == [-9.0]
    assert by_name["group"].value_labels == {1.0: "Control", 2.0: "Treatment"}
    assert by_name["group"].measure == "nominal"
    rows = list(sav.cases())
    assert [r[0] for r in rows] == [1.0, 2.0, 3.0]
    assert rows[1][1] == 20.25 and rows[2][3] == "Carla"
    text = carlegid_data.describe_table(carlegid_data._spss_pure(str(target), None, None))
    assert "score: n=2 mean=15.38" in text


# --------------------------------------------------------------------------- #
# The R backend (foreign::read.spss), when installed
# --------------------------------------------------------------------------- #

@needs_r_foreign
def test_rscript_backend_reads_a_system_file(tmp_path):
    table = carlegid_data._spss_rscript(str(write_sav(tmp_path / "r.sav", 1)), None)
    assert table.meta["backend"].startswith("R foreign")
    assert table.meta["rows"] == 4
    names = [v["name"] for v in table.meta["variables"]]
    assert "question_with_a_long_name" in names or "QLONGNAM" in names
    sex = next(v for v in table.meta["variables"] if v["name"].lower() == "sex")
    assert sex["value_labels"].get(1.0) == "Male"
    assert sex["missing"] == [9.0]


@needs_r_foreign
@needs_pspp
def test_portable_file_through_rscript(tmp_path, monkeypatch):
    target = pspp_make(tmp_path, "EXPORT OUTFILE=TARGET.", tmp_path / "p.por")
    monkeypatch.setattr(carlegid_data, "has_module", lambda name: False)
    text = carlegid_data.describe(str(target))
    assert "SPSS portable file" in text and "R foreign" in text
    assert "Cases (rows): 3" in text
    assert "1=Control; 2=Treatment" in text and '"Test score"' in text
    assert "SCORE: n=2 mean=15.38" in text                # -9 is user-missing


def test_portable_file_without_any_backend_names_what_to_install(tmp_path, monkeypatch):
    path = tmp_path / "old.por"
    path.write_bytes(b"ASCII SPSS PORT FILE" + b" " * 300)
    monkeypatch.setattr(carlegid_data, "has_module", lambda name: False)
    monkeypatch.setattr(carlegid_data.shutil, "which", lambda name: None)
    with pytest.raises(RuntimeError, match="pyreadstat or R with the 'foreign' package"):
        carlegid_data.describe(str(path))


def test_inspector_reports_an_unreadable_file_as_text(tmp_path):
    path = tmp_path / "broken.sav"
    path.write_bytes(b"$FL2" + b"\x00" * 50)
    helper = PYLIB.parent / "file_inspector.py"
    done = subprocess.run([sys.executable, "-I", str(helper), str(path)], capture_output=True, text=True, timeout=120)
    assert done.returncode == 1 and "Cannot read the file: SpssFormatError" in done.stdout
