"""
The settings of the self's own categories (personality.concepts: engine/assistant/personality/concepts.py;
TODO_PERSONALITY R10.13 concepts and exceptions): off by default; off = nothing runs, notes and saved state
byte-identical. Rules only (no model call), never in a note or a prompt, so never in a coding turn.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class ConceptsSettings:
    """
      enabled       it learns kinds of its OWN experience in a few bounded domains (its readings, its games, how its
                    projects end, the patterns its senses notice): clusters that attend to the features that tell the
                    kinds apart, and a new cluster when an exception does not fit the kind it expected (the old kind
                    is kept, not overwritten). Inferred by it, never mixed with what you confirmed about yourself
      max_clusters  the most clusters kept per domain (the least used one goes when a new one is needed)
    """
    enabled: bool = False
    max_clusters: int = 24

    def __post_init__(self) -> None:
        if not 2 <= int(self.max_clusters) <= 50:
            raise ValueError("personality.concepts.max_clusters must be between 2 and 50")


def concepts_settings(value) -> ConceptsSettings:
    """The YAML sub-section personality.concepts (a dict) as its settings object; unknown keys raise."""
    if value is None:
        return ConceptsSettings()
    if isinstance(value, dict):
        unknown = sorted(set(value) - set(ConceptsSettings.__dataclass_fields__))
        if unknown:
            raise ValueError(f"Unknown settings in personality.concepts: {', '.join(map(str, unknown))}")
        return ConceptsSettings(**value)
    return value


__all__ = ["ConceptsSettings", "concepts_settings"]
