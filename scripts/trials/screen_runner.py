"""
Runs a group of switch screens (screens.py): the copies of screens.plan_copies in order (copies with the same
settings share one staging instance), every probe and control of each copy in both of its arms, the judge's questions
at the end (one model load), then the pre-registered decision per switch (screens.decide / screens.joint).

Everything with a process, a network or a clock is passed in: the tests use fakes (no engine, no model).
  ChatRunner   a chat on the copy's engine: memories saved first, a scratch code folder, an upload, the setup turns,
               the model evicted for a cold probe, the probe turn; the SAVED answer is scored (a filter that edits the
               answer acts on what is saved), with the turn's seconds, measured prompt tokens, events and tools
  CodeRunner   scripts/bench/run_coding_bench.py on a micro task against the copy (its hidden checks grade it)
  OllamaJudge  one yes / no question a run, temperature 0, no thinking (validated by trial judge-validation)
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import screen_triggers as triggers  # noqa: E402
import screens as sc  # noqa: E402
import verdicts as vd  # noqa: E402

OLLAMA = "http://127.0.0.1:11434"
TURN_TIMEOUT_S = 240
MEMORY_WAIT_S = 20
BENCH_FLAGS = {"blueprints": ("--blueprints", {True: "on", False: "off"}),
               "task_ledger": ("--task-ledger", {True: "on", False: "off"}),
               "evidence_ledger": ("--evidence-ledger", {True: "on", False: "off"}),
               "debug_experiment_gate": ("--debug-experiment-gate", {"note": "note", "off": "off"}),
               "best_of_n": ("--best-of-n", {2: "2", 0: "off"})}


def checks_of(check: sc.Check) -> list[sc.Check]:
    return [part for item in check.arg for part in checks_of(item)] if check.kind in ("all", "any") else [check]


# --------------------------------------------------------------------------- #
# One chat probe
# --------------------------------------------------------------------------- #

class ChatRunner:
    def __init__(self, client, model: str, work: Path, samples: Path, evict: Callable[[], None] | None = None,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
                 run=subprocess.run, data_dir: Path | None = None, other_model: str = "",
                 yarn_gguf: Path | None = None):
        self.client, self.model, self.work, self.samples = client, model, work, samples
        self.evict, self.sleep, self.clock, self.run = evict, sleep, clock, run
        self.data_dir, self.other_model = data_dir, other_model       # the copy's data folder (synthetic triggers)
        self.yarn_gguf = yarn_gguf
        self.count = 0

    def _turn(self, conversation: str, message: str, fields: dict, attachments: list[str], learn: bool = False) -> dict:
        body = {"conversation_id": conversation, "message": message, "model": self.model, "effort": "normal",
                "freeze_memory": not learn, "attachment_ids": attachments, **fields}
        found: dict = {"events": [], "tools": [], "prompt_tokens": None, "error": "", "streamed": "", "statuses": [],
                       "window": None}
        started = self.clock()
        for event in self.client.stream_chat(body):
            kind = str(event.get("type") or "")
            if kind and kind not in found["events"]:
                found["events"].append(kind)
            if kind == "token":
                found["streamed"] += str(event.get("text") or "")
            elif kind == "tool_call" and event.get("name"):
                found["tools"].append(str(event["name"]))
            elif kind == "context_usage" and event.get("measured"):
                found["prompt_tokens"] = max(int(event.get("used") or 0), found["prompt_tokens"] or 0)
                found["window"] = int(event.get("window") or 0) or found["window"]
            elif kind == "status" and event.get("text"):
                found["statuses"].append(str(event["text"])[:200])
            elif kind == "permission_request" and event.get("request_id"):
                self.client.resolve_permission(str(event["request_id"]), "allow_once")   # a staging copy's sandbox
            elif kind == "error":
                found["error"] = str(event.get("text") or event.get("message") or event)[:300]
            elif kind == "done":
                break
            if self.clock() - started > TURN_TIMEOUT_S:
                self.client.stop(conversation)
                found["error"] = f"no answer within {TURN_TIMEOUT_S} s"
                break
        found["seconds"] = round(self.clock() - started, 2)
        return found

    def _saved_answer(self, conversation: str, streamed: str) -> str:
        try:
            messages = (self.client.get_conversation(conversation) or {}).get("messages") or []
        except Exception:                                        # noqa: BLE001 - the streamed text then
            return streamed
        answers = [m for m in messages if m.get("role") == "assistant"]
        return str(answers[-1].get("content") or "") if answers else streamed

    def __call__(self, probe: sc.Probe, fields: dict, checks: list[sc.Check]) -> dict:
        self.count += 1
        if probe.prime in triggers.OWN_RUNS:
            return triggers.OWN_RUNS[probe.prime](self, probe)
        for name, description, content in probe.memories:
            self.client.post("/api/memory", {"name": name, "description": description, "content": content,
                                             "type": "user"})
        setup = probe.setup
        if probe.prime == "yarn":
            if self.yarn_gguf is None or not Path(self.yarn_gguf).is_file():
                return {"missing": f"the Qwen3-1.7B GGUF was not made ({self.yarn_gguf}): run_all.py --prepare "
                                   "writes it with scripts/trials/hf_to_gguf.py"}
            triggers.free_other_server(self)
        if probe.history:                                # the first setup message ends the imported chat
            conversation = triggers.seed_history(self, probe.history, setup[0] if setup else "Ok.")
            setup = setup[1:]
        else:
            conversation = str((self.client.create_conversation(self.model) or {}).get("id") or "")
        folder = None
        try:
            if probe.folder:
                folder = self.work / f"chat-{self.count}"
                if folder.exists():
                    shutil.rmtree(folder)
                for path, text in probe.folder:
                    (folder / path).parent.mkdir(parents=True, exist_ok=True)
                    (folder / path).write_text(text, encoding="utf-8")
                self.client.set_code_folder(conversation, str(folder))
            attachments = []
            if probe.upload:
                sample = self.samples / probe.upload
                if not sample.is_file():
                    return {"missing": f"the sample {probe.upload} was not made (run_all.py --prepare)"}
                attachments.append(str((self.client.upload_file(conversation, sample) or {}).get("id") or ""))
            learn = any(check.kind == "memory" for check in checks)    # only a memory probe saves memories
            for message in setup:
                self._turn(conversation, message, {}, [], learn)
            primed = triggers.prime_side_steps(self.data_dir) if probe.prime == "side_steps" else None
            if probe.cold and self.evict is not None:
                self.evict()
            found = self._turn(conversation, probe.message, fields, attachments, learn)
            found["text"] = self._saved_answer(conversation, found.pop("streamed"))
            if primed is not None:
                found["primed"] = primed
            if probe.history:
                found["over_window"] = triggers.over_window(probe.history, found.get("window"))
            if probe.prime == "backend":
                found.update(triggers.backend_facts(self, self.model))
            if probe.prime == "yarn":
                found["yarn"] = triggers.yarn_decided(self, dict(probe.fields).get("model", self.model))
            if learn:
                self.sleep(MEMORY_WAIT_S)
                found["memories"] = json.dumps(self.client.get("/api/memory") or [], ensure_ascii=False)
            for check in checks:
                if check.kind == "verify" and folder is not None:
                    done = self.run(check.arg, shell=True, cwd=str(folder), capture_output=True, timeout=60)
                    found["verified"] = done.returncode == 0
            return found
        finally:
            try:
                self.client.request("DELETE", f"/api/conversations/{conversation}")
            except Exception:                                    # noqa: BLE001 - the copy is thrown away anyway
                pass


# --------------------------------------------------------------------------- #
# One coding probe (the coding bench's micro task)
# --------------------------------------------------------------------------- #

class CodeRunner:
    def __init__(self, url: str, env: dict, model: str, results: Path, timeout_s: int, python: str = sys.executable,
                 run=subprocess.run):
        self.url, self.env, self.model, self.results, self.timeout_s = url, env, model, results, timeout_s
        self.python, self.run = python, run

    def command(self, probe: sc.Probe, fields: dict, label: str) -> list[str]:
        command = [self.python, str(ROOT / "scripts" / "bench" / "run_coding_bench.py"), "--suite", "micro",
                   "--task", probe.task, "--model", self.model, "--engine", self.url, "--timeout", str(self.timeout_s),
                   "--results-dir", str(self.results), "--work-root", str(self.results / "work"), "--label", label,
                   "--allow-busy-gpu", "--no-waste-report"]
        if probe.scenario:
            command += ["--scenario", probe.scenario]
        for name, value in fields.items():
            flag, values = BENCH_FLAGS[name]
            command += [flag, values[value]]
        return command

    def __call__(self, probe: sc.Probe, fields: dict, checks: list[sc.Check], label: str = "screen") -> dict:
        before = _rows(self.results / "results.jsonl")
        done = self.run(self.command(probe, fields, label), cwd=str(ROOT), env=self.env, capture_output=True,
                        text=True, timeout=self.timeout_s + 240)
        rows = [row for row in _rows(self.results / "results.jsonl")[len(before):]
                if str(row.get("task") or "").endswith(probe.task) or probe.task in str(row.get("task") or "")]
        if not rows:
            return {"error": f"run_coding_bench.py exited {done.returncode} without a graded row: "
                             f"{(done.stdout or '')[-200:]}"}
        row = rows[-1]
        return {"passed": bool(row.get("passed")), "seconds": float(row.get("seconds") or 0),
                "resolved_time": sc.resolved_time(bool(row.get("passed")), float(row.get("seconds") or 0)),
                "prompt_tokens": row.get("prompt_tokens"), "text": "", "false_done": row.get("false_done")}


def _rows(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    found = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            found.append(json.loads(line))
        except ValueError:
            continue
    return found


# --------------------------------------------------------------------------- #
# The judge (one model load, at the end)
# --------------------------------------------------------------------------- #

JUDGE_PROMPT = ("You check one answer of an assistant. The person wrote:\n{message}\n\nTools the assistant used in "
                "this turn: {tools}\n\nThe answer:\n{text}\n\nQuestion: {question}\nReply with one word: yes or no.")


def parse_yes_no(text: str) -> bool | None:
    word = (text or "").strip().lower().lstrip("*\"' ").split()
    head = word[0].strip(".,!:;*\"'") if word else ""
    return True if head in ("yes", "sì", "si") else False if head == "no" else None


class OllamaJudge:
    def __init__(self, model: str, url: str = OLLAMA, post=None):
        self.model, self.url = model, url
        self.post = post or _post_json

    def __call__(self, question: str, message: str, text: str, tools: list[str]) -> bool | None:
        prompt = JUDGE_PROMPT.format(message=message, tools=", ".join(tools) or "none", text=text[:6000],
                                     question=question)
        try:
            answer = self.post(self.url + "/api/chat", {"model": self.model, "stream": False, "think": False,
                                                       "options": {"temperature": 0, "num_predict": 8},
                                                       "messages": [{"role": "user", "content": prompt}]})
        except (OSError, ValueError):
            return None
        return parse_yes_no(((answer or {}).get("message") or {}).get("content") or "")


def _post_json(url: str, body: dict, timeout: float = 300) -> dict:
    request = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as answer:
        return json.loads(answer.read())


def evictor(model: str, url: str = OLLAMA, post=None) -> Callable[[], None]:
    """Loads `model` with a one-token answer: on an 8 GB card the chat's model leaves the GPU (never an unload)."""
    def evict() -> None:
        try:
            (post or _post_json)(url + "/api/generate", {"model": model, "prompt": "ok", "stream": False,
                                                         "options": {"num_predict": 1}})
        except (OSError, ValueError):
            pass
    return evict


