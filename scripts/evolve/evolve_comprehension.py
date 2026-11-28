"""
Offline tuning of CarlEgid's COMPREHENSION prompts (TODO P22): the harness evolution of scripts/evolve/evolve_harness.py
applied to the model-facing texts of the Intent Contract instead of the coding settings. Proposal only.

What varies: the allow-listed texts of engine/agents/prompts/prompt_overrides.py (OVERRIDABLE): the requirements / contract
extraction request (requirements.EXTRACTION_REQUEST[_CONTRACT]) and the clarification lines of the Intent section
(intent/contract.py: clarify first, what the question covers, propose a default, assume, unknowns). The candidates
of every key are the built-in text (baseline) plus the curated variants of bench/comprehension_prompts.yaml, all
validated first (placeholders, parser markers, length; see validate_override). A search variant is a choice of one
candidate per key: evolve_harness's mutation (1..max_changes keys get another candidate) and crossover.

How a variant runs: evolve_harness's staging engine (own ports, fresh data folder, channels off, CARLEGID_STAGING=1)
with `staging.prompt_overrides` in its own configuration file; scripts/eval/run_comprehension_eval.py (P1) runs the cases
of one split against it (--json; temporary chats, freeze_memory) and the engine is stopped again. The live engine
(8770 / 8771) is never used and its configuration never carries overrides. A busy GPU is refused before anything
starts (and by the eval itself, unless --allow-busy-gpu).

No overfitting: the cases are split once, by a stable hash of the case id, into TRAIN (70%) and HELD-OUT (30%),
stratified by category (every category with two or more cases is in both). The search (generations, successive
halving, evolve_harness's paired bootstrap guard) sees only TRAIN. The best adoptable variant ("better" or
"faster" beyond the noise on TRAIN) is then run once on HELD-OUT against the baseline with the same repeats, and it
is proposed only when HELD-OUT confirms it: the pass-rate difference is significantly above 0 ("better"), or at
least not lower (mean >= 0 and interval above -pass_tolerance: "consistent"; a "faster" winner must also be
faster there). Worse, inconclusive or missing held-out evidence: nothing is proposed.

Output (data/evolve_comprehension/<session>/): report.md (splits, candidate texts, train table, held-out check,
verdict); when confirmed also proposal.yaml (the winning texts) and proposal.patch (a unified diff of the engine
source files with the new constants). NOTHING is changed in the engine: the user reviews and applies the patch by
hand (git apply), runs the tests and the live comprehension eval again.

Usage (CarlEgid should be idle: the staging engine shares Ollama and the GPU):
    python scripts/evolve/evolve_comprehension.py --dry-run                               # candidates + splits, no model
    python scripts/evolve/evolve_comprehension.py --list-candidates
    python scripts/evolve/evolve_comprehension.py --session c1 --model qwen3.5:9b --population 4 --generations 2 \\
        --max-repeats 2 --max-task-runs 400 --max-hours 10
    python scripts/evolve/evolve_comprehension.py --session c1 ...same options...        # resume after a stop / budget end
    python scripts/evolve/evolve_comprehension.py --session c1 --report-only             # rebuild report and proposal
    python scripts/evolve/evolve_comprehension.py --key clarify_first --key assume ...   # only some texts
    python scripts/evolve/evolve_comprehension.py --category clarify,no_question,autonomous ...   # only some cases
    git apply --check data/evolve_comprehension/c1/proposal.patch && git apply data/evolve_comprehension/c1/proposal.patch
"""

from __future__ import annotations

import argparse
import ast
import difflib
import hashlib
import importlib
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import yaml

SCRIPTS_DIR = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(SCRIPTS_DIR / kind) for kind in ("bench", "eval", "evolve")]   # the scripts it imports
import evolve_harness as EH  # noqa: E402
import run_comprehension_eval as RCE  # noqa: E402

PROJECT_DIR = EH.PROJECT_DIR
from engine.agents.prompts import prompt_overrides as PO  # noqa: E402

