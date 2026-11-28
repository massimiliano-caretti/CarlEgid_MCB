"""
Hostile-file corpus of the file-reader fuzz harness (tests/unit/api/routes/files/test_review_fuzz_readers.py).

For a file extension, `corpus(ext, seed, budget)` returns named byte strings: empty, random bytes, a valid-looking
sample truncated at a random point, the sample with random byte flips and invalid UTF-8 / NUL bytes, and a huge
header (the sample's head followed by hundreds of kilobytes of header-like filler, or one enormous text line).
The samples are tiny valid (or valid-looking) files built here with the standard library: ZIP containers (Office,
OpenDocument, EPUB, KMZ...), XML, JSON, text formats with their typical syntax, SQLite, WAV, PNG, PDF, EDF, FITS,
HDF5 / MAT / FCS headers. Everything is derived from a fixed seed: the same seed gives the same bytes.
"""

from __future__ import annotations

import gzip
import io
import json
import random
import sqlite3
import struct
import tempfile
import wave
import zipfile
import zlib
from pathlib import Path

XML_EXTS = {"xml", "gpx", "kml", "svg", "akn", "eaf", "xlf", "xliff", "ts", "fdx", "fcpxml", "mlt", "cdxml", "rdml",
            "sbml", "gramps", "graphml", "gexf", "musicxml", "landxml", "ifc", "qde", "html", "xsd", "launch", "world",
            "sysml", "aird", "nmap_xml"}
ZIP_EXTS = {"zip", "docx", "xlsx", "pptx", "odt", "ods", "epub", "kmz", "3mf", "qdpx", "qdc", "jasp", "omv", "pkpass",
            "fzz", "ggb", "scriv", "spv", "nwb_zip", "ufp", "ira", "aup3_zip"}
