"""
find_3d_asset and fetch_3d_asset: a better model, sky or texture for a 3D scene, from the web, only when the person
wants it (docs/SCENE3D.md "Assets from the web"). create_3d_scene says what its libraries lacked or made stylized
(engine/formats/scene3d/fidelity.py: "a realistic horse" drawn as the low-poly Quaternius one) and enables
find_3d_asset; the model OFFERS a search, never runs one on its own; find_3d_asset lists candidates (CC0 first, then
CC BY; licence, author, size, preview, source page) and enables fetch_3d_asset; fetch_3d_asset downloads one only
after the person's OK in the permission dialog (always asked, full access too: licence, author, size and source
shown), checks the files (engine/integrations/assets3d/fetch.py) and keeps them in the 3D library, where the scene
composer prefers them for their items. Credits for the CC BY ones are automatic (engine/formats/scene3d/credits.py).

Registered only while scene3d.enabled and assets3d.enabled are both on; keyword-only (a request to search or download
3D models, HDRIs or textures; scene3d_words.ASSET3D_REQUEST) or enabled by the tool before. Through `carlegid
mcp-serve` like any tool: find_3d_asset when named in integrations.mcp_serve.tools (read-only), fetch_3d_asset also
in allow_modifying; its dialog travels to the client.
"""

from __future__ import annotations

import asyncio
import re
import shutil
import uuid
from pathlib import Path

from engine.core.i18n import msg
from engine.core.service_views import SettingsView, ToolCatalogue
from engine.tools.framework.base import ERROR_INVALID_INPUT, PermissionPlan, Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

FIND, FETCH = "find_3d_asset", "fetch_3d_asset"
KINDS = ("model", "hdri", "texture")
TOKEN_FILE, TOKEN_ENV = "sketchfab_api_token", "CARLEGID_SKETCHFAB_TOKEN"
NO_TOKEN = ("Not downloaded: a Sketchfab download needs the owner's own Sketchfab API token (sketchfab.com > "
            "Settings > Password & API). Tell them to set the environment variable {env} or save the token alone in "
            "{path} (readable only by them). Nothing was downloaded; a CC0 candidate from Poly Haven needs no token.")


def _app_settings(context: ToolContext):
    services: SettingsView = context.services
    return services.settings


def _settings(context: ToolContext):
    from engine.core.settings import Assets3DSettings

    return getattr(_app_settings(context), "assets3d", None) or Assets3DSettings()


def _size(size) -> str:
    if not isinstance(size, int):
        return "size shown before download"
    return f"{size / 2 ** 20:.1f} MB" if size >= 2 ** 20 / 10 else f"{size / 1024:.0f} KB"


def _line(number: int, item: dict) -> str:
    licence = item["licence"]["name"] + (", credit required" if item["licence"]["attribution"] else "")
    facts = [item["format"], _size(item.get("size_bytes"))]
    if item.get("polycount"):
        facts.append(f"{item['polycount']:,} faces")
    facts.append("animated" if item.get("animated") else "not animated")
    return (f"{number}. {item['id']}: \"{item['name']}\" by {item['author']} ({licence}); {', '.join(facts)}; "
            f"{item['fidelity']}; page {item['page']}" + (f"; preview {item['preview']}" if item.get("preview") else ""))


