"""
The Setup check's advice (EV-10, EV26-24): deterministic code from facts already measured, never a model call.

advise(facts, config) -> one row per subject, in this order:

  ollama          Ollama answers (or the command that starts it)
  chat_model      the chat model (router.fast_model, ollama.default_model without the router)
  coding_model    the coding model (router.agent_model; only with the router)
  embedding_model memory.embedding_model installed (never changed here: a new one re-indexes every document)
  ollama_tuning   the 8-bit context cache of Ollama (the command of scripts/install/ollama_tuning.sh, to copy)
  keep_alive      a computer with little RAM: a model is not kept loaded for long after the last message
  hardware        the GPU found, or none (the models run on the CPU)
  calibration     a second engine on a GPU: measuring which one is faster is optional and costs a GPU benchmark
  offline         the WEB button is red: the download commands wait for it
  disk            the free space where the data is kept

A row: {id, state, reason, params, setting, current, value, command, restart, internet, origin}
  state   ok | suggest | yours | applied | unknown | info
            suggest   something to do: `value` for `setting` (an explicit click writes it) or a `command` to copy
            yours     the setting was set by hand: never overwritten, the advice is shown beside it
            applied   the value the Setup check wrote is in force (the reset takes it back)
            unknown   a fact is missing: said as unknown, never as zero or as fine
  reason  a code the interface explains in words, with `params` (the measured figures it cites)
  origin  of the setting's value: default (settings.yaml) | card (written by the Setup check) | yours

facts: what setup_check.read_facts gathered (the model guide's catalogue_report, Ollama tuning, the doctor's disk
check, the llama.cpp detection, the calibration state, the WEB button); any fact may be None = not known.
config: {"router": bool, "values": {setting: running value}, "local": {setting: the local file's value},
         "applied": {setting: the value the Setup check wrote}}.
"""

from __future__ import annotations

import re
from typing import Any

APPLICABLE = ("router.fast_model", "router.agent_model", "ollama.default_model", "ollama.keep_alive")
LOW_RAM_MB = 12 * 1024              # below it a computer is short of memory (an 8 GB laptop reports ~7.6 GB)
SHORT_KEEP_ALIVE = "5m"             # a low-memory computer frees a model 5 minutes after its last message
SHORT_KEEP_ALIVE_S = 600            # a keep_alive up to 10 minutes is fine there
STATES = ("suggest", "unknown", "yours", "info", "applied", "ok")
USABLE = ("fits_gpu", "split", "cpu")   # the model guide's proposal reasons that mean "it runs well enough here"


def _row(row_id: str, state: str, reason: str, **fields: Any) -> dict[str, Any]:
    row = {"id": row_id, "state": state, "reason": reason, "params": {}, "setting": "", "current": None,
           "value": None, "command": "", "restart": False, "internet": False, "origin": ""}
    row.update(fields)
    return row


def origin(key: str, config: dict) -> str:
    local = config.get("local") or {}
    if key not in local:
        return "default"
    applied = config.get("applied") or {}
    return "card" if key in applied and applied[key] == local[key] else "yours"


def installed(name: str, names: Any) -> bool:
    names = set(names or ())
    return bool(name) and (name in names or f"{name}:latest" in names or name.removesuffix(":latest") in names)


