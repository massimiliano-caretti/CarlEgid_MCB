"""
Trial perf-1c-next-cut (TODO_LIST PERF-1c): memory.next_cut_with_request off against on, paired, on the owner's real
local model. Built off in G:001.0771: on the offline harness (bench/latency/summary_calls.py, a scripted instant model)
it cut the summary model calls 51 -> 40 but changed what some turns see; it may be switched on only after a paired run
with a real model shows the same answers. This is that run; it never changes a setting.

  chats     scripts/trials/next_cut_chats.py: 4 long chats x 28 turns (facts planted in turns 1, 2 and 9, asked back 7
            times from turn 14 on, graded by fixed patterns: no judge), the same text in both arms
  arms      the same staging copy settings but the switch: two copies (trials-<date>-perf1c-off / -on, port 8783, an
            empty data folder each), in the order OFF (chats 1-2), ON (chats 1-4), OFF (chats 3-4): each chat runs in
            both arms, half of them OFF first and half ON first; one copy at a time
  model     --model (the runner gives its --editor-model, qwen3.5:4b: the live default model and the summary model),
            a custom profile with temperature 0 and seed 4242, the turn's seed 4242, thinking off, freeze_memory (no
            learning side calls); summaries as shipped (memory.summary_model, its own sampling: not seeded by the
            engine)
  window    CarlEgid's own for the turn's fixed prompt: ollama.num_ctx 12,288 the floor, raised by the planner to fit
            the system prompt, the tools and the reply (16-32k), no adaptive context and NO growth before compaction
            (performance.grow_before_compaction=false: on, the history grows to 64k first and 28 turns never reach a
            summary: 0 calls in both arms on 2026-12-23)
  gates     no model needed: next_cut_budget.preflight proves with the engine's own planner and context builder that
            every chat leaves the window before its first recall question (turn 14) for any fixed prompt of 1-16k
            tokens (printed by --dry-run and --preflight, checked before the run); then, after each copy's warm-up,
            next_cut_budget.live_gate does it again with the window and the fixed prompt that copy really sent (read
            by the proxy). A gate that fails stops the trial at once: not_measured, no chat run in vain
  counts    a loopback counting proxy in front of Ollama (count_proxy.py, a port the system picks): per chat and arm
            the summary calls, all model calls, the prompt tokens really read and the tokens written; per turn the
            wall time (send -> done) and the answer; after each turn the trial waits until no model request ran for
            3 s (the summary update after the turn finished) before the next one
  pause     before every turn it waits while the owner chats on CarlEgid or pauses the trials (pause.py); a turn
            after a wait is kept out of the time figures. Checkpoint after every chat (--checkpoint): --resume
            goes on from it (a chat cut half way runs again from its start)

DECISION RULE (fixed before any run): with at least 2 chats complete in both arms and at least one summary call in the
OFF arm (else trial_rule's baseline gate: "not measured", the status not_measured), the LAB-2c rule (trial_rule.py)
with
  no loss  = recall accuracy ON >= OFF (graded answers to the 7 recall questions of each paired chat) AND failed
             turns ON <= OFF
  gain     = summary model calls ON < OFF
"adopt" there means: switching memory.next_cut_with_request on is RECOMMENDED to the owner (the owner decides;
nothing is written to any setting); anything else means: keep it OFF. Exact-match rate, prompt tokens and times are
reported, not decided on.

    python scripts/trials/trial_next_cut.py --dry-run [--model M]          the plan, the estimate, the preflight
    python scripts/trials/trial_next_cut.py --preflight                    the summary threshold check only, no model
    python scripts/trials/trial_next_cut.py --model M --out DIR --checkpoint FILE --facts FILE [--date D]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import next_cut_budget as budget  # noqa: E402
import next_cut_chats as chats  # noqa: E402
import trial_common as common  # noqa: E402
import trial_rule  # noqa: E402

TRIAL = "perf-1c-next-cut"
SWITCH = "memory.next_cut_with_request"
ARMS = ("off", "on")
SEED = 4242
PROFILE = {"id": "trial-greedy", "label": "Trial greedy (perf-1c)", "description": "temperature 0, fixed seed",
           "options": {"temperature": 0, "seed": SEED}}
NUM_CTX = budget.FLOOR_CTX       # the floor of the window (the planner raises it to fit the fixed prompt)
BASE_SETS = ("features.disabled=[channels, automations, desktop, cameras, home, browser, backends]",
             "ollama.adaptive_context=false", f"ollama.num_ctx={NUM_CTX}", "performance.grow_before_compaction=false")
QUIET_S = 3.0                    # no model request for this long after a turn: its summary update is over
DRAIN_MAX_S = 240.0
TURN_TIMEOUT_S = 300.0
PAUSE_POLL_S = 15.0
MIN_PAIRS = 2
BUDGET_MIN = 70.0                # stop starting chats past this much active time (the runner's cap is 75)
# the estimate (qwen3.5:4b on the 8 GB card): a staging start, the model's first load, a turn with its summary drain
# (2026-12-23 with the short notes and no summary: 49 min for 224 turns, a turn median 8.9 s p90 13.4 s; the early
# notes are now 2.7 x longer and every cut re-reads the window and makes summary calls)
STAGING_START_S, WARMUP_S, TURN_S = 90.0, 40.0, 15.0
RULE = ("ON recommended only if, over the chats complete in both arms (at least 2) with at least one summary call "
        "OFF: recall accuracy ON >= OFF and failed turns ON <= OFF (no loss), and summary model calls ON < OFF "
        "(gain); otherwise keep OFF; no summary call OFF: not measured. The trial never changes a setting.")


class NotMeasured(RuntimeError):
    """A gate found that the run cannot compare (next_cut_budget): stop at once, status not_measured."""


# --------------------------------------------------------------------------- #
# The plan (pure)
# --------------------------------------------------------------------------- #

def blocks(ids: list[str]) -> list[tuple[str, list[str]]]:
    """OFF (first half), ON (all, first half first), OFF (second half): every chat in both arms, balanced order."""
    half = (len(ids) + 1) // 2
    first, second = ids[:half], ids[half:]
    return [(arm, items) for arm, items in (("off", first), ("on", first + second), ("off", second)) if items]


def estimate(ids: list[str] | None = None, turns: int = chats.TURNS) -> dict:
    ids = ids if ids is not None else [chat.id for chat in chats.CHATS]
    starts = len(blocks(ids))
    turns_total = len(ids) * len(ARMS) * turns
    seconds = starts * (STAGING_START_S + WARMUP_S) + turns_total * TURN_S
    return {"staging_starts": starts, "turns": turns_total, "seconds": seconds, "minutes": round(seconds / 60)}


def plan_text(model: str, budget_min: float = BUDGET_MIN) -> str:
    ids = [chat.id for chat in chats.CHATS]
    found = estimate(ids)
    order = "; ".join(f"{arm.upper()} {', '.join(items)}" for arm, items in blocks(ids))
    lines = [f"{TRIAL}: {SWITCH} off vs on, paired, model {model}",
             f"  chats: {len(ids)} x {chats.TURNS} turns (planted facts in turns {chats.PLANT_TURNS} and "
             f"{chats.UPDATE_TURN}; {len(chats.RECALL)} recall questions each from turn {min(chats.RECALL)}: "
             f"{chats.recall_checks()} graded answers per arm)",
             f"  order: {order} (one staging copy at a time, port 8783, empty data folder)",
             f"  settings, both arms: {', '.join(BASE_SETS)}; profile temperature 0, seed {SEED}; thinking off; "
             "freeze_memory; ollama.base_url = the counting proxy (loopback, a port the system picks)",
             f"  preflight (no model): {preflight_line()}",
             f"  estimate: {found['staging_starts']} staging starts, {found['turns']} turns at ~{TURN_S:g} s with "
             f"their summary drain -> about {found['minutes']} min (it stops starting chats past {budget_min:g} min "
             "of active time; paused time is not counted)",
             f"  rule: {RULE}"]
    return "\n".join(lines)


def preflight_line() -> str:
    ok, text = budget.preflight()
    return ("ok: " if ok else "FAILED: ") + text


def arm_sets(arm: str, model: str, proxy_url: str) -> list[str]:
    return [*BASE_SETS, f"ollama.default_model={model}", f"ollama.base_url={proxy_url}",
            f"{SWITCH}={'true' if arm == 'on' else 'false'}"]


# --------------------------------------------------------------------------- #
# The comparison and the decision (pure)
# --------------------------------------------------------------------------- #

def percentile(values: list[float], share: float) -> float | None:
    """The nearest-rank percentile (share 0.9 = p90); None for no values."""
    ordered = sorted(values)
    if not ordered:
        return None
    return ordered[min(len(ordered), max(1, math.ceil(share * len(ordered)))) - 1]


def complete(record: dict | None) -> bool:
    return bool(record) and len(record.get("turns") or []) == chats.TURNS


def pairs(records: dict) -> list[str]:
    return [chat.id for chat in chats.CHATS if all(complete(records.get(f"{arm}/{chat.id}")) for arm in ARMS)]


def arm_stats(records: dict, arm: str, ids: list[str]) -> dict:
    rows = [records[f"{arm}/{cid}"] for cid in ids]
    turns = [turn for row in rows for turn in row["turns"]]
    timed = [turn["seconds"] for turn in turns if not turn.get("error") and not turn.get("paused_s")]
    recall = [turn for turn in turns if turn["kind"] == "recall"]
    calls = {key: sum(row["calls"].get(key, 0) for row in rows)
             for key in ("summary", "model", "embed", "prompt_tokens", "summary_prompt_tokens", "output_tokens",
                         "cancelled")}
    median = percentile(timed, 0.5)
    p90 = percentile(timed, 0.9)
    return {"chats": len(rows), "turns": len(turns), "failed_turns": sum(1 for turn in turns if turn.get("error")),
            "recall_right": sum(1 for turn in recall if turn.get("right")), "recall_asked": len(recall),
            **{f"{key}_calls" if key in ("summary", "model", "embed") else key: value for key, value in calls.items()},
            "turn_s_median": round(median, 2) if median is not None else None,
            "turn_s_p90": round(p90, 2) if p90 is not None else None, "timed_turns": len(timed),
            "drain_s": round(sum(turn.get("drain_s") or 0 for turn in turns), 1)}


def compare(records: dict) -> dict:
    ids = pairs(records)
    found = {"pairs": ids, "arms": {arm: arm_stats(records, arm, ids) for arm in ARMS}}
    same = same_recall = recall_n = 0
    differences = []
    total = 0
    for cid in ids:
        off, on = (records[f"{arm}/{cid}"]["turns"] for arm in ARMS)
        for before, after in zip(off, on):
            total += 1
            equal = chats.normalized(before["answer"]) == chats.normalized(after["answer"])
            same += equal
            if before["kind"] == "recall":
                recall_n += 1
                same_recall += equal
            if not equal:
                differences.append({"chat": cid, "turn": before["turn"], "kind": before["kind"],
                                    "off": before["answer"][:300], "on": after["answer"][:300],
                                    "off_right": before.get("right"), "on_right": after.get("right")})
    found["exact_match"] = round(same / total, 3) if total else None
    found["exact_match_recall"] = round(same_recall / recall_n, 3) if recall_n else None
    found["differences"] = differences
    found["recall_losses"] = sum(1 for d in differences if d["off_right"] and d["on_right"] is False)
    found["recall_rescues"] = sum(1 for d in differences if d["on_right"] and d["off_right"] is False)
    return found


def decide(comparison: dict) -> dict:
    """{kind, reason, recommendation} by RULE (trial_rule decides; 'adopt' = ON recommended to the owner)."""
    off, on = comparison["arms"]["off"], comparison["arms"]["on"]
    gap = ""
    if len(comparison["pairs"]) < MIN_PAIRS:
        no_loss = gain = None
        figure = f"only {len(comparison['pairs'])} chat(s) complete in both arms (at least {MIN_PAIRS} needed)"
    elif not off["summary_calls"]:
        no_loss = gain = None
        gap = trial_rule.baseline_gap("summary calls", 0, off["model_calls"])
        figure = "no summary call in the OFF arm: the window never moved, the trigger did not happen"
    else:
        no_loss = on["recall_right"] >= off["recall_right"] and on["failed_turns"] <= off["failed_turns"]
        gain = on["summary_calls"] < off["summary_calls"]
        figure = (f"recall ON {on['recall_right']}/{on['recall_asked']} vs OFF {off['recall_right']}/"
                  f"{off['recall_asked']}, failed turns ON {on['failed_turns']} vs OFF {off['failed_turns']}, "
                  f"summary calls ON {on['summary_calls']} vs OFF {off['summary_calls']} (model calls "
                  f"{on['model_calls']} vs {off['model_calls']}, prompt tokens {on['prompt_tokens']} vs "
                  f"{off['prompt_tokens']}), exact match {comparison['exact_match']}")
    kind, reason = trial_rule.decide(no_loss=no_loss, gain=gain, figure=figure, baseline=gap)
    recommended = kind == trial_rule.ADOPT
    return {"kind": kind, "reason": reason, "recommended": recommended,
            "recommendation": (f"switch {SWITCH} ON (recommended; the owner decides, nothing was changed)"
                               if recommended else f"keep {SWITCH} OFF")}


def report_text(model: str, comparison: dict, decision: dict) -> str:
    lines = [f"{TRIAL} ({SWITCH}), model {model}: {decision['recommendation']}", f"  {decision['reason']}",
             f"  rule (fixed in advance): {RULE}", f"  paired chats: {', '.join(comparison['pairs']) or 'none'}"]
    for arm in ARMS:
        stats = comparison["arms"][arm]
        lines.append(f"  {arm.upper():<3} summary calls {stats['summary_calls']}, model calls {stats['model_calls']}, "
                     f"prompt tokens read {stats['prompt_tokens']} (summaries {stats['summary_prompt_tokens']}), "
                     f"written {stats['output_tokens']}; recall {stats['recall_right']}/{stats['recall_asked']}; "
                     f"failed turns {stats['failed_turns']}; turn s median {stats['turn_s_median']} p90 "
                     f"{stats['turn_s_p90']} ({stats['timed_turns']} timed)")
    lines.append(f"  exact match of the answers: {comparison['exact_match']} (recall turns "
                 f"{comparison['exact_match_recall']}); recall losses ON {comparison['recall_losses']}, rescues ON "
                 f"{comparison['recall_rescues']}")
    for diff in comparison["differences"]:
        if diff["kind"] == "recall":
            lines.append(f"    {diff['chat']} turn {diff['turn']}: OFF {'right' if diff['off_right'] else 'wrong'} "
                         f"{diff['off'][:80]!r} / ON {'right' if diff['on_right'] else 'wrong'} {diff['on'][:80]!r}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# The checkpoint
# --------------------------------------------------------------------------- #

def load_or_start(path: Path, model: str) -> tuple[dict, bool]:
    """(the state, resumed). The runner removes the file for a fresh run; present, its finished chats are kept."""
    if path.is_file():
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(state, dict) and isinstance(state.get("records"), dict):
                return state, True
        except (OSError, ValueError):
            pass
    state = {"trial": TRIAL, "model": model, "seed": SEED, "started": time.strftime("%Y-%m-%dT%H:%M:%S"),
             "records": {}}
    save(path, state)
    return state, False


def save(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(state, indent=1, default=str), encoding="utf-8")
    os.replace(temporary, path)


# --------------------------------------------------------------------------- #
# The live part
# --------------------------------------------------------------------------- #

def wait_if_paused(busy=None, sleep=time.sleep, log=print) -> float:
    """Before a turn: wait while the owner chats on CarlEgid or pauses the trials. Seconds waited."""
    if busy is None:
        from supervise import gpu_busy_reason as busy
    waited, said = 0.0, ""
    while True:
        try:
            reason = busy()
        except Exception:                                  # noqa: BLE001 - a failing check never blocks the run
            reason = ""
        if not reason:
            return waited
        if reason != said:
            log(f"waiting: {reason}")
            said = reason
        sleep(PAUSE_POLL_S)
        waited += PAUSE_POLL_S


def one_turn(client, conversation: str, model: str, message: str, profile: str, clock=time.monotonic) -> dict:
    body = {"conversation_id": conversation, "message": message, "model": model, "effort": "normal", "think": False,
            "freeze_memory": True, "seed": SEED, "profile": profile}
    found = {"streamed": "", "error": ""}
    started = clock()
    try:
        for event in client.stream_chat(body):
            kind = str(event.get("type") or "")
            if kind == "token":
                found["streamed"] += str(event.get("text") or "")
            elif kind == "permission_request" and event.get("request_id"):
                client.resolve_permission(str(event["request_id"]), "allow_once")    # a staging copy's sandbox
            elif kind == "error":
                found["error"] = str(event.get("text") or event.get("message") or event)[:300]
            elif kind == "done":
                break
            if clock() - started > TURN_TIMEOUT_S:
                client.stop(conversation)
                found["error"] = f"no answer within {TURN_TIMEOUT_S:g} s"
                break
    except Exception as exc:                               # noqa: BLE001 - recorded as a failed turn
        found["error"] = f"{type(exc).__name__}: {exc}"[:300]
    found["seconds"] = round(clock() - started, 2)
    return found


def saved_answer(client, conversation: str, streamed: str) -> str:
    try:
        messages = (client.get_conversation(conversation) or {}).get("messages") or []
    except Exception:                                      # noqa: BLE001 - the streamed text then
        return streamed
    answers = [m for m in messages if m.get("role") == "assistant"]
    return str(answers[-1].get("content") or "") if answers else streamed


def run_chat(client, chat: chats.Chat, model: str, profile: str, proxy, busy=None, log=print) -> dict:
    conversation = str((client.create_conversation(model) or {}).get("id") or "")
    if not conversation:
        raise RuntimeError("the staging engine made no chat")
    before = proxy.snapshot()
    started = time.monotonic()
    turns = []
    for step in chats.script(chat):
        paused = wait_if_paused(busy, log=log)
        found = one_turn(client, conversation, model, step["message"], profile)
        drain = proxy.wait_quiet(QUIET_S, DRAIN_MAX_S)
        answer = saved_answer(client, conversation, found["streamed"])
        row = {"turn": step["turn"], "kind": step["kind"], "seconds": found["seconds"], "drain_s": drain,
               "paused_s": paused, "error": found["error"], "answer": answer}
        if step["kind"] == "recall":
            row["facts"] = list(step["facts"])
            row["right"] = not found["error"] and chats.grade(chat, step["facts"], answer)
        turns.append(row)
        log(f"  {chat.id} turn {step['turn']:>2} {step['kind']:<6} {found['seconds']:>6.1f} s"
            + (f"  {'right' if row['right'] else 'WRONG'}" if "right" in row else "")
            + (f"  error: {found['error']}" if found["error"] else ""))
    return {"conversation": conversation, "turns": turns, "wall_s": round(time.monotonic() - started, 1),
            "calls": proxy.delta(proxy.snapshot(), before)}


def warm_up(client, model: str, profile: str, proxy) -> dict:
    """The model loaded once before a block's measured chats (outside the counts); the window and the fixed prompt of
    its turn as the proxy saw them ({} when none was seen)."""
    mark = proxy.mark()
    conversation = str((client.create_conversation(model) or {}).get("id") or "")
    one_turn(client, conversation, model, "Rispondi solo: pronto.", profile)
    proxy.wait_quiet(QUIET_S, DRAIN_MAX_S)
    return budget.turn_shape(proxy.since(mark))


def check_window(shape: dict, model: str, arm: str, log=print) -> None:
    """The live gate (next_cut_budget.live_gate) on the warm-up's window: NotMeasured when the chats cannot cross it."""
    if not shape:
        raise NotMeasured(f"the {arm} copy's warm-up sent no model request the proxy could read: its window is unknown")
    ok, text = budget.live_gate(shape["fixed_tokens"], shape["num_ctx"], model)
    log(f"{arm.upper()} window gate: {'ok' if ok else 'FAILED'}: {text}")
    if not ok:
        raise NotMeasured(text)


