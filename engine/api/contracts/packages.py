"""Response contracts of the packages and their catalog (engine/api/routes/system/{packages,package_catalog}.py; the
export is a file)."""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract


class ExportableItem(Contract):
    name: str
    description: str


class PackageItemReview(Contract):
    """An item of a package under review (engine/integrations/packages/installing.py review)."""

    kind: str
    name: str
    content: str                 # the first characters only
    truncated: bool
    target: str
    installable: bool
    conflict: bool
    problems: list[Any]


class PackageReview(Contract):
    """A package read for review, nothing installed yet; the review id is used once by POST /api/packages/install."""

    review_id: str
    items: list[PackageItemReview]
    requires: dict[str, Any]     # declared, detected, undeclared


class PackageInstalled(Contract):
    installed: list[dict[str, Any]]      # {kind, name, target}
    skipped: list[dict[str, Any]]        # {kind, name, reason}


class CatalogSources(Contract):
    sources: list[str]


class CatalogListing(Contract):
    """The packages of a browsed repository (engine/integrations/package_catalog.py public)."""

    browse_id: str
    url: str
    packages: list[dict[str, Any]]
