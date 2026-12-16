"""Response contracts of the artifacts' runtime capabilities (engine/api/routes/files/artifact_runtime.py)."""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract


class RuntimeViewer(Contract):
    """Who is viewing (never an e-mail): user_id None = the owner at this computer, signed out."""

    user_id: str | None
    display_name: str
    is_owner: bool


class RuntimeInfo(Contract):
    """What the bridge needs first: the declared capabilities, the viewer, the owner's decision on ask."""

    artifact_id: str
    declared: list[str]
    viewer: RuntimeViewer
    ask_permission: str               # unset | allowed | denied
    policy: dict[str, str] = {}       # the owner's global choice: {ask, connectors}: ask | never (Settings > Artifacts)
    consent: list[str] = []           # the capabilities the viewer is asked for before their first use (grants.py)
    always: list[str] = []            # the ones this viewer always allows
    kind: str = ""                    # the artifact's kind (a code AppliCE's own Run: the interface's artifact_page_run.js)


class GrantState(Contract):
    """One capability this viewer always allows an artifact (or no longer)."""

    capability: str
    always: bool


class ArtifactGrant(Contract):
    """A row of Settings > Artifacts: an artifact and a capability its viewer always allows."""

    artifact_id: str
    title: str
    kind: str
    capability: str
    granted_at: str


class ArtifactGrants(Contract):
    grants: list[ArtifactGrant]


class ArtifactPolicy(Contract):
    """Settings > Artifacts: the owner's global choice for ask and connectors."""

    ask: str                          # ask (per artifact, the default) | never
    connectors: str
    choices: list[str]


class StorageKeys(Contract):
    keys: list[str]


class StorageItem(Contract):
    key: str
    found: bool
    value: Any = None
    updated_at: str | None = None


class StorageDeleted(Contract):
    key: str
    deleted: bool


class DbDocument(Contract):
    collection: str
    id: str
    data: dict[str, Any]
    version: int
    created_at: str
    updated_at: str
    updated_by: str | None


class DbFound(Contract):
    found: bool
    document: DbDocument | None


class DbPage(Contract):
    documents: list[DbDocument]
    next: str | None                  # the `after` of the following page (None: the last page)


class DbQueryPage(Contract):
    documents: list[DbDocument]
    next_offset: int | None


class DbDeleted(Contract):
    collection: str
    id: str
    deleted: bool


class DbCollection(Contract):
    name: str
    count: int


class DbOverview(Contract):
    collections: list[DbCollection]
    documents: int
    bytes: int
    max_documents: int
    max_bytes: int


class DbBatchResult(Contract):
    results: list[dict[str, Any]]     # a document per set / update, {collection, id, deleted} per delete


class AskAnswer(Contract):
    answer: str
    model: str


class PublishedVersion(Contract):
    version: int                      # the new version of the artifact, made by its page
    merged_with: int | None = None    # a save based on an older version, merged with this one (merge.py)
    title: str | None = None          # the new name it was saved with (a CodiCEBook named at its first Save)


class PermissionState(Contract):
    capability: str
    state: str                        # unset | allowed | denied


class ConnectorGrant(Contract):
    """A connector the artifact declared: on in CarlEgid or not, the owner's decisions, its read operations."""
    name: str
    label: str
    available: bool
    allowed: str                      # unset | allowed | denied
    shared: str                       # the same, for the viewers he shares the artifact with
    operations: list[str]


class ConnectorGrants(Contract):
    artifact_id: str
    connectors: list[ConnectorGrant]


class ConnectorDecision(Contract):
    capability: str                   # connector:<name>
    state: str
    shared: str


class ConnectorAnswer(Contract):
    """A connector's answer to the page: untrusted data written by someone else, cut beyond the size limit."""
    connector: str
    operation: str
    untrusted: bool
    truncated: bool
    data: Any


class AddedFile(Contract):
    name: str
    type: str
    size: int


class DownloadCheck(Contract):
    name: str
    type: str
    size: int


class ChatFile(Contract):
    name: str
    type: str
    size: int


class ChatFiles(Contract):
    files: list[ChatFile]


class ChatFileContent(ChatFile):
    base64: str


class RuntimeComment(Contract):
    id: str
    author_id: str | None
    author_name: str
    author_kind: str                  # user | assistant
    body: str
    to_assistant: bool
    created_at: str
    version: int | None = None        # CarlEgid's answer: the version it made for the comment (comment_answer.py)
    problem: str = ""                 # CarlEgid's answer: why the change asked for was not made


class CommentThread(Contract):
    id: str
    anchor: dict[str, str] | None
    resolved: bool
    resolved_by: str | None
    author_id: str | None
    to_assistant: bool
    created_at: str
    updated_at: str
    comments: list[RuntimeComment]
    answering: bool = False           # CarlEgid's answer to its last comment is on its way


class FormSubmitted(Contract):
    """A response kept (runtime/form_responses.py): the respondent learns only its id and time."""

    id: str
    submitted_at: str


class FormResponse(Contract):
    id: str
    submitted_at: str
    account: str | None                   # the respondent's account id (None: the owner at this computer)
    name: str                             # its display name, never an e-mail
    answers: dict[str, Any]               # field id -> answer (a file: {asset, name, size, type})


class FormResponses(Contract):
    """A page of a form's responses, for its owner and editors only."""

    responses: list[FormResponse]
    next: str | None                      # the `after` of the following page (None: the last page)
    count: int
    limit: int                            # the most responses the form takes


class FormResponseDeleted(Contract):
    id: str
    deleted: bool
