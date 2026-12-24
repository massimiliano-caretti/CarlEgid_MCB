"""
3D models: creation (create_3d_model) and the reading used by inspect_file / summarize_document.

create_3d_model builds a scene of named primitive parts (engine/formats/mesh3d/scene.py) and writes, into the chat's outputs
folder: STL and 3MF for printing (millimetres, on the bed, part colours in 3MF, a printability report), OBJ + MTL
and GLB for Blender (named parts, colours, metres, Y up), a Blender Python script that rebuilds the scene with real
Blender primitives; a .blend when the blender program exists (the script run headless in the sandbox, network off,
time limit); G-code only when a slicer program exists (a separate slicing step on the STL). A PNG preview is always
attached. Like create_document, it only writes into the chat's own folder (policy in settings.yaml: tool_policies).

It is NOT one of the core tools: engine/agents/tool_choice/tool_selector/ offers it only when the request mentions 3D printing,
STL / 3MF / OBJ / GLB, Blender or 3D models (several languages), and never through the semantic extras, so the
prompt of unrelated turns stays byte-identical.

inspect_3d(): the description of a 3D file (mesh statistics or header information), the object list of a .blend
read by Blender when installed (sandboxed, scripts in the file never run), and a PNG preview.

Both add a "model3d" chat card (viewer_card) with "Open in 3D viewer": the interactive WebGL viewer of the right panel
(interface/js/components/model3d_viewer.js) opens the GLB (or STL...) by file id; formats the browser does not parse
come converted by GET /api/files/{id}/model.glb (engine/api/routes/files/files.py, per user).
"""

from __future__ import annotations

import asyncio
import re
import shutil
from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.base import Tool, ToolContext, ToolResult, truncate
from engine.tools.framework.receipts import MEDIA
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.media.model3d_schemas import DEFAULT_FORMATS, DESCRIPTION, FORMAT_ALIASES, FORMATS, INPUT_SCHEMA
from engine.core.service_views import SettingsView


def model3d_settings(context: ToolContext):
    from engine.core.settings import Model3DSettings

    services: SettingsView = context.services
    return getattr(services.settings, "model3d", None) or Model3DSettings()


def _preview_size(settings) -> tuple[int, int]:
    width = max(160, min(2048, int(getattr(settings, "preview_px", 640) or 640)))
    return width, width * 3 // 4


async def _run_program(context: ToolContext, command: list[str], readable: list[Path], writable: list[Path],
                       timeout_s: float, label: str, env: dict[str, str] | None = None):
    """
    A 3D program (blender, a slicer) in the task sandbox: network off, only the given paths, time limit; env: extra
    variables (a slicer's library and definition folders: engine/formats/mesh3d/programs.py slicer_environment).
    """
    from engine.sandbox.core import PURPOSE_SCRIPT, plan_for, run_sandboxed

    program = Path(command[0]).resolve()
    plan = plan_for(context, purpose=PURPOSE_SCRIPT, readable=[*readable, program.parent.parent], writable=writable,
                    cwd=context.workspace, network=False, include_project=False, timeout_s=timeout_s)
    return await run_sandboxed(plan, command, context.workspace, timeout_s, extra_env=env or None,
                               workspace=context.workspace, label=label)


