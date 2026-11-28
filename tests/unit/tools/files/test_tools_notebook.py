"""
edit_notebook: read / edit / insert / delete / run cells of an existing .ipynb through the edit_file write path (read
first, restore point and undo, layout kept), deleting every cell refused, Python syntax checked, running asks and
needs computer access, offered only by keyword (prompts of unrelated turns byte-identical), its policy, and a
two-turn chat through the ChatRunner.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.unit.formats.health.test_medsignals_tool import selected


def find_python(*modules: str) -> str | None:
    candidates = [os.environ.get("CARLEGID_AGENT_PYTHON"),
                  str(Path.home() / "miniforge3" / "envs" / "chatbot_agent" / "bin" / "python"), sys.executable]
    for candidate in candidates:
        if candidate and Path(candidate).exists() and subprocess.run(
                [candidate, "-c", "import " + ", ".join(modules)], capture_output=True, timeout=120).returncode == 0:
            return candidate
    return None


KERNEL_PY = find_python("nbclient", "nbformat", "ipykernel")


def notebook_text(minor: int = 5) -> str:
    cells = [
        {"cell_type": "markdown", "id": "intro01", "metadata": {}, "source": ["# Analysis\n", "First notes"]},
        {"cell_type": "code", "execution_count": 1, "id": "load0001", "metadata": {},
         "outputs": [{"name": "stdout", "output_type": "stream", "text": ["10\n"]}],
         "source": ["x = 10\n", "print(x)"]},
        {"cell_type": "code", "execution_count": 2, "id": "calc0001", "metadata": {}, "outputs": [],
         "source": ["y = x * 2"]},
    ]
    if minor < 5:
        for cell in cells:
            cell.pop("id")
    notebook = {"cells": cells, "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python",
                                                            "name": "python3"},
                                             "language_info": {"name": "python"}},
                "nbformat": 4, "nbformat_minor": minor}
    return json.dumps(notebook, indent=1, ensure_ascii=False, sort_keys=True) + "\n"


def make_context(services, root: Path, computer_access: bool = True):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                       project_root=root, computer_access=computer_access)


def run(arguments, context):
    from engine.tools.files.notebook import EditNotebookTool

    return asyncio.run(EditNotebookTool().run(arguments, context))


@pytest.fixture()
def project(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "analysis.ipynb").write_text(notebook_text(), encoding="utf-8")
    return root


def cells_of(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["cells"]


def test_read_lists_cells_and_allows_edits(services, project):
    context = make_context(services, project)
    path = project / "analysis.ipynb"
    refused = run({"path": "analysis.ipynb", "action": "edit", "cell": 3, "source": "y = x * 3"}, context)
    assert not refused.ok and "read the file first" in refused.output          # as edit_file
    listing = run({"path": "analysis.ipynb", "action": "read"}, context)
    assert listing.ok and "3 cells, kernel language python" in listing.output
    assert "--- cell 2 [code] id=load0001 In[1] [outputs: stream]" in listing.output and "print(x)" in listing.output
    assert services.file_reads.problem_before_edit(context.conversation_id, path) is None


def test_edit_keeps_layout_clears_stale_outputs_and_undo_restores(services, project):
    from engine.tools.code.project import UndoChangesTool

    context = make_context(services, project)
    services.checkpoints.begin(context.conversation_id, "notebook turn")
    path = project / "analysis.ipynb"
    original = path.read_text(encoding="utf-8")
    run({"path": "analysis.ipynb", "action": "read"}, context)
    result = run({"path": "analysis.ipynb", "action": "edit", "cell": 2, "source": "x = 21\nprint(x)"}, context)
    assert result.ok, result.output
    assert "cell 2 edited" in result.output and "+x = 21" in result.output and "undo_changes" in result.output
    text = path.read_text(encoding="utf-8")
    assert text.startswith('{\n "cells": [') and text.endswith("}\n")          # Jupyter's own layout
    cell = cells_of(path)[1]
    assert cell["source"] == ["x = 21\n", "print(x)"] and cell["outputs"] == [] and cell["execution_count"] is None
    assert result.edit_texts[0] == path
    undone = asyncio.run(UndoChangesTool().run({"action": "undo"}, context))
    assert undone.ok and path.read_text(encoding="utf-8") == original


def test_insert_positions_and_ids(services, project):
    context = make_context(services, project)
    path = project / "analysis.ipynb"
    run({"path": "analysis.ipynb", "action": "read"}, context)
    assert run({"path": "analysis.ipynb", "action": "insert", "cell": 1, "position": "before",
                "cell_type": "markdown", "source": "Title"}, context).ok
    assert run({"path": "analysis.ipynb", "action": "insert", "source": "z = y + 1"}, context).ok      # at the end
    assert run({"path": "analysis.ipynb", "action": "insert", "cell_id": "load0001", "source": "w = 0"}, context).ok
    cells = cells_of(path)
    assert [c["source"] for c in cells] == [["Title"], ["# Analysis\n", "First notes"], ["x = 10\n", "print(x)"],
                                            ["w = 0"], ["y = x * 2"], ["z = y + 1"]]
    ids = [c.get("id") for c in cells]
    assert all(ids) and len(set(ids)) == len(ids)                    # nbformat 4.5: every cell has a unique id
    assert cells[3]["outputs"] == [] and cells[3]["execution_count"] is None


def test_old_notebooks_get_no_ids(services, tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    (root / "old.ipynb").write_text(notebook_text(minor=4), encoding="utf-8")
    context = make_context(services, root)
    run({"path": "old.ipynb", "action": "read"}, context)
    assert run({"path": "old.ipynb", "action": "insert", "source": "a = 1"}, context).ok
    assert all("id" not in cell for cell in cells_of(root / "old.ipynb"))


def test_delete_is_undoable_and_emptying_is_refused(services, project):
    from engine.tools.code.project import UndoChangesTool

    context = make_context(services, project)
    services.checkpoints.begin(context.conversation_id, "delete turn")
    path = project / "analysis.ipynb"
    original = path.read_text(encoding="utf-8")
    run({"path": "analysis.ipynb", "action": "read"}, context)
    everything = run({"path": "analysis.ipynb", "action": "delete", "cells": [1, 2, 3]}, context)
    assert not everything.ok and "empty the user's notebook" in everything.output
    assert path.read_text(encoding="utf-8") == original
    deleted = run({"path": "analysis.ipynb", "action": "delete", "cells": [1, 3]}, context)
    assert deleted.ok and "deleted cell(s) 1, 3" in deleted.output and "now 1 cells" in deleted.output
    assert [c["id"] for c in cells_of(path)] == ["load0001"]
    assert asyncio.run(UndoChangesTool().run({"action": "undo"}, context)).ok
    assert path.read_text(encoding="utf-8") == original


def test_syntax_errors_refused_magics_allowed(services, project):
    context = make_context(services, project)
    path = project / "analysis.ipynb"
    run({"path": "analysis.ipynb", "action": "read"}, context)
    before = path.read_text(encoding="utf-8")
    bad = run({"path": "analysis.ipynb", "action": "edit", "cell": 3, "source": "y = (x *"}, context)
    assert not bad.ok and "syntax error" in bad.output and path.read_text(encoding="utf-8") == before
    magic = run({"path": "analysis.ipynb", "action": "edit", "cell": 3,
                 "source": "%matplotlib inline\n!ls\ny = x * 2\ny?"}, context)
    assert magic.ok, magic.output
    markdown = run({"path": "analysis.ipynb", "action": "edit", "cell": 1, "source": "(not code"}, context)
    assert markdown.ok                                       # markdown is never parsed as Python


def test_bad_requests(services, project):
    context = make_context(services, project)
    (project / "script.py").write_text("x = 1\n")
    assert "not a Jupyter notebook" in run({"path": "script.py", "action": "read"}, context).output
    run({"path": "analysis.ipynb", "action": "read"}, context)
    assert "cell 9 does not exist" in run({"path": "analysis.ipynb", "action": "edit", "cell": 9, "source": "a"},
                                          context).output
    assert "needs `source`" in run({"path": "analysis.ipynb", "action": "edit", "cell": 2}, context).output
    assert "identical" in run({"path": "analysis.ipynb", "action": "edit", "cell": 3, "source": "y = x * 2"},
                              context).output


def test_permissions_running_asks_and_needs_computer_access(services, project, tmp_path):
    from engine.tools.files.notebook import EditNotebookTool

    tool = EditNotebookTool()
    context = make_context(services, project)
    assert not tool.requires_confirmation({"path": "analysis.ipynb", "action": "edit"}, context)
    assert not tool.requires_confirmation({"path": "analysis.ipynb", "action": "read"}, context)
    assert tool.requires_confirmation({"path": "analysis.ipynb", "action": "run", "cell": 2}, context)
    assert tool.requires_confirmation({"path": "analysis.ipynb", "action": "edit", "run": True}, context)
    outside = tmp_path / "elsewhere" / "n.ipynb"
    outside.parent.mkdir()
    outside.write_text(notebook_text())
    assert tool.requires_confirmation({"path": str(outside), "action": "edit"}, context)     # as edit_file
    impact = tool.call_impact({"path": "analysis.ipynb", "action": "run", "cell": 2}, context)
    assert impact is not None
    assert tool.call_impact({"path": "analysis.ipynb", "action": "edit"}, context) is None
    locked = make_context(services, project, computer_access=False)
    refused = run({"path": "analysis.ipynb", "action": "run", "cell": 2}, locked)
    assert not refused.ok and "computer access" in refused.output
    assert services.permissions.policy_for("edit_notebook") == "auto"


@pytest.mark.skipif(KERNEL_PY is None, reason="no Python with nbclient + ipykernel")
def test_run_cells_in_the_agent_kernel_and_store_outputs(services, project, monkeypatch):
    monkeypatch.setattr(services.settings.agent, "python_executable", Path(KERNEL_PY))
    context = make_context(services, project)
    path = project / "analysis.ipynb"
    run({"path": "analysis.ipynb", "action": "read"}, context)
    result = run({"path": "analysis.ipynb", "action": "edit", "cell": 3, "source": "y = x * 2\nprint(y)",
                  "run": True}, context)
    assert result.ok, result.output
    assert "outputs of the run cells were saved" in result.output
    assert "cell 3 In[2] ok" in result.output and "20" in result.output        # cell 2 ran first: x = 10
    cell = cells_of(path)[2]
    assert cell["execution_count"] == 2 and "20" in "".join(cell["outputs"][0]["text"])
    assert cells_of(path)[1]["execution_count"] == 1                          # only the requested cell's outputs
    failing = run({"path": "analysis.ipynb", "action": "insert", "source": "1 / 0", "run": True}, context)
    assert not failing.ok and "ZeroDivisionError" in failing.output


def test_a_stopped_run_still_settles_the_deletion_net(services, project, monkeypatch):
    from engine.security.guards import deletion_runtime
    from engine.sandbox import core as sandbox

    settled = []

    class Net:
        async def settle(self):
            settled.append(True)
            return ""

    async def open_net(*args, **kwargs):
        return Net(), None

    async def stopped(*args, **kwargs):
        raise asyncio.CancelledError

    monkeypatch.setattr(deletion_runtime, "open_net", open_net)
    monkeypatch.setattr(sandbox.runner, "run_sandboxed", stopped)
    context = make_context(services, project)
    run({"path": "analysis.ipynb", "action": "read"}, context)
    with pytest.raises(asyncio.CancelledError):
        run({"path": "analysis.ipynb", "action": "run", "cell": 2}, context)
    assert settled == [True]


@pytest.mark.parametrize("text", ["scrivi una poesia sul mare", "what's the weather tomorrow?",
                                  "summarize this pdf report", "fix the failing test in parser.py",
                                  "il mio notebook è lento", "buy a new notebook"])
def test_unrelated_turns_send_byte_identical_tools(text):
    from engine.tools.framework.registry import ToolRegistry, default_tools

    with_tool = selected(ToolRegistry(), text, "c1")
    without = selected(ToolRegistry([t for t in default_tools() if t.name not in ("math", "edit_notebook")]), text,
                       "c1")
    assert "edit_notebook" not in [t.name for t in with_tool]
    assert json.dumps([t.schema() for t in with_tool]) == json.dumps([t.schema() for t in without])


@pytest.mark.parametrize("text", ["edit cell 3 of analysis.ipynb", "nel notebook cambia la cella 2",
                                  "open it in jupyter", "delete the second cell of the notebook"])
def test_notebook_requests_get_the_tool(text):
    from engine.tools.framework.registry import ToolRegistry

    names = [t.name for t in selected(ToolRegistry(), text)]
    assert "edit_notebook" in names and "read_file" in names


def test_chat_turns_edit_a_notebook(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model

    project = make_project(tmp_path)
    notebook = project / "analysis.ipynb"
    notebook.write_text(notebook_text(), encoding="utf-8")
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)

    async def select(*args, **kwargs):
        return [services.tools.get("edit_notebook"), services.tools.get("read_file")]

    services.tool_selector.select = select

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))   # the open project
        fake.scripts = [call("edit_notebook", path=str(notebook), action="read"),
                        {"message": {"content": "Three cells."}, "done": True}]
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                               language="en", message="What is in analysis.ipynb?")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        fake.scripts = [call("edit_notebook", path=str(notebook), action="delete", cell=1),
                        {"message": {"content": "Removed the heading."}, "done": True}]
        second = await drain(runner.stream_turn(ChatTurnRequest(
            conversation_id=conversation["id"], model=MODEL, language="en",
            message="Delete the first cell of the notebook analysis.ipynb")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return first, second, json.dumps(fake.calls, ensure_ascii=False)

    first, second, sent = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    assert "3 cells, kernel language python" in sent and "deleted cell(s) 1" in sent
    assert not [e for e in second if e["type"] == "permission_request"]        # an edit in the open project
    assert [c["id"] for c in cells_of(notebook)] == ["load0001", "calc0001"]
