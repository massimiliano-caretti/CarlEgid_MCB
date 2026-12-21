"""
Proposal routes (curated learning): the "Make this a rule?" and project-knowledge cards and the memory panel.

  GET  /api/proposals                         pending proposals of the user (?status=all|pending|..., ?kind=rule|knowledge)
  GET  /api/proposals/{id}                    one proposal (the card reads its state: pending / confirmed / dismissed...)
  POST /api/proposals/{id}/confirm            Save (or Edit + Save with {"text": ...}): a rule becomes a feedback memory
                                              (origin "confirmed"); a knowledge proposal is written into the project;
                                              a shared label is kept (engine/memory/shared_labels.py);
                                              a recorded workflow writes its SKILL.md (owner only,
                                              engine/memory/workflow_recording.py); a promise check
                                              is answered ({"text": "kept" | "broken"}: PI22b, PD26); a memory
                                              whose file was deleted by hand is deleted too (RG-5); a general rule
                                              already saved (rule_memory_id) keeps the wording chosen (Keep general /
                                              Keep my words / Edit); "forwarded": how many sub-agents of the chat at
                                              work got a new rule (engine/agents/delegation/inbox.py); "hook_offer":
                                              the card offering a rule code can check as an automatic check, and a
                                              "rule_hook" card confirmed installs it ({"text": the command of a run
                                              hook, typed by the user}; engine/memory/rule_hooks, SG-5); a
                                              "desktop_note" the model proposed becomes a note of its program
                                              (DESK-13, engine/tools/desktop/note_commands.py: the local owner only)
  POST /api/proposals/{id}/dismiss            Dismiss
  GET  /api/projects/knowledge                knowledge base of the chat's open project (?conversation_id=)
  POST /api/projects/knowledge/propose        generate / refresh it: a proposal with the diff, written only on confirm
  POST /api/projects/init                     "/init": a draft CarlEgid.md of the chat's project (or of {"path"}, the
                                              editor's workspace) as a proposal with the diff, written only on confirm;
                                              an existing CarlEgid.md only gets the sections it lacks;
                                              {"file": "chat"}: the same for CarlEgid.chat.md (general notes)

Knowledge proposals write into a folder of the computer: only the owner (not network users) may confirm them.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.dependencies import current_user_id, get_access, get_services, owned_conversation
from engine.security.auth.access_policy import Access
from engine.core.i18n import msg
from engine.api.contracts.records import InitDraft, Proposal
from engine.api.contracts import typed
from engine.api.contracts.project_knowledge import InstructionsLint, KnowledgeProposed, ProjectKnowledgeText
from engine.core.service_views import ChatContext, ChatMemory, ConversationStorage, MemoryKnowledge

router = APIRouter(prefix="/api", tags=["proposals"])


class ConfirmBody(BaseModel):
    text: str | None = None


class KnowledgeBody(BaseModel):
    conversation_id: str
    model: str = ""                    # resident model for the optional summary ("" = deterministic facts only)


class InitBody(BaseModel):
    conversation_id: str | None = None  # the chat whose open project is drafted
    path: str | None = None             # or a project folder (VS Code: the workspace), validated like an opened project
    model: str = ""                     # resident model for the optional summary ("" = deterministic facts only)
    file: str = "carlegid"              # "carlegid" = CarlEgid.md, "chat" = CarlEgid.chat.md (general notes)


def _store(services: MemoryKnowledge):
    from engine.memory.proposals import proposal_store
    return proposal_store(services)


def _owned(services: MemoryKnowledge, proposal_id: str, user_id: str | None) -> dict:
    proposal = _store(services).get(proposal_id)
    if not proposal or proposal.get("user_id") != user_id:
        raise HTTPException(status_code=404, detail=msg("Proposal not found"))
    return proposal


def _project_folder(services: ConversationStorage, conversation: dict) -> Path | None:
    folder = conversation.get("code_folder")
    if not folder and conversation.get("project_id") and services.projects:
        project = services.projects.get(conversation["project_id"])
        folder = project.get("folder") if project else None
    path = Path(folder).resolve() if folder else None
    return path if path and path.is_dir() else None


@router.get("/proposals", **typed(list[Proposal]))
async def list_proposals(status: str = "pending", kind: str | None = None, user_id: str | None = Depends(current_user_id),
                         services: MemoryKnowledge = Depends(get_services)):
    from engine.memory.proposals import public
    return [public(p) for p in _store(services).list(user_id, None if status == "all" else status, kind)]


@router.get("/proposals/{proposal_id}", **typed(Proposal))
async def get_proposal(proposal_id: str, user_id: str | None = Depends(current_user_id),
                       services: MemoryKnowledge = Depends(get_services)):
    from engine.memory.proposals import public
    return public(_owned(services, proposal_id, user_id))


@router.post("/proposals/{proposal_id}/confirm", **typed(Proposal))
async def confirm_proposal(proposal_id: str, body: ConfirmBody, user_id: str | None = Depends(current_user_id),
                           access: Access = Depends(get_access), services: ChatMemory = Depends(get_services)):
    from engine.coding.turn.project_knowledge import KnowledgeError, apply_knowledge_proposal
    from engine.memory.correction_learner import ProposalError, confirm_rule_proposal
    from engine.memory.long_term_memory.files import FileDeletionError, confirm_file_deletion, is_file_deletion
    from engine.memory.learning_proposals import LearningProposalError, confirm_learning_proposal, is_learning_proposal
    from engine.memory.proposals import KIND_KNOWLEDGE, public
    from engine.memory.shared_labels import SharedLabelError, confirm, is_shared_label
    from engine.memory.workflow_recording import WorkflowRecordingError, confirm_recorded_skill, is_recorded_skill

    from engine.memory.rule_hooks.offers import RuleHookError, install, is_rule_hook, offer

    proposal = _owned(services, proposal_id, user_id)
    if proposal.get("kind") == "desktop_note":                 # DESK-13: a desktop note, kept for its program
        return public(await _desktop_note(services, access, proposal_id, user_id, body.text))
    try:
        if is_rule_hook(proposal):                             # a rule made an automatic check (SG-5): its hook
            updated, hook = install(services, proposal_id, user_id, body.text, access.restricted)
            return {**public(updated), "hook": hook}
        if is_file_deletion(proposal):                         # a memory file deleted by hand: the memory goes too
            return public(confirm_file_deletion(services, proposal_id, user_id))
        if is_recorded_skill(proposal):                        # a recorded workflow: its SKILL.md folder is written
            if access.restricted:
                raise HTTPException(status_code=403, detail=msg("This feature is reserved for the owner of CarlEgid"))
            return public(await asyncio.to_thread(confirm_recorded_skill, services, proposal_id, user_id, body.text))
        if is_shared_label(proposal):                          # a label shared with the owner (R8.2, GR2)
            if access.restricted:
                raise HTTPException(status_code=403, detail=msg("This feature is reserved for the owner of CarlEgid"))
            return public(confirm(services, proposal_id, user_id, body.text))
        if proposal.get("kind") == KIND_KNOWLEDGE:
            if access.restricted:
                raise HTTPException(status_code=403, detail=msg("This feature is reserved for the owner of CarlEgid"))
            return public(apply_knowledge_proposal(services, proposal_id, user_id, body.text))
        if is_learning_proposal(proposal):                     # a skill or a workflow example learned from a turn
            return public(await confirm_learning_proposal(services, proposal_id, user_id, body.text))
        learned = await confirm_rule_proposal(services, proposal_id, user_id, body.text)
    except (ProposalError, KnowledgeError, LearningProposalError, SharedLabelError, WorkflowRecordingError,
            FileDeletionError, RuleHookError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    forwarded = 0
    if not proposal.get("rule_memory_id"):                    # a new rule: the chat's agents at work get it too
        from engine.memory.correction_learner.forward import forward
        forwarded = forward(proposal.get("conversation_id"), user_id, learned.memory.get("description") or "")
    hook_offer = None if proposal.get("rule_memory_id") else offer(      # a new rule code can check: its card (SG-5)
        services, learned.memory, user_id, proposal.get("conversation_id"), str(proposal.get("own_words") or ""))
    return {**public(_store(services).get(proposal_id) or proposal), "memory": learned.memory, "forwarded": forwarded,
            "hook_offer": public(hook_offer) if hook_offer else None}


async def _desktop_note(services: ChatMemory, access: Access, proposal_id: str, user_id: str | None,
                        text: str | None) -> dict:
    if access.restricted or not access.local:
        raise HTTPException(status_code=403, detail=msg("This feature is reserved for the owner of CarlEgid"))
    from engine.tools.desktop import app_notes, note_commands

    try:
        return note_commands.confirm(services, proposal_id, user_id, text)
    except app_notes.NotKept as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/proposals/{proposal_id}/dismiss", **typed(Proposal))
async def dismiss(proposal_id: str, user_id: str | None = Depends(current_user_id),
                  services: MemoryKnowledge = Depends(get_services)):
    from engine.memory.correction_learner import dismiss_proposal
    from engine.memory.proposals import public

    _owned(services, proposal_id, user_id)
    return public(dismiss_proposal(services, proposal_id, user_id))


@router.get("/projects/knowledge", **typed(ProjectKnowledgeText))
async def project_knowledge(conversation_id: str, user_id: str | None = Depends(current_user_id),
                            access: Access = Depends(get_access), services: ConversationStorage = Depends(get_services)):
    from engine.coding.turn.project_knowledge import KNOWLEDGE_FILE, knowledge_location, knowledge_path, read_knowledge

    if access.restricted:
        raise HTTPException(status_code=403, detail=msg("This feature is reserved for the owner of CarlEgid"))
    root = _project_folder(services, owned_conversation(services, conversation_id, user_id))
    if root is None:
        raise HTTPException(status_code=404, detail=msg("No project is open in this chat"))
    location = knowledge_location(root, getattr(services.settings.agent, "knowledge_location", "file"))
    path = knowledge_path(root, location)
    return {"project_root": str(root), "location": location, "path": str(path),
            "file": KNOWLEDGE_FILE if location == "file" else "CarlEgid.md", "text": read_knowledge(root, location)}


@router.get("/projects/instructions-lint", **typed(InstructionsLint))
async def instructions_lint(conversation_id: str, user_id: str | None = Depends(current_user_id),
                            access: Access = Depends(get_access), services: ConversationStorage = Depends(get_services)):
    """What the project's instruction files mention that does not exist now, or what is cut (instruction_lint.py)."""
    from engine.coding.knowledge.instruction_lint import instruction_files, lint_project_cached

    if access.restricted:
        raise HTTPException(status_code=403, detail=msg("This feature is reserved for the owner of CarlEgid"))
    root = _project_folder(services, owned_conversation(services, conversation_id, user_id))
    if root is None:
        raise HTTPException(status_code=404, detail=msg("No project is open in this chat"))
    findings = await asyncio.to_thread(lint_project_cached, root, services.settings)
    files = await asyncio.to_thread(instruction_files, root)
    return {"project_root": str(root), "files": [path.relative_to(root).as_posix() for path in files],
            "findings": [finding.as_dict() for finding in findings],
            "enabled": bool(getattr(services.settings.agent, "instruction_lint", True))}


