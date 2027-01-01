"""
Every third-party package the engine imports is declared (AR-28): requirements/engine.txt for what the engine needs,
or the OPTIONAL list below for what it uses only when installed. Scope: engine/ except engine/sandbox/helpers/ (those
scripts run in the agent's Python: requirements/agent.txt and the domain agents' Dependency declarations).

  - an import at module level and not inside try / except ImportError must be declared in engine.txt (the engine
    would not start without it): no allowlist;
  - any other import (inside a function, or guarded) is declared: in engine.txt, as an ENGINE dependency of a domain
    agent (engine/domains/framework/spec.Dependency, reported by the doctor), or in OPTIONAL with why it is optional;
  - OPTIONAL only shrinks: an entry nobody imports any more, or one now declared in engine.txt, fails.
Also: requirements/dev.txt and its lock hold the development tools, every lock pin is exact, and the install scripts
never download a model.
"""

from __future__ import annotations

import ast
import functools
import re
import sys
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REQUIREMENTS = ROOT / "requirements"
AGENT_SIDE = ROOT / "engine" / "sandbox" / "helpers"

# import name -> distribution name, where they differ (the rest: the same name, "-" and "_" alike)
DISTRIBUTION = {"PIL": "pillow", "yaml": "PyYAML", "docx": "python-docx", "pptx": "python-pptx",
                "faster_whisper": "faster-whisper", "piper": "piper-tts", "py_vapid": "py-vapid",
                "tree_sitter_language_pack": "tree-sitter-language-pack"}

# Files that run in another Python environment, with the requirements that hold their imports
OTHER_ENVIRONMENTS = {
    AGENT_SIDE: "the agent's Python (agent.python_executable): requirements/agent.txt + the agents' PYTHON dependencies",
    ROOT / "engine/llm/activation_steering/steer_core.py": "the steering worker (steering.python): requirements/optional.txt",
    ROOT / "engine/llm/activation_steering/worker.py": "the steering worker (steering.python): requirements/optional.txt",
    ROOT / "engine/llm/activation_steering/cli.py": "run with the steering worker's Python: requirements/optional.txt",
    # INF-7 / INF-8: the worker's own decode loop and INT4 GEMV (triton only on the first GEMV of a CUDA tensor)
    ROOT / "engine/llm/activation_steering/decode_loop.py": "the steering worker (steering.python)",
    ROOT / "engine/llm/activation_steering/decode_linears.py": "the steering worker (steering.python)",
    ROOT / "engine/llm/activation_steering/int4_gemv.py": "the steering worker (steering.python)",
    ROOT / "engine/llm/activation_steering/int4_triton.py": "the steering worker's Python with triton (a GPU)",
}

