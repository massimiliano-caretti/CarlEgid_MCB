"""
Review round 10, slice engine/sandbox/helpers: regression tests of the defects fixed in the helper scripts that run in
the agent's Python (figure overwrite in the kernel, binary files shown as text, sheet names Excel refuses, empty
notebook targets, the voice helper going online, the Julia kernel's names in Main).
"""

from __future__ import annotations

import gzip
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

HELPERS = Path(__file__).resolve().parents[2] / "engine" / "sandbox" / "helpers"


def find_python(*modules: str) -> str | None:
    """A Python with these modules: the agent environment (where the helpers really run) or this one."""
    candidates = [os.environ.get("CARLEGID_AGENT_PYTHON"),
                  str(Path.home() / "miniforge3" / "envs" / "chatbot_agent" / "bin" / "python"), sys.executable]
    for candidate in candidates:
        if candidate and Path(candidate).exists() and subprocess.run(
                [candidate, "-c", "import " + ", ".join(modules)], capture_output=True, timeout=120).returncode == 0:
            return candidate
    return None


AGENT_PY_MPL = find_python("matplotlib")
AGENT_PY_NUMPY = find_python("numpy")
AGENT_PY_SYMPY = find_python("sympy")
AGENT_PY_PANDAS = find_python("pandas")


