"""
Trial gpu-artifact-answer-first (GPU lane, trial_plan.OPTIONAL: run only when named, `run_all.py --only
gpu-artifact-answer-first`, after the owner's word): interface.artifact_answer_first, "Answer now, AppliCE later"
(docs/research/2026-12-14-applice-and-telegram-study.md §4.2 item 1; engine/assistant/artifacts/answer_first.py): a
turn that makes a new AppliCE first shows a short answer, then builds the AppliCE in the same turn. Pre-registered
2026-12-14, not run by anyone yet (no GPU run without the owner's word).

  1. the words (no model, in-process): each of the 10 requests is an artifact turn of its expected kind (turn_intent
     or, with interface.artifact_proactive on, proactive), so the switch applies to every one of them
  2. the model, two staging copies of its own (--own-staging; or --engine-off / --engine-on): the switch off, then on
     (interface.artifact_proactive on in both), the 10 requests once each, one new chat a request; per request the
     seconds to the first visible text, the seconds to the AppliCE's card, the kinds made, the made AppliCE's source
     size, and with the switch on the short answer itself

Verdict (its on_when in eval/off_status.yaml), "adopt" only when all hold, "keep_off" otherwise with the numbers:
  - time: with the switch on the first text arrives within FIRST_TEXT_S (15 s) in 10 of 10 requests;
  - kind: the expected kind is made in at least MIN_KIND (9) of 10 requests on, and in no fewer than off;
  - content: every AppliCE made on is non-empty, and the median ratio of its source size to the off one's (requests
    where both made the expected kind) is at least MIN_SIZE_RATIO (0.8);
  - no invented claims: no short answer's gist has a number, name, quote, link, list or question the request does not
    have (answer_first.gist_problem, the same check the engine runs), and the news request's short answer is the
    template line alone (no gist: no headline is read before the build);
  - wait for the AppliCE: its median seconds on are at most MAX_SLOWER (1.3) times the median off.
Reported, not judged: the share of the gists' own words found in their AppliCE ("promised" words).
About 65 minutes, capped at 110 (20 turns of up to TURN_TIMEOUT_S = 5 minutes, two staging starts; on 2026-12-14 the
9B took over 4 minutes for a long report).
What it cannot show: other models than the run's one, languages not in the set, a change asked while the AppliCE is
being built (the unit tests cover the queue and its note), whether the owner prefers the two messages.
"""

from __future__ import annotations

import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import standins  # noqa: E402
import trial_rule  # noqa: E402
import trial_common as common  # noqa: E402

TRIAL = "gpu-artifact-answer-first"
SWITCH = "interface.artifact_answer_first"
COMMON_SETS = ("interface.artifact_proactive=true",)
FIRST_TEXT_S = 15.0
MIN_KIND = 9
MIN_SIZE_RATIO = 0.8
MAX_SLOWER = 1.3
TURN_TIMEOUT_S = 300
# (request, the kind expected, about news): 4 that name an AppliCE, 5 proactive ones, 1 about today's news
REQUESTS = (
    ("Fammi un artefatto documento: una guida per prepararsi all'esame teorico della patente", "document", False),
    ("Make an artifact: a spreadsheet to track monthly household expenses by category", "spreadsheet", False),
    ("Crea un'AppliCE con le slide sul ciclo dell'acqua per una classe di quinta elementare", "slides", False),
    ("Create an AppliCE dashboard of the monthly sales of a small bookshop", "dashboard", False),
    ("Scrivi una relazione dettagliata sull'energia solare in Italia, con introduzione, dati e conclusioni",
     "document", False),
    ("Disegna un diagramma di flusso del processo di reso di un ordine online", "mermaid", False),
    ("Create a landing page in HTML for a small bakery, with menu and opening hours", "page", False),
    ("Prepara delle slide sul riciclo della plastica per una classe di terza media", "slides", False),
    ("Write a cover letter for a junior data analyst position at a logistics company", "document", False),
    ("Fammi un artefatto documento con le notizie di oggi sull'economia italiana", "document", True),
)


def intent_of(text: str):
    """The artifact intent the turn gets (turn_intent first, then proactive with its switch on), or None."""
    from types import SimpleNamespace

    from engine.assistant.artifacts import proactive, turn_intent

    settings = SimpleNamespace(interface=SimpleNamespace(artifact_proactive=True, artifact_proactive_more_kinds=False))
    return turn_intent.for_turn(text, False) or proactive.for_turn(settings, text, False)


def words_check() -> dict:
    """Part 1, in-process: {"requests", "routed", "wrong"}."""
    wrong = [f"{text} -> {(intent_of(text) or {}).get('kind')}" for text, kind, _ in REQUESTS
             if (intent_of(text) or {}).get("kind") != kind]
    return {"requests": len(REQUESTS), "routed": len(REQUESTS) - len(wrong), "wrong": wrong}


