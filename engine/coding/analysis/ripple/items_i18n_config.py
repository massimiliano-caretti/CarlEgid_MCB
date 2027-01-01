"""Ripple items: translations, configuration, changelog, schemas."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from engine.core.i18n import msg

from engine.coding.analysis.ripple.model import (
    CHANGELOG,
    CHANGELOG_NAMES,
    CODE_SUFFIXES,
    CONFIG,
    CONFIG_SUFFIXES,
    EXAMPLE_NAME,
    I18N,
    LANGUAGE_CODE,
    LOCALE_DIRS,
    RippleItem,
    SCHEMA,
    _mentions,
    _suffix,
    is_test_path,
)
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.coding.analysis.ripple.model import Repo
    from engine.coding.analysis.ripple.surface import TurnSurface


I18N_CHECK_HINTS = re.compile(r"(--check|missing|complete|catalog|untranslated)", re.IGNORECASE)


def _flatten(data: Any, prefix: str = "") -> set[str]:
    keys: set[str] = set()
    if isinstance(data, dict):
        for key, value in data.items():
            full = f"{prefix}.{key}" if prefix else str(key)
            keys.add(full)
            keys |= _flatten(value, full)
    return keys


def locale_catalogs(repo: Repo) -> list[tuple[str, set[str]]]:
    """JSON catalogs of language-named files (or language folders) under a locale folder: (path, keys)."""
    catalogs = []
    for rel in repo.files:
        if _suffix(rel) != ".json":
            continue
        parts = rel.split("/")
        stem = Path(parts[-1]).stem
        in_locale_dir = any(p.lower() in LOCALE_DIRS for p in parts[:-1])
        language_file = LANGUAGE_CODE.match(stem) is not None
        language_dir = len(parts) >= 2 and LANGUAGE_CODE.match(parts[-2]) is not None
        if not in_locale_dir or not (language_file or language_dir):
            continue
        try:
            data = json.loads(repo.text(rel) or "")
        except ValueError:
            continue
        if isinstance(data, dict) and data:
            catalogs.append((rel, _flatten(data)))
    return catalogs


def po_catalogs(repo: Repo) -> list[tuple[str, set[str]]]:
    catalogs = []
    for rel in repo.files:
        if _suffix(rel) == ".po":
            text = repo.text(rel) or ""
            ids = {_po_unquote(m) for m in re.findall(r'^msgid\s+((?:"(?:[^"\\]|\\.)*"\s*)+)', text, re.MULTILINE)}
            catalogs.append((rel, {i for i in ids if i}))
    return catalogs


def _po_unquote(block: str) -> str:
    try:
        return "".join(json.loads(part) for part in re.findall(r'"(?:[^"\\]|\\.)*"', block))
    except ValueError:
        return ""


def has_i18n_check(repo: Repo) -> bool:
    """The project checks its catalogs: an i18n script with a check mode, a test of the catalogs, an npm script."""
    for rel in repo.files:
        name = rel.split("/")[-1].lower()
        if ("i18n" in name or "locale" in name or "translation" in name) and _suffix(rel) in CODE_SUFFIXES:
            text = repo.text(rel) or ""
            if is_test_path(rel) or I18N_CHECK_HINTS.search(text):
                return True
        if is_test_path(rel) and _suffix(rel) in CODE_SUFFIXES and ("i18n" in rel.lower() or "locale" in rel.lower()):
            return True
    package = repo.text("package.json") if "package.json" in repo.files else None
    if package:
        try:
            scripts = json.loads(package).get("scripts") or {}
        except ValueError:
            scripts = {}
        if any("i18n" in name or "locale" in name for name in scripts):
            return True
    return False


KEY_STYLE = re.compile(r"^[\w-]+([.:][\w-]+)+$")


def _i18n_items(repo: Repo, surface: TurnSurface) -> list[RippleItem]:
    if not surface.added_strings:
        return []
    catalogs = locale_catalogs(repo)
    po = po_catalogs(repo)
    if not catalogs and not po:
        return []
    blocking = has_i18n_check(repo)
    items: list[RippleItem] = []
    if catalogs:
        all_keys = [keys for _, keys in catalogs]
        sample = [k for keys in all_keys for k in list(keys)[:50]]
        key_style = sum(1 for k in sample if KEY_STYLE.match(k)) > len(sample) / 2
        for value in sorted(surface.added_strings):
            if key_style and not KEY_STYLE.match(value):
                continue
            if not key_style and KEY_STYLE.match(value) and " " not in value:
                continue
            missing = [rel for rel, keys in catalogs if value not in keys]
            if missing:
                items.append(RippleItem(I18N, value, msg("New text \"{text}\" is missing from {count} translation catalogs",
                                                         text=value[:80], count=len(missing)), missing[:4], blocking))
    for value in sorted(surface.added_strings):
        if KEY_STYLE.match(value) and " " not in value:
            continue
        missing = [rel for rel, ids in po if value not in ids]
        if missing and not any(item.subject == value for item in items):
            items.append(RippleItem(I18N, value, msg("New text \"{text}\" is missing from {count} translation catalogs",
                                                     text=value[:80], count=len(missing)), missing[:4], blocking))
    return items


def _config_files(repo: Repo) -> list[str]:
    result = []
    for rel in repo.files:
        parts = rel.split("/")
        name = parts[-1]
        if is_test_path(rel) or any(p.lower() in LOCALE_DIRS for p in parts[:-1]):
            continue
        if name in ("package.json", "package-lock.json", "tsconfig.json", "pyproject.toml", "setup.cfg", "Pipfile"):
            continue
        suffix = _suffix(name)
        if name.startswith(".env") and name != ".env":
            result.append(rel)
        elif suffix in CONFIG_SUFFIXES and (EXAMPLE_NAME.search(name) or parts[0].lower() in ("config", "conf", "settings")
                                           or Path(name).stem.lower() in ("settings", "config", "configuration")):
            result.append(rel)
    return result


def _config_items(repo: Repo, surface: TurnSurface) -> list[RippleItem]:
    if not surface.added_settings and not surface.added_env:
        return []
    files = _config_files(repo)
    items: list[RippleItem] = []
    for key, group in surface.added_settings.items():
        known = surface.old_settings.get(group, set())
        for rel in files:
            text = repo.text(rel) or ""
            documented = sum(1 for old in known if _mentions(text, old.split(".")[-1]))
            if documented >= 2 and not _mentions(text, key.split(".")[-1]):
                items.append(RippleItem(CONFIG, key, msg("Setting {name} is missing from the sample configuration {file}",
                                                         name=key, file=rel), [rel]))
    env_files = [rel for rel in files if rel.split("/")[-1].startswith(".env") or "env" in rel.split("/")[-1].lower()]
    for var in sorted(surface.added_env):
        for rel in env_files:
            if not _mentions(repo.text(rel) or "", var):
                items.append(RippleItem(CONFIG, var, msg("Setting {name} is missing from the sample configuration {file}",
                                                         name=var, file=rel), [rel]))
    return items


def _changelog_items(repo: Repo, surface: TurnSurface) -> list[RippleItem]:
    logs = [rel for rel in repo.files if "/" not in rel and CHANGELOG_NAMES.match(rel)]
    if not logs or not surface.public_change or any(repo.changed(rel) for rel in logs):
        return []
    return [RippleItem(CHANGELOG, logs[0], msg("{file} was not updated for the changes of this turn", file=logs[0]), [logs[0]])]


def _schema_items(repo: Repo, surface: TurnSurface) -> list[RippleItem]:
    items: list[RippleItem] = []
    for rel in sorted(surface.signature_files):
        base = rel.rsplit(".", 1)[0]
        for stub in (base + ".pyi", base + ".d.ts"):
            if stub != rel and repo.exists(stub) and not repo.changed(stub):
                items.append(RippleItem(SCHEMA, stub, msg("Type stub {file} was not updated after the public API of {source} changed",
                                                          file=stub, source=rel), [stub]))
    specs = [rel for rel in repo.files if re.search(r"(^|/)(openapi|swagger)[\w.-]*\.(json|ya?ml)$", rel, re.IGNORECASE)]
    for spec in specs:
        if repo.changed(spec):
            continue
        text = repo.text(spec) or ""
        for (method, path) in surface.added_routes:
            if path not in text:
                items.append(RippleItem(SCHEMA, path, msg("OpenAPI spec {file} does not describe the new endpoint {name}",
                                                          file=spec, name=f"{method} {path}"), [spec]))
        for (method, path) in surface.removed_routes:
            if re.search(re.escape(path) + r"[\"':]", text):
                items.append(RippleItem(SCHEMA, path, msg("OpenAPI spec {file} still describes the removed endpoint {name}",
                                                          file=spec, name=f"{method} {path}"), [spec]))
    schemas = [rel for rel in repo.files if rel.endswith(".schema.json") or ("/schemas/" in f"/{rel}" and rel.endswith(".json"))]
    for model in surface.changed_models:
        for rel in schemas:
            if not repo.changed(rel) and _mentions(repo.text(rel) or "", model):
                items.append(RippleItem(SCHEMA, model, msg("JSON schema {file} was not updated after the fields of {name} changed",
                                                           file=rel, name=model), [rel]))
    return items
