"""
The settings CarlEgid no longer reads, dropped from a local overlay (config/settings.local.yaml) before it is merged.

The settings loader stops the engine on an unknown KEY of a known section of settings.yaml and only warns on an
unknown SECTION (engine/core/settings/loading.py); an unknown key of the overlay is dropped with a warning
(config_files.without_unknown). An installation's overlay may still hold what an earlier version read: those
sections and keys are dropped here, silently, so an update never stops the engine nor fills its log with warnings.

    RETIRED_SECTIONS   whole sections of the overlay that nothing reads any more:
                         LOCAL_SECTION    the cards of an earlier layout's profiles
                         friend           an earlier layout's second profile's settings
                         personality      a retired runtime's settings
                         storage          the two switches of an earlier layout (every chat is in the main file)
                         extensions       an optional connector, removed
                       and the second profile's section of before, named by its id (FRIEND_KEY_SUFFIXES: a section
                       whose own keys are "<its name>_calls" / "<its name>_turns", FRIEND_ID, or the id of the
                       overlay's second card)
    RETIRED_KEYS       section -> keys removed from a section that stays (a release sets a key to its off value
                       first, marked "retired"; the next one deletes the field and lists the key here):
                         interface.canvas_documents   the old canvas document editor (removed 2026-12-14; its
                                                      documents are document artifacts, canvas_migration.py)
                         integrations.avatar_photo    an animated picture in the companion window, removed
                         agent.*, memory.*, presence.*   switches whose code was deleted
"""

from __future__ import annotations

from typing import Any, Iterable

LOCAL_SECTION = "legacy_persons"         # the overlay's cards of the earlier profiles: {main: <card>, friend: <card>}
FRIEND_ID = "friend_person"              # the earlier layout's default second profile's id (its section of before)
RETIRED_SECTIONS = (LOCAL_SECTION, "friend", "personality", "storage", "extensions")
RETIRED_KEYS: dict[str, tuple[str, ...]] = {
    "interface": ("canvas_documents",),
    "integrations": ("avatar_photo",),
    "agent": ("personal_identity", "answer_person_swap_check", "answer_errand_check", "answer_friend_talk_check",
              "answer_sense_check", "gender_agreement_fix", "addressee_fix", "answer_owner_echo_check",
              "answer_deeds_check", "answer_kin_check", "answer_personal_table_check",
              "answer_comparison_swap_check"),
    "memory": ("skip_persons_as_relations", "persons_rule"),
    "presence": ("tone_from_text", "tone_from_voice", "voice_baseline_samples", "irony_context", "irony_expectation",
                 "irony_sarcasm", "irony_echo"),
}
FRIEND_KEY_SUFFIXES = ("_calls", "_turns")


def _friend_sections(raw: dict, known: set[str]) -> set[str]:
    """The second profile's section of before: the placeholder's id, the overlay's own second card's id, or a
    section that is not one of the configuration (known) and holds "<its name>_calls" / "<its name>_turns"."""
    found = {FRIEND_ID}
    cards = raw.get(LOCAL_SECTION)
    card = cards.get("friend") if isinstance(cards, dict) else None
    if isinstance(card, dict) and str(card.get("id") or "").strip():
        found.add(str(card["id"]).strip())
    for name, value in raw.items():
        if name not in known and isinstance(value, dict) and any(f"{name}{end}" in value for end in FRIEND_KEY_SUFFIXES):
            found.add(name)
    return found - known


def without_retired(raw: Any, known: Iterable[str] = ()) -> dict:
    """One configuration file's mapping without the retired sections and keys. `known`: the sections of this
    version (a second profile's section of before is never one of them)."""
    if not isinstance(raw, dict):
        return {}
    drop = set(RETIRED_SECTIONS) | _friend_sections(raw, set(known))
    out = {key: value for key, value in raw.items() if key not in drop}
    for section, keys in RETIRED_KEYS.items():
        if isinstance(out.get(section), dict) and any(key in out[section] for key in keys):
            out[section] = {key: value for key, value in out[section].items() if key not in keys}
    return out


__all__ = ["FRIEND_ID", "FRIEND_KEY_SUFFIXES", "LOCAL_SECTION", "RETIRED_KEYS", "RETIRED_SECTIONS", "without_retired"]