# Imported only inside a function or under try / except ImportError, used when installed, and not an ENGINE
# dependency of a domain agent (those are declared there: engine/domains/framework/spec.Dependency, the doctor lists
# them). name -> why it is optional. Only shrinks.
OPTIONAL = {
    "carlegid_probe_inputs": "LAB-3's property probe: the sibling module copied beside probe_script.py into the sandbox "
                             "scratch folder; inside the engine the package copy is imported (try / except ImportError)",
    "bpy": "Blender's own module: the 3D scene kits (formats/scene3d/blender_side) run inside Blender and import it "
           "inside their functions",
    "mathutils": "Blender's maths module, the same as bpy",
    "dbus_fast": "DESK-06's GNOME Wayland screen-sharing portal (engine/tools/desktop/screen_portal.py), imported inside "
                 "its functions; without it the capture falls back to the other backends",
    "bmesh": "Blender's mesh-editing module, the same as bpy (OBJ-1's object parts run inside Blender)",
    "FlagEmbedding": "reranker backend (knowledge/reranker.py), the fallback when sentence-transformers is missing",
    "sentence_transformers": "reranker backend (knowledge/reranker.py), off unless installed",
    "pygments": "code highlighting of the artifact kinds (assistant/artifacts/kinds/highlight.py), plain code without it",
    "asyncssh": "the remote SSH workspace's fallback when no ssh client is installed (engine/coding/remote/transport.py)",
    "astropy": "precise ephemerides / FITS headers when installed; built-in fallbacks otherwise",
    "brukeropus": "Bruker OPUS spectra reader, a format reported unsupported without it",
    "docling": "PDF layout extraction for the knowledge index, plain pypdf text without it",
    "extract_msg": "Outlook .msg mails in the knowledge index, skipped without it",
    "fitz": "PyMuPDF, a PDF page renderer for read_file(pages=...) when pdftoppm is missing; a text note without it",
    "cairo": "pycairo of the system Python that runs DESK-05's X11 overlay (tools/desktop/overlay_x11.py, a standalone "
             "program, never imported by the engine); without it the CarlEgid interface draws the ink",
    "gi": "PyGObject, the AT-SPI accessibility tree of the desktop (tools/desktop/accessibility.py); x, y clicks otherwise",
    "h5py": "single-cell .h5ad / HDF5 reading in the engine when installed (the agent's Python has it)",
    "httpx2": "installed with the mcp SDK (its HTTP client for OAuth discovery); httpx otherwise",
    "huggingface_hub": "installed with faster-whisper: looks a model up in the local cache, never downloads",
    "lz4": "LZ4 archives, reported unsupported without it",
    "matplotlib": "weather charts as images when installed; the text forecast otherwise",
    "msal": "Microsoft Teams channel (channels/teams.py): Graph tokens; the channel unavailable, the doctor says how to install",
    "mutagen": "audio tag reading / writing, reported unavailable without it",
    "nbformat": "validates a notebook the domain framework writes, when installed; plain JSON otherwise",
    "nibabel": "NIfTI medical volumes, reported unsupported without it",
    "opentelemetry": "opentelemetry-sdk: the OTLP export of the turns (telemetry.enabled, off by default); the doctor "
                     "says not installed and nothing is exported without it",
    "pillow_avif": "Pillow AVIF plugin, the format reported unsupported without it",
    "pillow_jxl": "Pillow JPEG XL plugin, the format reported unsupported without it",
    "playwright": "browser agent and SVG rendering when installed (its browser is downloaded only with the OK)",
    "py7zr": "7z archives when installed; the 7z program otherwise",
    "pyannote": "speaker diarization backend (pyannote.audio), off unless installed",
    "pyautogui": "desktop control backend, the other backends otherwise",
    "pydicom": "DICOM reading / anonymisation, reported unsupported without it",
    "pysam": "BAM / CRAM reading in the engine when installed (the agent's Python has it)",
    "rawpy": "camera RAW photos (installed 2026-10-09 in carlegid_tools), reported unsupported without it",
    "scipy": "an exact eigen-solver for the physics simulation, numpy fallback otherwise",
    "slack_sdk": "Slack channel's Socket Mode (channels/slack.py); polling of conversations.history without it",
    "sherpa_onnx": "speaker diarization backend (sherpa-onnx), off unless installed",
    "tifffile": "whole-slide / OME-TIFF reading, reported unsupported without it",
    "torch": "pyannote's runtime for speaker diarization, off unless installed",
    "tree_sitter": "installed with tree-sitter-language-pack (declared); the parser classes",
    "tree_sitter_languages": "the older grammar package, tried when tree-sitter-language-pack is missing",
    "zstandard": "Zstandard archives / compressed meshes, reported unsupported without it",
    "pyarrow": "the dataset import streams Parquet / Arrow in-process when installed; the training Python's helper "
               "converts them otherwise (mlresearch/dataset_import/sources.py)",
    "tokenizers": "the dataset import's token preview with the base model's own tokenizer; a labelled character "
                  "estimate otherwise (mlresearch/dataset_import/tokens.py)",
    "transformers": "the dataset import's token preview for a slow tokenizer (no tokenizer.json); the estimate "
                    "otherwise (mlresearch/dataset_import/tokens.py)",
}

ALWAYS_PRESENT = {"pip", "setuptools", "pkg_resources", "_pytest"}   # the installer's own, pytest's internals


