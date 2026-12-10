"""
CN-1 documents and knowledge: Google Workspace, Microsoft 365 (Graph), SharePoint (Graph), Confluence, Nextcloud,
Dropbox, Box, Paperless-ngx, Joplin, Obsidian. Google Drive, OneDrive, SharePoint and Confluence can also be synced
into the document index (PC-4.5, doc_sync.py).

Every operation follows the service's official REST reference (the `docs` of each entry, read 2026-10-29). Reads
first; the few writes (a draft e-mail, never a sent one; an event; a note; cell values) are offered only with the
connector's `writes: true` and confirmed one by one. OAuth services (Google, Microsoft, Dropbox, Box) take a refresh
record as their secret and ask only the read-only scopes listed in `scopes` (the owner creates the OAuth client in
the provider's console: no client of CarlEgid's own is shipped).
"""

from __future__ import annotations

import base64
from email.message import EmailMessage

from engine.integrations.connectors.spec import (
    DOCUMENTS, LIMIT, LOCAL, WEBDAV, Auth, ConnectorError, ConnectorSpec, Operation, flag, number, obj,
    strings, text,
)

GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
GOOGLE_SCOPE = "https://www.googleapis.com/auth/"
DRIVE = "https://www.googleapis.com/drive/v3"
CALENDAR = "https://www.googleapis.com/calendar/v3"
GMAIL = "https://gmail.googleapis.com/gmail/v1"
FILE_FIELDS = "files(id,name,mimeType,modifiedTime,size,webViewLink,parents),nextPageToken"


def drive_query(arguments: dict) -> dict:
    """Drive's `q` from plain words (full-text search) and/or a folder, unless the model wrote its own query."""
    if arguments.get("q"):
        return arguments
    parts = ["trashed = false"]
    words = str(arguments.pop("text", "") or "").replace("\\", "\\\\").replace("'", "\\'")
    if words:
        parts.append(f"fullText contains '{words}'")
    folder = str(arguments.pop("folder_id", "") or "").replace("'", "")
    if folder:
        parts.append(f"'{folder}' in parents")
    return {**arguments, "q": " and ".join(parts)}


def raw_email(arguments: dict) -> dict:
    """The Gmail draft body: an RFC 5322 message, base64url (users.drafts.create)."""
    to = [item for item in arguments.get("to") or [] if isinstance(item, str) and "@" in item]
    if not to:
        raise ConnectorError("a draft needs at least one address in `to`", kind="invalid_input")
    message = EmailMessage()
    message["To"] = ", ".join(to)
    message["Subject"] = str(arguments.get("subject") or "")
    message.set_content(str(arguments.get("body") or ""))
    raw = base64.urlsafe_b64encode(message.as_bytes()).decode().rstrip("=")
    return {"message": {"raw": raw}}


def graph_draft(arguments: dict) -> dict:
    to = [{"emailAddress": {"address": item}} for item in arguments.get("to") or [] if "@" in str(item)]
    if not to:
        raise ConnectorError("a draft needs at least one address in `to`", kind="invalid_input")
    return {"subject": str(arguments.get("subject") or ""), "toRecipients": to,
            "body": {"contentType": "Text", "content": str(arguments.get("body") or "")}}


PAGE = text("The page token of the previous answer (nextPageToken), to read the next page")
TO = strings("Recipients' e-mail addresses")