def run(args, state: dict, checkpoint: Path, log=print, busy=None) -> None:
    """The blocks in order, each chat not yet complete in the checkpoint; busy: the pause check (supervise's)."""
    from count_proxy import CountingProxy
    from trial_staging import StagingCopy

    proxy = CountingProxy(args.ollama, inspect=budget.request_shape)
    proxy.start()
    copy = None
    started, budget_s = time.monotonic(), args.budget_min * 60
    paused_total = 0.0
    by_id = {chat.id: chat for chat in chats.CHATS}

    def no_time() -> bool:
        active = time.monotonic() - started - paused_total
        if active + chats.TURNS * TURN_S <= budget_s:
            return False
        log(f"{active / 60:.0f} min of active time: no new chat (budget {args.budget_min:g} min)")
        return True

    try:
        for arm, ids in blocks(list(by_id)):
            todo = [cid for cid in ids if not complete(state["records"].get(f"{arm}/{cid}"))]
            if not todo:
                continue
            if no_time():
                return
            copy = StagingCopy(f"trials-{args.date}-perf1c-{arm}", arm_sets(arm, args.model, proxy.url),
                               args.out / f"{TRIAL}.staging.log")
            problem = copy.start()
            if problem:
                raise RuntimeError(f"the {arm} copy did not start: {problem}")
            common.check_engine(copy.url)
            os.environ.update(copy.env)                    # the copy's authority and configuration for the client
            client = common.client(copy.url)
            profile = str((client.post("/api/profiles", PROFILE) or {}).get("id") or PROFILE["id"])
            log(f"{arm.upper()} copy on {copy.url}: chats {', '.join(todo)}")
            paused_total += wait_if_paused(busy, log=log)
            check_window(warm_up(client, args.model, profile, proxy), args.model, arm, log)
            for cid in todo:
                if no_time():
                    return
                record = run_chat(client, by_id[cid], args.model, profile, proxy, busy=busy, log=log)
                paused_total += sum(turn["paused_s"] for turn in record["turns"])
                state["records"][f"{arm}/{cid}"] = {"arm": arm, "chat": cid, **record}
                save(checkpoint, state)
            copy.stop()
            copy = None
    finally:
        if copy is not None:
            copy.stop()
        proxy.stop()


