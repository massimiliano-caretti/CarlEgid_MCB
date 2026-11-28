# Maintainability per area (L5.3)

Generated on 2026-11-12 at G:001.0170 by scripts/dev/maintainability_report.py (its docstring has the commands). Module map: docs/DEPENDENCY_MAP.md.

## Line coverage per area

| Area | Coverage | Statements | Files | Gate (>= 80 %) |
|---|---|---|---|---|
| maintenance | 82.9 % | 3457 | 39 | ok |
| domains | 85.5 % | 104750 | 1022 | ok |
| tools | 87.7 % | 25105 | 211 | ok |
| coding | 87.8 % | 39429 | 291 | ok |
| formats | 88.3 % | 51451 | 292 | ok |
| integrations | 88.4 % | 17493 | 137 | ok |
| app | 89.6 % | 1163 | 8 | ok |
| security | 90.1 % | 7470 | 51 | ok |
| knowledge | 90.4 % | 3983 | 36 | ok |
| llm | 90.4 % | 9902 | 95 | ok |
| sandbox | 91.5 % | 2381 | 20 | ok |
| storage | 92.0 % | 1798 | 22 | ok |
| memory | 92.0 % | 4945 | 48 | ok |
| api | 92.2 % | 10027 | 133 | ok |
| agents | 92.6 % | 34087 | 294 | ok |
| core | 94.2 % | 6621 | 89 | ok |
| assistant | 94.6 % | 45106 | 390 | ok |
| **all measured** | **88.9 %** | 369168 | | ok |
| run in another process (SUBPROCESS, not measurable here) | 20.0 % seen | 14467 | 68 | apart |

## Least covered modules (under 60 %, at least 80 statements)

| Module | Coverage | Statements |
|---|---|---|
| engine/formats/audio/mp4.py | 0.0 % | 121 |
| engine/domains/arts/graphics/programs.py | 18.2 % | 143 |
| engine/coding/assist/probes/probe_script.py | 32.1 % | 449 |
| engine/domains/arts/music/tools/audio.py | 36.0 % | 136 |
| engine/domains/science/academic/tools/build.py | 38.4 % | 112 |
| engine/tools/code/python_dev/dev_tool.py | 41.0 % | 366 |
| engine/domains/everyday/football/neural.py | 42.1 % | 95 |
| engine/domains/everyday/football/beyond_market.py | 43.5 % | 85 |
| engine/domains/engineering/electronics/serial_port.py | 43.6 % | 94 |
| engine/domains/engineering/fabrication/tools/workshop.py | 45.1 % | 82 |
| engine/integrations/mcp_web.py | 45.5 % | 110 |
| engine/coding/verification/frameworks/plan.py | 46.0 % | 100 |
| engine/domains/everyday/fitness/tools/technique.py | 46.3 % | 82 |
| engine/domains/engineering/fabrication/tools/model.py | 48.0 % | 100 |
| engine/formats/health/documents.py | 49.5 % | 95 |
| engine/domains/everyday/travel/barcodes.py | 49.7 % | 147 |
| engine/coding/remote/transport.py | 50.4 % | 238 |
| engine/domains/engineering/fabrication/tools/compute.py | 53.5 % | 86 |
| engine/domains/computing/julia/tools/perf.py | 54.1 % | 98 |
| engine/domains/computing/julia/tools/check.py | 55.0 % | 160 |
| engine/domains/engineering/electronics/tools/upload.py | 55.4 % | 92 |
| engine/domains/science/mathematics/cas.py | 55.8 % | 86 |
| engine/integrations/mcp_install.py | 55.9 % | 152 |
| engine/domains/engineering/electronics/tools/pcb.py | 56.0 % | 91 |
| engine/domains/engineering/electronics/calc.py | 56.2 % | 297 |
| engine/domains/engineering/aeronautics/tools/run.py | 56.7 % | 134 |
| engine/domains/engineering/mechanics/practice.py | 58.3 % | 235 |
| engine/llm/residency/ollama_power.py | 58.5 % | 193 |
| engine/domains/engineering/electronics/datasheet.py | 58.6 % | 87 |
| engine/domains/engineering/mechanics/fluids.py | 59.4 % | 133 |
| ... 3 more | | |

## Split plans for the files over the line limit (parts of at most 450 lines)

- `engine/sandbox/helpers/pylib/carlegid_arrays.py`: 914 lines (listed 914); 3 parts
    - lines 97-429 (333): Shared: attributes, bounded samples, statistics, Parquet / Feather / Arrow IPC
    - lines 430-732 (303): NetCDF / HDF5 data returned by load()
    - lines 733-914 (182): Entry points used by carlegid_data
- `engine/coding/runtime_trace/py_tracer.py`: 877 lines (listed 877); 3 parts
    - lines 38-244 (207): Bounded value summaries (never repr() a big object as a whole), Basic blocks from the AST
    - lines 245-612 (368): Recorder (shared by both backends)
    - lines 613-877 (265): Backends, Targets