GOOGLE = ConnectorSpec(
    name="google", label="Google Workspace", group=DOCUMENTS,
    summary="the owner's Google Drive, Docs, Sheets, Slides, Gmail, Calendar and Contacts",
    docs="https://developers.google.com/workspace (Drive v3, Docs v1, Sheets v4, Slides v1, Gmail v1, Calendar v3, "
         "People v1)",
    base_url=DRIVE, auth=Auth(
        oauth_token_url=GOOGLE_TOKEN, oauth_authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
        oauth_scope=" ".join(f"{GOOGLE_SCOPE}{name}" for name in (
            "drive.readonly", "documents.readonly", "spreadsheets.readonly", "presentations.readonly", "gmail.readonly",
            "calendar.readonly", "contacts.readonly")),
        oauth_write_scope=" ".join(f"{GOOGLE_SCOPE}{name}" for name in ("gmail.compose", "calendar.events",
                                                                        "spreadsheets")),
        oauth_params={"access_type": "offline", "prompt": "consent"}),
    secret_hint='OAuth refresh record {"client_id", "client_secret", "refresh_token"} of a Desktop OAuth client',
    scopes="drive.readonly documents.readonly spreadsheets.readonly presentations.readonly gmail.readonly "
           "calendar.readonly contacts.readonly (+ gmail.compose, calendar.events, spreadsheets for writes)",
    operations=(
        Operation("drive_search", "Find Drive files by words in their text or name, or list a folder",
                  path="/files", args={"text": text("Words to find in the files"), "folder_id": text("Only this "
                  "folder's files"), "q": text("A Drive query instead (name contains 'x' and mimeType = '...')"),
                  "limit": LIMIT, "page_token": PAGE},
                  query=("q", "limit=pageSize", "page_token=pageToken"), fixed_query={"fields": FILE_FIELDS},
                  prepare=drive_query),
        Operation("drive_file", "One Drive file's details", path="/files/{file_id}",
                  args={"file_id": text("The file id")}, required=("file_id",),
                  fixed_query={"fields": "id,name,mimeType,modifiedTime,size,webViewLink,owners,description"}),
        Operation("drive_export_text", "The text of a Google Doc / Sheet / Slides file (exported as plain text, "
                  "up to 10 MB)", path="/files/{file_id}/export", args={"file_id": text("The file id"),
                  "mime_type": text("text/plain (Docs, Slides) or text/csv (the first sheet)", default="text/plain")},
                  required=("file_id",), query=("mime_type=mimeType",), fixed_query={"mimeType": "text/plain"},
                  text=True),
        Operation("doc", "A Google Doc's structure and text", base="https://docs.googleapis.com/v1",
                  path="/documents/{document_id}", args={"document_id": text("The document id")},
                  required=("document_id",)),
        Operation("sheet_values", "Cell values of a range of a Google Sheet", base="https://sheets.googleapis.com/v4",
                  path="/spreadsheets/{spreadsheet_id}/values/{range}", args={
                      "spreadsheet_id": text("The spreadsheet id"), "range": text("A1 range, e.g. Sheet1!A1:D20")},
                  required=("spreadsheet_id", "range")),
        Operation("sheet_update", "Write cell values into a range of a Google Sheet",
                  base="https://sheets.googleapis.com/v4", method="PUT",
                  path="/spreadsheets/{spreadsheet_id}/values/{range}", args={
                      "spreadsheet_id": text("The spreadsheet id"), "range": text("A1 range"),
                      "values": {"type": "array", "items": {"type": "array", "items": {"type": "string"}},
                                 "description": "Rows of cell values"}},
                  required=("spreadsheet_id", "range", "values"), body=("values",),
                  fixed_query={"valueInputOption": "USER_ENTERED"}, write=True),
        Operation("slides", "A Google Slides presentation's slides and text", base="https://slides.googleapis.com/v1",
                  path="/presentations/{presentation_id}", args={"presentation_id": text("The presentation id")},
                  required=("presentation_id",)),
        Operation("gmail_search", "Find e-mails (Gmail search syntax: from:, subject:, newer_than:7d...)",
                  base=GMAIL, path="/users/me/messages", args={"q": text("Gmail search"), "limit": LIMIT,
                  "page_token": PAGE}, query=("q", "limit=maxResults", "page_token=pageToken")),
        Operation("gmail_message", "One e-mail: headers and snippet (metadata) or the whole message (full)",
                  base=GMAIL, path="/users/me/messages/{message_id}", args={"message_id": text("The message id"),
                  "format": text("metadata or full", enum=["metadata", "full"], default="metadata")},
                  required=("message_id",), query=("format",), fixed_query={"format": "metadata"}),
        Operation("gmail_draft", "Save an e-mail as a Gmail DRAFT (it is never sent)", base=GMAIL, method="POST",
                  path="/users/me/drafts", args={"to": TO, "subject": text("Subject"), "body": text("Plain text")},
                  required=("to",), body=("message",), prepare=raw_email, write=True),
        Operation("calendars", "The owner's calendars", base=CALENDAR, path="/users/me/calendarList"),
        Operation("events", "Events of a calendar between two times (RFC 3339), or matching words", base=CALENDAR,
                  path="/calendars/{calendar_id}/events", args={
                      "calendar_id": text("The calendar id", default="primary"),
                      "time_min": text("From, e.g. 2026-10-29T00:00:00Z"), "time_max": text("Until"),
                      "q": text("Words to find"), "limit": LIMIT},
                  query=("time_min=timeMin", "time_max=timeMax", "q", "limit=maxResults"),
                  fixed_query={"singleEvents": "true", "orderBy": "startTime"},
                  prepare=lambda a: {"calendar_id": "primary", **a}),
        Operation("event_create", "Add an event to a calendar", base=CALENDAR, method="POST",
                  path="/calendars/{calendar_id}/events", args={
                      "calendar_id": text("The calendar id", default="primary"), "summary": text("Title"),
                      "start": obj("Start", {"dateTime": text("RFC 3339"), "date": text("YYYY-MM-DD (all day)")}),
                      "end": obj("End", {"dateTime": text("RFC 3339"), "date": text("YYYY-MM-DD (all day)")}),
                      "description": text("Notes"), "location": text("Where")},
                  required=("summary", "start", "end"), body=("summary", "start", "end", "description", "location"),
                  prepare=lambda a: {"calendar_id": "primary", **a}, write=True),
        Operation("contacts_search", "Find contacts by name, e-mail or phone", base="https://people.googleapis.com/v1",
                  path="/people:searchContacts", args={"query": text("Name, e-mail or phone"), "limit": LIMIT},
                  required=("query",), query=("query", "limit=pageSize"),
                  fixed_query={"readMask": "names,emailAddresses,phoneNumbers,organizations"}),
    ))