JSON_EXTS = {"json", "geojson", "ipynb", "czml", "otio", "omm", "sarif", "sbom", "lss"}
TEXT_SAMPLES: dict[str, str] = {
    "csv": "date,amount,description\n2026-01-02,12.50,coffee\n2026-01-03,-3.00,\"bus, ticket\"\n",
    "tsv": "a\tb\tc\n1\t2\t3\n4\t5\t6\n",
    "srt": "1\n00:00:01,000 --> 00:00:02,500\nHello\n\n2\n00:00:03,000 --> 00:00:04,000\nWorld\n",
    "vtt": "WEBVTT\n\n00:00:01.000 --> 00:00:02.500\nHello\n\n00:00:03.000 --> 00:00:04.000\nWorld\n",
    "ics": "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:1@x\r\nDTSTART:20260102T090000Z\r\n"
           "DTEND:20260102T100000Z\r\nSUMMARY:Meeting\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n",
    "vcf": "BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Ada Lovelace\r\nTEL:+39 02 1234\r\nEMAIL:ada@example.org\r\nEND:VCARD\r\n",
    "eml": "From: a@example.org\r\nTo: b@example.org\r\nSubject: Test\r\nDate: Fri, 02 Jan 2026 10:00:00 +0000\r\n"
           "MIME-Version: 1.0\r\nContent-Type: multipart/mixed; boundary=XX\r\n\r\n--XX\r\nContent-Type: text/plain\r\n\r\n"
           "body\r\n--XX\r\nContent-Type: application/octet-stream; name=a.bin\r\nContent-Transfer-Encoding: base64\r\n"
           "\r\nAAEC\r\n--XX--\r\n",
    "mbox": "From a@example.org Fri Jan  2 10:00:00 2026\nFrom: a@example.org\nSubject: one\n\nbody one\n\n"
            "From b@example.org Fri Jan  2 11:00:00 2026\nFrom: b@example.org\nSubject: two\nIn-Reply-To: <x>\n\ntwo\n",
    "ged": "0 HEAD\n1 GEDC\n2 VERS 5.5.1\n0 @I1@ INDI\n1 NAME John /Doe/\n1 BIRT\n2 DATE 1 JAN 1900\n0 @F1@ FAM\n"
           "1 HUSB @I1@\n0 TRLR\n",
    "bib": "@article{key1,\n  author = {Doe, John and Roe, Jane},\n  title = {A {T}itle},\n  year = {2020},\n}\n",
    "ris": "TY  - JOUR\nAU  - Doe, John\nTI  - A title\nPY  - 2020\nER  - \n",
    "tex": "\\documentclass{article}\n\\begin{document}\n\\section{Intro}\nText \\cite{key1}.\n\\end{document}\n",
    "po": "msgid \"\"\nmsgstr \"Content-Type: text/plain; charset=UTF-8\\n\"\n\nmsgid \"Hello\"\nmsgstr \"Ciao\"\n",
    "lrc": "[ar:Someone]\n[00:01.00]First line\n[00:05.50]Second line\n",
    "cue": "FILE \"a.wav\" WAVE\n  TRACK 01 AUDIO\n    TITLE \"One\"\n    INDEX 01 00:00:00\n",
    "m3u": "#EXTM3U\n#EXTINF:123,Artist - Title\nmusic/a.mp3\n",
    "edl": "TITLE: x\n001  AX       V     C        00:00:00:00 00:00:05:00 01:00:00:00 01:00:05:00\n",
    "ledger": "2026/01/02 Coffee\n    Expenses:Food    EUR 3.50\n    Assets:Cash\n",
    "nc": "G21\nG90\nG0 X0 Y0 Z5\nG1 Z-1 F100\nG1 X10 Y10 F500\nG4 P500\nM30\n",
    "hex": ":10010000214601360121470136007EFE09D2190140\n:00000001FF\n",
    "vcd": "$timescale 1ns $end\n$scope module top $end\n$var wire 1 ! clk $end\n$upscope $end\n$enddefinitions $end\n"
           "#0\n0!\n#5\n1!\n",
    "sql": "CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT);\nSELECT * FROM t WHERE id = 1;\n",
    "yaml": "name: test\nitems:\n  - a: 1\n  - b: [1, 2]\n",
    "ini": "[section]\nkey = value\nnumber = 12\n",
    "md": "# Title\n\nSome *text* with a [link](http://example.org).\n\n## Part\n\n- one\n- two\n",
    "txt": "Chapter 1\n\nIt was a dark and stormy night. \"Hello,\" she said.\n\nChapter 2\n\nThe end.\n",
    "fountain": "INT. HOUSE - DAY\n\nANNA\nHello.\n\nEXT. STREET - NIGHT\n",
    "net": "*Vertices 3\n1 \"a\"\n2 \"b\"\n3 \"c\"\n*Edges\n1 2\n2 3\n",
    "tle": "ISS (ZARYA)\n1 25544U 98067A   26001.50000000  .00016717  00000-0  10270-3 0  9002\n"
           "2 25544  51.6400 208.9163 0006317  69.9862  25.2906 15.49165393 99999\n",
    "fasta": ">seq1 test\nATGCGTACGTTAGC\n>seq2\nMKVLAAGIV\n",
    "pcd": "VERSION .7\nFIELDS x y z\nSIZE 4 4 4\nTYPE F F F\nCOUNT 1 1 1\nWIDTH 2\nHEIGHT 1\nPOINTS 2\n"
           "DATA ascii\n0 0 0\n1 1 1\n",
    "ply": "ply\nformat ascii 1.0\nelement vertex 3\nproperty float x\nproperty float y\nproperty float z\n"
           "end_header\n0 0 0\n1 0 0\n0 1 0\n",
    "pgm": "P2\n2 2\n255\n0 255\n255 0\n",
    "hea": "100 2 360 650000\n100.dat 212 200 11 1024 995 -22131 0 MLII\n100.dat 212 200 11 1024 1011 20052 0 V5\n",
    "hl7": "MSH|^~\\&|LAB|X|Y|Z|202601020900||ORU^R01|1|P|2.5\rPID|1||123||Doe^John\rOBX|1|NM|GLU^Glucose||95|mg/dL\r",
    "log": "2026-01-02 10:00:00 INFO start\n2026-01-02 10:00:01 WARNING something\n",
    "sps": "GET FILE='data.sav'.\nFREQUENCIES VARIABLES=age.\n",
    "cfg": "[general]\nname = x\n",
    "ndjson": "{\"a\": 1}\n{\"a\": 2}\n",
}
MAGIC: dict[str, bytes] = {
    "pdf": b"%PDF-1.4\n", "png": b"\x89PNG\r\n\x1a\n", "gz": b"\x1f\x8b\x08\x00", "edf": b"0       ",
    "bdf": b"\xffBIOSEMI", "fits": b"SIMPLE  =                    T", "h5": b"\x89HDF\r\n\x1a\n",
    "h5ad": b"\x89HDF\r\n\x1a\n", "nc": b"CDF\x01", "mat": b"MATLAB 5.0 MAT-file", "fcs": b"FCS3.0    ",
    "sav": b"$FL2@(#) SPSS DATA FILE", "zsav": b"$FL3@(#) SPSS DATA FILE", "dta": b"<stata_dta><header>",
    "rds": b"X\n\x00\x00\x00\x03", "mid": b"MThd\x00\x00\x00\x06", "wav": b"RIFF", "abf": b"ABF2",
    "ulg": b"ULog\x01\x12\x35", "mcap": b"\x89MCAP0\r\n", "bag": b"#ROSBAG V2.0\n", "ab1": b"ABIF",
    "fit": b"\x0e\x10\x00\x00\x00\x00\x00\x00.FIT", "elf": b"\x7fELF\x02\x01\x01", "uf2": b"UF2\nWQ]\x9e",
    "pst": b"!BDN", "ost": b"!BDN", "p7m": b"\x30\x82", "p7s": b"\x30\x82", "mo": b"\xde\x12\x04\x95",
    "las": b"LASF", "laz": b"LASF", "svs": b"II*\x00", "ndpi": b"II*\x00", "scn": b"II*\x00", "tiff": b"II*\x00",
    "db3": b"SQLite format 3\x00", "duckdb": b"\x00" * 8 + b"DUCK", "ibw": b"\x05\x00", "root": b"root",
    "spc": b"\x00K", "spa": b"Spectral Data File", "xpt": b"HEADER RECORD*******LIBRARY HEADER RECORD!!!!!!!",
    "por": b"SPSS PORT FILE", "blend": b"BLENDER-v300", "photon": b"\x12\xfd\x00\x19", "ctb": b"\x86\x00\xfd\x12",
}


