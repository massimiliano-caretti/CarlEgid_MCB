"""
The run_python destructive guard fails closed on computed targets: a delete or an overwrite whose path is known only
while the script runs (a parameter, a loop variable, a name assigned twice, an f-string or join of such values, the
result of another call) asks the explicit confirmation instead of passing. Values known before the script runs
(literals, names assigned once, f-strings / os.path.join / Path / `/` of known parts, the folders the script creates
in the temp folder) are judged by the real path exactly like literals (engine/security/guards/destructive_rules.py,
destructive_eval.py).
"""

from __future__ import annotations

import dataclasses
import tempfile

import pytest

from engine.security.guards.destructive_guard import GuardEnv, approved_of, assess_python


@pytest.fixture()
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    project = home / "proj"
    workspace = tmp_path / "data" / "workspace" / "chat"
    for folder in (project / "src", workspace / "scratch"):
        folder.mkdir(parents=True)
    (project / "notes.txt").write_text("my notes")
    (project / "data.csv").write_text("a,b\n1,2\n")
    (workspace / "scratch" / "x.txt").write_text("x")
    monkeypatch.setenv("HOME", str(home))
    (tmp_path / "systemp").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "systemp"))
    return GuardEnv(cwd=project.resolve(), workspace=workspace.resolve(), project_root=project.resolve(),
                    variables={"CARLEGID_SCRATCH": str(workspace.resolve() / "scratch")})


def kinds(code: str, env: GuardEnv) -> list[str]:
    return [finding.kind for finding in assess_python(code, env).blocking]


COMPUTED_DELETES = [
    "import os\ndef clean(path):\n    os.remove(path)\n",
    "import os, sys\nos.remove(sys.argv[1])\n",
    "import os\nfor name in os.listdir('.'):\n    os.remove(name)\n",
    "import os\np = 'a'\np = input()\nos.remove(p)\n",                       # assigned twice
    "import os\nbase = input()\nos.remove(os.path.join(base, 'x.txt'))\n",
    "import os\nbase = input()\nos.unlink(f'{base}/x.txt')\n",
    "import shutil\nshutil.rmtree(get_folder())\n",
    "from pathlib import Path\nfor p in Path('.').glob('*.csv'):\n    p.unlink()\n",
    "from pathlib import Path\nPath(input()).unlink(missing_ok=True)\n",
    "import os\nos.rmdir(self_dir)\n",
    "from send2trash import send2trash\nsend2trash(paths[0])\n",
    "import subprocess\ntarget = input()\nsubprocess.run(['rm', '-f', target])\n",
]


@pytest.mark.parametrize("code", COMPUTED_DELETES)
def test_computed_delete_targets_ask(code, env):
    assert kinds(code, env) == ["delete"], code


@pytest.mark.parametrize("code", COMPUTED_DELETES[:3])
def test_computed_targets_ask_also_without_the_deletion_guard(code, env):
    assert kinds(code, dataclasses.replace(env, deletion_guard=False)) == ["delete"]


@pytest.mark.parametrize("code", [
    "import os\nos.rename('notes.txt', input())\n",                          # destination computed
    "import os\nos.replace(make_name(), 'notes.txt')\n",                      # source computed, replaces a user file
    "import shutil\nshutil.move(src, 'src')\n",                               # into a folder: replaced file unknown
    "from pathlib import Path\nPath('notes.txt').rename(new_name)\n",
    "import shutil, tempfile\nshutil.move(src, tempfile.gettempdir() + '/junk')\n",   # moved away: deleted later
])
def test_computed_overwrite_targets_ask(code, env):
    assert kinds(code, env) in (["write"], ["truncate"], ["delete"]), code
    assert assess_python(code, env).requires_confirmation


@pytest.mark.parametrize("code", [
    "import os\nname = 'scratch.tmp'\nos.remove(name)\n",                     # resolved, nothing there to lose
    "import os\nd = 'out'\nos.remove(f'{d}/x.txt')\n",
    "import os\nos.remove(os.path.join('build', 'missing.o'))\n",
    "from pathlib import Path\n(Path('build') / 'missing.o').unlink()\n",
    "import shutil, tempfile\nd = tempfile.mkdtemp()\nshutil.rmtree(d)\n",   # the script's own temp folder
    "import shutil, tempfile\nwith tempfile.TemporaryDirectory() as d:\n    shutil.rmtree(d + '/sub')\n",
    "import os, tempfile\nfd, path = tempfile.mkstemp()\nos.close(fd)\nos.remove(path)\n",
    "import os, tempfile\nf = tempfile.NamedTemporaryFile(delete=False)\nos.unlink(f.name)\n",
    "import os\nos.rename('a_missing.txt', 'b_new.txt')\n",                  # moves onto nothing
    "text = 'a-b'\nprint(text.replace('-', '+'))\n",                           # str.replace is not a file move
    "import pandas as pd\ndf = pd.DataFrame()\ndf = df.rename(columns={'a': 'b'})\n",
    "data = {'x': 1}\nvalue = data.get('x')\n",
])
def test_known_or_harmless_targets_do_not_ask(code, env):
    assert kinds(code, env) == [], code


