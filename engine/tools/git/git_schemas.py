"""
Descriptions, input schemas and MCP annotations of the git tools (engine/tools/git/git/; forge.py reuses the
repository property). Kept apart so git.py stays within its line budget; every statement here mirrors the code in
git.py and engine/integrations/forge/workflow.py. Kept short: these schemas travel in every coding turn's prompt
(tests/unit/tools/framework/test_schema_tokens.py), so the facts the model does not need to choose a call live in
the code's refusals and results (secrets refused, hooks not run, at most 8 planned commits, never a forced push).

Each constant is (description, input_schema, annotations), unpacked by the tool class:
    description, input_schema, annotations = GIT_STATUS
"""

from __future__ import annotations

from engine.tools.framework.definition import ToolAnnotations

# repository() / repo_for(): relative to ToolContext.code_root (the open project, else the chat's working folder), or
# the name of an added folder (/add-dir); git_status / git_diff without it cover every open repository (T47)
REPO_PROPERTY = {"repo": {"type": "string", "default": ".", "description": "Repository"}}
LOCAL_READ = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
LOCAL_WRITE = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)


def _schema(properties: dict, required: tuple[str, ...] = ()) -> dict:
    """An object schema with the repository property; `required` only when something is (an empty list costs tokens)."""
    schema = {"type": "object", "properties": {**REPO_PROPERTY, **properties}}
    return {**schema, "required": list(required)} if required else schema


GIT_STATUS = (
    "Status of a Git repository: branch, ahead/behind, staged, modified and untracked files.",
    _schema({}), LOCAL_READ)

GIT_DIFF = (
    "Uncommitted changes of a Git repository (stat + patch), or only the staged ones; untracked files: git_status.",
    _schema({"staged": {"type": "boolean", "description": "Only staged"},
             "path": {"type": "string", "description": "Only this file/folder"}}),
    LOCAL_READ)

GIT_LOG = (
    "Latest commits (hash, date, author, subject) and the branches.",
    _schema({"count": {"type": "integer", "default": 15, "description": "Commits, clamped to 1-100"}}),
    LOCAL_READ)

GIT_COMMIT = (
    "Commits the staged changes, or all with add_all=true; refused if they add secrets.",
    _schema({"message": {"type": "string", "description": "Message"},
             "add_all": {"type": "boolean", "description": "Stage all first"}},
            ("message",)),
    LOCAL_WRITE)

GIT_BRANCH = (
    "Switches to a branch, or creates it (create=true).",
    _schema({"name": {"type": "string", "description": "Branch"},
             "create": {"type": "boolean", "description": "Create it"}}, ("name",)),
    LOCAL_WRITE)

GIT_CLONE = (
    "Clones an https repository.",
    {"type": "object", "properties": {
        "url": {"type": "string", "description": "URL"},
        "destination": {"type": "string", "description": "Parent folder"}},
     "required": ["url"]},
    ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=True))

GIT_START_BRANCH = (
    "Creates and switches to an issue's work branch from base or the main branch; refuses "
    "others' uncommitted changes unless stash=true (user's OK only).",
    _schema({
        "title": {"type": "string", "description": "Title"},
        "issue": {"type": "string", "description": "Issue"},
        "type": {"type": "string", "description": "fix, feat..."},
        "name": {"type": "string", "description": "Name"},
        "base": {"type": "string", "description": "Base"},
        "stash": {"type": "boolean", "description": "Stash others"}}),
    LOCAL_WRITE)

GIT_COMMIT_PLAN = (
    "Plans conventional commits for the uncommitted changes, one per area, flagging secrets. Then: "
    "git_commit_changes.",
    _schema({
        "type": {"type": "string", "default": "fix", "description": "feat, fix, docs..."},
        "subject": {"type": "string", "description": "Subject"},
        "scope": {"type": "string", "description": "Scope"},
        "issue": {"type": "string", "description": "Issue"}}),
    LOCAL_READ)

GIT_COMMIT_CHANGES = (
    "Creates the commits planned by git_commit_plan; stops at secrets.",
    _schema({"commits": {"type": "array", "description": "Plan", "items": {
        "type": "object", "required": ["message", "files"], "properties": {
            "message": {"type": "string", "description": "Message"},
            "files": {"type": "array", "items": {"type": "string"}, "description": "Files"},
            "body": {"type": "string", "description": "Body"}}}}}, ("commits",)),
    LOCAL_WRITE)

GIT_PUSH = (
    "Pushes a work branch (asks the user), never forced, never the main branch.",
    _schema({
        "remote": {"type": "string", "default": "origin", "description": "Remote"},
        "branch": {"type": "string", "description": "Branch"},
        "allow_default_branch": {"type": "boolean", "description": "Only if the user asked"}}),
    ToolAnnotations(destructive_hint=False, idempotent_hint=True, open_world_hint=True))

CHANGELOG_ENTRY = (
    "Adds a CHANGELOG.md line under [Unreleased], if the file exists.",
    _schema({
        "section": {"type": "string", "default": "Changed", "description": "Section; others: Changed"},
        "entry": {"type": "string", "description": "Line"},
        "issue": {"type": "string", "description": "Issue"}}, ("entry",)),
    ToolAnnotations(destructive_hint=False, idempotent_hint=True, open_world_hint=False))
