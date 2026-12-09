"""
CarlEgid's one installer, the same on Linux, macOS and Windows (2026-11-28, owner: "un sistema di installer più
semplice e più automatico possibile ... di una semplicità disarmante").

You never run this file yourself: double-click `Install CarlEgid.command` (macOS) or `Install CarlEgid.cmd`
(Windows), or run `./install.sh` (Linux, macOS). That small starter finds conda (or installs Miniforge for you,
without administrator rights) and hands over to this program, which:

  1. looks at the computer: system, processor, memory, free disk, GPU and its memory, what is already installed;
  2. shows ONE plan, every download with its size, and asks ONE question (--yes: no question);
  3. does it: CarlEgid's two Python environments with the exact, hash-checked package versions; git (and on Linux the
     bubblewrap sandbox) when missing; Ollama when missing; the official llama.cpp build for this graphics card when
     there is no usable one (scripts/install/llamacpp_step.py; size and MIT licence in the plan); a chat model that
     fits this GPU and the embedding model; the browser runtime of the web tools; the settings that point at all of
     it; the `carlegid` command and the desktop icon; then it starts CarlEgid, checks that it answers, and opens it.

Running it again repairs or updates: what is present is left as it is, nothing of yours is touched (data/ and
config/settings.local.yaml keep every value you set: only missing keys are added). Every step is logged in
data/logs/install.log. --dry-run shows the plan and runs nothing.

Signed releases (SEC-4, docs/UPDATES.md): once config/allowed_signers lists a release key, a git copy whose newest
commit is not signed by one of those keys is refused before anything is done (--allow-unsigned: the way out, for a
copy you trust, such as your own development copy); the key's fingerprint is shown to compare with the one you know.
A copy that is not a git clone cannot be checked: the installer says so and goes on.

    python scripts/install/setup_carlegid.py [--yes] [--dry-run] [--model NAME | --no-models] [--no-browser-runtime]
                                             [--no-llamacpp] [--no-start] [--profile full|minimal|coding]
                                             [--conda PATH] [--allow-unsigned]

Standard library only: it runs on Miniforge's own Python before CarlEgid's environments exist.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[2]
REQUIREMENTS = ROOT / "requirements"
ENGINE_ENV, AGENT_ENV = "chatbot_llm", "chatbot_agent"          # the names in requirements/*.conda.yml
LOG_FILE = ROOT / "data" / "logs" / "install.log"
LOCAL_SETTINGS = ROOT / "config" / "settings.local.yaml"
PYTHON_POINTER = ROOT / ".carlegid-python"                       # read by the launchers (scripts/launch)
ENGINE_PORT = 8780
# Sizes as Ollama lists them (2026-11-28), shown in the plan before anything is downloaded
MODELS = {"qwen3.5:9b": 6.6, "qwen3.5:4b": 3.4}
EMBEDDING_MODEL, EMBEDDING_GB = "bge-m3", 1.2
ENVIRONMENTS_GB, BROWSER_GB, OLLAMA_GB = 4.5, 0.2, 1.0
OLLAMA_LINUX_SCRIPT = "https://ollama.com/install.sh"
OLLAMA_MAC_ZIP = "https://ollama.com/download/Ollama-darwin.zip"
OLLAMA_WINDOWS = "https://ollama.com/download/OllamaSetup.exe"


# --------------------------------------------------------------------------- #
# What this computer is
# --------------------------------------------------------------------------- #

@dataclass
class Facts:
    system: str                      # Linux | Darwin | Windows
    machine: str                     # x86_64 | arm64 | AMD64 ...
    ram_gb: float
    disk_free_gb: float
    gpu: str                         # nvidia | amd | apple | intel | none
    vram_gb: float                   # 0 = unknown / shared memory
    conda: str                       # the conda / mamba program
    has: dict = field(default_factory=dict)      # program name -> found on the PATH
    envs: set = field(default_factory=set)       # conda environments present


def _run_text(command: list[str], timeout: float = 10) -> str:
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _ram_gb() -> float:
    try:
        if sys.platform.startswith("linux"):
            for line in Path("/proc/meminfo").read_text().splitlines():
                if line.startswith("MemTotal:"):
                    return round(int(line.split()[1]) / 1024 / 1024, 1)
        if sys.platform == "darwin":
            return round(int(_run_text(["sysctl", "-n", "hw.memsize"]) or 0) / 1024 ** 3, 1)
        if sys.platform == "win32":
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                            ("avail", ctypes.c_ulonglong), ("pt", ctypes.c_ulonglong), ("pa", ctypes.c_ulonglong),
                            ("vt", ctypes.c_ulonglong), ("va", ctypes.c_ulonglong), ("ve", ctypes.c_ulonglong)]
            status = Status()
            status.length = ctypes.sizeof(Status)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
            return round(status.total / 1024 ** 3, 1)
    except (OSError, ValueError, AttributeError):
        pass
    return 0.0


def _gpu(system: str, machine: str) -> tuple[str, float]:
    if shutil.which("nvidia-smi"):
        out = _run_text(["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"])
        values = [float(v) for v in out.split() if v.replace(".", "", 1).isdigit()]
        return "nvidia", round(max(values) / 1024, 1) if values else 0.0
    if system == "Darwin" and machine == "arm64":
        return "apple", 0.0                                      # unified memory: the RAM counts
    if shutil.which("rocminfo") or shutil.which("rocm-smi"):
        return "amd", 0.0
    return "none", 0.0


def conda_envs(conda: str) -> set[str]:
    out = _run_text([conda, "env", "list", "--json"], timeout=60)
    try:
        return {Path(prefix).name for prefix in json.loads(out).get("envs", [])}
    except ValueError:
        return set()


def detect(conda: str) -> Facts:
    system, machine = platform.system(), platform.machine()
    gpu, vram = _gpu(system, machine)
    programs = ("git", "bwrap", "ollama", "brew", "winget", "apt-get", "dnf", "pacman", "zypper", "sudo", "curl")
    return Facts(system=system, machine=machine, ram_gb=_ram_gb(),
                 disk_free_gb=round(shutil.disk_usage(ROOT).free / 1024 ** 3, 1), gpu=gpu, vram_gb=vram, conda=conda,
                 has={name: bool(shutil.which(name)) for name in programs}, envs=conda_envs(conda) if conda else set())


def recommended_model(facts: Facts) -> str:
    """The chat model that fits: 9B with a GPU of 8 GB or more (or an Apple chip with 16 GB), else 4B."""
    if facts.vram_gb >= 7.5 or (facts.gpu == "apple" and facts.ram_gb >= 15.5):
        return "qwen3.5:9b"
    return "qwen3.5:4b"


# --------------------------------------------------------------------------- #
# The plan
# --------------------------------------------------------------------------- #

@dataclass
class Step:
    title: str                                   # what the owner reads in the plan
    run: Callable[[], None]
    download_gb: float = 0.0
    admin: bool = False                          # asks for the administrator password (sudo) on the way


def env_python(facts: Facts, name: str) -> Path:
    base = Path(_run_text([facts.conda, "info", "--base"]).strip() or Path.home() / "miniforge3")
    return base / "envs" / name / ("python.exe" if facts.system == "Windows" else "bin/python")


def call(command: list[str], **options) -> None:
    log(f"+ {' '.join(command)}")
    subprocess.run(command, check=True, **options)


def _lock(set_name: str, profile: str) -> Path:
    group = set_name if set_name != "engine" or profile == "full" else f"engine-{profile}"
    hashed = REQUIREMENTS / f"{group}.hashes.txt"
    return hashed if hashed.is_file() else REQUIREMENTS / f"{group}.lock.txt"


def environment_steps(facts: Facts, profile: str) -> list[Step]:
    steps = []
    for set_name, env in (("engine", ENGINE_ENV), ("agent", AGENT_ENV)):
        lock = _lock(set_name, profile)
        pip = ["-m", "pip", "install", "--disable-pip-version-check", "-r", str(lock)]
        if lock.name.endswith(".hashes.txt"):
            pip.insert(3, "--require-hashes")

        def install(set_name=set_name, env=env, pip=pip):
            if env not in conda_envs(facts.conda):
                call([facts.conda, "env", "create", "-f", str(REQUIREMENTS / f"{set_name}.conda.yml")])
            call([str(env_python(facts, env)), *pip])
        present = env in facts.envs
        steps.append(Step(f"CarlEgid's {set_name} environment ({env}): "
                          + ("present, packages checked" if present else "created, exact package versions"),
                          install, 0.0 if present else ENVIRONMENTS_GB / 2))
    return steps


def system_tool_steps(facts: Facts) -> list[Step]:
    missing = [name for name in (("git", "bwrap") if facts.system == "Linux" else ("git",)) if not facts.has.get(name)]
    if not missing:
        return []
    packages = {"git": "git", "bwrap": "bubblewrap"}
    names = [packages[name] for name in missing]
    if facts.system == "Linux":
        manager = next(([m, *args] for m, args in (("apt-get", ["install", "-y"]), ("dnf", ["install", "-y"]),
                                                   ("pacman", ["-S", "--noconfirm"]), ("zypper", ["install", "-y"]))
                        if facts.has.get(m)), None)
        if manager is None:
            return [Step(f"{', '.join(names)}: install them with your system's package manager (not found)",
                         lambda: log("no package manager found: " + ", ".join(names)))]
        prefix = ["sudo"] if facts.has.get("sudo") and os.geteuid() != 0 else []
        return [Step(f"{', '.join(names)} (system packages)", lambda: call([*prefix, *manager, *names]), 0.05, admin=True)]
    if facts.system == "Darwin":
        if facts.has.get("brew"):
            return [Step("git (Homebrew)", lambda: call(["brew", "install", "git"]), 0.05)]
        return [Step("git (Apple's command line tools: a window asks you to confirm)",
                     lambda: call(["xcode-select", "--install"]), 0.5)]
    if facts.has.get("winget"):
        return [Step("git (winget)", lambda: call(["winget", "install", "-e", "--id", "Git.Git", "--silent",
                                                   "--accept-package-agreements", "--accept-source-agreements"]), 0.06)]
    return [Step("git: install it from https://git-scm.com/download/win (winget not found)", lambda: None)]


def _download(url: str, target: Path) -> Path:
    log(f"downloading {url}")
    target.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(url, timeout=60) as answer, open(target, "wb") as out:   # noqa: S310 - fixed https URLs
        shutil.copyfileobj(answer, out)
    return target


def ollama_step(facts: Facts) -> list[Step]:
    if facts.has.get("ollama"):
        return []
    if facts.system == "Linux":
        def linux():
            script = _download(OLLAMA_LINUX_SCRIPT, ROOT / "data" / "cache" / "ollama-install.sh")
            call(["sh", str(script)])
        return [Step("Ollama, which runs the AI models (its official installer)", linux, OLLAMA_GB, admin=True)]
    if facts.system == "Darwin":
        if facts.has.get("brew"):
            def brew():
                call(["brew", "install", "ollama"])
                call(["brew", "services", "start", "ollama"])
            return [Step("Ollama (Homebrew)", brew, OLLAMA_GB)]

        def mac():
            archive = _download(OLLAMA_MAC_ZIP, ROOT / "data" / "cache" / "Ollama-darwin.zip")
            apps = Path.home() / "Applications"
            apps.mkdir(exist_ok=True)
            call(["ditto", "-x", "-k", str(archive), str(apps)])
            call(["open", "-a", str(apps / "Ollama.app")])
        return [Step("Ollama app into ~/Applications", mac, OLLAMA_GB)]
    if facts.has.get("winget"):
        return [Step("Ollama (winget)", lambda: call(["winget", "install", "-e", "--id", "Ollama.Ollama", "--silent",
                                                      "--accept-package-agreements", "--accept-source-agreements"]),
                     OLLAMA_GB)]

    def windows():
        setup = _download(OLLAMA_WINDOWS, ROOT / "data" / "cache" / "OllamaSetup.exe")
        call([str(setup), "/SILENT"])
    return [Step("Ollama (its official installer)", windows, OLLAMA_GB)]


def llamacpp_steps(facts: Facts) -> list[Step]:
    """STR-1: the official llama.cpp build for this graphics card, when the computer has no usable one."""
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    import llamacpp_step

    text = LOCAL_SETTINGS.read_text(encoding="utf-8") if LOCAL_SETTINGS.is_file() else ""
    try:
        found = llamacpp_step.plan_llamacpp(text)
    except Exception as exc:                     # optional: never a reason for the installer to stop
        return [Step(f"llama.cpp: not checked here ({str(exc)[:80]}); Settings > Models > llama.cpp offers it later",
                     lambda: None)]
    return [] if found is None else [Step(found.title, lambda: llamacpp_step.install(found), found.download_gb)]


def _ollama() -> str:
    found = shutil.which("ollama")
    if found:
        return found
    for candidate in (Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe",
                      Path("/usr/local/bin/ollama"), Path.home() / "Applications" / "Ollama.app" / "Contents"
                      / "Resources" / "ollama"):
        if candidate.is_file():
            return str(candidate)
    return "ollama"


def installed_models() -> set[str]:
    out = _run_text([_ollama(), "list"], timeout=20)
    return {line.split()[0] for line in out.splitlines()[1:] if line.strip()}


def ensure_ollama_running(wait_s: float = 60) -> None:
    """Ollama's server answers (its service or app usually runs it; else `ollama serve` is started in the background)."""
    if subprocess.run([_ollama(), "list"], capture_output=True).returncode == 0:
        return
    log("starting `ollama serve` in the background")
    flags = {"creationflags": 0x00000008} if sys.platform == "win32" else {"start_new_session": True}   # detached
    subprocess.Popen([_ollama(), "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **flags)
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        time.sleep(2)
        if subprocess.run([_ollama(), "list"], capture_output=True).returncode == 0:
            return
    raise RuntimeError("Ollama does not answer: start the Ollama app, then run the installer again")


def pull(name: str) -> None:
    ensure_ollama_running()
    call([_ollama(), "pull", name])


def model_steps(facts: Facts, model: str | None) -> list[Step]:
    present = installed_models() if facts.has.get("ollama") else set()
    wanted = [(model, MODELS.get(model, 0.0))] if model else []
    wanted.append((EMBEDDING_MODEL, EMBEDDING_GB))
    steps = []
    for name, size in wanted:
        if name in present or f"{name}:latest" in present:
            continue
        kind = "chat model" if name != EMBEDDING_MODEL else "embedding model (memory and documents)"
        steps.append(Step(f"{kind} {name}", lambda name=name: pull(name), size))
    return steps


def playwright_folder(system: str) -> Path:
    if os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
        return Path(os.environ["PLAYWRIGHT_BROWSERS_PATH"])
    if system == "Windows":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ms-playwright"
    return Path.home() / ("Library/Caches" if system == "Darwin" else ".cache") / "ms-playwright"


def browser_step(facts: Facts) -> list[Step]:
    if any(playwright_folder(facts.system).glob("chromium-*")):
        return []                                            # already there

    def install():
        call([str(env_python(facts, ENGINE_ENV)), "-m", "playwright", "install", "chromium"])
    return [Step("the browser runtime of the web tools (Chromium for Playwright)", install, BROWSER_GB)]


# --------------------------------------------------------------------------- #
# Settings, launchers, start
# --------------------------------------------------------------------------- #

def missing_settings(text: str, wanted: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
    """The wanted section.key values that the local settings do not set yet (a set value is never changed)."""
    present: dict[str, set[str]] = {}
    section = ""
    for line in text.splitlines():
        if line and not line[0].isspace() and line.rstrip().endswith(":") and not line.startswith("#"):
            section = line.rstrip()[:-1].strip()
        elif section and line.startswith("  ") and not line.startswith("   ") and ":" in line:
            present.setdefault(section, set()).add(line.strip().split(":", 1)[0])
    return {sec: {k: v for k, v in keys.items() if k not in present.get(sec, set())}
            for sec, keys in wanted.items() if any(k not in present.get(sec, set()) for k in keys)}


def merged_settings(text: str, additions: dict[str, dict[str, str]]) -> str:
    """The local settings with the additions put under their sections (a new section at the end)."""
    lines = text.splitlines()
    for sec, keys in additions.items():
        entries = [f"  {key}: {json.dumps(value)}" for key, value in keys.items()]
        header = next((i for i, line in enumerate(lines) if line.rstrip() == f"{sec}:"), None)
        if header is None:
            lines += ["", f"{sec}:", *entries] if lines else [f"{sec}:", *entries]
        else:
            lines[header + 1:header + 1] = entries
    return "\n".join(lines).strip() + "\n"


def settings_step(facts: Facts, model: str | None) -> Step:
    def write():
        wanted = {"agent": {"python_executable": str(env_python(facts, AGENT_ENV))}}
        if model:
            wanted["ollama"] = {"default_model": model}
        text = LOCAL_SETTINGS.read_text(encoding="utf-8") if LOCAL_SETTINGS.is_file() else \
            "# This computer's settings (written by the installer; yours to change, never versioned)\n"
        additions = missing_settings(text, wanted)
        if additions or not LOCAL_SETTINGS.is_file():
            LOCAL_SETTINGS.write_text(merged_settings(text, additions), encoding="utf-8")
        PYTHON_POINTER.write_text(str(env_python(facts, ENGINE_ENV)) + "\n", encoding="utf-8")
        log(f"settings: {LOCAL_SETTINGS} (added {additions or 'nothing'}), launchers' Python in {PYTHON_POINTER.name}")
    return Step("settings of this computer (only what is missing; your values stay)", write)


def shortcut_step(facts: Facts) -> Step:
    environ = {**os.environ, "CARLEGID_PYTHON": str(env_python(facts, ENGINE_ENV))}
    if facts.system == "Windows":
        script = ROOT / "scripts" / "install" / "windows" / "install_shortcuts.ps1"
        return Step("CarlEgid in the Start menu", lambda: call(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                                                                "-File", str(script)], env=environ))

    def unix():
        call(["bash", str(ROOT / "scripts" / "install" / "install_cli.sh")], env=environ)
        call(["bash", str(ROOT / "scripts" / "install" / "install_desktop.sh")], env=environ)
    return Step("the `carlegid` command and CarlEgid's icon in your applications", unix)


def engine_answers(port: int = ENGINE_PORT, wait_s: float = 90) -> bool:
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        for scheme in ("http", "https"):
            try:
                import ssl
                context = ssl._create_unverified_context() if scheme == "https" else None   # noqa: S323 - its own local CA
                with urllib.request.urlopen(f"{scheme}://127.0.0.1:{port}/api/health", timeout=3,  # noqa: S310
                                            context=context) as answer:
                    if answer.status == 200:
                        return True
            except OSError:
                pass
        time.sleep(2)
    return False


def start_step(facts: Facts) -> Step:
    environ = {**os.environ, "CARLEGID_PYTHON": str(env_python(facts, ENGINE_ENV))}
    windows = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
               str(ROOT / "scripts" / "launch" / "windows" / "carlegid.ps1")]

    def start():
        # the engine in the background first (the launchers return), then the check, then the window on its own
        if facts.system == "Windows":
            call([*windows, "start", "-NoBrowser"], env=environ)
        else:
            call(["bash", str(ROOT / "scripts" / "launch" / "start_carlegid.sh"), "--no-browser"], env=environ)
        if not engine_answers():
            raise RuntimeError(f"CarlEgid did not answer on port {ENGINE_PORT}: see data/logs/ and run the installer again")
        opener = [*windows, "open"] if facts.system == "Windows" else [
            "bash", str(ROOT / "scripts" / "launch" / "open_carlegid.sh")]
        flags = {"creationflags": 0x00000008} if facts.system == "Windows" else {"start_new_session": True}
        subprocess.Popen(opener, env=environ, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **flags)
        log("CarlEgid answers: installation complete")
    return Step("start CarlEgid, check that it answers, open it", start)


def plan(facts: Facts, options: argparse.Namespace) -> list[Step]:
    model = None if options.no_models else (options.model or recommended_model(facts))
    steps = [*environment_steps(facts, options.profile), *system_tool_steps(facts), *ollama_step(facts)]
    if not getattr(options, "no_llamacpp", False):
        steps += llamacpp_steps(facts)
    if not options.no_models:
        steps += model_steps(facts, model)
    if not options.no_browser_runtime:
        steps += browser_step(facts)
    steps += [settings_step(facts, model), shortcut_step(facts)]
    if not options.no_start:
        steps.append(start_step(facts))
    return steps


# --------------------------------------------------------------------------- #
# The release signature (SEC-4)
# --------------------------------------------------------------------------- #

def release_signature(root: Path = ROOT) -> tuple[bool, str]:
    """(go on, the line to show): the newest commit of this copy checked against its config/allowed_signers by
    engine/app/release_signature.py (standard library only). While that file lists no key the copy is not checked,
    and the line says so (never silent)."""
    module_path = root / "engine" / "app" / "release_signature.py"
    if not module_path.is_file():
        return True, "Release signature: not checked (engine/app/release_signature.py is missing from this copy)"
    spec = importlib.util.spec_from_file_location("carlegid_release_signature", module_path)
    checker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(checker)
    signers = checker.signers_path(root)
    if not checker.required(root):
        return True, getattr(checker, "NOT_CHECKED", "Release signature: not checked (config/allowed_signers has no "
                             "release key yet; docs/UPDATES.md, Signed releases)")
    keys = ", ".join(item["fingerprint"] for item in checker.fingerprints(signers.read_text(encoding="utf-8"))) or "-"
    if not (root / ".git").exists():
        return True, ("Release signature: not checked (this copy was not installed with git clone). The release keys "
                      f"are {keys}.")
    verdict = checker.verify(root, "HEAD")
    if verdict["verified"]:
        return True, (f"Release signature: verified, signed by {verdict['principal']} with the key "
                      f"{verdict['fingerprint']}. Compare it with the fingerprint you know.")
    why = {"unsigned": "the newest commit of this copy carries no release signature",
           "unknown_key": f"the newest commit is signed with a key that is not a release key "
                          f"({verdict['fingerprint'] or '-'})",
           "error": f"it could not be checked ({verdict['detail']}; git 2.34+ and ssh-keygen from OpenSSH 8.2+ "
                    "are needed)"}.get(verdict["reason"], f"the signature does not verify ({verdict['detail']})")
    return False, (f"Release signature: NOT verified: {why}. The release keys are {keys}. Nothing was installed. "
                   "If you trust this copy (for example your own development copy), run the installer again with "
                   "--allow-unsigned.")


# --------------------------------------------------------------------------- #
# Talking to the owner
# --------------------------------------------------------------------------- #

def log(text: str) -> None:
    print(f"  {text}", flush=True)
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as out:
            out.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}\n")
    except OSError:
        pass


