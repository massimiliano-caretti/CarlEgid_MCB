"""Helpers shared by the tools."""

from __future__ import annotations

from pathlib import Path

from engine.coding.workspace.paths import resolve_code_path
from engine.domains.humanities.teacher.store import TeachingStore
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.files.files import is_sensitive_path
from engine.tools.media.subtitles import unique_output
from engine.formats.common.budget import check_size
from engine.core.service_views import SettingsView



def _agent():
    from engine.domains.humanities.teacher.agent import AGENT
    return AGENT


def teacher_settings(settings):
    from engine.core.settings import TeacherSettings

    return getattr(settings, "teacher", None) or TeacherSettings()


def network_access(settings, user_id: str | None) -> bool:
    """DomainAgent.network_access: the owner opened the agent to the users connected from the network."""
    return bool(user_id) and bool(getattr(teacher_settings(settings), "network_users", False))


def _store(context: ToolContext) -> TeachingStore:
    services: SettingsView = context.services
    return TeachingStore(services.settings.paths.data_dir, context.user_id)


def _write_output(context: ToolContext, stem: str, suffix: str, content: str | bytes) -> Path:
    target = unique_output(context.workspace / "outputs", stem, suffix)
    if isinstance(content, bytes):
        target.write_bytes(content)
    else:
        target.write_text(content, encoding="utf-8")
    return target


def _read_text(raw: str, context: ToolContext, limit_mb: int = 20) -> str:
    path = resolve_code_path(str(raw or ""), context)
    if is_sensitive_path(path):
        raise ValueError(f"{path.name} is a protected file")
    if not path.is_file():
        raise FileNotFoundError(f"file not found: {path}")
    check_size(path, limit_mb * 1024 * 1024, ValueError, f"{{name}} is larger than {limit_mb} MB")
    return path.read_text(encoding="utf-8", errors="replace")


def _language(arguments: dict, context: ToolContext) -> str:
    services: SettingsView = context.services
    value = str(arguments.get("language") or teacher_settings(services.settings).language or "it")
    return value.lower()[:2]


class _TeachTool(DomainTool):
    group = "learning"
    owner_only = False                 # the agent decides who may run it: the owner and teacher.network_users
    read_only = False
    operation_key = "action"           # flat action tools: tool_schemas.py
    path_scope = PATH_SCOPE_READ       # a `path` argument (teach_cards import, teach_reading): a read the path rules see

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        action = str(arguments.get("action") or "")
        try:
            return await self.act(action, arguments, context)
        except (ValueError, TypeError, KeyError, FileNotFoundError) as exc:
            return ToolResult.failure(f"{self.name} {action}: {exc}")

    async def act(self, action: str, a: dict, context: ToolContext) -> ToolResult:   # pragma: no cover
        raise NotImplementedError
