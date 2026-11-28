"""
sh3d_edit: CarlEgid works inside a Sweet Home 3D home from the chat (owner 2026-11-19). The operations
(engine/formats/cad/sh3d/edit.py) are applied to a NEW file beside the home, "<name> (CarlEgid n).sh3d"
(engine/formats/cad/sh3d/save.py); the home itself is only read, never changed. The result gives the new summary,
the new floor plan (PNG + SVG in the chat's outputs folder) and opens the new home in the 3D viewer of the right panel.

Keyword-only (engine/agents/tool_choice/tool_selector/keywords.py): offered when the request names a .sh3d or
Sweet Home 3D, so every other prompt stays as it was. Through CarlEgid's MCP server when named in
integrations.mcp_serve.tools and allow_modifying (it writes a file).
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from engine.core.i18n import msg
from engine.core.service_views import SettingsView
from engine.tools.files.files import is_sensitive_path
from engine.tools.framework.base import PATH_SCOPE_WRITE, Tool, ToolContext, ToolResult, resolve_target, truncate
from engine.tools.framework.definition import ToolAnnotations

DESCRIPTION = (
    "Edits a Sweet Home 3D home (.sh3d) into a NEW copy beside it; the original never changes. cm, degrees, plan "
    "axes. Pieces by name as inspect_file lists them ('Chair (2)': the second). ops: move {piece, x,y,elevation | "
    "dx,dy,dz}; rotate {piece, angle | by}; resize {piece, width,depth,height | scale}; color {piece, color}; "
    "add_piece {copy_of, x, y} or {x, y, width, depth, height, color} (box); remove_piece {piece}; rename_room "
    "{room, name}; wall {wall: number, height, height_at_end, thickness}; add_wall {x_start, y_start, x_end, y_end}.")

INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "path": {"type": "string", "description": "The .sh3d home"},
        "operations": {"type": "array", "description": "Edits, in order",
                       "items": {"type": "object", "properties": {"op": {"type": "string", "description": "The edit"}},
                                 "required": ["op"]}},
    },
    "required": ["path", "operations"],
}


def operations_list(value) -> list | str:
    """The operations as a list (a JSON string and a single object are accepted), or why not."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError as exc:
            return f"operations is not valid JSON: {exc}"
    if isinstance(value, dict):
        value = [value]
    if not isinstance(value, list) or not value:
        return "operations must be a non-empty list of {op: ...}"
    return value


class Sh3dEditTool(Tool):
    name = "sh3d_edit"
    group = "documents"
    path_scope = PATH_SCOPE_WRITE           # the home is only read; the new copy is written next to it
    description = DESCRIPTION
    input_schema = INPUT_SCHEMA
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return is_sensitive_path(arguments.get("path"), context)

    def permission_summary(self, arguments: dict) -> str:
        operations = arguments.get("operations") if isinstance(arguments.get("operations"), list) else []
        kinds = ", ".join(str(op.get("op")) for op in operations[:8] if isinstance(op, dict))
        return f"sh3d_edit: a new edited copy of {arguments.get('path') or '?'} ({kinds or 'edits'})"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.cad import sh3d
        from engine.formats.cad.sh3d.edit import EditError
        from engine.formats.cad.sh3d.save import edit_home
        from engine.formats.cad.sh3d.xml_splice import SpliceError

        raw = str(arguments.get("path") or "").strip()
        if not raw:
            return ToolResult.failure("path is required")
        path = resolve_target(raw, self.path_base(context))
        if not path.is_file():
            return ToolResult.failure(f"file not found: {path}")
        if not sh3d.is_sh3d_file(path):
            return ToolResult.failure(f"{path.name} is not a Sweet Home 3D home (.sh3d)")
        operations = operations_list(arguments.get("operations"))
        if isinstance(operations, str):
            return ToolResult.failure(operations)
        await context.status(msg("Editing a copy of {name}", name=path.name))
        try:
            target, log = await asyncio.to_thread(edit_home, path, operations)
            home = await asyncio.to_thread(sh3d.read_home, target)
        except (EditError, SpliceError, sh3d.Sh3dError, OSError, UnicodeDecodeError) as exc:
            return ToolResult.failure(f"{path.name} not edited (nothing written): {exc}")
        lines = [f"Edited copy written: {target} (the original {path.name} is unchanged).",
                 *(f"Done: {line}" for line in log), "", sh3d.describe_home(home)]
        files = [target, *await self._plan(home, target, context)]
        services: SettingsView = context.services
        result = ToolResult(truncate("\n".join(lines), services.settings.agent.max_tool_output_chars), files=files)
        return self._with_viewer(result, target, files[1] if len(files) > 1 else None, context)

    @staticmethod
    async def _plan(home, target: Path, context: ToolContext) -> list[Path]:
        """The new floor plan, PNG + SVG in the chat's outputs folder (never replacing an earlier one)."""
        from engine.formats.cad import sh3d
        from engine.security.guards.user_files import free_stem
        from engine.tools.formats.cad import cad_settings
        from engine.tools.formats.fritzing import _stem

        outputs = context.workspace / "outputs"
        outputs.mkdir(parents=True, exist_ok=True)
        stem = free_stem(outputs, f"{_stem(target.stem)}_plan", [".png", ".svg"])
        try:
            png = await asyncio.to_thread(sh3d.render_png, home, outputs / f"{stem}.png",
                                          int(cad_settings(context).preview_px))
            svg = await asyncio.to_thread(sh3d.render_svg, home, outputs / f"{stem}.svg")
        except (OSError, ValueError, MemoryError, ZeroDivisionError):
            return []
        return [png, svg]

    @staticmethod
    def _with_viewer(result: ToolResult, target: Path, plan: Path | None, context: ToolContext) -> ToolResult:
        """The new home opens at once in the 3D viewer of the right panel (the owner watches it change)."""
        from engine.tools.media.model3d import viewer_card

        card = viewer_card(context, [target], target.name, plan, origin="generated")
        if card is not None:
            result.preview = {**card, "kind": "preview", "preview_kind": "model3d", "title": card["name"]}
        return result


__all__ = ["Sh3dEditTool"]
