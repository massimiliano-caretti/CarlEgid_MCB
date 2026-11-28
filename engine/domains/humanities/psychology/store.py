"""
The case store: special-category health data, ENCRYPTED at rest, on this computer only, per CarlEgid user.

Layout: <data_dir>/psychology/<user>/
    declarations.enc   the professional's declarations, one per chat (a chat = a session): name, profession,
                       optional registration number, time
    case_<id>.enc      one case: pseudonymous label (never a real name required), the patient's informed consent
                       (what may be analysed, how data are kept, retention), sessions with scale scores, observations,
                       criteria mappings, PROPOSED diagnoses and the professional's decision on each, risk flags and
                       the professional's reviews
    audit.enc          the audit log: one encrypted line per action (time, chat, action, case, professional) and no
                       clinical content

Encryption: AES-256-GCM (the `cryptography` package), a fresh 12-byte nonce per write, the file's own name as
associated data (a case file cannot be swapped for another). The key comes from the environment variable
CARLEGID_PSYCHOLOGY_KEY (a passphrase, stretched with scrypt and a random salt kept next to the store) or from the key
file psychology.key_file (32 random bytes, created on first use with permissions 0600, by default OUTSIDE the data
folder so a copy of data/ alone cannot be read). Losing the key means losing the cases: the setup text says so.

Nothing here deletes anything by itself: a case is moved to CarlEgid's trash only by the tool's delete action, which
the professional confirms (engine/domains/humanities/psychology/tools/).
"""

from __future__ import annotations

import base64
import json
import os
import re
import secrets
import threading
from datetime import date, datetime, timezone
from pathlib import Path

MAGIC = b"GRPSY1"
NONCE_BYTES = 12
KEY_ENV = "CARLEGID_PSYCHOLOGY_KEY"
DEFAULT_KEY_FILE = "~/.config/carlegid/psychology.key"
CASE_ID = re.compile(r"^[a-z0-9]{8,16}$")
_lock = threading.RLock()


class StoreError(RuntimeError):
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
    """The 32-byte key: the passphrase in CARLEGID_PSYCHOLOGY_KEY, else the key file (created on first use)."""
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
            raise StoreError(f"the psychology key file {path} is damaged (not a 32-byte key)")
        return key
    key = os.urandom(32)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    _private_write(path, base64.b64encode(key))
    return key