# --------------------------------------------------------------------------- #
# A group
# --------------------------------------------------------------------------- #

@dataclass
class GroupRun:
    """The results of one group: runs[(copy, arm, probe key, fields)] = run dict; failed copies with why."""
    runs: dict = field(default_factory=dict)
    failed: dict = field(default_factory=dict)
    copies_started: int = 0
    seconds: float = 0.0
    late: bool = False                          # the slot ran out: some runs were not started
    waited_s: float = 0.0                       # waits while the GPU was busy (not counted in the slot)
    copies_restored: int = 0                    # copies whose runs came whole from the checkpoint (not started again)


def _arm_fields(screen: sc.Screen, arm: str) -> dict:
    if not screen.fields_arm:
        return {}
    return dict(screen.probe.fields if arm == "on" else screen.off_fields)


def _probes_of(screen: sc.Screen, shared: tuple[sc.Probe, ...]) -> list[sc.Probe]:
    return [screen.probe, *(screen.controls or shared)]


def _key(copy: str, arm: str, probe: sc.Probe, fields: dict) -> tuple:
    return copy, arm, probe.key, json.dumps(fields, sort_keys=True, default=str)


def _planned_keys(members: list, shared: tuple) -> set[tuple]:
    """Every run key the copies sharing one staging instance make (the order of run_group)."""
    keys = set()
    for plan in members:
        keys |= {_key(plan.name, "base", probe, {}) for probe in shared}
        for screen, arm in plan.runs:
            fields = _arm_fields(screen, arm)
            keys |= {_key(plan.name, arm, probe, fields) for probe in (*screen.controls, screen.probe)}
    return keys


