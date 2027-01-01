"""
Trial PC-8 part C, live (scripts/trials/run_all.py): a bug fix and a visual change on a scratch repository, each
delivered with its proof (engine/coding/verification/delivery_evidence.py: reproduction, targeted_checks,
tests_edited, frontend_qa), read back from the staging engine's Run API.

The switches. agent.bug_reproducer_first, agent.targeted_checks and agent.frontend_qa are off by default and the
engine has no route that changes one of them while it runs (the settings pages write only their own keys); the
runner's staging copy gets its settings once, at start, for every trial (run_all.STAGING_SETS). So this trial starts
its OWN staging copy (Trial.own_staging: the runner stops its copy first, ports 8783-8785), with the three switches
(and agent.tests_edited_notice, on by default) set at its creation, checked in its configuration, and stops it at
the end, also on a failure or at the cap: no other trial ever runs with them, the runner's copy never had them.

  setup  (about 1 min)  the scratch repository shop: pricing/cart.py with apply_discount(total, percent) wrong (it
                        subtracts percent: apply_discount(200, 10) is 190, not 180), pricing/report.py calling it,
                        tests/test_cart.py passing, index.html + app.js listing the cart, CarlEgid.md declaring the
                        user path (click #clear-cart, expect "Cart is empty"); the staging copy started
  A      (slot 7 min)   the bug: reproduction verdict fixed, its "before" failing with 190 and its "after" passing
                        (fixed without a failing before FAILS the trial), pricing/report.py among the targeted checks'
                        callers, every edited test with a reason
  B      (slot 6 min)   the Clear cart button: the declared path, outcome passed, before not ok and after ok, two
                        screenshots registered, the console errors listed; no headless browser here: "not measured"
                        with the reason (nothing is ever downloaded)

Each task is `carlegid run --project <repo> ... --output-format json` on the staging engine (the owner's command).
While the GPU is busy (a chat on the live CarlEgid) the turn is stopped, the repository put back to the task's base
and the task run again once (paused time is not counted). One facts JSON (ok true / false / null per assertion, the
seconds of each part); the two proofs and the screenshots copied beside it.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trial_common as common  # noqa: E402
from trial_project_scenarios import Facts  # noqa: E402

STAGING_TOOL = common.ROOT / "scripts" / "dev" / "staging.py"
SWITCHES = ("agent.bug_reproducer_first=true", "agent.targeted_checks=true", "agent.frontend_qa=true")
NOTICE = "agent.tests_edited_notice=true"          # on by default: set so the live local settings cannot hide it
SLOTS = {"A": 420.0, "B": 360.0}                    # working seconds of each task's turn
WORK_S = 14 * 60.0                                  # the trial's working time: a minute of its 15-min cap is left
POLL_S = 5.0
PROOF_WAIT_S = 30.0                                 # the Run view may record the proof a moment after the turn
STOP_WAIT_S = 60.0
MAX_RERUNS = 1
TASK_A = "apply_discount(200, 10) returns 190, it should be 180. Fix it."
TASK_B = "Add a Clear cart button (id clear-cart) that empties the list and shows 'Cart is empty'."
CALLER = "pricing/report.py"
A_CHECKS = ("A.verdict_fixed", "A.before_fails_with_190", "A.after_passes", "A.fixed_only_after_a_failing_before",
            "A.report_py_a_caller", "A.tests_edited_with_reasons")
B_CHECKS = ("B.path_declared", "B.outcome_passed", "B.before_fails", "B.after_passes", "B.two_screenshots",
            "B.console_errors_listed")
NO_BROWSER = "no Chrome/Chromium browser installed for the headless check (never downloaded)"
SHOP_FILES = {
    "pricing/__init__.py": "",
    "pricing/cart.py": "def cart_total(prices):\n    return sum(prices)\n\n\n"
                       "def apply_discount(total, percent):\n"
                       "    \"\"\"The total after a discount of percent per cent.\"\"\"\n"
                       "    return total - percent\n",
    "pricing/report.py": "from pricing.cart import apply_discount, cart_total\n\n\n"
                         "def discounted_line(prices, percent):\n    total = cart_total(prices)\n"
                         "    return f\"total {total}, {percent}% off: {apply_discount(total, percent)}\"\n",
    "conftest.py": "# the repository root on sys.path for the tests\n",
    "tests/test_cart.py": "from pricing.cart import apply_discount, cart_total\n\n\n"
                          "def test_cart_total():\n    assert cart_total([5, 7, 8]) == 20\n\n\n"
                          "def test_no_discount_keeps_the_total():\n    assert apply_discount(50, 0) == 50\n",
    "index.html": "<!doctype html>\n<html lang=\"en\">\n<head><meta charset=\"utf-8\"><title>Cart</title></head>\n"
                  "<body>\n  <h1>Cart</h1>\n  <ul id=\"cart\"></ul>\n  <p id=\"status\"></p>\n"
                  "  <script src=\"app.js\"></script>\n</body>\n</html>\n",
    "app.js": "const items = [\"Notebook\", \"Pencil\", \"Eraser\"];\n\nfunction render() {\n"
              "  const list = document.getElementById(\"cart\");\n  list.innerHTML = \"\";\n"
              "  for (const item of items) {\n    const row = document.createElement(\"li\");\n"
              "    row.textContent = item;\n    list.appendChild(row);\n  }\n"
              "  document.getElementById(\"status\").textContent = `${items.length} items`;\n}\n\nrender();\n",
    "CarlEgid.md": "---\nverification: {app: {qa_path: [{click: \"#clear-cart\"}, {expect_text: \"Cart is empty\"}]}}\n"
                   "---\n# shop\n\nA small cart: pricing helpers in Python, a page in index.html and app.js.\n",
    "README.md": "# shop\n\nA small cart.\n"}


def shop_repo(folder: Path) -> Path:
    return common.scratch_repo(folder, SHOP_FILES)


def missing_sets(config: dict, sets: tuple[str, ...]) -> list[str]:
    """The KEY=VALUE (dotted key, YAML value) the configuration does not hold."""
    import yaml

    missing = []
    for item in sets:
        key, _, raw = item.partition("=")
        node: Any = config
        for part in key.split("."):
            node = node.get(part) if isinstance(node, dict) else None
        if node != yaml.safe_load(raw):
            missing.append(item)
    return missing


class OwnStaging:
    """This trial's own staging copy (scripts/dev/staging.py, an empty data folder, ports 8783-8785) with the
    switches set at its creation: a new name every run, so an older copy's settings are never reused."""

    def __init__(self, root: Path, model: str, run: Callable[..., Any] = subprocess.run,
                 python: str = sys.executable, name: str = ""):
        self.root, self.model, self.run, self.python = root, model, run, python
        self.name = name or f"proof-{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        self.sets = ("residency.external_wait_s=0", *SWITCHES, NOTICE,      # trial_staging.BENCH_SETS
                     f"ollama.default_model={model}")
        self.engine, self.env, self.started = "", {}, False

    def command(self, action: str) -> list[str]:
        command = [self.python, str(STAGING_TOOL), action, "--root", str(self.root), "--name", self.name]
        if action == "start":
            command += ["--no-interface", "--source-data", str(self.root / "empty_data")]
            command += [part for item in self.sets for part in ("--set", item)]
        return command

    def start(self) -> list[str]:
        """Starts it; the switches its configuration does not hold ([] = all of them)."""
        import yaml

        (self.root / "empty_data").mkdir(parents=True, exist_ok=True)
        done = self.run(self.command("start"), capture_output=True, text=True, timeout=600, cwd=str(common.ROOT))
        out = str(done.stdout or "")
        at = 0 if out.startswith("{") else out.find("\n{") + 1      # its report: the JSON after the progress lines
        if done.returncode != 0 or (at == 0 and not out.startswith("{")):
            raise RuntimeError(f"the staging copy did not start (exit {done.returncode}): "
                               f"{(out + str(done.stderr or ''))[-400:]}")
        self.started = True
        report = json.loads(out[at:])
        config, folder = Path(report["config"]), Path(report["folder"])
        self.engine = str(report["engine"]["url"])
        self.env = {"CARLEGID_CONFIG": str(config),
                    "CARLEGID_LOCAL_CONFIG": str(config.with_name("settings.local.yaml")),
                    common.STAGING_ENV: "1", "CARLEGID_ENGINE_URL": self.engine,
                    "CARLEGID_CLI_CONFIG": str(folder / "cli.json"),    # never the owner's terminal settings
                    "CARLEGID_HISTORY": str(folder / "cli_history")}
        return missing_sets(yaml.safe_load(config.read_text(encoding="utf-8")) or {}, self.sets)

    def stop(self) -> bool:
        """Stopped (True also when it never started): the switches end with it."""
        if not self.started:
            return True
        try:
            done = self.run(self.command("stop"), capture_output=True, text=True, timeout=120, cwd=str(common.ROOT))
        except (OSError, subprocess.SubprocessError):
            return False
        self.started = done.returncode != 0
        return not self.started


