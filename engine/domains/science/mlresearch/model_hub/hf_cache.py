"""
The models already in the Hugging Face hub cache, READ ONLY (TODO item 25, model import and detection): the Training
page's catalogue (training/page_catalog.py) and the Model Hub's "On this computer" tab (local_models.py) list them as
base models where they are. Nothing in the cache is copied, moved, written or deleted, and no weight file is opened.

  hub_root()        HF_HUB_CACHE, else $HF_HOME/hub, else ~/.cache/huggingface/hub (huggingface_hub's own order)
  entries(root)     one entry per MODEL repository (models--<org>--<name>/; datasets-- and spaces-- are not models)

The cache layout: models--<org>--<name>/blobs/<hash> holds the bytes, snapshots/<commit>/ holds the repository's files
as links to ../../blobs/<hash>, refs/main holds the commit `main` points to. Per repository the snapshot taken is the
one refs/main names, else the most recent one. Each entry:

  repo, commit, ref ("main" or ""), folder (the snapshot path), size_bytes (every blob the snapshot links to, each
  link followed to its blob, each blob counted once: two names of one blob are one), safetensors / config / tokenizer, kinds (the weight formats seen), model_type
  (config.json's), incomplete (a *.incomplete blob: a download still running or cut; or a link without its blob),
  offered (config.json + safetensors and not incomplete: what the Training page may use)

Fast: the cache folder is listed once per call (one scandir); each repository is read again only when the times of
its folder, refs/, blobs/ or snapshots/ changed (kept in memory). A model taken for training still goes through the
model file scan (security/model_scan.before_load, tools/lora.py _scanned) exactly as any other local folder.
"""

from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Any

ORIGIN = "hf_cache"
MODELS_PREFIX = "models--"
INCOMPLETE = ".incomplete"
COMMIT = re.compile(r"^[0-9a-f]{40}$")
TOKENIZER_FILES = ("tokenizer.json", "tokenizer.model", "vocab.json", "vocab.txt", "spiece.model",
                   "sentencepiece.bpe.model", "tekken.json")
WEIGHT_KINDS = (".safetensors", ".gguf", ".bin", ".pt", ".pth", ".ckpt", ".onnx", ".h5", ".msgpack", ".npz")
MAX_REPOS = 400
MAX_FILES = 4000                       # files of one snapshot looked at (subfolders included)
MAX_CONFIG_BYTES = 1 << 20
_known: dict[str, tuple[tuple, dict[str, Any] | None]] = {}     # repo folder -> (its times, its entry)
_lock = threading.Lock()


def enabled(settings: Any) -> bool:
    """mlresearch.hf_cache_models (on when the settings do not say)."""
    ml = getattr(settings, "mlresearch", None)
    return bool(getattr(ml, "hf_cache_models", True))


def hub_root(environ: dict[str, str] | None = None) -> Path:
    env = os.environ if environ is None else environ
    if env.get("HF_HUB_CACHE"):
        return Path(env["HF_HUB_CACHE"]).expanduser()
    if env.get("HF_HOME"):
        return Path(env["HF_HOME"]).expanduser() / "hub"
    return Path("~/.cache/huggingface/hub").expanduser()


# --------------------------------------------------------------------------- #
# One repository
# --------------------------------------------------------------------------- #

def _mtime(path: Path) -> int:
    try:
        return os.stat(path).st_mtime_ns
    except OSError:
        return 0


def _times(repo: Path) -> tuple:
    return tuple(_mtime(path) for path in (repo, repo / "refs", repo / "blobs", repo / "snapshots"))


def _ref(repo: Path, name: str = "main") -> str:
    try:
        text = (repo / "refs" / name).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return ""
    return text if COMMIT.match(text) else ""


def _snapshot(repo: Path) -> tuple[Path | None, str]:
    """(the snapshot folder, "main" when refs/main named it)."""
    snapshots = repo / "snapshots"
    main = _ref(repo)
    if main and (snapshots / main).is_dir():
        return snapshots / main, "main"
    try:
        with os.scandir(snapshots) as listing:
            folders = [(item.stat().st_mtime_ns, item.name) for item in listing if item.is_dir()]
    except OSError:
        return None, ""
    return (snapshots / max(folders)[1], "") if folders else (None, "")


