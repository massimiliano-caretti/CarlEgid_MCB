"""
The providers of the document sync (PC-4.5): what lists and downloads the items of a connector source for the
mirror of engine/knowledge/connector_source.py. Every request goes through the connector's RestRunner (rest.py):
its credential (OAuth refresh, vault / environment secret), its address checks (the catalogue's hosts over https
and pinned public addresses for a cloud API, the SSRF guard for a self-hosted Confluence), no redirect followed
except Graph's pre-authenticated download address (GRAPH_DOWNLOAD_HOSTS, without the credential), listings read
up to rest.MAX_BYTES a page and files streamed into the mirror's own size-limited sink.

  GraphProvider       OneDrive (/me/drive) and SharePoint document libraries (/drives/{id}): the whole drive
                      through /root/delta (the deltaLink kept as the cursor: only the changes at the next sync; an
                      expired one, HTTP 410, starts a full listing again), a folder by walking its children (delta
                      works on the root only in OneDrive for Business and SharePoint); /items/{id}/content
  DriveProvider       Google Drive: files.list of a folder and its sub-folders (a full listing compared with the
                      mirror: Drive's changes.list covers the whole drive, not one folder); files.get alt=media for
                      a stored file, files.export for a Google Doc (.docx), Sheet (.xlsx), Slides (.pptx), Drawing
                      (.pdf); the other Google types (forms, sites, shortcuts) are not documents
  ConfluenceProvider  Confluence Cloud or Data Center REST v1: the current pages of a space (version number as the
                      version); a page's storage format written as an HTML document with its title, author and date
"""

from __future__ import annotations

import html
import json
import re
from typing import Any, Callable
from urllib.parse import quote, urlsplit

from engine.integrations.connectors.catalog_documents import DRIVE, GRAPH
from engine.integrations.connectors.rest import RestRunner
from engine.integrations.connectors.spec import ConnectorError, free_segment, identifier
from engine.knowledge.connector_source import ItemFailed, Listing, RemoteItem, TooLarge

MAX_PAGES = 500                  # pages of one listing (a runaway pagination stops here, saying so)
PAGE_SIZE = 200
# Graph sends a file's content from a pre-authenticated address on these hosts (a 302 from /content)
GRAPH_DOWNLOAD_HOSTS = (".sharepoint.com", ".sharepoint-df.com", ".1drv.com", ".onedrive.com", ".livefilestore.com",
                        ".svc.ms")
GRAPH_SELECT = "id,name,file,folder,size,eTag,cTag,deleted,root,lastModifiedDateTime"
ITEM_ERRORS = (403, 404, 410)    # one item gone or not readable: the sync goes on
DRIVE_FOLDER = "application/vnd.google-apps.folder"
GOOGLE_TYPE = "application/vnd.google-apps."
OFFICE = "application/vnd.openxmlformats-officedocument."
DRIVE_EXPORTS = {
    GOOGLE_TYPE + "document": (OFFICE + "wordprocessingml.document", ".docx"),
    GOOGLE_TYPE + "spreadsheet": (OFFICE + "spreadsheetml.sheet", ".xlsx"),
    GOOGLE_TYPE + "presentation": (OFFICE + "presentationml.presentation", ".pptx"),
    GOOGLE_TYPE + "drawing": ("application/pdf", ".pdf"),
}
DRIVE_FIELDS = "nextPageToken,files(id,name,mimeType,modifiedTime,size,version)"
DRIVE_ID = re.compile(r"^[A-Za-z0-9_-]{1,200}$")
HOST = re.compile(r"^[A-Za-z0-9.-]{1,253}$")
PAGE_JSON_LIMIT = 50 * 1024 * 1024


def _item_failed(exc: ConnectorError) -> Exception:
    return ItemFailed(str(exc)) if exc.status in ITEM_ERRORS else exc


