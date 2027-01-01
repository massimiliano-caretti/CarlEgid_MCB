"""
One end-to-end path per area (TODO_LIST L5.1; plans eval/plans/l5-area-paths.yaml = AREAS v1, l5-area-paths-v2.yaml =
every area on the three profiles): a scripted request -> CarlEgid's own tool path -> a CHECKED result (a number
computed, a file produced and parsed, a task really scheduled), through the chat API of the running engine; each path
run `--runs` times; success rate per area with its Wilson interval; every failure classified.

Before any run the engine is asked which profile and features run (GET /api/features) and what its doctor finds
(GET /api/system/doctor): an area whose feature the profile leaves out is "not in profile" (never run), an area whose
dependency check fails is "dependency missing" (never run). The three profiles are three engine starts
(features.profile: minimal | coding | full); the run records the profile it found.

A failure is one of: no tool called / the expected tool not called / a tool error / a wrong result / a timeout. A
path's check is deterministic: the answer's numbers, the file it wrote (its header parsed), the task the engine holds,
never the model's words about itself. What a path creates outside its own folder (a scheduled task) is removed after.

It writes chats, files and scheduled tasks, so it runs on a STAGING engine (it refuses the live one unless
--allow-live), waits while someone chats on the live CarlEgid and reruns a path a live chat overlapped, never counting
it (scripts/bench/live_chat_guard.py). Ctrl+C / SIGTERM records the runs done so far as <run>-partial; --dry-run reads
the profile and the doctor and lists the paths, sending nothing. Before any model runs, the engine is asked once
whether it accepts the paths' folder as a chat's code folder: it opens no hidden folder, so a TMPDIR under
~/.something stops the bench there (exit code 2), not after a model run.

A run is one round of every area, interleaved. `--budget-min` starts no round when the mean round so far (the time
waiting for live chats left out) would not end inside the budget. A run with fewer rounds than the plan's n is a
PILOT: its id ends in "-pilot" and its summary says `complete: false`, so it is never read as the plan's result.

    CARLEGID_ENGINE=https://127.0.0.1:8783 CARLEGID_AUTHORITY=<staging>/data/tls/authority/authority.pem \
        python bench/latency/area_paths.py --model qwen3.5:4b --runs 20 [--areas computation,documents] [--plan v1]
        [--budget-min 45]
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Callable

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from bench.latency.whole_request_bench import ENGINE, VERIFY, _chat, messages, model_digest  # noqa: E402
from live_chat_guard import NoGuard, bench_guard, live_chats, live_engine_problem, stop_on_sigterm  # noqa: E402  (scripts/bench)

PLANS = {"v1": "l5-area-paths", "v2": "l5-area-paths-v2"}
NUMBER = re.compile(r"-?\d+(?:[.,]\d+)?")
PATH = re.compile(r"(/[^\s'\"`<>()\[\]]+\.(?:png|svg|wav|mp3|ogg|flac))", re.IGNORECASE)
BASE_NEEDS = ("engine", "ollama", "models")          # doctor checks every path needs


@dataclass
class Run:
    """What a path's check may read: its folder, the tool messages and calls of the turn, the engine."""
    folder: Path
    tool_texts: list[str] = field(default_factory=list)
    tool_names: list[str] = field(default_factory=list)
    files: list[Path] = field(default_factory=list)          # the files the engine attached to the turn's messages
    client: httpx.Client | None = None
    created_tasks: list[dict] = field(default_factory=list)   # scheduled tasks the turn added
    day: date = field(default_factory=date.today)                # the day the request was sent (its "tra 3 giorni")


Check = Callable[[str, Run], bool]


@dataclass(frozen=True)
class Area:
    request: str
    check: Check
    feature: str = "core"                              # engine/core/features.py: the profile must run it
    tool: str = ""                                     # the tool the path must use ("" = any)
    needs: tuple[str, ...] = ()                        # doctor check ids that must not fail, besides BASE_NEEDS


def _numbers(text: str) -> list[float]:
    return [float(item.replace(",", ".")) for item in NUMBER.findall(text or "")]


def _has(value: float, tolerance: float = 0.01) -> Check:
    return lambda answer, run: any(abs(number - value) <= tolerance for number in _numbers(answer))


def _file(name: str, check: Callable[[str], bool]) -> Check:
    def found(answer: str, run: Run) -> bool:
        hits = list(run.folder.rglob(name))
        return bool(hits) and check(hits[0].read_text(encoding="utf-8", errors="replace"))
    return found


