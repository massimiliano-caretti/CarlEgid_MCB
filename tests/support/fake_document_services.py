"""
Local fake servers of the document connectors (PC-4.5): Microsoft Graph (OneDrive / SharePoint, with delta and the
pre-authenticated download host), Google Drive (with its OAuth token endpoint, exports) and Confluence (REST v1).
One httpx.MockTransport routes by host; nothing leaves the process. Each fake keeps the requests it saw, and its
content can change between two syncs (a change, a deletion, an expired cursor, a refused credential).
"""

from __future__ import annotations

import base64
import json
import re
from types import SimpleNamespace
from urllib.parse import parse_qs, unquote, urlsplit

import httpx

GRAPH = "https://graph.microsoft.com/v1.0"
DOWNLOAD_HOST = "contoso-my.sharepoint.com"


def unauthorized() -> httpx.Response:
    return httpx.Response(401, json={"error": {"code": "InvalidAuthenticationToken", "message": "token refused"}})


class FakeGraph:
    """OneDrive (/me/drive) and one SharePoint library (/drives/b!lib1); items: id -> name, content, parent."""

    def __init__(self, token: str = "graph-token"):
        self.token = token
        self.items: dict[str, dict] = {}
        self.journal: list[tuple[int, str]] = []          # (generation, item id) of every change
        self.generation = 0
        self.expired_below = 0                            # delta tokens older than this answer 410
        self.requests: list[httpx.Request] = []
        self.sizes: dict[str, int] = {}                   # a size the listing claims (a large file never sent)

    def put(self, item_id: str, name: str, content: bytes = b"", parent: str = "root", folder: bool = False):
        self.generation += 1
        self.items[item_id] = {"name": name, "content": content, "parent": parent, "folder": folder,
                               "ctag": f"c{self.generation}", "deleted": False}
        self.journal.append((self.generation, item_id))

    def delete(self, item_id: str):
        self.generation += 1
        self.items[item_id]["deleted"] = True
        self.journal.append((self.generation, item_id))

    def _entry(self, item_id: str) -> dict:
        item = self.items[item_id]
        if item["deleted"]:
            return {"id": item_id, "deleted": {"state": "deleted"}}
        entry = {"id": item_id, "name": item["name"], "cTag": item["ctag"], "eTag": "e" + item["ctag"],
                 "parentReference": {"id": item["parent"]}}
        if item["folder"]:
            entry["folder"] = {"childCount": 0}
        else:
            entry["file"] = {"mimeType": "application/octet-stream"}
            entry["size"] = self.sizes.get(item_id, len(item["content"]))
        return entry

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = urlsplit(str(request.url))
        if url.hostname == DOWNLOAD_HOST:                 # the pre-authenticated address: no credential needed
            item = self.items.get(url.path.rsplit("/", 1)[-1])
            return httpx.Response(200, content=item["content"]) if item else httpx.Response(404)
        if request.headers.get("authorization") != f"Bearer {self.token}":
            return unauthorized()
        path, query = unquote(url.path).removeprefix("/v1.0"), parse_qs(url.query)
        if path.endswith("/root/delta"):
            return self._delta(query)
        if match := re.fullmatch(r"/(?:me/drive|drives/[^/]+)/items/([^/]+)/content", path):
            if match.group(1) not in self.items or self.items[match.group(1)]["deleted"]:
                return httpx.Response(404, json={"error": {"code": "itemNotFound"}})
            return httpx.Response(302, headers={"location": f"https://{DOWNLOAD_HOST}/dl/{match.group(1)}"})
        if match := re.fullmatch(r"/(?:me/drive|drives/[^/]+)/root:/(.+):/children", path):
            folder = next((i for i, v in self.items.items() if v["name"] == match.group(1) and v["folder"]), None)
            return self._children(folder) if folder else httpx.Response(404)
        if match := re.fullmatch(r"/(?:me/drive|drives/[^/]+)/items/([^/]+)/children", path):
            return self._children(match.group(1))
        if path == "/me/drive/root/children":
            return self._children("root")
        if re.fullmatch(r"/sites/[^/]+(?::/.*)?/drives", path):
            return httpx.Response(200, json={"value": [{"id": "b!lib1", "name": "Documents"},
                                                       {"id": "b!lib2", "name": "Archive"}]})
        return httpx.Response(404)

    def _children(self, parent: str) -> httpx.Response:
        return httpx.Response(200, json={"value": [self._entry(i) for i, v in self.items.items()
                                                   if v["parent"] == parent and not v["deleted"]]})

    def _delta(self, query: dict) -> httpx.Response:
        token = int(query.get("token", ["0"])[0])
        if token and token < self.expired_below:
            return httpx.Response(410, json={"error": {"code": "resyncRequired"}})
        if token:
            ids = list(dict.fromkeys(item_id for generation, item_id in self.journal if generation > token))
        else:
            ids = [item_id for item_id, item in self.items.items() if not item["deleted"]]
        page = int(query.get("page", ["1"])[0])
        half = (len(ids) + 1) // 2
        chunk = ids[:half] if page == 1 and not token and len(ids) > 1 else ids[half:] if page == 2 else ids
        answer: dict = {"value": [self._entry(item_id) for item_id in chunk]}
        if page == 1 and not token and len(ids) > 1:
            answer["@odata.nextLink"] = f"{GRAPH}/me/drive/root/delta?page=2"
        else:
            answer["@odata.deltaLink"] = f"{GRAPH}/me/drive/root/delta?token={self.generation}"
        return httpx.Response(200, json=answer)


