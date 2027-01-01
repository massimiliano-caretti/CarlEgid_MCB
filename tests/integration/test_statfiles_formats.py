"""
Statistical, MATLAB and R files through carlegid_data in the agent's Python environment (pandas, scipy, h5py,
pyreadr): the engine's own environment has none of them, so every check runs a small driver script in an
interpreter that has them (CARLEGID_AGENT_PYTHON, the usual chatbot_agent environment, or this one), and is skipped
on a machine without one.

  - SPSS load(): user-missing values -> NaN (kept with user_missing=True), dates, labels, apply_labels();
  - Stata .dta written by pandas: variable labels, value labels, data label;
  - SAS XPORT crafted here (IBM floats): labels, formats, a missing value;
  - SAS .sas7bdat written by tests/support/sas7bdat_writer.py (no sample is installed): CarlEgid's reader (pandas)
    compared with ReadStat (pyreadstat.read_sas7bdat) as the independent reference: names, labels, formats, values,
    missing values, dates, UTF-8 text, several data pages and a partial read;
  - MATLAB v5 (structs, cell arrays) written by scipy.io.savemat, and v7.3 (HDF5) crafted with h5py;
  - R .rds / .RData written by Rscript: data frames, factors with levels, several objects, and a list (pyreadr skips
    it) read by the Rscript fallback only when allowed (the sandbox, or CARLEGID_R_FALLBACK=1 here);
  - file_inspector end to end on a .dta.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.unit.sandbox.helpers.pylib.test_statfiles_spss_reader import write_sav  # noqa: E402

PYLIB = Path(__file__).resolve().parents[2] / "engine" / "sandbox" / "helpers" / "pylib"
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


PANDAS_PY = find_python("pandas")
SCIENCE_PY = find_python("pandas", "scipy", "h5py")
R_PY = find_python("pandas", "pyreadr")
SAS_PY = find_python("pandas", "pyreadstat")
needs_pandas = pytest.mark.skipif(PANDAS_PY is None, reason="no Python with pandas")
needs_science = pytest.mark.skipif(SCIENCE_PY is None, reason="no Python with scipy and h5py")
needs_sas_reference = pytest.mark.skipif(SAS_PY is None, reason="no Python with pandas and pyreadstat")
needs_r = pytest.mark.skipif(R_PY is None or not shutil.which("Rscript"), reason="no pyreadr or no R")


def run_driver(python: str, tmp_path: Path, body: str, env: dict | None = None) -> str:
    driver = tmp_path / "driver.py"
    driver.write_text(f"import sys\nsys.path.insert(0, {str(PYLIB)!r})\nimport carlegid_data\n"
                      + textwrap.dedent(body), encoding="utf-8")
    environment = {k: v for k, v in os.environ.items() if k not in {"CARLEGID_SANDBOX", "CARLEGID_R_FALLBACK"}}
    done = subprocess.run([python, str(driver)], capture_output=True, text=True, timeout=300, cwd=tmp_path,
                          env={**environment, **(env or {})})
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


# --------------------------------------------------------------------------- #
# SPSS load()
# --------------------------------------------------------------------------- #

@needs_pandas
def test_spss_load_returns_a_labelled_dataframe(tmp_path):
    path = write_sav(tmp_path / "survey.sav", 1)
    run_driver(PANDAS_PY, tmp_path, f"""
        import math
        import pandas as pd
        carlegid_data.has_module = lambda name: False                   # the pure-Python reader
        df = carlegid_data.load({str(path)!r})
        assert list(df.columns) == ["ID", "sex", "income", "city", "question_with_a_long_name", "birth", "comment"]
        assert len(df) == 4
        assert math.isnan(df["income"][1])                              # -5 is in the missing range -99..-1
        assert math.isnan(df["sex"][2])                                 # 9 is a discrete user-missing value
        assert df["income"][0] == 1500.5
        assert str(df["birth"].dtype).startswith("datetime64") and df["birth"][0].year == 1994
        assert pd.isna(df["birth"][1])
        meta = carlegid_data.metadata(df)
        assert meta["weight"] == "ID" and meta["file_label"] == "Test survey ä"
        assert carlegid_data.variable_labels(df)["income"] == "Monthly income (€)"
        assert carlegid_data.value_labels(df)["sex"] == {{1.0: "Male", 2.0: "Female", 9.0: "No answer"}}
        labelled = carlegid_data.apply_labels(df)
        assert str(labelled["sex"].dtype) == "category" and labelled["sex"][0] == "Male"
        kept = carlegid_data.load({str(path)!r}, user_missing=True)
        assert kept["income"][1] == -5 and kept["sex"][2] == 9
        assert len(carlegid_data.load({str(path)!r}, max_rows=2)) == 2
    """)


# --------------------------------------------------------------------------- #
# Stata and SAS
# --------------------------------------------------------------------------- #

@needs_pandas
def test_stata_describe_and_load(tmp_path):
    out = run_driver(PANDAS_PY, tmp_path, """
        import numpy as np
        import pandas as pd
        frame = pd.DataFrame({"id": [1, 2, 3], "group": [1, 2, 1], "city": ["Rome", "Milan", "Turin"],
                              "score": [1.5, np.nan, 3.0]})
        frame.to_stata("t.dta", write_index=False, variable_labels={"group": "Group", "score": "Score"},
                       value_labels={"group": {1: "Control", 2: "Treatment"}}, data_label="Trial data")
        print(carlegid_data.describe("t.dta"))
        df = carlegid_data.load("t.dta")
        assert carlegid_data.value_labels(df) == {"group": {1: "Control", 2: "Treatment"}}
        assert carlegid_data.apply_labels(df)["group"].tolist() == ["Control", "Treatment", "Control"]
        assert carlegid_data.metadata(df)["rows"] == 3
    """)
    assert "Stata .dta" in out and "Cases (rows): 3   Variables: 4" in out
    assert 'group  "Group"  numeric' in out and "labels {1=Control; 2=Treatment}" in out
    assert "city  string" in out and "File label: Trial data" in out
    assert "group: n=3 missing=0 frequencies 1 (Control): 2; 2 (Treatment): 1" in out
    assert "score: n=2 mean=2.25 sd=1.061 min=1.5 max=3 missing=1" in out


XPORT_WRITER = '''
import math, struct

def ibm(x):
    if x is None:
        return b"." + bytes(7)
    if x == 0:
        return bytes(8)
    sign = 0x80 if x < 0 else 0
    x = abs(x)
    exponent = math.floor(math.log(x, 16)) + 1
    fraction = x / 16 ** exponent
    while fraction >= 1:
        fraction /= 16; exponent += 1
    while fraction < 1 / 16:
        fraction *= 16; exponent -= 1
    mantissa = int(round(fraction * 2 ** 56))
    if mantissa >= 2 ** 56:
        mantissa >>= 4; exponent += 1
    return bytes([sign | (exponent + 64)]) + mantissa.to_bytes(7, "big")

def line(text):
    data = text.encode("latin-1") if isinstance(text, str) else text
    assert len(data) <= 80
    return data.ljust(80)

def write_xport(path, fields, rows):
    out = line("HEADER RECORD*******LIBRARY HEADER RECORD!!!!!!!000000000000000000000000000000  ")
    out += line("SAS     SAS     SASLIB  9.1     LINUX   " + " " * 24 + "08OCT26:12:00:00")
    out += line("08OCT26:12:00:00")
    out += line("HEADER RECORD*******MEMBER  HEADER RECORD!!!!!!!000000000000000001600000000140  ")
    out += line("HEADER RECORD*******DSCRPTR HEADER RECORD!!!!!!!000000000000000000000000000000  ")
    out += line("SAS     TRIAL   SASDATA 9.1     LINUX   " + " " * 24 + "08OCT26:12:00:00")
    out += line("08OCT26:12:00:00" + " " * 16 + "Trial data".ljust(40) + "DATA    ")
    out += line("HEADER RECORD*******NAMESTR HEADER RECORD!!!!!!!000000%04d00000000000000000000  " % len(fields))
    names, position = b"", 0
    for index, (name, label, kind, width, fmt) in enumerate(fields):
        names += struct.pack(">hhhh8s40s8shhh2s8shhl52s", 1 if kind == "n" else 2, 0, width, index + 1,
                             name.encode().ljust(8), label.encode().ljust(40), fmt.encode().ljust(8), 0, 0, 0,
                             b"  ", b" " * 8, 0, 0, position, bytes(52))
        position += width
    out += names.ljust((len(names) + 79) // 80 * 80, b" ")
    out += line("HEADER RECORD*******OBS     HEADER RECORD!!!!!!!000000000000000000000000000000  ")
    data = b""
    for row in rows:
        for (name, label, kind, width, fmt), value in zip(fields, row):
            data += ibm(value) if kind == "n" else value.encode().ljust(width)
    out += data.ljust((len(data) + 79) // 80 * 80, b" ")
    open(path, "wb").write(out)
'''


@needs_pandas
def test_sas_xport_describe_and_load(tmp_path):
    out = run_driver(PANDAS_PY, tmp_path, XPORT_WRITER + """