def _produced(suffixes: tuple[str, ...], header: Callable[[bytes], bool]) -> Check:
    """A file of that kind written by the turn (attached to its messages, named in a tool result or the answer without a
    space in its path, or in the folder), its header valid."""
    def found(answer: str, run: Run) -> bool:
        named = [Path(p) for text in (*run.tool_texts, answer) for p in PATH.findall(text or "")]
        local = [p for suffix in suffixes for p in run.folder.rglob(f"*{suffix}")]
        for path in (*run.files, *named, *local):
            if path.suffix.lower() in suffixes and path.is_file():
                with path.open("rb") as handle:
                    if header(handle.read(16)):
                        return True
        return False
    return found


def _task_with(*words: str, days: int | None = None, clock: str = "") -> Check:
    """A task the turn added that holds the words and, with `days` / `clock`, is due that many days from the run at
    that time: by the model's schedule_task or by CarlEgid from the request itself (asked_callback.py, the owner's
    design) -- L5 2026-11-11: "tra 3 giorni alle 9:00" was scheduled for that day and counted by the words alone."""
    def due(task: dict, today: date) -> bool:
        at = str((task.get("schedule") or {}).get("at") or "")
        return days is None or at.startswith(f"{(today + timedelta(days=days)).isoformat()}T{clock}")
    return lambda answer, run: any(all(word in json.dumps(task, ensure_ascii=False).lower() for word in words)
                                   and due(task, run.day) for task in run.created_tasks)


def _png(head: bytes) -> bool:
    return head.startswith(b"\x89PNG\r\n\x1a\n")


def _audio(head: bytes) -> bool:
    return head[:4] == b"RIFF" and head[8:12] == b"WAVE" or head[:3] == b"ID3" or head[:4] in (b"OggS", b"fLaC") \
        or head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2")


AREAS: dict[str, Area] = {
    # v1
    "computation": Area("calcola la media di 3, 5, 7, 11 e 13 con lo strumento di calcolo", _has(7.8)),
    "statistics": Area("deviazione standard campionaria di 2, 4, 4, 4, 5, 5, 7, 9", _has(2.138, 0.005)),
    "coding": Area("scrivi nella cartella del progetto un file fib.py con una funzione fib(n) e il valore fib(20) "
                   "stampato quando lo esegui", _file("fib.py", lambda text: "def fib" in text), feature="coding"),
    "documents": Area("crea nella cartella del progetto un file note.md con un titolo 'Spesa' e tre voci: latte, pane, "
                      "uova", _file("note.md", lambda text: all(item in text.lower() for item in ("latte", "pane", "uova")))),
    "units": Area("quanti chilometri sono 26,2 miglia? usa la conversione esatta", _has(42.165, 0.01)),
    "dates": Area("quanti giorni ci sono tra il 1 marzo 2024 e il 1 marzo 2025?", _has(365, 0)),
    # v2: the other areas of the launch plan
    "research": Area("cerca sul web in che anno è morto Galileo Galilei e dimmi solo l'anno", _has(1642, 0),
                     tool="web_search"),
    "voice": Area("trasforma in un file audio parlato la frase: buongiorno, questo è un test", _produced(
        (".wav", ".mp3", ".ogg", ".flac"), _audio), feature="voice", tool="text_to_audio"),
    "media": Area("disegna un'immagine SVG con un cerchio rosso su sfondo bianco (con la sua PNG)",
                  _produced((".png",), _png), feature="media", tool="create_svg"),
    "automations": Area("ricordami tra 3 giorni alle 9:00 di comprare il pane",
                        _task_with("pane", days=3, clock="09:00"), feature="automations"),
    "agents": Area("qual è la massa molare del glucosio C6H12O6 in g/mol? calcolala con lo strumento di chimica",
                   _has(180.156, 0.05), feature="agents", tool="chem_molar_mass"),
}
V1 = ("computation", "statistics", "coding", "documents", "units", "dates")


# --------------------------------------------------------------------------- #
# Before the runs: the profile and the doctor
# --------------------------------------------------------------------------- #

