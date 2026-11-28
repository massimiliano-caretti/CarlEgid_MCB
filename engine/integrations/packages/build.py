"""Building a package of the user's items and reading one back."""

from __future__ import annotations

import hashlib
import io
import json
import stat
import time
import zipfile
from typing import Any

from engine.coding.verification.security.secret_scan import scan_secrets
from engine.core.i18n import msg

from engine.integrations.packages.common import (
    FORMAT,
    ITEM_NAME,
    MANIFEST,
    MAX_ITEM_BYTES,
    MAX_PACKAGE_BYTES,
    MAX_RATIO,
    MAX_TOTAL_BYTES,
    PackageError,
    RATIO_FROM_BYTES,
    VERSION,
    _empty_requires,
    _safe_member_name,
    item_name,
)
from engine.integrations.packages import common as _common_module   # patched names: read at call time
from engine.integrations.packages.handlers import HANDLERS, KINDS
from typing import TYPE_CHECKING

from engine.core.service_views import UserExtensions

if TYPE_CHECKING:
    from engine.integrations.packages.handlers import KindHandler


def register_handler(handler: KindHandler) -> None:
    """Replaces the handler of a kind (e.g. the custom-agents feature installing agents its own way)."""
    if handler.kind not in KINDS:
        raise ValueError(f"unknown package kind: {handler.kind}")
    HANDLERS[handler.kind] = handler


# --------------------------------------------------------------------------- #
# Export
# --------------------------------------------------------------------------- #

def exportable(services: UserExtensions, user_id: str | None) -> dict[str, list[dict[str, str]]]:
    return {kind: handler.list(services, user_id) for kind, handler in HANDLERS.items() if handler.available(services)}


def _sorted_requires(needs: dict[str, set[str]]) -> dict[str, list[str]]:
    return {key: sorted(values) for key, values in needs.items()}


def build_package(services: UserExtensions, user_id: str | None, name: str, description: str, selection: list[dict[str, str]]) -> bytes:
    """The zip of the selected items; refused if a secret would leave."""
    if not selection:
        raise PackageError(msg("Choose at least one item"))
    items, files, needs = [], {}, _empty_requires()
    for chosen in selection:
        kind, item = str(chosen.get("kind", "")), str(chosen.get("name", ""))
        handler = HANDLERS.get(kind)
        if handler is None or not handler.available(services):
            raise PackageError(msg("This kind of item cannot be exported: {kind}", kind=kind))
        content, item_description = handler.export(services, user_id, item)
        safe = item_name(item)
        path = f"items/{kind}/{safe}{handler.suffix}"
        if path in files:
            continue
        files[path] = content.encode("utf-8")
        items.append({"kind": kind, "name": safe, "path": path, "description": item_description,
                      "sha256": hashlib.sha256(files[path]).hexdigest()})
        for key, values in handler.requires(content).items():
            needs.setdefault(key, set()).update(values)
    manifest = {"format": FORMAT, "version": VERSION, "name": (name or "package").strip()[:80],
                "description": (description or "").strip()[:1000], "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "items": items, "requires": _sorted_requires(needs)}
    manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=1).encode("utf-8")
    leaks = [f"{path}: {hit.description}" for path, data in [(MANIFEST, manifest_bytes), *files.items()]
             for hit in scan_secrets(data.decode("utf-8", errors="replace"), "", allow_fixtures=False)]
    if leaks:
        raise PackageError(msg("The package would contain secrets, export refused: {where}", where="; ".join(leaks[:5])))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(MANIFEST, manifest_bytes)
        for path, data in files.items():
            archive.writestr(path, data)
    return buffer.getvalue()


def read_package(data: bytes) -> dict[str, Any]:
    """
    The manifest and the item contents of a package, read in memory with every limit checked
    (nothing is extracted to disk). PackageError on anything unexpected.
    """
    if len(data) > MAX_PACKAGE_BYTES:
        raise PackageError(msg("The package is too large"))
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, ValueError) as exc:
        raise PackageError(msg("Not a CarlEgid package (not a zip file)")) from exc
    with archive:
        infos = archive.infolist()
        if len(infos) > _common_module.MAX_ENTRIES:
            raise PackageError(msg("The package has too many files"))
        seen, total = set(), 0
        for info in infos:
            if not _safe_member_name(info.filename) or info.filename in seen:
                raise PackageError(msg("Unsafe file name in the package: {name}", name=info.filename[:200]))
            seen.add(info.filename)
            kind = stat.S_IFMT(info.external_attr >> 16)          # 0 when the archiver recorded no file type
            if info.is_dir() or (kind and kind != stat.S_IFREG) or info.flag_bits & 0x1:
                raise PackageError(msg("Unsafe file in the package: {name}", name=info.filename[:200]))
            if info.file_size > MAX_ITEM_BYTES:
                raise PackageError(msg("A file of the package is too large: {name}", name=info.filename[:200]))
            if info.file_size > RATIO_FROM_BYTES and info.file_size > MAX_RATIO * max(info.compress_size, 1):
                raise PackageError(msg("A file of the package is suspiciously compressed: {name}", name=info.filename[:200]))
            total += info.file_size
            if total > MAX_TOTAL_BYTES:
                raise PackageError(msg("The package is too large"))

        def read(name: str) -> bytes:
            with archive.open(name) as handle:
                content = handle.read(MAX_ITEM_BYTES + 1)       # never trust the declared size alone
            if len(content) > MAX_ITEM_BYTES:
                raise PackageError(msg("A file of the package is too large: {name}", name=name[:200]))
            return content

        if MANIFEST not in seen:
            raise PackageError(msg("Not a CarlEgid package (no manifest)"))
        try:
            manifest = json.loads(read(MANIFEST).decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise PackageError(msg("The package manifest is not valid")) from exc
        if not isinstance(manifest, dict) or manifest.get("format") != FORMAT or manifest.get("version") != VERSION:
            raise PackageError(msg("Not a CarlEgid package, or a version this CarlEgid does not know"))
        listed = manifest.get("items")
        if not isinstance(listed, list):
            raise PackageError(msg("The package manifest is not valid"))
        items, paths = [], {MANIFEST}
        for item in listed:
            if not isinstance(item, dict):
                raise PackageError(msg("The package manifest is not valid"))
            kind, name, path = str(item.get("kind", "")), str(item.get("name", "")), str(item.get("path", ""))
            handler = HANDLERS.get(kind)
            if handler is None or not ITEM_NAME.match(name) or path != f"items/{kind}/{name}{handler.suffix}" or path not in seen:
                raise PackageError(msg("The package manifest is not valid"))
            if path in paths:
                raise PackageError(msg("The package manifest is not valid"))
            paths.add(path)
            raw = read(path)
            if hashlib.sha256(raw).hexdigest() != item.get("sha256"):
                raise PackageError(msg("A file of the package does not match its manifest: {name}", name=path))
            try:
                content = raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise PackageError(msg("A file of the package is not text: {name}", name=path)) from exc
            items.append({"kind": kind, "name": name, "description": str(item.get("description") or "")[:300],
                          "content": content})
        extra = seen - paths
        if extra:
            raise PackageError(msg("The package contains files its manifest does not list: {names}",
                                   names=", ".join(sorted(extra)[:5])))
    declared = manifest.get("requires") if isinstance(manifest.get("requires"), dict) else {}
    return {"name": str(manifest.get("name") or "")[:80], "description": str(manifest.get("description") or "")[:1000],
            "items": items, "declared": {key: [str(v) for v in declared.get(key) or [] if isinstance(v, (str, int))][:100]
                                         for key in _empty_requires()}}
