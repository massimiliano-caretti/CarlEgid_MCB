"""
The whole native connector catalogue (TODO CN-1 ... CN-7), by name, and the rows Settings / the doctor show for it.

Nothing here touches the network or reads a secret: the catalogue is data. A connector is used only when the owner
turns it on (hub.py).
"""

from __future__ import annotations

from typing import Any

from engine.integrations.connectors.catalog_automation import AUTOMATION_SPECS
from engine.integrations.connectors.catalog_cloud import CLOUD_SPECS
from engine.integrations.connectors.catalog_commerce import COMMERCE_SPECS
from engine.integrations.connectors.catalog_data import DATA_SPECS
from engine.integrations.connectors.catalog_documents import DOCUMENT_SPECS
from engine.integrations.connectors.catalog_infra import INFRA_SPECS
from engine.integrations.connectors.catalog_science import SCIENCE_SPECS
from engine.integrations.connectors.catalog_work import WORK_SPECS
from engine.integrations.connectors.spec import GROUPS, NATIVE, ConnectorSpec

CATALOG: dict[str, ConnectorSpec] = {spec.name: spec for spec in
                                     (*DOCUMENT_SPECS, *WORK_SPECS, *DATA_SPECS, *INFRA_SPECS, *CLOUD_SPECS,
                                      *SCIENCE_SPECS, *AUTOMATION_SPECS, *COMMERCE_SPECS)}


def get(name: str) -> ConnectorSpec | None:
    return CATALOG.get(str(name or "").strip().lower())


def native() -> list[ConnectorSpec]:
    return [spec for spec in CATALOG.values() if spec.status == NATIVE]


def catalogue_rows() -> list[dict[str, Any]]:
    """One row per entry for Settings and the documentation (no secret, no configuration)."""
    rows = []
    for spec in CATALOG.values():
        rows.append({
            "name": spec.name, "label": spec.label, "group": spec.group, "todo": GROUPS.get(spec.group, ""),
            "status": spec.status, "summary": spec.summary, "docs": spec.docs,
            "online": spec.online, "self_hosted": spec.self_hosted, "default_url": spec.default_url,
            "auth": spec.auth.kind if not spec.auth.oauth_token_url else "oauth2",
            "secret_hint": spec.secret_hint, "account_hint": spec.account_hint, "scopes": spec.scopes,
            "dependency": spec.dependency, "dependency_mb": spec.dependency_mb, "program": spec.program,
            "reads": [op.name for op in spec.operations if not op.write],
            "writes": [op.name for op in spec.operations if op.write], "read_only": spec.read_only,
            "notes": spec.notes})
    return rows
