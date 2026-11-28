"""
Fresh installation (the external review the owner accepted, 2026-11-21: "make it work well on installations and
projects different from the developer's").

The export tree (only the files scripts/dev/sync_export.py exports) is copied into a folder whose path has spaces
and non-ASCII characters, and started as a new user would start it: the versioned config/settings.yaml only (Ollama's
address aside: a fake Ollama with the default chat and embedding models), no settings.local.yaml, an empty data
folder, a new HOME, no persons, no ZIM, offline. Each phase is a new process of driver.py on the same data folder:

  first    sign-up of the first account (the owner), a chat turn, a coding turn in a small
           project (edit + run its tests through the model's tool calls), a document turn (a folder indexed, then
           searched), a chat with CarlEgid, the chats' files at the latest schema step, a
           backup, a later chat
  crash    a turn whose model hangs after a tool call, killed with SIGKILL (as a power cut)
  recover  a new start: sign-in, the cut turn listed as interrupted and resumed, the backup restored

storage.chat_spaces stays off: with no persons every chat of the Entity is in the main file, and the chat spaces need
a separate conversations file to route to (engine/storage/chat_spaces.py, `enabled`). About a minute in all; `-m "not fresh_install"` (or
CARLEGID_TESTS_FRESH_INSTALL=0) leaves it out.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from tests.integration.fresh_install.export_tree import copy_export

ROOT = Path(__file__).resolve().parents[3]
DRIVER = Path(__file__).with_name("driver.py")
PHASE_TIMEOUT_S = 150
CALC = "def add(a, b):\n    return a - b\n"
TEST_CALC = "from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n"
NOTE = ("# Giardino\n\nThe garden pump needs a new seal every 18 months; the spare seal is in the shed.\n"
        "Code word of the note: AZALEA-7.\n")

pytestmark = [
    pytest.mark.fresh_install,
    pytest.mark.skipif(sys.platform != "linux", reason="the Linux paths of a new installation"),
    pytest.mark.skipif(os.environ.get("CARLEGID_TESTS_FRESH_INSTALL") == "0", reason="CARLEGID_TESTS_FRESH_INSTALL=0"),
]


def _scenario(base: Path, chat_spaces: bool) -> Path:
    """The copied export tree, a new HOME, a small project, a documents folder; returns the state file."""
    root = base / "CarlEgid copia è"
    copy_export(ROOT, root)
    project, documents, home = base / "progetto di prova ü", base / "Documenti à é", base / "casa nuova ñ"
    for folder in (project, documents, home):
        folder.mkdir(parents=True)
    (project / "calc.py").write_text(CALC, encoding="utf-8")
    (project / "test_calc.py").write_text(TEST_CALC, encoding="utf-8")
    (documents / "nota sulla pompa è.md").write_text(NOTE, encoding="utf-8")
    state = base / "state.json"
    state.write_text(json.dumps({"root": str(root), "settings_dir": str(base / "impostazioni ò"), "home": str(home),
                                 "project": str(project), "documents": str(documents), "chat_spaces": chat_spaces},
                                ensure_ascii=False), encoding="utf-8")
    return state


def _environment(home: str) -> dict:
    """A new user's shell: the engine's Python first on the PATH (as the launcher), nothing of this machine's CarlEgid."""
    return {"PATH": f"{Path(sys.executable).parent}{os.pathsep}/usr/bin{os.pathsep}/bin", "HOME": home,
            "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"}


def _run(phase: str, state: Path, environment: dict) -> dict:
    done = subprocess.run([sys.executable, "-I", str(DRIVER), phase, str(state)], env=environment, cwd=state.parent,
                          capture_output=True, text=True, timeout=PHASE_TIMEOUT_S, stdin=subprocess.DEVNULL)
    result = json.loads(state.read_text(encoding="utf-8")).get("phases", {}).get(phase)
    if result is None or done.returncode != 0:
        return {"failures": [f"{phase}: exit {done.returncode}\n{done.stderr[-4000:]}"]}
    return result


def _crash(state: Path, environment: dict) -> dict:
    """The hanging turn's process, killed with SIGKILL once its model call hangs."""
    child = subprocess.Popen([sys.executable, "-I", str(DRIVER), "crash", str(state)], env=environment,
                             cwd=state.parent, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             stdin=subprocess.DEVNULL)
    seen: list[str] = []
    hung = threading.Event()

    def read() -> None:
        for line in child.stdout:
            seen.append(line)
            if line.strip() == "HUNG":
                hung.set()
        hung.set()                                       # the process ended (or closed its output) without hanging
    threading.Thread(target=read, daemon=True).start()
    try:
        if not hung.wait(PHASE_TIMEOUT_S) or "HUNG\n" not in seen or child.poll() is not None:
            child.kill()
            return {"failures": [f"crash: the turn never reached the hanging model call (exit {child.poll()})\n"
                                 f"{''.join(seen)[-2000:]}\n{child.stderr.read()[-4000:]}"]}
        os.kill(child.pid, signal.SIGKILL)               # no clean-up code runs: a power cut
        child.wait(30)
        return {"failures": []}
    finally:
        if child.poll() is None:
            child.kill()


def _install(base: Path, chat_spaces: bool) -> dict:
    state = _scenario(base, chat_spaces)
    environment = _environment(json.loads(state.read_text(encoding="utf-8"))["home"])
    results = {"first": _run("first", state, environment)}
    results["crash"] = _crash(state, environment)
    results["recover"] = _run("recover", state, environment)
    return results


@pytest.fixture(scope="module")
def installations(tmp_path_factory) -> dict:
    bases = {spaces: tmp_path_factory.mktemp("fresh") / f"Installazione {'spazi' if spaces else 'semplice'} àèì 日本"
             for spaces in (False,)}
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {spaces: pool.submit(_install, base, spaces) for spaces, base in bases.items()}
        return {spaces: future.result() for spaces, future in futures.items()}


def _failures(result: dict) -> str:
    return "\n\n".join(result.get("failures") or [])


@pytest.mark.parametrize("chat_spaces", [False], ids=["chat_spaces_off"])
@pytest.mark.parametrize("phase", ["first", "crash", "recover"])
def test_a_fresh_installation_works(installations, chat_spaces, phase):
    result = installations[chat_spaces][phase]
    assert not result.get("failures"), _failures(result)
