# G-code from a real slicer: the cura-slicer snap's CuraEngine (T39, 2026-12-01)

## Question

The owner's computer has the cura-slicer snap 4.13.2 installed (its launcher `/snap/bin/cura-slicer.cura-engine`
answers `Cura_SteamEngine version master`). Does CarlEgid's slicing step (create_3d_model's G-code, fab_slice) make
a printable G-code with it?

## Method

- Program: the snap's CuraEngine, CPU only, nothing installed or downloaded. Printer: the stock Creality Ender-3
  definition of the snap (`/snap/cura-slicer/current/usr/share/cura/resources/definitions/creality_ender3.def.json`).
- Model: a closed 20 mm cube (binary STL) written for the test; and one real STL of the owner's desktop,
  `the Labhyrint.stl` (60 x 60 x 60 mm, 2,376 triangles), read only (its SHA-256 checked unchanged afterwards).
- Before: `engine/formats/mesh3d/programs.py` of carlegid-main at 6c3a60c6e. After: this change.
- Each step checked by hand first (bwrap from the command line, the G-code read line by line), then fixed as a test:
  `tests/integration/test_realfile_slicer.py` (3 cases, about 20 s, skipped without the snap) and
  `tests/unit/formats/mesh3d/test_slicer_programs.py` (17 cases on fake files, under 1 s).

## What was wrong (before)

| Step | Before | Cause |
|---|---|---|
| Automatic search (model3d.slicer empty) | no slicer found: "No G-code: no slicer program" | `find_slicer` searched only `CuraEngine` / `curaengine` |
| model3d.slicer = the snap's launcher | kind `prusa`: the command was `... --export-gcode --output ... --load <def.json> cube.stl` | `curaengine` is not a substring of `cura-slicer.cura-engine` |
| The launcher inside CarlEgid's task sandbox | `snap-confine has elevated permissions and is not confined but should be. Refusing to continue` | snap-confine is setuid and refuses to run under bubblewrap (no_new_privs); measured through create_3d_model |
| The raw `/snap/cura-slicer/current/usr/bin/CuraEngine` | missing `libpolyclipping.so.22`, `libArcus.so.3`, `libprotobuf.so.17` | they live in the snap's `usr/lib/x86_64-linux-gnu` |
| The stock Ender-3 definition alone (`-j`) | G-code made, but with **2.85 mm** filament: 707 mm of filament for the cube instead of 1,887 (2.65 times too little plastic, a failed print) | the definition names its extruder (`creality_base_extruder_0`), kept in `resources/extruders`; CuraEngine searches only the definition's folder and `CURA_ENGINE_SEARCH_PATH`, and falls back silently to fdmextruder's defaults |
| Start / end G-code | `G1 X0 Y{machine_depth} ;Present print` left in the file | the engine fills no placeholder: Cura's window does |
| Header | `;TIME:6666`, `;Filament used: 0m`, `;MINX:2.14748e+06`... | placeholders for Cura's window to replace; fab_gcode read `;TIME:6666` as the slicer's estimate (1 h 51 min whatever the model) and used it for the cost |

## What changed (after)

`engine/formats/mesh3d/programs.py`:
- `cura-engine` (Debian's name) and `cura-slicer.cura-engine` (the snap) are CuraEngine names; `slicer_kind()` gives
  the kind of a configured name; `/snap/bin` is searched when it is not on the PATH (an engine started at login).
- A snap launcher found or configured for CuraEngine is replaced by the program the snap's `meta/snap.yaml` names
  (`/snap/cura-slicer/<revision>/usr/bin/CuraEngine`), and `slicer_environment()` gives its library folders
  (`LD_LIBRARY_PATH`, only the snap's own, never the host's value with its empty "working folder" entry) and
  CuraEngine's `CURA_ENGINE_SEARCH_PATH` (the definition's folder, its sibling `extruders`, Cura's resources next to
  the program and in the usual places; a value the user set stays after these; the definition's folder is left
  out when it is HOME or a folder above it, since these folders are also bound read-only in the sandbox, which hides
  HOME). Both callers
  (`engine/tools/media/model3d.py`, `engine/domains/engineering/fabrication/tools/slice.py`) pass the variables to
  the sandbox and bind those folders read-only. The program then runs inside CarlEgid's task sandbox, network off,
  like any other program, and it is not limited by the snap's confinement (which cannot read `~/.claude_tmp`, other
  hidden folders or `/tmp`).
- CuraEngine gets `-s center_object=true`: the model on the middle of the bed whatever its coordinates in the file
  (CuraEngine alone puts the file's origin at the bed centre), as PrusaSlicer's command line does.
- `finish_gcode()` after every slice: CuraEngine's header placeholders are removed (only in a CuraEngine file, only
  in the first 40 lines, line endings, moves and file mode kept), and a warning names the `{setting}` placeholders
  left in the commands ("Check before printing: ... {machine_depth} ...") in create_3d_model's answer and in
  fab_slice's `warning` field. fab_slice cleans the header before its analysis.
- The fabrication agent's CuraEngine dependency knows the new names and the snap's install command.

## Numbers (after)

| Case | Result |
|---|---|
| 20 mm cube, Ender-3, from the command line (`slicer_command` + `slicer_environment`) | 1.9 s; 198 layers (0.1 mm); M104 / M109 S215, bed 60; extrusion to E 1,887 mm with `material_diameter="1.75"` in the engine's log; extruding moves X and Y 99.7-135.3 mm, centred on 117.5 (bed 235 mm) |
| Same, before the search path | E 707 mm, `material_diameter="2.85"` |
| create_3d_model, 20 mm cube, inside the task sandbox (bubblewrap) | G-code made; the answer warns about `{machine_depth}`; no `;TIME:6666` left |
| fab_slice, 20 mm cube, layer height 0.2 | 100 layers; no "Slicer's own estimate"; CarlEgid's own estimate 28 min 07 s |
| The owner's `the Labhyrint.stl` (read only) | 21 s; 598 layers; extruding moves X 87.7-150.3, Y 80.2-147.5 (on the bed, centred); E 4,158 mm; the file unchanged (SHA-256) |

The whole integration file runs in about 20 s. Start-up time and memory: unchanged (programs.py is imported only when
a 3D tool runs; two standard modules added to its imports).

## Not done, and why

- **Blender**: not installed; installing it needs the owner's OK (the .blend save and listing stay untested on a
  real Blender).
- **A printed part**: needs the owner's printer. The G-code of this test is not meant to be printed blindly: the
  Ender-3 definition is generic (no material or quality profile, which Cura's window adds). Printing it goes on the
  owner's guided page (decision 29 of 2026-12-01).
- **fab_gcode's filament total of a Cura G-code** (found here, not fixed: it is in
  `engine/domains/engineering/fabrication/gcode/analysis.py`, outside this task): the analysis reported 28 mm of
  filament for the cube instead of about 1,500 mm. The Ender-3 end G-code switches to relative positioning (`G91`)
  and retracts with `G1 E-2` after `M82`; the analysis keeps E absolute under G91, so the retraction subtracts the
  whole extruded length. How firmware reads this differs (Marlin 1.x and Klipper make E relative under G91; Marlin
  2.1 keeps E absolute after an explicit M82), so the fix needs a decision: follow the declared machine's firmware,
  or report both readings. The fabrication agent is off with the domain agents, so nothing the user sees today
  depends on it.
- The placeholders are named, not filled: filling them needs Cura's resolved settings (values and formulas of the
  whole definition chain), which the engine prints only in its log.