write_xport("adsl.xpt", [("USUBJID", "Subject id", "c", 8, "$"), ("AGE", "Age in years", "n", 8, "BEST"),
                         ("WEIGHT", "Weight (kg)", "n", 8, "8.1")],
            [("S001", 34, 70.5), ("S002", 51, None), ("S003", 29, 64.25)])
print(carlegid_data.describe("adsl.xpt"))
df = carlegid_data.load("adsl.xpt")
assert df["USUBJID"].tolist() == ["S001", "S002", "S003"], df
assert df["AGE"].tolist() == [34, 51, 29]
assert carlegid_data.variable_labels(df)["WEIGHT"] == "Weight (kg)"
""")
    assert "SAS XPORT" in out and "Cases (rows): 3   Variables: 3" in out
    assert 'AGE  "Age in years"  numeric  format BEST' in out
    assert "WEIGHT: n=2 mean=67.38 sd=4.419 min=64.25 max=70.5 missing=1" in out


# --------------------------------------------------------------------------- #
# SAS .sas7bdat (F092)
# --------------------------------------------------------------------------- #

SAS_COMPARE = """
    import datetime, math, pyreadstat
    from carlegid_data_readers import read_sas

    def same(ours, reference):
        if isinstance(reference, float) and math.isnan(reference) or reference in ("", None):
            return ours is None                         # SAS "." / a blank text: missing in both
        if isinstance(reference, datetime.date):
            return ours.date() == reference
        return ours == reference

    def compare(path, max_rows=None):
        table = read_sas(path, max_rows)
        reference, meta = pyreadstat.read_sas7bdat(path, row_limit=max_rows or 0)
        variables = table.meta["variables"]
        assert [v["name"] for v in variables] == meta.column_names
        assert [v["label"] for v in variables] == [label or "" for label in meta.column_labels]
        for variable in variables:
            original = meta.original_variable_types[variable["name"]] or ""
            assert original.startswith(variable["format"]), (variable, original)
            assert variable["type"] == ("string" if meta.readstat_variable_types[variable["name"]] == "string"
                                        else "numeric")
        assert table.rows_read == len(reference) and (max_rows or table.meta["rows"] == meta.number_rows)
        for name in meta.column_names:
            for ours, theirs in zip(table.columns[name], reference[name].tolist()):
                assert same(ours, theirs), (name, ours, theirs)
        return table, meta
