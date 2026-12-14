"""
The steps artifact_publish runs for the kinds whose source CarlEgid completes with code before publishing (a kind is
pure, kinds/base.py: it never reads a folder or speaks), and the kinds' refusals. Each runs after the faithful-news
step (news_check.py), on the files about to be published:

  projectmap     the folder projectmap.md names, read by project_scan.py when the turn may read it (the file tools'
                 rules): projectmap.json added; refused with the reason otherwise
  audiosummary   (audio_speak.py) the script spoken by CarlEgid's own text-to-speech in one voice, the audio file
                 marked as AI-generated and audiosummary.json (the time of each sentence) added; a summary of news
                 with no headline read in the chat is refused
  explainer      refused in a turn about news or real events (factual_requests.about_news on the request, and on the
                 explanation's title and subtitle): an animation of a real event would show what nobody saw (the
                 owner, 2026-12-14: never make up reality)

    files, note = await prepared(kind, files, context, current_files)
        files          the call's files with what the step made
        note           "" or a line for the tool result
        current_files  the paths of the version being updated ([] when creating)
    raises Refused(message) to stop the publish (the message is for the model)
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from engine.assistant.factual_requests import about_news

PROJECT_ENTRY, PROJECT_DATA = "projectmap.md", "projectmap.json"
EXPLAINER_ENTRY = "explainer.md"
NEWS_EXPLAINER = ("Not published: an animated explanation never shows news, current affairs or real events (drawn "
                  "and animated they would show what nobody saw). Tell the user so in one sentence and offer the "
                  "headlines themselves instead (a document AppliCE that quotes them, with their links)")
NEEDS_PATHS = frozenset({"audiosummary"})   # the audio of the other format goes


class Refused(Exception):
    """The publish is stopped; the message says why, for the model."""


def request_of(context: Any) -> str:
    return str(getattr(getattr(context, "delegation", None), "request_text", "") or "")


def current_paths(service: Any, viewer: Any, record: dict) -> list[str]:
    """The paths of the version an update builds on, for the kinds whose step needs them ([] for the others)."""
    if record.get("kind") not in NEEDS_PATHS:
        return []
    return [entry["path"] for entry in service.files(record["id"], viewer)["files"]]


def _entry(files: list[dict], path: str) -> dict | None:
    return next((item for item in files if item.get("path") == path and isinstance(item.get("content"), str)), None)


async def _project(files: list[dict], context: Any) -> tuple[list[dict], str]:
    from engine.assistant.artifacts.kinds.projectmap_text import parse
    from engine.tools.artifacts import project_scan

    entry = _entry(files, PROJECT_ENTRY)
    if entry is None:
        return files, ""
    lines = parse(entry["content"])
    if not lines["folder"]:
        raise Refused("a project map needs the project's folder: content = '# <title>' and 'folder: <its path>' "
                      "(~/code/my_app); ask the user which folder if the chat does not say it")
    root = project_scan.folder_of(lines["folder"], context)
    why = await asyncio.to_thread(project_scan.refusal, root, context)
    if why:
        raise Refused(why)
    allowed = project_scan.allowed_by(root, context)
    data = await asyncio.to_thread(project_scan.scan, root, allowed, tuple(lines["exclude"]))
    if not data["files"]:
        raise Refused(f"{root} has no Python, JavaScript or TypeScript file to map (folders such as .git, "
                      "node_modules, virtual environments and build outputs are skipped)")
    made = [item for item in files if item.get("path") != PROJECT_DATA]
    made.append({"path": PROJECT_DATA, "content": json.dumps(data, ensure_ascii=False, separators=(",", ":"))})
    imports = sum(len(item["i"]) for item in data["files"])
    left = sum(data["left"].values())
    note = (f"\nThe map was read from {data['root']}: {len(data['files'])} files, {imports} imports between them"
            + (f", {left} files left out (the page says why)" if left else "") + ".")
    return made, note


def _explainer(files: list[dict], context: Any) -> None:
    """Refused in a turn about news; its title and subtitle count too ('breaking' alone does not: 'breaking down')."""
    from engine.assistant.artifacts.kinds.explainer_text import parse
    entry = _entry(files, EXPLAINER_ENTRY)
    data = parse(entry["content"]) if entry else {"title": "", "subtitle": ""}
    named = re.sub(r"\bbreaking\b(?!\s+news)", "", f"{data['title']}\n{data['subtitle']}", flags=re.I)
    if about_news(request_of(context)) or about_news(named):
        raise Refused(NEWS_EXPLAINER)


async def prepared(kind: str | None, files: list[dict], context: Any,
                   current_files: list[str] | tuple[str, ...] = ()) -> tuple[list[dict], str]:
    if kind == "projectmap":
        return await _project(files, context)
    if kind == "explainer":
        _explainer(files, context)
        return files, ""
    if kind == "audiosummary":
        from engine.tools.artifacts import audio_speak
        try:
            return await audio_speak.spoken(files, context, current_files)
        except audio_speak.Refused as refused:
            raise Refused(str(refused)) from None
    return files, ""


__all__ = ["NEWS_EXPLAINER", "Refused", "prepared", "request_of"]
