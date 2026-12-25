# 3D scenes: `create_3d_scene`

You ask in the chat for something like "fammi un video 3D di maratoneti e ciclisti che corrono sulla spiaggia, mare
mosso, sole, nuvole e qualche gabbiano", or "un'animazione 3D di un pesce rosso dentro un acquario sferico su un tavolo
in una sala". CarlEgid replies with an MP4 that Blender rendered, plus a poster frame, and optionally a GLB you can
open in the 3D viewer.

The language model does not write the scene's Blender code. Open 7-9B models fail most free-form Blender tasks;
models that only pick and tune pre-built pieces do well. So the model fills a small, validated spec. The engine turns
the spec into a plan of pre-built, tested **kits**, and Blender runs the kits. The one exception is off by default
(`scene3d.object_code`): one object the library does not know may be built by Blender code the model writes, checked
and fitted before the scene uses it ([Objects the library does not know](#objects-the-library-does-not-know)).

The feature is off by default (`scene3d.enabled: false`). While it is off, the tool is not registered and no prompt
changes.

## How a request becomes a video

```text
chat request --keyword gate--> create_3d_scene(flat arguments)
   -> spec.py      parse_spec: strict choices, clamped numbers (noted), length limit, synthetic people only
   -> plan.py      build_plan: kits + params, frames, render settings, seed, plan hash
                   (a scene with objects or another setting: compose.py, the general composer, below)
   -> render_budget.py   the plan fitted to the time the call has (fewer samples, smaller, EEVEE, twos, shorter)
   -> runner.py    Blender in the task sandbox, SCENE3D progress lines -> chat status
   -> pacing.py    the first frames a probe: their measured pace chooses the plan; a slower pace later makes the
                   remaining frames cheaper (control.json, read by Blender between chunks)
                   (EEVEE, or Cycles for glass and water, on the GPU held through the GPU coordinator, language
                   models unloaded first; engine_choice.py)
   -> render.py    frames -> MP4 (H.264, yuv420p, +faststart) + poster, AI-generated mark, outputs/ folder
```

| Part | File | Runs in |
|---|---|---|
| tool, schema, refusals | `engine/tools/media/scene3d.py`, `scene3d_schemas.py` | engine |
| spec, plan, renderer choice, time budget, runner, delivery | `engine/formats/scene3d/{spec,plan,engine_choice,render_budget,runner,render}.py` | engine (lazy imports) |
| the call's clock, the measured speed per kind of scene | `engine/tools/media/scene3d_budget.py` | engine |
| the probe and the watch (engine side; Blender side: chunks, the plan read back) | `engine/formats/scene3d/pacing.py`, `blender_side/pacing.py` | engine / Blender |
| general composer: library, names, spec tidy, request completion, layout, room dressing, motions, capabilities, validator, installed assets | `engine/formats/scene3d/{compose,library,library_words,nameless,tidy,completion,layout,dressing,motions,capabilities,validator,assets,assets_quaternius}.py` | engine |
| composer kits and their pure maths | `blender_side/kits/{setting,lighting,objects,shot,materials,room_decor}.py`, `{meshes,lib_*,compose_motion,shot_math,framing,asset_models}.py` (fish: `lib_fish.py`, leaves and weed: `lib_leaves.py`) | Blender (the pure modules are also tested without it) |
| entry point, kit contract, shared node helpers | `engine/formats/scene3d/blender_side/{main,kit_api,nodes}.py` | Blender |
| the subject guard: its rules per shot and setting (engine), the camera and exposure check (Blender), its pure maths, the files that could not be loaded | `engine/formats/scene3d/subject_guard.py`, `blender_side/{guard,missing}.py`, `blender_side/kits/visibility.py` | engine / Blender |
| the answer's facts: what Blender built and measured, sources and licences, the quality really rendered | `engine/tools/media/scene3d_facts.py` | engine |
| kits | `engine/formats/scene3d/blender_side/kits/*.py` | Blender |
| keyword gate | `engine/agents/tool_choice/tool_selector/scene3d_words.py` | engine |
| assets from the web: gaps, your 3D library, credits | `engine/formats/scene3d/{fidelity,assets_user,asset_pick,credits}.py`, `engine/tools/media/scene3d_assets.py` | engine |
| find_3d_asset / fetch_3d_asset: catalogues, search, checked download | `engine/tools/media/assets3d.py`, `engine/integrations/assets3d/{catalogues,client,fetch}.py` | engine |

## Calling it

The input is deliberately flat. A 9B model fills flat fields well, and every schema token goes out with every
request that offers the tool. The measured schema is 631 tokens (405 for the beach alone, 519 with the general
composer, 622 with a description on every field, 631 with the landscapes: within the 2% tolerance of the owner's
622 in `tests/support/schema_tokens_baseline.json`).

```json
{"seconds": 6, "setting": "room", "light": "window", "move": "push_in",
 "objects": [{"what": "pesce rosso", "where": "in", "of": "acquario sferico", "motion": "swim"},
             {"what": "acquario sferico", "where": "on", "of": "tavolo rotondo"},
             {"what": "tavolo rotondo"}]}
```

```json
{"seconds": 8, "waves": 0.8, "light": "sun",
 "people": [{"kind": "runner", "count": 12}, {"kind": "cyclist", "count": 4}],
 "objects": [{"what": "gabbiani", "count": 8}], "shot": "tracking", "quality": "standard"}
```

| Field | Values |
|---|---|
| `setting` | beach, meadow, road, street, room, studio, space, underwater, forest, lake, mountains (hills and river are accepted too: a meadow with that feature; the model's own words are mapped, "bosco con lago" is a forest with a lake, never refused when it can be made) |
| `light` | sun, morning, sunset, overcast, night, window, lamp, studio |
| `objects[]` | `what` (a plain name in any language, with its colour, material and size words: "piccolo vaso di vetro rosso"), `count`, `where` (on, in, under, next_to, in_front_of, behind, around, above, scattered), `of` (the other object's name), `motion` (none, swim, fly, walk, run, drive, ride, orbit, path, rotate, bob, sway, fall, drift) |
| `people[]` | `kind` runner / walker / cyclist, `count` (synthetic MakeHuman people, beach and outdoor settings) |
| `shot`, `move` | wide / tracking / low / orbit / aerial; auto / static / push_in / orbit / follow / pan |
| `waves`, `quality`, `seconds` | sea 0-1 (beach); preview / standard / high; length (a length said in the request wins) |

The older flat fields (`time_of_day`, `clouds`, `gulls`, `pace`, `glb`, `place`...) are still accepted, and so are
Italian words for the choices ("soggiorno", "tramonto", "dentro", "nuota"...).

Every field is optional:

- **Defaults:** 8 s at 24 fps, standard quality (1280x720), an afternoon beach with sea 0.4 and clouds 0.3, a
  tracking shot, no people, no gulls, no objects. A beach without objects is made exactly as before the composer
  (the same plan, byte for byte).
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
| an unknown choice (shot, setting, light, relation, motion...) | the message lists the valid choices |
| an object without a name, more than 12 object entries | the message says what to change |

Numbers are clamped, and each clamp is listed in the result's notes: waves and clouds 0-1, 1-30 people per group,
at most 4 groups, gulls 0-40, fps 24 / 25 / 30, 1-24 of one object, 80 objects in a scene.

Never refused, always noted: what an object's name asks and the library cannot make is never dropped in silence
(`library.details`). A detail is named ("not made: 'con un cassetto' (the library's table is drawn in its usual
form)"). A colour or material tied to a part never changes the whole object: the variant makes it when the builder
has that part, else it is noted ("part colours are not supported yet: 'tetto rosso'" of a house; "part materials
are not supported yet: 'gambe di metallo'").

**Counts in names** (`counts.py`, `tidy` rule 0): a number before the thing in its name, in the five languages, words,
digits and phrases up to 30 ("tre pesci rossi", "three goldfish", "deux chats", "una coppia di", "a dozen", "vingt
et un", "12 sedie"), is the object's count when the spec's count is 1, capped at 24 of one kind and 80 in a scene
(with a note); the number leaves the name and is never noted. Only articles, "of" and adjectives may stand between
the number and the thing ("three spotted dogs"); a number after it ("con tre code") is no count. Plurals resolve as
the singular.

**Variants** (`variants.py`, plain data, the Blender side's `lib_variants.py`): the details the builders make, read
into a small `variant` object each plan object carries (none: the builder's usual look; an object with one is never
replaced by an installed model). `PARTS`: a colour next to a part colours that part, in the five languages ("pinne
blu", "blue fins", "coda bianca", "aletas azules", "blauen Flossen"); fins, tail, eyes, wings, crest, beak, legs,
ears, head, top, seat, roof, wheels are parts' own colours; belly and rim are bands of the material. `FEATURES`: a
fantail's double tail ("coda doppia", "due code", "fantail", "double queue", "cola doble", "Doppelschwanz"), a veil
tail, bulging eyes, a bird's crest, a two-tone vehicle, spots and stripes ("a pois", "tigrato", "spotted",
"gestreift"; "macchie nere": their colour); "a tre gambe" gives a table one stem, two trestles, three or more legs.
`LACKS` lists the parts an item's builder does not have, so a colour asked for one stays a note; a test checks the
table against the builders. Twin tails splay sideways and a veil tail is longer and hangs lower: the item's box
grows by the measured factor (`SIZE_FACTORS`) so the body keeps its proportions. Marks (spots, dots on a vase or
bowl, stripes, belly, rim, a second colour on a bus) are mixed over the part's own material
(`materials_marks.py`), in the mesh's undeformed coordinates, so a swimming goldfish keeps its spots. The part
words (`library_words.PART_WORDS`) are in the five languages, and so are the words that ask for nothing
(`NEUTRAL_WORDS`: "con", "a forma", "che nuota"...). "glass vase" is a vase made of glass, and "acquario a forma
sferica" or "mesa circular" is the round one. The item's own names ask nothing, repeated, reordered or translated in
brackets ("fish red goldfish (pesce rosso)": the goldfish, red, no note). An object name the library does not know is drawn as a simple shape of
its colour; a relation that cannot hold (in a thing with no inside, under a thing with no room under it) falls back to on or next
to; a swimmer with no water goes into the bowl or tank of the scene, and when the scene has none a fishbowl is added
(an aquarium for a fish too big for it), where the swimmer was put, else on a table of the scene, else on a small
round table added in a room or a studio, else on the ground; MakeHuman people and gulls asked as objects go to
their kits outdoors, and indoors become faceless mannequins and small birds. Human figures among the objects are
faceless mannequins, and the likeness check covers them as it covers the people.

### The request completes a weak model's spec

A small local model often leaves out what the person asked for. On 2026-12-17 "creami un animazione 3d di un pesce
rosso che sta dentro un acquario a forma sferica su un tavolo in una sala" reached qwen3.5:4b, which called the tool
with only `setting: room, shot: orbit, objects: [goldfish, swim]`. The goldfish swam in a box the size of the room, in
the air, and the camera showed an empty room. The guards are in code (`completion.py`, `compose.water_for_swimmers`),
not in the prompt:

- **Completion** (`completion.complete(spec, request)`, called by the tool with the turn's own words). The library's
  item words are found in the request, in the five languages, the longest first. "acquario a forma sferica" or
  "acquario sferico" is the fishbowl, "acquario" alone the aquarium, "tavolo rotondo" the round table. The relation
  word nearest a thing, followed only by articles and adjectives, links it to the thing named before it ("dentro un",
  "sull", "next to the", "auf einem"). "con sopra" / "with" turn it round, and "con" / "with" alone means in or on.
  A thing the spec has no item of its kind for is added once (the goldfish stands for a fish, an aquarium for the
  round bowl, a table for the round table). A relation the request states fills an object that has none, or one
  that cannot hold (`completion.holds`: a `where` with no `of`, an `of` naming nothing in the scene, `in` or `on`
  something smaller, `in` what has neither an inside nor a top); a sound relation of the model stays, and one that
  would close a loop (the dog by the cat by the dog) is never made. Chains work: "un pesce dentro un acquario su un
  tavolo" puts the fish in the bowl and the bowl on the table. A relation the sizes cannot hold is dropped. Never added: people, the gulls and other kit items, the sky,
  space things outside space, buildings indoors. A colour word that is also a thing ("rosa", "orange") stays a colour,
  and two things side by side ("pesce palla") are one thing of unknown kind, so neither is used. The result says
  "added from your request: fishbowl, table" and "placed as your request says: ...".
- **Water** as above, with or without the request.
- **Story** (`storyline.complete_story(spec, request, max_seconds)`, after the completion; words in
  `landscape_words.py`, five languages). A length said in the request ("20 secondi", "half a minute", "1 minuto",
  "30 s", "zwanzig Sekunden") wins over the model's `seconds`, up to the tool's ceiling (above it: the ceiling and a
  note). Landscape words ("bosco", "lago", "montagne", "forêt", "río", "Berge"...) set or join the setting: a forest
  that "arriva a un lago tra le montagne" is a forest with a lake and mountains. A sequence of actions on one thing
  ("corre ... e poi si ferma a pascolare", "runs until it reaches the lake and grazes", "court puis broute") becomes
  its `sequence` of acts (travel acts: walk, run, swim, fly; still acts: stop, graze, drink, look; at most
  six), only for a thing whose class can do them (the trees "among" which the horse runs get none).
- **Camera** for a small hero (under 0.5 m): the container and the top under it, whatever the shot, with the 50 mm
  lens. The slab of the table is at most a little wider than the bowl, and a wide or aerial shot takes in more of the
  table but stays within 1.5 times that view. A small swimmer or flier that roams has a view of at most eight body lengths, not two metres of air.

### The spec is tidied, the scene validated

The same request reached qwen3.5:4b again on 0733: one object, "spherical glass aquarium with water, containing one
goldfish", swimming `in` a round table. The glass bowl flew round the room, the fish was lost and the table was a
small rectangular bench. Each fix is a general rule, never a case of that sentence:

- **Names put elsewhere** (`nameless.name_objects(data, request)`, on the spec dict before `parse_spec`). Live
  2026-12-17, qwen3.5:4b, the horse request: two calls were refused "objects[0].what: say what the object is"
  because the model wrote `{"motion": "run", "of": "bosco verde"}` and `{"what": "horse"}` as two entries, or a place
  in `of` with no name (`{"motion": "path", "of": "lago blu"}`). Now, each with a note: an `of` that names a place
  (`spec.setting_of`, five languages) becomes a feature of a landscape setting and the entry keeps only its motion
  (left out when it has none); an entry with a motion and no name merges with the nearest bare named entry that can
  do that motion (`capabilities.can_do`: the horse runs, a tree does not); an `of` that names a thing no other entry
  is becomes the entry's name; a motion still without a subject takes the first thing the request names that can do
  it and the spec lacks ("un cavallo che corre"); what is still nameless is left out when the scene keeps a named
  object. Only a spec with nothing recoverable is refused as before.
- **Tidy** (`tidy.tidy(spec)`, called by the tool before the completion and again by the composer; idempotent). A
  compound name "X containing Y", "X with Y inside", "X holding Y", "X con dentro Y", "X che contiene Y" (five
  languages, `library_words.HOLDS_WORDS`, `INSIDE_WORDS`) is split: X is the container, Y its own object `in` X (`on`
  a support), "one", "two", "due" its count; a Y the scene already has is put in X instead. A relation phrase inside
  a name, "X on Y", "X sul Y", "X dentro Y", "X sous Y", "X neben Y", "Y con sopra X" (the request completion's
  relation words, five languages; never inside a thing's own name, "pictures on the wall", nor a material, "vase en
  verre") is two things too: X keeps the name and takes the relation when its own is missing or impossible, Y is
  added unless the scene has one of its kind, chains split ("a goldfish in a bowl on a table"). A thing said twice
  (same resolved item, colour, material and details asked, no count, no different relation) is kept once, with the
  relation and motion either says, and noted ("said twice: kept one ..."): live 2026-12-17, qwen3.5:4b added
  "spherical glass aquarium on wooden table" to a spec that had the bowl and the table, and a second bowl made of
  wood stood on the floor, with false "not made: 'on'" notes; now one glass bowl stands on the wooden table. Two
  chairs by two different things, a box on a box, counts and different details stay two things. An `of` naming a thing
  the scene lacks adds it once ("round table"), and a shape in an `of` reaches the thing it names. `in` a support that
  is no container (a table, a shelf) is `on` it; `above` for a thing that cannot fly is `on`. Containment written
  backwards (a container `around` a thing that fits in it, or `in` a thing that holds nothing: qwen3.5:4b's "spherical
  aquarium" `around` the goldfish, on a path) is the thing `in` the container, which takes the place the thing had
  (the fish on the table: the bowl on the table). A motion a thing cannot
  do goes to what it holds if that can do it (the bowl cannot swim: its goldfish does), else it is dropped with a
  note.
- **Capabilities** (`capabilities.py`): one data table, a class for every library item (and for the Poly Haven
  category of a model standing in for an unknown name): the motions it can do, where it lives (ground, water, air,
  wall, or a water surface), whether it is a container, holds water, or is a support. Every rule reads it, never an
  item's name. An unknown name is the safe class: grounded and still.
- **Validator** (`validator.validate`, after the motions and before Blender, about 0.05 ms for a usual scene, 1.5 ms
  at the 95th percentile of the fuzz, 110 ms for its worst nonsense scene). From each motion's parameters it takes
  the box the object's centre is in on every frame (the region a swimmer is clamped into, a path's polyline, an
  orbit's circle, a bob's span) and checks: a thing moves only with a motion its class can do (a container never);
  a ground thing rests on its support on every frame unless its motion leaves it and it can do it (a ball bounces);
  what moves on a top stays on it and, indoors, in the room; a swimmer moves only inside water (its container's, or
  the sea), a flier between the floor and the ceiling; contents stay inside their container; nothing passes through
  another thing (a walker's path sampled every third of its size), no two still things share space. A break is
  repaired (what stands in a container on a chair shares the chair's box, back included: resting is followed down
  the whole chain): the object put down on its support, the motion dropped, a walk moved to a smaller loop round a free spot
  or a line moved aside, else the object is left out; each repair is noted. A scene still broken after the repairs
  is refused (`InvalidScene`), never rendered. The camera's subject must be inside its frame (grown to it if not).
  Tests check the same invariants frame by frame with the Blender side's own motion maths: every non-flying item
  with every motion, in a room and on a table, 2500 seeded random specs with nonsense combinations, compound names,
  relation phrases inside names in the five languages, containment written backwards, counted names with variants and names repeated or translated in brackets, 300
  scenes of counted names with variants in the five languages (the count is the name's, the variant reaches the
  plan, nothing supported is noted as not made), and 400 request sentences in Italian
  and English stating "A in B on C" while the spec leaves the three unrelated, half related or backwards: the
  request's relations are applied, no invariant breaks and no name is noted as not made, and 300 specs in the five
  languages naming a thing, its support and the thing again as "X on/under/next to/in Y" with materials on both: one
  of each, the thing in its place, each made of its own material, no false note
  (`tests/unit/formats/scene3d/test_scene3d_invariants.py`).
- **Water in a name** is made, never noted: "with water", "pieno d'acqua", "rempli d'eau" on a bowl or tank is what
  it is; a vase, glass, jar or bowl asked with water, or holding a swimmer, is filled (`library.FILL`).
- **Shapes** (`library.shape_of`, `SHAPES`): a square table has equal sides, a long one is half as long again, an oval
  one is the round table stretched; a round or square one asked of the other kind switches (a square round table is
  a table). An installed model stands in only if its name or tags say the same shape (`assets.SHAPE_TAGS`: a round
  table is never the rectangular "small wooden table"), else the procedural builder draws it.
- **Materials** (`assets.MATERIAL_TAGS`, `material_fit`): a material asked in the name or the spec ("round wooden
  table", "tavolo di legno", "metal chair", "runder Tisch aus Holz") must be in an installed model's name or tags too,
  a model of that material alone first (Poly Haven and Quaternius alike). Live 2026-12-17 Inkling's "round wooden
  table" came out as Poly Haven's `coffee_table_round_01`, a marble top on metal legs: the table item is wooden by
  default, so the material was taken as not asked and any round model was used. Now it is `round_wooden_table_01` or
  `_02`, and with no wooden round model installed the procedural round table is drawn in wood. A name that asks no
  material keeps the old choice. An `of` naming the setting itself ("in the room" in a room) is no relation and no
  note.
- **Quality** (`completion.honour_quality`): a model's `quality` or `resolution` "high" is kept only when the request
  asks for it (high quality, best quality, 4K, 1080p, cinematic, alta qualità, massima qualità, haute qualité,
  máxima calidad, höchste Qualität..., `library_words.HIGH_QUALITY_WORDS`); otherwise the scene is made at the
  default quality (standard) with a note. Live 2026-12-17 qwen3.5:4b set quality high on its own for the goldfish
  bowl; the 1920x1080 Cycles render ran at 16 s a frame and was killed at the call's ceiling. A call with no request
  text (a direct call) and the owner's own `scene3d.default_quality: high` keep it.
- **Water you can see.** The bowl's water has a surface a hair above the body, a little milky and glossy, and a
  bright meniscus ring against the glass. EEVEE refracts one layer only, so the water behind the glass wall would
  vanish: there the glass itself carries it, a faint blue-green below the waterline and a thin bright band on it
  (`materials._glass_with_water`); the fish stays in plain view.

## Where it is offered

- **In the chat:** the tool is keyword-only (`OPTIONAL_KEYWORD_TOOLS`, only while it is registered). It is offered
  when the request talks about a 3D scene, 3D animation, 3D video or a Blender render, in Italian, English, French,
  Spanish, Portuguese, German, Russian, Chinese and Japanese. It is never a semantic extra, so unrelated turns keep
  byte-identical prompts. A 3D print or a 3D model stays with `create_3d_model`.
- **It displaces the video generators:** on such a request, while `create_3d_scene` is offered, the turn does not
  offer `generate_video` (ComfyUI's AI video, the image-to-video path included) nor `generate_image` (the MP4 comes
  with its own poster), and the turn note says in one line that a 3D video is made with `create_3d_scene`, not with
  code or `generate_video`. Measured 2026-12-17: qwen3.5:4b, given both, called `generate_video` for "un video 3d
  renderizzato" and ran out of GPU memory. The request keeps `generate_video` (and `generate_image`) when it asks for
  an AI-generated video in so many words ("con l'IA", "generato con l'intelligenza artificiale", "AI-generated",
  "text-to-video", "par l'IA", "mit KI"...: `scene3d_words.AI_VIDEO`); it keeps `generate_image` when it also asks
  for a still picture ("immagine", "poster", "locandina"...: `STILL_PICTURE`). `run_python` stays offered. The rule is
  the selector's general one (`tool_selector/displacement.py`: a tool that takes a job displaces its rivals unless
  the request's words keep them; the artifact rule is the other entry), its data in `scene3d_words.DISPLACES`.
- **Through `carlegid mcp-serve`:** only when `integrations.mcp_serve.allow_modifying` names it, like any modifying
  tool. The arguments are checked strictly, the output is structured, and the annotations are readOnly false,
  destructive false, idempotent false, openWorld false.
- **Permission policy:** `ask` (minutes of GPU, and the chat models leave VRAM).

## The general composer

A scene with objects, or any setting but the bare beach, goes through `compose.compose_steps`:

```text
spec --tidy.tidy--> compound names and relation phrases split, things said twice kept once, `of` things added,
                    motions to what can do them, swimmers given water
   -> library.resolve  item, size, colour, material, shape, water (+ an installed asset when one matches)
   -> layout.place     the stage of the setting, every instance placed from bounding boxes and relations
   -> motions.motion_for   a region, path, orbit or swing for each instance, kept where it must stay
   -> validator.validate   the physical invariants on every frame (capabilities.py), repaired or refused
   -> steps            setting, sky, lighting, objects, shot (+ actors, gulls, look as for the beach)
```

**Settings** (`layout.stage_for` and the `setting` kit). Beach: the beach, ocean and sky kits, with the camera inland
facing the sea as the beach's own camera does. Meadow: rolling grass, far trees and hills. Road: a country road with
lane marks, trees and fields. Street: a road with pavements, a row of buildings beyond it and street lights (lit at
night). Room: floor, walls with windows (the light comes in through them), ceiling, skirting and a lawn outside; it
grows with the furniture asked for, from 5 x 4.2 m up to 12 x 9 m, and is then furnished (see
[Rooms dressed](#rooms-dressed)). Studio: a seamless cyclorama with three-point
light. Space: stars, a nebula and a star light. Underwater: a sandy sea floor with moving caustics, the surface seen
from below, rocks, blue haze.

**Relations** (`layout.py`). Everything is placed from bounding boxes; nothing floats and nothing intersects:

| Relation | Where |
|---|---|
| (none) | on the floor or the ground in free room (a spiral search from the stage's centre), against a wall for wall things (sofa, shelf, painting...), flying things in the air, vehicles on the road's lanes, floating things on the water |
| `on` | resting on the other's top surface (a seat's front part for sofas and chairs), never off its edge |
| `in` | inside the container's inner volume (sphere, box or cylinder) and under its water line; a moving thing stays inside on every frame |
| `under` | under a table or a bed when there is room, else next to it |
| `next_to`, `in_front_of`, `behind` | touching nothing, on the side asked first, then the others |
| `around`, `above` | in a ring round it; over it |
| `scattered` | spread over the other's top, or over the wide land around outdoors, without overlapping |

**Motions** (`motions.py`, keyed in Blender by `compose_motion.py`): swim and fly wander smoothly inside their region
(a bowl's water, the sea, the air of a room), heading where they go and banking; walk, run and path follow a loop on
their support or indoors, a line or a curve outdoors; drive and ride cross on the lanes; orbit circles the other
object; rotate, bob, sway, fall (with bounces) and drift stay in place. Animals swim, flap, walk or wag their parts
in step with their speed (fish tails, bird wings, legs with a stride), candles flicker, wheels spin, clock hands turn.

**Lighting** (`lighting` and `sky` kits): sun, morning, sunset, overcast and night outdoors (a starry night sky);
window light by the time of day in a room, a warm lamp-lit room at night (every lamp object carries its bulb's light
and a glowing shade), a three-point studio, the star light of space, the sun from above under water.

**Camera** (`shot` kit, `shot_math.py`, `framing.py`: see [Director's framing](#directors-framing)). It frames what
the scene is about: the hero (the thing that travels, else
the one that moves, else the first animal), its container and a slab of the top under it (the goldfish's bowl and
the table round it), a support of comparable size (the sofa under the cat), and what stands next to or on any of
them, within three times the first view. A travelling hero is followed (the camera keeps pace beside it); otherwise
the move is a slow push in, an orbit, a pan or static. A hero that roams a wide region (a shark in the sea) has that
region, up to three times its size, in the frame, so it does not swim out of view. In a room the camera stays inside
the walls and under the ceiling and widens its lens when it must come closer; under water it stays under the surface;
outdoors it stays above the ground; still objects standing
between the camera and the subject leave the render. Depth of field focuses on the subject.

**Object library** (`library.py`, builders in `blender_side/kits/lib_*.py`, 87 items with real-world sizes, no
downloads). Names in Italian, English, French, Spanish and German (`library_words.py`):

| Group | Items |
|---|---|
| containers | fishbowl (round bowl with water, gravel and swaying weed), aquarium, vase, glass, jar, bowl |
| things | bottle, cup, plate, candle, fence, street light, balloon, ball, box, book, apple, fruit, sphere, cylinder, cone, pyramid, torus, simple shape |
| furniture | round table, table, chair, armchair, sofa, bed, shelf with books, cabinet, rug, floor lamp, table lamp, TV, piano, painting, clock, bench |
| animals | goldfish, fish, shark, dolphin, whale, manta ray, turtle, bird, duck, butterfly, the 52 four-legged species of [The procedural four-legged animals](#the-procedural-four-legged-animals) (cat, dog, fox, wolf, lion, tiger, leopard, bear, deer, horse, cow, sheep, pig, llama, zebra, rabbit, mouse, elephant...) (gulls: the gulls kit) |
| people | faceless mannequin (runners, walkers, cyclists: the actors kit) |
| plants and nature | tree, pine, palm, bush, plant, flower, grass, mushroom, rock, cloud |
| buildings and vehicles | house, tower, car, truck, bus, bicycle, boat, plane, hot-air balloon, rocket |
| space | planet, moon, star |

**Materials** (`materials.py`, shared node helpers in `nodes.py`): glass and water with real transmission in EEVEE
(ray-traced refraction, slab and sphere thickness; EEVEE refracts one layer, so a container's glass itself shows its
water and waterline, with a surface disc and a meniscus ring that are invisible in Cycles) and Cycles (more
transmission bounces when a scene holds them; the glass with the faint green of soda-lime glass, the water with a
blue-green absorption volume and its own meniscus just under the rim; both clear to shadow rays, so what is inside a
bowl gets its direct light instead of reading pale and grey),
fish scales (small outlined scales, a darker back and a paler belly, a thin coat; the named colour deepened with its
hue kept, a goldfish's in any warm colour turned to a goldfish's orange: `lib_fish.scale_palette`, see
[The procedural fish](#the-procedural-fish)), fins (translucent membranes with rays, a pale and transparent free
edge),
wood, metal, plastic, fabric (lamp shades glow, dimmed as a glass or water shows them), ceramic, stone (pebbles, bands, craters), sand, grass, leaf, bark,
plaster, paint, wax, rubber, paper, fur, skin, scales, emissive, cloud, window, facade.

**Installed CC0 assets** (`assets.py`). Nothing is downloaded by CarlEgid. When the owner's installer has put Poly
Haven under `scene3d.assets_dir` (`<assets_dir>/polyhaven/index.json`, by `scripts/install/fetch_polyhaven.py`), the
composer uses it:

- **Models.** A library item takes a model *named* like it (a cup is never a tea set tagged "cup") whose height and
  ground sides are 0.4-2 times its own; it keeps the model's real size. The builder stays when a colour or a material
  was asked for, and where the layout needs exact surfaces (a sofa a cat sits on, a bowl with water, a table something
  stands under). A name the library does not know takes the best name or tag match before falling back to a simple
  shape. The glTF is imported once per scene and copied for every instance.
- **HDRIs** for the sky and the light, by tags (a night sky never stands in for the day); in a room the view out of
  the windows (the sky of the hour, never an interior).
- **PBR textures** (box-projected) for floors, walls, roads, pavements and wooden, stone or fabric objects. Without the index every lookup returns nothing and the scene is made exactly as without assets.
- **Quaternius models** (`assets_quaternius.py`, when `<assets_dir>/quaternius/index.json` is there): see
  [The Quaternius packs](#the-quaternius-packs-cc0). Poly Haven is tried first for the items it can serve (trees,
  rocks, plants); animals, cars and farm buildings come from Quaternius.

The sandbox reads the folder read-only. Another CC0 pack (Kenney) would plug in the same way: one index, one lookup.

**Custom Blender code, later.** The objects step carries `"snippets": {}`, the place where a sandboxed custom snippet
per object or per scene will go (the model writes Blender code for something the library lacks, checks a preview
image and fixes it). It is not enabled: an object marked as a snippet is drawn as a simple shape with a note.

### Landscapes and sequences

Live 2026-12-17, qwen3.5:4b, "un cavallo che corre in un bosco tra gli alberi e arriva ad un lago bellissimo tra le
montagne e lì si ferma a pascolare", 20 s: the model asked `setting: forest`, which was refused, and rendered 8 s of
a flat meadow with five trees and a horse running in place. Now:

- **Settings and features** (`spec.LANDSCAPES`, `spec.FEATURES`): forest, lake and mountains are settings, hills and
  river are features of a meadow, and any setting outdoors takes features (`Place.features`): forest, lake,
  mountains, hills, river. The model's own words for a setting are mapped before the strict enum check
  (`Tool.choice_words`, `scene3d_schemas.choice_words`): "bosco", "forest with a lake", "hills" become a setting and
  its features instead of a refusal; an enum error still lists the choices. A swimmer or a boat in a landscape with
  no water gets a lake, with a note (`compose_landscape.lake_for_water`).
- **The land** (`landscape.plan_land`, the `landscape` kit): a seeded plan of the terrain (a flat clearing round the
  action, rolling ground, a lake 85-130 m across its short side with a 10 m bank, the valley's sides climbing from
  25 m beyond the far shore to 9 % of the mountains' height, foothills, mountains from 1.6 km, 1.3-1.8 km high),
  the lake (an ellipse with a shore and a sloping bed) and the river (a meandering strip with banks). The ground's
  zones are in metres, not shares of the lake: pebbles 1.5-4.5 m from the water, a wet dark edge 0.3-1.6 m, forest
  floor under the woods, a dark wooded band on the mountains' lower slopes, alpine meadows in patches above it,
  rock in 70 m strata with crags, snow above the snow line where the slope holds it.
- **The forest** (`forest.py`, engine side, numpy): mature conifers 15-26 m (a young Poly Haven fir with its lower
  part cut off and its crown set on a code-built bark trunk with a Poly Haven bark texture, `landscape_flora.
  crown_lift`), broadleaves in stands where the wood thins, saplings in the gaps, undergrowth (shrubs round the
  trunks and along the path's far edge, ferns, fallen trunks and stumps), grass along the whole route's band on the
  camera's side, rocks, pebbles at the waterline, reeds in the shallows (never on the open stretch of shore where the
  action ends). Trees come in clusters (Thomas cluster process plus a vectorised Poisson-disk thinning on a grid,
  `forest.spaced`), lower at a wood's edge; the route runs between trees on its far side; the far shore's wood
  climbs the valley's side 380 m deep, its trees whole (branched to the ground: cut crowns there read as a fence of
  poles), the treelines first. Nothing solid stands within `REACH` metres per unit of its size of the route (a two-
  metre boulder farther than a fern), no tree within 2.5 m of the water nor in the camera's band. Budgets by quality
  (preview / standard / high): trees 90 / 150 / 220, far trees 1500 / 2600 / 4000, grass 9000 / 16000 / 26000
  (fewer for EEVEE, which draws every triangle); everything is instanced by geometry nodes, each model's mesh built
  once and shared by every kind that uses it. Planning the owner's horse scene takes 31-41 ms (it was 68-70 ms with
  the old per-point checks, which blocked the engine's event loop for 212 ms live).
- **The sky**: an HDRI whose name says the light ("qwantani_sunset", not a dawn tagged sunrise-sunset) and with
  medium or high contrast is preferred (`assets.HDRI_CONTRAST`): a low-contrast sky lit the land flat. The haze takes
  the photo's own horizon colour (the median of the band 1-8 degrees up) at 0.6 of its strength, with a mountain air
  of 28 km (less with clouds).
- **The follow shot** (`compose_shot.LANDSCAPE`, `blender_side/kits/shot_follow.py`): the hero takes 0.12 of the
  frame's height in the first 3 s (the place), then about 0.3 while it runs, 0.24 once it rests; a 55 mm lens from
  the hero's side and a little ahead, at eye height (0.35-1.6 m by the hero's size), no further than the open band
  (22 m): beyond it the lens widens instead. Once the hero stops the camera rises slowly (a crane) and the water and
  the far shore open up. The lens and the focus distance are animated, the aperture keeps the hero sharp and the land
  soft. `test_scene3d_landscape_look.py` checks the share on every frame of the owner's scene.
- **Grazing** (`blender_side/kits/graze.py`, pure; `asset_acts.head_down`): on the pose the animal really has while
  it eats (its idle clip at that frame) and on its mesh's head vertices, the neck chain (shoulders, neck, head) bends
  about the body's side axis, shared the most natural way that reaches (`PROFILES`, no joint past 95 degrees), until
  the lowest head vertex is 6 % of the rig's height above the hooves' ground; the nibble only lifts. The Quaternius
  horse's muzzle comes to about 0.26 m, inside the 0.2-0.42 m grass (its proportions do not reach lower).
- **The coat** (`asset_models._coat`): a low-poly rigged animal gets subtle patches of its coat colour, darker lower
  legs, a soft sheen tinted by the coat, and its mane and tail darker; stylized, not pretending to be real.
- **Large things in the open** (`layout.grown`): an outdoor stage grows with what it holds (up to 3 times, the things
  covering at most a quarter of it; a beach, road or street along its length only, a meadow both ways), so five or
  nine tall trees in a meadow are all placed instead of "not enough free room".
- **Water zones** (`layout.Stage.wet`, validator rule "dry"): the lake and the river are wet ground. Nothing that
  stands is placed or moves on them (a walker's or runner's path is checked on every frame), swimmers are placed and
  clamped inside them, floaters lie on them. The fuzz (`test_scene3d_landscape_fuzz.py`) checks this on random
  landscapes, objects and sequences.
- **Sequences** (`SceneObject.sequence`, `sequence.py`): an object's acts are laid out over the whole length: the
  still acts at the end share 38% of it (at least 2.5 s each), a run before a still act slows to a walk for 1.4 s,
  the travel acts share the rest. The speed is a profile of points (changing over 0.6 s round each boundary), the distance is its exact integral, and the route is laid out at that
  length, ending where the hero is placed (by the lake's shore): the feet do not slide because each act's speed is the
  model's own clip stride times its rate (`assets_quaternius.matched_speed`; the Quaternius horse: Run 1.4 m a
  cycle, Walk 0.62, Idle for stop). In Blender (`asset_acts.play`) every act is an NLA strip of the model's clip with
  a cross-fade into the next; graze and drink also bend the neck chain down towards the ground with a slow nibble.
  The camera follows the route and settles when the hero stops.
- **Engine**: a landscape with a lake or a river is transmissive, so Cycles is chosen when the budget allows it
  (`engine_choice`), with the usual order of cuts (samples, then size, then EEVEE, the length last and noted).
  A landscape is `outdoor` for the look kit: 6 bounces, 2 diffuse, 2 glossy, 4 transmission, 4 transparent
  (`look.OUTDOOR`; the open sky needs no more).
- **The haze is not a light.** The aerial perspective is an emission mixed into every hazed material, and Cycles put
  every triangle of them in its light tree: 9 million emitters for the forest, about 9 s of light-tree building on
  every frame whatever the samples (`--debug-cycles`: "Use light tree with 9063001 emitters"). A hazed material
  whose own shader gives no light is now never sampled as a light (`nodes.hazed`: emission sampling none): the
  owner's scene went from 10.4 to 1.0 s a frame on the GPU at preview. This helps every scene with haze.

### Director's framing

`blender_side/kits/framing.py` (pure maths, used by `shot_math.plan_shot` and the shot kit):

- **Close on a small subject.** When the hero is small (a goldfish, a cup), the composer gives the shot a `focus` box:
  the container the hero is in (the bowl), or the hero itself when it stays put. The camera distance is solved on the
  exact projection of that box's corners (`fit_distance`), so the box fills `SUBJECT_FILL` of the frame (0.66 for a
  wide shot, 0.74 for an orbit, 0.78 for tracking): the bowl takes about half the frame's height and the table round
  it may leave the frame. Other subjects fill `FILL` of the frame the same way.
- **Gentle motion.** An orbit turns about 7 degrees a second, between 14 and 60 degrees over the shot (`orbit_span`),
  never a spin; a push-in moves from 1.12 to 0.92 of the distance with an ease.
- **Always in frame.** After smoothing, every frame whose view cuts the subject's box (beyond 94 % of the frame) moves
  back along its line of sight until it fits (`keep_in_frame`); the walls' limits and the lens widening come after.
- **Shallow depth of field, focused on the subject** (Cycles and EEVEE, every quality but preview). The f-stop is
  solved with the thin-lens formula so that the middle half of the subject's depth is fully sharp (`SHARP` = 0.5) and
  the rest falls off gently, between f/2 and f/16: the goldfish's bowl seen at about a metre with a 50 mm lens gets
  about f/4, and the dressed room behind it goes soft; a landscape at tens of metres stays sharp anyway.
- The person's explicit `shot` and `move` are kept: only the distance, the arc and the aperture are worked out.
- **The subject reads** (`engine/formats/scene3d/subject.py`). A swimmer in a container is sized to it: its length
  grows (never shrinks, at most 1.6 times, less for a shoal, never when the name asked a size) to 0.45 of the inner
  width, so a goldfish's body is about 0.28 of its bowl's (it was 0.18 and got lost). It swims in the half of the
  water nearer the camera's mean position (`region["front"]`, `compose_motion._to_front`: the depth seen from the
  camera squeezed, the motion across the view kept), and the bowl's weed grows on the far side
  (`inner["back"]`, `lib_leaves.weed`). `framing.subject_view` measures, without Blender, the share of the picture
  the fish's box takes and how much of it nearer things cover: on the two live lamp-lit orbit specs of 2026-12-17,
  on every 8th frame the fish's box is at least 0.5 % of the picture (0.25 % before) and the weed covers none of it
  (98 % on some frames before); `test_scene3d_subject.py` holds it.
- **Into an opaque container.** A small hero inside a container whose walls hide it (a goldfish in a ceramic bowl:
  anything not glass) gets the shot an `over_rim` (`subject.rim_view`: the rim's height, the opening's radius, the
  depth of the middle of where it swims): `shot_math.plan_shot` raises the camera to `framing.rim_elevation`, the
  lowest elevation from which the camera sees that depth over the near rim, plus 4 degrees (the farthest point of a
  push-in counts). Swimmers in it keep to the far half of the water, the one seen over the near rim. Three goldfish
  in a 16 cm bowl on a table: a tracking shot at 14 degrees saw only the bowl's white side on every frame; now about
  32 degrees, the fish in view on every frame (Cycles and EEVEE). In EEVEE an opaque vessel's water surface is a
  clear sheet that reflects at grazing angles (`materials._surface_sheet`), no longer a second refracting layer,
  which hid everything below it as a grey disc; a glass vessel keeps its refracting disc.

### The subject is seen (the guard)

Live 2026-12-17 (qwen3.5:4b, "a 3D video of a horse running through a forest to a beautiful lake among the
mountains, where it stops to graze"), every frame missed the horse and the tool still said it worked. Three causes,
each fixed with a general rule:

1. **A wide or aerial shot of a moving hero got no follow plan.** `compose_shot` gave the hero's follow plan only to
   tracking and low shots; a wide shot fell back to a static box over the whole 28 m path, seen from 88 m: the horse
   was 3.5 % of the frame's height (25 pixels at 1280x720), the horizon above the frame. Now every shot follows a
   moving hero (`FOLLOW_SHOTS`: a wide shot keeps it at about a quarter of the frame, an aerial one a fifth), and an
   open landscape keeps a low elevation (`LANDSCAPE_ELEVATIONS`) so the sky and the skyline stay in view.
2. **The assets folder reached Blender as `~/...`.** Most kits joined it without expanding the `~`, so the sky photo,
   the ground, bark and material textures were silently dropped in every live run (the tests passed absolute paths).
   `plan.absolute` expands both folders when the plan is built, and Blender's side expands again.
3. **Nothing checked the picture.** Now a guard does, in Blender, after the build and before any frame is rendered.

**What can no longer be silent** (`blender_side/missing.py`). Every file a kit cannot load (a model of any pack or
of your 3D library, a sky photo, a ground, bark or material texture, the motion library) is recorded with its path,
the reason and what stood in for it, and the `built` event carries the list. The answer names each one.

**The guard** (`subject_guard.guard_for` sets the rules in the plan; `blender_side/guard.py` applies them; the maths
is pure and tested without Blender in `kits/visibility.py`). It watches the hero (or the container it is in, or the
people), whatever it is: an animal, a person, a vehicle, an object, a shoal.

- **In the frame and large enough.** The hero's evaluated bounding box (armature poses included) is projected into
  the camera on every frame. Its share of the frame's height must reach the shot's `MIN_SHARE` (tracking and low
  0.2, orbit 0.18, wide 0.14, aerial 0.1) and the box must stay inside a safe margin. A frame that fails is fixed in
  order: aim at it, zoom (14-135 mm), move closer (never under the ground), or wider and further when it is cut. The
  corrected path is smoothed and checked again, then re-keyed on the camera.
- **The sky and the horizon outdoors.** In an outdoor setting (not under water) the horizon stays under
  `HORIZON` (0.78 of the frame's height, 0.88 aerial) and, measured with ray casts at the skyline, at least `SKY`
  of the frame is sky (0.15 for wide and low shots, 0.06 aerial, 0.1 otherwise): the camera tilts, then lowers,
  then widens. The subject always wins over the sky.
- **Not hidden.** Rays through the projected box find what is in front of it; glass and water (a fishbowl, the sea)
  do not count as hiding.
- **Lit enough.** Three small check renders measure the subject's own pixels: under 0.16 of display brightness the
  exposure rises (at most 3 stops), above 0.9 it falls. A sunset or a night scene stays readable, never a black
  shape.
- **Or no video.** Out of the frame on more than 10 % of the frames, too small on more than 10 %, hidden on more than
  25 % of the checked frames, or still under 0.07 brightness after the corrections: the job fails (`error` event,
  kind `not_seen`) and the tool says why. A video whose subject is not seen is never delivered as a success.

The guard costs 6-10 s on a 480-frame landscape (most of it the three check renders). The `seen` event carries what
it measured, per object too.

Tests: `tests/unit/formats/scene3d/test_scene3d_subject_guard.py` (the maths, the rules per setting, and a seeded
sweep of settings x lights x shots x moves with one hero of every capability class, planned and corrected without
Blender: the subject in frame, large enough and under the horizon rule on every frame) and
`tests/integration/test_scene3d_guard_blender.py` (a landscape, a fish in a bowl, a street at night, a studio, all
planned with a `~` assets folder in the sandbox; a subject not built fails; an empty assets folder reports every
model and sky it lost).

**The answer states the facts** (`engine/tools/media/scene3d_facts.py`). The tool's text is built from the `built`
and `seen` events, not from the plan: which objects are in the frame and how large, each one's source and licence
(a Quaternius or Poly Haven model is CC0, a code-built shape is CarlEgid's own), what the camera and the exposure
guard changed, every file that could not be loaded, the size really rendered ("rendered at 640x360 and scaled up to
1280x720"), and a quality line: "Quality: as asked (...)" or "Quality LOWERED to finish within the time one call has:
asked ..., rendered ... Why: the first frames took 1.9 s each, the machine's load was 7.5 on 20 CPU threads". It
also says how the pictures were made: Blender rendered them; no image or video AI model drew any of it (the file
still carries the AI-generated mark). Live the model had said "generated by AI" and invented a resolution.

### Rooms dressed

`engine/formats/scene3d/dressing.py` (pure Python, one call from `compose.compose_steps` after the person's objects
are placed). A room setting is furnished so it reads as the room it is:

| Room kind (from the request's words, five languages) | Pieces, in order |
|---|---|
| living room (also when the request names no room) | rug, sofa, floor lamp beside it, armchair, side table beside it, shelf, plant, picture |
| bedroom | rug, bed, nightstand, chest of drawers, chair, plant, picture |
| kitchen | cabinet, stove beside it, shelves, stool, plant, wall clock |
| office | rug, desk, chair beside it, shelves, plant, floor lamp, picture |
| empty ("a bare room", "una stanza vuota") | nothing |

- Each piece is a Poly Haven model when installed (the table `ROOMS` names them, best first), else the library's own
  item; a piece with neither is left out. Nothing is downloaded.
- **Where.** Along the walls the camera sees: the back wall behind the subject (a sofa, a bed, a desk, which fall back
  to a side wall when the person's objects stand too near the back), the side walls' far half, the corners, a
  picture hung above what stands under it. Never within 0.4 m of the person's objects, never in the camera's half of
  the room, never across a window (below the sill is fine), never on another piece. The rug lies flat under the
  person's objects.
- **One style.** The seed picks one of two styles (`STYLES`: warm or calm): the wall paint (a Poly Haven texture), the
  rug's fabric and colour, the curtains' fabric and colour, and the order the models are tried in, so a room does not
  mix styles. The same request and seed always give the same room.
- **Curtains** (`room_decor.py`, setting kit): two pleated panels on a rail at every window, in the style's fabric.
- **Only furniture and decor.** The table holds no people, animals or vehicles. A piece the person asked for (their
  own sofa, their own painting) is not added again. The result says what was added ("room dressed as a living room:
  rug, sofa, ...").
- **Light.** The room keeps its window light (sun and sky through the windows) and gets the floor lamp's warm light;
  the soft shadows come from the windows' area lights. An interior HDRI is not used as the world: in a closed room
  the world is only seen through the windows, where the outdoor sky of the hour belongs.
- **Nothing fake in a glass.** The windows' area lights, the ceiling bounce, the night ceiling lamp and every lamp's
  bulb light the room by their diffuse light and shadows only (`lighting.out_of_glass`: Cycles' glossy and
  transmission ray visibility off, EEVEE's specular factor 0). Their flat rectangles showed in the fish bowl as pale
  square blotches and the ceiling lamp as a hard white dot on the rim (found by hiding one thing at a time on a
  still). A glass now reflects what is there: the window with its frame, the curtains, the lamp's shade, whose glow
  is seen at 30 % by the rays a glass or water reflects or lets through (`materials._dim_in_glass`). The ceiling
  lamp's radius is 0.25 m, a bulb's soft size 1.5 times the bulb (at most 0.15 m): softer shadows. Cycles got
  faster: 1.29-1.30 s a frame instead of 1.40-1.41 (lamp-lit orbit, 1280x720, 16 samples, frames 101-111), 1.56
  instead of 1.64 for the second live spec.

### Objects the library does not know

With `scene3d.object_code: true`, an object the composer cannot match to the library (87 procedural objects) or to
an asset is not left as a bare placeholder at once. For up to three such objects per call (each at most 180 s, and
together at most 40 % of the time the call has), the engine:

1. asks the model its real-world size (length along X, depth along Y, height, in metres), then for a short bpy
   program that builds it from `part(shape, name, size, at=..., turn=..., material=..., color=...)` (box, cylinder,
   cone, sphere, torus), with `SIZE` and `build(rng)` (engine/formats/scene3d/object_code.py);
2. checks the code before anything runs it (blender_side/code_rules.py): only `bpy`, `bmesh`, `mathutils`, `math`,
   `random` may be imported; no `open`, `exec`, `eval`, `getattr`, no `bpy.app`, `bpy.utils`, file paths, renders,
   exports or imports of other files, no names starting with `_`;
3. runs it in `blender --background --factory-startup --disable-autoexec`, in the same sandbox as the scene's own
   runs (blender_side/object_job.py, CPU only, restricted builtins, a fixed seed for `random`, `mathutils.noise` and
   `rng`);
4. checks and fits what it made (blender_side/object_mesh.py), for any object: sound numbers, at most 40 000
   triangles and 30 000 vertices, no overlapping or collapsed geometry; a part inside out is turned outwards; an
   object built lying down (Y up), along Z, or facing -Y is turned back to Z up and front +X when its extents say so
   clearly (only between axes asked at sizes at least 1.5 apart: closer than that the code's own front is kept);
   built in centimetres is scaled; proportions far from the size asked keep their shape, scaled as a whole to fit
   inside it; the origin goes to the bottom centre. Every fix is said;
5. renders a 320 px preview and, when a vision model is set, asks it whether the preview shows the object; a NO, a
   failed check or a code error goes back to the model with the reasons (at most three attempts);
6. on success, keeps `code.py`, `object.json` (the checked mesh, in a canonical order: the same request gives the
   same bytes) and `preview.png` under `data/scene3d_objects/<key>/` (key: the prompt version, the name and the
   seed), reused by the next call without asking the model again.

The scene then places the object at its own size, and the answer says "built by Blender code the model wrote
(generated geometry, not a library model ...)", with the fixes made and whether its preview was checked. When all
attempts fail, a simple placeholder shape stands in and the answer says so, with the reason. A scene with such an
object carries the route `code` in its AI mark (GLB and .blend). The tool result and the 3D card name the route and
carry its notice (generated code: the model's guess, not a measurement); the three routes, kept apart, are explained
in the manual: [3D objects](manual/3d-objects.md).

Measured 2026-12-18 (qwen3.5:4b, CPU Blender): one attempt 8-13 s (the model's answer most of it, the Blender run
about 1.2 s with its preview). With the vision check (qwen3.5:4b or qwen3.5:9b looking at the preview) none of a
fire hydrant, a wheelbarrow and a teapot was accepted in three attempts: the shapes these models wrote were not
recognisable, and the check said so; the objects became placeholders and the answer said why.

### The AI mark inside a .blend

Every .blend CarlEgid writes (create_3d_scene's `outputs.blend`, create_3d_model's scene file) is marked inside the
Blender run that saves it: a scene custom property `carlegid_ai_mark` on every scene and a text datablock
`CarlEgid AI mark` (kept with a fake user) carry the same fields as the GLB mark (engine/storage/ai_mark_3d.py):
`generator`, IPTC `DigitalSourceType` (trainedAlgorithmicMedia), `route` (library, code or photo), creator and
comment. Building again reuses the text block (no duplicate). A mark that cannot be set
drops that .blend alone, with a note in the answer: the video and the GLB are still delivered, and no unmarked .blend is.
The one writer is `blender_side/ai_mark_blend.py`: the scene's run imports it, create_3d_model's `_blender.py` script
carries its code. As for the other media, only the owner can save his own .blend without the mark (`media.ai_mark`
off).

To read it back: in Blender, Properties > Scene > Custom Properties, or the Text Editor; from Python inside Blender,
`json.loads(bpy.data.texts["CarlEgid AI mark"].as_string())`, or `ai_mark_blend.read(bpy.data)`, which answers None
when the mark is missing or its two copies differ.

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
| `landscape` | 10 | forest, lake, mountains, hills, river and any mix of them (`landscape_terrain.py`, `landscape_flora.py`) | a numpy heightfield with ridged-noise mountains, valley sides, lake and river beds, banks; ground zones (grass, forest floor, shore, wet edge, wooded slopes, alpine meadows, rock strata with crags, snow, from height and slope) blending Poly Haven textures; a water surface (Cycles transmission, EEVEE dark reflective); mature conifers (crown-lifted Poly Haven firs on bark trunks), broadleaves, saplings, far trees, shrubs, ferns, deadwood, grass, rocks, pebbles and reeds instanced by geometry nodes from Poly Haven and Quaternius models (code-built trees when none is installed), each mesh built once; registers `track` |
| `setting` | 10 | the composer's places: meadow, road, street, room, studio, space, underwater | room walls with window holes, procedural floors and walls (or Poly Haven textures); registers `track` outdoors |
| `lighting` | 17 | the composer's lights: windows, bounce, lamps at night, studio three-point, space, underwater | sets the exposure the look kit uses |
| `objects` | 35 | every object of the plan: procedural parts or an installed model (glTF, or FBX with its armature and clips: `asset_models.py`), materials, bulb lights, motions, part animations | shared meshes per (item, size, colour, material); a model is imported once and copied; its clip loops as an NLA strip in step with the speed; returns the tracks and boxes for the shot |
| (`asset_acts.py`) | - | an object's sequence of acts (run, then graze) | one NLA track per act with cross-fades between the model's own clips; graze and drink bend the neck chain down to the ground with a nibble (a COMBINE strip over the idle clip) |
| `shot` | 70 | the composer's camera (the beach without objects keeps `camera`) | frames, follows, stays in the room, hides still objects in the way |
| `look` | 85 | engine settings by quality | EEVEE: TAA samples 8 / 16 / 32, screen-space ray tracing, fast GI from standard, motion blur from standard. Cycles on the GPU (OptiX, else CUDA, HIP, oneAPI, Metal): 16 samples (standard) or 64 (high), adaptive sampling, OpenImageDenoise on the GPU with albedo and normals, 12-16 bounces with 10-12 for transmission, refractive caustics with an indirect clamp, persistent data. Cycles on the CPU: 8 / 12 / 32 samples with OpenImageDenoise. All: AgX Medium High Contrast, exposure by time of day, a bloom in the compositor |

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

### Adding a setting or an object

- **A setting:** add it to `spec.SETTINGS` (and `OUTDOOR` when it is outside), its stage to `layout.stage_for`, and
  its builder to the `setting` kit (and its light to `lighting` when it is not outdoors). An environment with its own
  kits only can still register a spec class in `spec.ENVIRONMENTS` with a `plan.STEPS` entry, as the beach does
  (`tests/unit/formats/scene3d/test_scene3d_spec_plan.py` shows a "studio" added this way).
- **An object:** add its item to `library.ITEMS` (size in metres, group, material, colour, and `top`, `inner`,
  `water`, `light`, `speed` when it has them), its words to `library_words.ITEM_WORDS`, and a builder to one of the
  `lib_*.py` files: `build(size, color, material, rng, inner=None, water=0.0) -> [Part]`, origin at the bottom centre,
  facing -Y (things, furniture, people) or going along +X (animals, vehicles). `lib_registry.normalise` makes the
  parts exactly the item's size. `tests/unit/formats/scene3d/test_composer_library.py` checks every builder.
- **A variant:** a part's words or a phrase in `variants.PARTS` / `FEATURES` (five languages, the families that have
  it), what it does to the parts in `lib_variants.apply` (the part names in `PART_NAMES`), and a size factor when it
  changes the box. `tests/unit/formats/scene3d/test_scene3d_variants.py` checks the two sides agree.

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

## The Quaternius packs (CC0)

Low-poly models by Quaternius (https://quaternius.com): animated animals, nature, cars and city pieces. Every pack
is CC0 1.0 Universal (public domain dedication, no attribution needed:
https://creativecommons.org/publicdomain/zero/1.0/). Downloading them was approved by the owner on 2026-12-17.
CarlEgid never downloads them by itself. You fetch them once (about 390 MB of archives, 160 MB kept):

```text
python scripts/install/fetch_3d_assets.py --list    # the pinned packs, nothing downloaded
python scripts/install/fetch_3d_assets.py           # all of them; --pack NAME for one, --index-only, --dir DIR
```

| pack | what | kept | archive |
|---|---|---|---|
| `quaternius_ual1` | Universal Animation Library: a mannequin with 43 clips (the actors kit's motion) | 1 GLB | 15.9 MB |
| `quaternius_fish` | Fish Pack Animated: Dolphin, Fish 1-3, Manta ray, Shark, Whale, each with a swim clip | 7 FBX | 1.1 MB |
| `quaternius_farm_animals` | Farm Animals Animated: Cow, Horse, Llama, Pig, Pug, Sheep, Zebra (idle, jump; cow, horse and zebra also walk, run, death) | 7 FBX | 7.0 MB |
| `quaternius_ultimate_nature` | Ultimate Nature Pack: 150 trees (birch, common, pine, palm, willow, autumn, snow, dead), bushes, plants, rocks, logs | 150 FBX | 23.0 MB |
| `quaternius_stylized_nature` | Stylized Nature MegaKit (Standard): 68 textured trees, grass, flowers, ferns, mushrooms, rocks and pebbles | 68 glTF | 104.1 MB |
| `quaternius_cars` | Realistic Car Pack: Cop, Normal car 1-2, Sports car 1-2, SUV, Taxi | 7 FBX | 2.8 MB |
| `quaternius_farm_buildings` | Farm Buildings: barns, silo, windmills, water tower, well, chicken coop, fences | 13 FBX | 3.6 MB |
| `quaternius_downtown_city` | Downtown City MegaKit (Standard): 153 modular PBR pieces (3 whole buildings, walls, roofs, streets, sidewalks, props) | 153 glTF | 234.8 MB |

- Source and licence: each pack is a free "name your own price" file on the author's itch.io page (no account). The
  older packs' quaternius.com download links lead to Google Drive folders, which refuse automated downloads ("Quota
  exceeded"), so the same packs are taken from the author's itch.io page. The licence was checked on quaternius.com
  ("License: CC0"), on itch.io ("Creative Commons Zero v1.0 Universal" or "CC0 License") and in the archive's
  License.txt when it has one (the fish, farm animals and farm buildings archives have none). The evidence is kept
  per pack in `scripts/install/assets3d_manifest.json` and in each installed `manifest.json`.
- Not available this way: the Ultimate Animated Animal pack (wolf, fox, deer, dogs, horses), Cute Fish, the furniture
  and home interior packs and the ships are only on Google Drive; Quaternius has no bird pack.
- Checks: the archive's size and SHA-256 are pinned. Only the pinned members are copied out (no `extractall`, no
  links, no `..`), and each one is checked against its own SHA-256. glTF is kept where the pack has it (with its .bin
  and only the textures it names). Otherwise FBX is kept, with its animations and colours in one file. Sources,
  previews, OBJ, Blend files and duplicate exports are left in the archive.
- Where: `~/.local/share/carlegid/assets3d/quaternius/<pack folder>/` (`$XDG_DATA_HOME` and `--dir` are respected).
- `quaternius/index.json`, the catalogue for the composer. It is rebuilt after every run of the script, or with
  `--index-only` (`scripts/install/assets3d_index.py`). The same files always give the same bytes. Only installed
  packs whose manifest matches the pin, and only pinned files, are listed. Its `packs` map holds title, folder, pages,
  licence and evidence. Its `models` list (sorted by id) has one entry per model file:

  | key | meaning |
  |---|---|
  | `id` | `<pack>/<file stem>`, e.g. `quaternius_fish/Manta_ray` |
  | `pack`, `name` | the pack's name in the manifest; the stem in words (`Manta ray`, `Common tree 1`) |
  | `tags` | the pack's tags, the words of the name and a few synonyms (shark: fish; pug: dog, pet; pine: tree), plus `animated` when it has clips |
  | `file`, `format` | the path relative to `quaternius/`; `glb`, `gltf` or `fbx` |
  | `animations` | clip names as stored: glTF animations, FBX animation stacks (Blender exports name them `Armature\|Swim`) |
  | `approx_size_m` | glTF only: `[x, y, z]` in Blender axes (Z up), metres, from the meshes' accessor bounds through the node transforms |
  | `bytes`, `note` | the file's size; a note only when the file could not be read |

- **How the composer uses it** (`engine/formats/scene3d/assets_quaternius.py`, the Blender side in
  `blender_side/kits/asset_models.py`). Without the index, or for a pack whose licence is not CC0, nothing changes.
  - Which item takes which model (`WANTS`): fish (Fish 1-3), shark, dolphin, whale, manta ray, horse, cow, sheep, pig,
    llama, zebra, dog (the pug), tree (common and birch trees, not the snow, dead or autumn ones), pine, palm, bush,
    rock, grass, flowers, car (normal, sports or SUV; "taxi" and "police" pick the taxi and the cop car), and the
    farm buildings by name (barn, windmill, silo, well, water tower, chicken coop) where the library has no item.
    The choice among the equal best models is fixed by the seed.
  - The goldfish stays procedural: Fish 1-3 tinted orange looked like a yellow sardine or a dark angelfish beside the
    procedural goldfish in the same bowl (rendered and compared); Poly Haven has no fish. See
    [The procedural fish](#the-procedural-fish).
  - Size: an animal keeps its item's real length and the model's own proportions; the metric packs (cars, farm and
    city buildings, Stylized Nature) must be 0.4-2 times the item's size, as for Poly Haven; otherwise the item's
    size is kept.
  - Colour and material: a colour or a material asked keeps the procedural builder, except that fish are tinted
    ("pesci gialli") and a car's paint takes the colour ("macchina rossa"); every other material of the model stays.
    Where the layout needs exact surfaces (a bowl with water, a table something stands on) the builder stays too.
  - Import (FBX or glTF): the fish, farm animals and cars face -Y and are turned to go along +X; FBX units are not
    trusted, the model is scaled from its rest-pose mesh bounds. The importer's side effects are undone: the scene
    frame rate it sets is restored, the clips' keys on the armature object (which would reset the scale) are
    dropped, and the materials it makes transparent (alpha 0) are made opaque.
  - Clips (`clip_for`): swim for the swimmers at a rate from the speed; walk-slow, walk or run by speed over body
    length (a "walk" never becomes a run); idle when still. The clip loops as an NLA strip over the shot while the
    composer's path moves the root, so legs and tails keep step. The pug, pig, sheep and llama have no walk clip:
    their IK foot targets are stepped from the path (the stance foot stays on the ground, no sliding). Car wheels
    spin by the distance travelled.
- Tests: `tests/tooling/test_fetch_3d_assets.py` (pins, refusals, idempotent install) and
  `tests/tooling/test_assets3d_index.py` (tiny synthetic GLB, glTF and binary FBX files, the index), offline.

### The procedural fish

`blender_side/kits/lib_fish.py` (pure Python) draws the goldfish, fish, shark, dolphin and whale from one parametric
body (`FISH_STYLES`), at the proportions of each library item so fitting it to the item's box never squashes it:

- **Body:** a smooth loft of 26 rounded (superellipse) sections, deepest just behind the head, narrowing to the tail
  stalk and closing in a round snout; subdivided once in Blender.
- **Fins:** thin membranes made as grids, each with two per-vertex attributes the `fin` material reads: `fin_u` (0
  at the body, 1 at the free edge, where the fin turns pale and transparent) and `fin_v` (across it: the fin rays). A
  goldfish has a broad, flowing, slightly forked fan tail, a tall dorsal, an anal and paired pelvic fins; a shark or
  a dolphin has a crescent tail (a dolphin's and a whale's flukes lie flat).
- **Eyes:** a glossy iris and a pupil on each side.
- **Swimming:** a travelling wave down the body, `A(s) sin(k s - w t)`, growing towards the tail. It is exactly two
  shape keys, `wave_sin` and `wave_cos`, keyed `cos(w t)` and `-sin(w t)` (anim kind `wave`, `objects.py`), at a beat
  that follows the swimming speed, so the body, the tail and the fins on it bend together; the pectoral fins beat on
  their own. A dolphin's or a whale's wave is vertical.
- **Skin:** the `scales` material (outlined scales, darker back, paler belly, a thin coat and a faint sheen, a little
  subsurface light) for the goldfish and the fish; smooth skin for the shark, the dolphin and the whale.
- **Colour** (`scale_palette`): a named colour on scales is deepened (value x0.78) with its hue and saturation kept
  (a red fish stays red, a blue one blue). A goldfish asked red, orange or gold ("pesce rosso" is a red fish by name)
  is a goldfish's orange, hue 28-36 degrees in its albedo, with a lighter gold belly and a redder back; its fins
  take the same orange. The view transform stays AgX. Measured on Cycles stills (the fish's pixels found by a second
  render with its body in flat green): before, the "red goldfish" read 15 degrees (salmon red); after, 28-28.5 degrees
  in the lamp-lit room (saturation 0.94-0.99) and 25 degrees by daylight.

The fishbowl's weed (`lib_leaves.py`) is a tuft of thin, curved ribbon leaves folded along the midrib, rooted on the
gravel on the far side of the bowl from the camera and arching away from it, swaying in a slow travelling wave (the
same two shape keys).

### The procedural four-legged animals

Any four-legged animal is drawn alive, never as a statue (ANIM-1, 2026-12-18: a cat asked "alive, walking, eyes
and mouth that move" came back as Poly Haven's concrete cat statue, the only cat model). The rig is pure Python on the
Blender side, tested without Blender:

| Module | What it holds |
|---|---|
| `quadruped_species.py` | the data: 11 body plans (feline, canine, ursine, cervid, equine, bovine, ovine, suine, camelid, lagomorph, rodent) and 52 species over them (cat, dog, fox, wolf, lion, tiger, leopard, cheetah, bear, deer, rabbit, mouse, ...; raccoon, otter, capybara, elephant, rhino... on their nearest plan), each with its size, legs, head, ears, tail, gaits, coat and voice |
| `quadruped_body.py` | the body from a species: skeleton (spine, neck, head, jaw, eyelids, ears, a 6-bone tail, four-bone legs with a scapula), a smooth skinned mesh with normalised weights, eyeballs with an iris, a pupil (a slit, round or bar pupil by species), a glint and lids, a mouth with tongue and teeth, whiskers; per-vertex coat masks |
| `quadruped_motion.py` | the planned motion, frame by frame: the gait by the Froude number (walk, trot, pace, gallop, bound) matched to the travel speed with the stride capped by the leg's reach, feet planted while in stance (two-bone IK and a pendulum third bone), the body's bob and pitch, a breathing idle, sitting, blinking, the jaw (meow, roar, pant, chew, nibble), ears and tail as secondary motion |
| `quadruped_rig.py` | Blender: the armature, the skinned mesh, the keyed actions |
| `materials_coat.py` | the `coat` material: solid, tabby, stripes, spots, rosettes, patches, two-tone (pale underside, dark points), on the mesh's rest coordinates so the pattern moves with the skin |

The engine side is `animals.py`: every species is a library item (`library._rig_items`), and an object of a species
with no installed model of its own gets `"rig"` in the plan. An animated model (the Quaternius horse, dog, cow...)
stays preferred; a model that cannot move (a statue, a figurine, a toy, any model with no animation) never stands in
for a living animal; "statua di gatto" keeps the statue; "procedurale" / "procedural" skips any model. A colour asked
is a natural coat ("gatto rosso" is ginger). A four-legged name the library does not know ("animale a quattro zampe")
walks as the default dog. Measured: a species' body is built in 10-19 ms and its 96-frame motion planned in 20-50 ms;
a 3-second walk at 480x270 renders in 14-22 s in EEVEE. Feet stay planted (no slide, within 1 % of the height) at
the species' walk and run speeds; a rabbit or a mouse running faster than 24 frames a second can show touches the
ground for less than a frame (the planner counts those frames in `reach_misses`).

## Assets from the web

Sometimes a scene asks for something the libraries do not have, or have only as a stylized stand-in. The live case
was "a realistic horse": the only horse is the low-poly Quaternius one, and Poly Haven has no animals. CarlEgid then
**proposes** a search online. It downloads a model only after your OK. This works for any asset: animals, vehicles,
props, characters, HDRI skies and textures.

```text
create_3d_scene  -> the video, plus "gaps": what came out stylized or as a simple shape when you asked for realism,
                    or what no library has, each with English search words. find_3d_asset is enabled, and the model
                    is told it may OFFER a search. It never searches on its own.
you say yes      -> find_3d_asset(query, kind, animated, realistic, cc0_only): a few candidates, best first, with
                    name, author, exact licence and its URL, format, size, faces, animated + clips when known,
                    preview image, source page. Read-only, nothing downloaded. fetch_3d_asset is enabled.
you pick one     -> fetch_3d_asset(id): the permission dialog always asks (full access too) and shows licence,
                    author, size and source. The files are checked and kept in your 3D library.
next scene       -> the composer prefers your library's model for the items it names (a realistic horse instead of
                    the Quaternius one). A CC BY asset is credited automatically.
```

**Gaps** (`engine/formats/scene3d/fidelity.py`). Each source has a fidelity: the procedural builders are stylized,
a simple shape is a placeholder, Poly Haven is realistic, Quaternius is stylized, and a downloaded asset has the
fidelity its catalogue entry suggests. Realism is asked by words such as "realistic", "photoreal", "realistico",
"fotorealistico", "réaliste", "realista", "realistisch", "lifelike" ("real-time" does not count). A realism word
next to a thing ("un cavallo realistico") applies to that thing; one next to the scene ("a realistic 3D video")
applies to everything in it. A thing asked as realistic and made from a stylized source, or a thing no library has
(drawn as a simple shape), is a gap:
`{"what", "reason": "stylized" | "missing", "made_from", "query", "animated"}`. The structured result carries
`gaps` (and `credits`) only when there are some. Realism words are not reported as "details not made".

**Catalogues** (`engine/integrations/assets3d/catalogues.py`, `client.py`). The order of preference is CC0 first,
then CC BY. Nothing else (NonCommercial, NoDerivs, Standard, Editorial) is ever offered.

| Catalogue | Licence | What it gives | Notes |
|---|---|---|---|
| Poly Haven (`api.polyhaven.com`) | CC0 | about 520 realistic models (furniture, props, plants, rocks; no animals, no rigs), 1000+ HDRIs, 870+ textures | size and MD5 per file; models as 1k glTF with their textures |
| ambientCG (`ambientcg.com/api/v2`) | CC0 | textures (1K JPG zips) and HDRIs | size published, no hash; its 3D models (34 OBJ props) are left out: OBJ is not imported |
| Sketchfab (`api.sketchfab.com/v3`) | CC0 or CC BY 4.0 (ShareAlike and others left out) | millions of models, including realistic and rigged, animated animals | only with `assets3d.sketchfab: true`; only downloadable models; downloads need **your own** API token |
| Smithsonian Open Access 3D | (CC0) | scans of museum objects | not used: its 3D API gives no licence per item, and the Open Access API needs an api.data.gov key |
| Quaternius, Kenney, Poly Pizza | CC0 | stylized low-poly packs | no public search API (Quaternius is installed by `fetch_3d_assets.py`; Poly Pizza needs a key) |

Ranking: a candidate must hold the query's words (in its name or tags). Then CC0 comes before CC BY, the better
match first, animated first when movement is needed, realistic first when realism is asked, then smaller and more
popular. `cc0_only` drops CC BY. Anything larger than `assets3d.max_download_mb` is dropped. Sketchfab's server-side
licence and animation filters time out (HTTP 504, tried 2026-12-17), so these are applied on CarlEgid's side to the
`downloadable=true` search. Each catalogue is limited to 1-2 requests a second. The User-Agent is
`carlegid-asset-search` and nothing personal is sent. Poly Haven's full list is kept an hour, and a search
`assets3d.cache_minutes`. A catalogue that fails becomes a note, and the others still answer.

Honestly, about animated animals: there is no CC0 catalogue of realistic, rigged, animated animals with a search
API. Poly Haven and ambientCG have none. Quaternius's are CC0 but low-poly. On Sketchfab, realistic animated
animals exist, mostly under CC BY (a few are CC0). So the realistic horse usually means Sketchfab, a token, and a
credit in the video.

**The Sketchfab token.** It is off by default. Turn on `assets3d.sketchfab`, then give your token
(sketchfab.com > Settings > Password & API) in the environment variable `CARLEGID_SKETCHFAB_TOKEN`, or alone in
`<data_dir>/secrets/sketchfab_api_token` (readable only by you, like the other secrets). The token is sent only to
`api.sketchfab.com` for a download, never to a file host and never with a search.

**Download checks** (`engine/integrations/assets3d/fetch.py`):

- The dialog first. The tool confirms itself: one dialog, always asked, showing the real size (Poly Haven's file
  list is read before asking). Without someone to answer it (a scheduled or non-interactive run) nothing is
  downloaded. A restricted (network) user cannot add assets.
- Size. A download over `assets3d.max_download_mb` is refused before asking. Each file is streamed with at most its
  published size (or the cap), and a different size is refused.
- Integrity. The MD5 is checked where it is published (Poly Haven), and a SHA-256 of every kept file goes in the
  index.
- File types. Only the kinds a scene uses are kept: glTF/GLB, .bin, jpg/png/webp/ktx2, hdr/exr. Each file's bytes
  must match its kind (magic numbers). An executable (ELF, PE, Mach-O, a script) or an archive under any name is
  refused.
- glTF. It must be glTF 2. Every URI must be `data:` or a relative path to a file that came with it. A web address
  or a path out of its folder is refused.
- ZIP (ambientCG). Unsafe names (absolute, `..`, backslashes), links, more than 300 members, a member that unpacks
  to more than 200 times its size, or a total over the cap are refused. Only the maps the scene uses are extracted,
  flat. Nothing in the archive is ever run.
- https only, redirects too. The usual network limits of the web tools apply (public hosts only).
- Blender only imports. It runs with `--factory-startup --disable-autoexec` in the sandbox (network off). The
  library folder is readable there only when the plan uses it.
- Files land in `<library>/.incoming/<random>` and are moved to `<library>/<source>/<id>/` only after every check.
  A refused download keeps nothing.

**The library** (`engine/formats/scene3d/assets_user.py`, `asset_pick.py`). Its place is `assets3d.library_dir`, by
default `<data_dir>/assets3d_library`: under CarlEgid's data, never the shared asset folders. `index.json` (written
atomically) holds one entry per asset: type, name, tags, the library item it stands for (from the search words),
source and page, author, licence and its URL, attribution needed or not, fidelity, files and their SHA-256,
download date, and for a model its clips, the clips by role (walk, run, idle, swim), a turn and its approximate size.
The composer looks in it first. For an item (horse, chair) it takes the best entry for that item (realistic before
unknown before stylized), under the same rules as the other libraries: a colour or material asked for that the
model cannot show keeps the builder. A thing the object library does not know takes an entry named like it. Then
it looks in Poly Haven, then Quaternius. Without a library, plans are byte for byte the same as before.

**Credits** (`engine/formats/scene3d/credits.py`). Every library asset a video shows is listed. A CC BY (or any
attribution) asset gets a TASL line: title, author, source, licence with its URL, and "changes: placed, scaled, lit
and animated in a 3D scene". The line goes:

- in the tool's answer;
- in the MP4's `description` and `copyright` metadata (beside the AI-generated mark, which `engine/storage/ai_mark.py`
  still writes: both are kept);
- in the poster PNG's text chunks;
- on an end card of `assets3d.credits_seconds` seconds (`assets3d.credits_card`, on by default).

A CC0 asset needs no credit. Its provenance (author, source, page) is still in the answer and the index.

**Through `carlegid mcp-serve`:** `find_3d_asset` when `integrations.mcp_serve.tools` names it (read-only). Also
`fetch_3d_asset` when `allow_modifying` names it, and then its dialog goes to the client. **Permission policies:**
`find_3d_asset: auto` (read-only, and it only runs after you said yes in the chat), `fetch_3d_asset: ask`. Both
tools are keyword-only: a request to find or download 3D models, HDRIs or textures
(`scene3d_words.ASSET3D_REQUEST`), or enabled by the tool before.

Limits today:

- Downloaded HDRIs and textures are kept and indexed, but the composer does not use them yet.
- Only glTF/GLB models are fetched: Sketchfab's GLB archive, Poly Haven's 1k glTF.
- A Sketchfab model's forward axis and scale are not published. The composer scales it to the item's real length
  and assumes glTF's +Z forward (a 90-degree turn).
- Search words are English. The model translates them.
- A model must name the item in its search words or name to replace a library item.

## Rendering engines

`engine_choice.py` decides per scene (`scene3d.render: auto`):

| Scene | Engine | Why |
|---|---|---|
| glass or water (a bowl, an aquarium, a glass vase), or `quality: high` | Cycles on the GPU | real refraction, the fish seen through the bowl and its water, soft caustics; a note says so |
| everything else | EEVEE on the GPU | fast |
| `quality: preview` | EEVEE on the GPU, also with glass | a preview stays fast |
| no GPU device | Cycles on the CPU at 960x540 | the fallback, with a note |
| `scene3d.render: eevee` / `cycles` | always EEVEE on the GPU / always Cycles on the CPU | the owner's choice |

Cycles on the GPU uses OptiX on NVIDIA (else CUDA, HIP, oneAPI or Metal), 16 samples with adaptive sampling (64 at
high quality), OpenImageDenoise on the GPU with the albedo and normal passes, 12 bounces of which 10 may be
transmission (glass, water, glass again, out), refractive caustics with the indirect light clamped, and persistent
data (the still room is built once, not every frame). A GPU job short of memory falls back: Cycles on the GPU (needs
2200 MiB free) -> EEVEE on the GPU (1400 MiB) -> Cycles on the CPU, each step with a note. Progress, Stop, the GPU
coordinator, the sandbox (network off) and the AI-generated mark are the same for every engine.

**Measured on a free GPU** (RTX 3070 Laptop 8 GB, the goldfish bowl on a round table in a dressed living room,
1280x720, 2026-12-17):

| Engine | Seconds a frame | 8 s clip (192 frames) | Peak VRAM |
|---|---|---|---|
| EEVEE, 16 samples (standard) | 0.48 (first frame 15 s, shaders) | about 1 min 50 s | about 1.2 GB |
| Cycles GPU, 16 samples (standard) | 1.64-1.67 (first frame 2.9 s) | about 5 min 20 s | 1.9 GB |
| Cycles GPU, 32 samples | 3.1 | about 10 min | |
| Cycles GPU, 64 samples | 5.8 | | |
| Cycles GPU, 128 samples | 11.0 | | |

The cost is linear in the samples (about 0.09 s each at 1280x720); motion blur and refractive caustics cost nothing
measurable. After the denoiser 16 samples look the same as 128 on this scene, so the standard budget is 16: Cycles
costs about 3.5 times EEVEE. With another program holding most of the card (0.85 GB free) Cycles at 1280x720 ran out
of memory in the GPU denoiser: the 2200 MiB check now sends such a job to EEVEE instead.

## The time one call has

A tool call of the agent loop is stopped at `agent.tool_call_ceiling_s` (600 s by default,
`engine/agents/loop/call_ceiling.py`); create_3d_scene is not among the tools that are never cut. Live 2026-12-17 a
quality-high goldfish render (Cycles on the GPU, 64 samples, 1920x1080) reached frame 36 of 192 at about 16 s a frame
and was killed at 600 s: the person got nothing after ten minutes. Now (`render_budget.py`, `scene3d_budget.py`):

1. **The time.** The call has the ceiling less 30 s (`RESERVE_S`: the language models unloaded, the answer); with no
   ceiling, `scene3d.timeout_s`. Blender's own time limit is what is left less the encoding, so a run ends with a
   clear failure or a video, never at the ceiling.
2. **The estimate before Blender starts.** Build (8 s; an open landscape 28 s, its planner and the forest's
   broadleaf trees: 25-30 s measured; 13 s more with MakeHuman people; then the build measured for this kind of
   scene, 6. below) + first frame (EEVEE 15 s of
   shaders, Cycles GPU 3 s) + frames x seconds a frame + encoding. Seconds a frame at 1280x720 = fixed + per sample x
   samples, times the pixels rendered: EEVEE 0.2 + 0.0175 x samples (0.48 s at 16), Cycles on the GPU 0.2 + 0.09 x
   samples (1.64 s at 16, 5.96 at 64), Cycles on the CPU 0.3 + 0.66 x samples (3.3 times for glass and water);
   quality high x1.2 (Cycles) or x1.5 (EEVEE). The live high render: the model 16.1 s a frame, measured 16 s (12.7 s
   on a free GPU). Frames already on disk (a resumed job) are not counted again. It must fit with 15 % to spare. The
   model is scaled by the speed learned for **this kind of scene** (6. below): a forest with a lake and mountains is
   not a room.
3. **The ladder** (`render_budget.ladder`), tried in this order, each step keeping the previous ones, each with a
   note: fewer samples (halved, never below the preview's: EEVEE 8, Cycles GPU 12, Cycles CPU 8); a smaller render
   scaled up to the asked size on encode (75 %, 50 %, never under 640 pixels wide: the video's own size never
   changes); the faster denoiser (Cycles); EEVEE instead of Cycles on the GPU (from its best, then the same steps);
   last, **on twos**: every second frame rendered and shown twice, so the video keeps the length asked. Fewer
   seconds only when even the cheapest does not fit (the last resort, at least 2 s, said so). When even 2 s do not
   fit, nothing starts and the answer says so at once.
4. **Measure, then commit: the probe** (`pacing.py`). The estimate is a guess, the first frames are a measurement.
   Blender builds the scene, renders the first 3 frames at the planned settings (frames of the video, not thrown
   away), prints `probe` and waits for the plan (`control.json` in the job folder, at most 5 s). `pacing.after_probe`
   prices the whole ladder from the best the call may have (the asked samples and size, on the plan's engine) as the
   measured seconds a frame times the cost model's ratio, and picks the first setup that fits the time left with
   15 % to spare: the asked one when it fits (better than a pessimistic estimate allowed), else the next cheaper.
   Blender applies it in the same process (no rebuild: samples, render scale, denoiser, and EEVEE instead of Cycles,
   `look.pace`); a smaller render or another engine renders the 3 probe frames again, so no picture differs from the
   next; fewer samples keep them. Only when even the cheapest setup cannot finish does the run stop: the tool then
   makes the whole video shorter, fitted to the speed just measured, with a note ("the video is shorter to finish in
   the time one call has: 20 s -> 4.5 s").
5. **The watch while rendering.** Blender renders in chunks of about 8 s (one animation render each: measured
   0.01-0.02 s between two chunks) and reads a newer plan between two. Every frame's time goes to the pacer: when the
   frames left at the pace of the last five (under the plan in force) would not finish, `pacing.while_rendering`
   makes the rest cheaper in the order that changes the look least: samples, the denoiser, a smaller render scaled
   up on encode, on twos. Never another engine and never a redo: the frames made are kept. It never stops a render
   for time: if even the cheapest cannot finish, the frames made by the time limit become a shorter video (7.).
   Before encoding, the frames left out on twos are the previous frame (`render.fill_gaps`, a hard link) and every
   frame is scaled to the plan's size (Lanczos).
   **The scene's own cost.** The model scales a frame with its pixels and samples, but a landscape also costs a
   fixed time a frame that neither removes (the horse's forest, lake and mountains with EEVEE on a free GPU: 1.84 s a
   frame at 960x540, 1.83 s at 640x360). The pacer measures it from two plans of one engine (pace = fixed + k x
   model) and `pacing.predict` keeps it, so the ladder then goes to twos at the larger size instead of a smaller
   picture that saves nothing; it is learned per kind of scene (`fixed` in the speed file) for the next probe, and
   for an engine switch it is the floor of that engine's predicted pace.
6. **The machine's speed, per kind of scene.** After each render the measured seconds a frame over the model's
   (`Pacer.factors`, per engine and device: a run may switch engine after its probe) are folded in, half old and
   half new, between 0.25 and 16, per engine and device and per kind of scene, engine, device and quality (`kind`:
   the setting, its landscape features, people: `forest+lake+mountains|eevee/GPU|standard`), in
   `<data_dir>/scene3d_speed.json` (version 2: `factors`, `kinds`, `fixed`, `build`; version 1 read only
   `factors`, which stays). The next estimate takes the kind's factor, else the engine's; within one call the speed
   just measured wins. A run short of GPU memory is not counted. The build is learned too, per kind (`build`: the
   `built` event's seconds and 2 s of Blender's start, half old and half new): the probe always prices the frames
   with the time really left after the build, the estimate before Blender starts needs the build's own number.
7. **Out of time anyway** (a timeout, or a stop after the probe with no faster way left): the frames rendered, a
   second or more, are delivered as a shorter video with a note ("the video is its first 1.25 s of 4"); under a
   second, a clear failure. Cycles on the CPU is never a fallback for time.
8. **The answer says how it was paced**, one line: `Pacing: probe 6.24 s a frame (EEVEE 1280x720 16 samples); plan
   EEVEE 640x360 8 samples scaled up to 1280x720, on twos; made cheaper 1 time while rendering.` (also `pacing` in
   the structured result).

Live 2026-12-17, the owner's horse request on a loaded machine (qwen3.5:4b, forest to a lake among mountains, 20 s):
four calls were stopped after their first frames ("rendering at 6.4 s a frame (estimated 0.5 s) ... No video was
saved") because the only levers after an early stop were a rebuild with EEVEE or a shorter video, fitted with a
learned factor capped at 4. Now the probe measures the 6.4 s, keeps the 20 s and renders 640x360 on twos scaled up to
1280x720 (`test_the_live_horse_on_a_loaded_machine_keeps_its_20_seconds`).

Measured with the real tool path (Blender 5.3.1, RTX 3070 Laptop, free GPU, 2026-12-17):

| Case | Decision | Measured |
|---|---|---|
| the live qwen spec (fish only, quality high not asked) | standard quality, Cycles on the GPU 16 samples, 1280x720, 8 s: about 6 min estimated, fits in 570 s | 1.71-1.74 s a frame after a 4.2 s first frame |
| the same, "in alta qualità" | high kept; 64 -> 16 samples, 1920x1080 -> 1280x720 | 1.76-1.78 s a frame |
| the live horse (forest, lake, mountains, 20 s, standard), free GPU, no speed learned, 570 s | estimate: build 28 s, Cycles GPU 12 samples 960x540; probe 0.88 s a frame keeps it; once cheaper while rendering (50 %, fast denoiser: 0.74 s, most of it the scene's own 0.58 s) | build 25.6 s, 480 frames, 20 s video in 421 s; 0.05 s from the probe to the plan read back; build 27.6 s and the fixed cost learned for the kind |
| the same with 16 CPU-burning processes on 20 threads | probe 6.1 s a frame on Cycles GPU -> EEVEE 8 samples 640x360 (probe frames made again), then on twos | build 25 s, EEVEE 4.4 s then 2.2 s a frame (the CPU, not the GPU, was the limit); out of time at 554 s with the frames made: the tool delivers them as a shorter video with its note |
| the same at 1920x1080 and 64 samples forced to start, 150 s for the call | stopped after 4 frames (12.7 s a frame, 20 frames left would need 254 s, 69 s left) | EEVEE fitted to the 88 s left: 960x540, 16 samples, 5.4 s; 0.36 s a frame after a 14 s first frame; a video within 80 s |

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
  `scene3d.assets_dir`, and the 3D library (`assets3d.library_dir`) only when the plan uses one of its assets.

**The GPU.** Blender 5.3 renders EEVEE through **Vulkan** and Cycles through **OptiX** on the NVIDIA card. The
sandbox's `gpu` option binds `/dev`, and that is enough: measured inside bubblewrap, both render on the GPU.

**Progress.** `main.py` prints one `SCENE3D {json}` line per event: start, note, step, built (with `missing`),
seen (the guard's measures), frame, export, done, error. `runner.ProgressReader` parses the lines as they arrive. The tool turns them into chat statuses, for example
"Rendering the 3D video: frame 96 of 192 (50%, about 70 s left)", limited to one every 2 s.

**Stop and failures:**

- A Stop or a timeout (`scene3d.timeout_s`, or less: the time the call has left) ends the whole process group.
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
1.2 GB. Below 2200 MiB it does not start Cycles on the GPU (peak 1.9 GB) and EEVEE draws the scene instead.

**Black frames.** EEVEE short of GPU memory does not fail: it renders the ground and the sea black and carries on.
This was measured with 0.9 GB free: frame 1 was correct, every later frame was black. So the engine checks every
rendered frame (`render.black_frame`, lower half under 2 % brightness, a few ms in a thread):

1. A black frame stops the job at once.
2. The frames from that one on are dropped.
3. `scene3d.render: auto` redoes the video with Cycles on the CPU, with a note (after Cycles on the GPU fails it
   tries EEVEE first).

The check runs on the engine side because loading the image inside Blender's `render_write` handler crashed Blender
5.3 (segfault, reproduced).

**Cycles on the CPU.** This is the last fallback when the GPU cannot be used (no device, not enough VRAM, a black
frame).
In `auto` mode the fallback renders at 960x540 to keep the wait reasonable. `scene3d.render: cycles` keeps the asked
size.

## Settings (`scene3d:` in config/settings.yaml)

| Key | Default | Meaning |
|---|---|---|
| `enabled` | false | the tool exists (off-by-default feature, `eval/off_status.yaml`) |
| `max_seconds` | 60 | longest video one call may render |
| `default_quality` | standard | preview 960x540 / standard 1280x720 / high 1920x1080 |
| `render` | auto | auto (EEVEE, Cycles on the GPU for glass and water or high quality, Cycles CPU fallback) / eevee (always EEVEE) / cycles (always Cycles on the CPU) |
| `assets_dir` | `~/.local/share/carlegid/assets3d` | read-only assets for the kits; never downloaded by CarlEgid |
| `timeout_s` | 1800 | longest Blender run (also capped by the time the call has left: [The time one call has](#the-time-one-call-has)) |
| `threads` | 0 | Cycles CPU threads (0 = all) |
| `keep_frames` | false | keep the PNG frames beside the MP4 |
| `object_code` | false | an object the library does not know is built by Blender code the model writes ([Objects the library does not know](#objects-the-library-does-not-know)); off: a simple placeholder shape, said in the answer |

The Blender program comes from `model3d.blender`, or the PATH when that is empty. The sandbox's memory limits are the
task sandbox's own (agent settings).

### `assets3d:` (find_3d_asset / fetch_3d_asset, [Assets from the web](#assets-from-the-web))

| Key | Default | Meaning |
|---|---|---|
| `enabled` | true | with `scene3d.enabled`, the two tools exist; nothing is searched unless you agree, nothing downloaded without the dialog |
| `sketchfab` | false | also Sketchfab's downloadable CC0 / CC BY models; downloads need your token (`CARLEGID_SKETCHFAB_TOKEN` or `<data_dir>/secrets/sketchfab_api_token`) |
| `max_download_mb` | 150 | one asset larger than this is never downloaded (nor offered) |
| `library_dir` | "" | where downloaded assets are kept; "" = `<data_dir>/assets3d_library` |
| `credits_card` | true | a video with a CC BY asset ends with a credits card (the credits are always in the answer and the metadata) |
| `credits_seconds` | 4 | how long the card stays |
| `cache_minutes` | 30 | search results kept this long |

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

**The general composer** (same machine, GPU free, 2026-12-17):

| What | Measured |
|---|---|
| composing the plan (spec to steps, engine side) | 2-18 ms (5-19 ms with the Poly Haven index of 2401 assets; reading the index 21 ms, once) |
| importing Poly Haven models in Blender | 0.3 s for chairs, a table and a plant; 4 s for a photoscanned tree |
| building the whole object library (87 items, pure Python) | about 0.05 s |
| scene build in Blender, composed scenes (setting + objects + shot + look) | 0.10-0.37 s (objects 0.006-0.07 s, setting up to 0.07 s) |
| goldfish in a bowl, EEVEE 640x360, 32 samples | 0.6-1.5 s a frame after a 2-9 s first frame |
| goldfish in a bowl, Cycles CPU 480x270, 16 samples | about 5 s a frame (glass and water: more bounces) |
| other settings, EEVEE 640x360, 32 samples | 0.3-0.8 s a frame |
| nine composed scenes at 160x90, Cycles CPU, in the sandbox (integration test) | about 70 s in all, with the two beach tests |
| composing with the Quaternius index (406 models) | 3-17 ms a scene; reading the index 0.1 s, once |
| objects kit with Quaternius models | 0.05-0.3 s (shark and fish, pug, zebra, pig, llama, barn); 2.7-6.4 s when Poly Haven trees are in the scene |
| horse and cows, pug, red car, shark: EEVEE 640x360 preview | 0.1-0.45 s a frame |
| the same five scenes, Cycles CPU 320x180, 8 samples, 24 frames | 27-33 s each including Blender start (shark 68 s); the goldfish is hardly visible through glass and water at so few samples |
| four Quaternius scenes at 160x90, Cycles CPU, in the sandbox (integration test) | about 20 s |
| the horse request before (qwen's meadow spec, 8 s): Cycles CPU 960x540, 8 samples, 14 threads | build 4.3 s, 5.5-5.9 s a frame |
| the horse request, first landscapes (forest, lake, mountains, run then graze, 20 s), same settings | build 11.8 s (landscape kit 11.1 s: 265k ground vertices, 50 trees, 160 far trees, 3000 grass clumps, 80 ferns, 24 rocks), 12.7-14.0 s a frame; Cycles GPU (OptiX, 12 samples, GPU free) 2.8-3.0 s a frame (4.2 s the first) |
| the horse request now (real forest, valley, haze not a light, outdoor light paths), same settings | composing 31-41 ms (68-70 ms before); build 24-27 s (landscape kit: 90 trees, 30 broadleaves, 40 saplings, 1500 far trees, 7700 grass clumps, undergrowth, pebbles, reeds; the 2-million-triangle broadleaf model alone takes 7 s to import); Cycles CPU 7.7-8.6 s a frame; Cycles GPU preview 960x540 (GPU free) 1.44-1.47 s a frame, 7.4 s the first; standard 1280x720 2.0-5.9 s a frame with another Blender job starting on the card (not a clean number); high not measured (the card was busy) |

**The 8-second target.** An 8 s 1280x720 standard shot is 192 frames. At 1.15 s a frame, plus about 10 s for the
first frame, it takes about 3 min 50 s of rendering. That misses the goal of "well under 3 minutes".

- 8 EEVEE samples (0.77 s a frame) would bring it to about 2 min 40 s.
- Preview quality (960x540, 8 samples) would be faster again.

These are the levers. They were not changed without a run on a free GPU, because the owner's model held the card
during all the measurements.

On a free GPU (2026-12-17, the dressed goldfish room) EEVEE standard at 1280x720 is 0.48 s a frame, so an 8 s clip
takes about 1 min 50 s; Cycles on the GPU for glass and water about 5 min 20 s ([Rendering engines](#rendering-engines)).
