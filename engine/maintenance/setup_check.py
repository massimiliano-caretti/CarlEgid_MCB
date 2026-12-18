"""
The Setup check (EV-10, EV26-24): one owner-only card, in Settings > Health, made from what CarlEgid already
measures, with explained recommendations (engine/maintenance/setup_advice.py). Skippable, never blocking; nothing of
it runs at start-up, nothing is downloaded, no GPU job and no model call.

The facts (read_facts, cached FACTS_TTL_S seconds; "Check again" reads them anew):
  the model guide's own report (engine/llm/catalogue/model_catalogue.catalogue_report: the GPU and RAM, Ollama's
  installed models and their sizes, the fit of every catalogue model on this machine and the proposal per use, the
  same proposals computed again on the installed models only), Ollama tuning (ollama_tuning.check, cached by it),
  the doctor's disk check, the llama.cpp detection (cached by the backend), whether the engine calibration has
  measured this machine, and the WEB button of the asking user. A fact that cannot be read is None: unknown.

Applying a recommendation is the owner's click on it (apply): only a setting of setup_advice.APPLICABLE, written
through the guarded path of the other settings pages (engine/api/models_engines.write: that line of
config/settings.local.yaml, a backup first, the running settings changed at once) and only when the card still
proposes it. A setting already in the local file that the card did not write is the owner's own: never written
(shown as "your choice"). reset() takes back every value the card wrote that is still as it wrote it (the key leaves
settings.local.yaml, so settings.yaml's default applies again; a value changed by hand since stays) and shows the card
again. skip() folds the card into one line until it is shown again.

    data/setup_check.json   {"version": 1, "skipped_at": <seconds> | null,
                             "applied": {"<setting>": {"value": ..., "id": "<row>", "at": <seconds>}}}

Versions: no file or an unreadable one = nothing skipped or applied; unknown keys are kept when it is rewritten; a
newer version is read for what this one understands. The previous CarlEgid never reads it.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

from engine.core.i18n import msg
from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

FILE_NAME = "setup_check.json"
VERSION = 1
FACTS_TTL_S = 120.0
BACKUP_TAG = "setup_check"
_facts: dict[str, Any] = {"at": 0.0, "value": None}


class NotApplicable(ValueError):
    """The row is no longer a recommendation the card can apply (its facts or the settings changed)."""


# --------------------------------------------------------------------------- #
# The facts
# --------------------------------------------------------------------------- #

async def _catalogue(services: ModelAccess) -> dict[str, Any]:
    from engine.llm.catalogue.model_catalogue import USES, catalogue_report, propose

    report = await catalogue_report(services)
    machine = report["machine"]
    gpu = machine["gpu"]
    reserves = report.get("reserves_mb") or {}
    gpu_budget = max(0, gpu["total_mb"] - reserves.get("vram", 0)) if gpu["available"] else 0
    ram_budget = max(0, machine["ram_total_mb"] - reserves.get("ram", 0)) if machine["ram_total_mb"] else None
    entries = report["models"]
    return {
        "gpu": {"available": bool(gpu["available"]), "total_mb": gpu["total_mb"] or None, "names": gpu["names"]},
        "ram_total_mb": machine["ram_total_mb"] or None, "cpus": machine["cpus"] or None,
        "ollama": {"reachable": bool(report["ollama"]), "installed": report["installed"] if report["ollama"] else None,
                   "sizes_mb": report.get("installed_sizes_mb") or {}},
        "catalogue": {entry["name"]: {"uses": entry["uses"], "verdict": entry["fit"]["verdict"],
                                      "usable_ctx": entry["fit"].get("usable_ctx", entry["fit"]["num_ctx"]),
                                      "size_gb": entry["size_gb"], "installed": entry["installed"]}
                      for entry in entries},
        "proposals": report["proposals"],
        "installed_proposals": propose([entry for entry in entries if entry["installed"]]),
        "min_context": {use: spec["min_context"] for use, spec in USES.items()},
        "budget_mb": gpu_budget + ram_budget if ram_budget is not None else None,
    }


async def _tuning(services: ModelAccess, reachable: bool) -> dict[str, Any]:
    if not reachable:
        return {"status": None, "command": ""}
    from engine.llm.residency import ollama_tuning

    result = await ollama_tuning.check(services.ollama, services.settings.ollama.base_url)
    return {"status": result.get("status"), "command": str(result.get("command") or "")}


def _disk(data_dir: Path) -> dict[str, Any]:
    from engine.maintenance.doctor import disk_check

    found = disk_check(data_dir)
    params = found.get("detail_params") or {}
    return {"status": found["status"], "free_gb": params.get("free"), "total_gb": params.get("total")}


def _llamacpp(services: ModelAccess) -> bool | None:
    backend = getattr(services, "llamacpp", None)
    return None if backend is None else bool(backend.binary())


async def _part(name: str, read, default: Any) -> Any:
    """One fact; a failure is logged and the fact is unknown (never a reason for the card not to open)."""
    try:
        return await read()
    except Exception as exc:                          # noqa: BLE001
        logger.warning("Setup check: %s not read: %s", name, exc)
        return default


async def read_facts(services: ModelAccess, refresh: bool = False) -> dict[str, Any]:
    """The machine-wide facts (cached FACTS_TTL_S seconds; refresh = read again)."""
    import asyncio

    if not refresh and _facts["value"] is not None and time.monotonic() - _facts["at"] < FACTS_TTL_S:
        return _facts["value"]
    from engine.llm.engines.routing import calibrated
    from engine.llm.residency.gpu_memory import query_ram_memory

    settings = services.settings
    unknown = {"gpu": {"available": None}, "ram_total_mb": None, "cpus": None, "ollama": {"reachable": None},
               "catalogue": {}, "proposals": {}, "installed_proposals": {}, "min_context": {}, "budget_mb": None}

    async def catalogue() -> dict[str, Any]:
        return await _catalogue(services)

    facts = await _part("the model guide", catalogue, unknown)
    reachable = (facts.get("ollama") or {}).get("reachable") is True
    ram = await _part("the RAM", lambda: asyncio.to_thread(query_ram_memory), {})
    facts["ram"] = {"total_mb": facts.pop("ram_total_mb", None) or ram.get("total_mb") or None,
                    "available_mb": ram.get("available_mb") or None}
    facts["ollama"]["url"] = settings.ollama.base_url
    facts["tuning"] = await _part("Ollama tuning", lambda: _tuning(services, reachable), {"status": None})
    facts["disk"] = await _part("the disk", lambda: asyncio.to_thread(_disk, settings.paths.data_dir), {})
    llamacpp = await _part("llama.cpp", lambda: asyncio.to_thread(_llamacpp, services), None)
    engines = getattr(settings, "engines", None)
    facts["engines"] = {"llamacpp": llamacpp, "selector": bool(getattr(engines, "selector", False)),
                        "calibrated": calibrated()}
    facts["cpu_max_reread_s"] = getattr(settings.ollama, "cpu_max_reread_s", None)
    facts["read_at"] = time.time()
    _facts.update(at=time.monotonic(), value=facts)
    return facts


def forget() -> None:
    _facts.update(at=0.0, value=None)


# --------------------------------------------------------------------------- #
# The card's own file and the settings it may write
# --------------------------------------------------------------------------- #

def load_state(data_dir: Path) -> dict[str, Any]:
    try:
        raw = json.loads((Path(data_dir) / FILE_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    applied = raw.get("applied") if isinstance(raw.get("applied"), dict) else {}
    raw["applied"] = {key: entry for key, entry in applied.items() if isinstance(entry, dict) and "value" in entry}
    skipped = raw.get("skipped_at")
    raw["skipped_at"] = skipped if isinstance(skipped, (int, float)) and not isinstance(skipped, bool) else None
    raw["version"] = max(VERSION, raw.get("version") if isinstance(raw.get("version"), int) else VERSION)
    return raw


def save_state(data_dir: Path, state: dict[str, Any]) -> None:
    from engine.core.atomic_write import atomic_write

    atomic_write(Path(data_dir) / FILE_NAME, json.dumps(state, ensure_ascii=False, indent=1) + "\n")


def _paths() -> tuple[Path, Path]:
    from engine.app.launch import config_file
    from engine.core.settings.config_files import local_config_path

    base = config_file()
    return base, local_config_path(base)


def _local_values(local_path: Path, keys) -> dict[str, Any]:
    """The values the local settings file sets for `keys` (a key it does not name is absent)."""
    import yaml

    try:
        tree = yaml.safe_load(local_path.read_text(encoding="utf-8")) if local_path.exists() else {}
    except (OSError, yaml.YAMLError):
        tree = {}
    found = {}
    for key in keys:
        node: Any = tree if isinstance(tree, dict) else {}
        for part in key.split("."):
            node = node.get(part, KeyError) if isinstance(node, dict) else KeyError
        if node is not KeyError:
            found[key] = node
    return found


def config_of(settings: Any, state: dict[str, Any], local_path: Path) -> dict[str, Any]:
    from engine.maintenance.setup_advice import APPLICABLE

    router = getattr(settings, "router", None)
    memory = getattr(settings, "memory", None)
    values = {"router.fast_model": getattr(router, "fast_model", ""), "router.agent_model": getattr(router, "agent_model", ""),
              "ollama.default_model": settings.ollama.default_model, "ollama.keep_alive": settings.ollama.keep_alive,
              "memory.embedding_model": getattr(memory, "embedding_model", ""),
              "memory.embedding_server": getattr(memory, "embedding_server", "")}
    return {"router": bool(getattr(router, "enabled", False)), "values": values,
            "local": _local_values(local_path, APPLICABLE),
            "applied": {key: entry["value"] for key, entry in state["applied"].items()}}


# --------------------------------------------------------------------------- #
# The card and its actions
# --------------------------------------------------------------------------- #

async def card(services: ModelAccess, user_id: str | None, refresh: bool = False) -> dict[str, Any]:
    """GET /api/system/setup-check: the facts and the rows; a skipped card is one line and reads no fact."""
    import asyncio

    from engine.maintenance.setup_advice import advise, counts

    data_dir = services.settings.paths.data_dir
    state = await asyncio.to_thread(load_state, data_dir)
    base = {"skipped": state["skipped_at"] is not None, "skipped_at": state["skipped_at"],
            "applied": len(state["applied"])}
    if base["skipped"] and not refresh:
        return {**base, "facts": {}, "rows": [], "counts": counts([])}
    facts = dict(await read_facts(services, refresh=refresh))
    from engine.core.platform import net_block

    facts["web_blocked"] = net_block.blocked_for(user_id)
    config = await asyncio.to_thread(config_of, services.settings, state, _paths()[1])
    rows = advise(facts, config)
    return {**base, "facts": facts, "rows": rows, "counts": counts(rows)}


def _running(services: ModelAccess, key: str, value: Any) -> None:
    """A value given to the running services that keep their own copy (the router)."""
    router = getattr(services, "router", None)
    if router is not None and key in ("router.fast_model", "router.agent_model"):
        setattr(router, key.split(".", 1)[1], value)


async def apply(services: ModelAccess, user_id: str | None, row_id: str) -> dict[str, Any]:
    """Writes the row's value (NotApplicable when the card no longer proposes it), records it, the card again."""
    import asyncio

    from engine.api import models_engines
    from engine.maintenance.setup_advice import APPLICABLE

    settings = services.settings
    shown = await card(services, user_id)
    row = next((row for row in shown["rows"] if row["id"] == row_id), None)
    if row is None or row["state"] != "suggest" or row["value"] in (None, "") or row["setting"] not in APPLICABLE \
            or row["origin"] == "yours":
        raise NotApplicable(msg("This recommendation is no longer open: check again."))
    key, value = row["setting"], row["value"]
    await asyncio.to_thread(models_engines.write, settings, key, value, _paths()[1],
                            settings.paths.data_dir / "settings_backups")
    _running(services, key, value)

    def record() -> None:
        state = load_state(settings.paths.data_dir)
        state["applied"][key] = {"value": value, "id": row_id, "at": time.time()}
        save_state(settings.paths.data_dir, state)

    await asyncio.to_thread(record)
    return {**await card(services, user_id), "written": key, "restart": bool(row["restart"])}


