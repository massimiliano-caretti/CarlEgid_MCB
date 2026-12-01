"""
scripts/eval/staging_ab.py with a fake staging tool: one new copy per arm with its settings, the settings checked,
the command run with the copy's URL and environment, every copy stopped (also after a failed command), the locks held.
The comprehension eval's flags for a staging run (--results-dir, --preflight-only).
"""

from __future__ import annotations

import fcntl
import importlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

EVAL = Path(__file__).resolve().parents[2] / "scripts" / "eval"
sys.path.insert(0, str(EVAL))
staging_ab = importlib.import_module("staging_ab")


class FakeStaging:
    """Stands for `python staging.py start|env|stop`: writes the copy's settings with the --set values."""

    def __init__(self, root: Path, command_codes=(0, 0), honour_set=True):
        self.root, self.codes, self.honour_set = root, list(command_codes), honour_set
        self.calls: list[list[str]] = []

    def __call__(self, argv, **kwargs):
        self.calls.append(list(argv))
        if argv[1].endswith("staging.py"):
            verb, name = argv[2], argv[argv.index("--name") + 1]
            stage = self.root / name
            if verb == "start":
                (stage / "config").mkdir(parents=True)
                sets = [argv[i + 1] for i, a in enumerate(argv) if a == "--set"]
                lines = ["agent:"] + [f"  {s.split('=', 1)[0].split('.')[-1]}: {s.split('=', 1)[1]}"
                                      for s in sets if self.honour_set]
                (stage / "config" / "settings.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")
                return subprocess.CompletedProcess(argv, 0, "started", "")
            if verb == "env":
                env = {"CARLEGID_CONFIG": str(stage / "config" / "settings.yaml"),
                       "CARLEGID_ENGINE_URL": "http://127.0.0.1:8783"}
                return subprocess.CompletedProcess(argv, 0, "".join(f"export {k}={json.dumps(v)}\n"
                                                                    for k, v in env.items()), "")
            return subprocess.CompletedProcess(argv, 0, "stopped", "")
        assert kwargs["env"]["CARLEGID_ENGINE_URL"] == "http://127.0.0.1:8783"
        return subprocess.CompletedProcess(argv, self.codes.pop(0))


def arguments(tmp_path: Path, tool: Path, *extra: str) -> list[str]:
    return ["--root", str(tmp_path), "--prefix", "t11", "--arm", "ic-on:agent.intent_contract=true",
            "--arm", "ic-off:agent.intent_contract=false", "--staging-tool", str(tool), "--lock",
            str(tmp_path / "staging.lock"), *extra, "--", "measure", "--engine", "{engine}", "--label", "t11-{arm}",
            "--results-dir", "{results}"]


@pytest.fixture
def tool(tmp_path: Path) -> Path:
    path = tmp_path / "staging.py"
    path.write_text("# fake\n", encoding="utf-8")
    return path


def test_each_arm_gets_its_own_copy_its_settings_the_command_and_a_stop(tmp_path, tool, capsys):
    fake = FakeStaging(tmp_path)
    assert staging_ab.main(arguments(tmp_path, tool), runner=fake) == 0
    summary = json.loads(capsys.readouterr().out)
    assert [arm["arm"] for arm in summary["arms"]] == ["ic-on", "ic-off"]
    assert all(arm["settings_checked"] and arm["stopped"] and arm["status"] == "ok" for arm in summary["arms"])
    commands = [call for call in fake.calls if call[0] == "measure"]
    assert commands[0] == ["measure", "--engine", "http://127.0.0.1:8783", "--label", "t11-ic-on", "--results-dir",
                           str(tmp_path / "t11_results")]
    assert commands[1][4] == "t11-ic-off"
    verbs = [call[2] for call in fake.calls if call[0] != "measure"]
    assert verbs == ["start", "env", "stop", "start", "env", "stop"]
    names = {call[call.index("--name") + 1] for call in fake.calls if call[0] != "measure"}
    assert len(names) == 2 and all(name.startswith("t11_ic-") for name in names)
    assert list((tmp_path / "t11_results").glob("t11_ab_*.json"))


def test_a_failed_command_still_stops_the_copy_and_wrong_settings_stop_the_ab(tmp_path, tool):
    fake = FakeStaging(tmp_path, command_codes=(3, 0))
    assert staging_ab.main(arguments(tmp_path, tool), runner=fake) == 1
    assert [call[2] for call in fake.calls if call[0] != "measure"].count("stop") == 2
    wrong = FakeStaging(tmp_path / "w", honour_set=False)
    (tmp_path / "w").mkdir()
    assert staging_ab.main(arguments(tmp_path / "w", tool), runner=wrong) == 2
    assert not any(call[0] == "measure" for call in wrong.calls)       # never measured with the wrong settings
    assert [call[2] for call in wrong.calls] == ["start", "env", "stop"]


