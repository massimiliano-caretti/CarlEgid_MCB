"""
Who is viewing an artifact (the `viewer` capability): {user_id, display_name, is_owner}, never an e-mail.

  user_id        the signed-in account, or None for the owner at this computer with nobody signed in
  display_name   the account's display name, else its user name; an e-mail address in either is cut to its local
                 part (a user name may be an address: the page must never learn it)
  is_owner       the viewer owns the artifact (the same account; the local owner owns what was made signed out)

`key` is the viewer's own key for the per-viewer storage: the account id, LOCAL_KEY for the signed-out owner. It is
never sent to the page.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

LOCAL_KEY = "local"
MAX_NAME_CHARS = 80
EMAIL = re.compile(r"<?\s*([^\s<>@]+)@[^\s<>@]+\.[^\s<>@]+\s*>?")


def safe_name(value: str | None) -> str:
    """A display name with every e-mail address cut to its local part ("Max <max@x.it>" -> "Max")."""
    text = (value or "").strip()
    if not text:
        return ""
    without = EMAIL.sub("", text).strip()
    if not without:                       # the name WAS an address: its local part
        match = EMAIL.search(text)
        without = match.group(1) if match else ""
    return " ".join(without.split())[:MAX_NAME_CHARS]


@dataclass(frozen=True)
class Viewer:
    user_id: str | None
    display_name: str
    is_owner: bool
    key: str                               # the per-viewer storage key (never sent to the page)
    admin: bool = False                    # the owner of CarlEgid (an admin account, or this computer signed out)

    def public(self) -> dict[str, Any]:
        """What the page may know."""
        return {"user_id": self.user_id, "display_name": self.display_name, "is_owner": self.is_owner}

    @property
    def author(self) -> str:
        """The `updated_by` of what this viewer writes: the account id, LOCAL_KEY when signed out."""
        return self.key


def viewer_for(user: dict[str, Any] | None, artifact: dict[str, Any], admin: bool) -> Viewer:
    """The viewer of `artifact`: `user` signed in (or None at this computer); `admin` = the owner of CarlEgid."""
    owner_id = artifact.get("user_id")
    if user is None:
        return Viewer(None, "", owner_id is None, LOCAL_KEY, admin)
    name = safe_name(user.get("display_name")) or safe_name(user.get("username"))
    return Viewer(user["id"], name, owner_id == user["id"], user["id"], admin)