VARIANTS_FILE = PROJECT_DIR / "bench" / "comprehension_prompts.yaml"
OUT_DIR = PROJECT_DIR / "data" / "evolve_comprehension"
EVAL_SCRIPT = SCRIPTS_DIR / "eval" / "run_comprehension_eval.py"
TRAIN_FRACTION = 0.7
DEFAULT_SALT = "p22"
NAME = re.compile(r"[a-z0-9][a-z0-9_]*")
SETTING_PREFIX = "staging.prompt_overrides."
LITERAL_WIDTH = 100                                 # characters of one string literal line in the patch
EVAL_RESERVED = ("--engine", "--json", "--label", "--case-id", "--category", "--smoke", "--list", "--validate",
                 "--regrade", "--cases", "--persistent", "--keep", "--allow-busy-gpu", "--model", "--effort")


# --------------------------------------------------------------------------- #
# Candidates
# --------------------------------------------------------------------------- #

def default_texts(keys: list[str] | None = None) -> dict[str, str]:
    """The built-in text of every allow-listed key (read from the engine module that uses it)."""
    texts = {}
    for key in keys or sorted(PO.OVERRIDABLE):
        spec = PO.OVERRIDABLE[key]
        texts[key] = getattr(importlib.import_module(spec.module), spec.constant)
    return texts


def load_candidates(path: Path = VARIANTS_FILE, only: list[str] | None = None) -> dict[str, dict[str, str]]:
    """key -> {variant name: text}, every text validated (ValueError listing every problem otherwise)."""
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    variants = raw.get("variants") if isinstance(raw, dict) else None
    if not isinstance(variants, dict):
        raise ValueError(f"{path}: a 'variants' mapping is needed")
    problems: list[str] = []
    unknown = [key for key in only or [] if key not in PO.OVERRIDABLE]
    if unknown:
        raise ValueError(f"unknown key(s): {', '.join(unknown)} (allowed: {', '.join(sorted(PO.OVERRIDABLE))})")
    defaults = default_texts()
    candidates: dict[str, dict[str, str]] = {}
    for key, named in variants.items():
        key = str(key)
        if key not in PO.OVERRIDABLE:
            problems.append(f"{key}: not an overridable prompt (allowed: {', '.join(sorted(PO.OVERRIDABLE))})")
            continue
        if only and key not in only:
            continue
        if not isinstance(named, dict) or not named:
            problems.append(f"{key}: a mapping of named variants is needed")
            continue
        seen_texts: dict[str, str] = {}
        for name, text in named.items():
            name = str(name)
            if not NAME.fullmatch(name):
                problems.append(f"{key}.{name}: the name must be a lowercase identifier")
                continue
            problem = PO.validate_override(key, text)
            if problem:
                problems.append(f"{key}.{name}: {problem}")
                continue
            if text == defaults[key]:
                problems.append(f"{key}.{name}: identical to the built-in text (the baseline)")
                continue
            if text in seen_texts:
                problems.append(f"{key}.{name}: same text as {key}.{seen_texts[text]}")
                continue
            seen_texts[text] = name
            candidates.setdefault(key, {})[name] = text
    if problems:
        raise ValueError("\n".join(problems))
    if not candidates:
        raise ValueError("no candidate to try")
    return candidates


def knobs_of(candidates: dict[str, dict[str, str]]) -> dict[str, EH.Knob]:
    """One evolve_harness knob per key: "" (the built-in text) or a variant name."""
    return {key: EH.Knob(key, SETTING_PREFIX + key, ("", *sorted(named))) for key, named in sorted(candidates.items())}


def overrides_of(changes: dict[str, Any], candidates: dict[str, dict[str, str]]) -> dict[str, str]:
    """The texts of a variant (key -> text; keys at the baseline are left out)."""
    return {key: candidates[key][name] for key, name in sorted(changes.items()) if name}


def names_of(overlay: dict) -> dict[str, str]:
    """The variant names of an evolve_harness overlay ({"staging": {"prompt_overrides": {key: name}}})."""
    return dict(EH.get_path(overlay, SETTING_PREFIX.rstrip("."), {}) or {})


def fingerprint_texts(candidates: dict[str, dict[str, str]]) -> dict:
    return {key: {name: hashlib.sha1(text.encode()).hexdigest()[:12] for name, text in sorted(named.items())}
            for key, named in sorted(candidates.items())}


# --------------------------------------------------------------------------- #
# Train / held-out split
# --------------------------------------------------------------------------- #

