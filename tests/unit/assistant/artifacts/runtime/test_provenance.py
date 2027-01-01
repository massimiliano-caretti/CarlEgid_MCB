"""
The run records of a CodiCEBook (engine/assistant/artifacts/runtime/provenance.py, provenance_view.py), with a fake
kernel and a fake agent environment:
  - each run that ran is recorded once, with its code's hashes, its outputs' hashes, its files (only the notebook's
    folder and its read-only folder, hashed by descriptor, never through a link), its kernel and sandbox, and the run
    that last defined each name it read, in the order the kernel ran them (the true graph, not the cells' order);
    the environment is kept once per kernel and referenced; an aborted run, or one the kernel never started, is not;
  - the store keeps interface.notebook_run_records runs (0: none) and only the environments they use;
  - the outputs' hash is the same for the kernel's run and for the .ipynb the page wrote, so a saved cell can be
    checked against its run, and a cell with no record is said to be stored in the file;
  - "redo this" names the known subgraph in the order it ran, what differs in the environment, and which input files
    changed or are gone; nothing runs.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

from engine.assistant.artifacts.runtime import provenance, provenance_view
from engine.formats import ipynb
from engine.tools.code.notebook_kernel import Run, code_hash

ARTIFACT = "nb1"


def _environment(root: Path, packages: dict[str, str], python: str = "3.12.14") -> Path:
    prefix = root / "env"
    site = prefix / "lib" / "python3.12" / "site-packages"
    site.mkdir(parents=True, exist_ok=True)
    for name in os.listdir(site):
        os.rmdir(site / name)
    for name, version in packages.items():
        (site / f"{name}-{version}.dist-info").mkdir()
    (prefix / "conda-meta").mkdir(exist_ok=True)
    for old in (prefix / "conda-meta").glob("python-*.json"):
        old.unlink()
    (prefix / "conda-meta" / f"python-{python}-h0_cpython.json").write_text("{}")
    (prefix / "bin").mkdir(exist_ok=True)
    (prefix / "bin" / "python").write_text("")
    return prefix / "bin" / "python"


def _services(tmp_path: Path, records: int = 200):
    python = _environment(tmp_path, {"numpy": "1.26.4", "pandas": "2.2.0"})
    return SimpleNamespace(settings=SimpleNamespace(
        paths=SimpleNamespace(data_dir=tmp_path / "data"), agent=SimpleNamespace(python_executable=python),
        interface=SimpleNamespace(notebook_run_records=records)))


def _kernel(folder: Path, read_only: Path | None = None):
    folder.mkdir(parents=True, exist_ok=True)
    plan = SimpleNamespace(describe=lambda: {"sandbox": "bubblewrap", "isolated": True, "network": "off", "gpu": False})
    return SimpleNamespace(runs={}, info={"session": "s1", "implementation": "ipython", "implementation_version": "9.1",
                                          "ipykernel": "7.0", "language_version": "3.12.14"},
                           plan=plan, access=SimpleNamespace(folder=read_only), folder=folder, on_event=None)


def _finish(kernel, run_id: str, cell: str, code: str, status: str = "ok", files: dict | None = None,
            outputs: list | None = None, started: float = 1.0) -> Run:
    kernel.recorder.expect(code)
    run = Run(run_id, cell, code_hash(code), status=status, seconds=0.5, finished_at=time.time(), started=started)
    run.outputs = outputs if outputs is not None else [{"output_type": "stream", "name": "stdout", "text": f"{cell}\n"}]
    run.files = files
    kernel.runs[run_id] = run
    kernel.on_event({"kind": "done", "run": run_id})
    return run


def _record(services, scenario) -> tuple[list[dict], dict]:
    async def go():
        kernel = scenario()
        if kernel.recorder._chain is not None:
            await kernel.recorder._chain
    asyncio.run(go())
    return provenance.load(provenance.store_path(services, ARTIFACT))


def test_each_run_is_recorded_with_its_files_outputs_and_the_runs_it_really_depended_on(tmp_path):
    services = _services(tmp_path)
    folder = tmp_path / "data" / "codicebook" / ARTIFACT
    outside = tmp_path / "secret.txt"
    outside.write_text("not the notebook's")

    def scenario():
        kernel = _kernel(folder)
        provenance.attach(services, ARTIFACT, kernel)
        (folder / "data.csv").write_text("a,b\n1,2\n")
        (folder / "link.csv").symlink_to(outside)
        _finish(kernel, "r1", "c1", "x = 2\nimport pandas as pd",
                files={"read": [str(folder / "data.csv"), str(folder / "link.csv"), "/tmp/cache.bin"], "wrote": [],
                       "more": 0})
        (folder / "out.txt").write_text("result")
        _finish(kernel, "r2", "c2", "y = x * 3\nopen('out.txt', 'w').write(str(y))",
                files={"read": [], "wrote": [str(folder / "out.txt")], "more": 0})
        _finish(kernel, "r3", "c3", "z = y + w", status="error", files=None,
                outputs=[{"output_type": "error", "ename": "NameError", "evalue": "w", "traceback": []}])
        _finish(kernel, "r4", "c1", "x = 5", files={"read": [], "wrote": [], "more": 0})
        _finish(kernel, "r5", "c2", "y = x * 3\nopen('out.txt', 'w').write(str(y))", files=None)
        _finish(kernel, "r6", "c4", "print(1)", status="aborted")
        _finish(kernel, "r7", "c4", "print(2)", status="dead", started=0.0)      # queued, the kernel stopped first
        kernel.on_event({"kind": "done", "run": "r2"})                         # never recorded twice
        return kernel

    runs, environments = _record(services, scenario)
    assert [run["run"] for run in runs] == ["r1", "r2", "r3", "r4", "r5"]
    first, second, failed, again, last = runs
    assert len(environments) == 1 and first["environment"] in environments
    environment = environments[first["environment"]]
    assert environment["python"] == "3.12.14" and environment["packages"] == {"numpy": "1.26.4", "pandas": "2.2.0"}
    assert first["code_sha256"] and first["code_hash"] == code_hash("x = 2\nimport pandas as pd")
    assert first["defines"] == ["pd", "x"] and first["depends"] == [] and first["files_known"] is True
    inputs = {entry["path"]: entry for entry in first["inputs"]}
    assert inputs["data.csv"]["root"] == "folder" and inputs["data.csv"]["bytes"] == 8
    assert len(inputs["data.csv"]["sha256"]) == 64
    assert "link.csv" not in inputs and first["files_elsewhere"] == 2        # the link out, the sandbox's /tmp
    assert first["kernel"]["python"] == "3.12.14" and first["backend"]["sandbox"] == "bubblewrap"
    assert second["depends"] == [{"name": "x", "run": "r1", "cell": "c1", "code_hash": first["code_hash"]}]
    assert second["written"][0]["path"] == "out.txt" and second["written"][0]["bytes"] == 6
    assert failed["status"] == "error" and failed["error"] == "NameError" and failed["files_known"] is False
    assert failed["unresolved"] == ["w"] and {edge["run"] for edge in failed["depends"]} == {"r2"}
    assert last["depends"][0]["run"] == "r4"                                  # x as the kernel last defined it
    assert last["outputs_sha256"] == second["outputs_sha256"]


def test_the_store_is_bounded_and_off_at_zero(tmp_path):
    services = _services(tmp_path, records=5)

    def scenario():
        kernel = _kernel(tmp_path / "data" / "codicebook" / ARTIFACT)
        provenance.attach(services, ARTIFACT, kernel)
        for number in range(20):
            _finish(kernel, f"r{number}", "c1", f"x = {number}")
        return kernel

    runs, environments = _record(services, scenario)
    assert 5 <= len(runs) <= 15 and runs[-1]["run"] == "r19" and len(environments) == 1
    off = _services(tmp_path / "off", records=0)
    assert provenance.attach(off, ARTIFACT, _kernel(tmp_path / "off" / "k")) is None
    assert not provenance.store_path(off, ARTIFACT).exists()


def test_a_saved_cell_is_checked_against_its_run_and_one_with_no_record_is_stored_in_the_file():
    kernel_outputs = [{"output_type": "stream", "name": "stdout", "text": "a\nb\n"},
                      {"output_type": "display_data", "data": {"image/png": "iVBOR\nw0K", "text/plain": "<Figure>"},
                       "metadata": {}, "transient": {"display_id": "d"}}]
    saved = [{"output_type": "stream", "name": "stdout", "text": ["a\n", "b\n"]},
             {"output_type": "display_data", "data": {"image/png": "iVBORw0K\n", "text/plain": ["<Figure>"]},
              "metadata": {}}]
    assert provenance.outputs_digest(kernel_outputs) == provenance.outputs_digest(saved)
    mark = {"codicebook": {"kernel": "machine", "session": "s1", "run": "r1"}}
    data = json.loads(ipynb.blank("python"))
    data["cells"] = [
        {"cell_type": "code", "id": "c1", "metadata": mark, "execution_count": 1, "source": ["x"], "outputs": saved},
        {"cell_type": "code", "id": "c2", "metadata": {"codicebook": {"kernel": "machine", "run": "r2"}},
         "execution_count": 2, "source": ["y"], "outputs": [{"output_type": "stream", "name": "stdout", "text": ["edited"]}]},
        {"cell_type": "code", "id": "c3", "metadata": {}, "execution_count": 3, "source": ["z"],
         "outputs": [{"output_type": "stream", "name": "stdout", "text": ["from elsewhere"]}]},
    ]
    runs = [{"run": "r1", "outputs_sha256": provenance.outputs_digest(kernel_outputs)},
            {"run": "r2", "outputs_sha256": provenance.outputs_digest([{"output_type": "stream", "name": "stdout",
                                                                        "text": "computed"}])}]
    found = provenance_view.file_cells(ipynb.dumps(data), runs)
    assert found["c1"] == {"run": "r1", "recorded": True, "matches": True}
    assert found["c2"]["matches"] is False
    assert found["c3"] == {"run": "", "recorded": False, "matches": None}


def test_redo_names_the_subgraph_the_environment_that_changed_and_the_inputs(tmp_path):
    services = _services(tmp_path)
    folder = tmp_path / "data" / "codicebook" / ARTIFACT

    def scenario():
        kernel = _kernel(folder)
        provenance.attach(services, ARTIFACT, kernel)
        for name in ("a.csv", "b.csv"):
            (folder / name).write_text(name)
        _finish(kernel, "r1", "c1", "x = load('a.csv')", files={"read": [str(folder / "a.csv")], "wrote": [], "more": 0})
        _finish(kernel, "r2", "c2", "w = load('b.csv')", files={"read": [str(folder / "b.csv")], "wrote": [], "more": 0})
        _finish(kernel, "r3", "c9", "unrelated = 1", files={"read": [], "wrote": [], "more": 0})
        _finish(kernel, "r4", "c3", "y = x + w", files={"read": [], "wrote": [], "more": 0})
        return kernel

    _record(services, scenario)
    (folder / "a.csv").write_text("changed")
    (folder / "b.csv").unlink()
    _environment(tmp_path, {"numpy": "2.1.0", "scipy": "1.14.0"}, python="3.12.15")
    plan = provenance_view.plan_redo(services, ARTIFACT, "r4")
    assert [step["cell"] for step in plan["steps"]] == ["c1", "c2", "c3"] and plan["missing"] == 0
    environment = plan["environment"]
    assert environment["known"] and not environment["same"]
    assert {"what": "python", "was": "3.12.14", "now": "3.12.15"} in environment["differences"]
    assert environment["changed"] == [{"name": "numpy", "was": "1.26.4", "now": "2.1.0"}]
    assert environment["added"] == [{"name": "scipy", "now": "1.14.0"}]
    assert environment["removed"] == [{"name": "pandas", "was": "2.2.0"}]
    states = {item["path"]: item["state"] for item in plan["inputs"]}
    assert states == {"a.csv": "changed", "b.csv": "missing"}
    lines = provenance_view.mcp_lines(services, ARTIFACT, "", {"c1": 1, "c2": 2, "c3": 3}.get)
    assert "Run records on this machine: 4 kept" in lines[0]
    assert any("run r4 cell 3: ok" in line and "depended on cell 1 (x), cell 2 (w)" in line for line in lines)
    assert any("a cell no longer in the notebook (id c9)" in line for line in lines)


def test_a_result_whose_input_file_changed_or_went_away_is_named_and_an_unchanged_file_is_read_once(tmp_path, monkeypatch):
    services = _services(tmp_path)
    folder = tmp_path / "data" / "codicebook" / ARTIFACT

    def scenario():
        kernel = _kernel(folder)
        provenance.attach(services, ARTIFACT, kernel)
        for name in ("a.csv", "b.csv", "same.csv"):
            (folder / name).write_text(name)
        for run, cell, name in (("r1", "c1", "a.csv"), ("r2", "c2", "b.csv"), ("r3", "c3", "same.csv")):
            _finish(kernel, run, cell, f"{cell} = load('{name}')",
                    files={"read": [str(folder / name)], "wrote": [], "more": 0})
        return kernel

    runs, _ = _record(services, scenario)
    hashed = []
    real = provenance.hash_file
    monkeypatch.setattr(provenance, "hash_file", lambda path, budget=None: hashed.append(path.name) or real(path, budget))
    assert provenance_view.changed_inputs(services, ARTIFACT, runs) == {}
    assert sorted(hashed) == ["a.csv", "b.csv", "same.csv"]
    assert provenance_view.changed_inputs(services, ARTIFACT, runs) == {} and len(hashed) == 3     # nothing read again
    (folder / "a.csv").write_text("other data")
    (folder / "b.csv").unlink()
    expected = {"r1": {"path": "a.csv", "state": "changed"}, "r2": {"path": "b.csv", "state": "missing"}}
    assert provenance_view.changed_inputs(services, ARTIFACT, runs) == expected
    assert "same.csv" not in hashed[3:]
    monkeypatch.setattr(provenance_view, "_notebook", lambda services, artifact_id: "")
    told = {item["run"]: item["input_changed"] for item in provenance_view.read(services, ARTIFACT)["records"]}
    assert told == {**expected, "r3": None}
    monkeypatch.setattr(provenance_view, "MAX_LOOK_BYTES", 4)                                       # too large to look at
    provenance_view._HASHES.clear()
    assert "r1" not in provenance_view.changed_inputs(services, ARTIFACT, runs)                     # not checked: not said