class CaseStore:
    def __init__(self, data_dir: Path, user_id: str | None, key_file: str = ""):
        self.root = Path(data_dir) / "psychology" / _slug(user_id or "owner")
        self._key_file = key_file
        self._aead = None

    # ---------------------------------------------------------------- crypto
    def _cipher(self):
        if self._aead is None:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM

            self._aead = AESGCM(load_key(self._key_file, self.root))
        return self._aead

    def _seal(self, name: str, data: bytes) -> bytes:
        nonce = os.urandom(NONCE_BYTES)
        return MAGIC + nonce + self._cipher().encrypt(nonce, data, MAGIC + name.encode())

    def _open(self, name: str, blob: bytes) -> bytes:
        from cryptography.exceptions import InvalidTag

        if not blob.startswith(MAGIC):
            raise StoreError(f"{name}: not an encrypted psychology file")
        nonce = blob[len(MAGIC):len(MAGIC) + NONCE_BYTES]
        try:
            return self._cipher().decrypt(nonce, blob[len(MAGIC) + NONCE_BYTES:], MAGIC + name.encode())
        except InvalidTag:
            raise StoreError(f"{name}: cannot be decrypted (wrong key or damaged file)") from None

    def _read(self, name: str, default):
        path = self.root / name
        if not path.is_file():
            return default
        return json.loads(self._open(name, path.read_bytes()).decode("utf-8"))

    def _write(self, name: str, value) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.root, 0o700)
        except OSError:
            pass
        _private_write(self.root / name, self._seal(name, json.dumps(value, ensure_ascii=False).encode("utf-8")))

    # ---------------------------------------------------------------- audit
    def audit(self, action: str, conversation_id: str = "", case_id: str = "", detail: str = "") -> None:
        professional = (self.declaration(conversation_id) or {}).get("name", "") if conversation_id else ""
        entry = {"time": _now(), "action": action, "chat": conversation_id, "case": case_id,
                 "professional": professional, "detail": detail[:300]}
        line = base64.b64encode(self._seal("audit.enc", json.dumps(entry, ensure_ascii=False).encode())).decode()
        with _lock:
            self.root.mkdir(parents=True, exist_ok=True)
            path = self.root / "audit.enc"
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(descriptor, "a", encoding="ascii") as handle:
                handle.write(line + "\n")

    def audit_entries(self, limit: int = 200) -> list[dict]:
        path = self.root / "audit.enc"
        if not path.is_file():
            return []
        entries = []
        for line in path.read_text(encoding="ascii").splitlines()[-limit:]:
            try:
                entries.append(json.loads(self._open("audit.enc", base64.b64decode(line))))
            except (StoreError, ValueError):
                entries.append({"action": "unreadable entry"})
        return entries

    # ---------------------------------------------------------------- the professional's declaration (per chat)
    def declare(self, conversation_id: str, name: str, profession: str, registration: str = "") -> dict:
        if not conversation_id:
            raise StoreError("a declaration belongs to a chat")
        declaration = {"name": name.strip(), "profession": profession.strip(), "registration": registration.strip(),
                       "time": _now()}
        with _lock:
            data = self._read("declarations.enc", {})
            data[conversation_id] = declaration
            self._write("declarations.enc", data)
        self.audit("professional declared", conversation_id, detail=f"{declaration['profession']}"
                   + (f", registration {declaration['registration']}" if declaration["registration"] else ""))
        return declaration

    def declaration(self, conversation_id: str) -> dict | None:
        if not conversation_id:
            return None
        return self._read("declarations.enc", {}).get(conversation_id)

    # ---------------------------------------------------------------- cases
    def _case_name(self, case_id: str) -> str:
        if not CASE_ID.match(str(case_id or "")):
            raise StoreError(f"unknown case {case_id!r}")
        return f"case_{case_id}.enc"

    def create_case(self, label: str, consent: dict, conversation_id: str) -> dict:
        case = {"id": secrets.token_hex(5), "label": label.strip()[:60] or "case", "created": _now(),
                "consent": [dict(consent, time=_now(), chat=conversation_id)],
                "retention_days": int(consent.get("retention_days") or 0), "sessions": {}}
        with _lock:
            self._write(self._case_name(case["id"]), case)
        self.audit("case created with consent", conversation_id, case["id"],
                   "scope: " + ", ".join(consent.get("scope") or []))
        return case

    def get(self, case_id: str) -> dict:
        case = self._read(self._case_name(case_id), None)
        if case is None:
            raise StoreError(f"unknown case {case_id!r}")
        return case

    def save(self, case: dict) -> None:
        with _lock:
            self._write(self._case_name(case["id"]), case)

    def cases(self) -> list[dict]:
        if not self.root.is_dir():
            return []
        found = []
        for path in sorted(self.root.glob("case_*.enc")):
            case = self._read(path.name, None)
            if case:
                flags = [r for s in case["sessions"].values() for r in s.get("risk", []) if not r.get("reviewed")]
                found.append({"id": case["id"], "label": case["label"], "created": case["created"],
                              "sessions": len(case["sessions"]), "open_risk_flags": len(flags),
                              "retention_days": case.get("retention_days", 0)})
        return found

    def consent(self, case: dict) -> dict:
        return case["consent"][-1] if case.get("consent") else {}

    def add_consent(self, case_id: str, consent: dict, conversation_id: str) -> dict:
        with _lock:
            case = self.get(case_id)
            case["consent"].append(dict(consent, time=_now(), chat=conversation_id))
            if consent.get("retention_days") is not None:
                case["retention_days"] = int(consent.get("retention_days") or 0)
            self.save(case)
        self.audit("consent updated", conversation_id, case_id, "scope: " + ", ".join(consent.get("scope") or []))
        return case

    def session(self, case: dict, conversation_id: str) -> dict:
        """The session of this chat in the case (created on first use)."""
        return case["sessions"].setdefault(conversation_id or "no-chat", {
            "started": _now(), "date": date.today().isoformat(), "scales": [], "observations": [], "mappings": [],
            "proposals": [], "risk": [], "notes": []})

    def add(self, case_id: str, conversation_id: str, kind: str, item: dict, audit_detail: str = "") -> dict:
        """Appends an item to this chat's session of the case (kind: scales, observations, mappings, proposals,
        risk, notes); returns the stored item (with an id and the time)."""
        with _lock:
            case = self.get(case_id)
            session = self.session(case, conversation_id)
            stored = dict(item, id=secrets.token_hex(4), time=_now())
            session.setdefault(kind, []).append(stored)
            self.save(case)
        self.audit(f"{kind} added", conversation_id, case_id, audit_detail)
        return stored

    def _find(self, case: dict, kind: str, item_id: str) -> dict:
        for session in case["sessions"].values():
            for item in session.get(kind, []):
                if item.get("id") == item_id:
                    return item
        raise StoreError(f"no {kind[:-1] if kind.endswith('s') else kind} {item_id!r} in case {case['id']}")

    def decide(self, case_id: str, proposal_id: str, decision: str, text: str, conversation_id: str) -> dict:
        """The professional's decision on a proposed diagnosis: confirmed / corrected / rejected."""
        with _lock:
            case = self.get(case_id)
            proposal = self._find(case, "proposals", proposal_id)
            proposal["decision"] = {"decision": decision, "text": text, "time": _now(),
                                    "by": (self.declaration(conversation_id) or {}).get("name", "")}
            self.save(case)
        self.audit(f"proposal {decision}", conversation_id, case_id, proposal_id)
        return proposal

    def review_risk(self, case_id: str, flag_id: str, note: str, conversation_id: str) -> dict:
        """The professional's review of a risk flag; the flag itself stays in the history."""
        with _lock:
            case = self.get(case_id)
            flag = self._find(case, "risk", flag_id)
            flag["reviewed"] = {"note": note, "time": _now(),
                                "by": (self.declaration(conversation_id) or {}).get("name", "")}
            self.save(case)
        self.audit("risk reviewed by the professional", conversation_id, case_id, flag_id)
        return flag

    def overdue(self, today: date | None = None) -> list[dict]:
        """Cases past the retention the professional set (0 = kept until they delete it)."""
        today = today or date.today()
        late = []
        for summary in self.cases():
            days = int(summary.get("retention_days") or 0)
            if days <= 0:
                continue
            created = datetime.fromisoformat(summary["created"]).date()
            if (today - created).days > days:
                late.append(dict(summary, days_kept=(today - created).days))
        return late

    def case_path(self, case_id: str) -> Path:
        return self.root / self._case_name(case_id)