def _rank(case_id: str, salt: str) -> str:
    return hashlib.sha256(f"{salt}:{case_id}".encode()).hexdigest()


def split_cases(cases: list[dict], fraction: float = TRAIN_FRACTION, salt: str = DEFAULT_SALT) -> tuple[list[str], list[str]]:
    """
    (train ids, held-out ids): within every category the cases are ordered by sha256(salt:id) and the first
    round(fraction * n) go to train; a category with two or more cases always has at least one on each side.
    Deterministic and independent of the file order.
    """
    by_category: dict[str, list[str]] = {}
    for case in cases:
        by_category.setdefault(str(case.get("category")), []).append(case["id"])
    train, holdout = [], []
    for category in sorted(by_category):
        ordered = sorted(by_category[category], key=lambda cid: _rank(cid, salt))
        n = len(ordered)
        k = n if n < 2 else min(max(round(n * fraction), 1), n - 1)
        train += ordered[:k]
        holdout += ordered[k:]
    return sorted(train), sorted(holdout)


def split_table(cases: list[dict], train: list[str], holdout: list[str]) -> list[tuple[str, int, int]]:
    category = {c["id"]: str(c.get("category")) for c in cases}
    rows = []
    for name in sorted(set(category.values())):
        rows.append((name, sum(category[c] == name for c in train), sum(category[c] == name for c in holdout)))
    return rows


# --------------------------------------------------------------------------- #
# Staging runner
# --------------------------------------------------------------------------- #

def eval_rows(result: dict, repeat: int, label: str) -> list[dict]:
    """The comprehension eval's --json output -> evolve_harness bench rows (a case = a task; ERROR = not passed)."""
    gpu_busy = bool((result.get("env") or {}).get("gpu_busy"))
    rows = []
    for row in result.get("results") or []:
        rows.append({"task": row.get("id"), "repeat": repeat, "passed": row.get("status") == RCE.PASSED,
                     "seconds": float(row.get("seconds") or 0), "skipped": False, "gpu_busy": gpu_busy,
                     "freeze_memory": True, "run": label, "status": row.get("status")})
    return rows


class ComprehensionRunner(EH.StagingBenchRunner):
    """evolve_harness's staging engine, measured with scripts/eval/run_comprehension_eval.py on one split's cases."""

    def __init__(self, session_dir: Path, config_file: Path, case_ids: list[str], candidates: dict[str, dict[str, str]],
                 eval_args: list[str], cases_file: Path = RCE.CASES_FILE, allow_busy_gpu: bool = False,
                 keep_staging: bool = False, log: Callable[[str], None] = print):
        super().__init__(session_dir, config_file, [], allow_busy_gpu, keep_staging, log)
        self.case_ids = list(case_ids)
        self.candidates = candidates
        self.eval_args = list(eval_args)
        self.cases_file = Path(cases_file)

    def staged_overlay(self, overlay: dict) -> dict:
        """The variant names of the search -> the texts the staging engine reads (validated again)."""
        texts = overrides_of(names_of(overlay), self.candidates)
        for key, text in texts.items():
            problem = PO.validate_override(key, text)
            if problem:
                raise ValueError(problem)
        return {"staging": {"prompt_overrides": texts}} if texts else {}

    def run(self, vid: str, overlay: dict, repeats: int) -> list[dict]:
        rows: list[dict] = []
        with self.staging_engine(vid, self.staged_overlay(overlay)) as (url, stage, env, label):
            for repeat in range(1, repeats + 1):
                command = [EH.engine_python(), str(EVAL_SCRIPT), "--engine", url, "--json", "--cases",
                           str(self.cases_file), "--case-id", ",".join(self.case_ids), "--label", f"{label}-r{repeat}",
                           *self.eval_args]
                if self.allow_busy_gpu:
                    command.append("--allow-busy-gpu")
                self.log(f"    eval: {vid} repeat {repeat}/{repeats}, {len(self.case_ids)} case(s) (staging engine {url})")
                with (stage / "eval.err").open("ab") as err:
                    done = subprocess.run(command, cwd=PROJECT_DIR, env=env, stdout=subprocess.PIPE, stderr=err)
                if done.returncode in (1, 2):
                    tail = (stage / "eval.err").read_text(encoding="utf-8", errors="replace")[-600:]
                    raise EH.BenchRefused(f"the comprehension eval refused to run (exit code {done.returncode}):\n{tail}")
                try:
                    result = json.loads(done.stdout.decode("utf-8", errors="replace"))
                except ValueError as exc:
                    raise EH.BenchRefused(f"unreadable comprehension eval output ({exc}); see {stage / 'eval.err'}")
                rows += eval_rows(result, repeat, f"{label}-r{repeat}")
        return rows


