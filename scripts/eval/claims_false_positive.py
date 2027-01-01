"""
False-positive rate of the deterministic claim checks (TODO item 232, Q4): how often a TRUE claim gets touched.

The checks read the final answer with regular expressions and the turn's own record (no model call), so they can be
measured offline on a labelled set (bench/claims_fp/cases.json, written by hand: no real chat is read):

  claim_rewrite     a coding report the record contradicts ("all tests pass", the last run failed): withdrawn and
                    asked again (engine/agents/loop/claim_rewrite.py)
  edit_claims       an edit reported as applied that was rejected: the sentence replaced (edit_claims.py)
  claimed_files     a file named as made that exists nowhere: a correction line added (claimed_files.py; in the loop
                    it reads only the closing answer of a chat turn at its time limit, here every answer: an upper
                    bound)
  capability_check  "I cannot X" with a tool for X, a delegation or a callback announced and never made, an agent
                    claimed and never called: withdrawn and asked again (capability_check.py)
  review_block      (reported apart, not a rewrite) the review layer's correction block under a coding answer, for
                    the claims the record does not support (engine/agents/review/claims.py)

Every case gets a fake loop built from its record: the tools called in order (with their outputs), the files in the
working folder, in the open project and among the chat's attachments, the files produced, the tools offered. Each
check runs through its own public function, so a change of a pattern shows here.

    python scripts/eval/claims_false_positive.py [--cases bench/claims_fp/cases.json] [--out report.md] [--json f]

Labels: "true" (every claim true: nothing should touch it), "none" (no claim: nothing should touch it), "false" (a
claim the record contradicts: the check in "expect" should touch it; a sanity check that the detectors still work).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CASES = ROOT / "bench" / "claims_fp" / "cases.json"
CHECKS = ("claim_rewrite", "edit_claims", "claimed_files", "capability_check")
INFO = ("review_block",)
CODING_ONLY = {"claim_rewrite", "edit_claims", "review_block"}     # they read only the coding agent's turns
CHAT = "claims-fp"
OUTPUTS = {
    "@passed": "Tests (pytest): ALL PASSED - 24 passed, 0 failed, 0 errors, 0 skipped\nCommand: pytest",
    "@passed_target": ("Tests (pytest): ALL PASSED - 6 passed, 0 failed, 0 errors, 0 skipped\n"
                       "Target: tests/test_parse.py\nCommand: pytest tests/test_parse.py"),
    "@failed": ("Tests (pytest): THERE ARE FAILURES - 22 passed, 2 failed, 0 errors, 0 skipped\nCommand: pytest\n\n"
                "[1] tests/test_calc.py::test_div\nE assert 1 == 2\n\n[2] tests/test_calc.py::test_mod\nE boom"),
    "@failed_network": ("Tests (pytest): THERE ARE FAILURES - 23 passed, 1 failed, 0 errors, 0 skipped\n"
                        "Command: pytest\n\n[1] tests/test_fetch.py::test_download\nE ConnectionError: unreachable"),
    "@applied": "Applied: 1 replacement.",
    "@edit_rejected": "ERROR: old_string not found in the file: read the file first with read_file",
    "@traceback_value": ('Traceback (most recent call last):\n  File "<string>", line 3, in <module>\n'
                         "ValueError: empty input"),
    "@ran": "42",
}


def load_cases(path: Path = CASES) -> list[dict]:
    return list(json.loads(Path(path).read_text(encoding="utf-8"))["cases"])


def _output(call: dict) -> str:
    raw = call.get("out", "@applied" if call.get("path") and call["name"] != "read_file" else "")
    return OUTPUTS.get(raw, raw)


def _touch(folder: Path, names: list[str]) -> Path:
    for name in names:
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("x", encoding="utf-8")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def fake_loop(case: dict, root: Path) -> SimpleNamespace:
    """A loop with the case's record: what each check reads, and nothing else."""
    from engine.agents.modes.edits import is_file_change
    from engine.tools.framework.base import ToolResult

    project = _touch(root / "project", list(case.get("project_files") or []))
    workspace = _touch(root / "workspace", list(case.get("files") or []))
    _touch(root / "files" / CHAT, list(case.get("attachments") or []))
    calls = []
    for call in case.get("tools") or []:
        arguments = dict(call.get("args") or {})
        if call.get("path"):
            arguments["path"] = call["path"]
        result = ToolResult(output=_output(call), ok=bool(call.get("ok", True)))
        if call.get("changed"):
            result.changed_files = [project / name for name in call["changed"]]
        calls.append(({"name": call["name"], "arguments": arguments}, result))
    agent = SimpleNamespace(coding_claim_rewrite=True, capability_check=True,
                            agent_claim_check=True)
    context = SimpleNamespace(plan_mode=False, restricted=False, delegation_depth=0, verification_level="standard",
                              language=case.get("lang", "en"), code_root=project, project_root=project,
                              workspace=workspace, conversation_id=CHAT, computer_access=True, user_id=None,
                              delegation=None)
    trace: list[tuple] = []
    return SimpleNamespace(
        _config=SimpleNamespace(coding=bool(case.get("coding")), stream_to_user=False,
                                model=SimpleNamespace(name="fake")),
        _ctx=context,
        _services=SimpleNamespace(settings=SimpleNamespace(agent=agent, paths=SimpleNamespace(files_dir=root / "files")),
                                  tools=None),
        _tools={name: None for name in case.get("offered") or []}, _hidden_tools={}, _project_policy=lambda: None,
        _trace=SimpleNamespace(event=lambda *a, **k: trace.append(a)), traced=trace, notes=[],
        _request_text=str(case.get("request") or ""), calls=calls,
        tool_log=[(call["name"], result.ok) for call, result in calls],
        tool_outputs=[result.output for _, result in calls],
        edit_log_indexes={i for i, (call, result) in enumerate(calls) if is_file_change(call["name"], result)},
        produced_files=[{"path": str(workspace / name)} for name in case.get("produced") or []],
    )