class FindAssetTool(Tool):
    name = FIND
    title = "Search 3D catalogues"
    group = "media"
    read_only = True
    keyword_only = True
    description = ("Searches public 3D catalogues (CC0 first, then CC BY) for a model, HDRI sky or texture for a 3D "
                   "scene; nothing is downloaded. Only after the person agreed to a search.")
    input_schema = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "English words, e.g. horse"},
            "kind": {"type": "string", "enum": list(KINDS), "default": "model", "description": "What"},
            "animated": {"type": "boolean", "description": "Needs movement clips"},
            "realistic": {"type": "boolean", "description": "Prefer realistic"},
            "cc0_only": {"type": "boolean", "description": "No credit needed"},
        },
        "required": ["query"],
    }
    output_schema = {
        "type": "object",
        "properties": {"candidates": {"type": "array", "items": {"type": "object"}},
                       "notes": {"type": "array", "items": {"type": "string"}}},
        "required": ["candidates"],
    }
    annotations = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True,
                                  open_world_hint=True)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Search the public 3D catalogues for: {query}", query=str(arguments.get("query") or "")[:120])

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.integrations.assets3d import client

        settings = _settings(context)
        query = " ".join(str(arguments.get("query") or "").split())[:120]
        kind = str(arguments.get("kind") or "model")
        if not settings.enabled:
            return ToolResult.failure("3D asset search is off (assets3d.enabled): nothing was searched.")
        if not query or kind not in KINDS:
            return ToolResult.failure("give the English words of what to find and a kind (model, hdri, texture).",
                                      ERROR_INVALID_INPUT)
        await context.status(msg("Searching the 3D catalogues: {query}", query=query))
        found, notes = await client.search(context, settings, query, kind, bool(arguments.get("animated")),
                                           bool(arguments.get("realistic")), bool(arguments.get("cc0_only")))
        shown = [{k: v for k, v in item.items() if k not in ("download", "popularity")} for item in found]
        if not found:
            lines = [f"No downloadable {kind} with a CC0 or CC BY licence was found for '{query}'."]
        else:
            lines = [f"{len(found)} candidate(s) for '{query}' ({kind}), best first:"]
            lines += [_line(number, item) for number, item in enumerate(found, 1)]
            lines.append("Show these to the person (name, author, licence, size, preview). Download one only when "
                         "they choose it: fetch_3d_asset(id) asks them first with its licence, author and size. "
                         "A CC BY one is credited automatically in every video that uses it.")
        lines += [f"Note: {note}" for note in notes]
        return ToolResult("\n".join(lines), structured={"candidates": shown, "notes": notes},
                          enable_tools=[FETCH] if found else None)


