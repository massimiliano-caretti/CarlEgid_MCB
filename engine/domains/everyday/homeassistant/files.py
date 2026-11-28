"""
Local Home Assistant files, read only (never changed here): what they contain, computed from the file itself.

  configuration.yaml / packages      integrations configured, !include targets, names of the !secret references
  automations.yaml / scripts.yaml /  count, ids / aliases, trigger platforms, services called, entities referenced
  scenes.yaml
  blueprints (blueprint: key)        name, domain, inputs, source URL
  Lovelace YAML / JSON (views:)      views, cards per view, card types
  ESPHome YAML (esphome: key)        node name, board / platform, components; `esphome config` validates it when the
                                     ESPHome program is installed (the tool runs it)
  .storage JSON                      key, version and what the data holds (auth files are never read; values of keys
                                     that look secret are masked)
  backup .tar                        backup.json / snapshot.json metadata (name, date, HA version, add-ons, folders,
                                     protected) and the members, listed WITHOUT extracting anything
  history / statistics CSV export    entities, rows, period and the computed summary of each entity (analysis.py)
secrets.yaml is never read: its values are passwords and tokens.
"""

from __future__ import annotations

import csv
import io
import json
import re
import tarfile
from collections import Counter
from pathlib import Path
from typing import Any

from engine.domains.everyday.homeassistant import yaml_io
from engine.domains.everyday.homeassistant.analysis import history_lines, parse_time, summarize_history
from engine.formats.common.budget import check_size

MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_LISTED = 60
# keys whose values are credentials (integration entries hold API keys, OAuth tokens, PSKs, webhook ids...)
SECRET_KEY = re.compile(r"(token|password|passwd|passcode|secret|api_?key|private_key|client_secret|refresh|"
                        r"encryption_key|access_key|psk|webhook_id|cookie|credential|(?:^|_)key$|(?:^|_)pin$)", re.I)
ENTITY_ID = re.compile(r"\b(?:light|switch|climate|cover|fan|media_player|vacuum|lock|scene|script|automation|"
                       r"sensor|binary_sensor|camera|alarm_control_panel|input_boolean|input_number|input_select|"
                       r"valve|water_heater|siren|person|device_tracker|notify|button|number|select)\.[a-z0-9_]+\b")


class FileProblem(ValueError):
    pass


def inspect(path: Path) -> str:
    path = Path(path)
    if path.name.lower() in ("secrets.yaml", "secrets.yml"):
        raise FileProblem("secrets.yaml holds passwords and tokens: CarlEgid never reads it")
    if not path.is_file():
        raise FileProblem(f"not a file: {path}")
    check_size(path, MAX_FILE_BYTES, FileProblem, "{name} is larger than {mb} MB")
    name = path.name.lower()
    if name.endswith((".tar", ".tar.gz", ".tgz")):
        return inspect_backup(path)
    if name.endswith(".csv"):
        return inspect_csv(path)
    if path.parent.name == ".storage":
        return inspect_storage(path)
    text = path.read_text(encoding="utf-8", errors="replace")
    if name.endswith(".json"):
        data = json.loads(text)
        if isinstance(data, dict) and {"key", "version", "data"} <= set(data):
            return inspect_storage(path)
        return describe(data, path.name)
    if name.endswith((".yaml", ".yml")):
        return describe(yaml_io.loads(text), path.name)
    raise FileProblem(f"{path.name}: not a Home Assistant format CarlEgid reads (YAML, JSON, .storage, .tar, CSV)")


def _entities(data: Any) -> list[str]:
    """Entity ids written in a document (the services it calls, "light.turn_on", are not entities)."""
    text = yaml_io.dumps(data) if not isinstance(data, str) else data
    return sorted(set(ENTITY_ID.findall(text)) - set(_services(data)))


def _services(items: Any) -> Counter:
    found: Counter = Counter()

    def walk(value):
        if isinstance(value, dict):
            for key in ("service", "action"):
                if isinstance(value.get(key), str) and "." in value[key]:
                    found[value[key]] += 1
            for inner in value.values():
                walk(inner)
        elif isinstance(value, list):
            for inner in value:
                walk(inner)
    walk(items)
    return found


