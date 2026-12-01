"""
Printers on the local network: OctoPrint, Moonraker (Klipper) and PrusaLink, through their HTTP APIs (httpx).

  status()    state, temperatures, job file and progress, time left: read only
  control()   start / pause / resume / cancel the job, or upload a G-code and print it. The CALLER (the
              fab_machine_control tool) asks the user's explicit confirmation for EVERY call, in a turn where a person
              is at the window; nothing here runs on its own (no automation, no retry of a start).
  snapshot()  one JPEG from the machine's camera (the snapshot URL declared, Moonraker's webcam list, or OctoPrint's
              default), for the failure check with the local vision model

Addresses: a URL on this computer or the home network (private / loopback / link-local IP, a single-label name or
.local / .lan / .home) is the "fabrication_lan" service, declared but not asked (it stays at home); any other
address is "fabrication_remote", used only after the user's OK (engine/domains/framework/online.py).
API keys: CarlEgid's secrets folder (data/secrets/fabrication_<machine>.key, mode 600) or the environment variable
CARLEGID_FAB_<MACHINE>_KEY; never in settings.yaml, a prompt or a log. PrusaLink's /api/v1 answers HTTP Digest, not an
API key: its secret is the password of Settings > Network > PrusaLink (user "maker"), or "user:password".
Old PrusaLink (MK3 firmware without /api/v1, or one that offers no digest login): only with the opt-in
fabrication.prusalink_api_key_fallback (off by default, CN-8 owner decision 2026-12-01) the secret is then sent as
X-Api-Key to the legacy OctoPrint-style API (Prusa-Link-Web spec/openapi-legacy.yaml, ApiKeyAuth). The fallback
happens only when /api/v1/status answers 404 or a 401 that offers no digest login: a refused digest password (a 401
with a Digest challenge) never makes the password travel in a header, and a "user:password" secret never falls back.

Bambu printers (LAN mode, MQTT over TLS) and GRBL / LinuxCNC controllers are not driven from here: Bambu needs the
paho-mqtt library, a CNC job is streamed by a G-code sender (UGS, CNCjs, Candle, the LinuxCNC GUI) where the
operator stands at the machine with the e-stop at hand.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

from engine.domains.framework.spec import OnlineService
from engine.domains.engineering.fabrication import FabricationError
from engine.formats.common.budget import check_size

LAN_SERVICE = OnlineService(
    "fabrication_lan", "Your printers / CNC on the local network",
    "status and control of your machines (OctoPrint, Moonraker / Klipper, PrusaLink)", consent=False,
    note="on your home network: nothing leaves it")
REMOTE_SERVICE = OnlineService(
    "fabrication_remote", "A printer through an address outside your home network",
    "status and control of a machine reached over the Internet", consent=True,
    note="the address is outside your home network: commands and files travel over the Internet")
SUPPORTED = ("octoprint", "moonraker", "klipper", "prusalink")
ACTIONS = ("start", "pause", "resume", "cancel", "print_file")
MAX_UPLOAD_BYTES = 512 * 1024 * 1024
MAX_SNAPSHOT_BYTES = 12 * 1024 * 1024


@dataclass
class Connection:
    name: str
    controller: str
    url: str
    key: str = ""
    camera_url: str = ""

    @property
    def local(self) -> bool:
        from engine.domains.everyday.homeassistant.config import is_local_url

        return is_local_url(self.url)

    @property
    def flavour(self) -> str:
        return "moonraker" if self.controller in ("moonraker", "klipper") else self.controller


def key_store(data_dir: str | Path, machine_name: str):
    from engine.integrations.channels.base import SecretStore

    slug = re.sub(r"[^a-z0-9]+", "_", machine_name.lower()).strip("_") or "machine"
    return SecretStore(Path(data_dir) / "secrets", f"fabrication_{slug}.key", f"CARLEGID_FAB_{slug.upper()}_KEY")


def normalize_url(url: str) -> str:
    text = str(url or "").strip().rstrip("/")
    if text and "://" not in text:
        text = "http://" + text
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise FabricationError("the machine address must be http(s)://host[:port]")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise FabricationError("the machine address must not hold a user name, a password, a query or a fragment")
    return text


def connection_for(machine: dict, data_dir: str | Path) -> Connection:
    controller = str(machine.get("controller") or "").lower()
    if controller not in SUPPORTED:
        raise FabricationError(
            f"'{machine.get('name')}' uses controller '{controller or 'not declared'}': network control works with "
            f"{', '.join(SUPPORTED)}. Bambu (LAN mode) needs paho-mqtt; a CNC job is run from a G-code sender.")
    if not machine.get("address"):
        raise FabricationError(f"no network address declared for '{machine.get('name')}' (fab_workshop "
                               "action=set_machine address=http://...)")
    return Connection(str(machine["name"]), controller, normalize_url(machine["address"]),
                      key_store(data_dir, str(machine["name"])).token(), str(machine.get("camera_url") or ""))


class Client:
    """One short session with a machine (async context manager)."""

    def __init__(self, connection: Connection, timeout: float = 10.0, transport: Any = None,
                 api_key_fallback: bool = False):
        self.connection = connection
        self._timeout = timeout
        self._transport = transport
        self._http = None
        self._api_key_fallback = api_key_fallback    # fabrication.prusalink_api_key_fallback (off by default)
        self._legacy: bool | None = None             # PrusaLink only: None = not probed yet
        self._probed: dict | None = None             # the /api/v1/status answer of the probe, used once

    def _open_http(self, headers: dict, auth: Any = None) -> None:
        from engine.core.platform.http_client import make_client

        kwargs = {"transport": self._transport} if self._transport is not None else {}
        if auth is not None:
            kwargs["auth"] = auth
        self._http = make_client("local" if self.connection.local else "online", base_url=self.connection.url,
                                 timeout=self._timeout, headers=headers, follow_redirects=False,
                                 trust_env=not self.connection.local, **kwargs)

    async def __aenter__(self) -> "Client":
        headers = {"X-Api-Key": self.connection.key} if self.connection.key else {}
        auth = None
        if self.connection.flavour == "prusalink" and self.connection.key:
            # The /api/v1 endpoints used here are secured by HTTP Digest only (user "maker" by default); X-API-Key
            # belongs to the legacy OctoPrint-style API (CN-8 2026-10-29: https://github.com/prusa3d/Prusa-Link-Web
            # spec/openapi.yaml "security: digestAuth", spec/openapi-legacy.yaml ApiKeyAuth). The password never
            # travels in a header: digest sends only its hash.
            import httpx

            user, colon, password = self.connection.key.partition(":")     # a user name holds no colon (RFC 7616)
            if not colon:
                user, password = "maker", self.connection.key
            headers, auth = {}, httpx.DigestAuth(user, password)
        self._open_http(headers, auth)
        return self

    @property
    def legacy(self) -> bool:
        """This session talks to an old PrusaLink's legacy API with X-Api-Key (the opt-in fallback)."""
        return bool(self._legacy)

    async def _flavour(self) -> str:
        """The API dialect of this session: an old PrusaLink on the fallback speaks the OctoPrint-style legacy API."""
        if self.connection.flavour == "prusalink" and self._legacy is None:
            await self._probe_prusalink()
        return "octoprint" if self._legacy else self.connection.flavour

    async def _probe_prusalink(self) -> None:
        import httpx

        self._legacy = False
        key = self.connection.key
        if not (self._api_key_fallback and key) or ":" in key:     # off, no secret, or a "user:password" login
            return
        try:
            response = await self._http.request("GET", "/api/v1/status")
        except httpx.HTTPError as exc:
            raise FabricationError(f"{self.connection.name} did not answer ({type(exc).__name__}): is it on and "
                                   f"reachable at {self.connection.url}?") from exc
        offers_digest = "digest" in response.headers.get("www-authenticate", "").lower()
        if response.status_code == 404 or (response.status_code in (401, 403) and not offers_digest):
            await self._http.aclose()                             # old firmware: the legacy API with its API key
            self._open_http({"X-Api-Key": key})
            self._legacy = True
        elif response.status_code == 200 and "json" in response.headers.get("content-type", ""):
            self._probed = response.json()

    async def __aexit__(self, *exc) -> None:
        if self._http is not None:
            await self._http.aclose()

    async def _call(self, method: str, path: str, strip_key: bool = False, **kwargs) -> Any:
        import httpx

        try:
            if strip_key:                               # another host: the printer's API key is not sent to it
                request = self._http.build_request(method, path, **kwargs)
                request.headers.pop("X-Api-Key", None)
                response = await self._http.send(request, auth=None)      # nor PrusaLink's digest login
            else:
                response = await self._http.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise FabricationError(f"{self.connection.name} did not answer ({type(exc).__name__}): is it on and "
                                   f"reachable at {self.connection.url}?") from exc
        if response.status_code in (401, 403):
            raise FabricationError(f"{self.connection.name} refused the API key: save the key with the secrets "
                                   "file named by fab_workshop action=machine_key (never in the chat)")
        if response.status_code == 409:
            raise FabricationError(f"{self.connection.name} refused the command in its current state (409): "
                                   f"{response.text[:300]}")
        if response.status_code >= 400:
            raise FabricationError(f"{self.connection.name} answered HTTP {response.status_code}: "
                                   f"{response.text[:300]}")
        if "json" in response.headers.get("content-type", ""):
            return response.json()
        return response

    # ------------------------------------------------------------------ status

    async def status(self) -> dict:
        flavour = await self._flavour()
        if flavour == "octoprint":
            printer = await self._call("GET", "/api/printer")
            job = await self._call("GET", "/api/job")
            temps = {k: {"actual": v.get("actual"), "target": v.get("target")}
                     for k, v in (printer.get("temperature") or {}).items() if isinstance(v, dict)}
            progress = job.get("progress") or {}
            return {"state": (printer.get("state") or {}).get("text") or job.get("state"), "temperatures": temps,
                    "file": ((job.get("job") or {}).get("file") or {}).get("name"),
                    "progress_pct": _round(progress.get("completion")),
                    "time_left_s": progress.get("printTimeLeft"), "elapsed_s": progress.get("printTime")}
        if flavour == "moonraker":
            data = await self._call("GET", "/printer/objects/query",
                                    params={"print_stats": "", "extruder": "", "heater_bed": "", "virtual_sdcard": "",
                                            "display_status": ""})
            status = (data.get("result") or {}).get("status") or {}
            stats = status.get("print_stats") or {}
            progress = (status.get("virtual_sdcard") or {}).get("progress")
            temps = {name: {"actual": (status.get(name) or {}).get("temperature"),
                            "target": (status.get(name) or {}).get("target")} for name in ("extruder", "heater_bed")}
            elapsed = stats.get("print_duration")
            left = None
            if progress and elapsed and progress > 0.01:
                left = round(elapsed / progress - elapsed)
            return {"state": stats.get("state"), "temperatures": temps, "file": stats.get("filename"),
                    "progress_pct": _round(progress * 100 if progress is not None else None), "elapsed_s": elapsed,
                    "time_left_s": left, "filament_used_mm": stats.get("filament_used"),
                    "message": (status.get("display_status") or {}).get("message")}
        data, self._probed = self._probed or await self._call("GET", "/api/v1/status"), None
        printer, job = data.get("printer") or {}, data.get("job") or {}
        return {"state": printer.get("state"),
                "temperatures": {"nozzle": {"actual": printer.get("temp_nozzle"), "target": printer.get("target_nozzle")},
                                 "bed": {"actual": printer.get("temp_bed"), "target": printer.get("target_bed")}},
                "job_id": job.get("id"), "progress_pct": _round(job.get("progress")),
                "time_left_s": job.get("time_remaining"), "elapsed_s": job.get("time_printing")}

    # ------------------------------------------------------------------ control

    async def control(self, action: str, file: Path | None = None) -> dict:
        if action not in ACTIONS:
            raise FabricationError(f"action must be one of {', '.join(ACTIONS)}")
        flavour = await self._flavour()
        if action == "print_file":
            if file is None or not file.is_file():
                raise FabricationError("print_file needs an existing G-code file")
            check_size(file, MAX_UPLOAD_BYTES, FabricationError, "the file is too large to upload")
            return await self._print_file(file)
        if flavour == "octoprint":
            body = {"start": {"command": "start"}, "cancel": {"command": "cancel"},
                    "pause": {"command": "pause", "action": "pause"},
                    "resume": {"command": "pause", "action": "resume"}}[action]
            await self._call("POST", "/api/job", json=body)
        elif flavour == "moonraker":
            if action == "start":
                current = await self.status()
                if not current.get("file"):
                    raise FabricationError("no file loaded on the printer: use print_file with a G-code")
                await self._call("POST", "/printer/print/start", params={"filename": current["file"]})
            else:
                await self._call("POST", f"/printer/print/{action}")
        else:
            current = await self.status()
            job_id = current.get("job_id")
            if action == "start" or job_id is None:
                raise FabricationError("PrusaLink starts a job by uploading it: use print_file with a G-code"
                                       if action == "start" else "no job is running on the printer")
            if action == "cancel":
                await self._call("DELETE", f"/api/v1/job/{job_id}")
            else:
                await self._call("PUT", f"/api/v1/job/{job_id}/{action}")
        return {"machine": self.connection.name, "action": action, "sent": True}

    async def _print_file(self, file: Path) -> dict:
        flavour = await self._flavour()
        data = file.read_bytes()
        if self.legacy:          # old PrusaLink: the legacy upload has no "print" field, the file is then started
            await self._call("POST", "/api/files/local", files={"file": (file.name, data, "application/octet-stream")},
                             data={"path": "", "select": "true"})
            await self._call("POST", f"/api/files/local/{quote(file.name)}", json={"command": "select", "print": True})
        elif flavour == "octoprint":
            await self._call("POST", "/api/files/local", files={"file": (file.name, data, "application/octet-stream")},
                             data={"select": "true", "print": "true"})
        elif flavour == "moonraker":
            await self._call("POST", "/server/files/upload", files={"file": (file.name, data, "application/octet-stream")},
                             data={"print": "true"})
        else:
            await self._call("PUT", f"/api/v1/files/usb/{quote(file.name)}", content=data,
                             headers={"Print-After-Upload": "?1", "Overwrite": "?0",
                                      "Content-Type": "application/octet-stream"})
        return {"machine": self.connection.name, "action": "print_file", "file": file.name, "sent": True}

    # ------------------------------------------------------------------ camera

    async def snapshot(self) -> bytes:
        url = self.connection.camera_url
        if not url and self.connection.flavour == "moonraker":
            listing = await self._call("GET", "/server/webcams/list")
            cams = (listing.get("result") or {}).get("webcams") or []
            url = next((c.get("snapshot_url") for c in cams if c.get("snapshot_url")), "")
        if not url and self.connection.flavour == "octoprint":
            url = "/webcam/?action=snapshot"
        if not url:
            raise FabricationError("no camera snapshot address: declare camera_url for this machine")
        if url.startswith("http"):
            from engine.domains.everyday.homeassistant.config import is_local_url

            if not is_local_url(url):
                raise FabricationError("the camera address is outside the home network: not read")
        # a camera on another host (or port) never gets the printer's API key (review 2026-10-29)
        other_host = url.startswith("http") and \
            urlsplit(url).netloc.lower() != urlsplit(self.connection.url).netloc.lower()
        response = await self._call("GET", url, strip_key=other_host)
        content = getattr(response, "content", b"")
        if not content or len(content) > MAX_SNAPSHOT_BYTES:
            raise FabricationError("the camera returned no image (or one too large)")
        return content


def _round(value) -> float | None:
    try:
        return round(float(value), 1)
    except (TypeError, ValueError):
        return None
