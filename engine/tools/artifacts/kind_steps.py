"""
The steps artifact_publish runs for the kinds whose source CarlEgid completes with code before publishing (a kind is
pure, kinds/base.py: it never reads a folder or speaks), and the kinds' refusals. Each runs after the faithful-news
step (news_check.py), on the files about to be published:

  projectmap     the folder projectmap.md names, read by project_scan.py when the turn may read it (the file tools'
                 rules): projectmap.json added; refused with the reason otherwise
  audiosummary   (audio_speak.py) the script spoken by CarlEgid's own text-to-speech in one voice, the audio file
                 marked as AI-generated and audiosummary.json (the time of each sentence) added; a summary of news
                 with no headline read in the chat is refused

    files, note = await prepared(kind, files, context, current_files)
        files          the call's files with what the step made
        note           "" or a line for the tool result
        current_files  the paths of the version being updated ([] when creating)
    raises Refused(message) to stop the publish (the message is for the model)
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

PROJECT_ENTRY, PROJECT_DATA = "projectmap.md", "projectmap.json"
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


async def prepared(kind: str | None, files: list[dict], context: Any,
                   current_files: list[str] | tuple[str, ...] = ()) -> tuple[list[dict], str]:
    if kind == "projectmap":
        return await _project(files, context)
    if kind == "audiosummary":
        from engine.tools.artifacts import audio_speak
        try:
            return await audio_speak.spoken(files, context, current_files)
        except audio_speak.Refused as refused:
            raise Refused(str(refused)) from None
    return files, ""


__all__ = ["Refused", "prepared", "request_of"]
