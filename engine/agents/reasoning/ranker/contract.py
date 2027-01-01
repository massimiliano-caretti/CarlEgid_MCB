"""
The ranker's versioned feature contract (RSN-M3): what one candidate of the single hint slot looks like to a chooser,
the SAME on an RSN-DATA row (offline training) and on a live turn's exposure (RSN-M4). No free text, ever: the
structure's flags and counts (representation.features(), FEATURE_VERSION), the candidate's kind and versioned id,
whether it is the deterministic choice D, and their INTERACTIONS. In a pairwise comparison the request's own features
are shared by both candidates and cancel, so a structure feature enters only through an interaction:

  kind=<k>                 the candidate's kind (method | experience | silence)
  id=<id@version>          the candidate itself (a method card or an experience)
  is_default               the candidate is D, today's slot rule's choice
  kind=<k>*<s>             kind x structure feature s (e.g. kind=silence*property=small_instance)
  id=<id@version>*<s>      candidate x s (e.g. id=reuse_by_key@1*property=repeated_inputs)
  default*<s>              D x s: when the structure says D is right or wrong

One optional block: the request's embedding (a row's "embedding", absent from RSN-DATA v1; on a turn read only from
the embedding cache), used by the MLP alone, its size recorded in the weights (embedding_dim).

Structure values: a flag 1, a count log(1 + count) (one large count never dominates). CONTRACT_VERSION is this
encoding's version; the saved weights carry it with FEATURE_VERSION, the feature order and the method library's
version, and any mismatch keeps D (choose.py).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

CONTRACT_VERSION = 1
METHOD, EXPERIENCE, SILENCE = "method", "experience", "silence"
KINDS = (METHOD, EXPERIENCE, SILENCE)


# --------------------------------------------------------------------------- #
# Candidates: RSN-2 methods, RSN-8 experiences, silence
# --------------------------------------------------------------------------- #

@dataclass(frozen=True, order=True)
class Candidate:
    kind: str                                    # KINDS
    key: str = ""                                # "<id>@<version>" ("" for silence)

    @property
    def name(self) -> str:
        return f"{self.kind}:{self.key}" if self.key else self.kind


SILENT = Candidate(SILENCE)


def candidates(methods: list[str], experiences: list[str]) -> tuple[Candidate, ...]:
    """Every admissible method, every admissible experience and silence: sorted, each once."""
    found = {Candidate(METHOD, str(k)) for k in methods if k} | {Candidate(EXPERIENCE, str(k)) for k in experiences if k}
    return (*sorted(found), SILENT)


def of_hint(kind: str, key: str) -> Candidate:
    """A hint record (RSN-DATA's row "hint", the exposure's hint_source / chosen) as a candidate."""
    return Candidate(kind, str(key or "")) if kind in (METHOD, EXPERIENCE) and key else SILENT


# --------------------------------------------------------------------------- #
# Encoding
# --------------------------------------------------------------------------- #

def structure_values(features: dict[str, Any] | None) -> dict[str, float]:
    """The structure's features as numbers: flags 1, counts log(1 + n); the version and non-numbers left out."""
    found: dict[str, float] = {}
    for name, value in (features or {}).items():
        if name == "feature_version" or isinstance(value, bool) or not isinstance(value, (int, float)) or not value:
            continue
        found[str(name)] = 1.0 if "=" in str(name) else math.log1p(max(0.0, float(value)))
    return dict(sorted(found.items()))


def encode(structure: dict[str, float], candidate: Candidate, default: Candidate) -> dict[str, float]:
    """The named features of one candidate on one structure (the module docstring's table)."""
    kind, key = f"kind={candidate.kind}", f"id={candidate.key}" if candidate.key else ""
    found = {kind: 1.0}
    if key:
        found[key] = 1.0
    is_default = candidate == default
    if is_default:
        found["is_default"] = 1.0
    for name, value in structure.items():
        found[f"{kind}*{name}"] = value
        if key:
            found[f"{key}*{name}"] = value
        if is_default:
            found[f"default*{name}"] = value
    return found


def feature_version(features: dict[str, Any] | None) -> int:
    return int((features or {}).get("feature_version") or 0)
