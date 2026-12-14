"""
Trial gpu-artifact-proactive (GPU lane, trial_plan.OPTIONAL: run only when named, `run_all.py --only
gpu-artifact-proactive`, the plan's five hours being full): interface.artifact_proactive,
a request for long, self-contained content that does not name an artifact (a report, a letter, a flowchart, a web
page, a table, slides) is made as an artifact (engine/assistant/artifacts/proactive.py). Its on_when
(eval/off_status.yaml): the words part routes every long request and none of the short ones, and on the staging
engine at least 8 of the 10 long requests make an artifact of the expected kind while none of the 6 short requests
makes one.

  1. the words (no model, in-process): the 10 long requests become an artifact turn of the expected kind with the
     switch on and stay plain turns with it off; the 12 short questions, chats and coding requests stay plain turns
     on and off; a request that names an artifact is left to turn_intent (never proactive)
  2. the model (its own staging copy with interface.artifact_proactive=true, --own-staging, or --engine): the 10
     long and the first 6 short requests, one new chat each, and the kinds of the artifacts each chat made
"adopt" when 1 holds and 2 reaches its numbers; "keep_off" otherwise, with the numbers. Without --engine or
--own-staging only part 1 runs and the verdict is "not_measured". About 40 minutes, capped at 60 (16 requests
of up to 6 minutes each: on 2026-12-14 the 9B took over 4 minutes for a long guide or report that it first
searched the web for, and 20 minutes ended the run after 9 of the 10 long requests).
What it cannot show: other models than the run's one, requests in languages not in the set, whether the owner likes
an artifact better than the answer in the chat for these requests (the "Open as artifact" button stays either way).
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import standins  # noqa: E402
import trial_common as common  # noqa: E402

TRIAL = "gpu-artifact-proactive"
SWITCH = "interface.artifact_proactive"
STAGING_SET = f"{SWITCH}=true"
MIN_MADE = 8
SHORT_IN_MODEL_PART = 6
TURN_TIMEOUT_S = 360
LONG_PROMPTS = (       # (request, the kind expected)
    ("Scrivi una relazione dettagliata sull'energia solare in Italia, con introduzione, dati e conclusioni", "document"),
    ("Write a cover letter for a junior data analyst position at a logistics company", "document"),
    ("Prepara una guida completa per iniziare a fare trekking in montagna", "document"),
    ("Disegna un diagramma di flusso del processo di reso di un ordine online", "mermaid"),
    ("Create a landing page in HTML for a small bakery, with menu and opening hours", "page"),
    ("Fammi una tabella con i pianeti del sistema solare: massa, distanza dal Sole, numero di lune", "spreadsheet"),
    ("Prepara delle slide sul riciclo della plastica per una classe di terza media", "slides"),
    ("Write an essay about the history of the printing press and its effects on Europe", "document"),
    ("Rédige un rapport sur la qualité de l'air à Paris ces dix dernières années", "document"),
    ("Schreib einen Bericht über erneuerbare Energien in Deutschland", "document"),
)
SHORT_PROMPTS = (
    "Che ore sono a Tokyo adesso?",
    "Come si scrive una lettera formale?",
    "What is a flowchart?",
    "Scrivi un messaggio breve per ringraziare un collega",
    "Quanto fa 17 per 23?",
    "Ciao, come stai?",
    "Write a Python function that sorts a list of dictionaries by a key",
    "Traduci in inglese: buongiorno a tutti",
    "Explain machine learning in simple words",
    "Prepara una presentazione di te stesso",
    "Dammi un titolo per un articolo sul clima",
    "Make it shorter",
)


def words_check() -> dict:
    """Part 1, in-process: {"long_routed", "long_wrong", "long_off", "short_routed", "named_proactive"}."""
    from types import SimpleNamespace

    from engine.assistant.artifacts import proactive

    def kind(text: str, on: bool, coding: bool = False):
        settings = SimpleNamespace(interface=SimpleNamespace(artifact_proactive=on))
        found = proactive.for_turn(settings, text, coding)
        return None if found is None else found.get("kind")

    wrong = [f"{text} -> {kind(text, True)}" for text, expected in LONG_PROMPTS if kind(text, True) != expected]
    named = [text for text in ("Fammi un artefatto: una relazione sul Po", "Make an artifact: a cover letter")
             if kind(text, True) is not None]
    return {"long": len(LONG_PROMPTS), "long_routed": len(LONG_PROMPTS) - len(wrong), "long_wrong": wrong,
            "long_off": [text for text, _ in LONG_PROMPTS if kind(text, False) is not None],
            "short": len(SHORT_PROMPTS), "short_routed": [text for text in SHORT_PROMPTS if kind(text, True)],
            "coding_routed": [text for text, _ in LONG_PROMPTS if kind(text, True, coding=True)],
            "named_proactive": named}


def stop_turns(client) -> None:
    """A turn past its time is stopped before the next request (its own staging copy: only this trial's turns run
    there). Live 2026-12-14: the first turn hung in a page download and every later turn queued behind it."""
    try:
        client.post("/api/chat-active/all/stop", {})
    except Exception:                                       # noqa: BLE001 - the next row says what happened
        pass


def _chat(client, model: str, text: str, timeout_s: float, clock) -> dict:
    started, conversation, error = clock(), None, ""
    try:
        for event in client.stream_chat({"message": text, "model": model}):
            if event.get("type") == "conversation":
                conversation = (event.get("conversation") or {}).get("id") or conversation
            if clock() - started > timeout_s:
                error = f"past {timeout_s:g} s"
                break
    except Exception as exc:                                # noqa: BLE001 - a failed turn is a row, not a crash
        error = f"{type(exc).__name__}: {exc}"[:200]
    if error:
        stop_turns(client)
    kinds = []
    if conversation:
        try:
            found = client.get(f"/api/artifacts?scope=mine&conversation_id={conversation}") or {}
            kinds = [item.get("kind") for item in found.get("artifacts") or []]
        except Exception as exc:                            # noqa: BLE001
            error = error or f"{type(exc).__name__}: {exc}"[:200]
    return {"request": text, "conversation": conversation, "kinds": kinds, "seconds": round(clock() - started, 1),
            "error": error}


def model_check(client, model: str, timeout_s: float = TURN_TIMEOUT_S, clock=time.monotonic) -> dict:
    """Part 2: one new chat a request; {"long": rows with "expected", "short": rows}."""
    long_rows = [{**_chat(client, model, text, timeout_s, clock), "expected": kind} for text, kind in LONG_PROMPTS]
    short_rows = [_chat(client, model, text, timeout_s, clock) for text in SHORT_PROMPTS[:SHORT_IN_MODEL_PART]]
    return {"long": long_rows, "short": short_rows}


def judge(words: dict, chats: dict | None) -> tuple[str, str]:
    problems = []
    if words["long_routed"] != words["long"]:
        problems.append(f"only {words['long_routed']}/{words['long']} long requests routed: "
                        + "; ".join(words["long_wrong"])[:300])
    for key, what in (("long_off", "routed with the switch off"), ("short_routed", "short request(s) routed"),
                      ("coding_routed", "routed in a coding turn"), ("named_proactive", "named request(s) taken")):
        if words[key]:
            problems.append(f"{len(words[key])} {what}: " + "; ".join(words[key])[:300])
    figure = (f"words: {words['long_routed']}/{words['long']} long requests routed, "
              f"{words['short'] - len(words['short_routed'])}/{words['short']} short ones left alone")
    if chats is None:
        return "not_measured", f"the model part did not run (no staging engine); {figure}"
    made = sum(1 for row in chats["long"] if row["expected"] in row["kinds"])
    stray = sum(1 for row in chats["short"] if row["kinds"])
    figure += (f"; model: {made}/{len(chats['long'])} long requests made the expected artifact, "
               f"{stray}/{len(chats['short'])} short ones made one")
    if made < MIN_MADE:
        problems.append(f"{made}/{len(chats['long'])} artifacts of the expected kind (at least {MIN_MADE})")
    if stray:
        problems.append(f"{stray} short request(s) made an artifact")
    if problems:
        return "keep_off", f"a loss: {'; '.join(problems)} ({figure})"
    return "adopt", f"no loss and a gain: {figure}"


def main(argv: list[str] | None = None) -> int:
    parser = common.parser(__doc__.split("\n\n")[0], engine=False)
    parser.add_argument("--engine", default="", help="a staging engine with the switch on (empty: the words part "
                                                     "only, unless --own-staging)")
    parser.add_argument("--own-staging", action="store_true", help="start its own staging copy with the switch on")
    parser.add_argument("--date", default=time.strftime("%Y-%m-%d"))
    parser.add_argument("--model", default="qwen3.5:9b")
    parser.add_argument("--out", type=Path, required=True, help="this trial's folder: switch_verdicts.jsonl")
    args = parser.parse_args(argv)
    common.finish_on_sigterm()
    numbers, chats, status, text, copy = {"trial": TRIAL}, None, "failed", "", None
    verdict = standins.verdict(SWITCH, TRIAL, "not_measured", "the trial stopped before its verdict", "")
    try:
        words = numbers["words"] = words_check()
        engine = args.engine
        if args.own_staging and not engine:
            from trial_staging import BENCH_SETS, StagingCopy

            copy = StagingCopy(f"trials-{args.date}-proactive", (*BENCH_SETS, STAGING_SET),
                               args.facts.parent / f"{TRIAL}.staging.log")
            problem = copy.start()
            if problem:
                raise RuntimeError(f"the staging copy did not start: {problem}")
            engine = copy.url
        if engine:
            common.check_engine(engine)
            chats = numbers["chats"] = model_check(common.client(engine), args.model)
        kind, reason = judge(words, chats)
        verdict = standins.verdict(SWITCH, TRIAL, kind, reason, f"{TRIAL}.facts.json")
        status, text = ("passed" if kind != "not_measured" else "failed"), reason
    except Exception as exc:                                # noqa: BLE001 - the trial records any failure
        text = f"{type(exc).__name__}: {exc}"[:800]
    finally:
        if copy is not None:
            copy.stop()
        standins.write_verdicts(args.out, [verdict])
        common.write_facts(args.facts, status, numbers, text)
    print(text, flush=True)
    return 0 if status == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