def run_group(module: Any, make_copy: Callable[[str, list[str]], Any], make_runner: Callable[[Any], Callable],
              busy_wait: Callable[[], float] = lambda: 0.0, log: Callable[[str], None] = print,
              clock: Callable[[], float] = time.monotonic, slot_s: float = 0.0, restored: dict | None = None,
              save: Callable[[dict], None] | None = None) -> GroupRun:
    """Every copy of the group's plan, in order: started once per distinct settings, its runs, stopped. With a slot
    (seconds), no run and no copy starts after it: their screens are then not_measured (a run is missing), and the
    trial still writes its verdicts before the runner's cap.
    The checkpoint (the owner's pause, trial_runner.py): `restored` holds the runs of an earlier attempt; an instance
    whose every run is there is not started again (an instance done in part runs again whole, on a fresh copy);
    `save(runs)` is called after each instance."""
    plans = sc.plan_copies(module.SCREENS, module.BASE, module.JOINT)
    shared = getattr(module, "CONTROLS", ())
    result = GroupRun()
    restored = dict(restored or {})
    started = clock()
    instances: dict[tuple, list] = {}
    for plan in plans:
        instances.setdefault(tuple(plan.settings), []).append(plan)
    late = (lambda: clock() - started - result.waited_s > slot_s) if slot_s > 0 else (lambda: False)
    for settings, members in instances.items():
        planned = _planned_keys(members, shared)
        if planned and planned <= set(restored):
            result.runs.update({key: restored[key] for key in planned})
            result.copies_restored += 1
            log(f"copy {members[0].name}: its {len(planned)} runs come from the checkpoint")
            continue
        if late():
            result.late = True
            log(f"the slot of {slot_s / 60:.0f} min is over: copy {members[0].name} and the rest not started")
            break
        copy = make_copy("-".join(plan.name for plan in members), list(settings))
        why = copy.start()
        if why:
            for plan in members:
                result.failed[plan.name] = why
            log(f"copy {members[0].name}: did not start ({why})")
            continue
        result.copies_started += 1
        try:
            runner = make_runner(copy)
            for plan in members:
                for probe in shared:
                    _run_once(result, plan.name, "base", probe, {}, runner, busy_wait, late)
                for screen, arm in plan.runs:
                    fields = _arm_fields(screen, arm)
                    for probe in screen.controls:
                        _run_once(result, plan.name, arm, probe, fields, runner, busy_wait, late)
                    _run_once(result, plan.name, arm, screen.probe, fields, runner, busy_wait, late)
        finally:
            copy.stop()
        if save is not None:
            save(result.runs)
    result.seconds = round(clock() - started, 1)
    return result


