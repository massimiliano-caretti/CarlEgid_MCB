"""The domain tool kit (engine/domains/framework/domain_tool.py): base class, result card, JSON, files, offline."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.domains.framework import domain_tool as kit
from engine.tools.framework.base import Tool


class _Error(Exception):
    pass


def _context(limit: int = 50):
    return SimpleNamespace(services=SimpleNamespace(settings=SimpleNamespace(
        agent=SimpleNamespace(max_tool_output_chars=limit))))


def test_domain_tool_is_a_tool_and_changes_no_schema():
    class Sample(kit.DomainTool):
        name = "sample"
        description = "d"
        group = "files"
        owner_only = True

        async def run(self, arguments, context):
            return kit.finish(context, "ok")

    tool = Sample()
    assert isinstance(tool, Tool) and not tool.offline_only
    assert tool.schema() == {"type": "function", "function": {"name": "sample", "description": "d",
                                                              "parameters": Tool.input_schema}}


def test_offline_only_tool_refuses_the_network(monkeypatch):
    class Offline(kit.DomainTool):
        name = "offline_tool"
        offline_only = True

        async def run(self, arguments, context):
            raise NotImplementedError

    service = SimpleNamespace(label="Example cloud")
    text = asyncio.run(Offline().ensure_online(_context(), service, "x"))
    assert text == "offline_tool works offline only: it does not contact Example cloud (nothing was sent or fetched)."

    from engine.domains.framework import online

    async def allowed(context, svc, purpose=""):
        return ""

    monkeypatch.setattr(online, "ensure_online", allowed)
    Online = type("Online", (Offline,), {"offline_only": False})
    assert asyncio.run(Online().ensure_online(_context(), service, "x")) == ""


def test_finish_cuts_to_the_setting_and_keeps_files(tmp_path: Path):
    result = kit.finish(_context(limit=40), "x" * 100, [tmp_path / "a.png"])
    assert result.ok and len(result.output) < 100 and result.files == [tmp_path / "a.png"]
    assert kit.finish(_context(), "short").output == "short" and kit.finish(_context(), "short").files == []
    assert len(kit.finish(_context(limit=10_000), "y" * 100, limit=20).output) < 100


def test_to_json_variants():
    data = {"è": 1, "p": Path("/x")}
    assert kit.to_json(data) == json.dumps(data, ensure_ascii=False, indent=1, default=str)
    assert kit.to_json([1, 2], indent=None, separators=(", ", ": ")) == "[1, 2]"
    with pytest.raises(TypeError):
        kit.to_json({"p": Path("/x")}, default=None)
    assert len(kit.to_json(list(range(500)), limit=60)) < 400


def test_readable_file(tmp_path: Path):
    small = tmp_path / "a.txt"
    small.write_text("hello")
    assert kit.readable_file(str(small), _context(), max_bytes=10, too_large="big") == small
    with pytest.raises(FileNotFoundError, match="file not found: "):
        kit.readable_file(str(tmp_path / "none.txt"), _context(), max_bytes=10, too_large="big")
    with pytest.raises(ValueError, match="a.txt is larger than cooking.max_file_mb"):
        kit.readable_file(str(small), _context(), max_bytes=2, too_large="{name} is larger than cooking.max_file_mb")
    with pytest.raises(_Error, match="not found: "):
        kit.readable_file(str(tmp_path), _context(), max_bytes=2, too_large="big", error=_Error,
                          missing_error=_Error, missing="not found: {path}")
    assert kit.readable_file(str(tmp_path), _context(), max_bytes=2, too_large="big", folder_ok=True) == tmp_path
    assert kit.megabytes("3") == 3 * 1024 * 1024


def test_has_sensitive_path(tmp_path: Path):
    plain = str(tmp_path / "recipe.txt")
    assert not kit.has_sensitive_path({"path": plain, "paths": [plain, "  ", 3]}, None)
    assert kit.has_sensitive_path({"paths": [plain, "~/.ssh/id_rsa"]}, None)
    assert not kit.has_sensitive_path({"other": "~/.ssh/id_rsa"}, None)
    assert kit.has_sensitive_path({"other": "~/.ssh/id_rsa"}, None, ("other",))


def test_arguments():
    assert kit.text_argument({"q": "  a "}, "q") == "a"
    with pytest.raises(_Error, match="give a name"):
        kit.text_argument({}, "name", error=_Error, message="give a name")
    with pytest.raises(ValueError, match="q is required"):
        kit.text_argument({"q": " "}, "q")
    assert kit.int_argument({}, "n", 5) == 5
    assert kit.int_argument({"n": "50"}, "n", 5, high=20) == 20
    assert kit.int_argument({"n": -3}, "n", 5, low=1) == 1
    with pytest.raises(_Error, match="whole number"):
        kit.int_argument({"n": "x"}, "n", 5, error=_Error)


def test_offline_environment():
    env = kit.offline_environment({"PATH": "/bin", "NO_PROXY": "localhost"}, {"TOOL_UPDATES": "off"})
    assert env["PATH"] == "/bin" and env["TOOL_UPDATES"] == "off"
    assert all(env[name] == kit.DEAD_PROXY for name in kit.PROXY_VARIABLES)
    assert env["NO_PROXY"] == env["no_proxy"] == "" and env["GIT_ALLOW_PROTOCOL"] == "file"
