"""
Proposals waiting for the user's confirmation ("Make this a rule?", "Add this to the project knowledge?").

Curated learning: CarlEgid does not turn every piece of feedback into a permanent rule. Explicit durable instructions
("from now on...", "always/never...", "remember that...") are still saved automatically (correction_learner.py);
everything inferred from IMPLICIT signals (a revert, an undo, a discarded plan, "no, not like that" without a
durable marker) becomes a proposal shown as a card in the chat (Save / Edit / Dismiss) and in the memory panel.
The engineering knowledge base of a project (engine/coding/turn/project_knowledge.py) uses the same store: a generated
or updated knowledge file, a decision or an incident is written into the project only when the user confirms the
diff.

    kind "rule"       text = the rule; why / how / scope; confirm -> feedback memory (origin "confirmed")
    kind "knowledge"  target = file to write, new_content = its full new text, diff = what changes,
                      base_hash = hash of the file when proposed (a file changed meanwhile is a conflict)

Pending proposals expire (memory.proposal_expiry_days); expired, dismissed, withdrawn and confirmed ones are kept a
while for the cards of old chats, then pruned. Stored in data/proposals.json (small; one lock per process).
"""

from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path
from typing import Any

from engine.core.ids import new_id
from engine.core.service_views import ConversationStorage, MemoryKnowledge


logger = logging.getLogger(__name__)

PENDING, CONFIRMED, DISMISSED, EXPIRED, WITHDRAWN = "pending", "confirmed", "dismissed", "expired", "withdrawn"
KIND_RULE, KIND_KNOWLEDGE = "rule", "knowledge"
DEFAULT_EXPIRY_DAYS = 7.0
RESOLVED_RETENTION_S = 60 * 24 * 3600          # resolved proposals are forgotten after this
MAX_PROPOSALS = 500
CARD_KIND = "proposal"


