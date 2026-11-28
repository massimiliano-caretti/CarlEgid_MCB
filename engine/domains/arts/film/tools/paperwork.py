"""The FilmPaperworkTool tool."""

from __future__ import annotations

from pathlib import Path

from engine.tools.framework.base import ToolContext, ToolResult

from engine.domains.arts.film.tools.common import (
    _FilmTool,
    _json,
    _output,
    _path,
    _resolver,
    _script,
    _write,
)
from engine.domains.arts.film.tools.schemas_write import (
    PAPERWORK_DESCRIPTION, PAPERWORK_OPERATIONS, PAPERWORK_SCHEMA, WRITE_ANNOTATIONS,
)


# --------------------------------------------------------------------------- #
# Paperwork (writes)
# --------------------------------------------------------------------------- #

PAPERWORK_ACTIONS = ("write_script", "convert_script", "breakdown", "shot_list", "schedule", "call_sheet", "budget",
                     "take_log", "storyboard")


class FilmPaperworkTool(_FilmTool):
    name = "film_paperwork"
    group = "documents"
    path_arguments = ("path", "images")
    description = PAPERWORK_DESCRIPTION
    input_schema = PAPERWORK_SCHEMA
    operations = PAPERWORK_OPERATIONS
    operation_key = "action"
    annotations = WRITE_ANNOTATIONS

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        frames = arguments.get("frames") if isinstance(arguments.get("frames"), list) else []
        images = [str(f.get("image")) for f in frames if isinstance(f, dict) and f.get("image")]
        return super().target_paths({**arguments, "images": images}, context)

    def permission_summary(self, arguments: dict) -> str:
        return f"film_paperwork: {arguments.get('action')} (new files in the outputs folder)"

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.film import FilmError

        action = str(arguments.get("action") or "")
        if action not in PAPERWORK_ACTIONS:
            raise FilmError(f"action must be one of {', '.join(PAPERWORK_ACTIONS)}")
        return getattr(self, f"_{action}")(arguments, context)

    def _stem(self, arguments: dict, default: str) -> str:
        return str(arguments.get("filename") or arguments.get("title") or default)

    def _done(self, result: dict, files: list[Path]) -> ToolResult:
        result["files"] = [str(f) for f in files]
        return ToolResult(_json(result), files=files)

    def _write_script(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.film import FilmError, screenplay

        text = str(arguments.get("text") or "")
        if not text.strip():
            raise FilmError("give the screenplay text in Fountain")
        script = screenplay.parse_fountain(text)
        stem = self._stem(arguments, script.title or "screenplay")
        files = [_write(context, stem, ".fountain", screenplay.write_fountain(script)),
                 _write(context, stem, ".fdx", screenplay.write_fdx(script))]
        return self._done({"scenes": len(script.scenes), "stats": screenplay.stats(script)}, files)

    def _convert_script(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.film import screenplay

        script = _script(arguments, context)
        source = _path(arguments, context, required=False)
        to = str(arguments.get("to") or ("fountain" if source and source.suffix.lower() == ".fdx" else "fdx"))
        text = screenplay.write_fdx(script) if to == "fdx" else screenplay.write_fountain(script)
        stem = self._stem(arguments, source.stem if source else (script.title or "screenplay"))
        return self._done({"scenes": len(script.scenes), "to": to}, [_write(context, stem, f".{to}", text)])

    def _breakdown(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.film import production

        script = _script(arguments, context)
        result = production.breakdown(script)
        stem = self._stem(arguments, (script.title or "screenplay") + "_breakdown")
        markdown = production.markdown_table(
            [{**row, **{k: row.get(k, []) for k in production.CATEGORIES if k != "cast"}} for row in result["scenes"]],
            ["scene", "heading", "length", "cast", "non_speaking_named", "props", "costumes", "vehicles", "sfx",
             "capitalised_to_check"])
        files = [_write(context, stem, ".csv", production.breakdown_csv(result)),
                 _write(context, stem, ".md", f"# Breakdown - {script.title or 'screenplay'}\n\n{markdown}\n")]
        return self._done(result, files)

    def _shot_list(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.film import production

        result = production.shot_list(list(arguments.get("shots") or []))
        stem = self._stem(arguments, "shot_list")
        markdown = f"# Shot list\n\n{production.markdown_table(result['shots'])}\n\nTotal: {result['total']} " \
                   f"({result['setups']} setups)\n"
        files = [_write(context, stem, ".csv", production.rows_csv(result["shots"])),
                 _write(context, stem, ".md", markdown)]
        return self._done(result, files)

    def _schedule(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.film import production

        script = _script(arguments, context)
        pages = float(arguments.get("max_pages_per_day") or 5)
        result = production.schedule(script, int(round(pages * 8)), str(arguments.get("start_date") or ""),
                                     arguments.get("work_days"), str(arguments.get("order") or "location"))
        rows = [{"day": d["day"], "date": d.get("date", ""), "scene": s["scene"], "heading": s["heading"],
                 "pages": s["length"], "cast": s["cast"]} for d in result["days"] for s in d["scenes"]]
        stem = self._stem(arguments, (script.title or "screenplay") + "_schedule")
        markdown = f"# Shooting schedule - {script.title or 'screenplay'}\n\n{production.markdown_table(rows)}\n"
        files = [_write(context, stem, ".csv", production.rows_csv(rows)), _write(context, stem, ".md", markdown)]
        return self._done(result, files)

    def _call_sheet(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.film import production

        info = arguments.get("info") if isinstance(arguments.get("info"), dict) else {}
        day = None
        if arguments.get("path") or arguments.get("text"):
            script = _script(arguments, context)
            pages = float(arguments.get("max_pages_per_day") or 5)
            plan = production.schedule(script, int(round(pages * 8)), str(arguments.get("start_date") or ""),
                                       arguments.get("work_days"), str(arguments.get("order") or "location"))
            wanted = int(arguments.get("day") or info.get("day") or 1)
            day = next((d for d in plan["days"] if d["day"] == wanted), None)
            info.setdefault("production", script.title)
        markdown, sections = production.call_sheet(info, day)
        stem = self._stem(arguments, f"call_sheet_day_{(day or {}).get('day') or info.get('day') or 1}")
        md = _write(context, stem, ".md", markdown)
        pdf = production.text_pdf(sections, _output(context, stem, ".pdf"))
        missing = markdown.count("TBD")
        return self._done({"day": day, "fields_to_be_decided": missing,
                           "note": "TBD marks what the user still has to give: never fill it in by guessing"},
                          [md, pdf])

    def _budget(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.film import production

        result = production.budget(list(arguments.get("lines") or []), float(arguments.get("contingency_pct", 10)),
                                   str(arguments.get("currency") or "EUR"))
        stem = self._stem(arguments, "budget")
        markdown = (f"# Budget ({result['currency']})\n\n{production.markdown_table(result['lines'])}\n\n"
                    f"Subtotal: {result['subtotal']:.2f}  \nContingency {result['contingency_pct']:g}%: "
                    f"{result['contingency']:.2f}  \n**Total: {result['total']:.2f}**\n")
        files = [_write(context, stem, ".csv", production.rows_csv(result["lines"])),
                 _write(context, stem, ".md", markdown)]
        return self._done(result, files)

    def _take_log(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.film import production

        result = production.take_log(list(arguments.get("takes") or []), arguments.get("fps") or "25")
        return self._done(result, [_write(context, self._stem(arguments, "take_log"), ".csv",
                                          production.rows_csv(result["takes"]))])

    def _storyboard(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.film import FilmError, production

        frames = [f for f in (arguments.get("frames") or []) if isinstance(f, dict)]
        if not frames:
            raise FilmError("give the frames: [{image, shot, size, movement, duration_s, caption}]")
        resolve = _resolver(context)
        prepared = [{**f, "image": resolve(str(f["image"])) if f.get("image") else None} for f in frames[:400]]
        title = str(arguments.get("title") or "Storyboard")
        target = production.storyboard_pdf(prepared, _output(context, self._stem(arguments, "storyboard"), ".pdf"),
                                           title, int(arguments.get("columns") or 2), int(arguments.get("rows") or 3))
        total = sum(float(f.get("duration_s") or 0) for f in frames)
        return self._done({"frames": len(prepared), "without_image": sum(1 for f in prepared if not f["image"]),
                           "total_duration_s": round(total, 2)}, [target])
