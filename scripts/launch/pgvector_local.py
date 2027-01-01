"""
A local PostgreSQL + pgvector server for CarlEgid's shared document collections (FEAT-22, knowledge.pgvector): the
pgvector/pgvector:pg17 image already on this computer (never pulled), on 127.0.0.1 only, its data in
<data>/pgvector/pgdata, its password generated once into <data>/pgvector/password (mode 600, never printed, never in
a settings file). The container runs as your own user, so every file it writes stays yours.

    python scripts/launch/pgvector_local.py --check      Docker, the image, the port, the venv, the password file
    python scripts/launch/pgvector_local.py --start      starts it (made on the first start), waits until it answers
    python scripts/launch/pgvector_local.py --status     the container and a real query through CarlEgid's helper
    python scripts/launch/pgvector_local.py --stop       stops it (data kept; --remove also removes the container,
                                                         never the data folder)
    python scripts/launch/pgvector_local.py --settings   the config/settings.local.yaml block that switches it on

Options: --port (8805), --name (carlegid-pgvector), --data-dir (the engine's paths.data_dir). Another server (shared
by several computers) needs no launcher: set knowledge.pgvector_dsn to it and its password in the password file.

The client side, CarlEgid's own small venv (the shared conda environments are never changed):
    ~/miniforge3/envs/chatbot_llm/bin/python -m venv --system-site-packages ~/.local/opt/carlegid-pg
    ~/.local/opt/carlegid-pg/bin/python -m pip install "psycopg[binary]" pgvector       (about 4 MB downloaded)
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
IMAGE = "pgvector/pgvector:pg17"
NAME = "carlegid-pgvector"
HOST, PORT = "127.0.0.1", 8805                   # loopback; never 8770-8779
USER = DATABASE = "carlegid"
READY_WAIT_S = 90
VENV_PYTHON = Path.home() / ".local" / "opt" / "carlegid-pg" / "bin" / "python"
HELPER = ROOT / "engine" / "sandbox" / "helpers" / "pgvector_store.py"


# --------------------------------------------------------------------------- #
# Paths and the password
# --------------------------------------------------------------------------- #

def data_dir() -> Path:
    """The engine's data folder (paths.data_dir), else <repository>/data."""
    sys.path.insert(0, str(ROOT))
    try:
        from engine.core.settings import get_settings
        return Path(get_settings().paths.data_dir)
    except Exception:                                  # settings unreadable: the default folder
        return ROOT / "data"


def password_file(folder: Path) -> Path:
    return folder / "pgvector" / "password"


def ensure_password(path: Path) -> bool:
    """A new random password in a file only its owner reads (600) when there is none; True when made now."""
    if path.is_file():
        os.chmod(path, 0o600)
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(secrets.token_urlsafe(32) + "\n")
    return True


def dsn(port: int = PORT) -> str:
    return f"postgresql://{USER}@{HOST}:{port}/{DATABASE}"


# --------------------------------------------------------------------------- #
# Docker
# --------------------------------------------------------------------------- #

def docker(*args: str, timeout: float = 120) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)


def container_state(name: str = NAME) -> str:
    """running | exited | created | ... | "" (no such container)."""
    done = docker("inspect", "-f", "{{.State.Status}}", name)
    return done.stdout.strip() if done.returncode == 0 else ""