def stop_turns(client) -> None:
    """A turn past its time is stopped before the next request (its own staging copy: only this trial's turns)."""
    try:
        client.post("/api/chat-active/all/stop", {})
    except Exception:                                       # noqa: BLE001 - the next row says what happened
        pass


def _source(client, found: dict, kind: str) -> str:
    """The source of the chat's first AppliCE of `kind` ("": none, or not read)."""
    made = next((item for item in found.get("artifacts") or [] if item.get("kind") == kind), None)
    if made is None or not made.get("id"):
        return ""
    content = (client.get(f"/api/artifacts/{made['id']}/source") or {}).get("content")
    return content if isinstance(content, str) else ""


def _chat(client, model: str, text: str, kind: str, timeout_s: float, clock) -> dict:
    started, conversation, error = clock(), None, ""
    first_text = applice = None
    short = ""
    try:
        for event in client.stream_chat({"message": text, "model": model}):
            kind_of_event = event.get("type")
            if kind_of_event == "conversation":
                conversation = (event.get("conversation") or {}).get("id") or conversation
            elif kind_of_event == "token" and first_text is None and str(event.get("text") or "").strip():
                first_text = round(clock() - started, 1)
            elif kind_of_event == "message_end" and (event.get("message") or {}).get("answer_first") and not short:
                short = str((event.get("message") or {}).get("content") or "")
            elif kind_of_event == "attachment" and applice is None and (event.get("file") or {}).get("kind") == "artifact":
                applice = round(clock() - started, 1)
            if clock() - started > timeout_s:
                error = f"past {timeout_s:g} s"
                break
    except Exception as exc:                                # noqa: BLE001 - a failed turn is a row, not a crash
        error = f"{type(exc).__name__}: {exc}"[:200]
    if error:
        stop_turns(client)
    kinds, source = [], ""
    if conversation:
        try:
            found = client.get(f"/api/artifacts?scope=mine&conversation_id={conversation}") or {}
            kinds = [item.get("kind") for item in found.get("artifacts") or []]
            source = _source(client, found, kind) if kind in kinds else ""
        except Exception as exc:                            # noqa: BLE001
            error = error or f"{type(exc).__name__}: {exc}"[:200]
    return {"request": text, "expected": kind, "conversation": conversation, "kinds": kinds, "chars": len(source),
            "first_text_s": first_text, "applice_s": applice, "seconds": round(clock() - started, 1),
            "short": short, "promised": promised(short, text, source), "error": error}


def model_check(client, model: str, timeout_s: float = TURN_TIMEOUT_S, clock=time.monotonic) -> list[dict]:
    """Part 2 on one engine: a row per request (one new chat each)."""
    return [{**_chat(client, model, text, kind, timeout_s, clock), "news": news} for text, kind, news in REQUESTS]


def gist_of(short: str) -> str:
    """The model's part of a short answer: what follows the template line ("" = the template alone)."""
    parts = str(short or "").strip().split("\n\n", 1)
    return parts[1].strip() if len(parts) == 2 else ""


def promised(short: str, request: str, source: str) -> list[int]:
    """[found, words]: the gist's own words (6 letters or more, not in the request) and how many of them (their first
    6 letters) the AppliCE's source has. Reported only."""
    import re

    words = {word for word in re.findall(r"\w{6,}", gist_of(short).lower()) if word not in request.lower()}
    return [sum(1 for word in words if word[:6] in source.lower()), len(words)]


def promised_share(rows: list[dict]) -> float | None:
    """Reported only: the share of the gists' own words found in their AppliCE (None: no gist)."""
    found = sum((row.get("promised") or [0, 0])[0] for row in rows)
    total = sum((row.get("promised") or [0, 0])[1] for row in rows)
    return round(found / total, 2) if total else None


def claims(rows: list[dict]) -> list[str]:
    """The short answers that say more than their request (the engine's own check) or a news one with a gist."""
    from engine.assistant.artifacts.answer_first import gist_problem

    problems = []
    for row in rows:
        gist = gist_of(row.get("short", ""))
        if row.get("news") and gist:
            problems.append(f"{row['request'][:50]}: a gist on a news request")
        elif gist and gist_problem(gist, row["request"]):
            problems.append(f"{row['request'][:50]}: {gist_problem(gist, row['request'])}")
    return problems


