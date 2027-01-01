"""solution_search: Stack Overflow, GitHub issues, PyPI and the docs for an error."""

from __future__ import annotations

import json

from engine.tools.code.python_dev_schemas import (  # noqa: F401  (ACTIONS / WHERE: also this module's import path)
    ACTIONS, DEFAULT_DEBUG_COMMANDS, PYTHON_DEV_ANNOTATIONS, PYTHON_DEV_DESCRIPTION, PYTHON_DEV_OPERATIONS,
    PYTHON_DEV_SCHEMA, SOLUTION_SEARCH_ANNOTATIONS, SOLUTION_SEARCH_DESCRIPTION, SOLUTION_SEARCH_OPERATIONS,
    SOLUTION_SEARCH_SCHEMA, WHERE)
from engine.tools.framework.base import Tool, ToolContext, ToolResult, truncate

from engine.tools.code.python_dev.common import MAX_OUTPUT_CHARS, UNTRUSTED_HEADER
from engine.tools.code.python_dev.dev_tool import PythonDevTool
from engine.tools.code.python_dev import dev_tool as _dev_tool_module   # patched names: read at call time
from engine.core.service_views import SettingsView, ToolCatalogue


def solution_service(consent: bool):
    from engine.domains.framework.spec import OnlineService

    return OnlineService("code_solutions", "Code solutions (GitHub, Stack Overflow, PyPI, official docs)",
                         "search for a solution to an error or for an unknown library", consent=consent,
                         note="public sites; results are untrusted: cited, licence checked, verified by the tests")