async def inspect_3d(path: Path, context: ToolContext, preview: bool = True) -> ToolResult:
    """Description + preview of a 3D file (used by inspect_file and summarize_document)."""
    from engine.formats.mesh3d.preview import render_file
    from engine.formats.mesh3d.programs import INSTALL_BLENDER, blend_listing_command, find_blender, parse_blend_listing
    from engine.formats.mesh3d.readers import MESH_SUFFIXES, MeshError, describe_3d_file

    settings = model3d_settings(context)
    try:
        text = await asyncio.to_thread(describe_3d_file, path)
    except (MeshError, OSError, ValueError) as exc:
        return ToolResult.failure(f"3D file not read: {exc}")
    files: list[Path] = []
    if path.suffix.lower() == ".blend":
        blender = find_blender(settings.blender)
        if blender:
            run = await _run_program(context, blend_listing_command(blender, path), [path], [], settings.blender_timeout_s,
                                     f"blender list {path.name}")
            listing = parse_blend_listing(run.output)
            text += "\n" + (listing or f"Blender could not list the objects: {truncate(run.output.strip(), 600)}")
        else:
            text += f"\n(For the full object list with sizes, {INSTALL_BLENDER}.)"
    if preview and (path.suffix.lower() in MESH_SUFFIXES or path.suffix.lower() in (".gcode", ".gco", ".g")):
        from engine.coding.workspace.scratch import scratch_dir
        from engine.security.guards.user_files import render_preview
        target = context.workspace / "outputs" / f"{_stem(path.stem)}_preview.png"
        try:
            # Rendered in scratch, delivered only where it replaces nothing different (deletion guard)
            target = await asyncio.to_thread(render_preview, target,
                                             lambda out: render_file(path, out, *_preview_size(settings)),
                                             scratch_dir(context))
            files.append(target)
            text += f"\nPreview: {target}"
        except (MeshError, ValueError, OSError, MemoryError) as exc:
            text += f"\n(No preview: {exc})"
    card = None
    if preview and path.suffix.lower() in MESH_SUFFIXES:
        # The inspected file itself is what the viewer opens: registered in this chat (a reference, not a copy) so the
        # per-user viewer route serves it to this chat's owner only
        card = viewer_card(context, [path], path.name, files[0] if files else None, origin="inspected")
    services: SettingsView = context.services
    return with_viewer(ToolResult(truncate(text, services.settings.agent.max_tool_output_chars), files=files),
                       card, settings)


# The file the web viewer opens, best first: GLB carries the part names and colours, STL is the printed model
VIEWER_PREFERENCE = (".glb", ".stl", ".obj", ".3mf", ".ply", ".off", ".gltf", ".sh3d")


def viewer_card(context: ToolContext, files: list[Path], title: str, preview: Path | None = None,
                origin: str = "generated", route: str = "") -> dict | None:
    """
    The chat card with "Open in 3D viewer" (interface/js/components/model3d_viewer.js): the best mesh file among
    `files`, registered in the chat now so the card can name it by id (the loop's own registration of the same path in
    the same chat returns the same row). The PNG preview stays the inline image; the card also names it as the
    fallback of a browser without WebGL. Nothing of the card reaches the model (cards are chat attachments only).
    route: how a generated mesh was made (library | code | photo, engine/formats/mesh3d/route_notice.py): the card and
    the viewer show its notice (OBJ-5); "" for a file the user gave.
    """
    from engine.core.ids import new_id

    ranked = sorted((f for f in files if f.suffix.lower() in VIEWER_PREFERENCE and f.is_file()),
                    key=lambda f: VIEWER_PREFERENCE.index(f.suffix.lower()))
    store = getattr(context.services, "files", None)
    if not ranked or store is None:
        return None
    info = store.register(context.conversation_id, ranked[0], origin=origin)
    card = {"id": new_id(), "kind": "model3d", "name": title, "file_id": info["id"], "file_name": info["name"],
            "format": ranked[0].suffix.lower().lstrip("."), **({"route": route} if route else {})}
    if preview is not None and preview.is_file():
        card["preview_id"] = store.register(context.conversation_id, preview, origin="generated")["id"]
    return card


def with_viewer(result: ToolResult, card: dict | None, settings) -> ToolResult:
    """
    The viewer card on the result: a chat card (button "Open in 3D viewer"), or with model3d.open_viewer a preview
    that the right panel opens at once (and reopens with the chat, like the other previews). The output text, the
    only thing the model reads, is the same either way.
    """
    if card is None:
        return result
    if getattr(settings, "open_viewer", False):
        result.preview = {**card, "kind": "preview", "preview_kind": "model3d", "title": card["name"]}
    else:
        result.cards = [card]
    return result


def _stem(text: str) -> str:
    """The file stem of a name, without a 3D extension the model put in it ("cube_20mm.stl" -> "cube_20mm")."""
    text = re.sub(r"\.(?:stl|3mf|obj|glb|gltf|blend|gcode|ply)$", "", text.strip(), flags=re.IGNORECASE)
    return re.sub(r"[^\w\-]+", "_", text).strip("_")[:80] or "model"


