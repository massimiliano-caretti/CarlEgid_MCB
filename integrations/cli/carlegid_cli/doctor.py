"""
`carlegid doctor`: the deterministic health checks of CarlEgid in the terminal (no model is involved).

With the engine running, the checks come from GET /api/system/doctor (POST with --mcp) (engine/maintenance/doctor.py: Ollama, models,
GPU/VRAM, RAM, Ollama tuning, sandbox, ports, disk, language servers, the open project's toolchains / tests /
linters / git, MCP connectors). The route is owner-only: from this computer the CLI is the owner; from another
device it needs the owner's token (CARLEGID_TOKEN).

When the engine does not answer, a few LOCAL checks still run here (engine port, Ollama, bubblewrap, disk space of
the project folder) so the output says what to start or install.

    carlegid doctor                       checks, one line each (✔ ok, ! warning, ✖ failure, · information)
    carlegid doctor --project PATH        also the toolchains, tests, linters and git of PATH
    carlegid doctor --mcp                 also a TEST start of every MCP connector (slower)
    carlegid doctor --json                the raw report
    carlegid doctor --bundle FILE         saves the support bundle (secrets redacted) to FILE

Exit code: 0 no failure (warnings allowed), 1 at least one failure or the engine not reachable.
"""

from __future__ import annotations

import json
import shutil
import socket
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, TextIO

from carlegid_cli.client import PROJECT_DIR, EngineClient, EngineError
from carlegid_cli.turn import localized

SYMBOLS = {"ok": "✔", "warn": "!", "fail": "✖", "info": "·"}
COLORS = {"ok": "\033[32m", "warn": "\033[33m", "fail": "\033[31m", "info": "\033[2m"}
RESET = "\033[0m"
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"


def _settings_value(section: str, key: str, default: Any) -> Any:
    try:
        import yaml
        data = yaml.safe_load((PROJECT_DIR / "config" / "settings.yaml").read_text(encoding="utf-8")) or {}
        return (data.get(section) or {}).get(key, default) or default
    except Exception:                                   # noqa: BLE001 - optional: defaults otherwise
        return default


def _row(check_id: str, status: str, title: str, detail: str = "", hint: str = "") -> dict:
    return {"id": check_id, "group": "system", "status": status, "title": title, "detail": detail, "hint": hint}


def local_checks(engine_url: str, engine_error: str, project: str | None = None) -> dict[str, Any]:
    """What can be checked without the engine (it is not reachable)."""
    rows = [_row("engine", "fail", "Engine", engine_error, "carlegid start")]
    parsed = urllib.parse.urlparse(engine_url)
    host, port = parsed.hostname or "127.0.0.1", parsed.port or 8780
    try:
        with socket.create_connection((host, port), timeout=0.5):
            rows.append(_row("port_engine", "warn", "Engine port", f"something listens on {host}:{port} but does not answer as CarlEgid"))
    except OSError:
        rows.append(_row("port_engine", "info", "Engine port", f"{host}:{port} is free"))
    ollama_url = str(_settings_value("ollama", "base_url", DEFAULT_OLLAMA_URL)).rstrip("/")
    try:
        with urllib.request.urlopen(f"{ollama_url}/api/version", timeout=3) as response:
            version = json.loads(response.read() or b"{}").get("version", "?")
        rows.append(_row("ollama", "ok", "Ollama", f"running at {ollama_url} (version {version})"))
    except (OSError, ValueError):
        rows.append(_row("ollama", "fail", "Ollama", f"Ollama does not answer at {ollama_url}", "ollama serve"))
    if sys.platform.startswith("linux"):
        found = shutil.which("bwrap")
        rows.append(_row("sandbox", "ok" if found else "warn", "Sandbox",
                         f"bubblewrap: {found}" if found else "bubblewrap is not installed: no file-system isolation",
                         "" if found else "install the 'bubblewrap' package of your distribution"))
    target = Path(project).expanduser() if project else PROJECT_DIR
    try:
        usage = shutil.disk_usage(target)
        ratio = usage.free / usage.total if usage.total else 0
        rows.append(_row("disk", "fail" if ratio < 0.01 else "warn" if ratio < 0.05 else "ok", "Disk space",
                         f"{usage.free / 1e9:.1f} GB free of {usage.total / 1e9:.1f} GB ({ratio:.0%})"))
    except OSError as exc:
        rows.append(_row("disk", "fail", "Disk space", str(exc)))
    return {"checks": rows, "status": "fail", "engine": False, "llm_used": False}


