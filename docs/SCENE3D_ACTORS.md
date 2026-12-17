# 3D scenes — the actors kit (people, motion, bicycles)

The "actors" kit puts runners, walkers and cyclists into a 3D scene built in Blender (the 3D scenes package,
engine/formats/scene3d, its kit contract in engine/formats/scene3d/blender_side/kit_api.py). A request like "un
video 3D di maratoneti e ciclisti che corrono sulla spiaggia" becomes a plan whose "actors" entry this kit builds,
after the environment kits (beach, sea, sky) and before the camera and the look.

Everything here runs inside Blender (`blender --background --factory-startup`); bpy and MakeHuman MPFB are imported
only inside functions, the kit never imports engine.*, and the same seed gives the same scene.

## 1. The contract

`KIT = "actors"`, `ORDER = 40`, `build(ctx, params) -> dict`.

params:

| key | meaning |
| --- | --- |
| `groups` | up to 6 groups `{"kind": "runner" \| "walker" \| "cyclist", "count": 1..30, "pace": "easy" \| "race", "variety": 0..1}`; at most 60 actors in all (a group past that is cut, with a note) |
| `direction` | `1` = along the track, `-1` = the other way |
| `spread_m` | about how long (metres) a group is along the track (2..80, default 12) |

Paths: actors move along `ctx.paths["track"]`; when no kit made one, the kit lays it 4 m inland (+Y, the land side)
of `ctx.paths["shoreline"]` and registers it as `ctx.paths["track"]` for the kits after it (with no shoreline either,
the default straight line of kit_api).

The result:

| key | meaning |
| --- | --- |
| `objects` | names of every object made |
| `focus` | `actors_focus`, an Empty keyed on the centre of all actors, 1.1 m up (the camera follows it) |
| `bounds` | `[minx, miny, minz, maxx, maxy, maxz]` over the whole shot |
| `notes` | what was decided or missing (motion source and licence, track laid, groups cut, MPFB missing...) |
| `timings` | seconds: plan, bodies per kind, people per kind, total |
| `gait` | per body and pace, the measured loop: speed, cadence, contact time, foot slide, flight height, seam |
| `people`, `polygons` | actor count and polygon total |

Speeds: race runners 5.25 m/s (a 2 h 14 marathon pace), easy runners 3.0, walkers 1.4 (brisk 1.75), cyclists 7.0
(easy, 25 km/h) and 9.0 (race, 32 km/h); each person ±4 %. Cyclists ride on the water side of the track (firm sand),
walkers on the land side, runners in the middle.

## 2. Files

All in engine/formats/scene3d/blender_side/kits/; only actors.py defines KIT, so `discover()` skips the helpers.

| file | what it does | bpy |
| --- | --- | --- |
| actors.py | the kit: params, track, crowd plan, people, gaits, bikes, focus, result | inside build |
| people.py | MPFB bodies (templates) and the people made from them, the race bib | inside functions |
| people_catalog.py | seeded choice of bodies and of each person's colours, size, pace, phase, sway, bib | none |
| people_materials.py | fabric and shoe materials, texture downscaling and cache, skin and hair tint | inside functions |
| people_mesh.py | garment top/bottom split, where the bib goes | none |
| motion_math.py | quaternions and vectors, glTF Y-up to Blender Z-up | none |
| motion_gltf.py | a small GLB reader (nodes, rotation/translation clips), refuses damaged files | none |
| motion_retarget.py | library clip onto the MPFB `game_engine` rig, by bone directions | none |
| motion_gait.py | contacts, stride scale, ground solve, bounce damping, time warp, analysis | none |
| motion_footlock.py | 2-bone IK that pins the planted foot, ground guard | none |
| motion_procedural.py | a run and walk loop with no assets (fallback) | none |
| motion_cycles.py | finds and checks the library, fits a loop per body and pace (cached) | none |
| motion_crowd.py | lanes, bands, spacing, following, lateral wander, overlap check | none |
| motion_blender.py | loops as cyclic NLA strips with per-person time, object paths, side lean | inside functions |
| bicycle_geometry.py | road bike geometry sized to the rider, meshes, gearing, saddle height | none |
| bicycle.py | the bike in Blender, rider fit and IK, wheel/crank/pedal animation | inside functions |

## 3. People (MakeHuman MPFB 2.0.18)

MPFB is a Blender user extension (`bl_ext.user_default.mpfb`). Under `--factory-startup` it is not enabled: the kit
enables it itself with `bpy.ops.preferences.addon_enable(module="bl_ext.user_default.mpfb")` (0.14 s);
`addon_utils.enable` does not work for extensions. Without MPFB the kit still plans the motion, keys the focus and
returns bounds, with the note "no people drawn: ...".

Only MakeHuman's CC0 system assets are used (skins, eyes, eyebrows, hair, clothes, proxies), from the MPFB data
folder.

- Templates: a group gets 2 (preview), 4 (standard) or 6 (high) distinct bodies; every person is a linked copy of one
  (shared meshes and materials) with its own colours, scale (±5 %), pace, gait phase and sway, so a crowd of 30 costs
  4 MakeHuman builds.
