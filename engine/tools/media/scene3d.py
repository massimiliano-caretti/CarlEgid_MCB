"""
create_3d_scene: a 3D video rendered by Blender from a short spec (docs/SCENE3D.md). The model does not write the
scene's Blender code (with scene3d.object_code on, only the code of an object the library does not know, built and
checked apart: scene3d_objects.py): it fills a few fields (setting, light, objects by plain name with where they stand and how they move, people,
shot and camera move, length); engine/formats/scene3d turns them into a plan of tested kits (the general composer:
docs/SCENE3D.md) that Blender runs in the task sandbox (network off), on the GPU held through the GPU coordinator
with the language models' VRAM freed first (generation.exclusive_gpu, as for ComfyUI): EEVEE, or Cycles for glass
and water and high quality (engine_choice.py); Cycles on the CPU when the GPU cannot be used. A GPU job short of
memory falls back: Cycles on the GPU -> EEVEE -> Cycles on the CPU. The frames become an MP4 with a poster, marked as AI-generated. What the
request's own words name and a weak model left out of the spec (the bowl and the table of "un pesce rosso dentro un
acquario sferico su un tavolo") is added by engine/formats/scene3d/completion.py, with a note, after
engine/formats/scene3d/tidy.py has split a compound name ("a bowl containing a goldfish") and given a motion to what
can do it (the fish swims, never the bowl); the length, the landscapes and what a thing does over time that the
request states ("20 secondi", "un bosco ... un lago tra le montagne", "corre ... arriva ... si ferma a pascolare")
win over the model's spec (engine/formats/scene3d/storyline.py). Quality high only when the request asks for it
(completion.honour_quality). No render starts that cannot finish in the time the call has (the agent loop's ceiling):
the plan is fitted first from the speed learned for this kind of scene (render_budget.py), then the first frames are
a probe whose measured pace chooses the plan (fewer samples, a smaller render scaled up, the faster denoiser, EEVEE,
on twos; shorter only when even the cheapest cannot finish), a render that slows down is made cheaper for its
remaining frames (pacing.py), and frames rendered before the time ran out are delivered as a shorter video
(scene3d_budget.py, docs/SCENE3D.md "The time one call has"). Objects a weak model left nameless are named from the
spec and the request (nameless.py).

Refused before anything runs: a scene the composer's validator cannot make physically sound (a bowl flying round
the room is repaired; what cannot be is never rendered: engine/formats/scene3d/validator.py); a turn about news or
real events (a made-up video of a real event is a fake, generation.made_up_event); a request for real or named people
(people are synthetic, MakeHuman; human figures among the objects are faceless mannequins); a length over
scene3d.max_seconds. Off by default (scene3d.enabled): with it off the tool is not registered, so no prompt changes.
It is offered only by keyword (tool_selector OPTIONAL_KEYWORD_TOOLS: 3D scene / animation / video, Blender render),
never as a semantic extra, and through `carlegid mcp-serve` only when integrations.mcp_serve.allow_modifying names it.
"""

from __future__ import annotations

import re
import time
from pathlib import Path

from engine.core.i18n import msg
from engine.core.service_views import SettingsView, ToolCatalogue
from engine.tools.framework.base import ERROR_INVALID_INPUT, Tool, ToolContext, ToolResult
from engine.tools.framework.receipts import MEDIA
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.media.scene3d_schemas import DESCRIPTION, INPUT_SCHEMA, OUTPUT_SCHEMA, choice_words, to_spec

TOOL_NAME = "create_3d_scene"
# Asking for a real or named person's likeness, in the interface languages (the people are always synthetic)
LIKENESS = re.compile(
    r"\bsosia\b|somigli|assomigli|identic[oaie] a\b|\bcome (?:il |la |lo )?(?:vero|vera)\b|persone? reali?\b|famos[oi]\b|"
    r"celebrit|\bvip\b|look(?:s|ing)? like\b|lookalike|resembl|real (?:person|people)|famous\b|"
    r"ressembl|sosie|célèbre|parecid|se parece|famos[oa]s?\b|doppelg[äa]nger|ähnlich wie|berühmt|похож|знаменит")