def print_report(report: dict, out: TextIO, color: bool, language: str | None = None) -> None:
    group = None
    for row in report.get("checks") or []:
        if row.get("group") != group:
            group = row.get("group")
            out.write(f"\n{str(group or '').upper()}\n")
        status = str(row.get("status") or "info")
        symbol = SYMBOLS.get(status, "?")
        if color:
            symbol = f"{COLORS.get(status, '')}{symbol}{RESET}"
        title, detail = localized(row, "title", language), localized(row, "detail", language)
        out.write(f"  {symbol} {title}" + (f": {detail}" if detail else "") + "\n")
        if row.get("hint") and status in ("warn", "fail"):
            hint = str(row["hint"]).replace("\n", "\n        ")       # a multi-line fix stays under its arrow
            out.write(f"      → {hint}\n")
    counts = report.get("counts") or {}
    if counts:
        out.write(f"\n{counts.get('ok', 0)} ok, {counts.get('warn', 0)} warnings, {counts.get('fail', 0)} failures "
                  "(no model was used)\n")
    out.flush()


def save_bundle(client: EngineClient, target: Path, project: str | None, err: TextIO) -> bool:
    """
    The support bundle written to `target`, a NEW file: an existing file is never overwritten (it may be the user's
    own; choose another name), and the file appears only complete (exclusive create, removed if the write fails).
    """
    if target.exists():
        err.write(f"error: support bundle not saved: {target} already exists (choose another file name)\n")
        return False
    try:
        bundle = client.get("/api/system/doctor/bundle" + (f"?{urllib.parse.urlencode({'project': project})}"
                                                           if project else ""))
        text = json.dumps(bundle, indent=2, ensure_ascii=False)
        with target.open("x", encoding="utf-8") as handle:        # "x": fails if the file appeared meanwhile
            try:
                handle.write(text)
            except OSError:
                handle.close()
                target.unlink(missing_ok=True)                      # our own partial file, created just above
                raise
    except (EngineError, OSError) as exc:
        err.write(f"error: support bundle not saved: {getattr(exc, 'detail', exc)}\n")
        return False
    err.write(f"support bundle saved: {target} ({bundle.get('secrets_masked', 0) if isinstance(bundle, dict) else 0} secrets masked)\n")
    return True


def cmd_doctor(client: EngineClient, args, out: TextIO, err: TextIO, color: bool) -> int:
    try:
        if args.mcp:
            # the connector test starts programs: a POST (the engine refuses it as a GET)
            report = client.post("/api/system/doctor", {"project": args.project_path, "mcp": True})
        else:
            query = {"project": args.project_path} if args.project_path else {}
            report = client.get("/api/system/doctor" + (f"?{urllib.parse.urlencode(query)}" if query else ""))
    except EngineError as exc:
        if exc.status == 0:
            report = local_checks(client.base_url, exc.detail, args.project_path)
        elif exc.status in (401, 403):
            err.write(f"error: {exc.detail} (the doctor is for the owner: run it on the CarlEgid computer "
                      "or set CARLEGID_TOKEN to the owner's session token)\n")
            return 1
        else:
            err.write(f"error: {exc.detail}\n")
            return 1
    if args.bundle and report.get("engine", True):
        save_bundle(client, Path(args.bundle).expanduser(), args.project_path, err)
    if args.json:
        out.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    else:
        print_report(report, out, color, getattr(args, "lang", None))
    return 1 if report.get("status") == "fail" or any(r.get("status") == "fail" for r in report.get("checks") or []) else 0