- Light mesh: below "high" the body is MPFB's proxy (male1591 / female1605, about 1.6 k vertices instead of 19 k).
- Textures are scaled down once to 512 px (preview), 1024 px (standard) or 2048 px (high) and cached in
  `<job_dir>/cache/textures/` (name + size + hash of the source).
- Clothes: the base pack's casual garments carry the MakeHuman logo in their colour texture, so no garment texture is
  ever used: tops, bottoms and shoes get our own fabric materials (the garment's ambient occlusion map for the folds,
  colour from the person's object properties `ce_top`, `ce_bottom`, `ce_shoe`). Runners and cyclists wear sports
  colours and running shoes (shoes05/06); walkers casual ones.
- Skin and hair: the MakeHuman skin per age/ethnicity/gender, a small brightness change per person; hair tinted
  (grey only for older bodies).
- Race runners carry a bib with a unique seeded number on the chest, parented to the spine.

## 4. Motion

Source (owner's decision: Quaternius, CC0 only): the **Universal Animation Library (Standard)** by Quaternius, from
its official page https://quaternius.com/packs/universalanimationlibrary.html, downloaded from the store that page
links to, https://quaternius.itch.io/universal-animation-library (a free file, no account). Licence: CC0 1.0 (the
quaternius.com page says "License: CC0", the itch.io page "Creative Commons Zero v1.0 Universal", the pack's
License.txt "CC0 1.0 Universal (CC0 1.0) Public Domain Dedication").

    python scripts/install/fetch_3d_assets.py --pack quaternius_ual1   # once; --list, --dir DIR, --from-file ZIP, --force

(without --pack the script fetches every pinned Quaternius pack: docs/SCENE3D.md, "The Quaternius packs")

The pins are in scripts/install/assets3d_manifest.json: archive 15,904,933 bytes, SHA-256
`cc73fc4e495b82958207316596317a3f40b9fa38065bde1027937452da537724`; the script keeps only
`Unreal-Godot/UAL1_Standard.glb` (SHA-256 `69591853...67997`), License.txt and README.txt, each checked, never runs
anything from the archive, and installs into `~/.local/share/carlegid/assets3d/quaternius/universal_animation_library/`
(`$XDG_DATA_HOME` respected) with a manifest.json. The kit uses the library from `ctx.assets_dir` or that default
folder only if the GLB matches its pin and the manifest says CC0; otherwise it uses the procedural loop and says so.

Clips used: Jog_Fwd_Loop (race and easy runners: the sprint clip looked too aggressive for a marathon), Walk_Loop
(walkers). The pipeline, per body and pace (cached, so a crowd fits one loop per template):

1. retarget: the library rig and the MPFB rig share Unreal-style bone names (case aside); each bone's rotation is moved
   by the difference of the two rest directions (T-pose to A-pose), the pelvis height scaled by the hip heights;
2. contacts read once on the source (heel, ball, toe within 4 cm of the lowest point; heel and toe at the shoe's
   ends);
3. stride scale (hip swing; runs 0.6-1.0 x, walks 0.6-1.25 x) so the planted time matches the pace's duty factor
   (a run's swing scaled up turned flight into a split leap);
4. ground solve: planted soles exactly on z = 0, no sole ever under it;
5. bounce damping: the game clip's pelvis rise in flight cut to 40 %, the lower foot kept 6 cm up;
6. time warp: stance at the rate where the planted foot stands still at the target speed, flight at the cadence
   (race 3.0 steps/s, easy 2.7, walk 1.85), resampled into a seamless loop;
7. crouch limit: the clip sinks to a 90-degree knee at mid-stance; the pelvis is raised (smoothly) so the planted
   leg keeps at least 93 % of its length (about 45 degrees of knee bend, 96.5 % for a walk);
8. foot lock: an analytic 2-bone IK pins each planted point, a last guard lifts the pelvis if needed;
9. analysis, returned in `result["gait"]`.

In Blender each loop is one action; each person plays it as a cyclic NLA strip whose time is keyed per frame from the
person's own speed (so stride matches ground speed even when a runner eases to a leader's pace), starting at a random
phase. The rig itself moves along its track (object keys), leaning slightly over the planted foot.

The shoes are lifted by their rest-pose sole thickness (the skeleton's ground is the bare foot's).

## 5. Bicycles

A road bike is built from numbers (bicycle_geometry.py): 700x25c wheels with 24 spokes, 73.5° seat tube, 73° head
tube, 410 mm chainstays, 172.5 mm cranks, stack and reach scaled with the rider's height, drop bar 42 cm. The rider's
saddle height gives 95 % leg extension at the bottom of the stroke; the torso leans until the hands reach the hoods.
Legs: IK from the calf to an ankle target on each pedal, the foot aimed along the pedal; arms: IK to the hoods.
Wheels turn by distance / radius (no skidding), the crank by distance / (radius x gear) with the gear chosen for 88 rpm
at the rider's mean speed; a slight roll with the pedal stroke. Bikes share their meshes (wheels, frame per size).
Cyclists ride in a paceline of one or two lanes on the water side.

## 6. Measurements

Measured 2026-12-17 on the owner's machine (Blender 5.3.1, MPFB 2.0.18, RTX with 8 GB shared with a running
llama-server; harness: actors kit alone on a flat ground, 48 frames at 24 fps, EEVEE 640x360, 16 samples).
"build" is the kit's build() time, "RSS" Blender's peak memory, "frame" the cost of `scene.frame_set` per frame (all
rigs, NLA, IK), "render" seconds per frame after the first, "VRAM" the GPU memory the whole Blender process took
(an empty EEVEE scene alone takes about 480 MB of it).

