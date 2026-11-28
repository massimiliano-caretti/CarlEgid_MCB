"""
Home Assistant YAML: read and write it without losing its own tags, show changes as a unified diff, keep a backup of
every version CarlEgid replaces.

Tags (!include, !include_dir_list / _named / _merge_list / _merge_named, !secret, !input, !env_var) are read as
Tagged values and written back unchanged: an included file is never inlined and a secret is never resolved (CarlEgid
never reads secrets.yaml). Keys keep their order.

Backups: data/homeassistant/backups/<kind>/<id>/<UTC timestamp>.yaml, one file per replaced version (never deleted
by CarlEgid; the owner can restore one through the agent, which shows the diff first).
"""

from __future__ import annotations

import difflib
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from engine.storage.output_names import free_file

HA_TAGS = ("!include", "!include_dir_list", "!include_dir_named", "!include_dir_merge_list",
           "!include_dir_merge_named", "!secret", "!input", "!env_var")
SAFE_ID = re.compile(r"[^A-Za-z0-9_\-]+")


@dataclass(frozen=True)
class Tagged:
    tag: str
    value: Any

    def __str__(self) -> str:
        return f"{self.tag} {self.value}"


class HALoader(yaml.SafeLoader):
    """SafeLoader that keeps Home Assistant's tags as Tagged values."""


class HADumper(yaml.SafeDumper):
    """SafeDumper that writes Tagged values back as tags, keeps the key order and indents lists HA's way."""

    def increase_indent(self, flow: bool = False, indentless: bool = False):
        return super().increase_indent(flow, False)


def _construct(loader: HALoader, node: yaml.Node) -> Tagged:
    if isinstance(node, yaml.ScalarNode):
        return Tagged(node.tag, loader.construct_scalar(node))
    if isinstance(node, yaml.SequenceNode):
        return Tagged(node.tag, loader.construct_sequence(node, deep=True))
    return Tagged(node.tag, loader.construct_mapping(node, deep=True))


def _represent(dumper: HADumper, data: Tagged) -> yaml.Node:
    if isinstance(data.value, list):
        return dumper.represent_sequence(data.tag, data.value)
    if isinstance(data.value, dict):
        return dumper.represent_mapping(data.tag, data.value)
    return dumper.represent_scalar(data.tag, str(data.value))


for _tag in HA_TAGS:
    HALoader.add_constructor(_tag, _construct)
HADumper.add_representer(Tagged, _represent)


def loads(text: str) -> Any:
    return yaml.load(text, Loader=HALoader)


def dumps(data: Any) -> str:
    if data is None:
        return ""
    return yaml.dump(data, Dumper=HADumper, sort_keys=False, allow_unicode=True, default_flow_style=False, width=120)


def includes(data: Any) -> list[str]:
    """Every !include target of a loaded document (to show what a configuration.yaml pulls in)."""
    found: list[str] = []
    if isinstance(data, Tagged):
        if data.tag.startswith("!include"):
            found.append(f"{data.tag} {data.value}")
        else:
            found += includes(data.value)
    elif isinstance(data, dict):
        for value in data.values():
            found += includes(value)
    elif isinstance(data, list):
        for value in data:
            found += includes(value)
    return found


def secrets_named(data: Any) -> list[str]:
    """Names of the !secret references (never their values)."""
    if isinstance(data, Tagged):
        return [str(data.value)] if data.tag == "!secret" else secrets_named(data.value)
    if isinstance(data, dict):
        return [name for value in data.values() for name in secrets_named(value)]
    if isinstance(data, list):
        return [name for value in data for name in secrets_named(value)]
    return []


def diff(old: Any, new: Any, name: str = "config") -> str:
    """Unified diff of two configurations as YAML ("" = identical)."""
    before = dumps(old).splitlines(keepends=True)
    after = dumps(new).splitlines(keepends=True)
    lines = difflib.unified_diff(before, after, f"{name} (current)" if old is not None else "/dev/null",
                                 f"{name} (proposed)", n=3)
    return "".join(lines)


def backup_version(data_dir: Path, kind: str, item_id: str, config: Any) -> Path:
    """Saves the version about to be replaced or removed; returns its path."""
    folder = Path(data_dir) / "homeassistant" / "backups" / SAFE_ID.sub("_", kind) / (SAFE_ID.sub("_", item_id) or "_")
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    target = free_file(folder, stamp, ".yaml", separator="-", mkdir=False)     # never overwrite an earlier backup
    target.write_text(dumps(config), encoding="utf-8")
    return target


def backups_of(data_dir: Path, kind: str, item_id: str) -> list[Path]:
    folder = Path(data_dir) / "homeassistant" / "backups" / SAFE_ID.sub("_", kind) / (SAFE_ID.sub("_", item_id) or "_")
    if not folder.is_dir():
        return []

    def order(path: Path) -> tuple[str, int]:            # newest first: timestamp, then the -2, -3... counter
        stamp, _, counter = path.stem.partition("-")
        return stamp, int(counter) if counter.isdigit() else 1
    return sorted(folder.glob("*.yaml"), key=order, reverse=True)
