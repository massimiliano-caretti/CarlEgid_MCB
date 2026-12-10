"""
What code establishes before a role's own chat turn ("@tester ...", /agents, `carlegid ask --agent tester`), added to
the role's section of the prompt for that turn only (engine/agents/chat/turn_phases/prepare.py):

  Snapshot now      the tester's and the reviewer's working tree id (engine/coding/workspace/work_snapshot.py): the id
                    their verdict must name
  Integration       the patch integrator, when the message holds a ```patches``` block: the workers' patches checked by
                    code in a temporary index (patch_integration.dry_run: ownership, order, conflicts), never in the
                    project's files; the model then calls arena action "integrate" (integrate_turn.py): the full
                    integrate() in the project, with the checks and the rollback, asked like any edit

    ```patches
    {"patches": [{"name": "api", "files": ["src/api/"], "diff": "..."},
                 {"name": "ui", "files": ["src/ui/"], "branch": "feature-ui"},
                 {"name": "docs", "files": ["docs/"], "patch_file": "patches/docs.diff"}]}
    ```
    (JSON or YAML; "branch" = `git diff HEAD...<branch>`; "patch_file" = a file inside the project)

Any other role, or a turn without a project: the definition is returned unchanged (byte-identical prompt).
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import replace
from pathlib import Path

import yaml

from engine.agents.custom.definition import SOURCE_ROLE, AgentDefinition
from engine.coding.workspace import patch_integration as integration
from engine.coding.workspace.work_snapshot import snapshot_of

logger = logging.getLogger(__name__)

INTEGRATOR = "patch-integrator"
PATCHES_BLOCK = re.compile(r"```patches\s*\n(.*?)\n```", re.S)
BRANCH = re.compile(r"^[A-Za-z0-9][\w./-]{0,199}$")
MAX_PATCH_BYTES = 2 * 1024 * 1024
TITLE = "## Facts established by code for this turn (do not redo them)"


def patches_of(text: str, root: Path) -> tuple[list[integration.WorkerPatch], list[str]]:
    """(the workers' patches of the message's ```patches``` block, problems reading it); ([], []) without a block."""
    found = PATCHES_BLOCK.findall(text or "")
    if not found:
        return [], []
    try:
        data = yaml.safe_load(found[-1])
    except yaml.YAMLError as exc:
        return [], [f"the patches block is not valid JSON or YAML: {str(exc).splitlines()[0]}"]
    items = data.get("patches") if isinstance(data, dict) else data
    problems: list[str] = []
    raw = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        item = dict(item)
        if not item.get("diff") and item.get("branch"):
            branch = str(item["branch"])
            done = integration._git(root, "diff", f"HEAD...{branch}") if BRANCH.match(branch) else None
            if done is None or done.returncode != 0:
                problems.append(f"branch {branch!r} of worker {item.get('name')} could not be read")
            item["diff"] = done.stdout if done is not None and done.returncode == 0 else ""
        elif not item.get("diff") and item.get("patch_file"):
            target = (root / str(item["patch_file"])).resolve()
            if target.is_relative_to(root.resolve()) and target.is_file() and target.stat().st_size <= MAX_PATCH_BYTES:
                item["diff"] = target.read_text(encoding="utf-8", errors="replace")
            else:
                problems.append(f"patch file {item['patch_file']!r} of worker {item.get('name')} is not readable here")
        raw.append(item)
    return integration.worker_patches(raw), problems


def facts(role, user_text: str, project_root: Path | None) -> str:
    """The facts text of the turn ("" = none)."""
    if project_root is None:
        return ""
    lines: list[str] = []
    if role.name == INTEGRATOR:
        patches, problems = patches_of(user_text, Path(project_root))
        if patches or problems:
            report = integration.dry_run(project_root, patches)
            report.questions += problems
            if problems and report.status == integration.INTEGRATED:
                report.status = integration.ASK_USER
            lines.append(report.text())
            if report.ok:
                lines.append("Applied in a temporary index only: the project's files are unchanged. To combine them "
                             "for real, call arena with action \"integrate\" (test_command: the checks to run): "
                             "code applies them in this order, runs the checks and rolls everything back on a "
                             "conflict or a failing check, after a restore point; the user is asked first.")
            lines.append("Integration report (JSON): " + json.dumps(report.to_dict(), ensure_ascii=False)[:4000])
    if role.binds_snapshot or lines:
        lines.insert(0, f"Snapshot now: {snapshot_of(project_root) or 'none (not a git project)'}")
    return "\n".join(lines)


def with_turn_facts(definition: AgentDefinition | None, user_text: str,
                    project_root: Path | None) -> AgentDefinition | None:
    """The role's definition with this turn's facts after its instructions; anything else unchanged."""
    if definition is None or definition.source != SOURCE_ROLE:
        return definition
    from engine.agents.roles import registry

    role = registry.get(definition.name)
    if role is None:
        return definition
    try:
        text = facts(role, user_text, project_root)
    except Exception as exc:                  # facts are a help: never a reason for the turn to fail
        logger.warning("Facts of role %s not established: %s", definition.name, exc)
        return definition
    return replace(definition, instructions=f"{definition.instructions}\n\n{TITLE}\n{text}") if text else definition