class ProposalStore:
    def __init__(self, path: Path, expiry_days: float = DEFAULT_EXPIRY_DAYS):
        self._path = Path(path)
        self._lock = threading.Lock()
        self.expiry_days = expiry_days

    # ------------------------------------------------------------------ storage
    def _load(self) -> dict[str, dict]:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save(self, data: dict[str, dict]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        temporary.replace(self._path)

    def _expire(self, data: dict[str, dict], now: float) -> bool:
        changed = False
        for proposal in list(data.values()):
            if proposal.get("status") == PENDING and float(proposal.get("expires_at") or 0) <= now:
                proposal["status"], proposal["resolved_at"] = EXPIRED, now
                changed = True
            elif (proposal.get("status") != PENDING
                  and now - float(proposal.get("resolved_at") or proposal.get("created_at") or now) > RESOLVED_RETENTION_S):
                data.pop(proposal["id"], None)
                changed = True
        if len(data) > MAX_PROPOSALS:                 # oldest first
            for old in sorted(data.values(), key=lambda item: float(item.get("created_at") or 0))[:len(data) - MAX_PROPOSALS]:
                data.pop(old["id"], None)
            changed = True
        return changed

    # ------------------------------------------------------------------ API
    def create(self, kind: str, user_id: str | None, conversation_id: str | None, text: str, **fields: Any) -> dict:
        now = time.time()
        expiry_days = float(fields.pop("expiry_days", None) or self.expiry_days or DEFAULT_EXPIRY_DAYS)
        proposal = {"id": new_id(), "kind": kind, "status": PENDING, "user_id": user_id,
                    "conversation_id": conversation_id, "text": text, "created_at": now,
                    "expires_at": now + expiry_days * 86400, "resolved_at": None, **fields}
        with self._lock:
            data = self._load()
            self._expire(data, now)
            data[proposal["id"]] = proposal
            self._save(data)
        return dict(proposal)

    def get(self, proposal_id: str) -> dict | None:
        with self._lock:
            data = self._load()
            if self._expire(data, time.time()):
                self._save(data)
            proposal = data.get(str(proposal_id or ""))
        return dict(proposal) if proposal else None

    def update(self, proposal_id: str, **fields: Any) -> dict | None:
        with self._lock:
            data = self._load()
            proposal = data.get(str(proposal_id or ""))
            if proposal is None:
                return None
            proposal.update(fields)
            if fields.get("status") and fields["status"] != PENDING:
                proposal["resolved_at"] = time.time()
            self._save(data)
            return dict(proposal)

    def resolve(self, proposal_id: str, status: str, only_pending: bool = True, **fields: Any) -> dict | None:
        """Moves a proposal out of pending (None when it does not exist or, with only_pending, is not pending)."""
        with self._lock:
            data = self._load()
            self._expire(data, time.time())
            proposal = data.get(str(proposal_id or ""))
            if proposal is None or (only_pending and proposal.get("status") != PENDING):
                self._save(data)
                return None
            proposal.update(fields, status=status, resolved_at=time.time())
            self._save(data)
            return dict(proposal)

    def list(self, user_id: str | None, status: str | None = PENDING, kind: str | None = None,
             conversation_id: str | None = None) -> list[dict]:
        with self._lock:
            data = self._load()
            if self._expire(data, time.time()):
                self._save(data)
        found = [dict(p) for p in data.values()
                 if p.get("user_id") == user_id and (status is None or p.get("status") == status)
                 and (kind is None or p.get("kind") == kind)
                 and (conversation_id is None or p.get("conversation_id") == conversation_id)]
        return sorted(found, key=lambda item: -float(item.get("created_at") or 0))

    def find_pending(self, user_id: str | None, kind: str, text: str, **match: Any) -> dict | None:
        """A pending proposal with the same text (no duplicate cards for the same suggestion)."""
        wanted = " ".join(str(text or "").lower().split())
        for proposal in self.list(user_id, PENDING, kind):
            if " ".join(str(proposal.get("text") or "").lower().split()) == wanted and all(
                    proposal.get(key) == value for key, value in match.items()):
                return proposal
        return None


def proposal_store(services: MemoryKnowledge) -> ProposalStore:
    """The store of the engine (created on first use, kept on the services)."""
    store = getattr(services, "proposals", None)
    if store is None:
        days = float(getattr(services.settings.memory, "proposal_expiry_days", DEFAULT_EXPIRY_DAYS) or DEFAULT_EXPIRY_DAYS)
        store = ProposalStore(services.settings.paths.data_dir / "proposals.json", days)
        try:
            services.proposals = store
        except AttributeError:                       # read-only service views (tests, isolated runs)
            pass
    return store


def proposal_card(proposal: dict) -> dict[str, Any]:
    """Chat attachment shown as the proposal card (its state is read from the engine when it is rendered)."""
    card = {"id": new_id(), "kind": CARD_KIND, "name": "proposal", "proposal_id": proposal["id"],
            "proposal_kind": proposal.get("kind"), "text": proposal.get("text", "")}
    for key in ("section", "diff", "target_label", "reason", "description", "language", "steps"):
        if proposal.get(key):
            card[key] = proposal[key] if key != "diff" else str(proposal[key])[:6000]
    if proposal.get("code"):
        card["code"] = str(proposal["code"])[:2000]              # a skill: the start of the script on the card
    return card


def public(proposal: dict) -> dict:
    """What the interface sees (no full file contents)."""
    hidden = {"new_content", "base_hash", "user_id"}
    return {key: value for key, value in proposal.items() if key not in hidden}


async def attach_to_last_answer(services: ConversationStorage, conversation_id: str, card: dict, emit) -> None:
    """The card goes with the last answer of the chat (it reappears when the chat is reloaded)."""
    from engine.core import stream_events

    try:
        messages = services.conversations.list_messages(conversation_id)
        last_assistant = next((m for m in reversed(messages) if m["role"] == "assistant"), None)
        if last_assistant:
            services.conversations.append_attachment(last_assistant["id"], card)
    except Exception as exc:                          # the card is a help: never breaks the turn
        logger.warning("Proposal card not stored: %s", exc)
    if emit is not None:
        await emit(stream_events.attachment(card))
