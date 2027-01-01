"""
Built-in skills: SKILL.md folders shipped with CarlEgid (engine/memory/builtin_skills/<name>/SKILL.md).

The skill folders' library (engine/memory/agent_skills.py) reads them after the project's, the home's and the
plugins' folders: a skill of the same name there wins. They are offered exactly like the others (progressive
disclosure: one line when relevant, the body only for the single best match above the inline threshold, the bundled
files read on demand), with a higher similarity bar (agent_skills.BUILTIN_MARGIN): a built-in skill joins a turn only
when the request is clearly about it, so the normal chat prompt does not grow. Read only: the skills editor never
edits them. A network user (restricted) never sees them, like every skill folder.

  carlegid-builder   the builder's guide for LLM apps on CarlEgid (RG-13): the OpenAI-compatible API, the MCP
                     server's tools, runnable Python and JavaScript examples. Written by scripts/dev/builder_skill.py
                     from docs/openapi.json and the tool catalogue (`--check`: tests/tooling/test_builder_skill.py;
                     scripts/dev/bump_version.py writes it again at each release).
  skill-creator      the Skill Creator from the chat (SKC-1): interview, a SKILL.md draft in the Agent Skills
                     standard with references / scripts, the checklist (references/standard.md) and CarlEgid's own
                     validator (scripts/validate.py -> engine/memory/skill_spec.py), test prompts, a tuned
                     description; saved with the normal file tools (the user confirms each write) or pasted in the
                     Skills page's New skill. No tool of its own. Written by hand.
  41 procedures      one job from start to finished check each (3d-scene, clean-table, hard-bug, web-app-check...),
                     for the chat and the agents it delegates to (2026-12-29; 18 of them for coding since 2026-12-30:
                     what every coding turn needs - method, review, databases - stays in the coding prompt, these are
                     the jobs with an order of their own). Each has example requests
                     (`carlegid-examples`, skill_examples.py), a "Done when" list, and an evaluation case with invented
                     data (evals/). All carry `carlegid-trial: "true"`: no turn sees them (agent.builtin_skills
                     "proven") until scripts/bench/skill_set_trial.py shows their gain; "all" tries them.

choice.npz: which of them a request asks for, or none (skill_choice.py); scripts/dev/train_skill_choice.py makes it
again whenever a skill, its examples or the everyday requests change (test_skill_choice.py notices a missing skill).
ordinary_requests.txt: everyday requests that no skill is for: it learns from them, and with another embedding model a
request closer to one of them than to an example loads nothing.

The machine's part is never written in the repository: the SKILL.md line that carries LIVE_MARK is replaced, when the
skill is loaded for a turn (agent_skills.search), by this computer's engine address and its installed models with
their context lengths, read from the live model registry. Only names, numbers and capabilities: no path, no user name,
no key. Read directly from disk, the line says how to list the models instead.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Iterable

from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

FOLDER = Path(__file__).resolve().parent
LIVE_MARK = "<!-- live: this machine -->"
MAX_MODELS = 12                        # models listed in the prompt; the rest are counted
AGENT_MODEL = "carlegid"               # engine/api/compat/common.py AGENT_MODEL_ID (not imported: api is above memory)
CAPABILITIES = ("tools", "vision", "thinking")


def folders() -> list[Path]:
    """The folders of built-in skills (each subfolder with a SKILL.md is one skill)."""
    return [FOLDER]


def engine_url(settings: Any) -> str:
    """The address of this computer's engine as a program on it reaches it (https when the engine serves TLS)."""
    server = getattr(settings, "server", None)
    host = str(getattr(server, "engine_host", "") or "127.0.0.1")
    host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    scheme = "https" if getattr(server, "tls_enabled", False) is True else "http"
    return f"{scheme}://{host}:{int(getattr(server, 'engine_port', 8780) or 8780)}"


def _model_line(model: Any) -> str:
    context = getattr(model, "context_length", None)
    abilities = [name for name in CAPABILITIES if name in (getattr(model, "capabilities", None) or [])]
    details = f"{int(context)} tokens" if context else "context not reported"
    return f"- `{model.name}`: {details}" + (f"; {', '.join(abilities)}" if abilities else "")


def chat_models(models: Iterable[Any]) -> list[Any]:
    """The installed models a program can chat with: served on this computer, not embedding-only, by name."""
    from engine.llm.catalogue.model_registry import runs_locally

    found = [model for model in models if runs_locally(model) and not getattr(model, "embedding_only", False)]
    return sorted(found, key=lambda model: str(model.name).lower())


def machine_section(models: Iterable[Any], settings: Any) -> str:
    """The live lines of the skill: the engine's address, then the installed chat models with their context."""
    listed = chat_models(models)
    url = engine_url(settings)
    lines = [f"This computer: engine {url}, OpenAI base_url `{url}/v1`.",
             f"Models: `{AGENT_MODEL}` = the full agent; installed local models (context length):"]
    lines += [_model_line(model) for model in listed[:MAX_MODELS]] or ["- none installed yet (GET /v1/models)"]
    if len(listed) > MAX_MODELS:
        lines.append(f"- ... and {len(listed) - MAX_MODELS} more: GET /v1/models")
    return "\n".join(lines)


def fill(body: str, models: Iterable[Any], settings: Any) -> str:
    """The body with its LIVE_MARK line replaced by the machine's section (unchanged without the mark)."""
    if LIVE_MARK not in body:
        return body
    section = machine_section(models, settings)
    return "\n".join(section if LIVE_MARK in line else line for line in body.split("\n"))


async def filled(body: str, services: ModelAccess) -> str:
    """fill() with the live model registry; without it (or when it fails) the body as it is on disk."""
    if LIVE_MARK not in body:
        return body
    try:
        models = await services.models.list_models()
    except Exception as exc:                     # the registry is a help: the skill stays usable without it
        logger.info("Built-in skill: model list not available (%s)", exc)
        return body
    return fill(body, models, services.settings)