def finish(args, state: dict, error: str, gate: str = "") -> tuple[str, dict, str]:
    """(status, numbers, text). gate: why a gate stopped the run (next_cut_budget): not_measured whatever was run."""
    comparison = compare(state["records"])
    decision = decide(comparison)
    if gate:
        kind, reason = trial_rule.decide(baseline=f"the chats cannot trigger a summary: {gate}")
        decision = {**decision, "kind": kind, "reason": reason, "recommended": False,
                    "recommendation": f"keep {SWITCH} OFF (not measured)"}
    text = report_text(args.model, comparison, decision)
    if error:
        text += f"\n  stopped early: {error}"
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "report.json").write_text(json.dumps({"rule": RULE, "model": args.model, "decision": decision,
                                                      "comparison": comparison, "records": state["records"]},
                                                     indent=1, default=str), encoding="utf-8")
    (args.out / "report.txt").write_text(text + "\n", encoding="utf-8")
    off, on = comparison["arms"]["off"], comparison["arms"]["on"]
    numbers = {"pairs": len(comparison["pairs"]), "recommended_on": decision["recommended"],
               "rule_kind": decision["kind"], "exact_match": comparison["exact_match"],
               **{f"{key}_{arm}": stats[key] for arm, stats in (("off", off), ("on", on))
                  for key in ("summary_calls", "model_calls", "prompt_tokens", "recall_right", "recall_asked",
                              "failed_turns", "turn_s_median", "turn_s_p90")}}
    if gate or (len(comparison["pairs"]) >= MIN_PAIRS and decision["kind"] == trial_rule.NOT_MEASURED):
        status = "not_measured"                            # ran, compared nothing: never a pass (trial_summary)
    else:
        status = "passed" if len(comparison["pairs"]) >= MIN_PAIRS else "failed"
    return status, numbers, text


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip())
    parser.add_argument("--dry-run", action="store_true", help="print the plan and the estimate; no model, no engine")
    parser.add_argument("--preflight", action="store_true",
                        help="only the summary threshold check (CarlEgid's planner and context builder; no model)")
    parser.add_argument("--model", default="qwen3.5:4b", help="the chats' model (the runner's --editor-model)")
    parser.add_argument("--out", type=Path, default=common.ROOT / "data" / "trials" / f"{date.today()}-{TRIAL}")
    parser.add_argument("--checkpoint", type=Path, default=None, help="default: OUT.checkpoint.json")
    parser.add_argument("--facts", type=Path, default=None, help="the JSON the runner reads back")
    parser.add_argument("--date", default=date.today().isoformat(), help="names the staging copies")
    parser.add_argument("--ollama", default="http://127.0.0.1:11434", help="the real Ollama behind the proxy")
    parser.add_argument("--budget-min", type=float, default=BUDGET_MIN,
                        help="no new chat past this much active time (paused time not counted)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.dry_run:
        print(plan_text(args.model, args.budget_min))
        return 0
    if args.preflight:
        ok, text = budget.preflight()
        print(("ok: " if ok else "FAILED: ") + text)
        return 0 if ok else 1
    common.finish_on_sigterm()
    checkpoint = args.checkpoint or args.out.with_name(args.out.name + ".checkpoint.json")
    facts = args.facts or args.out.with_name(args.out.name + ".facts.json")
    state, resumed = load_or_start(checkpoint, args.model)
    print(plan_text(args.model, args.budget_min), flush=True)
    if resumed:
        print(f"resuming: {len(state['records'])} chat run(s) kept from {checkpoint.name}", flush=True)
    error = gate = ""
    try:
        ok, text = budget.preflight()
        if not ok:
            raise NotMeasured(text)
        run(args, state, checkpoint, log=lambda line: print(line, flush=True))
    except NotMeasured as exc:
        gate = str(exc)
    except KeyboardInterrupt:
        error = "stopped (cap, pause --free-gpu or Ctrl+C): decided on the chats complete in both arms"
    except Exception as exc:                               # noqa: BLE001 - the trial records any failure
        error = f"{type(exc).__name__}: {exc}"
    finally:
        status, numbers, text = finish(args, state, error, gate)
        common.write_facts(facts, status, numbers, text)
    print(text, flush=True)
    return 0 if status == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
