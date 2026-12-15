"""
Would a turn offer this skill for a request, with THIS description? Measured on CarlEgid's real trigger, not on a
model's opinion: the selection a turn makes (engine/agents/chat/turn_phases/tools.py relevant_skills) is

    learned = SkillLibrary.search(request, user)                     the learned skills: top 3 at >= 0.55
    chosen  = agent_skills.with_agent_skills(services, learned, ...)  plus the skill folders: name + description (+
              trigger) embedded, compared with the request's vector, `bar` per skill (a built-in one needs more),
              a skill the request names explicitly at 0.9, top 3; merged by score, at most max(3, len(learned))
    inlined = skill_library.inline_skill(chosen)                      the single best above 0.72 gets its body

Here the same functions and constants run, with the skill's description replaced by the candidate: the other skills'
vectors come from the library's own cache, the request's vector is asked once per query, each candidate costs ONE
embedding (no chat model at all). A test checks that, with the description unchanged, the verdict is the skills
editor's test (engine/memory/skill_editor/matching.py), which calls the turn's search itself.

Not modelled, as in the editor's test: a turn searches skills only for a complex task (never with the fast effort),
and a small context may drop a listed skill. "listed" counts a query as triggered when the skill is in the turn's
skills section; "inlined" only when its body is in the prompt.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from engine.llm.backends import embedding_prompts
from engine.memory import agent_skills
from engine.memory.skill_evals.target import Target
from engine.memory.skill_library import embedding_text, inline_skill

if TYPE_CHECKING:
    from engine.core.service_views import ModelMemory

LISTED, INLINED = "listed", "inlined"
NOTE_FOLDERS_OFF, NOTE_NOT_INVOCABLE, NOTE_NO_EMBEDDINGS = "skill_folders_off", "not_model_invocable", "no_embeddings"


@dataclass
class Query:
    text: str
    should_trigger: bool
    vector: list[float] | None = None
    learned: list[dict] = field(default_factory=list)          # the learned skills the turn takes for it
    scores: dict[str, float] = field(default_factory=dict)     # every other skill folder's raw score


@dataclass
class Prepared:
    target: Target
    skills: list[agent_skills.AgentSkill]                       # the turn's candidates, discovery order
    queries: list[Query]
    model: str
    forked: bool
    notes: list[str]


async def prepare(services: ModelMemory, target: Target, queries: list[dict], user_id: str | None) -> Prepared:
    """Everything that does not depend on the description: the requests' vectors, the other skills' scores."""
    notes: list[str] = []
    model = services.settings.memory.embedding_model
    library = agent_skills.library_of(services)
    enabled = agent_skills.enabled(services.settings)
    skills = [s for s in library.discover(target.project_root)[0] if s.model_invocable] if enabled else []
    if not enabled:
        notes.append(NOTE_FOLDERS_OFF)
    if target.skill is None or not target.skill.model_invocable:
        notes.append(NOTE_NOT_INVOCABLE)
    others = [s for s in skills if s.path != str(target.path)]
    texts = [str(q.get("query") or "") for q in queries]
    try:
        vectors = await services.ollama.embed(model, [embedding_prompts.query_text(model, t) for t in texts]) \
            if texts else []
        stored = await library.vectors(services.ollama, model, others) if others else {}
    except Exception:                                  # no embeddings: only the skills a request names
        vectors, stored = [], {}
    if texts and len(vectors) != len(texts):
        vectors = [None] * len(texts)
        notes.append(NOTE_NO_EMBEDDINGS)
    prepared = []
    for item, text, vector in zip(queries, texts, vectors):
        learned = await services.skills.search(text, user_id, count=False) if getattr(services, "skills", None) else []
        scores = {}
        for skill in others:
            value = agent_skills._cosine(vector, stored[skill.name]) if vector and skill.name in stored else 0.0
            scores[skill.name] = max(value, 0.9) if agent_skills.explicitly_named(skill, text) else value
        prepared.append(Query(text, bool(item.get("should_trigger")), vector, learned, scores))
    return Prepared(target, skills, prepared, model, agent_skills.forked_enabled(services.settings), notes)


def variant(prepared: Prepared, description: str) -> agent_skills.AgentSkill | None:
    skill = prepared.target.skill
    return dataclasses.replace(skill, description=description) if skill is not None else None


async def candidate_vectors(services: ModelMemory, prepared: Prepared, descriptions: list[str]) -> list[list[float] | None]:
    """One embedding per candidate description, of the very text the library embeds (name. description, trigger)."""
    skill = prepared.target.skill
    if skill is None or not descriptions:
        return [None] * len(descriptions)
    texts = [embedding_text(skill.name, d, skill.trigger) for d in descriptions]
    try:
        found = await services.ollama.embed(prepared.model, texts)
    except Exception:
        return [None] * len(descriptions)
    return list(found) if len(found) == len(texts) else [None] * len(descriptions)


def decide(prepared: Prepared, query: Query, candidate: agent_skills.AgentSkill | None,
           vector: list[float] | None) -> dict[str, Any]:
    """The turn's choice for one request with the candidate in place of the skill: selected, inlined, rank, score."""
    score = None
    entries: list[tuple[agent_skills.AgentSkill, float]] = []
    for skill in prepared.skills:
        if skill.path == str(prepared.target.path):
            if candidate is None:
                continue
            value = agent_skills._cosine(query.vector, vector) if query.vector and vector else 0.0
            if agent_skills.explicitly_named(candidate, query.text):
                value = max(value, 0.9)
            score = value
            entries.append((candidate, value))
        else:
            entries.append((skill, query.scores.get(skill.name, 0.0)))
    ranked = sorted((pair for pair in entries if pair[1] >= agent_skills.bar(pair[0], agent_skills.MIN_SIMILARITY)),
                    key=lambda pair: pair[1], reverse=True)[:agent_skills.TOP_K]
    found = [agent_skills.skill_dict(skill, value, prepared.forked) for skill, value in ranked]
    mine = next((d for (skill, _), d in zip(ranked, found) if skill is candidate), None)
    chosen = query.learned
    if found:
        chosen = sorted(list(query.learned) + found, key=lambda s: float(s.get("score") or 0),
                        reverse=True)[:max(agent_skills.TOP_K, len(query.learned))]
    rank = next((index + 1 for index, item in enumerate(chosen) if item is mine), None) if mine else None
    best = inline_skill(chosen)
    return {"selected": rank is not None, "inlined": best is not None and best is mine, "rank": rank,
            "score": None if score is None else round(score, 3)}


def verdict(decision: dict, criterion: str) -> bool:
    return bool(decision["inlined"] if criterion == INLINED else decision["selected"])


async def measure(services: ModelMemory, prepared: Prepared, descriptions: list[str], criterion: str = LISTED
                  ) -> list[dict[str, Any]]:
    """For each description: its accuracy over the prepared queries and the verdict of each query."""
    vectors = await candidate_vectors(services, prepared, descriptions)
    results = []
    for description, vector in zip(descriptions, vectors):
        candidate = variant(prepared, description)
        rows = []
        for query in prepared.queries:
            decision = decide(prepared, query, candidate, vector)
            triggered = verdict(decision, criterion)
            rows.append({"query": query.text, "should_trigger": query.should_trigger, "triggered": triggered,
                         "pass": triggered == query.should_trigger, **decision})
        results.append({"description": description, "rows": rows, **score(rows)})
    return results


def score(rows: list[dict]) -> dict[str, Any]:
    passed = sum(1 for row in rows if row["pass"])
    return {"passed": passed, "total": len(rows), "accuracy": round(passed / len(rows), 4) if rows else 0.0}
