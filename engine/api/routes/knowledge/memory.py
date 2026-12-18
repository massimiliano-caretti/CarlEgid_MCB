"""
Memory routes: long-term memories, permanent instructions,
working memory of a chat, behaviour profiles.
"""

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from engine.api.dependencies import current_user_id, get_access, get_services, owned_conversation, require_owner
from engine.core.i18n import msg
from engine.memory import reference_checks
from engine.memory.long_term_memory import review_overdue
from engine.memory.long_term_memory.history import ACTOR_USER
from engine.memory.photo_memories import photo_store, photo_url
from engine.api.contracts import typed
from engine.api.contracts.memory import (BehaviourProfile, Instructions, LearnedSkill, MemoryCheckIgnored,
                                        MemoryReferenceChecks, WorkingMemoryText)
from engine.api.contracts.records import Deleted, Memory
from engine.core.service_views import AgentCatalogue, ChatMemory, MemoryKnowledge
from engine.security.auth.access_policy import Access

router = APIRouter(prefix="/api", tags=["memory"])


class MemoryBody(BaseModel):
    content: str | None = None
    description: str | None = None
    type: str | None = None
    name: str | None = None
    why: str | None = None
    scope: str | None = None                  # user | project | chat
    review_at: str | None = None              # ISO date; "" = no review date
    valid_until: str | None = None            # EV-4: ISO date the fact holds until; "" = none; omitted = from its text


class InstructionsBody(BaseModel):
    text: str


class WorkingMemoryBody(BaseModel):
    content: str


class ProfileBody(BaseModel):
    id: str | None = None
    label: str
    description: str = ""
    directives: str = ""
    options: dict[str, Any] = Field(default_factory=dict)
    model: str = ""                                     # custom assistant: fixed model ("" = chosen in the interface)
    tools: list[str] = Field(default_factory=list)      # allowed tools or groups (empty = all)
    starters: list[str] = Field(default_factory=list)   # conversation starters
    emoji: str = ""
    collection: str = ""                                # document collection of the assistant ("" = the chat's)
    verification: str = ""                              # coding verification it asks for (can only raise it)


# --------------------------------------------------------------------------- #
# Long-term memory (personal for each user; the guest has their own)
# --------------------------------------------------------------------------- #

def _owned_memory(services: MemoryKnowledge, memory_id: str, user_id: str | None) -> dict:
    memory = services.long_term_memory.get(memory_id)
    if not memory or memory["user_id"] != user_id:
        raise HTTPException(status_code=404, detail=msg("Memory not found"))
    return memory


def _valid_review_at(value: str | None) -> str | None:
    if value is None or value == "":
        return value
    try:
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=msg("Invalid review date")) from exc


def _valid_until(value: str | None) -> str | None:
    try:
        return _valid_review_at(value)
    except HTTPException as exc:
        raise HTTPException(status_code=400, detail=msg("Invalid date for \"holds until\"")) from exc


def _with_review_state(memory: dict | None) -> dict | None:
    """Adds review_overdue (computed: today's date at or after review_at) and expired (EV-4: the day it held until is
    past; the panel keeps it, memory.dated_memory leaves it out of the turns) for the memory panel."""
    if memory is not None:
        memory["review_overdue"] = review_overdue(memory)
        memory["expired"] = bool(memory.get("valid_until")) and str(memory["valid_until"]) < date.today().isoformat()
    return memory


@router.get("/memory", **typed(list[Memory]))
async def list_memories(user_id: str | None = Depends(current_user_id), services: MemoryKnowledge = Depends(get_services)):
    if services.long_term_memory.files is not None:     # memory.memory_files: the hand edits shown at once
        await services.long_term_memory.files.sync(user_id)
    memories = [_with_review_state(memory) for memory in services.long_term_memory.list_all(user_id)]
    with_photo = photo_store(services).memory_ids(user_id)        # "remember where I put this" memories
    for memory in memories:
        if memory["id"] in with_photo:
            memory["photo_url"] = photo_url(memory["id"])
    return memories


