"""
ART-R: fifteen fixed artifact requests sent to a RUNNING CarlEgid engine, each in a fresh chat, to measure how often
the local model makes (or changes) the artifact asked for (docs/ARTIFACTS.md §6; the owner, 2026-11-15: artifacts
must work with the local model as they do in Claude). It reproduces the "6/15 -> 13/15" measurement of 2026-11-15, whose
requests were never written down: they are fixed here, before any run.

The cases (CASES): a cover letter with no details (a draft with [placeholders] is expected, not questions), one
request per kind that names an "artefatto" (document, spreadsheet, slides, dashboard, whiteboard, diagram, page,
React, SVG, code), one made through the composer's "Artifact" output choice (artifact_kind, no artifact word), and
three changes of an artifact open beside the chat (the message carries artifact_id as the panel's chip does; the
artifact is created first through POST /api/artifacts): "cambia il titolo", a slide added, a sheet row added.

A case passes (score()) when, with no error:
  made        create: the chat has a new artifact (GET /api/artifacts?conversation_id=)
              edit: the open artifact's current version went up
  no question the answer does not ask the user for missing details instead (asks_details(): an offer made after
              the artifact, "vuoi che aggiunga...?", is not a question for details)
  no error    HTTP 200, no "error" event, the stream ended with "done"
Reported beside it, not part of the pass: kind_ok (a new artifact of the expected kind), seconds, the tools called,
writing_s (seconds from the request to the "artifact_writing" event: what the panel shows first, ART-Q's writing
state).

Safety: the engine URL must be a staging copy or a throwaway engine (scripts/dev/staging.py: ports 8783-8785); the
live instance's ports (8780-8789 but the staging ones) and 8770-8779 are refused. The GPU is shared: the run waits
while a chat is in progress on the live CarlEgid (scripts/training/lora_backend_bench.py's chats_active) and stops
after --max-minutes. Run it under the GPU lock and the staging lock. Permission requests are denied (unattended).
The chats and the artifacts it made are deleted at the end unless --keep.

    python scripts/eval/artifacts_live.py --list
    python scripts/eval/artifacts_live.py --engine http://127.0.0.1:8783 --model qwen3.5:9b [--case cover_letter,...]
        [--max-minutes 40] [--turn-timeout 600] [--json out.json] [--keep]
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts" / "release")]

TITLE = "CarlEgid artifacts eval"
REFUSED_PORTS = set(range(8770, 8780)) | {8780, 8781, 8782, 8786, 8789}   # the source's and the live instance's
TARGET = 13                                   # the 2026-11-15 result after the two fixes (G:001.0272)

# --------------------------------------------------------------------------- #
# The fifteen requests (fixed before any run; Italian, as the owner writes)
# --------------------------------------------------------------------------- #

LETTER = ("# Lettera di presentazione\n\nGentile responsabile delle risorse umane,\n\nvi scrivo per candidarmi al "
          "posto di sviluppatore Python annunciato sul vostro sito.\n\n## Esperienza\n\nHo lavorato cinque anni su "
          "servizi web in Python e FastAPI, curando test automatici, rilasci e documentazione, e ho guidato un "
          "piccolo gruppo di tre persone nella migrazione di un vecchio sistema verso un'architettura più semplice, "
          "con meno errori e tempi di risposta dimezzati.\n\n## Perché voi\n\nApprezzo il vostro lavoro sul software "
          "libero.\n\nCordiali saluti,\n[Nome Cognome]\n")
DECK = ("# Il riciclo della plastica\n\nPerché conviene a tutti\n\n---\n\n# Il problema\n\n- Milioni di tonnellate "
        "ogni anno\n- Gran parte finisce in discarica\n\n---\n\n# Cosa fare\n\n- Separare bene i rifiuti\n- Comprare "
        "meno imballaggi\n")
BUDGET_CSV = "Voce,Euro\nAffitto,700\nBollette,120\nSpesa,350\nTotale,=SUM(B2:B4)\n"

CASES: tuple[dict[str, Any], ...] = (
    {"id": "cover_letter", "expect": "document",
     "message": "Scrivimi un artefatto: una lettera di presentazione per un posto da sviluppatore Python."},
    {"id": "document", "expect": "document",
     "message": "Crea un artefatto documento con una breve guida per preparare il caffè con la moka."},
    {"id": "spreadsheet", "expect": "spreadsheet",
     "message": "Fammi un artefatto foglio di calcolo con il budget mensile di casa: affitto, bollette, spesa, "
                "trasporti e il totale."},
    {"id": "slides", "expect": "slides",
     "message": "Crea un artefatto presentazione di 4 slide sul riciclo della plastica."},
    {"id": "dashboard", "expect": "dashboard",
     "message": "Fammi un artefatto cruscotto con un grafico a barre delle vendite mensili da gennaio a giugno "
                "(inventa i numeri)."},
    {"id": "whiteboard", "expect": "whiteboard",
     "message": "Crea un artefatto lavagna con le idee per organizzare una festa di compleanno."},
    {"id": "mermaid", "expect": "mermaid",
     "message": "Crea un artefatto con il diagramma di flusso del reso di un ordine online."},
    {"id": "page", "expect": "page",
     "message": "Fammi un artefatto pagina HTML con un timer del pomodoro da 25 minuti."},
    {"id": "react", "expect": "react",
     "message": "Crea un artefatto React: una piccola app per la lista della spesa."},
    {"id": "svg", "expect": "svg",
     "message": "Crea un artefatto SVG: il logo di una pasticceria chiamata Dolce Vita."},
    {"id": "code", "expect": "code",
     "message": "Scrivi un artefatto codice con una funzione Python che restituisce i numeri primi fino a n."},
    {"id": "composer_sheet", "expect": "spreadsheet", "artifact_kind": "spreadsheet",
     "message": "Le spese della settimana: lunedì 12 euro, martedì 30, mercoledì 8, giovedì 22, venerdì 15."},
    {"id": "edit_title", "expect": "document",
     "setup": {"kind": "document", "title": "Lettera di presentazione", "files": {"index.md": LETTER}},
     "message": "Cambia il titolo in «Candidatura per sviluppatore Python»."},
    {"id": "edit_slide", "expect": "slides",
     "setup": {"kind": "slides", "title": "Il riciclo della plastica", "files": {"slides.md": DECK}},
     "message": "Aggiungi una slide finale con le conclusioni."},
    {"id": "edit_sheet", "expect": "spreadsheet",
     "setup": {"kind": "spreadsheet", "title": "Budget di casa", "csv": BUDGET_CSV},
     "message": "Aggiungi una riga per l'assicurazione da 80 euro prima del totale."},
)

# --------------------------------------------------------------------------- #
# Scoring (pure: tested without an engine)
# --------------------------------------------------------------------------- #

# A question for the details the request left out (it / en): what the turn note forbids ("do not ask first")
DETAIL_CUES = re.compile(
    r"\b(qual[ei]?|che tipo|quale tipo|potresti|puoi (dirmi|indicarmi|darmi|fornirmi|specificare)|mi (dici|indichi|"
    r"servono|serve)|indicami|dimmi|specifica|fornisci(mi)?|ho bisogno di|preferisci|which|what kind|could you|"
    r"can you (tell|give|provide|share)|please (provide|tell|share|specify)|do you (want|prefer)|i need)\b", re.I)
# An offer made after the work ("vuoi che aggiunga...?", "would you like me to..."): not a question for details
OFFER = re.compile(r"\b(vuoi che|se vuoi|desideri che|posso (anche|aggiungere)|ti serve altro|would you like me|"
                   r"if you (want|like)|shall i|do you want me)\b", re.I)


def asks_details(answer: str) -> bool:
    """True when the answer asks the user for missing details: a question (a sentence ending with "?") with a cue
    for details that is not an offer made after the work."""
    for sentence in re.findall(r"[^.!?\n]*\?", str(answer or "")):
        if DETAIL_CUES.search(sentence) and not OFFER.search(sentence):
            return True
    return False


def score(case: dict, outcome: dict) -> dict:
    """The case's verdict from what the run saw: outcome = {status, errors, done, answer, made (kinds of the new
    artifacts), before, after (the open artifact's versions, edits), seconds, tools}."""
    edit = bool(case.get("setup"))
    made = list(outcome.get("made") or [])
    if edit:
        published = int(outcome.get("after") or 0) > int(outcome.get("before") or 0)
        kind_ok = published
    else:
        published = bool(made)
        kind_ok = case.get("expect") in made
    error = outcome.get("status") != 200 or bool(outcome.get("errors")) or not outcome.get("done")
    asked = asks_details(outcome.get("answer", ""))
    reasons = [why for why, bad in (("nothing published" if not edit else "not edited", not published),
                                    ("asked for details", asked), ("error", error)) if bad]
    return {"id": case["id"], "pass": not reasons, "published": published, "kind_ok": kind_ok, "asked": asked,
            "error": error, "reasons": reasons, "made": made, "seconds": outcome.get("seconds"),
            "tools": outcome.get("tools") or []}


def summary(rows: list[dict]) -> dict:
    """x/n passed, the right kind, the median and slowest turn."""
    seconds = [row["seconds"] for row in rows if isinstance(row.get("seconds"), (int, float))]
    writing = [row["writing_s"] for row in rows if isinstance(row.get("writing_s"), (int, float))]
    return {"passed": sum(row["pass"] for row in rows), "total": len(rows),
            "kind_ok": sum(row["kind_ok"] for row in rows), "asked": sum(row["asked"] for row in rows),
            "errors": sum(row["error"] for row in rows), "target": TARGET,
            "median_s": round(statistics.median(seconds), 1) if seconds else None,
            "max_s": round(max(seconds), 1) if seconds else None,
            "writing_max_s": max(writing) if writing else None, "writing_seen": len(writing),
            "failed": [f"{row['id']}: {', '.join(row['reasons'])}" for row in rows if not row["pass"]]}


def pick(names: str | None) -> list[dict]:
    if not names:
        return list(CASES)
    wanted = [name.strip() for name in names.split(",") if name.strip()]
    known = {case["id"]: case for case in CASES}
    unknown = [name for name in wanted if name not in known]
    if unknown:
        raise SystemExit(f"unknown case(s): {', '.join(unknown)} (see --list)")
    return [known[name] for name in wanted]


def check_engine_url(url: str) -> None:
    """Refuses the live instance's ports and the source project's: the eval writes chats and artifacts."""
    port = urllib.parse.urlsplit(url).port
    if port is None or port in REFUSED_PORTS:
        raise SystemExit(f"{url}: refused, run it on a staging copy (scripts/dev/staging.py, ports 8783-8785)")


# --------------------------------------------------------------------------- #
# The run against an engine (smoke_live.py's HTTP transport: loopback or CARLEGID_TOKEN)
# --------------------------------------------------------------------------- #

def setup_files(setup: dict) -> list[dict]:
    if "csv" in setup:
        from engine.assistant.artifacts.kinds.sheet_model import ENTRY, from_csv
        return [{"path": ENTRY, "content": json.dumps(from_csv(setup["csv"], "Foglio1"), ensure_ascii=False)}]
    return [{"path": path, "content": content} for path, content in setup["files"].items()]


class Runner:
    def __init__(self, transport, model: str | None, effort: str = "normal", language: str = "it",
                 busy: Callable[[], list] = lambda: [], log: Callable[[str], None] = print):
        self.t = transport
        self.model = model
        self.effort = effort
        self.language = language
        self.busy = busy
        self.log = log
        self.chats: list[str] = []
        self.artifacts: list[str] = []

    def wait_for_gpu(self, deadline: float) -> bool:
        """Waits while someone chats on the live CarlEgid; False when the time is up first."""
        while self.busy():
            if time.monotonic() > deadline:
                return False
            self.log("  a chat is in progress on the live CarlEgid: waiting")
            time.sleep(20)
        return True

    def api(self, method: str, path: str, body: Any = None) -> Any:
        status, answer = self.t.call(method, path, body)
        if status != 200:
            raise RuntimeError(f"{method} {path}: HTTP {status} {answer}")
        return answer

    def run_case(self, case: dict) -> dict:
        chat = self.api("POST", "/api/conversations", {"model": self.model, "title": f"{TITLE}: {case['id']}"})["id"]
        self.chats.append(chat)
        open_id, before = None, 0
        if case.get("setup"):
            made = self.api("POST", "/api/artifacts", {"title": case["setup"]["title"], "kind": case["setup"]["kind"],
                                                       "files": setup_files(case["setup"])})
            open_id, before = made["id"], int(made.get("current_version") or 1)
            self.artifacts.append(open_id)
        body = {"conversation_id": chat, "message": case["message"], "attachment_ids": [], "model": self.model,
                "think": False, "effort": self.effort, "language": self.language, "computer_access": True,
                "full_access": False, "plan_mode": False, "freeze_memory": True, "self_note": False}
        if open_id:
            body["artifact_id"] = open_id
        if case.get("artifact_kind"):
            body["artifact_kind"] = case["artifact_kind"]
        tools: list[str] = []
        writing: list[float] = []                 # seconds to the "artifact_writing" event (the panel's first content)
        started = time.monotonic()

        def handle(event: dict) -> None:
            if event.get("type") == "permission_request" and event.get("request_id"):
                self.t.call("POST", f"/api/permissions/{event['request_id']}", {"decision": "deny"})
            elif event.get("type") == "tool_call":
                tools.append(str(event.get("name") or event.get("tool") or "?"))
            elif event.get("type") == "artifact_writing" and not writing:
                writing.append(round(time.monotonic() - started, 2))

        from smoke_live import Turn
        status, events, detail = self.t.stream("POST", "/api/chat", body, handle)
        seconds = round(time.monotonic() - started, 1)
        turn = Turn(status, events, detail)
        listed = self.api("GET", f"/api/artifacts?conversation_id={chat}").get("artifacts") or []
        new = [item for item in listed if item.get("id") != open_id]
        self.artifacts += [item["id"] for item in new if item.get("id")]
        after = int(self.api("GET", f"/api/artifacts/{open_id}").get("current_version") or 0) if open_id else 0
        outcome = {"status": status, "errors": turn.errors + ([detail] if detail else []), "done": turn.done,
                   "answer": turn.answer, "made": [item.get("kind") for item in new], "before": before,
                   "after": after, "seconds": seconds, "tools": tools}
        row = score(case, outcome)
        row["answer"] = turn.answer[:400]
        row["writing_s"] = writing[0] if writing else None
        return row

    def cleanup(self) -> None:
        for artifact in self.artifacts:
            self.t.call("DELETE", f"/api/artifacts/{artifact}")
        for chat in self.chats:
            self.t.call("DELETE", f"/api/conversations/{chat}")


def main(argv: list[str] | None = None, transport=None, busy: Callable[[], list] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ART-R: fifteen artifact requests against a staging engine.")
    parser.add_argument("--engine", default="http://127.0.0.1:8783", help="the staging engine (never the live one)")
    parser.add_argument("--model", default=None, help="the chat model (default: the engine's)")
    parser.add_argument("--effort", default="normal", choices=["fast", "normal", "deep", "heavy"])
    parser.add_argument("--case", default=None, help="comma-separated case ids (default: all fifteen)")
    parser.add_argument("--max-minutes", type=float, default=40.0, help="stop before a new case after this")
    parser.add_argument("--turn-timeout", type=float, default=600.0, help="seconds allowed for one turn")
    parser.add_argument("--json", default=None, help="write the rows and the summary to this file")
    parser.add_argument("--keep", action="store_true", help="keep the chats and the artifacts it made")
    parser.add_argument("--list", action="store_true", help="list the cases and exit")
    args = parser.parse_args(argv)
    if args.list:
        for case in CASES:
            print(f"{case['id']:15} {case['expect']:12} {'edit' if case.get('setup') else 'new '}  {case['message']}")
        return 0
    cases = pick(args.case)
    check_engine_url(args.engine)
    if transport is None:
        from smoke_live import HttpTransport
        transport = HttpTransport(args.engine, timeout=60.0, turn_timeout=args.turn_timeout)
    if busy is None:
        from scripts.training.lora_backend_bench import chats_active as busy
    runner = Runner(transport, args.model, args.effort, busy=busy)
    deadline = time.monotonic() + args.max_minutes * 60
    rows: list[dict] = []
    try:
        for case in cases:
            if time.monotonic() > deadline or not runner.wait_for_gpu(deadline):
                print(f"stopped: {args.max_minutes} minutes reached before {case['id']}")
                break
            try:
                row = runner.run_case(case)
            except RuntimeError as exc:
                row = score(case, {"status": 0, "errors": [str(exc)], "done": False})
            rows.append(row)
            print(f"{'PASS' if row['pass'] else 'FAIL'} {case['id']:15} {row['seconds']} s  made={row['made']} "
                  f"tools={row['tools']} {'; '.join(row['reasons'])}", flush=True)
    finally:
        if not args.keep:
            runner.cleanup()
    result = summary(rows)
    print(f"{result['passed']}/{result['total']} passed (target {TARGET}/15), right kind {result['kind_ok']}, "
          f"asked {result['asked']}, errors {result['errors']}, median {result['median_s']} s, max {result['max_s']} s, "
          f"writing state seen {result['writing_seen']}x, at most {result['writing_max_s']} s")
    if args.json:
        Path(args.json).write_text(json.dumps({"summary": result, "rows": rows, "model": args.model,
                                               "engine": args.engine}, indent=2, ensure_ascii=False),
                                   encoding="utf-8")
    return 0 if len(rows) == len(cases) else 1


if __name__ == "__main__":
    raise SystemExit(main())
