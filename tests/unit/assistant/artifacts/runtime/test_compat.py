"""The chat-assistant aliases (runtime/compat.py) run in Node.js against a stand-in window.carlegid: readFile gives
bytes, or text with an encoding; claude.complete gives the ask answer."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from engine.assistant.artifacts.runtime import compat

SCRIPT = """
const window = { carlegid: {
  ask: (q) => Promise.resolve("answer to " + q),
  files: { read: (name) => Promise.resolve({ name, base64: Buffer.from("città,1\\n").toString("base64") }) } } };
globalThis.window = window; globalThis.atob = (s) => Buffer.from(s, "base64").toString("latin1");
%s
(async () => {
  const bytes = await window.fs.readFile("data.csv");
  const text = await window.fs.readFile("data.csv", { encoding: "utf8" });
  const answer = await window.claude.complete("2+2");
  console.log(JSON.stringify({ bytes: Array.from(bytes).length, text, answer }));
})();
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_aliases_call_the_bridge(tmp_path):
    code = compat.script({"ask": True, "chat_files": True})
    code = code.split(">", 1)[1].rsplit("</script>", 1)[0]
    (tmp_path / "run.cjs").write_text(SCRIPT % code, encoding="utf-8")
    done = subprocess.run(["node", str(tmp_path / "run.cjs")], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == {"bytes": 9, "text": "città,1\n", "answer": "answer to 2+2"}
