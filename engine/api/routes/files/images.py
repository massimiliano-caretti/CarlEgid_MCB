"""
Image editing started from the interface: the user paints the area to change on an
image of the chat, writes what should appear there, and the result is added to the
conversation (no language model in the loop, except to turn the instruction into an
English prompt for the image model).
"""

from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from engine.agents.chat.runner import ChatRunner
from engine.agents.loop.invoke import ORIGIN_API, invoke_tool
from engine.api.contracts import typed
from engine.api.contracts.media_jobs import PaintedEdit
from engine.api.dependencies import current_user_id, get_access, get_chat_runner, get_services, owned_conversation
from engine.api.network_limits import heavy_slot
from engine.security.auth.access_policy import Access
from engine.core.i18n import msg
from engine.app.container import EngineServices
from engine.tools.framework.base import ToolContext
from engine.tools.media.image_edit import EditImageTool
from engine.core.service_views import ModelAccess

router = APIRouter(prefix="/api/images", tags=["images"])

MAX_MASK_BYTES = 20 * 1024 * 1024
DEFAULT_MASKED_STRENGTH = 0.8          # a painted area is usually meant to change clearly
PROMPT_REQUEST = """Turn this image-editing instruction into a short English description of what must be visible in the
edited area (subject, colours, style), suitable as a prompt for an image model. Reply with the description only.

Instruction: {instruction}"""


async def english_prompt(services: ModelAccess, instruction: str) -> str:
    """The image model wants English: the instruction is translated by the fast model (kept as it is on failure)."""
    try:
        reply = await services.ollama.chat(services.settings.ollama.title_model,
                                           [{"role": "user", "content": PROMPT_REQUEST.format(instruction=instruction)}],
                                           think=False, options={"temperature": 0.2, "num_predict": 120})
        return (reply.get("content") or "").strip().strip('"') or instruction
    except Exception:
        return instruction


@router.post("/edit", **typed(PaintedEdit))
async def edit_painted_area(file_id: str = Form(...), instruction: str = Form(...), strength: float = Form(DEFAULT_MASKED_STRENGTH),
                            mask: UploadFile = File(...), user_id: str | None = Depends(current_user_id),
                            access: Access = Depends(get_access),
                            services: EngineServices = Depends(get_services), runner: ChatRunner = Depends(get_chat_runner)):
    async with heavy_slot(services.settings, access):              # network users: one image edit at a time
        return await _edit_painted_area(file_id, instruction, strength, mask, user_id, services, runner)


async def _edit_painted_area(file_id: str, instruction: str, strength: float, mask: UploadFile, user_id: str | None,
                             services: EngineServices, runner: ChatRunner) -> dict:
    source = services.files.get(file_id)
    if not source or not Path(source["path"]).exists():
        raise HTTPException(status_code=404, detail=msg("Image not found"))
    conversation = owned_conversation(services, source["conversation_id"], user_id)
    if runner.is_busy(conversation["id"]):
        raise HTTPException(status_code=409, detail=msg("Wait for the answer to finish"))
    if not instruction.strip():
        raise HTTPException(status_code=400, detail=msg("Write what should appear in the painted area"))
    mask_bytes = await mask.read(MAX_MASK_BYTES + 1)
    if len(mask_bytes) > MAX_MASK_BYTES:
        raise HTTPException(status_code=413, detail=msg("The mask is too large"))
    mask_info = services.files.save_bytes(conversation["id"], "mask.png", mask_bytes, origin="upload")

    async def no_events(event) -> None:
        return None

    context = ToolContext(conversation_id=conversation["id"], model_name="", services=services, emit=no_events, user_id=user_id)
    # the one path of the calls from outside a turn (engine/agents/loop/invoke.py): strict arguments, path rules, audit
    tool = EditImageTool()
    result = await invoke_tool(services, context, tool.name, {
        "path": source["path"], "mask_path": mask_info["path"], "strength": max(0.2, min(strength, 0.95)),
        "prompt": await english_prompt(services, instruction.strip())}, ORIGIN_API, tool=tool)
    if not result.ok or not result.files:
        raise HTTPException(status_code=500, detail=result.output[-300:])
    produced = [services.files.register(conversation["id"], path, origin="generated") for path in result.files]
    store = services.conversations
    store.add_message(conversation["id"], "user", f"✏️ {instruction.strip()}", attachments=[source])
    answer = store.add_message(conversation["id"], "assistant", "", attachments=produced)
    return {"message": answer, "files": produced}
