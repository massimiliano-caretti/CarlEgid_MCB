"""
Synthetic RSN-DATA rows for the learned chooser's tests (RSN-M3): development tasks in FAMILIES problem families, each
run under three hints (D = bin_packing@1, the alternative reuse_by_key@1, silence) with a PLANTED rule: with
repeated keys reuse wins, on a small instance silence wins, else D wins; noise flags vary per task so the nearest
example is not enough, and a share of the outcomes is flipped. Ids are synthetic: none is an unseen or held-out task.
"""

from __future__ import annotations

import random

D, ALT = "bin_packing@1", "reuse_by_key@1"
LIBRARY = "18 cards synthetic"
NOISE_FLAGS = 10


def planted(features: dict) -> str:
    """The planted best hint of a structure: "method:<key>" or "silence"."""
    if features.get("property=small_instance"):
        return "silence"
    return f"method:{ALT}" if features.get("property=repeated_inputs") else f"method:{D}"


def features_of(rng: random.Random) -> dict:
    found = {"feature_version": 1, "objective=min": 1, "property=batchable": 1, "constraint=capacity": 1,
             "entities": rng.randint(2, 6), "constraints": 1}
    if rng.random() < 0.45:
        found["property=repeated_inputs"] = 1
    elif rng.random() < 0.35:                     # exclusive: the planted rule stays additive (a linear scorer's)
        found["property=small_instance"] = 1
    for i in range(NOISE_FLAGS):
        if rng.random() < 0.5:
            found[f"relation=noise{i}"] = 1
    return found


def row(case_id: str, family: str, seed: int, features: dict, kind: str, key: str, verified: bool,
        model: str = "qwen3.5:9b", set_name: str = "development") -> dict:
    arm = {"": "N", D: "D", ALT: "A"}[key]
    return {"data_version": 1, "row_id": f"{case_id}-{seed}-{arm}", "source": "pilot", "case_id": case_id,
            "set": set_name, "seed": seed, "arm": arm, "model": model, "feature_version": 1, "features": features,
            "family": family, "hint": {"kind": kind, "id": key, "library_version": LIBRARY if key else "",
                                       "memory_version": "", "slot_rule": "simulation>method"},
            "alternatives": {"methods": [D, ALT], "experiences": []},
            "outcome": {"verified": verified, "failure_kind": ""}, "cost": {"seconds": 40.0, "tokens": 5000,
                                                                            "hint_tokens": 60 if key else 0},
            "effect": None}


def rows(families: int = 10, cases: int = 4, seeds: int = 3, flip: float = 0.05, seed: int = 7,
         outcome=None) -> list[dict]:
    """outcome(features, action) -> verified overrides the planted rule (e.g. D always right)."""
    rng = random.Random(seed)
    found = []
    for f in range(families):
        for c in range(cases):
            features = features_of(rng)
            best = planted(features)
            for s in range(seeds):
                for kind, key in (("method", D), ("method", ALT), ("silence", "")):
                    action = f"{kind}:{key}" if key else kind
                    won = outcome(features, action) if outcome else (action == best) != (rng.random() < flip)
                    found.append(row(f"syn-f{f}-c{c}", f"family-{f}", 100 + s, features, kind, key, won))
    return found
