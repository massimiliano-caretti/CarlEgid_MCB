# Tool review: humanities-misc (October 2026)

Phase 3 of the tool-definition migration (docs/TOOL_MODEL.md, "Writing descriptions and schemas"): descriptions,
schemas, annotations and catalogues of every tool of the humanities domain agents. The group also covers the tools of
engine/domains/framework and any Tool outside the other groups: engine/domains/framework defines no tool of its own
(only the DomainTool kit), and the one other Tool class outside the groups, `remember_for_project`
(engine/agents/specialists/project_assistant.py), belongs to the specialists, which this review does not touch.

Every statement was checked against the tool's run() and the functions it calls. Policy for numeric limits: a value
the code REJECTS gets `minimum` / `maximum`; a value the code CLAMPS keeps working and the clamp is stated in the
property description (tests assert that clamped values still pass, e.g. geo_weather days 30). Annotations
are declared only where verified: `openWorldHint` false for tools that never reach the network (programs run in
CarlEgid's sandbox with the network off count as offline), `destructiveHint` true only where an action deletes or
replaces user data, `readOnlyHint` false where a tool writes files or records history even when CarlEgid's own
`read_only` flag is set. No tool fills `ToolResult.structured`, so no `output_schema` was added.

Columns: D description, S schema, A annotations, C catalogue (operations), O output_schema.

| Tool | D | S | A | C | O | Notable corrections |
|---|---|---|---|---|---|---|
| geo_compute | x | x | x | x (12 ops) | - | args shape per operation (points as [lat, lon] or {lat, lon}, DMS text accepted); required args of destination / koppen / meteo; SECURITY: a file given as args.path was read without the path permission check: target_paths now includes it, a network user's turn refuses it |
| geo_raster | x | x | x | x (8 ops) | - | GeoTIFF read by Pillow (no rasterio at run time); new PNGs only |
| geo_weather | x | x | x | - | - | place_name is only a label (never geocoded); mode enum; dates `format: date` |
| geo_earthquakes | x | x | x | - | - | order enum; bbox exactly 4 numbers; worldwide search stated |
| geo_place | x | x | x | - | - | country = ISO alpha-2; offline GeoNames vs Nominatim stated without machine-specific availability |
| geo_indicators | x | x | x | - | - | properties described |
| geo_web_map | x | x | x | - | - | the page loads Leaflet from unpkg.com, not only OSM tiles; data accepts a feature list |
| history_calendar | x | x | x | - | - | "computed exactly" -> CarlEgid's JDN arithmetic; all 9 convertdate calendars listed; date as text, number, list or {year, month, day, bc}; `to` as list or string |
| history_value | x | x | x | - | - | ISTAT tables are the user's workbooks in history.revaluation_dir |
| history_timeline | x | x | x | - | - | events typed (start / end as text, number or TimelineJS date) |
| history_map | x | x | x | x (4 ops) | - | year / lat / lon required per action; bbox exactly 4 numbers; readOnlyHint false (map writes a PNG) |
| genealogy | x | x | x | x (4 ops) | - | tree shape declared (events as {date, place} or a date string) |
| history_document_text | x | x | x | - | - | Kraken model chosen by the user; auto rule stated |
| history_sources | x | x | x | - | - | Europeana API key need stated |
| history_offline_wiki | x | x | x | - | - | action optional (run() defaults to search) |
| news_digest | x | x | x | - | - | readOnlyHint false (save writes files); comma-string lists accepted |
| news_compare | x | x | x | - | - | 30-minute digest reuse stated; listing when neither query nor story |
| news_article | x | x | x | - | - | "always give the link" (claim) removed; records reading history; readOnlyHint false |
| news_sources | x | x | x | x (8 ops) | - | action optional (default list); url required for add (name optional); destructiveHint (remove, reset) |
| news_personal | x | x | x | x (11 ops) | - | action optional (default show); destructiveHint (clear_history, unsave) |
| strikes_calendar | x | x | x | - | - | "national strikes always listed" -> included for every place; days clamp 1-366 stated; icalendar need stated |
| media_check | x | x | x | - | - | kind optional (run() treats a missing kind as message) |
| argus_analyze_text | x | x | x | - | - | new 2026-11-19 (Argus): text or file, depth full / fast / lexical; every quote checked verbatim; readOnlyHint false (the analysis is saved per user) |
| argus_analyze_audio | x | x | x | - | - | new 2026-11-19 (Argus): mp3 / wav / ogg / m4a / flac / video transcribed by CarlEgid's Whisper, prosody and emphasis notes; readOnlyHint false (saved) |
| argus_compare_sources | x | x | x | - | - | new 2026-11-19 (Argus): 2-6 sources, opposite mode (a steelman labelled hypothetical); readOnlyHint false (saved) |
| argus_extract_techniques | x | x | x | - | - | new 2026-11-19 (Argus): only the techniques with confidence and quotes, fast depth by default |
| argus_report | x | x | x | - | - | new 2026-11-19 (Argus): a saved or fresh analysis as markdown (IT / EN) or JSON |
| news_share | x | x | x | - | - | channel enum of the five adapters; 12,000-character cut stated |
| news_headlines | x | x | x | - | - | limit clamp 1-30 stated |
| translation_file | x | x | x | - | - | format enum (21 names); offset / limit described |
| translation_apply | x | x | x | - | - | translations typed (string, plural object or list); read-only formats stated |
| translation_memory | x | x | x | x (7 ops) | - | per-action required (pairs, segments, path); threshold 0-100 |
| translation_terms | x | x | x | x (6 ops) | - | existing terms updated (not only added) stated |
| translation_qa | x | x | x | x (4 ops) | - | checks enum (12 real check names); back_translations typed |
| translation_mt | x | x | x | x (2 ops) | - | engine availability not hard-coded |
| social_modules | x | x | x | - | - | module enum (7 modules) |
| social_read_data | x | x | x | - | - | formats listed; row / variable limits stated |
| social_describe_groups | x | x | x | - | - | defaults in schema (labels true, threshold 2); first-30-variables fallback stated |
| social_export | x | x | x | - | - | pyreadstat need for SPSS / Stata stated |
| social_corpus | x | x | x | x (5 ops) | - | per-action required; anonymise also masks e-mails and phone numbers |
| social_text_analysis | x | x | x | x (5 ops) | - | per-action required (variable, form) and per-action top defaults |
| social_reinert | x | x | x | - | - | defaults moved into the schema; "as IRaMuTeQ" (unverified) removed; R packages and sandbox stated |
| social_iramuteq_results | x | x | x | - | - | - |
| social_factor_analysis | x | x | x | - | - | method optional (run() defaults to mca); R path and written files stated |
| social_spss | x | x | x | x (3 ops) | - | steps typed (17 step keys incl. test_value / extraction / method); csv output format accepted |
| social_run_r | x | x | x | - | - | seed added only when the code sets none |
| social_stats_file | x | x | x | - | - | - |
| social_sentiment | x | x | x | x (3 ops) | - | the model annotates with retrieved labelled examples; lexicon only as the pre-LLM baseline; evaluate gives accuracy / macro F1 / kappa |
| social_coding_project | x | x | x | - | - | QualCoder folder and Taguette suffixes stated |
| social_elan | x | x | x | x (3 ops) | - | - |
| social_network | x | x | x | x (2 ops) | - | `to` required for convert |
| psych_case | x | x | x | x (4 ops) | - | outputs stated as new, NOT encrypted, numbered names, audited; sections typed as heading -> text |
| psych_criteria | x | x | x | x (2 ops) | - | "criteria from the professional's copy" removed (the DSM file is only checked to exist; criteria come from the call); criteria items and rule typed |
| psych_observe | x | x | x | - | - | sandboxed MediaPipe helper, FFmpeg, Praat when installed, temporary files removed |
| psych_reference | x | x | x | x (6 ops) | - | scale names normalised by the code (no enum) |
| psych_risk | x | x | x | - | - | over-inclusive phrase screen; flag stored only with a case |
| psych_scale | x | x | x | - | - | answers accept null (not answered); row minimum 0 (the code rejects negatives) |
| psych_session | x | x | x | x (8 ops) | - | what each action replaces / appends / moves to the trash stated; destructiveHint true (the only one of the seven) |
| teach_cards | x | x | x | x (8 ops) | - | FSRS-4.5 stated; genanki only for .apkg export, when installed |
| teach_course | x | x | x | x (8 ops) | - | create never overwrites a course (a free id is chosen); prerequisites / Bloom / reviews stated |
| teach_due | x | x | x | - | - | read-only, idempotent, offline |
| teach_learner | x | x | x | x (8 ops) | - | forget asks first and moves the profile to the teacher's trash folder |
| teach_memory | x | x | x | x (10 ops) | - | palace_create / palace_place replace what was there (destructiveHint) |
| teach_plan | x | x | x | x (5 ops) | - | block lengths are rules of thumb; criteria / topics items typed |
| teach_quiz | x | x | x | x (6 ops) | - | questions / answers shapes declared; KR-20 needs 2 attempts |
| teach_reading | x | x | x | x (3 ops) | - | Brysbaert 2019 reference rates stated |
| teach_sources | x | x | x | x (2 ops) | - | online services named; yt-dlp when installed; nothing downloaded or saved |

## Lint findings (tests/support/tool_description_baseline.json) for these tools

Before (f03cca5a): 327 findings on 56 of the 61 tools (news_share, social_iramuteq_results, social_modules,
social_run_r and teach_due had none, and were reviewed all the same).
After: 0 on all 61 tools; their entries are gone from the baseline.

Line-limit ratchet: tools.py shrank in every agent folder that was over the limit (geography 774 -> 741, history
603 -> 590 and off the list, psychology 805 -> 765, teacher 886 -> 767); the schemas live in each agent's new
tool_schemas.py.

## Incompatible changes (visible to MCP clients and models)

No argument was renamed or removed; no top-level argument became required. Became optional (run() defaults
them): social_factor_analysis `method`, news_sources / news_personal `action`, media_check `kind`,
history_offline_wiki `action`.

Refused now, before the tool runs (each of these failed inside run(), was silently ignored, or gave a wrong result):
- per-action required arguments of the new catalogues (e.g. translation_memory lookup without segments, genealogy
  chart without person, history_map at without lat / lon, psych_session decide without proposal);
- values outside a real closed set: translation `format` and qa `checks`, social_modules `module`, news_share
  `channel`, news_digest `save`, social_export `to` (already an enum), spss step `kind` / `test` / `rotation` /
  `extraction` / `method`, geo mgrs `precision_m`, meteo `quantity`, earthquakes `order`;
- teacher ranges the code rejects: teach_plan lesson minutes over 480, focus session over 600 and block over 90,
  minutes_per_day over 720 (0 still counts as unset; values under the minimum are refused by the tool as before);
  empty topics / criteria / lessons / questions lists; unknown teach_learner `fields` keys;
- shape errors: history_map / geo_earthquakes bbox not of 4 numbers, translation_memory threshold outside 0-100,
  psych_criteria criteria items and rule (a non-boolean impairment flag such as "no" used to count as true).

Values the code clamps (limits, days, samples, classes, permutations...) are NOT refused; the clamp is stated in the
property description.

geo_compute: a file given as `args.path` now goes through the path permission rules like the top-level `path`, and
is refused in a network user's turn (the access guard checks only top-level paths).
