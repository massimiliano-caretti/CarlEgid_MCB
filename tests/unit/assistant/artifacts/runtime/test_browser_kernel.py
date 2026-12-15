"""
The browser kernel of a CodiCEBook on the engine's side (engine/assistant/artifacts/runtime/browser_kernel.py), with a
stand-in for the local Pyodide copy (its lock file and the wheels kept; nothing of it is run here):
  - off by default; on, it needs the Run panel's runner (interface.artifact_run) and says when the local copy is
    missing, with the command that fetches it; the packages it offers are the wheels really kept, not the whole lock;
  - the owner's browser runs are recorded beside the machine kernel's, marked backend "browser": the runs of the same
    browser session they depended on (Python's ast, read here), the browser's environment once per session, the
    outputs' hash the same as for the .ipynb the page wrote; nobody else's run is recorded, nothing when off;
  - the records and "redo this" read them with the machine kernel off, a browser run compared with the browser's own
    environment; the page's hash of a cell is the machine kernel's;
  - through the real engine: GET .../kernel tells every viewer about the browser kernel (the machine kernel off), the
    record route is the owner's only.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.assistant.artifacts.run import pyodide
from engine.assistant.artifacts.runtime import KERNEL, browser_kernel, provenance, provenance_view
from engine.assistant.artifacts.runtime.access import RuntimeRefused
from engine.formats import ipynb
from engine.tools.code.notebook_kernel import code_hash

ARTIFACT = "nb1"
PACKAGES = {"numpy": ("2.4.6", ["numpy"]), "pandas": ("3.0.2", ["pandas"]), "scipy": ("1.16.0", ["scipy"]),
            "pillow": ("12.2.0", ["PIL"])}


def _copy(data_dir: Path, kept=("numpy", "pandas", "pillow")) -> Path:
    """A stand-in local copy: the core file names and a lock whose scipy wheel was not kept."""
    folder = pyodide.folder(data_dir)
    folder.mkdir(parents=True, exist_ok=True)
    for name in pyodide.REQUIRED:
        (folder / name).write_text("")
    lock = {"info": {"python": "3.14.2"}, "packages": {}}
    for name, (version, imports) in PACKAGES.items():
        file_name = f"{name}-{version}-py3-none-any.whl"
        lock["packages"][name] = {"version": version, "file_name": file_name, "imports": imports}
        if name in kept:
            (folder / file_name).write_text("")
    (folder / "pyodide-lock.json").write_text(json.dumps(lock))
    return folder


def _services(tmp_path: Path, on: bool = True, run: bool = True, records: int = 200, switch: bool = True):
    interface = SimpleNamespace(notebook_browser_kernel=on, artifact_run=run, notebook_run_records=records,
                                notebook_kernel=False)
    database = SimpleNamespace(query=lambda sql, params: [{"allowed": 1}] if switch else [])   # the Run cells switch
    return SimpleNamespace(settings=SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path / "data"),
                                                    agent=SimpleNamespace(python_executable=tmp_path / "py" / "python"),
                                                    interface=interface), database=database)


def _opened(owner: bool = True, kind: str = "notebook"):
    viewer = SimpleNamespace(is_owner=owner, key=f"viewer-{owner}", user_id="u1", author="owner")
    return SimpleNamespace(artifact={"id": ARTIFACT, "kind": kind}, artifact_id=ARTIFACT, viewer=viewer,
                           declared=frozenset({KERNEL}))


def _run(services, run: str, code: str, cell: str, status: str = "ok", outputs=None, session: str = "bS1",
         opened=None) -> dict:
    body = {"run": run, "session": session, "cell": cell, "code": code, "status": status, "seconds": 0.25,
            "count": 1, "error": "", "limited": False,
            "outputs": [{"output_type": "stream", "name": "stdout", "text": "1\n"}] if outputs is None else outputs}
    return asyncio.run(browser_kernel.record(services, opened or _opened(), body))


def test_off_by_default_and_what_a_missing_copy_says(tmp_path):
    from engine.core.settings.root import InterfaceSettings
    assert InterfaceSettings().notebook_browser_kernel is False
    off = browser_kernel.describe(_services(tmp_path, on=False), _opened())
    assert off["on"] is False and "interface.notebook_browser_kernel" in off["reason"]
    assert browser_kernel.describe(_services(tmp_path, run=False), _opened())["on"] is False      # the runner IS it
    assert browser_kernel.describe(_services(tmp_path), _opened(kind="page"))["on"] is False
    missing = browser_kernel.describe(_services(tmp_path), _opened())
    assert missing["on"] is True and missing["ready"] is False and pyodide.FETCH_COMMAND in missing["reason"]
    _copy(tmp_path / "data")
    ready = browser_kernel.describe(_services(tmp_path), _opened(owner=False))
    assert ready["ready"] is True and ready["reason"] == "" and ready["python"] == "3.14.2"
    assert ready["packages"] == {"numpy": "2.4.6", "pandas": "3.0.2", "pillow": "12.2.0"}       # scipy's wheel not kept
    assert ready["records"] is False and ready["seconds"] == 60 and ready["pyodide"] == pyodide.VERSION
    assert pyodide.contents(tmp_path / "data")["imports"] == {"numpy": "numpy", "pandas": "pandas", "PIL": "pillow"}
    assert browser_kernel.code_hash("y = x * 3\nprint(y) # é") == code_hash("y = x * 3\nprint(y) # é")


def test_the_owners_browser_runs_are_recorded_with_their_graph(tmp_path):
    services = _services(tmp_path)
    _copy(tmp_path / "data")
    outputs = [{"output_type": "execute_result", "execution_count": 2, "metadata": {},
                "data": {"text/plain": "6", "image/png": "iVBORw0KGgo=\n"}}]
    assert _run(services, "r1", "x = 2", "c1") == {"recorded": True, "run": "r1"}
    _run(services, "r2", "y = x * 3\ny", "c2", outputs=outputs)
    _run(services, "r3", "z = y + w", "c3", status="error")
    _run(services, "r4", "y", "c4", session="bS2")                       # another browser session knows no y
    runs, environments = provenance.load(provenance.store_path(services, ARTIFACT))
    assert [run["run"] for run in runs] == ["r1", "r2", "r3", "r4"]
    first, second, third, other = runs
    assert len(environments) == 1 and first["environment"] in environments
    environment = environments[first["environment"]]
    assert environment["machine"] == "wasm32" and environment["packages"]["numpy"] == "2.4.6"
    assert "in the browser" in environment["platform"]
    assert second["backend"]["where"] == "browser" and second["backend"]["network"] == "off"
    assert second["kernel"]["implementation"] == "Pyodide" and second["files_known"] is False
    assert second["depends"] == [{"name": "x", "run": "r1", "cell": "c1", "code_hash": code_hash("x = 2")}]
    assert third["unresolved"] == ["w"] and third["status"] == "error"
    assert other["depends"] == [] and other["unresolved"] == ["y"]
    page_cell = {"cell_type": "code", "execution_count": 2, "metadata": {}, "source": [],
                 "outputs": [{**outputs[0], "data": {"text/plain": ["6"], "image/png": "iVBORw0KGgo=\n"}}]}
    assert provenance.outputs_digest(page_cell["outputs"]) == second["outputs_sha256"]

    with pytest.raises(RuntimeRefused) as refused:                       # a viewer's run is never recorded
        _run(services, "r5", "1", "c1", opened=_opened(owner=False))
    assert refused.value.status == 403
    with pytest.raises(RuntimeRefused):
        _run(_services(tmp_path, on=False), "r5", "1", "c1")
    with pytest.raises(RuntimeRefused) as off:                           # the notebook's switch off: nothing new
        _run(_services(tmp_path, switch=False), "r5", "1", "c1")
    assert "Run cells switch" in off.value.message
    with pytest.raises(RuntimeRefused):
        _run(services, "r5", "1", "c1", status="finished")
    with pytest.raises(RuntimeRefused):
        _run(services, "../r5", "1", "c1")
    assert _run(_services(tmp_path, records=0), "r6", "1", "c1") == {"recorded": False, "run": "r6"}
    assert len(provenance.load(provenance.store_path(services, ARTIFACT))[0]) == 4


def test_the_records_are_read_with_the_machine_kernel_off(tmp_path, monkeypatch):
    services = _services(tmp_path)
    _copy(tmp_path / "data")
    _run(services, "r1", "x = 2", "c1")
    data = json.loads(ipynb.blank("python"))
    data["cells"] = [{"cell_type": "code", "id": "c1", "execution_count": 1, "source": ["x = 2"],
                      "outputs": [{"output_type": "stream", "name": "stdout", "text": ["1\n"]}],
                      "metadata": {"codicebook": {"kernel": "browser", "session": "bS1", "run": "r1"}}}]
    monkeypatch.setattr(provenance_view, "_notebook", lambda services, artifact_id: ipynb.dumps(data))
    read = asyncio.run(provenance_view.runs(services, _opened()))
    assert read["records"][0]["where"] == "browser"
    assert read["environment_browser"] == read["records"][0]["environment"]
    assert read["cells"]["c1"] == {"run": "r1", "recorded": True, "matches": True}
    plan = asyncio.run(provenance_view.redo(services, _opened(), "r1"))
    assert plan["environment"]["same"] is True                          # against the browser's, not the machine's
    with pytest.raises(RuntimeRefused):
        asyncio.run(provenance_view.runs(services, _opened(owner=False)))
    with pytest.raises(RuntimeRefused):
        asyncio.run(provenance_view.runs(_services(tmp_path, on=False), _opened()))
    from engine.assistant.artifacts.kinds.notebook import ran_here
    assert ran_here(data["cells"][0]) is True                           # not "stored in the file"


def test_through_the_engine_every_viewer_learns_of_it_and_only_the_owner_records(isolated_settings):
    from tests.unit.api.test_artifact_notebook_routes import _notebook, _user_id
    from tests.unit.api.test_artifact_routes import _register
    from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

    with _client() as client:
        owner, colleague = _register(client, "lab"), _register(client, "bench")
        aid = _notebook(client, owner)["id"]
        base = f"/api/artifacts/{aid}/runtime"
        assert _ok(client.get(f"{base}/kernel", headers=owner))["browser"]["on"] is False
        body = {"run": "r1", "session": "bS1", "cell": "c1", "code": "x = 1", "status": "ok", "outputs": []}
        assert client.post(f"{base}/kernel/browser-run", headers=owner, json=body).status_code == 403
        isolated_settings.interface.notebook_browser_kernel = True
        _copy(Path(isolated_settings.paths.data_dir))
        _ok(client.put(f"/api/artifacts/{aid}/members/{_user_id(client, colleague)}", json={"role": "editor"},
                       headers=owner))
        assert client.post(f"{base}/kernel/browser-run", headers=owner, json=body).status_code == 403   # switched off
        _ok(client.put(f"{base}/permissions/kernel", headers=owner, json={"allowed": True}))    # its Run cells switch
        seen = _ok(client.get(f"{base}/kernel", headers=colleague))
        assert seen["enabled"] is False and seen["browser"]["on"] is True and seen["browser"]["ready"] is True
        assert seen["switch"] == {"on": True}                            # his browser kernel follows it
        assert seen["browser"]["records"] is False and "folder" not in seen
        assert client.post(f"{base}/kernel/browser-run", headers=colleague, json=body).status_code == 403
        assert _ok(client.post(f"{base}/kernel/browser-run", headers=owner, json=body)) == {"recorded": True, "run": "r1"}
        records = _ok(client.get(f"{base}/kernel/runs", headers=owner))
        assert [record["where"] for record in records["records"]] == ["browser"]
        assert client.get(f"{base}/kernel/runs", headers=colleague).status_code == 403
        graph = _ok(client.post(f"{base}/kernel/graph", headers=colleague, json={"cells": [{"id": "c1", "code": "y = x"}]}))
        assert graph["cells"]["c1"]["uses"] == ["x"]                     # the colleague runs it in his own browser