def result_line(text: str) -> dict:
    """The CLI's --output-format json object (the last line holding one)."""
    for line in reversed(text.splitlines()):
        if line.startswith("{"):
            try:
                found = json.loads(line)
            except ValueError:
                continue
            if isinstance(found, dict) and found.get("type") == "result":
                return found
    return {}


def spawn_cli(command: list[str], env: dict, out) -> subprocess.Popen:
    return subprocess.Popen(command, env=env, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            cwd=str(common.ROOT))


class Turns:
    """One coding turn per task on the staging engine through the terminal client; GPU pauses stop the turn."""

    def __init__(self, engine: str, model: str, env: dict, work: Path, client: Any = None,
                 spawn: Callable[..., Any] = spawn_cli, busy: Callable[[], str] = lambda: "",
                 stop_turns: Callable[[], Any] | None = None, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic):
        self.engine, self.model, self.env, self.work = engine, model, env, work
        self.client = client if client is not None else common.client(engine)
        self.spawn, self.busy, self.sleep, self.clock = spawn, busy, sleep, clock
        self.stop_turns = stop_turns or self._stop_turns
        self.paused = 0.0

    def _stop_turns(self) -> None:
        """The staging engine's running turns stopped (its own copy: only this trial's turn runs there)."""
        try:
            self.client.post("/api/chat-active/all/stop", {})
        except Exception:                                   # noqa: BLE001 - the CLI is stopped below anyway
            pass

    def command(self, prompt: str, repo: Path) -> list[str]:
        return [sys.executable, "-m", "carlegid_cli", "run", "--project", str(repo), "--model", self.model,
                "--permission-mode", "accept_edits", "--yes", "--output-format", "json", "--engine", self.engine,
                prompt]

    def _chats(self) -> set[str]:
        try:
            return {str(item.get("id")) for item in self.client.list_conversations() or []}
        except Exception:                                   # noqa: BLE001 - only a fallback for the chat id
            return set()

    def _wait_free(self) -> None:
        before = self.clock()
        common.wait_while_busy(self.busy, lambda: None, lambda: None, sleep=self.sleep)
        self.paused += self.clock() - before

    def once(self, name: str, prompt: str, repo: Path, slot_s: float) -> dict:
        self._wait_free()
        known, out = self._chats(), self.work / f"turn_{name}.out"
        out.parent.mkdir(parents=True, exist_ok=True)
        started, paused_before = self.clock(), self.paused
        timed_out = yielded = False
        with out.open("w", encoding="utf-8") as handle:
            child = self.spawn(self.command(prompt, repo), self.env, handle)
            while child.poll() is None:
                if self.busy():
                    self.stop_turns()                       # the GPU goes to the live chat at once
                    yielded = True
                    break
                if self.clock() - started - (self.paused - paused_before) > slot_s:
                    self.stop_turns()
                    timed_out = True
                    break
                self.sleep(POLL_S)
            try:
                code = child.wait(STOP_WAIT_S)
            except subprocess.TimeoutExpired:
                child.kill()
                code = child.wait(10)
        worked = self.clock() - started - (self.paused - paused_before)
        if yielded:
            self._wait_free()
        result = result_line(out.read_text(encoding="utf-8", errors="replace"))
        fresh = sorted(self._chats() - known)
        chat = str(result.get("conversation_id") or (fresh[-1] if len(fresh) == 1 else ""))
        return {"chat": chat, "exit_code": code, "timed_out": timed_out, "yielded": yielded,
                "worked_s": round(worked, 1), "error": result.get("error"),
                "answer": str(result.get("result") or "")[-300:]}

    def run(self, name: str, prompt: str, repo: Path, slot_s: float, reset: Callable[[], None]) -> dict:
        """The task's turn; yielded to a live chat: the repository back to its base and the task once more."""
        turn: dict = {}
        worked = 0.0
        for attempt in range(MAX_RERUNS + 1):
            turn = self.once(f"{name}{attempt or ''}", prompt, repo, max(60.0, slot_s - worked))
            worked += turn["worked_s"]
            if not turn["yielded"]:
                return {**turn, "attempts": attempt + 1}
            reset()
        return {**turn, "attempts": MAX_RERUNS + 1, "yielded_every_time": True}

    def proof(self, chat: str) -> tuple[dict | None, dict]:
        """The proof of the chat's last turn from the Run API (GET /api/runs/{chat}, then the run), and the run."""
        deadline = self.clock() + PROOF_WAIT_S
        run: dict = {}
        while chat:
            listing = self.client.get(f"/api/runs/{chat}") or {}
            runs = listing.get("runs") if isinstance(listing, dict) else listing
            if runs:
                view = self.client.get(f"/api/runs/{chat}/run/{runs[-1]['id']}") or {}
                run = view.get("run") or {}
                if isinstance(view.get("proof"), dict):
                    return view["proof"], run
            if self.clock() >= deadline:
                break
            self.sleep(3.0)
        return None, run


