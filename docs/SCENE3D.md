# 3D scenes: `create_3d_scene`

You ask in the chat for something like "fammi un video 3D di maratoneti e ciclisti che corrono sulla spiaggia, mare
mosso, sole, nuvole e qualche gabbiano". CarlEgid replies with an MP4 that Blender rendered, plus a poster frame, and
optionally a GLB you can open in the 3D viewer.

The language model never writes Blender code. Open 7-9B models fail most free-form Blender tasks; models that only
pick and tune pre-built pieces do well. So the model fills a small, validated spec. The engine turns the spec into a
plan of pre-built, tested **kits**, and Blender runs the kits.

The feature is off by default (`scene3d.enabled: false`). While it is off, the tool is not registered and no prompt
changes.

## How a request becomes a video

```text
chat request --keyword gate--> create_3d_scene(flat arguments)
   -> spec.py      parse_spec: strict choices, clamped numbers (noted), length limit, synthetic people only
   -> plan.py      build_plan: kits + params, frames, render settings, seed, plan hash
   -> runner.py    Blender in the task sandbox, SCENE3D progress lines -> chat status
                   (EEVEE on the GPU held through the GPU coordinator, language models unloaded first)
   -> render.py    frames -> MP4 (H.264, yuv420p, +faststart) + poster, AI-generated mark, outputs/ folder
```

| Part | File | Runs in |
|---|---|---|
| tool, schema, refusals | `engine/tools/media/scene3d.py`, `scene3d_schemas.py` | engine |
| spec, plan, runner, delivery | `engine/formats/scene3d/{spec,plan,runner,render}.py` | engine (lazy imports) |
| entry point, kit contract, shared node helpers | `engine/formats/scene3d/blender_side/{main,kit_api,nodes}.py` | Blender |
| kits | `engine/formats/scene3d/blender_side/kits/*.py` | Blender |
| keyword gate | `engine/agents/tool_choice/tool_selector/scene3d_words.py` | engine |

## Calling it

The input is deliberately flat. A 9B model fills flat fields well, and every schema token goes out with every
request that offers the tool. The measured schema is 405 tokens (`tests/support/schema_tokens_baseline.json`).

```json
{"seconds": 8, "waves": 0.8, "time_of_day": "noon", "clouds": 0.5,
 "people": [{"kind": "runner", "count": 12, "pace": "race"}, {"kind": "cyclist", "count": 4}],
 "gulls": 8, "shot": "tracking", "quality": "standard", "glb": false}
```

Every field is optional:

- **Defaults:** 8 s at 24 fps, standard quality (1280x720), an afternoon beach with sea 0.4 and clouds 0.3, a
  tracking shot, no people, no gulls.
- **Nested form:** the full nested spec (`environment.sea.waves`, `actors.groups`, `camera.shot`...) is also
  accepted. `to_spec` places the flat fields onto it.
- **Results:** files (MP4, poster, optional GLB / .blend), seconds, frames, fps, resolution, engine, device, timings
  (build, render, per frame, encode, total) and notes.

What the tool refuses before anything runs:

| Refused | Why |
|---|---|
| `scene3d.enabled` off | the switch |
| a turn about news or real events | a made-up video of a real event is a fake (`generation.made_up_event`, as for `generate_video`) |
| real or named people, likenesses | the people are synthetic (MakeHuman). Identity keys (`name`, `celebrity`, `face`...) are refused anywhere in the spec, and likeness words in the request are refused when people are asked for |
| more than `scene3d.max_seconds` (60) | refused with the limit, never clamped |
| an unknown choice (shot, kind, time of day...) | the message lists the valid choices |

Numbers are clamped, and each clamp is listed in the result's notes: waves and clouds 0-1, 1-30 people per group,
at most 4 groups, gulls 0-40, fps 24 / 25 / 30.

## Where it is offered

- **In the chat:** the tool is keyword-only (`OPTIONAL_KEYWORD_TOOLS`, only while it is registered). It is offered
  when the request talks about a 3D scene, 3D animation, 3D video or a Blender render, in Italian, English, French,
  Spanish, Portuguese, German, Russian, Chinese and Japanese. It is never a semantic extra, so unrelated turns keep
  byte-identical prompts. A 3D print or a 3D model stays with `create_3d_model`.
- **Through `carlegid mcp-serve`:** only when `integrations.mcp_serve.allow_modifying` names it, like any modifying
  tool. The arguments are checked strictly, the output is structured, and the annotations are readOnly false,
  destructive false, idempotent false, openWorld false.
- **Permission policy:** `ask` (minutes of GPU, and the chat models leave VRAM).

