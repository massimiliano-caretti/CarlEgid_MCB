"""
Live 2026-12-19: `which blender` found nothing in run_shell although Blender is installed: ~/.local/bin/blender is a
link into ~/.local/opt, which the hidden HOME covered. A program CarlEgid finds is now a program the sandboxed shell
finds (the link targets' install folders and program_paths' folders, read-only), and the private places of HOME stay
hidden whatever a link points at.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from engine.sandbox import core as sb
from engine.sandbox.core import mounts, program_binds
from engine.sandbox.core.plan import SandboxPlan

needs_bwrap = pytest.mark.skipif(not sb.bwrap_works(), reason="bubblewrap cannot create namespaces here")


def _file(path: Path, text: str = "#!/bin/sh\necho ok\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)
    return path


def _link(home: Path, name: str, target: Path) -> None:
    (home / ".local/bin").mkdir(parents=True, exist_ok=True)
    (home / ".local/bin" / name).symlink_to(target)


@pytest.fixture()
def fake_home(tmp_path, monkeypatch):
    """A HOME with programs linked into ~/.local/bin, and links that point at private places."""
    home = tmp_path / "home"
    data = home / "carlegid" / "data"
    _link(home, "tool", _file(home / ".local/opt/tool/tool-1.0/tool"))
    (home / ".local/opt/tool/tool-1.0/lib").mkdir()
    _link(home, "go", _file(home / ".local/go/bin/go"))
    (home / ".local/go/src").mkdir()
    venv = home / ".local/share/uv/tools/sem"
    _link(home, "sem", _file(venv / "bin/sem"))
    (venv / "pyvenv.cfg").write_text("home = x\n")
    (venv / "bin/python").symlink_to(_file(home / "envs/py/bin/python3"))
    (home / "envs/py/conda-meta").mkdir()
    _link(home, "loose", _file(home / "loose.sh"))
    project = home / "code/proj"
    _link(home, "proj", _file(project / "bin/run"))
    (project / ".git").mkdir()
    (project / ".env").write_text("TOKEN=secret\n")
    for name, private in (("key", ".ssh/id_rsa"), ("ring", ".local/share/keyrings/login.keyring"),
                          ("cfg", ".config/app/run"), ("trash", ".local/share/Trash/files/run"),
                          ("state", ".local/state/app/run"), ("cache", ".cache/app/run"), ("mine", "carlegid/data/run")):
        _link(home, name, _file(home / private))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", f"{home / '.local/bin'}{os.pathsep}/usr/bin{os.pathsep}/bin")
    monkeypatch.setattr(program_binds, "_data_dir", lambda: Path(os.path.realpath(data)))
    monkeypatch.setattr(program_binds, "program_dirs", lambda: [])
    program_binds.clear_cache()
    yield Path(os.path.realpath(home))
    program_binds.clear_cache()


def test_linked_programs_resolve_to_their_install_folders(fake_home):
    found = {str(path) for path in mounts.home_toolchains(None, [])}
    home = str(fake_home)
    assert f"{home}/.local/opt/tool/tool-1.0" in found                # the program's folder, with its lib/
    assert f"{home}/.local/go" in found                               # a <prefix>/bin target: the prefix (GOROOT)
    assert f"{home}/.local/share/uv/tools/sem" in found or f"{home}/.local/share/uv" in found
    assert f"{home}/envs/py" in found                                 # the linked venv's interpreter, one level on
    assert f"{home}/loose.sh" in found                                # a program directly in HOME: the file alone
    assert f"{home}/code/proj/bin/run" in found                       # a project: the program alone, never its .env
    assert f"{home}/code/proj" not in found and f"{home}/code/proj/bin" not in found


def test_private_places_stay_hidden_whatever_a_link_points_at(fake_home):
    found = [str(path) for path in mounts.home_toolchains(None, [])]
    home = str(fake_home)
    for private in (".ssh", ".local/share/keyrings", ".config", ".local/share/Trash", ".local/state", ".cache",
                    "carlegid"):
        assert not any(path == f"{home}/{private}" or path.startswith(f"{home}/{private}/") for path in found), private
    for container in ("", "/.local", "/.local/share", "/carlegid"):       # never a folder that holds them
        assert f"{home}{container}" not in found


@pytest.mark.parametrize("relative, refused", [
    ("", True), (".local", True), (".local/share", True), (".ssh/x", True), (".config/app", True),
    ("projects/.gnupg/x", True), ("x/keyrings/y", True), (".local/opt/tool", False), (".local/share/uv/tools/x", False),
    ("code/app", False),
])
def test_forbidden(tmp_path, relative, refused):
    home = tmp_path / "home"
    private = [home / place for place in program_binds.PRIVATE_PLACES]
    assert program_binds.forbidden(home / relative if relative else home, home, private) is refused


def test_link_folders_are_read_again_only_when_they_change(fake_home, monkeypatch):
    calls = []
    real_links = program_binds._links
    monkeypatch.setattr(program_binds, "_links", lambda folder: calls.append(folder) or real_links(folder))
    mounts.home_toolchains(None, [])
    first = len(calls)
    mounts.home_toolchains(None, [])
    assert first and len(calls) == first                               # cached by the folder's modification time
    _link(fake_home, "new", _file(fake_home / ".local/opt/new/new"))
    assert str(fake_home / ".local/opt/new") in {str(p) for p in mounts.home_toolchains(None, [])}


def test_program_paths_folders_are_bound_and_on_the_path(fake_home, monkeypatch):
    lily = fake_home / ".local/opt/lily-2.0/bin"
    _file(lily / "lily")
    (fake_home / ".local/opt/lily-2.0/share/lily").mkdir(parents=True)
    in_project = fake_home / "code/proj/tools"
    in_project.mkdir()
    monkeypatch.setattr(program_binds, "program_dirs", lambda: [lily, in_project, fake_home / ".ssh"])
    found = {str(path) for path in mounts.home_toolchains(None, [])}
    assert str(fake_home / ".local/opt/lily-2.0") in found             # the whole prefix: share/ is needed too
    assert str(in_project) in found and str(fake_home / "code/proj") not in found
    assert str(fake_home / ".ssh") not in found
    path = program_binds.search_path(f"/usr/bin{os.pathsep}{lily}")
    assert path.split(os.pathsep) == ["/usr/bin", str(lily), str(in_project), str(fake_home / ".ssh")]
    plan = SandboxPlan("task", "shell", False, False, True, None)
    assert str(in_project) in plan.environment({"PATH": "/usr/bin"})["PATH"].split(os.pathsep)
    host = SandboxPlan("host", "shell", True, False, False, None)
    assert host.environment({"PATH": "/usr/bin"})["PATH"] == "/usr/bin"          # nothing bound: nothing added


@needs_bwrap
def test_a_real_linked_program_runs_in_the_sandbox_and_private_places_do_not_show(tmp_path):
    home = Path(os.path.realpath(Path.home()))
    local_bin = home / ".local/bin"
    candidates = sorted(entry for entry in (local_bin.iterdir() if local_bin.is_dir() else [])
                        if entry.is_symlink() and os.access(entry, os.X_OK)
                        and not Path(os.path.realpath(entry)).is_relative_to(local_bin)
                        and Path(os.path.realpath(entry)).is_relative_to(home))
    if not candidates:
        pytest.skip("no program linked into ~/.local/bin from elsewhere in HOME on this computer")
    name = next((c.name for c in candidates if c.name == "go"), candidates[0].name)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    prefix = sb.sandbox_prefix("task", workspace, cwd=workspace, network=False)
    script = (f'p="$(command -v {name})" && test -e "$(readlink -f "$p")" && echo found; '
              'ls ~/.ssh ~/.gnupg ~/.local/share/keyrings ~/.config >/dev/null 2>&1 && echo LEAK || echo hidden')
    environment = {**os.environ, "PATH": f"{local_bin}{os.pathsep}/usr/bin{os.pathsep}/bin"}
    done = subprocess.run([*prefix, "/bin/bash", "-c", script], capture_output=True, text=True, env=environment,
                          timeout=60)
    assert done.stdout.split() == ["found", "hidden"], (name, done.stdout, done.stderr)
