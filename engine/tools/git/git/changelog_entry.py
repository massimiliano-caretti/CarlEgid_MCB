"""The ChangelogEntryTool tool."""

from __future__ import annotations

import asyncio

from engine.core.i18n import msg
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.git import git_schemas as schemas

from engine.tools.git.git.common import outside_project, repo_for


class ChangelogEntryTool(Tool):
    name = "changelog_entry"
    path_scope = "file_write"
    path_arguments = ("repo",)
    default_path = "."
    group = "code"
    description, input_schema, annotations = schemas.CHANGELOG_ENTRY

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        try:
            return context.project_root is None or outside_project(repo_for(arguments, context), context)
        except ValueError:
            return False

    def permission_summary(self, arguments: dict) -> str:
        return msg("Add to the changelog ({section}): {entry}", section=arguments.get("section") or "",
                   entry=arguments.get("entry") or "")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.coding.workspace.checkpoints import record_before_change
        from engine.integrations.forge import workflow

        repo = await asyncio.to_thread(repo_for, arguments, context)
        path = workflow.find_changelog(repo)
        if path is None:
            return ToolResult("The project has no CHANGELOG.md: nothing to do (do not create one unless the user asks).")
        entry = str(arguments.get("entry") or "").strip()
        issue = str(arguments.get("issue") or "").lstrip("#").strip()
        if issue and f"#{issue}" not in entry:
            entry = f"{entry.rstrip('.')} (#{issue})"
        from engine.core.atomic_write import atomic_write, encode_text, encoding_problem, read_text_file
        original, fmt, original_bytes = read_text_file(path)       # "\n" text; line endings and encoding kept
        section = str(arguments.get("section") or "Changed")
        updated, changed = workflow.add_changelog_entry(original, section, entry)
        if not changed:
            return ToolResult(f"{path.name} already has this entry: unchanged.")
        problem = encoding_problem(updated, fmt, path)
        if problem:
            return ToolResult.failure(problem)
        record_before_change(context, path, original_bytes)
        atomic_write(path, encode_text(updated, fmt))
        return ToolResult(f"Added to {path.name} under [Unreleased] / {section}: - {entry}")
