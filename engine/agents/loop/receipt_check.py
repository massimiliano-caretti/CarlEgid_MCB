"""
The receipts of a call checked before the model sees its result (SG-2, agent.verified_results; the receipts and
their probes: engine/tools/framework/receipts.py, receipt_probes.py).

  after_call(loop, call, result)   a successful result with receipts (ToolResult.receipts, or its files under the
                                   tool's file_receipts declaration): every probe runs, bounded in time. All pass:
                                   nothing changes, no token. One fails: the result becomes a failure with the
                                   evidence ("found Y (claimed: X)"), its files that failed and its success cards go,
                                   and the failure is kept for the final answer. Not verified in time: one line says
                                   so under the output (honest, neither a pass nor a failure).
  counts(loop)                     the receipts probed in the turn: passed / failed / unknown (EV-3's label)
  failed_tools(loop)               the tools of this turn whose receipt failed (failure_report: an open failure even
                                   when other calls ran after it)
  told(loop, text, failed)         every failure is a failed receipt the answer speaks of with a negation
  claimed(loop, text, failed)      the failed receipts the answer still tells as done: a sentence with a word of
                                   success for that kind of action ("fatto", "ho inviato", "pushed"...) and no
                                   negation or failure word in it (failure_report.unreported: the rewrite, then the
                                   code's closing line)

A call without receipts returns at the first test: zero cost. The read-back of the result's files
(result_checks.read_back) stays the first check of every result.
"""

from __future__ import annotations

import re
import time
from typing import Any

from engine.tools.framework.base import ERROR_EXECUTION, ToolResult
from engine.tools.framework.receipts import FAIL, FILE_WRITTEN, UNKNOWN, file_receipts

REPORT_CHARS = 300
EVIDENCE = ("the effect is not there: {evidence}. The tool reported success, but its effect was checked: nothing of "
            "this step can be told as done; fix it (another call, another way) or tell the person plainly what is "
            "missing.\nThe tool's report was: {report}")
NOT_VERIFIED = "[Not verified] {items}: say it could not be confirmed, never that it is certain."

# Multilingual model-output data (it, en, fr, de, es): a sentence that tells an action as done
DONE = re.compile(r"\b(?:fatto|completat\w*|tutto pronto|ecco fatto|done|completed|all set|finished|fait|termin[ée]\w*|"
                  r"erledigt|fertig|hecho|listo|completad\w*)\b|✅|✔", re.IGNORECASE)
DONE_BY_KIND = {
    "file_written": r"creat\w*|scritt\w*|salvat\w*|generat\w*|pront\w*|created|written|saved|generated|ready|"
                    r"cr[ée]{2}\w*|[ée]crit\w*|enregistr\w*|erstellt|geschrieben|gespeichert|cread\w*|guardad\w*|"
                    r"generad\w*",
    "file_deleted": r"eliminat\w*|cancellat\w*|rimoss\w*|deleted|removed|supprim\w*|gel[öo]scht|entfernt|"
                    r"borrad\w*|eliminad\w*",
    "dir_created": r"creat\w*|created|cr[ée]{2}\w*|erstellt|cread\w*",
    "service_restarted": r"riavviat\w*|ripartit\w*|restarted|running|red[ée]marr\w*|neu gestartet|reiniciad\w*",
    "http_ok": r"attiv\w*|in esecuzione|raggiungibile|running|online|actif|l[äa]uft|activo|funcionando",
    "process_running": r"avviat\w*|in esecuzione|attiv\w*|started|running|d[ée]marr\w*|gestartet|l[äa]uft|"
                       r"iniciad\w*|arrancad\w*",
    "calendar_event": r"aggiunt\w*|inserit\w*|segnat\w*|fissat\w*|added|scheduled|booked|ajout\w*|planifi\w*|"
                      r"hinzugef[üu]gt|eingetragen|a[ñn]adid\w*|agendad\w*|programad\w*",
    "scheduled_task": r"programmat\w*|pianificat\w*|impostat\w*|scheduled|set|planifi\w*|geplant|programad\w*",
    "message_sent": r"inviat\w*|mandat\w*|spedit\w*|sent|delivered|envoy\w*|gesendet|verschickt|enviad\w*",
    "setting_saved": r"salvat\w*|impostat\w*|saved|set|enregistr\w*|gespeichert|guardad\w*",
    "git_pushed": r"push\w*|caricat\w*|inviat\w*|pubblicat\w*|uploaded|envoy\w*|hochgeladen|subid\w*",
    "git_committed": r"commit\w*|registrat\w*|salvat\w*",
    "artifact_published": r"pubblicat\w*|aggiornat\w*|creat\w*|published|updated|created|publi[ée]\w*|"
                          r"ver[öo]ffentlicht|publicad\w*",
}
DONE_WORDS = {kind: re.compile(rf"\b(?:{words})\b", re.IGNORECASE) for kind, words in DONE_BY_KIND.items()}
NEGATED = re.compile(r"\b(?:non|not|no|never|mai|nessun\w*|pas|nicht|kein\w*|nunca|ningún)\b|n['’]t\b|"
                     r"\b(?:failed|fallit\w*|errore|error|problem\w*|purtroppo|unfortunately|however|ma)\b",
                     re.IGNORECASE)
