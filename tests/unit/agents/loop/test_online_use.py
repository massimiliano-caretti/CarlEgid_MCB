"""
TODO 8b, the part left: external programs light the WEB icon. A tool call whose computed impact says "network"
(git clone, pip install, curl, yt-dlp...) or whose command pulls / pushes a model or an image counts while it runs;
a local command never does; the engine's own clones, pushes, pulls and yt-dlp runs count too.
"""

from __future__ import annotations

import asyncio
import subprocess
import types
from pathlib import Path

import pytest

from engine.agents.loop import online_use
from engine.core.platform import net_activity as na
from engine.security.permissions.impact.commands import shell_impact

RUN = types.SimpleNamespace(name="run_command", group="code")


@pytest.fixture(autouse=True)
def clean():
    na.reset()
    yield
    na.reset()


@pytest.mark.parametrize("command, shown", [
    ("git clone https://github.com/a/b", "run_command: git"),
    ("pip install requests", "run_command: pip"),
    ("/usr/bin/yt-dlp --dump-json https://youtu.be/x", "run_command: yt-dlp"),
    ("npm install", "run_command: npm"),
    ("ollama pull qwen3:4b", "run_command: ollama pull"),
    ("podman pull alpine", "run_command: podman pull"),
    ("git status", ""), ("ls -la", ""), ("ollama list", ""), ("pytest -q", ""),
])
def test_what_a_command_shows(command, shown, tmp_path):
    impact = shell_impact(command, tmp_path)
    assert online_use.what(RUN, {"command": command}, impact) == shown


def test_a_tools_own_network_impact_counts_without_a_command():
    impact = types.SimpleNamespace(network=True)
    assert online_use.what(types.SimpleNamespace(name="git_push"), {"remote": "origin"}, impact) == "git_push"
    assert online_use.what(RUN, {"command": "echo 'unbalanced"}, None) == ""   # an unreadable command: nothing


def test_the_icon_is_lit_only_while_an_online_call_runs():
    with na.tool_use(RUN, "run_command: pip"):
        view = na.snapshot()
        assert view["active"] and view["what"] == ["run_command: pip"]
    assert na.snapshot()["active"] is False
    with na.tool_use(RUN, ""):
        assert na.snapshot()["active"] is False


def test_the_sandbox_image_pull_counts(monkeypatch):
    from engine.sandbox.core import container

    seen = []

    def fake_run(argv, **kwargs):
        seen.append(na.snapshot()["what"])
        return subprocess.CompletedProcess(argv, 0, "", "")
    monkeypatch.setattr(container.subprocess, "run", fake_run)
    monkeypatch.setattr(container, "image_present", lambda engine, image: False)
    monkeypatch.setattr(container, "image_size_mb", lambda image: 0)
    monkeypatch.setattr(container, "engine_for", lambda agent=None: "/usr/bin/podman")
    monkeypatch.setattr(container, "image_of", lambda agent=None: "alpine")
    result = container.pull_image()
    assert seen == [["podman pull"]] and result["ok"] and na.snapshot()["active"] is False


def test_yt_dlp_of_the_tutor_counts(monkeypatch):
    from engine.domains.humanities.teacher import sources

    seen = []

    class Process:
        returncode = 0

    async def fake_exec(*argv, **kwargs):
        seen.append(na.snapshot()["what"])
        return Process()

    async def fake_communicate(process, timeout):
        return b"{}", b""
    monkeypatch.setattr(sources.spawn, "start", fake_exec)                  # off the loop (PERF1)
    monkeypatch.setattr(sources, "communicate", fake_communicate)
    assert asyncio.run(sources._yt_dlp("yt-dlp", ["--version"], 5)) == "{}"
    assert seen == [["yt-dlp"]] and na.snapshot()["active"] is False


def test_the_catalogue_clone_counts(monkeypatch, tmp_path: Path):
    from engine.integrations import package_catalog

    seen = []
    monkeypatch.setattr(package_catalog, "_clone", lambda *args: seen.append(na.snapshot()["what"]))
    package_catalog.git_clone("https://example.com/r.git", tmp_path / "r", 5)
    assert seen == [["git clone"]]