def test_resolved_values_are_judged_like_literals(env):
    # A name assigned once to a user's file: judged exactly like the literal (with the deletion guard: asked)
    literal = kinds("import os\nos.remove('notes.txt')\n", env)
    assert literal == ["delete"]
    assert kinds("import os\nname = 'notes.txt'\nos.remove(name)\n", env) == literal
    assert kinds("from pathlib import Path\np = Path('.') / 'notes.txt'\np.unlink()\n", env) == literal
    assert kinds("import os\nos.remove(os.path.join(os.getcwd(), 'notes.txt'))\n", env) == literal
    # ... and CarlEgid's own scratch files stay free
    scratch = env.variables["CARLEGID_SCRATCH"]
    assert kinds(f"import os\nbase = {scratch!r}\nos.remove(base + '/x.txt')\n", env) == []


def test_a_move_of_user_files_into_the_scripts_temp_folder_is_still_asked(env):
    code = "import shutil, tempfile\nd = tempfile.mkdtemp()\nshutil.move('notes.txt', d)\n"
    assert kinds(code, env) == ["delete"]


def test_an_unknown_delete_confirmation_approves_any_delete(env):
    """A computed target cannot be listed: the confirmation hands the deletion snapshot an 'everything' approval."""
    assessment = assess_python("import os\nos.remove(input())\n", env)
    assert approved_of(assessment).everything


def test_the_preview_shows_the_script_call(env):
    finding = assess_python("import shutil\nshutil.rmtree(target_dir)\n", env).blocking[0]
    assert "shutil.rmtree(target_dir)" in finding.title


def test_deeply_nested_code_is_asked_not_crashed(env):
    code = "x = " + "(" * 400 + "1" + ")" * 400 + "\n"
    assessment = assess_python(code, env)          # either analysed or asked: never an exception
    assert isinstance(assessment.requires_confirmation, bool)


TEMP = "import os, tempfile\nwith tempfile.NamedTemporaryFile('w', delete=False) as f:\n    f.write('x')\n    temp_path = f.name\n"


@pytest.mark.parametrize("code", [
    TEMP + "with open(temp_path) as f:\n    print(f.read())\nos.unlink(temp_path)\n",       # 2026-12-28: refused 5 times
    TEMP + "with open(temp_path) as f:\n    print(f.read())\nos.unlink(f.name)\n",
    TEMP + "with tempfile.NamedTemporaryFile('w', delete=False) as f:\n    pass\nos.unlink(f.name)\n",
])
def test_the_scripts_own_temp_file_reopened_under_the_same_name_is_not_asked(code, env):
    assert kinds(code, env) == [], code


@pytest.mark.parametrize("code", [
    TEMP + "with open('notes.txt') as f:\n    pass\nos.unlink(f.name)\n",                     # a user's file, same name
    TEMP + "with open('notes.txt') as f:\n    pass\nos.unlink(temp_path)\n",
    TEMP + "with open(input()) as f:\n    pass\nos.unlink(f.name)\n",
    TEMP + "for f in handles:\n    os.unlink(f.name)\n",
    TEMP + "def clean(f):\n    os.unlink(f.name)\nclean(open('notes.txt'))\n",
    TEMP + "temp_path = 'notes.txt'\nwith open(temp_path) as f:\n    pass\nos.unlink(temp_path)\n",
    TEMP + "def open(p):\n    return Other()\nwith open(temp_path) as f:\n    os.unlink(f.name)\n",
    TEMP + "from mine import open\nwith open(temp_path) as f:\n    os.unlink(f.name)\n",
    "import os\nwith open(p) as f:\n    p = f.name\nwith open(p) as f:\n    os.unlink(f.name)\n",      # no temp file at all
])
def test_a_reused_handle_that_may_be_another_file_is_still_asked(code, env):
    assert kinds(code, env) == ["delete"], code