def _platforms(triggers: Any) -> Counter:
    found: Counter = Counter()
    for trigger in triggers if isinstance(triggers, list) else [triggers] if triggers else []:
        if isinstance(trigger, dict):
            found[str(trigger.get("trigger") or trigger.get("platform") or "?")] += 1
    return found


def describe(data: Any, name: str) -> str:
    """What a Home Assistant YAML / JSON document is and holds."""
    lines: list[str] = []
    if isinstance(data, dict) and "esphome" in data:
        node = data.get("esphome") or {}
        platform = next((key for key in ("esp32", "esp8266", "rp2040", "bk72xx", "rtl87xx", "libretiny", "host")
                         if key in data), str(node.get("platform") or "?"))
        lines.append(f"{name}: ESPHome configuration of node \"{node.get('name', '?')}\" (platform {platform})")
        lines.append("components: " + ", ".join(k for k in data if k != "esphome")[:1500])
    elif isinstance(data, dict) and "blueprint" in data:
        meta = data.get("blueprint") or {}
        inputs = meta.get("input") or {}
        lines.append(f"{name}: blueprint \"{meta.get('name', '?')}\" for {meta.get('domain', '?')}")
        lines.append("inputs: " + ", ".join(str(k) for k in inputs)[:1500])
        if meta.get("source_url"):
            lines.append(f"source: {meta['source_url']}")
    elif isinstance(data, dict) and "views" in data:
        views = data.get("views") or []
        lines.append(f"{name}: Lovelace dashboard \"{data.get('title', '')}\" with {len(views)} views")
        for view in views[:MAX_LISTED]:
            cards = view.get("cards") or [c for s in view.get("sections") or () for c in s.get("cards") or ()]
            types = Counter(str(c.get("type", "?")) for c in cards if isinstance(c, dict))
            lines.append(f"- view \"{view.get('title', view.get('path', '?'))}\": {len(cards)} cards "
                         + ", ".join(f"{t} x{n}" for t, n in types.most_common()))
    elif isinstance(data, list) and data and all(isinstance(i, dict) for i in data) and any(
            k in data[0] for k in ("trigger", "triggers", "alias")) and not any("entities" in i for i in data):
        lines.append(f"{name}: {len(data)} automations")
        for item in data[:MAX_LISTED]:
            platforms = _platforms(item.get("triggers", item.get("trigger")))
            lines.append(f"- {item.get('id', '?')} \"{item.get('alias', '')}\": triggers "
                         + ", ".join(f"{p} x{n}" for p, n in platforms.items()) + "; services "
                         + ", ".join(_services(item.get("actions", item.get("action"))).keys()))
    elif isinstance(data, list) and data and all(isinstance(i, dict) and "entities" in i for i in data):
        lines.append(f"{name}: {len(data)} scenes")
        lines += [f"- {i.get('id', '?')} \"{i.get('name', '')}\": {len(i.get('entities') or {})} entities"
                  for i in data[:MAX_LISTED]]
    elif isinstance(data, dict) and data and all(isinstance(v, dict) and "sequence" in v for v in data.values()):
        lines.append(f"{name}: {len(data)} scripts")
        lines += [f"- script.{key} \"{value.get('alias', '')}\": services "
                  + ", ".join(_services(value.get("sequence")).keys()) for key, value in list(data.items())[:MAX_LISTED]]
    elif isinstance(data, dict):
        lines.append(f"{name}: configuration with {len(data)} top-level keys: " + ", ".join(map(str, data))[:1500])
    else:
        lines.append(f"{name}: {type(data).__name__} document")
    included = yaml_io.includes(data)
    if included:
        lines.append("includes: " + ", ".join(included[:MAX_LISTED]))
    secrets = yaml_io.secrets_named(data)
    if secrets:
        lines.append("secrets referenced (names only, values never read): " + ", ".join(sorted(set(secrets))))
    entities = _entities(data)
    if entities:
        lines.append(f"entities referenced ({len(entities)}): " + ", ".join(entities[:MAX_LISTED]))
    return "\n".join(lines)