GRAPH = "https://graph.microsoft.com/v1.0"
MICROSOFT = ConnectorSpec(
    name="microsoft365", label="Microsoft 365", group=DOCUMENTS,
    summary="the owner's OneDrive, Outlook mail, calendar and contacts (Microsoft Graph)",
    docs="https://learn.microsoft.com/graph/api/overview (v1.0)", base_url=GRAPH,
    auth=Auth(oauth_token_url="https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
              oauth_authorize_url="https://login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize",
              oauth_scope="offline_access Files.Read Mail.Read Calendars.Read Contacts.Read",
              oauth_write_scope="Mail.ReadWrite"),
    secret_hint='OAuth refresh record {"client_id", "client_secret" (empty for a public client), "refresh_token"}; '
                "options.tenant = the directory id (default common)",
    scopes="offline_access Files.Read Mail.Read Calendars.Read Contacts.Read (+ Mail.ReadWrite, Calendars.ReadWrite "
           "for writes)",
    operations=(
        Operation("drive_root", "The OneDrive root folder's items", path="/me/drive/root/children",
                  args={"limit": LIMIT}, query=("limit=$top",)),
        Operation("drive_list", "A OneDrive folder's items", path="/me/drive/root:/{path}:/children",
                  args={"path": text("Folder path, e.g. Documents/Reports"), "limit": LIMIT}, required=("path",),
                  query=("limit=$top",), raw_path=("path",)),
        Operation("drive_search", "Find OneDrive files", path="/me/drive/root/search(q='{q}')",
                  args={"q": text("Words to find"), "limit": LIMIT}, required=("q",), query=("limit=$top",)),
        Operation("drive_item", "One OneDrive item's details", path="/me/drive/items/{item_id}",
                  args={"item_id": text("The item id")}, required=("item_id",)),
        Operation("mail_search", "Find Outlook e-mails", path="/me/messages", args={
                  "search": text("Words to find (KQL)"), "limit": LIMIT}, query=("search=$search", "limit=$top"),
                  fixed_query={"$select": "id,subject,from,receivedDateTime,bodyPreview,isRead"},
                  prepare=lambda a: {**a, "search": f'"{a["search"]}"'} if a.get("search") else a),
        Operation("mail_message", "One Outlook e-mail", path="/me/messages/{message_id}",
                  args={"message_id": text("The message id")}, required=("message_id",)),
        Operation("mail_draft", "Save an e-mail as an Outlook DRAFT (it is never sent)", method="POST",
                  path="/me/messages", args={"to": TO, "subject": text("Subject"), "body": text("Plain text")},
                  required=("to",), body_arg="draft", prepare=lambda a: {"draft": graph_draft(a)}, write=True),
        Operation("calendar_view", "Events between two times", path="/me/calendarView", args={
                  "start": text("From, ISO 8601"), "end": text("Until, ISO 8601"), "limit": LIMIT},
                  required=("start", "end"), query=("start=startDateTime", "end=endDateTime", "limit=$top")),
        Operation("contacts", "The owner's Outlook contacts", path="/me/contacts", args={"limit": LIMIT},
                  query=("limit=$top",)),
    ))

