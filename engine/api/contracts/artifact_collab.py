"""Response contracts of sharing and collaboration (engine/api/routes/files/artifact_collab.py, docs/ARTIFACTS.md §7)."""

from __future__ import annotations

from engine.api.contracts import Contract


class ArtifactMember(Contract):
    user_id: str
    display_name: str            # never an e-mail (runtime/viewer.py safe_name)
    role: str                    # viewer | commenter | editor
    added_at: str = ""


class ArtifactPerson(Contract):
    """An account of this CarlEgid the owner may share with."""
    user_id: str
    display_name: str


class ArtifactMembers(Contract):
    members: list[ArtifactMember]
    candidates: list[ArtifactPerson]      # the accounts the owner already knows (members.py candidates)
    found: list[ArtifactPerson] = []      # the accounts named exactly by ?find=


class ArtifactFolder(Contract):
    name: str
    count: int


class ArtifactFolders(Contract):
    folders: list[ArtifactFolder]


class ArtifactChat(Contract):
    """The artifact's own chat for the caller (engine/assistant/artifacts/chats.py)."""
    artifact_id: str
    chat_id: str | None = None   # None: no chat yet (POST makes it)
    created: bool = False


class AnswerArtifact(Contract):
    """An answer of a chat opened as an artifact ("Open as artifact", engine/assistant/artifacts/proactive.py)."""
    artifact_id: str
    title: str
    kind: str
    version: int
    created: bool                # False: an earlier click made it (the same artifact)
