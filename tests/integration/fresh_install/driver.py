"""
The child process of the fresh-installation check (tests/integration/fresh_install/test_fresh_install.py).

    python -I driver.py <phase> <state.json>

It runs from a COPY of the export tree (state["root"]: only the files scripts/dev/sync_export.py exports, in a folder
with spaces and non-ASCII characters), with the copied config/settings.yaml (only Ollama's address changed: a fake
Ollama of this process), a new HOME, no settings.local.yaml, no data, no optional program, and offline (fresh_guard).
Phases, each a new process on the same data folder:

    first     the engine starts on nothing; the first account signs up; a chat turn, a coding
              turn in a small project (edit + run the tests by the model's tool calls), a document turn (the folder
              indexed, search_documents), a chat with CarlEgid, a backup, a later chat
    crash     a turn whose model hangs after a tool call: the process prints HUNG and is killed (SIGKILL)
    recover   the engine starts again: the account signs in, the cut turn is listed as interrupted and resumes; the
              backup is restored (the later chat gone, the earlier ones back)

The phase's report goes into state["phases"][phase] (failures, notes, timings, what the guard refused).
"""

from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))                        # the fakes of this folder (no engine module lives here)

import fresh_guard  # noqa: E402
from fresh_fake_ollama import FakeOllama  # noqa: E402
from fresh_session import Browser, Report, write_settings  # noqa: E402
import fresh_steps as steps  # noqa: E402


def _start(state: dict, scripts: dict):
    root = Path(state["root"])
    sys.path.insert(0, str(root))                    # the copied tree, never the checkout
    os.chdir(root)
    fake = FakeOllama(steps.CHAT_MODEL, steps.EMBEDDING_MODEL, scripts)
    url = fake.start()
    config = write_settings(root, Path(state["settings_dir"]), url, bool(state["chat_spaces"]))
    os.environ["CARLEGID_CONFIG"] = str(config)
    return fake


def run(phase: str, state_file: Path) -> int:
    state = json.loads(state_file.read_text(encoding="utf-8"))
    fresh_guard.install()
    report = Report(phase)
    fake = _start(state, steps.SCRIPTS[phase])
    from fastapi.testclient import TestClient
    import engine

    report.check(str(Path(engine.__file__).resolve()).startswith(str(Path(state["root"]).resolve())),
                 "the engine was imported from outside the copied export tree", engine.__file__)
    from engine.app.main import create_app

    if phase == "crash":
        def hung() -> None:
            fake.hung.wait()
            print("HUNG", flush=True)
        threading.Thread(target=hung, daemon=True).start()
    try:
        with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
            browser = Browser(client)
            getattr(steps, f"phase_{phase}")(browser, state, report)
    except Exception as exc:                          # the start or the stop itself
        import traceback
        report.failures.append(f"engine start/stop: {type(exc).__name__}: {exc}\n{traceback.format_exc()[-3000:]}")
    finally:
        fake.stop()
    result = report.as_dict()
    result["refused_network"] = sorted(set(fresh_guard.ATTEMPTS))
    result["model_requests"] = fake.requests[-80:]
    state = json.loads(state_file.read_text(encoding="utf-8"))   # a phase may have added ids
    state.setdefault("phases", {})[phase] = result
    state.update(getattr(report, "shared", {}))
    state_file.write_text(json.dumps(state, indent=1, ensure_ascii=False), encoding="utf-8")
    print("PHASE-DONE", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1], Path(sys.argv[2])))
