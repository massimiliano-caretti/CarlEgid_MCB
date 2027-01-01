"""Transport of the language server client: idle shutdown and JSON-RPC messages over stdin / stdout."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import signal
import time
from typing import Any

from engine.coding.lsp.protocol import LspError, LspTimeout, encode_message, path_to_uri, read_message
from engine.coding.lsp import mentions


logger = logging.getLogger("engine.coding.lsp.client")

STDERR_LINES = 60
SHUTDOWN_TIMEOUT_S = 3.0
WRITE_TIMEOUT_S = 15.0                     # one message written to the server's stdin at most
MAX_RESULTS = 2000
STREAM_LIMIT = 16 * 1024 * 1024


class TransportMixin:
    """Idle shutdown, writing, reading and dispatching the JSON-RPC messages of LspClient (state set in its __init__)."""

    # ------------------------------------------------------------------ idle shutdown
    def touch(self) -> None:
        self.last_used = time.monotonic()
        if self.idle_shutdown_s > 0 and self._idle_handle is None and self.loop is not None and not self.loop.is_closed():
            self._idle_handle = self.loop.call_later(self.idle_shutdown_s, self._idle_check)

    def _cancel_idle(self) -> None:
        if self._idle_handle is not None:
            self._idle_handle.cancel()
            self._idle_handle = None

    def _idle_check(self) -> None:
        self._idle_handle = None
        if self.closing or self.process is None or self.process.returncode is not None:
            return
        idle = time.monotonic() - self.last_used
        if idle >= self.idle_shutdown_s and not self._pending:
            logger.info("Language server %s idle for %.0f s: stopping it", self.name, idle)
            self.exit_reason = "idle"
            self._shutdown_task = self.loop.create_task(self.shutdown())
        else:
            self._idle_handle = self.loop.call_later(max(self.idle_shutdown_s - idle, 1.0), self._idle_check)

    # ------------------------------------------------------------------ transport
    async def _send(self, payload: dict[str, Any]) -> None:
        process = self.process
        if process is None or process.stdin is None or process.returncode is not None:
            raise LspError(f"{self.name} is not running")
        data = encode_message(payload)
        from engine.coding.lsp import client as client_module          # WRITE_TIMEOUT_S read on the package (tests lower it)

        try:
            # a server that stops reading must not hang the caller (and the manager lock) forever
            await asyncio.wait_for(self._write(process, data), timeout=client_module.WRITE_TIMEOUT_S)
        except asyncio.TimeoutError:
            self.exit_reason = self.exit_reason or "the server stopped reading its input"
            self._signal(getattr(signal, "SIGKILL", signal.SIGTERM))       # a half-written message would corrupt the stream: stop the server
            raise LspTimeout(f"{self.name}: the server does not read its input (write timed out)") from None

    async def _write(self, process, data: bytes) -> None:
        async with self._write_lock:
            try:
                process.stdin.write(data)
                await process.stdin.drain()
            except (ConnectionError, RuntimeError, OSError) as exc:
                raise LspError(f"{self.name}: cannot write to the server ({exc})") from exc

    async def request(self, method: str, params: Any, timeout: float | None = None, *, touch: bool = True,
                      require_ready: bool = True) -> Any:
        if require_ready and not self.alive:
            raise LspError(f"{self.name} is not running" + (f" ({self.exit_reason})" if self.exit_reason else ""))
        if touch:
            self.touch()
        self._next_id += 1
        request_id = self._next_id
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        try:
            await self._send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
            return await asyncio.wait_for(future, timeout=timeout or self.request_timeout_s)
        except asyncio.TimeoutError:
            with contextlib.suppress(LspError):
                await self.notify("$/cancelRequest", {"id": request_id})
            raise LspTimeout(f"{self.name}: no answer to {method} within {timeout or self.request_timeout_s:.0f} s") from None
        finally:
            self._pending.pop(request_id, None)
            if touch:
                self.last_used = time.monotonic()

    async def notify(self, method: str, params: Any) -> None:
        await self._send({"jsonrpc": "2.0", "method": method, "params": params})

    async def _read_loop(self) -> None:
        reader = self.process.stdout
        try:
            while True:
                message = await read_message(reader)
                if message is None:
                    break
                await self._dispatch(message)
        except asyncio.CancelledError:
            raise
        except Exception as exc:                                  # garbage on stdout: the connection is lost
            self.exit_reason = f"protocol error: {exc}"
            logger.warning("Language server %s: %s", self.name, exc)
        finally:
            await self._on_stream_end()

    async def _on_stream_end(self) -> None:
        process = self.process
        if process is not None and process.returncode is None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(process.wait(), timeout=1.0)
        if not self.closing and not self.exit_reason:
            code = process.returncode if process is not None else None
            tail = self.stderr_tail(4)
            self.exit_reason = f"crashed (exit code {code})" + (f": {tail}" if tail else "")
            logger.warning("Language server %s exited unexpectedly: %s", self.name, self.exit_reason)
        self._cancel_idle()
        self._fail_pending(LspError(f"{self.name} exited: {self.exit_reason or 'stopped'}"))
        if self.on_exit is not None:
            with contextlib.suppress(Exception):
                self.on_exit(self)

    def _fail_pending(self, error: Exception) -> None:
        for future in list(self._pending.values()):
            if not future.done():
                future.set_exception(error)
        self._pending.clear()
        for waiters in self._diag_waiters.values():
            for future in waiters:
                if not future.done():
                    future.set_result(None)
        self._diag_waiters.clear()

    async def _drain_stderr(self) -> None:
        stream = self.process.stderr
        with contextlib.suppress(Exception):
            while True:
                line = await stream.readline()
                if not line:
                    break
                self._stderr.append(line.decode("utf-8", errors="replace").rstrip()[:400])

    async def _dispatch(self, message: dict[str, Any]) -> None:
        method = message.get("method")
        if method is None:                                       # answer to one of our requests
            future = self._pending.get(message.get("id"))
            if future is not None and not future.done():
                if "error" in message and message["error"] is not None:
                    error = message["error"] or {}
                    future.set_exception(LspError(f"{self.name}: {error.get('message', 'error')} (code {error.get('code')})"))
                else:
                    future.set_result(message.get("result"))
            return
        if "id" in message:                                      # request from the server
            try:
                result = self._answer_server_request(method, message.get("params"))
                reply = {"jsonrpc": "2.0", "id": message["id"], "result": result}
            except KeyError:
                reply = {"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32601, "message": f"unsupported: {method}"}}
            with contextlib.suppress(LspError):
                await self._send(reply)
            return
        if method == "textDocument/publishDiagnostics":
            params = message.get("params") or {}
            uri = str(params.get("uri") or "")
            self._diagnostics[uri] = (time.monotonic(), params.get("version"), list(params.get("diagnostics") or []))
            for future in self._diag_waiters.pop(uri, []):
                if not future.done():
                    future.set_result(None)

    def _answer_server_request(self, method: str, params: Any) -> Any:
        if method == "workspace/configuration":
            items = (params or {}).get("items") or []
            return [self._configuration(item.get("section")) for item in items]
        if method == "workspace/workspaceFolders":
            return [{"uri": path_to_uri(self.root), "name": self.root.name}]
        if method in ("client/registerCapability", "client/unregisterCapability"):
            mentions.registered(self._registered, method, params)
            return None
        if method in ("window/workDoneProgress/create",
                      "window/showMessageRequest", "window/showDocument", "workspace/codeLens/refresh",
                      "workspace/semanticTokens/refresh", "workspace/inlayHint/refresh", "workspace/diagnostic/refresh",
                      "workspace/inlineValue/refresh"):
            return None
        if method == "workspace/applyEdit":
            return {"applied": False, "failureReason": "CarlEgid applies edits itself (refactor tool)"}
        raise KeyError(method)

    def _configuration(self, section: str | None) -> Any:
        value: Any = self.spec.settings or {}
        if not section:
            return value or None
        for part in section.split("."):
            if not isinstance(value, dict) or part not in value:
                return None
            value = value[part]
        return value