class FetchAssetTool(Tool):
    name = FETCH
    title = "Download a 3D asset"
    group = "media"
    keyword_only = True
    description = ("Downloads one find_3d_asset candidate into the person's 3D library, after their OK (the dialog "
                   "shows licence, author, size, source). Later 3D scenes use it.")
    input_schema = {
        "type": "object",
        "properties": {"id": {"type": "string", "description": "A candidate id from find_3d_asset"}},
        "required": ["id"],
    }
    output_schema = {
        "type": "object",
        "properties": {"id": {"type": "string"}, "name": {"type": "string"}, "licence": {"type": "string"},
                       "author": {"type": "string"}, "page": {"type": "string"}, "bytes": {"type": "integer"},
                       "attribution": {"type": "boolean"}, "credit": {"type": "string"},
                       "files": {"type": "object"}, "animations": {"type": "array", "items": {"type": "string"}},
                       "already": {"type": "boolean"}},
        "required": ["id", "name", "licence"],
    }
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True,
                                  open_world_hint=True)

    def permission_plan(self, arguments: dict, context: ToolContext) -> PermissionPlan | None:
        return PermissionPlan(confirms_itself=True)      # one dialog, the tool's, with the licence and the real size

    def permission_summary(self, arguments: dict) -> str:
        return msg("Download a 3D asset from a public catalogue: {id}", id=str(arguments.get("id") or "")[:120])

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.scene3d.assets_user import library_dir, load_library
        from engine.integrations.assets3d import client

        permissions = getattr(context.services, "permissions", None)
        if permissions is not None and hasattr(permissions, "take_deferred"):
            permissions.take_deferred(context.conversation_id, self.name, arguments)   # this dialog replaces it
        settings = _settings(context)
        if not settings.enabled:
            return ToolResult.failure("3D asset downloads are off (assets3d.enabled): nothing was downloaded.")
        if context.restricted:
            return ToolResult.failure("Only the owner can add assets to the 3D library: nothing was downloaded.")
        if not context.interactive or permissions is None:
            return ToolResult.failure("A download needs the person's OK in the permission dialog, and nobody can "
                                      "answer it here: nothing was downloaded.")
        item = client.candidate(str(arguments.get("id") or ""))
        if item is None:
            return ToolResult.failure("unknown or old candidate id: run find_3d_asset first and use one of its ids.",
                                      ERROR_INVALID_INPUT)
        folder = library_dir(_app_settings(context))
        asset_id = _library_id(item)
        library = load_library(folder)
        if library is not None and asset_id in library.assets and _present(folder, library.assets[asset_id]):
            entry = library.assets[asset_id]
            return self._result(asset_id, entry, already=True)
        return await self._fetch(context, settings, item, folder, asset_id, permissions)

    async def _fetch(self, context: ToolContext, settings, item: dict, folder: Path, asset_id: str,
                     permissions) -> ToolResult:
        from engine.formats.scene3d import assets_user
        from engine.integrations.assets3d import fetch
        from engine.integrations.assets3d.client import CatalogueError

        cap = int(float(settings.max_download_mb) * 2 ** 20)
        token = ""
        if item["source"] == "sketchfab":
            if not settings.sketchfab:
                return ToolResult.failure("Sketchfab is off (assets3d.sketchfab): nothing was downloaded.")
            token, path = _token(context)
            if not token:
                return ToolResult.failure(NO_TOKEN.format(env=TOKEN_ENV, path=path))
        try:
            files = await fetch.plan(context, item) if item["source"] == "polyhaven" else None
        except (fetch.Refused, CatalogueError) as error:
            return ToolResult.failure(f"Not downloaded: {error}.")
        size = sum(int(f["size"]) for f in files) if files else item.get("size_bytes")
        if isinstance(size, int) and size > cap:
            return ToolResult.failure(f"Not downloaded: {_size(size)} is more than the limit of "
                                      f"{settings.max_download_mb:g} MB (assets3d.max_download_mb).")
        summary = msg("Download the 3D asset \"{name}\" by {author} from {source} ({page}): {size}, licence {licence} "
                      "({licence_url}). It is kept in your 3D library ({folder}) and used by later 3D scenes.",
                      name=item["name"], author=item["author"], source=item["source"], page=item["page"],
                      size=_size(size), licence=item["licence"]["name"], licence_url=item["licence"]["url"],
                      folder=str(folder))
        shown = {"id": item["id"], "licence": item["licence"]["name"], "author": item["author"], "size": _size(size),
                 "source": item["page"]}
        allowed = await permissions.request(context.conversation_id, self.name, shown, summary, context.emit,
                                            force_ask=True, always_ask=True, destructive_checked=True)
        if not allowed:
            return ToolResult.failure("The person did not allow the download: nothing was downloaded.")
        await context.status(msg("Downloading the 3D asset: {name} ({size})", name=item["name"], size=_size(size)))
        incoming = folder / ".incoming" / uuid.uuid4().hex[:12]
        try:
            files = files or await fetch.plan(context, item, token)
            await fetch.download(context, files, incoming, cap)          # sizes and published MD5s checked
            kept = await asyncio.to_thread(fetch.check, incoming, files, item["kind"], cap)
            prefix = f"{item['source']}/{_slug(item['id'].split(':', 1)[1])}"
            final = folder / prefix
            hashes = await asyncio.to_thread(_move, incoming, final, kept)
            entry = fetch.entry(item, kept, str(item.get("query") or item["name"]), hashes, prefix,
                                sum(p.stat().st_size for p in final.rglob("*") if p.is_file()))
            await asyncio.to_thread(assets_user.add, folder, asset_id, entry)
        except (fetch.Refused, CatalogueError) as error:
            return ToolResult.failure(f"Not downloaded: {error}. Nothing was kept.")
        finally:
            shutil.rmtree(incoming, ignore_errors=True)
            shutil.rmtree(incoming.with_name(f"{incoming.name}.kept"), ignore_errors=True)
        return self._result(asset_id, entry)

    @staticmethod
    def _result(asset_id: str, entry: dict, already: bool = False) -> ToolResult:
        from engine.formats.scene3d.credits import line

        credit = line({**entry, "id": asset_id})
        what = entry.get("item") or ""
        lines = [(f"Already in the 3D library as {asset_id}" if already else f"Downloaded into the 3D library as "
                  f"{asset_id}") + f": \"{entry.get('name')}\" by {entry.get('author')}, {entry.get('licence')}, "
                 f"{_size(entry.get('bytes'))}, {entry.get('fidelity')}."]
        if entry.get("animations"):
            lines.append(f"Clips: {', '.join(entry['animations'][:12])}.")
        lines.append(f"Later 3D scenes with a {what.replace('_', ' ')} use it." if what else
                     "Later 3D scenes use it for an object named like it.")
        lines.append(f"Credit (shown automatically in every video that uses it): {credit}" if entry.get("attribution")
                     else f"Provenance (CC0, no credit needed): {credit}")
        structured = {"id": asset_id, "name": str(entry.get("name") or ""), "licence": str(entry.get("licence") or ""),
                      "author": str(entry.get("author") or ""), "page": str(entry.get("page") or ""),
                      "bytes": int(entry.get("bytes") or 0), "attribution": bool(entry.get("attribution")),
                      "credit": credit, "files": dict(entry.get("files") or {}),
                      "animations": list(entry.get("animations") or ()), "already": already}
        return ToolResult("\n".join(lines), structured=structured)


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", str(text))[:64] or "asset"


