"""
The blueprints from the command line (run in the project, or pass --project):

    python -m engine.coding.blueprint draft "Export the report as PDF" [--intent "..."]
    python -m engine.coding.blueprint audit <slug> [--run-commands]    exit 2 = a stop finding, 1 = a high one
    python -m engine.coding.blueprint trace [<slug>]                   needs -> code and proofs; orphans; drift
    python -m engine.coding.blueprint proofs <slug> [--tests-dir DIR]  failing skeletons for unproved scenarios
    python -m engine.coding.blueprint prove <slug> [--need N-01 ...]   run the proofs, settle what passed
    python -m engine.coding.blueprint status                           every blueprint: needs, settled, findings
    python -m engine.coding.blueprint facts [--budget 4000]            what already exists, for a prompt
    python -m engine.coding.blueprint schema <part>                    a part's JSON schema

Every command takes --json for machine-readable output.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from engine.coding.blueprint import facts as existing, proofs as proving, review as reviewing, store
from engine.coding.blueprint import trace as tracing
from engine.coding.blueprint.model import SCHEMAS


def _out(args, data: dict, text: str) -> None:
    print(json.dumps(data, indent=1, ensure_ascii=False) if args.json else text)


def _draft(args) -> int:
    blueprint = store.draft(args.project, args.title, args.intent or "")
    _out(args, {"slug": blueprint.slug, "path": str(store.path_of(args.project, blueprint.slug))},
         f"blueprint {blueprint.slug}: {store.path_of(args.project, blueprint.slug)}")
    return 0


def _audit(args) -> int:
    done = reviewing.review(args.project, args.slug, args.run_commands)
    report = done.report
    lines = [f"{args.slug}: {report.coverage['needs']} needs, {report.coverage['with_steps']} with steps, "
             f"{report.coverage['with_proofs']} with proofs, {report.coverage['settled']} settled"]
    lines += [f"  [{item.severity}] {item.code} {item.subject}: {item.message}" for item in report.findings]
    lines += [f"  wave {number}: {' '.join(wave)}" for number, wave in enumerate(report.waves, 1)]
    lines.append(f"  ({sum(done.millis.values()):.1f} ms: {', '.join(f'{k} {v}' for k, v in done.millis.items())})")
    _out(args, done.to_dict(), "\n".join(lines))
    return 2 if report.counts.get("stop") else 1 if report.counts.get("high") else 0


def _trace(args) -> int:
    trace = tracing.index(args.project)
    slugs = [args.slug] if args.slug else store.slugs(args.project)
    blueprints = [store.load(args.project, slug) for slug in slugs]
    data, lines = {"blueprints": {}, "files": trace.files, "read": trace.read}, []
    for blueprint in blueprints:
        view = trace.view(blueprint.slug)
        drifted = tracing.drift(args.project, blueprint, view)
        entry = {need.id: {"code": [p.to_dict() for p in view.code.get(need.id, [])],
                           "proofs": [p.to_dict() for p in view.proofs.get(need.id, [])],
                           "drift": drifted.get(need.id, [])} for need in blueprint.needs}
        data["blueprints"][blueprint.slug] = entry
        lines.append(blueprint.slug)
        for need_id, item in entry.items():
            lines.append(f"  {need_id}: {len(item['code'])} code, {len(item['proofs'])} proofs"
                         + (f"; drift: {'; '.join(item['drift'])}" if item["drift"] else ""))
    orphans = tracing.orphans(trace, [store.load(args.project, s) for s in store.slugs(args.project)])
    data["orphans"] = [place.to_dict() for place in orphans]
    lines += [f"  orphan tag: {place.path}:{place.line}" for place in orphans]
    lines.append(f"({trace.files} files, {trace.read} read)")
    _out(args, data, "\n".join(lines))
    return 0


def _proofs(args) -> int:
    blueprint = store.load(args.project, args.slug)
    made = proving.skeletons(args.project, blueprint, tests_dir=args.tests_dir)
    _out(args, {"path": made.path, "added": made.added, "present": made.present},
         f"{made.path}: {len(made.added)} skeletons added, {len(made.present)} scenarios already proved")
    return 0


def _prove(args) -> int:
    blueprint = store.load(args.project, args.slug)
    trace = tracing.index(args.project)
    nodes = proving.nodes_of(trace, blueprint, args.need or None)
    ran = proving.run(args.project, [node for items in nodes.values() for node in items], args.python)
    states = proving.settle(args.project, blueprint, trace, ran, args.need or None)
    _out(args, {"states": states, "seconds": ran.seconds, "returncode": ran.returncode},
         "\n".join(f"  {need}: {state}" for need, state in states.items()) + f"\n({ran.seconds:.1f} s)")
    return 0 if all(state == "settled" for state in states.values()) else 1


def _status(args) -> int:
    rows, data = [], {}
    for slug in store.slugs(args.project):
        done = reviewing.review(args.project, slug)
        data[slug] = {"states": done.states, "counts": done.report.counts}
        settled = sum(state == "settled" for state in done.states.values())
        rows.append(f"{slug}: {settled}/{len(done.states)} settled; findings {done.report.counts}")
    _out(args, data, "\n".join(rows) or "no blueprint in this project")
    return 0


def _facts(args) -> int:
    found = existing.scan(args.project)
    _out(args, {"modules": [item.to_dict() for item in found]}, existing.render(found, args.budget))
    return 0


def _schema(args) -> int:
    print(json.dumps(SCHEMAS[args.part], indent=1))
    return 0


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="python -m engine.coding.blueprint", description="Feature blueprints")
    top.add_argument("--project", type=Path, default=Path.cwd())
    top.add_argument("--json", action="store_true")
    commands = top.add_subparsers(dest="command", required=True)
    made = commands.add_parser("draft")
    made.add_argument("title")
    made.add_argument("--intent")
    checked = commands.add_parser("audit")
    checked.add_argument("slug")
    checked.add_argument("--run-commands", action="store_true")
    commands.add_parser("trace").add_argument("slug", nargs="?")
    skeleton = commands.add_parser("proofs")
    skeleton.add_argument("slug")
    skeleton.add_argument("--tests-dir", default=proving.TESTS_DIR)
    run = commands.add_parser("prove")
    run.add_argument("slug")
    run.add_argument("--need", action="append")
    run.add_argument("--python")
    commands.add_parser("status")
    commands.add_parser("facts").add_argument("--budget", type=int, default=4000)
    commands.add_parser("schema").add_argument("part", choices=sorted(SCHEMAS))
    return top


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    handlers = {"draft": _draft, "audit": _audit, "trace": _trace, "proofs": _proofs, "prove": _prove,
                "status": _status, "facts": _facts, "schema": _schema}
    try:
        return handlers[args.command](args)
    except store.BlueprintError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3


__all__ = ["main", "parser"]
