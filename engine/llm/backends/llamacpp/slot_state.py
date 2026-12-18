"""
The prompt cache of the llama-server crosses a restart (part of LlamaCppBackend, llamacpp.save_slot_on_restart).

When a turn outgrows the server's context the server must restart larger, and the KV cache of its slot goes with it:
the next step reads the whole prompt again (17-35k tokens at about 250 tokens/s cold, measured live). llama-server can
write a slot's cache to a file and read it back (POST /slots/<id>?action=save | restore, files under --slot-save-path,
which CarlEgid passes when the build lists the option: data/llamacpp_slots). Before the stop the slot is saved; after
the start it is restored into the new server of the same model: the prompt prefix is in the cache again and the step
costs only its new tokens. The file is removed after the restore (about 50 KB per token for a 30B MoE at q8_0: 1 GB
for 24k tokens; a few seconds on disk against a minute of re-read). A build that does not list --slot-save-path, an
error or a non-200 answer: nothing is saved or restored and the restart proceeds as before (debug log). One slot is
served (llamacpp.parallel 1): slot 0. A temporary chat's turn never saves its slot: the file would hold its prompt
outside its folder (written by the server's own process), so its restart reads the prompt again.
"""

from __future__ import annotations

import re
import time
from pathlib import Path

import httpx

from engine.llm.backends.llamacpp.common import logger

SLOT_ID = 0
SLOT_DIR = "llamacpp_slots"


class SlotStateMixin:
    """Needs _settings, _data_dir, _server, binary(), features(), _stop_server() and _start_server() of the backend."""

    async def _restart_with_slot(self, model: str, requested_context: int, need: int) -> str:
        """The same model restarts for a larger context (_ensure_server): its slot's cache crosses the restart."""
        saved = await self.save_slot(self._server)
        await self._stop_server()
        try:
            base_url = await self._start_server(model, requested_context, need)
        except BaseException:
            self._discard_slot(saved)
            raise
        await self.restore_slot(self._server, saved)
        return base_url

    async def _slots_supported(self) -> bool:
        if not bool(getattr(self._settings, "save_slot_on_restart", True)):
            return False
        binary = self.binary()
        return bool(binary) and (await self.features(binary)).has("--slot-save-path")

    async def save_slot(self, server) -> str | None:
        """Saves the server's slot before it stops: the file name to restore from, None when nothing was saved."""
        if server is None or not await self._slots_supported():
            return None
        from engine.core.temporary_scope import keeps_nothing
        if keeps_nothing():                         # a temporary chat: its prompt is never written to disk
            return None
        filename = f"turn-{re.sub(r'[^A-Za-z0-9_.-]+', '_', server.model)}-{int(time.time() * 1000)}.bin"
        started = time.monotonic()
        result = await self._slot_action(server, "save", filename)
        if result is None:
            return None
        logger.info("llama-server slot of %s saved before the restart (%s tokens, %.1f s)", server.model,
                    result.get("n_saved", "?"), time.monotonic() - started)
        self._slot_measured("save", result.get("n_saved"), time.monotonic() - started, filename)
        return filename

    async def restore_slot(self, server, filename: str | None) -> bool:
        """Restores a saved slot into the new server and removes the file. True when the cache is back."""
        if not filename:
            return False
        try:
            if server is None:
                return False
            started = time.monotonic()
            result = await self._slot_action(server, "restore", filename)
            if result is not None:
                logger.info("llama-server slot of %s restored after the restart (%s tokens, %.1f s): the prompt is not "
                            "read again", server.model, result.get("n_restored", "?"), time.monotonic() - started)
                self._slot_measured("restore", result.get("n_restored"), time.monotonic() - started, "")
            return result is not None
        finally:
            self._discard_slot(filename)

    def _slot_measured(self, action: str, tokens, seconds: float, filename: str) -> None:
        """RT-7 (engines.slot_across_swaps): every save and restore teaches the keeper its speeds and file size."""
        keeper = getattr(self, "slot_keeper", None)
        if keeper is None:
            return
        try:
            size = (Path(self._data_dir) / SLOT_DIR / filename).stat().st_size if filename else 0
        except OSError:
            size = 0
        keeper.rates.measured(action, tokens, seconds, size)

    def _discard_slot(self, filename: str | None) -> None:
        """Removes a slot file CarlEgid wrote moments ago (never anything else in the folder)."""
        if not filename:
            return
        try:
            (Path(self._data_dir) / SLOT_DIR / filename).unlink(missing_ok=True)
        except OSError as exc:
            logger.debug("Slot file %s not removed: %s", filename, exc)

    async def _slot_action(self, server, action: str, filename: str) -> dict | None:
        """POST /slots/0?action=...: the server's answer, None when the build refuses or the request fails."""
        timeout = httpx.Timeout(float(getattr(self._settings, "startup_timeout_s", 300) or 300), connect=10)
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.post(f"{server.base_url}/slots/{SLOT_ID}", params={"action": action},
                                             json={"filename": filename})
            if response.status_code != 200:
                logger.debug("llama-server slot %s refused (%d): %s", action, response.status_code, response.text[:200])
                return None
            return response.json() if response.content else {}
        except (httpx.HTTPError, ValueError) as exc:
            logger.debug("llama-server slot %s failed: %s", action, exc)
            return None
