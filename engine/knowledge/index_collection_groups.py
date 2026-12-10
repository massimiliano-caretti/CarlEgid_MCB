"""
PC-4.3: shared knowledge bases with group permissions (a mixin of KnowledgeIndex, the base of CollectionsMixin).

Beside its owner account and its per-account members (knowledge_collection_members: read-only, unchanged), a
collection can be shared with groups of accounts (engine/security/auth/user_groups.py) in knowledge_collection_groups
(collection_id, group_id, access; knowledge migration step 3):

    owner   the collection's owning group (at most one): its members may write
    write   search it and open its documents, rename it, edit its description and instructions, choose its folders
            (among its owner's indexed folders) and update them
    read    search it and open its documents
Deleting it, its left-out files, its members and its groups stay with its owner (and the administrator, through the
routes). A group's membership is read at every check (the sign-in's group sync, sso_groups.py, applies at once).

Every way into a collection's content goes through collection_access / reached_collections: the listing, the chat's
and the agents' search (collection_for_user), the citation link (document_path_for), the inspector and the whole
documents. The groups' own limit on what others share (FEAT-19 collection_gate) applies to a group's grant exactly
as to a member: the safe side, shown in the sharing section as "limited".
"""

from __future__ import annotations

from typing import Any

from engine.core.i18n import msg
from engine.core.ids import utc_now_iso

ACCESS_OWNER_GROUP, ACCESS_WRITE, ACCESS_READ = "owner", "write", "read"
GRANTS = (ACCESS_READ, ACCESS_WRITE)
WRITERS = (ACCESS_OWNER_GROUP, ACCESS_WRITE)


def reach_sql(alias: str) -> str:
    """SQL true when an account (two ? placeholders, both its id) reaches the collection `alias`.id: as one of its
    members, or through a group it belongs to that the collection is shared with."""
    return (f"(EXISTS (SELECT 1 FROM knowledge_collection_members rm WHERE rm.collection_id = {alias}.id "
            f"AND rm.user_id = ?) OR EXISTS (SELECT 1 FROM knowledge_collection_groups rg JOIN user_group_members rgm "
            f"ON rgm.group_id = rg.group_id WHERE rg.collection_id = {alias}.id AND rgm.user_id = ?))")


