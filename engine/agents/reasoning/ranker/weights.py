"""
The learned chooser's saved form (RSN-M3 -> RSN-M4): one JSON file, versioned and sealed by a digest.

  {"format", "contract_version", "feature_version", "library_versions": the method libraries it was trained on,
   "primary_models": the main models whose runs it learned from, "data_digest": the RSN-DATA rows' digest,
   "winner": fixed | constant | knn | logistic | mlp, "margin", "embedding_dim", "models": {name: its numbers},
   "report": training.train's report, "digest": sha256 of everything above}

load() refuses (None and why) a file that is missing, unreadable, of another format or contract, whose digest does not
match, or whose numbers are not finite or not shaped as the winner needs: the turn then keeps D (choose.py). A loaded
file is cached by its path, size and modification time.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

from engine.agents.reasoning.ranker import challengers
from engine.agents.reasoning.ranker.contract import CONTRACT_VERSION

WEIGHTS_FORMAT = 1
FILE = Path("reasoning") / "ranker" / f"weights.v{CONTRACT_VERSION}.json"
_cache: dict[str, tuple[tuple, Any, str]] = {}


def digest_of(payload: dict) -> str:
    body = {k: v for k, v in payload.items() if k != "digest"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def sealed(payload: dict) -> dict:
    return {**payload, "digest": digest_of(payload)}


def build(fitted: dict[str, Any], report: dict, *, feature_version: int, library_versions: list[str],
          primary_models: list[str], data_digest: str = "") -> dict:
    """The sealed payload of a training run (every fitted challenger kept, the winner named)."""
    winner = report["winner"]
    margin = float(getattr(fitted.get(winner), "margin", 0.0) or 0.0)
    mlp = fitted.get("mlp")
    return sealed({"format": WEIGHTS_FORMAT, "contract_version": CONTRACT_VERSION, "feature_version": feature_version,
                   "library_versions": sorted(set(library_versions)), "primary_models": sorted(set(primary_models)),
                   "data_digest": data_digest, "winner": winner, "margin": margin,
                   "embedding_dim": int(mlp.embedding_dim) if winner == "mlp" and mlp is not None else 0,
                   "models": {name: chooser.payload() for name, chooser in fitted.items()}, "report": report})


def save(path: Path, payload: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return path


def _finite(value: Any) -> bool:
    if isinstance(value, list):
        return all(_finite(v) for v in value)
    if isinstance(value, dict):
        return all(_finite(v) for v in value.values())
    return not isinstance(value, float) or math.isfinite(value)


def check(payload: Any) -> str:
    """Why the payload may not be used ("" = it may)."""
    if not isinstance(payload, dict):
        return "not a weights object"
    if payload.get("format") != WEIGHTS_FORMAT or payload.get("contract_version") != CONTRACT_VERSION:
        return "another format or feature contract"
    if payload.get("digest") != digest_of(payload):
        return "the digest does not match"
    winner = payload.get("winner")
    if winner not in challengers.NAMES:
        return "unknown winner"
    if winner != "fixed" and not isinstance((payload.get("models") or {}).get(winner), dict):
        return "the winner's numbers are missing"
    if not _finite(payload.get("models")) or not math.isfinite(float(payload.get("margin") or 0.0)):
        return "numbers that are not finite"
    return ""


def load(path: Path) -> tuple[Any, dict | None, str]:
    """(the winner's chooser, the payload, "") or (None, None, why). Cached by path, size and modification time."""
    try:
        stat = path.stat()
    except OSError:
        return None, None, "no weights"
    stamp = (stat.st_size, stat.st_mtime_ns)
    cached = _cache.get(str(path))
    if cached and cached[0] == stamp:
        chooser, payload = cached[1] if cached[1] else (None, None)
        return chooser, payload, cached[2]
    found: tuple[Any, dict | None, str]
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        reason = check(payload)
        if reason:
            found = (None, None, reason)
        else:
            winner = payload["winner"]
            chooser = challengers.from_payload(winner, (payload["models"] or {}).get(winner) or {},
                                               float(payload.get("margin") or 0.0))
            found = (chooser, payload, "")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        found = (None, None, f"weights not readable ({type(exc).__name__})")
    _cache[str(path)] = (stamp, (found[0], found[1]) if found[1] else None, found[2])
    return found
