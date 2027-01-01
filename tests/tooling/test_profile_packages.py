"""
Packaging per profile (I217 M6, D124: one package, a lock group per profile; engine/core/feature_packages.py,
scripts/install/profile_locks.py):

  - every distribution of requirements/engine.txt belongs to a feature and every feature has its packages entry;
  - the profile locks (requirements/engine-<profile>.lock.txt / .hashes.txt) are what profile_locks.py writes, hold
    the profile's packages and only engine.lock.txt's pins;
  - the INSTALL SMOKE TEST of each profile, offline: every distribution its lock does not hold is made missing (an
    import-blocking finder; find_spec answers "not installed"), then the engine starts in that profile (create_app,
    build_services, the real lifespan) and chats two turns; the test runner's own packages stay (pytest is how the
    child runs);
  - a full profile on a minimal install still starts: a feature whose REQUIRED package is missing is listed as
    unavailable (GET /api/features, the doctor's settings row) and left out, never a failure inside a turn;
  - install_engine.sh --profile installs the profile's lock group (dry run).
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from importlib import metadata
from pathlib import Path

import pytest

from engine.core import feature_packages
from engine.core.features import FEATURES

ROOT = Path(__file__).resolve().parents[2]
REQUIREMENTS = ROOT / "requirements"
sys.path.insert(0, str(ROOT / "scripts" / "install"))
import profile_locks  # noqa: E402

# The child runs through the test suite's helpers (network guard, isolated settings): pytest and its dependencies;
# and the installer's own (setuptools' hook is loaded with the interpreter)
HARNESS = {"pytest", "pluggy", "iniconfig", "packaging", "pygments", "pytest-asyncio", "setuptools", "wheel", "pip"}


def normalised(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _names(path: Path) -> set[str]:
    names = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line and not line.startswith("-"):
            names.add(normalised(re.split(r"[<>=!~;\[ ]", line, maxsplit=1)[0]))
    return names


def test_every_engine_requirement_belongs_to_a_feature():
    assert set(feature_packages.PACKAGES) == set(FEATURES)
    declared = {normalised(p.distribution) for packages in feature_packages.PACKAGES.values() for p in packages}
    assert declared == _names(REQUIREMENTS / "engine.txt")
    for packages in feature_packages.PACKAGES.values():
        for package in packages:
            assert feature_packages.installed(package.module), package    # this environment = the full install
    assert feature_packages.unavailable(set(FEATURES)) == {}
    full = feature_packages.distributions(set(FEATURES))
    assert len(full) == len(set(full)) and full[:3] == ["fastapi", "uvicorn", "starlette"]


def test_the_profile_locks_are_up_to_date_and_hold_their_packages():
    assert profile_locks.stale() == [], "run: python scripts/install/profile_locks.py"
    pins = profile_locks.pins()
    for profile in profile_locks.PROFILES:
        lock = _names(REQUIREMENTS / f"engine-{profile}.lock.txt")
        direct = {normalised(name) for name in
                  feature_packages.distributions(profile_locks.profile_features(profile))}
        assert direct <= lock <= set(pins), profile
        hashed = _names(REQUIREMENTS / f"engine-{profile}.hashes.txt")
        assert hashed == lock, profile
    assert _names(REQUIREMENTS / "engine-minimal.lock.txt") < _names(REQUIREMENTS / "engine-coding.lock.txt")


SMOKE = r"""
import asyncio, json, os, sys
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, os.getcwd())
BLOCKED = set(json.loads(sys.argv[3]))


class Missing:
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in BLOCKED:
            raise ModuleNotFoundError(f"No module named {name!r}", name=name)
        return None


sys.meta_path.insert(0, Missing())
import importlib.util
_find_spec = importlib.util.find_spec
importlib.util.find_spec = lambda name, package=None: None if name.split(".")[0] in BLOCKED else _find_spec(name, package)
os.environ.setdefault("CARLEGID_PROGRAM_AUTODETECT", "0")
from tests.support import network_guard
network_guard.install()
import tests.conftest as setup
folder = Path(sys.argv[1]); folder.mkdir(parents=True, exist_ok=True)
config = setup.write_isolated_config(folder)
config.write_text(config.read_text(encoding="utf-8") + f"\nfeatures:\n  profile: {sys.argv[2]}\n", encoding="utf-8")
os.environ["CARLEGID_CONFIG"] = str(config)
from engine.core import settings as settings_module
settings_module.get_settings.cache_clear()
settings = settings_module.get_settings()
settings.ensure_directories()
from engine.app.container import build_services
services = build_services(settings)
from tests.support.reliability_chat import MODEL, ScriptedModel, drain, final_chunk
from engine.llm.catalogue.model_registry import ModelInfo

async def model_of(name):
    return ModelInfo(name=MODEL, capabilities=["tools"], context_length=8192) if name == MODEL else None

async def nothing(*args, **kwargs):
    return []

async def num_ctx(*args, **kwargs):
    return {"num_ctx": 8192}

async def where():
    return SimpleNamespace(short=lambda: "")

