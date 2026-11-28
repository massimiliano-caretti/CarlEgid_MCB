"""Helpers shared by the tools."""

from __future__ import annotations

import json
from pathlib import Path

from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.core.service_views import SettingsView


RESULT_NOTE = ("Report these computed values as they are (never round them into different facts or add numbers of "
               "your own); state the method / source notes.")


def _agent():
    from engine.domains.everyday.agriculture.agent import AGENT
    return AGENT


def _require(context: ToolContext, keys: list[str]) -> str:
    from engine.domains.framework import dependencies
    services: SettingsView = context.services
    return dependencies.require(_agent(), keys, services.settings)


def _options(context: ToolContext):
    from engine.domains.everyday.agriculture import agriculture_settings
    services: SettingsView = context.services
    return agriculture_settings(services.settings)


def _geo(context: ToolContext):
    from engine.domains.humanities.geography import geography_settings
    services: SettingsView = context.services
    return geography_settings(services.settings)


async def _declared(context: ToolContext, service_key: str, purpose: str) -> str:
    from engine.domains.framework import online

    service = next(s for s in _agent().online if s.key == service_key)
    return await online.ensure_online(context, service, purpose)


def _result(title: str, result, context: ToolContext, notes: list[str] | None = None,
            files: list[Path] | None = None) -> ToolResult:
    lines = [f"{title} — computed by CarlEgid.",
             "Result: " + json.dumps(result, ensure_ascii=False, separators=(", ", ": "), default=str)]
    if files:
        lines.append("Created:\n" + "\n".join(f"- {f}" for f in files))
    if notes:
        lines.append("Method / source notes:\n" + "\n".join(f"- {n}" for n in notes))
    lines.append(RESULT_NOTE)
    services: SettingsView = context.services
    return ToolResult(truncate("\n".join(lines), services.settings.agent.max_tool_output_chars),
                      files=list(files or []))


def _free_name(folder: Path, stem: str, suffix: str) -> Path:
    from engine.domains.humanities.geography.tools import _free_name as free
    return free(folder, stem, suffix)


async def _fetch(url: str, context: ToolContext) -> dict:
    from engine.domains.humanities.geography import fetch_json
    return await fetch_json(url, int(_geo(context).max_online_kb) * 1024 * 4)


def _with_quarantine(candidates: list[dict], context: ToolContext) -> tuple[list[dict], list[str]]:
    from engine.domains.everyday.agriculture import treatments

    names = [c["label"] + " " + " ".join(c.get("common_names") or []) for c in candidates]
    hits = treatments.quarantine_matches(names, _options(context).quarantine_list_file)
    notes = []
    for hit in hits:
        for candidate in candidates:
            if candidate["label"] in hit["name"]:
                candidate["quarantine_pest"] = hit["quarantine_pest"]
        notes.append(f"QUARANTINE: {hit['quarantine_pest']} among the candidates. {hit['warning']}")
    return candidates, notes
