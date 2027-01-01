"""Answers of the Model Hub page's routes (engine/api/routes/system/model_hub.py, UNS-9 / UNS-23): the fields the page
reads."""

from __future__ import annotations

from engine.api.contracts import Contract


class HubOverview(Contract):
    """This computer, where downloads go, whether the Internet is blocked, the token state (none is sent)."""

    machine: dict
    models_dir: str
    datasets_dir: str
    network_blocked: bool
    token: bool


class HubSearch(Contract):
    """One page of search results and the cursor of the next one."""

    kind: str
    results: list[dict]
    next: str


class HubRepo(Contract):
    """A repository: facts, files, quantisation choices with their estimates, custom code, pickle files."""

    info: dict
    files: list[dict]
    choices: list[dict]
    custom_code: dict


class HubText(Contract):
    text: str


class HubConsent(Contract):
    """What the consent dialog shows for one file, and its single-use token."""

    token: str
    repo: str
    file: str
    size: int
    destination: str
    licence: str


class HubJob(Contract):
    id: str
    state: str


class HubJobs(Contract):
    jobs: list[dict]
    running: bool
    queued: int


class HubStopped(Contract):
    stopped: bool


class HubFinetuned(Contract):
    runs: list[dict]


class HubLocal(Contract):
    root: str
    entries: list[dict]


class HubTrashPreview(Contract):
    """OWN-3: what moving a downloaded model to the Trash would take (local_trash.preview)."""
    name: str
    path: str
    files: list[str]
    file_count: int
    bytes: int


class HubTrashed(Contract):
    name: str
    entry_id: str          # the Trash entry: restorable from Settings > Trash until it expires
    bytes: int


class HubScan(Contract):
    """The file scan of a folder or file (UNS-23) and its remote-code state."""

    path: str
    verdict: str
    files: list[dict]
    custom_code: dict
    remote_code: dict


class HubApprovals(Contract):
    approvals: list[dict]


class HubApproval(Contract):
    repo: str
    revision: str


class HubPublishPlan(Contract):
    """FEAT-4: what a publish would send (engine/domains/science/mlresearch/model_hub/publish.py plan)."""

    source: str
    repo_id: str
    kind: str                           # model | dataset
    private: bool
    files: list[dict]                   # {name, size}: never a training leftover or a key
    total: int
    card: str                           # the README written when the folder has none ("" = it has one)
    personal_data: list[dict]           # a dataset's files with personal data (masked samples)
    token: dict                         # {enabled, stored}: never the token
    url: str


class HubPublishJob(Contract):
    id: str
    state: str                          # running | done | failed
    repo_id: str
    url: str
    error: str                          # never the token
    started: float
    seconds: float
    total: int


class HubTokenState(Contract):
    """The owner's Hugging Face token (UNS-D1): never the token itself."""

    enabled: bool                       # integrations.huggingface.token_enabled (off by default)
    stored: bool                        # a token is kept in data/secrets
