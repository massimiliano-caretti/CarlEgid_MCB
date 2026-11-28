"""
The dry run's two files: the manifest (JSON: every entry old -> new with its owner, evidence, size and sha256, the
totals per destination, the databases that could not be read) and the list for the owner (Markdown, grouped by
destination: a person, CarlEgid, unattributed; then by kind of place, each file old -> new).
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from engine.maintenance.media_migration.plan import DUPLICATE, LISTED, Entry, person_label


def human(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"


def totals(entries: list[Entry]) -> dict[str, dict]:
    found: dict[str, dict] = defaultdict(lambda: {"files": 0, "bytes": 0, "listed_only": 0, "duplicates": 0})
    for item in entries:
        group = found[item.owner]
        group["files"] += 1
        group["bytes"] += item.size
        group["listed_only"] += item.action == LISTED
        group["duplicates"] += item.action == DUPLICATE
    return dict(found)


def manifest(entries: list[Entry], problems: list[str], data_dir: Path, comfy_root: Path | None) -> dict:
    return {"data_dir": str(data_dir), "comfyui": str(comfy_root or ""), "mode": "dry-run",
            "totals": totals(entries), "unattributed": sum(1 for item in entries if item.owner == "unattributed"),
            "unreadable_databases": problems, "entries": [item.as_dict() for item in entries]}


def _short(path: str, data_dir: Path, comfy_root: Path | None) -> str:
    for base, label in ((data_dir, "data"), (comfy_root, "ComfyUI")):
        if base is not None and path.startswith(str(base) + "/"):
            return f"{label}/{path[len(str(base)) + 1:]}"
    return path


def markdown(entries: list[Entry], problems: list[str], data_dir: Path, comfy_root: Path | None) -> str:
    lines = ["# Media migration: dry run", "",
             f"Nothing was moved. Data folder `{data_dir}`; ComfyUI `{comfy_root or 'not looked at'}`.",
             "Actions: move = moved with --write; duplicate = the same content is already there (the source goes to "
             "the Trash); listed = its feature still reads it there (not moved).", "", "## Totals", "",
             "| destination | files | size | listed only | duplicates |", "|---|---:|---:|---:|---:|"]
    summary = totals(entries)
    for owner, group in sorted(summary.items()):
        lines.append(f"| {person_label(data_dir, owner)} | {group['files']} | {human(group['bytes'])} | "
                     f"{group['listed_only']} | {group['duplicates']} |")
    lines.append(f"| **all** | {len(entries)} | {human(sum(item.size for item in entries))} | | |")
    if problems:
        lines += ["", "Databases that could not be read: " + "; ".join(problems)]
    grouped: dict[str, dict[str, list[Entry]]] = defaultdict(lambda: defaultdict(list))
    for item in entries:
        grouped[item.owner][item.kind].append(item)
    for owner in sorted(grouped):
        lines += ["", f"## {person_label(data_dir, owner)}", ""]
        for kind in sorted(grouped[owner]):
            items = grouped[owner][kind]
            lines += [f"### {kind} ({len(items)} files, {human(sum(item.size for item in items))})", ""]
            for item in items:
                lines.append(f"- `{_short(item.old, data_dir, comfy_root)}` -> `{_short(item.new, data_dir, comfy_root)}`"
                             f" ({human(item.size)}; {item.action}; {item.source})")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def write(target_base: Path, entries: list[Entry], problems: list[str], data_dir: Path,
          comfy_root: Path | None) -> tuple[Path, Path]:
    """<target_base>.json and <target_base>.md."""
    target_base.parent.mkdir(parents=True, exist_ok=True)
    as_json, as_md = target_base.with_suffix(".json"), target_base.with_suffix(".md")
    as_json.write_text(json.dumps(manifest(entries, problems, data_dir, comfy_root), indent=1, ensure_ascii=False),
                       encoding="utf-8")
    as_md.write_text(markdown(entries, problems, data_dir, comfy_root), encoding="utf-8")
    return as_json, as_md


__all__ = ["human", "manifest", "markdown", "totals", "write"]