@router.get("/memory/checks", **typed(MemoryReferenceChecks))
async def memory_checks(fresh: bool = False, access: Access = Depends(get_access),
                        services: MemoryKnowledge = Depends(get_services)):
    """SG-8: the caller's OWN memories whose files, functions, settings, programs or local addresses are stale
    (fresh=true checks them all again now). Probed only for the owner: a network user learns nothing of this computer."""
    memories = services.long_term_memory.list_all(access.user_id)
    return await reference_checks.report(services, memories, user_id=access.user_id, computer=access.owner,
                                         fresh=fresh)


@router.post("/memory/{memory_id}/checks/ignore", **typed(MemoryCheckIgnored))
async def ignore_memory_check(memory_id: str, user_id: str | None = Depends(current_user_id),
                              services: MemoryKnowledge = Depends(get_services)):
    """The memory's stale references ignored while its text stays the same (the panel's Ignore; nothing deleted)."""
    return {"hash": reference_checks.ignore(services, user_id, _owned_memory(services, memory_id, user_id))}


@router.get("/memory/{memory_id}/photo")
async def memory_photo(memory_id: str, user_id: str | None = Depends(current_user_id),
                       services: MemoryKnowledge = Depends(get_services)):
    """The photo of a memory (the user's own only; ?token= for <img> tags, like the files)."""
    _owned_memory(services, memory_id, user_id)
    record = photo_store(services).get(memory_id, user_id)
    if record is None:
        raise HTTPException(status_code=404, detail=msg("File not found"))
    return FileResponse(record["path"], media_type="image/jpeg",
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=300"})


@router.post("/memory", **typed(Memory))
async def create_memory(body: MemoryBody, user_id: str | None = Depends(current_user_id),
                        services: MemoryKnowledge = Depends(get_services)):
    if not body.content or not body.description:
        raise HTTPException(status_code=400, detail=msg("Content and description are required"))
    # Written by the user: confirmed
    return _with_review_state(await services.long_term_memory.save(
        body.content, body.description, body.type or "user", body.name, user_id=user_id, why=body.why, scope=body.scope,
        review_at=_valid_review_at(body.review_at) or None, actor=ACTOR_USER, valid_until=_valid_until(body.valid_until)))


@router.patch("/memory/{memory_id}", **typed(Memory))
async def update_memory(memory_id: str, body: MemoryBody, user_id: str | None = Depends(current_user_id),
                        services: MemoryKnowledge = Depends(get_services)):
    _owned_memory(services, memory_id, user_id)
    return _with_review_state(await services.long_term_memory.update_and_reembed(
        memory_id, content=body.content, description=body.description, type=body.type, why=body.why, scope=body.scope,
        review_at=_valid_review_at(body.review_at), confirmed=True,            # edited by the user: confirmed
        actor=ACTOR_USER, valid_until=_valid_until(body.valid_until)))


@router.post("/memory/{memory_id}/confirm", **typed(Memory | None))
async def confirm_memory(memory_id: str, user_id: str | None = Depends(current_user_id),
                         services: MemoryKnowledge = Depends(get_services)):
    """An inferred memory confirmed by the user (memory panel)."""
    _owned_memory(services, memory_id, user_id)
    return _with_review_state(services.long_term_memory.confirm(memory_id))


@router.post("/memory/{memory_id}/review", **typed(Memory | None))
async def keep_memory(memory_id: str, user_id: str | None = Depends(current_user_id),
                      services: MemoryKnowledge = Depends(get_services)):
    """A memory past its review date kept by the user: the next review moves forward (and it is confirmed)."""
    _owned_memory(services, memory_id, user_id)
    return _with_review_state(services.long_term_memory.keep(memory_id))


@router.delete("/memory/{memory_id}", **typed(Deleted))
async def delete_memory(memory_id: str, user_id: str | None = Depends(current_user_id),
                        services: MemoryKnowledge = Depends(get_services)):
    _owned_memory(services, memory_id, user_id)
    deleted = services.long_term_memory.delete(memory_id, user_id, actor=ACTOR_USER)
    if deleted:
        photo_store(services).remove(memory_id, user_id)          # its photo goes with it (CarlEgid's own copy)
        from engine.memory.rule_hooks.store import rule_hook_store
        rule_hook_store(services).remove_for_memory(memory_id)    # and the automatic check of a rule (SG-5)
    return {"deleted": deleted}


# --------------------------------------------------------------------------- #
# Permanent instructions (personal for the users, shared file for the guest) and working memory
# --------------------------------------------------------------------------- #

@router.get("/instructions", **typed(Instructions))
async def get_instructions(user_id: str | None = Depends(current_user_id), services: ChatMemory = Depends(get_services)):
    text = services.users.get_instructions(user_id) if user_id else services.user_instructions.read()
    return {"text": text}


@router.put("/instructions", **typed(Instructions))
async def put_instructions(body: InstructionsBody, user_id: str | None = Depends(current_user_id),
                           services: ChatMemory = Depends(get_services)):
    text = services.users.set_instructions(user_id, body.text) if user_id else services.user_instructions.write(body.text)
    return {"text": text}


@router.put("/conversations/{conversation_id}/working-memory", **typed(WorkingMemoryText))
async def put_working_memory(conversation_id: str, body: WorkingMemoryBody, user_id: str | None = Depends(current_user_id),
                             services: ChatMemory = Depends(get_services)):
    owned_conversation(services, conversation_id, user_id)
    return {"content": services.working_memory.set(conversation_id, body.content)}


# --------------------------------------------------------------------------- #
# Learned skills
# --------------------------------------------------------------------------- #

@router.get("/skills", **typed(list[LearnedSkill]))
async def list_skills(user_id: str | None = Depends(current_user_id), services: MemoryKnowledge = Depends(get_services)):
    return services.skills.list(user_id)


@router.get("/learning/counts")
async def learning_counts(user_id: str | None = Depends(current_user_id), services: MemoryKnowledge = Depends(get_services)):
    """How much the engine has learned for this user (the benchmark records it: frozen memory must keep it still)."""
    memories = services.long_term_memory.list_all(user_id)
    return {"lessons": services.lessons.count(user_id) if services.lessons else 0,
            "skills": len(services.skills.list(user_id)) if services.skills else 0,
            "feedback_rules": sum(1 for m in memories if m.get("type") == "feedback")}


@router.get("/skills/{skill_id}/export")
async def export_skill_folder(skill_id: str, user_id: str | None = Depends(current_user_id),
                              services: MemoryKnowledge = Depends(get_services)):
    """A learned skill as a portable SKILL.md folder (zip). Per user: only the caller's own skills (404 otherwise)."""
    from fastapi.responses import Response

    from engine.memory.agent_skills import skill_folder_zip

    skill = services.skills.get(skill_id) if services.skills else None
    if not skill or skill["user_id"] != user_id:
        raise HTTPException(status_code=404, detail=msg("Skill not found"))
    folder, data = skill_folder_zip(skill)
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{folder}.zip"'})


@router.delete("/skills/{skill_id}", **typed(Deleted))
async def delete_skill(skill_id: str, user_id: str | None = Depends(current_user_id), services: MemoryKnowledge = Depends(get_services)):
    return {"deleted": services.skills.delete(skill_id, user_id)}


# --------------------------------------------------------------------------- #
# Behaviour profiles
# --------------------------------------------------------------------------- #

@router.get("/profiles", **typed(list[BehaviourProfile]))
async def list_profiles(services: AgentCatalogue = Depends(get_services)):
    return [p.to_dict() for p in services.profiles.list()]


@router.post("/profiles", dependencies=[Depends(require_owner)], **typed(BehaviourProfile))
async def save_profile(body: ProfileBody, services: AgentCatalogue = Depends(get_services)):
    try:
        return services.profiles.upsert(body.label, body.description, body.directives, body.options, body.id,
                                        model=body.model, tools=body.tools, starters=body.starters, emoji=body.emoji,
                                        collection=body.collection, verification=body.verification).to_dict()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc


@router.delete("/profiles/{profile_id}", dependencies=[Depends(require_owner)], **typed(Deleted))
async def delete_profile(profile_id: str, services: AgentCatalogue = Depends(get_services)):
    return {"deleted": services.profiles.delete(profile_id)}