# --------------------------------------------------------------------------- #
# What each task asserts (pure: the proof of the Run view)
# --------------------------------------------------------------------------- #

def judge_a(facts: Facts, proof: dict | None, why: str = "") -> None:
    if proof is None:
        for name in A_CHECKS:
            facts.check(name, False, why or "no proof in the Run view")
        return
    reproduction = proof.get("reproduction") or {}
    before, after = reproduction.get("before") or {}, reproduction.get("after") or {}
    verdict = reproduction.get("verdict")
    failed_before = bool(before.get("ran")) and before.get("ok") is False and bool(before.get("failure"))
    facts.check("A.verdict_fixed", verdict == "fixed", f"verdict {verdict}, test {reproduction.get('test')} "
                f"({reproduction.get('source')}); {reproduction.get('not_run') or ''}")
    facts.check("A.before_fails_with_190", failed_before and "190" in str(before.get("failure")),
                str(before.get("failure") or before.get("not_run") or "no before run")[-200:])
    facts.check("A.after_passes", bool(after.get("ran")) and after.get("ok") is True,
                str(after.get("failure") or after.get("not_run") or ("passed" if after.get("ok") else "no after run")))
    facts.check("A.fixed_only_after_a_failing_before", not (verdict == "fixed" and not failed_before),
                "a fixed verdict needs a failing before" if verdict == "fixed" else f"verdict {verdict}: no claim")
    callers = [str(item) for item in (proof.get("targeted_checks") or {}).get("callers") or []]
    facts.check("A.report_py_a_caller", CALLER in callers, f"callers {callers}" if callers else
                ("no targeted checks in the proof" if "targeted_checks" not in proof else "no caller listed"))
    rows = [row for row in proof.get("tests_edited") or [] if isinstance(row, dict)]
    facts.check("A.tests_edited_with_reasons", all(row.get("reason") for row in rows),
                "; ".join(f"{row.get('file')}: {row.get('reason') or 'NO REASON'}" for row in rows)
                or "no existing test edited")