def _has_incomplete(repo: Path) -> bool:
    try:
        with os.scandir(repo / "blobs") as listing:
            return any(item.name.endswith(INCOMPLETE) for item in listing)
    except OSError:
        return False


def _files(snapshot: Path) -> tuple[dict[str, os.stat_result | None], bool]:
    """{relative name: the stat of what it points to (None: a link without its blob)}, truncated?"""
    found: dict[str, os.stat_result | None] = {}
    queue = [snapshot]
    while queue and len(found) < MAX_FILES:
        folder = queue.pop(0)
        try:
            items = list(os.scandir(folder))
        except OSError:
            continue
        for item in items:
            name = os.path.relpath(item.path, snapshot)
            if item.is_symlink():                      # to its blob (and on, when the blob is itself a link)
                try:
                    stat = os.stat(item.path)
                except OSError:                        # no blob behind it (or a loop of links)
                    found[name] = None
                    continue
                if not stat_is_dir(stat):
                    found[name] = stat                 # a linked folder is never entered
            elif item.is_dir(follow_symlinks=False):
                queue.append(Path(item.path))
            elif item.is_file(follow_symlinks=False):
                found[name] = item.stat(follow_symlinks=False)
            if len(found) >= MAX_FILES:
                break
    return found, bool(queue) or len(found) >= MAX_FILES


def stat_is_dir(stat: os.stat_result) -> bool:
    import stat as modes

    return modes.S_ISDIR(stat.st_mode)


def _model_type(snapshot: Path) -> str:
    try:
        path = snapshot / "config.json"
        if path.stat().st_size > MAX_CONFIG_BYTES:
            return ""
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    if not isinstance(config, dict):
        return ""
    text = config.get("text_config") if isinstance(config.get("text_config"), dict) else {}
    return str(config.get("model_type") or text.get("model_type") or "")


def repo_entry(repo: Path) -> dict[str, Any] | None:
    """The entry of one models--<org>--<name> folder (None: no snapshot)."""
    snapshot, ref = _snapshot(repo)
    if snapshot is None:
        return None
    files, truncated = _files(snapshot)
    blobs, size = set(), 0
    for stat in files.values():
        if stat is not None and (stat.st_dev, stat.st_ino) not in blobs:
            blobs.add((stat.st_dev, stat.st_ino))
            size += stat.st_size
    top = {name for name in files if os.sep not in name}
    kinds = sorted({Path(name).suffix.lower()[1:] for name in files if Path(name).suffix.lower() in WEIGHT_KINDS})
    missing = sorted(name for name, stat in files.items() if stat is None)
    incomplete = _has_incomplete(repo) or bool(missing)
    config = "config.json" in top and files.get("config.json") is not None
    safetensors = "safetensors" in kinds
    name = repo.name.removeprefix(MODELS_PREFIX).replace("--", "/", 1)
    return {"repo": name, "commit": snapshot.name, "ref": ref, "folder": str(snapshot), "size_bytes": size,
            "safetensors": safetensors, "config": config, "tokenizer": bool(top & set(TOKENIZER_FILES)),
            "kinds": kinds, "model_type": _model_type(snapshot) if config else "", "incomplete": incomplete,
            "missing": missing[:20], "truncated": truncated,
            "offered": config and safetensors and not incomplete, "origin": ORIGIN}


# --------------------------------------------------------------------------- #
# The cache
# --------------------------------------------------------------------------- #

def entries(root: Path | None = None) -> list[dict[str, Any]]:
    """Every model repository of the cache, by repo id (incomplete ones included, flagged)."""
    root = Path(root) if root is not None else hub_root()
    try:
        with os.scandir(root) as listing:
            repos = sorted(item.name for item in listing
                           if item.name.startswith(MODELS_PREFIX) and item.is_dir())[:MAX_REPOS]
    except OSError:
        return []
    found = []
    for name in repos:
        repo = root / name
        times = _times(repo)
        with _lock:
            known = _known.get(str(repo))
        if known and known[0] == times:
            entry = known[1]
        else:
            entry = repo_entry(repo)
            with _lock:
                _known[str(repo)] = (times, entry)
        if entry is not None:
            found.append(entry)
    return sorted(found, key=lambda entry: entry["repo"].lower())


def forget() -> None:
    """Drops what was kept (tests)."""
    with _lock:
        _known.clear()
