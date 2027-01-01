"""
Tools that involve other models (specialist agents).

  - analyze_image  has an image analysed by the vision model
  - ask_model      delegates a sub-task to another local LLM
                   (e.g. the "coder" model for complex code) and reports its answer
"""

from __future__ import annotations

import os
from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.base import Tool, ToolContext, ToolResult, truncate
from engine.core.service_views import ConversationStorage, MediaBackends, ModelAccess


class AnalyzeImageTool(Tool):
    name = "analyze_image"
    read_only = True
    path_scope = "file_read"
    paths_from_process_cwd = True
    group = "media"
    description = (
        "Analyses an image on disk with the vision model (description, text, objects, positions...): for images "
        "generated, downloaded or made by scripts, or if the current model cannot see images."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Image path"},
            "question": {"type": "string", "default": "Describe the image in detail.", "description": "What to ask"},
        },
        "required": ["path"],
    }

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        path = Path(os.path.expanduser(str(arguments.get("path", "")))).resolve()
        if not path.is_file():
            return ToolResult.failure(f"image not found: {path}")
        note = ""
        from engine.formats.photos import is_photo_file
        if is_photo_file(path):
            # PSD / camera RAW / EXR / HEIC: the model sees a converted preview (engine/formats/photos); say which one, and
            # fail clearly when there is none (e.g. HEIC without a decoder installed)
            import asyncio

            from engine.llm.context.context_builder import encode_image
            from engine.formats.photos import PhotoError
            from engine.formats.photos.convert import preview_image, short_description
            try:
                if not await asyncio.to_thread(encode_image, str(path)):     # cached: describe_path reuses it
                    await asyncio.to_thread(preview_image, path)               # raises with the reason
                    raise PhotoError("no preview could be made")
                note = await asyncio.to_thread(short_description, path)
            except (PhotoError, OSError, ValueError, MemoryError) as exc:
                return ToolResult.failure(f"cannot show {path.name} to the vision model: {exc}")
        await context.status(msg("Analysing the image with the vision model"))
        services: MediaBackends = context.services
        answer = await services.vision.describe_path(path, arguments.get("question") or "Describe the image in detail.",
                                                     **({"scene": True} if made_here(path, context) else {}))
        return ToolResult(f"{answer}\n(File: {note})" if note else answer)


def made_here(path: Path, context: ToolContext) -> bool:
    """A picture CarlEgid made in this chat (its working folder, or a file registered as generated): judged as a scene
    (agent.analyze_image_scene_mode; vision_service.SCENE_PROMPT), not read as the person's document."""
    services: ConversationStorage = context.services
    if getattr(getattr(services.settings, "agent", None), "analyze_image_scene_mode", True) is not True:
        return False
    try:
        if path.is_relative_to(Path(os.path.realpath(context.workspace))):
            return True
        row = services.files.get_by_path(str(path))
    except Exception:                                    # unknown: read as before
        return False
    return bool(row and row.get("origin") == "generated")


class AskModelTool(Tool):
    name = "ask_model"
    read_only = True
    group = "models"
    description = (
        "Delegates a request to another local LLM model and returns its answer. Use it for specialist sub-tasks "
        "(e.g. complex code with a coder model). The delegated model does not see the conversation and has "
        "no tools: include all the necessary context in the prompt."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "model": {"type": "string", "description": "Ollama model name"},
            "prompt": {"type": "string", "description": "Complete, self-contained request"},
        },
        "required": ["model", "prompt"],
    }

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        name = str(arguments.get("model", "")).strip()
        services: ModelAccess = context.services
        model = await services.models.get(name)
        if not model or model.source != "ollama":
            available = ", ".join(m.name for m in await services.models.list_models() if m.source == "ollama")
            return ToolResult.failure(f"model not available: {name}. Available: {available}")
        await context.status(msg("Delegating to {model}", model=name))
        reply = await services.ollama.chat(
            name, [{"role": "user", "content": str(arguments.get("prompt", ""))}],
            think=False if model.has_thinking else None,
        )
        return ToolResult(truncate(reply.get("content") or "(empty answer)", services.settings.agent.max_tool_output_chars))
