"""
Trial llamacpp-calibration (scripts/trials/run_all.py, the "if time remains" block): llamacpp.self_calibration live,
in the smallest search that still reaches its own verdict. Its own staging copy serves the Qwen3-1.7B GGUF the
preparation wrote (run_all.make_yarn_gguf) as a local llama-server model on the CPU only (n_gpu_layers 0: every
weight in RAM, so the CPU options decide the speed, as for a MoE's experts in RAM), with the calibration on and a
5-second idle stop, so every few chat turns end in a NATURAL start (the first request after an idle stop): the
calibration never starts a server itself, and neither does this trial.

The smallest search: -tb and -ub are fixed in llamacpp.extra_args (options the user sets are never searched), so only
the generation threads (-t) are searched: llama.cpp's default as the incumbent, then this CPU's candidates (physical
cores, 3/4 and 1/2 of them: 3 on this computer). Each start gets REQUESTS_PER_START chat turns (the search's own
MIN_SAMPLES solo samples of at least 32 generated tokens); a first sample under 70 % of the incumbent rejects a
candidate at once. So at most 1 + 3 + 1 natural starts (the last one finds the queue empty and settles), instead of
the 24-start budget of three stages. The search's own rules decide, nothing is re-judged here.

Pre-registered: adopt when the search settled AND adopted a candidate (its median generation tokens/s >= 5 % above the
incumbent's, search.GAIN); keep_off when it settled on llama.cpp's default threads (no candidate 5 % faster);
not_measured when it did not settle within the trial's time or no sample was taken (a busy CPU: the trial runs after
the CPU lane, alone). Reduced: one stage of three, a dense 1.7B model on the CPU instead of a MoE with experts in RAM,
no args_ab.py run of the settled options: an indication, never a claim.
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trial_common as common  # noqa: E402
import trial_rule  # noqa: E402
import verdicts as vd  # noqa: E402

TRIAL = "llamacpp-calibration"
SWITCH = "llamacpp.self_calibration"
ALIAS = "qwen3-cal"
FILE = "llamacpp_calibration.json"               # engine/llm/backends/llamacpp/calibration/store.py FILE_NAME
REQUESTS_PER_START = 3                           # search.MIN_SAMPLES
MAX_STARTS = 6                                   # 1 baseline + 3 candidates + the settling start, + 1 spare
IDLE_TIMEOUT_S = 5                               # the backend's watch looks every 5 s: stopped within about 10 s
STOP_WAIT_S = IDLE_TIMEOUT_S + 8
TOPICS = ("il pane", "le biciclette", "i fari", "le api", "il caffè", "i treni", "le stelle", "il mare",
          "le montagne", "la pioggia", "i libri", "gli orologi", "i ponti", "le farfalle", "il vento", "la neve",
          "i mercati", "le lanterne", "i giardini", "le barche")


def copy_settings(gguf: Path, logical: int, chat_model: str) -> list[str]:
    """The copy: llama.cpp kept (no 'backends' in features.disabled), the GGUF on the CPU, -tb / -ub fixed."""
    return ["features.disabled=[channels, automations, desktop, cameras, home, browser]",
            f"llamacpp.local_models={{{ALIAS}: {{gguf: '{gguf}', n_gpu_layers: 0}}}}",
            "llamacpp.self_calibration=true", f"llamacpp.idle_timeout_s={IDLE_TIMEOUT_S}",
            f"llamacpp.extra_args=['-tb', '{logical}', '-ub', '512']",
            f"ollama.default_model={chat_model}"]          # side calls (a title) stay off the measured server


def read_state(data_dir: Path | None) -> dict | None:
    """The search state of the alias (the store's entries are keyed '<machine fingerprint>|<model>')."""
    if data_dir is None:
        return None
    try:
        entries = (json.loads((data_dir / FILE).read_text(encoding="utf-8")) or {}).get("entries") or {}
    except (OSError, ValueError):
        return None
    found = [state for key, state in entries.items() if str(key).endswith(f"|{ALIAS}") or str(key) == ALIAS]
    return found[-1] if found else None


def label(config: dict | None) -> str:
    config = config or {}
    return "t{}-tb{}-ub{}".format(*(int(config.get(name) or 0) for name in ("threads", "threads_batch", "ubatch")))


def calibrate(turn, read, sleep=time.sleep, clock=time.monotonic, budget_s: float = 540.0, log=print) -> dict:
    """Natural starts until the search settles (or MAX_STARTS / the budget): `turn(message)` runs one chat turn on
    the alias and returns its error ('' = answered), `read()` the search state."""
    started, starts, errors, state = clock(), 0, [], None
    for start in range(MAX_STARTS):
        if clock() - started > budget_s:
            break
        sleep(STOP_WAIT_S)                               # the idle stop: the next turn is a natural start
        for number in range(REQUESTS_PER_START):
            topic = TOPICS[(start * REQUESTS_PER_START + number) % len(TOPICS)]
            error = turn(f"Scrivi un paragrafo di circa 80 parole su {topic}, senza elenchi.")
            if error:
                errors.append(error[:200])
        starts += 1
        state = read()
        log(f"start {starts}: " + (f"settled={bool(state.get('settled'))}, incumbent {label(state.get('incumbent'))}"
                                   if state else "no calibration entry yet"))
        if state and state.get("settled"):
            break
    return {"state": state, "starts": starts, "errors": errors, "seconds": round(clock() - started, 1)}


def verdict(found: dict, evidence: str) -> dict:
    state = found.get("state")
    history = (state or {}).get("history") or []
    events = "; ".join(f"{item.get('event')} {item.get('config')} ({item.get('why')})" for item in history[-6:])
    if not state or not (state.get("samples") or history):
        why = ("no sample was taken in " if state else "no calibration entry was written in ") + \
              f"{found.get('starts', 0)} start(s) (a busy CPU, or no natural start)"
        return vd.row(SWITCH, TRIAL, "not_measured", why + (f"; errors: {found['errors'][:2]}" if found.get(
            "errors") else ""), evidence)
    if not state.get("settled"):
        return vd.row(SWITCH, TRIAL, "not_measured", f"the search did not settle within the trial's time "
                      f"({found.get('starts')} natural starts): {events or 'no decision yet'}", evidence)
    if [item for item in history if item.get("event") == "adopted"]:
        figure = (f"settled on {label(state.get('incumbent'))} after {found.get('starts')} natural starts, faster "
                  f"than llama.cpp's default threads by the search's own >= 5 % rule: {events}")
        return trial_rule.row(SWITCH, TRIAL, both=True, figure=figure, evidence=evidence)
    return trial_rule.row(SWITCH, TRIAL, both=False, evidence=evidence,
                          figure=f"settled on llama.cpp's default threads after {found.get('starts')} natural starts: "
                                 f"no candidate was 5 % faster ({events})")


def main(argv: list[str] | None = None) -> int:
    parser = common.parser(__doc__.split("\n\n")[0], engine=False)
    parser.add_argument("--gguf", type=Path, required=True, help="the Qwen3-1.7B GGUF of the preparation")
    parser.add_argument("--chat-model", default="qwen3.5:4b", help="the copy's default model (side calls)")
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--date", default=date.today().isoformat())
    parser.add_argument("--budget-s", type=float, default=540.0, help="no start begins after it")
    args = parser.parse_args(argv)
    common.finish_on_sigterm()
    out = args.facts.parent
    rows, status, numbers, text = [], "failed", {}, ""
    copy = None
    try:
        if not args.gguf.is_file():
            raise FileNotFoundError(f"{args.gguf}: the preparation did not write the GGUF (run_all.py --prepare)")
        from trial_staging import StagingCopy
        import screen_runner as sr

        logical = os.cpu_count() or 1
        copy = StagingCopy(f"trials-{args.date}-calibration", copy_settings(args.gguf, logical, args.chat_model),
                           out / f"{TRIAL}.staging.log")
        problem = copy.start()
        if problem:
            raise RuntimeError(f"the staging copy did not start: {problem}")
        client = common.client(copy.url)
        runner = sr.ChatRunner(client, ALIAS, args.work, args.work)
        conversation = str((client.create_conversation(ALIAS) or {}).get("id") or "")
        found = calibrate(lambda message: runner._turn(conversation, message, {"model": ALIAS}, [])["error"],
                          lambda: read_state(copy.data_dir), budget_s=args.budget_s,
                          log=lambda line: print(line, flush=True))
        evidence = f"{TRIAL}.state.json"
        (out / evidence).write_text(json.dumps(found, indent=1, default=str), encoding="utf-8")
        rows = [verdict(found, evidence)]
        numbers = {"starts": found["starts"], "settled": bool((found["state"] or {}).get("settled")),
                   "incumbent": label((found["state"] or {}).get("incumbent")), "errors": len(found["errors"]),
                   "seconds": found["seconds"]}
        status = "passed"
        text = f"{SWITCH}: {rows[0]['verdict']} ({rows[0]['reason'][:160]})"
    except Exception as exc:                                # noqa: BLE001 - the trial records any failure
        text = f"{type(exc).__name__}: {exc}"
    finally:
        if copy is not None:
            copy.stop()
        rows = vd.complete(TRIAL, (SWITCH,), rows, f"the trial gave no verdict: {text}")
        vd.write_trial(out, TRIAL, rows)
        common.write_facts(args.facts, status, numbers, text)
    print(text, flush=True)
    return 0 if status == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
