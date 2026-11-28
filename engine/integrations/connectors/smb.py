"""
The NAS / SMB connector (CN-3) through smbprotocol's high-level smbclient API
(https://github.com/jborean93/smbprotocol), imported only when called.

    settings  integrations.connectors.services.smb:
                url: smb://nas.lan             (or nas.lan / nas.lan:445)
                account: max                   (the NAS user; DOMAIN\\user for a domain)
                options: {share: documents}    (the share; options.encrypt: true asks for SMB 3 encryption)
    secret    CARLEGID_CONNECTOR_SMB or data/secrets/connector_smb: the password

Rules:
  - paths are inside the configured share: "/" or "\\" separated, never a ".." segment, no ":" (alternate data
    streams), no wildcard or other character Windows forbids in a name; "" or "." is the share's root;
  - reads: list a folder, stat a path, read a file (at most 2 MB: text, or base64 when binary);
  - writes (upload, mkdir, remove) only with `writes: true`, each confirmed in a dialog (tool.py); an upload never
    replaces a file unless asked (`overwrite`), remove deletes one file or one EMPTY folder;
  - one session per call in a private connection cache, closed after it (nothing held between calls), within the
    connector's timeout_s. smbclient is synchronous: the call runs in a worker thread.
"""

from __future__ import annotations

import asyncio
import errno
import re
import stat as stat_module
from datetime import datetime
from typing import Any

from engine.integrations.connectors.config import Credential, ServiceConfig
from engine.integrations.connectors.drivers import load
from engine.integrations.connectors.remote import (
    MAX_FILE_BYTES, check_address, content_of, endpoint, remote_path, scrub, upload_bytes,
)
from engine.integrations.connectors.spec import ConnectorError, ConnectorSpec, Operation

SHARE_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.$ -]{0,79}$")
FORBIDDEN = re.compile(r'[:*?"<>|]')
DIRECTORY = 0x10                                         # FILE_ATTRIBUTE_DIRECTORY
MAX_ENTRIES = 1000


def share_of(config: ServiceConfig) -> str:
    share = str(config.options.get("share") or "").strip()
    if not SHARE_NAME.match(share):
        raise ConnectorError("SMB: options.share must be a share name (letters, digits, - _ . $ and spaces)",
                             kind="invalid_input")
    return share


def share_path(value: Any, default: str = "") -> str:
    """The path inside the share, "\\"-separated without a leading one ("" = the share's root)."""
    text = remote_path(value, default=default or "")
    if FORBIDDEN.search(text):
        raise ConnectorError(f"SMB: path: the characters : * ? \" < > | are not allowed ({text[:60]!r})",
                             kind="invalid_input")
    parts = [part for part in re.split(r"[\\/]+", text) if part not in ("", ".")]
    return "\\".join(parts)


def iso(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value).astimezone().isoformat()
    return value