## The kits

A kit is one module in `blender_side/kits/` with `KIT`, `ORDER` and `build(ctx, params) -> dict`. The contract is in
`blender_side/kit_api.py`:

- `SceneContext` carries the seed, the frames, the resolution, the quality, the job folder, the shared paths
  (`shoreline`, `track`) and the results of the earlier kits.
- Units are metres, +Z is up, the sea lies towards -Y.
- bpy is imported inside functions, never at module level, and a kit never imports `engine.*`.

| Kit | ORDER | What it makes | Notes |
|---|---|---|---|
| `beach` | 10 | sand terrain: sea floor, beach slope, dunes, far hills (numpy heightfield, denser near the camera) | procedural sand with ripples, grain and dune grass; a wet band at the shoreline; registers `shoreline` and the people's `track` 4 m inland with z on the sand (flat firm sand, the dunes start at 38 m); result `ground` names the sand object |
| `ocean` | 12 | Ocean modifier (displace) animated over time, damped towards the shore by a geometry-nodes fade | wave size, wind and choppiness from `waves`; colour by depth; a swash foam band; sparse crest foam from the modifier's foam layer; reflections tinted to the sea's colour |
| `sky` | 15 | Blender's physical sky (multiple scattering), a sun lamp aimed from the time of day, clouds drawn in the world shader | clouds are a 4D noise projected on a plane 1 km up, drifting with time: no geometry, no volumes, almost free on EEVEE |
| `actors` | 40 | runners, walkers and cyclists (MakeHuman MPFB bodies, CC0 motion, a procedural road bike) along the `track` | its own design document: [SCENE3D_ACTORS.md](SCENE3D_ACTORS.md); returns a `focus` Empty and the group's `bounds`; a plan without it (not installed) leaves the people out with a PARTIAL note |
| `gulls` | 50 | a procedural low-poly gull (lathe body, two-part wings), a seeded flock gliding and flapping over the sea | 2.6-3.4 Hz flaps in bursts, banking, shared meshes |
| `camera` | 70 | shots wide / tracking / low / orbit / aerial | follows the actors' focus Empty, else the `track` or `shoreline` path; distances scale with the group's own size (the actors' bounds minus the distance the group travels); zero-phase smoothing; a BVH clearance over sand and sea; depth of field from standard up |
| `look` | 85 | engine settings by quality | EEVEE: TAA samples 8 / 16 / 32, screen-space ray tracing, fast GI from standard, motion blur from standard. Cycles: 8 / 12 / 32 samples with OpenImageDenoise. Both: AgX Medium High Contrast, exposure by time of day, a bloom in the compositor |

All the kits share one aerial-perspective shader group, "Scene3D Haze" in `nodes.py`. Distant sand and sea fade into
the sky's haze colour, which the `sky` kit sets.

A kit that needs a Blender extension declares `EXTENSIONS = ("bl_ext.user_default.mpfb",)`. `main.py` then enables
the extension with `bpy.ops.preferences.addon_enable` before the kit runs. This is a small addition to the lead's
contract:

- `--factory-startup` ignores the user's preferences but still sees the user's extension repositories.
- `addon_utils.enable` fails there, while the operator works (0.14 s for MPFB).
- The preferences are never saved.

### Adding a kit

1. Put a module in `blender_side/kits/` with a unique `KIT`, an `ORDER` in the right band (environment 10-29,
   actors and animals 30-59, camera 70, look 80-89) and `build(ctx, params)`. Registration is automatic: discovery
   happens in Blender, and `plan.available_kits()` reads `KIT = "..."` from the source without importing it.
2. Add its step to the plan: a shared kit in `plan.build_plan`, or an environment kit in that environment's `STEPS`
   entry.
3. Test it with a tiny real render. Copy `tests/integration/test_scene3d_blender.py`: 160x90, 3 frames, Cycles on
   the CPU.

### Adding an environment (park, city street, studio)

1. Register a spec class in `spec.ENVIRONMENTS`.
2. Add its kits.
3. Add one `plan.STEPS` entry.

Nothing else changes. `tests/unit/formats/scene3d/test_scene3d_spec_plan.py` shows a "studio" added this way.

## The Poly Haven library (CC0)

The general scene composer can use the whole Poly Haven library (https://polyhaven.com): models, HDRI skies and
textures. All of it is under CC0 1.0 Universal (public domain dedication, no attribution needed:
https://polyhaven.com/license). Downloading it was approved by the owner on 2026-12-17. CarlEgid never downloads it
by itself. You fetch it once:

```text
python scripts/install/fetch_polyhaven.py --list    # count and size only, nothing downloaded
python scripts/install/fetch_polyhaven.py           # everything at 1k (about 8.4 GB)
    # --types models,hdris,textures  --res 1k|2k  --only ID[,ID]  --limit N  --dir DIR  --with-arm
```

- What and how much at 1k (measured with `--list` on 2026-12-17): 521 models (glTF with its .bin and jpg
  textures, 4.1 GB; the .bin holds the full mesh, the same at every resolution, and is about 60% of it), 1004 HDRI
  skies (.hdr, 1.6 GB) and 876 texture sets (jpg maps Diffuse, nor_gl, Rough, AO, Displacement, plus Metal where
  present, about 2.7 GB). The packed `arm` map (AO, Rough and Metal in one image) repeats maps already fetched, so it
  is left out; `--with-arm` adds it (about 0.5 GB more). A model's own glTF textures are always fetched as the glTF
  names them.
- An asset that Poly Haven does not publish at the chosen resolution (today one model, `decorative_book_set_01`,
  which has no glTF) is reported as "unavailable" and skipped. This is not a failure.
- Where: `~/.local/share/carlegid/assets3d/polyhaven/` (`$XDG_DATA_HOME` and `--dir` are respected), in
  `models/<id>/<id>_1k.gltf` (with its relative `textures/`), `hdris/<id>.hdr` and `textures/<id>/`. A resolution
  other than 1k goes into `polyhaven_<res>/`.
- Checks: only `api.polyhaven.com` and `dl.polyhaven.org` are contacted, over https, and a redirect anywhere else is
  refused. Every file must match the size and MD5 that Poly Haven publishes. A file that does not match is deleted
  and only its asset fails. Unsafe paths (`..`, absolute paths, backslashes) are refused. A file is written to
  `.part` and renamed into place only after it is checked.
- Politeness and resuming: the script sends a descriptive User-Agent, runs at most 4 downloads at once and retries
  with backoff. A second run skips the files already in place that still match, so an interrupted run can simply be
  started again.
- `polyhaven/index.json`: the composer reads this file. It is written atomically after each type and lists only
  the verified assets: licence, resolution, and for each asset its type, name, categories, tags, authors,
  `dimensions_m` (models; Poly Haven gives millimetres), its files (paths relative to `polyhaven/`) and their MD5s.
- Tests: `tests/tooling/test_fetch_polyhaven.py`, offline, against a fake Poly Haven on 127.0.0.1.

## Running Blender

The job runs as:

```text
blender --background --factory-startup --disable-autoexec --python blender_side/main.py -- plan.json
```

It runs in the task sandbox (`engine.sandbox.core.plan_for` / `run_sandboxed`, the same as `create_3d_model`):

- **Network:** off.
- **Writable:** only the job folder (`<chat workspace>/scene3d/<plan hash>`) and the shader cache
  (`<data_dir>/scene3d_cache`, given as `XDG_CACHE_HOME`).
- **Readable:** the Blender install, `blender_side/`, the MPFB extension and its data
  (`~/.config/blender/<version>/extensions/user_default/mpfb` and `.../.user/user_default/mpfb/data`), and
  `scene3d.assets_dir`.

**The GPU.** Blender 5.3 renders EEVEE through **Vulkan** on the NVIDIA card. The sandbox's `gpu` option binds
`/dev`, and that is enough: measured inside bubblewrap, EEVEE renders on the GPU.

**Progress.** `main.py` prints one `SCENE3D {json}` line per event: start, note, step, built, frame, export, done,
error. `runner.ProgressReader` parses the lines as they arrive. The tool turns them into chat statuses, for example
"Rendering the 3D video: frame 96 of 192 (50%, about 70 s left)", limited to one every 2 s.

**Stop and failures:**

- A Stop or a timeout (`scene3d.timeout_s`) ends the whole process group.
- A non-zero exit, an `error` line, or a run without `done` is a failure. The failure message says why, and no video
  is claimed.

**Resume.** Each frame is written as `part_####.png` and renamed when complete. A rerun of the same plan hash renders
only the missing frames, and `tidy_frames` removes cut frames first. The plan hash covers only what changes the
frames. Adding the GLB or the .blend, or changing the CPU threads, reuses the frames already rendered.

**GPU exclusivity.** The job runs inside `generation.exclusive_gpu(context, free_llm=True)`, the context manager
shared with ComfyUI:

1. It queues behind other generations (with a status line).
2. It takes `gpu.exclusive()`.
3. It unloads the language models.

Then the tool checks the free VRAM. Below 1400 MiB it does not start EEVEE: a 1280x720 EEVEE job peaks at about
1.2 GB.

**Black frames.** EEVEE short of GPU memory does not fail: it renders the ground and the sea black and carries on.
This was measured with 0.9 GB free: frame 1 was correct, every later frame was black. So the engine checks every
rendered frame (`render.black_frame`, lower half under 2 % brightness, a few ms in a thread):

1. A black frame stops the job at once.
2. The frames from that one on are dropped.
3. `scene3d.render: auto` redoes the video with Cycles on the CPU, with a note.

The check runs on the engine side because loading the image inside Blender's `render_write` handler crashed Blender
5.3 (segfault, reproduced).

**Cycles on the CPU.** This is the fallback when the GPU cannot be used (no device, not enough VRAM, a black frame).
In `auto` mode the fallback renders at 960x540 to keep the wait reasonable. `scene3d.render: cycles` keeps the asked
size.

## Settings (`scene3d:` in config/settings.yaml)

| Key | Default | Meaning |
|---|---|---|
| `enabled` | false | the tool exists (off-by-default feature, `eval/off_status.yaml`) |
| `max_seconds` | 60 | longest video one call may render |
| `default_quality` | standard | preview 960x540 / standard 1280x720 / high 1920x1080 |
| `render` | auto | auto (EEVEE, Cycles CPU fallback) / eevee / cycles |
| `assets_dir` | `~/.local/share/carlegid/assets3d` | read-only assets for the kits; never downloaded by CarlEgid |
| `timeout_s` | 1800 | longest Blender run |
| `threads` | 0 | Cycles CPU threads (0 = all) |
| `keep_frames` | false | keep the PNG frames beside the MP4 |

The Blender program comes from `model3d.blender`, or the PATH when that is empty. The sandbox's memory limits are the
task sandbox's own (agent settings).

## Measured (Blender 5.3.1, RTX 3070 Laptop 8 GB, 20 CPU threads, 2026-12-17)

A llama-server holding 6.5 GB of VRAM was running during all these measurements; on this machine it is not an Ollama
model, so `unload_all` would not free it. EEVEE therefore had about 0.9-1.6 GB.

| What | Measured |
|---|---|
| Blender start (factory startup, background) | 0.34 s |
| scene build (all environment kits + gulls + camera + look) | 0.10-0.21 s (beach 0.05-0.08, ocean 0.02-0.05) |
| first EEVEE frame (shader compilation) | 15 s with an empty cache, 8.6 s with the shared cache |
| EEVEE 1280x720, in-process, about 1.6 GB free | 8 samples 0.77 s, 16 samples (standard) 1.15 s, 32 samples 1.78 s a frame |
| EEVEE 640x360, 32 samples | about 0.6-0.7 s a frame |
| EEVEE 1280x720 standard, 0.9 GB free | 5.8 s a frame (VRAM spill), peak VRAM +540 MiB over the base, Blender RSS 1.7 GB |
| EEVEE 640x360 standard, 0.9 GB free | frame 1 correct, then black frames: now detected and redone on the CPU |
| Cycles CPU 960x540 preview | 3.0 s a frame (8 samples + fast denoising; was 8.1 s with 24 samples + accurate) |
| Cycles CPU 1280x720, 64 samples (old standard) | 41 s a frame: the reason the CPU fallback renders at 960x540 |
| tiny job 160x90, 3 frames, Cycles CPU, in the sandbox | about 10 s including Blender start |
| ffmpeg encode | 0.04-0.2 s for 24-72 small frames; a 3 s 640x360 clip is about 45 KB |
| black-frame check | 4-14 ms a frame |
| full beach with 6 runners, 3 cyclists, 2 walkers, 8 gulls: build | 12.6 s (actors 12.4 s: MakeHuman bodies), everything else 0.2 s |
| the same, EEVEE 640x360 preview, 24 frames, 1.1 GB VRAM free | 0.39 s a frame after a 8.9 s first frame; peak VRAM +1.1 GB, Blender RSS 2.0 GB; no black frame |
| the same, Cycles CPU 480x270 preview, 48 frames | 1.5 s a frame |

**The 8-second target.** An 8 s 1280x720 standard shot is 192 frames. At 1.15 s a frame, plus about 10 s for the
first frame, it takes about 3 min 50 s of rendering. That misses the goal of "well under 3 minutes".

- 8 EEVEE samples (0.77 s a frame) would bring it to about 2 min 40 s.
- Preview quality (960x540, 8 samples) would be faster again.

These are the levers. They were not changed without a run on a free GPU, because the owner's model held the card
during all the measurements.