# --------------------------------------------------------------------------- #
# Held-out confirmation
# --------------------------------------------------------------------------- #

def holdout_check(comparison: dict, guard: dict, train_verdict: str) -> str:
    """better | consistent (both confirm) | worse | not_confirmed | insufficient."""
    if (not comparison["tasks"] or comparison["pass_diff"] is None
            or min(comparison["base_repeats"], comparison["variant_repeats"]) < guard["min_repeats"]):
        return "insufficient"
    if comparison["pass_hi"] < 0:
        return "worse"
    if train_verdict == "faster" and (comparison["time_ratio"] is None or comparison["time_ratio"] >= 1):
        return "not_confirmed"
    if comparison["pass_lo"] > 0:
        return "better"
    if comparison["pass_diff"] >= 0 and comparison["pass_lo"] > -guard["pass_tolerance"]:
        return "consistent"
    return "not_confirmed"


CONFIRMED = ("better", "consistent")


# --------------------------------------------------------------------------- #
# Proposal: the patch of the engine source
# --------------------------------------------------------------------------- #

def _literal(chunk: str) -> str:
    return '"' + chunk.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def _chunks(text: str, width: int = LITERAL_WIDTH) -> list[str]:
    """The text cut after every line break and, within a line, at spaces near `width` characters."""
    pieces: list[str] = []
    for line in text.splitlines(keepends=True):
        while len(line) > width:
            cut = line.rfind(" ", 0, width)
            cut = width if cut <= 0 else cut + 1
            pieces.append(line[:cut])
            line = line[cut:]
        if line:
            pieces.append(line)
    return pieces or [""]


def render_assignment(name: str, text: str) -> list[str]:
    """Source lines of `NAME = (...)` holding exactly `text` (checked by evaluating the literal)."""
    pieces = [_literal(piece) for piece in _chunks(text)]
    if len(pieces) == 1 and len(name) + len(pieces[0]) + 3 <= 120:
        lines = [f"{name} = {pieces[0]}\n"]
    else:
        lines = [f"{name} = (\n"] + [f"    {piece}\n" for piece in pieces] + [")\n"]
    value = ast.literal_eval("".join(lines).split("=", 1)[1].strip())
    if value != text:
        raise AssertionError(f"{name}: the rendered literal does not reproduce the text")
    return lines


def patched_sources(overrides: dict[str, str], root: Path = PROJECT_DIR) -> dict[str, tuple[str, str]]:
    """relative path -> (current source, source with the overridden constants)."""
    by_file: dict[str, dict[str, str]] = {}
    for key, text in overrides.items():
        spec = PO.OVERRIDABLE[key]
        relative = spec.module.replace(".", "/") + ".py"
        by_file.setdefault(relative, {})[spec.constant] = text
    out = {}
    for relative, constants in sorted(by_file.items()):
        source = (Path(root) / relative).read_text(encoding="utf-8")
        lines = source.splitlines(keepends=True)
        spans = []
        for node in ast.parse(source).body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) \
                    and node.targets[0].id in constants:
                spans.append((node.lineno, node.end_lineno, node.targets[0].id))
        missing = set(constants) - {name for _, _, name in spans}
        if missing:
            raise ValueError(f"{relative}: module-level constant(s) not found: {', '.join(sorted(missing))}")
        for start, end, name in sorted(spans, reverse=True):
            lines[start - 1:end] = render_assignment(name, constants[name])
        out[relative] = (source, "".join(lines))
    return out