def gate(features: dict, doctor: dict, names: list[str]) -> dict[str, str]:
    """{area: why it is not run} for the areas the engine's profile or its doctor rules out (pure: tested)."""
    active = {item["name"] for item in features.get("features", []) if item.get("active")}
    failed = {item.get("id") for item in doctor.get("checks", []) if item.get("status") == "fail"}
    out: dict[str, str] = {}
    for name in names:
        area = AREAS[name]
        if area.feature not in active:
            out[name] = f"not in profile ({features.get('profile', '?')}: no {area.feature})"
        elif lacking := sorted(failed & {*BASE_NEEDS, *area.needs}):
            out[name] = f"dependency missing ({', '.join(lacking)})"
    return out


def classify(ok: bool, area: Area, run: Run, tool_failed: bool) -> str:
    if ok:
        return "ok"
    if not run.tool_names:
        return "no tool called"
    if area.tool and area.tool not in run.tool_names:
        return f"{area.tool} not called"
    return "tool error" if tool_failed else "wrong result"


# --------------------------------------------------------------------------- #
# One path
# --------------------------------------------------------------------------- #

def _tasks(client: httpx.Client) -> list[dict]:
    try:
        return list(client.get(f"{ENGINE}/api/tasks", timeout=30).json() or [])
    except (httpx.HTTPError, ValueError):
        return []


def run_path(client: httpx.Client, name: str, model: str, folder: Path) -> dict:
    from bench.latency.whole_request_bench import send

    area = AREAS[name]
    work = folder / f"{name}-{time.monotonic_ns()}"
    work.mkdir(parents=True)
    chat = _chat(client, work)
    before = {task.get("id") for task in _tasks(client)}
    run = Run(work, client=client)
    try:
        started = time.perf_counter()
        result = send(client, chat, model, area.request)
        stored = messages(client, chat)
        answer = next((item.get("content") or "" for item in reversed(stored)
                       if item.get("role") == "assistant" and item.get("content")), "")
        tools = [item for item in stored if item.get("role") == "tool"]
        run.tool_texts = [str(item.get("content") or "") for item in tools]
        run.tool_names = [str((call.get("function") or call).get("name", "")) for item in stored
                          for call in item.get("tool_calls") or [] if isinstance(call, dict)]
        run.files = [Path(item["path"]) for message in stored for item in message.get("attachments") or []
                     if isinstance(item, dict) and item.get("path")]
        run.created_tasks = [task for task in _tasks(client) if task.get("id") not in before]
        ok = area.check(answer, run) and (not area.tool or area.tool in run.tool_names)
        kind = classify(ok, area, run, any(item.get("tool_ok") is False for item in tools))
        return {"ok": ok, "kind": kind, "seconds": round(time.perf_counter() - started, 1), **result}
    except httpx.TimeoutException:
        return {"ok": False, "kind": "timeout"}
    finally:
        for task in run.created_tasks or [t for t in _tasks(client) if t.get("id") not in before]:
            client.delete(f"{ENGINE}/api/tasks/{task.get('id')}")      # nothing of the run stays scheduled
        client.delete(f"{ENGINE}/api/conversations/{chat}")


def folder_refused(client: httpx.Client, folder: Path) -> str:
    """Why the engine refuses `folder` as a chat's code folder ("" = accepted), asked once before any model runs: the
    engine opens no hidden folder (engine/coding/workspace/project.py), so a TMPDIR under ~/.something fails here."""
    chat = client.post(f"{ENGINE}/api/conversations", json={"temporary": True}).json()["id"]
    try:
        probe = folder / "probe"
        probe.mkdir(exist_ok=True)
        answer = client.patch(f"{ENGINE}/api/conversations/{chat}", json={"code_folder": str(probe)})
        return "" if answer.is_success else f"{answer.status_code} {answer.text[:300]}"
    finally:
        client.delete(f"{ENGINE}/api/conversations/{chat}")


def round_fits(elapsed_s: float, rounds_done: int, budget_s: float) -> bool:
    """Whether one more round (of every area) ends inside the budget, judged by the mean round so far (pure: tested).
    No budget (0) always fits; the first round always runs (there is no mean yet)."""
    if budget_s <= 0 or rounds_done == 0:
        return True
    return elapsed_s + elapsed_s / rounds_done <= budget_s


def run_name(profile: object, model: str, done: int, planned: int, stamp: str, named: str = "") -> str:
    """The ledger id of a run (`named` = --run): one with fewer rounds than its plan's n is a pilot (pure: tested)."""
    name = named or f"{profile}-{model.replace(':', '-')}-{stamp}"
    return name if done >= planned else f"{name}-pilot"