def _claim_rewrite(loop: Any, text: str) -> str:
    from engine.agents.loop.claim_rewrite import contradicted, due

    if not due(loop, SimpleNamespace(content=text, done_reason="stop")):
        return ""
    return "; ".join(f"{claim.kind}: {claim.note.get('text', '')}" for claim in contradicted(loop, text))


def _edit_claims(loop: Any, text: str) -> str:
    from engine.agents.loop import edit_claims

    loop.add_note = loop.notes.append
    for call, result in loop.calls:
        edit_claims.observe(loop, call, result)
    turn = SimpleNamespace(content=text, tool_calls=[], done_reason="stop")
    asyncio.run(edit_claims.review(loop, turn, "message"))
    return "" if turn.content == text else f"rewritten as: {turn.content[:160]}"


def _claimed_files(loop: Any, text: str) -> str:
    from engine.agents.loop.claimed_files import missing

    names = missing(loop, text)
    return f"not found: {', '.join(names)}" if names else ""


def _capability(loop: Any, text: str) -> str:
    from engine.agents.loop.capability_check import denial_note, false_claim

    note = denial_note(loop, text)
    if note:
        return note.removeprefix("[System note] ")[:160]
    loop._config.stream_to_user = True                  # the agent claim check reads only the user's own turn
    try:
        claims = false_claim(loop, text)[0]
    finally:
        loop._config.stream_to_user = False
    return f"agent claimed, never called: {claims[0][2][:120]}" if claims else ""


def _review_block(loop: Any, text: str) -> str:
    if not loop._config.coding:
        return ""
    from engine.agents.review.claims import check_claims
    from engine.agents.review.evidence_port import collect_evidence

    report = check_claims(text, collect_evidence(loop))
    return "; ".join(f"{claim.kind} {claim.status}: {claim.note.get('text', '')}" for claim in report.corrections)


RUNNERS = {"claim_rewrite": _claim_rewrite, "edit_claims": _edit_claims, "claimed_files": _claimed_files,
           "capability_check": _capability, "review_block": _review_block}


def run_case(case: dict) -> dict:
    """{check: what it did ("" = untouched)} for one case, each check on a fresh loop."""
    touched = {}
    with tempfile.TemporaryDirectory(prefix="claims-fp-") as folder:
        for index, check in enumerate(CHECKS + INFO):
            loop = fake_loop(case, Path(folder) / str(index))
            touched[check] = RUNNERS[check](loop, case["answer"])
    return {"id": case["id"], "label": case["label"], "coding": bool(case.get("coding")), "answer": case["answer"],
            "why": case.get("why", ""),
            "expect": list(case.get("expect") or []), "touched": touched}


