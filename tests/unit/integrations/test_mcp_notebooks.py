"""
CodiCEBook over MCP (engine/integrations/mcp_notebooks.py) on the real engine services:
  - off by default: `carlegid mcp-serve` lists no notebook tool, and a chat's tools never hold one (the schema a chat's
    model receives is unchanged); on: the three that read, and notebook_edit / notebook_run only when allow_modifying
    names them; the CLI's real server lists and calls them;
  - notebook_read says where each cell's outputs come from (stored in the file vs run on this machine);
  - notebook_edit writes a new version with only that cell changed, the version before kept; a syntax error, an
    unknown cell or the last cell's deletion change nothing;
  - notebook_run keeps every rule of the page: the switch, the notebook's own Run cells switch (off by default, and
    turned off again: refused with the reason, MCP never turns it on), the dialog every time with the code; a cell the destructive guard flags stops the
    run there; the results come back labelled as computed, not measured.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from engine.assistant.artifacts.runtime import kernel as runtime
from engine.assistant.artifacts.service import artifact_service
from engine.formats import ipynb
from engine.integrations import mcp_notebooks, mcp_server
from tests.support.examples import mcp_example


def _notebook(cells: list[dict]) -> str:
    data = json.loads(ipynb.blank("python"))
    data["cells"] = cells
    return ipynb.dumps(data)


CELLS = [
    {"cell_type": "code", "id": "c1", "metadata": {}, "execution_count": 2, "source": ["x = 2"],
     "outputs": [{"output_type": "stream", "name": "stdout", "text": ["old\n"]}]},
    {"cell_type": "markdown", "id": "m1", "metadata": {}, "source": ["# Notes"]},
    {"cell_type": "code", "id": "c2", "execution_count": 1, "source": ["print(x * 3)"], "outputs": [],
     "metadata": {"codicebook": {"kernel": "machine", "session": "s1", "run": "r1", "written_by": "engine",
                                 "finished_at": "2026-12-15T03:04:05+01:00"}}},
]


def _create(services, cells=CELLS, title="Growth") -> dict:
    return artifact_service(services).create(None, title, [{"path": "notebook.ipynb", "content": _notebook(cells)}],
                                             kind="notebook")


def _serve(services, **options) -> None:
    serve = dict(services.settings.integrations.get("mcp_serve") or {})
    services.settings.integrations["mcp_serve"] = {**serve, **options}


def _listed(services) -> list[str]:
    server, written = mcp_example.session(services)
    return [tool["name"] for tool in mcp_example.request(server, written, 1, "tools/list")["result"]["tools"]]


def _context(services):
    conversation = services.conversations.create_conversation()

    async def emit(event):
        return None

    return mcp_server.call_context(services, conversation, None, emit, {})


def _run(tool, services, **arguments):
    return asyncio.run(tool.run(arguments, _context(services)))


def _text(services, record) -> str:
    stored = artifact_service(services).store.get(record["id"])
    return artifact_service(services).store.read_file(record["id"], stored["current_version"],
                                                      "notebook.ipynb")[0].decode("utf-8")


def test_off_by_default_nothing_is_offered_and_a_chat_never_gets_them(services):
    assert services.settings.integrations["mcp_serve"]["codicebook"] is False
    assert not any(name.startswith("notebook_") for name in _listed(services))
    from engine.tools.framework.registry import default_tools
    assert not {tool.name for tool in default_tools()} & set(mcp_notebooks.POLICIES)


def test_on_the_reading_tools_and_the_changing_ones_only_when_allow_modifying_names_them(services):
    _serve(services, codicebook=True)
    assert [name for name in _listed(services) if name.startswith("notebook_")] == list(mcp_notebooks.READ_TOOLS)
    _serve(services, codicebook=True, allow_modifying=["notebook_edit", "notebook_run"])
    assert [name for name in _listed(services) if name.startswith("notebook_")] == [
        *mcp_notebooks.READ_TOOLS, *mcp_notebooks.CHANGE_TOOLS]
    assert services.permissions.policy_for("notebook_run") == "ask"
    assert services.permissions.policy_for("notebook_edit") == "ask"
    assert services.permissions.policy_for("notebook_read") == "auto"
    read_only = mcp_server.exposed_tools(services, read_only=True)       # a read_only API key: never the changing ones
    assert "notebook_run" not in read_only and "notebook_read" in read_only
    services.settings.interface.notebook = False                         # the kind itself off: nothing at all
    assert not any(name.startswith("notebook_") for name in _listed(services))


def test_a_client_lists_and_reads_a_notebook_with_where_its_outputs_come_from(services):
    services.settings.interface.notebook_kernel = False       # the default, whatever this machine's overlay says
    _serve(services, codicebook=True)
    record = _create(services)
    _create(services, title="Another notebook")
    server, written = mcp_example.session(services)
    call = lambda number, name, arguments: mcp_example.request(  # noqa: E731
        server, written, number, "tools/call", {"name": name, "arguments": arguments})["result"]
    listed = call(2, "notebook_list", {})
    assert not listed.get("isError") and record["id"] in listed["content"][0]["text"]
    read = call(3, "notebook_read", {"notebook": record["id"]})["content"][0]["text"]
    assert "--- cell 1 [code] id=c1 In[2]" in read and "--- cell 2 [markdown] id=m1" in read
    assert "stored in the file: CarlEgid has not run or checked them" in read
    assert "> old" in read
    part = call(4, "notebook_read", {"notebook": record["id"], "first": 3})["content"][0]["text"]
    assert "cell 1 " not in part and "--- cell 3" in part
    missing = call(5, "notebook_read", {"notebook": "nope"})
    assert missing["isError"] is True and "notebook_list gives the ids" in missing["content"][0]["text"]
    runs = call(6, "notebook_runs", {"notebook": record["id"]})["content"][0]["text"]
    assert "Live kernel and run records: not shown" in runs                             # the kernel switch is off
    assert "cell 1 (id c1): stored in the file" in runs


def test_edit_changes_one_cell_as_a_new_version_and_refuses_what_makes_no_sense(services):
    record = _create(services)
    before = _text(services, record)
    tool = mcp_notebooks.NotebookEditTool()
    done = _run(tool, services, notebook=record["id"], action="edit", cell=1, source="x = 5")
    assert done.ok and "version 2" in done.output and "Version 1 stays restorable" in done.output
    after = _text(services, record)
    old, new = ipynb.split(before), ipynb.split(after)
    assert old.cells[1:] == new.cells[1:] and old.head == new.head and old.tail == new.tail   # the rest byte for byte
    edited = json.loads(new.cells[0])
    assert ipynb.source_text(edited) == "x = 5" and edited["outputs"] == [] and edited["execution_count"] is None
    versions = artifact_service(services).store.versions(record["id"])
    assert [version["author"] for version in versions][-1] == "assistant"
    inserted = _run(tool, services, notebook=record["id"], action="insert", cell_id="m1", source="y = 1",
                    position="before")
    assert inserted.ok and len(ipynb.parse(_text(services, record)).data["cells"]) == 4
    for bad in ({"action": "edit", "cell": 1, "source": "x = ("}, {"action": "edit", "cell": 9, "source": "z"},
                {"action": "delete", "cell_id": "zz"}):
        refused = _run(tool, services, notebook=record["id"], **bad)
        assert not refused.ok
    single = _create(services, cells=CELLS[:1], title="One")
    assert "empty the notebook" in _run(tool, services, notebook=single["id"], action="delete", cell=1).output
    page = artifact_service(services).create(None, "Page", [{"path": "index.html", "content": "<p>x</p>"}])
    assert "is not a CodiCEBook" in _run(tool, services, notebook=page["id"], action="delete", cell=1).output


def test_run_keeps_the_pages_rules_the_switch_and_the_owners_permission(services):
    services.settings.interface.notebook_kernel = False       # the default, whatever this machine's overlay says
    record = _create(services)
    tool = mcp_notebooks.NotebookRunTool()
    off = _run(tool, services, notebook=record["id"])
    assert not off.ok and "interface.notebook_kernel" in off.output
    services.settings.interface.notebook_kernel = True
    unset = _run(tool, services, notebook=record["id"])
    assert not unset.ok and "Run cells switch" in unset.output              # off by default: MCP never turns it on
    from engine.assistant.artifacts.runtime.ask import Permissions
    Permissions(services.database).decide(record["id"], False, "owner", "kernel")      # turned off in the page
    off_again = _run(tool, services, notebook=record["id"])
    assert not off_again.ok and "switched off for this CodiCEBook" in off_again.output
    assert runtime.running(record["id"]) is None                             # nothing was started, nothing loaded
    plan = tool.permission_plan({"notebook": record["id"], "first": 3}, _context(services))
    assert plan.always_ask is True and "print(x * 3)" in plan.summary and "x = 2" not in plan.summary


class FakeKernel:
    def __init__(self):
        self.runs, self.unfollowed_calls = {}, 0

    def unfollowed(self):
        self.unfollowed_calls += 1

    async def settled(self, run_ids, timeout):
        for key in run_ids:
            run = self.runs[key]
            run.status, run.count, run.seconds = "ok", int(key[1:]), 0.2
            run.outputs = [{"output_type": "stream", "name": "stdout", "text": f"ran {run.cell_id}\n"}]
        return True


def test_run_queues_the_cells_waits_and_stops_at_a_flagged_one(services, monkeypatch):
    record = _create(services, cells=[*CELLS, {"cell_type": "code", "id": "c3", "metadata": {}, "outputs": [],
                                               "execution_count": None, "source": ["import shutil; shutil.rmtree('/x')"]},
                                      {"cell_type": "code", "id": "c4", "metadata": {}, "outputs": [],
                                       "execution_count": None, "source": ["print(1)"]}])
    kernel, state = FakeKernel(), {"alive": False}
    monkeypatch.setattr(runtime, "check_allowed", lambda services, opened: None)

    async def open_kernel(services, opened, code="", language="python"):
        state["alive"] = True
        return {}

    async def execute(services, opened, cell_id, code, confirmed=False):
        if "rmtree" in code:
            return {"needs_confirmation": True, "confirm": {"warning": "deletes a folder"}}
        key = f"r{len(kernel.runs) + 1}"
        kernel.runs[key] = SimpleNamespace(run_id=key, cell_id=cell_id, status="queued", count=None, seconds=0.0,
                                           outputs=[])
        return {"run": key}

    monkeypatch.setattr(runtime, "open_kernel", open_kernel)
    monkeypatch.setattr(runtime, "execute", execute)
    monkeypatch.setattr(runtime, "running", lambda artifact_id: kernel if state["alive"] else None)
    done = _run(mcp_notebooks.NotebookRunTool(), services, notebook=record["id"])
    assert done.ok and kernel.unfollowed_calls == 1                     # started for an agent: the engine writes in
    assert [run.cell_id for run in kernel.runs.values()] == ["c1", "c2"]  # c4, after the flagged c3, never queued
    assert "--- cell 1: ok In[1]" in done.output and "ran c1" in done.output and "ran c2" in done.output
    assert "--- cell 3: ok In[2]" in done.output and "cell 4 was NOT run, nor anything after it" in done.output
    assert "deletes a folder" in done.output and "not a measurement" in done.output


@pytest.mark.parametrize("arguments", [{"notebook": "x", "first": 0}, {"notebook": "x", "wait_seconds": 601}])
def test_run_arguments_outside_the_schema_are_refused_before_running(services, arguments):
    _serve(services, codicebook=True, allow_modifying=["notebook_run"])
    server, written = mcp_example.session(services)
    answer = mcp_example.request(server, written, 2, "tools/call", {"name": "notebook_run", "arguments": arguments})
    result = answer.get("result") or {}
    assert result.get("isError") is True or "error" in answer
