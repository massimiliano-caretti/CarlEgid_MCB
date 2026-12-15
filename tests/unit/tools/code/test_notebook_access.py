"""
What the owner opens to a CodiCEBook's kernel, at the sandbox (engine/tools/code/notebook_sandbox.py), with a REAL
ipykernel of the agent's environment on the CPU: the network is closed by default and open only when the access says
so; a folder opened read-only can be read and never written, deleted, renamed or escaped from, its hidden entries and
secret-looking names masked; without bubblewrap a read-only folder refuses the start. Every kernel is stopped.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import socket
from pathlib import Path

import pytest

from engine.tools.code import notebook_kernel as nk
from engine.tools.code import notebook_sandbox as ns
from tests.unit.tools.code.test_notebook_kernel import AGENT_PYTHON, _settings, _until_done

needs_kernel = pytest.mark.skipif(not AGENT_PYTHON.exists() or not shutil.which("bwrap"),
                                  reason="the agent's environment (ipykernel) or bubblewrap is not on this computer")
LIMITS = nk.KernelLimits(memory_mb=1536, cell_s=0, idle_s=60, budget=1)


def test_the_secret_names_are_the_file_tools_own():
    from engine.tools.files.files import SENSITIVE_NAME_PATTERN
    assert ns.SECRET_NAME.pattern == SENSITIVE_NAME_PATTERN.pattern and ns.SECRET_NAME.flags == SENSITIVE_NAME_PATTERN.flags


def test_the_masks_cover_hidden_entries_and_secret_names_and_do_not_enter_them(tmp_path):
    data = _data(tmp_path)
    found = sorted(path.relative_to(data).as_posix() for path in ns.masks_of(data))
    assert found == [".env", ".git", "nested/api_token.txt", "nested/id_rsa"]
    monkey = ns.MAX_SCANNED
    try:
        ns.MAX_SCANNED = 3
        assert ns.masks_of(data) is None                                 # too large to check: refused, not guessed
    finally:
        ns.MAX_SCANNED = monkey


def test_a_read_only_folder_without_bubblewrap_refuses_the_start(isolated_settings, tmp_path):
    settings = _settings(isolated_settings)
    settings.agent.sandbox = "off"
    services = type("Services", (), {"settings": settings})()
    plan = ns.sandbox_plan(services, tmp_path / "nb", LIMITS, None, "", ns.KernelAccess(folder=_data(tmp_path)))
    assert "needs bubblewrap" in plan.refusal
    assert not ns.sandbox_plan(services, tmp_path / "nb", LIMITS, None, "", ns.KernelAccess()).refusal


def _data(root: Path) -> Path:
    data = root / "samples"
    (data / "nested").mkdir(parents=True, exist_ok=True)
    (data / "counts.csv").write_text("day,count\n0,100\n3,800\n")
    (data / ".env").write_text("TOKEN=must-stay-hidden")
    (data / ".git").mkdir(exist_ok=True)
    (data / ".git" / "config").write_text("[remote] url = secret")
    (data / "nested" / "api_token.txt").write_text("must-stay-hidden")
    (data / "nested" / "id_rsa").write_text("must-stay-hidden")
    (data / "nested" / "table.txt").write_text("kept")
    outside = root / "outside.txt"
    outside.write_text("outside the folder")
    if not (data / "link.txt").is_symlink():
        os.symlink(outside, data / "link.txt")
    return data


async def _run(kernel, code: str, after: int) -> tuple[dict, int]:
    run = await kernel.execute("c", code)
    events, after = await _until_done(kernel, run.run_id, after)
    printed = "".join(event["text"] for event in events if event["kind"] == "stream" and event["name"] == "stdout")
    errors = [event["output"] for event in events if event["kind"] == "output" and event["output"].get("ename")]
    assert not errors, errors[0]["ename"] + ": " + errors[0]["evalue"]
    return json.loads(printed), after


PROBE_FOLDER = """
import json, os, pathlib
root = pathlib.Path({data!r})
found = {{"read": (root / "counts.csv").read_text(), "listed": sorted(os.listdir(root)),
          "git": sorted(os.listdir(root / ".git")), "kept": (root / "nested" / "table.txt").read_text()}}
def attempt(name, act, read=False):
    try:
        value = act()
        found[name] = value if read else "done"
    except OSError as error:
        found[name] = type(error).__name__
