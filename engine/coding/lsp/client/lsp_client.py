"""LspClient: one language server process (state, lifecycle) and its requests (definition, references, rename...)."""

from __future__ import annotations

import asyncio
import collections
import contextlib
import os
import signal
import time
from pathlib import Path
from typing import Any, Callable

from engine.coding.lsp.protocol import (SEVERITIES, SYMBOL_KINDS, UTF8, UTF16, UTF32, CallItem, Diagnostic, Location,
                                        LspError, LspTimeout, SymbolInfo, path_to_uri)
from engine.coding.lsp import capabilities, mentions
from engine.coding.lsp.servers import ServerSpec

from engine.coding.lsp.client.documents import DocumentsMixin
from engine.coding.lsp.client.transport import MAX_RESULTS, SHUTDOWN_TIMEOUT_S, STDERR_LINES, STREAM_LIMIT, TransportMixin
from engine.core.platform import spawn


class LspClient(TransportMixin, DocumentsMixin):
    def __init__(self, spec: ServerSpec, argv: list[str], root: Path, *, request_timeout_s: float = 15.0,
                 start_timeout_s: float = 20.0, idle_shutdown_s: float = 600.0,
                 on_exit: Callable[["LspClient"], None] | None = None, env: dict[str, str] | None = None):
        self.spec = spec
        self.argv = list(argv)
        self.root = Path(root).resolve()
        self.language = spec.language
        self.name = spec.name
        self.request_timeout_s = request_timeout_s
        self.start_timeout_s = spec.start_timeout_s or start_timeout_s
        self.idle_shutdown_s = idle_shutdown_s
        self.on_exit = on_exit
        self.env = env
        self.capabilities: dict[str, Any] = {}
        self.server_info: dict[str, Any] = {}
        self.position_encoding = UTF16
        self.loop: asyncio.AbstractEventLoop | None = None
        self.process: asyncio.subprocess.Process | None = None
        self.started_at = 0.0
        self.last_used = time.monotonic()
        self.exit_reason = ""
        self.closing = False
        self._next_id = 0
        self._pending: dict[int, asyncio.Future] = {}
        self._write_lock = asyncio.Lock()
        self._reader_task: asyncio.Task | None = None
        self._stderr_task: asyncio.Task | None = None
        self._stderr: collections.deque[str] = collections.deque(maxlen=STDERR_LINES)
        self._documents: dict[str, tuple[int, str]] = {}            # uri -> (version, text sent)
        self._synced_at: dict[str, float] = {}                       # uri -> monotonic time of the last sync
        self._diagnostics: dict[str, tuple[float, int | None, list[dict]]] = {}   # uri -> (time, version, items)
        self._diag_waiters: dict[str, list[asyncio.Future]] = {}
        self._registered: set[str] = set()                           # methods the server registered dynamically
        self._idle_handle: asyncio.TimerHandle | None = None
        self._shutdown_task: asyncio.Task | None = None             # idle shutdown (kept: never garbage-collected)
        self._initialized = False

    # ------------------------------------------------------------------ state
    @property
    def alive(self) -> bool:
        return (self.process is not None and self.process.returncode is None and not self.closing
                and self._initialized and self.loop is not None and not self.loop.is_closed())

    def stderr_tail(self, lines: int = 12) -> str:
        return "\n".join(list(self._stderr)[-lines:])

    def supports(self, feature: str) -> bool:
        return capabilities.supports(self.capabilities, self._registered, feature)       # capabilities.py

    # ------------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        self.loop = asyncio.get_running_loop()
        env = {**os.environ, **(self.env or {})}
        try:
            self.process = await spawn.start(
                *self.argv, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, cwd=str(self.root), env=env, limit=STREAM_LIMIT,
                start_new_session=os.name != "nt")
        except (OSError, ValueError) as exc:
            raise LspError(f"{self.name} could not be started: {exc}") from exc
        self.started_at = time.monotonic()
        self._reader_task = self.loop.create_task(self._read_loop())
        self._stderr_task = self.loop.create_task(self._drain_stderr())
        params = {
            "processId": os.getpid(),
            "clientInfo": {"name": "CarlEgid"},
            "rootUri": path_to_uri(self.root),
            "rootPath": str(self.root),
            "workspaceFolders": [{"uri": path_to_uri(self.root), "name": self.root.name}],
            "initializationOptions": self.spec.init_options or None,
            "capabilities": {
                "general": {"positionEncodings": [UTF8, UTF16, UTF32]},
                "workspace": {"workspaceFolders": True, "configuration": True, "applyEdit": False,
                              "workspaceEdit": {"documentChanges": True, "resourceOperations": ["create", "rename", "delete"]},
                              "symbol": {"dynamicRegistration": False},
                              "fileOperations": {"willRename": True, "didRename": True},
                              "didChangeWatchedFiles": {"dynamicRegistration": False}},
                "textDocument": {
                    "synchronization": {"didSave": True, "dynamicRegistration": False},
                    "definition": {"linkSupport": True}, "references": {}, "hover": {"contentFormat": ["plaintext", "markdown"]},
                    "documentSymbol": {"hierarchicalDocumentSymbolSupport": True},
                    "rename": {"prepareSupport": True}, "callHierarchy": {},
                    "publishDiagnostics": {"relatedInformation": False, "versionSupport": True},
                    "diagnostic": {"dynamicRegistration": True},    # basedpyright offers pull only this way
                },
                "window": {"workDoneProgress": False},
            },
            "trace": "off",
        }
        try:
            result = await self.request("initialize", params, timeout=self.start_timeout_s, touch=False, require_ready=False)
        except LspError:
            await self._terminate()
            raise
        except BaseException:                    # cancelled while starting: never leave the server process behind
            self.kill_now()
            raise
        self.capabilities = (result or {}).get("capabilities") or {}
        self.server_info = (result or {}).get("serverInfo") or {}
        encoding = self.capabilities.get("positionEncoding")
        self.position_encoding = encoding if encoding in (UTF8, UTF16, UTF32) else UTF16
        await self.notify("initialized", {})
        self._initialized = True
        self.touch()

    async def shutdown(self) -> None:
        """Polite stop (shutdown + exit), then terminate/kill if the server does not go away."""
        if self.process is None or self.process.returncode is not None:
            self._cancel_idle()
            return
        self.closing = True
        self._cancel_idle()
        with contextlib.suppress(Exception):
            await self.request("shutdown", None, timeout=SHUTDOWN_TIMEOUT_S, touch=False, require_ready=False)
            await self.notify("exit", None)
        await self._terminate()

    async def _terminate(self) -> None:
        process = self.process
        if process is None:
            return
        self.closing = True
        if process.returncode is None:
            try:
                await asyncio.wait_for(process.wait(), timeout=1.0)
            except asyncio.TimeoutError:
                self._signal(signal.SIGTERM)
                try:
                    await asyncio.wait_for(process.wait(), timeout=2.0)
                except asyncio.TimeoutError:
                    self._signal(getattr(signal, "SIGKILL", signal.SIGTERM))     # Windows: kill() anyway
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(process.wait(), timeout=2.0)
        for task in (self._reader_task, self._stderr_task):
            if task is not None and not task.done():
                task.cancel()
        self._fail_pending(LspError(f"{self.name} stopped"))

    def _signal(self, sig: int) -> None:
        process = self.process
        if process is None or process.returncode is not None:
            return
        try:
            if os.name != "nt":
                os.killpg(process.pid, sig)
            else:
                process.kill()
        except (ProcessLookupError, PermissionError, OSError):
            with contextlib.suppress(Exception):
                process.kill()

    def kill_now(self) -> None:
        """Synchronous kill (the event loop of the client is gone or closing)."""
        self.closing = True
        self._cancel_idle()
        if self.process is not None and self.process.returncode is None:
            try:
                if os.name != "nt":
                    os.killpg(self.process.pid, signal.SIGKILL)
                else:
                    os.kill(self.process.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError, OSError):
                pass
        if self.process is not None and self.loop is not None and self.loop.is_closed():
            # the transports of a closed loop: marked closed now (their __del__ would otherwise touch the dead loop);
            # spawn.Spawned has one per pipe (an asyncio Process had one of its own)
            process = self.process
            for owner in (process, process.stdin, process.stdout, process.stderr):
                with contextlib.suppress(Exception):
                    owner._transport.close()

    # ------------------------------------------------------------------ requests
    async def definition(self, path: Path | str, line: int, column: int) -> list[Location]:
        params = await self._position_params(path, line, column)
        return self._locations(await self.request("textDocument/definition", params))

    async def references(self, path: Path | str, line: int, column: int, include_declaration: bool = True) -> list[Location]:
        await mentions.open_mentions(self, path, line, column)      # never only what the server scanned so far
        params = await self._position_params(path, line, column)
        params["context"] = {"includeDeclaration": include_declaration}
        return self._locations(await self.request("textDocument/references", params))

    async def implementation(self, path: Path | str, line: int, column: int) -> list[Location]:
        """Implementations of an interface / abstract method / base class (code_graph relation "implementations")."""
        params = await self._position_params(path, line, column)
        return self._locations(await self.request("textDocument/implementation", params))

    async def hover(self, path: Path | str, line: int, column: int) -> str:
        params = await self._position_params(path, line, column)
        result = await self.request("textDocument/hover", params)
        if not result:
            return ""
        contents = result.get("contents")
        parts = contents if isinstance(contents, list) else [contents]
        texts = []
        for part in parts:
            if isinstance(part, str):
                texts.append(part)
            elif isinstance(part, dict):
                texts.append(str(part.get("value") or ""))
        return "\n".join(t for t in texts if t).strip()

    async def document_symbols(self, path: Path | str) -> list[SymbolInfo]:
        path = Path(path).resolve()
        lines = await self.sync_file(path)
        result = await self.request("textDocument/documentSymbol", {"textDocument": {"uri": self._uri(path)}})
        symbols: list[SymbolInfo] = []
        cache: dict[Path, list[str] | None] = {path: lines}

        def visit(item: dict, depth: int, container: str) -> None:
            if "location" in item:                                # SymbolInformation (flat)
                location = self._location(item["location"]["uri"], item["location"].get("range"), cache)
                symbols.append(SymbolInfo(str(item.get("name")), SYMBOL_KINDS.get(item.get("kind"), "symbol"), location.path,
                                          location.line, location.column, location.end_line,
                                          str(item.get("containerName") or ""), "", 1 if item.get("containerName") else 0,
                                          location.line, location.column))
                return
            start = self._location(self._uri(path), item.get("range"), cache)
            selection = self._location(self._uri(path), item.get("selectionRange") or item.get("range"), cache)
            symbols.append(SymbolInfo(str(item.get("name")), SYMBOL_KINDS.get(item.get("kind"), "symbol"), path, start.line,
                                      start.column, start.end_line, container, str(item.get("detail") or ""), depth,
                                      selection.line, selection.column))
            for child in item.get("children") or []:
                visit(child, depth + 1, str(item.get("name")))

        for item in (result or [])[:MAX_RESULTS]:
            if isinstance(item, dict):
                visit(item, 0, "")
        return symbols

    async def workspace_symbols(self, query: str) -> list[SymbolInfo]:
        result = await self.request("workspace/symbol", {"query": query})
        cache: dict[Path, list[str] | None] = {}
        symbols = []
        for item in (result or [])[:MAX_RESULTS]:
            location = item.get("location") or {}
            if not location.get("uri"):
                continue
            where = self._location(location["uri"], location.get("range"), cache)
            symbols.append(SymbolInfo(str(item.get("name")), SYMBOL_KINDS.get(item.get("kind"), "symbol"), where.path,
                                      where.line, where.column, where.end_line, str(item.get("containerName") or ""),
                                      selection_line=where.line, selection_column=where.column))
        return symbols

    async def prepare_rename(self, path: Path | str, line: int, column: int) -> dict[str, Any] | None:
        """
        {"supported": False} when the server has no prepareRename; None when the position cannot be renamed;
        otherwise {"supported": True, "placeholder": str, "range": Location|None}.
        """
        if not self.supports("prepareRename"):
            return {"supported": False}
        params = await self._position_params(path, line, column)
        result = await self.request("textDocument/prepareRename", params)
        if not result:
            return None
        cache: dict[Path, list[str] | None] = {}
        if "start" in result:
            return {"supported": True, "placeholder": "", "range": self._location(self._uri(Path(path).resolve()), result, cache)}
        if "range" in result:
            return {"supported": True, "placeholder": str(result.get("placeholder") or ""),
                    "range": self._location(self._uri(Path(path).resolve()), result["range"], cache)}
        return {"supported": True, "placeholder": "", "range": None}          # defaultBehavior

    async def rename(self, path: Path | str, line: int, column: int, new_name: str) -> dict[str, Any] | None:
        """Raw LSP WorkspaceEdit (apply it with engine.coding.lsp.edits)."""
        await mentions.open_mentions(self, path, line, column)      # every use renamed, not only the scanned ones
        params = await self._position_params(path, line, column)
        params["newName"] = new_name
        return await self.request("textDocument/rename", params)

    async def will_rename_files(self, old: Path | str, new: Path | str) -> dict[str, Any] | None:
        """WorkspaceEdit the server wants applied BEFORE a file is renamed (import updates); None when unsupported."""
        if not self.supports("willRenameFiles"):
            return None
        return await self.request("workspace/willRenameFiles",
                                  {"files": [{"oldUri": self._uri(Path(old).resolve()), "newUri": self._uri(Path(new).resolve())}]})

    async def did_rename_files(self, old: Path | str, new: Path | str) -> None:
        with contextlib.suppress(LspError):
            await self.notify("workspace/didRenameFiles",
                              {"files": [{"oldUri": self._uri(Path(old).resolve()), "newUri": self._uri(Path(new).resolve())}]})

    async def call_hierarchy(self, path: Path | str, line: int, column: int, direction: str = "incoming") -> list[CallItem]:
        params = await self._position_params(path, line, column)
        items = await self.request("textDocument/prepareCallHierarchy", params)
        if not items:
            return []
        method = "callHierarchy/outgoingCalls" if direction == "outgoing" else "callHierarchy/incomingCalls"
        result = await self.request(method, {"item": items[0]})
        cache: dict[Path, list[str] | None] = {}
        calls = []
        for entry in (result or [])[:MAX_RESULTS]:
            item = entry.get("to") if direction == "outgoing" else entry.get("from")
            if not item:
                continue
            where = self._location(item["uri"], item.get("selectionRange") or item.get("range"), cache)
            # fromRanges are in the caller's file (incoming) or in the original file (outgoing)
            source_uri = item["uri"] if direction != "outgoing" else self._uri(Path(path).resolve())
            lines = sorted({self._location(source_uri, r, cache).line for r in entry.get("fromRanges") or []})
            calls.append(CallItem(str(item.get("name")), SYMBOL_KINDS.get(item.get("kind"), "symbol"), where.path, where.line,
                                  where.column, str(item.get("detail") or ""), lines))
        return calls

    def _is_fresh(self, uri: str, known: tuple[float, int | None, list[dict]] | None) -> bool:
        """Published diagnostics that describe the content last sent (by version; by time when unversioned)."""
        if known is None:
            return False
        if known[1] is not None:
            current = self._documents.get(uri)
            return current is not None and known[1] == current[0]
        return known[0] >= self._synced_at.get(uri, 0.0)

    async def _fresh_published(self, uri: str, wait_s: float) -> tuple[float, int | None, list[dict]] | None:
        deadline = time.monotonic() + max(0.0, wait_s)
        while True:
            known = self._diagnostics.get(uri)
            if self._is_fresh(uri, known):
                return known
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            future = asyncio.get_running_loop().create_future()
            waiters = self._diag_waiters.setdefault(uri, [])
            waiters.append(future)
            try:
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(future, timeout=remaining)
            finally:
                if future in waiters:                    # timed out: no publish took it (it would pile up per call)
                    waiters.remove(future)
                if not waiters and self._diag_waiters.get(uri) is waiters:
                    self._diag_waiters.pop(uri, None)

    async def diagnostics(self, path: Path | str, wait_s: float = 3.0) -> list[Diagnostic]:
        """Diagnostics of the file (pull when the server supports it, else the latest published after the sync)."""
        path = Path(path).resolve()
        uri = self._uri(path)
        lines = await self.sync_file(path)
        raw: list[dict] = []
        if self.supports("diagnostic"):
            result = await self.request("textDocument/diagnostic", {"textDocument": {"uri": uri}},
                                        timeout=max(wait_s, 1.0) + self.request_timeout_s)
            raw = list((result or {}).get("items") or [])
        else:
            known = await self._fresh_published(uri, wait_s)
            if known is None:                     # never the diagnostics of an older version of the file
                raise LspTimeout(f"{self.name}: no diagnostics for the current content within {wait_s:.0f} s")
            raw = list(known[2])
        result = []
        cache: dict[Path, list[str] | None] = {path: lines}
        for item in raw[:MAX_RESULTS]:
            where = self._location(uri, item.get("range"), cache)
            code = item.get("code")
            result.append(Diagnostic(path, where.line, where.column, SEVERITIES.get(item.get("severity") or 1, "error"),
                                     str(item.get("message") or "").strip(), "" if code is None else str(code),
                                     str(item.get("source") or ""), where.end_line))
        return result
