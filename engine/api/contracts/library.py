"""
Response contracts of the library (engine/api/routes/integrations/agents.py): an imported agent file, the saved
prompts and the recipes (the agent list is system.Agents; an agent's export is a file).
"""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract
from engine.api.contracts.memory import BehaviourProfile


class AgentImported(Contract):
    """An agent file turned into a custom assistant, and the keys of the file CarlEgid does not use."""

    assistant: BehaviourProfile
    ignored: list[str]


class SavedPromptVersion(Contract):
    version: int
    title: str
    text: str
    created_at: str | None


class SavedPrompt(Contract):
    """A saved prompt (engine/agents/custom/saved_prompts.py _public): its newest version and its {{variables}}."""

    id: str
    name: str                    # the /name that inserts it
    title: str
    description: str
    text: str
    variables: list[dict[str, Any]]
    version: int
    versions_count: int
    created_at: str | None
    updated_at: str | None


class SavedPromptDetail(SavedPrompt):
    versions: list[SavedPromptVersion]       # newest first


class RecipeFile(Contract):
    """A recipe file of data/recipes: title, description and text, or "error" when it cannot be read."""

    file: str


class RecipeValidation(Contract):
    """The recipe as CarlEgid reads it (engine/agents/recipes/recipe.py validation)."""

    title: str
    description: str
    parameters: list[dict[str, Any]]
    extensions: list[Any]                    # each extension: mapped to a CarlEgid tool or not
    checks: list[str]
    normalized: str                          # the supported subset as YAML


class RecipeStarted(Contract):
    conversation_id: str                     # the chat that follows the run


class AgentEvalStarted(Contract):
    """The per-agent evaluation started in the background (engine/agents/custom/agent_eval.py)."""

    job: str


class AgentEvalState(Contract):
    agent: str
    state: str                            # running | finished | failed
    done: int
    total: int
    current: str
    result: dict | None
    error: str


class AgentEvalHistory(Contract):
    evaluations: list[dict]               # newest first: started_at, mean, models, seconds, tasks [{name, score, status}]


class GraphPauses(Contract):
    """The caller's script graph pauses waiting for a decision (engine/agents/recipes/graph_pauses.py), oldest first:
    request_id, conversation_id, chat_title, graph, node, when, question, state, editable, types, expires_in_s."""

    pauses: list[dict[str, Any]]
