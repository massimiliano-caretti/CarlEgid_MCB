"""
The Python packages of each feature (I217 M6): what a profile installs, and what is missing on this computer.

  PACKAGES                the distributions of requirements/engine.txt by feature (every one in exactly the features
                          that use it; core's are the engine's own); `required`: the feature's modules import it when
                          the engine starts, so without it the feature cannot run (measured: the engine started with
                          each package blocked, tests/tooling/test_profile_packages.py)
  distributions(names)    the distributions a set of features needs (core always), in engine.txt's order
  missing(feature)        its packages not installed here (importlib.util.find_spec: nothing is imported)
  unavailable(features)   {feature: missing required packages} for the features that cannot run here
  ELSEWHERE               the packages a feature uses in ANOTHER Python (the fine-tuning's training Python): never
                          in engine.txt nor in a profile lock, never installed by CarlEgid, never probed here; they
                          do not decide whether the feature runs (its plans, status and results need none of them),
                          the feature's doctor row probes them in that Python and names the missing ones

engine/core/features.py leaves an unavailable feature out of the running ones (never core): a missing package is the
feature listed as unavailable (GET /api/features, the doctor), never a failure inside a turn. The install side:
scripts/install/profile_locks.py writes requirements/engine-<profile>.lock.txt (the closure of a profile's packages,
pinned as in engine.lock.txt) and install_engine.sh / .ps1 --profile install one. Imports nothing of the engine.
"""

from __future__ import annotations

import functools
import importlib.util
from dataclasses import dataclass


@dataclass(frozen=True)
class Package:
    distribution: str                       # the name in requirements/engine.txt
    module: str                             # its import name (probed with find_spec)
    required: bool = False                  # imported when the engine starts with the feature on


def _p(distribution: str, module: str = "", required: bool = False) -> Package:
    return Package(distribution, module or distribution.lower().replace("-", "_"), required)


PACKAGES: dict[str, tuple[Package, ...]] = {
    "core": (_p("fastapi", required=True), _p("uvicorn", required=True), _p("starlette", required=True),
             _p("pydantic", required=True), _p("pydantic-core", "pydantic_core", True), _p("httpx", required=True),
             _p("PyYAML", "yaml", True), _p("numpy", required=True), _p("pillow", "PIL", True),
             _p("ddgs"), _p("mcp"), _p("jsonschema"), _p("cryptography"), _p("segno"), _p("PyJWT", "jwt")),
    "memory": (),
    "knowledge": (_p("pypdf"), _p("python-docx", "docx"), _p("python-pptx", "pptx"), _p("openpyxl"),
                  _p("icalendar")),
    "coding": (_p("jedi"), _p("tree-sitter-language-pack", "tree_sitter_language_pack"), _p("pytest"),
               _p("websockets")),
    "documents": (_p("pypdf"), _p("python-docx", "docx"), _p("python-pptx", "pptx"), _p("openpyxl")),
    "desktop": (_p("mss"),),
    "voice": (_p("faster-whisper", "faster_whisper"), _p("av"), _p("piper-tts", "piper"), _p("vosk")),
    "media": (_p("websockets", required=True),),       # ComfyUI's progress tracker (engine/integrations/comfyui)
    "cameras": (_p("av"),),
    "home": (_p("websockets"),),
    "browser": (),
    "api": (),
    "channels": (_p("pywebpush"), _p("py-vapid", "py_vapid"), _p("websockets")),
    "automations": (_p("caldav"), _p("icalendar")),
    "agents": (_p("packaging"), _p("pypdf"), _p("python-docx", "docx"), _p("openpyxl"), _p("icalendar"),
               _p("websockets"), _p("av")),
    "mcp": (),
    "backends": (),
    "finetuning": (_p("Jinja2", "jinja2"),),          # the synthetic data builder's templates; training itself: ELSEWHERE
}


@dataclass(frozen=True)
class Elsewhere:
    python_setting: str                     # the setting naming that Python ("" there = agent.python_executable)
    packages: tuple[Package, ...]           # required = a run cannot start without it


# The imports of scripts/training/lora_worker.py and lora_merge.py (bitsandbytes only for QLoRA / 8-bit optimizers;
# liger_kernel / unsloth only for their --backend; scripts/training/lora_backends.py)
ELSEWHERE: dict[str, Elsewhere] = {
    "finetuning": Elsewhere("mlresearch.python", (
        _p("torch", required=True), _p("transformers", required=True), _p("peft", required=True),
        _p("accelerate", required=True), _p("bitsandbytes"), _p("liger-kernel", "liger_kernel"), _p("unsloth"),
        _p("unsloth_zoo"))),
}


def distributions(features: set[str] | frozenset[str]) -> list[str]:
    """The distributions the features need (core's always), each once, core's first then in the features' order."""
    names: dict[str, None] = {}
    for feature, packages in PACKAGES.items():
        if feature == "core" or feature in features:
            names.update((package.distribution, None) for package in packages)
    return list(names)


@functools.lru_cache(maxsize=None)
def installed(module: str) -> bool:
    """The module can be imported here (find_spec of its top-level package: nothing imported; cached)."""
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def missing(feature: str) -> list[str]:
    """The feature's distributions not installed here."""
    return [package.distribution for package in PACKAGES.get(feature, ()) if not installed(package.module)]


def unavailable(features: set[str] | frozenset[str]) -> dict[str, list[str]]:
    """{feature: its REQUIRED distributions that are missing} for the features (core included) that cannot run here."""
    found = {}
    for feature in features:
        lacking = [p.distribution for p in PACKAGES.get(feature, ()) if p.required and not installed(p.module)]
        if lacking:
            found[feature] = lacking
    return found
