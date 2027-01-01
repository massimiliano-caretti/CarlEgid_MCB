from __future__ import annotations

from pathlib import Path

from relnotes.versions import is_version, parse_version, tag_key


def read_tags(path: str | Path) -> list[str]:
    return [line.strip() for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def release_tags(tags: list[str], include_pre: bool = False) -> list[str]:
    """The version tags (other tags such as 'nightly' are skipped), pre-releases only when asked."""
    found = [tag for tag in tags if is_version(tag)]
    if not include_pre:
        found = [tag for tag in found if not parse_version(tag).is_prerelease]
    return found


def latest(tags: list[str], include_pre: bool = False) -> str | None:
    candidates = release_tags(tags, include_pre)
    return max(candidates, key=tag_key) if candidates else None
