"""
Document connectors synced into the knowledge index (PC-4.5): what the knowledge index calls before indexing a
connector source (engine/knowledge/index_connectors.py) and what the Documents panel asks to add one.

    service      connector (catalogue entry, settings integrations.connectors.services.<name>, secret)
    onedrive     microsoft365   Files.Read: the owner's OneDrive
    sharepoint   sharepoint     Sites.Read.All Files.Read.All: a site's document libraries
    gdrive       google         drive.readonly: a Google Drive folder
    confluence   confluence     an API token / personal access token: a space

Rules:
  - nothing is contacted unless the owner turned the connector on (enabled: true) and it is usable (hub.problem_of):
    otherwise ConnectorError before any request, name lookup or secret read;
  - the credential, the address checks and the OAuth refresh are the connector's own (rest.RestRunner): the sync
    never has a secret of its own, and a refused credential is an error of the sync (the source keeps its index and
    shows why), never of the hourly refresh;
  - the work is the source owner's (net_block.acting_for: a user who blocked the Internet with the WEB button gets no
    sync of an online service) and lights the WEB icon while it runs (net_activity.using; every httpx request is
    counted too);
  - the mirror, its limits and its state are engine/knowledge/connector_source.py's; the providers are
    doc_sync_providers.py's; a file whose name may hold secrets (the indexer's own list) is never copied.
Tests pass `transport` (httpx.MockTransport): the same requests against fake Graph / Drive / Confluence servers.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx

from engine.core.platform import net_activity, net_block
from engine.integrations.connectors import catalog, hub
from engine.integrations.connectors.config import Credential, ServiceConfig
from engine.integrations.connectors.doc_sync_providers import PROVIDERS
from engine.integrations.connectors.rest import RestRunner
from engine.integrations.connectors.spec import ConnectorError
from engine.knowledge.connector_source import SERVICES, SyncLimits, sync_mirror

CONNECTOR_OF = {"onedrive": "microsoft365", "sharepoint": "sharepoint", "gdrive": "google", "confluence": "confluence"}


class ConnectorSyncer:
    """The document services of the connectors the owner configured (wired by engine/app/document_sources.py)."""

    def __init__(self, settings: Any, transport: httpx.AsyncBaseTransport | None = None):
        self._settings = settings
        self._transport = transport

    def _config(self, service: str) -> ServiceConfig:
        name = CONNECTOR_OF.get(service)
        if name is None:
            raise ConnectorError(f"unknown document service {service[:40]!r}", kind="invalid_input")
        return hub.configured(self._settings).get(name) or ServiceConfig(name=name)

    def services(self) -> list[dict[str, Any]]:
        """Each document service with its connector's state (no I/O, no secret): for the "Add" dialog."""
        rows = []
        for service, name in CONNECTOR_OF.items():
            config = self._config(service)
            spec = catalog.get(name)
            problem = hub.problem_of(config) if config.enabled else ""
            secret = spec.auth.kind == "none" or Credential(config, hub.secrets_dir(self._settings)).configured()
            rows.append({"service": service, "label": SERVICES[service], "connector": name,
                         "connector_label": spec.label if spec else name, "enabled": config.enabled,
                         "problem": problem, "credential": bool(secret),
                         "ready": bool(config.enabled and not problem and secret),
                         "online": bool(spec and hub.goes_online(spec, config))})
        return rows

    def runner(self, service: str) -> RestRunner:
        """The connector's runner; ConnectorError (before any I/O) when it is off or not usable."""
        config = self._config(service)
        spec = catalog.get(config.name)
        if spec is None:
            raise ConnectorError(f"the {config.name} connector is not in the catalogue", kind="invalid_input")
        if not config.enabled:
            raise ConnectorError(f"the {spec.label} connector is off: turn it on in Settings > Connectors",
                                 kind="refused")
        problem = hub.problem_of(config)
        if problem:
            raise ConnectorError(f"the {spec.label} connector cannot be used: {problem}", kind="invalid_input")
        return RestRunner(spec, config, Credential(config, hub.secrets_dir(self._settings)),
                          transport=self._transport)

    def _guard(self, runner: RestRunner, user_id: str | None) -> None:
        if net_block.blocked_for(user_id) and hub.goes_online(runner.spec, runner.config):
            raise ConnectorError("the Internet is blocked for this user (the WEB button): not synchronised",
                                 kind="refused")

    async def locations(self, service: str, site: str = "", user_id: str | None = None) -> list[dict[str, str]]:
        """What the owner can choose as the root: folders, document libraries or spaces."""
        runner = self.runner(service)
        self._guard(runner, user_id)
        with net_block.acting_for(user_id), net_activity.using(f"Documents: {SERVICES[service]}"):
            return await PROVIDERS[service].locations(runner, site)

    async def sync(self, remote: dict[str, str], target: Path, limits: SyncLimits,
                   user_id: str | None = None) -> dict[str, Any]:
        """The mirror of a connector source brought up to date (connector_source.sync_mirror's counts)."""
        service = str(remote.get("service") or "")
        runner = self.runner(service)
        self._guard(runner, user_id)
        provider = PROVIDERS[service](runner, remote)
        with net_block.acting_for(user_id), net_activity.using(f"Documents: {SERVICES[service]}"):
            return await sync_mirror(provider, target, limits, skip=lambda name: sensitive(target, name))


def sensitive(target: Path, name: str) -> str:
    """Why a remote file is never copied: a name that may hold secrets (.env, id_rsa, *.pem...), "" otherwise."""
    from engine.tools.files.files import is_sensitive_in_folder

    clean = name.replace("/", "_").replace("\\", "_") or "x"
    return "name of a file that may hold secrets" if is_sensitive_in_folder(target / clean, target) else ""
