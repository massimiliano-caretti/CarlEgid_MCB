"""
A staging copy of CarlEgid: its own data folder (a copy of the live one), its own configuration and its own ports,
started, checked and stopped without ever touching the live instance (docs/STAGING.md).

    python scripts/dev/staging.py create [--name N] [--root DIR] [--source-data DIR] [--local-config FILE] [--set K=V]
    python scripts/dev/staging.py start  [--name N] [--root DIR] [--no-interface]   (creates it first when missing)
    python scripts/dev/staging.py status [--name N] [--root DIR] [--json]
    python scripts/dev/staging.py env    [--name N] [--root DIR]                    (shell lines for the clients)
    python scripts/dev/staging.py stop   [--name N] [--root DIR]

What it guarantees:
  - the live data folder is only read, never opened by SQLite (even a read-only connection would create -wal / -shm
    files there): a database and its -wal are copied as bytes until no write happened during the copy, then the
    copy's WAL is folded in and checked; every other file is a plain copy; run/ (PID files), logs/, the llama.cpp slot
    files and SQLite's -shm / journal files are never copied;
  - the copy never points back to the live data: the live data folder's absolute path is rewritten to the copy's in
    the copied text files and in the copied databases' text values;
  - the staging configuration is the live one (settings.yaml + its settings.local.yaml) merged into ONE file, with
    server ports 8783 / 8784 / 8785 (engine / interface / artifacts), no LAN access, data_dir = the copy, and the
    features and services that act outside the copy off (channels, automations, desktop control, cameras, Home
    Assistant, browser extension, llama.cpp backend, ComfyUI autostart, MCP web servers, the agent bridge, the public-IP
    location lookup, mcp-serve over HTTP);
  - the GPU is shared: no model is warmed up at start, and a short Ollama keep_alive gives the copy's models back
    within minutes of its last request. `stop` never asks for a release of the models: Ollama is shared, so a release
    would unload the live instance's idle models too;
  - ports 8770-8779 and the live instance's own ports are refused, and a port already in use is refused;
  - `stop` stops only processes whose environment names this staging configuration (CARLEGID_CONFIG).
Nothing is ever deleted: the staging folder stays until the owner removes it (its path is printed every time).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import socket
import sqlite3
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from contextlib import closing
from datetime import datetime
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_DIR))

import yaml  # noqa: E402

from engine.core.settings import load_raw_config, merge_config  # noqa: E402

# A visible folder on purpose: inside a hidden folder (~/.local, ~/.cache...) every file of the copy counts as a
# sensitive path (engine/tools/files/files.py is_sensitive_path), so reading a chat's own attachment would ask a
# permission the live instance never asks, and a test there would not show the live behaviour (T54 S4)
DEFAULT_ROOT = Path.home() / "CarlEgid_staging"
DEFAULT_NAME = "default"
DEFAULT_PORTS = {"engine": 8783, "interface": 8784, "artifacts": 8785}
FORBIDDEN_PORTS = range(8770, 8780)                 # the source project's ports: never used from here
MARKER = "STAGING.json"
STAGING_ENV = "CARLEGID_STAGING"                    # engine/agents/prompts/prompt_overrides.py reads it
START_TIMEOUT_S = 240
STOP_TIMEOUT_S = 30

# Never copied: PID files (a stop would find the live processes), logs, KV-cache slot files, SQLite side files
SKIP_TOP = {"run", "logs", "llamacpp_slots"}
SKIP_NAMES = {"llamacpp-server.log"}
SKIP_SUFFIXES = ("-wal", "-shm", "-journal", ".lock", ".pid")
TEXT_SUFFIXES = {".json", ".jsonl", ".yaml", ".yml", ".sh", ".txt", ".md", ".toml", ".csv", ".ini", ".cfg", ".py"}
MAX_REWRITE_BYTES = 20 * 1024 * 1024
SQLITE_HEADER = b"SQLite format 3\x00"
SNAPSHOT_ATTEMPTS = 10

# Off in the staging copy: what would act outside the copy, talk to the owner's accounts or devices, or start a
# second instance of a shared service. `--set` and `--keep-feature` change it.
DISABLED_FEATURES = ["channels", "automations", "desktop", "cameras", "home", "browser", "backends"]
STAGING_OVERLAY: dict = {
    "server": {"lan_access": False, "engine_host": "127.0.0.1"},
    "comfyui": {"autostart": False},                # the shared ComfyUI is used only if it already runs
    "llamacpp": {"models": []},                     # Ollama serves every model: no second llama-server on the GPU
    "ollama": {"keep_alive": "2m"},                 # the shared GPU is given back soon after the last request
    "residency": {"warm_up_default_model": False},  # nothing is loaded on the shared GPU until a request asks
    "location": {"lookup": "off"},
    "agent_bridge": {"enabled": False},
    "integrations": {
        "mcp_web": {"enabled": False},
        "mcp_serve": {"http": False},
        "avatar_photo": {"enabled": False},
        "browser_extension": {"enabled": False},
        "forge_watch": {"enabled": False},
        "webhooks": {"enabled": False},
        **{channel: {"enabled": False} for channel in ("telegram", "discord", "matrix", "signal", "email", "slack",
                                                       "teams", "linear")},
    },
}


class StagingError(RuntimeError):
    """A refusal or a failure, explained in plain words."""


# --------------------------------------------------------------------------- #
# Paths, ports and the live configuration
# --------------------------------------------------------------------------- #

def engine_python() -> str:
    configured = os.environ.get("CARLEGID_PYTHON")
    if configured:
        return configured
    try:
        chosen = (PROJECT_DIR / ".carlegid-python").read_text(encoding="utf-8").splitlines()[0].strip()
        if chosen and Path(chosen).is_file():
            return chosen
    except (OSError, IndexError):
        pass
    default = Path.home() / "miniforge3" / "envs" / "chatbot_llm" / "bin" / "python"
    return str(default) if default.is_file() else sys.executable


def live_config(local_config: Path | None) -> dict:
    """config/settings.yaml with the live local overlay (settings.local.yaml, or the file given) merged over it."""
    previous = os.environ.get("CARLEGID_LOCAL_CONFIG")
    if local_config is not None:
        os.environ["CARLEGID_LOCAL_CONFIG"] = str(local_config)
    try:
        return load_raw_config(PROJECT_DIR / "config" / "settings.yaml")
    finally:
        if local_config is not None:
            if previous is None:
                os.environ.pop("CARLEGID_LOCAL_CONFIG", None)
            else:
                os.environ["CARLEGID_LOCAL_CONFIG"] = previous


def resolve(raw: str, base: Path = PROJECT_DIR) -> Path:
    path = Path(os.path.expanduser(str(raw)))
    return (path if path.is_absolute() else base / path).resolve()


def live_ports(config: dict) -> set[int]:
    server = config.get("server") or {}
    integrations = config.get("integrations") or {}
    ports = {server.get("engine_port"), server.get("interface_port"), server.get("artifacts_port"),
             (integrations.get("avatar_photo") or {}).get("port"), (integrations.get("mcp_serve") or {}).get("http_port")}
    return {int(port) for port in ports if str(port or "").isdigit() and int(port) > 0}


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def check_ports(ports: dict[str, int], live: set[int]) -> None:
    if len(set(ports.values())) != len(ports):
        raise StagingError(f"the staging ports must differ: {ports}")
    for role, port in ports.items():
        if port in FORBIDDEN_PORTS:
            raise StagingError(f"{role} port {port}: ports 8770-8779 are never used from this project")
        if port in live:
            raise StagingError(f"{role} port {port} is a port of the live instance")


def hidden_part(path: Path) -> str | None:
    """
    The first hidden folder (".local", ".cache"...) on this path, or None: the rule of the engine's is_sensitive_path,
    which makes every file below such a folder ask a permission before it is read.
    """
    for real in (Path(os.path.abspath(os.path.expanduser(path))), Path(os.path.realpath(os.path.expanduser(path)))):
        hidden = next((part for part in real.parts if part.startswith(".") and part not in {".", ".."}), None)
        if hidden:
            return hidden
    return None


def stage_dir(args) -> Path:
    name = str(args.name)
    if not name or "/" in name or name.startswith("."):
        raise StagingError(f"not a valid staging name: {name!r}")
    return Path(os.path.expanduser(args.root)).resolve() / name


def read_marker(stage: Path) -> dict:
    try:
        return json.loads((stage / MARKER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise StagingError(f"{stage} is not a staging copy (no {MARKER}): run `create` first") from None


# --------------------------------------------------------------------------- #
# The copy of the data folder
# --------------------------------------------------------------------------- #

def is_sqlite(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            return handle.read(16) == SQLITE_HEADER
    except OSError:
        return False


def _stat(*paths: Path) -> tuple:
    return tuple((p.stat().st_size, p.stat().st_mtime_ns) if p.exists() else None for p in paths)


def snapshot_sqlite(source: Path, target: Path) -> None:
    """
    A consistent copy of a database the live engine may be writing, made WITHOUT opening it: even a read-only SQLite
    connection would create -wal / -shm files in the live folder. The database and its -wal file are copied as bytes
    until no write happened during the copy (same size and time before and after), then the COPY is opened, its WAL
    folded in and checked.
    """
    wal = source.with_name(source.name + "-wal")
    target_wal = target.with_name(target.name + "-wal")
    for _ in range(SNAPSHOT_ATTEMPTS):
        before = _stat(source, wal)
        shutil.copyfile(source, target)
        if wal.exists():
            shutil.copyfile(wal, target_wal)
        else:
            target_wal.unlink(missing_ok=True)
        if _stat(source, wal) == before:
            break
        time.sleep(0.2)
    else:
        raise StagingError(f"{source.name} changed during every copy attempt: retry when the live engine is quieter")
    with closing(sqlite3.connect(target)) as copy:
        check = copy.execute("PRAGMA quick_check").fetchone()[0]
        copy.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        copy.execute("PRAGMA journal_mode=DELETE")   # the copy stands alone: no WAL file to carry around
    target.with_name(target.name + "-shm").unlink(missing_ok=True)
    if check != "ok":
        raise StagingError(f"the copy of {source.name} is not consistent ({check}): retry")


def copy_data(source: Path, target: Path) -> dict:
    """The live data folder copied into target; what was copied, skipped and how."""
    report = {"files": 0, "bytes": 0, "sqlite": [], "skipped": [], "symlinks_skipped": []}
    for folder, dirs, files in os.walk(source, followlinks=False):
        here = Path(folder)
        relative = here.relative_to(source)
        if relative == Path("."):
            for name in sorted(set(dirs) & SKIP_TOP):
                report["skipped"].append(name + "/")
            dirs[:] = [d for d in dirs if d not in SKIP_TOP]
        for name in list(dirs):
            if (here / name).is_symlink():
                report["symlinks_skipped"].append(str(relative / name))
                dirs.remove(name)
        (target / relative).mkdir(parents=True, exist_ok=True)
        for name in files:
            src = here / name
            dst = target / relative / name
            rel = str(relative / name)
            if name in SKIP_NAMES or name.endswith(SKIP_SUFFIXES):
                report["skipped"].append(rel)
                continue
            if src.is_symlink():
                report["symlinks_skipped"].append(rel)
                continue
            if is_sqlite(src):
                snapshot_sqlite(src, dst)
                report["sqlite"].append(rel)
            else:
                shutil.copy2(src, dst)
            report["files"] += 1
            report["bytes"] += dst.stat().st_size
    return report


def rewrite_text_files(root: Path, old: str, new: str) -> list[str]:
    changed = []
    for path in root.rglob("*"):
        if not path.is_file() or path.is_symlink() or path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        if path.stat().st_size > MAX_REWRITE_BYTES:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if old in text:
            path.write_text(text.replace(old, new), encoding="utf-8")
            changed.append(str(path.relative_to(root)))
    return changed


def rewrite_sqlite(path: Path, old: str, new: str) -> int:
    """The live data path replaced in every text value of the copied database (FTS shadow tables follow by trigger)."""
    changed = 0
    with closing(sqlite3.connect(path)) as db:
        with db:
            rows = db.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table'").fetchall()
            virtual = [name for name, sql in rows if "VIRTUAL TABLE" in (sql or "").upper()]
            for name, sql in rows:
                if name.startswith("sqlite_") or name in virtual or any(name.startswith(v + "_") for v in virtual):
                    continue
                quoted = '"' + name.replace('"', '""') + '"'
                for column in db.execute(f"PRAGMA table_info({quoted})").fetchall():
                    col = '"' + str(column[1]).replace('"', '""') + '"'
                    cursor = db.execute(f"UPDATE {quoted} SET {col} = replace({col}, ?, ?) "
                                        f"WHERE typeof({col}) = 'text' AND instr({col}, ?) > 0", (old, new, old))
                    changed += max(cursor.rowcount, 0)
        db.execute("VACUUM")                        # no deleted page keeps the old text either
    return changed


# --------------------------------------------------------------------------- #
# The staging configuration
# --------------------------------------------------------------------------- #

def set_dotted(config: dict, dotted: str, value) -> None:
    node = config
    parts = dotted.split(".")
    for part in parts[:-1]:
        if not isinstance(node.get(part), dict):
            node[part] = {}
        node = node[part]
    node[parts[-1]] = value


def staging_config(live: dict, data_dir: Path, ports: dict[str, int], keep_features: list[str],
                   extra: list[str]) -> dict:
    """The live configuration with the staging overlay: own ports and data, outward services off."""
    config = merge_config({k: v for k, v in live.items() if k != "staging"}, STAGING_OVERLAY)
    config = merge_config(config, {
        "server": {"engine_port": ports["engine"], "interface_port": ports["interface"],
                   "artifacts_port": ports["artifacts"]},
        "paths": {"data_dir": str(data_dir)},
    })
    features = dict(config.get("features") or {})
    disabled = [f for f in dict.fromkeys([*(features.get("disabled") or []), *DISABLED_FEATURES])
                if f not in keep_features]
    features["disabled"] = disabled
    config["features"] = features
    for item in extra:
        key, sep, raw = item.partition("=")
        if not sep or not key.strip():
            raise StagingError(f"--set {item!r}: expected KEY=VALUE (KEY dotted, VALUE in YAML)")
        set_dotted(config, key.strip(), yaml.safe_load(raw))
    return config


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #

def create(args) -> dict:
    stage = stage_dir(args)
    if (stage / MARKER).exists():
        raise StagingError(f"{stage} already holds a staging copy: use `start`, or remove the folder to make a new one")
    if stage.exists() and any(stage.iterdir()):
        raise StagingError(f"{stage} exists and is not empty: choose another --name or --root")
    local = Path(os.path.expanduser(args.local_config)).resolve() if args.local_config else None
    if local is not None and not local.is_file():
        raise StagingError(f"--local-config {local}: no such file")
    live = live_config(local)
    source = resolve(args.source_data) if args.source_data else resolve(str((live.get("paths") or {}).get("data_dir", "data")))
    if not source.is_dir():
        raise StagingError(f"the live data folder {source} does not exist: name it with --source-data")
    ports = {"engine": args.engine_port, "interface": args.interface_port, "artifacts": args.artifacts_port}
    check_ports(ports, live_ports(live))
    data_dir = stage / "data"
    if data_dir.resolve() == source or source in data_dir.resolve().parents or data_dir.resolve() in source.parents:
        raise StagingError(f"the staging folder {stage} overlaps the live data folder {source}")
    started = time.monotonic()
    data_dir.mkdir(parents=True, exist_ok=True)
    report = copy_data(source, data_dir)
    old, new = str(source), str(data_dir)
    report["rewritten_files"] = rewrite_text_files(data_dir, old, new)
    report["rewritten_values"] = {rel: rewrite_sqlite(data_dir / rel, old, new) for rel in report["sqlite"]}
    config_dir = stage / "config"
    config_dir.mkdir(exist_ok=True)
    config = staging_config(live, data_dir, ports, args.keep_feature, args.set)
    header = (f"# CarlEgid STAGING configuration ({datetime.now().isoformat(timespec='seconds')}): the live settings\n"
              f"# merged with scripts/dev/staging.py's overlay. Data: {data_dir}\n")
    (config_dir / "settings.yaml").write_text(header + yaml.safe_dump(config, sort_keys=False, allow_unicode=True),
                                              encoding="utf-8")
    # Already merged above: the sibling overlay is empty, so every reader (engine, interface, CLI) sees one file
    (config_dir / "settings.local.yaml").write_text("# empty: settings.yaml beside it is already merged\n",
                                                    encoding="utf-8")
    marker = {"created": datetime.now().isoformat(timespec="seconds"), "source_data": str(source),
              "local_config": str(local) if local else None, "project": str(PROJECT_DIR), "ports": ports,
              "config": str(config_dir / "settings.yaml"), "data_dir": str(data_dir),
              "disabled_features": config["features"]["disabled"], "set": list(args.set),
              "copy": {k: v for k, v in report.items() if k != "rewritten_files"} |
                      {"rewritten_files": len(report["rewritten_files"])},
              "copy_seconds": round(time.monotonic() - started, 2)}
    hidden = hidden_part(stage)
    if hidden:
        marker["warning"] = (f"the copy is inside the hidden folder {hidden}: CarlEgid treats every file there as "
                             "sensitive, so the agent asks a permission even to read a chat's own attachment (the "
                             "live instance does not). Use a visible --root to see the live behaviour.")
    (stage / MARKER).write_text(json.dumps(marker, indent=2), encoding="utf-8")
    return marker


def environment(stage: Path, marker: dict) -> dict[str, str]:
    """The variables a process needs to be (or to talk to) this staging copy, never the live one."""
    return {"CARLEGID_CONFIG": marker["config"],
            "CARLEGID_LOCAL_CONFIG": str(Path(marker["config"]).with_name("settings.local.yaml")),
            STAGING_ENV: "1",
            "CARLEGID_ENGINE_URL": f"http://127.0.0.1:{marker['ports']['engine']}",
            "CARLEGID_CLI_CONFIG": str(stage / "cli.json"),        # never the owner's ~/.config/carlegid/cli.json
            "CARLEGID_HISTORY": str(stage / "cli_history")}


def pid_file(marker: dict, name: str) -> Path:
    return Path(marker["data_dir"]) / "run" / f"{name}.pid"


def process_of(marker: dict, name: str) -> int | None:
    """The PID of this staging copy's process `name`, only when its environment names this staging configuration."""
    try:
        pid = int(pid_file(marker, name).read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    try:
        environ = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
    except OSError:
        return None
    pattern = "engine.main" if name == "engine" else "serve_interface.py"
    if pattern not in cmdline:
        return None
    if f"CARLEGID_CONFIG={marker['config']}".encode() not in environ:
        return None
    return pid


def http(url: str, method: str = "GET", timeout: float = 10.0) -> dict | None:
    request = urllib.request.Request(url, method=method, data=b"" if method == "POST" else None)
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=ssl._create_unverified_context()) as response:
            return json.loads(response.read() or b"{}")
    except (urllib.error.URLError, OSError, ValueError):
        return None


