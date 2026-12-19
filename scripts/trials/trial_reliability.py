"""
Trial agent-reliability (scripts/trials/run_all.py, the "if time remains" block): agent.run_model_by_reliability live.
A delegated run (an agent without a fixed model) runs on the candidate with the best MEASURED tool-call reliability
(engine/agents/delegation/budget.py reliable_choice); a model counts only after agent.tool_reliability_min_calls (10)
measured steps that offered tools (engine/llm/catalogue/tool_reliability.py).

  measure    a staging copy with the switch on: tool turns in a scratch folder on each candidate (the chat model and
             the coding model) until the engine's own data/tool_reliability.json holds STEPS measured steps for it
             (at most MAX_TURNS turns a model)
  probe      on the chat model, a delegation (delegate_task: count the lines of numeri.txt), its answer checked; the
             engine's log says whether the measured choice changed the run's model ("Agent X runs on Y instead of Z")
  control    only when it changed: the same delegation on a copy with the switch off (today's choice)

Pre-registered: keep_off when the measured choice equalled today's choice (no "instead of" line: no effect on this
computer); adopt when it changed the model AND the delegated answer is right AND the run is not 10 % slower than the
control's; keep_off when it changed and the answer is wrong or slower; not_measured when a candidate did not reach
STEPS measured steps or the probe did not run. Reduced: one delegation, one repetition: an indication, never a claim.
"""

from __future__ import annotations

import json
import re
import sys
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trial_common as common  # noqa: E402
import trial_rule  # noqa: E402
import verdicts as vd  # noqa: E402

TRIAL = "agent-reliability"
SWITCH = "agent.run_model_by_reliability"
STEPS = 10                                        # DEFAULT_MIN_CALLS: a model is measured from here on
MAX_TURNS = 8
STATS = "tool_reliability.json"
FILES = {"numeri.txt": "4\n8\n15\n16\n23\n42\n", "note.md": "# Note\n\nUn file di prova.\n"}
LINES = "6"
TOOL_PROMPTS = ("Leggi numeri.txt con gli strumenti e dimmi la somma dei numeri.",
                "Elenca i file della cartella del progetto con gli strumenti.",
                "Quante righe ha numeri.txt? Leggilo con gli strumenti.",
                "Leggi note.md con gli strumenti e dimmi il titolo.")
DELEGATE = ("Usa lo strumento delegate_task: affida a un agente il compito di contare le righe del file numeri.txt "
            "nella cartella del progetto e di riportarne il numero. Poi dimmi solo quel numero.")
CHANGED = re.compile(r"Agent (\S+) runs on (\S+) instead of (\S+): measured tool-call reliability")
MAX_SLOWER = 0.10
BASE = ("features.disabled=[channels, automations, desktop, cameras, home, browser, backends]",)


def measured_steps(data_dir: Path | None, model: str) -> int:
    """The steps of `model` in the engine's own file (every machine key of this computer)."""
    if data_dir is None:
        return 0
    try:
        entries = (json.loads((data_dir / STATS).read_text(encoding="utf-8")) or {}).get("entries") or {}
    except (OSError, ValueError):
        return 0
    return max((len(entry.get("window") or []) for entry in entries.values() if entry.get("model") == model),
               default=0)


def changes(log_text: str) -> list[dict]:
    return [{"agent": m.group(1), "chosen": m.group(2), "replaced": m.group(3)} for m in CHANGED.finditer(log_text)]


def measure(turn, steps_of, models: list[str], log=print) -> dict[str, int]:
    """Tool turns per model until steps_of(model) >= STEPS (at most MAX_TURNS): {model: measured steps}."""
    found = {}
    for model in models:
        for number in range(MAX_TURNS):
            if steps_of(model) >= STEPS:
                break
            turn(model, TOOL_PROMPTS[number % len(TOOL_PROMPTS)])
        found[model] = steps_of(model)
        log(f"{model}: {found[model]} measured tool steps")
    return found


def verdict(steps: dict[str, int], on: dict | None, off: dict | None, evidence: str) -> dict:
    short = {model: count for model, count in steps.items() if count < STEPS}
    if short:
        return vd.row(SWITCH, TRIAL, "not_measured", f"fewer than {STEPS} measured tool steps for "
                      f"{', '.join(f'{m} ({c})' for m, c in short.items())} within {MAX_TURNS} turns", evidence)
    if not on or on.get("error"):
        return vd.row(SWITCH, TRIAL, "not_measured", f"the delegation probe did not run: "
                      f"{(on or {}).get('error') or 'no run'}", evidence)
    if not on.get("changed"):
        return trial_rule.row(SWITCH, TRIAL, no_loss=True, gain=False, evidence=evidence,
                              figure=f"no effect on this computer: with {steps} measured steps the delegated run kept "
                                     "today's model (no 'runs on ... instead of' line in the engine's log)")
    if not off or off.get("error"):
        return vd.row(SWITCH, TRIAL, "not_measured", f"it changed the model ({on['changed'][0]}) but the control "
                      f"(switch off) did not run: {(off or {}).get('error') or 'no run'}", evidence)
    right, slower = on.get("right"), on["seconds"] > off["seconds"] * (1 + MAX_SLOWER)
    figure = (f"{on['changed'][0]['replaced']} -> {on['changed'][0]['chosen']}: answer "
              f"{'right' if right else 'wrong'}, {on['seconds']:.0f} s against {off['seconds']:.0f} s off "
              f"(off answer {'right' if off.get('right') else 'wrong'})")
    return trial_rule.row(SWITCH, TRIAL, no_loss=bool(right), gain=not slower, evidence=evidence,
                          figure=f"{figure}; the gain: not more than {MAX_SLOWER:.0%} slower")


