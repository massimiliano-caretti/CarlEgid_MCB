# Tool inventory: engineering-science (October 2026 description and schema review)

Scope: every Tool defined in `engine/domains/engineering/**` and `engine/domains/science/**` (134 registered tools).
`agri_compute` is not in this group: it lives in `engine/domains/everyday/agriculture`.
Conventions: see docs/TOOL_MODEL.md, "Writing descriptions and schemas".

Description-lint findings (`tests/support/tool_description_baseline.json`) for these tools went from **710 to 0**.
No finding is left or justified.

## What changed, for every tool

- **Description.** Rewritten to fit the 1,200-character budget, with a self-sufficient first sentence. It names the
  sibling tools to use instead and says what the tool writes (new files with numbered names, nothing overwritten,
  where verified), whether it uses the network, and which optional programs it uses ("availability: doctor /
  capability discovery").
- **False claims removed.** Every "COMPUTED exactly", "always" and "never estimate" is gone. Empirical, tabulated,
  interpolated and textbook methods are now named as such: "computed by CarlEgid's code (deterministic; <method>)".
- **Schema.** Every property has a description, units, enums and bounds. Defaults are in `default`. Array items
  are typed and objects declare their properties.
- **Operation catalogue.** Every tool with an operation, action, kind, mode, format or program discriminator now
  has one entry per operation, with its arguments. The entries are built in three ways:
  - from the function signature, where the operation calls a function with `**args`;
  - by hand, where `run()` reads an args dict;
  - flat, with per-operation `required`, where the arguments are first-level properties.
- **operation="catalogue".** The big compute tools (naval, robot, aero, space, arch, chem, and mech / elec / phys
  as before) answer `operation="catalogue"` with the arguments of one operation.
- **Shared helper.** `engine/domains/framework/operation_specs.py` (new) provides `obj`, `from_signature`,
  `function_catalogue`, `LazyCatalogue` and `catalogue_answer`.
- **Where the catalogues live.** Per-domain catalogues are in `tool_specs.py` modules. `fabrication/tools/
  compute_specs.py` and `mlresearch/tools/specs.py` hold their packages' catalogues.
- **Annotations.** `annotations = ToolAnnotations(...)` declares only verified hints:
  - read-only, from the derived hints;
  - idempotent, for pure computations;
  - not destructive, for tools that only create new files;
  - destructive, for tools that can erase or overwrite (OBD clear, firmware upload, garage / workshop / bench
    record removal, machine control);
  - open world, for tools that use the network or external devices; offline is declared where the tool is offline.
- **No output_schema.** None was added: no tool in the group filled `result.structured`.

## Notable corrections

### Engineering

- **naval.**
  - Holtrop & Mennen, Savitsky and Crouch are described as empirical methods.
  - `naval_files` (it had free-form args) has a catalogue.
  - Hull operations have hand-written specs for the `hull` object; the 28 plain operations use their signatures.
  - `naval_hull_speed` accepts a number or a string for `lwl` and `speed`.
- **robotics.**
  - `astar` accepts `map` instead of `grid`.
  - `robot_program` refuses `speed_limit` and `max_altitude`, which the settings impose.
  - `robot_ros` is open world.
- **aeronautics.**
  - The false claim was removed from `aero_file`: it described args `{airspace_file}` / `{track_file}`, which the
    code never read. It uses `other_path`.
  - `aero_metar` has `hours` 1-48 and at most 20 stations, as the code enforces.
- **astronautics.**
  - `space_write` and `space_plot` have catalogues.
  - The `sysml` `requirements` argument is optional, as in the code.
  - `space_gmat` states that report names from the script are used as given in outputs (no destructive hint).
- **architecture.**
  - The `seismic_site` description says the values are interpolated from the 4 nearest grid nodes.
  - `arch_read` and `arch_export` have flat catalogues.
  - `arch_plot` spectrum refuses `periods`, which the chart sets.
- **electrical.**
  - The `elec_file` PV model is named (isotropic sky, NOCT cell temperature).
  - `elec_pvgis` has a flat catalogue (pv requires `peak_power_kw`) and real defaults (loss 14 %, tilt 30, azimuth 0).
  - `energy_band` has `when` with default "now".
- **mechanics.**
  - `mech_fit.size` accepts a string with a unit (the code did).
  - `mech_drawing` declares its views, dimensions and title-block shapes; `views` is now optional (the code
    defaults it to []).
  - `materials` is described as a table of EN-minimum or typical values.
- **electronics.**
  - `elx_compute` lost "COMPUTED exactly" and has a 23-action catalogue.
  - `elx_build` corrected: a sketch folder is built in place, and PlatformIO writes `.pio`.
  - `elx_inspect`'s readOnlyHint is false, because it writes an SVG.
  - `elx_bench` gained `set_quantity`, which the code already read.
- **fabrication.**
  - `fab_compute` has a flat catalogue of 19 actions with per-action defaults and bounds.
  - `fab_cam` corrected: `unit_mm` overrides the file's units.
  - `fab_model.action` and `fab_workshop.action` are now optional (the code defaults them).
- **vehicles.**
  - `vehicle_obd` and `vehicle_garage` have flat catalogues.
  - `vehicle_garage.vehicle` is no longer described as "or the new vehicle object" (that was false: the object is
    `info`).

### Science

- **physics.**
  - The `phys_compute` description is 1,039 characters, down from 1,345.
  - The `HINTS` table moved to `tool_specs.py`.
  - The fit model is an enum of the code's models.
  - `phys_constant` reads at most 40 names (now stated; it is not a bound).
- **chemistry and bioinformatics.**
  - `chem_plot` and `bio_sequence` (both had free-form args) have catalogues.
  - False claim removed from `bio_export`: "versions of this computer pinned".
  - `chem_pubchem.operation` is optional; `chem_molar_mass` accepts one string.
- **biology.**
  - Per-mode catalogues; `mode`, `action` and `source` are optional where the code defaults them.
  - `bio_microscopy` gained `threshold`, which the helper already read.
  - `_numbers()` accepts "[1, 2]" text.
  - `bio_identify_species.kind` stays required on purpose, so a missing kind cannot run the photo model on audio.
- **mlresearch.**
  - `ml_stats`: "exact Wilcoxon" was false (exact only up to 50 pairs).
  - `ml_free_vram`: "ALWAYS asks" was replaced by the actual confirmation rule; no GPU vendor is assumed.
  - `ml_hub.repo` stays required: `run()` has no default and fails without it, so the suspected bug is not one.
- **academic and mathematics.**
  - `math_lab` lost the "always" claim; its description went from 2,303 to 1,184 characters, and its 130 operations
    have a catalogue read from carlegid_math's source by ast.
  - `academic_matrix.cells` is now optional (the code defaults it).
- **astronomy.**
  - All 24 `astro_compute` and 11 `astro_export` operations have specs.
  - Place and timezone fallbacks are described; there are no fake static defaults.
  - Helper quirk documented: 0 counts as unset for min_altitude.

## Changes visible to external clients

- **Now optional.**
  - `mech_drawing.views`, `fab_model.action`, `fab_workshop.action`, `academic_matrix.cells`.
  - `chem_pubchem.operation`.
  - The biology `mode` / `action` / `source` arguments (assay, growth, antibiogram, sbml, microscopy, taxonomy).
  - `space_write sysml.requirements`.
- **Widened types.**
  - `naval_hull_speed.lwl` and `speed`, `mech_fit.size`, `space_online.satellite`, `chem_molar_mass.formulas`.
- **New arguments that the code already read:** `elx_bench.set_quantity`, `bio_microscopy.threshold`,
  `chem_molecule.limit`, `chem_structure_file.inchi/molblock/size/atom_indices`, `bio_export.python_packages`,
  `elec_pvgis.place_name`.
- **Refused at validation instead of at run time.** Per-operation required arguments and the enums and bounds the
  code really enforces now refuse calls up front. These calls failed in `run()` before.
  - `elx_compute`: a call that splits its required inputs between `inputs` and the top level is now refused.
- **No renames.** No tool or argument was renamed or removed.

## Clamps and fallbacks (coordinator rule)

A schema never refuses a value that `run()` clamps, defaults or ignores. The property description states what the
code does instead. Bounds and enums stay only where the code raises or would give a wrong result.

- **Removed** (each is tested in a `*_values_*_pass` test):
  - Chart `style` (all xy series).
  - `aero_metar`: `hours` (1-48) and `kind`.
  - `space_online.limit` (1-30).
  - `phys_plot` function `points`.
  - `aero_plot`, `aero_write`, `aero_file`, `space_read`, `naval_plot` and `naval_files`: the `method`, `format`,
    `kind` and `pairing` enums.
  - `mech_drawing`: the orientations and the point maxItems.
  - `elec_file` / `elec_plot`: `timestamps`.
  - `phys_analyze` / `phys_extract`: `direction` and `method`.
  - `vehicle_calc` / `vehicle_garage`: `unit`.
  - The fallback enums found by the sub-agents in ml, fab, elx, academic, bio, chem and astro (see their tests).
- **Accepted values added.** In `elx_*`, the value "" (which the code maps to its default) is now accepted.
- **Kept on purpose.**
  - Discriminator enums (operation / action / mode...) stay, even where `run()` falls back to a default operation
    (biology mode / action). Running a different operation than the one asked for is a wrong result, and the enum is
    the operation catalogue.
  - Also kept: probabilities 0..1, `resamples` >= 1, calendar kinds, eclipse kinds and the latitude / longitude
    ranges (wrong results), and every bound where the code raises.

## File paths inside operation args (for the framework's general permission check)

None of these are fixed per tool.

- **Not in the tool's `target_paths`:**
  - `ml_log`: args.path (import_tensorboard / import_wandb), args.data[], args.artifacts[], args.script.
  - `math_lab` sparse_solve: args.file. The sandbox gets no readable paths, so the file is probably unreadable
    today.
- **Already in `target_paths`:**

  | tools | args holding a path |
  |---|---|
  | `robot_compute` / `robot_plot` | args.map |
  | `phys_analyze` / `phys_plot` | args.path |
  | `chem_analyze` | args.path, args.library |
  | `chem_plot` | args.path |
  | `bio_sequence` / `bio_cloning` | args.reference_path, args.fragments[], args.parts[] |
  | `bio_analysis` | args.path, path_a / path_b, counts, metadata, ranked, gene_sets[] |
  | `ml_arch` | args.path |
  | `ml_budget` | args.model_folder, args.gguf |
  | `ml_data` | args.path, args.splits, args.paths[] |
  | `ml_inspect` | args.path |
  | `ml_runs` | args.project, args.script |
  | `ml_log` | args.project |
  | `ml_train` | args.script, args.project |
  | `finetune_read` | args.base_model, args.data |
  | `finetune_run` | args.base_model, args.data |
  | `academic_matrix` | papers[].path |

## Per tool

`hints true` lists the MCP annotations whose value is true. Derived and declared hints are both included; false
hints are not listed.

| area | tool | findings before | after | catalogue entries | hints true |
|---|---|---|---|---|---|
| academic | academic_build | 4 | 0 | 0 | - |
| academic | academic_doi | 1 | 0 | 0 | readOnly, idempotent, openWorld |
| academic | academic_integrity | 5 | 0 | 2 | readOnly, idempotent |
| academic | academic_latex_check | 10 | 0 | 2 | readOnly, idempotent |
| academic | academic_matrix | 7 | 0 | 0 | - |
| academic | academic_paper | 23 | 0 | 3 | - |
| academic | academic_references | 5 | 0 | 3 | openWorld |
| academic | academic_review | 7 | 0 | 2 | - |
| academic | academic_search | 9 | 0 | 4 | readOnly, idempotent, openWorld |
| academic | academic_venue | 6 | 0 | 4 | openWorld |
| academic | academic_zotero | 5 | 0 | 3 | openWorld |
| aeronautics | aero_compute | 4 | 0 | 55 | readOnly, idempotent |
| aeronautics | aero_file | 4 | 0 | 0 | readOnly, idempotent |
| aeronautics | aero_metar | 4 | 0 | 0 | readOnly, openWorld |
| aeronautics | aero_plot | 3 | 0 | 13 | - |
| aeronautics | aero_run | 5 | 0 | 3 | - |
| aeronautics | aero_write | 3 | 0 | 5 | - |
| architecture | arch_compute | 4 | 0 | 48 | readOnly, idempotent |
| architecture | arch_export | 3 | 0 | 3 | - |
| architecture | arch_plot | 2 | 0 | 6 | - |
| architecture | arch_read | 3 | 0 | 7 | readOnly, idempotent |
| astronautics | space_compute | 4 | 0 | 54 | readOnly, idempotent |
| astronautics | space_gmat | 1 | 0 | 0 | - |
| astronautics | space_online | 4 | 0 | 0 | readOnly, openWorld |
| astronautics | space_plot | 2 | 0 | 7 | - |
| astronautics | space_read | 2 | 0 | 0 | readOnly, idempotent |
| astronautics | space_write | 2 | 0 | 8 | - |
| astronomy | astro_compute | 7 | 0 | 25 | readOnly, idempotent |
| astronomy | astro_export | 7 | 0 | 12 | - |
| astronomy | astro_plate_solve | 6 | 0 | 0 | - |
| astronomy | astro_satellite_passes | 10 | 0 | 0 | openWorld |
| astronomy | astro_sky_today | 5 | 0 | 0 | readOnly, idempotent |
| astronomy | astro_small_body | 10 | 0 | 0 | readOnly, idempotent, openWorld |
| astronomy | astro_tides | 5 | 0 | 0 | readOnly, idempotent, openWorld |
| bioinformatics | bio_analysis | 4 | 0 | 12 | - |
| bioinformatics | bio_cloning | 4 | 0 | 8 | readOnly, idempotent |
| bioinformatics | bio_export | 3 | 0 | 6 | - |
| bioinformatics | bio_lab | 3 | 0 | 8 | readOnly, idempotent |
| bioinformatics | bio_quick | 2 | 0 | 0 | readOnly, idempotent |
| bioinformatics | bio_read | 2 | 0 | 0 | readOnly, idempotent |
| bioinformatics | bio_run | 4 | 0 | 0 | - |
| bioinformatics | bio_sequence | 4 | 0 | 14 | readOnly, idempotent |
| bioinformatics | bio_stats | 3 | 0 | 3 | readOnly, idempotent |
| biology | bio_antibiogram | 9 | 0 | 2 | readOnly, idempotent |
| biology | bio_assay | 11 | 0 | 2 | - |
| biology | bio_buffer | 7 | 0 | 0 | readOnly, idempotent |
| biology | bio_diversity | 5 | 0 | 0 | readOnly, idempotent |
| biology | bio_enzyme_kinetics | 8 | 0 | 2 | - |
| biology | bio_ephys | 1 | 0 | 0 | - |
| biology | bio_flow_cytometry | 6 | 0 | 2 | - |
| biology | bio_genetics | 21 | 0 | 6 | - |
| biology | bio_growth | 12 | 0 | 3 | - |
| biology | bio_identify_species | 8 | 0 | 2 | - |
| biology | bio_microscopy | 12 | 0 | 3 | - |
| biology | bio_population_model | 6 | 0 | 6 | - |
| biology | bio_read_data | 1 | 0 | 0 | - |
| biology | bio_sbml | 14 | 0 | 3 | - |
| biology | bio_taxonomy | 5 | 0 | 4 | openWorld |
| chemistry | chem_analyze | 4 | 0 | 8 | readOnly, idempotent |
| chemistry | chem_compute | 4 | 0 | 59 | readOnly, idempotent |
| chemistry | chem_molar_mass | 1 | 0 | 0 | readOnly, idempotent |
| chemistry | chem_molecule | 10 | 0 | 6 | readOnly, idempotent |
| chemistry | chem_plot | 3 | 0 | 9 | - |
| chemistry | chem_pubchem | 3 | 0 | 2 | readOnly, idempotent, openWorld |
| chemistry | chem_structure_file | 8 | 0 | 3 | - |
| electrical | elec_compute | 3 | 0 | 51 | readOnly, idempotent |
| electrical | elec_file | 2 | 0 | 6 | readOnly, idempotent |
| electrical | elec_plot | 2 | 0 | 7 | - |
| electrical | elec_pvgis | 9 | 0 | 2 | openWorld |
| electrical | energy_band | 1 | 0 | 0 | readOnly |
| electronics | elx_bench | 16 | 0 | 10 | destructive, openWorld |
| electronics | elx_board | 4 | 0 | 5 | readOnly, idempotent, openWorld |
| electronics | elx_build | 5 | 0 | 2 | - |
| electronics | elx_compute | 3 | 0 | 23 | readOnly, idempotent |
| electronics | elx_datasheet | 3 | 0 | 0 | readOnly, idempotent |
| electronics | elx_inspect | 5 | 0 | 0 | - |
| electronics | elx_instrument | 5 | 0 | 3 | openWorld |
| electronics | elx_packages | 4 | 0 | 3 | openWorld |
| electronics | elx_pcb | 8 | 0 | 12 | - |
| electronics | elx_review | 5 | 0 | 0 | readOnly, idempotent |
| electronics | elx_serial | 6 | 0 | 4 | openWorld |
| electronics | elx_spice | 3 | 0 | 5 | - |
| electronics | elx_upload | 9 | 0 | 4 | destructive, openWorld |
| fabrication | fab_cam | 21 | 0 | 5 | - |
| fabrication | fab_compute | 46 | 0 | 19 | readOnly, idempotent |
| fabrication | fab_config | 1 | 0 | 0 | readOnly, idempotent |
| fabrication | fab_gcode | 10 | 0 | 0 | - |
| fabrication | fab_gcode_edit | 7 | 0 | 8 | - |
| fabrication | fab_machine | 2 | 0 | 2 | openWorld |
| fabrication | fab_machine_control | 2 | 0 | 5 | destructive, openWorld |
| fabrication | fab_model | 6 | 0 | 4 | - |
| fabrication | fab_slice | 8 | 0 | 0 | - |
| fabrication | fab_workshop | 17 | 0 | 14 | destructive |
| mathematics | math_cas | 0 | 0 | 0 | - |
| mathematics | math_figure | 3 | 0 | 7 | - |
| mathematics | math_lab | 3 | 0 | 123 | readOnly, idempotent |
| mathematics | math_read_file | 1 | 0 | 0 | readOnly, idempotent |
| mathematics | math_read_formula | 0 | 0 | 0 | readOnly, idempotent |
| mechanics | mech_compute | 4 | 0 | 89 | readOnly, idempotent |
| mechanics | mech_drawing | 10 | 0 | 0 | - |
| mechanics | mech_fit | 0 | 0 | 0 | readOnly, idempotent |
| mechanics | mech_plot | 2 | 0 | 11 | - |
| mlresearch | ml_arch | 3 | 0 | 3 | readOnly, idempotent |
| mlresearch | ml_budget | 3 | 0 | 5 | readOnly, idempotent |
| mlresearch | ml_data | 4 | 0 | 3 | readOnly, idempotent |
| mlresearch | ml_free_vram | 2 | 0 | 0 | idempotent, openWorld |
| mlresearch | ml_hub | 6 | 0 | 2 | openWorld |
| mlresearch | ml_inspect | 4 | 0 | 3 | readOnly, idempotent |
| mlresearch | ml_log | 4 | 0 | 4 | - |
| mlresearch | ml_profile | 3 | 0 | 0 | - |
| mlresearch | ml_runs | 4 | 0 | 5 | readOnly, idempotent |
| mlresearch | ml_stats | 2 | 0 | 5 | readOnly, idempotent |
| mlresearch | ml_train | 6 | 0 | 4 | openWorld |
| mlresearch | finetune_read | 0 | 0 | 4 | readOnly |
| mlresearch | finetune_run | 0 | 0 | 3 | - |
| naval | naval_compute | 4 | 0 | 38 | readOnly, idempotent |
| naval | naval_files | 3 | 0 | 3 | - |
| naval | naval_hull_speed | 0 | 0 | 0 | readOnly, idempotent |
| naval | naval_plot | 2 | 0 | 7 | - |
| naval | naval_trial | 3 | 0 | 0 | readOnly, idempotent |
| physics | phys_analyze | 3 | 0 | 9 | readOnly, idempotent |
| physics | phys_check | 3 | 0 | 3 | readOnly, idempotent |
| physics | phys_compute | 3 | 0 | 63 | readOnly, idempotent |
| physics | phys_constant | 1 | 0 | 0 | readOnly, idempotent |
| physics | phys_extract | 3 | 0 | 2 | - |
| physics | phys_plot | 3 | 0 | 7 | - |
| robotics | robot_compute | 4 | 0 | 38 | readOnly, idempotent |
| robotics | robot_files | 1 | 0 | 0 | readOnly, idempotent |
| robotics | robot_plot | 2 | 0 | 8 | - |
| robotics | robot_program | 2 | 0 | 6 | - |
| robotics | robot_ros | 1 | 0 | 0 | openWorld |
| vehicles | vehicle_calc | 3 | 0 | 6 | readOnly, idempotent |
| vehicles | vehicle_dtc | 2 | 0 | 0 | readOnly, idempotent |
| vehicles | vehicle_garage | 12 | 0 | 9 | - |
| vehicles | vehicle_log | 2 | 0 | 0 | - |
| vehicles | vehicle_obd | 6 | 0 | 6 | destructive, openWorld |

Total: 134 tools, findings 710 -> 0