MICROSOFT_LOGIN = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/"
DRIVE_ID = text("The document library (drive) id, as site_drives gives it")
SHAREPOINT = ConnectorSpec(
    name="sharepoint", label="SharePoint", group=DOCUMENTS,
    summary="the document libraries of the owner's SharePoint sites (Microsoft Graph), also synced into the "
            "document index from the Documents panel",
    docs="https://learn.microsoft.com/graph/api/resources/sharepoint (v1.0: sites, drives, driveItem, delta)",
    base_url=GRAPH,
    auth=Auth(oauth_token_url=MICROSOFT_LOGIN + "token", oauth_authorize_url=MICROSOFT_LOGIN + "authorize",
              oauth_scope="offline_access Sites.Read.All Files.Read.All"),
    secret_hint='OAuth refresh record {"client_id", "client_secret" (empty for a public client), "refresh_token"}; '
                "options.tenant = the directory id (default common)",
    scopes="offline_access Sites.Read.All Files.Read.All",
    operations=(
        Operation("sites_search", "Find SharePoint sites by name", path="/sites", args={"q": text("Words to find")},
                  required=("q",), query=("q=search",)),
        Operation("site", "One site's details (id: host,site-guid,web-guid)", path="/sites/{site_id}",
                  args={"site_id": text("The site id")}, required=("site_id",)),
        Operation("site_drives", "A site's document libraries", path="/sites/{site_id}/drives",
                  args={"site_id": text("The site id")}, required=("site_id",)),
        Operation("library_items", "A library's root items", path="/drives/{drive_id}/root/children",
                  args={"drive_id": DRIVE_ID, "limit": LIMIT}, required=("drive_id",), query=("limit=$top",),
                  free_path=("drive_id",)),
        Operation("folder_items", "A folder's items in a library", path="/drives/{drive_id}/root:/{path}:/children",
                  args={"drive_id": DRIVE_ID, "path": text("Folder path, e.g. Reports/2026"), "limit": LIMIT},
                  required=("drive_id", "path"), query=("limit=$top",), raw_path=("path",), free_path=("drive_id",)),
        Operation("library_search", "Find files in a library", path="/drives/{drive_id}/root/search(q='{q}')",
                  args={"drive_id": DRIVE_ID, "q": text("Words to find"), "limit": LIMIT},
                  required=("drive_id", "q"), query=("limit=$top",), free_path=("drive_id",)),
    ))

