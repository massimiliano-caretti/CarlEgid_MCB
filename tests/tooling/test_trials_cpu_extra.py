"""
The CPU lane's extra trials (scripts/trials/standins.py, plan_cpu_extra.py, trial_*.py of the lane) with fakes only:
no Podman, no container, no engine, no model, no network. Ports, the `podman run` line, image preparation, the
container's start / wait / removal, junit outcomes, verdicts, one trial from start to verdicts, each trial's own
rules, and the specs handed to run_all.py.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("trials")
import plan_cpu_extra  # noqa: E402
import standins  # noqa: E402
import trial_artifact_list  # noqa: E402
import trial_artifact_proactive  # noqa: E402
import trial_container_ab  # noqa: E402
import trial_ldap  # noqa: E402
import trial_oidc  # noqa: E402
import trial_opt_in_checks  # noqa: E402
import trial_plan  # noqa: E402
import trial_ssh_remote  # noqa: E402
import trial_switch_checks  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


class FakePodman:
    """Records every podman call; answers from a table of (argument prefix -> (returncode, stdout))."""

    def __init__(self, answers: dict[tuple[str, ...], tuple[int, str]] | None = None):
        self.calls: list[list[str]] = []
        self.answers = answers or {}

    def __call__(self, command, input=None, capture_output=True, text=True, timeout=None, **kwargs):
        assert command[0] == "podman"
        self.calls.append(command[1:])
        for prefix, (code, out) in self.answers.items():
            if tuple(command[1:1 + len(prefix)]) == prefix:
                return subprocess.CompletedProcess(command, code, out, "")
        return subprocess.CompletedProcess(command, 0, "", "")


# --------------------------------------------------------------------------- #
# Ports and the podman line
# --------------------------------------------------------------------------- #

def test_ports_are_only_8790_to_8796_on_loopback():
    assert standins.PORTS == tuple(range(8790, 8797))
    assert not set(standins.PORTS) & set(standins.FORBIDDEN)
    assert standins.pick_port(free=lambda port: port != 8790) == 8791
    assert standins.pick_port(taken=(8790, 8791), free=lambda port: True) == 8792
    with pytest.raises(RuntimeError):
        standins.pick_port(free=lambda port: False)
    for port in (8780, 8775, 8797, 9000):
        with pytest.raises(ValueError):
            standins.check_port(port)


def test_the_run_line_is_detached_labelled_and_bound_to_loopback():
    line = standins.run_command(standins.LDAP, 8793)
    assert line[:2] == ["run", "-d"] and "--label" in line and standins.LABEL in line
    assert f"127.0.0.1:8793:{standins.LDAP.inner_port}" in line
    assert line[-1 if not standins.LDAP.args else -1 - len(standins.LDAP.args)] == standins.LDAP.run_image
    assert all(item.container.startswith("carlegid-trial-") for item in standins.STANDINS.values())


def test_prepare_pulls_and_builds_only_what_is_missing():
    fake = FakePodman({("image", "exists", standins.MATRIX.image): (0, ""),
                       ("image", "inspect"): (0, "123000000")})
    fake.answers[("image", "exists")] = (1, "")
    done = standins.prepare_images(["matrix", "ssh"], run=fake, log=lambda text: None, bench=False)
    assert done[standins.MATRIX.image]["present_before"] and not done[standins.MATRIX.image]["pulled"]
    assert done[standins.SSH.image]["pulled"] and done[standins.SSH.tag]["built"]
    assert done[standins.SSH.image]["mb"] == 123.0
    assert ["pull", "-q", standins.SSH.image] in fake.calls
    assert not any(call[:2] == ["pull", "-q"] and call[2] == standins.MATRIX.image for call in fake.calls)
    assert standins.prepare_images([], run=fake, log=lambda text: None, bench=False) == {}


def test_a_failed_pull_is_reported_not_raised():
    fake = FakePodman({("image", "exists"): (1, ""), ("pull",): (125, "")})
    done = standins.prepare_images(["matrix"], run=fake, log=lambda text: None, bench=False)
    assert done[standins.MATRIX.image]["pulled"] is False and done[standins.MATRIX.image]["error"] == ""
    assert done[standins.MATRIX.image]["present_before"] is False


# --------------------------------------------------------------------------- #
# The running container
# --------------------------------------------------------------------------- #

class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def test_running_waits_until_ready_and_always_removes_the_container():
    fake, clock, checks = FakePodman(), Clock(), []
    ready = lambda running: checks.append(clock.now) or len(checks) >= 3          # noqa: E731
    with standins.Running(standins.MATRIX, port=8792, run=fake, sleep=clock.sleep, clock=clock, ready=ready,
                          log=lambda text: None) as running:
        assert running.port == 8792 and running.ready_s == 2.0
    assert fake.calls[-1][:3] == ["rm", "-f", "-t"] and fake.calls[-1][-1] == standins.MATRIX.container
    assert any(call[0] == "run" for call in fake.calls)


def test_running_refuses_a_missing_image_and_a_slow_start_is_removed():
    with pytest.raises(RuntimeError, match="image missing"):
        with standins.Running(standins.OIDC, run=FakePodman({("image", "exists"): (1, "")}), log=lambda text: None):
            pass
    fake, clock = FakePodman(), Clock()
    with pytest.raises(RuntimeError, match="not ready"):
        with standins.Running(standins.SSH, port=8794, run=fake, sleep=clock.sleep, clock=clock,
                              ready=lambda running: False, log=lambda text: None):
            pass
    assert fake.calls[-1][:2] == ["rm", "-f"]


def test_left_behind_reads_the_label_filter():
    fake = FakePodman({("ps",): (0, "carlegid-trial-ldap\n")})
    assert standins.left_behind(fake) == ["carlegid-trial-ldap"]
    assert ["--filter", f"label={standins.LABEL}"] == fake.calls[0][2:4]


# --------------------------------------------------------------------------- #
# Outcomes and verdicts
# --------------------------------------------------------------------------- #

JUNIT = """<?xml version="1.0"?><testsuites><testsuite>
<testcase classname="tests.unit.x.test_alpha" name="test_one"/>
<testcase classname="tests.unit.x.test_alpha" name="test_two"><skipped/></testcase>
<testcase classname="tests.unit.x.test_beta.TestGroup" name="test_three"><failure>boom</failure></testcase>
<testcase classname="tests.unit.x.test_gamma" name="test_four"><skipped/></testcase>
</testsuite></testsuites>"""


def test_junit_outcomes_per_test_and_per_module(tmp_path):
    path = tmp_path / "junit.xml"
    path.write_text(JUNIT)
    found = standins.junit_outcomes(path)
    assert found["test_one"] == "passed" and found["test_two"] == "skipped" and found["test_three"] == "failed"
    assert found["test_alpha::*"] == "passed" and found["test_beta::*"] == "failed"
    assert found["test_gamma::*"] == "skipped"
    assert standins.junit_outcomes(tmp_path / "missing.xml") == {}


def test_opt_in_verdicts_keep_off_with_the_check_written():
    checks = {"a.on": ("t1",), "b.on": ("t1", "t2"), "c.on": ("t3",)}
    rows = {row["switch"]: row for row in standins.opt_in_verdicts(
        "trial", checks, {"t1": "passed", "t2": "failed", "t3": "skipped"}, "ev")}
    assert rows["a.on"]["verdict"] == "keep_off" and "live check passed" in rows["a.on"]["reason"]
    assert rows["b.on"]["verdict"] == "keep_off" and "FAILED: t2" in rows["b.on"]["reason"]
    assert rows["c.on"]["verdict"] == "not_measured"
    with pytest.raises(ValueError):
        standins.verdict("x", "t", "maybe", "", "")


def test_run_trial_writes_facts_and_verdicts_and_fails_on_a_leftover(tmp_path):
    seen = {}

    class FakeRunning:
        def __init__(self, item, ready=None):
            self.item, self.port, self.ready_s = item, 8791, 1.5

        def __enter__(self):
            seen["entered"] = True
            return self

        def __exit__(self, *exc):
            seen["exited"] = True

    def tests(targets, payload, junit, python=None):
        seen["payload"] = payload
        return {"test_a": "passed"}

    facts = tmp_path / "f.json"
    code = standins.run_trial("cpu-x", standins.MATRIX, ["t.py"], {"s.on": ("test_a",)}, facts, tmp_path / "x",
                              provision=lambda running: {"extra": 1}, running=FakeRunning, tests=tests,
                              leftovers=lambda: [])
    written = json.loads(facts.read_text())
    assert code == 0 and written["status"] == "passed" and seen["exited"]
    assert seen["payload"] == {"port": 8791, "extra": 1}
    verdicts = [json.loads(line) for line in (tmp_path / "x" / "switch_verdicts.jsonl").read_text().splitlines()]
    assert verdicts[0]["switch"] == "s.on" and verdicts[0]["verdict"] == "keep_off"
    code = standins.run_trial("cpu-x", standins.MATRIX, ["t.py"], {}, facts, tmp_path / "y", running=FakeRunning,
                              tests=tests, leftovers=lambda: ["carlegid-trial-matrix"])
    assert code == 1 and "containers left" in json.loads(facts.read_text())["text"]


def test_run_trial_marks_every_switch_not_measured_when_it_breaks(tmp_path):
    def broken(targets, payload, junit, python=None):
        raise RuntimeError("no pytest")

    code = standins.run_trial("cpu-x", None, ["t.py"], {"a.on": ("t",)}, tmp_path / "f.json", tmp_path / "x",
                              tests=broken, leftovers=lambda: [], measured=("b.on",))
    rows = [json.loads(line) for line in (tmp_path / "x" / "switch_verdicts.jsonl").read_text().splitlines()]
    assert code == 1 and {row["switch"]: row["verdict"] for row in rows} == {"a.on": "not_measured",
                                                                            "b.on": "not_measured"}


# --------------------------------------------------------------------------- #
# The trials' own parts
# --------------------------------------------------------------------------- #

def test_ldap_entries_and_random_passwords():
    rows = trial_ldap.people()
    assert rows["alex"]["password"] != trial_ldap.people()["alex"]["password"]
    text = trial_ldap.ldif(rows)
    assert "dn: cn=developers,ou=groups,dc=example,dc=org" in text
    assert "uniqueMember: uid=alex,ou=people,dc=example,dc=org" in text and "uid=sam" in text
    assert set(trial_ldap.CHECKS) == {"integrations.ldap.enabled", "integrations.ldap.start_tls",
                                      "integrations.ldap.create_accounts", "integrations.ldap.group_map_all"}


def test_oidc_realm_is_a_public_pkce_client_with_groups():
    found = trial_oidc.realm(trial_oidc.people())
    client = found["clients"][0]
    assert client["publicClient"] and client["attributes"]["pkce.code.challenge.method"] == "S256"
    assert client["redirectUris"] == [trial_oidc.REDIRECT] and found["sslRequired"] == "none"
    assert {user["username"] for user in found["users"]} == {"alex", "sam"}


def test_ssh_isolation_numbers_read_the_report(tmp_path):
    (tmp_path / "remote.json").write_text(json.dumps({"isolation": {"kind": "none", "found": ["bwrap"]},
                                                      "describe": "without isolation"}))
    rows, numbers, problems = trial_ssh_remote.isolation_numbers(tmp_path)({})
    assert rows == [] and problems == [] and numbers["remote_sandbox"] == "none"
    assert trial_ssh_remote.isolation_numbers(tmp_path / "none")({}) == ([], {}, [])


def _session(task, repetition, arm, seconds, resolved=True, inside=True):
    mechanisms = ["session-container podman"] if inside and arm == "container" else ["bubblewrap"]
    commands = [{"step": "tests", "code": 1, "seconds": seconds[0], "mechanisms": mechanisms}]
    commands += [{"step": "x", "code": 0, "seconds": value, "mechanisms": mechanisms} for value in seconds[1:]]
    commands.append({"step": "hidden", "code": 0 if resolved else 1, "seconds": 0.1, "mechanisms": mechanisms})
    return {"task": task, "repetition": repetition, "arm": arm, "commands": commands}


def test_container_ab_adopts_only_without_a_loss():
    good = {"sessions": [_session("t1", 0, "bubblewrap", [1, 1, 1]), _session("t1", 0, "container", [3, 1.05, 1])]}
    found = trial_container_ab.analyse(good)
    assert found["verdict"] == "adopt" and found["lost"] == []
    slow = {"sessions": [_session("t1", 0, "bubblewrap", [1, 1, 1]), _session("t1", 0, "container", [3, 2, 2])]}
    assert trial_container_ab.analyse(slow)["verdict"] == "keep_off"
    lost = {"sessions": [_session("t1", 0, "bubblewrap", [1, 1, 1]),
                         _session("t1", 0, "container", [1, 1, 1], resolved=False)]}
    assert "lost" in trial_container_ab.analyse(lost)["reason"]
    assert trial_container_ab.analyse({})["verdict"] == "not_measured"


NOTIFY = {"off": {"interrupted_turns": 2, "interrupted_jobs": 1, "notifications": 0, "notified_chats": [],
                  "turn_chats": ["a", "b"], "notifications_when_nothing_was_cut": 0},
          "on": {"interrupted_turns": 2, "interrupted_jobs": 1, "notifications": 2, "notified_chats": ["b", "a"],
                 "turn_chats": ["a", "b"], "notifications_when_nothing_was_cut": 0}}


def _drop(on_mixed=()):
    empty = {"dropped": [], "schema_bytes_saved": 0}
    foreign = {"dropped": ["lookup_api", "install_package"], "schema_bytes_saved": 796}
    on = {"python": empty, "javascript": foreign, "rust": foreign, "mixed": {"dropped": list(on_mixed),
                                                                             "schema_bytes_saved": 0}, "new": empty}
    return {"off": {name: empty for name in on}, "on": on}


RETRY = {"off": {"flaky_recovered": 0, "flaky_cases": 5, "broken_runs": 5, "broken_cases": 5, "broken_seconds": 0.1,
                 "read_only_refused": True, "coding_turn_unchanged": True},
         "on": {"flaky_recovered": 5, "flaky_cases": 5, "broken_runs": 10, "broken_cases": 5, "broken_seconds": 0.2,
                "read_only_refused": True, "coding_turn_unchanged": True}}


def test_switch_checks_rules():
    assert trial_switch_checks.judge_notify(NOTIFY)[0] == "adopt"
    bad = json.loads(json.dumps(NOTIFY))
    bad["on"]["notifications"] = 3
    assert trial_switch_checks.judge_notify(bad)[0] == "keep_off"
    assert trial_switch_checks.judge_drop(_drop())[0] == "adopt"
    assert trial_switch_checks.judge_drop(_drop(on_mixed=["lookup_api"]))[0] == "keep_off"
    assert trial_switch_checks.judge_retry(RETRY)[0] == "adopt"
    twice = json.loads(json.dumps(RETRY))
    twice["on"]["broken_runs"] = 15
    assert "exactly once" in trial_switch_checks.judge_retry(twice)[1]
    for judge in trial_switch_checks.JUDGES.values():
        assert judge({})[0] == "not_measured"


def test_switch_checks_verdicts_from_the_reports(tmp_path):
    (tmp_path / "switch_interface.notify_interrupted_turns.json").write_text(json.dumps(NOTIFY))
    (tmp_path / "switch_python.drop_elsewhere.json").write_text(json.dumps(_drop()))
    rows, numbers, problems = trial_switch_checks.verdicts(tmp_path)({})
    kinds = {row["switch"]: row["verdict"] for row in rows}
    assert kinds == {"interface.notify_interrupted_turns": "adopt", "python.drop_elsewhere": "adopt",
                     "agent.verified_results_retry_exec": "not_measured"}
    assert problems and "agent.verified_results_retry_exec" in problems[0]


def test_opt_in_checks_name_real_files_and_module_keys():
    for target in trial_opt_in_checks.targets():
        assert (ROOT / target).exists(), target
    checks = trial_opt_in_checks.checks()
    assert checks["integrations.quotas.enabled"] == ("test_quotas::*",)
    assert checks["server.account_required"] == ("test_account_required",)
    assert len(trial_opt_in_checks.targets()) == len(set(trial_opt_in_checks.targets()))


class FakeClient:
    def __init__(self, kinds):
        self.kinds, self.chats = list(kinds), 0

    def stream_chat(self, body):
        self.chats += 1
        yield {"type": "conversation", "conversation": {"id": f"c{self.chats}"}}
        yield {"type": "done"}

    def get(self, path):
        kind = self.kinds.pop(0)
        return {"artifacts": [{"kind": kind}] if kind else []}


def test_artifact_list_words_and_the_model_part():
    words = trial_artifact_list.words_check()
    assert words["list_trackers"] == words["lists"] and words["others_changed"] == []
    assert trial_artifact_list.judge(words, None)[0] == "not_measured"
    rows = trial_artifact_list.model_check(FakeClient(["tracker"] * 8 + ["page", None]), "m")
    assert [row["conversation"] for row in rows][:2] == ["c1", "c2"]
    assert trial_artifact_list.judge(words, rows)[0] == "adopt"
    rows = trial_artifact_list.model_check(FakeClient(["tracker"] * 7 + ["page"] * 3), "m")
    assert trial_artifact_list.judge(words, rows)[0] == "keep_off"


def test_artifact_proactive_words_and_the_model_part():
    words = trial_artifact_proactive.words_check()
    assert words["long_routed"] == words["long"] and not words["long_off"] and not words["short_routed"]
    assert not words["coding_routed"] and not words["named_proactive"]
    assert trial_artifact_proactive.judge(words, None)[0] == "not_measured"
    expected = [kind for _, kind in trial_artifact_proactive.LONG_PROMPTS]
    chats = trial_artifact_proactive.model_check(FakeClient(expected[:8] + [None, None] + [None] * 6), "m")
    assert len(chats["long"]) == 10 and len(chats["short"]) == trial_artifact_proactive.SHORT_IN_MODEL_PART
    assert trial_artifact_proactive.judge(words, chats)[0] == "adopt"
    chats = trial_artifact_proactive.model_check(FakeClient(expected + ["document"] + [None] * 5), "m")
    assert trial_artifact_proactive.judge(words, chats)[0] == "keep_off"        # a short request made one
    chats = trial_artifact_proactive.model_check(FakeClient(expected[:7] + [None] * 9), "m")
    assert trial_artifact_proactive.judge(words, chats)[0] == "keep_off"


def test_artifact_proactive_more_kinds_words_and_the_model_part():
    words = trial_artifact_proactive.words_check(more=True)
    assert words["long_routed"] == words["long"] == 12 and words["short"] == 18
    assert not words["long_off"] and not words["short_routed"] and not words["old_wrong"]
    assert not words["coding_routed"] and not words["named_proactive"]
    expected = [kind for _, kind in trial_artifact_proactive.MORE_LONG_PROMPTS]
    chats = trial_artifact_proactive.model_check(FakeClient(expected[:10] + [None] * 8), "m", more=True)
    assert len(chats["long"]) == 12 and [row["request"] for row in chats["short"]] == list(
        trial_artifact_proactive.MORE_SHORT_PROMPTS)
    assert trial_artifact_proactive.judge(words, chats, more=True)[0] == "adopt"
    chats = trial_artifact_proactive.model_check(FakeClient(expected[:9] + [None] * 9), "m", more=True)
    assert trial_artifact_proactive.judge(words, chats, more=True)[0] == "keep_off"      # 9 of 12: under 10
    assert trial_artifact_proactive.judge({**words, "old_wrong": ["x -> None"]}, None, more=True)[0] == "not_measured"
    reason = trial_artifact_proactive.judge({**words, "old_wrong": ["x -> None"]}, chats, more=True)[1]
    assert "older long request" in reason


# The runner starts a wrapper as `python scripts/trials/<name>.py`: Python puts only scripts/trials/ on the path (the
# runner's cwd does not count) and pytest's own path (the repository root) is not there. The child below starts
# exactly so: sys.path[0] the wrapper's folder, another cwd, no PYTHONPATH (trials of 2026-12-12: gpu-artifact-list
# stopped at `ModuleNotFoundError: No module named 'engine'`, while the in-process test above passed).
_AS_A_SCRIPT = """
import importlib, importlib.util, json, sys
sys.path[0] = sys.argv[1]
results = {}
for name in sys.argv[2:]:
    try:
        importlib.import_module(name)
        spec = importlib.util.find_spec("engine")
        results[name] = spec.origin if spec else None
    except Exception as exc:
        results[name] = f"{type(exc).__name__}: {exc}"
