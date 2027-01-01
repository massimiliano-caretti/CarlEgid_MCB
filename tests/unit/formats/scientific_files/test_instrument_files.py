"""
Open instrument formats (engine/formats/scientific_files/instruments.py), on files written here byte by byte:

  - netCDF 3: fixed and record variables (two padded record variables, and one 2-byte record variable stored
    without padding), attributes; ANDI-CHROM (time axis from delay + interval, in minutes), ANDI-MS (TIC summed from
    the scans when total_intensity is empty, a scan with no points); a netCDF file that is not ANDI is not claimed;
  - mzML: the TIC of the MS1 spectra (zlib and plain, 32 and 64-bit arrays), a stored TIC chromatogram in seconds
    preferred, the MS/MS spectra with their precursor for msms_match, a DOCTYPE and Numpress arrays refused;
  - XRDML: 2Theta from start / end positions, a diffraction peak found by chem_analyze's peak list;
  - inspect_file's family and description (with the plot), and chem_analyze's reading of each as x-y data.
"""

from __future__ import annotations

import base64
import struct
import zlib

import numpy as np
import pytest

from engine.formats.scientific_files import ScienceError
from engine.formats.scientific_files import instruments
from engine.formats.scientific_files.describe import describe, short_description
from engine.formats.scientific_files.detect import science_family

NC_DTYPES = {3: ">i2", 4: ">i4", 5: ">f4", 6: ">f8"}


def _nc_name(text: str) -> bytes:
    raw = text.encode()
    return struct.pack(">i", len(raw)) + raw + b"\0" * (-len(raw) % 4)


