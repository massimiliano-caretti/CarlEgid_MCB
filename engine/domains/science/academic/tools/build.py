"""The AcademicBuildTool tool."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

from engine.domains.science.academic import latex
from engine.domains.framework import dependencies
from engine.coding.workspace.paths import resolve_code_path
from engine.tools.framework.base import PATH_SCOPE_WRITE, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.media.subtitles import unique_output

from engine.domains.science.academic.tools.common import _agent, _file, _finish, _program, academic_settings
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# Build
# --------------------------------------------------------------------------- #

class AcademicBuildTool(DomainTool):
    name = "academic_build"
    group = "documents"
    path_scope = PATH_SCOPE_WRITE                  # the PDF and the auxiliary files are written next to the source
    description = (
        "Builds a LaTeX paper together with its bibliography and reports the log, or converts it to DOCX. Use it for a "
        "paper with a .bib (for a plain .tex without references compile_latex is enough); check the sources first "
        "with academic_latex_check. to 'pdf': latexmk -norc when installed, else engine + bibtex / biber + engine "
        "twice (shell escape off, Lua and file-writing commands refused; in compile_latex's TeX sandbox "
        "when available). Writes the PDF and the auxiliary files (.aux, .log, .bbl...) next to the main .tex, replacing "
        "those of an earlier build; returns the PDF with the undefined references / citations and overfull boxes of "
        "the log. to 'docx': pandoc --citeproc writes a NEW .docx in the outputs folder. TeX, latexmk, biber and "
        "pandoc are optional programs (availability: doctor / capability discovery)."
    )
    input_schema = {"type": "object", "properties": {
        "path": {"type": "string", "description": "The main .tex file of the paper"},
        "engine": {"type": "string", "enum": ["lualatex", "pdflatex"], "default": "lualatex",
                   "description": "TeX engine of the PDF build"},
        "to": {"type": "string", "default": "pdf",
               "description": "Output format: 'pdf' or 'docx' (any other value builds the PDF)"},
        "csl": {"type": "string", "description": "to 'docx' only: a .csl citation style file (pandoc's own "
                                                 "style when absent)"}},
        "required": ["path"]}
    annotations = ToolAnnotations(open_world_hint=False)

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        raw = str(arguments.get("path") or "").strip()
        return [Path(os.path.realpath(resolve_code_path(raw, context)))] if raw else []

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        try:
            main = _file(arguments.get("path"), context, "main .tex")
            project = await asyncio.to_thread(latex.read_project, main)
        except (OSError, PermissionError) as exc:
            return ToolResult.failure(str(exc))
        if str(arguments.get("to") or "pdf") == "docx":
            return await self._docx(main, project, arguments, context)
        return await self._pdf(main, project, arguments, context)

    async def _pdf(self, main: Path, project: latex.Project, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.tools.code.execution import run_process
        from engine.tools.files.documents import (SAFE_TEX_ENV, UNSAFE_TEX_PATTERN, UNSANDBOXED_TEX_PATTERN,
                                                 tex_environment, tex_sandbox)
        from engine.sandbox.core import run_sandboxed

        services: SettingsView = context.services
        settings = academic_settings(services.settings)
        engine = str(arguments.get("engine") or "lualatex")
        problem = dependencies.require(_agent(), ["tex"], services.settings)
        if problem:
            return ToolResult.failure(problem)
        unsafe = UNSAFE_TEX_PATTERN.search(project.text)
        if unsafe:
            return ToolResult.failure(f"command not allowed in the LaTeX source: \\{unsafe.group(1)} (Lua code and "
                                      "file writing are disabled for security)")
        sandbox = tex_sandbox(context, main.parent, [context.project_root] if context.project_root else [])
        if sandbox is None:
            risky = UNSANDBOXED_TEX_PATTERN.search(project.text)
            if risky:
                return ToolResult.failure(f"construct not allowed in the LaTeX source without a sandbox: "
                                          f"{risky.group(0)} (bubblewrap is not available here, or the paper is "
                                          "directly in the home folder): build it with your own TeX installation")
        environment = tex_environment(context) if sandbox is not None else SAFE_TEX_ENV
        timeout = float(settings.latex_timeout_s)

        async def step(argv: list[str]) -> tuple[int, str]:
            if sandbox is not None:
                run = await run_sandboxed(sandbox, argv, main.parent, timeout, extra_env=environment,
                                          workspace=context.workspace, label=self.name)
                return run.code, run.output or ""
            return await run_process(argv, main.parent, timeout, extra_env=environment)

        used = []
        latexmk = _program(context, "latexmk")
        if latexmk:
            flag = "-lualatex" if engine == "lualatex" else "-pdf"
            command = f'{engine} -no-shell-escape -interaction=nonstopmode -halt-on-error %O %S'
            code, output = await step([latexmk, "-norc", flag, f"-{'lualatex' if engine == 'lualatex' else 'pdflatex'}="
                                       + command, "-interaction=nonstopmode", main.name])
            used.append("latexmk -norc")
        else:
            first = [engine, "-no-shell-escape", "-interaction=nonstopmode", "-halt-on-error", main.name]
            code, output = await step(first)
            used.append(engine)
            if code == 0 and latex.bib_files(project):
                uses_biber = main.with_suffix(".bcf").is_file()
                tool = "biber" if uses_biber else "bibtex"
                if uses_biber and not _program(context, "biber"):
                    return ToolResult.failure(dependencies.require(_agent(), ["biber"], services.settings))
                code, bib_output = await step([tool, main.stem])
                used.append(tool)
                if code != 0:
                    return ToolResult.failure(f"{tool} failed:\n{bib_output[-2000:]}")
            for _ in range(2):
                if code != 0:
                    break
                code, output = await step(first)
        log = main.with_suffix(".log")
        parsed = latex.parse_log(log.read_text(encoding="utf-8", errors="replace"), settings.overfull_min_pt) \
            if log.is_file() else None
        if code != 0:
            errors = [f"{e['file']}:{e['line'] or '?'}: {e['message']}" for e in (parsed or {}).get("errors", [])]
            return ToolResult.failure("build failed (" + " + ".join(used) + "):\n" + "\n".join(errors[:15])
                                      + "\n...\n" + output[-1500:])
        pdf = main.with_suffix(".pdf")
        lines = [f"PDF built with {' + '.join(used)}: {pdf}"]
        if parsed:
            lines.append(f"Log: {len(parsed['undefined'])} undefined references / citations, "
                         f"{len(parsed['overfull'])} overfull boxes >= {settings.overfull_min_pt} pt"
                         + ("; LaTeX asks for another run" if parsed["rerun"] else ""))
            lines += [f"- undefined {i['kind']} '{i['key']}' at {i['file']}:{i['line'] or '?'}"
                      for i in parsed["undefined"][:20]]
            lines += [f"- overfull {b['pt']:.1f} pt at {b['where']}" for b in parsed["overfull"][:10]]
        return _finish(context, "\n".join(lines), [pdf] if pdf.is_file() else [])

    async def _docx(self, main: Path, project: latex.Project, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.tools.code.execution import run_process

        services: SettingsView = context.services
        problem = dependencies.require(_agent(), ["pandoc"], services.settings)
        if problem:
            return ToolResult.failure(problem)
        pandoc = _program(context, "pandoc")
        target = unique_output(context.workspace / "outputs", main.stem, ".docx")
        argv = [pandoc, main.name, "--citeproc", "-o", str(target)]
        for bib in latex.bib_files(project):
            if bib.is_file():
                argv.append(f"--bibliography={bib.name}")
        if arguments.get("csl"):
            try:
                argv.append(f"--csl={_file(arguments['csl'], context, 'CSL style')}")
            except (OSError, PermissionError) as exc:
                return ToolResult.failure(str(exc))
        code, output = await run_process(argv, main.parent, float(academic_settings(
            services.settings).latex_timeout_s))
        if code != 0 or not target.is_file():
            return ToolResult.failure(f"pandoc failed:\n{output[-2000:]}")
        return _finish(context, f"DOCX written with pandoc --citeproc: {target}"
                       + (f"\npandoc said:\n{output[-800:]}" if output.strip() else ""), [target])
