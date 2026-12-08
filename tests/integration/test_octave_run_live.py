"""
octave_run with the REAL GNU Octave (D109), skipped when no octave-cli is installed or bubblewrap cannot isolate:
an expression, an existing .m script with a helper function in its folder, a .mat round trip, a plot saved as PNG,
a timeout, the network blocked inside the sandbox (a local server on this computer is not reachable), a syntax
error reported, and one call through `carlegid mcp-serve`'s permission path with its structured result.
Octave is looked for in CARLEGID_OCTAVE, on the PATH, then in the conda environment carlegid_octave.
"""

from __future__ import annotations

import asyncio
import http.server
import os
import shutil
import threading
from pathlib import Path

import pytest

from engine.sandbox import core as sb
from engine.tools.code.octave import OctaveRunTool


def _octave() -> str:
    from engine.core.platform.program_paths import conda_env_prefix

    candidates = [os.environ.get("CARLEGID_OCTAVE"), shutil.which("octave-cli")]
    prefix = conda_env_prefix("carlegid_octave")
    if prefix is not None:
        candidates.append(str(prefix / "bin" / "octave-cli"))
    return next((c for c in candidates if c and Path(c).is_file() and os.access(c, os.X_OK)), "")


OCTAVE = _octave()
pytestmark = [pytest.mark.skipif(not OCTAVE, reason="GNU Octave (octave-cli) not installed"),
              pytest.mark.skipif(not sb.bwrap_works(), reason="bubblewrap cannot isolate here")]


@pytest.fixture()
def octave(services):
    services.settings.octave.program = OCTAVE
    services.settings.agent.sandbox = "task"
    return services


def context(services, conversation_id: str = "octave-live"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


def run(services, **arguments):
    return asyncio.run(OctaveRunTool().run(arguments, context(services)))


def test_expression(octave):
    result = run(octave, code="x = 2 + 2\ny = det([1 2; 3 4])")
    assert result.ok, result.output
    assert "x = 4" in result.structured["output"] and "y = -2" in result.structured["output"]
    assert result.structured["version"] and result.structured["exit_code"] == 0


def test_existing_script_with_its_helper_function(octave, tmp_path):
    folder = tmp_path / "matlab_code"
    folder.mkdir()
    (folder / "square_it.m").write_text("function y = square_it(x)\n  y = x .^ 2;\nend\n")
    (folder / "main_model.m").write_text("v = square_it([1 2 3]);\nprintf('sum=%d\\n', sum(v));\n")
    result = run(octave, script=str(folder / "main_model.m"))
    assert result.ok, result.output
    assert "sum=14" in result.structured["output"]
    assert sorted(p.name for p in folder.iterdir()) == ["main_model.m", "square_it.m"]   # nothing written there


def test_mat_round_trip(octave):
    first = run(octave, code="A = magic(4); label = 'carlegid'; save('-v7', 'data.mat', 'A', 'label');")
    assert first.ok, first.output
    made = [Path(f) for f in first.structured["files"]]
    assert [p.name for p in made] == ["data.mat"] and made[0].read_bytes().startswith(b"MATLAB 5.0")
    second = run(octave, inputs=[str(made[0])],
                 code="load data.mat\nprintf('%s %d\\n', label, sum(A(:)));\nB = A'; save('-v7', 'out.mat', 'B');")
    assert second.ok, second.output
    assert "carlegid 136" in second.structured["output"]
    assert [Path(f).name for f in second.structured["files"]] == ["out.mat"]          # the copied input is not new


def test_plot_saved_as_png(octave):
    result = run(octave, code="t = linspace(0, 2*pi, 50); plot(t, sin(t)); title('sine');")
    assert result.ok, result.output
    pngs = [Path(f) for f in result.structured["files"] if f.endswith(".png")]
    assert [p.name for p in pngs] == ["figure_1.png"] and pngs[0].read_bytes()[:4] == b"\x89PNG", result.output
    assert result.files == pngs


def test_timeout(octave):
    result = run(octave, code="while true\n  x = 1;\nend", timeout_s=3)
    assert not result.ok and result.structured["timed_out"] and "stopped after 3 s" in result.output


def test_syntax_error_is_reported(octave):
    result = run(octave, code="x = [1 2 3;\ny = (4")
    assert not result.ok and "syntax error" in result.structured["error"].lower()


def test_network_is_blocked(octave):
    hits = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"reachable")

        def log_message(self, *args):
            return None

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/probe"
        result = run(octave, code=f"try\n  s = urlread('{url}');\n  disp(['NETWORK_OPEN ' s]);\ncatch\n"
                                  "  disp('NETWORK_BLOCKED');\nend", timeout_s=30)
    finally:
        server.shutdown()
        server.server_close()
    assert result.ok, result.output
    assert "NETWORK_BLOCKED" in result.structured["output"] and "NETWORK_OPEN" not in result.structured["output"]
    assert hits == []


def test_through_mcp_serve(octave, tmp_path):
    from engine.integrations import mcp_server

    project = tmp_path / "proj"
    project.mkdir()
    octave.settings.integrations["mcp_serve"] = {"tools": ["octave_run"], "allow_modifying": ["octave_run"]}
    conversation = {**octave.conversations.create_conversation(), "code_folder": str(project)}
    octave.checkpoints.begin(conversation["id"], "mcp")
    asked = []

    async def emit(event):
        if event.type == "permission_request":                  # policy "ask": the MCP client answers the dialog
            asked.append(event)
            asyncio.get_running_loop().call_soon(octave.permissions.resolve, event.data["request_id"], "allow_once")

    result = asyncio.run(mcp_server.run_call(octave, conversation, None, "octave_run", {"code": "z = 6 * 7"}, emit))
    assert asked and result.ok, result.output
    assert "z = 42" in result.structured["output"] and result.structured["ok"] is True


def test_math_cas_runs_the_same_octave(octave):
    from engine.domains.framework import registry
    from engine.domains.science.mathematics import cas

    program, executable, problem = cas.choose("matlab", registry.get("mathematics"), octave.settings)
    assert program is cas.PROGRAMS["octave"] and not problem
    code, output, timed_out = asyncio.run(cas.run_code(context(octave), program, executable, "disp(version())"))
    assert code == 0 and not timed_out and output.strip().splitlines()[-1][:1].isdigit(), output
