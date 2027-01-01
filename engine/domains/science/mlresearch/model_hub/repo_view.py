"""
One repository as the Model Hub page shows it (UNS-9), put together from the Hub's answers kept in memory:

  view(repo, kind, room)        the repository's facts (hf_api.info), its quantisation choices (quants.py), the
                                shape its memory estimate needs (config.json of the repo, else of its base model:
                                two small files at most; or the GGUF header read on request), the running estimate of
                                every choice for this computer and the usual GPUs (fit.py), the fine-tuning estimate
                                of an unquantised repo, its custom code (auto_map, .py files) and pickle-format files
  read_header(repo, file, room) the first megabytes of one GGUF (a Range request) when no config gives the shape
  known(repo, kind)             the info the page read last (a download's consent is made from it: the commit and
                                the checksums the owner saw)

What the Hub answered is kept KEEP_S seconds for at most KEEP repositories (memory only), so changing the view
asks the Hub nothing again.
"""

from __future__ import annotations

import json
import time
from collections import OrderedDict
from typing import Any

from engine.domains.science.mlresearch.model_hub import fit, gguf_head, hf_api, quants

KEEP = 32
KEEP_S = 30 * 60
HEADER_BYTES = 8 * 1024 * 1024
CODE_SUFFIXES = (".py",)
PICKLE_SUFFIXES = (".bin", ".pt", ".pth", ".ckpt", ".pkl", ".pickle", ".joblib")
_kept: "OrderedDict[tuple[str, str], dict]" = OrderedDict()


def _keep(key: tuple[str, str], entry: dict) -> dict:
    _kept[key] = {**entry, "at": time.time()}
    _kept.move_to_end(key)
    while len(_kept) > KEEP:
        _kept.popitem(last=False)
    return _kept[key]


def known(repo: str, kind: str = "model") -> dict | None:
    entry = _kept.get((hf_api.kind_of(kind), repo))
    if entry and time.time() - entry["at"] <= KEEP_S:
        return entry
    return None


async def _config(info: dict) -> tuple[dict, str]:
    """(config.json, where it came from): the repo's own, else its base model's ({} when neither has one)."""
    names = {row["name"] for row in info["files"]}
    sources = [(info["repo"], info["sha"] or "main")] if "config.json" in names else []
    if info.get("base_model") and hf_api.REPO.fullmatch(info["base_model"]) and info["base_model"] != info["repo"]:
        sources.append((info["base_model"], "main"))
    for repo, revision in sources:
        try:
            text = await hf_api.small_file(repo, "config.json", revision, cap=256 * 1024)
            data = json.loads(text)
            if isinstance(data, dict):
                return data, repo
        except (hf_api.HubError, ValueError):
            continue
    return {}, ""


async def load(repo: str, kind: str = "model", revision: str = "") -> dict:
    """The Hub's answers for a repository (asked again only when not kept)."""
    kind, repo = hf_api.kind_of(kind), hf_api.repo_id(repo)
    entry = known(repo, kind)
    if entry and (not revision or revision in (entry["info"]["sha"], entry.get("revision"))):
        return entry
    info = await hf_api.info(repo, kind, revision)
    config, source = (await _config(info)) if kind == "model" else ({}, "")
    return _keep((kind, repo), {"info": info, "config": config, "config_from": source, "header": None,
                                "revision": revision or "main"})


def _shape_info(entry: dict) -> tuple[dict, str]:
    if entry.get("header") and entry["header"].get("model_info"):
        return entry["header"]["model_info"], "gguf header"
    if entry.get("config"):
        return fit.info_from_config(entry["config"]), f"config.json of {entry['config_from']}"
    return {}, ""


def compose(entry: dict, room: fit.Room) -> dict:
    info = entry["info"]
    model_info, shape_from = _shape_info(entry)
    native = int(fit.shape_of(model_info)["context"] or info.get("gguf_context") or 0) if model_info else \
        int(info.get("gguf_context") or 0)
    offered = quants.choices(info["files"], info.get("params") or 0)
    for choice in offered["choices"]:
        choice["estimate"] = fit.estimate(choice["label"], choice["size"], info.get("params") or 0, model_info, native,
                                          room)
    weights = quants.weights(info["files"])
    tuning, full = {}, None
    if weights["files"] and info["kind"] == "model":
        full = fit.estimate("16-bit", weights["size"], info.get("params") or 0, model_info, native, room)
        if entry.get("config"):
            tuning = fit.fine_tuning(entry["config"], weights["size"], room)
    names = [row["name"] for row in info["files"]]
    return {"info": {key: value for key, value in info.items() if key != "files"}, "files": info["files"],
            "choices": offered["choices"], "projectors": offered["projectors"], "weights": weights,
            "weights_estimate": full, "fine_tuning": tuning, "shape_from": shape_from,
            "shape": fit.shape_of(model_info) if model_info else {}, "native_context": native,
            "custom_code": {"auto_map": info.get("auto_map") or {},
                            "python_files": [name for name in names if name.endswith(CODE_SUFFIXES)]},
            "pickle_files": [name for name in names if name.lower().endswith(PICKLE_SUFFIXES)],
            "header_needed": bool(offered["choices"]) and not model_info,
            "machine": {"gpu_mb": room.machine.gpu_total_mb, "gpu": room.machine.gpu_available,
                        "ram_mb": room.machine.ram_total_mb, "vram_reserve_mb": round(room.vram_reserve_mb)}}


async def view(repo: str, kind: str, room: fit.Room, revision: str = "") -> dict:
    return compose(await load(repo, kind, revision), room)


async def read_header(repo: str, name: str, room: fit.Room) -> dict:
    """The GGUF header of one file of a repository the page opened (HEADER_BYTES at most)."""
    entry = await load(repo, "model")
    row = next((f for f in entry["info"]["files"] if f["name"] == name), None)
    if row is None or not name.lower().endswith(".gguf"):
        raise hf_api.HubError(f"{name} is not a GGUF file of {repo}", 404)
    data = await hf_api.head_bytes(repo, name, entry["info"]["sha"] or "main", min(HEADER_BYTES, row["size"] or 1))
    try:
        entry["header"] = gguf_head.read_head(data)
    except ValueError as exc:
        raise hf_api.HubError(f"{name}: {exc}", 422) from None
    entry["header"]["file"], entry["header"]["bytes_read"] = name, len(data)
    result = compose(entry, room)
    result["header"] = {key: value for key, value in entry["header"].items() if key != "model_info"}
    return result


async def readme(repo: str, kind: str) -> str:
    entry = await load(repo, kind)
    if "README.md" not in {row["name"] for row in entry["info"]["files"]}:
        return ""
    return await hf_api.small_file(repo, "README.md", entry["info"]["sha"] or "main", kind, cap=256 * 1024)


def reset() -> None:
    _kept.clear()


def entry_info(repo: str, kind: str) -> dict[str, Any] | None:
    entry = known(repo, kind)
    return entry["info"] if entry else None