def build_patch(overrides: dict[str, str], root: Path = PROJECT_DIR) -> str:
    """Unified diff (git apply / patch -p1) replacing the built-in texts with the winning ones."""
    parts = []
    for relative, (old, new) in patched_sources(overrides, root).items():
        parts.append("".join(difflib.unified_diff(old.splitlines(keepends=True), new.splitlines(keepends=True),
                                                  f"a/{relative}", f"b/{relative}")))
    return "".join(parts)


# --------------------------------------------------------------------------- #
# Report
# --------------------------------------------------------------------------- #

def _quote(text: str) -> list[str]:
    return ["```text", *text.splitlines(), "```"]


def write_report(folder: Path, *, train_lines: list[dict], winner: dict | None, holdout: dict | None,
                 candidates: dict[str, dict[str, str]], cases: list[dict], train: list[str], held: list[str],
                 guard: dict, state: dict, stopped: str = "", root: Path = PROJECT_DIR) -> dict:
    """report.md, and proposal.yaml + proposal.patch when the held-out split confirms the winner. Returns the
    proposal ({} when nothing is proposed)."""
    folder = Path(folder)
    defaults = default_texts(sorted(candidates))
    out = [f"# Comprehension prompt tuning: session {folder.name}", "",
           f"- Eval: {' '.join(state.get('eval_args') or []) or '(engine default model)'}; split salt "
           f"`{state.get('salt', DEFAULT_SALT)}`, train fraction {state.get('fraction', TRAIN_FRACTION)}",
           f"- Guard: {int(guard['confidence'] * 100)}% paired bootstrap CI ({guard['samples']} samples) on the TRAIN "
           f"cases, at least {guard['min_repeats']} repeats per side, pass tolerance {guard['pass_tolerance']}; the "
           "winner must be confirmed on the HELD-OUT cases (better, or consistent: mean >= 0 and CI above "
           "-tolerance)"]
    if stopped:
        out.append(f"- Search stopped early: {stopped} (run the same command again to continue)")
    out += ["", "## Split (stable hash of the case id, stratified by category)", "",
            "| category | train | held-out |", "|---|---|---|"]
    out += [f"| {name} | {a} | {b} |" for name, a, b in split_table(cases, train, held)]
    out += [f"| all | {len(train)} | {len(held)} |", "", "## Candidates", ""]
    for key, named in sorted(candidates.items()):
        out += [f"### {key} ({PO.OVERRIDABLE[key].module}.{PO.OVERRIDABLE[key].constant})", "",
                "- (baseline, built-in):", *_quote(defaults[key])]
        for name, text in sorted(named.items()):
            out += [f"- {name}:", *_quote(text)]
        out.append("")
    out += ["## Train", "",
            "| variant | texts | repeats | runs | pass | pass sd | median s | pass diff [CI] | verdict |",
            "|---|---|---|---|---|---|---|---|---|"]
    for line in sorted(train_lines, key=lambda l: (l["id"] != EH.BASE, -(l["pass_rate"] or 0))):
        comparison = line.get("comparison") or {}
        diff = "-" if comparison.get("pass_diff") is None else \
            f"{100 * comparison['pass_diff']:+.0f} [{100 * comparison['pass_lo']:+.0f}, {100 * comparison['pass_hi']:+.0f}]"
        out.append(f"| {line['id']} | {EH.describe(line['changes'])} | {line['repeats']} | {line['runs']} | "
                   f"{EH._pct(line['pass_rate'])} | {EH._pct(line['pass_std'])} | {EH._num(line['median_s'])} | "
                   f"{diff} | {line.get('verdict', 'baseline')} |")
    out += ["", "## Held-out check", ""]
    proposal: dict = {}
    proposal_file, patch_file = folder / "proposal.yaml", folder / "proposal.patch"
    if not winner:
        out.append("No variant beats the baseline beyond the noise on the train cases: nothing to confirm.")
    elif not holdout:
        out.append(f"Train winner {winner['id']} ({EH.describe(winner['changes'])}) was not measured on the held-out "
                   "cases (budget): run the same command again.")
    else:
        comparison, result = holdout["comparison"], holdout["result"]
        out.append(f"Train winner **{winner['id']}** ({EH.describe(winner['changes'])}, {winner['verdict']} on train): "
                   f"held-out pass {EH._pct(holdout['base']['pass_rate'])} -> {EH._pct(holdout['variant']['pass_rate'])}"
                   + ("" if comparison.get("pass_diff") is None else
                      f", diff {100 * comparison['pass_diff']:+.0f} [{100 * comparison['pass_lo']:+.0f}, "
                      f"{100 * comparison['pass_hi']:+.0f}]")
                   + f" over {comparison['tasks']} case(s): **{result}**.")
        if result in CONFIRMED:
            proposal = overrides_of(winner["changes"], candidates)
    out += ["", "## Recommendation", ""]
    if proposal:
        proposal_file.write_text(yaml.safe_dump({"variant": winner["id"], "prompt_overrides": proposal},
                                                sort_keys=False, allow_unicode=True, width=1000), encoding="utf-8")
        patch_file.write_text(build_patch(proposal, root), encoding="utf-8")
        out += [f"Variant **{winner['id']}** is confirmed on the held-out cases. NOTHING was changed in the engine: "
                f"review {patch_file.name} (the new texts) and apply it yourself:", "",
                f"    git apply --check {patch_file}", f"    git apply {patch_file}", "",
                "then run the tests (tests/test_intent_contract.py, tests/test_intent_clarify.py and the full suite) "
                "and the live comprehension eval (scripts/eval/run_comprehension_eval.py) before keeping it. "
                f"{proposal_file.name} holds the same texts as a staging `prompt_overrides` mapping."]
    else:
        for stale in (proposal_file, patch_file):
            stale.unlink(missing_ok=True)
        out.append("Nothing is proposed: keep the built-in texts (more repeats or cases narrow the intervals).")
    (folder / "report.md").write_text("\n".join(out) + "\n", encoding="utf-8")
    return proposal


