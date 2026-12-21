"""
The deskd measurements (docs/DESKD.md §8 targets) that the frozen DESK-00 task set cannot take: micro latencies,
100 stops per kind with their inputs-after and keys-held counts, takeovers through a second master device, the
fault injections, and fresh helpers whose first action is sent at once (false takeovers, optionally under CPU load). Everything in the bench's PRIVATE Xvfb (desktop_bench_display.py); no model, no network.

    python scripts/bench/desktop_deskd_bench.py [--stops 100] [--fresh 100 --fresh-load 0] [--sections micro,...]
                                                [--helper BINARY] [--out eval/results/desk-00/<date>_xvfb_deskd_micro.jsonl]

"inputs after stop" is counted two ways: as DESK-00 does (the fixture app's input events stamped after the engine
had the ack: an event sent before the stop but handled late by the app counts too) and at the X server (raw key /
button presses of the helper's XTEST devices with a server time after the ack, via the rig's server-time marker).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from desktop_deskd_rig import ROOT, XTEST_KEYBOARD, XTEST_POINTER, Desk, Rig, build, quantiles

from engine.tools.desktop import deskd_proto as proto  # noqa: E402 (the rig puts the repository on the path)

RESULTS = ROOT / "eval" / "results" / "desk-00"
LOREM = json.loads((ROOT / "eval" / "desktop" / "tasks.json").read_text(encoding="utf-8"))["tasks"]
LONG = next(t for t in LOREM if t["id"] == "X1")["steps"][1]["text"]            # 2,000 characters
E6 = next(t for t in LOREM if t["id"] == "E6")["steps"][1]["text"]              # 500 characters
MIXED = "Perché È così? Città, più, però.\nÀÈÌÒÙ àèéìòù ç ñ ß €5 @casa #ok [x] {y}\nFine."
INPUT_KINDS = ("editor", "search", "key")


def ms(ns: int) -> float:
    return round(ns / 1e6, 3)


async def timed(call) -> tuple[float, object]:
    started = time.perf_counter_ns()
    result = await call
    return ms(time.perf_counter_ns() - started), result


# --------------------------------------------------------------------------- micro latencies

async def micro(helper: Path, rig: Path, n: int) -> dict:
    out: dict = {}
    starts = []
    async with Desk(helper, rig, start_helper=False) as desk:
        for _ in range(20):
            client = await asyncio.to_thread(desk.start_client)
            starts.append(client.cold_start_ms)
            await asyncio.to_thread(client.close)
        out["cold_start_ms"] = quantiles(starts)
        desk.client = await asyncio.to_thread(desk.start_client)
        client = desk.client
        x, y = desk.centre("editor")
        for hold in (8, 0):
            samples = [(await timed(client.click(x, y, hold_ms=hold)))[0] for _ in range(n)]
            out[f"click_ms_hold_{hold}"] = quantiles(samples)
        out["chord_ms"] = quantiles([(await timed(client.keys("ctrl+s")))[0] for _ in range(n)])
        await desk.focus_editor()
        for name, text in (("typing_500", E6), ("typing_mixed", MIXED)):
            per_char, exact = [], 0
            for _ in range(20):
                await desk.clear()
                spent, reply = await timed(client.type_text(text))
                per_char.append(spent / len(text))
                exact += reply.ok and await desk.settled("editor", text, 10.0)
            out[name] = {"ms_per_char": quantiles(per_char), "exact_read_back": exact, "runs": 20, "chars": len(text)}
        grabs, helper_grabs, unchanged = [], [], []
        await asyncio.sleep(0.5)
        for _ in range(n):
            spent, frame = await timed(client.capture(force=True))
            grabs.append(spent)
            helper_grabs.append(frame.grab_us / 1000)
            await client.frame_done(frame)
        for _ in range(n):
            spent, result = await timed(client.capture())
            if hasattr(result, "slot"):
                await client.frame_done(result)
            else:
                unchanged.append(spent)
        out["grab_ms_engine"] = quantiles(grabs)
        out["grab_ms_helper"] = quantiles(helper_grabs)
        out["unchanged_ms"] = quantiles(unchanged)
        out["rss_kb_after_workload"] = (await client.state())["rss_kb"]
        out["binary_bytes"] = helper.stat().st_size
    return out


# --------------------------------------------------------------------------- stops

async def quiet(desk: Desk, still_s: float = 0.3, timeout_s: float = 15.0) -> None:
    """Until the fixture app has handled its backlog (no new event for still_s)."""
    deadline, last, since = time.monotonic() + timeout_s, None, time.monotonic()
    while time.monotonic() < deadline:
        now = desk.app.state().get("last_event_ns")
        if now != last:
            last, since = now, time.monotonic()
        elif time.monotonic() - since >= still_s:
            return
        await asyncio.sleep(0.02)


async def _after_stop(desk: Desk, ack, marker: dict, device: int) -> dict:
    """Waits past X's 660 ms autorepeat delay and until the app is idle, then counts inputs after the ack."""
    await asyncio.sleep(0.7)
    await quiet(desk)
    state = desk.app.state()
    app_after = [e for e in state.get("events", []) if e["kind"] in INPUT_KINDS and e["t_ns"] > ack.acked_ns]
    timeline = desk.rig("timeline")["events"]
    presses = {"key_press", "button_press"}
    server_after = [e for e in timeline if e[1] == device and e[0] in presses and e[2] > marker["server_ms"]]
    held = desk.rig.keys_down(XTEST_KEYBOARD) + desk.rig.keys_down(XTEST_POINTER)
    return {"app_inputs_after_ack": len(app_after), "server_presses_after_ack": len(server_after),
            "held_after": held, "app_keys_down": state.get("keys_down", [])}