def _library_id(item: dict) -> str:
    return f"{item['source']}_{_slug(item['id'].split(':', 1)[1])}"


def _present(folder: Path, entry: dict) -> bool:
    files = entry.get("files") if isinstance(entry.get("files"), dict) else {}
    return bool(files) and all((folder / str(rel)).is_file() for rel in files.values())


def _move(incoming: Path, final: Path, kept: dict) -> dict[str, str]:
    """The checked files only, into their folder in the library (an older copy of the same asset replaced); returns
    {path in the folder: sha256} of what is kept."""
    import hashlib

    staged = incoming.with_name(f"{incoming.name}.kept")
    staged.mkdir(parents=True, exist_ok=True)
    wanted = set(kept["files"].values())
    for path in sorted(incoming.rglob("*")):
        relative = path.relative_to(incoming).as_posix()
        if path.is_file() and (relative in wanted or path.suffix.lower() in (".bin", ".jpg", ".jpeg", ".png", ".webp",
                                                                             ".ktx2", ".exr")):
            target = staged / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(path), str(target))
    hashes = {path.relative_to(staged).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
              for path in sorted(staged.rglob("*")) if path.is_file()}
    if final.exists():
        shutil.rmtree(final)
    final.parent.mkdir(parents=True, exist_ok=True)
    staged.replace(final)
    return hashes


def _token(context: ToolContext) -> tuple[str, str]:
    from engine.integrations.channels.base import SecretStore

    store = SecretStore(Path(_app_settings(context).paths.data_dir) / "secrets", TOKEN_FILE, TOKEN_ENV)
    return store.token(), str(store.path)


def register_asset_tools(services: ToolCatalogue) -> bool:
    """find_3d_asset and fetch_3d_asset into the registry while scene3d and assets3d are on (once)."""
    settings = getattr(services, "settings", None)
    if not getattr(getattr(settings, "scene3d", None), "enabled", False):
        return False
    if not getattr(getattr(settings, "assets3d", None), "enabled", True):
        return False
    for tool in (FindAssetTool(), FetchAssetTool()):
        if services.tools.get(tool.name) is None:
            services.tools.register(tool)
    return True
