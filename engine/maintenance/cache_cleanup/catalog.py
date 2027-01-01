"""
What the cache cleanup may free: a closed list, nothing else can ever be named by the page.

Inside the data folder only the backup manifest's "exclude" stores that are caches, logs, results or regenerable
training files (engine/maintenance/backup_manifest.py: the source of truth). Every other exclude store is in
NEVER_OFFERED with its reason: tests/unit/maintenance/cache_cleanup/test_catalog.py fails when a store of the
manifest is in neither list, so a new store is never offered (or forgotten) silently.

Outside the data folder: ComfyUI's temporary files and output images (CarlEgid keeps its own copy of every image it
made), and the Hugging Face download chunks (xet). The Hugging Face models (hub) are shown, never freed: models are
not caches here, and anything inside a models folder (paths.models_dir, ~/00_MODELLI_LLM, Ollama's) is refused.

Groups: caches (rebuilt by themselves, chosen when the page opens), logs and results (the owner picks them), training
files rebuilt only by training again, outside (CarlEgid's helpers' folders) and protected (shown only).
Modes: whole = the folder or file moves as one Trash entry (a folder is made again, empty); children = each entry of
the folder is its own Trash entry, the ones written in the last RECENT_S seconds stay (in use); training = the
checkpoints / merged / gguf folders and .gguf files under data/training, each its own entry; info = never freed.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.core.i18n import mark
from engine.maintenance import backup_manifest

CACHES, LOGS, RESULTS, REBUILD, OUTSIDE, PROTECTED = "caches", "logs", "results", "rebuild", "outside", "protected"
GROUPS = (CACHES, LOGS, RESULTS, REBUILD, OUTSIDE, PROTECTED)
WHOLE, CHILDREN, TRAINING, INFO = "whole", "children", "training", "info"
RECENT_S = 600                       # an entry written this recently is in use: kept
MODELS_FOLDER = "~/00_MODELLI_LLM"   # the owner's models folder (README "Models"); never touched


@dataclass(frozen=True)
class Item:
    id: str
    group: str
    title: str
    what: str
    mode: str = WHOLE
    store: str = ""                  # its store of the data folder ("" = outside it)
    chosen: bool = False             # ticked when the page opens
    note: str = ""                   # what the owner should know before freeing it


def _data(store: str, group: str, mode: str, title: str, what: str, note: str = "") -> Item:
    return Item(f"data:{store}", group, title, what, mode, store, group == CACHES, note)


_RESULTS_NOTE = mark("Measurements you may still want to compare against")
ITEMS: tuple[Item, ...] = (
    _data("cache", CACHES, WHOLE, mark("File caches"),
          mark("Document summaries, photo and 3D previews, MIDI renders, the tools' embeddings: made again when needed")),
    _data("llamacpp_slots", CACHES, WHOLE, mark("llama.cpp saved prompts"),
          mark("Prompt caches llama.cpp saved: a long prompt is read once more")),
    _data("repo_index", CACHES, WHOLE, mark("Code search index"),
          mark("The index of the code folders: built again at the next code search")),
    _data("prompt_state", CACHES, WHOLE, mark("Prompt state of the chats"),
          mark("What each chat's prompt cache kept: rebuilt at its next turn")),
    _data("coding_evidence", CACHES, WHOLE, mark("Coding evidence"), mark("The checks' evidence of past coding turns")),
    _data("recipe_runs", CACHES, WHOLE, mark("Recipe step cache"), mark("Cached steps of recipe runs: run again when needed")),
    _data("scene3d_objects", CACHES, WHOLE, mark("3D objects built from code"),
          mark("Objects the model built in Blender for 3D scenes: built again when a scene needs them")),
    _data("scene3d_cache", CACHES, WHOLE, mark("3D object work files"),
          mark("The code and previews of those object builds: made again when needed")),
    _data("logs", LOGS, CHILDREN, mark("Engine logs"), mark("The engine's log files")),
    _data("traces", LOGS, CHILDREN, mark("Turn traces"), mark("What each turn did, step by step")),
    _data("comfyui.log", LOGS, WHOLE, mark("ComfyUI log"), mark("The log of the ComfyUI CarlEgid starts")),
    _data("llamacpp-server.log", LOGS, WHOLE, mark("llama.cpp server log"), mark("The log of the llama.cpp server")),
    _data("steering-worker.log", LOGS, WHOLE, mark("Steering worker log"), mark("The log of the steering worker")),
    _data("llamacpp-reranker.log", LOGS, WHOLE, mark("Reranker server log"),
          mark("The log of the llama.cpp server of the document reranker")),
    _data("expert_calls.jsonl", LOGS, WHOLE, mark("Expert calls log"), mark("The calls made to the expert models")),
    _data("bench", RESULTS, CHILDREN, mark("Benchmark results"), mark("Results of the benchmarks"), _RESULTS_NOTE),
    _data("eval", RESULTS, CHILDREN, mark("Evaluation results"), mark("Results of the evaluations"), _RESULTS_NOTE),
    _data("test_runs", RESULTS, CHILDREN, mark("Test runs"), mark("Saved runs of the test suite"), _RESULTS_NOTE),
    _data("verification", RESULTS, CHILDREN, mark("Verification results"), mark("Results of the code checks"),
          _RESULTS_NOTE),
    _data("ci", RESULTS, CHILDREN, mark("CI results"), mark("Results of the local CI stages"), _RESULTS_NOTE),
    _data("results", RESULTS, CHILDREN, mark("Other results"), mark("Other saved measurements"), _RESULTS_NOTE),
    Item("data:training", REBUILD, mark("Training checkpoints, merged models and GGUF files"),
         mark("Made again only by training again: the adapters, data and plans stay"), TRAINING, "training", False,
         mark("Rebuilt only by training again, which can take hours")),
    Item("comfyui:temp", OUTSIDE, mark("ComfyUI temporary files"), mark("Previews ComfyUI keeps while it works")),
    Item("comfyui:output", OUTSIDE, mark("ComfyUI output images"),
         mark("Every image ComfyUI saved: CarlEgid keeps its own copy of the ones it made"), note=mark(
             "Also the images you made in ComfyUI itself")),
    Item("hf:xet", OUTSIDE, mark("Hugging Face download chunks"),
         mark("Pieces of past downloads kept to speed up the next one")),
    Item("hf:hub", PROTECTED, mark("Hugging Face models"), mark("Downloaded models: never freed here"), INFO),
)
BY_ID: dict[str, Item] = {item.id: item for item in ITEMS}

# The manifest's exclude stores that are never offered, and why (test_catalog.py keeps this list complete)
NEVER_OFFERED: dict[str, str] = {
    **dict.fromkeys(("run", "mcp", "notify", "engines"), "runtime state of the running engine"),
    "deletion_snapshots": "the deletion guard's safety net",
    "session_containers.json": "the names of the running session containers: freeing it would leave them "
                               "running after the next start",
    "v1_events": "the /v1 webhook events not yet delivered: freeing them would lose the API clients' notices",
    "v1_python_sessions": "the working folders of live API Python sessions: they are removed when the session expires",
    "model_conversions": "a few bytes of measured conversion speeds (UNS-27): nothing worth freeing",
    "engine_calibration.json": "a few kilobytes of engine measurements and the owner's answers to their proposals: "
                               "freeing it would ask him again",
    "drafter_gain.json": "a few kilobytes of drafter measures per model and kind of request: freeing it would make the "
                         "calibration measure every drafter again on the GPU",
    **dict.fromkeys(("backups", "trash"), "the backups and the Trash themselves"),
    **dict.fromkeys(("files", "workspace", "recordings", "team_channels"), "the users' own files and media"),
    **dict.fromkeys(("models", "history", "steering", "secaudit", "biology", "knowledge_mail", "socialscience",
                     "MCP_W", "knowledge_connectors", "pyodide"),
                    "downloaded models, data and programs (a new download needs the owner's OK)"),
    **dict.fromkeys(("checkpoints", "worktrees", "chat_worktrees", "arenas", "forge_bot_worktrees", "environments",
                     "coding_harnesses"), "coding work areas: they may hold work not saved anywhere else"),
    "TEMPORARY_CHAT": "the temporary chats' own folders, removed when each chat ends",
    "technician": "the Linux technician's cases in progress (a fix waiting for its verification after a reboot) and "
                  "its offline kits (a new download needs the owner's OK)",
    "agent_bridge": "the log of the messages sent to other agents' chats (no texts): it keeps the hourly limit",
    "pgvector": "the optional local pgvector server's database (FEAT-22): stopped and removed with "
                "scripts/launch/pgvector_local.py --stop --remove, never by a cleanup while it may be serving",
    "desktop_agent": "the desktop session claim and its step journals (DESK-02): freeing them while a session runs "
                     "would let a second writer take the desktop",
    "games": "the play-test reports and step logs of the games (F070): small, kept to compare runs",
    "auth": "the failed sign-ins of the last minutes (SEC-5): freeing them would lift the limit on password guessing",
    "network_attempts.jsonl": "the WEB button's record of blocked network attempts: emptied from its own window "
                              "(Svuota), never by a cleanup",
    "sandbox": "the sandbox's seccomp filter and launcher (SEC-3): a few hundred bytes, written again at the next use",
    **dict.fromkeys(("chat_history.before_rename.sqlite3", "settings.local.yaml.before-trial-20261020"),
                    "copies the owner kept by hand"),
    **dict.fromkeys(("location_last.json", "llamacpp_calibration.json", "llamacpp_gpu_fit.json", "speculation_speeds.json",
                     "token_calibration.json",
                     "context_calibration.json", "context_growth.json", "context_needs.json", "strategy_speeds.json",
                     "stt_speed.json", "tool_call_stats.json", "tool_reliability.json", "harness_outcomes.json",
                     "model_tasks.json", "edit_stats.json", "side_steps.json", "solution_costs.json"),
                    "small measurements CarlEgid re-learns slowly: freeing them saves nothing"),
}


@dataclass
class Place:
    """An item for these settings: its root (file or folder) and, when it can never be freed, why."""
    item: Item
    root: Path
    protected: str = ""


def hf_home() -> Path:
    return Path(os.environ.get("HF_HOME") or "~/.cache/huggingface").expanduser()


def _root(item: Item, settings: Any) -> Path:
    data_dir = Path(settings.paths.data_dir)
    if item.store:
        return data_dir / item.store
    comfy = Path(getattr(getattr(settings, "comfyui", None), "root_dir", "") or "~/ComfyUI").expanduser()
    return {"comfyui:temp": comfy / "temp", "comfyui:output": comfy / "output",
            "hf:xet": Path(os.environ.get("HF_XET_CACHE") or hf_home() / "xet").expanduser(),
            "hf:hub": Path(os.environ.get("HF_HUB_CACHE") or hf_home() / "hub").expanduser()}[item.id]


def protected_roots(settings: Any) -> list[Path]:
    """The folders nothing is ever moved out of (resolved): the models folders and Ollama's model stores."""
    found = [Path(settings.paths.models_dir), Path(MODELS_FOLDER), Path("~/.ollama/models"),
             Path("/usr/share/ollama/.ollama/models")]
    if os.environ.get("OLLAMA_MODELS"):
        found.append(Path(os.environ["OLLAMA_MODELS"]))
    resolved: list[Path] = []
    for path in found:
        try:
            resolved.append(path.expanduser().resolve())
        except (OSError, RuntimeError):
            continue
    return resolved


def place_of(item_id: str, settings: Any) -> Place | None:
    """One item resolved for these settings (None: not in the catalog)."""
    item = BY_ID.get(item_id)
    if item is None:
        return None
    return Place(item, _root(item, settings), mark("Models are never freed here") if item.mode == INFO else "")


def places(settings: Any) -> list[Place]:
    """Every item resolved for these settings, in the catalog's order."""
    return [place for item in ITEMS if (place := place_of(item.id, settings)) is not None]


def manifest_excludes() -> set[str]:
    """The exclude stores of the backup manifest (what test_catalog.py checks the two lists against)."""
    return {store.name for store in backup_manifest.STORES if store.policy == backup_manifest.EXCLUDE}


def training_skips() -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The regenerable parts of data/training the manifest names (folder names anywhere, file suffixes)."""
    store = backup_manifest.BY_NAME["training"]
    return store.skip_any, store.skip_suffixes
