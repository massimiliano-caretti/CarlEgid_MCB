"""
Readers that crashed on damaged files in the fuzz harness (tests/unit/api/routes/files/test_review_fuzz_readers.py) now raise their
module's own error (a ValueError the tools already report): malformed XML and zip documents, PDFs that are empty or
truncated, CSV with a field over the csv limit or a stray newline in a field, workbooks that are not workbooks,
files that are not databases.
"""

from __future__ import annotations

import zipfile
from xml.etree import ElementTree

import pytest

HUGE_FIELD = "a," + "x" * 200_000 + "\n1,2\n"          # one field over csv's 131072-character limit
STRAY_NEWLINE = "a,b\n1,\"x\rbroken\n"                    # "new-line character seen in unquoted field"


def test_safe_xml_damage_is_a_value_error_and_still_a_parse_error():
    from engine.formats.common.safety import DamagedDocument, DamagedXml, safe_xml

    for data in (b"", b"<root><a>", b"\x00\xff garbage", b'<?xml version="1.0" encoding="UTo-8"?><r/>'):
        with pytest.raises(DamagedXml) as caught:
            safe_xml(data)
        assert isinstance(caught.value, ValueError) and isinstance(caught.value, ElementTree.ParseError)
        assert isinstance(caught.value, DamagedDocument)


def test_safe_zip_of_a_non_zip_is_damaged(tmp_path):
    from engine.formats.common.safety import DamagedZip, SafeZip

    for name, data in (("empty.docx", b""), ("random.epub", b"PK\x03\x04garbage" * 20)):
        path = tmp_path / name
        path.write_bytes(data)
        with pytest.raises(DamagedZip) as caught:
            SafeZip(path)
        assert isinstance(caught.value, ValueError) and isinstance(caught.value, zipfile.BadZipFile)


@pytest.mark.parametrize("data", [b"", b"%PDF-1.4\n1 0 obj", b"\x00" * 300])
def test_damaged_pdf_text(tmp_path, data):
    pytest.importorskip("pypdf")
    from engine.knowledge.loaders.documents import load_pdf_document
    from engine.formats.common.safety import DamagedDocument

    path = tmp_path / "bad.pdf"
    path.write_bytes(data)
    with pytest.raises(DamagedDocument):
        load_pdf_document(path)


@pytest.mark.parametrize("text", [HUGE_FIELD, STRAY_NEWLINE])
def test_csv_readers_raise_their_own_errors(tmp_path, text):
    from engine.domains.science.biology import BiologyError
    from engine.domains.science.biology.diversity import from_table
    from engine.domains.engineering.electrical import ElectricalError
    from engine.domains.engineering.electrical.files import _rows
    from engine.domains.everyday.fitness.imports import ImportFailure, read_csv_text
    from engine.formats.health.devices import DeviceError
    from engine.formats.health.devices import read_csv_text as device_csv
    from engine.domains.humanities.history.timeline import TimelineError, read_csv
    from engine.domains.engineering.naval import NavalError
    from engine.domains.engineering.naval.hull import read_offsets_csv
    from engine.domains.professional.finance import PersonalFinanceError
    from engine.domains.professional.finance.budget import _csv_rows
    from engine.domains.humanities.social_science.data import DataError, from_csv_text
    from engine.domains.engineering.vehicles import VehicleError
    from engine.domains.engineering.vehicles.logs import parse_log

    cases = [(from_table, BiologyError), (_rows, ElectricalError), (read_csv_text, ImportFailure),
             (device_csv, DeviceError), (read_csv, TimelineError), (read_offsets_csv, NavalError),
             (_csv_rows, PersonalFinanceError), (from_csv_text, DataError), (parse_log, VehicleError)]
    for reader, error in cases:
        assert issubclass(error, ValueError)
        try:
            reader(text)
        except ValueError:
            continue                                        # the module's error (or a plain value error)
        except Exception as exc:                            # noqa: BLE001 - anything else is the old crash
            pytest.fail(f"{reader.__module__}.{reader.__name__}: {type(exc).__name__}: {exc}")


def test_table_files_raise_their_own_errors(tmp_path):
    from engine.domains.science.academic.figures import FigureError, read_rows as figure_rows
    from engine.domains.professional.business import BusinessError
    from engine.domains.professional.business.kpi import read_rows as kpi_rows
    from engine.formats.tabular import TabularError, read_table

    huge = tmp_path / "huge.csv"
    huge.write_text(HUGE_FIELD)
    workbook = tmp_path / "fake.xlsx"
    workbook.write_bytes(b"not a workbook at all")
    with pytest.raises(FigureError):
        figure_rows(huge)
    for path in (huge, workbook):
        with pytest.raises(BusinessError):
            kpi_rows(path)
        with pytest.raises(TabularError):
            read_table(path)


def test_nmap_xml_and_qualcoder_damage(tmp_path):
    from engine.domains.computing.security.netscan import safe_xml
    from engine.domains.humanities.social_science.formats import read_qualcoder

    with pytest.raises(ValueError, match="malformed XML"):
        safe_xml("<nmaprun><host>")
    database = tmp_path / "project.qda"
    database.write_bytes(b"SQLite format 3\x00" + b"\x01" * 500)
    with pytest.raises(ValueError, match="not a readable database"):
        read_qualcoder(database)


