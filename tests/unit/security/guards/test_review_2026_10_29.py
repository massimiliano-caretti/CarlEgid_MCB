"""
Security review 2026-10-29: the deletion snapshot never restores through a symbolic link planted by the run, computed
command strings in run_python are asked, notebook cells are analysed one by one (shell lines and %%bash cells
included), bash's $((...)) and unquoted here-documents run their substitutions, bundled sudo flags / printf | sh /
coproc NAME are read like bash, kill / killall targets known only at run time are asked, the "run unprotected"
acceptances are evicted oldest first, a confidential mark after a restart keeps the stored ones, and git runs
without the repository's own hooks.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.security.guards import deletion_net as dn
from engine.security.guards.destructive_eval import processes
from engine.security.guards.destructive_guard import GuardEnv, assess_candidates, assess_shell
from engine.security.guards.destructive_notebook import notebook_candidates, notebook_parts
from engine.security.guards.destructive_python import python_candidates
from engine.security.shell.shell_parse import parse_shell
from engine.security.shell.shell_unwrap import DYNAMIC, split_command


@pytest.fixture()
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    project = home / "proj"
    (project / "src").mkdir(parents=True)
    (project / "src" / "a.py").write_text("A = 1\n")
    monkeypatch.setenv("HOME", str(home))
    return GuardEnv(cwd=project.resolve(), workspace=(tmp_path / "ws").resolve(), project_root=project.resolve())


# 1. deletion_net: a folder replaced by a symbolic link is not restored through it --------------------------------

def test_settle_never_restores_through_a_symlink_planted_by_the_run(tmp_path):
    root = Path(os.path.realpath(tmp_path))
    project, outside, store = root / "proj", root / "fake_ssh", root / "store"
    (project / "x" / "deep").mkdir(parents=True)
    (project / "x" / "key").write_text("K")
    (project / "x" / "deep" / "more").write_text("M")
    outside.mkdir()
    store.mkdir()
    snapshot = dn.take_snapshot([project], store)
    shutil.rmtree(project / "x")
    os.symlink(outside, project / "x")                     # rm -rf proj/x && ln -s ~/.ssh proj/x
    outcome = dn.settle(snapshot)
    assert os.listdir(outside) == []                       # nothing written through the link
    assert any(str(project / "x" / "key") in line and "symbolic link" in line for line in outcome.failed)


def test_settle_still_restores_a_deleted_root_and_its_files(tmp_path):
    root = Path(os.path.realpath(tmp_path))
    project, store = root / "proj", root / "store"
    (project / "sub").mkdir(parents=True)
    (project / "sub" / "f").write_text("F")
    store.mkdir()
    snapshot = dn.take_snapshot([project], store)
    shutil.rmtree(project)
    outcome = dn.settle(snapshot)
    assert (project / "sub" / "f").read_text() == "F" and not outcome.failed


# 2. run_python: a command string computed while the script runs is asked ------------------------------------------

@pytest.mark.parametrize("code", [
    "import os\nos.system('rm -rf ' + input())\n",
    "import subprocess\nsubprocess.run(' '.join(['rm', '-rf', 'x']), shell=True)\n",
    "import subprocess\nsubprocess.run('rm -rf x'.split())\n",
])
def test_computed_command_strings_are_unknown(code):
    assert [c.kind for c in python_candidates(code)] == ["unknown"]


def test_argv_list_bound_to_a_name_is_still_read():
    code = "import subprocess\ncmd = ['rm', '-rf', '/data/x']\nsubprocess.run(cmd)\n"
    assert [c.invocation.argv for c in python_candidates(code)] == [["rm", "-rf", "/data/x"]]
    assert python_candidates("import subprocess\ncmd = ['ls', '-l']\nsubprocess.run(cmd)\n") == []


# 3. notebooks: per cell, shell lines and shell cells analysed ----------------------------------------------------

def test_a_bash_cell_does_not_hide_a_python_delete():
    found = notebook_candidates(["%%bash\necho hi\n", "import shutil\nshutil.rmtree('/home/u/data')\n"])
    assert [c.invocation.argv for c in found] == [["rm", "-r", "/home/u/data"]]


@pytest.mark.parametrize("cell, argv", [
    ("%%bash\nrm -rf /home/u/a\n", ["rm", "-rf", "/home/u/a"]),
    ("%%script bash\nrm -rf /home/u/a\n", ["rm", "-rf", "/home/u/a"]),
    ("!rm -rf /home/u/a", ["rm", "-rf", "/home/u/a"]),
    ("out = !rm -rf /home/u/a", ["rm", "-rf", "/home/u/a"]),
    ("%system rm -rf /home/u/a", ["rm", "-rf", "/home/u/a"]),
    ("x = %sx rm -rf /home/u/a", ["rm", "-rf", "/home/u/a"]),
    ("for f in files:\n    !rm {f}\n", ["rm", "$X"]),
])
def test_shell_escapes_of_a_cell_are_shell_lines(cell, argv):
    assert [c.invocation.argv for c in notebook_candidates([cell])] == [argv]


def test_unparsable_or_foreign_cells_are_unknown_and_harmless_ones_pass():
    assert [c.kind for c in notebook_candidates(["def broken(:\n"])] == ["unknown"]
    assert [c.kind for c in notebook_candidates(["%%writefile a.py\nprint(1)\n"])] == ["unknown"]
    assert [c.kind for c in notebook_candidates(["%%perl\nunlink 'x';\n"])] == ["unknown"]
    assert notebook_candidates(["%%html\n<b>x</b>\n", "%matplotlib inline\nx = 1\nx?\n"]) == []
    python, shells, opaque = notebook_parts(["p = '/home/u/d'\n", "import shutil\nshutil.rmtree(p)\n"])
    assert len(python) == 2 and not shells and not opaque
    joined = notebook_candidates(["p = '/home/u/d'\n", "import shutil\nshutil.rmtree(p)\n"])
    assert [c.invocation.argv for c in joined] == [["rm", "-r", "/home/u/d"]]   # a name of an earlier cell is known


def test_a_trailing_question_mark_comment_no_longer_hides_a_line():
    found = notebook_candidates(["import shutil\nshutil.rmtree('/home/u/d')  # sure?\n"])
    assert [c.invocation.argv for c in found] == [["rm", "-r", "/home/u/d"]]


def test_notebook_call_impact_reads_shell_cells(tmp_path):
    from engine.tools.files.notebook import EditNotebookTool

    cells = [{"cell_type": "code", "metadata": {}, "outputs": [], "execution_count": None,
              "source": ["%%bash\n", "curl https://example.org/x\n"]}]
    path = tmp_path / "n.ipynb"
    path.write_text(json.dumps({"cells": cells, "metadata": {}, "nbformat": 4, "nbformat_minor": 4}))
    tool = EditNotebookTool()
    tool._target = lambda arguments, context: path
    impact = tool.call_impact({"path": str(path), "action": "run", "cell": 1}, None)
    assert "example.org" in impact.hosts


# 4. shell_parse: arithmetic and unquoted here-documents run their substitutions ----------------------------------

@pytest.mark.parametrize("line", [
    "echo $(( $(rm -rf ~/x) + 1 ))",
    'echo "$(( `rm -rf ~/x` ))"',
    "cat <<EOF\n$(rm -rf ~/x)\nEOF\n",
    "cat <<-EOF\n\t`rm -rf ~/x`\n\tEOF\n",
])
def test_substitutions_bash_runs_are_parsed(line):
    assert ["rm", "-rf", "~/x"] in [c.argv for c in parse_shell(line)]


@pytest.mark.parametrize("line", ["cat <<'EOF'\n$(rm -rf ~/x)\nEOF\n", 'cat <<"EOF"\n$(rm -rf ~/x)\nEOF\n',
                                  "cat <<\\EOF\n$(rm -rf ~/x)\nEOF\n", "echo $((1 + 2))"])
def test_quoted_here_documents_stay_data(line):
    assert ["rm", "-rf", "~/x"] not in [c.argv for c in parse_shell(line)]


# 5. shell_unwrap: bundled flags, printf/echo -e piped into a shell, coproc NAME ---------------------------------

@pytest.mark.parametrize("line", ["sudo -iu root rm -rf /x", "sudo -Eu root rm -rf /x", "sudo -uroot rm -rf /x",
                                  "coproc NAME { rm -rf /x; }"])
def test_the_real_program_behind_bundled_flags_and_coproc(line):
    assert ["rm", "-rf", "/x"] in [i.argv for i in split_command(line)]


@pytest.mark.parametrize("line", ["printf 'r\\x6d -rf /x' | bash", "printf '%s -rf /x' rm | sh",
                                  "echo -e '\\x72m -rf /x' | bash"])
def test_a_text_built_by_printf_or_echo_escapes_is_dynamic(line):
    assert [i.argv[0] for i in split_command(line)] == [DYNAMIC]


def test_a_plain_echo_into_a_shell_is_still_read():
    assert [i.argv for i in split_command("echo rm -rf /x | bash")] == [["rm", "-rf", "/x"]]


# 6. kill / killall --------------------------------------------------------------------------------------------

def test_killall_signal_value_is_not_a_process_name():
    assert processes._pgrep_probe("killall", ["-s", "KILL", "bash"]) == ["pgrep", "-x", "bash"]
    assert processes._pgrep_probe("killall", ["--signal=KILL", "-u", "bob"]) == ["pgrep", "-u", "bob"]
    assert processes._pgrep_probe("pkill", ["--signal", "KILL", "-f", "x"]) == ["pgrep", "-f", "x"]


def test_a_pgrep_error_is_asked(env, monkeypatch):
    monkeypatch.setattr(processes.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 2, "", "pgrep: bad option"))
    assert [f.kind for f in assess_shell("pkill --bogus bash", env).blocking] == ["kill"]


def test_kill_of_a_computed_pid_is_asked_but_jobs_and_last_background_pass(env):
    assert [f.kind for f in assess_shell("kill $(pgrep bash)", env).blocking] == ["kill"]
    assert [f.kind for f in assess_shell("kill $PID", env).blocking] == ["kill"]
    assert assess_shell("sleep 100 & kill $!", env).blocking == []
    assert assess_shell("sleep 100 & kill %1", env).blocking == []
    own = os.getpid()
    assert assess_shell(f"PID={own}; kill $PID", env).blocking == []               # a known value: CarlEgid's own


def test_notebook_candidates_are_assessed(env):
    found = notebook_candidates(["!rm -rf ~/proj/src\n"])
    assert [f.kind for f in assess_candidates(found, env).blocking] == ["delete"]


# 7. deletion_runtime: acceptances evicted oldest first ----------------------------------------------------------

def test_unprotected_acceptances_are_evicted_oldest_first(monkeypatch):
    from engine.security.guards import deletion_runtime as dr

    monkeypatch.setattr(dr, "_unprotected_accepted", {})
    keys = [("chat", "turn", (f"/p{index}",)) for index in range(dr.UNPROTECTED_KEPT + 5)]
    for key in keys:
        dr._accept_unprotected(key)
    assert keys[-1] in dr._unprotected_accepted and keys[0] not in dr._unprotected_accepted
    assert list(dr._unprotected_accepted) == keys[5:]


# 8. sensitive: stored marks survive a new mark after a restart ---------------------------------------------------

def test_a_new_mark_after_a_restart_keeps_the_stored_ones(monkeypatch):
    from engine.security.privacy import sensitive

    class Database:
        def query(self, sql, args):
            return [(json.dumps([sensitive.HEALTH]), "[]")]

        def transaction(self):
            raise AttributeError("read-only stub")

    services = SimpleNamespace(database=Database())
    monkeypatch.setattr(sensitive, "_memory", type(sensitive._memory)())
    sensitive.mark_sensitive(SimpleNamespace(conversation_id="chat-r", services=services), sensitive.LEGAL, "test")
    later = SimpleNamespace(conversation_id="chat-r", services=services)
    assert set(sensitive.sensitive_categories(later)) == {sensitive.HEALTH, sensitive.LEGAL}


# 9. git without the repository's own configuration ------------------------------------------------------------

def test_git_runs_through_git_argv(monkeypatch, tmp_path):
    seen = []

    def fake_run(argv, *args, **kwargs):
        seen.append(argv)
        return subprocess.CompletedProcess(argv, 1, "", "")

    from engine.security.permissions.impact import words

    monkeypatch.setattr(words.subprocess, "run", fake_run)
    monkeypatch.setattr(dn.subprocess, "run", fake_run)
    monkeypatch.setattr("engine.sandbox.git_safety.safe_git_args", lambda repo: ["-c", "core.hooksPath=/dev/null"])
    words._git_remote_host(tmp_path, "origin")
    dn._git_ignored(str(tmp_path / "build"))
    assert len(seen) == 2 and all(argv[:3] == ["git", "-c", "core.hooksPath=/dev/null"] for argv in seen)