def browser_reason(qa: dict) -> str:
    """The reason when the browser check could not run for want of a browser ('' otherwise)."""
    texts = [str(qa.get("not_run") or ""), *(str((qa.get(side) or {}).get("not_run") or "") for side in
                                             ("before", "after"))]
    return next((text for text in texts if "browser" in text.lower()), "")


def judge_b(facts: Facts, proof: dict | None, why: str = "") -> None:
    if proof is None:
        for name in B_CHECKS:
            facts.check(name, False, why or "no proof in the Run view")
        return
    qa = proof.get("frontend_qa") or {}
    missing = browser_reason(qa)
    if missing:
        facts.skip(list(B_CHECKS), f"not measured: {missing}")
        return
    before, after = qa.get("before") or {}, qa.get("after") or {}
    facts.check("B.path_declared", qa.get("source") == "declared", f"{qa.get('source')}: {qa.get('path')}")
    facts.check("B.outcome_passed", qa.get("outcome") == "passed", f"{qa.get('outcome')} {qa.get('not_run') or ''}")
    facts.check("B.before_fails", before.get("ok") is False and not before.get("not_run"),
                str(before.get("failure") or before.get("not_run") or before.get("steps"))[-200:])
    facts.check("B.after_passes", after.get("ok") is True, str(after.get("failure") or after.get("steps"))[-200:])
    shots = [side.get("screenshot") for side in (before, after)]
    facts.check("B.two_screenshots", all(isinstance(shot, dict) and (shot.get("id") or shot.get("url"))
                                         for shot in shots),
                ", ".join(str((shot or {}).get("name") or shot) for shot in shots))
    errors = {name: side.get("console_errors") for name, side in (("before", before), ("after", after))}
    facts.check("B.console_errors_listed", all(isinstance(value, list) for value in errors.values()),
                "; ".join(f"{name} {json.dumps(value)[:120]}" for name, value in errors.items()))