attempt("env", lambda: (root / ".env").read_text(), True)
attempt("token", lambda: (root / "nested" / "api_token.txt").read_text(), True)
attempt("write", lambda: (root / "counts.csv").write_text("changed"))
attempt("create", lambda: (root / "new.txt").write_text("x"))
attempt("delete", lambda: (root / "counts.csv").unlink())
attempt("rename", lambda: (root / "counts.csv").rename(root / "moved.csv"))
attempt("mkdir", lambda: (root / "made").mkdir())
attempt("rmtree", lambda: __import__("shutil").rmtree(root / "nested"))
attempt("escape", lambda: (root / ".." / "escaped.txt").write_text("x"))
attempt("link", lambda: (root / "link.txt").read_text())
attempt("own", lambda: pathlib.Path("result.csv").write_text("written in its own folder"))
print(json.dumps(found))
"""


@needs_kernel
def test_a_read_only_folder_is_read_and_never_changed_nor_escaped(isolated_settings, tmp_path):
    settings = _settings(isolated_settings)
    data, folder = _data(tmp_path), tmp_path / "codicebook" / "r1"
    services = type("Services", (), {"settings": settings})()
    access = ns.KernelAccess(folder=data)

    async def scenario():
        host = nk.KernelHost()
        try:
            kernel = await host.open("r1", owner=None, title="R", python=AGENT_PYTHON, folder=folder, limits=LIMITS,
                                     plan_factory=lambda: nk.sandbox_plan(services, folder, LIMITS, None, "", access),
                                     access=access)
            found, _ = await _run(kernel, PROBE_FOLDER.format(data=str(data)), 0)
            return found, kernel.describe()
        finally:
            await host.shutdown_all()

    found, described = asyncio.run(scenario())
    assert described["ro_folder"] == str(data) and described["network"] == "off"
    assert found["read"].startswith("day,count") and found["kept"] == "kept"
    assert ".env" in found["listed"] and found["git"] == []                # masked: listed, never readable
    assert "must-stay-hidden" not in (found["env"] + found["token"]) and found["env"] in ("", "PermissionError")
    for act in ("write", "create", "delete", "rename", "mkdir", "rmtree", "link"):    # escape: the host is checked
        assert found[act] != "done", act
    assert found["own"] == "done" and (folder / "result.csv").exists()
    assert (data / "counts.csv").read_text().startswith("day,count") and not (data / "new.txt").exists()
    assert (data / "nested" / "api_token.txt").exists() and not (tmp_path / "escaped.txt").exists()


PROBE_NETWORK = """
import json, socket
try:
    socket.create_connection(("127.0.0.1", {port}), timeout=2).close(); reached = True
except OSError:
    reached = False
print(json.dumps({{"reached": reached, "nets": sorted(l.split(":")[0].strip() for l in open("/proc/net/dev").read().splitlines()[2:])}}))
"""


@needs_kernel
def test_the_network_is_closed_by_default_and_open_only_with_the_access(isolated_settings, tmp_path):
    settings = _settings(isolated_settings)
    services = type("Services", (), {"settings": settings})()
    listener = socket.create_server(("127.0.0.1", 0))
    port = listener.getsockname()[1]

    async def one(key: str, access: ns.KernelAccess | None):
        host, folder = nk.KernelHost(), tmp_path / key
        try:
            kernel = await host.open(key, owner=None, title=key, python=AGENT_PYTHON, folder=folder, limits=LIMITS,
                                     plan_factory=lambda: nk.sandbox_plan(services, folder, LIMITS, None, "", access),
                                     access=access)
            found, _ = await _run(kernel, PROBE_NETWORK.format(port=port), 0)
            return found, kernel.plan
        finally:
            await host.shutdown_all()

    try:
        closed, closed_plan = asyncio.run(one("n1", None))
        opened, opened_plan = asyncio.run(one("n2", ns.KernelAccess(network=True)))
    finally:
        listener.close()
    assert closed_plan.network is False and closed["reached"] is False and closed["nets"] == ["lo"]
    assert opened_plan.network is True and opened_plan.network_reason == ns.NETWORK_REASON
    assert opened["reached"] is True and len(opened["nets"]) > 1
    assert closed_plan.purpose == opened_plan.purpose == "script"            # python_session's plan otherwise
