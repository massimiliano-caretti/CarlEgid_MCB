"""
Trial gpu-artifact-list (GPU lane, offered to the runner by plan_cpu_extra.gpu_trials()): interface.artifact_list_guess,
an artifact asked as a list with no other kind named is made as a tracker. Its on_when (eval/off_status.yaml): the
local model makes the asked list as a tracker in at least 8 of 10 live requests AND no request that named another kind
changes.

  1. the words (no model, in-process): the 10 list requests become a tracker turn only with the switch on, and the 12
     requests that name another kind (several with list words: "una pagina con una checklist") keep the same kind on
     and off; a request that names no artifact stays a plain turn
  2. the model (the staging engine, which runs with interface.artifact_list_guess=true): the 10 list requests, one new
     chat each, and the kind of the artifact each chat made (GET /api/artifacts?conversation_id=...)
"adopt" when 1 holds and at least 8 of the 10 chats made a tracker; "keep_off" otherwise, with the numbers. Without
--engine only part 1 runs and the verdict is "not_measured". About 12 minutes, capped at 20.
What it cannot show: other models than the run's one, requests in languages not in the set, whether the owner likes
the tracker better than the model's own choice for a list.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import standins  # noqa: E402
import trial_rule  # noqa: E402
import trial_common as common  # noqa: E402

TRIAL = "gpu-artifact-list"
SWITCH = "interface.artifact_list_guess"
STAGING_SET = f"{SWITCH}=true"
MIN_TRACKERS = 8
TURN_TIMEOUT_S = 240
LIST_PROMPTS = (
    "Fammi un artefatto: la lista delle cose da portare in campeggio",
    "Crea un artefatto con l'elenco dei libri da leggere quest'estate",
    "Make an artifact: a checklist for moving house",
    "Create an artifact with a to-do list for repainting the kitchen",
    "Un artefatto con la checklist per il cambio gomme dell'auto",
    "Make me an artifact: a list of the tasks to prepare a birthday party",
    "Crea un artefatto: elenco delle spese di casa da controllare ogni mese",
    "An artifact with a backlog of chores for the garden this spring",
    "Fammi un artefatto con la lista della spesa per una cena per sei persone",
    "Create an artifact: a packing list for a three-day business trip",
)
OTHER_PROMPTS = (
    "Fammi un artefatto: una pagina con una checklist per il trasloco",
    "Create an artifact: a slide deck listing the planets of the solar system",
    "Un artefatto documento con l'elenco delle regole del condominio",
    "Make an artifact: an SVG logo for a list-making app",
    "Create an artifact: a dashboard of my monthly expenses data",
    "Fammi un artefatto: una lavagna con la lista delle idee per il progetto",
    "Un artefatto pagina html con l'elenco dei ristoranti preferiti",
    "Make an artifact: a document with a list of interview questions",
    "Create an artifact: a whiteboard with the to-do items of the sprint",
    "Crea un artefatto: le slide con la lista dei punti della riunione",
    "Make a list of three colours",                        # no artifact named: a plain turn, on and off
    "Dammi l'elenco dei capoluoghi di regione",              # the same
)


def words_check() -> dict:
    """Part 1, in-process: {"list_trackers", "list_plain_off", "others_changed", "plain_turns"}."""
    from engine.assistant.artifacts import turn_intent

    def kind(text: str, lists: bool):
        found = turn_intent.for_turn(text, coding=False, lists=lists)
        return None if found is None else found.get("kind") or "none"

    on = [kind(text, True) for text in LIST_PROMPTS]
    off = [kind(text, False) for text in LIST_PROMPTS]
    changed = [text for text in OTHER_PROMPTS if kind(text, True) != kind(text, False)]
    return {"list_trackers": sum(1 for value in on if value == "tracker"), "lists": len(LIST_PROMPTS),
            "list_off_kinds": sorted({str(value) for value in off}), "others": len(OTHER_PROMPTS),
            "others_changed": changed,
            "plain_turns": [text for text in OTHER_PROMPTS if kind(text, True) is None]}


def model_check(client, model: str, timeout_s: float = TURN_TIMEOUT_S, clock=time.monotonic) -> list[dict]:
    """Part 2: one new chat a list request; the kinds of the artifacts it made."""
    rows = []
    for text in LIST_PROMPTS:
        started, conversation, error = clock(), None, ""
        try:
            for event in client.stream_chat({"message": text, "model": model}):
                if event.get("type") == "conversation":
                    conversation = (event.get("conversation") or {}).get("id") or conversation
                if clock() - started > timeout_s:
                    error = f"past {timeout_s:g} s"
                    break
        except Exception as exc:                            # noqa: BLE001 - a failed turn is a row, not a crash
            error = f"{type(exc).__name__}: {exc}"[:200]
        kinds = []
        if conversation:
            try:
                found = client.get(f"/api/artifacts?scope=mine&conversation_id={conversation}") or {}
                kinds = [item.get("kind") for item in found.get("artifacts") or []]
            except Exception as exc:                        # noqa: BLE001
                error = error or f"{type(exc).__name__}: {exc}"[:200]
        rows.append({"request": text, "conversation": conversation, "kinds": kinds,
                     "seconds": round(clock() - started, 1), "error": error})
    return rows


def judge(words: dict, rows: list[dict] | None) -> tuple[str, str]:
    problems = []
    if words["list_trackers"] != words["lists"]:
        problems.append(f"only {words['list_trackers']}/{words['lists']} list requests became tracker turns")
    if words["others_changed"]:
        problems.append(f"{len(words['others_changed'])} request(s) naming another kind changed: "
                        + "; ".join(words["others_changed"])[:300])
    figure = (f"words: {words['list_trackers']}/{words['lists']} list requests a tracker turn when on, "
              f"{words['others'] - len(words['others_changed'])}/{words['others']} other requests unchanged")
    if rows is None:
        return "not_measured", f"the model part did not run (no staging engine); {figure}"
    trackers = sum(1 for row in rows if "tracker" in row["kinds"])
    figure += f"; model: {trackers}/{len(rows)} chats made a tracker"
    if trackers < MIN_TRACKERS:
        problems.append(f"{trackers}/{len(rows)} trackers (at least {MIN_TRACKERS})")
    return trial_rule.decide(both=not problems,
                             figure=f"a loss: {'; '.join(problems)} ({figure})" if problems else figure)


def main(argv: list[str] | None = None) -> int:
    parser = common.parser(__doc__.split("\n\n")[0], engine=False)
    parser.add_argument("--engine", default="", help="the trials' staging engine (empty: the words part only)")
    parser.add_argument("--model", default="qwen3.5:9b")
    parser.add_argument("--out", type=Path, required=True, help="this trial's folder: switch_verdicts.jsonl")
    args = parser.parse_args(argv)
    common.finish_on_sigterm()
    numbers, rows, status, text = {"trial": TRIAL}, None, "failed", ""
    verdict = standins.verdict(SWITCH, TRIAL, "not_measured", "the trial stopped before its verdict", "")
    try:
        words = numbers["words"] = words_check()
        if args.engine:
            common.check_engine(args.engine)
            rows = numbers["chats"] = model_check(common.client(args.engine), args.model)
        kind, reason = judge(words, rows)
        verdict = standins.verdict(SWITCH, TRIAL, kind, reason, f"{TRIAL}.facts.json")
        status, text = ("passed" if kind != "not_measured" else "failed"), reason
    except Exception as exc:                                # noqa: BLE001 - the trial records any failure
        text = f"{type(exc).__name__}: {exc}"[:800]
    finally:
        standins.write_verdicts(args.out, [verdict])
        common.write_facts(args.facts, status, numbers, text)
    print(text, flush=True)
    return 0 if status == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
