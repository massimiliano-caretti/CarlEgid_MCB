"""
External expert calls (OFF by default, agent.expert_calls).

A few calls to a big model at the critical points of a coding turn lift a small local model a lot (SWE-Protégé: a 7B
model to 42.4% with ~4 expert calls per task). This breaks "everything stays on this computer", so:

  - nothing is ever sent unless agent.expert_calls is "on" AND the user configured their OWN OpenAI-compatible
    endpoint (agent.expert_endpoint, agent.expert_model; the key from the environment variable
    agent.expert_api_key_env_var, or agent.expert_api_key in config/settings.local.yaml, never versioned);
  - plain http only to this computer or a private address (a key is never sent in clear over the Internet);
  - only the owner's turns: a turn of a user connected from the network (request.restricted) never calls out;
  - a budget of agent.expert_max_calls calls per turn;
  - agent.expert_calls_approval: "ask" (default) = before EACH call the permission dialog shows the
    endpoint, the model and the exact (scrubbed) messages; it always asks (full access, "approve all" and "always
    allow" never cover it); denied or unanswered = no call, nothing is sent and the turn goes on without the advice.
    "auto" = sent without asking (still shown on a card and logged);
  - a chat marked confidential (health, legal or financial files read: engine/security/privacy/sensitive.py) ALWAYS asks, also
    with "auto", with a warning naming the category (health: the summary itself starts with the health-data
    warning), and the personal identifiers (names, fiscal codes, IBAN, birth dates, patient IDs) are masked in the
    payload too; denied or unanswered = nothing is sent;
  - medical images (engine/formats/medical_imaging/health.py) on top: a payload carrying the medical notice counts as health data
    even in a chat not marked, and medimaging.remote_calls: refuse never sends a health-data call;
  - every payload goes through the secret scanner (mask_secrets) and the home folder becomes "~" BEFORE sending;
    a status line says what is being sent, then a card (attachment kind "expert_call") shows the exact messages sent
    and the reply; every call is logged in data/expert_calls.jsonl (owner-only file) and as an "expert_call" event of
    the run.

Triggers (agent.expert_triggers, [] = all):
  failure    the verification failed again (fix round >= 2), or the same tool failed REPEATED_FAILURE_THRESHOLD times
             in a row
  stuck      a strategy reset happened, or STUCK_STEPS steps without progress
  selection  best-of-N / arena: the local pairwise judge could not separate the two best attempts
             (engine/agents/specialists/arena_runner/ verify_and_pick)

The advice is appended as a step note (prompt-cache contract: earlier messages are never edited); the model weighs it
against the code, which the expert never sees beyond the excerpts in the payload.

Remote models per role (agent.expert_roles, {} = today's behaviour; same endpoint, key, approval, scrubbing, card, log
and budget as above; the exploration and the edits always stay on the local model):
  planner     (alias architect) before the first step of a coding turn (not fast effort, not Plan first, not a
              resumed turn) the remote model gets the request, the requirements and the project's file list and writes
              a short plan, appended as a step note (PLAN_NOTE); the local model still reads the code and edits
  reviewer    (alias final_reviewer) after the local verification of a coding turn that changed files, the remote
              model reviews the diff of the turn (REVIEW_PROMPT of engine/coding/strategies/code_verifier.py); real problems go
              back to the local model as a note with ONE fix round. It also decides the attempt selection when mapped
  escalation  (alias hard_bug) the model of the failure / stuck triggers above; not mapped = agent.expert_model
A role not mapped is never called; with expert_roles empty the planner and the reviewer never run, so the requests are
byte-identical to the escalation-only behaviour (and with agent.expert_calls off nothing changes at all).
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: config, payload, session, turn. Every name of the old module stays importable from
# here: its imports, then its definitions (re-exports).
import ipaddress
import json
import logging
import os
import re
from collections import OrderedDict
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from engine.core import service_views, stream_events
from engine.core.i18n import msg
from engine.core.ids import new_id, utc_now_iso
from engine.security.privacy.sensitive import HEALTH, mask_identifiers, off_machine_warning, sensitive_categories

from engine.agents.strategy.expert_call.config import (
    ADVICE_NOTE, APPROVAL_ASK, APPROVAL_AUTO, ESCALATION, FAILED_VERIFICATION_ROUNDS, FAILURE, LOG_FILE,
    MAX_ADVICE_CHARS, MAX_FIELD_CHARS, MAX_OUTLINE_FILES, MAX_PAYLOAD_CHARS, MAX_PLAN_CHARS, MAX_REVIEW_PROBLEMS,
    MAX_SESSIONS, ON_VALUES, OUTLINE_SKIP, PERMISSION_TOOL, PLAN, PLANNER, PLANNER_SYSTEM, PLAN_NOTE, REVIEW,
    REVIEWER, REVIEWER_SYSTEM, REVIEW_NOTE, ROLES, ROLE_ALIASES, SELECTION, STUCK, STUCK_STEPS, SYSTEM_PROMPT,
    TRIGGERS, TRIGGER_TEXT, api_key, approval_mode, configuration, endpoint_problem, logger, role_model,
    role_models, switched_on, trigger_allowed, _agent,
)
from engine.agents.strategy.expert_call.payload import (
    Scrubber, plan_payload, project_outline, turn_payload, _cut,
)
from engine.agents.strategy.expert_call.session import (
    ExpertSession, HEALTH_REFUSE, post_chat, _health_rule,
)
from engine.agents.strategy.expert_call.turn import (
    current, final_review, pick_between, session_for, start_of_turn, _sessions,
)