def wilson(successes: int, n: int, z: float = 1.96) -> list[float]:
    if n == 0:
        return [0.0, 1.0]
    p = successes / n
    centre, half = (p + z * z / (2 * n)) / (1 + z * z / n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return [round(centre - half, 3), round(centre + half, 3)]


def main(argv: list[str] | None = None) -> int:
    from engine.maintenance.evaluation import ledger, plans

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--model", required=True)
    parser.add_argument("--runs", type=int, default=0)
    parser.add_argument("--plan", choices=tuple(PLANS), default="v2")
    parser.add_argument("--areas", default="")
    parser.add_argument("--run", default="")
    parser.add_argument("--dry-run", action="store_true", help="read the profile and the doctor, list the paths; "
                                                               "send nothing")
    parser.add_argument("--allow-live", action="store_true", help="run on the live engine (writes into its data)")
    parser.add_argument("--budget-min", type=float, default=0.0, help="start no round past this many minutes")
    args = parser.parse_args(argv)
    if (problem := live_engine_problem(ENGINE)) and not args.allow_live:
        print(problem, file=sys.stderr)
        return 2
    plan = plans.load(PLANS[args.plan])
    planned = int(plan["sample"]["n"])
    runs = args.runs or planned
    names = args.areas.split(",") if args.areas else list(V1 if args.plan == "v1" else AREAS)
    rows: dict[str, list[dict]] = {}
    stop_on_sigterm()
    guard, partial, done, stopped = NoGuard(), "", 0, ""        # the real guard starts after --dry-run
    began = time.monotonic()
    with tempfile.TemporaryDirectory() as folder, httpx.Client(verify=VERIFY, timeout=900) as client:
        features = client.get(f"{ENGINE}/api/features").json()
        skipped = gate(features, client.get(f"{ENGINE}/api/system/doctor", timeout=300).json(), names)
        for name, why in skipped.items():
            print(name, why, flush=True)
        ran = [n for n in names if n not in skipped]
        if args.dry_run:
            print(json.dumps({"engine": ENGINE, "profile": features.get("profile"), "paths": ran, "runs": runs,
                              "requests": len(ran) * runs, "model_digest": model_digest(args.model) or "NOT INSTALLED",
                              "live_chats_now": len(live_chats())}, indent=1))
            return 0
        if ran and (problem := folder_refused(client, Path(folder))):
            print(f"the engine refuses the paths' folder {folder}: {problem} (set TMPDIR to a folder it accepts)",
                  file=sys.stderr)
            return 2
        guard = bench_guard(ENGINE)                # nothing to yield to with --allow-live on the live engine
        try:
            for _ in range(runs):
                if not round_fits(time.monotonic() - began - _paused_s(guard), done, args.budget_min * 60):
                    stopped = f"budget of {args.budget_min:g} min"
                    break
                for name in ran:                       # a path a live chat overlapped is discarded and run again
                    row = guard.measure(lambda: run_path(client, name, args.model, Path(folder)), httpx.HTTPError)
                    rows.setdefault(name, []).append(row)
                    print(name, row, flush=True)
                done += 1
        except KeyboardInterrupt:
            partial, stopped = "-partial", "interrupted"
            print("stopped: recording the runs done so far", flush=True)
        finally:
            guard.close()
    summary = {name: {"n": len(found), "success": sum(row["ok"] for row in found) / len(found),
                      "interval": wilson(sum(row["ok"] for row in found), len(found)),
                      "failures": {kind: sum(1 for row in found if row["kind"] == kind)
                                   for kind in {row["kind"] for row in found} if kind != "ok"}}
               for name, found in rows.items()}
    summary["_profile"] = {"profile": features.get("profile"), "not_run": skipped,
                           "live": guard.summary(), "stopped_early": bool(partial)}
    summary["_run"] = {"runs_planned": planned, "runs_done": done, "complete": done >= planned,
                       "stopped": stopped or None, "minutes": round((time.monotonic() - began) / 60, 1)}
    if rows:
        name = run_name(features.get("profile"), args.model, done, planned, time.strftime("%Y%m%d-%H%M"), args.run)
        ledger.record(PLANS[args.plan], name + partial, {"rows": rows, "summary": summary}, summary,
                      {args.model: model_digest(args.model)})
    print(json.dumps(summary, indent=1))
    return 130 if partial else 0


def _paused_s(guard) -> float:
    """The seconds the guard waited for live chats so far (0 with no live app)."""
    return float((guard.summary() or {}).get("paused_s") or 0.0)


if __name__ == "__main__":
    raise SystemExit(main())
