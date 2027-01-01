"""
Encrypted backups: the backup archive encrypted with AES-256-GCM in chunks, the key derived from a
passphrase with scrypt. The passphrase never lives in the data folder: it comes from an environment variable or from
a file elsewhere on the computer (settings.backup), so a copy of data/ alone cannot be read.

File format of carlegid_<date>.zip.enc:
  header  "CARLEGIDBK" + version (1 byte) + salt (16) + base nonce (8) + chunk size (4, big endian)
  chunks  for every chunk of the archive: length (4) + AES-GCM ciphertext (the chunk + its 16-byte tag)
  end     an encrypted EMPTY chunk, so a truncated file is detected
Every chunk is authenticated with the header and its index as associated data: chunks cannot be reordered, dropped
or swapped between files, and a wrong passphrase fails on the first chunk.
"""

from __future__ import annotations

import os
from pathlib import Path

MAGIC = b"CARLEGIDBK"
VERSION = 1
SALT_BYTES, NONCE_BASE_BYTES, TAG_BYTES = 16, 8, 16
CHUNK_BYTES = 8 * 1024 * 1024
HEADER_BYTES = len(MAGIC) + 1 + SALT_BYTES + NONCE_BASE_BYTES + 4
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 15, 8, 1
ENCRYPTED_SUFFIX = ".enc"


class BackupCryptoError(Exception):
    pass


def _aead(passphrase: str, salt: bytes):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

    key = Scrypt(salt=salt, length=32, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P).derive(passphrase.encode("utf-8"))
    return AESGCM(key)


def _nonce(base: bytes, index: int) -> bytes:
    return base + index.to_bytes(4, "big")


def encrypt_file(source: Path, target: Path, passphrase: str, chunk_bytes: int = CHUNK_BYTES) -> None:
    """Writes `target` as the encrypted form of `source` (streamed: the archive never sits in memory whole)."""
    if not passphrase:
        raise BackupCryptoError("No passphrase for the encrypted backup")
    salt, base = os.urandom(SALT_BYTES), os.urandom(NONCE_BASE_BYTES)
    header = MAGIC + bytes([VERSION]) + salt + base + int(chunk_bytes).to_bytes(4, "big")
    aead = _aead(passphrase, salt)
    with source.open("rb") as src, target.open("wb") as out:
        out.write(header)
        index = 0
        while True:
            chunk = src.read(chunk_bytes)
            sealed = aead.encrypt(_nonce(base, index), chunk, header + index.to_bytes(4, "big"))
            out.write(len(sealed).to_bytes(4, "big"))
            out.write(sealed)
            index += 1
            if not chunk:                                   # the empty chunk is the end marker
                break


def is_encrypted_backup(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            return handle.read(len(MAGIC)) == MAGIC
    except OSError:
        return False


def decrypt_file(source: Path, target: Path, passphrase: str) -> None:
    """Writes `target` as the decrypted archive; BackupCryptoError on a wrong passphrase or a damaged file."""
    if not passphrase:
        raise BackupCryptoError("No passphrase to read the encrypted backup")
    with source.open("rb") as src:
        header = src.read(HEADER_BYTES)
        if len(header) < HEADER_BYTES or not header.startswith(MAGIC):
            raise BackupCryptoError("Not an encrypted CarlEgid backup")
        if header[len(MAGIC)] != VERSION:
            raise BackupCryptoError(f"Unknown encrypted backup version {header[len(MAGIC)]}")
        offset = len(MAGIC) + 1
        salt = header[offset:offset + SALT_BYTES]
        base = header[offset + SALT_BYTES:offset + SALT_BYTES + NONCE_BASE_BYTES]
        aead = _aead(passphrase, salt)
        with target.open("wb") as out:
            index = 0
            while True:
                size_raw = src.read(4)
                if len(size_raw) < 4:
                    raise BackupCryptoError("The encrypted backup is truncated")
                sealed = src.read(int.from_bytes(size_raw, "big"))
                if len(sealed) < int.from_bytes(size_raw, "big"):
                    raise BackupCryptoError("The encrypted backup is truncated")
                try:
                    chunk = aead.decrypt(_nonce(base, index), sealed, header + index.to_bytes(4, "big"))
                except Exception as exc:                    # InvalidTag: wrong passphrase, or a damaged / reordered chunk
                    raise BackupCryptoError("Wrong passphrase, or the encrypted backup is damaged") from exc
                if not chunk:
                    if src.read(1):
                        raise BackupCryptoError("Data after the end of the encrypted backup")
                    return
                out.write(chunk)
                index += 1


def passphrase_from(settings) -> str:
    """
    The passphrase of the backups: the environment variable named in the settings, else the file named there
    (outside the data folder: a passphrase kept next to the backups would protect nothing). "" when none is set.
    """
    backup = getattr(settings, "backup", None)
    env_name = str(getattr(backup, "passphrase_env_var", "") or "")
    value = os.environ.get(env_name, "") if env_name else ""
    if value.strip():
        return value.strip()
    file_name = str(getattr(backup, "passphrase_file", "") or "").strip()
    if not file_name:
        return ""
    path = Path(os.path.expanduser(file_name)).resolve()
    data_dir = Path(getattr(getattr(settings, "paths", None), "data_dir", "")).resolve() if getattr(settings, "paths", None) else None
    if data_dir and (path == data_dir or data_dir in path.parents):
        raise BackupCryptoError(f"The passphrase file must be outside the data folder ({data_dir})")
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise BackupCryptoError(f"Passphrase file not readable: {exc}") from exc


def passphrase_source(settings) -> str:
    """Where the passphrase comes from, for the Settings panel: "env", "file" or "" (none configured)."""
    backup = getattr(settings, "backup", None)
    env_name = str(getattr(backup, "passphrase_env_var", "") or "")
    if env_name and os.environ.get(env_name, "").strip():
        return "env"
    if str(getattr(backup, "passphrase_file", "") or "").strip():
        return "file"
    return ""
