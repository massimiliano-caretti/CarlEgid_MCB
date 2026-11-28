"""delegate_to_harness safety: workspace confinement, the dialog every time, off by default, owner only."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from engine.coding.harnesses.confinement import confine
from engine.core.settings.coding_harnesses import CodingHarnessesSettings
from engine.tools.code.harness_delegation import DelegateToHarnessTool


def _layout(tmp_path: Path) -> dict[str, Path]:
    home = tmp_path / "home"
    paths = {"home": home, "project": home / "code" / "app", "chat": home / "carlegid" / "data" / "workspace" / "c1",
             "carlegid": home / "carlegid", "other": home / "other"}
    for path in paths.values():
        path.mkdir(parents=True, exist_ok=True)
    return paths


def _confine(paths, requested, project="project"):
    return confine(requested, project_root=paths[project] if project else None, chat_workspace=paths["chat"],
                   home=paths["home"], carlegid_root=paths["carlegid"])


def test_only_the_open_project_or_the_chat_folder(tmp_path):
    paths = _layout(tmp_path)
    assert _confine(paths, "")[0] == paths["project"].resolve()
    assert _confine(paths, "sub/..")[0] == paths["project"].resolve()
    assert _confine(paths, "", project=None)[0] == paths["chat"].resolve()          # no project: the chat's folder
    assert _confine(paths, str(paths["other"]))[0] is None                          # outside the project
    assert "home" in _confine(paths, str(paths["home"]), project="home")[1]         # home opened as a project
    (paths["carlegid"] / "engine").mkdir()
    assert "CarlEgid" in _confine(paths, str(paths["carlegid"] / "engine"), project="home")[1]
    assert _confine(paths, "engine", project="carlegid")[0] == (paths["carlegid"] / "engine").resolve()


def test_symbolic_links_do_not_escape(tmp_path):
    paths = _layout(tmp_path)
    (paths["project"] / "escape").symlink_to(paths["other"])
    assert _confine(paths, "escape")[0] is None


def _context(tmp_path: Path, enabled: bool, **changes) -> SimpleNamespace:
    settings = SimpleNamespace(coding_harnesses=CodingHarnessesSettings(enabled=enabled),
                               server=SimpleNamespace(engine_host="127.0.0.1", engine_port=8770),
                               paths=SimpleNamespace(data_dir=tmp_path))

    async def status(text):
        return None
    base = dict(services=SimpleNamespace(settings=settings, api_keys=None), computer_access=True, restricted=False,
                remote=None, project_root=tmp_path, extra_roots=(), workspace=tmp_path, user_id=None, status=status)
    return SimpleNamespace(**{**base, **changes})


def test_off_by_default_owner_only_and_asked_every_time(tmp_path):
    tool = DelegateToHarnessTool()
    assert tool.owner_only and tool.keyword_only and tool.always_confirm({}, None)
    result = asyncio.run(tool.run({"task": "fix"}, _context(tmp_path, enabled=False)))
    assert not result.ok and "switched off" in result.output
    result = asyncio.run(tool.run({"task": "fix"}, _context(tmp_path, enabled=True, restricted=True)))
    assert not result.ok and "owner" in result.output


def test_policy_asks_like_run_shell():
    from engine.core.settings.loading import get_settings

    policies = get_settings().agent.permissions
    assert policies["delegate_to_harness"] == policies["run_shell"] == "ask"
