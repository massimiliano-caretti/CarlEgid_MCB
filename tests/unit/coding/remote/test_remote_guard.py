"""
The guard of the remote workspace's scripts (engine/coding/remote/workspace.py GUARD), run for real by the local
`sh` on a temporary folder (the transport is a local shell: no SSH, no network). A relative path used to make the
guard's walk up the folders loop for ever (found by the SSH trial, 2026-12-11): the workspace now takes it from the
root, and the guard itself refuses anything that is not absolute, at once.
"""

from __future__ import annotations

import asyncio
import shlex
import subprocess
from types import SimpleNamespace

import pytest

from engine.coding.remote.address import RemoteAddress
from engine.coding.remote.transport import RemoteResult
from engine.coding.remote.workspace import GUARD, RemoteOpError, RemoteWorkspace


class LocalShell:
    """The remote host played by this computer's sh, with a hard timeout (a loop fails the test, never hangs it)."""

    async def run(self, script: str, stdin: bytes | None = None, timeout: float = 10, cap: int = 200_000):
        done = subprocess.run(["sh", "-c", script], input=stdin, capture_output=True, timeout=5)
        return RemoteResult(done.returncode, done.stdout[:cap], done.stderr)


def _workspace(root) -> RemoteWorkspace:
    return RemoteWorkspace("c1", RemoteAddress(host="local", root=str(root)), LocalShell(),
                           SimpleNamespace(connect_timeout_s=2, output_bytes=200_000))


def _guard(root, path: str) -> subprocess.CompletedProcess:
    script = GUARD.format(root=shlex.quote(str(root))) + f"inside {shlex.quote(path)}"
    return subprocess.run(["sh", "-c", script], capture_output=True, text=True, timeout=5)


@pytest.mark.parametrize("path", ["notes/new.txt", "new.txt", "./a/b", "../x", ""])
def test_the_guard_refuses_a_relative_path_at_once(tmp_path, path):
    done = _guard(tmp_path, path)
    assert done.returncode == 97 and "__carlegid:outside" in done.stderr


def test_the_guard_still_resolves_absolute_paths_inside_and_refuses_outside(tmp_path):
    (tmp_path / "src").mkdir()
    done = _guard(tmp_path, f"{tmp_path}/src/missing/new.txt")
    assert done.returncode == 0 and done.stdout == f"{tmp_path.resolve()}/src/missing/new.txt"
    (tmp_path / "out").symlink_to("/")
    assert _guard(tmp_path, f"{tmp_path}/out/etc").returncode == 97
    assert _guard(tmp_path, "/etc/passwd").returncode == 97


def test_the_workspace_takes_a_relative_path_from_the_root(tmp_path):
    workspace = _workspace(tmp_path)
    asyncio.run(workspace.write("notes/new.txt", b"hello"))                    # was a loop for ever
    assert (tmp_path / "notes" / "new.txt").read_bytes() == b"hello"
    data, size = asyncio.run(workspace.read("notes/new.txt", 100))
    assert data == b"hello" and size == 5
    assert asyncio.run(workspace.exists("notes")) == "dir"
    with pytest.raises(RemoteOpError):
        asyncio.run(workspace.read("../outside.txt", 100))