CONFLUENCE = ConnectorSpec(
    name="confluence", label="Confluence", group=DOCUMENTS,
    summary="the spaces and pages of the owner's Confluence (Cloud or Data Center), also synced into the document "
            "index from the Documents panel",
    docs="https://developer.atlassian.com/cloud/confluence/rest/v1/ and https://docs.atlassian.com/"
         "ConfluenceServer/rest/latest/ (content, space, search with CQL)",
    default_url="https://your-site.atlassian.net/wiki", auth=Auth(kind="basic", bearer_without_account=True),
    secret_hint="an API token (Cloud, with account = your Atlassian e-mail) or a personal access token "
                "(Data Center, account left empty)",
    account_hint="the Atlassian account e-mail (Cloud); empty with a Data Center personal access token",
    operations=(
        Operation("spaces", "The spaces", path="/rest/api/space", args={"limit": LIMIT}, query=("limit",)),
        Operation("search", "Find pages with CQL (text ~ \"words\" and space = KEY)", path="/rest/api/content/search",
                  args={"cql": text("A CQL query"), "limit": LIMIT}, required=("cql",), query=("cql", "limit")),
        Operation("space_pages", "A space's pages (titles and versions)", path="/rest/api/content",
                  args={"space_key": text("The space key"), "limit": LIMIT, "start": number("Offset", minimum=0)},
                  required=("space_key",), query=("space_key=spaceKey", "limit", "start"),
                  fixed_query={"type": "page", "expand": "version"}),
        Operation("page", "One page with its content (storage format)", path="/rest/api/content/{page_id}",
                  args={"page_id": text("The page id")}, required=("page_id",),
                  fixed_query={"expand": "body.storage,version,space"}),
    ))

NEXTCLOUD = ConnectorSpec(
    name="nextcloud", label="Nextcloud", group=DOCUMENTS,
    summary="files and notes of the owner's Nextcloud (calendars stay with the CalDAV calendar)",
    docs="https://docs.nextcloud.com/server/latest/developer_manual/client_apis/ (WebDAV, OCS unified search, "
         "Notes API v1)",
    default_url="https://cloud.example.org", auth=Auth(kind="basic"),
    secret_hint="an app password (Settings > Security > Devices & sessions)", account_hint="the Nextcloud user name",
    notes="Calendars and contacts: the CalDAV calendar of CarlEgid already reads them (calendar.caldav_url).",
    operations=(
        Operation("files_list", "A folder's files (WebDAV PROPFIND, one level)", method="PROPFIND",
                  path="/remote.php/dav/files/{account}/{path}", args={"path": text("Folder path ('' = home)")},
                  raw_path=("path",), runner=WEBDAV, prepare=lambda a: {**a, "path": a.get("path") or "/"}),
        Operation("file_read", "A text file's content", path="/remote.php/dav/files/{account}/{path}",
                  args={"path": text("File path")}, required=("path",), raw_path=("path",), text=True),
        Operation("search", "Find files by name or content (unified search)", path="/ocs/v2.php/search/providers/"
                  "files/search", args={"term": text("Words to find"), "limit": LIMIT}, required=("term",),
                  query=("term", "limit"), headers={"OCS-APIRequest": "true"}, fixed_query={"format": "json"},
                  result="ocs.data"),
        Operation("notes", "The Notes app's notes", path="/index.php/apps/notes/api/v1/notes",
                  args={"category": text("Only this category")}, query=("category",),
                  fixed_query={"exclude": "content"}),
        Operation("note", "One note with its content", path="/index.php/apps/notes/api/v1/notes/{note_id}",
                  args={"note_id": number("The note id")}, required=("note_id",)),
        Operation("note_create", "Create a note in the Notes app", method="POST",
                  path="/index.php/apps/notes/api/v1/notes", args={"title": text("Title"), "content": text("Markdown"),
                  "category": text("Category")}, required=("title",), body=("title", "content", "category"),
                  write=True),
        Operation("file_write", "Write a text file (created or replaced)", method="PUT",
                  path="/remote.php/dav/files/{account}/{path}", args={"path": text("File path"),
                  "content": text("The text")}, required=("path", "content"), raw_path=("path",), body_arg="content",
                  headers={"Content-Type": "text/plain; charset=utf-8"}, write=True),
    ))