async def reset(services: ModelAccess, user_id: str | None) -> dict[str, Any]:
    """Takes back the values the card wrote that are still as it wrote them, shows the card again. ValueError: the
    local file cannot be edited safely (nothing changed)."""
    import asyncio

    from engine.core.settings import load_raw_config
    from engine.core.settings.local_edit import remove_local_values

    settings = services.settings
    data_dir = settings.paths.data_dir
    base_path, local_path = _paths()

    def take_back() -> list[str]:
        state = load_state(data_dir)
        local = _local_values(local_path, state["applied"])
        mine = [key for key, entry in state["applied"].items() if key in local and local[key] == entry["value"]]
        if mine:
            remove_local_values([key.split(".") for key in mine], local_path, data_dir / "settings_backups", BACKUP_TAG)
            merged = load_raw_config(base_path)
            for key in mine:
                section, name = key.split(".", 1)
                value = (merged.get(section) or {}).get(name)
                setattr(getattr(settings, section), name, value)
                _running(services, key, value)
        state.update(applied={}, skipped_at=None)
        save_state(data_dir, state)
        return mine

    removed = await asyncio.to_thread(take_back)
    return {**await card(services, user_id), "removed": removed}


async def skip(services: ModelAccess, user_id: str | None, skipped: bool) -> dict[str, Any]:
    import asyncio

    data_dir = services.settings.paths.data_dir

    def mark() -> None:
        state = load_state(data_dir)
        state["skipped_at"] = time.time() if skipped else None
        save_state(data_dir, state)

    await asyncio.to_thread(mark)
    return await card(services, user_id)