def _nc_attributes(attributes: dict) -> bytes:
    if not attributes:
        return struct.pack(">ii", 0, 0)
    out = struct.pack(">ii", 0x0C, len(attributes))
    for key, value in attributes.items():
        raw, kind = (value.encode(), 2) if isinstance(value, str) else (np.asarray(value, ">f8").tobytes(), 6)
        out += _nc_name(key) + struct.pack(">ii", kind, len(raw) // (1 if kind == 2 else 8)) + raw
        out += b"\0" * (-len(raw) % 4)
    return out


def write_nc3(path, dims, attributes, variables, records=0):
    """A classic netCDF file: variables [(name, dim ids, type, values)], the record dimension has length 0."""
    record_dim = next((i for i, (_, size) in enumerate(dims) if size == 0), None)
    raw = {name: np.asarray(values, NC_DTYPES[kind]).tobytes() for name, _, kind, values in variables}
    is_record = {name: bool(ids) and ids[0] == record_dim for name, ids, _, _ in variables}
    record_vars = [name for name, *_ in variables if is_record[name]]
    single = len(record_vars) == 1
    per_record = {name: len(raw[name]) // records for name in record_vars}

    def header(begins):
        out = b"CDF\x01" + struct.pack(">i", records)
        out += struct.pack(">ii", 0x0A, len(dims)) + b"".join(_nc_name(n) + struct.pack(">i", s) for n, s in dims)
        out += _nc_attributes(attributes) + struct.pack(">ii", 0x0B, len(variables))
        for name, ids, kind, _ in variables:
            size = per_record[name] if is_record[name] else len(raw[name])
            out += _nc_name(name) + struct.pack(">i", len(ids)) + b"".join(struct.pack(">i", i) for i in ids)
            out += _nc_attributes({}) + struct.pack(">iii", kind, size + (-size % 4), begins.get(name, 0))
        return out

    at = len(header({}))
    begins, body = {}, b""
    for name, *_ in variables:
        if not is_record[name]:
            begins[name] = at + len(body)
            body += raw[name] + b"\0" * (-len(raw[name]) % 4)
    offset = at + len(body)
    for name in record_vars:
        begins[name] = offset
        offset += per_record[name] if single else per_record[name] + (-per_record[name] % 4)
    for r in range(records):
        for name in record_vars:
            chunk = raw[name][r * per_record[name]:(r + 1) * per_record[name]]
            body += chunk if single else chunk + b"\0" * (-len(chunk) % 4)
    path.write_bytes(header(begins) + body)
    return path


def test_andi_chromatography_with_a_single_short_record_variable(tmp_path):
    path = write_nc3(tmp_path / "run.cdf", [("point_number", 0)],
                     {"detector_unit": "mAU", "retention_unit": "seconds", "sample_name": "std 1"},
                     [("actual_sampling_interval", [], 6, [0.5]), ("actual_delay_time", [], 6, [60.0]),
                      ("ordinate_values", [0], 3, [0, 5, 20, 5, 0, 1])], records=6)
    trace = instruments.read_trace(path)
    assert trace["y"].tolist() == [0, 5, 20, 5, 0, 1] and trace["y_label"] == "mAU"
    assert trace["x"] == pytest.approx([(60 + 0.5 * i) / 60 for i in range(6)])
    assert trace["metadata"]["sample_name"] == "std 1" and science_family(path) == "instrument"
    climate = write_nc3(tmp_path / "climate.cdf", [("time", 2)], {}, [("temperature", [0], 5, [1.5, 2.5])])
    assert science_family(climate) is None
    with pytest.raises(ScienceError, match="not ANDI"):
        instruments.read_andi(climate)


def test_andi_mass_spectrometry_tic_summed_from_two_record_variables(tmp_path):
    path = write_nc3(tmp_path / "gcms.cdf", [("scan_number", 3), ("point_number", 0)], {},
                     [("scan_acquisition_time", [0], 6, [60.0, 120.0, 180.0]),
                      ("total_intensity", [0], 6, [0.0, 0.0, 0.0]), ("point_count", [0], 4, [2, 0, 3]),
                      ("mass_values", [1], 5, [50, 51, 60, 61, 62]),
                      ("intensity_values", [1], 5, [1, 2, 3, 4, 5])], records=5)
    trace = instruments.read_trace(path)
    assert trace["y"].tolist() == [3.0, 0.0, 12.0] and trace["x"] == pytest.approx([1.0, 2.0, 3.0])
    assert "summed" in trace["notes"][0] and trace["metadata"]["scans"] == 3


def _b64(values, f32=False, compress=True) -> str:
    raw = np.asarray(values, "<f4" if f32 else "<f8").tobytes()
    return base64.b64encode(zlib.compress(raw) if compress else raw).decode()


def _array(accession, values, f32=False, compress=True, unit="", numpress=False) -> str:
    unit_text = f' unitAccession="{unit}"' if unit else ""
    extra = '<cvParam accession="MS:1002312"/>' if numpress else ""
    return (f'<binaryDataArray><cvParam accession="{"MS:1000521" if f32 else "MS:1000523"}"/>'
            f'<cvParam accession="{"MS:1000574" if compress else "MS:1000576"}"/>{extra}'
            f'<cvParam accession="{accession}"{unit_text}/><binary>{_b64(values, f32, compress)}</binary>'
            f'</binaryDataArray>')


def _spectrum(ident, level, minutes, mz, intensity, precursor=None, **options) -> str:
    selected = (f'<precursorList><precursor><selectedIonList><selectedIon><cvParam accession="MS:1000744" '
                f'value="{precursor}"/></selectedIon></selectedIonList></precursor></precursorList>') if precursor else ""
    return (f'<spectrum id="{ident}" defaultArrayLength="{len(mz)}"><cvParam accession="MS:1000511" value="{level}"/>'
            f'<scanList><scan><cvParam accession="MS:1000016" value="{minutes}" unitAccession="UO:0000031"/></scan>'
            f'</scanList>{selected}<binaryDataArrayList>{_array("MS:1000514", mz, **options)}'
            f'{_array("MS:1000515", intensity, **options)}</binaryDataArrayList></spectrum>')


def _mzml(spectra: str, chromatograms: str = "") -> str:
    return (f'<?xml version="1.0" encoding="utf-8"?><indexedmzML xmlns="http://psi.hupo.org/ms/mzml"><mzML>'
            f'<run><spectrumList>{spectra}</spectrumList>'
            f'<chromatogramList>{chromatograms}</chromatogramList></run></mzML></indexedmzML>')


def test_mzml_tic_and_msms_spectra(tmp_path):
    from engine.domains.science.chemistry import signals

    path = tmp_path / "run.mzML"
    path.write_text(_mzml(_spectrum("s1", 1, 1.0, [100, 101], [4, 6]) +
                          _spectrum("s2", 2, 1.5, [55.0, 77.5, 91.0], [10, 50, 100], precursor=200.1, f32=True) +
                          _spectrum("s3", 1, 2.0, [100, 102], [10, 20], compress=False)))
    trace = instruments.read_trace(path)
    assert trace["x"].tolist() == [1.0, 2.0] and trace["y"].tolist() == [10.0, 30.0]
    assert trace["metadata"] == {"MS1 spectra": 2, "MS2 spectra": 1} and science_family(path) == "instrument"
    (msms,) = list(signals.spectra_of(path))
    assert msms["precursormz"] == pytest.approx(200.1) and msms["peaks"][2] == pytest.approx((91.0, 100.0))
    assert signals.read_xy(path)["y"].tolist() == [10.0, 30.0]

    stored = tmp_path / "stored.mzML"
    tic = ('<chromatogram id="TIC"><cvParam accession="MS:1000235"/><binaryDataArrayList>'
           + _array("MS:1000595", [60, 120, 180], unit="UO:0000010") + _array("MS:1000515", [1, 9, 4])
           + '</binaryDataArrayList></chromatogram>')
    stored.write_text(_mzml(_spectrum("s1", 1, 1.0, [100], [4]), tic))
    read = instruments.read_trace(stored)
    assert read["x"].tolist() == [1.0, 2.0, 3.0] and read["y"].tolist() == [1.0, 9.0, 4.0]
    assert "stored TIC" in read["source"]

    hostile = tmp_path / "hostile.mzML"
    hostile.write_text('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><mzML>&a;</mzML>')
    with pytest.raises(ScienceError, match="refused"):
        instruments.read_trace(hostile)
    packed = tmp_path / "packed.mzML"
    packed.write_text(_mzml(_spectrum("s1", 1, 1.0, [100], [4], numpress=True)))
    with pytest.raises(ScienceError, match="Numpress"):
        instruments.read_trace(packed)


def test_xrdml_peak_and_descriptions(tmp_path):
    from engine.domains.science.chemistry import signals

    angles = np.linspace(20, 40, 401)
    counts = 50 + 1000 * np.exp(-((angles - 28.44) / 0.1) ** 2)
    path = tmp_path / "silicon.xrdml"
    path.write_text(
        '<?xml version="1.0" encoding="UTF-8"?><xrdMeasurements xmlns="http://www.xrdml.com/XRDMeasurement/1.5">'
        '<sample><id>Si standard</id></sample><xrdMeasurement><usedWavelength intended="K-Alpha 1">'
        '<kAlpha1 unit="Angstrom">1.5405980</kAlpha1></usedWavelength><scan><dataPoints>'
        '<positions axis="2Theta" unit="deg"><startPosition>20</startPosition><endPosition>40</endPosition>'
        '</positions><commonCountingTime unit="seconds">1.0</commonCountingTime>'
        f'<intensities unit="counts">{" ".join(f"{c:.1f}" for c in counts)}</intensities></dataPoints></scan>'
        '</xrdMeasurement></xrdMeasurements>')
    table = signals.read_xy(path)
    assert table["x_label"] == "2θ (deg)" and table["x"].size == 401
    peaks = signals.peak_list(table["x"], table["y"])
    assert peaks["peaks"][0]["x"] == pytest.approx(28.45, abs=0.06)
    from engine.core.settings import ScienceSettings

    settings = ScienceSettings()
    text, files = describe(path, settings, tmp_path / "outputs")
    assert "XRDML" in text and "highest at x = 28.45" in text and "1.5405980" in text
    assert files and files[0].exists() and files[0].suffix == ".png"
    assert "XRDML" in short_description(path, settings)
