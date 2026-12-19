"""
The remote document sources of the knowledge index, wired when the services are built (engine/app/container.py):

    mailbox      engine/knowledge/mail_source.MailSyncer, mirrors under data/knowledge_mail (account of `email`)
    browsing     the pages asked about through the browser extension, under data/knowledge_browsing
    connectors   OneDrive, SharePoint, Google Drive and Confluence (PC-4.5): engine/integrations/connectors/doc_sync
                 .ConnectorSyncer, mirrors under data/knowledge_connectors; imported at its first use, so a CarlEgid
                 without connector sources never imports the connectors package (docs/CONNECTORS.md, "Off until
                 configured")
"""

from __future__ import annotations

from typing import Any


class LazyConnectorSyncer:
    """The ConnectorSyncer, built at the first call of one of its methods."""

    def __init__(self, settings: Any):
        self._settings = settings
        self._syncer = None

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        if self._syncer is None:
            from engine.integrations.connectors.doc_sync import ConnectorSyncer

            self._syncer = ConnectorSyncer(self._settings)
        return getattr(self._syncer, name)


def attach_document_sources(knowledge: Any, settings: Any) -> None:
    """The mailbox, browsing and connector sources of the index: their syncers and mirror folders."""
    from engine.knowledge.mail_source import MailSyncer

    data_dir = settings.paths.data_dir
    knowledge.mail_syncer = MailSyncer(settings)
    knowledge.mail_dir = data_dir / "knowledge_mail"
    # Pages asked about through the browser extension, when the user turned the Browsing memory on
    knowledge.browsing_dir = data_dir / "knowledge_browsing"
    knowledge.connector_syncer = LazyConnectorSyncer(settings)
    knowledge.connector_dir = data_dir / "knowledge_connectors"
    knowledge.data_dir = data_dir                  # FEAT-22: where the local PostgreSQL's password file is
