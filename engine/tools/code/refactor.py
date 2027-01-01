"""
Structured refactors across files (never a text search-and-replace of code).

  refactor action=rename            symbol at path:line[:column] (or by unique name) -> new_name, with the language
                                    server (prepareRename + rename) or, for Python without a server, jedi's
                                    refactoring; refused for other languages without a server
  refactor action=change_signature  add / remove / rename ONE parameter of a function: call sites from references
                                    (language server or jedi), the plan is shown with every call site; refused when a
                                    call site is unclear (*args / spread / not parseable) or the parameter is still used
  refactor action=move              rename / move a file with the import updates: language server
                                    workspace/willRenameFiles, or for Python the import statements rewritten through
                                    the AST (refused when a plain dotted `import pkg.mod` is used)

Every action builds one EditPlan (engine/coding/lsp/edits.py): preview=true only shows the diff. Applying it:
  - refused when ambiguous (several symbols with the name), when the server cannot rename the position, when a file
    outside the project would change, or when a file changed since the chat read it (file_versions)
  - the originals go into the turn's restore point first: ONE undo_changes reverts every file
  - each file is written atomically; a failure puts back the files already written
  - the verification session (if any) is told about every changed file
  - post-check: after a rename the old name is searched in CODE only (comments and strings skipped) and the possible
    leftovers are listed
"""

from __future__ import annotations

import asyncio
import keyword
import logging
import os
import re
from pathlib import Path

from engine.coding.workspace.checkpoints import record_before_change
from engine.coding.lsp.edits import (EditPlan, EditPlanError, add_file_rename, apply_plan, plan_from_texts,
                                     plan_from_workspace_edit)
from engine.coding.lsp.navigation import (Target, jedi_definitions, lsp_definitions, position_target,
                                          text_definitions)
from engine.coding.lsp.protocol import LspError
from engine.coding.lsp.servers import language_for_path
from engine.coding.workspace.paths import display_path, is_freely_writable, resolve_code_path
from engine.core.i18n import msg
from engine.tools.framework.base import PROJECT_EDITS, Tool, ToolContext, ToolResult, truncate
from engine.tools.code.intel import client_for, project_root_for
from engine.tools.code.refactor_schema import (REFACTOR_ANNOTATIONS, REFACTOR_DESCRIPTION, REFACTOR_OPERATIONS,
                                               REFACTOR_SCHEMA)
from engine.tools.code.refactor_signature import (  # noqa: F401  (re-exported: the tool's import path)
    CallSite, Signature, _apply_edits, _body_end_line, _call_insertion, _call_removal, _insertion_point,
    _param_name, _removal_span, _rename_keyword, _signature)
from engine.tools.code.refactor_support import (  # noqa: F401  (re-exported; tests patch _jedi_rename_plan here)
    IDENTIFIER, MAX_CALL_SITES_SHOWN, MAX_LEFTOVERS, PARAM_MODIFIERS, PYTHON_SUFFIXES, TYPE_FIRST_LANGUAGES, Engine,
    RefactorRefused, _int, _is_python, _jedi_references, _jedi_rename_plan, _line_column, _module_leftovers,
    _module_name, _python_move_plan, _rel, _source, _suffix_set, _text_at, leftover_report)
from engine.tools.files.files import is_sensitive_path
from engine.core.service_views import PermissionsSandbox, SettingsView

logger = logging.getLogger(__name__)


