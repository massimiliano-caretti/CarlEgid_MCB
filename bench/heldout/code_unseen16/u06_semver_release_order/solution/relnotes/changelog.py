from __future__ import annotations

from pathlib import Path

from relnotes.tags import release_tags
from relnotes.versions import parse_version, tag_key


def ordered(tags: list[str], include_pre: bool = True) -> list[str]:
    """Newest first."""
    return sorted(release_tags(tags, include_pre), key=tag_key, reverse=True)


def render(tags: list[str], notes_dir: str | Path | None = None) -> str:
    lines = ["# Changelog", ""]
    for tag in ordered(tags):
        version = parse_version(tag)
        lines.append(f"## {version}{' (pre-release)' if version.is_prerelease else ''}")
        notes = Path(notes_dir, f"{tag}.md") if notes_dir else None
        if notes is not None and notes.is_file():
            lines.append(notes.read_text(encoding="utf-8").strip())
        else:
            lines.append("No notes.")
        lines.append("")
    return "\n".join(lines)
