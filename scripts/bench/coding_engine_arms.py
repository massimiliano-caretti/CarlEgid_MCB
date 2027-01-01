"""
The arms of coding_engine_ab.py: one engine serving one model file with one draft, read from a plan's `engines`, as the
client the recorded steps are asked through and as the settings a staging copy of CarlEgid runs whole tasks with. Both
come from the same entry, and llama-server is always started by CarlEgid's own LlamaCppBackend, so an arm is measured
as CarlEgid would run it.

    engines:
      llama_server: ~/.local/opt/.../llama-server
      files: {mtp9b: {path: model.gguf, id: file_id()}}
      arms:
        ollama-9b: {engine: ollama, model: qwen3.5:9b, expected: {load_s, prefill_tps, decode_tps}}
        llama-9b-mtp2: {engine: llama-server, model: qwen3.5-9b-mtp, file: mtp9b, draft: {type: mtp, n_max: 2}, ...}

extra_args are llama-server options written by hand: they come last on its command line, so a second --spec-type (a list
of types, "draft-mtp,ngram-simple") replaces the draft's own. A build that refuses it does not start: that arm is then
"not measured", never a stop of the run.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

ENGINES = ("ollama", "llama-server")
MIB = 1 << 20
# Every staging copy, whatever its arm: the llama.cpp backend present (the staging tool turns it off), and nothing that
# would choose another engine, leave a draft out or measure the GPU by itself
STAGING = ("features.disabled=[channels, automations, desktop, cameras, home, browser]", "engines.selector=false",
           "engines.calibration=false", "llamacpp.models=[]", "llamacpp.draft_rule=false")


@dataclass(frozen=True)
class EngineArm:
    name: str
    engine: str
    model: str
    gguf: str = ""
    thinking: bool = True
    draft: dict = field(default_factory=dict)
    extra_args: tuple[str, ...] = ()
    sets: tuple[str, ...] = ()                            # the arm's own settings, dotted.key=VALUE
    expected: dict = field(default_factory=dict)          # load_s, prefill_tps, decode_tps: the dry run's estimate only

    @property
    def local(self) -> bool:
        return self.engine == "llama-server"


def full(path: str) -> str:
    return os.path.expanduser(str(path))


def file_id(path: str) -> str:
    """A file's size and its first and last MiB, hashed: enough to tell two model files apart without reading 18 GB.
    "" when it is not there."""
    try:
        size = os.path.getsize(full(path))
        with open(full(path), "rb") as handle:
            found = hashlib.sha256(str(size).encode())
            found.update(handle.read(MIB))
            handle.seek(max(0, size - MIB))
            found.update(handle.read(MIB))
    except OSError:
        return ""
    return found.hexdigest()[:16]


def arms_of(plan: dict) -> dict[str, EngineArm]:
    """The plan's arms, in its order; ValueError says what is wrong."""
    engines = plan.get("engines") or {}
    files, found = engines.get("files") or {}, {}
    for name, item in (engines.get("arms") or {}).items():
        if item.get("engine") not in ENGINES or not item.get("model"):
            raise ValueError(f"engines.arms.{name}: engine one of {ENGINES}, and a model")
        local = item["engine"] == "llama-server"
        if local != (item.get("file") in files):
            raise ValueError(f"engines.arms.{name}: a llama-server arm names one of engines.files, an ollama arm none")
        if not local and (item.get("draft") or item.get("extra_args")):
            raise ValueError(f"engines.arms.{name}: a draft or extra_args only on llama-server")
        own = tuple(str(part) for part in item.get("sets") or ())
        taken = {part.partition("=")[0] for part in (*STAGING, *(plan["frozen"].get("carlegid_sets") or ()))}
        if any("=" not in part or part.partition("=")[0] in taken for part in own):
            raise ValueError(f"engines.arms.{name}.sets: each one dotted.key=VALUE, no key that every arm already gets")
        found[name] = EngineArm(name, item["engine"], item["model"], files[item["file"]]["path"] if local else "",
                                bool(item.get("thinking", True)), dict(item.get("draft") or {}),
                                tuple(str(part) for part in item.get("extra_args") or ()),
                                own, dict(item.get("expected") or {}))
    if not found:
        raise ValueError("engines.arms: at least one arm")
    return found


def missing_files(plan: dict) -> list[str]:
    """The files of the plan that are not the ones it was written on ([] = all there)."""
    engines = plan["engines"]
    wanted = {engines["llama_server"]: engines["llama_server_id"],
              **{item["path"]: item["id"] for item in engines["files"].values()}}
    return [f"{path}: {'not there' if not file_id(path) else 'another file (' + file_id(path) + ')'}"
            for path, known in wanted.items() if file_id(path) != known]


def local_model(arm: EngineArm, num_ctx: int) -> dict:
    """The arm's entry of llamacpp.local_models."""
    return {arm.model: {"gguf": full(arm.gguf), "context": num_ctx, "thinking": arm.thinking,
                        **({"draft": dict(arm.draft)} if arm.draft else {})}}


def staging_sets(arm: EngineArm, plan: dict) -> tuple[str, ...]:
    """What the arm's staging copy sets beside the bench's own settings (JSON is YAML)."""
    own = (f"llamacpp.binary={json.dumps(full(plan['engines']['llama_server']))}",
           f"llamacpp.local_models={json.dumps(local_model(arm, plan['frozen']['num_ctx']))}",
           f"llamacpp.extra_args={json.dumps(list(arm.extra_args))}") if arm.local else ("llamacpp.local_models={}",)
    return (*STAGING, *own, *(plan["frozen"].get("carlegid_sets") or ()), *arm.sets)


def backend(arm: EngineArm, plan: dict, data_dir: Path, ollama):
    """CarlEgid's own LlamaCppBackend serving the arm's file: it plans the GPU layers, starts and stops the server."""
    from dataclasses import replace

    from engine.core.settings import LlamaCppSettings
    from engine.llm.backends.llamacpp.backend import LlamaCppBackend

    num_ctx = plan["frozen"]["num_ctx"]
    settings = replace(LlamaCppSettings(), binary=full(plan["engines"]["llama_server"]), models=[],
                       local_models=local_model(arm, num_ctx), extra_args=list(arm.extra_args), draft_rule=False,
                       idle_timeout_s=3600)
    return LlamaCppBackend(settings, ollama, Path(data_dir), default_context=num_ctx)


__all__ = ["EngineArm", "STAGING", "arms_of", "backend", "file_id", "full", "local_model", "missing_files",
           "staging_sets"]
