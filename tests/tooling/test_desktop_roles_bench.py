"""
DESK-12's acceptance (blocking) on DESK-BENCH's role arm (scripts/bench/desktop_roles_bench.py): the WHOLE frozen
task set (eval/desktop/tasks.json, all 32 tasks, the two web ones on the simulated local page) runs with ONE
compatible model (the brain; every other role rules + that model), and on the CPU with the fake model (CUDA hidden,
the real role client on an in-memory server). Also: with no model at all the role arm reproduces DESK-00's simulated
records byte for byte (the roles changed nothing by default); a fake record never admits a model; a role model that
times out falls back to the rules at once and every task still succeeds.
"""

from __future__ import annotations

import asyncio
import copy
import json

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("bench")

import desktop_bench  # noqa: E402
import desktop_roles_bench as bench  # noqa: E402
from engine.tools.desktop import role_gate, role_models  # noqa: E402

ALL = 32


@pytest.fixture(scope="module")
def tasks() -> list[dict]:
    document, _sha = desktop_bench.load_tasks()
    assert len(document["tasks"]) == ALL
    return document["tasks"]


@pytest.fixture(autouse=True)
def no_fake_left_behind():
    yield
    role_models.TRANSPORTS.clear()


def run(tasks, *argv) -> tuple[list[dict], dict]:
    options = bench.parser().parse_args(["--split", "all", "--allow-final", *argv])
    return asyncio.run(bench.run(options, tasks))


def test_the_whole_task_set_runs_with_one_model(tasks):
    """Blocking: one model plans every task (the brain) and every other role is rules + that model."""
    rows, summary = run(tasks, "--brain", "fake")
    baseline = summary["baseline"]
    assert baseline["tasks"] == ALL and baseline["succeeded"] == ALL, [r["failure"] for r in rows if not r["success"]]
    assert baseline["done_correct"] == ALL and baseline["assignment"] == {}
    assert (baseline["ram_mb"], baseline["vram_mb"], baseline["load_ms"]) == (0.0, 0.0, 0.0)  # no extra model
    planned = {row["task"] for row in rows if row["brain"] == "fake:cpu"}
    assert len(planned) >= 20 and not any(row["skipped"] for row in rows)       # the brain planned them, none skipped
    # the same ONE model may serve every role too: still one model, every task done
    rows, summary = run(tasks, "--brain", "fake", *[f"--assign={role}=fake" for role in ("speech", "decide", "motor",
                                                                                          "verify")])
    arm = summary["arms"]["arm"]
    assert arm["succeeded"] == ALL and arm["done_correct"] == ALL and list(arm["role_calls"]) == ["fake:cpu"]


def test_on_the_cpu_with_the_fake_model(tasks, monkeypatch, tmp_path):
    """Blocking: CUDA hidden, the CLI end to end, the real role client on the fake model's in-memory server."""
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "")
    out = tmp_path / "roles.jsonl"
    assert bench.main(["--split", "all", "--allow-final", "--brain", "fake", "--assign", "decide=fake",
                       "--assign", "verify=fake", "--fake-ms", "40", "--out", str(out)]) == 0
    lines = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    header, summary = lines[0], lines[-1]["summary"]
    assert header["model_kind"] == role_gate.FAKE and header["machine"]["cuda_visible"] == ""
    assert summary["baseline"]["succeeded"] == ALL and summary["arms"]["arm"]["succeeded"] == ALL
    calls = summary["arms"]["arm"]["role_calls"]["fake:cpu"]
    assert calls["calls"] > ALL and calls["fallbacks"] == 0
    # the fake model's 40 ms per answer is waited for: the arm costs the owner time, and no gain is claimed
    assert summary["arms"]["arm"]["wait_total_ms"] > summary["baseline"]["wait_total_ms"]
    assert role_gate.gain(summary["baseline"], summary["arms"]["arm"], role_gate.Limits())[0] is False
    # a fake record never admits a model, whatever it shows
    ok, why = role_gate.admitted("decide", "fake:cpu", role_gate.Limits(), tmp_path)
    assert not ok and "fake-model" in why
    with pytest.raises(SystemExit):
        bench.main(["--split", "all", "--allow-final", "--out", str(out)])       # raw runs are never overwritten


