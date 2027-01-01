"""The dependency audit of the security gate: offline it is reported as not run, never as a pass; with no audit tool
for the ecosystem it says so (moved from test_security_gate_mutation.py, which may not grow)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from engine.coding.verification.security_gate import SecurityGate


def write(root: Path, files: dict[str, str]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def run(coro):
    return asyncio.run(coro)


def test_dependency_audit_offline_is_not_run(tmp_path):
    root = write(tmp_path / "p", {"package.json": json.dumps({"dependencies": {"lodash": "4.17.20"}}),
                                  "package-lock.json": json.dumps({"packages": {}})})
    gate = SecurityGate(root, level="thorough", work_dir=tmp_path / "w")

    async def executor(command, cwd, timeout, env):
        if "audit" in command:
            return 1, "npm ERR! code ENOTFOUND\nnpm ERR! getaddrinfo ENOTFOUND registry.npmjs.org"
        return 0, "{}"

    gate.executor = executor
    gate.tool = lambda name: "/usr/bin/npm" if name == "npm" else None      # npm present, whatever this machine has
    outcome = run(gate.check({"package.json": None}))
    assert not outcome.vulnerabilities
    assert {"what": "dependency audit: npm audit", "why": "it needs the network and could not reach it"} in outcome.not_run
    # nothing installed for the ecosystem: reported, never installed
    bare = write(tmp_path / "q", {"go.mod": "module x\nrequire github.com/a/b v1.0.0\n"})
    other = SecurityGate(bare, level="thorough", work_dir=tmp_path / "w2")
    other.tool = lambda name: None
    result = run(other.check({"go.mod": None}))
    assert any(item["what"] == "dependency audit" and "no audit tool" in item["why"] for item in result.not_run)