def graph_site(site: str) -> str:
    """The Graph path of a SharePoint site: an id (host,guid,guid), host:/sites/name, or the site's web address."""
    text = str(site or "").strip()
    if text.startswith("https://"):
        parts = urlsplit(text)
        text = f"{parts.hostname}:{parts.path.rstrip('/') or '/'}"
    host, colon, path = text.partition(":")
    if not colon:
        return identifier("site", text)                         # a site id: host,site-guid,web-guid
    if not HOST.match(host) or ".." in path.split("/"):
        raise ConnectorError(f"site: not a SharePoint site address ({text[:80]!r})", kind="invalid_input")
    return f"{host}:/{quote(path.strip('/'), safe='/')}"


class GraphProvider:
    """OneDrive (service onedrive: location = a folder path) and SharePoint (location = a library id)."""

    def __init__(self, runner: RestRunner, remote: dict[str, str]):
        self.runner = runner
        self.label = runner.spec.label
        if remote["service"] == "onedrive":
            self.drive = f"{GRAPH}/me/drive"
            self.folder = remote.get("location", "").strip("/")
        else:
            self.drive = f"{GRAPH}/drives/{free_segment('location', remote['location'])}"
            self.folder = remote.get("folder", "").strip("/")
        if ".." in self.folder.split("/"):
            raise ConnectorError("folder: '..' is not allowed", kind="invalid_input")

    async def _pages(self, url: str, query: dict[str, Any]):
        for _ in range(MAX_PAGES):
            page = await self.runner.fetch(url, query)
            yield page if isinstance(page, dict) else {}
            url, query = (page.get("@odata.nextLink") if isinstance(page, dict) else None), {}
            if not url:
                return
        raise ConnectorError(f"{self.label}: more than {MAX_PAGES} pages in one listing")

    @staticmethod
    def _item(entry: dict) -> RemoteItem:
        version = entry.get("cTag") or entry.get("eTag") or entry.get("lastModifiedDateTime") or ""
        size = entry.get("size")
        return RemoteItem(str(entry["id"]), str(entry.get("name") or "document"), str(version),
                          int(size) if isinstance(size, int) else None)

    async def listing(self, cursor: str) -> Listing:
        return await self._walk() if self.folder else await self._delta(cursor)

    async def _delta(self, cursor: str) -> Listing:
        items: dict[str, RemoteItem] = {}
        removed: set[str] = set()
        last: dict = {}
        try:
            async for page in self._pages(cursor or f"{self.drive}/root/delta",
                                          {} if cursor else {"$select": GRAPH_SELECT}):
                last = page
                for entry in page.get("value") or []:
                    if not isinstance(entry, dict) or not entry.get("id"):
                        continue
                    if entry.get("deleted"):
                        removed.add(str(entry["id"]))
                        items.pop(str(entry["id"]), None)
                    elif isinstance(entry.get("file"), dict):
                        items[str(entry["id"])] = self._item(entry)
        except ConnectorError as exc:
            if exc.status == 410 and cursor:          # the cursor expired: the whole drive listed again
                return await self._delta("")
            raise
        return Listing(list(items.values()), removed - set(items), complete=not cursor,
                       cursor=str(last.get("@odata.deltaLink") or ""))

    async def _walk(self) -> Listing:
        items: list[RemoteItem] = []
        queue = [f"{self.drive}/root:/{quote(self.folder, safe='/')}:/children"]
        while queue:
            async for page in self._pages(queue.pop(0), {"$top": PAGE_SIZE, "$select": GRAPH_SELECT}):
                for entry in page.get("value") or []:
                    if not isinstance(entry, dict) or not entry.get("id"):
                        continue
                    if isinstance(entry.get("folder"), dict):
                        queue.append(f"{self.drive}/items/{quote(str(entry['id']), safe='')}/children")
                    elif isinstance(entry.get("file"), dict):
                        items.append(self._item(entry))
        return Listing(items, complete=True)

    async def download(self, item: RemoteItem, write: Callable[[bytes], None]) -> None:
        try:
            await self.runner.download(f"{self.drive}/items/{quote(item.id, safe='')}/content", None, write,
                                       redirect_hosts=GRAPH_DOWNLOAD_HOSTS)
        except ConnectorError as exc:
            raise _item_failed(exc) from None

    @staticmethod
    async def locations(runner: RestRunner, site: str = "") -> list[dict[str, str]]:
        """OneDrive: the root's folders (their paths); SharePoint: the site's document libraries."""
        if runner.spec.name == "sharepoint":
            answer = await runner.fetch(f"{GRAPH}/sites/{graph_site(site)}/drives")
            return [{"id": str(d["id"]), "label": str(d.get("name") or d["id"])}
                    for d in (answer or {}).get("value") or [] if isinstance(d, dict) and d.get("id")]
        answer = await runner.fetch(f"{GRAPH}/me/drive/root/children", {"$top": PAGE_SIZE, "$select": "id,name,folder"})
        return [{"id": str(e["name"]), "label": str(e["name"])} for e in (answer or {}).get("value") or []
                if isinstance(e, dict) and e.get("name") and isinstance(e.get("folder"), dict)]


