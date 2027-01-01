"""
Package catalog routes (owner only): browse the packages of a git repository, then review one of them with the same
review as an uploaded file (engine/integrations/package_catalog.py, engine/api/routes/system/packages.py); installing is the
existing POST /api/packages/install with the review id, so nothing runs at install time.

  GET  /api/packages/catalog/sources   the repositories listed in settings (integrations.package_catalog.sources)
  POST /api/packages/catalog/browse    {url, confirmed}: downloads the repository ONLY with confirmed = true
  POST /api/packages/catalog/review    {browse_id, path} -> {review_id, ...the package review}
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.packages import CatalogListing, CatalogSources, PackageReview
from engine.api.dependencies import get_services, require_owner
from engine.api.routes.system.packages import _reviews
from engine.security.auth.access_policy import Access
from engine.core.i18n import msg
from engine.integrations import package_catalog, packages
from engine.integrations.mcp_oauth import user_key
from engine.core.service_views import SettingsView, UserExtensions

router = APIRouter(prefix="/api/packages/catalog", tags=["packages"])
_browses = package_catalog.CatalogBrowses()


class BrowseBody(BaseModel):
    url: str
    confirmed: bool = False               # the owner confirmed downloading this repository


class ReviewBody(BaseModel):
    browse_id: str
    path: str


@router.get("/sources", **typed(CatalogSources))
async def catalog_sources(access: Access = Depends(require_owner), services: SettingsView = Depends(get_services)):
    return {"sources": package_catalog.sources(services.settings)}


@router.post("/browse", **typed(CatalogListing))
async def browse(body: BrowseBody, access: Access = Depends(require_owner),
                 services: SettingsView = Depends(get_services)):
    try:
        url = package_catalog.check_url(body.url)
    except package_catalog.CatalogError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    if not body.confirmed:
        raise HTTPException(status_code=409, detail=msg(
            "Confirm downloading {url}: its packages are listed for review, nothing in it is run", url=url))
    try:
        listing = await asyncio.to_thread(package_catalog.browse, services.settings, url)
    except package_catalog.CatalogError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    return {"browse_id": _browses.add(user_key(access.user_id), listing), **package_catalog.public(listing)}


@router.post("/review", **typed(PackageReview))
async def review(body: ReviewBody, access: Access = Depends(require_owner),
                 services: UserExtensions = Depends(get_services)):
    package = _browses.package(body.browse_id, user_key(access.user_id), body.path)
    if package is None:
        raise HTTPException(status_code=404, detail=msg("This package is unknown or expired: browse the repository again"))
    return {"review_id": _reviews.add(user_key(access.user_id), package),
            **packages.review(services, access.user_id, package)}
