"""
One object the library does not know, built from Blender code the model writes (TODO_LIST OBJ-1): the attempts,
their checks and the cache. The model, Blender and the vision model come in as three callables, so this runs the
same with the real ones (engine/tools/media/scene3d_objects.py) and with fakes (the tests).

    built = await build_object(name, seed, root, ask, run, look=None, deadline=None)

  ask(prompt) -> answer                 the chat model (temperature 0, the request's seed)
  run(job_path, folder) -> run          blender_side/object_job.py in the task sandbox (runner.BlenderRun)
  look(preview, question) -> answer     the vision model on the preview (None: no preview check)

First the object's real size, asked alone (object_code.size_prompt: a short question a small model answers better
than inside a coding task); the code is asked for at that size and fitted to it. Then each attempt (at most
MAX_ATTEMPTS, and none started with less than MIN_SECONDS_LEFT before the deadline): the code of the answer, checked
(code_rules.py), run in Blender (object_job.py: measured, fitted, its preview rendered), the
preview read by the vision model. Whatever failed goes back to the model with its numbers for the next attempt: the
rule refused, the Blender error and its line, the proportions against SIZE, what the preview shows. An object that
passed is kept in <root>/<key>/ (code.py, object.json, preview.png, meta.json) and used as it is the next time the
same request comes (the same bytes: a second run is byte-identical); a failure is never kept, and the scene gets an
honest placeholder with the reason.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from engine.formats.scene3d import object_code
from engine.formats.scene3d.blender_side import code_rules

MAX_ATTEMPTS = 3
MIN_SECONDS_LEFT = 90.0
FILES = ("code.py", "object.json", "preview.png")


@dataclass
class Built:
    name: str
    key: str
    ok: bool = False
    size: tuple[float, ...] = ()
    path: Path | None = None              # object.json: the fitted mesh the scene uses
    sha256: str = ""
    preview: Path | None = None
    fixes: list[str] = field(default_factory=list)
    looked: bool | None = None            # the vision model said it looks right (None: not checked)
    attempts: int = 0
    cached: bool = False
    reason: str = ""                      # why it failed

    def note(self) -> str:
        """What the person is told (the answer's note): how it was made, or that a placeholder stands in."""
        if not self.ok:
            return (f"{self.name!r} is not in the object library and the Blender code the model wrote for it "
                    f"failed its checks ({self.reason}): drawn as a simple placeholder shape")
        size = " x ".join(f"{v:.3g}" for v in self.size)
        looked = {True: "its preview checked by the vision model", False: "",
                  None: "its preview not checked (no vision model)"}[self.looked]
        fixes = f"; fixed: {', '.join(self.fixes)}" if self.fixes else ""
        return (f"{self.name!r} is not in the object library: built by Blender code the model wrote (generated "
                f"geometry, not a library model; {size} m, origin at the bottom centre, front +X{fixes}; {looked})")


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def cached(name: str, seed: int, root: Path) -> Built | None:
    """The object an earlier identical request made, when its files are whole."""
    key = object_code.key(name, seed)
    folder = root / key
    try:
        meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
        sha = _sha(folder / "object.json")
    except (OSError, ValueError):
        return None
    if meta.get("sha256") != sha:
        return None
    preview = folder / "preview.png"
    return Built(name, key, True, tuple(meta.get("size") or ()), folder / "object.json", sha,
                 preview if preview.is_file() else None, list(meta.get("fixes") or ()), meta.get("looked"),
                 int(meta.get("attempts") or 0), cached=True)


def _error_problem(run: Any, code: str) -> str:
    """The Blender run's failure for the model: its message, and the code's own line when it names one."""
    failed = next((e for e in reversed(getattr(run, "events", []) or []) if e.get("event") == "error"), {})
    message = str(failed.get("message") or getattr(run, "error", "") or "Blender failed")
    line = int(failed.get("line") or 0)
    lines = code.splitlines()
    if 0 < line <= len(lines):
        return f"Blender stopped at line {line} (`{lines[line - 1].strip()[:120]}`): {message}"
    return message


def _job(folder: Path, seed: int, materials, preview: bool, size) -> Path:
    job = {"code": "code.py", "seed": int(seed), "materials": list(materials), "output": "object.json",
           "preview": "preview.png" if preview else "", "preview_px": 320, "samples": 24, "threads": 0,
           **({"size": list(size)} if size else {})}
    path = folder / "job.json"
    path.write_text(json.dumps(job, sort_keys=True, indent=1), encoding="utf-8")
    return path


def _keep(folder: Path, attempt: Path, built: Built) -> Built:
    """The attempt that passed becomes the request's object (meta.json last: a half copy is never read)."""
    for name in FILES:
        if (attempt / name).is_file():
            shutil.copyfile(attempt / name, folder / name)
    built.path = folder / "object.json"
    built.sha256 = _sha(built.path)
    built.preview = folder / "preview.png" if (folder / "preview.png").is_file() else None
    meta = {"name": built.name, "key": built.key, "size": list(built.size), "sha256": built.sha256,
            "fixes": built.fixes, "looked": built.looked, "attempts": built.attempts,
            "contract": object_code.PROMPT_VERSION}
    (folder / "meta.json").write_text(json.dumps(meta, sort_keys=True, indent=1), encoding="utf-8")
    for old in folder.glob("attempt_*"):
        shutil.rmtree(old, ignore_errors=True)
    return built


async def build_object(name: str, seed: int, root: Path, ask: Callable[[str], Awaitable[str]],
                       run: Callable[[Path, Path], Awaitable[Any]],
                       look: Callable[[Path, str], Awaitable[str]] | None = None, deadline: float | None = None,
                       materials=()) -> Built:
    """The object of the request (module docstring); never raises for the model's or Blender's failures."""
    root = Path(root).resolve()                   # Blender runs in the attempt's folder: absolute paths only
    found = cached(name, seed, root)
    if found is not None:
        return found
    key = object_code.key(name, seed)
    folder = root / key
    folder.mkdir(parents=True, exist_ok=True)
    built = Built(name, key)
    code, problems, doubt = "", [], ""
    size = object_code.parse_size(await ask(object_code.size_prompt(name)))     # None: the code's own SIZE
    for attempt_number in range(1, MAX_ATTEMPTS + 1):
        if deadline is not None and time.monotonic() > deadline - MIN_SECONDS_LEFT:
            built.reason = built.reason or "no time left for an attempt"
            break
        built.attempts = attempt_number
        request = (object_code.fix_prompt(name, code, problems) if problems
                   else object_code.prompt(name, materials, size))
        answer = await ask(request)
        code = object_code.extract(answer) or code
        if not object_code.extract(answer):
            problems = ["the answer had no ```python code block"]
            built.reason = problems[0]
            continue
        problems = code_rules.check(code)
        if problems:
            built.reason = "; ".join(problems)[:300]
            continue
        attempt = folder / f"attempt_{attempt_number}"
        shutil.rmtree(attempt, ignore_errors=True)
        attempt.mkdir(parents=True)
        (attempt / "code.py").write_text(code, encoding="utf-8")
        result = await run(_job(attempt, seed, materials, look is not None, size), attempt)
        if not result.ok or not (attempt / "object.json").is_file():
            problems = [_error_problem(result, code)]
            built.reason = problems[0][:300]
            continue
        made = next((e for e in result.events if e.get("event") == "built"), {})
        built.fixes = [str(f) for f in made.get("fixes") or ()]
        made_size = json.loads((attempt / "object.json").read_text(encoding="utf-8")).get("size")
        built.size = tuple(float(v) for v in (made_size or size or code_rules.declared_size(code)))
        built.looked = None
        if look is not None and (attempt / "preview.png").is_file():
            looks, why = object_code.verdict(await look(attempt / "preview.png", object_code.look_question(name)))
            built.looked = looks
            if looks is False:
                doubt = why
                problems = [f"the picture rendered from this code does not look like {name}: {why}"]
                built.reason = f"the vision model did not recognise it: {why}"[:300]
                continue
        built.ok = True
        return _keep(folder, attempt, built)
    built.ok = False
    if doubt and not built.reason:
        built.reason = f"the vision model did not recognise it: {doubt}"
    return built
