"""
A stand-in for the artifacts core (engine/assistant/artifacts/service.py) with the names the runtime calls through
engine/assistant/artifacts/runtime/access.py: get, can_view, capabilities, add_asset, read_asset, read_source,
remove_asset, role. Private artifacts are their owner's only; a shared one opens with its share token too; `members`
{user id: role} are the accounts it is shared with.
"""

from __future__ import annotations

from typing import Any


class FakeArtifactCore:
    def __init__(self):
        self.records: dict[str, dict[str, Any]] = {}
        self.assets: list[dict[str, Any]] = []

    def add(self, artifact_id: str, user_id: str | None, capabilities: Any, visibility: str = "private",
            share_token: str | None = None, title: str = "Poll", kind: str = "page",
            files: dict[str, str] | None = None, members: dict[str, str] | None = None) -> dict[str, Any]:
        self.records[artifact_id] = {"id": artifact_id, "user_id": user_id, "title": title, "visibility": visibility,
                                     "share_token": share_token, "capabilities": capabilities, "kind": kind,
                                     "files": dict(files or {}), "members": dict(members or {})}
        return self.records[artifact_id]

    def get(self, artifact_id: str, user: dict | None) -> dict[str, Any] | None:
        return self.records.get(artifact_id)

    def can_view(self, artifact: dict[str, Any], viewer: dict[str, Any]) -> bool:
        if artifact["user_id"] == viewer["user_id"] and (viewer["user_id"] is not None or viewer["local"]):
            return True
        if viewer["user_id"] in artifact.get("members", {}):
            return True
        return artifact["visibility"] == "shared" and bool(viewer["share_token"]) and \
            viewer["share_token"] == artifact["share_token"]

    def capabilities(self, artifact: dict[str, Any]) -> Any:
        return artifact["capabilities"]

    def add_asset(self, artifact: dict[str, Any], **fields: Any) -> dict[str, Any]:
        self.assets.append({"artifact_id": artifact["id"], **fields})
        return {"id": f"asset{len(self.assets)}", "url": f"/a/{artifact['id']}/assets/asset{len(self.assets)}"}

    def read_asset(self, artifact: dict[str, Any], asset_id: str) -> tuple[bytes, str, str] | None:
        for number, asset in enumerate(self.assets, 1):
            if f"asset{number}" == asset_id and asset["artifact_id"] == artifact["id"]:
                return asset["data"], asset["content_type"], asset["name"]
        return None

    def role(self, artifact: dict[str, Any], viewer: dict[str, Any]) -> str | None:
        return artifact.get("members", {}).get(viewer["user_id"])

    def read_source(self, artifact: dict[str, Any], path: str) -> bytes | None:
        found = artifact.get("files", {}).get(path)
        return found.encode("utf-8") if isinstance(found, str) else found

    def remove_asset(self, artifact: dict[str, Any], asset_id: str) -> bool:
        for number, asset in enumerate(self.assets, 1):
            if f"asset{number}" == asset_id and asset["artifact_id"] == artifact["id"] and not asset.get("removed"):
                asset["removed"] = True
                return True
        return False
