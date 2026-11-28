"""
Who a chat talks with (chat spaces, storage.chat_spaces; the owner, 2026-11-21): CarlEgid, the system, or a synthetic
person. Each interlocutor keeps its chats in a chat space of its own (engine/storage/chat_spaces.py):

  "carlegid"            CarlEgid.SYSTEM: no person, no self, the agent on the loaded model (coding; VS Code always)
  "person:<person id>"  a synthetic person: the account's own reference person (who answers its turns today)

The interfaces draw "<First>.<Last>:" before every message from these labels ("CarlEgid.SYSTEM:" for CarlEgid) and
the user's own label (the account's username) before the user's messages; the model never writes them.

A chat belongs to one side for good (CHS-1, the owner 2026-11-25: "non devono essere mischiate"): the side stored when
it was made (engine/storage/chat_sides.py), and check_turn refuses (409) a turn naming the other side's answerer.

A friend (a secondary person) is not offered: she lives in her own process, which never opens a conversations file
(her host has no database), but no turn of this process can answer as her; a group chat names her in its speakers.
"""

from __future__ import annotations


from engine.agents.chat.request import ChatAccessError
from engine.core import persons
from engine.core.i18n import msg
from engine.core.ids import is_valid_id
from engine.core.service_views import ConversationStorage
from engine.storage import chat_sides, space_ids, space_routing
from engine.storage.chat_spaces import CHAT_SPACE

CarlEgid = "carlegid"
CARLEGID_LABEL = "CarlEgid.SYSTEM"
VSCODE = "vscode"


def enabled(services: ConversationStorage) -> bool:
    return space_routing.routed(getattr(services, "database", None))


def label_of(person: persons.Person) -> str:
    """ "<First>.<Last>" from her card (the first name alone without a last name)."""
    parts = [" ".join(str(part or "").split()) for part in (person.first_name, person.last_name)]
    return ".".join(part for part in parts if part)


def account_person(services: ConversationStorage, user_id: str | None) -> persons.Person:
    """The person who answers this account's turns (its own reference person, else the main one)."""
    return persons.person(persons.speaker_of(services.settings.paths.data_dir, user_id))


def offered(services: ConversationStorage, user_id: str | None) -> list[dict[str, str]]:
    """GET /api/interlocutors: CarlEgid first, then the account's person."""
    person = account_person(services, user_id)
    return [{"id": CarlEgid, "label": CARLEGID_LABEL},
            {"id": space_ids.person_space(person.id), "label": label_of(person)}]


def user_label(services: ConversationStorage, user_id: str | None) -> str:
    user = services.users.get(user_id) if user_id else None
    return str(user.get("username") or "") if user else ""


def new_chat_space(services: ConversationStorage, user_id: str | None, wanted: str | None = None, client: str | None = None) -> str:
    """The space of a chat about to be made: always CarlEgid's with this user (CarlEgid has no persons, so there is
    no other interlocutor whatever the client or `wanted` say)."""
    return space_ids.system_space(user_id)


def space_for(services: ConversationStorage, conversation_id: str | None, user_id: str | None, wanted: str | None = None,
              client: str | None = None) -> str | None:
    """The space a turn or a job on this chat runs in: an existing chat's own (its registry row, else the default
    space where it is), a new chat's from new_chat_space; None without the router."""
    database = getattr(services, "database", None)
    if not space_routing.routed(database):
        return None
    if conversation_id and is_valid_id(conversation_id):
        registered = space_routing.space_of_chat(database, conversation_id)
        if registered:
            return registered
        if space_routing.in_default(database, conversation_id):
            return None
    return new_chat_space(services, user_id, wanted, client)


def enter(services: ConversationStorage, conversation_id: str | None, user_id: str | None, wanted: str | None = None,
          client: str | None = None) -> str | None:
    """The rest of this request / task runs in space_for(...); returns it (None = the default space)."""
    space = space_for(services, conversation_id, user_id, wanted, client)
    space_routing.enter(getattr(services, "database", None), space)
    return space


def of_space(services: ConversationStorage, space: str | None, user_id: str | None) -> dict[str, str]:
    """{id, label} of the interlocutor a space belongs to (None / the default space: the account's person)."""
    database = services.database
    if space_routing.is_system(space):
        return {"id": CarlEgid, "label": CARLEGID_LABEL}
    if space and space != space_routing.default_space(database):
        try:
            kind, key = space_ids.parse(space)
        except ValueError:
            kind, key = "", ""
        if kind == space_ids.PERSON and key:
            return {"id": space, "label": label_of(persons.person(key))}
    person = account_person(services, user_id)
    return {"id": space_ids.person_space(person.id), "label": label_of(person)}


def of_side(side: str) -> dict[str, str]:
    """{id, label} of a stored side (engine/storage/chat_sides.py): CarlEgid.SYSTEM or the person it names."""
    if side == CarlEgid:
        return {"id": CarlEgid, "label": CARLEGID_LABEL}
    return {"id": side, "label": label_of(persons.person(space_ids.parse(side)[1]))}


def chat_side(services: ConversationStorage, conversation_id: str, space: str | None, user_id: str | None) -> str:
    """The side a chat belongs to (CHS-1): the one stored when it was made, else (a chat of before) its space's
    interlocutor, as the interfaces have always shown it."""
    stored = chat_sides.stored(services.database, conversation_id)
    return stored or of_space(services, space, user_id)["id"]


