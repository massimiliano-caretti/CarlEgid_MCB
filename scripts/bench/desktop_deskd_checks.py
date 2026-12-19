"""
The experimental checks of the deskd design (docs/DESKD.md §7) that a PRIVATE Xvfb can answer, run before relying
on them; the others need the owner's GNOME session and are recorded as such (never run here).

    python scripts/bench/desktop_deskd_checks.py [--out eval/results/desk-00/<date>_xvfb_deskd_checks.jsonl]

  2  does the XTEST keyboard slave honour its OWN XKB RepeatKeys (autorepeat off for synthetic keys only)?
  3  does the server ignore an XTest release of a key / button that is not down (idempotent release)?
  4  the smallest doubled-letter gap the GTK 4 fixture reads back exactly
  5  the MappingNotify settle time GTK 4 needs after a scratch keysym is bound
  6  DAMAGE on the root under Xvfb: does every changed pixel lie in the reported dirty rectangle, and is an
     "unchanged" answer ever wrong?
  1, 7, 8  Xwayland's EI portal, mutter's IdleMonitor, portal restore tokens: GNOME only (DESK-L1, the owner)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import subprocess
import time
from datetime import datetime
from pathlib import Path

from desktop_deskd_rig import ROOT, XTEST_KEYBOARD, XTEST_POINTER, Desk, build

RESULTS = ROOT / "eval" / "results" / "desk-00"
DOUBLED = "aallssooeeddzzffggmmnnpptt"      # 13 doubled letters
NOT_ON_US = "ÀÈÉÌÒÙàèéìòùçñß€"              # bound to scratch keycodes on the Xvfb US layout


async def check_autorepeat(helper: Path, rig_path: Path) -> dict:
    """Hold 'a' 1.2 s on the XTEST keyboard into the fixture's editor, with that device's RepeatKeys on, then off:
    the text read back counts the repeats (raw XI2 events carry no autorepeat, the app's key events do)."""
    async with Desk(helper, rig_path, start_helper=False) as desk:
        rig = desk.rig
        found = {"before": {dev: rig("repeat-get", dev)["repeat"] for dev in (3, XTEST_KEYBOARD, 7)}}
        rig("motion", *desk.centre("editor"))
        rig("button", 1)
        for mode in ("on", "off"):
            rig("repeat", XTEST_KEYBOARD, mode)
            rig("key", 22)                                    # BackSpace x2: a clean editor
            await asyncio.sleep(0.1)
            rig("press", 38)
            rig("sleep", 1200)
            rig("release", 38)
            await asyncio.sleep(0.3)
            found[f"chars_typed_with_xtest_repeat_{mode}"] = len(desk.app.state().get("editor", ""))
            for _ in range(40):
                rig("key", 22)
        found["after"] = {dev: rig("repeat-get", dev)["repeat"] for dev in (3, XTEST_KEYBOARD, 7)}
        rig("repeat", XTEST_KEYBOARD, "on")
        rig("repeat", 3, "off")                               # the master's control instead (the owner's too)
        rig("press", 38)
        rig("sleep", 1200)
        rig("release", 38)
        await asyncio.sleep(0.3)
        found["chars_typed_with_master_repeat_off"] = len(desk.app.state().get("editor", ""))
        rig("repeat", 3, "on")
    found["holds"] = found["chars_typed_with_xtest_repeat_on"] > 5 and found["chars_typed_with_xtest_repeat_off"] == 1
    found["note"] = ("the XTEST slave's own RepeatKeys does not govern its repeat: the MASTER keyboard's does, and the "
                     "owner's physical keyboard is a slave of that same master. The helper therefore never touches "
                     "autorepeat; no key of ours stays down long enough to repeat (one flush per character, held "
                     "chords released by STOP / takeover / the 300 ms dead-man rule / the engine's release)")
    return found


async def check_idempotent_release(helper: Path, rig_path: Path) -> dict:
    async with Desk(helper, rig_path, start_helper=False) as desk:
        rig = desk.rig
        await asyncio.to_thread(desk.app.state)
        rig("listen")
        rig("counts")
        before = len(desk.app.state().get("events", []))
        for keycode in (38, 50, 64):
            rig("release", keycode)
        rig("button-release", 1)
        await asyncio.sleep(0.2)
        counts = rig("counts")["counts"]
        app_events = len(desk.app.state().get("events", [])) - before
        down = rig("state", XTEST_KEYBOARD)["down"] + rig("state", XTEST_POINTER)["down"]
    return {"raw_events": counts, "app_events": app_events, "down_after": down,
            "holds": app_events == 0 and not down,
            "note": "the server still emits a RAW release event (the monitor does not select releases), but no key event "
                    "reaches any application and no state changes"}


async def check_doubled_gap(helper: Path, repeats: int = 10) -> dict:
    found = {}
    async with Desk(helper) as desk:
        await desk.focus_editor()
        for gap in (0, 1, 2, 5, 18):
            exact, per_char = 0, []
            for _ in range(repeats):
                await desk.clear()
                started = time.perf_counter_ns()
                reply = await desk.client.type_text(DOUBLED, gap_ms=gap)
                per_char.append((time.perf_counter_ns() - started) / 1e6 / len(DOUBLED))
                exact += reply.ok and await desk.settled("editor", DOUBLED)
            found[str(gap)] = {"exact": exact, "runs": repeats, "ms_per_char_p50": round(sorted(per_char)[len(per_char) // 2], 4)}
    safe = [int(gap) for gap, row in found.items() if row["exact"] == row["runs"]]
    return {"per_gap_ms": found, "smallest_exact_gap_ms": min(safe) if safe else None, "toolkits": ["GTK 4 (fixture)"],
            "not_measured": "Qt and Chromium/Electron: no such app runs in the private display (no browser here)"}


async def check_settle(helper: Path, repeats: int = 10) -> dict:
    """Each run starts a NEW helper (its scratch bindings fresh), types characters that need them, reads back."""
    found = {}
    async with Desk(helper, start_helper=False) as desk:
        for settle in (0, 5, 34):
            exact = 0
            for _ in range(repeats):
                desk.client = await asyncio.to_thread(desk.start_client)
                await desk.focus_editor()
                reply = await desk.client.type_text(NOT_ON_US, settle_ms=settle)
                exact += reply.ok and await desk.settled("editor", NOT_ON_US)
                await asyncio.to_thread(desk.client.close)          # restores the scratch keycodes
                desk.client = None
            found[str(settle)] = {"exact": exact, "runs": repeats}
    safe = [int(s) for s, row in found.items() if row["exact"] == row["runs"]]
    return {"per_settle_ms": found, "smallest_exact_settle_ms": min(safe) if safe else None,
            "characters": NOT_ON_US, "toolkits": ["GTK 4 (fixture)"]}


async def check_damage(helper: Path, rounds: int = 60) -> dict:
    """Random actions between captures: every pixel that differs from the previous frame must lie inside the
    reported dirty rectangle; after an UNCHANGED answer a forced grab must equal the last frame."""
    import numpy

    random.seed(7)
    outside = wrong_unchanged = unchanged = frames = 0
    async with Desk(helper) as desk:
        client = desk.client
        await desk.focus_editor()

        async def grab(force: bool):
            result = await client.capture(force=force)
            if hasattr(result, "slot"):
                pixels = numpy.frombuffer(client.frame_view(result), dtype=numpy.uint8).reshape(result.height, -1, 4).copy()
                await client.frame_done(result)
                return result, pixels
            return result, None

        await asyncio.sleep(0.3)
        _, previous = await grab(True)
        for _ in range(rounds):
            action = random.choice(("type", "type", "nothing", "status", "wait"))
            if action == "type":
                await client.type_text(random.choice("abcdefgh") * random.randint(1, 4))
            elif action == "status":
                await client.click(*desk.centre("retry"))
            elif action == "wait":
                await asyncio.sleep(0.05)
            await asyncio.sleep(0.03)                          # the app redraws
            result, pixels = await grab(False)
            if pixels is None:
                unchanged += 1
                _, forced = await grab(True)
                wrong_unchanged += int(not numpy.array_equal(forced[..., :3], previous[..., :3]))
                previous = forced
                continue
            frames += 1
            changed = numpy.argwhere((pixels[..., :3] != previous[..., :3]).any(axis=2))
            x, y, w, h = result.dirty
            if len(changed):
                inside = (changed[:, 0] >= y) & (changed[:, 0] < y + h) & (changed[:, 1] >= x) & (changed[:, 1] < x + w)
                outside += int((~inside).sum())
            previous = pixels
    return {"rounds": rounds, "frames": frames, "unchanged": unchanged, "pixels_outside_dirty": outside,
            "unchanged_but_different": wrong_unchanged, "holds": outside == 0 and wrong_unchanged == 0,
            "scope": "Xvfb only; mutter's XWayland is the owner's live check (DESK-L1)"}


NOT_HERE = {
    "1": "Xwayland -enable-ei-portal on GNOME 50.1 (XTest to native windows, echo of our events as seat raw events): "
         "needs the owner's GNOME session and the RemoteDesktop portal consent; not run (DESK-L1)",
    "7": "mutter's IdleMonitor and portal/EI input: needs the owner's GNOME session; not run (DESK-L1)",
    "8": "persist_mode = 2 restore tokens of xdg-desktop-portal-gnome: needs the owner's session; not run (DESK-L1)",
}


async def run_all(helper: Path, rig: Path) -> dict:
    results = {"2": await check_autorepeat(helper, rig), "3": await check_idempotent_release(helper, rig),
               "4": await check_doubled_gap(helper), "5": await check_settle(helper), "6": await check_damage(helper)}
    results.update({key: {"not_run": reason} for key, reason in NOT_HERE.items()})
    return dict(sorted(results.items()))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path)
    options = parser.parse_args(argv)
    from desktop_bench_display import missing

    reasons = missing()
    helper, rig, why = build()
    if reasons or helper is None:
        print(json.dumps({"skipped": reasons + ([why] if why else [])}))
        return 0
    results = asyncio.run(run_all(helper, rig))
    out = options.out or RESULTS / f"{datetime.now():%Y-%m-%d_%H%M%S}_xvfb_deskd_checks.jsonl"
    if out.exists():
        raise SystemExit(f"{out} exists: raw runs are never overwritten")
    out.parent.mkdir(parents=True, exist_ok=True)
    commit = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True,
                            text=True).stdout.strip()
    out.write_text(json.dumps({"type": "checks", "bench": "desk-00 deskd §7", "date": datetime.now().isoformat(
        timespec="seconds"), "commit": commit, "load": [round(v, 2) for v in os.getloadavg()],
        "display": "Xvfb 1920x1080 (private, own D-Bus)", "results": results}, ensure_ascii=False) + "\n",
        encoding="utf-8")
    print(json.dumps({"out": str(out), **{k: v.get("holds", v.get("not_run", v)) for k, v in results.items()}},
                     indent=1, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
