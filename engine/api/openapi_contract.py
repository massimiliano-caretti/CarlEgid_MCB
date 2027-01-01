"""
The engine's HTTP contract (AR-13): the generated OpenAPI document, committed as docs/openapi.json, with the clients
that call each path.

    client_paths()       client -> the /api and /v1 path literals found in its sources (a static scan)
    client_routes(app)   documented path -> the clients whose literals match it
    contract(app)        app.openapi() with `x-clients` on every path a client calls
    tests/unit/api/test_openapi_contract.py fails when docs/openapi.json differs from contract(create_app()) under the
    tests' isolated settings; `python tests/unit/api/test_openapi_contract.py --record` rewrites it

The scan reads string literals that start with /api/ or /v1/ in the clients' sources (tests excluded): template parts
(`${id}`, `{quote(id)}`, Kotlin `$id`) become a wildcard segment, the query string is dropped, and a literal that ends
with "/" (a path joined in code) gets one wildcard segment. A literal matching no route is reported by
unmatched_paths(): a client calling a route that no longer exists.

Response models (engine/api/contracts/) only document and check a route: they start with extra="allow", so a field
the model does not declare still reaches the client (tests/unit/api/test_openapi_contract.py).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
OPENAPI_PATH = ROOT / "docs" / "openapi.json"
WILDCARD = "\0"

# client -> (folders or files, scanned recursively); the external clients first, the web interface last
CLIENT_SOURCES: dict[str, tuple[str, ...]] = {
    "cli": ("integrations/cli/carlegid_cli",),
    "python-client": ("integrations/python-client/carlegid_client", "integrations/python-client/carlegid_sdk"),
    "vscode": ("integrations/vscode-carlegid/src", "integrations/vscode-carlegid/lib",
               "integrations/vscode-carlegid/media", "integrations/vscode-carlegid/extension.js"),
    "jetbrains": ("integrations/jetbrains-carlegid/src/main/kotlin",),
    "browser-extension": ("integrations/browser-carlegid",),
    "web": ("interface/js", "interface/service-worker.js"),
}
EXTERNAL_CLIENTS = ("cli", "python-client", "vscode", "jetbrains", "browser-extension")
SOURCE_SUFFIXES = (".py", ".js", ".kt")
SKIPPED_FOLDERS = {"test", "tests", "node_modules", "vendor", "__pycache__"}
_LITERAL_START = re.compile(r"""(["'`])/(?:api|v1)/""")
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _source_files(entries: tuple[str, ...]) -> list[Path]:
    files: list[Path] = []
    for entry in entries:
        path = ROOT / entry
        candidates = [path] if path.is_file() else sorted(path.rglob("*"))
        files += [item for item in candidates if item.is_file() and item.suffix in SOURCE_SUFFIXES
                  and not SKIPPED_FOLDERS & set(item.relative_to(ROOT).parts)]
    return files


def _skip_braces(text: str, index: int) -> int:
    """Index after the brace group opening at text[index] ('{'), nested groups included."""
    depth = 0
    while index < len(text):
        depth += {"{": 1, "}": -1}.get(text[index], 0)
        index += 1
        if depth == 0:
            break
    return index


def path_literals(text: str) -> list[str]:
    """The /api and /v1 path literals of a source text, template parts as WILDCARD, without the query string."""
    found: list[str] = []
    for start in _LITERAL_START.finditer(text):
        quote, index, out = start.group(1), start.start() + 1, []
        while index < len(text):
            char = text[index]
            if char == quote or char in " \n\t?#\\":
                break
            if char == "$" and text[index + 1:index + 2] == "{":
                index = _skip_braces(text, index + 1)
                out.append(WILDCARD)
                continue
            if char == "{":
                index = _skip_braces(text, index)
                out.append(WILDCARD)
                continue
            if char == "$":
                name = _IDENTIFIER.match(text, index + 1)
                index = name.end() if name else index + 1
                out.append(WILDCARD)
                continue
            out.append(char)
            index += 1
        literal = "".join(out)
        if literal.endswith("/") and literal.count("/") > 2:
            literal += WILDCARD                   # "/api/permissions/" + id
        if literal.rstrip("/") not in ("/api", "/v1"):
            found.append(literal)
    return found


def client_paths() -> dict[str, list[str]]:
    """client -> its distinct path literals, sorted."""
    return {client: sorted({literal for file in _source_files(entries)
                            for literal in path_literals(file.read_text(encoding="utf-8", errors="replace"))})
            for client, entries in CLIENT_SOURCES.items()}


def _segment_matches(route: str, literal: str) -> bool:
    if route.startswith("{") or literal == WILDCARD:
        return True                               # a path parameter, or a value the client fills in
    if WILDCARD in literal:                       # "slice${n}.png"
        return re.fullmatch(re.escape(literal).replace(re.escape(WILDCARD), "[^/]*"), route) is not None
    if "{" in route:                              # "{volume_id}.png"
        return re.fullmatch(re.sub(r"\\\{[^}]*\\\}", "[^/]+", re.escape(route)), literal) is not None
    return literal == route


def _path_matches(route: str, literal: str) -> bool:
    """A route path ("/api/x/{id}", "{p:path}" = the rest) against a client literal (WILDCARD = any value)."""
    routes, literals = route.split("/"), literal.split("/")
    if routes[-1].endswith(":path}"):
        return len(literals) >= len(routes) and all(map(_segment_matches, routes[:-1], literals))
    return len(literals) == len(routes) and all(map(_segment_matches, routes, literals))


def _candidates(literal: str) -> list[str]:
    """The literal, and its part before a template that does not start a segment ("/api/agents${query}")."""
    cut = re.search(f"[^/]{WILDCARD}", literal)
    return [literal] + ([literal[:cut.start() + 1]] if cut else [])


def _aligned(route: str, literal: str) -> bool:
    """Every whole-segment value of the literal falls on a path parameter of the route."""
    return all(part.startswith("{") for part, value in zip(route.split("/"), literal.split("/")) if value == WILDCARD)


def _matching(paths, literal: str) -> list[str]:
    """The routes a literal calls; "/api/runs/${id}" calls /api/runs/{id}, not /api/runs/import as well."""
    found = [(path, candidate) for path in paths for candidate in _candidates(literal) if _path_matches(path, candidate)]
    aligned = [path for path, candidate in found if _aligned(path, candidate)]
    return sorted(set(aligned or [path for path, _ in found]))


def client_routes(app) -> dict[str, list[str]]:
    """Documented path -> the clients that call it (any method: the scan does not read the method)."""
    paths, usage = list(app.openapi().get("paths", {})), {}
    for client, literals in client_paths().items():
        for literal in literals:
            for path in _matching(paths, literal):
                usage.setdefault(path, set()).add(client)
    order = list(CLIENT_SOURCES)
    return {path: sorted(clients, key=order.index) for path, clients in sorted(usage.items())}


def undocumented_paths(app) -> list[str]:
    """The paths of the routes left out of the document (include_in_schema=False)."""
    mounted = [inner for route in app.routes             # FastAPI wraps an included router
               for inner in getattr(getattr(route, "original_router", None), "routes", [route])]
    return sorted({route.path for route in mounted if getattr(route, "include_in_schema", True) is False})


def unmatched_paths(app) -> dict[str, list[str]]:
    """client -> its literals that match no route, documented or not (a call to a route that does not exist)."""
    paths = [*app.openapi().get("paths", {}), *undocumented_paths(app)]
    return {client: missing for client, literals in client_paths().items()
            if (missing := [literal.replace(WILDCARD, "{*}") for literal in literals if not _matching(paths, literal)])}


def contract(app) -> dict[str, Any]:
    """The app's OpenAPI document with `x-clients` on each path a client calls."""
    spec = json.loads(json.dumps(app.openapi()))          # a copy: app.openapi() is cached by FastAPI
    for path, clients in client_routes(app).items():
        spec["paths"][path]["x-clients"] = clients
    return spec


def render(spec: dict[str, Any]) -> str:
    return json.dumps(spec, indent=1, sort_keys=True, ensure_ascii=False) + "\n"