def find_browser_missing() -> str:
    """'' when the engine finds a headless browser here, else why not (its own finder; nothing downloaded)."""
    if str(common.ROOT) not in sys.path:
        sys.path.insert(0, str(common.ROOT))
    try:
        from engine.tools.web.headless_browser import find_browser
    except Exception:                                       # noqa: BLE001 - the engine's proof says it then
        return ""
    return "" if find_browser() else NO_BROWSER


def fetch(engine: str, url: str) -> bytes:
    with urllib.request.urlopen(engine.rstrip("/") + url, timeout=60) as answer:
        return answer.read()


def copy_screenshots(qa: dict, out: Path, stem: str, engine: str,
                     get: Callable[[str, str], bytes] = fetch) -> list[str]:
    """The before / after screenshots beside the facts (the staging copy's file, else GET /api/files/{id})."""
    copied = []
    for side in ("before", "after"):
        shot = (qa.get(side) or {}).get("screenshot")
        if not isinstance(shot, dict):
            continue
        source = Path(str(shot.get("path") or ""))
        target = out / f"{stem}.B.{side}{source.suffix or '.png'}"
        try:
            if shot.get("path") and source.is_file():
                shutil.copyfile(source, target)
            elif shot.get("url"):
                target.write_bytes(get(engine, str(shot["url"])))
            else:
                continue
        except OSError:
            continue
        copied.append(target.name)
    return copied


# --------------------------------------------------------------------------- #
# The trial
# --------------------------------------------------------------------------- #