async def title(*args, **kwargs):
    return "Title"

async def side(*args, **kwargs):
    return {"content": ""}

services.models.get, services.models.list_models = model_of, nothing
services.memory_planner.options_for, services.location.current = num_ctx, where
services.title_generator.generate, services.ollama.chat, services.ollama.embed = title, side, nothing
services.settings.memory.auto_extract = False
services.ollama.chat_stream = ScriptedModel([[final_chunk("One.")], [final_chunk("Two.")]])
from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
runner = ChatRunner(services)
chat = services.conversations.create_conversation(model=MODEL)

async def turns():
    for text in ("hello", "again"):
        await drain(runner.stream_turn(ChatTurnRequest(conversation_id=chat["id"], message=text, model=MODEL)))

asyncio.run(turns())
from fastapi.testclient import TestClient
from engine.main import create_app
with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:     # the real lifespan: jobs, warm-up, stop
    features = client.get("/api/features").json()
from engine.maintenance.doctor_capabilities import settings_check
print(json.dumps({"answers": [m["content"] for m in services.conversations.list_messages(chat["id"])
                              if m["role"] == "assistant"],
                  "loaded": sorted(n for n in sys.modules if n.split(".")[0] in BLOCKED),
                  "features": features, "doctor": settings_check(services)["detail"]}))
"""


def _blocked(kept: set[str]) -> list[str]:
    """The import names of every installed engine.lock.txt distribution outside `kept` (and the harness)."""
    gone = set(profile_locks.pins()) - kept - HARNESS
    names = {top for top, dists in metadata.packages_distributions().items()
             if any(normalised(dist) in gone for dist in dists)
             and not any(normalised(dist) in kept | HARNESS for dist in dists)}
    return sorted(names - {"engine", "tests", "_pytest", "pytest", "py"})


def _smoke(tmp_path, profile: str, kept: set[str]) -> dict:
    blocked = _blocked(kept)
    assert {"faster_whisper", "piper", "vosk", "caldav", "mss"} <= set(blocked)
    done = subprocess.run([sys.executable, "-c", SMOKE, str(tmp_path / "carlegid"), profile, json.dumps(blocked)],
                          cwd=ROOT, capture_output=True, text=True, timeout=600)
    assert done.returncode == 0, done.stderr[-4000:]
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result["answers"] == ["One.", "Two."] and result["loaded"] == []
    return result


@pytest.mark.parametrize("profile", profile_locks.PROFILES)
def test_each_profile_starts_and_chats_with_only_its_packages(tmp_path, profile):
    kept = _names(REQUIREMENTS / f"engine-{profile}.lock.txt")
    result = _smoke(tmp_path, profile, kept)
    running = {f["name"] for f in result["features"]["features"] if f["active"]}
    assert running == profile_locks.profile_features(profile)
    assert all(f["available"] for f in result["features"]["features"] if f["active"])


def test_a_full_profile_on_a_minimal_install_lists_what_is_missing(tmp_path):
    result = _smoke(tmp_path, "full", _names(REQUIREMENTS / "engine-minimal.lock.txt"))
    rows = {f["name"]: f for f in result["features"]["features"]}
    assert rows["media"]["active"] is False and rows["media"]["available"] is False
    assert "websockets" in rows["media"]["missing"] and "faster-whisper" in rows["voice"]["missing"]
    assert rows["voice"]["active"] is True                   # nothing it needs at start: its own checks say what is off
    assert "media" in result["doctor"] and "websockets" in result["doctor"]
    assert any("media" in problem for problem in result["features"]["problems"])


def _dry_run(tmp_path, *arguments: str) -> subprocess.CompletedProcess:
    conda = tmp_path / "conda"
    conda.write_text(f'#!/bin/sh\nif [ "$1" = info ]; then echo "{tmp_path}"; fi\nexit 0\n', encoding="utf-8")
    conda.chmod(0o755)
    return subprocess.run(["bash", str(ROOT / "scripts" / "install" / "install_engine.sh"), "--dry-run", *arguments],
                          capture_output=True, text=True, timeout=60,
                          env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "CONDA_EXE": str(conda)})


def test_install_engine_installs_a_profiles_lock_group(tmp_path):
    python = f"{tmp_path}/envs/chatbot_llm/bin/python"
    for arguments, lock in ((("--profile", "minimal"), "engine-minimal.lock.txt"),
                            (("--profile=coding",), "engine-coding.lock.txt"), ((), "engine.lock.txt")):
        done = _dry_run(tmp_path, "--engine-only", *arguments)
        assert done.returncode == 0, done.stderr
        assert f"{python} -m pip install -r {REQUIREMENTS / lock}" in done.stdout
    hashed = _dry_run(tmp_path, "--engine-only", "--hashes", "--profile", "minimal")
    assert f"--require-hashes --no-deps -r {REQUIREMENTS / 'engine-minimal.hashes.txt'}" in hashed.stdout
    wrong = _dry_run(tmp_path, "--profile", "huge")
    assert wrong.returncode == 2 and "Unknown profile" in wrong.stderr