def port_free(port: int) -> bool:
    """Nothing listens on the loopback port (it can be bound now)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind((HOST, port))
        except OSError:
            return False
        return True


def run_command(name: str, port: int, folder: Path) -> list[str]:
    """`docker run` of the server: loopback port, your user, the data and the password file mounted, no pull."""
    store = folder / "pgvector"
    return ["docker", "run", "-d", "--name", name, "--pull", "never", "--restart", "no",
            "--user", f"{os.getuid()}:{os.getgid()}", "-p", f"{HOST}:{port}:5432",
            "-e", f"POSTGRES_USER={USER}", "-e", f"POSTGRES_DB={DATABASE}",
            "-e", "POSTGRES_PASSWORD_FILE=/run/carlegid/password", "-e", "PGDATA=/var/lib/postgresql/data/pgdata",
            "-v", f"{store / 'pgdata'}:/var/lib/postgresql/data/pgdata",
            "-v", f"{password_file(folder)}:/run/carlegid/password:ro",
            "--label", "carlegid=pgvector", IMAGE]


# --------------------------------------------------------------------------- #
# Actions
# --------------------------------------------------------------------------- #

def check(name: str, port: int, folder: Path) -> list[tuple[str, bool, str]]:
    rows: list[tuple[str, bool, str]] = []
    has_docker = shutil.which("docker") is not None
    rows.append(("docker", has_docker, shutil.which("docker") or "not installed"))
    image = docker("image", "inspect", "-f", "{{.Id}}", IMAGE) if has_docker else None
    rows.append(("image", bool(image and image.returncode == 0), IMAGE if image and image.returncode == 0
                 else f"{IMAGE} is not on this computer (never pulled by this script)"))
    state = container_state(name) if has_docker else ""
    rows.append(("port", port_free(port) or state == "running", f"{HOST}:{port}" + (f" ({name} {state})" if state else "")))
    venv = VENV_PYTHON.exists() and subprocess.run([str(VENV_PYTHON), "-c", "import psycopg, pgvector"],
                                                   capture_output=True, timeout=60).returncode == 0
    rows.append(("venv", venv, str(VENV_PYTHON) if venv else f"{VENV_PYTHON}: see this script's docstring"))
    secret = password_file(folder)
    mode = oct(secret.stat().st_mode & 0o777) if secret.is_file() else "made at the first --start"
    rows.append(("password", not secret.is_file() or (secret.stat().st_mode & 0o077) == 0, f"{secret} ({mode})"))
    return rows


def wait_ready(name: str, timeout: float = READY_WAIT_S) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if docker("exec", name, "pg_isready", "-h", "127.0.0.1", "-U", USER, "-d", DATABASE, timeout=20).returncode == 0:
            return True
        time.sleep(1.0)
    return False


def start(name: str = NAME, port: int = PORT, folder: Path | None = None) -> int:
    folder = folder or data_dir()
    if ensure_password(password_file(folder)):
        print(f"password generated in {password_file(folder)} (mode 600)")
    pgdata = folder / "pgvector" / "pgdata"
    pgdata.mkdir(parents=True, exist_ok=True)
    os.chmod(pgdata, 0o700)
    state = container_state(name)
    if state == "running":
        print(f"{name} already running on {HOST}:{port}")
        return 0
    if state:
        done = docker("start", name)
    else:
        if not port_free(port):
            print(f"port {port} is taken by another program", file=sys.stderr)
            return 1
        done = subprocess.run(run_command(name, port, folder), capture_output=True, text=True, timeout=120)
    if done.returncode != 0:
        print(done.stderr.strip() or done.stdout.strip(), file=sys.stderr)
        return 1
    if not wait_ready(name):
        print(f"{name} did not answer within {READY_WAIT_S} s: docker logs {name}", file=sys.stderr)
        return 1
    print(f"{name} ready: {dsn(port)} (password in {password_file(folder)})")
    return 0


def stop(name: str = NAME, remove: bool = False) -> int:
    state = container_state(name)
    if not state:
        print(f"no container {name}")
        return 0
    if state == "running":
        done = docker("stop", "-t", "20", name)
        if done.returncode != 0:
            print(done.stderr.strip(), file=sys.stderr)
            return 1
    if remove:
        docker("rm", name)
    print(f"{name} stopped" + (" and removed (data kept)" if remove else " (data kept)"))
    return 0


def helper_health(port: int, folder: Path) -> dict:
    """One health request through CarlEgid's helper in the venv: the whole client chain checked."""
    sys.path.insert(0, str(ROOT))
    from engine.knowledge.vector_stores.pgvector_store import read_password

    env = {**os.environ, "CARLEGID_PG_DSN": dsn(port), "PGPASSWORD": read_password(password_file(folder))}
    done = subprocess.run([str(VENV_PYTHON), str(HELPER), "--serve"], input='{"op": "health"}\n', env=env,
                          capture_output=True, text=True, timeout=60)
    answers = [json.loads(line[len("@@RESULT "):]) for line in done.stdout.splitlines() if line.startswith("@@RESULT ")]
    return answers[-1] if answers else {"ok": False, "error": done.stderr.strip()[-300:]}


def settings_block(port: int = PORT) -> str:
    return "\n".join(["knowledge:", "  pgvector: true                       # FEAT-22: collections may be kept in PostgreSQL",
                      "  vector_store: local                  # local | pgvector: the default of the collections",
                      f"  pgvector_dsn: \"{dsn(port)}\"", "  pgvector_password_file: \"\"           # <data>/pgvector/password"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="A local PostgreSQL + pgvector server for CarlEgid (FEAT-22)")
    action = parser.add_mutually_exclusive_group(required=True)
    for flag in ("--check", "--start", "--stop", "--status", "--settings"):
        action.add_argument(flag, action="store_true")
    parser.add_argument("--remove", action="store_true", help="with --stop: remove the container too (data kept)")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--name", default=NAME)
    parser.add_argument("--data-dir", type=Path, default=None)
    args = parser.parse_args(argv)
    if 8770 <= args.port <= 8779:
        parser.error("ports 8770-8779 are reserved")
    folder = args.data_dir or data_dir()
    if args.settings:
        print(settings_block(args.port))
        return 0
    if args.check:
        rows = check(args.name, args.port, folder)
        for label, ok, detail in rows:
            print(f"{'ok ' if ok else 'NO '} {label:9} {detail}")
        return 0 if all(ok for _, ok, _ in rows) else 1
    if args.start:
        return start(args.name, args.port, folder)
    if args.stop:
        return stop(args.name, args.remove)
    state = container_state(args.name)
    print(f"{args.name}: {state or 'absent'}")
    if state == "running":
        print(json.dumps(helper_health(args.port, folder)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
