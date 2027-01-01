"""Response contracts of the artifacts (engine/api/routes/files/artifacts.py, docs/ARTIFACTS.md §3)."""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract


class ArtifactVersion(Contract):
    version: int
    created_at: str
    author: str                  # assistant | user | page
    label: str
    files: int
    size: int
    author_id: Any = None        # the account that published it (None: before step 17, or this computer signed out)


class Artifact(Contract):
    """The owner's record: its page addresses (url = canonical, view_url / frame_url = with the owner's key,
    share_url while shared), never the share token itself."""

    id: str
    title: str
    description: str
    icon: str
    kind: str                    # page | document | slides | dashboard | design | react | mermaid | svg | code
    visibility: str              # private | shared
    current_version: int
    created_at: str
    updated_at: str
    capabilities: dict[str, Any]
    url: str
    view_url: str
    frame_url: str               # = view_url: the address the interface frames
    share_url: str
    pinned: bool
    conversation_id: Any = None
    versions: list[ArtifactVersion] = []
    role: str = "owner"          # owner | editor | commenter | viewer: an account it is shared with (members.py)
    is_owner: bool = True
    owner_name: str = ""         # a member's view: whose it is
    folder: str = ""
    shared_version: Any = None   # the version the share link shows (None: always the latest)
    embed: bool = False          # the share link may be framed by other sites (the owner turned it on)
    embed_origins: list[str] = []   # the sites allowed to frame it ([] with embed on: any site)
    merged_with: int | None = None  # a publish based on an older version, merged with this one (merge.py)


class ArtifactFix(Contract):
    """One attempt of the one-click fix of a page's runtime error (autofix.py)."""

    ok: bool
    attempt: int
    max_attempts: int                # interface.artifact_fix_attempts (0 = off)
    version: int | None = None       # the version published with the fix
    changed: str = ""                # what changed, in one line (lines, bytes)
    message: str = ""                # ok false: why nothing was published (message_key / message_params: translatable)
    model: str = ""


class ArtifactListItem(Contract):
    id: str
    title: str
    description: str
    icon: str
    kind: str
    visibility: str
    current_version: int
    updated_at: str
    pinned: bool
    url: str
    view_url: str = ""           # with the owner's signed key: what a gallery card frames as its live preview
    frame_url: str = ""          # = view_url
    conversation_id: Any = None  # the chat that created it (None: made elsewhere)
    created_at: str = ""
    is_owner: bool = True        # False: another account's, shared with the caller (scope with_me / everything)
    shared_with_me: bool = False
    owner_name: str = ""         # the display name of its owner (a shared one only)
    share_url: str = ""          # a shared one: the link it was opened with (every address is that link)
    role: str = ""               # owner | editor | commenter | viewer (given to his account); "" opened by its link
    folder: str = ""             # the owner's folder ("" none; another account's: always "")
    embed: bool = False


class ArtifactList(Contract):
    artifacts: list[ArtifactListItem]


class SharedArtifact(ArtifactListItem):
    """An artifact opened by its share link (POST /api/artifacts/shared), recorded in "Shared with you"."""
    seen_at: str = ""
    capabilities: dict[str, Any] = {}


class SharedForgotten(Contract):
    forgotten: bool


class CanvasCopy(Contract):
    """The document artifact an old canvas document was copied into (engine/assistant/artifacts/canvas_migration.py),
    None when it was not, or when the caller may not open it."""
    artifact_id: str | None


class ArtifactKinds(Contract):
    """The kinds this engine can store (the "create" tiles of the page check it)."""
    kinds: list[str]


class ArtifactFile(Contract):
    path: str
    sha256: str
    size: int
    type: str


class ArtifactFiles(Contract):
    version: int
    entry: str
    source: str = ""             # the file the kind renders from (index.md, slides.md, ...); = entry for a page
    files: list[ArtifactFile]


class ArtifactSource(Contract):
    """The text of one file of a version, as stored (the panel's Code view): no bridge script, no rendering."""

    version: int
    entry: str
    source: str
    path: str
    content: str = ""            # absent for a binary file
    truncated: bool = False
    files: list[ArtifactFile]


class ArtifactDiff(Contract):
    version: int
    against: int
    path: str
    diff: str                    # unified diff of the entry file
    added: int
    removed: int
    truncated: bool


class ArtifactAsset(Contract):
    id: str
    artifact_id: str
    name: str
    type: str
    size: int
    sha256: str
    created_at: str
    url: str


class ArtifactDeleted(Contract):
    deleted: bool


class ArtifactExport(Contract):
    """A version exported by its kind; ok False carries the reason (a tool that is not installed is named)."""
    ok: bool
    filename: str
    media_type: str
    base64: str                  # the file's bytes
    message: str
    formats: list[str]
    ai_mark: bool | None = None  # a picture or video: whether it carries the "AI-generated" mark (export_mark.py)


class ArtifactExampleFile(Contract):
    path: str
    content: str | None = None
    base64: str | None = None    # a binary file (an audio summary's audio) instead of content


class ArtifactExample(Contract):
    """One of the examples CarlEgid ships (engine/assistant/artifacts/examples): its page is /a/_example/<name>/."""
    name: str
    kind: str
    title: str                   # English: the interface translates it
    description: str
    frame_url: str
    files: list[ArtifactExampleFile]


class ArtifactExampleList(Contract):
    examples: list[ArtifactExample]


class ArtifactTodo(Contract):
    """The owner's "What is left" page refreshed from TODO_LIST.md (engine/assistant/artifacts/todo_page.py)."""
    artifact: Artifact
    changed: bool                # a new version was published (False: the list is as the current version shows it)
    created: bool
    items: int


class ArtifactApp(Contract):
    """"Install as an app" (engine/assistant/artifacts/install_app.py): the AppliCE's install page on the artifacts
    origin, with a key that outlives the viewer's 12-hour one."""

    url: str                     # absolute: /a/<id>/@<key>/_app/ at the artifacts origin
    expires_at: str              # when that address stops working (ISO, UTC)
    offline: str                 # full: the whole AppliCE works offline (the owner's); page: only its page (a member's)


class ArtifactPage(Contract):
    """A version's page as served (engine/assistant/artifacts/live_pages.py): what a viewer changes in place."""

    version: int
    against: int | None = None
    kind: str
    path: str
    html: str                    # "" when truncated
    truncated: bool = False
    morph: bool                  # the viewer may change the page it shows (version `against`) into this one in place
    scope: str = ""              # the element changed in place ("" = head and body)
    reason: str = ""             # why not: kind | files | scripts | size


class ArtifactDiffCounts(Contract):
    added: int
    removed: int
    changed: int


class ArtifactVisualDiff(Contract):
    """The rendered comparison of two versions (engine/assistant/artifacts/visual_diff.py)."""

    version: int
    against: int
    kind: str
    supported: bool
    reason: str = ""             # why not: kind | version | page | size
    before: str = ""             # the older page with data-carlegid-diff marks
    after: str = ""
    overlay: str = ""            # the newer page with the removed blocks put back as ghosts
    counts: ArtifactDiffCounts
    styles_changed: bool = False
    scripted: bool = False
