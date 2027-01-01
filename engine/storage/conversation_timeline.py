"""
A chat laid out for an export (Markdown, HTML, JSONL, PDF): its visible messages in order, each with its speaker
label, and, only when the export asks for them, the kept earlier versions placed where they belong.

  labels(conversation)              {"assistant", "user"} from the conversation's "interlocutor" / "user_label"
                                    (the engine no longer sends them: an imported or older chat may); None without them
  speaker(message, labels)          "First.Last" of one message ("" without labels): the user's own label, a group
                                    chat's speaker card, else the chat's interlocutor; the same rule as the
                                    VS Code chat's lib/speaker_label.js
  build(conversation, messages, hidden=())   [Turn | EarlierVersion] in reading order

An earlier version is a group of hidden rows (ConversationStore.hidden_messages): a regenerated answer (its group is
the user message it answered) or an edited branch ("edit:<previous message id>", "edit:start:<chat id>"). It is
placed after the turn it belongs to, before the next user message; a group whose anchor is gone goes at the end.
"""

from __future__ import annotations

from dataclasses import dataclass, field

EDIT_PREFIX, START_PREFIX = "edit:", "edit:start:"
ANSWER, BRANCH = "answer", "branch"


@dataclass(frozen=True)
class Turn:
    message: dict
    speaker: str = ""                   # "First.Last" (no colon), "" when the chat has no labels


@dataclass
class EarlierVersion:
    kind: str                           # ANSWER | BRANCH
    number: int                         # 1-based among the kept versions of its group
    group: str
    turns: list[Turn] = field(default_factory=list)


def _clean(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def labels(conversation: dict | None) -> dict[str, str] | None:
    assistant = _clean(((conversation or {}).get("interlocutor") or {}).get("label"))
    return {"assistant": assistant, "user": _clean(conversation.get("user_label"))} if assistant else None


def speaker_card(message: dict) -> dict | None:
    return next((card for card in message.get("attachments") or []
                 if isinstance(card, dict) and card.get("kind") == "speaker"), None)


def speaker(message: dict, chat_labels: dict[str, str] | None) -> str:
    if not chat_labels or message.get("role") not in ("user", "assistant"):
        return ""
    if message["role"] == "user":
        return chat_labels["user"]
    card = speaker_card(message) or {}
    return _clean(card.get("label")) or _clean(card.get("name")) or chat_labels["assistant"]


def _anchor(group: str) -> tuple[str, str]:
    """(kind, id of the visible message the group hangs on; "" = the chat's start)."""
    if group.startswith(START_PREFIX):
        return BRANCH, ""
    if group.startswith(EDIT_PREFIX):
        return BRANCH, group[len(EDIT_PREFIX):]
    return ANSWER, group


def _versions(hidden: list[dict], chat_labels) -> dict[str, list[EarlierVersion]]:
    """The hidden rows as versions, by group (rows come ordered by group, version, seq)."""
    found: dict[str, list[EarlierVersion]] = {}
    for message in hidden:
        group = str(message.get("variant_group") or "")
        if not group:
            continue
        versions = found.setdefault(group, [])
        index = message.get("variant_index")
        if not versions or versions[-1].number != index:
            versions.append(EarlierVersion(_anchor(group)[0], index, group))
        versions[-1].turns.append(Turn(message, speaker(message, chat_labels)))
    for versions in found.values():                         # the stored indexes may skip: shown as 1, 2, 3...
        for number, version in enumerate(versions, 1):
            version.number = number
    return found


def build(conversation: dict, messages: list[dict], hidden: list[dict] | tuple = ()) -> list[Turn | EarlierVersion]:
    chat_labels = labels(conversation)
    turns = [Turn(message, speaker(message, chat_labels)) for message in messages]
    if not hidden:
        return list(turns)
    position = {message["id"]: index for index, message in enumerate(messages)}
    users = [index for index, message in enumerate(messages) if message.get("role") == "user"]
    placed: dict[int, list[EarlierVersion]] = {}
    for group, versions in _versions(list(hidden), chat_labels).items():
        anchor = _anchor(group)[1]
        at = position.get(anchor, len(messages)) if anchor else -1
        slot = next((index for index in users if index > at), len(messages)) if at < len(messages) else len(messages)
        placed.setdefault(slot, []).extend(versions)
    laid: list[Turn | EarlierVersion] = []
    for index, turn in enumerate(turns):
        laid.extend(placed.get(index, ()))
        laid.append(turn)
    laid.extend(placed.get(len(messages), ()))
    return laid
