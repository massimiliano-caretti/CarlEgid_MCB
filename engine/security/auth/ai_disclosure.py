"""
The visible AI disclosure for the network users (the owner's answer of 2026-10-14).

Regulation (EU) 2024/1689 (the AI Act), Art. 50(1), applicable from 2 August 2026: an AI system meant to interact
with people must inform them that they are interacting with an AI system, at the latest at the first interaction,
in a clear and distinguishable way, unless it is obvious to a reasonably informed person. A private single-owner
install may fall outside it, but an account of somebody else on the network is exactly the case the article
describes, so the notice is ON by default (server.network_ai_disclosure) and shown only to them:

  web interface      a first-use dialog (acknowledged once per browser) and a line under the message box, always
                     visible in every chat (interface/js/components/ai_disclosure.js, from /api/config's
                     access.ai_disclosure)
  messaging channel  the first answer of each chat to an account that is not the owner's starts with the notice
                     (channels/base.py run_turn; the chat itself keeps the answer as it was)

The owner (this computer or an admin account) sees nothing new: PD2, the owner knows (an explicit question is
answered honestly in every case, the prompts' own rule). No prompt changes (the prompt cache is untouched).
"""

from __future__ import annotations

from typing import Any

from engine.core.i18n import localized, mark, msg
from engine.core.service_views import ConversationStorage

# {assistant}: the answerer's name (prompts.identity.assistant_name), inside CarlEgid (owner, 2026-11-05: both names)
NOTICE = mark("You are talking to {assistant} in CarlEgid, an AI system: its answers are generated automatically and "
              "can be wrong. No person writes them.")
# CarlEgid's own answers: no person behind them, the same words the interface shows
SYSTEM_NOTICE = mark("You are talking to CarlEgid, an AI system: its answers are generated automatically and can be "
                     "wrong. No person writes them.")


def enabled(settings: Any) -> bool:
    """server.network_ai_disclosure (True when the setting is missing: the legal default)."""
    return bool(getattr(getattr(settings, "server", None), "network_ai_disclosure", True))


def shown_to(settings: Any, owner: bool) -> bool:
    """Whether this person gets the notice: a network user (not the owner) with the setting on."""
    return not owner and enabled(settings)


def channel_answer(services: ConversationStorage, conversation_id: str, answer: str, owner: bool, language: str | None) -> str:
    """
    The answer a messaging channel sends: the notice first when the person is not the owner and this is the first
    answer of the chat (the turn's own answer is already saved: at most one answer in the chat). A chat that cannot
    be read counts as a first one (better told twice than never).
    """
    if not shown_to(getattr(services, "settings", None), owner):
        return answer
    try:
        answers = sum(1 for item in services.conversations.list_messages(conversation_id)
                      if item.get("role") == "assistant")
    except Exception:
        answers = 0
    if answers > 1:
        return answer
    return f"{notice_text(language)}\n\n{answer}"


def notice_text(language: str | None) -> str:
    """The notice in the reader's language, with the answerer's name."""
    from engine.agents.prompts.identity import assistant_name

    name = assistant_name()
    notice = msg(SYSTEM_NOTICE) if name == "CarlEgid" else msg(NOTICE, assistant=name)
    return localized(notice, language)
