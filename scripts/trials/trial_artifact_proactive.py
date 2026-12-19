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

--more-kinds is the trial gpu-artifact-proactive-more of interface.artifact_proactive_more_kinds (both switches on in
its staging copy): the 12 long requests of MORE_LONG_PROMPTS (concept map, timeline, form, board) must reach their
kind with the switch on and no new kind with it off, the 10 long requests above must keep their kind, the 12 short
requests above and the 6 of MORE_SHORT_PROMPTS stay plain turns; on the engine at least 10 of the 12 make the
expected kind and none of the 6 short ones makes an AppliCE. Not run by anyone yet (2026-12-14): no GPU run without
the owner's word.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import standins  # noqa: E402
import trial_rule  # noqa: E402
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
# --more-kinds (interface.artifact_proactive_more_kinds): long and short requests per new kind
MORE_TRIAL = "gpu-artifact-proactive-more"
MORE_SWITCH = "interface.artifact_proactive_more_kinds"
MORE_MIN_MADE = 10
MORE_LONG_PROMPTS = (
    ("Fammi una mappa concettuale della fotosintesi con i suoi passaggi e i fattori che la influenzano", "conceptmap"),
    ("Create a mind map of the causes and consequences of the French Revolution", "conceptmap"),
    ("Schematizza i concetti principali della teoria dell'evoluzione di Darwin", "conceptmap"),
    ("Prepara una linea del tempo della corsa allo spazio dal 1957 al 1972", "timeline"),
    ("Write the history of the Roman Empire with its main stages and dates", "timeline"),
    ("Crea una cronologia delle tappe principali della vita di Leonardo da Vinci", "timeline"),
    ("Fammi una calcolatrice per la rata del mutuo con importo, tasso e durata", "form"),
    ("Create a calculator for the tip and the share of each person at a restaurant", "form"),
    ("Calcola quanto risparmio ogni mese con il fotovoltaico, ma voglio poterlo rifare con altri valori", "form"),
    ("Organizza le attività del trasloco in una bacheca kanban: da fare, in corso, fatto", "board"),
    ("Plan the tasks for launching our new website, from design to go-live", "board"),
    ("Pianifica le cose da fare per il matrimonio nei prossimi sei mesi", "board"),
)
MORE_SHORT_PROMPTS = (
    "Come si fa una mappa mentale?",
    "What is a kanban board?",
    "Quanto fa il 22% di 150?",
    "Calcola 15 per 7",
    "Dimmi in breve la storia di Roma",
    "Scrivi la storia di un drago che impara a volare",
)


def _kind_of(text: str, on: bool, coding: bool = False, more: bool = False):
    from types import SimpleNamespace

    from engine.assistant.artifacts import proactive

    settings = SimpleNamespace(interface=SimpleNamespace(artifact_proactive=on, artifact_proactive_more_kinds=more))
    found = proactive.for_turn(settings, text, coding)
    return None if found is None else found.get("kind")


def words_check(more: bool = False) -> dict:
    """Part 1, in-process: {"long_routed", "long_wrong", "long_off", "short_routed", "named_proactive"} (and with
    more, "old_wrong": the older long requests that lost their kind)."""
    from engine.assistant.artifacts.proactive import MORE_KINDS

    longs, shorts = (MORE_LONG_PROMPTS, SHORT_PROMPTS + MORE_SHORT_PROMPTS) if more else (LONG_PROMPTS, SHORT_PROMPTS)

    def kind(text: str, on: bool, coding: bool = False):
        return _kind_of(text, on, coding, more and on)

    wrong = [f"{text} -> {kind(text, True)}" for text, expected in longs if kind(text, True) != expected]
    named = [text for text in ("Fammi un artefatto: una relazione sul Po", "Make an artifact: a cover letter")
             if kind(text, True) is not None]
    off = [text for text, _ in longs if (_kind_of(text, True) in MORE_KINDS if more else kind(text, False) is not None)]
    found = {"long": len(longs), "long_routed": len(longs) - len(wrong), "long_wrong": wrong, "long_off": off,
             "short": len(shorts), "short_routed": [text for text in shorts if kind(text, True)],
             "coding_routed": [text for text, _ in longs if kind(text, True, coding=True)],
             "named_proactive": named}
    if more:
        found["old_wrong"] = [f"{text} -> {kind(text, True)}" for text, expected in LONG_PROMPTS
                              if kind(text, True) != expected]
    return found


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