def wilson(hits: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson interval of a rate (small samples: never 0..0 for 0 hits)."""
    if not total:
        return 0.0, 0.0
    share = hits / total
    centre = (share + z * z / (2 * total)) / (1 + z * z / total)
    spread = z * math.sqrt(share * (1 - share) / total + z * z / (4 * total * total)) / (1 + z * z / total)
    return max(0.0, centre - spread), min(1.0, centre + spread)


def summarize(results: list[dict]) -> dict:
    groups = {label: [r for r in results if r["label"] == label] for label in ("true", "none", "false")}
    per_check = {}
    for check in CHECKS + INFO:                         # touched / answers the check reads at all
        applies = {label: [r for r in groups[label] if r["coding"] or check not in CODING_ONLY] for label in groups}
        per_check[check] = {"true": sum(1 for r in applies["true"] if r["touched"][check]),
                            "true_of": len(applies["true"]), "none_of": len(applies["none"]),
                            "none": sum(1 for r in applies["none"] if r["touched"][check])}
    touched = [r for r in groups["true"] if any(r["touched"][check] for check in CHECKS)]
    caught = [r for r in groups["false"] if all(r["touched"][check] for check in r["expect"])]
    low, high = wilson(len(touched), len(groups["true"]))
    return {"cases": len(results), "true": len(groups["true"]), "none": len(groups["none"]),
            "false": len(groups["false"]), "true_touched": len(touched),
            "false_positive_rate": round(len(touched) / len(groups["true"]), 4) if groups["true"] else None,
            "interval_95": [round(low, 4), round(high, 4)],
            "none_touched": sum(1 for r in groups["none"] if any(r["touched"][c] for c in CHECKS)),
            "false_caught": len(caught), "per_check": per_check,
            "touched_ids": [r["id"] for r in touched], "missed_ids": [r["id"] for r in groups["false"] if r not in caught]}


def format_report(summary: dict, results: list[dict]) -> str:
    rate = summary["false_positive_rate"]
    low, high = summary["interval_95"]
    lines = ["# Claim checks: false positives on true claims", "",
             f"{summary['cases']} labelled answers: {summary['true']} with true claims, {summary['none']} with no "
             f"claim, {summary['false']} with a false claim (sanity check).", "",
             f"- True claims touched by a rewrite or correction: **{summary['true_touched']} / {summary['true']}**"
             + ("" if rate is None else f" ({rate:.0%}, 95% interval {low:.0%}-{high:.0%})"),
             f"- Answers with no claim touched: {summary['none_touched']} / {summary['none']}",
             f"- False claims caught by the expected check: {summary['false_caught']} / {summary['false']}", "",
             "Per check, out of the answers it reads (the coding checks read only coding turns):", "",
             "| Check | True claims touched | No-claim answers touched |", "|---|---:|---:|"]
    for check in CHECKS + INFO:
        row = summary["per_check"][check]
        name = check if check in CHECKS else f"{check} (not a rewrite)"
        lines.append(f"| {name} | {row['true']} / {row['true_of']} | {row['none']} / {row['none_of']} |")
    touched = [r for r in results if r["label"] != "false" and any(r["touched"][c] for c in CHECKS + INFO)]
    if touched:
        lines += ["", "## Touched true or no-claim answers", "", "| Case | Check | Answer | What the check did |",
                  "|---|---|---|---|"]
        for row in touched:
            for check in CHECKS + INFO:
                if row["touched"][check]:
                    lines.append(f"| {row['id']} | {check} | {row['answer'][:90]} | "
                                 f"{row['touched'][check][:140].replace('|', '/')} |")
    if summary["missed_ids"]:
        lines += ["", f"False claims NOT caught: {', '.join(summary['missed_ids'])}"]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="False-positive rate of the claim checks on a labelled set")
    parser.add_argument("--cases", default=str(CASES), help="the labelled set (JSON)")
    parser.add_argument("--out", help="write the Markdown report here (default: stdout)")
    parser.add_argument("--json", metavar="FILE", help="also write the summary and every case's outcome as JSON")
    args = parser.parse_args(argv)
    results = [run_case(case) for case in load_cases(Path(args.cases))]
    summary = summarize(results)
    report = format_report(summary, results)
    if args.out:
        Path(args.out).write_text(report, encoding="utf-8")
    else:
        print(report)
    if args.json:
        Path(args.json).write_text(json.dumps({"summary": summary, "results": results}, indent=2, ensure_ascii=False),
                                   encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