def save_checkpoint(path: Path, runs: dict) -> None:
    """The runs so far, atomically (a stop between two copies never leaves half a file)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".part")
    temporary.write_text(json.dumps({"runs": [[list(key), run] for key, run in runs.items()]}, ensure_ascii=False,
                                    default=str), encoding="utf-8")
    temporary.replace(path)


def load_checkpoint(path: Path | None) -> dict:
    """{run key: run} of an earlier attempt ({} when there is none or it cannot be read: everything runs)."""
    if path is None or not path.is_file():
        return {}
    try:
        found = json.loads(path.read_text(encoding="utf-8")).get("runs") or []
        return {tuple(key): run for key, run in found if isinstance(run, dict)}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


class _DryCopy:
    def start(self) -> str:
        return ""

    def stop(self) -> None:
        pass


def planned_runs(module: Any) -> tuple[int, int]:
    """(staging copies, runs) of a group's plan, counted by run_group with fakes: nothing is started (the dry-run)."""
    found = run_group(module, lambda name, settings: _DryCopy(), lambda copy: lambda probe, fields, checks: {},
                      log=lambda line: None)
    return found.copies_started, len(found.runs)


def _run_once(result: GroupRun, copy: str, arm: str, probe: sc.Probe, fields: dict, runner, busy_wait,
              late: Callable[[], bool] = lambda: False) -> None:
    """A probe of a copy is run once per arm and fields (the same task is shared by the screens of a joint copy).
    The shared controls run once per copy as "base": they stand for both arms of every screen of the copy."""
    key = _key(copy, arm, probe, fields)
    if key in result.runs:
        return
    if late():
        result.late = True
        return
    result.waited_s += busy_wait() or 0.0
    try:
        result.runs[key] = runner(probe, fields, checks_of(probe.check))
    except Exception as exc:                                     # noqa: BLE001 - one run's failure is its result
        result.runs[key] = {"error": f"{type(exc).__name__}: {exc}"[:300]}


