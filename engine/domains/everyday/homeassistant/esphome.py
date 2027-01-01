"""
ESPHome configurations, offline only: validating a node's YAML (`esphome config`) must not fetch anything from the
network unless the user said OK.

ESPHome downloads while it validates or compiles when the YAML names a remote source:

  external_components   `source: github://owner/repo@ref`, a git / https URL, `{type: git, url: ...}`  (git clone)
  packages              `github://owner/repo/file.yaml@ref` shorthand, `{url: ..., files: [...]}`        (git clone)
  file: (font, image,   `gfonts://Family@weight`, `https://...`, `mdi:` / `mdil:` / `memory:` icons,
  animation, audio...)  `{type: gfonts | web | mdi | mdil | memory, ...}`                               (download)
  micro_wake_word       a model given by URL, `github://`, or by bare name (fetched from the models repository)

remote_sources() lists them (also inside the local files the configuration pulls in with !include, never
secrets.yaml); the tool then asks the user through engine/domains/framework/online.py (ESPHOME_SOURCES, consent
required) and, without the OK, refuses naming what would be fetched. A configuration with no remote source runs
with offline_environment(): proxies pointing nowhere and git limited to local repositories, so a source this scan
does not know about fails instead of reaching the network. Local sources (`type: local`, local font and image files,
!include packages) keep working.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from engine.domains.framework.spec import OnlineService
from engine.domains.everyday.homeassistant.yaml_io import Tagged
from engine.domains.framework.domain_tool import DEAD_PROXY  # noqa: F401  (re-exported: the old import path)
from engine.domains.framework.domain_tool import offline_environment as closed_environment

ESPHOME_SOURCES = OnlineService(
    "esphome_sources", "ESPHome remote sources",
    "download the external components, packages, fonts, images or models an ESPHome configuration names",
    consent=True, note="GitHub, Google Fonts or the icon sets: the configuration's node name and sources are sent")
REMOTE_URL = re.compile(r"^\s*(?:(?:https?|git|ssh|github|gitlab|gfonts)://|git@)", re.I)
ICON_SOURCE = re.compile(r"^\s*(?:mdi|mdil|memory):", re.I)
REMOTE_FILE_TYPES = {"gfonts", "web", "mdi", "mdil", "memory", "http", "url", "git"}
MAX_INCLUDES = 40
MAX_INCLUDE_DEPTH = 6
MAX_INCLUDE_BYTES = 2 * 1024 * 1024


class ESPHomeLoader(yaml.SafeLoader):
    """SafeLoader that keeps every tag (!secret, !include, !lambda, !extend, !remove...) as a Tagged value."""


def _construct(loader: ESPHomeLoader, suffix: str, node: yaml.Node) -> Tagged:
    tag = "!" + suffix
    if isinstance(node, yaml.ScalarNode):
        return Tagged(tag, loader.construct_scalar(node))
    if isinstance(node, yaml.SequenceNode):
        return Tagged(tag, loader.construct_sequence(node, deep=True))
    return Tagged(tag, loader.construct_mapping(node, deep=True))


ESPHomeLoader.add_multi_constructor("!", _construct)


def load(text: str) -> Any:
    return yaml.load(text, Loader=ESPHomeLoader)


def _remote_text(value: Any) -> bool:
    return isinstance(value, str) and bool(REMOTE_URL.match(value))


def _items(value: Any) -> list:
    if isinstance(value, dict):
        return list(value.items())
    if isinstance(value, list):
        return [(str(index), item) for index, item in enumerate(value)]
    return []


def _component_source(where: str, item: Any) -> str:
    """The remote source of one external_components entry, or ""."""
    source = item.get("source") if isinstance(item, dict) else item
    if _remote_text(source):
        return f"{where}: {source} (git clone)"
    if isinstance(source, dict):
        kind = str(source.get("type") or "").lower()
        if kind != "local" and (source.get("url") or kind == "git"):
            return f"{where}: {source.get('url') or source} (git clone)"
    return ""


def _package_source(where: str, item: Any) -> str:
    if _remote_text(item):
        return f"{where}: {item} (git clone)"
    if isinstance(item, dict) and isinstance(item.get("url"), str):
        files = item.get("files")
        named = f" files {', '.join(str(f) for f in files)}" if isinstance(files, list) and files else ""
        return f"{where}: {item['url']}{named} (git clone)"
    return ""


def _file_source(where: str, value: Any) -> str:
    if isinstance(value, str):
        if _remote_text(value):
            return f"{where}: {value} ({'Google Fonts' if value.lower().startswith('gfonts') else 'download'})"
        if ICON_SOURCE.match(value):
            return f"{where}: {value} (icon set download)"
    if isinstance(value, dict):
        kind = str(value.get("type") or "").lower()
        if kind in REMOTE_FILE_TYPES or (kind != "local" and isinstance(value.get("url"), str)):
            what = value.get("url") or value.get("family") or value.get("icon") or kind
            return f"{where}: {kind or 'url'} {what} (download)"
    return ""


def _wake_word_model(where: str, value: Any) -> str:
    if isinstance(value, dict):
        return _file_source(where, value)
    if not isinstance(value, str) or not value.strip():
        return ""
    if _remote_text(value):
        return f"{where}: {value} (download)"
    if "/" not in value and "\\" not in value and not value.lower().endswith(".json"):
        return f"{where}: {value} (model fetched by name from the micro-wake-word models repository)"
    return ""


def _scan(data: Any, where: str, found: list[str], includes: list[tuple[str, Any]]) -> None:
    """Remote sources in a loaded document (and the !include targets met, for the caller to follow)."""
    if isinstance(data, Tagged):
        if data.tag == "!include":
            includes.append((where, data.value))
        else:
            _scan(data.value, where, found, includes)
        return
    for key, value in _items(data):
        here = f"{where}.{key}" if where else str(key)
        if not isinstance(data, dict):
            _scan(value, here, found, includes)
            continue
        if key == "external_components":
            for index, item in _items(value) if isinstance(value, list) else [("0", value)]:
                source = _component_source(f"{here}[{index}]", item)
                if source:
                    found.append(source)
        elif key == "packages":
            for name, item in _items(value):
                source = _package_source(f"{here}.{name}", item)
                if source:
                    found.append(source)
        elif key == "file":
            source = _file_source(here, value)
            if source:
                found.append(source)
                continue
        elif key == "model" and "micro_wake_word" in here:
            source = _wake_word_model(here, value)
            if source:
                found.append(source)
                continue
        _scan(value, here, found, includes)


def _include_path(base: Path, value: Any) -> Path | None:
    target = value.get("file") if isinstance(value, dict) else value
    if not isinstance(target, str) or not target.strip() or REMOTE_URL.match(target):
        return None
    path = Path(target.strip())
    return path if path.is_absolute() else base / path


def remote_sources(path: Path) -> list[str]:
    """
    Every remote source an ESPHome configuration (and the local files it !includes) would fetch, as
    "where: what (how)" lines; [] when it is local only. ValueError when the configuration itself cannot be read
    (the program reports YAML errors better: the caller still runs it, offline).
    """
    path = Path(path)
    found: list[str] = []
    seen: set[Path] = set()
    queue: list[tuple[Path, str, int]] = [(path, "", 0)]
    while queue and len(seen) < MAX_INCLUDES:
        current, prefix, depth = queue.pop(0)
        try:
            resolved = current.resolve()
        except OSError:
            continue
        if resolved in seen or resolved.name.lower() in ("secrets.yaml", "secrets.yml"):
            continue
        seen.add(resolved)
        try:
            if resolved.stat().st_size > MAX_INCLUDE_BYTES:
                continue
            data = load(resolved.read_text(encoding="utf-8", errors="replace"))
        except (OSError, yaml.YAMLError) as exc:
            if current is path:
                raise ValueError(f"{path.name}: not readable as YAML: {exc}") from exc
            continue                            # a broken included file: ESPHome itself reports it
        includes: list[tuple[str, Any]] = []
        lines: list[str] = []
        _scan(data, "", lines, includes)
        label = "" if current is path else f"{current.name} ({prefix}) "
        found += [label + line for line in lines]
        if depth < MAX_INCLUDE_DEPTH:
            for where, value in includes:
                target = _include_path(resolved.parent, value)
                if target is not None:
                    queue.append((target, where or current.name, depth + 1))
    return found


def offline_environment(base: dict[str, str] | None = None) -> dict[str, str]:
    """The program's environment with the network closed: every proxy variable set to a port that accepts nothing,
    no proxy exception, git allowed only local repositories, PlatformIO without its update checks."""
    return closed_environment(base, {"PLATFORMIO_SETTING_CHECK_PLATFORMIO_INTERVAL": "36500",
                                     "PLATFORMIO_SETTING_ENABLE_TELEMETRY": "No"})


def refusal(path: Path, sources: list[str], reason: str) -> str:
    """What the model tells the user when the fetch was not allowed: what would have been downloaded and how to make
    the configuration local."""
    listed = "\n".join(f"- {line}" for line in sources[:30])
    more = f"\n- ... and {len(sources) - 30} more" if len(sources) > 30 else ""
    return (f"Not validated: {Path(path).name} makes ESPHome download from the network, and CarlEgid keeps ESPHome "
            f"offline unless the user allows it. Nothing was fetched. It would download:\n{listed}{more}\n"
            "To validate offline, use local copies: external_components with `type: local` and a path, packages "
            "with !include, fonts and images as local files.\n" + reason)