DROPBOX = ConnectorSpec(
    name="dropbox", label="Dropbox", group=DOCUMENTS, summary="the owner's Dropbox files",
    docs="https://www.dropbox.com/developers/documentation/http/documentation (API v2)",
    base_url="https://api.dropboxapi.com/2", auth=Auth(
        oauth_token_url="https://api.dropboxapi.com/oauth2/token",
        oauth_authorize_url="https://www.dropbox.com/oauth2/authorize",
        oauth_scope="files.metadata.read files.content.read", oauth_params={"token_access_type": "offline"}),
    secret_hint='a refresh record {"client_id" (app key), "client_secret" (app secret), "refresh_token"}',
    scopes="files.metadata.read files.content.read",
    operations=(
        Operation("list_folder", "A folder's entries ('' = the root)", method="POST", path="/files/list_folder",
                  args={"path": text("Folder path, e.g. /Documents"), "limit": LIMIT}, body=("path", "limit"),
                  prepare=lambda a: {"path": "", **a}),
        Operation("list_more", "The next page of list_folder", method="POST", path="/files/list_folder/continue",
                  args={"cursor": text("The cursor of the previous answer")}, required=("cursor",), body=("cursor",)),
        Operation("search", "Find files by name or content", method="POST", path="/files/search_v2",
                  args={"query": text("Words to find"), "path": text("Only under this folder")},
                  required=("query",), body=("query", "options"),
                  prepare=lambda a: {**a, "options": {"max_results": 20, **({"path": a["path"]} if a.get("path") else {})}}),
        Operation("metadata", "One file or folder's details", method="POST", path="/files/get_metadata",
                  args={"path": text("Path or id:...")}, required=("path",), body=("path",)),
        Operation("read_text", "A text file's content", method="POST", base="https://content.dropboxapi.com/2",
                  path="/files/download", args={"path": text("Path or id:...")}, required=("path",), body=("path",),
                  arg_header="Dropbox-API-Arg", text=True),
    ))

BOX = ConnectorSpec(
    name="box", label="Box", group=DOCUMENTS, summary="the owner's Box files and folders",
    docs="https://developer.box.com/reference/ (API 2.0)", base_url="https://api.box.com/2.0",
    auth=Auth(oauth_token_url="https://api.box.com/oauth2/token",
              oauth_authorize_url="https://account.box.com/api/oauth2/authorize", oauth_scope="root_readonly"),
    secret_hint='a refresh record {"client_id", "client_secret", "refresh_token"}, or a developer token',
    operations=(
        Operation("folder_items", "A folder's items (0 = the root)", path="/folders/{folder_id}/items", args={
                  "folder_id": text("The folder id", default="0"), "limit": LIMIT}, query=("limit",),
                  prepare=lambda a: {"folder_id": "0", **a}),
        Operation("search", "Find files and folders", path="/search", args={"query": text("Words to find"),
                  "limit": LIMIT}, required=("query",), query=("query", "limit")),
        Operation("file", "One file's details", path="/files/{file_id}", args={"file_id": text("The file id")},
                  required=("file_id",)),
    ))

PAPERLESS = ConnectorSpec(
    name="paperless", label="Paperless-ngx", group=DOCUMENTS,
    summary="the owner's scanned and archived documents (Paperless-ngx)",
    docs="https://docs.paperless-ngx.com/api/", default_url="http://localhost:8000", auth=Auth(prefix="Token "),
    secret_hint="the API token of the owner's user (profile > API auth token)",
    operations=(
        Operation("search", "Find documents (full text, with tags and dates)", path="/api/documents/", args={
                  "query": text("Full-text query (Whoosh syntax: tag:invoice created:[2025 to 2026])"),
                  "limit": LIMIT, "page": number("Page number", minimum=1)}, query=("query", "limit=page_size", "page"),
                  fixed_query={"truncate_content": "true"}),
        Operation("document", "One document's metadata and text", path="/api/documents/{document_id}/",
                  args={"document_id": number("The document id")}, required=("document_id",)),
        Operation("tags", "The tags", path="/api/tags/", fixed_query={"page_size": 100}),
        Operation("correspondents", "The correspondents", path="/api/correspondents/", fixed_query={"page_size": 100}),
        Operation("document_types", "The document types", path="/api/document_types/", fixed_query={"page_size": 100}),
        Operation("document_update", "Change a document's title, tags, correspondent or type", method="PATCH",
                  path="/api/documents/{document_id}/", args={"document_id": number("The document id"),
                  "title": text("New title"), "tags": {"type": "array", "items": {"type": "integer"},
                  "description": "Tag ids (the whole list)"}, "correspondent": number("Correspondent id"),
                  "document_type": number("Document type id")}, required=("document_id",),
                  body=("title", "tags", "correspondent", "document_type"), write=True),
    ))