def seconds(value: Any) -> float | None:
    """Ollama's keep_alive in seconds: "30m", "1h", "90s", 300; a negative one = forever (inf); None: not readable."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float("inf") if value < 0 else float(value)
    match = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*(ms|s|m|h)?\s*", str(value or ""))
    if not match:
        return None
    number = float(match[1])
    if number < 0:
        return float("inf")
    return number * {"ms": 0.001, "s": 1, "m": 60, "h": 3600}.get(match[2] or "s", 1)


def verdict(name: str, use: str, facts: dict) -> str | None:
    """Where `name` runs here: gpu | split | cpu | too_big | short_context; None = not known (a model the guide does
    not list and whose size is not known)."""
    entry = (facts.get("catalogue") or {}).get(name) or (facts.get("catalogue") or {}).get(name.removesuffix(":latest"))
    if entry is not None:
        if entry["verdict"] == "too_big":
            return "too_big"
        if entry.get("usable_ctx") is not None and entry["usable_ctx"] < (facts.get("min_context") or {}).get(use, 0):
            return "short_context"
        return entry["verdict"]
    size = ((facts.get("ollama") or {}).get("sizes_mb") or {}).get(name)
    budget = facts.get("budget_mb")
    if size is not None and budget is not None and size > budget:
        return "too_big"
    return None


def _model_row(row_id: str, use: str, key: str, facts: dict, config: dict) -> dict[str, Any]:
    current = str((config.get("values") or {}).get(key) or "")
    where = origin(key, config)
    common = {"setting": key, "current": current, "origin": where}
    ollama = facts.get("ollama") or {}
    if ollama.get("reachable") is not True:
        return _row(row_id, "unknown", "ollama_down", **common)
    names = ollama.get("installed") or []
    have = installed(current, names)
    found = verdict(current, use, facts) if current else None
    if have and found not in ("too_big", "short_context"):
        state = "applied" if where == "card" else ("yours" if where == "yours" else "ok")
        return _row(row_id, state, "fits" if found else "fit_unknown", params={"model": current, "fit": found or ""},
                    **common)
    problem = "not_installed" if not have else found
    alternative = ((facts.get("installed_proposals") or {}).get(use) or {})
    # the best installed model of the use: one that runs well here; when the configured one cannot run at all, also
    # the smallest that runs (short of the use's context, still better than none)
    good = USABLE if problem == "short_context" else (*USABLE, "smallest")
    alt = alternative.get("model") if alternative.get("reason") in good else ""
    proposal = ((facts.get("proposals") or {}).get(use) or {}).get("model") or ""
    params = {"model": current, "fit": found or "", "alternative": alt or proposal}
    if found == "short_context":          # the figures of the guide's own fit: what it reads in time, what the use needs
        entry = (facts.get("catalogue") or {}).get(current) or {}
        params.update(context=entry.get("usable_ctx"), needed=(facts.get("min_context") or {}).get(use))
    if found == "too_big":
        params.update(size_mb=((facts.get("ollama") or {}).get("sizes_mb") or {}).get(current),
                      budget_mb=facts.get("budget_mb"))
    if where == "yours":                  # never overwritten: their own model made to work, or the advice beside it
        command = f"ollama pull {current}" if not have and current else ""
        params["download"] = current if command else ""
        return _row(row_id, "yours", problem, params=params, command=command, internet=bool(command), **common)
    # what to download: the configured model when it is known to run here, else the guide's proposal
    if not have:
        target = current if found in ("gpu", "split", "cpu") or not proposal else proposal
    else:
        target = proposal if proposal != current else ""
    if installed(target, names):
        target = ""                       # already here: nothing to download
    command = f"ollama pull {target}" if target else ""
    params["download"] = target
    if alt and alt != current:            # an installed model that runs here: usable at once, nothing to download
        return _row(row_id, "suggest", problem, params=params, value=alt, command=command,
                    internet=bool(command), **common)
    if not command:
        return _row(row_id, "info", problem, params=params, **common)
    return _row(row_id, "suggest", problem, params=params, command=command, internet=True, **common)


def _ollama(facts: dict) -> dict[str, Any]:
    ollama = facts.get("ollama") or {}
    if ollama.get("reachable") is True:
        return _row("ollama", "ok", "answers", params={"count": len(ollama.get("installed") or [])})
    if ollama.get("reachable") is False:
        return _row("ollama", "suggest", "not_answering", params={"url": ollama.get("url") or ""},
                    command="ollama serve")
    return _row("ollama", "unknown", "not_read")


def _embedding(facts: dict, config: dict) -> dict[str, Any]:
    key = "memory.embedding_model"
    current = str((config.get("values") or {}).get(key) or "")
    common = {"setting": key, "current": current, "origin": origin(key, config)}
    if (config.get("values") or {}).get("memory.embedding_server"):
        return _row("embedding_model", "ok", "server", **common)
    ollama = facts.get("ollama") or {}
    if ollama.get("reachable") is not True:
        return _row("embedding_model", "unknown", "ollama_down", **common)
    if installed(current, ollama.get("installed")):
        return _row("embedding_model", "ok", "installed", params={"model": current}, **common)
    return _row("embedding_model", "suggest", "not_installed", params={"model": current},
                command=f"ollama pull {current}", internet=True, **common)


def _tuning(facts: dict) -> dict[str, Any]:
    tuning = facts.get("tuning") or {}
    status = tuning.get("status")
    if status == "tuned":
        return _row("ollama_tuning", "ok", "tuned")
    if status == "not_tuned":
        return _row("ollama_tuning", "suggest", "not_tuned", command=str(tuning.get("command") or ""))
    return _row("ollama_tuning", "unknown", "not_readable")


def _keep_alive(facts: dict, config: dict) -> dict[str, Any]:
    key = "ollama.keep_alive"
    current = (config.get("values") or {}).get(key)
    where = origin(key, config)
    common = {"setting": key, "current": current, "origin": where}
    ram = (facts.get("ram") or {}).get("total_mb")
    if not ram:
        return _row("keep_alive", "unknown", "ram_unknown", **common)
    params = {"ram_gb": round(ram / 1024, 1), "keep_alive": str(current)}
    held = seconds(current)
    if ram >= LOW_RAM_MB or (held is not None and held <= SHORT_KEEP_ALIVE_S):
        state = {"card": "applied", "yours": "yours"}.get(where, "ok")
        return _row("keep_alive", state, "enough_ram" if ram >= LOW_RAM_MB else "short", params=params, **common)
    if where == "yours":
        return _row("keep_alive", "yours", "low_ram", params=params, **common)
    return _row("keep_alive", "suggest", "low_ram", params=params, value=SHORT_KEEP_ALIVE, restart=True, **common)


def _hardware(facts: dict) -> dict[str, Any]:
    gpu = facts.get("gpu") or {}
    if gpu.get("available") is True:
        return _row("hardware", "ok", "gpu", params={"vram_gb": round((gpu.get("total_mb") or 0) / 1024, 1),
                                                     "name": ", ".join(gpu.get("names") or []) or "?"})
    if gpu.get("available") is False:
        return _row("hardware", "info", "cpu_only", params={"seconds": int(facts.get("cpu_max_reread_s") or 0)})
    return _row("hardware", "unknown", "gpu_unknown")


def _calibration(facts: dict) -> dict[str, Any] | None:
    engines = facts.get("engines") or {}
    if (facts.get("gpu") or {}).get("available") is not True or engines.get("llamacpp") is not True:
        return None                       # one engine, or no GPU: nothing to compare
    if engines.get("calibrated"):
        return _row("calibration", "ok", "measured")
    return _row("calibration", "info", "not_measured" if engines.get("selector") else "optional")


def _offline(facts: dict) -> dict[str, Any] | None:
    return _row("offline", "info", "web_blocked") if facts.get("web_blocked") else None


def _disk(facts: dict) -> dict[str, Any]:
    disk = facts.get("disk") or {}
    params = {"free_gb": disk.get("free_gb"), "total_gb": disk.get("total_gb")}
    if disk.get("status") == "ok":
        return _row("disk", "ok", "enough", params=params)
    if disk.get("status") in ("warn", "fail"):
        return _row("disk", "suggest", "low", params=params)
    return _row("disk", "unknown", "not_read")


def advise(facts: dict, config: dict) -> list[dict[str, Any]]:
    """Every row (see the module docstring), the subjects in a fixed order."""
    router = bool(config.get("router"))
    rows = [_ollama(facts),
            _model_row("chat_model", "chat", "router.fast_model" if router else "ollama.default_model", facts, config),
            _model_row("coding_model", "coding", "router.agent_model", facts, config) if router else None,
            _embedding(facts, config), _tuning(facts), _keep_alive(facts, config), _hardware(facts),
            _calibration(facts), _offline(facts), _disk(facts)]
    return [row for row in rows if row is not None]


def counts(rows: list[dict[str, Any]]) -> dict[str, int]:
    return {state: sum(1 for row in rows if row["state"] == state) for state in STATES}
