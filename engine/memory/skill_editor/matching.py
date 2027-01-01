"""
The skills editor's "test": would a sample request select this skill today? The turn's own search runs on it
(engine/agents/chat/turn_phases/tools.py relevant_skills: SkillLibrary.search, then agent_skills.with_agent_skills,
with their default limits) and skill_library.inline_skill says which one would be inlined. Only the embedding model
is asked (the request's vector, as in a turn); no chat model, and the use counts stay as they are.

Not modelled here: the context budget of the turn may still drop a listed skill on a small context, and a turn
searches skills only when it is a complex task (never with the fast effort).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from engine.core.service_views import ChatContext
from engine.llm.backends import embedding_prompts
from engine.memory import agent_skills
from engine.memory.skill_library import AGENT_SKILL_LANGUAGE, INLINE_SKILL_SIMILARITY, inline_skill

MAX_QUERY_CHARS = 2000
ALL = 10_000                                        # "every skill" for the target's own score
NOTE_NETWORK, NOTE_NOT_INVOCABLE, NOTE_FOLDERS_OFF, NOTE_NO_EMBEDDINGS = (
    "network_user", "not_model_invocable", "skill_folders_off", "no_embeddings")


def _is(skill: dict[str, Any], kind: str, target: str) -> bool:
    if kind == "file":
        return skill.get("language") == AGENT_SKILL_LANGUAGE and skill.get("file_path") == target
    return skill.get("language") != AGENT_SKILL_LANGUAGE and skill.get("id") == target


async def _embeddings_ok(services: ChatContext, query: str) -> bool:
    model = services.settings.memory.embedding_model
    try:
        vectors = await services.ollama.embed(model, [embedding_prompts.query_text(model, query)])   # cached
        return bool(vectors and vectors[0])
    except Exception:
        return False


async def test_request(services: ChatContext, query: str, *, kind: str, target: str, user_id: str | None,
                       project_root: Path | None, restricted: bool, model_invocable: bool = True) -> dict[str, Any]:
    """The turn's selection for `query` and where the target skill (a learned skill's id, a SKILL.md path) is in it."""
    query = " ".join(str(query or "").split())[:MAX_QUERY_CHARS]
    library = services.skills
    learned = await library.search(query, user_id, count=False) if library else []
    chosen = await agent_skills.with_agent_skills(services, learned, query, project_root, restricted)
    best = inline_skill(chosen)
    rank = next((index for index, skill in enumerate(chosen) if _is(skill, kind, target)), None)
    if kind == "file":
        every = await agent_skills.search(services, query, project_root, restricted, top_k=ALL, min_similarity=-1.0)
    else:
        every = await library.search(query, user_id, top_k=ALL, min_similarity=-1.0, count=False) if library else []
    own = next((skill for skill in every if _is(skill, kind, target)), None)
    notes = []
    if kind == "file" and restricted:
        notes.append(NOTE_NETWORK)
    if kind == "file" and not agent_skills.enabled(services.settings):
        notes.append(NOTE_FOLDERS_OFF)
    if kind == "file" and not model_invocable:
        notes.append(NOTE_NOT_INVOCABLE)
    if not await _embeddings_ok(services, query):
        notes.append(NOTE_NO_EMBEDDINGS)
    return {"query": query, "selected": rank is not None, "rank": None if rank is None else rank + 1,
            "score": own.get("score") if own else None, "inlined": best is not None and _is(best, kind, target),
            "min_similarity": agent_skills.MIN_SIMILARITY, "inline_similarity": INLINE_SKILL_SIMILARITY,
            "candidates": [{"name": skill.get("name"), "score": skill.get("score"),
                            "kind": "file" if skill.get("language") == AGENT_SKILL_LANGUAGE else "learned",
                            "source": skill.get("source") or "", "target": _is(skill, kind, target)}
                           for skill in chosen],
            "notes": notes}
