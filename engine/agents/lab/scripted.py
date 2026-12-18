"""
Scripted cases (LAB-1): an SG-4 case whose model replies are written down, so the turn runs OFFLINE and
DETERMINISTICALLY through the real ChatRunner (the web chat's path: tools, permissions, files, checks, receipts) and
is compared with its baseline by code only. What they guard is the code around the model: the same replies must give
the same result on every version. One JSON file per case (docs/LAB.md):

  {"format": 1, "id": "lab-write-and-read", "kind": "scripted", "title": "...", "expect": "not_worse", "note": "",
   "source": {"request": "...", "options": {"effort": "fast", "language": "en"}, "chat": {}},
   "script": [{"content": "", "tool_calls": [{"name": "write_file", "arguments": {...}}]}, {"content": "Done."}],
   "set": "regression",         development | regression (the default) | unseen (EV-9, case_sets.py)
   "deny": [],                  tool names whose dialogs are refused (every other scripted call is allowed once)
   "baseline": {snapshot} | null}   recorded by `scripts/ci/check_lab_gate.py --record` (a case without one is
                                    reported "no baseline" and never blocks)

The repository's cases live in eval/lab/cases/ (the project's conquered capabilities, run by the release gate), the
user's own in <data_dir>/lab/<user>/cases/. Irreversible actions are refused as in every replay.

The scripted model (install) replaces the model calls of an isolated engine only (scripts/ci/lab_engine.py, or a
test's services): never the live engine's.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from engine.agents.runs.task_store.common import action_signature
from engine.core.settings.config_files import PROJECT_ROOT
from engine.core.service_views import ChatTurns

logger = logging.getLogger(__name__)

SCRIPTED_MODEL = "lab-scripted"
KIND_SCRIPTED, KIND_REPLAY = "scripted", "replay"
REPOSITORY_CASES = PROJECT_ROOT / "eval" / "lab" / "cases"
OVERRUN_TEXT = "(end of the script)"       # the answer of a model call the script did not foresee
CONTEXT = 8192


# --------------------------------------------------------------------------- #
# The scripted model
# --------------------------------------------------------------------------- #

def chunk(step: dict[str, Any]) -> dict[str, Any]:
    """One script step as the model's streamed reply (Ollama's chunk shape)."""
    message: dict[str, Any] = {"content": str(step.get("content") or "")}
    calls = [{"function": {"name": c["name"], "arguments": c.get("arguments") or {}}} for c in step.get("tool_calls") or []]
    if calls:
        message["tool_calls"] = calls
    return {"message": message, "done": True, "prompt_eval_count": 100, "eval_count": 20, "done_reason": "stop"}


class ScriptedModel:
    """chat_stream of an isolated engine: each call answers the next step of the script; past its end, a fixed text
    (counted in `overrun`: the engine asked the model more than the script foresaw)."""

    def __init__(self, script: list[dict[str, Any]]):
        self.script = list(script)
        self.calls = 0
        self.overrun = 0

    def __call__(self, model, messages, tools=None, think=None, options=None, **kwargs):
        if self.calls < len(self.script):
            step = self.script[self.calls]
        else:
            step = {"content": OVERRUN_TEXT}
            self.overrun += 1
        self.calls += 1

        async def stream():
            yield chunk(step)
        return stream()


def tool_names(script: list[dict[str, Any]]) -> list[str]:
    return sorted({c["name"] for step in script for c in step.get("tool_calls") or []})


def install(services: ChatTurns, script: list[dict[str, Any]]) -> ScriptedModel:
    """The isolated engine's model calls answered by the script: the scripted model with a fixed context, the tools
    the script calls offered (the model's choices frozen), every side call empty, no memory, recall or skills."""
    from engine.llm.catalogue.model_registry import ModelInfo

    model = ModelInfo(name=SCRIPTED_MODEL, capabilities=["tools"], context_length=CONTEXT)
    scripted = ScriptedModel(script)
    offered = [t for t in (services.tools.get(name) for name in tool_names(script)) if t is not None]

    async def get_model(name):
        return model if name == SCRIPTED_MODEL else None

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": CONTEXT}

    async def select(*args, **kwargs):
        return list(offered)

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Lab case"

    async def side_call(*args, **kwargs):
        return {"content": ""}

    services.models.get, services.models.list_models = get_model, nothing
    services.long_term_memory.search = nothing
    services.memory_planner.options_for = options_for
    services.tool_selector.select = select
    services.location.current = location
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.recall = None
    services.skills = None
    services.ollama.chat_stream = scripted
    services.ollama.chat = side_call
    services.ollama.embed = nothing
    return scripted


# --------------------------------------------------------------------------- #
# The cases
# --------------------------------------------------------------------------- #

def problems(case: Any) -> list[str]:
    """What makes a scripted case unusable ([] = usable)."""
    if not isinstance(case, dict):
        return ["not a JSON object"]
    found = []
    if not str(case.get("id") or "").strip():
        found.append("no id")
    if not str((case.get("source") or {}).get("request") or "").strip():
        found.append("no source.request")
    script = case.get("script")
    if not isinstance(script, list) or not script:
        found.append("no script")
    else:
        for index, step in enumerate(script):
            calls = step.get("tool_calls") if isinstance(step, dict) else None
            if not isinstance(step, dict) or (calls is not None and not isinstance(calls, list)):
                found.append(f"script[{index}] is not a step")
            elif any(not isinstance(c, dict) or not c.get("name") for c in calls or []):
                found.append(f"script[{index}] has a call without a name")
    if case.get("expect", "not_worse") not in ("not_worse", "same", "better"):
        found.append("expect: not_worse | same | better")
    if case.get("set", "regression") not in ("development", "regression", "unseen"):     # case_sets.SETS
        found.append("set: development | regression | unseen")
    return found


def load(folders: list[tuple[Path, str]]) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """(the usable cases with their origin and file, the unusable files with why) of the folders' *.json, in name
    order; a later folder's case with the same id replaces an earlier one."""
    cases: dict[str, dict[str, Any]] = {}
    broken = []
    for folder, origin in folders:
        for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
            try:
                case = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                broken.append({"file": str(path), "problem": f"unreadable: {exc}"[:200]})
                continue
            found = problems(case)
            if found:
                broken.append({"file": str(path), "problem": "; ".join(found)})
                continue
            cases[case["id"]] = {**case, "kind": KIND_SCRIPTED, "origin": origin, "file": str(path)}
    return list(cases.values()), broken


def allowed_signatures(case: dict[str, Any]) -> list[str]:
    """The scripted calls the case's turn may run (every one but the tools of "deny")."""
    denied = set(case.get("deny") or [])
    return sorted({action_signature(c["name"], c.get("arguments") or {}) for step in case["script"]
                   for c in step.get("tool_calls") or [] if c["name"] not in denied})


def source_of(case: dict[str, Any]) -> dict[str, Any]:
    """The case's ReplaySource dict, on the scripted model, its calls allowed by signature."""
    source = dict(case.get("source") or {})
    source.update(model=SCRIPTED_MODEL, allowed=allowed_signatures(case), title=case.get("title") or "",
                  options={k: v for k, v in (source.get("options") or {}).items() if k != "computer_access"})
    source.setdefault("recorded_options", True)
    return source


def write_case(path: Path, case: dict[str, Any]) -> None:
    """A case file as people read it (the loading fields left out)."""
    from engine.core.atomic_write import atomic_write

    kept = {k: v for k, v in case.items() if k not in ("origin", "file")}
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, json.dumps(kept, ensure_ascii=False, indent=1) + "\n")
