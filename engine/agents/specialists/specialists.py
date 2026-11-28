"""
Definition of the specialist agents of CarlEgid.

Every specialist has a role, a restricted set of tools and
(optionally) a dedicated model configured in settings.yaml
(agent.specialists.<name>.model). The orchestrator calls them with delegate_task.

One agent registry (D44, I173): each built-in specialist is ONE Markdown file, the same shape as the domain agents
(engine/domains/framework/agent_files.py) and the custom agents — engine/agents/specialists/builtin/<name>.md with

    name          the specialist's name (= the file name)
    description   the line shown to the orchestrator to choose whom to delegate to (its descriptor's summary)
    tools         the tool names of its runs, in order
    boundary, inputs, produces, limits   optional: the rest of its descriptor (engine/domains/framework/descriptor.py)

in the frontmatter and its role prompt as the body (stripped, sent as written). The files are CarlEgid's own code:
an unknown or missing key or a value of the wrong type raises AgentSpecError naming the file, at import. What stays
here is code: the order of the specialists and the tool groups a custom agent without an allowlist gets.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from engine.domains.framework.agent_files import AgentSpecError, read_frontmatter


@dataclass(frozen=True)
class SpecialistSpec:
    name: str
    summary: str             # shown to the orchestrator to choose whom to delegate to
    role_prompt: str         # role instructions of the specialist
    tool_names: tuple[str, ...]
    # The rest of the descriptor (engine/domains/framework/descriptor.py; "" = not declared)
    boundary: str = ""       # when to use it instead of the other agents
    inputs: str = ""         # what the task must give it
    produces: str = ""       # what it returns
    limits: str = ""         # what it cannot do


# Tool groups of a custom agent without a tools allowlist (engine/agents/custom/turn.py custom_specialist)
WEB_TOOLS = ("web_search", "deep_research", "fetch_webpage", "view_webpage", "download_file", "look_at_image_url", "show_to_user", "locate_me")
CODE_TOOLS = ("run_python", "python_session", "run_shell", "install_package")
GIT_TOOLS = ("git_status", "git_diff", "git_log", "git_commit", "git_branch", "git_clone")
FILE_TOOLS = ("list_directory", "read_file", "write_file", "inspect_file", "extract_archive", "ocr_document")
# Coding: targeted edits, search, code analysis, tests, restore points
CODE_EDIT_TOOLS = ("edit_file", "multi_edit", "search_code", "find_files", "file_outline", "code_navigation", "lookup_api",
                   "run_tests", "shell_session", "undo_changes", "try_candidates", "refactor")

FOLDER = Path(__file__).with_name("builtin")
# The built-in specialists, in the order the orchestrator's prompt lists them (one builtin/<name>.md each)
ORDER = ("coder", "researcher", "documents", "media", "computer", "email")
KEYS = ("name", "description", "tools")
OPTIONAL_KEYS = ("boundary", "inputs", "produces", "limits")


def load_specialist(path: Path | str) -> SpecialistSpec:
    """The SpecialistSpec of a builtin/<name>.md; AgentSpecError when the file is missing or malformed."""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise AgentSpecError(path, "", f"not readable: {exc}") from exc
    data, body = read_frontmatter(text, path)
    for key in data:
        if key not in KEYS + OPTIONAL_KEYS:
            raise AgentSpecError(path, str(key), f"unknown key (known: {', '.join(KEYS + OPTIONAL_KEYS)})")
    for key in OPTIONAL_KEYS:
        if not isinstance(data.get(key, ""), str):
            raise AgentSpecError(path, key, "must be a string")
    for key in KEYS:
        if key not in data:
            raise AgentSpecError(path, key, "missing")
    for key in ("name", "description"):
        if not isinstance(data[key], str) or not data[key].strip():
            raise AgentSpecError(path, key, "must be a non-empty string")
    tools = data["tools"]
    if not isinstance(tools, list) or not tools or not all(isinstance(tool, str) for tool in tools):
        raise AgentSpecError(path, "tools", "must be a YAML list of tool names")
    if data["name"] != path.stem:
        raise AgentSpecError(path, "name", f"{data['name']!r} differs from the file name {path.stem!r}")
    role = body.strip()
    if not role:
        raise AgentSpecError(path, "", "no role prompt (the body is empty)")
    return SpecialistSpec(data["name"], data["description"], role, tuple(tools),
                          **{key: " ".join(data.get(key, "").split()) for key in OPTIONAL_KEYS})


def load_all(folder: Path = FOLDER) -> dict[str, SpecialistSpec]:
    """{name: spec} of every built-in specialist in ORDER; AgentSpecError for a missing file or one not in ORDER."""
    extra = sorted(path.stem for path in folder.glob("*.md") if path.stem not in ORDER)
    if extra:
        raise AgentSpecError(folder, "", f"specialist files not listed in specialists.ORDER: {', '.join(extra)}")
    return {name: load_specialist(folder / f"{name}.md") for name in ORDER}


SPECIALISTS: dict[str, SpecialistSpec] = load_all()


# --------------------------------------------------------------------------- #
# A specialist the profile left without its tools (features.profile)
# --------------------------------------------------------------------------- #

# L5 2026-11-11 (minimal profile, no "coding" feature): the coder, without run_python / run_shell, wrote a script it
# could not run and spent 8 minutes on a standard deviation that the main agent's math tool computes. A specialist
# missing at least this share of its tools here is not offered and not run (OURS: half, its own work gone).
MISSING_SHARE = 0.5


def missing_tools(spec: SpecialistSpec, registry) -> list[str]:
    """Its tools this engine does not hold (a feature of the profile left out); [] when the registry is unknown."""
    if registry is None or not hasattr(registry, "get"):
        return []
    return [name for name in spec.tool_names if registry.get(name) is None]


def usable(spec: SpecialistSpec, registry) -> bool:
    return len(missing_tools(spec, registry)) < MISSING_SHARE * len(spec.tool_names)
# Context-isolated explorer of the explore tool (engine/agents/specialists/specialist_runner.py run_explorer): read-only
# code tools. Not a specialist since D49 (owner, 2026-10-10): delegate_task does not offer it, the explore tool stays.
EXPLORER: SpecialistSpec = load_specialist(Path(__file__).with_name("explorer.md"))
EXPLORER_TOOLS = EXPLORER.tool_names


def specialist_summaries() -> dict[str, str]:
    return {name: spec.summary for name, spec in SPECIALISTS.items()}


UNEQUIPPED = ("ERROR: the {agent} agent cannot work in this profile ({profile}): its tools {missing} are not "
              "installed here. Do the task yourself with your own tools (a calculation: the math tool, operation "
              "evaluate), or tell the person it needs the profile with that feature. Available agents: {available}")


def unequipped(agent: str, registry, profile: str, available) -> str:
    """The refusal of a built-in specialist the profile left without most of its tools ("" = it can work);
    `available()` names the agents that can."""
    spec = SPECIALISTS.get(agent)
    if spec is None or usable(spec, registry):
        return ""
    missing = missing_tools(spec, registry)
    return UNEQUIPPED.format(agent=agent, profile=profile or "?", available=available() or "none",
                             missing=", ".join(missing[:6]) + (" ..." if len(missing) > 6 else ""))
