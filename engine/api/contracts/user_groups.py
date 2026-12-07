"""Response contracts of the groups of accounts (engine/api/routes/system/user_groups.py, FEAT-19)."""

from __future__ import annotations

from engine.api.contracts import Contract


class UserGroup(Contract):
    id: str
    name: str
    created_at: str
    members: list[str]                     # account ids
    grants: dict[str, list[str]]           # {model, tool_group, collection: [...]}: an empty list = no limit of that kind


class UserGroupAccount(Contract):
    id: str
    name: str
    owner: bool                            # an admin account: never limited by a group


class UserGroupCollection(Contract):
    id: str
    name: str
    owner: str                             # the account that shares it (its name)


class UserGroups(Contract):
    groups: list[UserGroup]
    users: list[UserGroupAccount]
    models: list[str]
    tool_groups: list[str]
    collections: list[UserGroupCollection] = []   # the collections shared with some account (the documents feature)


class UserGroupRemoved(Contract):
    removed: bool