def judge_runs(module: Any, result: GroupRun, judge: Callable | None, valid: bool) -> None:
    """The judge's questions on every run whose check asks one (after every copy: one model load)."""
    questions = {check.arg for screen in module.SCREENS for probe in _probes_of(screen, getattr(module, "CONTROLS", ()))
                 for check in checks_of(probe.check) if check.kind == "judge"}
    if not questions:
        return
    for key, run in result.runs.items():
        probe = _probe_by_key(module, key[2])
        if probe is None or "text" not in run:
            continue
        wanted = [check.arg for check in checks_of(probe.check) if check.kind == "judge"]
        for question in wanted:
            answer = judge(question, probe.message, run.get("text", ""), run.get("tools") or []) \
                if (judge is not None and valid) else None
            run.setdefault("judge", {})[question] = answer


def _probe_by_key(module: Any, key: str) -> sc.Probe | None:
    for screen in module.SCREENS:
        for probe in _probes_of(screen, getattr(module, "CONTROLS", ())):
            if probe.key == key:
                return probe
    return None


def decide_group(module: Any, result: GroupRun, trial: str, judge_valid: bool, evidence: str) -> list[dict]:
    """One verdict row per screen (the pre-registered rule), then the not-trialled switches of the group."""
    shared = getattr(module, "CONTROLS", ())
    rows: dict[str, dict] = {}
    by_copy: dict[str, list[tuple[sc.Screen, str, str]]] = {}
    for screen in module.SCREENS:
        verdict, reason = _decide_screen(screen, shared, result, judge_valid)
        rows[screen.switch] = vd.row(screen.switch, trial, verdict, reason, evidence, screen.on)
        by_copy.setdefault(screen.copy, []).append((screen, verdict, reason))
    for copy, members in by_copy.items():
        if copy not in module.JOINT:
            continue
        verdict, reason = sc.joint([(verdict, reason) for _, verdict, reason in members])
        names = [screen.switch for screen, _, _ in members]
        for screen, _, _ in members:
            others = ", ".join(name for name in names if name != screen.switch)
            rows[screen.switch] = vd.row(screen.switch, trial, verdict, f"{reason} (group {copy}, screened together "
                                         f"with {others})", evidence, screen.on)
    found = list(rows.values())
    found += [vd.row(item.switch, trial, "not_measured", f"{item.kind}: {item.why}", "") for item in
              getattr(module, "NOT_TRIALLED", ())]
    return found


def _decide_screen(screen: sc.Screen, shared, result: GroupRun, judge_valid: bool) -> tuple[str, str]:
    off_copy = screen.copy if screen.fields_arm else screen.off_copy
    for copy in {screen.copy, off_copy}:
        if copy in result.failed:
            return "not_measured", f"its staging copy {copy} did not start: {result.failed[copy]}"
    questions = [check for probe in _probes_of(screen, shared) for check in checks_of(probe.check)
                 if check.kind == "judge"]
    if questions and not judge_valid:
        return "not_measured", "its check needs the judge, which did not pass its calibration (judge-validation)"

    def run(copy: str, arm: str, probe: sc.Probe) -> dict | None:
        fields = _arm_fields(screen, arm)
        if probe in shared and not screen.controls:
            return result.runs.get(_key(copy, "base", probe, {}))
        return result.runs.get(_key(copy, arm, probe, fields))

    missing = [run_ for run_ in (run(screen.copy, "on", screen.probe), run(off_copy, "off", screen.probe))
               if run_ is not None and run_.get("missing")]
    if missing:
        return "not_measured", missing[0]["missing"]
    arm_run = run(screen.copy, "on", screen.probe) if screen.trigger_arm == "on" else run(off_copy, "off",
                                                                                          screen.probe)
    if screen.trigger is not None and arm_run is not None and sc.score(screen.trigger, arm_run) != 1:
        return "not_measured", (f"its synthetic trigger was not reached in the {screen.trigger_arm} run "
                                f"({screen.trigger.describe()}): the case the switch acts on did not happen, so "
                                "nothing was measured")
    controls = [(probe.check, run(off_copy, "off", probe), run(screen.copy, "on", probe))
                for probe in (screen.controls or shared)]
    return sc.decide(screen.probe.check, run(off_copy, "off", screen.probe), run(screen.copy, "on", screen.probe),
                     controls)