def start(args) -> dict:
    stage = stage_dir(args)
    if not (stage / MARKER).exists():
        marker = create(args)
        print(f"created {stage} ({marker['copy']['files']} files, {marker['copy']['bytes'] / 1e6:.1f} MB, "
              f"{marker['copy_seconds']} s)")
    marker = read_marker(stage)
    ports = marker["ports"]
    check_ports(ports, live_ports(live_config(Path(marker["local_config"]) if marker.get("local_config") else None)))
    env = {**os.environ, **environment(stage, marker)}
    logs = Path(marker["data_dir"]) / "logs"
    (Path(marker["data_dir"]) / "run").mkdir(parents=True, exist_ok=True)
    logs.mkdir(parents=True, exist_ok=True)
    names = ["engine"] + ([] if args.no_interface else ["interface"])
    commands = {"engine": [engine_python(), "-m", "engine.main"],
                "interface": [engine_python(), "interface/serve_interface.py"]}
    port_of = {"engine": ports["engine"], "interface": ports["interface"]}
    began = time.monotonic()
    to_start = [name for name in names if not process_of(marker, name)]
    busy = [port for name in to_start
            for port in ([port_of[name]] + ([ports["artifacts"]] if name == "engine" else [])) if port_in_use(port)]
    if busy:                                        # checked before anything starts: never half a staging copy
        raise StagingError(f"port(s) {busy} already in use by another program (choose others with --engine-port, "
                           "--interface-port, --artifacts-port at create, or --no-interface)")
    for name in names:
        if name not in to_start:
            print(f"  {name} already running (PID {process_of(marker, name)})")
            continue
        with (logs / f"{name}.log").open("ab") as log:
            process = subprocess.Popen(commands[name], cwd=PROJECT_DIR, env=env, stdout=log, stderr=subprocess.STDOUT,
                                       stdin=subprocess.DEVNULL, start_new_session=True)
        pid_file(marker, name).write_text(str(process.pid), encoding="utf-8")
        print(f"  {name} started (PID {process.pid}), log: {logs / (name + '.log')}")
    engine_url = f"http://127.0.0.1:{ports['engine']}"
    deadline = time.monotonic() + START_TIMEOUT_S
    health = None
    while time.monotonic() < deadline:
        health = http(engine_url + "/api/health", timeout=3)
        if health:
            break
        if process_of(marker, "engine") is None:
            raise StagingError(f"the staging engine exited: see {logs / 'engine.log'}")
        time.sleep(1)
    if not health:
        raise StagingError(f"the staging engine did not answer in {START_TIMEOUT_S} s: see {logs / 'engine.log'}")
    report = status_report(stage, marker)
    report["start_seconds"] = round(time.monotonic() - began, 1)
    return report