async def stops(helper: Path, rig: Path, runs: int) -> dict:
    out = {}
    async with Desk(helper, rig) as desk:
        client = desk.client
        desk.rig("listen")
        await desk.focus_editor()
        for kind in ("typing", "drag", "chord"):
            rows = []
            for _ in range(runs):
                desk.rig("timeline")
                if kind == "typing":
                    await desk.clear()
                    call = asyncio.create_task(client.type_text(LONG))
                    await asyncio.sleep(random.uniform(0.002, 0.025))   # the whole text takes about 35 ms
                elif kind == "drag":
                    start, end = desk.centre("list", 0), desk.centre("list", 3)
                    call = asyncio.create_task(client.drag(start, end, steps=30, duration_ms=500))
                    await asyncio.sleep(random.uniform(0.05, 0.4))
                else:
                    call = asyncio.create_task(client.keys("ctrl+shift", hold_ms=200))
                    await asyncio.sleep(random.uniform(0.03, 0.15))
                ack = client.stop()
                marker = desk.rig("servertime")
                reply = await call
                row = {"ack_ms": ms(ack.acked_ns - ack.requested_ns), "released_ms": ms(ack.done_ns - ack.requested_ns)
                       if ack.done_ns else None, "released": ack.released, "partial": ack.partial,
                       "fallback": ack.fallback, "reply": reply.status, "mid_action": reply.status != proto.OK}
                row.update(await _after_stop(desk, ack, marker, XTEST_KEYBOARD if kind != "drag" else XTEST_POINTER))
                if kind == "drag":
                    await client.click(*desk.centre("editor"))
                rows.append(row)
            out[kind] = {"runs": rows, "ack_ms": quantiles([r["ack_ms"] for r in rows]),
                         "released_ms": quantiles([r["released_ms"] for r in rows if r["released_ms"] is not None]),
                         "app_inputs_after_ack": sum(r["app_inputs_after_ack"] for r in rows),
                         "server_presses_after_ack": sum(r["server_presses_after_ack"] for r in rows),
                         "runs_with_keys_held": sum(bool(r["held_after"] or r["app_keys_down"]) for r in rows),
                         "acks_partial_or_fallback": sum(r["partial"] or r["fallback"] for r in rows),
                         "stopped_mid_action": sum(r["mid_action"] for r in rows)}
        out["false_takeovers"] = len(client.events.takeovers)
    return out


# --------------------------------------------------------------------------- takeover