"""


@needs_sas_reference
def test_sas7bdat_compared_with_readstat(tmp_path):
    from tests.support.sas7bdat_writer import Column, write_sas7bdat

    columns = [Column("USUBJID", "c", 8, "Subject id", "$", 8),
               Column("AGE", "n", label="Age in years", format="BEST", format_width=12),
               Column("WEIGHT", "n", label="Weight (kg)", format_width=8, format_decimals=1),
               Column("VISITDT", "n", label="Visit date", format="DATE", format_width=9),
               Column("COMMENT_LONG_NAME", "c", 24, "Città e note")]
    write_sas7bdat(tmp_path / "adsl.sas7bdat", columns,
                   [("S001", 34, 70.5, 24000, "prima visita"), ("S002", 51, None, 24010, ""),
                    ("S003", 29, 64.25, None, "più tardi, è ok"), ("S004", -1.5e-7, 1e300, 0, "x")], dataset="ADSL")
    # 700 rows over 10 data pages (72 rows of 56 bytes per 4 KB page): a full read and a partial one
    write_sas7bdat(tmp_path / "long.sas7bdat", [Column("ID", "n"), Column("CODE", "c", 48, "Code")],
                   [(i, f"code {i:04d}" if i % 7 else None) for i in range(700)])
    out = run_driver(SAS_PY, tmp_path, SAS_COMPARE + """
    table, meta = compare("adsl.sas7bdat")
    assert meta.file_encoding == "UTF-8" and meta.table_name == "ADSL"
    assert table.columns["COMMENT_LONG_NAME"][2] == "più tardi, è ok"
    assert table.columns["AGE"][3] == -1.5e-7 and table.columns["WEIGHT"][3] == 1e300
    assert str(table.columns["VISITDT"][0].date()) == "2025-09-16"          # 24000 days after 1960-01-01
    table, meta = compare("long.sas7bdat")
    assert table.rows_read == 700 and table.columns["CODE"][699] == "code 0699" and table.columns["CODE"][0] is None
    table, meta = compare("long.sas7bdat", max_rows=150)
    assert table.rows_read == 150 and table.meta["rows"] == 700
    print(carlegid_data.describe("adsl.sas7bdat"))
    df = carlegid_data.load("adsl.sas7bdat")
    assert df["USUBJID"].tolist() == ["S001", "S002", "S003", "S004"], df
    assert carlegid_data.variable_labels(df)["COMMENT_LONG_NAME"] == "Città e note"
    """)
    assert "SAS .sas7bdat" in out and "Cases (rows): 4   Variables: 5" in out
    assert 'AGE  "Age in years"  numeric  format BEST' in out
    assert "WEIGHT: n=3 mean=3.333e+299 sd=5.774e+299" in out           # no overflow near the float limit


@needs_pandas
def test_sas7bdat_without_a_known_encoding(tmp_path):
    """Header code 0 ("unspecified") made pandas fail with "unknown encoding: infer": UTF-8 text is read as UTF-8,
    Windows-1252 text falls back to it, with a note; Windows-1252 named in the header (62) is read as such, and
    load(encoding=...) overrides."""
    from tests.support.sas7bdat_writer import Column, write_sas7bdat

    columns = [Column("CITY", "c", 16, "Città"), Column("N", "n", label="Numero")]
    rows = [("Forlì", 1), ("Città", 2)]
    write_sas7bdat(tmp_path / "utf8.sas7bdat", columns, rows, encoding_code=0)
    write_sas7bdat(tmp_path / "w1252.sas7bdat", columns, rows, encoding_code=0, text_encoding="cp1252")
    write_sas7bdat(tmp_path / "named.sas7bdat", columns, rows, encoding_code=62, text_encoding="cp1252")
    run_driver(PANDAS_PY, tmp_path, """
    from carlegid_data_readers import read_sas
    for name, used, note in (("utf8", "utf-8", True), ("w1252", "cp1252", True), ("named", "cp1252", False)):
        table = read_sas(name + ".sas7bdat")
        assert table.columns["CITY"] == ["Forlì", "Città"], (name, table.columns)
        assert table.meta["variables"][0]["label"] == "Città" and table.meta["encoding"] == used, table.meta
        assert bool(table.meta["notes"]) == note and (not note or "code 0" in table.meta["notes"][0])
    df = carlegid_data.load("w1252.sas7bdat", encoding="latin-1")
    assert df["CITY"].tolist() == ["Forlì", "Città"]
    """)


# --------------------------------------------------------------------------- #
# MATLAB
# --------------------------------------------------------------------------- #

@needs_science
def test_matlab_v5_structs_and_cells(tmp_path):
    out = run_driver(SCIENCE_PY, tmp_path, """
        import numpy as np
        import scipy.io
        cell = np.empty((1, 3), dtype=object)
        cell[0, 0], cell[0, 1], cell[0, 2] = 1.5, "two", np.arange(4.0)
        scipy.io.savemat("v5.mat", {"subject": {"name": "Ada", "age": 36, "meta": {"site": "Rome"}},
                                    "trials": cell, "M": np.arange(12.0).reshape(3, 4)})
        print(carlegid_data.describe("v5.mat"))
        data = carlegid_data.load("v5.mat")
        assert data["subject"]["meta"] == {"site": "Rome"} and data["subject"]["name"] == "Ada"
        assert data["trials"][1] == "two" and list(data["trials"][2]) == [0, 1, 2, 3]
        assert data["M"].shape == (3, 4)
        # a MATLAB object (table, string, datetime...) as scipy returns it: reported as opaque, with its class
        from scipy.io.matlab import MatlabOpaque
        raw = np.empty((), dtype=[("_TypeSystem", "O"), ("_Class", "O"), ("_ObjectMetadata", "O")])
        raw["_TypeSystem"], raw["_Class"], raw["_ObjectMetadata"] = b"MCOS", b"table", np.array([1])
        print(chr(10).join(carlegid_data.matlab_value_lines("T", MatlabOpaque(raw), 1, [10])))
    """)
    assert "subject: struct with 3 fields" in out and "meta: struct with 1 fields" in out
    assert "site: char 'Rome'" in out
    assert "trials: cell array (3,) (3 cells)" in out and "{2}: char 'two'" in out
    assert "M: float64 (3, 4)" in out and "min=0 max=11 mean=5.5" in out
    assert "data = carlegid_data.load(path)" in out
    assert "T: MATLAB object of class table (opaque" in out


@needs_science
def test_matlab_v73_hdf5(tmp_path):
    out = run_driver(SCIENCE_PY, tmp_path, """
        import h5py
        import numpy as np
        with h5py.File("v73.mat", "w", userblock_size=512) as f:
            x = f.create_dataset("x", data=np.arange(6.0).reshape(2, 3))
            x.attrs["MATLAB_class"] = np.bytes_("double")
            name = f.create_dataset("name", data=np.array([[ord(c)] for c in "hello"], dtype=np.uint16))
            name.attrs["MATLAB_class"] = np.bytes_("char")
            s = f.create_group("s")
            s.attrs["MATLAB_class"] = np.bytes_("struct")
            v = s.create_dataset("v", data=np.array([[7.0]]))
            v.attrs["MATLAB_class"] = np.bytes_("double")
            refs = f.create_group("#refs#")
            a = refs.create_dataset("a", data=np.array([[1.0, 2.0]]))
            a.attrs["MATLAB_class"] = np.bytes_("double")
            b = refs.create_dataset("b", data=np.array([[ord(c)] for c in "hi"], dtype=np.uint16))
            b.attrs["MATLAB_class"] = np.bytes_("char")
            c = f.create_dataset("c", data=np.array([[a.ref], [b.ref]], dtype=h5py.ref_dtype))
            c.attrs["MATLAB_class"] = np.bytes_("cell")
            t = f.create_dataset("T", data=np.array([[1]], dtype=np.uint32))
            t.attrs["MATLAB_class"] = np.bytes_("table")
            t.attrs["MATLAB_object_decode"] = 3
        with open("v73.mat", "r+b") as handle:
            handle.write(b"MATLAB 7.3 MAT-file, Platform: GLNXA64, HDF5 schema 1.00 .".ljust(116))
        print(carlegid_data.describe("v73.mat"))
        data = carlegid_data.load("v73.mat")
        assert data["name"] == "hello" and data["s"]["v"].tolist() == [[7.0]]
        assert data["x"].shape == (3, 2)                    # MATLAB's column-major shape
        assert data["c"][1] == "hi"
    """)
    assert "MATLAB v7.3 (HDF5)" in out
    assert "x: double (3, 2) sample=[0, 1, 2, 3, 4, 5]" in out
    assert "name: char 'hello'" in out and "s: struct with 1 fields" in out
    assert "c: cell array (1, 2)" in out and "{2}: char 'hi'" in out
    assert "T: MATLAB object of class 'table'" in out


# --------------------------------------------------------------------------- #
# R
# --------------------------------------------------------------------------- #

def make_r_files(folder: Path) -> None:
    script = f"""
    df <- data.frame(age = c(30, 41, NA), group = factor(c("a", "b", "a")), name = c("x", "y", "z"))
    saveRDS(df, "{folder}/df.rds")
    lst <- list(a = 1:3, b = list(c = "deep"))
    saveRDS(lst, "{folder}/list.rds")
    save(df, lst, file = "{folder}/both.RData")
    """
    subprocess.run(["Rscript", "--vanilla", "-e", script], check=True, capture_output=True, timeout=120)


@needs_r
def test_r_data_frames_factors_and_objects(tmp_path):
    make_r_files(tmp_path)
    out = run_driver(R_PY, tmp_path, """
        print(carlegid_data.describe("df.rds"))
        print("-----")
        print(carlegid_data.describe("both.RData"))
        df = carlegid_data.load("df.rds")
        assert list(df.columns) == ["age", "group", "name"] and str(df["group"].dtype) == "category"
        both = carlegid_data.load("both.RData")
        assert list(both) == ["df"]                         # the list needs the Rscript fallback (not allowed here)
        try:
            carlegid_data.load("list.rds")
        except RuntimeError as exc:
            print("REFUSED", exc)
    """)
    first, second = out.split("-----")
    assert "data.frame 3 rows x 3 columns" in first and "group: factor with 2 levels ['a', 'b']" in first
    assert "Object 'df'" in second and "objects pyreadr cannot read, such as lists or models, are not listed" in second
    assert "REFUSED pyreadr cannot read this R file" in out and "sandbox" in out


@needs_r
def test_r_fallback_reads_lists_when_allowed(tmp_path):
    make_r_files(tmp_path)
    out = run_driver(R_PY, tmp_path, """
        print(carlegid_data.describe("list.rds"))
        print("-----")
        print(carlegid_data.describe("both.RData"))
        both = carlegid_data.load("both.RData")
        assert set(both) == {"df", "lst"} and "List of 2" in both["lst"]
        assert "deep" in carlegid_data.load("list.rds")
    """, env={"CARLEGID_R_FALLBACK": "1"})
    first, second = out.split("-----")
    assert "Other R objects (read with Rscript in the sandbox)" in first
    assert "=== object (class: list)" in first and 'chr "deep"' in first
    assert "=== lst (class: list)" in second and "=== df" not in second     # df came from pyreadr


@needs_r
def test_r_fallback_is_on_inside_the_sandbox_only(tmp_path):
    make_r_files(tmp_path)
    out = run_driver(R_PY, tmp_path, """
        print(carlegid_data.describe("list.rds"))
    """, env={"CARLEGID_SANDBOX": "task"})
    assert "=== object (class: list)" in out


# --------------------------------------------------------------------------- #
# file_inspector end to end
# --------------------------------------------------------------------------- #

@needs_pandas
def test_file_inspector_on_a_stata_file(tmp_path):
    run_driver(PANDAS_PY, tmp_path, """
        import pandas as pd
        pd.DataFrame({"x": [1.0, 2.0]}).to_stata("small.dta", write_index=False, variable_labels={"x": "The x"})
    """)
    done = subprocess.run([PANDAS_PY, "-I", str(INSPECTOR), str(tmp_path / "small.dta")], capture_output=True,
                          text=True, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "Stata .dta" in done.stdout and '"The x"' in done.stdout


@needs_pandas
def test_pyreadstat_is_preferred_when_installed(tmp_path):
    """The metadata of pyreadstat (a stand-in module with its documented shapes) fills the same description."""
    out = run_driver(PANDAS_PY, tmp_path, """
        import types
        import pandas as pd
        fake = types.ModuleType("pyreadstat")
        def read_sav(path, user_missing=True, row_limit=0):
            frame = pd.DataFrame({"q1": [1.0, 2.0, 9.0], "name": ["a", "b", "c"]})
            meta = types.SimpleNamespace(
                column_names=["q1", "name"], column_labels=["Question 1", None], number_rows=3, file_label="Wave",
                file_encoding="UTF-8", variable_value_labels={"q1": {1.0: "Yes", 2.0: "No"}},
                missing_ranges={"q1": [{"lo": 9.0, "hi": 9.0}]}, variable_measure={"q1": "nominal", "name": "nominal"},
                original_variable_types={"q1": "F8.0", "name": "A10"})
            return frame, meta
        fake.read_sav = read_sav
        sys.modules["pyreadstat"] = fake
        carlegid_data.has_module = lambda name: True
        open("x.sav", "wb").write(b"$FL2")
        print(carlegid_data.describe("x.sav"))
        df = carlegid_data.load("x.sav")
        assert df["q1"].isna().tolist() == [False, False, True]
    """)
    assert "read with pyreadstat" in out
    assert 'q1  "Question 1"  numeric  format F8.0  measure nominal  missing 9' in out
    assert "name  string" in out and "q1: n=2 missing=1 frequencies 1 (Yes): 1; 2 (No): 1" in out