def answerer_name(services: ConversationStorage, conversation_id: str | None = None) -> str:
    """Who answers in a chat, by its side (CHS-2, the owner 2026-11-25: the status named the person while CarlEgid was
    selected): "CarlEgid" in CarlEgid.SYSTEM's chats, the person's name in hers (whoever she is); without a chat, or
    without the router, the current context's (prompts.identity: a turn in CarlEgid's space is CarlEgid)."""
    from engine.agents.prompts.identity import FRAMEWORK_NAME, assistant_name

    database = getattr(services, "database", None)
    if conversation_id and is_valid_id(conversation_id) and space_routing.routed(database):
        side = chat_sides.stored(database, conversation_id)
        if side is None and space_routing.is_system(space_routing.space_of_chat(database, conversation_id)):
            side = CarlEgid
        if side == CarlEgid:
            return FRAMEWORK_NAME
        if side and chat_sides.valid(side):
            return persons.name(space_ids.parse(side)[1])
    return assistant_name()


def answered_by_person(services: ConversationStorage, conversation_id: str) -> bool:
    """A person answers in this chat, not CarlEgid.SYSTEM (its stored side, else its registered space; every chat
    without the router): the PERSONS chip's "a chat with you" (GET /api/personality/now)."""
    database = getattr(services, "database", None)
    if not space_routing.routed(database) or not is_valid_id(conversation_id):
        return True
    side = chat_sides.stored(database, conversation_id)
    if side is None:
        return not space_routing.is_system(space_routing.space_of_chat(database, conversation_id))
    return side != CarlEgid


def check_turn(services: ConversationStorage, request) -> None:
    """A turn that names its answerer ("interlocutor": the web interface sends the side it is on) must be one of the
    chat's own side: never CarlEgid in a person's chat or a person in CarlEgid's (409). A chat of before CHS-1 gets
    its side written here, once ("classified"); without the router, a new chat or no answerer named: nothing."""
    wanted, conversation_id = request.interlocutor, request.conversation_id
    if not wanted or not conversation_id or not enabled(services) or not is_valid_id(conversation_id):
        return
    conversation = services.conversations.get_conversation(conversation_id)
    if not conversation:
        return
    database = services.database
    stored = chat_sides.stored(database, conversation_id)
    side = stored or of_space(services, CHAT_SPACE.get(), conversation.get("user_id"))["id"]
    if stored is None and chat_sides.valid(side):
        with database.transaction() as conn:
            chat_sides.record(conn, conversation_id, side, chat_sides.CLASSIFIED)
    if wanted != side:
        raise ChatAccessError(msg("This chat belongs to {owner}: a chat never mixes CarlEgid.SYSTEM and a person. "
                                  "Open one of {wanted}'s chats or start a new one.", owner=of_side(side)["label"],
                                  wanted=_label_of_wanted(wanted)), status_code=409)


def _label_of_wanted(wanted: str) -> str:
    try:
        return of_side(wanted)["label"] if chat_sides.valid(wanted) else wanted[:80]
    except (ValueError, OSError):
        return wanted[:80]


def annotate(services: ConversationStorage, conversation: dict | None, space: str | None = None, labels: dict | None = None,
             sides: dict | None = None) -> dict | None:
    """The conversation with "interlocutor" and "user_label" (the contract of the interfaces); unchanged without the
    router. `space`: the chat's space when the caller knows it (else the current one); `labels`: a cache of the
    users' labels for a list; `sides`: the stored sides of a list (one query), else the chat's own is read."""
    if not conversation or not enabled(services):
        return conversation
    if space is None:
        space = CHAT_SPACE.get()
    user_id = conversation.get("user_id")
    if labels is None:
        labels = {}
    if user_id not in labels:
        labels[user_id] = user_label(services, user_id)
    side = (sides.get(conversation["id"]) if sides is not None
            else chat_sides.stored(services.database, conversation["id"]))
    interlocutor = of_side(side) if side else of_space(services, space, user_id)
    return {**conversation, "interlocutor": interlocutor, "user_label": labels[user_id]}


def listed(services: ConversationStorage, wanted: str | None, found: list) -> list[dict]:
    """A chat list for the interfaces: without the router the chats as they are; with it the (space, chat) pairs of
    ConversationStore.list_conversations(with_spaces=True) annotated, only `wanted`'s chats when one is named
    ("carlegid" or "person:<id>": the sidebar lists the side it is on, the VS Code panel CarlEgid's alone)."""
    if not enabled(services):
        return found
    labels: dict = {}
    sides = chat_sides.stored_many(services.database, [conversation["id"] for _, conversation in found])
    shown = [annotate(services, conversation, space or None, labels, sides) for space, conversation in found]
    return [item for item in shown if item["interlocutor"]["id"] == wanted] if wanted else shown


def keeps_side(services: ConversationStorage, wanted: str | None):
    """A filter (space, chat rows) -> the rows of `wanted`'s side, for cross-space code listing one side's chats (the
    chat archive; one query per space); None for no filter (none wanted, or no router)."""
    if not wanted or not enabled(services):
        return None

    def keep(space: str | None, conversations: list) -> list:
        sides = chat_sides.stored_many(services.database, [conversation["id"] for conversation in conversations])
        return [conversation for conversation in conversations
                if (sides.get(conversation["id"]) or of_space(services, space, conversation["user_id"])["id"]) == wanted]

    return keep


__all__ = ["CarlEgid", "CARLEGID_LABEL", "VSCODE", "account_person", "annotate", "answerer_name", "chat_side", "check_turn", "enabled",
           "enter", "keeps_side", "label_of", "listed", "new_chat_space", "of_side", "of_space", "offered", "space_for",
           "user_label"]
