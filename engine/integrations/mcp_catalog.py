"""
MCP connectors that can be added from the interface.

  CATALOG          ready-made connectors (GitHub, files, databases, Notion...): the
                   user only fills in a folder, a token or an address; names,
                   descriptions and field labels are marked for translation
  McpConfigStore   connectors configured from the interface, saved in
                   data/mcp_servers.json (readable only by the owner: it can contain tokens)

Connectors written by hand in config/settings.yaml (mcp_servers) keep working;
one configured from the interface with the same name replaces it.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any, Callable

from engine.core.platform.os_support import protect_secret_file
from engine.core.i18n import mark, msg
from engine.security.guards.url_guard import static_problem

NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,30}$")
SECRET_MASK = "********"

# Each entry: how to start the server and which values the user must provide.
# Field kinds: "path" (file or folder on this computer), "secret" (token, password), "text"; "optional": may stay empty.
# What the owner reads BEFORE enabling it (shown in the "Add a connector" dialog):
#   permissions  what its tools can do, in plain words
#   network      "none" | "local" (this computer / home network) | "internet"
#   files        "none" | "read" | "read-write" (files on this computer it can touch)
#   risk         "low" | "medium" | "high"; risk_note: why, and how to limit it
#   source       the package / address it comes from (every package was checked to exist; "archived": a reference
#                server the MCP project no longer maintains, its "replaced_by" naming the entry to choose instead, or
#                "builtin:<tool>" for a CarlEgid tool that does the same)
# Client id / secret of a sign-in (OAuth) connector: only when the service gave you one (otherwise dynamic registration)
OPTIONAL_CLIENT_FIELDS = [
    {"key": "client_id", "label": mark("Client id (only if the service gave you one)"), "kind": "text",
     "placeholder": "", "optional": True},
    {"key": "client_secret", "label": mark("Client secret (only if the service gave you one)"), "kind": "secret",
     "placeholder": "", "optional": True}]
# npx / uvx entries download the package from npm / PyPI at the first start and run it as a program of this user,
# OUTSIDE CarlEgid's sandbox: that is common to all of them and said once in the dialog. Each names an EXACT version
# ("<package>@<version>", npm and uvx syntax alike), checked on registry.npmjs.org / pypi.org when written (2026-10-16;
# the "archived" ones are deprecated on npm or unmaintained, pinned to their last release): a first start runs that
# release, never whatever is current. A bump is deliberate, one entry at a time (tests refuse unpinned or @latest).
CATALOG: list[dict[str, Any]] = [
    {"id": "filesystem", "name": mark("Files and folders"), "description": mark("Read and write files in a folder you choose."),
     "command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem@1.0.0", "{folder}"],
     "fields": [{"key": "folder", "label": mark("Folder"), "kind": "path", "placeholder": "/home/user/Documents"}],
     "permissions": [mark("Read, create, move and overwrite files in the chosen folder and its subfolders")],
     "network": "none", "files": "read-write", "risk": "medium",
     "risk_note": mark("The model can change or overwrite any file in that folder: choose a narrow folder and keep 'Ask before every use'."),
     "source": "npm @modelcontextprotocol/server-filesystem"},
    {"id": "github", "name": mark("GitHub"),
     "description": mark("Repositories, issues and pull requests of your GitHub account."),
     "command": "npx", "args": ["-y", "@modelcontextprotocol/server-github@2025.4.8"],
     "env": {"GITHUB_PERSONAL_ACCESS_TOKEN": "{token}"},
     "fields": [{"key": "token", "label": mark("Personal access token"), "kind": "secret", "placeholder": "ghp_..."}],
     "permissions": [mark("Read repositories, issues and pull requests"),
                     mark("Create issues, branches, pull requests and commits with the token's rights")],
     "network": "internet", "files": "none", "risk": "high",
     "risk_note": mark("Everything the token allows can be done in your name: use a fine-grained token limited to the needed repositories. This reference package is archived (no longer updated)."),
     "source": "npm @modelcontextprotocol/server-github (archived)", "replaced_by": "github-remote"},
    {"id": "git", "name": mark("Git repository"), "description": mark("History, branches and diffs of a local repository."),
     "command": "uvx", "args": ["mcp-server-git@2026.10.10", "--repository", "{folder}"],
     "fields": [{"key": "folder", "label": mark("Repository folder"), "kind": "path", "placeholder": "/home/user/project"}],
     "permissions": [mark("Read history, branches and diffs"), mark("Stage, commit, reset and check out branches in the repository")],
     "network": "none", "files": "read-write", "risk": "medium",
     "risk_note": mark("Reset and checkout can discard uncommitted work in that repository: keep 'Ask before every use'."),
     "source": "PyPI mcp-server-git", "sandbox_read": ["~/.gitconfig", "~/.config/git"]},   # who commits (mcp_isolation)
    {"id": "sqlite", "name": mark("SQLite database"), "description": mark("Query and explore a SQLite database file."),
     "command": "uvx", "args": ["mcp-server-sqlite@2025.4.25", "--db-path", "{file}"],
     "fields": [{"key": "file", "label": mark("Database file"), "kind": "path", "placeholder": "/home/user/data.sqlite3"}],
     "permissions": [mark("Read queries"), mark("Write queries and new tables in the database file")],
     "network": "none", "files": "read-write", "risk": "medium",
     "risk_note": mark("Write queries change the database: work on a copy if it matters. This reference package is archived (no longer updated)."),
     "source": "PyPI mcp-server-sqlite (archived)", "replaced_by": "builtin:query_sqlite"},
    {"id": "postgres", "name": mark("PostgreSQL"), "description": mark("Read-only queries on a PostgreSQL database."),
     "command": "npx", "args": ["-y", "@modelcontextprotocol/server-postgres@0.6.2", "{url}"],
     "fields": [{"key": "url", "label": mark("Connection address"), "kind": "secret",
                 "placeholder": "postgresql://user:password@host/db"}],
     "permissions": [mark("Run SQL queries on the database"), mark("Read the table schemas")],
     "network": "local", "files": "none", "risk": "high",
     "risk_note": mark("Its read-only mode can be escaped with crafted SQL: connect with a database account that only has read rights. This reference package is archived (no longer updated)."),
     "source": "npm @modelcontextprotocol/server-postgres (archived)", "replaced_by": "postgres-pro"},
    {"id": "notion", "name": mark("Notion"), "description": mark("Pages and databases of your Notion workspace."),
     "command": "npx", "args": ["-y", "@notionhq/notion-mcp-server@2.5.2"],
     "env": {"NOTION_TOKEN": "{token}"},
     "fields": [{"key": "token", "label": mark("Integration token"), "kind": "secret", "placeholder": "ntn_..."}],
     "permissions": [mark("Read, create and edit the pages and databases shared with the integration")],
     "network": "internet", "files": "none", "risk": "medium",
     "risk_note": mark("Share with the integration only the pages it needs: it can edit everything it sees."),
     "source": "npm @notionhq/notion-mcp-server"},
    {"id": "brave-search", "name": mark("Brave Search"), "description": mark("Web search through the Brave Search API."),
     "command": "npx", "args": ["-y", "@modelcontextprotocol/server-brave-search@0.6.2"],
     "env": {"BRAVE_API_KEY": "{key}"},
     "fields": [{"key": "key", "label": mark("API key"), "kind": "secret", "placeholder": "BSA..."}],
     "permissions": [mark("Send search queries to the Brave Search API")],
     "network": "internet", "files": "none", "risk": "low",
     "risk_note": mark("Your queries are sent to Brave. This reference package is archived (no longer updated)."),
     "source": "npm @modelcontextprotocol/server-brave-search (archived)", "replaced_by": "brave"},
    {"id": "slack", "name": mark("Slack"), "description": mark("Channels and messages of a Slack workspace."),
     "command": "npx", "args": ["-y", "@modelcontextprotocol/server-slack@2025.4.25"],
     "env": {"SLACK_BOT_TOKEN": "{token}", "SLACK_TEAM_ID": "{team}"},
     "fields": [{"key": "token", "label": mark("Bot token"), "kind": "secret", "placeholder": "xoxb-..."},
                {"key": "team", "label": mark("Team ID"), "kind": "text", "placeholder": "T01234567"}],
     "permissions": [mark("Read channels and messages"), mark("Post messages and reactions as the bot")],
     "network": "internet", "files": "none", "risk": "high",
     "risk_note": mark("Messages are posted in your workspace in the bot's name. This reference package is archived (no longer updated)."),
     "source": "npm @modelcontextprotocol/server-slack (archived)", "replaced_by": "slack-remote"},
    {"id": "memory", "name": mark("Knowledge graph memory"),
     "description": mark("A persistent memory of entities and relations, kept in a local file."),
     "command": "npx", "args": ["-y", "@modelcontextprotocol/server-memory@1.0.0"],
     "env": {"MEMORY_FILE_PATH": "{file}"},
     "fields": [{"key": "file", "label": mark("Memory file"), "kind": "path", "placeholder": "/home/user/carlegid-memory.json"}],
     "permissions": [mark("Read and write the memory file")],
     "network": "none", "files": "read-write", "risk": "low",
     "risk_note": mark("What the model stores stays in that file in plain text."),
     "source": "npm @modelcontextprotocol/server-memory"},
    {"id": "sequential-thinking", "name": mark("Sequential thinking"),
     "description": mark("A tool that helps the model reason step by step and revise its steps."),
     "command": "npx", "args": ["-y", "@modelcontextprotocol/server-sequential-thinking@1.0.0"],
     "fields": [], "permissions": [mark("None outside the conversation: it only records the model's steps")],
     "network": "none", "files": "none", "risk": "low",
     "risk_note": mark("No access to files or network."),
     "source": "npm @modelcontextprotocol/server-sequential-thinking"},
    {"id": "time", "name": mark("Time and time zones"), "description": mark("Current time and conversions between time zones."),
     "command": "uvx", "args": ["mcp-server-time@2026.10.10"],
     "fields": [], "permissions": [mark("Read the clock and the time zone of this computer")],
     "network": "none", "files": "none", "risk": "low",
     "risk_note": mark("No access to files or network."),
     "source": "PyPI mcp-server-time"},
    {"id": "fetch", "name": mark("Web page fetch"), "description": mark("Downloads web pages and converts them to text."),
     "command": "uvx", "args": ["mcp-server-fetch@2026.10.10"],
     "fields": [], "permissions": [mark("Download any address the model chooses")],
     "network": "internet", "files": "none", "risk": "high",
     "risk_note": mark("It runs outside CarlEgid's network gate: it can also reach addresses of your local network (router, other services). Keep 'Ask before every use'."),
     "source": "PyPI mcp-server-fetch"},
    {"id": "playwright", "name": mark("Browser (Playwright)"),
     "description": mark("Drives a real browser: opens pages, clicks, fills forms, takes screenshots."),
     "command": "npx", "args": ["-y", "@playwright/mcp@0.0.83"],
     "fields": [], "permissions": [mark("Open any site and act on its pages (click, type, submit forms)"),
                                   mark("Save screenshots and files in its output folder")],
     "network": "internet", "files": "read-write", "risk": "high",
     "risk_note": mark("CarlEgid's browser safety checks (sensitive pages, purchases, the network gate) do not apply to it. Keep 'Ask before every use'."),
     "source": "npm @playwright/mcp", "sandbox": False},   # a headed browser: the display and the profile (mcp_isolation)
    {"id": "chrome-devtools", "name": mark("Chrome DevTools"),
     "description": mark("Controls Chrome through DevTools: pages, console, network requests, performance traces."),
     # owner, 2026-11-28: no usage statistics to Google, no field data (CrUX) looked up for the traced pages
     "command": "npx", "args": ["-y", "chrome-devtools-mcp@1.11.0", "--no-usage-statistics", "--no-performance-crux"],
     "fields": [], "permissions": [mark("Open and act on pages in Chrome"), mark("Read the console, network requests and page contents")],
     "network": "internet", "files": "read-write", "risk": "high",
     "risk_note": mark("Everything the browser shows, including signed-in pages, becomes readable by the model; CarlEgid's browser safety checks do not apply."),
     "source": "npm chrome-devtools-mcp", "sandbox": False},   # a headed browser: the display and the profile (mcp_isolation)
    {"id": "context7", "name": mark("Context7 library docs"),
     "description": mark("Up-to-date documentation and code examples of programming libraries."),
     "command": "npx", "args": ["-y", "@upstash/context7-mcp@4.4.2"],
     "fields": [], "permissions": [mark("Send library names and questions to the Context7 service")],
     "network": "internet", "files": "none", "risk": "low",
     "risk_note": mark("Your questions about libraries are sent to an online service (context7.com)."),
     "source": "npm @upstash/context7-mcp"},
    # Live bridges into a running program (owner 2026-11-28: "sì, chiede ogni volta"): each call runs code inside
    # Blender / FreeCAD, so every call asks (always_ask: no "always allow", not even with full access)
    {"id": "blender", "name": mark("Blender (live)"),
     "description": mark("Drives a running Blender through its add-on: scenes, objects, materials, Python inside Blender."),
     "command": "uvx", "args": ["mcp-for-blender@2.3.3"], "always_ask": True,
     "fields": [], "permissions": [mark("Run Python code inside the open Blender"), mark("Change the open scene")],
     "network": "local", "files": "read-write", "risk": "high",
     "risk_note": mark("Each call runs code inside Blender: CarlEgid asks you before every call. Install the Blender add-on of mcp-for-blender first."),
     # licence checked 2026-12-17: PyPI declares MIT, the LICENSE file of github.com/ahujasid/blender-mcp is GPL-3
     "source": "PyPI mcp-for-blender (MIT on PyPI, GPL-3 in its repository)"},
    {"id": "freecad", "name": mark("FreeCAD (live)"),
     "description": mark("Drives a running FreeCAD through its add-on: parts, sketches, Python inside FreeCAD, FEM."),
     "command": "uvx", "args": ["freecad-mcp@0.1.32"], "always_ask": True,
     "fields": [], "permissions": [mark("Run Python code inside the open FreeCAD"), mark("Change the open document")],
     "network": "local", "files": "read-write", "risk": "high",
     "risk_note": mark("Each call runs code inside FreeCAD: CarlEgid asks you before every call. Install the FreeCAD add-on of freecad-mcp first."),
     "source": "PyPI freecad-mcp (MIT)"},
    {"id": "everything", "name": mark("MCP test server"),
     "description": mark("The MCP reference test server: example tools, prompts and resources to try a connection."),
     "command": "npx", "args": ["-y", "@modelcontextprotocol/server-everything@1.0.0"],
     "fields": [], "permissions": [mark("Example tools only (echo, add, sample data)")],
     "network": "none", "files": "none", "risk": "low",
     "risk_note": mark("For testing: it does nothing useful."),
     "source": "npm @modelcontextprotocol/server-everything"},
    {"id": "remote", "name": mark("Remote MCP server"), "description": mark("Any MCP server reachable at an HTTP address."),
     "url": "{url}",
     "fields": [{"key": "url", "label": mark("Server address"), "kind": "text", "placeholder": "http://127.0.0.1:8000/mcp"}],
     "permissions": [mark("Whatever its tools do: listed after the connection")],
     "network": "internet", "files": "none", "risk": "high",
     "risk_note": mark("A third-party server: its tool descriptions and answers are untrusted and may contain instructions for the model. Connect only servers you trust."),
     "source": mark("an address you type")},
    {"id": "remote-oauth", "name": mark("Remote MCP server with sign-in (OAuth)"),
     "description": mark("An MCP server on the Internet that asks you to sign in to your account (OAuth 2.1 with PKCE)."),
     "url": "{url}", "oauth": True,
     "fields": [{"key": "url", "label": mark("Server address"), "kind": "text", "placeholder": "https://example.com/mcp"},
                {"key": "client_id", "label": mark("Client id (only if the service gave you one)"), "kind": "text",
                 "placeholder": "", "optional": True},
                {"key": "client_secret", "label": mark("Client secret (only if the service gave you one)"), "kind": "secret",
                 "placeholder": "", "optional": True}],
     "permissions": [mark("What your account allows on that service, within the access you grant at sign-in")],
     "network": "internet", "files": "none", "risk": "high",
     "risk_note": mark("After you sign in, its tools act in your name on that service. The token is stored encrypted and sent only to that server's address."),
     "source": mark("an address you type")},
    # Engineering services: the vendors' official remote MCP servers, signed in through the OAuth flow above
    # (engine/integrations/mcp_oauth.py). Addresses checked against the vendors' documentation on 2026-10-09:
    #   Linear     https://linear.app/docs/mcp                      (/mcp/readonly = read-only tools; scope `read`
    #              = a token that cannot reach the write APIs; OAuth 2.1 with dynamic client registration)
    #   Sentry     https://mcp.sentry.dev + github.com/getsentry/sentry-mcp   (OAuth on every connection; skills
    #              inspect / seer / docs read, triage and project-management write)
    #   Atlassian  https://developer.atlassian.com/cloud/rovo-mcp/  (OAuth 2.1; tools grouped in read / search /
    #              write / delete / manage permission groups granted by the organization admin)
    # Read-only first: Linear's read-only endpoint and scope; Sentry and Atlassian have no documented read-only
    # address or OAuth scope for the remote server, so their risk notes say how to keep them read-only.
    # "oauth_scope": the scope requested at sign-in instead of every scope the server lists.
    {"id": "linear", "name": mark("Linear (read-only)"),
     "description": mark("Issues, projects and comments of your Linear workspace, read-only."),
     "url": "https://mcp.linear.app/mcp/readonly", "oauth": True, "oauth_scope": "read",
     "fields": [],
     "permissions": [mark("Read and search issues, projects, cycles, documents and comments your account can see")],
     "network": "internet", "files": "none", "risk": "medium",
     "risk_note": mark("Read-only: the read-only address offers no write tools and the token is requested with Linear's 'read' scope. Issue texts are written by other people: they are untrusted and may contain instructions for the model."),
     "source": "https://mcp.linear.app/mcp/readonly (Linear)"},
    {"id": "sentry", "name": mark("Sentry"),
     "description": mark("Errors, issues, traces and releases of your Sentry organizations."),
     "url": "https://mcp.sentry.dev/mcp", "oauth": True,
     "fields": OPTIONAL_CLIENT_FIELDS,
     "permissions": [mark("Read organizations, projects, issues, events and traces (inspect, docs, seer)"),
                     mark("Resolve, assign and update issues (triage) and create or change projects, teams and keys (project-management), when your account and the sign-in allow it")],
     "network": "internet", "files": "none", "risk": "high",
     "risk_note": mark("Sentry documents no read-only address or scope for its remote server: tools that resolve, assign or change issues and projects may be offered. Keep 'Ask before every use' so each of them asks you first. Error messages and stack traces come from your users' data: they are untrusted."),
     "source": "https://mcp.sentry.dev/mcp (Sentry)"},
    {"id": "atlassian", "name": mark("Atlassian Jira and Confluence"),
     "description": mark("Jira work items, Confluence pages and other Atlassian Cloud apps through the Atlassian Rovo MCP server."),
     "url": "https://mcp.atlassian.com/v2/mcp", "oauth": True,
     "fields": OPTIONAL_CLIENT_FIELDS,
     "permissions": [mark("Search and read Jira work items and Confluence pages your account can see"),
                     mark("Create and update work items and pages, when your organization admin grants the write permission groups")],
     "network": "internet", "files": "none", "risk": "high",
     "risk_note": mark("Every action respects your Atlassian permissions, but writes are possible: ask your organization admin to grant only the read and search permission groups (read_jira, search_jira, read_confluence, search_confluence) and keep 'Ask before every use'. Work items and pages are untrusted text."),
     "source": "https://mcp.atlassian.com/v2/mcp (Atlassian)"},
    # CN-8 (2026-10-29): the official successors of the five archived reference packages above (each archived entry
    # names its successor in "replaced_by" and keeps working for the connectors already configured with it), and the
    # vendors' own remote servers for the links CarlEgid already had. Checked on the vendors' documentation 2026-10-29:
    #   GitHub     github.com/github/github-mcp-server docs/remote-server.md: https://api.githubcopilot.com/mcp/,
    #              "/readonly" = the read tools only, header X-MCP-Readonly the same; a personal access token as
    #              Authorization: Bearer (no dynamic client registration)
    #   GitLab     docs.gitlab.com/user/model_context_protocol/mcp_server/: https://<host>/api/v4/mcp, OAuth 2.0 with
    #              dynamic client registration, token scope `mcp`; generally available since GitLab 19.5
    #   Notion     developers.notion.com/guides/mcp/get-started-with-mcp: https://mcp.notion.com/mcp, OAuth
    #   Slack      docs.slack.dev/ai/mcp-server/: https://mcp.slack.com/mcp, confidential OAuth with the client id /
    #              secret of the owner's registered Slack app (NO dynamic registration); the app's user scopes decide
    #   Brave      npm @brave/brave-search-mcp-server 2.1.4 (MIT), BRAVE_API_KEY, stdio by default
    #   PostgreSQL PyPI postgres-mcp 0.3.0 (MIT, crystaldba/postgres-mcp): DATABASE_URI, --access-mode=restricted =
    #              read-only transactions with resource limits (the archived server had no such mode)
    #   SQLite     no package: CarlEgid's own query_sqlite (read) and edit_sqlite (confirmed writes) tools
    #   Hugging Face (CN-5) huggingface.co/docs/hub/hf-mcp-server: https://huggingface.co/mcp, sign-in on the Hub
    {"id": "github-remote", "name": mark("GitHub (official server, read-only)"),
     "description": mark("Repositories, issues, pull requests and Actions of your GitHub account through GitHub's own MCP server, read-only."),
     "url": "https://api.githubcopilot.com/mcp/readonly",
     "headers": {"Authorization": "Bearer {token}", "X-MCP-Readonly": "true"},
     "fields": [{"key": "token", "label": mark("Personal access token"), "kind": "secret", "placeholder": "github_pat_..."}],
     "permissions": [mark("Read repositories, issues, pull requests and workflow runs the token can see")],
     "network": "internet", "files": "none", "risk": "medium",
     "risk_note": mark("Read-only: the read-only address and header offer no write tools. Use a fine-grained token limited to the needed repositories; issues and pull requests are untrusted text. Writes stay with CarlEgid's forge tools, which ask first."),
     "source": "https://api.githubcopilot.com/mcp/readonly (GitHub)"},
    {"id": "gitlab", "name": mark("GitLab (official server)"),
     "description": mark("Projects, issues, merge requests and pipelines of GitLab.com or your own GitLab through GitLab's MCP server."),
     "url": "{url}/api/v4/mcp", "oauth": True, "oauth_scope": "mcp",
     "fields": [{"key": "url", "label": mark("GitLab address"), "kind": "text", "placeholder": "https://gitlab.com"},
                *OPTIONAL_CLIENT_FIELDS],
     "permissions": [mark("Read projects, issues, merge requests and pipelines your account can see"),
                     mark("Create issues and merge requests and comment on them, when your account allows it")],
     "network": "internet", "files": "none", "risk": "high",
     "risk_note": mark("GitLab documents no read-only mode for its server: tools that create or change issues and merge requests may be offered. Keep 'Ask before every use'. Issue texts are untrusted."),
     "source": "https://<GitLab address>/api/v4/mcp (GitLab)"},
    {"id": "notion-remote", "name": mark("Notion (official remote server)"),
     "description": mark("Pages and databases of your Notion workspace through Notion's hosted MCP server, with sign-in."),
     "url": "https://mcp.notion.com/mcp", "oauth": True, "fields": [],
     "permissions": [mark("Read, create and edit the pages and databases your Notion account can see")],
     "network": "internet", "files": "none", "risk": "high",
     "risk_note": mark("Notion documents no read-only mode: everything your account can see can be read and edited. Keep 'Ask before every use'. Pages written by others are untrusted."),
     "source": "https://mcp.notion.com/mcp (Notion)"},
    {"id": "slack-remote", "name": mark("Slack (official server)"),
     "description": mark("Search and read Slack messages, channels and files through Slack's MCP server, with your own Slack app."),
     "url": "https://mcp.slack.com/mcp", "oauth": True,
     "fields": [{"key": "client_id", "label": mark("Client id of your Slack app"), "kind": "text", "placeholder": ""},
                {"key": "client_secret", "label": mark("Client secret of your Slack app"), "kind": "secret",
                 "placeholder": ""}],
     "permissions": [mark("Search and read messages, channels, files and users your Slack account can see"),
                     mark("Send messages, react and edit canvases, only if your Slack app has those scopes")],
     "network": "internet", "files": "none", "risk": "high",
     "risk_note": mark("Slack needs an app you register (no automatic registration). Give that app only read scopes (search:read.*, channels:history, files:read, users:read) and it can never post; keep 'Ask before every use'. Messages are untrusted."),
     "source": "https://mcp.slack.com/mcp (Slack)"},
    {"id": "brave", "name": mark("Brave Search (official)"), "description": mark("Web search through the Brave Search API."),
     "command": "npx", "args": ["-y", "@brave/brave-search-mcp-server@2.1.4", "--transport", "stdio"],
     "env": {"BRAVE_API_KEY": "{key}"},
     "fields": [{"key": "key", "label": mark("API key"), "kind": "secret", "placeholder": "BSA..."}],
     "permissions": [mark("Send search queries to the Brave Search API")],
     "network": "internet", "files": "none", "risk": "low",
     "risk_note": mark("Your queries are sent to Brave. Maintained by Brave."),
     "source": "npm @brave/brave-search-mcp-server"},
    {"id": "postgres-pro", "name": mark("PostgreSQL (read-only)"),
     "description": mark("Read-only queries, schemas and query plans of a PostgreSQL database."),
     "command": "uvx", "args": ["postgres-mcp@0.3.0", "--access-mode=restricted"],
     "env": {"DATABASE_URI": "{url}"},
     "fields": [{"key": "url", "label": mark("Connection address"), "kind": "secret",
                 "placeholder": "postgresql://user:password@host/db"}],
     "permissions": [mark("Run SQL queries on the database"), mark("Read the table schemas")],
     "network": "local", "files": "none", "risk": "medium",
     "risk_note": mark("Restricted mode runs every query in a read-only transaction with resource limits; still connect with a database account that only has read rights."),
     "source": "PyPI postgres-mcp"},
    {"id": "huggingface", "name": mark("Hugging Face Hub"),
     "description": mark("Search models, datasets, Spaces, papers and the documentation of the Hugging Face Hub."),
     "url": "https://huggingface.co/mcp", "oauth": True, "fields": [],
     "permissions": [mark("Search and read the Hub's models, datasets, Spaces, papers and documentation"),
                     mark("Run Spaces, jobs and repository writes only if you enable those tools in your Hub MCP settings")],
     "network": "internet", "files": "none", "risk": "medium",
     "risk_note": mark("The tools offered are the ones chosen in your Hub MCP settings (huggingface.co/settings/mcp): leave jobs, sandboxes and repository writes off to keep it read-only. Model cards are untrusted text."),
     "source": "https://huggingface.co/mcp (Hugging Face)"},
]

# Shown to the owner before enabling: keys every catalog entry must have (tests check them)
DISCLOSURE_KEYS = ("permissions", "network", "files", "risk", "risk_note", "source")
NETWORK_LEVELS = ("none", "local", "internet")
FILE_LEVELS = ("none", "read", "read-write")
RISK_LEVELS = ("low", "medium", "high")


def package_spec(entry: dict[str, Any]) -> tuple[str, str]:
    """(package, pinned version) of an npx / uvx entry ("@scope/name@1.2.3" -> ("@scope/name", "1.2.3")); ("", "") else."""
    if entry.get("command") not in ("npx", "uvx"):
        return "", ""
    spec = next((arg for arg in entry.get("args") or [] if not arg.startswith("-")), "")
    package, at, version = spec.rpartition("@")
    return (package, version) if at and package else (spec, "")


def catalog() -> list[dict[str, Any]]:
    """Catalog entries with a flag telling whether the program needed to start them is installed."""
    return [{**{k: entry[k] for k in ("id", "name", "description", "fields", *DISCLOSURE_KEYS)},
             "oauth": bool(entry.get("oauth")), "version": package_spec(entry)[1],
             "replaced_by": entry.get("replaced_by", ""),        # an archived entry: the successor to choose instead
             "sandbox": bool(entry.get("command")) and entry.get("sandbox", True) is not False,   # SR26-28 (route: and bwrap)
             "command": entry.get("command", ""), "available": not entry.get("command") or bool(shutil.which(entry["command"]))}
            for entry in CATALOG]


def catalog_entry(template_id: str) -> dict[str, Any] | None:
    return next((e for e in CATALOG if e["id"] == template_id), None)


def build_config(template_id: str, values: dict[str, str], permission: str = "ask",
                 secrets_from_file: bool = False) -> dict[str, Any]:
    """
    Server configuration from a catalog entry and the values typed by the user.
    secrets_from_file: the secret fields may stay empty (a credentials file, env_file, provides them: a stdio server
    reads its variables; a remote server's header gets ${KEY}, the field's key in capitals, filled from the file).
    """
    entry = next((e for e in CATALOG if e["id"] == template_id), None)
    if entry is None:
        raise ValueError(msg("Unknown connector: {connector}", connector=template_id))
    missing = [f["label"] for f in entry["fields"] if not str(values.get(f["key"], "")).strip()
               and not f.get("optional") and not (secrets_from_file and f.get("kind") == "secret")]
    if missing:
        raise ValueError(msg("Missing value: {fields}", fields=", ".join(missing)))

    def fill(text: str) -> str:
        # One pass over the TEMPLATE only: a typed value containing "{...}" is used as written, never resolved again
        return re.sub(r"\{(\w+)\}", lambda m: str(values.get(m.group(1), "")).strip(), text)

    config: dict[str, Any] = {"template": template_id, "permission": "auto" if permission == "auto" else "ask", "enabled": True}
    if entry.get("always_ask"):                          # a bridge that runs code in a program: asked every call
        config.update(permission="ask", always_ask=True)
    if entry.get("url"):
        if entry["url"] != "{url}" and values.get("url"):        # "{url}/api/v4/mcp": a typed "https://host/" too
            values = {**values, "url": str(values["url"]).strip().rstrip("/")}
        config["url"] = fill(entry["url"])
        if not config["url"].startswith(("http://", "https://")):
            raise ValueError(msg("The server address must start with http:// or https://"))
        problem = static_problem(config["url"])
        if problem:
            raise ValueError(msg("Address refused: {reason}", reason=problem))
        if entry.get("headers"):                         # an API key the server reads (stored 0600, masked)
            secret = {f["key"] for f in entry["fields"] if f.get("kind") == "secret"}

            def header(text: str) -> str:              # a secret left to the credentials file: ${KEY} read from it
                return re.sub(r"\{(\w+)\}", lambda m: (
                    f"${{{m.group(1).upper()}}}" if secrets_from_file and m.group(1) in secret
                    and not str(values.get(m.group(1), "")).strip() else str(values.get(m.group(1), "")).strip()), text)

            config["headers"] = {key: header(value) for key, value in entry["headers"].items()}
        if entry.get("oauth"):
            config["oauth"] = {key: str(values.get(key, "")).strip() for key in ("client_id", "client_secret")
                               if str(values.get(key, "")).strip()}
            if entry.get("oauth_scope"):
                config["oauth"]["scope"] = entry["oauth_scope"]      # fixed by the entry, never typed
    else:
        config["command"] = entry["command"]
        config["args"] = [fill(arg) for arg in entry.get("args", [])]
        if entry.get("env"):
            config["env"] = {key: fill(value) for key, value in entry["env"].items()}
    return config


MAX_CUSTOM_ARGS = 64
ENV_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
HEADER_KEY = re.compile(r"^[A-Za-z0-9-]{1,64}$")
SHELL_CHARACTERS = set(";|&$`<>\n")


def custom_config(body: dict[str, Any]) -> dict[str, Any]:
    """
    The configuration of the owner's own connector (`carlegid mcp add`, POST /api/mcp/servers/custom): exactly one of
    url (http(s), no credentials inside it) or command (a program found on the PATH or an absolute path, never a shell
    line: no ; | & $ ` < >); args, env and headers as given (strings), roots as folders; ValueError otherwise.
    """
    url, command = str(body.get("url") or "").strip(), str(body.get("command") or "").strip()
    if bool(url) == bool(command):
        raise ValueError(msg("Give either the server's address or its command, not both"))
    config: dict[str, Any] = {"template": "custom", "permission": "auto" if body.get("permission") == "auto" else "ask",
                              "enabled": True}
    if url:
        problem = static_problem(url)
        if problem:
            raise ValueError(msg("Address refused: {reason}", reason=problem))
        config["url"] = url
    else:
        if SHELL_CHARACTERS & set(command) or not (Path(command).is_absolute() and Path(command).is_file()
                                                  or shutil.which(command)):
            raise ValueError(msg("Command not found: {command}", command=command))
        config["command"] = command
    args = [str(arg) for arg in body.get("args") or []]
    if len(args) > MAX_CUSTOM_ARGS or (url and args):
        raise ValueError(msg("Too many arguments, or arguments for an address"))
    if args:
        config["args"] = args
    env = {str(k): str(v) for k, v in (body.get("env") or {}).items()}
    headers = {str(k): str(v) for k, v in (body.get("headers") or {}).items()}
    if any(not ENV_KEY.match(key) for key in env) or any(not HEADER_KEY.match(key) for key in headers):
        raise ValueError(msg("Invalid variable or header name"))
    if env:
        config["env"] = env
    if headers:
        if not url:
            raise ValueError(msg("Headers are only for a server reached at an address"))
        config["headers"] = headers
    roots = [str(Path(root).expanduser()) for root in body.get("roots") or [] if str(root).strip()]
    if roots:
        config["roots"] = roots
    return config


def masked(config: dict[str, Any]) -> dict[str, Any]:
    """Configuration safe to show: tokens and passwords are hidden."""
    shown = {k: v for k, v in config.items() if k != "env"}
    if config.get("env"):
        shown["env"] = {key: SECRET_MASK for key in config["env"]}
    if config.get("headers"):                          # API keys of a remote server (engine/integrations/mcp_http.py)
        shown["headers"] = {key: SECRET_MASK for key in config["headers"]}
    if (config.get("oauth") or {}).get("client_secret"):
        shown["oauth"] = {**config["oauth"], "client_secret": SECRET_MASK}
    if config.get("template") == "postgres":
        shown["args"] = [SECRET_MASK if "://" in str(arg) else arg for arg in config.get("args", [])]
    return shown


class McpConfigStore:
    def __init__(self, file_path: Path, plugins: Callable[[], dict[str, dict[str, Any]]] | None = None):
        self._file = file_path
        self._plugins = plugins           # the approved MCP servers of the enabled plugins (plugins/mcp_servers.py)

    def load(self) -> dict[str, dict[str, Any]]:
        try:
            data = json.loads(self._file.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, servers: dict[str, dict[str, Any]]) -> None:
        # May contain tokens: written to a temporary file created 0600 (never readable by others, not even
        # briefly), then moved over the old one atomically (a crash never leaves a half-written file)
        self._file.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix=f".{self._file.name}.", dir=self._file.parent)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(json.dumps(servers, ensure_ascii=False, indent=2))
                handle.flush()
                os.fsync(handle.fileno())
            protect_secret_file(temporary)
            os.replace(temporary, self._file)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise

    def add(self, name: str, config: dict[str, Any]) -> None:
        if not NAME_PATTERN.match(name):
            raise ValueError(msg("The name may contain only lowercase letters, digits, '-' and '_' (max 31 characters)"))
        servers = self.load()
        servers[name] = config
        self._save(servers)

    def remove(self, name: str) -> bool:
        servers = self.load()
        if name not in servers:
            return False
        del servers[name]
        self._save(servers)
        return True

    def merged_with(self, yaml_servers: dict[str, Any]) -> dict[str, dict[str, Any]]:
        """
        All connectors to start: the approved servers of the enabled plugins, then the ones from settings.yaml, then
        the ones added from the interface (a later one replaces an earlier one with the same name).
        """
        return {**(self._plugins() if self._plugins else {}), **(yaml_servers or {}), **self.load()}