class SolutionSearchTool(Tool):
    name = "solution_search"
    group = "web"
    read_only = True
    keyword_only = True                       # offered only by a language pack when the request asks for it
    description = SOLUTION_SEARCH_DESCRIPTION
    input_schema = SOLUTION_SEARCH_SCHEMA
    operations = SOLUTION_SEARCH_OPERATIONS
    operation_key = "where"
    annotations = SOLUTION_SEARCH_ANNOTATIONS

    def _spec(self, context: ToolContext):
        from engine.coding import language_packs

        state = language_packs.chat_pack(context.conversation_id)
        pack = language_packs.get(state.name) if state is not None and state.name else None
        return pack.search if pack is not None and pack.search is not None else \
            language_packs.get("python").search, (pack.name if pack is not None else "python")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.framework import online
        from engine.integrations.science_databases.client import ScienceDbError, Session

        query = " ".join(str(arguments.get("query") or "").split())[:300]
        where = str(arguments.get("where") or "all")
        if not query and where != "licence":
            return ToolResult.failure("empty query")
        spec, language = self._spec(context)
        # the language's own setting (python.online_search), else the main-language packs' (langpacks.online_search)
        services: SettingsView = context.services
        section = getattr(services.settings, language, None) or getattr(services.settings,
                                                                                 "langpacks", None)
        mode = str(getattr(section, "online_search", "ask") or "ask")
        if mode.lower() == "off":
            setting = language if getattr(services.settings, language, None) is not None else "langpacks"
            return ToolResult.failure(f"the online solution search is off ({setting}.online_search: off): use the "
                                      "local documentation (lookup_api) and the project's code instead")
        refusal = await online.ensure_online(context, solution_service(mode.lower() == "ask"),
                                             f"search: {(query or arguments.get('repository') or '')[:120]}")
        if refusal:
            return ToolResult.failure(refusal)
        session = Session(context, self.name, services.settings.science_db)
        sections: list[str] = []
        package = str(arguments.get("package") or "").strip()
        steps = {
            "stackoverflow": lambda: self._stackoverflow(session, query, spec),
            "github": lambda: self._github(session, context, query, spec),
            "pypi": lambda: self._pypi(session, package),
            "docs": lambda: self._docs(context, query, spec, package),
            "licence": lambda: self._licence(session, str(arguments.get("repository") or "")),
        }
        chosen = ["stackoverflow", "github", "pypi", "docs"] if where == "all" else [where]
        for name in chosen:
            if name == "pypi" and not package:
                if where == "pypi":
                    sections.append("PyPI: give the package name (package=...)")
                continue
            try:
                sections.append(await steps[name]())
            except (ScienceDbError, ValueError, KeyError, TypeError) as exc:
                sections.append(f"{name}: not available ({exc})")
        return ToolResult(UNTRUSTED_HEADER + "\n\n" + truncate("\n\n".join(s for s in sections if s), MAX_OUTPUT_CHARS))

    async def _stackoverflow(self, session, query: str, spec) -> str:
        fetched = await session.get("stackexchange", "https://api.stackexchange.com/2.3/search/advanced",
                                    params={"order": "desc", "sort": "relevance", "q": query, "tagged": spec.stack_tag,
                                            "site": "stackoverflow", "pagesize": 6})
        items = fetched.json().get("items") or []
        if not items:
            fetched = await session.get("stackexchange", "https://api.stackexchange.com/2.3/search/advanced",
                                        params={"order": "desc", "sort": "relevance", "q": query,
                                                "site": "stackoverflow", "pagesize": 6})
            items = fetched.json().get("items") or []
        rows = [f"- {_unescape(item.get('title', ''))} (score {item.get('score', 0)}, "
                f"{'accepted answer' if item.get('accepted_answer_id') else str(item.get('answer_count', 0)) + ' answers'}) "
                f"{item.get('link', '')}" for item in items[:6]]
        return "Stack Overflow:\n" + ("\n".join(rows) if rows else "no result")

    async def _github(self, session, context: ToolContext, query: str, spec) -> str:
        gh = _dev_tool_module.shutil.which("gh")
        if gh and not context.restricted:              # the owner's own `gh` login; a network user: the public API
            from engine.integrations.forge.base import run_cli

            # "--" ends the options: an error message starting with "-" (or a "--web" smuggled in the query) is
            # always the search text, never an option of gh
            code, out, _ = await run_cli([gh, "search", "issues", "--limit", "6", "--json",
                                          "title,url,state,repository,commentsCount", "--", query], context.workspace)
            if code == 0:
                try:
                    items = json.loads(out or "[]")
                    rows = [f"- {i.get('title', '')} ({(i.get('repository') or {}).get('nameWithOwner', '')}, "
                            f"{i.get('state', '')}, {i.get('commentsCount', 0)} comments) {i.get('url', '')}"
                            for i in items]
                    return "GitHub issues (gh):\n" + ("\n".join(rows) if rows else "no result")
                except ValueError:
                    pass
        fetched = await session.get("github", "https://api.github.com/search/issues",
                                    params={"q": f"{query} {spec.language} in:title,body", "per_page": 6},
                                    headers={"Accept": "application/vnd.github+json"}, accept_status=(403, 422))
        if fetched.status in (403, 422):
            return "GitHub issues: the public API refused the search (rate limit without a login): try later or use gh"
        items = fetched.json().get("items") or []
        rows = [f"- {i.get('title', '')} ({'/'.join(str(i.get('repository_url', '')).split('/')[-2:])}, "
                f"{i.get('state', '')}, {i.get('comments', 0)} comments) {i.get('html_url', '')}" for i in items[:6]]
        return "GitHub issues:\n" + ("\n".join(rows) if rows else "no result")

    async def _pypi(self, session, package: str) -> str:
        if not package.replace("-", "").replace("_", "").replace(".", "").isalnum():
            raise ValueError("invalid package name")
        fetched = await session.get("pypi", f"https://pypi.org/pypi/{package}/json", accept_status=(404,))
        if fetched.status == 404:
            return f"PyPI: no package named {package}"
        data = fetched.json()
        info = data.get("info") or {}
        version = info.get("version", "?")
        uploaded = ((data.get("urls") or [{}])[0] or {}).get("upload_time", "")[:10]
        links = {k: v for k, v in (info.get("project_urls") or {}).items()
                 if any(w in k.lower() for w in ("doc", "change", "release", "history", "source", "issue"))}
        return "\n".join([f"PyPI {info.get('name', package)} {version} ({uploaded or 'date unknown'}): "
                          f"{info.get('summary', '')}",
                          f"  requires-python {info.get('requires_python') or '-'}; licence "
                          f"{info.get('license_expression') or (info.get('license') or '-')[:60]}",
                          *[f"  {k}: {v}" for k, v in list(links.items())[:6]]])

    async def _docs(self, context: ToolContext, query: str, spec, package: str) -> str:
        services: ToolCatalogue = context.services
        search = services.tools.get("web_search")
        if search is None:
            return ""
        sites = " OR ".join(f"site:{s}" for s in spec.docs_sites)
        full = f"{package or spec.language} {query} {sites}".strip()
        result = await search.run({"query": full, "max_results": 5}, context)
        return "Documentation (web search):\n" + (result.output if result.ok else "not available")

    async def _licence(self, session, repository: str) -> str:
        parts = repository.strip().removeprefix("https://github.com/").strip("/").split("/")
        if len(parts) != 2 or not all(p.replace("-", "").replace("_", "").replace(".", "").isalnum() for p in parts):
            raise ValueError("repository must be owner/name")
        fetched = await session.get("github", f"https://api.github.com/repos/{parts[0]}/{parts[1]}/license",
                                    headers={"Accept": "application/vnd.github+json"}, accept_status=(404, 403))
        if fetched.status == 404:
            return f"Licence of {repository}: NONE declared — the code cannot be copied (all rights reserved)"
        if fetched.status == 403:
            return f"Licence of {repository}: the public API refused (rate limit); check the LICENSE file by hand"
        licence = fetched.json().get("license") or {}
        return f"Licence of {repository}: {licence.get('spdx_id') or licence.get('name') or 'unknown'}"


def _unescape(text: str) -> str:
    import html
    return html.unescape(text or "")


PACK_TOOLS = (PythonDevTool, SolutionSearchTool)
