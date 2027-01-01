"""The scripted model that makes no mistake (scripts/bench/perfect_model.py): its calls really give the solution."""

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts" / "bench")]

import perfect_model as pm                                                                     # noqa: E402

BEFORE = "a = 1\nb = 2\n\n\ndef f():\n    return 1\n\n\ndef g():\n    return 1\n"
AFTER = "a = 1\nb = 3\n\n\ndef f():\n    return 1\n\n\ndef g():\n    return 2\n"


@pytest.fixture
def task(tmp_path):
    files = {"project/app/main.py": BEFORE, "project/old.py": "x = 1\n", "project/same.py": "s = 1\n",
             "solution/app/main.py": AFTER, "solution/new/it's.py": "n = '${x} $$'", "solution/same.py": "s = 1\n",
             "solution/.deleted": "old.py\n"}
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    return SimpleNamespace(path=tmp_path, spec={"visible": {"command": "pytest"}}), tmp_path / "project"


def _calls(steps):
    return [(step["message"]["tool_calls"][0]["function"]["name"], step["message"]["tool_calls"][0]["function"]["arguments"])
            for step in steps]


def test_edits_give_the_solution_and_each_names_one_place():
    text = BEFORE
    for old, new in pm.unique_edits(BEFORE, AFTER):
        assert text.count(old) == 1
        text = text.replace(old, new)
    assert text == AFTER


@pytest.mark.parametrize("way", list(pm.WAYS))
def test_every_way_ends_with_the_files_of_the_solution(task, way):
    steps, final = pm.solution_steps(*task, way)
    calls = _calls(steps)
    assert final == {"app/main.py": AFTER, "new/it's.py": "n = '${x} $$'", "old.py": None}
    assert ("run_tests" in [name for name, _ in calls]) is (way not in ("untested", "shell"))
    project = task[1]
    for name, arguments in calls:
        path = project / arguments.get("path", "")
        if name == "write_file":
            path.parent.mkdir(exist_ok=True)
            path.write_text(arguments["content"])
        elif name in ("edit_file", "multi_edit"):
            for edit in arguments.get("edits", [arguments]):
                path.write_text(path.read_text().replace(edit["old_text"], edit["new_text"], 1))
        elif name == "apply_patch":
            subprocess.run(["git", "apply", "-"], cwd=project, input=arguments["patch"], text=True, check=True)
        elif name == "run_shell" and "END_OF_FILE" in arguments["command"]:
            subprocess.run(["/bin/bash", "-c", arguments["command"]], cwd=project, check=True)
    for name, text in final.items():
        assert text is None or (project / name).read_text() == text, name
    json.dumps(steps)


def test_the_held_out_tasks_cannot_be_asked_for():
    with pytest.raises(SystemExit):
        pm.main(["--suite", "code_unseen16"])