def status_report(stage: Path, marker: dict) -> dict:
    ports = marker["ports"]
    engine_url = f"http://127.0.0.1:{ports['engine']}"
    return {"folder": str(stage), "config": marker["config"], "data_dir": marker["data_dir"],
            "engine": {"pid": process_of(marker, "engine"), "url": engine_url,
                       "health": http(engine_url + "/api/health", timeout=3)},
            "interface": {"pid": process_of(marker, "interface"), "url": f"http://127.0.0.1:{ports['interface']}"},
            "artifacts_port": ports["artifacts"], "disabled_features": marker.get("disabled_features"),
            "created": marker.get("created"), "source_data": marker.get("source_data")}


def stop(args) -> dict:
    stage = stage_dir(args)
    marker = read_marker(stage)
    stopped = {}
    for name in ("interface", "engine"):
        pid = process_of(marker, name)
        if pid is None:
            stopped[name] = "not running"
            pid_file(marker, name).unlink(missing_ok=True)
            continue
        os.kill(pid, signal.SIGTERM)
        deadline = time.monotonic() + STOP_TIMEOUT_S
        while time.monotonic() < deadline and Path(f"/proc/{pid}").exists():
            try:                                    # reap it when this process started it (same session)
                os.waitpid(pid, os.WNOHANG)
            except ChildProcessError:
                pass
            time.sleep(0.25)
        if Path(f"/proc/{pid}").exists() and process_of(marker, name) == pid:
            os.kill(pid, signal.SIGKILL)
            stopped[name] = f"killed after {STOP_TIMEOUT_S} s"
        else:
            stopped[name] = "stopped"
        pid_file(marker, name).unlink(missing_ok=True)
    return {"folder": str(stage), "stopped": stopped,
            "note": f"the staging folder stays: remove {stage} when it is no longer needed"}


