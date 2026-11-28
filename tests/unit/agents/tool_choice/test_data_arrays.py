"""
I39 columnar and scientific data through carlegid_data (carlegid_arrays.py) in the agent's Python environment
(pyarrow, scipy, h5py): the engine's own environment has none of them, so every check runs a small driver script in
an interpreter that has them (CARLEGID_AGENT_PYTHON, the usual chatbot_agent environment, or this one), and is
skipped on a machine without one. The files are written in the tests by the libraries themselves (pyarrow.parquet,
pyarrow.ipc, scipy.io.netcdf_file, h5py with the netCDF-C layout), not only by carlegid_data.save:

  - Parquet: schema, row groups, footer statistics over ALL rows while only a bounded number is read, load(columns);
  - Feather v2 / Arrow IPC file and stream: rows counted, load() round trip;
  - NetCDF 3: unlimited dimension, attributes, _FillValue skipped and scale_factor applied in the statistics, char
    variables as text, load(decode); CDF-5 refused with a readable message;
  - NetCDF 4 (HDF5 with dimension scales, as netCDF-C writes it): dimensions, variable dimensions, internal
    attributes hidden, the pure dimension not listed as a variable;
  - HDF5: groups, attributes, external / soft links listed and never followed, a large dataset sampled (bounded);
  - save() round trips (.parquet .feather .arrows .csv .nc .nc4 .h5) and file_inspector end to end;
  - the engine: inspect_file / summarize_document reach the helper; the keyword routing offers inspect_file for these
    files and the tools chosen for unrelated requests are exactly those of before.
"""

from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from engine.agents.tool_choice import tool_selector

PYLIB = Path(__file__).resolve().parents[4] / "engine" / "sandbox" / "helpers" / "pylib"
INSPECTOR = PYLIB.parent / "file_inspector.py"


def find_python(*modules: str) -> str | None:
    candidates = [os.environ.get("CARLEGID_AGENT_PYTHON"),
                  str(Path.home() / "miniforge3" / "envs" / "chatbot_agent" / "bin" / "python"), sys.executable]
    for candidate in candidates:
        if not candidate or not Path(candidate).exists():
            continue
        done = subprocess.run([candidate, "-c", "import " + ", ".join(modules)], capture_output=True, timeout=120)
        if done.returncode == 0:
            return candidate
    return None


ARROW_PY = find_python("pandas", "pyarrow")
SCIENCE_PY = find_python("pandas", "scipy", "h5py")
needs_arrow = pytest.mark.skipif(ARROW_PY is None, reason="no Python with pyarrow")
needs_science = pytest.mark.skipif(SCIENCE_PY is None, reason="no Python with scipy and h5py")