def run_agent(python: str, code: str, *arguments: str) -> str:
    done = subprocess.run([python, "-I", "-c", code, *arguments], capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stderr[-2000:]
    return done.stdout


def load_helper(name: str):
    spec = importlib.util.spec_from_file_location(f"helper_{name}", HELPERS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --------------------------------------------------------------------------- #
# python_kernel: a figure saved in the same second with the same number must not overwrite the first one
# --------------------------------------------------------------------------- #

def test_kernel_unused_path_never_overwrites(tmp_path):
    kernel = load_helper("python_kernel")
    first = tmp_path / "figure_1.png"
    assert kernel.unused_path(str(first)) == str(first)
    first.write_bytes(b"png")
    second = kernel.unused_path(str(first))
    assert second == str(tmp_path / "figure_1_2.png")
    Path(second).write_bytes(b"png")
    assert kernel.unused_path(str(first)) == str(tmp_path / "figure_1_3.png")


@pytest.mark.skipif(AGENT_PY_MPL is None, reason="no Python with matplotlib")
def test_kernel_figures_of_two_cells_in_the_same_second_both_kept(tmp_path):
    code = textwrap.dedent("""
        import importlib.util, sys
        from datetime import datetime
        spec = importlib.util.spec_from_file_location("kernel", sys.argv[1])
        kernel = importlib.util.module_from_spec(spec); spec.loader.exec_module(kernel)
        class FrozenClock:
            @staticmethod
            def now():
                return datetime(2026, 1, 1, 12, 0, 0)
        kernel.datetime = FrozenClock
        import matplotlib; matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        plt.figure(); first = kernel.save_open_figures(sys.argv[2])
        plt.figure(); second = kernel.save_open_figures(sys.argv[2])   # number 1 again after plt.close("all")
        print(first, second)
    """)
    run_agent(AGENT_PY_MPL, code, str(HELPERS / "python_kernel.py"), str(tmp_path))
    assert sorted(path.name for path in tmp_path.iterdir()) == ["figure_20260101_120000_1.png",
                                                                "figure_20260101_120000_1_2.png"]


# --------------------------------------------------------------------------- #
# file_inspector: binary files are recognised (text is read with errors="replace", so decoding never fails)
# --------------------------------------------------------------------------- #

def test_inspector_binary_file_is_not_dumped_as_text(tmp_path):
    inspector = load_helper("file_inspector")
    blob = tmp_path / "firmware.bin"
    blob.write_bytes(bytes(range(256)) * 4)
    assert "Binary file of an unrecognised format" in inspector.inspect(str(blob))


def test_inspector_text_and_compressed_text_still_shown(tmp_path):
    inspector = load_helper("file_inspector")
    text = tmp_path / "notes.conf"
    text.write_text("alpha\nbeta\n", encoding="utf-8")
    assert "First lines:\nalpha\nbeta" in inspector.inspect(str(text))
    packed = tmp_path / "reads.log.gz"
    with gzip.open(packed, "wt", encoding="utf-8") as handle:
        handle.write("one\ntwo\n")
    assert "First lines:\none\ntwo" in inspector.inspect(str(packed))


def test_inspector_compressed_binary_is_binary(tmp_path):
    inspector = load_helper("file_inspector")
    packed = tmp_path / "blob.gz"
    with gzip.open(packed, "wb") as handle:
        handle.write(b"\x00\x01\x02" * 100)
    assert "Binary file" in inspector.inspect(str(packed))


# --------------------------------------------------------------------------- #
# spreadsheet_builder: names Excel refuses ("Q1/Q2", "[draft]") no longer crash the build
# --------------------------------------------------------------------------- #

def test_spreadsheet_sheet_titles_are_valid(tmp_path):
    pytest.importorskip("openpyxl")
    builder = load_helper("spreadsheet_builder")
    assert builder.sheet_title("Q1/Q2 [draft]", 0) == "Q1-Q2 -draft-"
    assert builder.sheet_title("", 2) == "Sheet3"
    assert builder.sheet_title("'", 0) == "Sheet1"
    assert len(builder.sheet_title("x" * 80, 0)) == 31
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps({"sheets": [{"name": "Sales: Q1/Q2", "rows": [["a", "b"], [1, 2]]}]}),
                    encoding="utf-8")
    output = tmp_path / "out.xlsx"
    builder.build(str(spec), str(output))
    from openpyxl import load_workbook
    assert load_workbook(output).sheetnames == ["Sales- Q1-Q2"]


# --------------------------------------------------------------------------- #
# notebook_runner: no cell to run is an answer, not a ValueError traceback from max([])
# --------------------------------------------------------------------------- #

def test_notebook_runner_without_targets_answers(tmp_path, monkeypatch):
    runner = load_helper("notebook_runner")
    result = tmp_path / "result.json"
    notebook = tmp_path / "nb.ipynb"
    notebook.write_text("{}", encoding="utf-8")
    monkeypatch.setitem(sys.modules, "nbformat", type(sys)("nbformat"))
    nbclient = type(sys)("nbclient")
    nbclient.NotebookClient = object
    monkeypatch.setitem(sys.modules, "nbclient", nbclient)
    monkeypatch.setattr(sys, "argv", ["notebook_runner.py", str(notebook), str(result), " , ", "10"])
    assert runner.main() == 0
    assert json.loads(result.read_text(encoding="utf-8")) == {"ok": False, "error": "no valid cell to run"}


# --------------------------------------------------------------------------- #
# voice_clone: offline at run time, one language rule for both modes, empty text refused
# --------------------------------------------------------------------------- #

def test_voice_clone_offline_and_language(monkeypatch):
    voice = load_helper("voice_clone")
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    monkeypatch.delenv("TRANSFORMERS_OFFLINE", raising=False)
    voice.offline_hub()
    import os
    assert os.environ["HF_HUB_OFFLINE"] == "1" and os.environ["TRANSFORMERS_OFFLINE"] == "1"
    monkeypatch.setenv("HF_HUB_OFFLINE", "0")          # the user's explicit one-time download is respected
    voice.offline_hub()
    assert os.environ["HF_HUB_OFFLINE"] == "0"
    assert voice.pick_language("IT-it", {"it": "Italian", "en": "English"}) == "it"
    assert voice.pick_language("xx", {"it", "en"}) == voice.DEFAULT_LANGUAGE
    assert voice.pick_language("", {"it", "en"}) == voice.DEFAULT_LANGUAGE


def test_voice_clone_empty_text_is_a_clear_error(monkeypatch):
    voice = load_helper("voice_clone")
    monkeypatch.setitem(sys.modules, "torch", type(sys)("torch"))
    with pytest.raises(ValueError, match="empty text"):
        voice.synthesize(object(), "   ", "en", "ref.wav", 0.5, 0.5)


# --------------------------------------------------------------------------- #
# julia_kernel: the kernel's own names live in a module, so the user's code can use `reply`, `MARKER`...
# --------------------------------------------------------------------------- #

@pytest.mark.skipif(shutil.which("julia") is None, reason="Julia not installed")
def test_julia_kernel_leaves_main_free(tmp_path):
    codes = ["reply = 1", "MARKER = 2; shown = 3",
             'struct Point; x::Int; end; Base.show(io::IO, ::MIME"text/plain", p::Point) = print(io, "P", p.x)',
             "Point(4)", "s = 0; for i in 1:3; s += i; end; s", 'error("boom")', "hidden = 1;"]
    data = b"".join(b"@@CARLEGID_CODE@@ %d\n" % len(code.encode()) + code.encode() for code in codes)
    tag = "0123456789abcdef0123456789abcdef"      # the session's random reply tag (review 2026-10-29)
    done = subprocess.run(["julia", "--startup-file=no", str(HELPERS / "julia_kernel.jl"), str(tmp_path)],
                          input=data, capture_output=True, timeout=300,
                          env={**os.environ, "CARLEGID_JULIA_REPLY_TAG": tag})
    marker = "@@CarlEgid@@" + tag
    replies = [json.loads(line[len(marker):]) for line in done.stdout.decode().splitlines() if line.startswith(marker)]
    assert [reply["ok"] for reply in replies] == [True, True, True, True, True, True, False, True]
    assert [reply["result"] for reply in replies[1:6]] == ["1", "3", None, "P4", "6"]
    assert replies[6]["error"].startswith("boom") and replies[7]["result"] is None


# --------------------------------------------------------------------------- #
# physics_engine: dataset names with commas stay one CSV column each
# --------------------------------------------------------------------------- #

@pytest.mark.skipif(AGENT_PY_NUMPY is None, reason="no Python with numpy")
def test_physics_read_data_csv_quotes_names(tmp_path):
    code = textwrap.dedent("""
        import importlib.util, sys
        from pathlib import Path
        import numpy as np
        spec = importlib.util.spec_from_file_location("physics", sys.argv[1])
        physics = importlib.util.module_from_spec(spec); spec.loader.exec_module(physics)
        physics._arrays = lambda path: ({"x,mm": np.array([1.0, 2.0]), "y": np.array([3.0, 4.0])}, [])
        result = physics.read_data({"path": "scan.h5", "datasets": ["x,mm", "y"]}, Path(sys.argv[2]))
        print(result["files"][0])
    """)
    target = Path(run_agent(AGENT_PY_NUMPY, code, str(HELPERS / "physics_engine.py"), str(tmp_path)).strip())
    import csv
    with open(target, newline="", encoding="utf-8") as handle:
        rows = list(csv.reader(handle))
    assert rows == [["x,mm", "y"], ["1.0", "3.0"], ["2.0", "4.0"]]


# --------------------------------------------------------------------------- #
# math_engine: guess = [] means no guess (it raised IndexError for systems)
# --------------------------------------------------------------------------- #

@pytest.mark.skipif(AGENT_PY_SYMPY is None, reason="no Python with sympy")
def test_math_engine_empty_guess_for_a_system():
    request = {"operation": "solve", "equations": ["x**2 + y**2 = 25", "x - y = 1"], "variables": ["x", "y"],
               "numeric": True, "guess": []}
    out = run_agent(AGENT_PY_SYMPY, "import runpy, sys; sys.argv = sys.argv[1:]; runpy.run_path(sys.argv[0], "
                    "run_name='__main__')", str(HELPERS / "math_engine.py"), json.dumps(request))
    answer = json.loads([line for line in out.splitlines() if line.startswith("CARLEGID_MATH_RESULT ")][-1]
                        [len("CARLEGID_MATH_RESULT "):])
    assert answer["ok"] and answer["status"] == "solved", answer


# --------------------------------------------------------------------------- #
# bioinformatics_engine: pyDESeq2 gets the metadata of the counted samples only, in their order
# --------------------------------------------------------------------------- #

@pytest.mark.skipif(AGENT_PY_PANDAS is None, reason="no Python with pandas")
def test_deseq2_metadata_follows_the_counts(tmp_path):
    counts = tmp_path / "counts.csv"
    counts.write_text("gene,s2,s1\ng1,10,20\ng2,30,40\n", encoding="utf-8")
    metadata = tmp_path / "meta.csv"
    metadata.write_text("sample,condition\ns1,a\ns2,b\ns3,b\n", encoding="utf-8")   # s3 has no counts
    code = textwrap.dedent("""
        import importlib.util, sys, types
        captured = {}
        class Stop(Exception):
            pass
        class DeseqDataSet:
            def __init__(self, counts, metadata, **kwargs):
                captured["counts"], captured["metadata"] = list(counts.index), list(metadata.index)
                raise Stop()
        dds = types.ModuleType("pydeseq2.dds"); dds.DeseqDataSet = DeseqDataSet
        ds = types.ModuleType("pydeseq2.ds"); ds.DeseqStats = object
        package = types.ModuleType("pydeseq2"); package.dds, package.ds = dds, ds
        sys.modules.update({"pydeseq2": package, "pydeseq2.dds": dds, "pydeseq2.ds": ds})
        spec = importlib.util.spec_from_file_location("bio", sys.argv[1])
        bio = importlib.util.module_from_spec(spec); spec.loader.exec_module(bio)
        try:
            bio.deseq2({"counts": sys.argv[2], "metadata": sys.argv[3], "min_total_count": 0}, sys.argv[4], 0)
        except Stop:
            pass
        print(captured["counts"], captured["metadata"])
    """)
    out = run_agent(AGENT_PY_PANDAS, code, str(HELPERS / "bioinformatics_engine.py"), str(counts), str(metadata),
                    str(tmp_path))
    assert out.strip() == "['s1', 's2'] ['s1', 's2']"