def test_with_no_model_the_role_arm_is_desk00_byte_for_byte(tasks):
    """The default roles (rules, the scripted plan) change nothing: every record of DESK-00's simulated run."""
    done, _desk, _extra = asyncio.run(desktop_bench.run_bench("sim", "all", 2, tasks))
    before = {(task.task_id, task.repeat): json.dumps(task.as_record(), sort_keys=True) for task in done
              if not task.skipped}
    rows, summary = run(tasks, "--repeats", "2")
    after = {}
    for row in rows:
        record = copy.deepcopy(row["record"])
        for action in record["actions"]:
            action["extra"].pop("roles", None)
        after[(row["task"], row["repeat"])] = json.dumps(record, sort_keys=True)
    assert len(before) == 2 * (ALL - 2) and all(after[key] == value for key, value in before.items())
    assert summary["baseline"]["succeeded"] == 2 * ALL                          # and the web tasks run here too


def test_a_role_model_that_times_out_falls_back_and_every_task_succeeds(tasks, monkeypatch):
    import httpx

    async def slow(_request):
        await asyncio.sleep(1.0)
        return httpx.Response(500)

    monkeypatch.setitem(role_models.TRANSPORTS, "slow", httpx.MockTransport(slow))
    rows, summary = run(tasks, "--assign", "decide=fake:slow", "--timeout-s", "0.05")
    arm = summary["arms"]["arm"]
    calls = arm["role_calls"]["fake:slow"]
    assert arm["succeeded"] == ALL and calls["fallbacks"] == calls["calls"] == 3           # then never asked again
    assert arm["cards"] == summary["baseline"]["cards"]                          # the rules decided every step


def test_a_stricter_model_shows_its_cost_and_no_gain(tasks):
    rows, summary = run(tasks, "--assign", "decide=fake", "--fake-answers",
                        json.dumps({"risk": {"risky": True, "why": "always"}}))
    base, arm = summary["baseline"], summary["arms"]["arm"]
    assert arm["succeeded"] == ALL and arm["cards"] > base["cards"]
    ok, why = role_gate.gain(base, arm, role_gate.Limits())
    assert not ok and "more confirmation" in why


def test_a_models_plan_is_checked_before_it_runs():
    assert bench.valid([{"do": "click", "at": "A.search"}, {"do": "type", "text": "x"}]) == ""
    assert "unknown element" in bench.valid([{"do": "click", "at": "C.search"}])
    assert "unknown step" in bench.valid([{"do": "shell", "command": "rm"}])
    assert "incomplete" in bench.valid([{"do": "drag", "from": "A.list#0"}])
    assert bench.valid([]) == "no steps"


STUB = '''#!{python}
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
sys.path.insert(0, {root!r})
from engine.tools.desktop import role_models
from desktop_roles_fake import DEFAULTS
ROLES = {{text: role for role, text in role_models.SYSTEM.items()}}
port = int(sys.argv[sys.argv.index("--port") + 1])
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass
    def reply(self, body):
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
    def do_GET(self):
        self.reply({{"status": "ok"}})
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        answer = DEFAULTS[ROLES[body["messages"][0]["content"]]]
        self.reply({{"choices": [{{"message": {{"content": json.dumps(answer)}}}}]}})
HTTPServer(("127.0.0.1", port), Handler).serve_forever()
'''


def test_a_started_cpu_server_is_measured_and_stopped(tasks, tmp_path):
    """--gguf: the bench starts the server (here a stand-in, no model), measures its load time, RAM and VRAM, stops
    it; the record is a real one, and the gate judges it on those costs."""
    import socket
    import sys

    from tests.support.script_folders import SCRIPTS_DIR

    stub = tmp_path / "llama-server"
    stub.write_text(STUB.format(python=sys.executable, root=str(SCRIPTS_DIR.parent)).replace(
        "from desktop_roles_fake", f"sys.path.insert(0, {str(SCRIPTS_DIR / 'bench')!r})\nfrom desktop_roles_fake"))
    stub.chmod(0o755)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    gguf = tmp_path / "tiny.gguf"
    gguf.write_bytes(b"GGUF")
    out = tmp_path / "records" / "run.jsonl"
    assert bench.main(["--split", "dev", "--gguf", str(gguf), "--llama-server", str(stub), "--port", str(port),
                       "--assign", "verify=gguf", "--out", str(out)]) == 0
    lines = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    header, arm = lines[0], lines[-1]["summary"]["arms"]["arm"]
    assert header["model_kind"] == role_gate.REAL and arm["assignment"] == {"verify": f"llamacpp:http://127.0.0.1:"
                                                                                      f"{port}#tiny"}
    assert arm["ram_mb"] > 0 and arm["vram_mb"] == 0 and arm["load_ms"] > 0 and arm["succeeded"] == arm["tasks"]
    with pytest.raises(ConnectionRefusedError):                                  # stopped: nobody answers there
        socket.create_connection(("127.0.0.1", port), timeout=2).close()
    ok, why = role_gate.admitted("verify", arm["assignment"]["verify"], role_gate.Limits(), out.parent)
    assert not ok and "no gain over the rules" in why