def run_driver(python: str, tmp_path: Path, body: str) -> str:
    driver = tmp_path / "driver.py"
    driver.write_text(f"import sys\nsys.path.insert(0, {str(PYLIB)!r})\nimport carlegid_data\n"
                      + textwrap.dedent(body), encoding="utf-8")
    done = subprocess.run([python, str(driver)], capture_output=True, text=True, timeout=300, cwd=tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


# --------------------------------------------------------------------------- #
# Parquet / Feather / Arrow
# --------------------------------------------------------------------------- #

@needs_arrow
def test_parquet_schema_footer_statistics_and_bounded_rows(tmp_path):
    out = run_driver(ARROW_PY, tmp_path, """
        import pyarrow as pa, pyarrow.parquet as pq
        n = 30000
        table = pa.table({"id": pa.array(range(n), pa.int64()),
                          "value": pa.array([i * 0.5 for i in range(n)], pa.float64()),
                          "city": pa.array(["Rome", "Milan", None] * (n // 3)),
                          "flag": pa.array([True, False] * (n // 2))},
                         metadata={"source": "station network"})
        pq.write_table(table, "big.parquet", row_group_size=10000, compression="zstd")
        carlegid_data.STATS_CELLS = 4000                           # rows read = max(1000, 4000 / 4)
        text = carlegid_data.describe("big.parquet")
        print(text)
        df = carlegid_data.load("big.parquet", columns=["id", "city"], max_rows=7)
        assert list(df.columns) == ["id", "city"] and len(df) == 7
        assert df.attrs["carlegid"]["rows"] == n
        full = carlegid_data.load("big.parquet")
        assert len(full) == n and full["value"].iloc[-1] == (n - 1) * 0.5
    """)
    assert "Parquet (read with pyarrow" in out
    assert "Cases (rows): 30000   Variables: 4" in out
    assert "3 row groups" in out
    assert "(statistics and preview over the first 1000 cases)" in out
    assert "value  numeric  format double" in out and "city  string  format string" in out
    assert "metadata source = station network" in out
    # the footer covers all rows although only 1000 were read
    assert "id: min=0 max=29999 nulls=0 compression=ZSTD" in out
    assert "city: min=Milan max=Rome nulls=10000" in out
    assert "carlegid_data.load(path)" in out


@needs_arrow
def test_feather_and_arrow_ipc_file_and_stream(tmp_path):
    out = run_driver(ARROW_PY, tmp_path, """
        import pandas as pd, pyarrow as pa, pyarrow.feather as feather, pyarrow.ipc as ipc
        table = pa.table({"x": [1, 2, 3, 4], "label": ["a", "b", "c", "d"],
                          "when": pd.to_datetime(["2024-01-01", "2024-01-02", "2024-01-03", "2024-01-04"])})
        feather.write_feather(table, "t.feather")
        with pa.OSFile("t.arrows", "wb") as sink, ipc.new_stream(sink, table.schema) as writer:
            writer.write_table(table.slice(0, 2)); writer.write_table(table.slice(2))
        for name in ("t.feather", "t.arrows"):
            print(carlegid_data.describe(name))
            df = carlegid_data.load(name)
            assert df["x"].tolist() == [1, 2, 3, 4] and df["label"].tolist() == ["a", "b", "c", "d"]
    """)
    assert "Arrow IPC file / Feather v2" in out and "Arrow IPC stream" in out
    assert "Arrow IPC stream, 2 record batches" in out
    assert out.count("Cases (rows): 4   Variables: 3") == 2
    assert "when: n=4 min=2024-01-01 max=2024-01-04" in out


@needs_arrow
def test_save_round_trips_for_the_arrow_formats_and_csv(tmp_path):
    run_driver(ARROW_PY, tmp_path, """
        import pandas as pd
        df = pd.DataFrame({"a": [1.5, 2.5], "b": ["x", "y"]})
        for name in ("o.parquet", "o.pq", "o.feather", "o.arrow", "o.arrows"):
            assert carlegid_data.save(df, name) == name
            back = carlegid_data.load(name)
            assert back["a"].tolist() == [1.5, 2.5] and back["b"].tolist() == ["x", "y"], name
        carlegid_data.save({"a": [1, 2]}, "o.csv")
        assert open("o.csv", encoding="utf-8").read().split() == ["a", "1", "2"]
        try:
            carlegid_data.save(df, "o.xyz")
            raise AssertionError("unknown extension accepted")
        except ValueError as exc:
            assert ".parquet" in str(exc)
    """)


@needs_arrow
def test_a_file_without_the_parquet_signature_is_refused(tmp_path):
    out = run_driver(ARROW_PY, tmp_path, """
        open("fake.parquet", "wb").write(b"not parquet at all")
        try:
            carlegid_data.describe("fake.parquet")
        except ValueError as exc:
            print("refused:", exc)
    """)
    assert "refused: not a Parquet" in out


# --------------------------------------------------------------------------- #
# NetCDF 3
# --------------------------------------------------------------------------- #

@needs_science
def test_netcdf3_dimensions_attributes_fill_and_scale(tmp_path):
    out = run_driver(SCIENCE_PY, tmp_path, """
        import numpy as np, scipy.io
        with scipy.io.netcdf_file("obs.nc", "w", version=1) as f:
            f.title = "Station observations"
            f.createDimension("time", None)
            f.createDimension("station", 3)
            f.createDimension("strlen", 6)
            t = f.createVariable("time", "d", ("time",)); t.units = "days since 2024-01-01"
            t[:] = np.arange(4)
            v = f.createVariable("temp", "h", ("time", "station"))
            v.units = "K"; v.scale_factor = 0.5; v.add_offset = 200.0; v._FillValue = np.int16(-999)
            v[:] = np.array([[100, 102, -999], [104, 106, 108], [110, 112, 114], [116, -999, 120]], dtype="int16")
            n = f.createVariable("name", "c", ("station", "strlen"))
            n[:] = np.array([list(s.ljust(6, "\\0")) for s in ("Rome", "Milan", "Turin")], dtype="S1")
        print(carlegid_data.describe("obs.nc"))
        data = carlegid_data.load("obs.nc")
        assert data.dims == {"time": 4, "station": 3, "strlen": 6} and data.unlimited == ["time"]
        assert data.variable_dims["temp"] == ("time", "station")
        assert data.attrs["title"] == "Station observations"
        assert np.isnan(data["temp"][0, 2]) and data["temp"][0, 0] == 250.0
        assert list(data["name"]) == ["Rome", "Milan", "Turin"]
        raw = carlegid_data.load("obs.nc", decode=False, variables=["temp"])
        assert list(raw) == ["temp"] and raw["temp"][0, 2] == -999
    """)
    assert "NetCDF 3 (classic CDF-1" in out
    assert "Dimensions: time=4 (unlimited), station=3, strlen=6" in out
    assert "@title = Station observations" in out
    assert "temp(time, station)" in out and "(record variable)" in out
    # 2 fill values skipped, the 10 others unpacked: 100*0.5+200 = 250 ... 120*0.5+200 = 260
    assert "n=10 mean=254.6 sd=3.204 min=250 max=260 missing=2" in out
    assert "text sample=['Rome', 'Milan', 'Turin']" in out


@needs_science
def test_cdf5_and_hdf4_are_refused_with_a_message(tmp_path):
    out = run_driver(SCIENCE_PY, tmp_path, """
        open("big.nc", "wb").write(b"CDF\\x05" + b"\\0" * 64)
        open("old.hdf", "wb").write(b"\\x0e\\x03\\x13\\x01" + b"\\0" * 64)
        for name in ("big.nc", "old.hdf"):
            try:
                carlegid_data.describe(name)
            except ValueError as exc:
                print("refused:", exc)
    """)
    assert "refused: NetCDF CDF-5" in out and "nccopy" in out
    assert "refused: HDF4 file" in out


# --------------------------------------------------------------------------- #
# NetCDF 4 and HDF5 (h5py)
# --------------------------------------------------------------------------- #

NETCDF4_WRITER = """
    import h5py, numpy as np
    with h5py.File("model.nc", "w") as f:                      # the layout netCDF-C writes
        f.attrs["_NCProperties"] = b"version=2,netcdf=4.9.2,hdf5=1.14.3"
        f.attrs["Conventions"] = "CF-1.8"
        lat = f.create_dataset("lat", data=np.array([10.0, 20.0, 30.0]))
        lat.make_scale("lat"); lat.attrs["units"] = "degrees_north"
        time = f.create_dataset("time", shape=(2,), maxshape=(None,), dtype="f4")
        time.make_scale("This is a netCDF dimension but not a netCDF variable.         2")
        sst = f.create_dataset("sst", data=np.array([[1.0, 2.0, np.nan], [4.0, 5.0, -1e30]], dtype="f4"))
        sst.dims[0].attach_scale(time); sst.dims[1].attach_scale(lat)
        sst.attrs["_FillValue"] = np.float32(-1e30); sst.attrs["long_name"] = "sea surface temperature"
        sst.attrs["_Netcdf4Dimid"] = 1
"""


@needs_science
def test_netcdf4_through_h5py_dimensions_and_variables(tmp_path):
    out = run_driver(SCIENCE_PY, tmp_path, NETCDF4_WRITER + """
    print(carlegid_data.describe("model.nc"))
    data = carlegid_data.load("model.nc")
    assert data.format == "netcdf4"
    assert data.dims == {"lat": 3, "time": 2} and data.unlimited == ["time"]
    assert "time" not in data                                   # a dimension without values
    assert data.variable_dims["sst"] == ("time", "lat")
    assert np.isnan(data["sst"][1, 2]) and "_Netcdf4Dimid" not in data.variable_attrs["sst"]
    """)
    assert "NetCDF 4 (HDF5 layout" in out
    assert "Written by: version=2,netcdf=4.9.2" in out
    assert "Dimensions: lat=3, time=2 (unlimited)" in out
    assert "@Conventions = CF-1.8" in out
    assert "[variable] /sst" in out and "(time, lat) float32 shape=(2, 3)" in out
    assert "n=4 mean=3 sd=1.826 min=1 max=5 missing=2" in out
    assert "_Netcdf4Dimid" not in out and "DIMENSION_LIST" not in out
    assert "[variable] /time" not in out


@needs_science
def test_hdf5_tree_links_not_followed_and_bounded_samples(tmp_path):
    out = run_driver(SCIENCE_PY, tmp_path, """
        import h5py, numpy as np
        with h5py.File("other.h5", "w") as f:
            f["secret"] = np.arange(3)
        with h5py.File("exp.h5", "w") as f:
            f.attrs["experiment"] = "run 7"
            g = f.create_group("sensors"); g.attrs["count"] = 2
            big = g.create_dataset("signal", data=np.ones((2000, 1000), dtype="f4"), chunks=(100, 1000),
                                   compression="gzip")
            big.attrs["units"] = "mV"
            g["labels"] = np.array([b"left", b"right"])
            f["link_out"] = h5py.ExternalLink("other.h5", "/secret")
            f["alias"] = h5py.SoftLink("/sensors/signal")
        print(carlegid_data.describe("exp.h5"))
        data = carlegid_data.load("exp.h5", variables=["sensors/labels"])
        assert list(data) == ["sensors/labels"] and list(data["sensors/labels"]) == ["left", "right"]
    """)
    assert "HDF5 (read with h5py" in out and "@experiment = run 7" in out
    assert "[group]    /sensors" in out and "@count = 2" in out
    assert "float32 shape=(2000, 1000) chunks=(100, 1000) compression=gzip(4)" in out
    assert "@units = mV" in out
    assert "(over the first 1000000 of 2000000 values)" in out       # a leading slice, not the whole array
    assert "[external link] /link_out -> other.h5:/secret (not followed)" in out
    assert "[soft link] /alias -> /sensors/signal (not followed)" in out
    assert "sample=['left', 'right']" in out
    assert "secret" not in out.split("[external link]")[0]


@needs_science
def test_save_round_trips_netcdf3_netcdf4_and_hdf5(tmp_path):
    out = run_driver(SCIENCE_PY, tmp_path, """
        import numpy as np
        data = carlegid_data.ArrayData({"time": np.arange(4.0), "t2m": np.arange(8, dtype="f4").reshape(4, 2),
                                        "site": np.array(["Rome", "Oslo"])})
        data.variable_dims = {"time": ("time",), "t2m": ("time", "site"), "site": ("site",)}
        data.variable_attrs = {"t2m": {"units": "degC"}}
        data.attrs = {"title": "round trip"}
        data.unlimited = ["time"]
        for name in ("o.nc", "o.nc4", "o.h5"):
            carlegid_data.save(data, name)
            back = carlegid_data.load(name)
            assert back.attrs["title"] == "round trip", name
            assert back["t2m"].tolist() == data["t2m"].tolist(), name
            assert list(back["site"]) == ["Rome", "Oslo"], name
            assert back.variable_attrs["t2m"]["units"] == "degC", name
            if name != "o.h5":
                assert back.variable_dims["t2m"] == ("time", "site"), (name, back.variable_dims)
                assert back.unlimited == ["time"], (name, back.unlimited)
            print(name, "ok")
        nested = {"group": {"inner": np.arange(3)}, "top": np.zeros(2)}
        carlegid_data.save(nested, "tree.h5")
        assert carlegid_data.load("tree.h5")["group/inner"].tolist() == [0, 1, 2]
        try:
            carlegid_data.save(nested, "tree.nc")
        except TypeError as exc:
            print("refused:", exc)
    """)
    assert "o.nc ok" in out and "o.nc4 ok" in out and "o.h5 ok" in out
    assert "refused: group: groups need NetCDF 4" in out


@needs_arrow
def test_file_inspector_on_parquet_end_to_end(tmp_path):
    run_driver(ARROW_PY, tmp_path, """
        import pandas as pd
        carlegid_data.save(pd.DataFrame({"x": [1, 2, 3]}), "small.parquet")
    """)
    done = subprocess.run([ARROW_PY, "-I", str(INSPECTOR), str(tmp_path / "small.parquet")], capture_output=True,
                          text=True, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "Parquet (read with pyarrow" in done.stdout and "x: min=1 max=3" in done.stdout


# --------------------------------------------------------------------------- #
# The engine
# --------------------------------------------------------------------------- #

def make_context(services):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id="arrays", model_name="m", services=services, emit=emit)


@needs_science
def test_inspect_file_and_summarize_document_describe_a_netcdf_file(services, monkeypatch, tmp_path):
    from engine.tools.files.inspect import InspectFileTool
    from engine.tools.media.understanding import SummarizeDocumentTool

    monkeypatch.setattr(services.settings.agent, "python_executable", SCIENCE_PY)
    run_driver(SCIENCE_PY, tmp_path, NETCDF4_WRITER)
    path = tmp_path / "model.nc"
    for tool in (InspectFileTool(), SummarizeDocumentTool()):
        result = asyncio.run(tool.run({"path": str(path)}, make_context(services)))
        assert result.ok, result.output
        assert "NetCDF 4 (HDF5 layout" in result.output and "Dimensions: lat=3, time=2" in result.output


def keyword_tools(text: str, table) -> set[str]:
    found: set[str] = set()
    for pattern, names in table:
        if re.search(pattern, text.lower()):
            found.update(names)
    return found


@pytest.mark.parametrize("request_text", [
    "leggi sales.parquet", "what is in model.nc?", "apri il file era5.nc4", "describe this NetCDF file",
    "load table.feather", "open the arrow ipc file data.arrows", "inspect exp.h5", "read the .hdf5 dataset",
])
def test_array_files_route_to_inspect_file(request_text):
    assert "inspect_file" in tool_selector.ToolSelector._essential_tools(request_text.lower(), False)


UNRELATED = [
    "scrivi una poesia sul mare", "write a Python function that sorts a list", "the arrow points left",
    "a feather on the floor", "salva il file", "fix the bug in parser.py", "save the document as PDF",
    "inc. and co. are companies", "h5 is a chess square",
]


@pytest.mark.parametrize("request_text", UNRELATED)
def test_unrelated_requests_get_exactly_the_tools_of_before(request_text):
    before = [entry for entry in tool_selector.KEYWORD_TOOLS if "netcdf" not in entry[0]]
    assert len(before) == len(tool_selector.KEYWORD_TOOLS) - 1
    assert keyword_tools(request_text, tool_selector.KEYWORD_TOOLS) == keyword_tools(request_text, before)
