"""
The episode log: what was sent and what the game answered, deterministic (the same game, seed and policy give the
same bytes), so two runs compare by their digest and a failing run can be replayed command by command.

JSON lines, keys sorted: a header {"episode": {seed, game, project digest, godot, whitelist, limits, policy}}, one
line per command {"i", "cmd", "args", "ok", "error"?, "observation"?}, then {"outcome": {...}}. Kept out of it: wall
clock times (step_usec, seconds: in the report), and the frame's bytes (its SHA-256 only; frames are software
rendered and may differ between machines).

    project_digest(folder) -> str      SHA-256 over the project's files (paths and contents, symbolic links skipped)
    EpisodeLog(header)                 .command(cmd, args, answer), .finish(outcome), .text(), .digest(), .write(path)
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

SKIPPED = {".git", ".godot", ".carlegid_home", "__pycache__"}


def project_digest(folder: Path) -> str:
    digest = hashlib.sha256()
    for root, folders, files in os.walk(folder):
        folders[:] = sorted(name for name in folders if name not in SKIPPED)
        for name in sorted(files):
            path = Path(root) / name
            if path.is_symlink():
                continue
            digest.update(str(path.relative_to(folder)).encode("utf-8") + b"\0")
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def stable_observation(observation: dict) -> dict:
    """The observation as logged: the frame replaced by its digest."""
    kept = dict(observation)
    png = kept.pop("frame_png", None)
    if png:
        kept["frame_sha256"] = hashlib.sha256(png.encode("ascii")).hexdigest()
    return kept


class EpisodeLog:
    def __init__(self, header: dict):
        self.lines = [{"episode": header}]

    def command(self, cmd: str, args: dict, answer: dict) -> None:
        line = {"i": len(self.lines), "cmd": cmd, "args": args, "ok": bool(answer.get("ok"))}
        if answer.get("error"):
            line["error"] = str(answer["error"])
        if isinstance(answer.get("observation"), dict):
            line["observation"] = stable_observation(answer["observation"])
        self.lines.append(line)

    def finish(self, outcome: dict) -> None:
        self.lines.append({"outcome": outcome})

    def text(self) -> str:
        return "".join(json.dumps(line, sort_keys=True, separators=(",", ":")) + "\n" for line in self.lines)

    def digest(self) -> str:
        return hashlib.sha256(self.text().encode("utf-8")).hexdigest()

    def write(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.text(), encoding="utf-8")
        return path