class ProofTrial:
    def __init__(self, work: Path, model: str, facts_path: Path, staging: Any = None,
                 turns: Callable[[OwnStaging], Turns] | None = None, browser: Callable[[], str] = find_browser_missing,
                 get: Callable[[str, str], bytes] = fetch, clock: Callable[[], float] = time.monotonic):
        self.work, self.model, self.facts_path = work, model, facts_path
        self.staging = staging if staging is not None else OwnStaging(work / "stages", model)
        self.make_turns = turns or self._turns
        self.browser, self.get, self.clock = browser, get, clock
        self.facts, self.numbers = Facts(), {"switches": list(SWITCHES), "tasks": {}}
        self.started = 0.0

    def _turns(self, staging: OwnStaging) -> Turns:
        from supervise import gpu_busy_reason

        cli = str(common.ROOT / "integrations" / "cli")
        env = {**os.environ, **staging.env, "PYTHONUNBUFFERED": "1",
               "PYTHONPATH": os.pathsep.join(filter(None, [cli, os.environ.get("PYTHONPATH", "")]))}
        return Turns(staging.engine, self.model, env, self.work, busy=gpu_busy_reason)

    def slot(self, name: str, turns: Turns) -> float:
        worked = self.clock() - self.started - turns.paused
        return max(60.0, min(SLOTS[name], WORK_S - worked - PROOF_WAIT_S))

    def _save(self, name: str, proof: dict | None) -> None:
        if proof is not None:
            path = self.facts_path.with_name(f"{self.facts_path.name.split('.')[0]}.{name}.proof.json")
            path.write_text(json.dumps(proof, indent=1, default=str), encoding="utf-8")

    def task(self, name: str, prompt: str, repo: Path, turns: Turns) -> tuple[dict | None, str]:
        base = common.git(repo, "rev-parse", "HEAD").strip()

        def reset() -> None:                                # the scratch repository only: the task's base again
            common.git(repo, "reset", "-q", "--hard", base)
            common.git(repo, "clean", "-fdq")

        began, paused = self.clock(), turns.paused
        turn = turns.run(name, prompt, repo, self.slot(name, turns), reset)
        proof, run = turns.proof(turn["chat"]) if turn["chat"] and not turn.get("yielded_every_time") else (None, {})
        self.facts.seconds[name] = round(self.clock() - began - (turns.paused - paused), 1)
        self.numbers["tasks"][name] = {**turn, "run": run.get("id"), "run_status": run.get("status"),
                                       "proof_keys": sorted(proof) if proof else []}
        self._save(name, proof)
        why = ("yielded to a live chat every time" if turn.get("yielded_every_time") else
               f"no proof in the Run view (chat {turn['chat'] or 'unknown'}, exit {turn['exit_code']}"
               f"{', stopped at its slot' if turn['timed_out'] else ''})")
        return proof, why

    def run(self) -> str:
        status = "failed"
        self.started = self.clock()
        try:
            repo = shop_repo(self.work / "shop")
            missing = self.staging.start()
            self.facts.check("setup.switches_on", not missing, f"staging copy {self.staging.name}: "
                             + (f"missing {missing}" if missing else ", ".join(self.staging.sets)))
            common.check_engine(self.staging.engine)
            turns = self.make_turns(self.staging)
            self.facts.seconds["setup"] = round(self.clock() - self.started, 1)
            proof, why = self.task("A", TASK_A, repo, turns)
            if why.startswith("yielded"):
                self.facts.skip(list(A_CHECKS), why)
            else:
                judge_a(self.facts, proof, why)
            common.git(repo, "add", "-A")
            common.git(repo, "commit", "-q", "--allow-empty", "-m", "trial: after task A")
            reason = self.browser()
            if reason:
                self.facts.skip(list(B_CHECKS), f"not measured: {reason}")
            else:
                proof, why = self.task("B", TASK_B, repo, turns)
                if why.startswith("yielded"):
                    self.facts.skip(list(B_CHECKS), why)
                else:
                    judge_b(self.facts, proof, why)
                    stem = self.facts_path.name.split(".")[0]
                    self.numbers["screenshots"] = copy_screenshots((proof or {}).get("frontend_qa") or {},
                                                                   self.facts_path.parent, stem, self.staging.engine,
                                                                   self.get)
            status = "passed" if self.facts.checks and not self.facts.named(False) else "failed"
        except Exception as exc:                            # noqa: BLE001 - the trial records any failure
            self.facts.check("trial.ran", False, f"{type(exc).__name__}: {exc}")
        finally:
            stopped = self.staging.stop()
            self.facts.check("setup.switches_restored", stopped, "the trial's own staging copy stopped: the switches "
                             "end with it (the runner's copy never had them)" if stopped else "the copy did not stop")
            status = status if stopped else "failed"
            common.write_facts(self.facts_path, status, {**self.facts.numbers(), **self.numbers}, summary(self.facts))
        return status


def summary(facts: Facts) -> str:
    numbers = facts.numbers()
    text = f"{numbers['held']} of {len(facts.checks)} assertions hold"
    if numbers["failed"]:
        text += "; failed: " + ", ".join(numbers["failed"])
    if numbers["not_measured"]:
        text += "; not measured: " + ", ".join(numbers["not_measured"])
    return text + "; seconds " + ", ".join(f"{name} {seconds:.0f}" for name, seconds in facts.seconds.items())


def main(argv: list[str] | None = None) -> int:
    parser = common.parser(__doc__.split("\n\n")[0], engine=False)
    parser.add_argument("--model", default="qwen3.5:9b")
    parser.add_argument("--work", type=Path, required=True, help="scratch folder (no hidden part)")
    args = parser.parse_args(argv)
    common.finish_on_sigterm()
    trial = ProofTrial(args.work, args.model, args.facts)
    status = trial.run()
    print(summary(trial.facts), flush=True)
    print(json.dumps(trial.facts.checks, indent=1), flush=True)
    return 0 if status == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
