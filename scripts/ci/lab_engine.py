"""
An isolated CarlEgid engine for the evaluation lab's scripts (LAB-1: check_lab_gate.py, scripts/eval/lab_ab.py,
scripts/eval/lab_idle.py): the engine's services built in THIS process on a temporary data folder, never the live
engine's data, ports or model calls.

    with isolated_engine(offline=True, overrides={"agent.x": True}) as services:
        ...                                   # ChatRunner(services), scripted cases, replays

  offline=True   the versioned defaults only (config/settings.yaml, no local overlay: the same result on every
                 computer), Ollama and ComfyUI pointed at a closed port (the scripted model answers instead)
  offline=False  the owner's settings (with config/settings.local.yaml): the real model, for the live runs
  overrides      "section.name" -> value set in the raw configuration before it is built (an A/B arm's switch)

Always: no MCP connectors, no model warm-up, no turn-path warm-up, no heap freeze, no location lookup, no MCP-W; the
secrets key, the repository index and the program detection kept in the temporary folder. Call it before anything
reads the settings in this process (it sets CARLEGID_CONFIG): the scripts start it first.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Iterator

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CLOSED_PORT_URL = "http://127.0.0.1:9"        # the discard port: nothing answers, every call fails at once


def isolated_config(offline: bool, data_dir: Path, overrides: dict[str, Any] | None = None) -> dict:
    """The raw configuration of an isolated engine (module docstring)."""
    import yaml

    from engine.agents.lab.ab import set_dotted
    from engine.core.settings.config_files import load_raw_config

    versioned = ROOT / "config" / "settings.yaml"
    raw = (yaml.safe_load(versioned.read_text(encoding="utf-8")) if offline else load_raw_config(versioned)) or {}
    raw.setdefault("paths", {})["data_dir"] = str(data_dir)
    raw["mcp_servers"] = {}
    raw.setdefault("residency", {})["warm_up_default_model"] = False
    raw.setdefault("performance", {}).update(warm_turn_path=False, gc_freeze=False)
    raw.setdefault("location", {})["lookup"] = "off"
    raw.setdefault("integrations", {}).setdefault("mcp_web", {})["enabled"] = False
    raw.setdefault("server", {}).update(account_required=False, local_owner_proof="off")
    if offline:
        raw.setdefault("ollama", {})["base_url"] = CLOSED_PORT_URL
        raw.setdefault("comfyui", {})["base_url"] = CLOSED_PORT_URL
    for key, value in (overrides or {}).items():
        set_dotted(raw, key, value)
    return raw


@contextlib.contextmanager
def isolated_engine(offline: bool = True, overrides: dict[str, Any] | None = None) -> Iterator[Any]:
    """The services of an isolated engine (module docstring); the temporary folder is removed at the end."""
    import yaml

    folder = Path(tempfile.mkdtemp(prefix="carlegid-lab-"))
    services = None
    try:
        raw = isolated_config(offline, folder / "data", overrides)
        config = folder / "settings.yaml"
        config.write_text(yaml.safe_dump(raw, allow_unicode=True), encoding="utf-8")
        os.environ["CARLEGID_CONFIG"] = str(config)
        os.environ.pop("CARLEGID_LOCAL_CONFIG", None)
        os.environ["CARLEGID_SECRETS_KEY_FILE"] = str(folder / "secrets.key")
        os.environ["CARLEGID_REPO_INDEX_DIR"] = str(folder / "repo-index")
        os.environ.setdefault("CARLEGID_PROGRAM_AUTODETECT", "0")
        from engine.app.container import build_services
        from engine.core import settings as settings_module

        settings_module.get_settings.cache_clear()
        settings = settings_module.get_settings()
        services = build_services(settings)
        yield services
    finally:
        if services is not None:
            services.database.close()
        shutil.rmtree(folder, ignore_errors=True)
