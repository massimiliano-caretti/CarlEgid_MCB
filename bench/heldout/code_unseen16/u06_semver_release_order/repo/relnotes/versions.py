"""Release versions as written in the tags (v1.2.3, 1.2.3-rc.1, 1.2.3+build.7)."""

from __future__ import annotations

import re
from dataclasses import dataclass

TAG = re.compile(r"^[vV]?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+([0-9A-Za-z.-]+))?$")


@dataclass(frozen=True)
class Version:
    major: str
    minor: str
    patch: str
    pre: str = ""
    build: str = ""

    def __str__(self) -> str:
        text = f"{self.major}.{self.minor}.{self.patch}"
        if self.pre:
            text += f"-{self.pre}"
        if self.build:
            text += f"+{self.build}"
        return text

    @property
    def is_prerelease(self) -> bool:
        return bool(self.pre)


def is_version(tag: str) -> bool:
    return TAG.match(tag.strip()) is not None


def parse_version(tag: str) -> Version:
    match = TAG.match(tag.strip())
    if not match:
        raise ValueError(f"not a version tag: {tag!r}")
    major, minor, patch, pre, build = match.groups()
    return Version(major, minor, patch, pre or "", build or "")


def sort_key(version: Version) -> tuple:
    return (version.major, version.minor, version.patch, version.pre)