async def takeovers(helper: Path, rig: Path, runs: int) -> dict:
    rows, foreign = [], []
    async with Desk(helper, rig) as desk:
        client = desk.client
        owner = Rig(rig, desk.display)
        other = Rig(rig, desk.display)                    # "another program": XTest on the helper's own master
        try:
            owner_ids = owner("add-master", "owner")
            await desk.focus_editor()
            for index in range(runs + 10):
                await desk.clear()
                call = asyncio.create_task(client.type_text(LONG))
                await asyncio.sleep(random.uniform(0.002, 0.025))
                before = len(client.events.takeovers)
                injected = (owner if index < runs else other)("key", 50)
                deadline = time.monotonic() + 1.0
                while len(client.events.takeovers) == before and time.monotonic() < deadline:
                    await asyncio.sleep(0.0005)
                reply = await call
                await asyncio.sleep(0.05)
                held = desk.rig.keys_down(XTEST_KEYBOARD)
                took = client.events.takeovers[before] if len(client.events.takeovers) > before else None
                row = {"kind": took.kind if took else None, "reply": reply.status, "held_after": held,
                       "mid_action": reply.status != proto.OK,
                       "release_ms": ms(took.done_ns - injected["flushed"]) if took else None,
                       "notified_ms": ms(took.received_ns - injected["flushed"]) if took else None,
                       "seen_ms": ms(took.seen_ns - injected["flushed"]) if took else None}
                (rows if index < runs else foreign).append(row)
                await asyncio.to_thread(client.resume)    # the bench's explicit resume (never automatic)
        finally:
            owner.close()
            other.close()
    summary = lambda group: {"detected": sum(r["kind"] is not None for r in group), "runs": len(group),
                             "release_ms": quantiles([r["release_ms"] for r in group if r["release_ms"] is not None]),
                             "notified_ms": quantiles([r["notified_ms"] for r in group if r["notified_ms"] is not None]),
                             "kinds": sorted({str(r["kind"]) for r in group}),
                             "runs_with_keys_held": sum(bool(r["held_after"]) for r in group),
                             "mid_action": sum(r["mid_action"] for r in group)}
    return {"owner_second_master": {**summary(rows), "devices": owner_ids, "runs_detail": rows},
            "foreign_xtest_same_master": {**summary(foreign), "runs_detail": foreign}}


# --------------------------------------------------------------------------- fresh helpers

def _burn(stop) -> None:
    while not stop.is_set():
        sum(i * i for i in range(20_000))


async def fresh(helper: Path, runs: int, burners: int) -> dict:
    """A fresh helper per run, its first action sent at once after HELLO (as a session's first click, then a typing):
    nothing else touches this display, so every takeover is a false one. `burners` busy processes contend for every
    CPU, as the frozen bench's load did when the helper lost its first echo (docs/DESKD.md §8, 2026-12-21)."""
    import multiprocessing

    from desktop_bench_display import PrivateDisplay
    from engine.tools.desktop.deskd_client import DeskdClient

    stop = multiprocessing.Event()
    workers = [multiprocessing.Process(target=_burn, args=(stop,), daemon=True) for _ in range(burners)]
    for worker in workers:
        worker.start()
    rows = []
    try:
        with PrivateDisplay() as display:
            def start():
                display.assert_private()
                return DeskdClient.start(helper, display=display.display, ring=(1920, 1080))
            for index in range(runs):
                began = time.monotonic_ns()
                client = await asyncio.to_thread(start)
                started = time.monotonic_ns()
                try:
                    clicked = await client.click(100 + index % 400, 100 + index % 300)
                    typed = await client.type_text("abc")
                    await asyncio.sleep(0.01)
                    rows.append({"start_ms": ms(started - began), "click": clicked.status, "type": typed.status,
                                 "takeovers": [[t.kind, t.source] for t in client.events.takeovers]})
                finally:
                    await asyncio.to_thread(client.close)
    finally:
        stop.set()
        for worker in workers:
            worker.join(5)
            if worker.is_alive():
                worker.kill()
    return {"runs": len(rows), "burners": burners, "load_after": [round(v, 2) for v in os.getloadavg()],
            "false_takeovers": sum(bool(r["takeovers"]) for r in rows),
            "refused": sum(r["click"] != proto.OK or r["type"] != proto.OK for r in rows),
            "start_ms": quantiles([r["start_ms"] for r in rows]),
            "runs_with_takeover": [dict(r, index=i) for i, r in enumerate(rows) if r["takeovers"]]}


# --------------------------------------------------------------------------- faults

async def _wait(predicate, timeout_s: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.0005)
    return False