# --------------------------------------------------------------------------- #
# Command line
# --------------------------------------------------------------------------- #

def parser() -> argparse.ArgumentParser:
    main = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                   formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = main.add_subparsers(dest="command", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--name", default=DEFAULT_NAME, help="the staging copy's name (default: %(default)s)")
    common.add_argument("--root", default=str(DEFAULT_ROOT), help="folder of the staging copies (default: %(default)s)")
    making = argparse.ArgumentParser(add_help=False)
    making.add_argument("--source-data", help="the live data folder (default: paths.data_dir of the configuration)")
    making.add_argument("--local-config", help="the live settings.local.yaml (default: the one beside settings.yaml)")
    making.add_argument("--engine-port", type=int, default=DEFAULT_PORTS["engine"])
    making.add_argument("--interface-port", type=int, default=DEFAULT_PORTS["interface"])
    making.add_argument("--artifacts-port", type=int, default=DEFAULT_PORTS["artifacts"])
    making.add_argument("--keep-feature", action="append", default=[],
                        help=f"keep a feature the staging copy turns off ({', '.join(DISABLED_FEATURES)})")
    making.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                        help="one more setting of the copy, dotted key and YAML value (e.g. ollama.default_model=qwen3.5:4b)")
    commands.add_parser("create", parents=[common, making], help="copy the data and write the configuration")
    starting = commands.add_parser("start", parents=[common, making], help="start it (created first when missing)")
    starting.add_argument("--no-interface", action="store_true", help="the engine only")
    status = commands.add_parser("status", parents=[common], help="is it running, where, which features are off")
    status.add_argument("--json", action="store_true")
    commands.add_parser("env", parents=[common], help="shell lines that point a client at this copy")
    commands.add_parser("stop", parents=[common], help="stop its processes (the folder stays)")
    return main


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "create":
            result = create(args)
        elif args.command == "start":
            result = start(args)
        elif args.command == "status":
            stage = stage_dir(args)
            result = status_report(stage, read_marker(stage))
        elif args.command == "env":
            stage = stage_dir(args)
            for key, value in environment(stage, read_marker(stage)).items():
                print(f"export {key}={json.dumps(value)}")
            return 0
        else:
            result = stop(args)
    except StagingError as exc:
        print(f"staging: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