class CollectionGroupsMixin:
    """Who reaches a collection (owner, members, groups) and with which access; the groups it is shared with."""

    # (user id, collection row) -> may this account use this collection another account shared with it: the limit of
    # its groups (FEAT-19, engine/security/auth/user_groups.collection_gate, wired by services). None: no limit.
    collection_gate = None

    def _usable(self, user_id: str | None, row: dict) -> bool:
        gate = self.collection_gate
        return gate is None or row.get("user_id") == user_id or bool(gate(user_id, row))

    def collection_row(self, collection_id: str | None) -> dict[str, Any] | None:
        """The collection's row, whoever owns it (the routes check who asks)."""
        if not collection_id:
            return None
        rows = self._db.query("SELECT * FROM knowledge_collections WHERE id = ?", (collection_id,))
        return dict(rows[0]) if rows else None

    def _group_levels(self, collection_id: str, user_id: str) -> list[tuple[str, str]]:
        """(group name, access) of the account's groups the collection is shared with."""
        return [(row["name"], row["access"]) for row in self._db.query(
            """SELECT ug.name, g.access FROM knowledge_collection_groups g
               JOIN user_group_members m ON m.group_id = g.group_id JOIN user_groups ug ON ug.id = g.group_id
               WHERE g.collection_id = ? AND m.user_id = ? ORDER BY ug.name COLLATE NOCASE""",
            (collection_id, user_id))]

    def collection_access(self, collection_id: str | None, user_id: str | None,
                          row: dict | None = None) -> str | None:
        """"owner" (its owner account), "write", "read" or None: what this account may do with the collection."""
        row = row or self.collection_row(collection_id)
        if not row:
            return None
        if row.get("user_id") == user_id:
            return ACCESS_OWNER_GROUP
        if user_id is None:
            return None
        levels = {access for _, access in self._group_levels(row["id"], user_id)}
        if levels & set(WRITERS):
            level = ACCESS_WRITE
        elif levels or self._db.query("SELECT 1 FROM knowledge_collection_members WHERE collection_id = ? "
                                      "AND user_id = ?", (row["id"], user_id)):
            level = ACCESS_READ
        else:
            return None
        return level if self._usable(user_id, row) else None

    def writable_collection(self, collection_id: str | None, user_id: str | None) -> dict[str, Any] | None:
        """The collection's row when the account owns it or may write it (its owning group, a write grant)."""
        row = self.collection_row(collection_id)
        return row if row and self.collection_access(row["id"], user_id, row) in WRITERS else None

    def reached_collections(self, user_id: str | None, *, source_id: str | None = None,
                            path: str | None = None) -> list[dict[str, Any]]:
        """
        The collections of OTHER accounts this one reaches (a member, or through a group) and may use (FEAT-19 gate);
        only those holding `source_id`, or the indexed file `path` not left out of them, when given.
        """
        if user_id is None:
            return []
        where, params = ["c.user_id IS NOT ?", reach_sql("c")], [user_id, user_id, user_id]
        if source_id is not None:
            where.append("EXISTS (SELECT 1 FROM knowledge_collection_sources cs WHERE cs.collection_id = c.id "
                         "AND cs.source_id = ?)")
            params.append(source_id)
        if path is not None:
            where.append("""EXISTS (SELECT 1 FROM knowledge_collection_sources cs JOIN knowledge_files f
                            ON f.source_id = cs.source_id WHERE cs.collection_id = c.id AND f.path = ?
                            AND NOT EXISTS (SELECT 1 FROM knowledge_collection_exclusions x
                                            WHERE x.collection_id = c.id AND x.path = f.path))""")
            params.append(path)
        rows = [dict(row) for row in self._db.query(
            f"SELECT c.* FROM knowledge_collections c WHERE {' AND '.join(where)} ORDER BY c.name COLLATE NOCASE",
            tuple(params))]
        return [row for row in rows if self._usable(user_id, row)]

    def shared_group_counts(self, collection_ids: list[str]) -> dict[str, int]:
        """Number of existing groups each collection is shared with."""
        if not collection_ids:
            return {}
        marks = ",".join("?" * len(collection_ids))
        return {row["collection_id"]: int(row["n"]) for row in self._db.query(
            f"""SELECT g.collection_id, COUNT(*) AS n FROM knowledge_collection_groups g
                JOIN user_groups ug ON ug.id = g.group_id WHERE g.collection_id IN ({marks})
                GROUP BY g.collection_id""", tuple(collection_ids))}

    def collections_overview(self, limit: int = 2000) -> list[dict[str, Any]]:
        """Every collection, whoever owns it (the admin panel, PC-4.4): its owner account, its folders, its
        per-account members and the groups it is shared with, with their access."""
        groups: dict[str, list[dict[str, str]]] = {}
        for row in self._db.query("""SELECT g.collection_id, g.group_id, g.access, ug.name
                                     FROM knowledge_collection_groups g JOIN user_groups ug ON ug.id = g.group_id
                                     ORDER BY ug.name COLLATE NOCASE"""):
            groups.setdefault(row["collection_id"], []).append(
                {"id": row["group_id"], "name": row["name"], "access": row["access"]})
        rows = self._db.query(
            """SELECT c.id, c.name, c.user_id, c.created_at,
                      (SELECT COUNT(*) FROM knowledge_collection_members m WHERE m.collection_id = c.id)
                          AS member_accounts,
                      (SELECT COUNT(*) FROM knowledge_collection_sources s WHERE s.collection_id = c.id) AS folders
               FROM knowledge_collections c ORDER BY c.name COLLATE NOCASE, c.id LIMIT ?""", (limit,))
        return [{**dict(row), "groups": groups.get(row["id"], [])} for row in rows]

    # ------------------------------------------------------------------ #
    # The groups a collection is shared with (its owner and the administrator change them, through the routes)
    # ------------------------------------------------------------------ #

    def collection_groups(self, collection_id: str) -> dict[str, Any] | None:
        """
        Every group with the collection's access for it ("" none, read, write, owner), its members, how many of
        them it reaches (its owner left out, and the ones the FEAT-19 limit of their groups keeps out: "limited"),
        and the people the collection reaches in all (groups and per-account members).
        """
        row = self.collection_row(collection_id)
        if row is None:
            return None
        members: dict[str, set[str]] = {}
        for member in self._db.query("SELECT group_id, user_id FROM user_group_members"):
            members.setdefault(member["group_id"], set()).add(member["user_id"])
        access = {grant["group_id"]: grant["access"] for grant in self._db.query(
            "SELECT group_id, access FROM knowledge_collection_groups WHERE collection_id = ?", (collection_id,))}
        reached = {user for user in self.collection_members(collection_id) if self._usable(user, row)}
        groups, owner_group = [], None
        for group in self._db.query("SELECT id, name FROM user_groups ORDER BY name COLLATE NOCASE"):
            people = members.get(group["id"], set()) - {row["user_id"]}
            usable = {user for user in people if self._usable(user, row)}
            level = access.get(group["id"], "")
            if level:
                reached |= usable
            if level == ACCESS_OWNER_GROUP:
                owner_group = group["id"]
            groups.append({"id": group["id"], "name": group["name"], "access": level,
                           "members": len(members.get(group["id"], ())), "reach": len(usable),
                           "limited": len(people) - len(usable)})
        return {"collection_id": collection_id, "owner_group": owner_group, "groups": groups, "people": len(reached),
                "member_accounts": len(self.collection_members(collection_id))}

    def set_collection_groups(self, collection_id: str, owner_group: str | None,
                              grants: dict[str, str]) -> dict[str, Any] | None:
        """Replaces the collection's owning group and per-group grants ({group id: read | write}; "" leaves a group
        out). The owning group wins over a grant of the same group. ValueError: an unknown group or access."""
        if self.collection_row(collection_id) is None:
            return None
        known = {row["id"] for row in self._db.query("SELECT id FROM user_groups")}
        wanted: dict[str, str] = {}
        for group_id, level in (grants or {}).items():
            if not level:
                continue
            if group_id not in known:
                raise ValueError(msg("Group not found"))
            if level not in GRANTS:
                raise ValueError(msg("The access of a group is read or write"))
            wanted[group_id] = level
        if owner_group:
            if owner_group not in known:
                raise ValueError(msg("Group not found"))
            wanted[owner_group] = ACCESS_OWNER_GROUP
        now = utc_now_iso()
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM knowledge_collection_groups WHERE collection_id = ?", (collection_id,))
            conn.executemany("INSERT INTO knowledge_collection_groups (collection_id, group_id, access, added_at) "
                             "VALUES (?, ?, ?, ?)",
                             [(collection_id, group, level, now) for group, level in wanted.items()])
        return self.collection_groups(collection_id)

    def collection_folders(self, collection_id: str, user_id: str | None) -> list[dict[str, Any]] | None:
        """The indexed folders of the collection's OWNER a writer chooses from (in_collection: in it now); None when
        the account may not write the collection. Only what the choice needs: never the owner's import reports."""
        row = self.writable_collection(collection_id, user_id)
        if row is None:
            return None
        chosen = {source_id for source_id in self.collection_source_ids(collection_id, user_id) or ()}
        folders = []
        for source in self.list_sources(row["user_id"]):
            connector = source.get("connector") or {}
            name = (connector.get("label") or connector.get("location") or source["path"] if connector
                    else ", ".join(source.get("folders") or []) or source["path"])
            folders.append({"id": source["id"], "kind": source["kind"], "name": name, "status": source["status"],
                            "file_count": int(source.get("file_count") or 0), "in_collection": source["id"] in chosen})
        return folders


__all__ = ["ACCESS_OWNER_GROUP", "ACCESS_READ", "ACCESS_WRITE", "CollectionGroupsMixin", "GRANTS", "WRITERS",
           "reach_sql"]
