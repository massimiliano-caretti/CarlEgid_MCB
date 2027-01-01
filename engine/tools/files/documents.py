"""
Tools to produce quality documents reliably.

  - create_document     Markdown (with images) -> docx, pdf, latex, pptx, odt, epub, html
                        through pandoc; the PDF is typeset with LuaLaTeX and the system fonts;
                        in the docx the fonts are applied to the Word styles
  - create_spreadsheet  JSON specification -> Excel (.xlsx) with headers, formulas, chart
  - compile_latex       compiles a .tex source written by the agent (LuaLaTeX, 2 passes)
  - list_fonts          lists the installed fonts (to choose the ones for the documents)

Books, reports, articles, presentations: the agent writes the content in
Markdown (chapters with '#', images with ![caption](path)) and leaves layout
and conversion to this tool.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.base import Tool, ToolContext, ToolResult, delivery_stem, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.code.execution import run_process
from engine.tools.files.tex_language import pandoc_language_args
from engine.sandbox.core import PROFILE_TASK, PURPOSE_SCRIPT, SandboxPlan, bwrap_path, bwrap_works, plan_for, run_sandboxed
from engine.core.platform import spawn
from engine.core.platform.processes import communicate
from engine.core.service_views import SettingsView

HELPERS_DIR = Path(__file__).resolve().parents[2] / "sandbox" / "helpers"
# LuaLaTeX can run Lua code (which writes files anywhere) and write files with \openout:
# these commands are rejected in the sources compiled without permission
UNSAFE_TEX_PATTERN = re.compile(r"\\(directlua|luaexec|latelua|luadirect|luacode|luadirectlua|openout|write18|immediate\s*\\write)")
# Compilation environment: TeX writes only in the current folder ("paranoid") and reads anything but dot files
# ("restricted"). A paranoid READ refused the absolute paths kpathsea itself finds, so luaotfload could not open
# ScriptExtensions.txt and every fontspec document failed, LaTeX and Markdown -> PDF alike (the owner approved "r",
# 2026-11-03); other files are kept out by the sandbox (HOME hidden) or, without one, by UNSANDBOXED_TEX_PATTERN
SAFE_TEX_ENV = {"openout_any": "p", "openin_any": "r", "shell_escape": "f"}
# The regex above is only a first line: \csname directlua\endcsname, catcode or ^^ tricks and \input of another file
# get past it, so the TeX runs (lualatex, pandoc's PDF step) happen in the task sandbox (tex_sandbox). Where no sandbox
# can isolate them, these constructs (they build command names, change the syntax or read other files) are refused too
UNSANDBOXED_TEX_PATTERN = re.compile(r"\\(csname|begincsname|catcode|scantokens|input|include|openin)(?![A-Za-z])|luacode|\^\^")
# Folders of HOME a sandboxed TeX run may read (the user's fonts and personal texmf tree; the rest of HOME is hidden)
TEX_HOME_READABLE = ("~/.fonts", "~/.local/share/fonts", "~/texmf")
# luaotfload's font cache of the sandboxed runs, in the chat's working folder (the user's TEXMFVAR is hidden)
TEX_CACHE_FOLDER = ".texmf-var"
# A font name reaches the LaTeX template raw (-V mainfont=...): TeX special characters are never part of a real one
TEX_SPECIAL_CHARACTERS = re.compile(r"[\\{}%$#^~&]")
SUPPORTED_FORMATS = {"docx": "docx", "pdf": "pdf", "latex": "tex", "pptx": "pptx", "odt": "odt", "epub": "epub", "html": "html", "md": "md"}
DOCUMENT_CLASSES = ("article", "report", "book")
DEFAULT_BODY_FONT = "DejaVu Serif"
DEFAULT_HEADING_FONT = "DejaVu Sans"
# Families of typographic quality shipped with TeX Live (usable in the PDF; for the docx they must be installed)
TEX_FONT_FAMILIES = [
    "TeX Gyre Pagella", "TeX Gyre Termes", "TeX Gyre Bonum", "TeX Gyre Schola", "TeX Gyre Heros",
    "TeX Gyre Adventor", "TeX Gyre Cursor", "Latin Modern Roman", "Latin Modern Sans",
]


# ---------------------------------------------------------------------------
# Sandbox of the TeX runs
# ---------------------------------------------------------------------------

def tex_sandbox(context: ToolContext, folder: Path, readable: list[Path] | None = None) -> SandboxPlan | None:
    """
    The sandbox of a TeX run (lualatex, or pandoc with its PDF engine): the task profile whatever agent.sandbox says
    (Lua code in the source must never reach the user's files), network off, `folder` read-write (with the chat's
    working and scratch folders), HOME hidden except the toolchains, the user's fonts and texmf tree and the existing
    `readable` paths. None when bubblewrap cannot isolate the run here, or when `folder` is HOME or contains it
    (binding it read-write would expose HOME again): the caller then refuses the risky constructs instead.
    """
    if not (bwrap_path() and bwrap_works()):
        return None
    home = Path(os.path.realpath(Path.home()))
    target = Path(os.path.realpath(folder))
    if target == Path(target.anchor) or home == target or home.is_relative_to(target):
        return None
    extra = [Path(os.path.realpath(os.path.expanduser(p))) for p in [*TEX_HOME_READABLE, *(readable or [])]]
    extra = [p for p in extra if p.exists() and not home.is_relative_to(p)]          # never HOME as a whole
    plan = plan_for(context, purpose=PURPOSE_SCRIPT, writable=[target], readable=extra,
                    cwd=target, network=False, profile=PROFILE_TASK, include_project=False)
    return plan if plan.isolated else None


def tex_environment(context: ToolContext) -> dict[str, str]:
    """Environment of a sandboxed TeX run: the paranoid settings plus a writable font cache (fonts load from it)."""
    cache = context.workspace / TEX_CACHE_FOLDER
    cache.mkdir(parents=True, exist_ok=True)
    return {**SAFE_TEX_ENV, "TEXMFVAR": str(cache), "TEXMFCACHE": str(cache)}


MARKDOWN_IMAGE = re.compile(r"!\[[^\]]*\]\(\s*<?([^)\s>]+)")


def markdown_images(markdown: str) -> list[Path]:
    """The existing image files the Markdown references by absolute path (readable inside the TeX sandbox)."""
    found = []
    for raw in MARKDOWN_IMAGE.findall(markdown):
        path = Path(os.path.expanduser(raw))
        if path.is_absolute() and path.is_file():
            found.append(path)
    return found


# ---------------------------------------------------------------------------
# Fonts
# ---------------------------------------------------------------------------

# Font folders of the systems without fontconfig (Windows, macOS), read when fc-list is missing
SYSTEM_FONT_DIRS = ("%WINDIR%\\Fonts", "%LOCALAPPDATA%\\Microsoft\\Windows\\Fonts", "/System/Library/Fonts",
                    "/Library/Fonts", "~/Library/Fonts")
FONT_SUFFIXES = (".ttf", ".otf", ".ttc")
MAX_FONT_FILES = 3000


def _font_families_without_fontconfig() -> list[str]:
    """Windows / macOS without fontconfig: the family names of the system fonts (matplotlib, else Pillow)."""
    try:
        from matplotlib import font_manager

        paths = font_manager.findSystemFonts()
        name_of = lambda path: font_manager.FontProperties(fname=path).get_name()      # noqa: E731
    except ImportError:
        from PIL import ImageFont

        paths = []
        for folder in SYSTEM_FONT_DIRS:
            root = Path(os.path.expanduser(os.path.expandvars(folder)))
            if "%" not in str(root) and root.is_dir():
                paths += [str(p) for p in root.rglob("*") if p.suffix.lower() in FONT_SUFFIXES]
        name_of = lambda path: ImageFont.truetype(path, 12).getname()[0]                # noqa: E731
    families = set()
    for path in paths[:MAX_FONT_FILES]:
        try:
            families.add(name_of(path))
        except Exception:                       # an unreadable font file: skipped
            continue
    return sorted(f for f in families if f)


async def installed_font_families() -> list[str]:
    try:
        process = await spawn.start("fc-list", ":", "family", stdout=asyncio.subprocess.PIPE)    # off the loop
    except FileNotFoundError:                   # no fontconfig (Windows, macOS without Homebrew's fontconfig)
        return await asyncio.to_thread(_font_families_without_fontconfig)
    output, _ = await communicate(process)
    families = {name.strip() for line in output.decode(errors="replace").splitlines() for name in line.split(",")}
    return sorted(f for f in families if f)


async def font_known_to_lualatex(name: str) -> bool:
    """The TeX Live fonts (e.g. TeX Gyre, Latin Modern) are not in fontconfig but LuaLaTeX finds them."""
    try:
        process = await spawn.start(                    # off the loop (PERF1)
            "luaotfload-tool", f"--find={name}", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        )
        output, _ = await communicate(process)          # a stopped turn never leaves luaotfload-tool scanning
    except FileNotFoundError:
        return False
    return "found!" in output.decode(errors="replace")


async def resolve_font(requested: str | None, fallback: str) -> tuple[str, str | None]:
    """Returns (font to use, warning if the requested font does not exist)."""
    if not requested:
        return fallback, None
    if TEX_SPECIAL_CHARACTERS.search(requested):
        return fallback, f"Font '{requested}' is not a valid font name: using '{fallback}'."
    families = await installed_font_families()
    lookup = {f.lower(): f for f in families}
    if requested.lower() in lookup:
        return lookup[requested.lower()], None
    if await font_known_to_lualatex(requested):
        return requested, None
    # Strict similarity: every word of the requested name must appear in the candidate
    words = [w for w in requested.lower().split() if len(w) > 1]
    similar = [f for f in families if all(w in f.lower() for w in words) and "math" not in f.lower()]
    if similar:
        return similar[0], f"Font '{requested}' not found exactly: using '{similar[0]}'."
    return fallback, f"Font '{requested}' is not installed: using '{fallback}'. Use list_fonts to see the available ones."


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

def requested_formats(value) -> list[str]:
    """The formats argument as a list: a list, or one string such as "pdf" or "docx, pdf" (never split into letters)."""
    items = value.split(",") if isinstance(value, str) else value if isinstance(value, list) else []
    return [str(item).strip().lower().lstrip(".") for item in items if str(item).strip()]

class CreateDocumentTool(Tool):
    name = "create_document"
    visual_output = "document"                     # looked at before it is told (loop/visual_check.py)
    visual_repair = True
    group = "documents"
    description = (
        "Creates documents (books, reports, articles, letters, slides) from Markdown with pandoc. Markdown: '# Chapter', "
        "'## Section', lists, tables, $formulas$, ![caption](/abs/path.png); in pptx each '## Title' is a slide; raw "
        "LaTeX is ignored (compile_latex). Missing fonts are replaced. Writes to outputs/ (never over a delivered "
        "file) and returns the paths."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "markdown": {"type": "string", "description": "Content"},
            "filename": {"type": "string", "default": "document", "description": "Name without extension"},
            "formats": {"type": "array", "items": {"type": "string"}, "default": ["docx", "pdf"],
                        "description": f"{', '.join(SUPPORTED_FORMATS)}; others ignored"},
            "title": {"type": "string", "description": "Title"},
            "subtitle": {"type": "string", "description": "Subtitle"},
            "author": {"type": "string", "description": "Author"},
            "body_font": {"type": "string", "default": DEFAULT_BODY_FONT, "description": "Font (list_fonts)"},
            "heading_font": {"type": "string", "default": DEFAULT_HEADING_FONT, "description": "Heading font"},
            "font_size": {"type": "integer", "default": 11, "description": "Points, clamped 6-72 (pdf: 10-12)"},
            "document_class": {"type": "string", "default": "article",
                               "description": "pdf: article, report, book; others: article"},
            "table_of_contents": {"type": "boolean", "description": "Contents"},
            "language": {"type": "string", "default": "it", "description": "Language code"},
        },
        "required": ["markdown"],
    }
    # Never replaces a file the user already received (delivery_stem); pandoc may fetch images given as URLs
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        markdown = str(arguments.get("markdown", ""))
        if not markdown.strip():
            return ToolResult.failure("empty content")
        formats = [f for f in (requested_formats(arguments.get("formats")) or ["docx", "pdf"]) if f in SUPPORTED_FORMATS]
        if not formats:
            return ToolResult.failure(f"invalid formats. Allowed: {', '.join(SUPPORTED_FORMATS)}")

        outputs_dir = context.workspace / "outputs"
        stem = re.sub(r"[^\w\-]+", "_", str(arguments.get("filename") or "document")).strip("_") or "document"
        stem = delivery_stem(context, outputs_dir, stem, [f".{SUPPORTED_FORMATS[f]}" for f in formats])
        source = context.workspace / "scripts" / f"{stem}.md"
        source.write_text(markdown, encoding="utf-8")

        body_font, warn_body = await resolve_font(arguments.get("body_font"), DEFAULT_BODY_FONT)
        heading_font, warn_heading = await resolve_font(arguments.get("heading_font"), DEFAULT_HEADING_FONT)
        try:
            font_size = min(max(int(arguments.get("font_size") or 11), 6), 72)
        except (TypeError, ValueError):
            font_size = 11
        notes = [w for w in (warn_body, warn_heading) if w]
        produced: list[Path] = []
        errors: list[str] = []
        # The PDF step runs LuaLaTeX: in the sandbox when one can isolate it (the Markdown cannot carry raw TeX and
        # the font names are checked, so without one it runs as before)
        pdf_sandbox = tex_sandbox(context, outputs_dir, [source, *markdown_images(markdown)]) if "pdf" in formats else None

        for fmt in formats:
            target = outputs_dir / f"{stem}.{SUPPORTED_FORMATS[fmt]}"
            await context.status(msg("Creating {name}", name=target.name))
            code, output = await self._run_pandoc(context, source, target, fmt, arguments, body_font, heading_font, font_size,
                                                  sandbox=pdf_sandbox if fmt == "pdf" else None)
            if code != 0 or not target.exists():
                errors.append(f"{fmt}: {truncate(output.strip(), 1500)}")
                continue
            if fmt == "docx":
                services: SettingsView = context.services
                styled, styler_output = await run_process(
                    [str(services.settings.agent.python_executable), str(HELPERS_DIR / "docx_styler.py"),
                     str(target), body_font, heading_font, str(font_size)],
                    context.workspace, 120,
                )
                if styled != 0:                  # the document exists, only the fonts were not applied
                    notes.append(f"docx fonts not applied: {truncate(styler_output.strip(), 300)}")
            produced.append(target)

        report = [f"Markdown source: {source}", f"Fonts: body '{body_font}', headings '{heading_font}', {font_size}pt", *notes]
        if produced:
            report.append("Created:\n" + "\n".join(f"- {p}" for p in produced))
        if errors:
            report.append("Errors:\n" + "\n".join(errors))
        return ToolResult("\n".join(report), ok=bool(produced) and not errors, files=produced)

    @staticmethod
    async def _run_pandoc(context, source, target, fmt, arguments, body_font, heading_font, font_size,
                          sandbox: SandboxPlan | None = None) -> tuple[int, str]:
        services: SettingsView = context.services
        pandoc = services.settings.agent.python_executable.parent / "pandoc"
        command = [
            # -raw_tex: the "raw" LaTeX written in the Markdown does not reach the compiler (no \directlua)
            str(pandoc), "-f", "markdown-raw_tex-raw_attribute", str(source), "-o", str(target), "--standalone",
            f"--resource-path={context.workspace}",
            *pandoc_language_args(arguments.get("language"), fmt in {"pdf", "latex"}),   # babel without its .ldf
        ]
        for key in ("title", "subtitle", "author"):
            if arguments.get(key):
                command += ["-M", f"{key}={arguments[key]}"]
        if arguments.get("table_of_contents"):
            command.append("--toc")
        if fmt in {"pdf", "latex"}:
            # -V values reach the LaTeX template as raw TeX: only the classes of the schema
            document_class = arguments.get("document_class") if arguments.get("document_class") in DOCUMENT_CLASSES else "article"
            command += [
                "-V", f"documentclass={document_class}", "-V", f"mainfont={body_font}", "-V", f"sansfont={heading_font}",
                "-V", f"fontsize={font_size}pt", "-V", "geometry:margin=2.5cm", "-V", "colorlinks=true",
            ]
            if document_class == "book":
                command += ["--top-level-division=chapter"]
        if fmt == "pdf":
            command += ["--pdf-engine=lualatex"]
        timeout = services.settings.agent.command_timeout_s
        if sandbox is not None:
            run = await run_sandboxed(sandbox, command, context.workspace, timeout, extra_env=tex_environment(context),
                                      workspace=context.workspace, label="create_document pdf")
            return run.code, run.output
        return await run_process(command, context.workspace, timeout, extra_env=SAFE_TEX_ENV)


class CreateSpreadsheetTool(Tool):
    name = "create_spreadsheet"
    group = "documents"
    description = (
        "Creates an Excel .xlsx in outputs/ (first row: bold header) with optional formulas and a chart; returns the "
        "path."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "sheets": {"type": "array", "description": "Sheets", "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Name"},
                    "rows": {"type": "array", "description": "Rows", "items": {"type": "array"}},
                    "formulas": {"type": "object", "additionalProperties": {"type": "string"},
                                 "description": 'e.g. {"C9": "=SUM(C2:C8)"}'},
                    "chart": {"type": "object", "description": "Chart", "properties": {
                        "type": {"type": "string", "description": "bar, line, pie; others: bar"},
                        "title": {"type": "string", "description": "Title"},
                        "data_col": {"type": "integer", "description": "Value column (2 = B)"}}},
                }}},
            "filename": {"type": "string", "description": "Name"},
        },
        "required": ["sheets"],
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        sheets = arguments.get("sheets")
        if isinstance(sheets, str):
            try:
                sheets = json.loads(sheets)
            except ValueError as exc:
                return ToolResult.failure(f"sheets is not valid JSON: {exc}")
        stem = re.sub(r"[^\w\-]+", "_", str(arguments.get("filename") or "spreadsheet")).strip("_") or "spreadsheet"
        stem = delivery_stem(context, context.workspace / "outputs", stem, [".xlsx"])
        spec = context.workspace / "scripts" / f"{stem}_spec.json"
        spec.write_text(json.dumps({"sheets": sheets}, ensure_ascii=False), encoding="utf-8")
        target = context.workspace / "outputs" / f"{stem}.xlsx"
        services: SettingsView = context.services
        code, output = await run_process(
            [str(services.settings.agent.python_executable), str(HELPERS_DIR / "spreadsheet_builder.py"), str(spec), str(target)],
            context.workspace, 300,
        )
        if code != 0:
            return ToolResult.failure(truncate(output, 3000))
        return ToolResult(f"Spreadsheet created: {target}", files=[target])


class CompileLatexTool(Tool):
    name = "compile_latex"
    visual_output = "document"                     # looked at before it is told (loop/visual_check.py)
    visual_repair = True
    group = "documents"
    path_scope = "file_write"                      # the PDF and the auxiliary files are written next to the source
    description = (
        "Compiles a .tex file into a PDF next to it with LuaLaTeX (fontspec works); Lua and file writing are refused. "
        "Returns the PDF or the log errors."
    )
    input_schema = {
        "type": "object",
        "properties": {"path": {"type": "string", "description": ".tex file"}},
        "required": ["path"],
    }
    # The PDF and the auxiliary files next to the source are replaced without a restore point
    annotations = ToolAnnotations(destructive_hint=True, idempotent_hint=True, open_world_hint=False)

    @staticmethod
    def _source(arguments: dict, context: ToolContext) -> Path:
        source = Path(str(arguments.get("path", "")).strip()).expanduser()
        return source if source.is_absolute() else context.workspace / source

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        if not str(arguments.get("path") or "").strip():
            return []
        return [Path(os.path.realpath(self._source(arguments, context)))]     # relative = working folder, as in run()

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        source = self._source(arguments, context)
        if not source.is_file():
            return ToolResult.failure(f"file not found: {source}")
        text = source.read_text(encoding="utf-8", errors="ignore")
        unsafe = UNSAFE_TEX_PATTERN.search(text)
        if unsafe:
            return ToolResult.failure(f"command not allowed in the LaTeX source: \\{unsafe.group(1)} "
                                      "(Lua code and file writing are disabled for security)")
        sandbox = tex_sandbox(context, source.parent, [context.project_root] if context.project_root else [])
        if sandbox is None:
            risky = UNSANDBOXED_TEX_PATTERN.search(text)
            if risky:
                return ToolResult.failure(f"construct not allowed in the LaTeX source without a sandbox: {risky.group(0)} "
                                          "(it can run Lua code or read other files; bubblewrap is not available here, "
                                          "or the source is directly in the home folder)")
        command = ["lualatex", "-no-shell-escape", "-interaction=nonstopmode", "-halt-on-error", source.name]
        output = ""
        for _ in range(2):                       # second pass for table of contents and references
            if sandbox is not None:
                run = await run_sandboxed(sandbox, command, source.parent, 600, extra_env=tex_environment(context),
                                          workspace=context.workspace, label="compile_latex")
                code, output = run.code, run.output
            else:
                code, output = await run_process(command, source.parent, 600, extra_env=SAFE_TEX_ENV)
            if code != 0:
                errors = [line for line in output.splitlines() if line.startswith("!") or "Error" in line]
                return ToolResult.failure("compilation failed:\n" + "\n".join(errors[:20]) + "\n...\n" + output[-1500:])
        pdf = source.with_suffix(".pdf")
        return ToolResult(f"PDF compiled: {pdf}", files=[pdf])


class ListFontsTool(Tool):
    name = "list_fonts"
    read_only = True
    group = "documents"
    description = "Lists installed font families plus TeX Gyre and Latin Modern (max 300), for create_document."
    input_schema = {
        "type": "object",
        "properties": {"filter": {"type": "string", "description": "Name part, e.g. 'serif'"}},
    }
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        families = await installed_font_families() + TEX_FONT_FAMILIES
        text_filter = str(arguments.get("filter") or "").lower()
        if text_filter:
            families = [f for f in families if text_filter in f.lower()]
        return ToolResult(f"{len(families)} fonts:\n" + "\n".join(families[:300]))
