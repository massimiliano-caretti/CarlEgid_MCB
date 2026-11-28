"""
The user's own health record on this computer, ENCRYPTED at rest: lab results, home measurements, medicines.

Layout: <data_dir>/health/<user>/record.enc, one JSON document:
    labs        lab results (engine/formats/health/labs.LabResult as dicts) with the date of the sample and the source file
    measures    home measurements: blood pressure, glucose, weight, pulse, SpO2, temperature (kind, value, unit,
                time, source)
    medicines   the user's medicine list: name, active ingredient, dose, schedule, start, stop, notes (a stopped
                medicine is kept with its stop date: nothing is ever removed by the tools)

Encryption: AES-256-GCM (the `cryptography` package), a fresh 12-byte nonce per write, the file name as associated
data. The key: the passphrase in CARLEGID_HEALTH_KEY (stretched with scrypt and a salt kept next to the store), else
the key file health.key_file (32 random bytes created on first use with permissions 0600, by default outside the data
folder, so a copy of data/ alone cannot be read). Losing the key means losing the record.

Writes are idempotent: a result or a measurement already stored (same analyte / kind, date, value, unit) is skipped,
so importing the same report twice changes nothing. Nothing here deletes anything.
"""

from __future__ import annotations

import base64
import json
import os
import re
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path

MAGIC = b"GRHLT1"
NONCE_BYTES = 12
KEY_ENV = "CARLEGID_HEALTH_KEY"
DEFAULT_KEY_FILE = "~/.config/carlegid/health.key"
FILE_NAME = "record.enc"
_lock = threading.RLock()

# Home measurements: kind -> (label, unit stored)
MEASURES = {
    "systolic": ("Systolic blood pressure", "mmHg"),
    "diastolic": ("Diastolic blood pressure", "mmHg"),
    "pulse": ("Pulse", "bpm"),
    "glucose": ("Blood glucose (home meter / sensor)", "mg/dL"),
    "weight": ("Body weight", "kg"),
    "spo2": ("Oxygen saturation", "%"),
    "temperature": ("Body temperature", "°C"),
}


class RecordError(RuntimeError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _slug(text: str) -> str:
    return re.sub(r"[^\w.-]+", "_", str(text or "owner").strip().lower()).strip("._") or "owner"


def _private_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data)
    os.replace(temporary, path)


def load_key(key_file: str, root: Path) -> bytes:
    """The 32-byte key: the passphrase in CARLEGID_HEALTH_KEY, else the key file (created on first use)."""
    passphrase = os.environ.get(KEY_ENV, "")
    if passphrase:
        from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

        salt_file = root.parent / "salt"
        if not salt_file.is_file():
            _private_write(salt_file, os.urandom(16))
        return Scrypt(salt=salt_file.read_bytes(), length=32, n=2 ** 15, r=8, p=1).derive(passphrase.encode())
    path = Path(os.path.expanduser(key_file or DEFAULT_KEY_FILE))
    if path.is_file():
        key = base64.b64decode(path.read_text(encoding="ascii").strip())
        if len(key) != 32:
            raise RecordError(f"the health key file {path} is damaged (not a 32-byte key)")
        return key
    key = os.urandom(32)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    _private_write(path, base64.b64encode(key))
    return key


def _same(a: dict, b: dict, keys: tuple[str, ...]) -> bool:
    return all(str(a.get(k, "")).lower() == str(b.get(k, "")).lower() for k in keys)


class HealthRecord:
    def __init__(self, data_dir: Path, user_id: str | None, key_file: str = ""):
        self.root = Path(data_dir) / "health" / _slug(user_id or "owner")
        self._key_file = key_file
        self._aead = None

    # ---------------------------------------------------------------- crypto
    def _cipher(self):
        if self._aead is None:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM

            self._aead = AESGCM(load_key(self._key_file, self.root))
        return self._aead

    def load(self) -> dict:
        path = self.root / FILE_NAME
        empty = {"labs": [], "measures": [], "medicines": []}
        if not path.is_file():
            return empty
        from cryptography.exceptions import InvalidTag

        blob = path.read_bytes()
        if not blob.startswith(MAGIC):
            raise RecordError("the health record is not an encrypted CarlEgid file")
        nonce = blob[len(MAGIC):len(MAGIC) + NONCE_BYTES]
        try:
            data = self._cipher().decrypt(nonce, blob[len(MAGIC) + NONCE_BYTES:], MAGIC + FILE_NAME.encode())
        except InvalidTag:
            raise RecordError("the health record cannot be decrypted (wrong key or damaged file)") from None
        return {**empty, **json.loads(data.decode("utf-8"))}

    def save(self, record: dict) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.root, 0o700)
        except OSError:
            pass
        nonce = os.urandom(NONCE_BYTES)
        payload = json.dumps(record, ensure_ascii=False).encode("utf-8")
        _private_write(self.root / FILE_NAME,
                       MAGIC + nonce + self._cipher().encrypt(nonce, payload, MAGIC + FILE_NAME.encode()))

    # ---------------------------------------------------------------- content
    def add_labs(self, results: list[dict]) -> tuple[int, int]:
        """(added, already present) lab results."""
        with _lock:
            record = self.load()
            added = skipped = 0
            for item in results:
                if any(_same(item, old, ("analyte", "name", "date", "value", "unit")) for old in record["labs"]):
                    skipped += 1
                    continue
                record["labs"].append({**item, "id": secrets.token_hex(4), "added": _now()})
                added += 1
            if added:
                self.save(record)
            return added, skipped

    def add_measures(self, measures: list[dict]) -> tuple[int, int]:
        with _lock:
            record = self.load()
            known = {(m.get("kind"), m.get("time"), m.get("value")) for m in record["measures"]}
            added = skipped = 0
            for item in measures:
                key = (item.get("kind"), item.get("time"), item.get("value"))
                if key in known:
                    skipped += 1
                    continue
                known.add(key)
                record["measures"].append({**item, "id": secrets.token_hex(4)})
                added += 1
            if added:
                self.save(record)
            return added, skipped

    def add_medicine(self, medicine: dict) -> dict:
        with _lock:
            record = self.load()
            item = {**medicine, "id": secrets.token_hex(4), "added": _now()}
            record["medicines"].append(item)
            self.save(record)
            return item

    def stop_medicine(self, which: str, stop: str) -> dict:
        """Marks a medicine (id or name) as stopped on `stop`; it stays in the history."""
        with _lock:
            record = self.load()
            wanted = str(which or "").strip().lower()
            for item in record["medicines"]:
                if not item.get("stop") and wanted in (item.get("id", ""), str(item.get("name", "")).lower()):
                    item["stop"] = stop
                    self.save(record)
                    return item
            raise RecordError(f"no current medicine {which!r} in the list")

    def active_medicines(self) -> list[dict]:
        return [m for m in self.load()["medicines"] if not m.get("stop")]
