"""The GraphicsBatchTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.arts.graphics.tools.common import _DesignTool, _json, _out_folder, _path


class GraphicsBatchTool(_DesignTool):
    name = "graphics_batch"
    path_arguments = ("template", "csv")
    description = (
        "Batch designs from a template: an SVG with {{field}} placeholders filled from each row of a CSV (at most "
        "500 rows), one sanitised SVG per row (values XML-escaped; png=true also draws a PNG of each). Writes into a "
        "new folder in the chat's outputs (template and CSV unchanged). Returns the placeholders found, the row "
        "count, the folder and, per row, its files and the placeholders that had no CSV column. One design in "
        "several sizes: graphics_resize.")
    input_schema = {"type": "object", "properties": {
        "template": {"type": "string", "description": "SVG file with {{field}} placeholders"},
        "csv": {"type": "string", "description": "CSV file (UTF-8; first line = the field names)"},
        "name_field": {"type": "string", "description": "CSV column whose value names each file (row number "
                                                        "001, 002... otherwise)"},
        "png": {"type": "boolean", "default": False, "description": "Also draw a PNG of each design"},
        "png_width": {"type": "integer", "minimum": 0,
                      "description": "PNG width in px (omitted or 0: the SVG's own size)"}},
        "required": ["template", "csv"]}
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=False)

    async def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.graphics import DesignError
        from engine.domains.arts.graphics.layout import fill_template, placeholders, template_rows
        from engine.formats.graphics.svg import natural_size, parse_svg, render_png, sanitized, svg_bytes

        template_path, csv_path = _path(arguments, context, "template"), _path(arguments, context, "csv")
        if template_path is None or not template_path.is_file() or csv_path is None or not csv_path.is_file():
            raise DesignError("template (SVG) and csv must be existing files")
        template = svg_bytes(template_path).decode("utf-8", errors="replace")
        fields = placeholders(template)
        rows = template_rows(csv_path.read_text(encoding="utf-8-sig", errors="replace"))
        folder = _out_folder(context, f"{template_path.stem}_batch")
        folder.mkdir(parents=True)
        written, report = [], []
        name_field = str(arguments.get("name_field") or "")
        for number, row in enumerate(rows, start=1):
            text, missing = fill_template(template, row)
            safe, _removed = sanitized(text)
            stem = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in str(row.get(name_field) or ""))[:60] \
                or f"{number:03d}"
            target = folder / f"{stem}.svg"
            if target.exists():
                target = folder / f"{stem}_{number:03d}.svg"
            target.write_text(safe, encoding="utf-8")
            written.append(target)
            entry = {"row": number, "svg": target.name, "missing_fields": missing}
            if arguments.get("png"):
                png = target.with_suffix(".png")
                width = int(arguments.get("png_width") or 0) or None
                scale = (width / natural_size(parse_svg(safe))[0]) if width else None
                await render_png(safe, png, scale=scale)
                written.append(png)
                entry["png"] = png.name
            report.append(entry)
        return ToolResult(_json({"fields": fields, "rows": len(rows), "folder": str(folder), "designs": report}),
                          files=written[:12])