JOPLIN = ConnectorSpec(
    name="joplin", label="Joplin", group=DOCUMENTS, summary="the owner's Joplin notes (the desktop app's Data API)",
    docs="https://joplinapp.org/help/api/references/rest_api/", default_url="http://localhost:41184",
    auth=Auth(kind="query", query={"token": "secret"}),
    secret_hint="the Web Clipper token (Joplin > Options > Web Clipper)",
    operations=(
        Operation("search", "Find notes", path="/search", args={"query": text("Words to find (* wildcard)"),
                  "limit": LIMIT}, required=("query",), query=("query", "limit"),
                  fixed_query={"fields": "id,title,parent_id,updated_time"}),
        Operation("note", "One note with its Markdown body", path="/notes/{note_id}",
                  args={"note_id": text("The note id")}, required=("note_id",),
                  fixed_query={"fields": "id,title,body,parent_id,updated_time,source_url"}),
        Operation("folders", "The notebooks (a tree)", path="/folders"),
        Operation("folder_notes", "A notebook's notes", path="/folders/{folder_id}/notes", args={
                  "folder_id": text("The notebook id"), "limit": LIMIT, "page": number("Page", minimum=1)},
                  required=("folder_id",), query=("limit", "page"), fixed_query={"fields": "id,title,updated_time"}),
        Operation("note_create", "Create a note", method="POST", path="/notes", args={"title": text("Title"),
                  "body": text("Markdown"), "parent_id": text("Notebook id")}, required=("title",),
                  body=("title", "body", "parent_id"), write=True),
    ))

OBSIDIAN = ConnectorSpec(
    name="obsidian", label="Obsidian vault", group=DOCUMENTS,
    summary="the Markdown notes of the owner's Obsidian vault (a folder on this computer: no network)",
    docs="https://help.obsidian.md/Files+and+folders/How+Obsidian+stores+data", auth=Auth(kind="none"),
    account_hint="options.vault = the vault folder",
    operations=(
        Operation("notes", "The vault's notes (paths), optionally under a folder", args={
                  "folder": text("Sub-folder of the vault"), "limit": number("At most", minimum=1, maximum=500,
                  default=100)}, runner=LOCAL),
        Operation("search", "Notes containing words (case-insensitive), with the matching lines", args={
                  "text": text("Words to find"), "limit": LIMIT}, required=("text",), runner=LOCAL),
        Operation("read", "One note's Markdown", args={"path": text("Note path inside the vault")},
                  required=("path",), runner=LOCAL),
        Operation("backlinks", "Notes linking to a note ([[name]])", args={"name": text("The note's name")},
                  required=("name",), runner=LOCAL),
        Operation("write", "Create or replace a note", args={"path": text("Note path inside the vault (.md)"),
                  "content": text("Markdown"), "overwrite": flag("Replace an existing note", default=False)},
                  required=("path", "content"), runner=LOCAL, write=True),
    ))

DOCUMENT_SPECS = (GOOGLE, MICROSOFT, SHAREPOINT, CONFLUENCE, NEXTCLOUD, DROPBOX, BOX, PAPERLESS, JOPLIN, OBSIDIAN)