async def faults(helper: Path, rig: Path, runs: int) -> dict:
    out = {"hang_watchdog": [], "hang_during_stop": [], "kill_mid_typing": []}
    async with Desk(helper, rig, start_helper=False) as desk:
        for case in ("hang_watchdog", "hang_during_stop", "kill_mid_typing"):
            for _ in range(runs):
                client = desk.client = await asyncio.to_thread(desk.start_client)
                await desk.focus_editor()
                if case == "kill_mid_typing":
                    call = asyncio.create_task(client.type_text("aÈbÀcÌ" * 300))
                    await asyncio.sleep(0.02)
                    scratch = client.page().scratch
                    os.kill(client.process.pid, signal.SIGKILL)
                else:
                    call = asyncio.create_task(client.keys("ctrl+shift", hold_ms=3000))
                    await _wait(lambda: bool(client.page().held))
                    scratch = []
                    os.kill(client.process.pid, signal.SIGSTOP)
                started = time.monotonic_ns()
                if case == "hang_during_stop":
                    await asyncio.to_thread(client.stop)
                await _wait(lambda: bool(client.events.fallback_releases))
                done = client.events.fallback_releases[-1][2] if client.events.fallback_releases else None
                await asyncio.sleep(0.1)                  # the +20 / +60 ms sweeps too
                held = desk.rig.keys_down(XTEST_KEYBOARD)
                restored = all(desk.rig("keysym", keycode)["keysym"] == 0 for keycode, _ in scratch)
                call.cancel()
                try:
                    await call
                except BaseException:                     # noqa: BLE001 - the helper is gone: any outcome
                    pass
                await asyncio.to_thread(client.close)
                desk.client = None
                out[case].append({"released_ms": ms(done - started) if done else None, "held_after": held,
                                  "scratch": len(scratch), "scratch_restored": restored,
                                  "why": client.dead})
    summary = {case: {"released_ms": quantiles([r["released_ms"] for r in rows if r["released_ms"] is not None]),
                      "complete": sum(not r["held_after"] and r["scratch_restored"] for r in rows), "runs": len(rows),
                      "runs_detail": rows} for case, rows in out.items()}
    summary["engine_killed"] = await engine_killed(helper, rig, runs)
    summary["xvfb_killed"] = xvfb_killed(helper)
    return summary


CHILD_ENGINE = """
import asyncio, sys
sys.path.insert(0, sys.argv[1])
from engine.tools.desktop.deskd_client import DeskdClient
async def main():
    client = DeskdClient.start(sys.argv[2], display=sys.argv[3], ring=(1920, 1080))
    asyncio.create_task(client.keys("ctrl+shift", hold_ms=60000))
    await asyncio.sleep(0.2)
    print(client.process.pid, flush=True)
    await asyncio.sleep(3600)
asyncio.run(main())
"""


def _gone(pid: int) -> bool:
    try:
        return "zombie" in Path(f"/proc/{pid}/status").read_text()
    except OSError:                                       # reaped: the file vanished, even while being read
        return True


async def engine_killed(helper: Path, rig: Path, runs: int) -> dict:
    """A separate "engine" process holds a chord through its helper and is SIGKILLed: the helper must release."""
    rows = []
    async with Desk(helper, rig, start_helper=False) as desk:
        for _ in range(runs):
            child = subprocess.Popen([sys.executable, "-c", CHILD_ENGINE, str(ROOT), str(helper), desk.display.display],
                                     stdout=subprocess.PIPE, text=True, env=desk.display.child_env())
            helper_pid = int(child.stdout.readline())
            held_before = desk.rig.keys_down()
            os.kill(child.pid, signal.SIGKILL)
            started = time.monotonic_ns()
            released = await _wait(lambda: not desk.rig.keys_down(), 2.0)
            release_ms = ms(time.monotonic_ns() - started) if released else None
            exited = await _wait(lambda: _gone(helper_pid), 2.0)
            child.wait(timeout=5)
            rows.append({"held_before": held_before, "released_ms": release_ms, "helper_exited": exited})
    return {"released_ms": quantiles([r["released_ms"] for r in rows if r["released_ms"] is not None]),
            "complete": sum(r["released_ms"] is not None and r["helper_exited"] for r in rows), "runs": len(rows),
            "runs_detail": rows, "note": "released_ms is polled through the rig (about 1 ms resolution)"}


