"""
Blink cameras (Amazon cloud) through blinkpy — optional: used only when blinkpy is installed in the engine's
environment, and every call happens only after online.ensure_online() got the user's OK (the tools ask it).

Blink has no official public API: blinkpy follows the app's API and can break when Amazon changes it; the agent
says so when a call fails. The login (account e-mail + password, then the 2FA code Blink sends by e-mail / SMS)
yields blinkpy's auth data (tokens), kept in a SecretStore (data/secrets/blink_auth.secret, readable only by this
user, or the CARLEGID_BLINK_AUTH variable): never in settings, prompts or logs.

BlinkSession wraps the few blinkpy calls the agent uses (they differ slightly between blinkpy versions, so each one
is looked up with a fallback): status (sync modules and cameras: armed, battery, temperature, Wi-Fi), arm / disarm
of a sync module or of one camera's motion detection, a new snapshot, the motion clips since a date (cloud).
`factory` builds the blinkpy object; tests give a fake one and nothing is ever contacted.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

SECRET_FILE = "blink_auth.secret"
SECRET_ENV = "CARLEGID_BLINK_AUTH"
# The account credentials are saved by the user as secrets, never typed in the chat (where they would stay in the
# history, the prompts and the permission dialog): files of CarlEgid's secrets folder or environment variables
EMAIL_FILE, PASSWORD_FILE = "blink_email", "blink_password"
EMAIL_ENV, PASSWORD_ENV = "CARLEGID_BLINK_EMAIL", "CARLEGID_BLINK_PASSWORD"
_pending: dict[str, Any] = {}              # a login waiting for its 2FA code, per user


class BlinkError(RuntimeError):
    pass


class TwoFactorRequired(BlinkError):
    pass


def secret_store(data_dir: Path):
    from engine.integrations.channels.base import SecretStore
    return SecretStore(Path(data_dir) / "secrets", SECRET_FILE, SECRET_ENV)


def account_secrets(data_dir: Path):
    """The SecretStores of the account e-mail and password (saved by the user, read only at login)."""
    from engine.integrations.channels.base import SecretStore

    folder = Path(data_dir) / "secrets"
    return SecretStore(folder, EMAIL_FILE, EMAIL_ENV), SecretStore(folder, PASSWORD_FILE, PASSWORD_ENV)


def credentials_help(data_dir: Path) -> str:
    folder = Path(data_dir) / "secrets"
    return (f"The Blink password is never typed in the chat. The user saves it as a secret: the environment variable "
            f"{PASSWORD_ENV} or the file {folder / PASSWORD_FILE} (one line, readable only by the user: chmod 600); "
            f"the account e-mail the same way ({EMAIL_ENV} / {folder / EMAIL_FILE}) or as the email argument. After "
            "the login CarlEgid keeps only Blink's tokens and the password file can be removed by the user.")


def default_factory(auth_data: dict) -> Any:
    """A blinkpy Blink object with its Auth (import here: blinkpy is optional)."""
    from blinkpy.auth import Auth
    from blinkpy.blinkpy import Blink

    blink = Blink()
    blink.auth = Auth(dict(auth_data), no_prompt=True)
    return blink


def _two_factor_needed(blink: Any, error: Exception | None = None) -> bool:
    if error is not None and any(word in type(error).__name__.lower() for word in ("twofa", "2fa", "keyrequired")):
        return True
    if getattr(blink, "key_required", False):
        return True
    check = getattr(getattr(blink, "auth", None), "check_key_required", None)
    try:
        return bool(check()) if callable(check) else False
    except Exception:
        return False


def _number(value: Any) -> Any:
    return value if isinstance(value, (int, float, str)) or value is None else str(value)


class BlinkSession:
    def __init__(self, data_dir: Path, user: str = "owner", factory: Callable[[dict], Any] | None = None):
        self.store = secret_store(data_dir)
        self.user = user
        self.factory = factory or default_factory
        self._blink: Any = None

    # ------------------------------------------------------------------ login

    @property
    def logged_in(self) -> bool:
        return bool(self.store.token())

    def _save(self, blink: Any) -> None:
        attributes = getattr(getattr(blink, "auth", None), "login_attributes", None) or {}
        if not attributes:
            raise BlinkError("blinkpy returned no login data")
        self.store.save(json.dumps(attributes, default=str))

    async def login(self, username: str, password: str) -> str:
        """"ok", or "2fa" when Blink sent a code (then verify(code))."""
        blink = self.factory({"username": username, "password": password})
        try:
            await blink.start()
        except Exception as exc:
            if not _two_factor_needed(blink, exc):
                raise BlinkError(f"Blink login failed: {type(exc).__name__}") from None
            _pending[self.user] = blink
            return "2fa"
        if _two_factor_needed(blink):
            _pending[self.user] = blink
            return "2fa"
        self._save(blink)
        self._blink = blink
        return "ok"

    async def verify(self, code: str) -> None:
        blink = _pending.pop(self.user, None)
        if blink is None:
            raise BlinkError("no Blink login is waiting for a code: log in first")
        sender = getattr(blink, "send_2fa_code", None)
        if callable(sender):
            await sender(code)
        else:
            await blink.auth.send_auth_key(blink, code)
            await blink.setup_post_verify()
        self._save(blink)
        self._blink = blink

    def logout(self) -> None:
        """Forgets the saved Blink login (the secret file of CarlEgid, not a user file)."""
        self.store.delete()
        _pending.pop(self.user, None)
        self._blink = None

    async def connect(self) -> Any:
        if self._blink is not None:
            return self._blink
        raw = self.store.token()
        if not raw:
            raise BlinkError("Blink is not set up: log in with the account e-mail and password first")
        try:
            data = json.loads(raw)
        except ValueError:
            raise BlinkError("the saved Blink login is not readable: log in again") from None
        blink = self.factory(data)
        try:
            await blink.start()
        except Exception as exc:
            raise BlinkError(f"Blink did not answer ({type(exc).__name__}): the unofficial API may have changed") from None
        if _two_factor_needed(blink):
            raise BlinkError("Blink asks for a new 2FA code: log in again")
        self._save(blink)                       # refreshed tokens
        self._blink = blink
        return blink

    # ------------------------------------------------------------------ reads

    async def status(self) -> dict[str, Any]:
        blink = await self.connect()
        refresh = getattr(blink, "refresh", None)
        if callable(refresh):
            await refresh()
        syncs = [{"name": name, "armed": _number(getattr(sync, "arm", None)), "online": _number(getattr(sync, "online", None)),
                  "local_storage": bool(getattr(sync, "local_storage", False))}
                 for name, sync in (getattr(blink, "sync", None) or {}).items()]
        cameras = []
        for name, camera in (getattr(blink, "cameras", None) or {}).items():
            cameras.append({"name": name, "sync_module": getattr(camera, "sync", None) and getattr(camera.sync, "name", ""),
                            "motion_armed": _number(getattr(camera, "arm", None)),
                            "battery": _number(getattr(camera, "battery", None)),
                            "temperature_c": _number(getattr(camera, "temperature_c", getattr(camera, "temperature", None))),
                            "wifi_strength": _number(getattr(camera, "wifi_strength", None)),
                            "last_motion": _number(getattr(camera, "last_record", None))})
        return {"sync_modules": syncs, "cameras": cameras}

    def _camera(self, blink: Any, name: str) -> Any:
        cameras = getattr(blink, "cameras", None) or {}
        for key, camera in cameras.items():
            if key.lower() == str(name).strip().lower():
                return camera
        raise BlinkError(f"no Blink camera named {name!r} (cameras: {', '.join(cameras) or 'none'})")

    # ------------------------------------------------------------------ actions (the tools confirm them first)

    async def arm(self, target: str, armed: bool, camera: str = "") -> str:
        """target "system": every sync module (or the one named in `camera`); "camera": one camera's motion."""
        blink = await self.connect()
        if target == "camera":
            device = self._camera(blink, camera)
            await (device.async_arm(armed) if hasattr(device, "async_arm") else device.set_motion_detect(armed))
            return f"motion detection of {camera} {'armed' if armed else 'disarmed'}"
        syncs = getattr(blink, "sync", None) or {}
        chosen = {n: s for n, s in syncs.items() if not camera or n.lower() == camera.lower()}
        if not chosen:
            raise BlinkError(f"no Blink sync module named {camera!r}")
        for sync in chosen.values():
            await sync.async_arm(armed)
        return f"{', '.join(chosen)} {'armed' if armed else 'disarmed'}"

    async def snapshot(self, camera: str, output: Path) -> Path:
        blink = await self.connect()
        device = self._camera(blink, camera)
        await device.snap_picture()
        refresh = getattr(blink, "refresh", None)
        if callable(refresh):
            await refresh(force=True)
        await device.image_to_file(str(output))
        if not Path(output).exists():
            raise BlinkError("Blink returned no image")
        return Path(output)

    async def download_clips(self, folder: Path, since: str, camera: str = "all", limit: int = 10) -> list[Path]:
        """Motion clips (MP4) saved in the cloud since a date ("YYYY/MM/DD HH:MM"), into `folder`."""
        blink = await self.connect()
        folder.mkdir(parents=True, exist_ok=True)
        before = set(folder.iterdir())
        await blink.download_videos(str(folder), since=since, camera=camera or "all", stop=max(1, int(limit)), delay=1)
        return sorted(p for p in folder.iterdir() if p not in before and p.suffix.lower() == ".mp4")