class FakeDrive:
    """Google Drive v3 and its OAuth token endpoint; files: id -> name, mimeType, parent, version, content."""

    def __init__(self, refresh_token: str = "refresh-1"):
        self.refresh_token = refresh_token
        self.access = "drive-access-1"
        self.files: dict[str, dict] = {}
        self.requests: list[httpx.Request] = []

    def put(self, file_id: str, name: str, mime: str = "text/plain", content: bytes = b"", parent: str = "root",
            version: int = 1):
        self.files[file_id] = {"name": name, "mimeType": mime, "parent": parent, "version": version,
                               "content": content}

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = urlsplit(str(request.url))
        if url.hostname == "oauth2.googleapis.com":
            form = parse_qs(request.content.decode())
            if form.get("refresh_token") != [self.refresh_token]:
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(200, json={"access_token": self.access, "expires_in": 3600})
        if request.headers.get("authorization") != f"Bearer {self.access}":
            return unauthorized()
        query = parse_qs(url.query)
        if url.path == "/drive/v3/files":
            parent = re.match(r"'([^']+)' in parents", query["q"][0]).group(1)
            folders_only = "mimeType = 'application/vnd.google-apps.folder'" in query["q"][0]
            found = [{"id": i, "name": f["name"], "mimeType": f["mimeType"], "version": str(f["version"]),
                      **({} if f["mimeType"].startswith("application/vnd.google-apps.") else
                         {"size": str(len(f["content"]))})}
                     for i, f in self.files.items() if f["parent"] == parent
                     and (not folders_only or f["mimeType"] == "application/vnd.google-apps.folder")]
            start = int(query.get("pageToken", ["0"])[0])
            answer: dict = {"files": found[start:start + 2]}
            if start + 2 < len(found):
                answer["nextPageToken"] = str(start + 2)
            return httpx.Response(200, json=answer)
        if match := re.fullmatch(r"/drive/v3/files/([^/]+)(/export)?", url.path):
            item = self.files.get(match.group(1))
            if item is None:
                return httpx.Response(404, json={"error": {"code": 404}})
            if match.group(2):
                return httpx.Response(200, content=b"EXPORT " + query["mimeType"][0].encode() + b" " + item["content"])
            if query.get("alt") == ["media"]:
                return httpx.Response(200, content=item["content"])
        return httpx.Response(404)


class FakeConfluence:
    """Confluence REST v1 at https://wiki.example.org: one space ENG; pages: id -> title, version, body."""

    def __init__(self, pat: str = "conf-pat", email: str = "", api_token: str = ""):
        self.pat, self.email, self.api_token = pat, email, api_token
        self.pages: dict[str, dict] = {}
        self.requests: list[httpx.Request] = []

    def put(self, page_id: str, title: str, body: str, version: int = 1):
        self.pages[page_id] = {"title": title, "body": body, "version": version}

    def _allowed(self, request: httpx.Request) -> bool:
        header = request.headers.get("authorization", "")
        if self.email:
            return header == "Basic " + base64.b64encode(f"{self.email}:{self.api_token}".encode()).decode()
        return header == f"Bearer {self.pat}"

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if not self._allowed(request):
            return unauthorized()
        url = urlsplit(str(request.url))
        query = parse_qs(url.query)
        if url.path == "/rest/api/space":
            return httpx.Response(200, json={"results": [{"key": "ENG", "name": "Engineering"}]})
        if url.path == "/rest/api/content":
            start, limit = int(query["start"][0]), int(query["limit"][0])
            ids = [i for i in self.pages if query.get("spaceKey") == ["ENG"]]
            chunk = ids[start:start + limit]
            results = [{"id": i, "title": self.pages[i]["title"], "version": {"number": self.pages[i]["version"]}}
                       for i in chunk]
            links = {"next": f"/rest/api/content?start={start + limit}"} if start + limit < len(ids) else {}
            return httpx.Response(200, json={"results": results, "size": len(results), "_links": links})
        if match := re.fullmatch(r"/rest/api/content/(\d+)", url.path):
            page = self.pages.get(match.group(1))
            if page is None:
                return httpx.Response(404, json={"message": "no page"})
            return httpx.Response(200, content=json.dumps({
                "id": match.group(1), "title": page["title"], "space": {"key": "ENG", "name": "Engineering"},
                "version": {"number": page["version"], "when": "2026-12-01T10:00:00Z", "by": {"displayName": "Ada"}},
                "body": {"storage": {"value": page["body"]}}}).encode())
        return httpx.Response(404)


def services(graph: FakeGraph | None = None, drive: FakeDrive | None = None,
             confluence: FakeConfluence | None = None) -> httpx.MockTransport:
    """One transport for the three fakes (a request to any other host fails the test)."""
    def route(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if graph is not None and host in ("graph.microsoft.com", DOWNLOAD_HOST):
            return graph.handle(request)
        if drive is not None and host in ("www.googleapis.com", "oauth2.googleapis.com"):
            return drive.handle(request)
        if confluence is not None and host == "wiki.example.org":
            return confluence.handle(request)
        raise AssertionError(f"unexpected request to {request.url}")
    return httpx.MockTransport(route)


def settings(data_dir, **connectors) -> SimpleNamespace:
    """The settings the syncer reads: integrations.connectors.services and the data folder (its secrets)."""
    return SimpleNamespace(integrations={"connectors": {"services": connectors}},
                           paths=SimpleNamespace(data_dir=data_dir))