| scene | quality | build s | RSS MB | polygons | frame ms | render s | VRAM MB |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 race runner | preview | 2.2 | 473 | 6.7 k | 0.9 | 0.7 | 509 |
| 6 race runners | preview | 4.1 | 535 | 38.6 k | 1.8 | 0.8 | 509 |
| 20 race runners | preview | 4.1 | 536 | 129 k | 4.6 | 0.9 | 509 |
| 3 cyclists | preview | 4.1 | 516 | 24 k | 1.1 | 0.75 | 540 |
| 1 race runner | standard | 2.8 | 556 | 6.7 k | 0.9 | 0.8 | 500 |
| 6 race runners | standard | 9.5 | 623 | 38 k | 1.5 | 1.2 | 484 |
| 20 race runners | standard | 9.9 | 631 | 126 k | 4.1 | 2.0-2.4 | 543 |
| 3 cyclists | standard | 6.6 | 583 | 24 k | 1.0 | 1.0 | 529 |
| 8 runners + 3 cyclists + 2 walkers | standard | 21.9 | 741 | 90 k | 3.0 | 2.0 | - |

The build time is almost all MakeHuman (about 2 s per distinct body): 20 runners cost the same as 6 because they
reuse the same 2 (preview) or 4 (standard) bodies; the planning of 60 actors over 120 frames takes 5 ms.

Gait (MPFB default body, library clips, 24 fps): race run 5.25 m/s, 3.0 steps/s, contact 0.21 s, foot slide 0 cm,
lowest foot in flight 8-12 cm; easy run 3.0 m/s, 2.7 steps/s, contact 0.29 s, slide 0 cm; walk 1.4 m/s, 1.85
steps/s, slide 0.5 cm; loop seams 0 degrees. In Blender, the lowest shoe point of every runner and walker stays
within 2 cm of the sand at every frame (tests/integration/test_scene3d_actors_blender.py).

## 7. Tests

| test | what |
| --- | --- |
| tests/unit/formats/scene3d/test_actors_motion.py | quaternions, GLB reader, bone map, fitted loops (slide < 2 cm, no sole under ground, seamless, cadence), IK, timing |
| tests/unit/formats/scene3d/test_actors_plan.py | params, track beside the shoreline, speeds, direction, no overlaps in a 60-actor crowd on a curve, bands, seeds, catalogue, bib place |
| tests/unit/formats/scene3d/test_actors_bicycle.py | frame proportions, valid meshes, rolling and gearing, saddle height |
| tests/tooling/test_fetch_3d_assets.py | pins agree with the kit, refusals (hash, size, member, symlink, unsafe path), idempotent install, trusted hosts |
| tests/tooling/test_assets3d_index.py | the Quaternius models index: GLB/glTF/FBX clip names, sizes, damaged files, determinism |
| tests/integration/test_scene3d_actors_blender.py | real Blender + MPFB (skipped without): build, no T-pose, feet on the sand every frame, a tiny CPU render (~10 s) |

The MPFB rig at rest used by the pure tests is tests/fixtures/scene3d/mpfb_game_engine_rest.json.

## 8. Known limits

- Build time: MakeHuman builds each distinct body in about 2 s, so a mixed scene of 3 groups at "standard" takes
  about 20 s before rendering. Saving the built bodies to a cache .blend between jobs would cut it.
- Clothes: the CC0 base pack has no shorts or running vests for men, so male runners wear a recoloured tee and long
  trousers (female runners the sports suit). Better runner clothes need more CC0 garments (owner's choice).
- Feet: at touch-down the deformed shoe can dip up to 2 cm under z = 0 (skinning and frame interpolation); the
  sand is assumed flat at the track's height (no ground ray-cast yet).
- The procedural fallback (no library installed) is basic: correct timing and planted feet, short contacts, stiff
  arms; it is there so the kit never fails.
- Bicycles: the shoe sole is not added on the pedal (2 cm), riders sit fairly upright (hoods), no gear changes or
  freewheeling; the spokes are thin tubes (fine from a few metres, not for close-ups).
- Hair is MakeHuman's card hair, tinted: good at a distance, plain in close-ups.
- Crowds on tight curves (radius under about 10 m) are not checked for overlaps; the tests use gentle shorelines.