class RefactorTool(Tool):
    name = "refactor"
    project_writes = PROJECT_EDITS        # changes the project's files in place (engine/agents/delegation/writers.py)
    group = "files"
    path_scope = "file_write"
    path_arguments = ("path", "new_path")
    description = REFACTOR_DESCRIPTION
    input_schema = REFACTOR_SCHEMA
    operations = REFACTOR_OPERATIONS
    operation_key = "action"
    annotations = REFACTOR_ANNOTATIONS

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        for key in ("path", "new_path"):
            raw = str(arguments.get(key) or "").strip()
            if raw:
                target = resolve_code_path(raw, context)
                if is_sensitive_path(str(target)) or not is_freely_writable(target, context):
                    return True
        return False

    def permission_summary(self, arguments: dict) -> str:
        what = arguments.get("new_path") or arguments.get("new_name") or arguments.get("operation") or ""
        return msg("Refactor ({action}) {target} -> {what}", action=arguments.get("action") or "?",
                   target=arguments.get("symbol") or arguments.get("path") or "?", what=what)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        action = str(arguments.get("action") or "")
        try:
            if action == "rename":
                return await self._rename(arguments, context)
            if action == "change_signature":
                return await self._change_signature(arguments, context)
            if action == "move":
                return await self._move(arguments, context)
            return ToolResult.failure("action must be rename, change_signature or move")
        except RefactorRefused as exc:
            return ToolResult.failure(f"refactor refused: {exc}")
        except EditPlanError as exc:
            return ToolResult.failure(f"refactor not applied: {exc}")
        except UnicodeDecodeError as exc:                # a source file that is not UTF-8: nothing was written
            return ToolResult.failure(f"refactor refused: a file is not UTF-8 text ({exc.reason}): edit it by hand")

    # ------------------------------------------------------------------ shared
    def _root(self, context: ToolContext, path: Path | None) -> Path:
        return project_root_for(path, context) if path is not None else context.code_root.resolve()

    async def _locate(self, arguments: dict, context: ToolContext, root: Path) -> Target:
        symbol = str(arguments.get("symbol") or "").strip()
        if symbol and not re.fullmatch(r"[A-Za-z_$][\w$.]*", symbol):
            raise RefactorRefused("invalid symbol: give a name like 'load' or 'Class.method'")
        raw_path = str(arguments.get("path") or "").strip()
        line = _int(arguments.get("line"))
        column = _int(arguments.get("column"))
        file = resolve_code_path(raw_path, context) if raw_path else None
        if file is not None and not file.is_file():
            raise RefactorRefused(f"file not found: {raw_path}")
        if file is not None and line:
            target = position_target(file, line, column, symbol)
            if target is None:
                raise RefactorRefused(f"'{symbol or 'a symbol'}' is not on line {line} of {display_path(file, context)}: "
                                      "read the file and give the exact line (and column)")
            return target
        if not symbol:
            raise RefactorRefused("give the symbol name, or the file path and line of the symbol")
        candidates: list[Target] = []
        client, _ = await client_for(file or root, context)
        if client is not None:
            try:
                candidates = await lsp_definitions(client, root, symbol)
            except LspError as exc:
                logger.info("workspace/symbol failed: %s", exc)
        if not candidates and (file is None or _is_python(file)):
            try:
                candidates = await asyncio.to_thread(jedi_definitions, root, symbol)
            except Exception as exc:                              # jedi missing or failing
                logger.info("jedi search failed: %s", exc)
        if not candidates:
            language = language_for_path(file) if file is not None else None
            candidates = await asyncio.to_thread(text_definitions, root, symbol, _suffix_set(language) or None)
        if file is not None:
            candidates = [c for c in candidates if c.path.resolve() == file.resolve()]
        unique = {(str(c.path.resolve()), c.line): c for c in candidates}
        candidates = list(unique.values())
        if not candidates:
            raise RefactorRefused(f"no definition of '{symbol}' found" + (f" in {raw_path}" if raw_path else "") +
                                  ": give the file path and line of the symbol")
        if len(candidates) > 1:
            listing = "\n".join(f"  - {c.where(root)}: {c.code[:100]}" for c in candidates[:12])
            raise RefactorRefused(f"ambiguous: {len(candidates)} definitions named '{symbol}':\n{listing}\n"
                                  "Call refactor again with path and line of the one you mean.")
        return candidates[0]

    async def _engine(self, target: Target, context: ToolContext, need: str = "rename") -> Engine:
        client, language = await client_for(target.path, context)
        if client is not None and client.supports(need):
            return Engine("lsp", client, f"lsp ({client.name})")
        if _is_python(target.path):
            try:
                import jedi  # noqa: F401
            except ImportError:
                raise RefactorRefused("no Python language server and jedi is not installed: cannot refactor precisely "
                                      "(refusing a text replace)") from None
            return Engine("jedi", None, "jedi")
        from engine.coding.lsp.servers import candidates as server_candidates
        hints = [f"{s.name}: {s.install}" for s in server_candidates(language or "", None) if s.install][:2]
        raise RefactorRefused(
            f"no language server for {language or target.path.suffix} files is installed or running, so the refactor "
            "cannot be computed precisely (a text replace could break code and is not done)."
            + (" Install one, e.g. " + "; ".join(hints) if hints else "")
            + ". Otherwise edit the occurrences one by one (code_navigation action=references lists them).")

    def _check_plan(self, plan: EditPlan, context: ToolContext, root: Path) -> None:
        if plan.empty:
            raise RefactorRefused("the refactor changes nothing (already done, or nothing found)")
        allowed = [root.resolve(), context.workspace.resolve()]
        if context.project_root:
            allowed.append(Path(context.project_root).resolve())
        outside = [p for p in plan.files() if not any(p.resolve() == a or p.resolve().is_relative_to(a) for a in allowed)]
        if outside:
            raise RefactorRefused("it would change files outside the project (a library or another folder?): "
                                  + ", ".join(str(p) for p in outside[:5]))
        from engine.coding.workspace.protected_paths import write_problem
        protected = [p for p in plan.files() if write_problem(p, context)]
        if protected:                                        # CarlEgid's own folders: never, whatever the permission
            raise RefactorRefused(write_problem(protected[0], context) or "CarlEgid's own folder")
        sensitive = [p for p in plan.files() if is_sensitive_path(str(p))]
        if sensitive:
            raise RefactorRefused("it would change sensitive files: " + ", ".join(p.name for p in sensitive[:5]))
        self._check_path_rules(plan, context, root)
        for path in plan.files():
            services: PermissionsSandbox = context.services
            problem = services.file_reads.changed_since_read(context.conversation_id, path)
            if problem:
                raise RefactorRefused(f"{_rel(path, root)}: {problem}")

    def _check_path_rules(self, plan: EditPlan, context: ToolContext, root: Path) -> None:
        """
        The user's path rules on EVERY file of the plan (the permission step saw only path / new_path): a deny refuses
        the refactor, an ask too (the dialog cannot be shown file by file: those files are edited with edit_file).
        """
        store = getattr(context.services, "path_rules", None)
        if store is None:
            return
        from engine.security.permissions.path_rules import ACTION_ALLOW, match_rule
        try:
            rules = store.rules_for(context)
        except Exception as exc:                        # fails closed: a deny rule that cannot be read still holds
            logger.warning("Path rules for the refactor not read: %s", exc)
            raise RefactorRefused("the user's permission rules could not be read, so the files of the refactor "
                                  "cannot be checked against them: change them with edit_file instead") from exc
        if not rules:
            return
        for path in plan.files():
            decision = match_rule(rules, self.path_scope, Path(os.path.realpath(path)), context.project_root)
            if decision is not None and decision.action != ACTION_ALLOW:
                raise RefactorRefused(
                    f"{_rel(path, root)} is covered by a permission rule of the user ({decision.action} "
                    f"{decision.rule.scope} '{decision.rule.path}'): the refactor would change it without asking. "
                    + ("Do not change that file." if decision.action == "deny" else "Change it with edit_file instead."))

    async def _syntax_guard(self, plan: EditPlan, context: ToolContext) -> None:
        """Edit-time syntax guard (engine/coding/workspace/edit_guard.py) on every file the plan changes: all or nothing."""
        from engine.coding.workspace.edit_guard import guard_async

        for path in plan.files():
            change = plan.changes[path]
            if change.after is None:
                continue
            refusal = await guard_async(path, change.before, change.after, context)
            if refusal:
                raise RefactorRefused(refusal.replace("The edit was not applied", "The refactor was not applied"))

    async def _apply(self, plan: EditPlan, context: ToolContext, engine: Engine | None) -> list[Path]:
        from engine.coding.verification import session_for

        files = plan.files()
        await self._syntax_guard(plan, context)       # nothing is written when a file would no longer parse
        # Deletion guard: a language server's edit may DELETE files or rename onto an existing one (overwrite); a rename
        # inside the project keeps the content and is not asked. Deletes need the explicit confirmation naming them.
        from engine.security.guards.user_files import guard_enabled
        moved_away = {old for old, _ in plan.renames}
        renamed_onto = {new for _, new in plan.renames}
        lost = [change.path for change in plan.changes.values() if change.before is not None and change.before != change.after
                and ((change.after is None and change.path not in moved_away) or change.path in renamed_onto)]
        if lost and guard_enabled(context.services):
            from engine.security.guards.tool_deletes import confirm_tool_delete
            refusal = await confirm_tool_delete(self, {"refactor_deletes": [str(p) for p in lost]}, context,
                                                [str(p) for p in lost], approved_paths=lost)
            if refusal is not None:
                raise RefactorRefused(refusal.output.removeprefix("ERROR: "))
        session = session_for(context)
        if session is not None:
            try:
                await session.before_edit([p for p in files if p.exists()])
            except Exception as exc:
                logger.warning("Verification snapshot before the refactor failed: %s", exc)
        services: PermissionsSandbox = context.services
        reads = services.file_reads
        changed = await asyncio.to_thread(
            apply_plan, plan,
            record_original=lambda path, text: record_before_change(context, path, text),
            record_version=lambda path, data: reads.record(context.conversation_id, path, data),
            forget=lambda paths: reads.forget(context.conversation_id, paths))
        if session is not None:
            for path in changed:
                try:
                    session.note_edit(path)
                except Exception as exc:
                    logger.warning("Verification bookkeeping after the refactor failed: %s", exc)
        if engine is not None and engine.client is not None:
            created = [p for p in changed if plan.changes[p].before is None]
            deleted = [p for p in changed if plan.changes[p].after is None]
            modified = [p for p in changed if p not in created and p not in deleted]
            try:
                await engine.client.files_changed(modified, created, deleted)
            except Exception as exc:
                logger.debug("Client not notified of the refactored files: %s", exc)
        return changed

    def _result(self, header: str, plan: EditPlan, root: Path, context: ToolContext, preview: bool,
                changed: list[Path], extra: str = "") -> ToolResult:
        files = plan.files()
        listing = ", ".join(_rel(p, root) for p in files[:12]) + (f" (+{len(files) - 12} more)" if len(files) > 12 else "")
        parts = [("PREVIEW (nothing written): " if preview else "") + header, f"Files: {listing}", plan.diff(root)]
        if extra:
            parts.append(extra)
        if not preview:
            parts.append("Restore point saved: undo_changes reverts all these files at once.")
        else:
            parts.append("Call refactor again without preview to apply it.")
        services: SettingsView = context.services
        result = ToolResult(truncate("\n".join(p for p in parts if p), services.settings.agent.max_tool_output_chars))
        result.changed_files = list(changed)
        return result

    # ------------------------------------------------------------------ rename
    def _validate_name(self, new_name: str, path: Path, old: str) -> None:
        if not new_name or not IDENTIFIER.fullmatch(new_name):
            raise RefactorRefused(f"invalid new_name {new_name!r}: give a plain identifier")
        if new_name == old:
            raise RefactorRefused("new_name is the same as the current name")
        if _is_python(path) and keyword.iskeyword(new_name):
            raise RefactorRefused(f"{new_name!r} is a Python keyword")

    async def _rename_plan(self, target: Target, new_name: str, engine: Engine, root: Path) -> tuple[EditPlan, Engine]:
        if engine.kind == "lsp":
            client = engine.client
            try:
                prepared = await client.prepare_rename(target.path, target.line, target.column)
                if prepared is None:
                    raise RefactorRefused(f"{client.name} says '{target.name}' at {target.where(root)} cannot be renamed "
                                          "(not a renamable symbol, or defined outside the project)")
                if prepared.get("supported") and prepared.get("range") is not None:
                    found = _text_at(prepared["range"])
                    if found and found != target.name and not found.endswith(f".{target.name}"):
                        raise RefactorRefused(f"the position {target.where(root)} is the symbol '{found}', not "
                                              f"'{target.name}': give the exact line and column")
                edit = await client.rename(target.path, target.line, target.column, new_name)
            except LspError as exc:
                if not _is_python(target.path):
                    raise RefactorRefused(f"{client.name} failed: {exc}") from exc
                logger.info("LSP rename failed (%s): trying jedi", exc)
                return await self._rename_plan(target, new_name, Engine("jedi", None, "jedi"), root)
            if not edit:
                raise RefactorRefused(f"{client.name} returned no edit for '{target.name}'")
            return plan_from_workspace_edit(edit, client.position_encoding, client.document_version), engine
        return await asyncio.to_thread(_jedi_rename_plan, target, new_name, root), engine

    async def _rename(self, arguments: dict, context: ToolContext) -> ToolResult:
        raw = str(arguments.get("path") or "").strip()
        root = self._root(context, resolve_code_path(raw, context) if raw else None)
        target = await self._locate(arguments, context, root)
        new_name = str(arguments.get("new_name") or "").strip()
        self._validate_name(new_name, target.path, target.name)
        engine = await self._engine(target, context)
        plan, engine = await self._rename_plan(target, new_name, engine, root)
        self._check_plan(plan, context, root)
        preview = bool(arguments.get("preview"))
        changed = [] if preview else await self._apply(plan, context, engine)
        header = (f"Renamed '{target.name}' -> '{new_name}' (defined at {target.where(root)}) [engine: {engine.label}]: "
                  f"{plan.edit_count() or len(plan.files())} edits in {len(plan.files())} files")
        check = "" if preview else await asyncio.to_thread(leftover_report, root, target.name, target.path)
        return self._result(header, plan, root, context, preview, changed, check)

    # ------------------------------------------------------------------ change signature
    async def _change_signature(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "")
        if operation not in ("add", "remove", "rename"):
            raise RefactorRefused("operation must be add, remove or rename")
        parameter = str(arguments.get("parameter") or "").strip()
        if not parameter:
            raise RefactorRefused("give the parameter (its name; for add it may include a type)")
        raw = str(arguments.get("path") or "").strip()
        root = self._root(context, resolve_code_path(raw, context) if raw else None)
        target = await self._locate(arguments, context, root)
        engine = await self._engine(target, context, "references")
        language = language_for_path(target.path) or ""
        text = _source(target.path)
        signature = _signature(text, target, language)
        call_sites, others = await self._call_sites(target, engine, root, context)
        preview = bool(arguments.get("preview"))
        python = _is_python(target.path)
        method = python and bool(signature.names) and signature.names[0] in ("self", "cls")

        if operation == "rename":
            new_name = str(arguments.get("new_name") or "").strip()
            self._validate_name(new_name, target.path, parameter)
            if parameter not in signature.names:
                raise RefactorRefused(f"{target.name}() has no parameter '{parameter}' (parameters: {', '.join(signature.names)})")
            index = signature.names.index(parameter)
            begin = signature.spans[index][0] + signature.name_offsets[index]
            line, column = _line_column(text, begin)
            param_target = Target(target.path, line, column, parameter, source=target.source)
            if engine.kind == "lsp" and not engine.client.supports("rename"):
                if not python:
                    raise RefactorRefused(f"{engine.client.name} cannot rename: rename the parameter by hand")
                rename_engine = Engine("jedi", None, "jedi")
            else:
                rename_engine = engine
            plan, rename_engine = await self._rename_plan(param_target, new_name, rename_engine, root)
            texts = {p: c.after for p, c in plan.changes.items() if c.after is not None}
            rows = []
            if python:                                            # keyword arguments at the call sites
                for site in call_sites:
                    current = texts.get(site.path)
                    if current is None:
                        current = _source(site.path)
                    updated, row = _rename_keyword(current, site, parameter, new_name)
                    if updated != current:
                        texts[site.path] = updated
                        rows.append(row)
            plan = plan_from_texts(texts)
            self._check_plan(plan, context, root)
            changed = [] if preview else await self._apply(plan, context, rename_engine)
            header = (f"Parameter '{parameter}' of {target.name}() renamed to '{new_name}' [engine: {rename_engine.label}]; "
                      f"{len(call_sites)} call site(s), {len(rows)} with the keyword updated")
            check = "" if preview else await asyncio.to_thread(leftover_report, root, f"{parameter}", target.path,
                                                               keyword_only=True)
            return self._result(header, plan, root, context, preview, changed, check)

        edits: list[tuple[Path, int, int, str]] = []
        rows: list[str] = []
        if operation == "add":
            name_match = IDENTIFIER.search(parameter)
            name = name_match.group(0) if name_match else parameter
            if name in signature.names:
                raise RefactorRefused(f"{target.name}() already has a parameter '{name}'")
            default = str(arguments.get("default") or "").strip()
            value = str(arguments.get("value") or "").strip()
            if not default and not value:
                raise RefactorRefused("give default (call sites stay as they are) or value (added at every call site)")
            if not default and not python and any("=" in t or t.rstrip().endswith("?") for t in signature.texts):
                raise RefactorRefused(f"{target.name}() has optional parameters, so a positional argument appended at the "
                                      "call sites could bind to the wrong one: give a default instead")
            param_text = parameter
            if default:
                param_text = f"{parameter}={default}" if python and ":" not in parameter else f"{parameter} = {default}"
            position, prefix, suffix = _insertion_point(signature, text, python, bool(default))
            edits.append((target.path, position, position, f"{prefix}{param_text}{suffix}"))
            if not default:
                for site in call_sites:
                    insertion = _call_insertion(site, f"{name}={value}" if python else value)
                    if insertion is None:
                        raise RefactorRefused(f"call site {site.where(root)} cannot be updated safely (spread / unclear "
                                              f"arguments): {site.code[:100]}")
                    edits.append(insertion)
                    rows.append(f"  {site.where(root)}: {site.code[:100]}")
            header = (f"Parameter '{name}' added to {target.name}() [engine: {engine.label}]; "
                      + (f"default {default}: {len(call_sites)} call site(s) unchanged" if default
                         else f"argument {value} added to {len(call_sites)} call site(s)"))
        else:
            if parameter not in signature.names:
                raise RefactorRefused(f"{target.name}() has no parameter '{parameter}' (parameters: {', '.join(signature.names)})")
            index = signature.names.index(parameter)
            raw_param = signature.texts[index]
            if raw_param.lstrip().startswith("*") or raw_param.strip() in ("/", "*") or "..." in raw_param:
                raise RefactorRefused(f"'{raw_param.strip()}' is a variadic / marker parameter: remove it by hand")
            uses = await self._parameter_uses(target, signature, index, text, engine, root)
            if uses:
                raise RefactorRefused(f"parameter '{parameter}' is still used in the body of {target.name}() at line(s) "
                                      f"{', '.join(str(u) for u in uses[:10])}: change the body first")
            begin, end = _removal_span(signature.spans, index)
            edits.append((target.path, begin, end, ""))
            positional_index = index
            star = next((i for i, t in enumerate(signature.texts) if t.lstrip().startswith("*")), None)
            keyword_only = python and star is not None and index > star
            unclear = []
            for site in call_sites:
                offset = 1 if method and site.attribute_call else 0
                removal = _call_removal(site, parameter, None if keyword_only else positional_index - offset, python)
                if removal == "unclear":
                    unclear.append(site)
                elif removal is not None:
                    edits.append(removal)
                    rows.append(f"  {site.where(root)}: {site.code[:100]}")
            if unclear:
                listing = "\n".join(f"  - {s.where(root)}: {s.code[:100]}" for s in unclear[:10])
                raise RefactorRefused(f"{len(unclear)} call site(s) pass arguments in a way that cannot be updated safely "
                                      f"(*args / **kwargs / spread):\n{listing}\nUpdate them by hand first.")
            header = (f"Parameter '{parameter}' removed from {target.name}() [engine: {engine.label}]; "
                      f"argument removed at {len(rows)} of {len(call_sites)} call site(s)")
        plan = plan_from_texts(_apply_edits(edits))
        self._check_plan(plan, context, root)
        changed = [] if preview else await self._apply(plan, context, engine)
        extra = []
        if rows:
            extra.append("Call sites changed:\n" + "\n".join(rows[:MAX_CALL_SITES_SHOWN])
                         + (f"\n  ... {len(rows) - MAX_CALL_SITES_SHOWN} more" if len(rows) > MAX_CALL_SITES_SHOWN else ""))
        if others:
            extra.append("References that are not calls (left unchanged, check them): "
                         + "; ".join(f"{o.where(root)}: {o.code[:60]}" for o in others[:8]))
        return self._result(header, plan, root, context, preview, changed, "\n".join(extra))

    async def _references(self, target: Target, engine: Engine, root: Path) -> list[Target]:
        if engine.kind == "lsp":
            try:
                found = await engine.client.references(target.path, target.line, target.column, include_declaration=False)
                return [Target(loc.path, loc.line, loc.column, target.name, source="lsp") for loc in found]
            except LspError as exc:
                if not _is_python(target.path):
                    raise RefactorRefused(f"{engine.client.name} failed to find the references: {exc}") from exc
        return await asyncio.to_thread(_jedi_references, target, root)

    async def _call_sites(self, target: Target, engine: Engine, root: Path, context: ToolContext):
        references = await self._references(target, engine, root)
        calls, others = [], []
        cache: dict[Path, str] = {}
        for reference in references:
            if reference.path.resolve() == target.path.resolve() and reference.line == target.line:
                continue                                         # the definition itself
            text = cache.get(reference.path)
            if text is None:
                try:
                    text = cache[reference.path] = _source(reference.path)
                except (OSError, UnicodeDecodeError):
                    continue
            site = CallSite.at(reference, text, target.name)
            if site is None:
                continue
            (calls if site.open_index is not None else others).append(site)
        return calls, others

    async def _parameter_uses(self, target: Target, signature: "Signature", index: int, text: str, engine: Engine,
                              root: Path) -> list[int]:
        begin = signature.spans[index][0] + signature.name_offsets[index]
        line, column = _line_column(text, begin)
        param = Target(target.path, line, column, signature.names[index], source=target.source)
        try:
            references = await self._references(param, engine, root)
        except RefactorRefused:
            raise
        body_end = _body_end_line(text, target, _is_python(target.path))
        return sorted({r.line for r in references if r.path.resolve() == target.path.resolve()
                       and not (r.line == line and r.column == column) and line <= r.line <= body_end})

    # ------------------------------------------------------------------ move
    async def _move(self, arguments: dict, context: ToolContext) -> ToolResult:
        raw_old = str(arguments.get("path") or "").strip()
        raw_new = str(arguments.get("new_path") or "").strip()
        if not raw_old or not raw_new:
            raise RefactorRefused("give path (the file to move) and new_path")
        old = resolve_code_path(raw_old, context)
        new = resolve_code_path(raw_new, context)
        if not old.is_file():
            raise RefactorRefused(f"file not found: {raw_old}")
        if new.exists():
            raise RefactorRefused(f"{raw_new} already exists")
        if new.suffix.lower() != old.suffix.lower():
            raise RefactorRefused("the new path must keep the file extension")
        root = self._root(context, old)
        client, language = await client_for(old, context)
        engine: Engine | None = None
        blockers: list[str] = []
        if client is not None and client.supports("willRenameFiles"):
            try:
                edit = await client.will_rename_files(old, new)
            except LspError as exc:
                if not _is_python(old):
                    raise RefactorRefused(f"{client.name} failed: {exc}") from exc
                edit = None
            if edit is not None:
                plan = add_file_rename(plan_from_workspace_edit(edit, client.position_encoding, client.document_version),
                                       old, new)
                engine = Engine("lsp", client, f"lsp ({client.name})")
        if engine is None:
            if not _is_python(old):
                raise RefactorRefused(
                    f"no language server supporting file renames (workspace/willRenameFiles) is available for "
                    f"{language or old.suffix} files, so the imports cannot be updated precisely. Move the file with "
                    "run_shell and fix the imports by hand, or install a server.")
            if old.name == "__init__.py":
                raise RefactorRefused("moving a package's __init__.py is not supported: move the package folder by hand")
            plan, blockers = await asyncio.to_thread(_python_move_plan, root, old, new)
            engine = Engine("python-ast", None, "python imports (ast)")
            if blockers:
                listing = "\n".join(f"  - {b}" for b in blockers[:10])
                raise RefactorRefused("some imports cannot be updated without changing the code that uses them "
                                      f"(plain dotted `import package.module`):\n{listing}\n"
                                      "Change them to `from package import module` first, or use a language server.")
        self._check_plan(plan, context, root)
        preview = bool(arguments.get("preview"))
        changed = [] if preview else await self._apply(plan, context, engine)
        if not preview and engine.client is not None:
            await engine.client.did_rename_files(old, new)
        header = (f"Moved {_rel(old, root)} -> {_rel(new, root)} [engine: {engine.label}]: imports updated in "
                  f"{len([p for p in plan.files() if p not in (old.resolve(), new.resolve())])} other file(s)")
        check = ""
        if not preview and _is_python(old):
            check = await asyncio.to_thread(_module_leftovers, root, _module_name(root, old), new)
        return self._result(header, plan, root, context, preview, changed, check)