- `engine/sandbox/helpers/math_engine.py`: 823 lines (listed 823); 2 parts
    - lines 65-272 (208): Parsing, Checks
    - lines 273-823 (551): Operations
- `engine/llm/activation_steering/backend.py`: 800 lines (listed 800); 2 parts
    - lines 120-239 (120): Worker Python
    - lines 240-800 (561): Backend
- `engine/sandbox/helpers/pylib/carlegid_math/analysis.py`: 773 lines (listed 773); 2 parts
    - lines 18-456 (439): _variable, _point, _sample_points, _near_point_check ...
    - lines 457-773 (317): taylor, fourier_series, residue, contour_integral ...
- `engine/formats/cad/gerber.py`: 771 lines (listed 771); 2 parts
    - lines 105-433 (329): Gerber
    - lines 434-771 (338): Excellon, Previews
- `engine/agents/modes/debug_mode.py`: 762 lines (listed 762); 2 parts
    - lines 72-505 (434): Detection of a bug task (multilingual user-input data: Italian and English, keep both when editing), Instrumentation and leftovers, Hypotheses written in the assistant text, Notes for the model ...
    - lines 506-762 (257): Registry: the session of the current turn of each chat (the start_debugging tool reads it), Hooks
- `engine/domains/engineering/robotics/formats.py`: 752 lines (listed 752); 2 parts
    - lines 60-453 (394): URDF, SDF, MJCF, Webots, Occupancy maps, Point clouds
    - lines 454-752 (299): Calibration, launch, parameters, Industrial robot programs, Dispatch
- `engine/domains/engineering/aeronautics/navigation.py`: 748 lines (listed 748); 2 parts
    - lines 146-451 (306): METAR / TAF, IGC
    - lines 452-748 (297): OpenAir airspace, Missions (QGroundControl)
- `engine/formats/finance/xbrl.py`: 748 lines (listed 748); 2 parts
    - lines 147-589 (443): Reading, Concepts -> readable lines, Periods and values, Ratios and checks
    - lines 590-748 (159): Description and comparison
- `engine/formats/health/fhir.py`: 744 lines (listed 744); 2 parts
    - lines 67-159 (93): Reading
    - lines 160-744 (585): Values in words
- `engine/api/routes/files/files.py`: 735 lines (listed 735); 2 parts
    - lines 35-456 (422): preview_network, file_response, upload, upload_describers ...
    - lines 457-735 (279): describe_science_upload, describe_medical_upload, describe_signed_upload, describe_legal_upload ...
- `engine/formats/audio/tags.py`: 728 lines (listed 728); 2 parts
    - lines 113-455 (343): Reading
    - lines 456-728 (273): Writing
- `engine/coding/workspace/environment.py`: 720 lines (listed 720); 2 parts
    - lines 93-516 (424): Helpers, Ecosystems
    - lines 517-720 (204): Collection and cache, Version warnings on edited code
- `engine/formats/fritzing/sketch.py`: 718 lines (listed 718); 2 parts
    - lines 54-297 (244): Containers, The sketch model
    - lines 298-718 (421): Netlist, Bill of materials, Descriptions
- `engine/formats/mesh3d/scene.py`: 709 lines (listed 709); 1 parts
    - lines 337-709 (373): Placement and printability, Writers
- `engine/domains/computing/sysadmin/fixes.py`: 707 lines (listed 707); 2 parts
    - lines 93-333 (241): Helpers, Services, Packages
    - lines 334-707 (374): System maintenance, Configuration files, Entry point
- `engine/agents/strategy/expert_call.py`: 703 lines (listed 703); 2 parts
    - lines 127-303 (177): Configuration, Scrubbing and payload
    - lines 304-703 (400): The call, Turn start and the selection among attempts
- `engine/domains/engineering/astronautics/formats.py`: 702 lines (listed 702); 2 parts
    - lines 39-458 (420): TLE, OMM, CCSDS OEM / OPM (KVN), RASP .eng motors ...
    - lines 459-702 (244): GMAT, CZML / KML ground tracks, Capella and SysML v2, One reader for the tool
- `engine/formats/diagrams/drawio.py`: 702 lines (listed 702); 3 parts
    - lines 47-154 (108): Containers: compressed pages, SVG, PNG
    - lines 155-501 (347): Reading
    - lines 502-702 (201): Writing
- `engine/formats/legal_documents/pdf_content.py`: 697 lines (listed 697); 2 parts
    - lines 107-288 (182): Fonts
    - lines 289-697 (409): What a page draws, Rewriting: removed glyphs become displacements of the same width
- `engine/domains/arts/film/timeline.py`: 689 lines (listed 689); 2 parts
    - lines 147-576 (430): EDL CMX3600, FCPXML 1.10, Premiere XML (xmeml), OpenTimelineIO (.otio JSON) ...
    - lines 577-689 (113): Dispatch, AAF, render
- `engine/formats/notation/mei.py`: 685 lines (listed 685); 2 parts
    - lines 57-491 (435): _local, _children, _first, _int ...
    - lines 492-685 (194): write_mei, _staff_groups, _accidental, _verses_xml ...
