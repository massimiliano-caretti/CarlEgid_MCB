"""
Signal adapter of the remote channels (opt-in, only when signal-cli is installed).

Setup (by the user: CarlEgid never installs anything)
  Install signal-cli (https://github.com/AsamK/signal-cli, needs Java 25+; CN-8 2026-10-29: its README
  "at least Java Runtime Environment (JRE) 25"; packages exist for most systems),
  then register a number for CarlEgid (`signal-cli -a +NUMBER register`, then `verify CODE`) or link it as a
  device of another account (`signal-cli link -n CarlEgid`, scan the QR code). Write that number in
  Settings > Integrations, then send the one-time pairing code to it from YOUR Signal account.
  Only that account, in the one-to-one chat, is answered; groups are ignored.

How it works
  CarlEgid runs `signal-cli -a ACCOUNT -o json receive --timeout N` in a loop (a local process: signal-cli itself
  connects OUT to the Signal servers; nothing listens) and `signal-cli -a ACCOUNT send` for the answers, with
  the text on stdin (`--message-from-stdin`) and `--attachment` for images and files. Do not run a signal-cli daemon on the same account at the same time.
  Keys and messages stay in signal-cli's own data folder.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from engine.core.i18n import msg
from engine.integrations.channels.base import ChannelAdapter, ChannelApiError, Inbound, InboundFile, PeerState
from engine.integrations.channels.cards import OutgoingFile
from engine.core.service_views import Channels
from engine.core.platform import spawn

if TYPE_CHECKING:
    from engine.agents.chat.runner import ChatRunner

logger = logging.getLogger(__name__)

PHONE = re.compile(r"^\+[1-9]\d{6,15}$")
UUID = re.compile(r"^[0-9a-fA-F-]{36}$")
MESSAGE_LIMIT = 6000
MAX_FILE_BYTES = 50 * 1024 * 1024
RECEIVE_TIMEOUT_S = 30
INSTALL_URL = "https://github.com/AsamK/signal-cli"


def default_attachments_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "signal-cli" / "attachments"


class SignalCli:
    """signal-cli as a local process (the account's keys stay in signal-cli's data folder)."""

    def __init__(self, binary: str, account: str, attachments_dir: Path | None = None):
        self.binary = binary
        self.account = account
        self.attachments_dir = attachments_dir or default_attachments_dir()

    async def run(self, arguments: list[str], timeout_s: float, stdin: str | None = None) -> tuple[int, str, str]:
        source = asyncio.subprocess.DEVNULL if stdin is None else asyncio.subprocess.PIPE
        try:
            process = await spawn.start(self.binary, *arguments, stdin=source,
                                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        except OSError as exc:
            raise ChannelApiError(f"signal-cli not started: {exc}") from None
        try:
            data = None if stdin is None else stdin.encode("utf-8")
            out, err = await asyncio.wait_for(process.communicate(data), timeout_s)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            raise ChannelApiError("signal-cli did not answer in time") from None
        except asyncio.CancelledError:
            process.kill()
            raise
        return process.returncode or 0, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")

    async def version(self) -> str:
        code, out, _ = await self.run(["--version"], 30)
        return out.strip() if code == 0 else ""

    async def receive(self, timeout_s: int) -> list[dict]:
        code, out, err = await self.run(["-a", self.account, "-o", "json", "receive", "--timeout", str(timeout_s)],
                                        timeout_s + 60)
        if code != 0:
            fatal = "not registered" in err.lower() or "user is not registered" in err.lower()
            raise ChannelApiError((err.strip().splitlines() or [f"signal-cli exit code {code}"])[-1][:300], fatal=fatal)
        envelopes = []
        for line in out.splitlines():
            line = line.strip()
            if line.startswith("{"):
                try:
                    envelopes.append(json.loads(line))
                except ValueError:
                    continue
        return envelopes

    async def send(self, recipient: str, text: str, attachments: list[Path] | None = None) -> None:
        # The text on stdin: never parsed as an option, nor readable by other users in the process list; the
        # recipient before --attachment, which takes every value after it, all paths in one option (review 2026-10-29)
        arguments = ["-a", self.account, "send", recipient, "--message-from-stdin"]
        if attachments:
            arguments += ["--attachment", *(str(path) for path in attachments)]
        code, _, err = await self.run(arguments, 120, stdin=text)
        if code != 0:
            raise ChannelApiError((err.strip().splitlines() or [f"signal-cli exit code {code}"])[-1][:300])

    def attachment_path(self, attachment: dict) -> Path | None:
        """Where signal-cli stored a received attachment (only inside its attachments folder)."""
        stored = attachment.get("storedFilename") or attachment.get("id")
        if not stored:
            return None
        path = Path(str(stored))
        path = path if path.is_absolute() else self.attachments_dir / path
        try:
            path.resolve().relative_to(self.attachments_dir.resolve())
        except ValueError:
            return None
        return path


class SignalChannel(ChannelAdapter):
    name = "signal"
    label = "Signal"
    message_limit = MESSAGE_LIMIT
    supports_files = True
    max_file_bytes = MAX_FILE_BYTES

    def __init__(self, services: Channels, runner: "ChatRunner | None" = None,
                 cli_factory: Callable[[str, str], SignalCli] | None = None, which: Callable[[str], str | None] = shutil.which,
                 clock: Callable[[], float] = time.time):
        super().__init__(services, runner, clock)
        self._cli_factory = cli_factory or (lambda binary, account: SignalCli(binary, account))
        self._which = which
        self._cli: SignalCli | None = None

    def binary(self) -> str | None:
        configured = str(self.config.get("cli_path") or "").strip()
        if configured:
            return configured if Path(configured).expanduser().is_file() else None
        return self._which("signal-cli")

    def account(self, state: PeerState | None = None) -> str:
        state = state or self.load_state()
        return str(state.options.get("account") or "")

    def availability(self) -> tuple[bool, str]:
        return (True, "") if self.binary() else (False, "signal_cli_missing")

    def configured(self) -> bool:
        return bool(self.account())

    def setup_info(self, state: PeerState) -> dict[str, Any]:
        return {"account_name": self.account(state), "options": {"account": self.account(state)},
                "cli_path": self.binary() or "", "install_url": INSTALL_URL}

    async def configure(self, secret: str | None, options: dict[str, Any]) -> dict:
        account = str(options.get("account") or "").strip().replace(" ", "")
        if not PHONE.match(account):
            raise ValueError(msg("Write the Signal number of CarlEgid in international format, e.g. +391234567890"))
        binary = self.binary()
        if not binary:
            raise ValueError(msg("signal-cli is not installed: see {url}", url=INSTALL_URL))
        await self.stop()
        state = self.load_state()
        self.clear_peer(state)
        state.options = {**state.options, "account": account}
        state.paired_at, state.enabled, state.last_error = "", False, ""
        self.save_state(state)
        return self.status()

    async def forget(self) -> None:
        await self.unpair()
        state = self.load_state()
        state.options = {}
        self.save_state(state)

    async def open(self) -> None:
        self._cli = self._cli_factory(self.binary() or "signal-cli", self.account())

    async def close(self) -> None:
        self._cli = None

    async def fetch(self, state: PeerState) -> list:
        return await self._cli.receive(int(self.config.get("receive_timeout_s", RECEIVE_TIMEOUT_S)))

    async def process_update(self, update: dict) -> None:
        envelope = update.get("envelope") or update
        data = envelope.get("dataMessage") or {}
        if not data:
            return                                       # receipts, typing, sync messages...
        sender = str(envelope.get("sourceNumber") or envelope.get("source") or envelope.get("sourceUuid") or "")
        if not (PHONE.match(sender) or UUID.match(sender)):
            return
        files = []
        for attachment in data.get("attachments") or []:
            path = self._cli.attachment_path(attachment) if self._cli else None
            if path is not None:
                files.append(InboundFile(str(attachment.get("filename") or path.name),
                                         str(attachment.get("contentType") or "application/octet-stream"),
                                         self._reader(path), int(attachment.get("size") or 0)))
        inbound = Inbound(sender_id=sender, address=sender, text=str(data.get("message") or ""),
                          sender_name=str(envelope.get("sourceName") or ""),
                          direct=not (data.get("groupInfo") or data.get("groupV2")), files=files, raw=envelope)
        await self.accept(inbound)

    def _reader(self, path: Path):
        async def fetch() -> bytes:
            try:
                if path.stat().st_size > self.max_file_bytes:
                    raise ChannelApiError("file too large")
                return await asyncio.to_thread(path.read_bytes)
            except OSError as exc:
                raise ChannelApiError(f"attachment not readable: {exc}") from None
        return fetch

    async def send_text(self, address: Any, text: str) -> None:
        await self._cli.send(str(address), text)

    async def send_file(self, address: Any, file: OutgoingFile, caption: str = "") -> None:
        # signal-cli takes paths: the chat file is sent from a private temporary copy with its display name
        with tempfile.TemporaryDirectory(prefix="carlegid-signal-") as folder:
            copy = Path(folder) / Path(file.name).name
            shutil.copyfile(file.path, copy)
            await self._cli.send(str(address), caption or file.name, [copy])
