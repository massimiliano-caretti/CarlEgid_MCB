"""Coding harnesses (engine/coding/harnesses): command and config building, a fake harness run, timeout, parsing."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from engine.coding.harnesses import endpoint
from engine.coding.harnesses.base import KEY_ENV, Endpoint
from engine.coding.harnesses.hermes import HermesHarness
from engine.coding.harnesses.opencode import OpenCodeHarness
from engine.coding.harnesses.pi import PiHarness
from engine.coding.harnesses.runner import plain_executor, run_harness
from engine.core.settings.coding_harnesses import CodingHarnessesSettings

TARGET = Endpoint("http://127.0.0.1:8770/v1", "qwen3.8:27b-opencode")

# A stand-in for `opencode run --format json`: edits a file in its folder, prints OpenCode's events, can sleep
FAKE = r'''
import json, os, sys, time
if "--sleep" in os.environ.get("FAKE_MODE", ""):
    time.sleep(30)
assert os.path.isfile(os.environ["OPENCODE_CONFIG"]), "config missing"
open("fixed.py", "w").write("print('fixed')\n")
for event in ({"type": "step_start"}, {"type": "text", "part": {"text": "Fixed the parser."}},
              {"type": "step_finish", "part": {"tokens": {"input": 120, "output": 30}}}):
    print(json.dumps(event), flush=True)
'''


def _settings(**options) -> SimpleNamespace:
    return SimpleNamespace(coding_harnesses=CodingHarnessesSettings(**options),
                           server=SimpleNamespace(engine_host="127.0.0.1", engine_port=8770))


def _fake(tmp_path: Path) -> str:
    script = tmp_path / "fake_opencode"
    script.write_text(f"#!{sys.executable}\n{FAKE}")
    script.chmod(0o755)
    return str(script)


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "project"
    repo.mkdir()
    (repo / "parser.py").write_text("print('bug')\n")
    for args in (["init", "-q"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "start"]):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
    return repo


# --------------------------------------------------------------------------- #
# Settings and choices
# --------------------------------------------------------------------------- #

def test_off_by_default_and_auto_picks_the_configured_default():
    assert CodingHarnessesSettings().enabled is False
    assert endpoint.pick(_settings(), "auto").name == "opencode"
    assert endpoint.pick(_settings(default="hermes"), None).name == "hermes"
    assert endpoint.pick(_settings(), "nope") is None
    assert endpoint.model_for(_settings(), PiHarness()) == "qwen3.8:27b-pi"
    assert endpoint.base_url(_settings()) == "http://127.0.0.1:8770/v1" and endpoint.uses_own_api(_settings())
    assert not endpoint.uses_own_api(_settings(base_url="http://127.0.0.1:8080/v1/"))


# --------------------------------------------------------------------------- #
# Command lines and CarlEgid's own config copies (the key only as an env reference)
# --------------------------------------------------------------------------- #

def test_each_launch_writes_its_config_in_the_state_folder_never_the_key(tmp_path):
    for harness in (PiHarness(), OpenCodeHarness(), HermesHarness()):
        launch = harness.launch("/bin/x", "-rf fix it", TARGET, tmp_path / harness.name, 50)
        assert all(path.is_relative_to(tmp_path / harness.name) for path in launch.files)
        assert all(str(value).startswith(str(tmp_path)) for key, value in launch.env.items()
                   if key.endswith(("_HOME", "_DIR", "CONFIG")) and key != "HERMES_RUNTIME_DIR")
        assert any(KEY_ENV in text for text in launch.files.values()) and "dummy" not in "".join(launch.files.values())
    pi = PiHarness().launch("/bin/pi", "task", TARGET, tmp_path, 50)
    assert json.loads(next(iter(pi.files.values())))["providers"]["carlegid"]["api"] == "openai-completions"
    assert pi.argv[-2:] == ["--", "task"] and "--no-approve" in pi.argv
    hermes = HermesHarness().launch("/bin/hermes", "-q evil", TARGET, tmp_path, 50)
    assert "-q evil" not in hermes.argv and "--query-file" in hermes.argv and "--yolo" in hermes.argv
    opencode = OpenCodeHarness().config(TARGET, 50)
    assert opencode["permission"]["webfetch"] == "deny" and opencode["agent"]["build"]["steps"] == 50


def test_parsers_read_final_message_tokens_and_steps():
    pi = PiHarness().parse("\n".join(json.dumps(e) for e in (
        {"type": "turn_end"}, {"type": "message_end", "message": {"role": "assistant", "usage": {"input": 5, "output": 2},
                                                                  "content": [{"type": "text", "text": "done"}]}},
        {"type": "turn_end"})))
    assert (pi.final, pi.input_tokens, pi.output_tokens, pi.steps) == ("done", 5, 2, 2)
    hermes = HermesHarness().parse('noise\n{"type":"tool_use","name":"terminal"}\n'
                                   '{"type":"result","text":"all green","tokens":{"input":9,"output":4}}')
    assert (hermes.final, hermes.input_tokens, hermes.steps) == ("all green", 9, 1)
    assert OpenCodeHarness().parse("plain text only").final == "plain text only"


# --------------------------------------------------------------------------- #
# A run of a fake harness binary
# --------------------------------------------------------------------------- #

def test_fake_harness_run_returns_changed_files_diff_and_counts(tmp_path):
    repo = _repo(tmp_path)
    (repo / "parser.py").write_text("print('dirty before')\n")           # dirty before, untouched by the run
    seen: list[str] = []

    async def on_line(line: str) -> None:
        seen.append(line)
    result = asyncio.run(run_harness(OpenCodeHarness(), _fake(tmp_path), "fix", TARGET, repo, tmp_path / "state",
                                     executor=plain_executor(on_line), timeout_s=60))
    assert result.ok and result.final == "Fixed the parser."
    assert result.files_changed == ["fixed.py"] and "fixed.py" in result.diff
    assert (result.input_tokens, result.output_tokens, result.steps) == (120, 30, 1)
    assert any('"step_finish"' in line for line in seen)                 # the output was streamed line by line
    assert (tmp_path / "state" / "opencode.json").stat().st_mode & 0o077 == 0


def test_a_harness_past_its_timeout_is_stopped(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "--sleep")
    repo = _repo(tmp_path)
    result = asyncio.run(run_harness(OpenCodeHarness(), _fake(tmp_path), "fix", TARGET, repo, tmp_path / "state",
                                     executor=plain_executor(), timeout_s=1))
    assert result.timed_out and not result.ok and result.duration_s < 20