def _mask(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: ("***" if SECRET_KEY.search(str(k)) else _mask(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [_mask(v) for v in value]
    return value


def inspect_storage(path: Path) -> str:
    if path.name.startswith(("auth", "onboarding")) or "auth" in path.name.split("."):
        raise FileProblem(f"{path.name} holds credentials: CarlEgid never reads it")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise FileProblem(f"{path.name} is not a .storage file")
    body = data.get("data")
    lines = [f"{path.name}: .storage key {data.get('key')}, version {data.get('version')}"
             + (f".{data.get('minor_version')}" if data.get("minor_version") else "") + " (read-only: Home Assistant "
             "owns this file; never edit it while HA runs)"]
    if isinstance(body, dict):
        for key, value in list(body.items())[:30]:
            size = f"{len(value)} items" if isinstance(value, (list, dict)) else repr(_mask({key: value})[key])[:80]
            lines.append(f"- {key}: {size}")
    preview = json.dumps(_mask(body), ensure_ascii=False)[:1500]
    lines.append("preview (secret-looking values masked): " + preview)
    return "\n".join(lines)


def inspect_backup(path: Path) -> str:
    """Metadata and members of a Home Assistant backup archive, without extracting anything."""
    try:
        archive = tarfile.open(path, "r:*")
    except tarfile.TarError as exc:
        raise FileProblem(f"{path.name} is not a readable tar archive: {exc}") from exc
    with archive:
        members = archive.getmembers()
        meta = {}
        for member in members:
            if member.isfile() and Path(member.name).name in ("backup.json", "snapshot.json") and member.size < 2_000_000:
                handle = archive.extractfile(member)
                if handle is not None:
                    try:
                        loaded = json.loads(handle.read().decode("utf-8", "replace"))
                    except ValueError:
                        loaded = {}
                    meta = loaded if isinstance(loaded, dict) else {}
                break
    lines = [f"{path.name}: Home Assistant backup" if meta else f"{path.name}: tar archive (no backup.json found)"]
    if meta:
        homeassistant = meta.get("homeassistant") or {}
        addons = meta.get("addons") or []
        lines.append(f"name \"{meta.get('name', '?')}\", date {meta.get('date', '?')}, type {meta.get('type', '?')}, "
                     f"protected (password) {bool(meta.get('protected'))}, compressed {meta.get('compressed', '?')}")
        if homeassistant:
            lines.append(f"Home Assistant {homeassistant.get('version', '?')}")
        if addons:
            lines.append("add-ons: " + ", ".join(f"{a.get('name', a.get('slug'))} {a.get('version', '')}".strip()
                                                 for a in addons if isinstance(a, dict)))
        if meta.get("folders"):
            lines.append("folders: " + ", ".join(map(str, meta["folders"])))
    lines.append(f"members ({len(members)}): " + ", ".join(
        f"{m.name} ({m.size // 1024} KB)" for m in members[:MAX_LISTED]))
    return "\n".join(lines)


def inspect_csv(path: Path) -> str:
    """A history export (entity_id, state, last_changed) summarised per entity; other CSV files described."""
    text = path.read_text(encoding="utf-8", errors="replace")
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows:
        raise FileProblem(f"{path.name} has no rows")
    headers = set(rows[0])
    if not {"entity_id", "state", "last_changed"} <= headers:
        return f"{path.name}: CSV with {len(rows)} rows, columns {', '.join(rows[0])}"
    by_entity: dict[str, list[dict]] = {}
    times = []
    for row in rows:
        by_entity.setdefault(row["entity_id"], []).append(row)
        try:
            times.append(parse_time(row["last_changed"]))
        except ValueError:
            continue
    if not times:
        raise FileProblem(f"{path.name}: no readable last_changed time")
    start, end = min(times), max(times)
    lines = [f"{path.name}: Home Assistant history export, {len(rows)} rows, {len(by_entity)} entities"]
    for entity_id, items in sorted(by_entity.items())[:MAX_LISTED]:
        lines += history_lines(summarize_history(entity_id, items, start, end))
    return "\n".join(lines)
