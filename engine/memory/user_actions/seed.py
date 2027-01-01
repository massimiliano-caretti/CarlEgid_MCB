"""The owner's first items."""

from __future__ import annotations

import shlex
from pathlib import Path

from engine.core.i18n import localization_fields, msg


from engine.memory.user_actions.store import OPEN, SEED_VERSION, user_action_store
from engine.core.service_views import MemoryKnowledge


VLC_SNAP = Path("/snap/vlc")


def owner_seed_items(vlc_snap: Path | None = None) -> list[dict]:
    """
    The commands the owner was given on 2026-10-06 (texts carry their templates: the interface translates them).
    The VLC fix only where the VLC snap is installed: on another computer it would mean nothing.
    """
    from engine.llm.residency.ollama_tuning import TUNING_SCRIPT

    script = shlex.quote(str(TUNING_SCRIPT))
    tuning_title = msg("Apply the Ollama tuning (compressed context cache)")
    tuning_why = msg("A compressed KV cache holds about twice the context in the same VRAM.")
    tuning_details = msg("Preview first with --dry-run, then apply it and restart Ollama and CarlEgid. "
                         "With the snap Ollama flash attention is not applied.")
    vlc_title = msg("Fix the VLC snap (install kf6-core24)")
    vlc_why = msg("The VLC snap does not start without the kf6-core24 runtime.")
    items = [
        {"title": str(tuning_title), "why": str(tuning_why), "details": str(tuning_details),
         "command": f"{script} --dry-run\nsudo {script}", "priority": "high", "check": {"kind": "ollama_tuning"},
         **localization_fields(tuning_title, "title_"), **localization_fields(tuning_why, "why_"),
         **localization_fields(tuning_details, "details_")},
        {"title": str(vlc_title), "why": str(vlc_why), "details": "",
         "command": "sudo snap install kf6-core24 && sudo snap connect vlc:kf6-core24 kf6-core24", "priority": "high",
         "check": {"kind": "path", "path": "/snap/kf6-core24"},
         **localization_fields(vlc_title, "title_"), **localization_fields(vlc_why, "why_")},
    ]
    return items if (vlc_snap or VLC_SNAP).exists() else items[:1]


def seed_owner_actions(services: MemoryKnowledge, owner_id: str | None = None, vlc_snap: Path | None = None) -> int:
    """One-time migration: the owner's pending commands, only when their list is empty (idempotent)."""
    store = user_action_store(services)
    if int(store.meta("seed_version", 0) or 0) >= SEED_VERSION:
        return 0
    created = 0
    if not store.list(owner_id, None):
        for seed in owner_seed_items(vlc_snap):
            fields = dict(seed)
            title = fields.pop("title")
            _, made = store.create(owner_id, title, origin="seed", status=OPEN, **fields)
            created += int(made)
    store.set_meta("seed_version", SEED_VERSION)
    return created
