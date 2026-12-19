"""
Live 2026-12-19: a download into /tmp/blender_dl was gone at the next run_shell ("cd: /tmp/blender_dl: No such file"):
every run had an empty private /tmp. A chat's runs now share its own persistent /tmp (<working folder>/.tmp/tmp at /tmp,
.tmp/var-tmp at /var/tmp), still isolated from the host's /tmp and from the other chats, under a size cap.
"""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path

import pytest

from engine.sandbox import core as sb
from engine.sandbox.core import chat_tmp, mounts
from engine.sandbox.core.container import container_arguments
from engine.tools.framework.base import snapshot_files
from tests.unit.security.permissions.test_sandbox_and_impact import tool_context

needs_bwrap = pytest.mark.skipif(not sb.bwrap_works(), reason="bubblewrap cannot create namespaces here")


def _pairs(arguments: list[str], size: int = 3) -> list[tuple[str, ...]]:
    return [tuple(arguments[i:i + size]) for i in range(len(arguments) - size + 1)]


def test_tmp_arguments_bind_the_chat_folder_or_keep_empty_ones(tmp_path):
    assert mounts.tmp_arguments(None) == ["--tmpfs", "/tmp", "--tmpfs", "/var/tmp"]
    assert mounts.tmp_arguments(tmp_path) == ["--bind", str(tmp_path / "tmp"), "/tmp",
                                              "--bind", str(tmp_path / "var-tmp"), "/var/tmp"]


def test_task_profile_and_container_mount_the_chat_tmp(tmp_path):
    workspace = tmp_path / "ws"
    tmp = chat_tmp.folder_of(workspace)
    assert tmp == workspace / chat_tmp.FOLDER and (tmp.stat().st_mode & 0o777) == 0o700
    assert (tmp / "tmp").is_dir() and (tmp / "var-tmp").is_dir()
    task = mounts._task_arguments("bwrap", workspace, [], [], workspace, network=False, gpu=False, tmp=tmp)
    assert ("--bind", str(tmp / "tmp"), "/tmp") in _pairs(task)
    assert ("--bind", str(tmp / "var-tmp"), "/var/tmp") in _pairs(task)
    assert ("--tmpfs", "/tmp") not in _pairs(task, 2)
    plain = mounts._task_arguments("bwrap", workspace, [], [], workspace, network=False, gpu=False)
    assert ("--tmpfs", "/tmp") in _pairs(plain, 2)                                   # helpers: empty ones, as before
    container = container_arguments("podman", "img", workspace, [], [], workspace, network=False, gpu=False, tmp=tmp)
    assert ("-v", f"{tmp / 'tmp'}:/tmp") in _pairs(container, 2) and ("--tmpfs", "/tmp") not in _pairs(container, 2)
    assert ("-v", f"{tmp / 'var-tmp'}:/var/tmp") in _pairs(container, 2)


def test_plan_for_gives_each_chat_its_own_tmp(services):
    services.settings.agent.sandbox = "task"
    first, second = tool_context(services), tool_context(services)
    plan_1 = sb.plan_for(first, purpose=sb.PURPOSE_SHELL, network=False)
    plan_2 = sb.plan_for(second, purpose=sb.PURPOSE_SHELL, network=False)
    if not plan_1.isolated:
        assert plan_1.tmp_dir == ""                                                 # nothing bound: nothing claimed
        return
    assert plan_1.tmp_dir == str(first.workspace / chat_tmp.FOLDER) != plan_2.tmp_dir
    assert f"{plan_1.tmp_dir}/tmp" in plan_1.prefix and f"{plan_2.tmp_dir}/tmp" not in plan_1.prefix


def test_the_snapshot_of_produced_files_skips_the_chat_tmp(tmp_path):
    (tmp_path / chat_tmp.FOLDER / "unpacked").mkdir(parents=True)
    (tmp_path / chat_tmp.FOLDER / "unpacked" / "big.bin").write_text("x")
    (tmp_path / "outputs" / chat_tmp.FOLDER).mkdir(parents=True)
    (tmp_path / "outputs" / chat_tmp.FOLDER / "kept.txt").write_text("x")           # only the top-level one is skipped
    (tmp_path / "outputs" / "a.txt").write_text("x")
    assert sorted(p.relative_to(tmp_path).as_posix() for p in snapshot_files(tmp_path)) == \
        ["outputs/.tmp/kept.txt", "outputs/a.txt"]


def _entry(folder: Path, name: str, size: int, age_s: float) -> None:
    path = folder / name
    path.mkdir()
    (path / "data").write_bytes(b"x" * size)
    stamp = time.time() - age_s
    os.utime(path / "data", (stamp, stamp))
    os.utime(path, (stamp, stamp))


def test_prune_removes_the_oldest_entries_over_the_cap(tmp_path, monkeypatch):
    folder = chat_tmp.folder_of(tmp_path)
    tmp, var_tmp = folder / "tmp", folder / "var-tmp"
    monkeypatch.setattr(chat_tmp, "CAP_MB", 1)
    _entry(var_tmp, "old", 600_000, 3000)
    _entry(tmp, "middle", 300_000, 2000)
    _entry(tmp, "new", 300_000, 10)
    note = chat_tmp.prune(folder, now=1000.0)
    assert sorted(os.listdir(tmp)) == ["middle", "new"] and os.listdir(var_tmp) == []
    assert "/var/tmp/old" in note and "1 MB" in note
    _entry(tmp, "again", 600_000, 1)
    assert chat_tmp.prune(folder, now=1010.0) == "" and not chat_tmp.due(folder, now=1010.0)   # checked recently
    assert chat_tmp.due(folder, now=1031.0)
    assert "/tmp/middle" in chat_tmp.prune(folder, now=1031.0)
    assert sorted(os.listdir(tmp)) == ["again", "new"]


def test_prune_leaves_a_folder_under_its_cap_alone(tmp_path):
    folder = chat_tmp.folder_of(tmp_path)
    _entry(folder / "tmp", "small", 1000, 10)
    assert chat_tmp.prune(folder, now=5000.0) == ""
    assert os.listdir(folder / "tmp") == ["small"]
    chat_tmp.forget(folder)
    assert chat_tmp.due(folder, now=5001.0)


@needs_bwrap
def test_files_in_tmp_survive_between_runs_of_a_chat_and_stay_private(services, tmp_path, monkeypatch):
    services.settings.agent.sandbox = "task"
    marker = f"carlegid_chat_tmp_{os.getpid()}_{time.monotonic_ns()}"
    chat, other = tool_context(services), tool_context(services)

    def shell(context, command):
        plan = sb.plan_for(context, purpose=sb.PURPOSE_SHELL, cwd=context.workspace, network=False)
        assert plan.isolated and plan.tmp_dir
        return asyncio.run(sb.run_sandboxed(plan, command, context.workspace, 30, workspace=context.workspace))

    first = shell(chat, f"mkdir -p /tmp/{marker} && echo kept > /tmp/{marker}/f && echo v > /var/tmp/{marker}")
    assert first.code == 0, first.output
    second = shell(chat, f"cd /tmp/{marker} && cat f /var/tmp/{marker}")
    assert second.code == 0 and second.output.split() == ["kept", "v"], second.output
    assert not os.path.exists(f"/tmp/{marker}")                                     # never the host's /tmp
    elsewhere = shell(other, f"ls /tmp/{marker}")
    assert elsewhere.code != 0                                                      # another chat: its own /tmp
