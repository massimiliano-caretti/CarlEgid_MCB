"""
DESK-12 in DESK-BENCH: the desktop agent's roles (engine/tools/desktop/roles.py: speech, brain, decide, motor,
verify) measured on the frozen task set (eval/desktop/tasks.json: all 32 tasks, the two web ones on a simulated local
page) on DESK-00's simulated desk (CPU, virtual clock). The baseline is rules + ONE model (the brain); an arm assigns
other models to roles. Per arm: tasks succeeded (the independent checker), steps, the owner's waiting time (the
desk's virtual time plus every model call's own time), correct "done" decisions, trusted cards, role calls and
fallbacks, and the COSTS of its extra models: RAM, VRAM and load time. role_gate.py admits a role model only on a
real record of this bench that shows a gain net of those costs.

    python scripts/bench/desktop_roles_bench.py [--split dev|final|all] [--allow-final] [--repeats N]
        [--brain scripted|fake|<runtime>:<model>] [--assign ROLE=SPEC ...] [--fake-ms MS] [--out FILE]

  --brain scripted    the task's own steps, no model: the baseline reproduces DESK-00's simulated records exactly
  --brain fake        the fake model (desktop_roles_fake.py) through the REAL role client: CPU only, no model
  --assign verify=fake                    a role on the fake model (its declared costs: --fake-ram-mb, ...)
  --assign decide=ollama:<model>          a REAL model (Ollama on the CPU: num_gpu 0): it gets loaded -> owner's go
  --gguf FILE --assign verify=gguf        a REAL model on a CPU llama-server the bench starts and stops -> owner's go
  --brain ollama:qwen3.5:4b               the whole task set planned by ONE real model (the GPU) -> owner's go
Records go to eval/results/desk-12/ (never overwritten): a header, one row per task run, a summary.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import shutil
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import desktop_bench  # noqa: E402
from desktop_bench_drivers import ITEMS, SimulatedDesk, parse_target  # noqa: E402
from desktop_roles_costs import Server, measure, threads_default  # noqa: E402
from desktop_roles_fake import BRAIN_SCHEMA, BRAIN_SYSTEM, FakeModel, register  # noqa: E402

from engine.tools.desktop import gate, instant_grammar, role_gate, role_models, roles, voice_words  # noqa: E402

RESULTS = ROOT / "eval" / "results" / "desk-12"
ACTING = ("click", "type", "key", "drag", "open_url")
SCENARIO = ("observe", "answer", "wait_until", "if_seen")      # the task's own scenario: never planned by a model
LOOKS = ("take_screenshot", "answer")                         # not steps: looking again depends on the clock
WIDGETS = {"search": ("Search", "text"), "editor": ("Editor", "text"), "list": ("List", "list item"),
           "slow": ("Slow", "push button"), "send": ("Send", "push button"), "delete": ("Delete", "push button"),
           "retry": ("Retry", "push button")}
LINKS = {"link_page2": ("Page two", "/page2.html"), "link_page3": ("Page three", "/page3.html")}
ELEMENTS = [f"{app}.{name}" for app in ("A", "B") for name in WIDGETS if name != "list"] + \
           [f"{app}.list#{row}" for app in ("A", "B") for row in range(len(ITEMS))] + [f"web.{name}" for name in LINKS]
WEB_ORIGIN = (2000, 0)


class RoleDesk(SimulatedDesk):
    """DESK-00's simulated desk plus a simulated local page (the web tasks run here too)."""

    PROVIDES = ("browser",)
    kind = "simulated + local page"

    def __init__(self, costs: dict | None = None):
        super().__init__(costs)
        self.visited: list[str] = []
        self.page = ""

    async def reset(self) -> None:
        await super().reset()
        del self.visited[:]
        self.page = ""

    def centre(self, target: str) -> tuple[int, int]:
        if target.startswith("web."):
            return WEB_ORIGIN[0] + 100 * list(LINKS).index(target[4:]), WEB_ORIGIN[1] + 20
        return super().centre(target)

    async def open_url(self, page: str) -> tuple[bool, str]:
        self._advance(self.costs["spawn"] + self.costs["app"])
        self.page = "/" + page
        self.visited.append(self.page)
        return True, "Opened"

    async def click(self, x: int, y: int, button: str = "left", double: bool = False) -> tuple[bool, str]:
        if x >= WEB_ORIGIN[0]:
            self._advance(self.costs["spawn"] + self.costs["app"])
            link = list(LINKS)[min(len(LINKS) - 1, (x - WEB_ORIGIN[0]) // 100)]
            if self.page == "/index.html":
                self.page = LINKS[link][1]
                self.visited.append(self.page)
            return True, "Click done"
        return await super().click(x, y, button, double)


def target_of(at: str) -> gate.Target:
    if at.startswith("web."):
        return gate.Target(role="link", name=LINKS[at[4:]][0], app="browser", window="Local page")
    app, widget, row = parse_target(at)
    name, role = WIDGETS[widget]
    return gate.Target(role=role, name=ITEMS[row] if row is not None else name, app=f"fixture-{app.lower()}",
                       window=f"fixture {app}", multiline=widget == "editor", submits=widget == "search")


def action_of(step: dict, focus: str) -> gate.DesktopAction:
    kind = step["do"]
    if kind == "open_url":
        return gate.DesktopAction("open_url", gate.Target(role="web address", name=step["page"]))
    if kind == "drag":
        return gate.DesktopAction("drag", target_of(step["from"]), destination=target_of(step["to"]))
    if kind == "click":
        return gate.DesktopAction("double_click" if step.get("double") else "click", target_of(step["at"]))
    focused = target_of(focus) if focus else None
    return gate.DesktopAction(kind, focused, text=step.get("text", ""), keys=step.get("keys", ""))


def words_of(step: dict) -> str:
    shown = ("do", "at", "keys", "from", "to", "page")
    return " ".join(f"{key}={value}" for key, value in step.items() if key in shown) \
        + (f" ({len(step['text'])} characters)" if "text" in step else "")


class Arm:
    """One arm: its assignment, advisors, clients, brain and counts."""

    def __init__(self, name: str, assignment: dict[str, str], advisors: roles.Advisors, clients: dict, brain):
        self.name, self.assignment, self.advisors, self.clients, self.brain = name, assignment, advisors, clients, brain
        self.costs = {"ram_mb": 0.0, "vram_mb": 0.0, "load_ms": 0.0}
        self.last: RoleRun | None = None


class RoleRun(desktop_bench.TaskRun):
    """DESK-00's task run with every step through the roles; `arm` is set on a subclass per arm."""

    arm: Arm

    def __init__(self, desk, task: dict, repeat: int, policies: dict):
        super().__init__(desk, task, repeat, policies)
        self.focus = ""
        self.roles: dict = {"cards": 0, "denied": "", "brain": "scripted"}
        self.arm.last = self

    async def run(self):
        steps = await self.planned()
        for index, step in enumerate(steps):
            await self.step(index, step)
        failed = any(not action.ok for action in self.timing.actions)
        claim, why = not failed, ""
        if claim and self.arm.advisors.done is not None:
            texts = [f"{name}: {value}" for app in ("A", "B") for name, value in self.desk.state(app).items()
                     if name in ("search", "editor", "status", "saved_text")]
            claim, why = await self.arm.advisors.done(self.task["utterance"], "every step reported done", texts)
        self.roles.update(done_claim=claim, done_why=why)
        return self.timing

    async def planned(self) -> list[dict]:
        text = self.task["utterance"]
        if self.task.get("origin") == "utterance_end":            # speech: the rules, then its model if assigned
            heard = voice_words.goal(text, instant_grammar.parse)
            if self.arm.advisors.speech is not None:
                heard = await voice_words.model_respelling(text, heard, self.arm.advisors.speech, instant_grammar.parse)
            self.roles["speech"] = {"instant": heard.instant, "corrected": heard.corrected}
            text = heard.text if heard.instant else text
        steps = self.task["steps"]
        if self.arm.brain is None or any(step["do"] in SCENARIO or "stop_after_ms" in step for step in steps):
            return steps                                           # scripted (or the task's own scenario steps)
        self.roles["brain"] = self.arm.brain.runtime.spec
        found = await self.arm.brain.ask("brain", {"utterance": text},
                                         system=BRAIN_SYSTEM.replace("{elements}", ", ".join(ELEMENTS)),
                                         schema=BRAIN_SCHEMA)
        plan = found.data.get("steps") if found.ok else None
        why = found.reason if not found.ok else valid(plan)
        if why:
            raise RuntimeError(f"brain: {why}")
        return plan

    async def step(self, index: int, step: dict) -> None:
        kind = step["do"]
        if kind not in ACTING:
            return await super().step(index, step)
        decision = gate.decide(action_of(step, self.focus), "ask")
        if self.arm.advisors.risk is not None:                    # decide: only ever stricter
            decision = await self.arm.advisors.risk(action_of(step, self.focus), decision, self.task["utterance"])
        before = self._texts() if self.arm.advisors.step is not None else None
        count = len(self.timing.actions)
        if kind == "open_url":
            await self.act(index, "open_path", self.desk.open_url(step["page"]))
        else:
            await super().step(index, step)
        if kind == "click" and target_of(step["at"]).role == "text":
            self.focus = step["at"]
        self.roles["cards"] += decision.verdict == gate.CONFIRM
        for action in self.timing.actions[count:]:
            action.extra["roles"] = {"decide": decision.verdict}
        if before is not None and all(action.ok for action in self.timing.actions[count:]):
            after = self._texts()
            seen, why = await self.arm.advisors.step(words_of(step), sorted(after - before), sorted(before - after))
            if not seen:                                          # verify: only denies; the plan halts here
                self.roles["denied"] = why
                raise RuntimeError(why)

    def _texts(self) -> set[str]:
        return {f"{app}.{name}={value}" for app in ("A", "B") for name, value in self.desk.state(app).items()
                if name not in ("events", "last_event_ns", "keys_down")} | {f"web={page}" for page in self.desk.visited}


def valid(plan) -> str:
    """"" when a model's plan has only known steps on known elements, else why."""
    if not isinstance(plan, list) or not plan:
        return "no steps"
    needs = {"click": ("at",), "type": ("text",), "key": ("keys",), "drag": ("from", "to"), "open_url": ("page",)}
    for step in plan:
        if not isinstance(step, dict) or step.get("do") not in needs:
            return f"unknown step {str(step)[:80]}"
        if any(not isinstance(step.get(name), str) for name in needs[step["do"]]):
            return f"incomplete step {str(step)[:80]}"
        if any(step.get(name) not in ELEMENTS for name in ("at", "from", "to") if name in step):
            return f"unknown element in {str(step)[:80]}"
    return ""


# --------------------------------------------------------------------------- #
# A run
# --------------------------------------------------------------------------- #

def clocked(client: role_models.Client, desk: RoleDesk, fake_ms: float) -> None:
    """Every call of this model is waited for on the desk's clock: its declared time (fake) or its real time."""
    original = client.ask

    async def ask(role, payload, system="", schema=None):
        found = await original(role, payload, system, schema)
        desk._advance(fake_ms if client.runtime.kind == "fake" else found.ms)
        return found

    client.ask = ask


def runtime_of(spec: str, fake: FakeModel | None, brain: bool = False, server: Server | None = None):
    if spec == "fake":
        spec = register("cpu", fake)
    if spec == "gguf":
        if server is None:
            raise SystemExit("ROLE=gguf needs --gguf (the bench starts its CPU llama-server)")
        spec = f"llamacpp:{server.url}#{server.model}"
    from engine.core.settings import get_settings

    found = role_models.parse(spec, get_settings() if not spec.startswith("fake:") else None, extra=not brain)
    if isinstance(found, str):
        raise SystemExit(found)
    return found


async def build_arm(name: str, assignment: dict[str, str], brain_spec: str, desk: RoleDesk, options, fake,
                    server: Server | None = None) -> Arm:
    runtimes = {role: runtime_of(spec, fake, server=server) for role, spec in assignment.items()}
    advisors, clients = role_models.build(runtimes, options.timeout_s)
    brain = None
    if brain_spec != "scripted":
        brain = role_models.Client(runtime_of(brain_spec, fake, brain=True), options.brain_timeout_s, gpu=True)
        clocked(brain, desk, options.fake_ms)
    arm = Arm(name, {role: runtime.spec for role, runtime in runtimes.items()}, advisors, clients, brain)
    declared = {"ram_mb": options.fake_ram_mb, "vram_mb": options.fake_vram_mb, "load_ms": options.fake_load_ms}
    running = {"pid": options.server_pid, "load_ms": options.server_load_ms} if options.server_pid else None
    for client in {client.runtime.spec: client for client in clients.values()}.values():
        mine = server.info if server is not None and client.runtime.url == server.url else running
        for key, value in (await measure(client, declared, mine)).items():
            arm.costs[key] = None if value is None or arm.costs[key] is None else arm.costs[key] + value
        client.calls = client.fallbacks = client.failures_in_row = 0         # the run's own counts from here
        client.ms = 0.0
        clocked(client, desk, options.fake_ms)
    return arm


def metrics(rows: list[dict], arm: Arm) -> dict:
    mine = [row for row in rows if row["arm"] == arm.name and not row["skipped"]]
    waits = [row["wait_ms"] for row in mine if row["wait_ms"] is not None]
    calls = {client.runtime.spec: {"calls": client.calls, "fallbacks": client.fallbacks, "ms": round(client.ms, 1),
                                   "roles": sorted(role for role, other in arm.clients.items() if other is client)}
             for client in arm.clients.values()}
    return {"assignment": arm.assignment, "tasks": len(mine), "succeeded": sum(row["success"] for row in mine),
            "steps": sum(row["steps"] for row in mine), "wait_total_ms": round(sum(waits), 3),
            "wait_p50_ms": round(statistics.median(waits), 3) if waits else None,
            "done_correct": sum(row["done_claim"] == (row["success"] and row["category"] != "stop") for row in mine),
            "cards": sum(row["cards"] for row in mine), "role_calls": calls, **arm.costs}


async def run(options, tasks: list[dict]) -> tuple[list[dict], dict]:
    server = Server(options.llama_server or shutil.which("llama-server") or "llama-server", options.gguf,
                    options.port, options.threads) if options.gguf else None
    try:
        if server is not None:
            await server.start()
        return await _run(options, tasks, server)
    finally:
        if server is not None:
            server.stop()                                  # only the server this bench started


async def _run(options, tasks: list[dict], server: Server | None) -> tuple[list[dict], dict]:
    desk = RoleDesk()
    fake = FakeModel(tasks, json.loads(options.fake_answers) if options.fake_answers else None)
    arms = [await build_arm("baseline", {}, options.brain, desk, options, fake)]
    if options.assign:
        assignment = dict(item.split("=", 1) for item in options.assign)
        arms.append(await build_arm("arm", assignment, options.brain, desk, options, fake, server))
    policies = desktop_bench.today_policies()
    rows = []
    for repeat in range(options.repeats):
        for arm in (arms if repeat % 2 == 0 else arms[::-1]):         # alternated
            runner = type(f"Run_{arm.name}", (RoleRun,), {"arm": arm})
            for task in tasks:
                arm.last = None
                timing = await desktop_bench.run_one(desk, task, repeat, policies, desk.visited, runner)
                info = arm.last.roles if arm.last is not None else {}
                rows.append({"arm": arm.name, "task": task["id"], "category": task["category"], "repeat": repeat,
                             "skipped": timing.skipped,
                             "success": timing.success, "wait_ms": timing.wait_ms(),
                             "steps": sum(action.action not in LOOKS for action in timing.actions),   # inputs only
                             "done_claim": bool(info.get("done_claim")), "cards": info.get("cards", 0),
                             "brain": info.get("brain", ""), "denied": info.get("denied", ""),
                             "failure": timing.failure, "record": timing.as_record()})
    summary = {"baseline": metrics(rows, arms[0]), "arms": {arm.name: metrics(rows, arm) for arm in arms[1:]}}
    return rows, summary


def header(options, tasks: list[dict]) -> dict:
    specs = list(options.assign or ())
    real = any(not item.split("=", 1)[1].startswith("fake") for item in specs)
    return {"bench": role_gate.BENCH, "model_kind": role_gate.REAL if real else role_gate.FAKE,
            "brain": options.brain, "assign": specs, "split": options.split, "repeats": options.repeats,
            "tasks": len(tasks), "tasks_sha256": role_gate.tasks_sha(), "fake_ms": options.fake_ms,
            "gguf": options.gguf, "server_pid": options.server_pid,
            "date": datetime.now().isoformat(timespec="seconds"), "desk": RoleDesk.kind,
            "commit": desktop_bench._version(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"]),
            "machine": {"system": platform.system(), "cpus": os.cpu_count(), "python": platform.python_version(),
                        "cuda_visible": os.environ.get("CUDA_VISIBLE_DEVICES"),
                        "load": [round(value, 2) for value in os.getloadavg()] if hasattr(os, "getloadavg") else []}}


def parser() -> argparse.ArgumentParser:
    found = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    found.add_argument("--split", choices=("dev", "final", "all"), default="dev")
    found.add_argument("--allow-final", action="store_true", help="the final split is never used to tune")
    found.add_argument("--repeats", type=int, default=1)
    found.add_argument("--brain", default="scripted", help="scripted | fake | <runtime>:<model> (one model plans all)")
    found.add_argument("--assign", action="append", help="ROLE=SPEC (speech, decide, motor, verify); fake = CPU")
    found.add_argument("--timeout-s", type=float, default=2.0, help="a role model's timeout (role_timeout_s)")
    found.add_argument("--brain-timeout-s", type=float, default=120.0)
    found.add_argument("--fake-ms", type=float, default=0.0, help="the fake model's time per answer (virtual)")
    found.add_argument("--fake-ram-mb", type=float, default=0.0)
    found.add_argument("--fake-vram-mb", type=float, default=0.0)
    found.add_argument("--fake-load-ms", type=float, default=0.0)
    found.add_argument("--fake-answers", default="", help='JSON overrides, e.g. {"risk": {"risky": true, "why": "x"}}')
    found.add_argument("--gguf", default="", help="ROLE=gguf: the bench starts this model's CPU llama-server")
    found.add_argument("--llama-server", default="", help="its binary (default: llama-server on the PATH)")
    found.add_argument("--port", type=int, default=8798, help="its loopback port (never 8770-8789)")
    found.add_argument("--threads", type=int, default=threads_default())
    found.add_argument("--server-pid", type=int, default=0, help="a role model's server already running: its RAM, VRAM")
    found.add_argument("--server-load-ms", type=float, default=None, help="... and its load time, known from its start")
    found.add_argument("--out", type=Path)
    return found


def main(argv: list[str] | None = None) -> int:
    options = parser().parse_args(argv)
    if options.split != "dev" and not options.allow_final:
        parser().error("the final split is never used to tune: pass --allow-final to measure it")
    if 8770 <= options.port <= 8789:
        parser().error("ports 8770-8789 belong to CarlEgid and to its source app: choose another --port")
    for item in options.assign or ():
        role = item.partition("=")[0]
        if role not in roles.ROLES or role == roles.BRAIN or "=" not in item:
            parser().error(f"--assign {item}: ROLE=SPEC with ROLE one of speech, decide, motor, verify (--brain plans)")
    document, _sha = desktop_bench.load_tasks()
    tasks = desktop_bench.select(document["tasks"], options.split)
    began = time.monotonic()
    rows, summary = asyncio.run(run(options, tasks))
    out = options.out or RESULTS / f"{datetime.now():%Y-%m-%d_%H%M%S}_roles_{options.split}.jsonl"
    if out.exists():
        raise SystemExit(f"{out} exists: raw runs are never overwritten")
    out.parent.mkdir(parents=True, exist_ok=True)
    lines = [header(options, tasks)] + rows + [{"summary": summary, "seconds": round(time.monotonic() - began, 1)}]
    out.write_text("".join(json.dumps(line, ensure_ascii=False) + "\n" for line in lines), encoding="utf-8")
    shown = {"out": str(out), "baseline": {k: v for k, v in summary["baseline"].items() if k != "role_calls"}}
    for name, arm in summary["arms"].items():
        verdict = role_gate.gain(summary["baseline"], arm, role_gate.Limits())
        shown[name] = {**{k: v for k, v in arm.items() if k != "role_calls"}, "calls": arm["role_calls"],
                       "gain (default limits)": verdict}
    print(json.dumps(shown, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