class DriveProvider:
    """Google Drive: location = a folder id ("root" = My Drive), with its sub-folders."""

    def __init__(self, runner: RestRunner, remote: dict[str, str]):
        self.runner = runner
        self.label = "Google Drive"
        self.folder = remote.get("location") or "root"
        if not DRIVE_ID.match(self.folder):
            raise ConnectorError(f"location: not a Google Drive folder id ({self.folder[:60]!r})",
                                 kind="invalid_input")

    async def _children(self, folder: str, extra: str = ""):
        query = {"q": f"'{folder}' in parents and trashed = false{extra}", "fields": DRIVE_FIELDS,
                 "pageSize": 1000, "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
        for _ in range(MAX_PAGES):
            page = await self.runner.fetch(f"{DRIVE}/files", query)
            page = page if isinstance(page, dict) else {}
            for entry in page.get("files") or []:
                if isinstance(entry, dict) and DRIVE_ID.match(str(entry.get("id") or "")):
                    yield entry
            if not page.get("nextPageToken"):
                return
            query = {**query, "pageToken": page["nextPageToken"]}
        raise ConnectorError(f"Google Drive: more than {MAX_PAGES} pages in one folder")

    async def listing(self, cursor: str) -> Listing:
        items: list[RemoteItem] = []
        queue, seen = [self.folder], {self.folder}
        while queue:
            async for entry in self._children(queue.pop(0)):
                kind, name = str(entry.get("mimeType") or ""), str(entry.get("name") or "document")
                version = str(entry.get("version") or entry.get("modifiedTime") or "")
                if kind == DRIVE_FOLDER:
                    if entry["id"] not in seen:
                        seen.add(entry["id"])
                        queue.append(entry["id"])
                elif kind in DRIVE_EXPORTS:
                    export, suffix = DRIVE_EXPORTS[kind]
                    named = name if name.lower().endswith(suffix) else name + suffix
                    items.append(RemoteItem(entry["id"], named, version, None, hint=export))
                elif not kind.startswith(GOOGLE_TYPE):
                    size = str(entry.get("size") or "")
                    items.append(RemoteItem(entry["id"], name, version, int(size) if size.isdigit() else None))
        return Listing(items, complete=True)

    async def download(self, item: RemoteItem, write: Callable[[bytes], None]) -> None:
        url = f"{DRIVE}/files/{quote(item.id, safe='')}" + ("/export" if item.hint else "")
        query = {"mimeType": item.hint} if item.hint else {"alt": "media", "supportsAllDrives": "true"}
        try:
            await self.runner.download(url, query, write)
        except ConnectorError as exc:
            raise _item_failed(exc) from None

    @staticmethod
    async def locations(runner: RestRunner, site: str = "") -> list[dict[str, str]]:
        """The folders of My Drive's root."""
        drive = DriveProvider(runner, {"location": "root"})
        return [{"id": entry["id"], "label": str(entry.get("name") or entry["id"])} async for entry in
                drive._children("root", f" and mimeType = '{DRIVE_FOLDER}'")]


class ConfluenceProvider:
    """Confluence: location = a space key; its current pages."""

    def __init__(self, runner: RestRunner, remote: dict[str, str]):
        self.runner = runner
        self.label = "Confluence"
        self.base = runner.config.url.rstrip("/")
        if not self.base:
            raise ConnectorError("Confluence: no address (url) configured", kind="invalid_input")
        self.space = identifier("space", remote.get("location", ""))

    async def listing(self, cursor: str) -> Listing:
        items: list[RemoteItem] = []
        for page_number in range(MAX_PAGES):
            answer = await self.runner.fetch(f"{self.base}/rest/api/content", {
                "spaceKey": self.space, "type": "page", "status": "current", "expand": "version",
                "limit": PAGE_SIZE // 2, "start": page_number * (PAGE_SIZE // 2)})
            results = (answer or {}).get("results") or [] if isinstance(answer, dict) else []
            for page in results:
                if isinstance(page, dict) and str(page.get("id") or "").isdigit():
                    version = page.get("version") if isinstance(page.get("version"), dict) else {}
                    items.append(RemoteItem(str(page["id"]), f"{page.get('title') or 'page'}.html",
                                            str(version.get("number") or "")))
            if len(results) < PAGE_SIZE // 2 or not (answer.get("_links") or {}).get("next"):
                return Listing(items, complete=True)
        raise ConnectorError(f"Confluence: more than {MAX_PAGES} pages of results")

    async def download(self, item: RemoteItem, write: Callable[[bytes], None]) -> None:
        buffer = bytearray()

        def collect(chunk: bytes) -> None:
            buffer.extend(chunk)
            if len(buffer) > PAGE_JSON_LIMIT:
                raise TooLarge("the page's answer is too large")

        try:
            await self.runner.download(f"{self.base}/rest/api/content/{item.id}",
                                       {"expand": "body.storage,version,space"}, collect)
        except ConnectorError as exc:
            raise _item_failed(exc) from None
        try:
            page = json.loads(bytes(buffer).decode("utf-8", errors="replace"))
        except ValueError:
            raise ItemFailed("not a Confluence page (the answer is not JSON)") from None
        write(page_html(page if isinstance(page, dict) else {}, item.name[:-5]).encode("utf-8"))

    @staticmethod
    async def locations(runner: RestRunner, site: str = "") -> list[dict[str, str]]:
        """The spaces (key and name)."""
        base = runner.config.url.rstrip("/")
        answer = await runner.fetch(f"{base}/rest/api/space", {"limit": PAGE_SIZE, "type": "global"})
        return [{"id": str(space["key"]), "label": f"{space.get('name') or space['key']} ({space['key']})"}
                for space in (answer or {}).get("results") or [] if isinstance(space, dict) and space.get("key")]


def page_html(page: dict[str, Any], fallback_title: str) -> str:
    """A Confluence page as an HTML document the indexer reads: title, author and date in the head, the body."""
    title = html.escape(str(page.get("title") or fallback_title))
    version = page.get("version") if isinstance(page.get("version"), dict) else {}
    author = ((version.get("by") or {}).get("displayName") or "") if isinstance(version.get("by"), dict) else ""
    when = str(version.get("when") or "")[:10]
    body = ((page.get("body") or {}).get("storage") or {}).get("value") or ""
    space = (page.get("space") or {}).get("name") or "" if isinstance(page.get("space"), dict) else ""
    head = [f"<title>{title}</title>", '<meta charset="utf-8">']
    head += [f'<meta name="author" content="{html.escape(str(author))}">'] if author else []
    head += [f'<meta name="date" content="{html.escape(when)}">'] if when else []
    head += [f'<meta name="keywords" content="{html.escape(str(space))}">'] if space else []
    return (f"<!DOCTYPE html>\n<html><head>{''.join(head)}</head>\n<body><h1>{title}</h1>\n{body}\n</body></html>\n")


PROVIDERS = {"onedrive": GraphProvider, "sharepoint": GraphProvider, "gdrive": DriveProvider,
             "confluence": ConfluenceProvider}