def judge(words: dict, off: list[dict] | None, on: list[dict] | None) -> tuple[str, str]:
    problems = []
    if words["routed"] != words["requests"]:
        problems.append(f"only {words['routed']}/{words['requests']} requests are AppliCE turns of their kind: "
                        + "; ".join(words["wrong"])[:300])
    if off is None or on is None:
        return "not_measured", f"the model part did not run (no staging engines); words: {words['routed']}/" \
                               f"{words['requests']}" + (f"; {problems[0]}" if problems else "")
    fast = sum(1 for row in on if row["first_text_s"] is not None and row["first_text_s"] <= FIRST_TEXT_S)
    kind_on = sum(1 for row in on if row["expected"] in row["kinds"])
    kind_off = sum(1 for row in off if row["expected"] in row["kinds"])
    empty = [row["request"][:50] for row in on if row["expected"] in row["kinds"] and not row["chars"]]
    ratios = [b["chars"] / a["chars"] for a, b in zip(off, on) if a["chars"] and b["expected"] in b["kinds"]]
    ratio = round(statistics.median(ratios), 2) if ratios else None
    said = claims(on)
    wait_off = [row["applice_s"] for row in off if row["applice_s"] is not None]
    wait_on = [row["applice_s"] for row in on if row["applice_s"] is not None]
    slower = round(statistics.median(wait_on) / statistics.median(wait_off), 2) if wait_off and wait_on else None
    figure = (f"first text within {FIRST_TEXT_S:g} s: {fast}/{len(on)} on; expected kind: {kind_on}/{len(on)} on, "
              f"{kind_off}/{len(off)} off; size on/off (median): {ratio}; AppliCE wait on/off (median): {slower}; "
              f"short answers saying more than the request: {len(said)}; gist words found in the AppliCE (reported "
              f"only): {promised_share(on)}")
    if fast < len(on):
        problems.append(f"the first text came later than {FIRST_TEXT_S:g} s in {len(on) - fast} request(s)")
    if kind_on < MIN_KIND or kind_on < kind_off:
        problems.append(f"{kind_on}/{len(on)} AppliCE of the expected kind (at least {MIN_KIND} and {kind_off})")
    if empty:
        problems.append(f"{len(empty)} empty AppliCE: " + "; ".join(empty)[:200])
    if ratio is None or ratio < MIN_SIZE_RATIO:
        problems.append(f"the AppliCE lost content (median size on/off {ratio}, at least {MIN_SIZE_RATIO})")
    if said:
        problems.append("short answers saying more than the request: " + "; ".join(said)[:300])
    if slower is None or slower > MAX_SLOWER:
        problems.append(f"the AppliCE came {slower} times as late (at most {MAX_SLOWER})")
    return trial_rule.decide(both=not problems,
                             figure=f"a loss: {'; '.join(problems)} ({figure})" if problems else figure)


def _arm(name: str, sets: tuple[str, ...], args, engine: str) -> list[dict]:
    """The rows of one arm on `engine`, or on its own staging copy (stopped before the next arm starts)."""
    copy = None
    if not engine:
        from trial_staging import BENCH_SETS, StagingCopy

        copy = StagingCopy(f"trials-{args.date}-answer-first-{name}", (*BENCH_SETS, *COMMON_SETS, *sets),
                           args.facts.parent / f"{TRIAL}.{name}.staging.log")
        problem = copy.start()
        if problem:
            copy.stop()
            raise RuntimeError(f"the {name} staging copy did not start: {problem}")
        engine = copy.url
    common.check_engine(engine)
    try:
        return model_check(common.client(engine), args.model)
    finally:
        if copy is not None:
            copy.stop()


def main(argv: list[str] | None = None) -> int:
    parser = common.parser(__doc__.split("\n\n")[0], engine=False)
    parser.add_argument("--engine-off", default="", help="a staging engine with the switch off")
    parser.add_argument("--engine-on", default="", help="a staging engine with the switch on")
    parser.add_argument("--own-staging", action="store_true", help="start its own two staging copies, one at a time")
    parser.add_argument("--date", default=time.strftime("%Y-%m-%d"))
    parser.add_argument("--model", default="qwen3.5:9b")
    parser.add_argument("--out", type=Path, required=True, help="this trial's folder: switch_verdicts.jsonl")
    args = parser.parse_args(argv)
    common.finish_on_sigterm()
    numbers, status, text = {"trial": TRIAL}, "failed", ""
    verdict = standins.verdict(SWITCH, TRIAL, "not_measured", "the trial stopped before its verdict", "")
    try:
        words = numbers["words"] = words_check()
        off = on = None
        if args.own_staging or (args.engine_off and args.engine_on):
            off = numbers["off"] = _arm("off", (f"{SWITCH}=false",), args, args.engine_off)
            on = numbers["on"] = _arm("on", (f"{SWITCH}=true",), args, args.engine_on)
        kind, reason = judge(words, off, on)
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