if "trial_artifact_list" in sys.argv[2:]:
    results["words_check"] = sys.modules["trial_artifact_list"].words_check()["list_trackers"]
print(json.dumps(results))
"""


def _as_scripts(tmp_path, names: list[str]) -> dict:
    import os
    import sys
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    done = subprocess.run([sys.executable, "-c", _AS_A_SCRIPT, str(ROOT / "scripts" / "trials"), *names],
                          cwd=str(tmp_path), env=env, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_the_artifact_list_trial_reads_the_engine_when_started_as_a_script(tmp_path):
    found = _as_scripts(tmp_path, ["trial_artifact_list"])
    assert found["trial_artifact_list"] == str(ROOT / "engine" / "__init__.py")
    assert found["words_check"] == len(trial_artifact_list.LIST_PROMPTS)


def test_every_trial_script_that_reads_the_engine_finds_it_when_started_as_a_script(tmp_path):
    """A wrapper with `from engine...` (top level or in a function) finds the repository's engine once imported as
    the runner starts it, unless it puts the root on the path itself right before (adopt.py, trial_proof_live.py)."""
    import re
    folder = ROOT / "scripts" / "trials"
    reads = re.compile(r"^\s*(from engine[ .]|import engine\b)", re.M)
    inserts = re.compile(r"sys\.path\.insert\(0, str\((common\.)?ROOT\)\)")
    names = sorted(path.stem for path in folder.glob("*.py") if reads.search(path.read_text(encoding="utf-8")))
    assert "trial_artifact_list" in names and "plan_cpu_extra" in names
    found = {name: _as_scripts(tmp_path, [name])[name] for name in names}     # one process each: no path left over
    missing = {name: origin for name, origin in found.items() if origin != str(ROOT / "engine" / "__init__.py")
               and not inserts.search((folder / f"{name}.py").read_text(encoding="utf-8"))}
    assert missing == {}


# --------------------------------------------------------------------------- #
# The specs for run_all.py
# --------------------------------------------------------------------------- #

def test_the_specs_are_the_runners_own_structure():
    cpu, gpu = plan_cpu_extra.cpu_trials(), plan_cpu_extra.gpu_trials()
    assert all(isinstance(trial, trial_plan.Trial) for trial in (*cpu, *gpu))
    assert {trial.lane for trial in cpu} == {trial_plan.CPU} and {trial.lane for trial in gpu} == {trial_plan.GPU}
    ids = [trial.id for trial in (*cpu, *gpu, *trial_plan.PLAN, *trial_plan.OPTIONAL)]
    assert len(ids) == len(set(ids))
    assert all(trial.estimate_min <= trial.cap_min for trial in (*cpu, *gpu))
    estimate = plan_cpu_extra.estimate()
    assert estimate["cpu_expected_min"] <= 60 and estimate["cpu_max_min"] <= 120
    ctx = trial_plan.Ctx(out=Path("/r"), work=Path("/w"), python="py", engine="http://127.0.0.1:8783")
    for trial in cpu:
        command = trial.command(ctx)
        assert command[0] == "py" and Path(command[1]).is_file()
        assert command[command.index("--facts") + 1] == str(ctx.facts(trial.id))
        assert command[command.index("--out") + 1] == f"/r/{trial.id}"
        assert trial.collect == "facts" and not trial.staging
    command = gpu[0].command(ctx)
    assert "--engine" in command and command[command.index("--engine") + 1] == ctx.engine
    assert plan_cpu_extra.STAGING_SETS == ("interface.artifact_list_guess=true",)
    # run only when named: its own staging copy with the switch on, never the shared one's settings
    proactive = next(trial for trial in trial_plan.OPTIONAL if trial.id == "gpu-artifact-proactive")
    assert proactive.own_staging and not proactive.staging and proactive.estimate_min <= proactive.cap_min
    command = proactive.command(ctx)
    assert Path(command[1]).name == "trial_artifact_proactive.py" and "--own-staging" in command
    assert "--engine" not in command and Path(command[1]).is_file()
    more = next(trial for trial in trial_plan.OPTIONAL if trial.id == "gpu-artifact-proactive-more")
    assert more.own_staging and not more.staging and more.estimate_min <= more.cap_min
    command = more.command(ctx)
    assert Path(command[1]).name == "trial_artifact_proactive.py" and "--more-kinds" in command
    assert command[command.index("--out") + 1] == "/r/gpu-artifact-proactive-more"


def test_preconditions_and_skip_texts():
    found = plan_cpu_extra.preconditions(present=lambda image: image != standins.OIDC.run_image,
                                         which=lambda name: "/usr/bin/podman")
    assert found["podman"]["ok"] and found["standin_matrix"]["ok"] and not found["standin_oidc"]["ok"]
    needs = {need for trial in plan_cpu_extra.cpu_trials() for need in trial.needs}
    assert needs <= set(found) and needs <= set(plan_cpu_extra.SKIP_TEXT)
    ctx = trial_plan.Ctx(out=Path("/r"), work=Path("/w"))
    oidc = next(trial for trial in plan_cpu_extra.cpu_trials() if trial.id == "cpu-oidc")
    reason = trial_plan.skip_reason(oidc, found, ctx)
    assert reason == "standin_oidc missing"                       # the runner's own text until it merges SKIP_TEXT
    assert "--prepare" in plan_cpu_extra.SKIP_TEXT["standin_oidc"]
    assert not plan_cpu_extra.preconditions(which=lambda name: None)["podman"]["ok"]


def test_cleanup_removes_only_labelled_containers():
    fake = FakePodman({("ps",): (0, "carlegid-trial-oidc\n")})
    assert plan_cpu_extra.cleanup(run=fake) == ["carlegid-trial-oidc"]
    assert fake.calls[-1] == ["rm", "-f", "-t", "5", "carlegid-trial-oidc"]


def test_prepare_goes_through_the_harness(monkeypatch):
    seen = {}
    monkeypatch.setattr(standins, "prepare_images", lambda names, run, log, bench: seen.update(
        names=names, bench=bench) or {"img": {"error": ""}})
    assert plan_cpu_extra.prepare(run=SimpleNamespace(), log=print) == {"img": {"error": ""}}
    assert seen == {"names": None, "bench": True}


def test_artifact_proactive_stops_a_turn_past_its_time():
    # Live 2026-12-14: the first turn hung in a page download and every later turn queued behind it
    class Hanging:
        posted: list = []

        def stream_chat(self, body):
            yield {"type": "conversation", "conversation": {"id": "c1"}}
            while True:
                yield {"type": "token"}

        def get(self, path):
            return {"artifacts": []}

        def post(self, path, body=None):
            self.posted.append(path)

    ticks = iter(range(0, 10_000, 100))
    client = Hanging()
    row = trial_artifact_proactive._chat(client, "m", "x", 240, lambda: next(ticks))
    assert row["error"].startswith("past 240") and client.posted == ["/api/chat-active/all/stop"]
