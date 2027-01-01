"""
Offline training of the learned chooser (RSN-M3) on RSN-DATA rows (learning_data.py): the split, the comparisons, the
challengers fitted in order and the one that wins on validation. No model call, no GPU; numpy on the CPU.

  guard     the rows pass RSN-DATA's LeakError check first (no unseen lab task, no held-out reasoning problem, in any
            field); then ONLY development rows are used: a regression or unseen row never trains nor validates
  groups    one group per (case, seed, model): the runs of the same task under different hints; its candidates (the
            admissible methods and experiences, silence), D (the deterministic arm's hint) and each run's outcome
  split     by REPOSITORY and PROBLEM FAMILY before any variant: groups that share a repository or a family are one
            component (union-find), and a whole component goes to training or to validation (a salted hash); seeds,
            pair steps and re-worded variants of a task can never straddle the split (SplitError if they did)
  pairs     decisive comparisons only (one run verified, the other not, same group); ties are kept for evaluation;
            every case weighs the same (each pair 1 / the case's pairs)
  winner    fixed (D) unless a challenger beats every earlier one on the validation net gain, with at least
            MIN_FAMILIES validation families; the MLP must also win in more validation families than it loses.
            Too few comparisons: D, and the report says the real training waits for data (RSN-M2's pilot)

The net gain per case: the mean over its groups of outcome(choice) - outcome(D) where both are known (a choice that
was never run counts 0 and is reported as unknown); then the mean over cases. Rescues, losses and the harm of
withholding a hint (a confident silence where D's hint was verified) are reported, per family too.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any

from engine.agents.reasoning.ranker import challengers as ch
from engine.agents.reasoning.ranker.contract import (EXPERIENCE, METHOD, SILENCE, SILENT, Candidate, candidates,
                                                     encode, feature_version, of_hint, structure_values)

SALT = "carlegid-rsn-m3-2026-12-19"
VALIDATION_SHARE = 0.34
MIN_COMPARISONS = 20            # decisive training comparisons below which nothing is learned (D stays)
MIN_FAMILIES = 2                # validation families a learned winner needs
MARGINS = (0.0, 0.1, 0.25, 0.5, 1.0, 2.0, 4.0)
DEFAULT_ARMS = ("d", "deterministic", "reasoning.method_hints=true")


class SplitError(ValueError):
    """A repository or a family on both sides of the split."""


@dataclass
class Group:
    case_id: str
    seed: Any
    model: str
    repository: str
    family: str
    structure: dict[str, float]
    candidates: tuple[Candidate, ...]
    default: Candidate
    outcomes: dict[Candidate, bool] = field(default_factory=dict)
    embedding: list[float] | None = None


# --------------------------------------------------------------------------- #
# Rows -> groups
# --------------------------------------------------------------------------- #

def repository_of(row: dict) -> str:
    """The row's repository: its own field, else the case (a pair's two steps share one repository)."""
    case = str(row.get("case_id") or "")
    return str(row.get("repository") or (re.sub(r"_\d+$", "", case) if case.startswith("task-pairs-") else case))


def family_of(row: dict) -> str:
    return str(row.get("family") or repository_of(row))


def _hint(row: dict) -> Candidate:
    hint = row.get("hint") or {}
    return of_hint(str(hint.get("kind") or ""), str(hint.get("id") or ""))


def default_of(rows: list[dict]) -> Candidate:
    """D of a group: a row's own "default", else the deterministic arm's hint, else the most sent method hint, else
    the most sent experience hint, else silence."""
    for row in rows:
        if isinstance(row.get("default"), dict):
            return of_hint(str(row["default"].get("kind") or ""), str(row["default"].get("id") or ""))
    for row in rows:
        if str(row.get("arm") or "").strip().lower() in DEFAULT_ARMS:
            return _hint(row)
    for kind in (METHOD, EXPERIENCE):
        sent = Counter(_hint(r) for r in rows if _hint(r).kind == kind)
        if sent:
            return max(sorted(sent), key=lambda c: sent[c])
    return SILENT


def groups_of(rows: list[dict]) -> list[Group]:
    by_run: dict[tuple, list[dict]] = defaultdict(list)
    for row in rows:
        by_run[(str(row.get("case_id")), row.get("seed"), str(row.get("model") or ""))].append(row)
    found = []
    for (case_id, seed, model), runs in sorted(by_run.items(), key=lambda item: str(item[0])):
        runs.sort(key=lambda r: str(r.get("arm") or ""))
        alternatives = [r.get("alternatives") or {} for r in runs]
        default = default_of(runs)
        hinted = [_hint(r) for r in runs]
        cands = candidates([*(m for a in alternatives for m in a.get("methods") or []),
                            *(c.key for c in [*hinted, default] if c.kind == METHOD)],
                           [*(e for a in alternatives for e in a.get("experiences") or []),
                            *(c.key for c in [*hinted, default] if c.kind == EXPERIENCE)])
        votes: dict[Candidate, list[bool]] = defaultdict(list)
        for row, hint in zip(runs, hinted):
            votes[hint].append(bool((row.get("outcome") or {}).get("verified")))
        features = next((r.get("features") for r in runs if r.get("features")), {})
        embedding = next((r.get("embedding") for r in runs if r.get("embedding")), None)
        found.append(Group(case_id, seed, model, repository_of(runs[0]), family_of(runs[0]),
                           structure_values(features), cands, default,
                           {c: sum(v) * 2 > len(v) for c, v in votes.items()}, embedding))
    return found


# --------------------------------------------------------------------------- #
# The split: repository and family first
# --------------------------------------------------------------------------- #

def _share(text: str) -> float:
    return int(hashlib.sha256(f"{SALT}:{text}".encode()).hexdigest()[:12], 16) / 16 ** 12


def split(groups: list[Group], share: float = VALIDATION_SHARE) -> tuple[list[Group], list[Group]]:
    """(training, validation): whole components of shared repositories and families on one side."""
    parent: dict[str, str] = {}

    def root(node: str) -> str:
        parent.setdefault(node, node)
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    for group in groups:
        a, b = root("r:" + group.repository), root("f:" + group.family)
        if a != b:
            parent[max(a, b)] = min(a, b)
    components = sorted({root("r:" + g.repository) for g in groups})
    held = {c for c in components if _share(c) < share}
    if len(components) > 1 and not held:
        held = {min(components, key=_share)}
    if len(components) > 1 and held == set(components):
        held.discard(max(components, key=_share))
    train = [g for g in groups if root("r:" + g.repository) not in held]
    validation = [g for g in groups if root("r:" + g.repository) in held]
    check_split(train, validation)
    return train, validation


def check_split(train: list[Group], validation: list[Group]) -> None:
    for side in ("repository", "family"):
        both = {getattr(g, side) for g in train} & {getattr(g, side) for g in validation}
        if both:
            raise SplitError(f"{len(both)} {side}(ies) on both sides of the split: {sorted(both)[:3]}")


# --------------------------------------------------------------------------- #
# Comparisons and evaluation
# --------------------------------------------------------------------------- #

def comparisons(groups: list[Group]) -> tuple[list[tuple[dict, dict, float]], int, list[tuple]]:
    """(decisive pairs with case-equal weights, ties, the embeddings of each pair's two sides)."""
    raw, ties = [], 0
    for group in groups:
        known = sorted(group.outcomes.items())
        for i, (a, won_a) in enumerate(known):
            for b, won_b in known[i + 1:]:
                if won_a == won_b:
                    ties += 1
                    continue
                win, lose = (a, b) if won_a else (b, a)
                raw.append((group, encode(group.structure, win, group.default),
                            encode(group.structure, lose, group.default)))
    per_case = Counter(g.case_id for g, _a, _b in raw)
    pairs = [(a, b, 1.0 / per_case[g.case_id]) for g, a, b in raw]
    vectors = [(g.embedding, g.embedding) for g, _a, _b in raw]
    return pairs, ties, vectors


def evaluate(chooser: Any, groups: list[Group]) -> dict[str, Any]:
    by_case: dict[str, list[float]] = defaultdict(list)
    by_family: dict[str, list[float]] = defaultdict(list)
    counts = Counter()
    for group in groups:
        choice = chooser.choose(group.structure, group.candidates, group.default, group.embedding)
        mine, base = group.outcomes.get(choice), group.outcomes.get(group.default)
        delta = 0.0
        if choice != group.default:
            counts["changed"] += 1
            if mine is None or base is None:
                counts["unknown"] += 1
            else:
                delta = float(mine) - float(base)
                counts["rescues"] += delta > 0
                counts["losses"] += delta < 0
                counts["withheld_harm"] += delta < 0 and choice.kind == SILENCE
        counts["verified"] += mine is True
        by_case[group.case_id].append(delta)
        by_family[group.family].append(delta)
    net = sum(sum(v) / len(v) for v in by_case.values()) / len(by_case) if by_case else 0.0
    return {"groups": len(groups), "cases": len(by_case), "families": len(by_family), "net": round(net, 6),
            **{k: counts[k] for k in ("changed", "rescues", "losses", "withheld_harm", "unknown", "verified")},
            "by_family": {f: round(sum(v) / len(v), 6) for f, v in sorted(by_family.items())}}


def with_margin(chooser: Any, validation: list[Group]) -> tuple[Any, dict]:
    """The abstention margin frozen on validation: the best net gain, ties to the larger (more cautious) margin."""
    best = None
    for margin in MARGINS:
        chooser.margin = margin
        found = evaluate(chooser, validation)
        if best is None or found["net"] >= best[1]["net"]:
            best = (margin, found)
    chooser.margin = best[0]
    return chooser, {**best[1], "margin": best[0]}


# --------------------------------------------------------------------------- #
# Fitting every challenger and the winner
# --------------------------------------------------------------------------- #

def _beats(found: dict, best: dict, mlp: bool) -> bool:
    if found["net"] <= best["net"] + 1e-9 or found["families"] < MIN_FAMILIES:
        return False
    if not mlp:
        return True
    wins = sum(v > best["by_family"].get(f, 0.0) + 1e-9 for f, v in found["by_family"].items())
    losses = sum(v < best["by_family"].get(f, 0.0) - 1e-9 for f, v in found["by_family"].items())
    return wins > losses


def train(groups: list[Group], seed: int = 0) -> tuple[dict[str, Any], dict[str, Any]]:
    """(the fitted challengers by name, the report: split, comparisons, each one's validation, the winner and why)."""
    training, validation = split(groups)
    pairs, ties, vectors = comparisons(training)
    report: dict[str, Any] = {"groups": len(groups), "training_groups": len(training),
                              "validation_groups": len(validation), "comparisons": len(pairs), "ties": ties,
                              "families": {"training": sorted({g.family for g in training}),
                                           "validation": sorted({g.family for g in validation})}}
    fitted: dict[str, Any] = {"fixed": ch.Fixed()}
    report["validation"] = {"fixed": evaluate(fitted["fixed"], validation)}
    if len(pairs) < MIN_COMPARISONS or not validation:
        report.update(winner="fixed", reason=f"waits for data: {len(pairs)} decisive training comparison(s) "
                                             f"(at least {MIN_COMPARISONS}) and {len(validation)} validation group(s)")
        return fitted, report
    outcomes: dict[str, list[bool]] = defaultdict(list)
    for group in training:
        for candidate, won in group.outcomes.items():
            outcomes[candidate.kind].append(won)
    fitted["constant"] = ch.fit_constant(outcomes)
    fitted["knn"] = ch.Nearest([(g.structure, c) for g in training for c, won in sorted(g.outcomes.items()) if won])
    fitted["logistic"] = ch.fit_logistic(pairs)
    embeddings = vectors if all(a is not None for a, _b in vectors) else None
    fitted["mlp"] = ch.fit_mlp(pairs, embeddings, seed=seed)
    best_name, best = "fixed", report["validation"]["fixed"]
    for name in ch.NAMES[1:]:
        chooser = fitted[name]
        found = evaluate(chooser, validation) if not hasattr(chooser, "margin") else with_margin(chooser, validation)[1]
        report["validation"][name] = found
        if _beats(found, best, name == "mlp"):
            best_name, best = name, found
    report["winner"] = best_name
    report["reason"] = ("no challenger beat today's slot rule on the validation families" if best_name == "fixed"
                        else f"{best_name} beat every earlier challenger: net {best['net']:+.3f} on "
                             f"{best['families']} validation families")
    return fitted, report


def usable_rows(rows: list[dict], excluded: frozenset[str] | None = None) -> tuple[list[dict], dict[str, int]]:
    """RSN-DATA's leak guard on every row (LeakError), then the development rows of the newest feature version."""
    from engine.agents.reasoning import learning_data
    from engine.agents.reasoning.experience import sources

    learning_data.check(rows, sources.excluded_ids() if excluded is None else excluded)
    development = [r for r in rows if r.get("set") == "development"]
    newest = max((feature_version(r.get("features")) for r in development), default=0)
    kept = [r for r in development if feature_version(r.get("features")) == newest]
    return kept, {"rows": len(rows), "not_development": len(rows) - len(development),
                  "older_features": len(development) - len(kept), "used": len(kept), "feature_version": newest}
