"""
Go resolution of the API cards (engine/coding/assist/api_cards.py): `go doc pkg.Name` (only when `go` is on PATH;
GOPROXY=off: never the network; -mod=readonly: go.mod is never rewritten), module versions from go.mod.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from engine.coding.assist.api.model import DEFAULT_TIMEOUT_S, MAX_GO_NAMES, ApiInfo, ApiName

logger = logging.getLogger(__name__)


def _go_versions(root: Path) -> dict[str, str]:
    try:
        text = (root / "go.mod").read_text(errors="replace")
    except OSError:
        return {}
    return dict(re.findall(r"^\s*(?:require\s+)?([\w.\-/]+\.[\w.\-/]+)\s+(v[\w.\-+]+)", text, re.MULTILINE))


def _parse_go_doc(info: ApiInfo, output: str) -> None:
    lines = [line for line in output.splitlines() if not line.startswith("package ")]
    body = [line for line in lines if line.strip()]
    if not body:
        return
    info.status = "ok"
    info.signature = body[0].strip().rstrip("{").strip()
    info.kind = info.signature.split(" ", 1)[0]
    described = (line.strip() for line in body[1:] if line.startswith("    ") and not line.strip().startswith(("//", "}")))
    info.doc = next(described, "")
    info.members = re.findall(r"^func \([^)]*\) (\w+)\(", output, re.MULTILINE)[:30]


def resolve_go(root: Path, names: list[ApiName], timeout_s: float = DEFAULT_TIMEOUT_S) -> dict[str, ApiInfo]:
    """{name: ApiInfo} from `go doc` (only when go is on PATH; never touches the network)."""
    go = shutil.which("go")
    if not go or not names:
        return {}
    versions = _go_versions(root)
    # -mod=readonly: `go doc` never rewrites the user's go.mod/go.sum (a module that needs an update fails:
    # the name stays "unknown", which shows no card)
    env = {**os.environ, "GOPROXY": "off", "GOFLAGS": "-mod=readonly", "GOTOOLCHAIN": "local"}
    deadline = time.monotonic() + timeout_s
    results: dict[str, ApiInfo] = {}
    for item in names[:MAX_GO_NAMES]:
        remaining = deadline - time.monotonic()
        if remaining <= 0.2:
            break
        module_version = next((v for module, v in sorted(versions.items(), key=lambda pair: -len(pair[0]))
                               if item.package == module or item.package.startswith(module + "/")), "")
        info = ApiInfo(item.name, "go", "unknown", package=item.package, version=module_version, stdlib=item.stdlib)
        try:
            done = subprocess.run([go, "doc", item.name], cwd=str(root), env=env, capture_output=True, text=True,
                                  timeout=min(remaining, 4.0))
        except (OSError, subprocess.TimeoutExpired) as exc:
            logger.debug("go doc %s failed: %s", item.name, exc)
            continue
        output = (done.stdout or "") + (done.stderr or "")
        missing = re.search(r"no symbol (\w+) in package", output)
        if done.returncode != 0 and missing:
            info.status, info.parent, info.missing = "missing", item.package, missing.group(1)
        elif done.returncode == 0:
            _parse_go_doc(info, done.stdout)
        results[item.name] = info
    return results
