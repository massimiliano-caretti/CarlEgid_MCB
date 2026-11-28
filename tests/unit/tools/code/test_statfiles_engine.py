"""
Statistical files in the engine: how the agent reaches them.

  - inspect_file and summarize_document describe an SPSS file through the sandboxed helper (no pyreadstat);
  - run_python and python_session can `import carlegid_data` (the helper folder is on their path, after the project);
  - the keyword routing offers inspect_file for .sav/.dta/.por/... and SPSS, never for the Italian "stata" ("been"),
    and the tools chosen for unrelated requests are exactly those of before.
"""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from tests.unit.sandbox.helpers.pylib.test_statfiles_spss_reader import write_sav  # noqa: E402

from engine.agents.tool_choice import tool_selector  # noqa: E402

KERNEL = Path(__file__).resolve().parents[4] / "engine" / "sandbox" / "helpers" / "python_kernel.py"


def make_context(services):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id="statfiles", model_name="m", services=services, emit=emit)


@pytest.fixture()
def agent_services(services, monkeypatch):
    # This interpreter runs the helpers (the pure-Python SPSS reader needs nothing else)
    monkeypatch.setattr(services.settings.agent, "python_executable", sys.executable)
    return services


def test_inspect_file_describes_an_spss_file_in_the_sandbox(agent_services, tmp_path):
    from engine.tools.files.inspect import InspectFileTool

    path = write_sav(tmp_path / "survey.sav", 1)
    result = asyncio.run(InspectFileTool().run({"path": str(path)}, make_context(agent_services)))
    assert result.ok, result.output
    assert "SPSS system file (bytecode-compressed)" in result.output
    assert "labels {1=Male; 2=Female; 9=No answer}" in result.output
    assert "carlegid_data.load(path)" in result.output


def test_summarize_document_describes_data_files_instead_of_reading_text(agent_services, tmp_path):
    from engine.tools.media.understanding import SummarizeDocumentTool

    path = write_sav(tmp_path / "survey.zsav", 2)
    result = asyncio.run(SummarizeDocumentTool().run({"path": str(path)}, make_context(agent_services)))
    assert result.ok, result.output
    assert "zlib-compressed" in result.output and "question_with_a_long_name" in result.output


def test_run_python_can_import_carlegid_data(agent_services, tmp_path):
    from engine.tools.code.execution import RunPythonTool

    context = make_context(agent_services)
    context.workspace.mkdir(parents=True, exist_ok=True)
    path = write_sav(context.workspace / "survey.sav")         # the sandbox sees the working folder, not /tmp
    code = (f"import carlegid_data\nprint(carlegid_data.describe({str(path)!r}).splitlines()[0])\n"
            f"print(carlegid_data.__file__)\n")
    result = asyncio.run(RunPythonTool().run({"code": code}, context))
    assert result.ok, result.output
    assert "SPSS system file (uncompressed)" in result.output
    assert "sandbox/helpers/pylib/carlegid_data.py" in result.output


def test_the_project_module_wins_over_the_helper_of_the_same_name(agent_services, tmp_path):
    from engine.tools.code.execution import DATA_PYLIB, RunPythonTool

    assert (DATA_PYLIB / "carlegid_data.py").is_file()
    context = make_context(agent_services)
    context.code_root.mkdir(parents=True, exist_ok=True)
    (context.code_root / "carlegid_data.py").write_text("WHO = 'project'\n", encoding="utf-8")
    result = asyncio.run(RunPythonTool().run({"code": "import carlegid_data\nprint(carlegid_data.WHO)"}, context))
    assert result.ok and "project" in result.output, result.output


def test_python_session_kernel_has_carlegid_data_on_its_path(tmp_path):
    process = subprocess.run([sys.executable, str(KERNEL), str(tmp_path)], text=True, capture_output=True, timeout=120,
                             input=json.dumps({"code": "import carlegid_data\ncarlegid_data.STAT_SUFFIXES"}) + "\n")
    line = next(x for x in process.stdout.splitlines() if x.startswith("@@CarlEgid@@"))
    reply = json.loads(line[len("@@CarlEgid@@"):])
    assert reply["ok"], reply
    assert ".sav" in reply["result"] and ".dta" in reply["result"]


# --------------------------------------------------------------------------- #
# Tool selection
# --------------------------------------------------------------------------- #

def keyword_tools(text: str, table) -> set[str]:
    found: set[str] = set()
    for pattern, names in table:
        if re.search(pattern, text.lower()):
            found.update(names)
    return found


@pytest.mark.parametrize("request_text", [
    "Puoi leggere il file survey.sav?", "analizza dati.zsav", "apri /home/u/wave1.por", "load panel.dta please",
    "what is in trial.sas7bdat", "read the xport file adsl.xpt", "carica workspace.RData", "CarlEgid legge file SPSS?",
    "riesci a leggere un file stata?", "open this Stata dataset",
])
def test_statistical_files_route_to_inspect_file(request_text):
    assert "inspect_file" in tool_selector.ToolSelector._essential_tools(request_text.lower(), False)


UNRELATED = [
    "è stata una bella giornata", "la riunione è stata spostata", "Mario Rossi s.a.s. di Bianchi", "salva il file",
    "scrivi una poesia sul mare", "write a Python function that sorts a list", "the data was saved yesterday",
    "por favor ayúdame", "save the document as PDF", "fix the bug in parser.py",
]


@pytest.mark.parametrize("request_text", UNRELATED)
def test_unrelated_requests_get_exactly_the_tools_of_before(request_text):
    before = [entry for entry in tool_selector.KEYWORD_TOOLS if "sas7bdat" not in entry[0]]
    assert len(before) == len(tool_selector.KEYWORD_TOOLS) - 1
    assert keyword_tools(request_text, tool_selector.KEYWORD_TOOLS) == keyword_tools(request_text, before)
    assert "inspect_file" not in tool_selector.ToolSelector._essential_tools(request_text.lower(), False)