def normalised(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def requirement_names(path: Path) -> set[str]:
    names = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line and not line.startswith("-"):
            names.add(normalised(re.split(r"[<>=!~;\[ ]", line, maxsplit=1)[0]))
    return names


def _catches_import_errors(handler: ast.ExceptHandler) -> bool:
    caught = handler.type
    names = [] if caught is None else [caught] if not isinstance(caught, ast.Tuple) else list(caught.elts)
    labels = {getattr(node, "id", getattr(node, "attr", "")) for node in names}
    return caught is None or bool(labels & {"ImportError", "ModuleNotFoundError", "Exception", "BaseException"})


BLOCKS = ("body", "handlers", "orelse", "finalbody", "cases")      # the statement lists of a node


def imports_of(path: Path) -> list[tuple[str, bool, bool, int]]:
    """(top-level package, at module level, guarded by try / except ImportError, line) of every absolute import."""
    tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
    found: list[tuple[str, bool, bool, int]] = []

    def visit(node: ast.AST, in_function: bool, guarded: bool) -> None:
        """Statements only (an import is a statement): bodies of functions, classes, blocks, handlers, cases."""
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            in_function = True
        modules = []
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            modules = [node.module]
        for module in modules:
            found.append((module.split(".")[0], not in_function, guarded, node.lineno))
        catches = isinstance(node, ast.Try) and any(_catches_import_errors(h) for h in node.handlers)
        for field in BLOCKS:
            for child in getattr(node, field, None) or ():
                visit(child, in_function, guarded or (catches and field == "body"))

    visit(tree, False, False)
    return found


def _elsewhere(path: Path) -> bool:
    if "builtin_skills" in path.parts and "evals" in path.parts:      # material of the skills' evaluations, never imported
        return True
    return any(path == other or other in path.parents for other in OTHER_ENVIRONMENTS)


@functools.lru_cache(maxsize=1)
def third_party_imports() -> dict[str, list[tuple[str, bool, bool]]]:
    """package -> [(file:line, at module level, guarded)] for every non-stdlib, non-engine import in scope."""
    local = {path.stem for path in (ROOT / "engine").rglob("*.py")} | {"engine", "__future__"}
    found: dict[str, list[tuple[str, bool, bool]]] = {}
    for path in sorted((ROOT / "engine").rglob("*.py")):
        if _elsewhere(path):
            continue
        for top, module_level, guarded, line in imports_of(path):
            if top in sys.stdlib_module_names or top in local or top in ALWAYS_PRESENT:
                continue
            found.setdefault(top, []).append((f"{path.relative_to(ROOT)}:{line}", module_level, guarded))
    return found


@functools.lru_cache(maxsize=1)
def _installed() -> dict[str, list[str]]:
    return metadata.packages_distributions()


def declared(top: str, names: set[str]) -> bool:
    candidates = {normalised(DISTRIBUTION.get(top, top))}
    candidates |= {normalised(dist) for dist in _installed().get(top, [])}
    return bool(candidates & names)


@functools.lru_cache(maxsize=1)
def agent_engine_dependencies() -> frozenset[str]:
    """Import names the domain agents declare as ENGINE dependencies (used inside CarlEgid when installed)."""
    from engine.domains.framework import registry
    from engine.domains.framework.spec import ENGINE

    return frozenset(target.split(".")[0] for agent in registry.all_agents() for dependency in agent.dependencies
            if dependency.kind == ENGINE for target in dependency.target.split("|"))


def test_every_engine_import_is_declared_or_optional():
    names = requirement_names(REQUIREMENTS / "engine.txt")
    found = third_party_imports()
    assert len(found) > 30                                            # the scan itself works
    required = {top: [where for where, module_level, guarded in sites if module_level and not guarded][:3]
                for top, sites in found.items()}
    missing = {top: sites for top, sites in required.items() if sites and not declared(top, names)}
    assert not missing, f"imported at module level without a guard, not in requirements/engine.txt: {missing}"
    by_agents = agent_engine_dependencies()
    undeclared = {top: [where for where, *_ in sites][:3] for top, sites in found.items()
                  if not declared(top, names) and top not in OPTIONAL and top not in by_agents}
    assert not undeclared, ("declare in requirements/engine.txt, or add to OPTIONAL (only for an import inside a "
                            f"function or under try / except ImportError) with the reason: {undeclared}")


def test_optional_list_only_shrinks():
    names, found = requirement_names(REQUIREMENTS / "engine.txt"), third_party_imports()
    unused = sorted(top for top in OPTIONAL if top not in found)
    assert not unused, f"no longer imported: remove from OPTIONAL: {unused}"
    by_agents = agent_engine_dependencies()
    now_declared = sorted(top for top in OPTIONAL if declared(top, names) or top in by_agents)
    assert not now_declared, f"declared in engine.txt or by a domain agent: remove from OPTIONAL: {now_declared}"


def test_the_scan_sees_module_level_guarded_and_lazy_imports(tmp_path):
    sample = tmp_path / "sample.py"
    sample.write_text("import alpha\ntry:\n    import beta\nexcept ImportError:\n    beta = None\n\n"
                      "def f():\n    import gamma.sub\n    try:\n        from delta import x\n    except Exception:\n"
                      "        pass\n", encoding="utf-8")
    assert imports_of(sample) == [("alpha", True, False, 1), ("beta", True, True, 3), ("gamma", False, False, 8),
                                  ("delta", False, True, 10)]


def test_jsonschema_and_packaging_are_declared():
    names = requirement_names(REQUIREMENTS / "engine.txt")
    assert {"jsonschema", "packaging"} <= names


def test_dev_requirements_and_their_lock():
    dev = requirement_names(REQUIREMENTS / "dev.txt")
    assert {"ruff", "import-linter"} <= dev
    pins = {}
    for line in (REQUIREMENTS / "dev.lock.txt").read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            name, _, version = line.partition("==")
            assert version and re.fullmatch(r"[0-9][0-9A-Za-z.+!-]*", version), line      # exact pins only
            pins[normalised(name)] = version
    assert dev <= set(pins)


def test_install_dry_run_plans_the_environments_and_the_locks(tmp_path):
    import subprocess

    conda = tmp_path / "conda"                    # a stand-in: no environment exists, the base is a temporary folder
    conda.write_text(f'#!/bin/sh\nif [ "$1" = info ]; then echo "{tmp_path}"; fi\nexit 0\n', encoding="utf-8")
    conda.chmod(0o755)
    done = subprocess.run(["bash", str(ROOT / "scripts" / "install" / "install_engine.sh"), "--dry-run", "--dev"],
                          capture_output=True, text=True, timeout=60, env={"PATH": "/usr/bin:/bin",
                                                                            "HOME": str(tmp_path),
                                                                            "CONDA_EXE": str(conda)})
    assert done.returncode == 0, done.stderr
    out = done.stdout
    assert f"+ {conda} env create -f {REQUIREMENTS / 'engine.conda.yml'}" in out
    assert f"+ {conda} env create -f {REQUIREMENTS / 'agent.conda.yml'}" in out
    assert f"{tmp_path}/envs/chatbot_llm/bin/python -m pip install -r {REQUIREMENTS / 'engine.lock.txt'}" in out
    assert f"{tmp_path}/envs/chatbot_agent/bin/python -m pip install -r {REQUIREMENTS / 'agent.lock.txt'}" in out
    assert f"-m pip install -r {REQUIREMENTS / 'dev.lock.txt'}" in out
    assert "== Optional system programs" in out and ("found    git" in out or "missing  git" in out)
    assert not (tmp_path / "envs").exists()       # a dry run changes nothing


def test_install_scripts_never_download_a_model():
    for name in ("scripts/install/install_engine.sh", "WINDOWS/support/install_engine.ps1"):
        text = (ROOT / name).read_text(encoding="utf-8").lower()
        assert "requirements" in text and "lock.txt" in text and "conda.yml" in text
        for forbidden in ("ollama pull", "ollama run", "huggingface-cli", "hf download", "snapshot_download",
                          "wget ", "curl "):
            assert forbidden not in text, (name, forbidden)