REAL_PEOPLE = ("Not rendered: the people in a 3D scene are synthetic (MakeHuman), never a real or named person or "
               "anyone's likeness. Offer the same scene with anonymous runners, walkers or cyclists.")
NO_FAKE_VIDEO = ("Not rendered: this request is about news or real events, and a made-up video of a real event is a "
                 "fake. Do not make one and do not say a video was made.")
# Measured peak of a 1280x720 EEVEE job (Blender 5.3, RTX 3070 Laptop): about 1.2 GB; with 0.9 GB free the ground and
# the sea came out black after the first frame; Cycles on the GPU 1.9 GB (docs/SCENE3D.md, engine_choice.MIN_FREE_MB)
EEVEE_MIN_FREE_MB = 1400
INSTALL = "install Blender (blender.org; 5.3.1 is the tested version) and set model3d.blender if it is not on the PATH"


def app_settings(context: ToolContext):
    """The engine settings, through the narrowest view (engine/core/service_views)."""
    services: SettingsView = context.services
    return services.settings


def scene3d_settings(context: ToolContext):
    from engine.core.settings import Scene3DSettings

    return getattr(app_settings(context), "scene3d", None) or Scene3DSettings()


def _status_line(event: dict, began: float) -> str | None:
    """The chat's status for one Blender event (None: nothing to show)."""
    kind = event.get("event")
    if kind == "start":
        return msg("Building the 3D scene: {kits}", kits=", ".join(event.get("kits") or []))
    if kind == "built":
        return msg("3D scene ready, rendering the frames on {engine}", engine=str(event.get("engine") or "Blender"))
    if kind == "frame":
        done, total = int(event.get("done") or 0), max(1, int(event.get("of") or 1))
        elapsed = time.monotonic() - began
        left = int(elapsed / max(1, done) * (total - done)) if done else 0
        return msg("Rendering the 3D video: frame {done} of {total} ({percent}%, about {left} s left)",
                   done=done, total=total, percent=done * 100 // total, left=left)
    return None


def _cpu_sized(spec, notes: list[str]):
    """
    The spec at the preview size for Cycles on the CPU when the GPU could not be used (measured: 3 s a frame at
    960x540, 41 s at 1280x720 with the old settings; 8 s of video is 192 frames). scene3d.render = cycles keeps the size.
    """
    import dataclasses

    if spec.resolution == "preview":
        return spec
    notes.append("on the CPU the video is made at 960x540 to keep the wait reasonable (about 3 s a frame)")
    return dataclasses.replace(spec, resolution="preview")


async def _short_of_vram(engine: str = "eevee") -> str:
    """Why a GPU job should not start ("" when it may): too little GPU memory free once the language models are out."""
    from engine.formats.scene3d.engine_choice import MIN_FREE_MB
    from engine.llm.residency.gpu_memory import query_gpu_memory

    need = EEVEE_MIN_FREE_MB if engine == "eevee" else MIN_FREE_MB.get(engine, EEVEE_MIN_FREE_MB)
    memory = await query_gpu_memory()
    if memory.available and memory.free_mb < need:
        name = "EEVEE" if engine == "eevee" else "Cycles on the GPU"
        return (f"only {int(memory.free_mb)} MiB of GPU memory free after freeing the language models ({name} needs "
                f"about {need} MiB, else it renders black frames or runs out of memory)")
    return ""


def _count(entry: dict) -> int:
    try:
        return max(1, int(entry.get("count") or 1))
    except (TypeError, ValueError):
        return 1


def _has_figures(spec) -> bool:
    """Whether an object of the scene is a human figure (the library draws it as a faceless mannequin)."""
    from engine.formats.scene3d.library import match_item

    return any(match_item(obj.name)[0] == "mannequin" for obj in spec.objects)


def scene_line(spec, plan: dict) -> str:
    """The answer's line on what the scene holds: the composer's summary, or the beach's fields."""
    people = ", ".join(f"{g.count} {g.kind}s ({g.pace})" for g in spec.actors.groups) or "no people"
    env = spec.environment
    summary = plan.get("summary") or {}
    if summary:
        light = summary.get("light") or env.sky.time_of_day
        things = "; ".join(summary.get("objects") or []) or "no objects"
        assets = summary.get("assets") or []
        return (f"Scene (as planned): {summary.get('setting') or env.kind}, {light} light; {things}; {people}; "
                f"{spec.camera.shot} shot, camera {spec.camera.move}"
                + (f"; CC0 assets: {', '.join(assets)}" if assets else "") + ".")
    return (f"Scene: {env.kind}, waves {env.sea.waves:g}, {env.sky.time_of_day}, clouds {env.sky.clouds:g}; "
            f"{people}; {spec.birds.count} gulls; {spec.camera.shot} shot.")


class Create3DSceneTool(Tool):
    name = TOOL_NAME
    visual_output = "video"                     # looked at before it is told (loop/visual_check.py)
    visual_repair = True
    # its files checked: not empty, the format their name says, a sound / video longer than 0 s (SG-2)
    file_receipts = MEDIA
    diagnostic_files = ("scene3d/*/plan.json", "scene3d/*/control.json")   # what Blender was told (diagnose_turn)
    title = "Create a 3D video scene"
    group = "media"
    keyword_only = True
    description = DESCRIPTION
    input_schema = INPUT_SCHEMA
    output_schema = OUTPUT_SCHEMA
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=False)

    @staticmethod
    def choice_words(arguments: dict) -> dict:
        """The model's own words mapped onto the declared choices ("bosco e lago" -> forest + lake: scene3d_schemas)."""
        return choice_words(arguments)

    def permission_summary(self, arguments: dict) -> str:
        people = sum(_count(g) for g in arguments.get("people") or [] if isinstance(g, dict))
        things = arguments.get("objects") or []
        objects = sum(_count(o) for o in things if isinstance(o, dict)) + sum(1 for o in things if isinstance(o, str))
        return msg("Render a 3D video with Blender (long operation, uses the GPU): {seconds} s, {setting}, "
                   "{objects} objects, {people} people", seconds=arguments.get("seconds") or 8,
                   setting=str(arguments.get("setting") or arguments.get("place") or "beach"), objects=objects,
                   people=people)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.mesh3d.programs import find_blender
        from engine.formats.scene3d import plan as plans
        from engine.formats.scene3d.completion import complete, honour_quality
        from engine.formats.scene3d.dressing import room_kind
        from engine.formats.scene3d.nameless import name_objects
        from engine.formats.scene3d.spec import SpecError, parse_spec
        from engine.formats.scene3d.storyline import complete_story
        from engine.formats.scene3d.tidy import tidy
        from engine.tools.media.generation import made_up_event
        from engine.tools.media.photo_style import request_of
        from engine.tools.media.scene3d_budget import Budget, call_seconds, load_speeds, scene_kind, speed_path

        settings = scene3d_settings(context)
        if not settings.enabled:
            return ToolResult.failure("3D scenes are off (scene3d.enabled in the settings): nothing was rendered.")
        if made_up_event(context):
            return ToolResult.failure(NO_FAKE_VIDEO)
        speeds = speed_path(context)
        factors, kinds, fixed, build = load_speeds(speeds)        # the speeds learned, per kind of scene too
        budget = Budget(time.monotonic() + call_seconds(self, arguments, context, settings), factors, speeds, kinds,
                        fixed=fixed, build=build)
        data, named = name_objects(to_spec(arguments), request_of(context))      # names a weak model put elsewhere
        try:
            spec, notes = parse_spec(data, float(settings.max_seconds), str(settings.default_quality))
            notes = named + notes
        except SpecError as error:
            return ToolResult.failure(f"Not rendered: {error}.", ERROR_INVALID_INPUT)
        spec, tidied = tidy(spec)                       # compound names split, motions to what can do them
        spec, completed = complete(spec, request_of(context))     # what the request names and the spec left out
        try:                                            # its length, landscapes and what things do over time
            spec, story = complete_story(spec, request_of(context), float(settings.max_seconds))
        except SpecError as error:
            return ToolResult.failure(f"Not rendered: {error}.", ERROR_INVALID_INPUT)
        completed += story
        spec, gated = honour_quality(spec, request_of(context), str(settings.default_quality))  # high only if asked
        notes += tidied + completed + gated
        if (spec.actors.groups or _has_figures(spec)) and LIKENESS.search(request_of(context).lower()):
            return ToolResult.failure(REAL_PEOPLE)
        blender = find_blender(getattr(getattr(app_settings(context), "model3d", None), "blender", "") or "")
        if not blender:
            return ToolResult.failure(f"Not rendered: Blender is not installed on this computer ({INSTALL}).")
        engine, engine_note = self._engine(settings)
        notes += [engine_note] if engine_note else []
        if engine_note:
            spec = _cpu_sized(spec, notes)
        from engine.formats.scene3d.validator import InvalidScene

        room = room_kind(request_of(context))                     # the room the request names, dressed to match
        from engine.tools.media.scene3d_assets import library_folder

        library = library_folder(context)                         # the person's downloaded assets, preferred

        coded: dict = {}                                          # objects built by code the model wrote

        def planned(spec, engine: str, device: str):
            return plans.build_plan(spec, engine=engine, device=device, threads=int(settings.threads),
                                    assets_dir=str(settings.assets_dir or ""), kits=plans.available_kits(), room=room,
                                    library_dir=library, snippets=coded)

        try:
            plan, plan_notes = planned(spec, engine, "CPU" if engine == "cycles" else "GPU")
            if getattr(settings, "object_code", False):           # what the library lacks: the model's own code
                from engine.tools.media.scene3d_objects import code_objects, merged

                made, said, tried = await code_objects(context, blender, plan, budget, spec.seed)
                coded.update(made)
                plan, plan_notes = planned(spec, engine, "CPU" if engine == "cycles" else "GPU") if made else (
                    plan, plan_notes)
                plan_notes = merged(plan_notes, tried) + said
        except InvalidScene as error:                   # the validator could not make it physically sound
            return ToolResult.failure(f"Not rendered: {error}. Nothing was made; offer a simpler scene.",
                                      ERROR_INVALID_INPUT)
        missing = [n for n in plan_notes if n.startswith("not installed")]
        notes += [n for n in plan_notes if not n.startswith("not installed")]
        budget.kind = scene_kind(spec)                  # its learned speed: a landscape is not a room
        return await self._render_in_time(context, settings, blender, budget, spec, plan, planned, notes, missing)

    async def _render_in_time(self, context: ToolContext, settings, blender: str, budget, spec, plan: dict, planned,
                              notes: list[str], missing: list[str]) -> ToolResult:
        """
        The render fitted to the call's time (scene3d_budget), then the fallbacks, each fitted again from the scene
        as asked to the time left and the speed just measured: Cycles on the GPU short of memory or too slow ->
        EEVEE on the GPU; EEVEE too slow -> EEVEE again, smaller or shorter; EEVEE short of memory -> Cycles on the
        CPU (never for time: it is slower). A render out of time with a second of frames or more is delivered
        shorter rather than lost.
        """
        from engine.formats.scene3d.engine_choice import REASONS
        from engine.tools.media.scene3d_budget import setup_of

        auto = str(settings.render or "auto").lower() == "auto"
        can_eevee = plan["render"]["device"] == "GPU" and str(settings.render or "auto").lower() != "cycles"
        asked, tried, done_runs = spec, set(), []
        samples = setup_of(spec, plan).samples                              # the asked quality's, before any fit
        asked_engine = plan["render"]["engine"]
        fitted = budget.fitted(spec, plan, planned, can_eevee, self._done(context, plan))
        while True:
            if not fitted.fit.fits:
                if done_runs:
                    break
                return self._no_time(budget, fitted)
            if fitted.setup.engine != "cycles" or fitted.setup.device != "GPU":
                notes = [n for n in notes if not n.startswith(REASONS)]
            spec, plan, setup = fitted.spec, fitted.plan, fitted.setup
            top = self._top(setup, samples, plan["render"]["engine"] == asked_engine)
            run, job_dir, plan, pacer = await self._render(context, settings, blender, plan, budget, setup, top,
                                                           can_eevee and auto)
            done_runs.append((run, job_dir, spec, plan, self._paced(list(fitted.notes), pacer, run.ok), pacer))
            if run.ok:
                break
            memory = run.gpu_memory or not run.first("frame")        # could not start, or ran out of GPU memory
            engine, device = plan["render"]["engine"], plan["render"]["device"]
            if engine == "cycles" and device == "GPU" and (memory or run.out_of_time) and "eevee" not in tried:
                step, why = ("eevee", "GPU"), f"Cycles on the GPU failed ({run.error[:160]})"
                then = "rendered with EEVEE on the GPU"
            elif run.too_slow and "again" not in tried:                 # the probe: even its cheapest is too slow
                name = "EEVEE" if engine == "eevee" else f"Cycles on the {device}"
                step, why, then = (engine, device), f"{name} was slower than estimated", "made again to finish in time"
                tried.update({"again", "eevee"})
            elif engine == "eevee" and auto and memory and not run.out_of_time and "cpu" not in tried:
                step, why, then = ("cycles", "CPU"), f"EEVEE failed ({run.error[:160]})", "rendered with Cycles on the CPU"
            else:
                break
            moved = step != (engine, device)
            tried.add("cpu" if step[1] == "CPU" and moved else "eevee")
            base = _cpu_sized(asked, notes) if step[1] == "CPU" and moved else asked
            plan, _ = planned(base, *step)
            fitted = budget.fitted(base, plan, planned, False, self._done(context, plan))
            notes.append(f"{why}: {then if fitted.fit.fits else 'no time left to make it again'}")
        run, job_dir, spec, plan, fit_notes, pacer = next((r for r in reversed(done_runs) if r[0].ok), done_runs[-1])
        if not run.ok and any(r[0].out_of_time for r in done_runs):
            for run, job_dir, spec, plan, fit_notes, pacer in reversed(done_runs):   # the latest frames that make a video
                said = notes + fit_notes
                short = self._partial(spec, plan, job_dir, run, said, pacer) if run.out_of_time else None
                if short is not None:
                    spec, plan = short
                    return await self._deliver(context, settings, spec, plan, run, job_dir, said, missing,
                                               pacer.line() if pacer else "", pacer)
        notes = notes + fit_notes
        if not run.ok:
            return ToolResult.failure(f"3D video NOT rendered: {run.error}. No video was saved; tell the person the "
                                      "render did not finish and offer to try again (a shorter or preview video is "
                                      "faster).")
        return await self._deliver(context, settings, spec, plan, run, job_dir, notes, missing,
                                   pacer.line() if pacer else "", pacer)

    @staticmethod
    def _top(setup, samples: int, same_engine: bool):
        """The best setup the probe may choose: the asked samples (the engine's own after a switch), the asked size,
        every frame, the usual denoiser."""
        import dataclasses

        from engine.formats.scene3d.render_budget import default_samples

        best = samples if same_engine else default_samples(setup.engine, setup.device, setup.quality)
        return dataclasses.replace(setup, samples=max(best, setup.samples), scale=100, step=1, denoise="")

    @staticmethod
    def _paced(fit_notes: list[str], pacer, finished: bool = True) -> list[str]:
        """The notes of a run: the probe's plan (against the best on the plan's engine) replaces the estimate's
        samples, size and twos; the estimate's engine and length stay (the probe cannot undo them)."""
        if pacer is None or pacer.chosen is None:
            return fit_notes
        kept = [n for n in fit_notes if n.startswith(("rendered with EEVEE instead", "the video is shorter"))]
        return kept + list(pacer.notes) + ([pacer.late] if pacer.late and not finished else [])

    @staticmethod
    def _done(context: ToolContext, plan: dict) -> int:
        from engine.tools.media.scene3d_budget import frames_on_disk

        return frames_on_disk(context.workspace / "scene3d" / plan["hash"] / "frames")

    @staticmethod
    def _no_time(budget, fitted) -> ToolResult:
        import dataclasses

        from engine.formats.scene3d.pacing import describe
        from engine.formats.scene3d.render_budget import MIN_SECONDS, estimate

        least = dataclasses.replace(fitted.setup, seconds=min(MIN_SECONDS, fitted.setup.seconds), done=0)
        return ToolResult.failure(
            f"3D video NOT rendered: even a {least.seconds:g} s video ({describe(least)}) would take about "
            f"{estimate(least, budget.factors_for(least.quality)).total_s:.0f} s and this call has "
            f"{max(0.0, budget.left()):.0f} s left. Nothing was started; tell the person and offer a shorter or "
            "simpler scene.")

    @staticmethod
    def _partial(spec, plan: dict, job_dir: Path, run, notes: list[str], pacer=None):
        """(spec, plan) of the frames already rendered when the time ran out (a second of video or more), else None."""
        import dataclasses

        from engine.formats.scene3d.render import fill_gaps
        from engine.tools.media.scene3d_budget import frames_on_disk

        made = [int(p.stem.split("_")[1]) for p in (job_dir / "frames").glob("frame_*.png") if p.stem[6:].isdigit()]
        fill_gaps(job_dir / "frames", 1, max(made, default=0))              # frames on twos: the last made repeated
        frames = frames_on_disk(job_dir / "frames")
        if frames < int(plan["fps"]):
            return None
        seconds = round(frames / int(plan["fps"]), 2)
        notes.append(f"the render ran out of time ({run.error[:160]}): the video is its first {seconds:g} s of "
                     f"{spec.seconds:g}")
        return dataclasses.replace(spec, seconds=seconds), dict(plan, frame_end=frames)

    @staticmethod
    def _engine(settings) -> tuple[str, str]:
        from engine.formats.scene3d.runner import gpu_usable

        wanted = str(settings.render or "auto").lower()
        if wanted == "cycles":
            return "cycles", ""
        if gpu_usable():
            return ("auto" if wanted == "auto" else "eevee"), ""       # auto: the scene decides (engine_choice)
        return "cycles", "no GPU device here: rendered with Cycles on the CPU (slower)"

    @staticmethod
    async def _render(context: ToolContext, settings, blender: str, plan: dict, budget, setup, top=None,
                      can_eevee: bool = False):
        """One Blender run, paced (pacing.py: the probe's plan, the watch): (run, job_dir, plan, pacer)."""
        import asyncio

        from engine.formats.scene3d import plan as plans
        from engine.formats.scene3d.render import tidy_frames
        from engine.formats.scene3d.runner import BlenderRun, run_blender
        from engine.storage import ai_mark
        from engine.tools.media.generation import exclusive_gpu

        job_dir = context.workspace / "scene3d" / plan["hash"]
        job_dir.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(tidy_frames, job_dir / "frames")          # a stopped job resumes from whole frames
        (job_dir / "control.json").unlink(missing_ok=True)                 # a plan of an earlier run never applies
        (job_dir / "scene.blend").unlink(missing_ok=True)      # nor its copy: it may be from before the mark was on
        pacer = budget.pacer(job_dir, top or setup, setup, can_eevee)
        # neither is in the hash: the frames are the same. ai_mark: whether Blender marks the .blend it saves
        plan = dict(plan, pace=pacer.plan_fields(),
                    ai_mark=ai_mark.wanted(app_settings(context), ai_mark.owner_of(context)))
        plan_path = job_dir / "plan.json"
        plan_path.write_text(plans.dumps(plan), encoding="utf-8")
        statuses: asyncio.Queue = asyncio.Queue()
        began, last = time.monotonic(), [0.0]

        def on_event(event: dict) -> None:
            line = _status_line(event, began)
            now = time.monotonic()
            if line and (event.get("event") != "frame" or now - last[0] > 2.0 or event.get("done") == event.get("of")):
                last[0] = now
                statuses.put_nowait(line)

        async def relay() -> None:
            while True:
                await context.status(await statuses.get())

        gpu = plan["render"]["device"] == "GPU"
        cache = Path(getattr(app_settings(context).paths, "data_dir", context.workspace)) / "scene3d_cache"
        relaying = asyncio.create_task(relay())

        async def blender_run() -> BlenderRun:            # its time: what the call has left, less the encoding
            return await run_blender(context, blender, plan_path, job_dir, gpu=gpu, cache_dir=cache,
                                     timeout_s=min(float(settings.timeout_s), budget.blender_seconds(setup)),
                                     assets_dir=str(settings.assets_dir or ""), on_event=on_event,
                                     pacer=pacer)

        try:
            if gpu:
                async with exclusive_gpu(context, free_llm=True):
                    short = await _short_of_vram(plan["render"]["engine"])
                    if short:
                        refused = [{"event": "error", "kind": "gpu_memory", "message": short}]
                        return BlenderRun(1, refused), job_dir, plan, None
                    run = await blender_run()
            else:
                run = await blender_run()
        finally:
            relaying.cancel()
        if not run.gpu_memory:                              # a GPU short of memory is not the machine's speed
            budget.learn(setup, run.frame_seconds(), pacer.factors(), pacer.measured_fixed())     # for what follows
        built = run.first("built")
        if built:
            budget.learn_build(float(built.get("seconds") or 0.0))       # a forest's trees take longer than a room
        last_line = None
        while not statuses.empty():
            last_line = statuses.get_nowait()
        if last_line:
            await context.status(last_line)                 # the newest line not shown yet ("frame 192 of 192")
        return run, job_dir, plan, pacer

    @staticmethod
    async def _deliver(context: ToolContext, settings, spec, plan: dict, run, job_dir: Path, notes: list[str],
                       missing: list[str], paced: str = "", pacer=None) -> ToolResult:
        from engine.formats.scene3d.render import deliver
        from engine.security.guards.user_files import free_stem
        from engine.tools.media import scene3d_assets
        from engine.tools.media.model3d import viewer_card, with_viewer
        from engine.tools.media.scene3d_facts import ORIGIN, facts, quality

        await context.status(msg("Encoding the 3D video"))
        outputs = context.workspace / "outputs"
        outputs.mkdir(parents=True, exist_ok=True)
        stem = free_stem(outputs, f"scene3d_{spec.environment.kind}_{spec.camera.shot}",
                         [".mp4", "_poster.png", ".glb", ".blend"])
        credits = scene3d_assets.credits(context, plan)                  # downloaded assets the scene shows
        card_s = scene3d_assets.card_seconds(context, credits)
        done = await deliver(context, job_dir, plan, stem, keep_frames=bool(settings.keep_frames), credits=credits,
                             card_seconds=card_s)
        if done.error or done.video is None:
            return ToolResult.failure(f"3D video NOT made: {done.error}. The frames are in {job_dir / 'frames'}.")
        dropped = run.first("dropped")
        if dropped:                                          # blender_side/main.export: never an unmarked .blend
            notes = notes + [f"the .{dropped.get('format') or 'blend'} copy was NOT delivered: its \"AI-generated\" "
                             f"mark could not be set ({dropped.get('reason') or 'unknown reason'})"]
        frames = run.frame_seconds()
        built = run.first("built")
        width, height = plan["resolution"]
        final = (pacer.chosen or pacer.setup) if pacer is not None else None
        rendered = final.rendered if final is not None and final.scale < 100 else None
        timings = {"build_s": float(built.get("seconds") or 0.0), "render_s": round(sum(frames), 2),
                   "per_frame_s": round(sum(frames) / len(frames), 3) if frames else 0.0,
                   "encode_s": done.encode_s, "total_s": round(run.seconds + done.encode_s, 2)}
        size = f"{width}x{height}" + (f", rendered at {rendered[0]}x{rendered[1]} and scaled up" if rendered else "")
        lines = [f"3D video rendered ({spec.seconds:g} s, {spec.frames} frames at {spec.fps} fps, {size}, "
                 f"{built.get('engine') or plan['render']['engine']} on the {built.get('device') or ''}): {done.video}",
                 scene_line(spec, plan), *facts(plan, run, credits),
                 f"Timings: build {timings['build_s']:g} s, render {timings['render_s']:g} s "
                 f"({timings['per_frame_s']:g} s a frame), encode {timings['encode_s']:g} s."]
        if done.poster:
            lines.append(f"Poster: {done.poster}")
        lines += [paced] if paced else []                   # how the render was paced: probe, plan, changes
        said = quality(pacer, notes)
        lines += [said] if said else []                     # the quality really rendered, lowered or not, and why
        lines += [f"Note: {note}" for note in notes]
        if spec.actors.groups and not missing:
            lines.append("The people are synthetic (MakeHuman), not anyone real: never present them as a real person.")
        elif _has_figures(spec):
            lines.append("The figures are faceless mannequins, not anyone real: never present them as a real person.")
        found, extra, enable = scene3d_assets.report(context, plan, credits, card_s)   # credits, gaps to offer
        lines += found
        lines.append(ORIGIN)
        from engine.formats.mesh3d.route_notice import notice
        route = str(plan.get("route") or "library")              # code: an object built from the model's code
        lines.append(notice(route))                              # OBJ-5: the route named, never a measurement
        structured = {"files": [str(f) for f in done.files], "video": str(done.video), "seconds": spec.seconds,
                      "frames": spec.frames, "fps": spec.fps, "resolution": f"{width}x{height}",
                      "engine": str(built.get("engine") or plan["render"]["engine"]),
                      "device": str(built.get("device") or ""), "timings": timings, "notes": notes,
                      **({"rendered_at": f"{rendered[0]}x{rendered[1]}"} if rendered else {}),
                      **({"seen": run.first("seen")} if run.first("seen") else {}),
                      **({"not_loaded": built["missing"]} if built.get("missing") else {}),
                      **({"pacing": paced} if paced else {}),
                      **{key: value for key, value in extra.items() if value}}
        result = ToolResult("\n".join(lines), files=list(done.files), structured=structured,
                            enable_tools=enable or None)
        if missing:
            result = result.partial({"kits": f"{missing[0]}; the video was made without them"})
        elif built.get("missing"):
            result = result.partial({"assets": f"{len(built['missing'])} not loaded in Blender, stand-ins used"})
        card = viewer_card(context, [done.glb], "3D scene", done.poster, route=route) if done.glb else None
        return with_viewer(result, card, getattr(app_settings(context), "model3d", None))


def register_scene3d_tool(services: ToolCatalogue) -> bool:
    """Adds create_3d_scene to the registry when scene3d.enabled is on (once). True when registered."""
    settings = getattr(getattr(services, "settings", None), "scene3d", None)
    if not getattr(settings, "enabled", False):
        return False
    if services.tools.get(TOOL_NAME) is None:
        services.tools.register(Create3DSceneTool())
    return True