def _zip_sample(ext: str) -> bytes:
    xml = b'<?xml version="1.0" encoding="UTF-8"?><root xmlns:w="urn:x"><w:p><w:t>Hello</w:t></w:p></root>'
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("mimetype", b"application/vnd.oasis.opendocument.text" if ext in ("odt", "ods")
                         else b"application/epub+zip")
        archive.writestr("[Content_Types].xml", xml)
        archive.writestr("word/document.xml", xml)
        archive.writestr("xl/workbook.xml", xml)
        archive.writestr("content.xml", xml)
        archive.writestr("META-INF/container.xml", xml)
        archive.writestr("doc.kml", xml)
        archive.writestr("project.qde", xml)
        archive.writestr("pass.json", b'{"formatVersion": 1, "description": "x"}')
        archive.writestr("data.csv", b"a,b\n1,2\n")
    return buffer.getvalue()


def _sqlite_sample() -> bytes:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "s.db"
        connection = sqlite3.connect(path)
        connection.executescript("CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT, value REAL);"
                                 "CREATE INDEX i ON t(name);"
                                 "INSERT INTO t (name, value) VALUES ('a', 1.5), ('b', 2.5), ('c', NULL);")
        connection.commit()
        connection.close()
        return path.read_bytes()


def _wav_sample() -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(8000)
        handle.writeframes(b"".join(struct.pack("<h", (i * 997) % 20000 - 10000) for i in range(800)))
    return buffer.getvalue()


