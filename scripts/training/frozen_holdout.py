"""
The FROZEN evaluation set of the fine-tuning (decision D110, export_trajectories.py): held-out chats of the owner
plus the reference of the coding-bench subset, written ONCE and never trained on.

  FrozenSet.load(folder)          the set already written (None: there is none yet)
  frozen.excludes(example)        an example of a held-out chat or with a held-out content hash
  select_holdout(examples, ...)   the examples of the held-out chats (deterministic by chat, its own salt); nothing
                                  while there are fewer than MIN_CHATS eligible chats (a tiny set measures nothing)
  write_frozen_set(folder, ...)   holdout.jsonl + frozen.json, read-only files; FrozenSetExists when the folder
                                  already holds a set: it is never overwritten
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

HOLDOUT, MANIFEST = "holdout.jsonl", "frozen.json"
MIN_CHATS = 20
HOLDOUT_SHARE = 0.1
SALT = "frozen-evaluation"                # a split of its own: independent of the train / validation seed


class FrozenSetExists(RuntimeError):
    """The frozen evaluation set is written once: a second write is refused."""


@dataclass
class FrozenSet:
    folder: Path
    chats: set[str] = field(default_factory=set)          # conversation hashes (meta.conversation)
    digests: set[str] = field(default_factory=set)        # example content hashes (meta.sha256)
    examples: list[dict] = field(default_factory=list)
    manifest: dict = field(default_factory=dict)

    @classmethod
    def load(cls, folder: Path | None) -> "FrozenSet | None":
        if folder is None or not (Path(folder) / MANIFEST).is_file():
            return None
        manifest = json.loads((Path(folder) / MANIFEST).read_text(encoding="utf-8"))
        lines = (Path(folder) / HOLDOUT).read_text(encoding="utf-8").splitlines()
        return cls(Path(folder), set(manifest["chats"]), set(manifest["digests"]),
                   [json.loads(line) for line in lines if line.strip()], manifest)

    def excludes(self, example: dict) -> bool:
        return example["meta"]["conversation"] in self.chats or example["meta"]["sha256"] in self.digests

    def summary(self, status: str) -> dict:
        return {"status": status, "folder": str(self.folder), "chats": len(self.chats), "examples": len(self.examples),
                "sha256": self.manifest.get("sha256"), "bench": self.manifest.get("bench", [])}


# --------------------------------------------------------------------------- #
# Selection and writing
# --------------------------------------------------------------------------- #

def held_out(conversation_hash: str, share: float = HOLDOUT_SHARE) -> bool:
    digest = hashlib.sha256(f"{SALT}:{conversation_hash}".encode()).hexdigest()
    return int(digest[:8], 16) / 0xFFFFFFFF < share


def select_holdout(examples: list[dict], share: float = HOLDOUT_SHARE, min_chats: int = MIN_CHATS) -> list[dict]:
    chats = {e["meta"]["conversation"] for e in examples}
    if len(chats) < min_chats or share <= 0:
        return []
    return [e for e in examples if held_out(e["meta"]["conversation"], share)]


def write_frozen_set(folder: Path, examples: list[dict], bench: list[dict]) -> FrozenSet:
    folder = Path(folder)
    if (folder / MANIFEST).exists() or (folder / HOLDOUT).exists():
        raise FrozenSetExists(f"the frozen evaluation set in {folder} is never overwritten")
    folder.mkdir(parents=True, exist_ok=True)
    body = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in examples)
    (folder / HOLDOUT).write_text(body, encoding="utf-8")
    manifest = {"created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "chats": sorted({e["meta"]["conversation"] for e in examples}),
                "digests": sorted(e["meta"]["sha256"] for e in examples), "examples": len(examples),
                "sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(), "bench": bench,
                "rule": "never trained on: every export leaves these chats, contents and bench tasks out"}
    (folder / MANIFEST).write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    for name in (HOLDOUT, MANIFEST):
        try:
            os.chmod(folder / name, 0o400)                 # read-only, owner only
        except OSError:
            pass
    return FrozenSet(folder, set(manifest["chats"]), set(manifest["digests"]), list(examples), manifest)
