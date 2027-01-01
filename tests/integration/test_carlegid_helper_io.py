"""
pylib/carlegid_helper_io.py: the shared input / output of the helper scripts (answer line, optional libraries,
offline Hugging Face hub, files that never overwrite and never appear half-written).
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import io
import json
import os
import threading
from pathlib import Path

import pytest

MODULE = Path(__file__).resolve().parents[2] / "engine" / "sandbox" / "helpers" / "pylib" / "carlegid_helper_io.py"


@pytest.fixture(scope="module")
def hio():
    spec = importlib.util.spec_from_file_location("carlegid_helper_io", MODULE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --------------------------------------------------------------------------- #
# Answer line
# --------------------------------------------------------------------------- #

def test_reply_is_one_flushed_json_line_with_the_marker(hio):
    stream = io.StringIO()
    hio.reply("CARLEGID_X_RESULT ", {"ok": True, "text": "two\nlines", "when": dt.date(2026, 10, 11),
                                     "path": Path("/tmp/a.png"), "tags": {"b", "a"}, "raw": b"\xc3\xa8"}, stream)
    line = stream.getvalue()
    assert line.endswith("\n") and line.count("\n") == 1
    assert line.startswith("CARLEGID_X_RESULT ")
    payload = json.loads(line[len("CARLEGID_X_RESULT "):])
    assert payload == {"ok": True, "text": "two\nlines", "when": "2026-10-11", "path": "/tmp/a.png",
                       "tags": ["a", "b"], "raw": "è"}


def test_plain_turns_numpy_values_into_python_ones(hio):
    numpy = pytest.importorskip("numpy")
    line = hio.answer_line("M ", {"scalar": numpy.float32(1.5), "integer": numpy.int64(7),
                                  "array": numpy.arange(3), "flag": numpy.bool_(True)})
    assert json.loads(line[2:]) == {"scalar": 1.5, "integer": 7, "array": [0, 1, 2], "flag": True}


def test_answer_line_keeps_nan_as_python_json_does(hio):
    assert json.loads(hio.answer_line("", {"value": float("nan")}))["value"] != 0     # NaN round-trips


# --------------------------------------------------------------------------- #
# Optional libraries
# --------------------------------------------------------------------------- #

def test_need_returns_the_module_or_missing_with_the_top_package(hio):
    assert hio.need("json.decoder").__name__ == "json.decoder"
    with pytest.raises(hio.Missing) as caught:
        hio.need("carlegid_no_such_package.sub")
    assert caught.value.module == "carlegid_no_such_package"
    assert hio.failure(caught.value) == {"ok": False, "missing": "carlegid_no_such_package",
                                         "error": "carlegid_no_such_package is not installed"}
    assert hio.failure(ValueError("bad")) == {"ok": False, "error": "ValueError: bad"}


# --------------------------------------------------------------------------- #
# Offline hub
# --------------------------------------------------------------------------- #

def test_offline_hub_sets_the_offline_variables_but_keeps_a_choice_already_made(hio):
    environ = {"HF_HUB_OFFLINE": "0"}                  # the user's explicit one-time download
    hio.offline_hub(environ)
    assert environ == {"HF_HUB_OFFLINE": "0", "TRANSFORMERS_OFFLINE": "1", "HF_DATASETS_OFFLINE": "1",
                       "HF_HUB_DISABLE_TELEMETRY": "1"}
    fresh: dict = {}
    hio.offline_hub(fresh)
    assert all(fresh[name] == "1" for name in hio.OFFLINE_VARIABLES)


# --------------------------------------------------------------------------- #
# Names and files
# --------------------------------------------------------------------------- #

def test_safe_stem_removes_separators_and_bounds_the_length(hio):
    assert hio.safe_stem("../../etc/passwd") == "etc_passwd"
    assert hio.safe_stem("  ", "figure") == "figure"
    assert hio.safe_stem("Città età") == "Città_età"
    assert len(hio.safe_stem("x" * 500)) == hio.STEM_CHARS


def test_free_path_and_reserve_path_never_return_an_existing_name(hio, tmp_path):
    folder = str(tmp_path / "outputs")
    first = hio.free_path(folder, "plot", "png")                    # suffix with or without the dot
    assert first == os.path.join(folder, "plot.png") and os.path.isdir(folder)
    Path(first).write_bytes(b"old")
    assert hio.free_path(folder, "plot", ".png") == os.path.join(folder, "plot_2.png")
    reserved = hio.reserve_path(folder, "plot", ".png")
    assert reserved == os.path.join(folder, "plot_2.png") and os.path.getsize(reserved) == 0
    assert hio.reserve_path(folder, "plot", ".png") == os.path.join(folder, "plot_3.png")
    assert Path(first).read_bytes() == b"old"
    with pytest.raises(ValueError):
        hio.free_path("", "plot", ".png")


def test_write_new_file_keeps_every_earlier_file(hio, tmp_path):
    folder = str(tmp_path)
    paths = [hio.write_new_file(folder, "table", ".csv", f"run {k}\n") for k in range(3)]
    assert [os.path.basename(p) for p in paths] == ["table.csv", "table_2.csv", "table_3.csv"]
    assert [Path(p).read_text() for p in paths] == ["run 0\n", "run 1\n", "run 2\n"]
    binary = hio.write_new_file(folder, "blob", "bin", b"\x00\x01")
    assert Path(binary).read_bytes() == b"\x00\x01"
    assert not [name for name in os.listdir(folder) if name.startswith(".carlegid_tmp_")]


def test_write_new_file_with_a_writer_and_a_failing_writer_leaves_nothing(hio, tmp_path):
    folder = str(tmp_path)
    done = hio.write_new_file(folder, "figure", ".svg", writer=lambda path: Path(path).write_text("<svg/>"))
    assert Path(done).read_text() == "<svg/>"

    def broken(path):
        Path(path).write_text("half")
        raise RuntimeError("the library failed half way")

    with pytest.raises(RuntimeError):
        hio.write_new_file(folder, "figure", ".svg", writer=broken)
    assert sorted(os.listdir(folder)) == ["figure.svg"]                 # no half file, no temporary
    with pytest.raises(ValueError):
        hio.write_new_file(folder, "x", ".txt")                         # neither data nor writer
    with pytest.raises(ValueError):
        hio.write_new_file(folder, "x", ".txt", "a", writer=lambda p: None)


def test_written_files_get_the_usual_permissions(hio, tmp_path):
    path = hio.write_new_file(str(tmp_path), "note", ".txt", "x")
    umask = os.umask(0)
    os.umask(umask)
    assert os.stat(path).st_mode & 0o777 == 0o666 & ~umask


def test_concurrent_writers_get_distinct_names(hio, tmp_path):
    folder = str(tmp_path)
    results: list[str] = []
    lock = threading.Lock()

    def write(k):
        path = hio.write_new_file(folder, "race", ".txt", str(k))
        with lock:
            results.append(path)

    threads = [threading.Thread(target=write, args=(k,)) for k in range(16)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(set(results)) == 16
    assert sorted(Path(p).read_text() for p in results) == sorted(str(k) for k in range(16))