def _png_sample() -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + bytes([x * 30 % 256, 0, 255 - x]) * 4 for x in range(4))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def _pdf_sample() -> bytes:
    return (b"%PDF-1.4\n1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
            b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
            b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 4 0 R >> endobj\n"
            b"4 0 obj << /Length 35 >> stream\nBT /F1 12 Tf 10 10 Td (Hello) Tj ET\nendstream endobj\n"
            b"trailer << /Root 1 0 R /Size 5 >>\n%%EOF\n")


def _edf_sample() -> bytes:
    signals, records = 1, 2
    header = (b"0".ljust(8) + b"patient".ljust(80) + b"recording".ljust(80) + b"02.01.26" + b"10.00.00"
              + str(256 * (signals + 1)).encode().ljust(8) + b"".ljust(44) + str(records).encode().ljust(8)
              + b"1".ljust(8) + str(signals).encode().ljust(4))
    header += (b"EEG".ljust(16) + b"".ljust(80) + b"uV".ljust(8) + b"-100".ljust(8) + b"100".ljust(8)
               + b"-32768".ljust(8) + b"32767".ljust(8) + b"".ljust(80) + b"4".ljust(8) + b"".ljust(32))
    return header + struct.pack("<8h", *range(8))


def _fits_sample() -> bytes:
    cards = ["SIMPLE  =                    T", "BITPIX  =                    8", "NAXIS   =                    1",
             "NAXIS1  =                    4", "END"]
    header = "".join(card.ljust(80) for card in cards).ljust(2880).encode()
    return header + bytes([1, 2, 3, 4]).ljust(2880, b"\x00")


def sample(ext: str) -> bytes:
    """A tiny valid (or valid-looking) file of the extension."""
    ext = ext.lower()
    if ext in ZIP_EXTS:
        return _zip_sample(ext)
    if ext in ("db", "sqlite", "sqlite3", "db3", "gpkg", "aup3", "mbtiles"):
        return _sqlite_sample()
    if ext == "wav":
        return _wav_sample()
    if ext in ("png",):
        return _png_sample()
    if ext == "pdf":
        return _pdf_sample()
    if ext in ("edf", "bdf"):
        return _edf_sample()
    if ext in ("fits", "fit_astro"):
        return _fits_sample()
    if ext == "gz":
        return gzip.compress(b"line one\nline two\n", mtime=0)
    if ext in XML_EXTS:
        return (b'<?xml version="1.0" encoding="UTF-8"?>\n<root version="1"><item id="1" name="a">text &amp; more'
                b'</item><item id="2"><child value="3.5"/></item></root>\n')
    if ext in JSON_EXTS:
        return json.dumps({"version": 1, "items": [{"id": 1, "name": "a", "values": [1, 2.5, None]}],
                           "cells": [], "metadata": {}}).encode()
    if ext in TEXT_SAMPLES:
        return TEXT_SAMPLES[ext].encode()
    if ext in MAGIC:
        return MAGIC[ext] + bytes(range(256)) * 2
    return TEXT_SAMPLES["txt"].encode()


def corpus(ext: str, seed: int, budget: int = 1, huge_bytes: int = 256 * 1024) -> list[tuple[str, bytes]]:
    """
    The hostile variants of one extension: (name, bytes). budget > 1 adds more random cuts / flips (long runs).
    """
    rng = random.Random(seed)
    base = sample(ext)
    files: list[tuple[str, bytes]] = [("empty", b""), ("random", rng.randbytes(4096))]
    for round_ in range(budget):
        cut = rng.randint(1, max(1, len(base) - 1))
        files.append((f"truncated{round_}", base[:cut]))
        flipped = bytearray(base)
        for _ in range(max(1, len(flipped) // 40)):
            flipped[rng.randrange(len(flipped))] = rng.randrange(256)
        position = rng.randrange(len(flipped) + 1)
        flipped[position:position] = b"\x00\xff\xfe\xc3("              # NUL and invalid UTF-8 in the middle
        files.append((f"malformed{round_}", bytes(flipped)))
    head = base[:64] if len(base) > 64 else base
    filler = b"9" * huge_bytes if rng.random() < 0.5 else (b"A" * (huge_bytes // 2) + b"\n" + b"," * (huge_bytes // 2))
    files.append(("huge_header", head + filler + base[len(head):]))
    return files