class Create3DModelTool(Tool):
    name = "create_3d_model"
    # its files checked: not empty, the format their name says, a sound / video longer than 0 s (SG-2)
    file_receipts = MEDIA
    group = "documents"
    description = DESCRIPTION
    input_schema = INPUT_SCHEMA
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    @staticmethod
    def choice_words(arguments: dict) -> dict:
        """A call that names only a photo (the photo route, engine/tools/media/photo_mesh.py: an argument the schema
        does not advertise) gets the required scene filled, so the strict check lets it through."""
        photo = arguments.get("photo")
        if isinstance(photo, str) and photo.strip() and not arguments.get("scene"):
            return {**arguments, "scene": {"name": Path(photo.strip()).stem or "photo"}}
        return arguments

    def permission_summary(self, arguments: dict) -> str:
        if isinstance(arguments.get("photo"), str) and arguments["photo"].strip():
            return f"create_3d_model: 3D from the photograph {Path(arguments['photo']).name} (TripoSR, GPU)"
        scene = arguments.get("scene") if isinstance(arguments.get("scene"), dict) else {}
        parts = scene.get("parts") if isinstance(scene.get("parts"), list) else []
        return (f"create_3d_model: {arguments.get('filename') or scene.get('name') or 'model'} "
                f"({len(parts)} parts) -> {', '.join(arguments.get('formats') or DEFAULT_FORMATS)}")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.mesh3d import scene as scene_module
        from engine.formats.mesh3d.preview import render_model

        if isinstance(arguments.get("photo"), str) and arguments["photo"].strip():
            from engine.tools.media.photo_mesh import photo_to_mesh       # OBJ-3: TripoSR, model3d.photo_to_3d
            return await photo_to_mesh(context, arguments)
        settings = model3d_settings(context)
        requested = arguments.get("formats") or list(DEFAULT_FORMATS)
        if isinstance(requested, str):
            requested = [f.strip() for f in requested.split(",")]
        formats = [f.lower().lstrip(".") for f in requested]
        formats = ["blender" if f in FORMAT_ALIASES else f for f in formats]
        unknown = [f for f in formats if f not in FORMATS]
        if unknown:
            return ToolResult.failure(f"unknown formats {unknown}: use {', '.join(FORMATS)}")
        try:
            scene = await asyncio.to_thread(scene_module.build_scene, arguments.get("scene") or {}, int(settings.segments))
        except scene_module.SceneError as exc:
            return ToolResult.failure(f"scene not valid: {exc}")
        stem = _stem(str(arguments.get("filename") or scene.name))
        outputs = context.workspace / "outputs"
        outputs.mkdir(parents=True, exist_ok=True)
        from engine.security.guards.user_files import free_stem
        from engine.storage import ai_mark
        # Deletion guard: a new stem when any file of this call would replace one delivered earlier
        stem = free_stem(outputs, stem, [".stl", ".3mf", ".obj", ".mtl", ".glb", ".blend", "_blender.py", ".gcode",
                                         "_preview.png"])
        await context.status(msg("Creating the 3D model {name}", name=stem))
        build_volume = tuple(float(v) for v in (list(settings.build_volume_mm) + [250.0] * 3)[:3])
        printed = scene.model(offset=scene_module.print_offset(scene, build_volume))
        ground = scene_module.ground_offset(scene)
        files: list[Path] = []
        notes: list[str] = []
        width, height = _preview_size(settings)
        preview = await asyncio.to_thread(render_model, scene.model(offset=ground), outputs / f"{stem}_preview.png", width, height)
        files.append(preview)
        if "stl" in formats or "gcode" in formats:
            files.append(await asyncio.to_thread(scene_module.write_stl, printed, outputs / f"{stem}.stl", scene.name))
        if "3mf" in formats:
            files.append(await asyncio.to_thread(scene_module.write_3mf, printed, outputs / f"{stem}.3mf", scene.name))
        if "obj" in formats:
            files += await asyncio.to_thread(scene_module.write_obj, scene, outputs / f"{stem}.obj", ground)
        if "glb" in formats:
            files.append(await asyncio.to_thread(scene_module.write_glb, scene, outputs / f"{stem}.glb", ground))
        if "blender" in formats:
            script = outputs / f"{stem}_blender.py"
            # the .blend can only be marked while Blender saves it: decided here, as mark_for does for the other files
            services: SettingsView = context.services
            marked = ai_mark.wanted(services.settings, ai_mark.owner_of(context))
            script.write_text(scene_module.blender_script(scene, ground, int(settings.segments), marked), encoding="utf-8")
            files.append(script)
            notes.append(await self._save_blend(script, outputs / f"{stem}.blend", files, context, settings))
        if "gcode" in formats:
            notes.append(await self._slice(outputs / f"{stem}.stl", outputs / f"{stem}.gcode", files, context, settings))
        report = scene_module.printability(scene, build_volume, float(settings.min_feature_mm), float(settings.overhang_angle_deg))
        lines = [f"3D model '{scene.name}': {len(scene.parts)} parts ("
                 + ", ".join(f"{p.name}: {p.shape}" for p in scene.parts[:20]) + ("..." if len(scene.parts) > 20 else "") + ")"]
        lines.append("Created:\n" + "\n".join(f"- {f}" for f in files))
        if "stl" in formats or "3mf" in formats or "gcode" in formats:
            lines.append(report.text(build_volume, float(settings.min_feature_mm), float(settings.overhang_angle_deg)))
        if any(f in formats for f in ("obj", "glb", "blender")):
            lines.append("Blender files: metres (1 mm = 0.001), named parts with their colours; OBJ and GLB are Y up as "
                         "Blender expects on import.")
        lines += [n for n in notes if n]
        lines.append("Note for the user: the model is built from simple primitives (boxes, spheres, cylinders...), "
                     "not sculpted; refine it in Blender if needed.")
        from engine.formats.mesh3d.route_notice import notice
        lines.append(notice("library"))                  # OBJ-5: the route named, never a measurement
        # the preview PNG and the GLB carry the "AI-generated" mark; the mesh is built from primitives, not invented
        await ai_mark.mark_for(context, files, route="library")
        card = viewer_card(context, files, scene.name, preview, route="library")
        return with_viewer(ToolResult("\n".join(lines), files=files), card, settings)

    @staticmethod
    async def _save_blend(script: Path, target: Path, files: list[Path], context: ToolContext, settings) -> str:
        from engine.formats.mesh3d.programs import INSTALL_BLENDER, blender_save_command, find_blender

        blender = find_blender(settings.blender)
        if not blender:
            return (f"No .blend saved: Blender is not installed on this computer ({INSTALL_BLENDER}). "
                    f"The script {script.name} rebuilds the model in Blender (Scripting > Run Script), or import the GLB.")
        await context.status(msg("Saving the .blend file with Blender"))
        run = await _run_program(context, blender_save_command(blender, script, target), [script], [target.parent],
                                 float(settings.blender_timeout_s), f"blender save {target.name}")
        if run.code == 0 and target.is_file():
            files.append(target)
            return f"Blender saved {target.name}."
        return f"Blender could not save the .blend: {truncate(run.output.strip(), 800)}"

    @staticmethod
    async def _slice(model: Path, target: Path, files: list[Path], context: ToolContext, settings) -> str:
        from engine.formats.mesh3d.programs import (INSTALL_SLICER, find_slicer, finish_gcode, slicer_command,
                                                    slicer_environment)

        found = find_slicer(settings.slicer)
        if not found:
            return f"No G-code: no slicer program on this computer ({INSTALL_SLICER}). Open the STL or 3MF in your slicer."
        kind, executable = found
        # OrcaSlicer names its G-code itself (plate_1.gcode) and adds result.json in --outputdir (live 2026-12-22: the
        # G-code was not found and both were left in the outputs): it slices into a hidden folder of its own, and
        # its G-code becomes target
        work = target.parent / f".{target.stem}_orca" if kind == "orca" else target.parent
        if kind == "orca":
            shutil.rmtree(work, ignore_errors=True)
            work.mkdir(parents=True)
        command = slicer_command(kind, executable, model, work / target.name, settings.slicer_config)
        if isinstance(command, str):
            return f"No G-code: {command}."
        await context.status(msg("Slicing the model for printing"))
        env, folders = slicer_environment(kind, executable, settings.slicer_config)
        readable = [model] + ([Path(settings.slicer_config)] if settings.slicer_config else []) + folders
        run = await _run_program(context, command, readable, [work], float(settings.slicer_timeout_s),
                                 f"slice {model.name}", **({"env": env} if env else {}))
        if kind == "orca":
            made = next(iter(sorted(work.glob("*.gcode"))), None)
            if made is not None:
                made.replace(target)
            shutil.rmtree(work, ignore_errors=True)
        produced = target if target.is_file() else next(iter(sorted(target.parent.glob(f"{model.stem}*.gcode"))), None)
        if run.code == 0 and produced is not None:
            files.append(produced)
            note = "" if settings.slicer_config else " with the slicer's default profile (set model3d.slicer_config for your printer)"
            warning = await asyncio.to_thread(finish_gcode, kind, produced)
            return f"G-code {produced.name} sliced by {Path(executable).name}{note}." + (f" {warning}" if warning else "")
        return f"The slicer failed: {truncate(run.output.strip(), 800)}"
