"""
Package routes (owner only): export a package file, inspect one for review, install the chosen items.
The mechanism is in engine/integrations/packages/; nothing in a package runs at install time.
"""

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field

from engine.api.contracts import typed
from engine.api.contracts.packages import ExportableItem, PackageInstalled, PackageReview
from engine.api.dependencies import get_services, read_upload, require_owner
from engine.security.auth.access_policy import Access
from engine.core.i18n import msg
from engine.integrations import packages
from engine.integrations.mcp_oauth import user_key
from engine.core.service_views import UserExtensions

router = APIRouter(prefix="/api/packages", tags=["packages"])
_reviews = packages.PackageReviews()


class ItemRef(BaseModel):
    kind: str
    name: str


class ExportBody(BaseModel):
    name: str = "package"
    description: str = ""
    items: list[ItemRef] = Field(default_factory=list)


class InstallBody(BaseModel):
    review_id: str
    items: list[ItemRef] = Field(default_factory=list)


@router.get("/items", **typed(dict[str, list[ExportableItem]]))
async def exportable_items(access: Access = Depends(require_owner), services: UserExtensions = Depends(get_services)):
    """What can be put in a package, per kind."""
    return packages.exportable(services, access.user_id)


@router.post("/export")
async def export_package(body: ExportBody, access: Access = Depends(require_owner),
                         services: UserExtensions = Depends(get_services)):
    try:
        data = packages.build_package(services, access.user_id, body.name, body.description,
                                      [item.model_dump() for item in body.items])
    except packages.PackageError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    filename = f"{packages.item_name(body.name)}.carlegid.zip"
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.post("/inspect", **typed(PackageReview))
async def inspect_package(file: UploadFile = File(...), access: Access = Depends(require_owner),
                          services: UserExtensions = Depends(get_services)):
    """Reads a package (in memory only) and returns everything for review; nothing is installed yet."""
    data = await read_upload(file, packages.MAX_PACKAGE_BYTES)
    try:
        package = packages.read_package(data)
    except packages.PackageError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    return {"review_id": _reviews.add(user_key(access.user_id), package),
            **packages.review(services, access.user_id, package)}


@router.post("/install", **typed(PackageInstalled))
async def install_package(body: InstallBody, access: Access = Depends(require_owner),
                          services: UserExtensions = Depends(get_services)):
    """Installs the items the owner chose from a reviewed package (the review is used once)."""
    package = _reviews.take(body.review_id, user_key(access.user_id))
    if package is None:
        raise HTTPException(status_code=404, detail=msg("This review is unknown or expired: open the package again"))
    # Connectors are added disabled: no reload, nothing starts until the owner enables them
    return await packages.install(services, access.user_id, package, [item.model_dump() for item in body.items])
