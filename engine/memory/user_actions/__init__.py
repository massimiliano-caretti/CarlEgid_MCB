"""
"To do for you": the things the USER has to do that CarlEgid cannot do itself.

A good assistant remembers what it asked you to do and reminds you of it. Typical items: a command that needs sudo,
software to install, signing in somewhere, a physical action, a decision only the user can take.

Capture
  - the add_user_action tool (engine/tools/personal/user_actions.py): the model records an item when it hands an action
    over to the user;
  - a cheap post-turn detector on the final answer (detect_handoffs, no model call): imperative hand-offs in the nine
    interface languages ("run this command", "lancia", "devi eseguire", "sudo ..." code blocks) become PROPOSALS
    (card "Add to your to-do list?" with Add / Dismiss);
  - an explicit request of the user ("ricordamelo", "remind me", "add it to my list") creates the item directly from
    the hand-off of the previous answer.

Storage: data/user_actions.json, items per user (project optional), status proposed | open | done | dismissed, with
created_at, source chat / message, command text, optional due date, snooze.

Reminding
  - the sidebar badge "To do for you (N)" and its panel (routes_user_actions.py, user_actions_panel.js);
  - the first turn of a new chat gets a short note with the open high-priority items (at most once a day per item),
    any turn where the user asks "what's left / cosa devo fare" gets the whole open list; the note is part of the
    turn note (fixed at the first request: prefix-cache contract);
  - items with a due date: one notification (bell + push) when due, never more than once a day per item;
  - a reminder asked with no time ("ricordami ogni tanto che ...", "remind me now and then to ...", asked.py): saved
    before the answer, then shown again by code as a card under an answer once per interval
    (memory.user_action_remind_hours, or "every day" / "every week" said in the message), and as one notification
    when the user has not written for a day; until it is done, dismissed or snoozed.

Auto-detection: an item may carry a check ({"kind": "ollama_tuning"} / {"kind": "program", "name": ...} /
{"kind": "path", "path": ...}, and the file-system detectors of probes.py: a package in an environment, a file with
its expected text, a kernel or CarlEgid setting, a running systemd service, a pulled Ollama model; infer.py infers
them from the item's command); when the check passes the item is shown as "looks done" and CarlEgid proposes marking
it done (it never closes an item by itself).
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: store, checks, detect, seed, turn. Every name of the old module stays importable
# from here: its imports, then its definitions (re-exports).
import json
import logging
import re
import shlex
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from engine.core.i18n import localization_fields, msg
from engine.core.ids import new_id

if TYPE_CHECKING:
    from engine.app.container import EngineServices

from engine.memory.user_actions.store import (
    CARD_KIND,
    DAY_S,
    DISMISSED,
    DONE,
    MAX_COMMAND,
    MAX_ITEMS_PER_USER,
    MAX_TEXT,
    MAX_TITLE,
    NOTE_MAX_ITEMS,
    NOTE_TITLE,
    OPEN,
    PRIORITIES,
    PROPOSAL_EXPIRY_S,
    PROPOSED,
    REMIND_INTERVAL_S,
    RESOLVED_RETENTION_S,
    SEED_VERSION,
    STATUSES,
    UserActionStore,
    _clean,
    _normalized,
    action_card,
    enabled,
    infer_check,
    is_snoozed,
    logger,
    normalize_priority,
    parse_due,
    public,
    user_action_store,
)
from engine.memory.user_actions.checks import (
    check_item,
    with_detection,
)
from engine.memory.user_actions.detect import (
    CODE_BLOCK,
    HANDOFF,
    HANDOFF_PATTERNS,
    INLINE_SUDO,
    NOT_DELEGABLE,
    OBLIGATION,
    REMIND_REQUEST,
    SENTENCE_END,
    SHELL_LANGUAGES,
    SHELL_STARTS,
    TODO_QUESTION,
    _command_lines,
    _context_before,
    _has_sudo,
    _looks_like_shell,
    _title_from,
    detect_handoffs,
    is_remind_request,
    is_todo_question,
)
from engine.memory.user_actions.seed import (
    VLC_SNAP,
    owner_seed_items,
    seed_owner_actions,
)
from engine.memory.user_actions.turn import (
    _cached_detection,
    _line,
    after_turn,
    due_reminders,
    send_due_reminders,
    turn_note,
)
