"""A moved module's old name (engine/core/moved_module.py): the same object, also for a thread that asks for it while
another one is loading it."""

import importlib
import subprocess
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PROGRAM_ENTRIES = {"engine/main.py", "engine/launch.py"}       # run as programs, imported by one thread only


def test_the_old_name_is_the_same_module():
    from engine.llm.catalogue import model_profile

    assert importlib.import_module("engine.coding.assist.model_profile") is model_profile


def test_two_threads_importing_the_old_name_both_get_its_names(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(tmp_path))
    (tmp_path / "moved_new_home.py").write_text(
        "import threading\nLOADING, GO_ON = threading.Event(), threading.Event()\n", encoding="utf-8")
    (tmp_path / "moved_old_home.py").write_text(
        "import moved_new_home as _moved\nfrom engine.core import moved_module\n"
        "_moved.LOADING.set()\n_moved.GO_ON.wait(20)\n_moved.VALUE = 7\nmoved_module.stands_for(__name__, _moved)\n",
        encoding="utf-8")
    new_home = importlib.import_module("moved_new_home")
    held, results = threading.Event(), []

    def load():
        importlib.import_module("moved_old_home")

    def ask():
        old = sys.modules["moved_old_home"]              # the object an import that is waiting already holds
        held.set()
        first.join(20)
        results.append(getattr(old, "VALUE", None))
        from moved_old_home import VALUE
        results.append(VALUE)

    first, second = threading.Thread(target=load), threading.Thread(target=ask)
    first.start()
    assert new_home.LOADING.wait(20)
    second.start()
    assert held.wait(20)
    new_home.GO_ON.set()
    second.join(20)
    try:
        assert results == [7, 7]
        assert sys.modules["moved_old_home"] is new_home
    finally:
        for name in ("moved_old_home", "moved_new_home"):
            sys.modules.pop(name, None)


def test_every_moved_module_uses_it():
    listed = subprocess.run(["git", "grep", "-l", "-E", r"^\s*sys\.modules\[__name__\] = ", "--", "engine"], cwd=ROOT,
                            capture_output=True, text=True, encoding="utf-8").stdout.split()
    assert set(listed) <= PROGRAM_ENTRIES, "use engine.core.moved_module.stands_for"