- `engine/coding/lsp/client.py`: 665 lines (listed 672); 1 parts
    - lines 43-665 (623): LspClient
- `engine/formats/graphics/layered.py`: 664 lines (listed 664); 2 parts
    - lines 115-387 (273): Compositing, Zip helpers, OpenRaster
    - lines 388-664 (277): Krita
- `engine/domains/science/mlresearch/formats.py`: 662 lines (listed 662); 2 parts
    - lines 73-456 (384): safetensors, GGUF, PyTorch checkpoints (restricted unpickler: nothing is ever imported or built), Protobuf wire format
    - lines 457-662 (206): ONNX, TensorBoard event files
- `engine/formats/cad/kicad_write.py`: 651 lines (listed 651); 2 parts
    - lines 51-332 (282): Edits
    - lines 333-651 (319): New schematics, Exports
- `engine/domains/science/academic/bibliography.py`: 647 lines (listed 647); 2 parts
    - lines 78-524 (447): Small helpers, BibTeX / BibLaTeX, RIS, CSL-JSON ...
    - lines 525-647 (123): Cleaning
- `engine/formats/diagrams/plantuml.py`: 644 lines (listed 644); 2 parts
    - lines 131-496 (366): Sequence, Class, Activity (new syntax), Description diagrams: A --> B, [Component], (Use case), actor, rectangle groups
    - lines 497-644 (148): Writing
- `engine/formats/mesh3d/readers.py`: 641 lines (listed 641); 2 parts
    - lines 124-455 (332): STL, OBJ (+ MTL), PLY, OFF
    - lines 456-641 (186): 3MF, Dispatch
- `engine/domains/engineering/fabrication/gcode.py`: 636 lines (listed 636); 2 parts
    - lines 70-292 (223): Machine, Report, duration, parse_duration ...
    - lines 293-636 (344): analyse, text_report, band_values, insert_bands ...
- `engine/domains/engineering/fabrication/cam.py`: 629 lines (listed 629); 2 parts
    - lines 57-390 (334): Reading, Polygon helpers
    - lines 391-629 (239): Toolpaths
- `engine/domains/science/chemistry/equilibria.py`: 629 lines (listed 629); 1 parts
    - lines 348-629 (282): Simulated titrations, End points of measured titration curves
- `engine/sandbox/helpers/pylib/carlegid_math/algebra.py`: 624 lines (listed 624); 2 parts
    - lines 21-464 (444): _equations, _domain, solve, _numeric_roots ...
    - lines 465-624 (160): group, finite_field, _canonical, _field_power ...
- `engine/domains/humanities/history/gedcom.py`: 616 lines (listed 616); 2 parts
    - lines 152-522 (371): Dates, Reading, Gramps XML (.gramps: gzip-compressed XML, any version of the namespace), Checks
    - lines 523-616 (94): Writing
- `engine/domains/science/chemistry/stats.py`: 614 lines (listed 614); 2 parts
    - lines 39-470 (432): Distributions, Regression and calibration, Outliers and tests
    - lines 471-614 (144): Measurement uncertainty (GUM) with a Monte Carlo check, Significant figures
- `engine/coding/assist/probes/runner.py`: 613 lines (listed 613); 2 parts
    - lines 88-489 (402): Options, Selection of the changed functions, Configuration of the probe script, Analysis ...
    - lines 490-613 (124): Public entry points
- `engine/sandbox/helpers/pylib/carlegid_math/noneuclid.py`: 612 lines (listed 612); 2 parts
    - lines 50-419 (370): Hyperbolic models (unit curvature; distances scale with R, areas with R^2), Sphere and elliptic plane
    - lines 420-612 (193): Riemannian geometry
- `engine/agents/runs/activity.py`: 604 lines (listed 604); 2 parts
    - lines 78-193 (116): Module API (the tracker of the turn running in this context)
    - lines 194-604 (411): Tracker
- `engine/domains/engineering/architecture/geotech.py`: 603 lines (listed 603); 2 parts
    - lines 38-457 (420): _n_factors, bearing_capacity, _corner, settlement ...
    - lines 458-603 (146): slope_stability, pile_capacity
- `engine/formats/musician_files/chordpro.py`: 602 lines (listed 602); 2 parts
    - lines 132-532 (401): Reading, Plain "chords over lyrics" text, Writing ChordPro, Transposition and capo
    - lines 533-602 (70): Description
- `engine/domains/humanities/social_science/formats.py`: 601 lines (listed 601); 2 parts
    - lines 43-376 (334): ELAN, Networks
    - lines 377-601 (225): Qualitative coding projects, IRaMuTeQ result folders, Statistics apps and survey tools
- `engine/formats/notation/kern.py`: 601 lines (listed 601); 2 parts
    - lines 49-471 (423): _duration, _pitch, _key, _Spine ...
    - lines 472-601 (130): write_kern, _decoration, _fill