# --------------------------------------------------------------------------- #
# Command line
# --------------------------------------------------------------------------- #

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Offline tuning of the comprehension prompts on the P1 eval "
                                                 "(train / held-out split; proposes a patch, never applies it)")
    parser.add_argument("--session", help="folder data/evolve_comprehension/<session> (resume = same name)")
    parser.add_argument("--model", default=None, help="model of the eval turns (default: the engine's default)")
    parser.add_argument("--effort", default="normal", choices=("fast", "normal", "deep", "heavy"))
    parser.add_argument("--case-id", action="append", default=None, help="only these case id patterns (fnmatch)")
    parser.add_argument("--category", action="append", default=None, help="only these categories")
    parser.add_argument("--cases", default=str(RCE.CASES_FILE))
    parser.add_argument("--eval-arg", action="append", default=[], metavar="ARG",
                        help="extra run_comprehension_eval.py option, e.g. --eval-arg=--turn-timeout=600")
    parser.add_argument("--variants-file", default=str(VARIANTS_FILE))
    parser.add_argument("--key", action="append", default=[], help="tune only these texts (default: all with variants)")
    parser.add_argument("--train-fraction", type=float, default=TRAIN_FRACTION)
    parser.add_argument("--split-salt", default=DEFAULT_SALT, help="another salt = another (still stable) split")
    parser.add_argument("--population", type=int, default=4)
    parser.add_argument("--generations", type=int, default=2)
    parser.add_argument("--eta", type=int, default=2)
    parser.add_argument("--min-repeats", type=int, default=1)
    parser.add_argument("--max-repeats", type=int, default=2)
    parser.add_argument("--max-changes", type=int, default=2)
    parser.add_argument("--holdout-repeats", type=int, default=0, help="repeats on the held-out cases (0 = max-repeats)")
    parser.add_argument("--max-task-runs", type=int, default=400, help="budget: case runs on the train split")
    parser.add_argument("--max-hours", type=float, default=10.0, help="budget: wall time of this invocation")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--confidence", type=float, default=0.95)
    parser.add_argument("--bootstrap", type=int, default=2000)
    parser.add_argument("--min-adopt-repeats", type=int, default=2)
    parser.add_argument("--pass-tolerance", type=float, default=0.05)
    parser.add_argument("--min-speedup", type=float, default=0.10)
    parser.add_argument("--allow-busy-gpu", action="store_true")
    parser.add_argument("--keep-staging", action="store_true")
    parser.add_argument("--list-candidates", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="validate candidates and splits, show the plan, run nothing")
    parser.add_argument("--report-only", action="store_true", help="rebuild the report from the records")
    return parser