def delegation(client, runner, folder: Path, log_path: Path | None) -> dict:
    """The probe: the delegation turn in a chat on `folder`; its seconds, whether the answer is right, the model
    changes the engine logged during it."""
    offset = log_path.stat().st_size if log_path is not None and log_path.is_file() else 0
    conversation = str((client.create_conversation(runner.model) or {}).get("id") or "")
    client.set_code_folder(conversation, str(folder))
    found = runner._turn(conversation, DELEGATE, {}, [])
    text = runner._saved_answer(conversation, found.pop("streamed"))
    logged = ""
    if log_path is not None and log_path.is_file():
        with log_path.open("r", encoding="utf-8", errors="replace") as handle:
            handle.seek(offset)
            logged = handle.read()
    return {"seconds": found["seconds"], "error": found["error"], "tools": found["tools"], "text": text[:400],
            "right": bool(re.search(rf"\b{LINES}\b", text)), "changed": changes(logged)}


def main(argv: list[str] | None = None) -> int:
    parser = common.parser(__doc__.split("\n\n")[0], engine=False)
    parser.add_argument("--model", default="qwen3.5:9b", help="the coding model (a candidate)")
    parser.add_argument("--chat-model", default="qwen3.5:4b", help="the chat's model (a candidate, the probe's)")
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--date", default=date.today().isoformat())
    args = parser.parse_args(argv)
    common.finish_on_sigterm()
    out = args.facts.parent
    rows, status, numbers, text, record = [], "failed", {}, "", {}
    copies = []
    try:
        from trial_staging import StagingCopy
        import screen_runner as sr

        def start(arm: str, switch: str):
            copy = StagingCopy(f"trials-{args.date}-reliability-{arm}", [*BASE, f"agent.run_model_by_reliability={switch}",
                                                                          f"ollama.default_model={args.chat_model}"],
                               out / f"{TRIAL}.staging.log")
            copies.append(copy)
            problem = copy.start()
            if problem:
                raise RuntimeError(f"the {arm} copy did not start: {problem}")
            return copy, common.client(copy.url)

        def folder(name: str) -> Path:
            path = args.work / name
            path.mkdir(parents=True, exist_ok=True)
            for file, content in FILES.items():
                (path / file).write_text(content, encoding="utf-8")
            return path

        copy, client = start("on", "true")
        tools_folder = folder("measure")

        def tool_turn(model: str, message: str) -> None:
            conversation = str((client.create_conversation(model) or {}).get("id") or "")
            client.set_code_folder(conversation, str(tools_folder))
            sr.ChatRunner(client, model, args.work, args.work)._turn(conversation, message, {}, [])

        steps = measure(tool_turn, lambda model: measured_steps(copy.data_dir, model),
                        [args.chat_model, args.model], log=lambda line: print(line, flush=True))
        time.sleep(1)
        log_path = copy.data_dir / "logs" / "engine.log" if copy.data_dir else None
        on = off = None
        if all(count >= STEPS for count in steps.values()):
            on = delegation(client, sr.ChatRunner(client, args.chat_model, args.work, args.work), folder("on"),
                            log_path)
        copy.stop()
        if on and on.get("changed") and not on.get("error"):
            control, control_client = start("off", "false")
            off = delegation(control_client, sr.ChatRunner(control_client, args.chat_model, args.work, args.work),
                             folder("off"), None)
            control.stop()
        record = {"steps": steps, "on": on, "off": off}
        evidence = f"{TRIAL}.runs.json"
        (out / evidence).write_text(json.dumps(record, indent=1, default=str), encoding="utf-8")
        rows = [verdict(steps, on, off, evidence)]
        numbers = {"steps": steps, "changed": bool(on and on.get("changed")), "on_s": (on or {}).get("seconds"),
                   "off_s": (off or {}).get("seconds")}
        status = "passed"
        text = f"{SWITCH}: {rows[0]['verdict']} ({rows[0]['reason'][:160]})"
    except Exception as exc:                                # noqa: BLE001 - the trial records any failure
        text = f"{type(exc).__name__}: {exc}"
    finally:
        for copy in copies:
            copy.stop()
        rows = vd.complete(TRIAL, (SWITCH,), rows, f"the trial gave no verdict: {text}")
        vd.write_trial(out, TRIAL, rows)
        common.write_facts(args.facts, status, numbers, text)
    print(text, flush=True)
    return 0 if status == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