SENTENCE = re.compile(r"(?<=[.!?;:\n])\s+|\n+")


def _enabled(loop: Any) -> bool:
    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    return getattr(agent, "verified_results", True) is True


def _failures(loop: Any) -> list[tuple[str, str, str]]:
    """(tool, kind, evidence) of every receipt that failed in this turn."""
    return loop.__dict__.setdefault("_receipt_failures", [])


def _receipts(loop: Any, call: dict, result: ToolResult) -> list:
    tool = loop._tools.get(call["name"]) or loop._hidden_tools.get(call["name"])
    declared = getattr(tool, "file_receipts", "") if tool is not None else ""
    return [*(result.receipts or ()), *(file_receipts(declared, list(result.files)) if declared else ())]


async def after_call(loop: Any, call: dict, result: ToolResult) -> None:
    """The receipts of one call checked (module docstring)."""
    if not result.ok or not (result.receipts or result.files) or not _enabled(loop):
        return
    receipts = _receipts(loop, call, result)
    if not receipts:
        return
    started = time.perf_counter()
    from engine.tools.framework import receipt_probes  # loaded at the first receipt, not at start-up
    outcomes = await receipt_probes.verify(receipts, loop._ctx)
    failed = [outcome for outcome in outcomes if outcome.status == FAIL]
    unknown = [outcome for outcome in outcomes if outcome.status == UNKNOWN]
    tally = loop.__dict__.setdefault("_receipt_counts", {"passed": 0, "failed": 0, "unknown": 0})
    tally["passed"] += len(outcomes) - len(failed) - len(unknown)
    tally["failed"] += len(failed)
    tally["unknown"] += len(unknown)
    loop._trace.event("receipt", f"{call['name']}: {len(outcomes)} checked in "
                      f"{receipt_probes.elapsed_ms(started)} ms, {len(failed)} failed, {len(unknown)} not verified",
                      problem=bool(failed))
    if failed:
        evidence = "; ".join(f"{item.found} (claimed: {item.receipt.said()})" for item in failed)
        report = " ".join(str(result.output or "").split())[:REPORT_CHARS]
        missing = {item.receipt.target for item in failed if item.receipt.kind == FILE_WRITTEN}
        result.output, result.ok, result.error_kind = ToolResult.failure(
            EVIDENCE.format(evidence=evidence, report=report)).output, False, ERROR_EXECUTION
        result.files = [path for path in result.files if str(path) not in missing]
        result.cards, result.preview = None, None             # a "pushed" / "published" card would say otherwise
        _failures(loop).extend((call["name"], item.receipt.kind, item.found) for item in failed)
    elif unknown:
        items = "; ".join(f"{item.receipt.said()} ({item.found})" for item in unknown)
        result.output = f"{result.output}\n{NOT_VERIFIED.format(items=items)}"


def counts(loop: Any) -> dict[str, int]:
    """The receipts probed in this turn: passed / failed / unknown (EV-3's evidence label reads them)."""
    return dict(getattr(loop, "__dict__", {}).get("_receipt_counts") or {})


def failed_tools(loop: Any) -> set[str]:
    return {name for name, _, _ in loop.__dict__.get("_receipt_failures", ())}


def _sentences(text: str) -> list[str]:
    return [sentence for sentence in SENTENCE.split(text or "") if sentence.strip()]


def told(loop: Any, text: str, failed: list[tuple[str, str]]) -> bool:
    """Every failure of `failed` is a failed receipt the answer speaks of with a negation ("l'email non è stata
    inviata", "the push did not land"): told, even without a word of failure_report.TOLD."""
    kinds: dict[str, set[str]] = {}
    for name, kind, _ in loop.__dict__.get("_receipt_failures", ()):
        kinds.setdefault(name, set()).add(kind)
    negated = [sentence for sentence in _sentences(text) if NEGATED.search(sentence)]
    return bool(failed) and all(
        name in kinds and any(DONE_WORDS[kind].search(sentence) for kind in kinds[name] if kind in DONE_WORDS
                              for sentence in negated)
        for name, _ in failed)


def _claims_done(text: str, kind: str) -> bool:
    words = DONE_WORDS.get(kind)
    for sentence in _sentences(text):
        if NEGATED.search(sentence):
            continue
        if DONE.search(sentence) or (words is not None and words.search(sentence)):
            return True
    return False


def claimed(loop: Any, text: str, failed: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """The open failures (failure_report) whose failed receipt the answer still tells as done."""
    open_names = {name for name, _ in failed}
    told = {name for name, kind, _ in loop.__dict__.get("_receipt_failures", ())
            if name in open_names and _claims_done(text, kind)}
    return [(name, error) for name, error in failed if name in told]


__all__ = ["EVIDENCE", "NOT_VERIFIED", "after_call", "claimed", "counts", "failed_tools", "told"]