@router.post("/projects/knowledge/propose", **typed(KnowledgeProposed))
async def propose_knowledge(body: KnowledgeBody, user_id: str | None = Depends(current_user_id),
                            access: Access = Depends(get_access), services: ChatContext = Depends(get_services)):
    from engine.coding.turn.project_knowledge import propose_generation
    from engine.memory.proposals import public

    if access.restricted:
        raise HTTPException(status_code=403, detail=msg("This feature is reserved for the owner of CarlEgid"))
    root = _project_folder(services, owned_conversation(services, body.conversation_id, user_id))
    if root is None:
        raise HTTPException(status_code=404, detail=msg("No project is open in this chat"))
    proposal = await propose_generation(services, root, user_id, body.conversation_id, emit=None, model_name=body.model)
    return {"proposal": public(proposal) if proposal else None}


@router.post("/projects/init", **typed(InitDraft))
async def init_project(body: InitBody, user_id: str | None = Depends(current_user_id),
                       access: Access = Depends(get_access), services: ChatContext = Depends(get_services)):
    """"/init": a draft CarlEgid.md as a proposal (diff); {"proposal": null} when the file already has every section."""
    from engine.coding.knowledge.init_draft import propose_init
    from engine.coding.workspace.project import validate_code_folder
    from engine.memory.proposals import public

    if access.restricted:
        raise HTTPException(status_code=403, detail=msg("This feature is reserved for the owner of CarlEgid"))
    conversation = owned_conversation(services, body.conversation_id, user_id) if body.conversation_id else None
    if body.path:
        try:
            root = validate_code_folder(body.path)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    else:
        root = _project_folder(services, conversation) if conversation else None
    if root is None:
        raise HTTPException(status_code=404, detail=msg("No project is open in this chat"))
    from engine.coding.knowledge.init_draft import INIT_FILES

    if body.file not in INIT_FILES:
        raise HTTPException(status_code=400, detail=msg("Unknown file"))
    proposal = await propose_init(services, root, user_id, body.conversation_id, model_name=body.model, file=body.file)
    return {"project_root": str(root), "exists": (root / INIT_FILES[body.file][0]).is_file(),
            "proposal": public(proposal) if proposal else None}