class SmbRunner:
    def __init__(self, spec: ConnectorSpec, config: ServiceConfig, credential: Credential):
        self.spec = spec
        self.config = config
        self.credential = credential

    async def call(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        smbclient = load("smbclient")
        _, host, port = endpoint(self.config.url, "SMB", ("smb",), 445)
        share = share_of(self.config)
        default = "." if operation.name == "list" else ""
        relative = share_path(arguments.get("path"), default=default)
        if not relative and operation.name != "list" and operation.name != "stat":
            raise ConnectorError("SMB: this operation needs a path inside the share", kind="invalid_input")
        await check_address(host, port, "SMB")
        secret = self.credential.raw()
        unc = f"\\\\{host}\\{share}" + (f"\\{relative}" if relative else "")
        try:
            return await asyncio.wait_for(asyncio.to_thread(self._call, smbclient, host, port, unc, relative,
                                                            operation.name, arguments, secret),
                                          self.config.timeout_s)
        except asyncio.TimeoutError:
            raise ConnectorError(f"SMB: no answer within {self.config.timeout_s:.0f} s") from None
        except ConnectorError:
            raise
        except Exception as exc:                          # SMBResponseException, OSError, a refused log-in...
            raise ConnectorError(f"SMB {operation.name}: {type(exc).__name__}: "
                                 f"{scrub(str(exc), secret)[:300]}") from None

    def _call(self, smbclient: Any, host: str, port: int, unc: str, relative: str, name: str,
              arguments: dict[str, Any], secret: str) -> Any:
        cache: dict = {}
        encrypt = True if self.config.options.get("encrypt") is True else None
        try:
            smbclient.register_session(host, username=self.config.account or None, password=secret or None,
                                       port=port, encrypt=encrypt, connection_timeout=int(self.config.timeout_s),
                                       connection_cache=cache)
            return self._operation(smbclient, unc, relative or ".", name, arguments, cache)
        finally:
            try:
                smbclient.reset_connection_cache(fail_on_error=False, connection_cache=cache)
            except Exception:                             # closing never hides the call's own answer or error
                pass

    def _operation(self, smbclient: Any, unc: str, shown: str, name: str, arguments: dict[str, Any],
                   cache: dict) -> Any:
        if name == "list":
            limit = min(max(int(arguments.get("limit") or 200), 1), MAX_ENTRIES)
            entries = []
            truncated = False
            for entry in smbclient.scandir(unc, connection_cache=cache):
                if len(entries) >= limit:
                    truncated = True
                    break
                info = entry.smb_info
                entries.append({"name": entry.name, "type": "dir" if info.file_attributes & DIRECTORY else "file",
                                "size": info.end_of_file, "modified": iso(info.last_write_time)})
            entries.sort(key=lambda item: item["name"])
            return {"path": shown, "entries": entries, "truncated": truncated}
        if name == "stat":
            return {"path": shown, **self._stat(smbclient.stat(unc, connection_cache=cache))}
        if name == "read":
            info = smbclient.stat(unc, connection_cache=cache)
            if stat_module.S_ISDIR(info.st_mode):
                raise ConnectorError(f"SMB: {shown} is a folder (list it instead)", kind="invalid_input")
            cap = min(max(int(arguments.get("max_bytes") or MAX_FILE_BYTES), 1), MAX_FILE_BYTES)
            with smbclient.open_file(unc, mode="rb", connection_cache=cache) as handle:
                raw = handle.read(cap)
            return {"path": shown, **content_of(raw, cap, size=max(info.st_size or 0, len(raw)))}
        if name == "upload":
            data = upload_bytes(arguments, "SMB")
            mode = "wb" if arguments.get("overwrite") else "xb"         # "xb": refused when the file exists
            try:
                with smbclient.open_file(unc, mode=mode, connection_cache=cache) as handle:
                    handle.write(data)
            except OSError as exc:                        # smbprotocol's SMBOSError carries errno EEXIST
                if exc.errno != errno.EEXIST:
                    raise
                raise ConnectorError(f"SMB: {shown} exists (overwrite: true replaces it)",
                                     kind="invalid_input") from None
            return {"ok": True, "path": shown, "bytes": len(data)}
        if name == "mkdir":
            smbclient.mkdir(unc, connection_cache=cache)
            return {"ok": True, "path": shown}
        if name == "remove":
            info = smbclient.stat(unc, follow_symlinks=False, connection_cache=cache)
            folder = stat_module.S_ISDIR(info.st_mode)
            (smbclient.rmdir if folder else smbclient.remove)(unc, connection_cache=cache)
            return {"ok": True, "path": shown, "removed": "dir" if folder else "file"}
        raise ConnectorError(f"SMB: unknown operation {name}", kind="invalid_input")

    @staticmethod
    def _stat(info: Any) -> dict[str, Any]:
        mode = getattr(info, "st_mode", 0) or 0
        return {"type": "dir" if stat_module.S_ISDIR(mode) else "file", "size": getattr(info, "st_size", None),
                "modified": iso(getattr(info, "st_mtime", None)), "created": iso(getattr(info, "st_ctime", None))}