CHILD_XVFB = """
import sys, time
sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[1] + "/scripts/bench")
from desktop_bench_display import PrivateDisplay
from engine.tools.desktop.deskd_client import DeskdClient
with PrivateDisplay() as display:
    client = DeskdClient.start(sys.argv[2], display=display.display, ring=(1920, 1080))
    fallback = client._fallback is not None
    display._processes[0].kill()                      # the X server dies under the helper and the engine
    time.sleep(0.3)
    client.stop()
    if client._fallback is not None:
        client._fallback.release(client.page())
    client.close()
print("alive", fallback, flush=True)
"""


def xvfb_killed(helper: Path) -> dict:
    done = subprocess.run([sys.executable, "-c", CHILD_XVFB, str(ROOT), str(helper)], capture_output=True, text=True,
                          timeout=60)
    return {"engine_exit_code": done.returncode, "engine_output": done.stdout.strip()[-200:],
            "survived": done.returncode == 0 and done.stdout.strip().startswith("alive")}


SECTIONS = ("micro", "stops", "takeovers", "faults", "fresh")


async def run_all(helper: Path, rig: Path, runs: int, micro_n: int, fresh_n: int = 100, fresh_load: int = 0,
                  sections: tuple[str, ...] = SECTIONS) -> dict:
    random.seed(19)
    out = {}
    if "micro" in sections:
        out["micro"] = await micro(helper, rig, micro_n)
    if "stops" in sections:
        out["stops"] = await stops(helper, rig, runs)
    if "takeovers" in sections:
        out["takeovers"] = await takeovers(helper, rig, max(10, runs // 2))
    if "faults" in sections:
        out["faults"] = await faults(helper, rig, 10)
    if "fresh" in sections:
        out["fresh"] = await fresh(helper, fresh_n, 0)
        if fresh_load:
            out["fresh_loaded"] = await fresh(helper, fresh_n, fresh_load)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--stops", type=int, default=100)
    parser.add_argument("--micro", type=int, default=200)
    parser.add_argument("--fresh", type=int, default=100, help="fresh helpers, first action at once")
    parser.add_argument("--fresh-load", type=int, default=0,
                        help="also run the fresh helpers with this many busy processes (0: not)")
    parser.add_argument("--sections", default=",".join(SECTIONS), help="a comma list of " + ", ".join(SECTIONS))
    parser.add_argument("--helper", type=Path, help="measure this helper binary instead of the crate's build "
                        "(an older commit's, for a before / after)")
    parser.add_argument("--out", type=Path)
    options = parser.parse_args(argv)
    sections = tuple(name for name in options.sections.split(",") if name)
    if set(sections) - set(SECTIONS):
        parser.error(f"unknown section: {sorted(set(sections) - set(SECTIONS))}")
    from desktop_bench_display import missing

    helper, rig, why = build()
    if options.helper is not None:
        helper = options.helper.resolve()
    reasons = missing() + ([why] if why else [])
    if reasons:
        print(json.dumps({"skipped": reasons}))
        return 0
    started = time.monotonic()
    results = asyncio.run(run_all(helper, rig, options.stops, options.micro, options.fresh, options.fresh_load,
                                  sections))
    out = options.out or RESULTS / f"{datetime.now():%Y-%m-%d_%H%M%S}_xvfb_deskd_micro.jsonl"
    if out.exists():
        raise SystemExit(f"{out} exists: raw runs are never overwritten")
    commit = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True,
                            text=True).stdout.strip()
    header = {"type": "run", "bench": "desk-00 deskd micro", "date": datetime.now().isoformat(timespec="seconds"),
              "commit": commit, "helper": options.helper.name if options.helper else "the crate's build",
              "sections": list(sections), "display": "Xvfb 1920x1080 (private, own D-Bus)", "cpus": os.cpu_count(),
              "load": [round(v, 2) for v in os.getloadavg()], "elapsed_s": round(time.monotonic() - started, 1)}
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as handle:
        handle.write(json.dumps(header) + "\n")
        for name, value in results.items():
            handle.write(json.dumps({"type": name, **value}, ensure_ascii=False, default=str) + "\n")
    print(json.dumps({"out": str(out)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