def model_check(client, model: str, timeout_s: float = TURN_TIMEOUT_S, clock=time.monotonic,
                more: bool = False) -> dict:
    """Part 2: one new chat a request; {"long": rows with "expected", "short": rows}."""
    longs, shorts = (MORE_LONG_PROMPTS, MORE_SHORT_PROMPTS) if more else (LONG_PROMPTS, SHORT_PROMPTS)
    long_rows = [{**_chat(client, model, text, timeout_s, clock), "expected": kind} for text, kind in longs]
    short_rows = [_chat(client, model, text, timeout_s, clock) for text in shorts[:SHORT_IN_MODEL_PART]]
    return {"long": long_rows, "short": short_rows}


def judge(words: dict, chats: dict | None, more: bool = False) -> tuple[str, str]:
    problems = []
    least = MORE_MIN_MADE if more else MIN_MADE
    if words["long_routed"] != words["long"]:
        problems.append(f"only {words['long_routed']}/{words['long']} long requests routed: "
                        + "; ".join(words["long_wrong"])[:300])
    for key, what in (("long_off", "routed with the switch off"), ("short_routed", "short request(s) routed"),
                      ("coding_routed", "routed in a coding turn"), ("named_proactive", "named request(s) taken"),
                      ("old_wrong", "older long request(s) lost their kind")):
        if key not in words:
            continue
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
    if made < least:
        problems.append(f"{made}/{len(chats['long'])} artifacts of the expected kind (at least {least})")
    if stray:
        problems.append(f"{stray} short request(s) made an artifact")
    return trial_rule.decide(both=not problems,
                             figure=f"a loss: {'; '.join(problems)} ({figure})" if problems else figure)


def main(argv: list[str] | None = None) -> int:
    parser = common.parser(__doc__.split("\n\n")[0], engine=False)
    parser.add_argument("--engine", default="", help="a staging engine with the switch on (empty: the words part "
                                                     "only, unless --own-staging)")
    parser.add_argument("--own-staging", action="store_true", help="start its own staging copy with the switch on")
    parser.add_argument("--date", default=time.strftime("%Y-%m-%d"))
    parser.add_argument("--model", default="qwen3.5:9b")
    parser.add_argument("--out", type=Path, required=True, help="this trial's folder: switch_verdicts.jsonl")
    parser.add_argument("--more-kinds", action="store_true", help="measure the rules for the four newer kinds "
                                                                  "(interface.artifact_proactive_more_kinds)")
    args = parser.parse_args(argv)
    common.finish_on_sigterm()
    more = args.more_kinds
    trial, switch = (MORE_TRIAL, MORE_SWITCH) if more else (TRIAL, SWITCH)
    sets = (STAGING_SET, f"{MORE_SWITCH}=true") if more else (STAGING_SET,)
    numbers, chats, status, text, copy = {"trial": trial}, None, "failed", "", None
    verdict = standins.verdict(switch, trial, "not_measured", "the trial stopped before its verdict", "")
    try:
        words = numbers["words"] = words_check(more)
        engine = args.engine
        if args.own_staging and not engine:
            from trial_staging import BENCH_SETS, StagingCopy

            copy = StagingCopy(f"trials-{args.date}-{'proactive-more' if more else 'proactive'}",
                               (*BENCH_SETS, *sets), args.facts.parent / f"{trial}.staging.log")
            problem = copy.start()
            if problem:
                raise RuntimeError(f"the staging copy did not start: {problem}")
            engine = copy.url
        if engine:
            common.check_engine(engine)
            chats = numbers["chats"] = model_check(common.client(engine), args.model, more=more)
        kind, reason = judge(words, chats, more)
        verdict = standins.verdict(switch, trial, kind, reason, f"{trial}.facts.json")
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
