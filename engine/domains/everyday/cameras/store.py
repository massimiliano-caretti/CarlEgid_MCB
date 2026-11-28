"""
The cameras the owner added: data/cameras/cameras.json (no secret in it) + one SecretStore per camera for its user
name and password (data/secrets/camera_<id>.secret, readable only by this user, or the CARLEGID_CAMERA_<ID> variable).

An RTSP URL given with credentials ("rtsp://user:pass@host/stream") is split: the URL is saved without them, the
credentials go to the secret store, and they are put back only in the URL handed to the camera tools, which open
it in this process with PyAV (feed.py: never on a command line, I176; never shown, logged or sent to the model:
masked() replaces them).
"""

from __future__ import annotations

import json
import re
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlsplit, urlunsplit

from engine.core.ids import utc_now_iso
from engine.core.service_views import SettingsView

FILE_NAME = "cameras.json"
KINDS = ("rtsp", "onvif")
_SLUG = re.compile(r"[^a-z0-9]+")


def slug(name: str) -> str:
    """Camera id from its name: "Front door" -> "front-door"."""
    return _SLUG.sub("-", str(name or "").lower()).strip("-")[:40]


def split_credentials(url: str) -> tuple[str, str, str]:
    """(URL without user info, user, password)."""
    parts = urlsplit(str(url or "").strip())
    if not parts.username and not parts.password:
        return urlunsplit(parts), "", ""
    host = parts.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    netloc = host + (f":{parts.port}" if parts.port else "")
    return (urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment)),
            unquote(parts.username or ""), unquote(parts.password or ""))


def with_credentials(url: str, user: str, password: str) -> str:
    """The URL with the credentials put back (only for the in-process PyAV feed / the camera itself)."""
    if not user:
        return url
    parts = urlsplit(url)
    userinfo = quote(user, safe="") + (":" + quote(password, safe="") if password else "")
    return urlunsplit((parts.scheme, f"{userinfo}@{parts.netloc}", parts.path, parts.query, parts.fragment))


def masked(text: str) -> str:
    """Any "scheme://user:pass@" in a text (an ffmpeg error, a URL) with the credentials hidden."""
    return re.sub(r"([a-z][a-z0-9+.-]*://)[^/@\s]+@", r"\1***@", str(text or ""), flags=re.IGNORECASE)


@dataclass
class Camera:
    id: str
    name: str
    kind: str = "rtsp"                       # rtsp | onvif (an ONVIF camera also has its RTSP stream)
    rtsp_url: str = ""                       # without credentials
    onvif_url: str = ""                      # device service: http://host[:port]/onvif/device_service
    ptz: bool = False                        # the camera can pan / tilt / zoom (ONVIF)
    place: str = ""                          # "front door", "garden": helps the event summaries
    added_at: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def public(self, has_credentials: bool = False) -> dict[str, Any]:
        """What the model and the interface see (no secret)."""
        data = self.to_dict()
        data["credentials"] = "stored" if has_credentials else "none"
        return data


class CameraStore:
    """The camera list (owner's data, one JSON file) and the credentials of each camera."""

    def __init__(self, data_dir: Path):
        self.folder = Path(data_dir) / "cameras"
        self.secrets_dir = Path(data_dir) / "secrets"
        self._lock = threading.Lock()

    @classmethod
    def for_services(cls, services: SettingsView) -> "CameraStore":
        return cls(Path(services.settings.paths.data_dir))

    @property
    def path(self) -> Path:
        return self.folder / FILE_NAME

    def _read(self) -> dict[str, dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _write(self, data: dict) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
        temporary.replace(self.path)

    def all(self) -> list[Camera]:
        cameras = []
        for key, item in sorted(self._read().items()):
            if isinstance(item, dict):
                known = {k: v for k, v in item.items() if k in Camera.__dataclass_fields__}
                cameras.append(Camera(**{**known, "id": key}))
        return cameras

    def get(self, name_or_id: str) -> Camera | None:
        wanted = slug(name_or_id)
        for camera in self.all():
            if camera.id == wanted or slug(camera.name) == wanted:
                return camera
        return None

    def secret(self, camera_id: str):
        from engine.integrations.channels.base import SecretStore

        env = "CARLEGID_CAMERA_" + re.sub(r"[^A-Z0-9]", "_", camera_id.upper())
        return SecretStore(self.secrets_dir, f"camera_{camera_id}.secret", env)

    def credentials(self, camera_id: str) -> tuple[str, str]:
        raw = self.secret(camera_id).token()
        if not raw:
            return "", ""
        try:
            data = json.loads(raw)
            return str(data.get("username") or ""), str(data.get("password") or "")
        except ValueError:                       # a variable given as "user:password"
            user, _, password = raw.partition(":")
            return user, password

    def has_credentials(self, camera_id: str) -> bool:
        return bool(self.credentials(camera_id)[0])

    def add(self, name: str, *, kind: str = "rtsp", rtsp_url: str = "", onvif_url: str = "", ptz: bool = False,
            place: str = "", username: str = "", password: str = "") -> Camera:
        """Adds or updates a camera; credentials found in the URL or given apart go to the secret store."""
        camera_id = slug(name)
        if not camera_id:
            raise ValueError("the camera needs a name")
        if kind not in KINDS:
            raise ValueError(f"unknown camera kind {kind!r} (rtsp or onvif)")
        clean, url_user, url_password = split_credentials(rtsp_url) if rtsp_url else ("", "", "")
        if clean and urlsplit(clean).scheme.lower() not in ("rtsp", "rtsps", "http", "https"):
            raise ValueError("the stream URL must start with rtsp://, rtsps://, http:// or https://")
        onvif_clean = split_credentials(onvif_url)[0] if onvif_url else ""
        user, secret = username or url_user, password or url_password
        with self._lock:
            data = self._read()
            previous = data.get(camera_id) or {}
            camera = Camera(camera_id, str(name).strip(), kind, clean or previous.get("rtsp_url", ""),
                            onvif_clean or previous.get("onvif_url", ""), bool(ptz or previous.get("ptz")),
                            place or previous.get("place", ""), previous.get("added_at") or utc_now_iso())
            if not (camera.rtsp_url or camera.onvif_url):
                raise ValueError("give the camera's RTSP URL or its ONVIF address")
            data[camera_id] = {k: v for k, v in camera.to_dict().items() if k != "id"}
            self._write(data)
        if user:
            self.secret(camera_id).save(json.dumps({"username": user, "password": secret}))
        return camera

    def remove(self, name_or_id: str) -> Camera | None:
        """Removes the camera from the list and forgets its credentials (its archived media stay)."""
        camera = self.get(name_or_id)
        if camera is None:
            return None
        with self._lock:
            data = self._read()
            data.pop(camera.id, None)
            self._write(data)
        self.secret(camera.id).delete()
        return camera

    def stream_url(self, camera: Camera) -> str:
        """The RTSP URL with its credentials, for ffmpeg.run / spawn only (they move it off the command line)."""
        user, password = self.credentials(camera.id)
        return with_credentials(camera.rtsp_url, user, password)