def describe(facts: Facts, steps: list[Step]) -> str:
    gpu = {"nvidia": "NVIDIA", "amd": "AMD", "apple": "Apple chip", "intel": "Intel", "none": "no GPU found"}[facts.gpu]
    lines = [f"This computer: {facts.system} {facts.machine}, {facts.ram_gb:g} GB of memory, "
             f"{gpu}{f' ({facts.vram_gb:g} GB)' if facts.vram_gb else ''}, {facts.disk_free_gb:g} GB free.", "",
             "CarlEgid will:"]
    lines += [f"  {number}. {step.title}" + (f"  [~{step.download_gb:g} GB]" if step.download_gb else "")
              + ("  (asks your password)" if step.admin else "") for number, step in enumerate(steps, 1)]
    total = sum(step.download_gb for step in steps)
    lines += ["", f"Downloads: about {total:.1f} GB. Your data and settings are never touched."]
    if total and facts.disk_free_gb and total * 1.5 > facts.disk_free_gb:
        lines.append(f"WARNING: only {facts.disk_free_gb:g} GB free; about {total * 1.5:.0f} GB are needed.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--yes", "-y", action="store_true", help="no question: do the plan")
    parser.add_argument("--dry-run", action="store_true", help="show the plan, run nothing")
    parser.add_argument("--model", help="the chat model (default: the one that fits this GPU)")
    parser.add_argument("--no-models", action="store_true", help="download no model")
    parser.add_argument("--no-browser-runtime", action="store_true", help="skip Chromium for the web tools")
    parser.add_argument("--no-llamacpp", action="store_true", help="skip the llama.cpp build for this graphics card")
    parser.add_argument("--no-start", action="store_true", help="do not start CarlEgid at the end")
    parser.add_argument("--profile", choices=("full", "minimal", "coding"), default="full")
    parser.add_argument("--allow-unsigned", action="store_true",
                        help="install even when this copy is not signed with a release key (a copy you trust)")
    parser.add_argument("--conda", default=os.environ.get("CONDA_EXE") or shutil.which("conda") or shutil.which("mamba") or "")
    options = parser.parse_args(argv)
    if not options.conda:
        print("conda not found: start the installer with install.sh / Install CarlEgid.cmd, which installs it.")
        return 2
    print("\nCarlEgid installer\n==================\n")
    facts = detect(options.conda)
    steps = plan(facts, options)
    print(describe(facts, steps) + "\n")
    signed, signature_line = release_signature()
    if signature_line:
        print(signature_line + "\n")
    if options.dry_run:
        return 0
    if not signed and not options.allow_unsigned:
        return 1
    if not options.yes:
        try:
            if input("Go ahead? [Y/n] ").strip().lower() not in ("", "y", "yes", "s", "si", "sì"):
                print("Nothing was changed.")
                return 1
        except EOFError:
            print("No answer: nothing was changed (use --yes to install without the question).")
            return 1
    log(f"install started on {facts.system} {facts.machine}, gpu {facts.gpu} {facts.vram_gb} GB")
    for number, step in enumerate(steps, 1):
        print(f"\n[{number}/{len(steps)}] {step.title}", flush=True)
        try:
            step.run()
        except (OSError, subprocess.CalledProcessError, RuntimeError) as exc:
            log(f"FAILED: {step.title}: {exc}")
            print(f"\nThis step did not work: {exc}\nRun the installer again to retry; the steps already done are"
                  f" kept. Details in {LOG_FILE}.")
            return 1
    print("\nCarlEgid is installed. Open it any time from your applications, or with `carlegid open`.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