def test_the_lock_is_held_while_the_arms_run(tmp_path, tool):
    seen = []

    def runner(argv, **kwargs):
        if argv[0] == "measure":
            with open(tmp_path / "staging.lock") as other:
                try:
                    fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    seen.append("free")
                except BlockingIOError:
                    seen.append("held")
        return FakeStaging.__call__(fake, argv, **kwargs)

    fake = FakeStaging(tmp_path)
    assert staging_ab.main(arguments(tmp_path, tool), runner=runner) == 0
    assert seen == ["held", "held"]


def test_arguments_are_checked(tmp_path, tool):
    with pytest.raises(SystemExit):
        staging_ab.parse_args(["--root", str(tmp_path), "--prefix", "x", "--arm", "a:k=v"])       # no command
    with pytest.raises(SystemExit):
        staging_ab.parse_args(["--root", str(tmp_path), "--prefix", "x", "--arm", "bad arm", "--", "cmd"])
    assert staging_ab.parse_arm("ic-on:agent.a=true, agent.b=2") == ("ic-on", ["agent.a=true", "agent.b=2"])
    assert staging_ab.parse_arm("models") == ("models", [])
    with pytest.raises(Exception):
        staging_ab.parse_arm("x:no-value")
    missing = tmp_path / "nowhere.py"
    assert staging_ab.main(["--root", str(tmp_path), "--prefix", "x", "--arm", "a:k=v", "--staging-tool",
                            str(missing), "--", "cmd"], runner=FakeStaging(tmp_path)) == 2


def test_the_comprehension_eval_preflight_only_and_results_dir(tmp_path, monkeypatch, capsys):
    ce = importlib.import_module("run_comprehension_eval")

    class Ready:
        def call(self, method, path, body=None):
            return 200, ([{"name": "qwen3.5:9b"}] if path == "/api/models" else {"status": "ok"})

    monkeypatch.setattr(ce, "check_gpu_free", lambda facts, allow: True)
    monkeypatch.setattr(ce, "environment_facts", lambda **kwargs: {})
    code = ce.main(["--engine", "http://127.0.0.1:8783", "--model", "qwen3.5:9b", "--category", "format",
                    "--preflight-only", "--results-dir", str(tmp_path / "out")], transport=Ready())
    assert code == 0 and "ready" in capsys.readouterr().out and not (tmp_path / "out").exists()
    args = ce.parse_args(["--results-dir", str(tmp_path), "--yield-live"])
    assert args.results_dir == str(tmp_path) and args.yield_live


def test_the_live_data_and_settings_are_passed_to_every_new_copy(tmp_path, tool):
    fake = FakeStaging(tmp_path)
    live = tmp_path / "live"
    assert staging_ab.main(arguments(tmp_path, tool, "--source-data", str(live / "data"), "--local-config",
                                     str(live / "settings.local.yaml")), runner=fake) == 0
    starts = [call for call in fake.calls if call[0] != "measure" and call[2] == "start"]
    assert len(starts) == 2
    for call in starts:
        assert call[call.index("--source-data") + 1] == str(live / "data")
        assert call[call.index("--local-config") + 1] == str(live / "settings.local.yaml")
        assert call.index("--local-config") < call.index("--set")


def test_an_interrupted_arm_still_stops_its_copy(tmp_path, tool):
    fake = FakeStaging(tmp_path)

    def runner(argv, **kwargs):
        if argv[0] == "measure":
            fake.calls.append(list(argv))
            raise KeyboardInterrupt("signal 15")           # what interrupt_on_termination turns a SIGTERM into
        return FakeStaging.__call__(fake, argv, **kwargs)

    with pytest.raises(KeyboardInterrupt):
        staging_ab.main(arguments(tmp_path, tool), runner=runner)
    assert [call[2] for call in fake.calls if call[0] != "measure"] == ["start", "env", "stop"]


def test_termination_signals_become_an_interrupt():
    import signal

    previous = {number: signal.getsignal(number) for number in (signal.SIGTERM, signal.SIGHUP)}
    try:
        staging_ab.interrupt_on_termination()
        with pytest.raises(KeyboardInterrupt):
            signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
