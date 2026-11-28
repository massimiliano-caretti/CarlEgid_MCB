"""The GarminImportTool tool."""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult, resolve_target

from engine.domains.everyday.garmin.tools.common import _GarminTool, _finish, _stored_line, garmin_settings, store_for
from engine.domains.everyday.garmin.tools.tool_schemas import (
    IMPORT_ANNOTATIONS, IMPORT_DESCRIPTION, IMPORT_OPERATIONS, IMPORT_SCHEMA)
from engine.core.service_views import SettingsView


def copies_dir(settings, user_id: str | None = None) -> Path:
    """Where the watch's files are copied: the media folder of the account that imports them, the framework owner's
    for the automatic import (his watch; engine/storage/media_places.py); data/garmin/files when media_home is not
    configured. The copies of before stay there (a record only: nothing reads them back)."""
    from engine.storage import media_places

    home = media_places.user_or_owner(user_id)
    return media_places.new(media_places.GARMIN, Path(settings.paths.data_dir) / "garmin" / "files", home=home)


# --------------------------------------------------------------------------- #
# Import (offline) and Garmin Connect (online)
# --------------------------------------------------------------------------- #

class GarminImportTool(_GarminTool):
    name = "garmin_import"
    read_only = False
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path",)
    description = IMPORT_DESCRIPTION
    input_schema = IMPORT_SCHEMA
    operation_key = "source"
    operations = IMPORT_OPERATIONS
    annotations = IMPORT_ANNOTATIONS

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.garmin import usb
        from engine.domains.everyday.garmin.health_fit import import_file

        services: SettingsView = context.services
        settings = services.settings
        store = store_for(settings)
        source = str(arguments.get("source") or "")
        self.mark(context)
        copies = copies_dir(settings, context.user_id)          # his account's media (media_places.py)
        if source == "usb":
            watches = await asyncio.to_thread(usb.find_watches, list(garmin_settings(settings).usb_paths or []))
            if not watches:
                return ToolResult.failure(
                    "No Garmin watch found. Plug it in with its USB cable. Mass-storage models appear as a drive; "
                    "MTP models (most recent ones) must be opened by the desktop first (Linux: the file manager "
                    "mounts them through GVFS; or a jmtpfs mount listed in garmin.usb_paths; macOS: an MTP app such "
                    "as OpenMTP; Windows: copy the GARMIN folder from Explorer and import it with source=folder).")
            lines = []
            for watch in watches:
                results = await asyncio.to_thread(usb.import_folder, watch.garmin, store, copies)
                lines.append(f"{watch.label()}: {self._summary(results)}")
                lines += [f"  {r.line()}" for r in results if not r.skipped][:40]
            return _finish(context, "\n".join(lines + [_stored_line(store)]))
        path = resolve_target(str(arguments.get("path") or ""), context.code_root)
        if not str(arguments.get("path") or "").strip() or not path.exists():
            return ToolResult.failure(f"{arguments.get('path')!r} not found")
        if source in ("folder", "file"):
            if path.is_dir():
                results = await asyncio.to_thread(usb.import_folder, path, store, copies, "files")
            else:
                result = await asyncio.to_thread(import_file, path, store, copies / "files", "files")
                results = [result]
            lines = [self._summary(results)] + [f"  {r.line()}" for r in results][:60]
            return _finish(context, "\n".join(lines + [_stored_line(store)]))
        if source == "gadgetbridge":
            from engine.domains.everyday.garmin.gadgetbridge import import_database

            try:
                report = await asyncio.to_thread(import_database, path, store)
            except Exception as exc:
                return ToolResult.failure(f"not a readable Gadgetbridge database: {exc}")
            tables = ", ".join(f"{t} {n}" for t, n in report["tables"].items()) or "no known table"
            return _finish(context, f"Gadgetbridge database read (read-only): {tables}; {len(report['days'])} days.\n"
                           + _stored_line(store))
        if source == "connect_export":
            from engine.domains.everyday.garmin.connect import import_export

            report = await asyncio.to_thread(import_export, [path], store)
            text = (f"Garmin Connect export: {report['files']} files read, {report['daily_values']} daily values, "
                    f"{report['activities']} activities, {report['days']} days.")
            if report["skipped"]:
                text += "\nSkipped (not a known export file): " + ", ".join(report["skipped"][:20])
            return _finish(context, text + "\n" + _stored_line(store))
        return ToolResult.failure("source must be usb, folder, file, gadgetbridge or connect_export")

    @staticmethod
    def _summary(results) -> str:
        new = [r for r in results if not r.skipped]
        already = sum(1 for r in results if r.skipped == "already imported")
        other = [r for r in results if r.skipped and r.skipped != "already imported"]
        text = f"{len(new)} files imported, {already} already imported"
        if other:
            text += f", {len(other)} skipped ({'; '.join(r.line() for r in other[:5])})"
        return text