def eval_arguments(args) -> list[str]:
    for extra in args.eval_arg:
        if extra.split("=", 1)[0] in EVAL_RESERVED:
            raise ValueError(f"--eval-arg {extra}: set by the search itself or not allowed")
    command = ["--effort", args.effort] + (["--model", args.model] if args.model else [])
    return command + list(args.eval_arg)


def main(argv: list[str] | None = None, runner_factory: Callable[..., EH.BenchRunner] | None = None,
         out_dir: Path = OUT_DIR, root: Path = PROJECT_DIR) -> int:
    args = build_parser().parse_args(argv)
    cases, load_errors = RCE.load_cases(Path(args.cases))
    problems = load_errors + RCE.validate_cases(cases)
    if problems:
        print("Cases:\n" + "\n".join(problems), file=sys.stderr)
        return 2
    cases = RCE.select_cases(cases, args.case_id, args.category)
    if not 0 < args.train_fraction < 1:
        print("--train-fraction must be between 0 and 1", file=sys.stderr)
        return 2
    train, held = split_cases(cases, args.train_fraction, args.split_salt)
    if not train or not held:
        print(f"Split: {len(train)} train and {len(held)} held-out case(s): both are needed (select more cases)",
              file=sys.stderr)
        return 2
    try:
        candidates = load_candidates(Path(args.variants_file), args.key or None)
        eval_args = eval_arguments(args)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        print(f"Candidates: {exc}", file=sys.stderr)
        return 2
    knobs = knobs_of(candidates)
    base = {key: "" for key in knobs}
    if args.list_candidates:
        for key, named in candidates.items():
            print(f"{key:20} baseline + {', '.join(sorted(named))}")
        return 0
    if args.min_repeats < 1 or args.max_repeats < args.min_repeats or args.eta < 2 or args.population < 1:
        print("Invalid search settings (min-repeats >= 1, max-repeats >= min-repeats, eta >= 2)", file=sys.stderr)
        return 2
    search = EH.SearchConfig(args.population, args.generations, args.eta, args.min_repeats, args.max_repeats,
                             args.max_changes, args.seed)
    guard = {"samples": args.bootstrap, "confidence": args.confidence, "seed": args.seed,
             "min_repeats": args.min_adopt_repeats, "pass_tolerance": args.pass_tolerance,
             "min_speedup": args.min_speedup}
    holdout_repeats = max(args.holdout_repeats or args.max_repeats, args.min_adopt_repeats)
    session = args.session or datetime.now().strftime("%Y%m%d_%H%M%S")
    fingerprint = {"eval_args": eval_args, "cases": args.cases, "salt": args.split_salt, "fraction": args.train_fraction,
                   "train": train, "holdout": held, "candidates": fingerprint_texts(candidates),
                   "search": {k: v for k, v in vars(search).items() if k != "generations"}}

    if args.dry_run:
        store_view = EH.Store.__new__(EH.Store)                 # nothing written: an in-memory store
        store_view.folder, store_view.state, store_view.records = Path(out_dir) / session / "train", {}, []
        store_view.save_state = lambda: None                    # type: ignore[method-assign]
        evolver = EH.Evolver(store_view, knobs, base, None, search, EH.Budget(args.max_task_runs, args.max_hours, len(train)))
        print(f"Session {session}: {len(cases)} case(s) -> {len(train)} train / {len(held)} held-out "
              f"(salt {args.split_salt!r})")
        for name, a, b in split_table(cases, train, held):
            print(f"  {name:13} train {a:>3}  held-out {b:>3}")
        print("Candidates (all valid):")
        for key, named in candidates.items():
            print(f"  {key:20} baseline + {', '.join(sorted(named))}")
        print("Generation 1 variants:")
        for vid in evolver.initial_population():
            print(f"  {vid}: {EH.describe(evolver.variants[vid])}")
        print(f"Upper bound of the train case runs: {EH.max_cost(search, len(train))} (budget {args.max_task_runs}); "
              f"held-out check: {2 * holdout_repeats * len(held)} case runs; time budget {args.max_hours} h")
        return 0

    folder = Path(out_dir) / session
    train_store = EH.Store(folder / "train")
    saved = train_store.state.get("search")
    normalized = json.loads(json.dumps(fingerprint, default=str))
    if saved and saved != normalized and not args.report_only:
        print(f"Session {session} was started with other settings (cases, split, candidates, eval or search): "
              "use a new --session to compare different setups", file=sys.stderr)
        return 2
    if not saved:
        train_store.state["search"] = normalized
        train_store.state["created"] = datetime.now().isoformat(timespec="seconds")
        train_store.save_state()
    holdout_store = EH.Store(folder / "holdout")
    budget = EH.Budget(args.max_task_runs, args.max_hours, len(train))
    evolver = EH.Evolver(train_store, knobs, base, None, search, budget)
    stopped, refused = "", False
    make_runner: Callable[[list[str], Path], EH.BenchRunner] | None = None
    if not args.report_only:
        config_file = EH._config_file()
        if runner_factory is None:
            import run_coding_bench as rcb                      # GPU-busy refusal before anything starts
            config = EH.load_raw_config(config_file)
            if not rcb.check_gpu_free(rcb.environment_facts(ollama_url=(config.get("ollama") or {}).get("base_url")),
                                      args.allow_busy_gpu):
                return 2
            live_port = int((config.get("server") or {}).get("engine_port") or 0)
            if live_port and EH._port_open(live_port):
                print(f"NOTE: the live engine is running on port {live_port}: it is not used, but the staging engines "
                      "share Ollama and the GPU with it, so nobody should use CarlEgid during the search.")

            def make_runner(ids: list[str], store_dir: Path) -> EH.BenchRunner:
                return ComprehensionRunner(store_dir, config_file, ids, candidates, eval_args, Path(args.cases),
                                           args.allow_busy_gpu, args.keep_staging)
        else:
            def make_runner(ids: list[str], store_dir: Path) -> EH.BenchRunner:
                return runner_factory(case_ids=ids, store_dir=store_dir, candidates=candidates)
        evolver.runner = make_runner(train, train_store.folder)
        try:
            evolver.run()
        except EH.BenchRefused as exc:
            stopped, refused = str(exc), True
            print(f"Stopped: {exc}", file=sys.stderr)
        stopped = stopped or evolver.stopped

    train_lines = EH.evaluate_variants(train_store, evolver.variants, guard)
    winner = EH.pick_winner(train_lines)
    holdout = None
    if winner:
        # its own run budget (base + winner once each, on top of earlier checks); the time budget is shared
        checker = EH.Evolver(holdout_store, knobs, base, None, search,
                             EH.Budget(holdout_store.task_runs() + 2 * holdout_repeats * len(held), args.max_hours,
                                       len(held), budget.started))
        checker.variants[winner["id"]] = dict(winner["changes"])
        if make_runner is not None and not refused:
            checker.runner = make_runner(held, holdout_store.folder)
            try:
                checker.ensure(EH.BASE, holdout_repeats)
                checker.ensure(winner["id"], holdout_repeats)
            except (EH.BudgetExhausted, EH.BenchRefused) as exc:
                stopped = f"held-out check: {exc}"
                print(f"Stopped: {stopped}", file=sys.stderr)
        base_rows, variant_rows = holdout_store.rows(EH.BASE), holdout_store.rows(winner["id"])
        if base_rows and variant_rows:
            comparison = EH.bootstrap_compare(base_rows, variant_rows, guard["samples"], guard["confidence"],
                                              guard["seed"])
            holdout = {"comparison": comparison, "result": holdout_check(comparison, guard, winner["verdict"]),
                       "base": EH.summarize(base_rows), "variant": EH.summarize(variant_rows)}
    proposal = write_report(folder, train_lines=train_lines, winner=winner, holdout=holdout, candidates=candidates,
                            cases=cases, train=train, held=held, guard=guard, state=train_store.state.get("search") or {},
                            stopped=stopped, root=root)
    print(f"Report: {folder / 'report.md'}")
    if proposal:
        print(f"Proposal: {winner['id']} ({EH.describe(winner['changes'])}) confirmed on the held-out cases "
              f"({holdout['result']}): review {folder / 'proposal.patch'} and apply it by hand (git apply)")
    else:
        print("Nothing proposed: the built-in texts stay.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