def test_apple_health_export_that_is_not_a_zip(tmp_path):
    from engine.formats.health.devices import DeviceError, _apple_xml

    path = tmp_path / "export.zip"
    path.write_bytes(b"garbage")
    with pytest.raises(DeviceError, match="not a readable zip"):
        _apple_xml(path, str(tmp_path / "out"))


def test_binary_headers_cut_short(tmp_path):
    from engine.domains.engineering.aeronautics import AeroError
    from engine.domains.engineering.aeronautics.logs import ULOG_MAGIC, read_log
    from engine.domains.engineering.robotics import RoboticsError
    from engine.domains.engineering.robotics.formats import read_las

    ulog = tmp_path / "cut.ulg"
    ulog.write_bytes(ULOG_MAGIC + b"\x01\x02\x03")
    with pytest.raises(AeroError):
        read_log(ulog)
    las = tmp_path / "cut.las"
    las.write_bytes(b"LASF" + b"\x01" * 200)
    with pytest.raises(RoboticsError, match="truncated"):
        read_las(las)


def test_sanger_trace_cut_in_the_header(tmp_path):
    from engine.domains.science.bioinformatics import BioError
    from engine.domains.science.bioinformatics.records import read_sequences

    path = tmp_path / "cut.ab1"
    path.write_bytes(b"ABIF\x00\x65" + b"\x00" * 10)
    with pytest.raises(BioError, match="truncated"):
        read_sequences(path)


def test_readiness_ml_and_event_log_files(tmp_path):
    from engine.domains.everyday.fitness.endurance import EnduranceError, read_rows
    from engine.domains.science.mlresearch.datasets import DatasetError, records

    one_column = tmp_path / "readiness.csv"
    one_column.write_text("")
    try:
        read_rows(one_column)                                # an empty / one-column file: no csv.Error escapes
    except EnduranceError:
        pass
    huge = tmp_path / "huge.csv"
    huge.write_text(HUGE_FIELD)
    with pytest.raises(EnduranceError):
        read_rows(huge)
    with pytest.raises(DatasetError):
        records(huge)
    pytest.importorskip("Evtx.Evtx")
    from engine.domains.computing.sysadmin.configs import _evtx
    from engine.domains.computing.sysadmin.report import Report

    empty = tmp_path / "empty.evtx"
    empty.write_bytes(b"")
    report = Report("sys_config", "linux")
    _evtx(report, empty, "linux")
    assert any("not readable" in line for line in report.unchecked)


def test_more_csv_tables(tmp_path):
    from engine.domains.engineering.architecture import ArchitectureError
    from engine.domains.engineering.architecture.readers import read_price_list
    from engine.domains.science.chemistry.signals import SignalError, read_xy
    from engine.formats.health.labs import parse_csv

    huge = tmp_path / "huge.csv"
    huge.write_text("code;description;unit;price\n" + HUGE_FIELD.replace(",", ";"))
    with pytest.raises(ArchitectureError):
        read_price_list(huge)
    with pytest.raises(SignalError):
        read_xy(huge)
    with pytest.raises(ValueError, match="unreadable table"):
        parse_csv(HUGE_FIELD)


def test_damaged_sqlite_schema(tmp_path):
    import sqlite3

    from engine.formats.sqlite.guard import SqliteError
    from engine.formats.sqlite.reader import inspect_database

    path = tmp_path / "bad.db"
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT)")
    connection.commit()
    connection.close()
    data = bytearray(path.read_bytes())
    data[data.index(b"INTEGER") + 7] = 0xFF                 # schema text that is not UTF-8
    path.write_bytes(bytes(data))
    with pytest.raises(SqliteError):
        inspect_database(path)


def test_security_reports_that_are_not_objects():
    from engine.domains.computing.security import osvdb

    with pytest.raises(ValueError, match="osv-scanner"):
        osvdb.parse_osv_scanner(12)
    with pytest.raises(ValueError, match="SARIF"):
        osvdb.read_sarif([1, 2])


def test_xliff_with_an_unknown_encoding():
    from engine.domains.humanities.translation.units import TranslationFormatError
    from engine.domains.humanities.translation.xmlfmt import parse

    with pytest.raises(TranslationFormatError):
        parse(b'<?xml version="1.0" encoding="UTFA8"?><xliff/>')


def test_zip_documents_damaged_inside(tmp_path):
    from engine.formats.common.safety import DamagedDocument, MissingMember, SafeZip

    path = tmp_path / "empty_inside.docx"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("other.txt", "x")
    with SafeZip(path) as document, pytest.raises(MissingMember) as caught:
        document.read("word/document.xml")
    assert isinstance(caught.value, KeyError) and isinstance(caught.value, ValueError)
    pytest.importorskip("docx")
    from engine.knowledge.loaders.documents import load_docx_document

    with pytest.raises(DamagedDocument):
        load_docx_document(path)
