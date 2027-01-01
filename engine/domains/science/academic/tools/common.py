"""Helpers shared by the tools."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from engine.domains.science.academic import bibliography, latex
from engine.domains.framework import dependencies, online
from engine.coding.workspace.paths import resolve_code_path
from engine.tools.framework.base import ToolContext
from engine.domains.framework.domain_tool import finish
from engine.domains.framework.operation_specs import obj
from engine.tools.framework.operations import OperationSpec
from engine.tools.files.files import is_sensitive_path
from engine.tools.media.subtitles import unique_output
from engine.core.service_views import SettingsView



def _agent():
    from engine.domains.science.academic.agent import AGENT
    return AGENT


def _services():
    from engine.domains.science.academic.agent import SERVICES
    return SERVICES


def academic_settings(settings):
    from engine.core.settings import AcademicSettings

    return getattr(settings, "academic", None) or AcademicSettings()


_finish = finish                     # imported by the sibling modules


def action_specs(input_schema: dict, table: dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]]
                 ) -> dict[str, OperationSpec]:
    """
    The flat operation catalogue (operations.py, operation_key "action") of a tool: {action: (summary, the
    first-level properties it reads, the ones it requires)}, each property's schema taken from the input schema.
    """
    properties = input_schema["properties"]
    return {action: OperationSpec(summary, obj({name: properties[name] for name in names}, required))
            for action, (summary, names, required) in table.items()}


def _output(context: ToolContext, stem: str, suffix: str, content: str | bytes, folder: str = "") -> Path:
    base = context.workspace / "outputs" / folder if folder else context.workspace / "outputs"
    target = unique_output(base, re.sub(r"[^\w.-]+", "_", stem)[:60] or "academic", suffix)
    if isinstance(content, bytes):
        with target.open("xb") as handle:
            handle.write(content)
    else:
        with target.open("x", encoding="utf-8") as handle:
            handle.write(content)
    return target


def _file(raw, context: ToolContext, what: str = "file") -> Path:
    path = resolve_code_path(str(raw or ""), context)
    if not str(raw or "").strip():
        raise FileNotFoundError(f"give the path of the {what}")
    if is_sensitive_path(path):
        raise PermissionError(f"{path.name} is a protected file")
    if not path.is_file():
        raise FileNotFoundError(f"file not found: {path}")
    return path


def _program(context: ToolContext, key: str) -> str:
    """The path of a declared program on this computer ("" = not installed)."""
    deps = [d for d in _agent().dependencies if d.key == key]
    services: SettingsView = context.services
    statuses = dependencies.check(deps, services.settings)
    return statuses[0].found if statuses and statuses[0].installed else ""


def _session(context: ToolContext, tool_name: str):
    from engine.core.settings import ScienceDbSettings
    from engine.integrations.science_databases.client import Session

    services: SettingsView = context.services
    return Session(context, tool_name, getattr(services.settings, "science_db", None) or ScienceDbSettings())


class _Declared:
    """Declares each online service once per tool call (online.ensure_online), before its first contact."""

    def __init__(self, context: ToolContext):
        self.context = context
        self.done: dict[str, str] = {}

    async def __call__(self, source: str, purpose: str = "") -> str:
        if source not in self.done:
            service = _services()[source]
            self.done[source] = await online.ensure_online(self.context, service, purpose or service.purpose)
        return self.done[source]


def _register_sources(context: ToolContext, records: list[dict]) -> str:
    registry = getattr(context.services, "sources", None)
    links = [(r["url"] or (f"https://doi.org/{r['doi']}" if r["doi"] else ""), r["title"]) for r in records]
    links = [(url, title) for url, title in links if url]
    if registry is None or not links:
        return ""
    turn = registry.for_conversation(context.conversation_id)
    numbers = {url: turn.register(url, title) for url, title in links}
    return "\nCitation numbers: " + ", ".join(f"[{n}] {url}" for url, n in numbers.items())


# --------------------------------------------------------------------------- #
# LaTeX checks
# --------------------------------------------------------------------------- #

def _bib_keys(project: latex.Project) -> tuple[set[str] | None, int, list[str]]:
    keys, problems, files = set(), [], latex.bib_files(project)
    if not files:
        return None, 0, []
    count = 0
    for path in files:
        if not path.is_file():
            problems.append(f"bibliography file not found: {path.name}")
            continue
        try:
            entries = bibliography.parse_bibtex(path.read_text(encoding="utf-8", errors="replace"))
        except bibliography.BibliographyError as exc:
            problems.append(f"{path.name}: {exc}")
            continue
        count += len(entries)
        keys.update(e["key"] for e in entries)
    return keys, count, problems


# --------------------------------------------------------------------------- #
# Paper parts: skeleton, tables, figures
# --------------------------------------------------------------------------- #

def _class_installed(cls: str) -> bool | None:
    kpsewhich = shutil.which("kpsewhich")
    if not cls or not kpsewhich:
        return None
    from engine.core.platform import processes

    try:
        done = processes.run([kpsewhich, f"{cls}.cls"], capture_output=True, text=True, timeout=30)
    except OSError:
        return None
    return bool(done.stdout.strip())
