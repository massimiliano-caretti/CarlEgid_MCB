"""
The files of the "Run" panel (docs/ARTIFACTS.md §7 "Run"), served by the page route of artifacts.py (its hook line):

  GET /a/_run/<file>                      the runner page and its scripts (engine/assistant/artifacts/run/assets),
                                          with the runner's policy (run/runner.py: an opaque sandbox, connections to the
                                          Pyodide folder only); 404 with interface.artifact_run off
  GET /a/_pyodide/<version>/<file>        a file of the local Pyodide copy (run/pyodide.py), as static bytes, immutable
                                          (the version is in the address); 404 for another version, a missing copy,
                                          a name that is not one of its own files, or with interface.artifact_run off

Public code, like /a/_vendor/ (no key, no session, nothing of any user): the network gate lets GET /a/ through.
"""

from __future__ import annotations

import asyncio

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, Response

from engine.assistant.artifacts import serving
from engine.assistant.artifacts.run import pyodide, runner
from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage

PREFIXES = (runner.RUN_ID, runner.PYODIDE_ID)
INERT_POLICY = "sandbox; default-src 'none'"          # a Pyodide file opened by itself is inert


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail=msg("AppliCE not found"))


def _ancestor(request: Request, framed_by: str | None) -> str:
    if framed_by:
        return framed_by
    name = serving._host_source(request.url.hostname or "localhost")
    return f"'self' http://{name}:* https://{name}:*"


async def serve(artifact_id: str, rest: str, request: Request, services: ConversationStorage,
                framed_by: str | None) -> Response:
    """`framed_by`: the interface's origin when the request reached the artifacts origin (its frame-ancestors)."""
    settings = services.settings
    if not runner.limits(settings)["on"]:
        raise _not_found()
    data_dir = settings.paths.data_dir
    if artifact_id == runner.RUN_ID:
        ready = await asyncio.to_thread(pyodide.available, data_dir)
        imports = (await asyncio.to_thread(pyodide.contents, data_dir))["imports"] if ready and rest == "runner.html" else {}
        found = runner.runner_file(rest, ready, imports)
        if found is None:
            raise _not_found()
        data, mime = found
        policy = runner.policy(f"{request.url.scheme}://{request.url.netloc}", _ancestor(request, framed_by))
        headers = {"Content-Security-Policy": policy, "X-Content-Type-Options": "nosniff",
                   "Referrer-Policy": "no-referrer", "Cache-Control": "no-cache", "Access-Control-Allow-Origin": "*"}
        return Response(content=data, media_type=serving.media_type(mime), headers=headers)
    version, _, name = str(rest or "").partition("/")
    path = await asyncio.to_thread(pyodide.path_of, data_dir, name) if version == pyodide.VERSION else None
    if path is None:
        raise _not_found()
    headers = {"Content-Security-Policy": INERT_POLICY, "X-Content-Type-Options": "nosniff",
               "Referrer-Policy": "no-referrer", "Cache-Control": "public, max-age=31536000, immutable",
               "Access-Control-Allow-Origin": "*", "Cross-Origin-Resource-Policy": "cross-origin"}
    return FileResponse(path, media_type=pyodide.media_type(name), headers=headers)
