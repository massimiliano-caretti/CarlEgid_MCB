# Tool review: arts-everyday

Phase 3 of the tool-definition migration (docs/TOOL_MODEL.md "Writing descriptions and schemas"): every Tool under
engine/domains/arts and engine/domains/everyday (137 tools). Every description, operation summary and property
text was checked against run() and the code it calls. Every tool now declares `annotations`; no tool got an
`output_schema` (none fills `ToolResult.structured`). Model-facing definitions moved into sibling modules where a
file was at its line limit (`tool_schemas.py`, `schemas*.py`, `compute_specs.py`).

Description-lint findings of these tools (tests/support/tool_description_baseline.json): **773 before, 0 after**.

| Tool | Domain | Changed | Lint findings | Notable corrections |
|---|---|---|---|---|
| agri_compute | agriculture | description, schema, annotations, catalogue (operation: 35) | 2 -> 0 | free-form `args` without catalogue (known bug): 35 hand-written OperationSpecs (no _operations() map, so not ComputeCatalogue); removed claim "each result names its source" |
| agri_garden | agriculture | description, schema, annotations, catalogue (action: 2) | 8 -> 0 | removed "always"; bed / row / event item shapes |
| agri_identify | agriculture | description, schema, annotations | 3 -> 0 | top_k clamped 1-20 (described); kind enum removed (any other = species); ONNX classifier when installed |
| agri_parcels | agriculture | description, schema, annotations | 1 -> 0 | GPX closing tolerance, projected files refused, authalic-sphere areas stated |
| agri_plantnet | agriculture | description, schema, annotations | 4 -> 0 | `organ` enum (code raised on others); "other" was missing |
| agri_records | agriculture | description, schema, annotations, catalogue (action: 5) | 12 -> 0 | flat catalogue; `entry` columns declared; copper_budget requires area_ha (failed without) |
| agri_sentinel | agriculture | description, schema, annotations | 7 -> 0 | code fix: `max_cloud: 0` was turned into 20; bbox / dates / top typed |
| agri_station | agriculture | description, schema, annotations | 7 -> 0 | `units` columns enum kept: weather._convert returns an unknown unit unconverted (a wrong result) |
| agri_weather | agriculture | description, schema, annotations, catalogue (mode: 9) | 22 -> 0 | flat catalogue on `mode`; past_days / days / years clamped by the code (described, not refused); online geocoding and ERA5 grid stated |
| blink_arm | cameras | description, schema, annotations | 4 -> 0 | "ALWAYS confirmed" reworded; `target` no longer required (default system) |
| blink_clips | cameras | description, schema, annotations | 2 -> 0 | corrected: `limit` is blinkpy's page limit, not a clip count |
| blink_login | cameras | description, schema, annotations, catalogue (action: 3) | 4 -> 0 | catalogue login/verify/logout; `action` no longer required (default login); "always confirmed" reworded |
| blink_snapshot | cameras | description, schema, annotations | 1 -> 0 | descriptions and property texts completed |
| blink_status | cameras | description, schema, annotations | 0 -> 0 | descriptions and property texts completed |
| camera_analyze | cameras | description, schema, annotations | 4 -> 0 | "nothing leaves the computer" replaced by what the code does (cloud models refused); 12-item cap |
| camera_archive_cleanup | cameras | description, schema, annotations | 2 -> 0 | `apply` default false = dry run; moves to CarlEgid's trash; destructive hint (conservative) |
| camera_clip | cameras | description, schema, annotations | 3 -> 0 | `seconds` no longer required (default 10) |
| camera_configure | cameras | description, schema, annotations, catalogue (action: 2) | 8 -> 0 | removed "Always confirmed" (no always_confirm); `action` no longer required (default add); catalogue add/remove |
| camera_discover | cameras | description, schema, annotations | 0 -> 0 | descriptions and property texts completed |
| camera_events | cameras | description, schema, annotations | 3 -> 0 | limit 0 = 30, below 1 counts as 1 (described) |
| camera_export | cameras | description, schema, annotations, catalogue (format: 5) | 7 -> 0 | catalogue on `format`; `format` no longer required (default csv); item_id required for gif/jpeg/mp4 (failed without) |
| camera_list | cameras | description, schema, annotations | 0 -> 0 | descriptions and property texts completed |
| camera_live | cameras | description, schema, annotations | 1 -> 0 | descriptions and property texts completed |
| camera_motion | cameras | description, schema, annotations | 3 -> 0 | methods described; seconds clamped 1-30 (described) |
| camera_notify | cameras | description, schema, annotations | 3 -> 0 | `text` minLength 1 (empty text fails) |
| camera_ptz | cameras | description, schema, annotations | 6 -> 0 | defaults and clamping described |
| camera_read_events | cameras | description, schema, annotations | 1 -> 0 | descriptions and property texts completed |
| camera_snapshot | cameras | description, schema, annotations | 2 -> 0 | corrected "(JPEG)": PNG too |
| camera_watch | cameras | description, schema, annotations, catalogue (action: 3) | 5 -> 0 | catalogue start/status/stop; only start asks every time |
| cooking_convert | cooking | description, schema, annotations, catalogue (kind: 3) | 15 -> 0 | catalogue on `kind`; `ingredients` items string or object (widened); densities are typical table values |
| cooking_export | cooking | description, schema, annotations, catalogue (kind: 3) | 12 -> 0 | catalogue recipe / meal_plan / shopping_list; days max 31 (raises), 0 = 7 |
| cooking_food_safety | cooking | description, schema, annotations, catalogue (kind: 4) | 8 -> 0 | removed "from official charts": built-in tables transcribed from USDA FSIS / NCHFP / ISS; no processing times |
| cooking_pantry | cooking | description, schema, annotations, catalogue (action: 8) | 10 -> 0 | catalogue; items[] shape; pantry.prev.csv backup and Open Food Facts use stated |
| cooking_recipe_page | cooking | description, schema, annotations | 1 -> 0 | download with online permission, 4 MB; recipe-scrapers when installed |
| cooking_recipes | cooking | description, schema, annotations | 9 -> 0 | limit / allergens described |
| film_media | film | description, schema, annotations, catalogue (action: 7) | 11 -> 0 | `path` no longer required (beats works with `music` alone); `others` required by sync; engine-specific thresholds and the 30-min decode cap stated |
| film_paperwork | film | description, schema, annotations, catalogue (action: 9) | 23 -> 0 | item shapes of shots / info / lines / takes / frames declared; per-action required (calls failed without them); storyboard columns / rows clamped by the code (described, not refused) |
| film_process | film | description, schema, annotations, catalogue (action: 14) | 41 -> 0 | units, defaults, bounds of the grade and slow-motion arguments; enums added on `kind`, `preset`, `position`, `denoise` (the code rejected other values) |
| film_screenplay | film | description, schema, annotations, catalogue (action: 5) | 1 -> 0 | `scene` required by the scene action (failed without); 55-lines-per-page estimate stated; `action` default outline |
| film_timecode | film | description, schema, annotations, catalogue (action: 5) | 6 -> 0 | removed false "computed exactly" (rational frame arithmetic, rounded to the nearest frame); `fps`, `action` no longer required (code defaults 25 / convert); `values` minItems 1 |
| film_timeline | film | description, schema, annotations, catalogue (action: 5) | 18 -> 0 | clip / take shapes; defaults declared (formats, start, threshold, rolls, engine); xmeml write-only, AAF / melt when installed |
| fitness_calc | fitness | description, schema, annotations, catalogue (kind: 9) | 31 -> 0 | catalogue on `kind` (9); 31 properties described; loads / sessions typed; `formula` documented as ignored (both Epley and Brzycki reported) |
| fitness_endurance | fitness | description, schema, annotations, catalogue (action: 2) | 8 -> 0 | `action` no longer required (default plan); days 3-6, weeks 5-30 |
| fitness_exercises | fitness | description, schema, annotations | 6 -> 0 | descriptions and property texts completed |
| fitness_food | fitness | description, schema, annotations | 2 -> 0 | corrected: the Open Food Facts lookup asks no OK (barcode only, shown to the user) |
| fitness_log | fitness | description, schema, annotations, catalogue (action: 6) | 13 -> 0 | catalogue; set rows typed; target_reps clamped (described) |
| fitness_programme | fitness | description, schema, annotations | 8 -> 0 | `goal`, `level`, `days` no longer required (code defaults); code fixes: hour=0 became 18, missing openpyxl raised |
| fitness_read_export | fitness | description, schema, annotations | 10 -> 0 | target_reps clamped (described); target_rpe 0 or 6.5-10 (other values raised uncaught before); read-only hint false (PNG) |
| fitness_readiness | fitness | description, schema, annotations | 4 -> 0 | rows typed (number or text) |
| fitness_technique | fitness | description, schema, annotations | 4 -> 0 | "bar path" stated as the wrist-drift proxy the code measures |
| football_data | football | new (2026-11-08): description, schema, annotations, catalogue (action: 3) | 0 | the archive status, the online update of football-data.co.uk (declared), the next fixtures with their prices |
| football_pools | football | new (2026-11-08): description, schema, annotations | 0 | Totocalcio rules since 2022; reads the coupon of the week when `fixed` is omitted; 1X2 odds typed per event |
| football_slip | football | new (2026-11-08): description, schema, annotations | 0 | probability / value modes; prices typed per market; never a stake; the report is also a file in the chat |
| football_study | football | new (2026-11-08): description, annotations | 0 | the long re-measurement (fit / choose / judge seasons); writes learned.json |
| food_nutrition | cooking | description, schema, annotations | 7 -> 0 | `items` was untyped: string or object |
| garmin_alerts | garmin | description, schema, annotations | 1 -> 0 | the checks really run are listed |
| garmin_connect_sync | garmin | description, schema, annotations | 4 -> 0 | days clamped to >= 1 (described); same-day rows replaced |
| garmin_correlate | garmin | description, schema, annotations | 4 -> 0 | corrected: training_minutes used only when named as b |
| garmin_daily | garmin | description, schema, annotations | 0 -> 0 | descriptions and property texts completed |
| garmin_export | garmin | description, schema, annotations, catalogue (kind: 5) | 5 -> 0 | catalogue on `kind`; route requires activity; `metrics` list or comma string |
| garmin_health | garmin | description, schema, annotations, catalogue (view: 4) | 5 -> 0 | `view` no longer required (default dashboard); read-only hint false (PNG) |
| garmin_import | garmin | description, schema, annotations, catalogue (source: 5) | 1 -> 0 | catalogue on `source`; path required except usb |
| garmin_live | garmin | description, schema, annotations, catalogue (action: 4) | 4 -> 0 | `action` no longer required (default status); open-world (BLE / ANT) |
| garmin_send_workout | garmin | description, schema, annotations | 2 -> 0 | removed "Always" |
| garmin_training | garmin | description, schema, annotations, catalogue (view: 6) | 4 -> 0 | `view` no longer required (default activities) |
| garmin_workout | garmin | description, schema, annotations, catalogue (action: 2) | 8 -> 0 | `action` no longer required (default create); `spec` fully typed; weeks / sessions_per_week clamped (described) |
| graphics_animate | graphics | description, schema, annotations | 11 -> 0 | `preset` enum (was free string; 13 values); width/height 16-3840; `loop` affects CSS only |
| graphics_background | graphics | description, schema, annotations, catalogue (action: 2) | 5 -> 0 | catalogue remove / ecommerce; rembg when installed (model never downloaded); clamps described |
| graphics_batch | graphics | description, schema, annotations | 3 -> 0 | 500-row limit and output folder stated |
| graphics_brand_kit | graphics | description, schema, annotations | 6 -> 0 | colours[] / fonts[] item shapes; each colour item requires `colour` (the palette step failed without) |
| graphics_check | graphics | description, schema, annotations | 9 -> 0 | description lists what is really checked (PDF colours not extracted); bleed default conditional, stated in words |
| graphics_colour | graphics | description, schema, annotations, catalogue (action: 7) | 4 -> 0 | removed false "computed exactly"; `action` no longer required (default describe); per-action catalogue |
| graphics_cutfile | graphics | description, schema, annotations | 4 -> 0 | text and <use> clones not cut, octagonal offset approximation stated |
| graphics_export | graphics | description, schema, annotations, catalogue (program: 5) | 9 -> 0 | `format` enum (was free string); catalogue on `program` with each program's formats |
| graphics_icons | graphics | description, schema, annotations | 3 -> 0 | `kinds` no longer required (default [favicon]) |
| graphics_mockup | graphics | description, schema, annotations | 4 -> 0 | `corners` exactly 4 pairs of numbers; the tool does not detect the corners |
| graphics_print | graphics | description, schema, annotations, catalogue (action: 2) | 13 -> 0 | catalogue print_ready / separations; print_ready requires width_mm/height_mm; ppi max 2400 (raises), count clamped |
| graphics_qr | graphics | description, schema, annotations | 7 -> 0 | segno requirement; conditional error-level default in words |
| graphics_resize | graphics | description, schema, annotations | 7 -> 0 | focus / margin_percent clamps described |
| graphics_simulate | graphics | description, schema, annotations | 1 -> 0 | removed false claim "one picture per deficiency and a sheet": it writes one contact sheet |
| graphics_sizes | graphics | description, schema, annotations, catalogue (action: 5) | 9 -> 0 | removed "Exact sizes" (platform recommendations as checked in 2026); `action` no longer required (default format); catalogue |
| graphics_vector | graphics | description, schema, annotations, catalogue (action: 3) | 7 -> 0 | `mapping` was shapeless: values declared as colours; per-action `mode` enums; precision/threshold minimum 1 |
| ha_backup | homeassistant | description, schema, annotations | 4 -> 0 | removed "always confirmed" wording; restore semantics stated; destructive |
| ha_config | homeassistant | description, schema, annotations | 2 -> 0 | `kind` default automation; backups = CarlEgid's own pre-write copies |
| ha_config_write | homeassistant | description, schema, annotations | 3 -> 0 | unattended refusal and replace-by-id stated; destructive |
| ha_control | homeassistant | description, schema, annotations | 3 -> 0 | removed "always ask" wording, the real confirmation rules stated; `data` free-form object, target fields ignored |
| ha_dashboard | homeassistant | description, schema, annotations | 2 -> 0 | CarlEgid read_only but it writes the draft file: read-only hint false |
| ha_esphome_check | homeassistant | description, schema, annotations | 1 -> 0 | program when installed; network closed unless the user allows remote sources |
| ha_files | homeassistant | description, schema, annotations | 1 -> 0 | masking, never-read files and size limit stated; offline |
| ha_history | homeassistant | description, schema, annotations | 9 -> 0 | CarlEgid read_only but it writes PNG / CSV: read-only hint false; defaults declared |
| ha_overview | homeassistant | description, schema, annotations | 0 -> 0 | descriptions and property texts completed |
| ha_state | homeassistant | description, schema, annotations | 1 -> 0 | descriptions and property texts completed |
| ha_system | homeassistant | description, schema, annotations | 1 -> 0 | descriptions and property texts completed |
| ha_template | homeassistant | description, schema, annotations | 1 -> 0 | "exact values" claim removed |
| ha_troubleshoot | homeassistant | description, schema, annotations | 1 -> 0 | descriptions and property texts completed |
| health_calendar | health | description, schema, annotations | 5 -> 0 | `sex` enum removed (the code maps several words, any other = both listed); horizon_years 0 = 5 |
| health_import | health | description, schema, annotations | 2 -> 0 | descriptions and property texts completed |
| health_labs | health | description, schema, annotations, catalogue (action: 3) | 3 -> 0 | catalogue (read needs path); results[] rows; OCR values to be checked |
| health_medicines | health | description, schema, annotations, catalogue (action: 6) | 9 -> 0 | interactions only from the user's CSV, none shipped |
| health_red_flags | health | description, schema, annotations | 1 -> 0 | `readings` declared; corrected: three outcomes, not two; pattern rules can miss a case |
| health_trends | health | description, schema, annotations | 2 -> 0 | PNG chart and slope conditions stated |
| health_units | health | description, schema, annotations | 3 -> 0 | descriptions and property texts completed |
| health_visit | health | description, schema, annotations | 2 -> 0 | months 0 = 12, negatives refused (wrong period) |
| music_analyse | music | description, schema, annotations | 3 -> 0 | results described as numpy signal-processing estimates; ffmpeg needs and the analysis cap stated |
| music_audio | music | description, schema, annotations, catalogue (action: 6) | 14 -> 0 | removed "always"; platform list completed (soundcloud, atsc_a85); `options` typed with the code's bounds; catalogue; process requires `options` (failed without) |
| music_create | music | description, schema, annotations, catalogue (action: 8; sonify added 2026-10-16) | 25 -> 0 | catalogue; `kind` enum gains the accepted alias dictation; `patterns` items enum; `lines[]` shape; WAV only when midi.render_wav is on (corrected); lrc requires `lines` (crashed with IndexError before) |
| music_identify | music | description, schema, annotations | 4 -> 0 | online lookup needs the user's OK, their AcoustID key and music.acoustid_lookup; 300-file folder scan; open-world |
| music_intonation | music | description, schema, annotations | 4 -> 0 | description now says it writes a PNG chart (read-only hint false); `part` string or integer |
| music_lyrics | music | description, schema, annotations, catalogue (action: 3) | 5 -> 0 | `action` no longer required (default analyse); compare requires `translation` |
| music_pitch | music | description, schema, annotations | 1 -> 0 | max_notes default 80, clamped 1-400 (described); not for chords / mixes |
| music_profile | music | description, schema, annotations, catalogue (action: 2) | 5 -> 0 | `action` no longer required (default get); set requires `voice_range`; destructive (set replaces the profile) |
| music_theory | music | description, schema, annotations, catalogue (action: 11) | 15 -> 0 | catalogue of 11 actions with per-action required; fretboard `instrument` enum of the code's tunings |
| music_voice | music | description, schema, annotations | 2 -> 0 | `action` default range; Praat through parselmouth when installed |
| presence_consolidate | presence | description, schema, annotations | 1 -> 0 | `day` default yesterday; proposals deduplicated |
| presence_diary | presence | description, schema, annotations | 2 -> 0 | `action` default recall, `day` default today |
| presence_diary_export | presence | description, schema, annotations | 2 -> 0 | `format` default md; new file only |
| presence_evaluate | presence | description, schema, annotations | 1 -> 0 | descriptions and property texts completed |
| presence_here_now | presence | description, schema, annotations | 1 -> 0 | descriptions and property texts completed |
| presence_nudges | presence | description, schema, annotations | 0 -> 0 | descriptions and property texts completed |
| presence_understand | presence | description, schema, annotations | 0 -> 0 | rule-based cues can be missed or wrong |
| presence_voice_tone | presence | description, schema, annotations | 0 -> 0 | opt-in setting and parselmouth when installed stated |
| travel_documents | travel | description, schema, annotations, catalogue (action: 3) | 19 -> 0 | catalogue; `rule` enum (code rejected others); luggage enum removed (any word accepted); passport requires expiry + entry, packing requires days (failed without) |
| travel_prices | travel | description, schema, annotations, catalogue (action: 2) | 3 -> 0 | catalogue; offer item shape; compare requires offers (failed without) |
| travel_read | travel | description, schema, annotations | 1 -> 0 | barcode decoders when installed; size limit |
| travel_transit | travel | description, schema, annotations, catalogue (action: 3) | 10 -> 0 | catalogue; count semantics (departures never fewer than 10); journey requires origin + destination |
| travel_trip | travel | description, schema, annotations, catalogue (action: 8) | 12 -> 0 | catalogue; segment item shape (kinds list incl. restaurant / taxi / booking, the old text missed them) |
| travel_watch | travel | description, schema, annotations, catalogue (action: 4) | 7 -> 0 | catalogue; add requires url, record requires id + price (failed without) |
| writing_continuity | writing | description, schema, annotations | 1 -> 0 | `day_first` default; heuristic extraction stated |
| writing_convert | writing | description, schema, annotations | 2 -> 0 | target list corrected (added jats/xml, dbk) |
| writing_epub | writing | description, schema, annotations | 10 -> 0 | removed "always"; ISBN-13 / urn:uuid stated |
| writing_headlines | writing | description, schema, annotations | 3 -> 0 | `variants` minItems 1 (run failed without) |
| writing_manuscript | writing | description, schema, annotations | 0 -> 0 | 24,000-character cut and Scrivener Draft folder stated |
| writing_metre | writing | description, schema, annotations | 1 -> 0 | corrected: `path` is read as plain UTF-8 text (it claimed .docx / .scriv) |
| writing_news_export | writing | description, schema, annotations | 10 -> 0 | `format` no longer required (code default nitf) |
| writing_onix | writing | description, schema, annotations | 13 -> 0 | contributors are [name, role] pairs (a bare string is coerced; before it was silently dropped); dates, price, currency, countries defaults |
| writing_print | writing | description, schema, annotations, catalogue (action: 3) | 7 -> 0 | flat catalogue check / build / cover; `paper` enum gains "color" (accepted by the code) |
| writing_proofread | writing | description, schema, annotations | 3 -> 0 | removed "always"; `checks` accepts a list or a "style, spelling" string (the code splits it) |
| writing_readability | writing | description, schema, annotations | 3 -> 0 | removed false "computed exactly" (Pyphen or vowel-rule syllables; unstable under 100 words); keyword-only main-loop tool: description 170 -> 704 chars |
| writing_stats | writing | description, schema, annotations | 2 -> 0 | deadline `format: date`; reading_wpm falls back to the setting |
| writing_transcript | writing | description, schema, annotations | 8 -> 0 | `rename` values typed; defaults declared |
| writing_wordpress | writing | description, schema, annotations | 4 -> 0 | removed "ALWAYS"; every call asks; each call creates a new post |

## Bounds and enums (follow-up)

Rule: a value run() clamps, replaces with its default or ignores is not refused by the schema (the clamp / fallback is stated in the property description); a bound or enum stays only where the code rejects the value or would produce a wrong result. Per folder:

- travel: removed rain_days min 0 (<=0 ignored) and the luggage enum (code accepts carry-on/hand, any other word = checked). Kept: days min 1 (raises), segment min 1 (raises), months min 0 (negative custom rule = wrong answer), min_transfer_min min 0 (negative transfer = impossible connections).
- cameras: removed events.limit min 1 (0->30, max(1,..)), blink_clips.limit min 1 (0->10, max(1,..)), export.second min 0 (seek max(.,0)); clip.seconds exclusiveMin 0 -> min 0 (0->10, negative refused by run). Kept notify.text minLength 1 (failure). Enums kept where an unknown value silently switches behaviour (snapshot/clip format, motion method, blink_arm target, configure action, events kind, export format, login action, watch action).
- writing: removed/loosened stats reading_wpm (0->setting, max(1,.)), target_words min 1->0 (0 skips), manuscript chapter 1->0 (0 = outline), headlines limit 1->0 (0 = setting), onix contributors minItems/maxItems (empty skipped, extras ignored), onix pages 1->0, print pages min 1 at top/build (0->200, <24 counts as 24). Kept: headlines variants minItems 1 (raises), onix price min 0 and pages >= 0 (negative written as is = wrong), negative target/chapter/limit (raise or wrong), print cover pages min 1 (non-positive spine).
- agriculture: removed agri_weather past_days/days/years ranges (clamped), stage_lengths minItems 4 (empty = FAO table), identify/plantnet top_k, sentinel top, sentinel bbox minItems 4 (empty = point), kc_curve table_row min, rotation gap_years min (0 = setting), fertiliser uptake minItems (empty = table), garden scale exclusiveMin -> min 0 (0 = 100), identify kind enum (any other = species). Kept: date 1-366, stage_lengths maxItems / items >= 0, uptake maxItems 3, counts 8 items >= 0, phi_days >= 0, sown/germinated, garden sizes > 0, records area_ha > 0 (all raise); agri_station units enums kept: weather._convert returns the value unconverted for any unknown unit (wrong result, e.g. "°F" read as °C); other enums raise.
- music: removed audio repeat 1-50 (clamped), start/end min 0 (passed to ffmpeg), tempo min 0.25 (0 -> 1; code still refuses negatives); create count, bars, beats_per_bar, subdivision ranges (clamped / 0 -> default), bpm min 20 (0 -> 100); theory frets, pitch max_notes (clamped); identify threshold 0-1 (0 -> 0.85); intonation tolerance exclusiveMin -> min 0; create kind enum gains "dictation" (alias accepted by the code, was refused). Kept: lufs -40..-5, semitones +-24, tempo max 4, options.* bounds, bpm max 400, intervals 1-12 (raise); lines minItems 1 (IndexError); tolerance_cents >= 0 (wrong result). Enums kept where an unknown value silently runs another action / format (wrong result).
- cooking/health: relaxed export days min 1 -> 0 (0 -> 7), servings exclusiveMin -> min 0 (0 = unscaled / 2 per meal), recipes limit 1 -> 0, nutrition servings bound removed, pantry quantity > 0 -> >= 0, food_safety ph max 14 removed, calendar horizon_years 1 -> 0 (0 -> 5), visit months 1 -> 0 (0 -> 12), units molar_mass > 0 -> >= 0 (0 = analyte value); enums: convert scale widened (celsius, fahrenheit, gas mark accepted), calendar sex enum removed (any other = both listed), health_import action enum removed (unused). Kept: density/factor/servings ratio > 0, export days max 31 (raise), negatives where they give wrong results (negative quantities, stock increase, negative age/months/molar mass, ph < 0 can flip an unsafe verdict to SAFE), cup enum (unknown silently = US cup), export format enum (unknown silently = Cooklang).
- graphics: removed / relaxed colour.steps (clamped, 0 -> 4), animate width/height min 16 (0 -> 800), duration_s, fps, scale_percent (clamped), background paths minItems (empty does nothing), size min 100 (0 -> 2000), fill_percent (clamped), check sizes / ppi / distance / tolerance (0 -> default), cutfile width / tolerance, export dpi / fps / size (0 ignored), mockup opacity (clamped), print ppi min 50 (0 -> 300), count (clamped), qr logo_percent / print_width / scale, resize paths minItems, focus (clamped, [] -> centre), margin_percent (clamped), sizes ppi / legibility, vector precision / detail (clamped), threshold min, tolerance. Kept: colour arrays of 3, colours minItems where the code raises, animate width/height max 3840, background size max 10000, batch png_width >= 0, brand_kit colours / name, check bleed >= 0, cutfile offset >= 0, export frame >= 0, mockup corners, print bleed / ppi max / sizes > 0, qr content / border / logo max, resize sizes minItems, sizes > 0, vector threshold max 255. animate width 1-15 and print ppi 1-49 are left for the tool to refuse (0 means omitted).
- fitness/garmin: removed / relaxed fitness_calc body_fat (0 ignored), meals, hip_cm; exercises limit (0 -> 15); programme days/weeks and endurance days/weeks and read_export/log target_rpe as anyOf [0, valid range] (0 = default, other values raise); target_reps (clamped 1-12); technique metres_per_height and food grams >= 0 (0 ignored); readiness acwr; garmin_connect_sync days (max(1, .)); garmin_live minutes >= 0 (0 = setting); garmin_workout weeks / sessions_per_week (clamped), base_weekly_min. Kept: every bound where the calculator raises (heights, weights, reps, rpe, rir, resting_hr, skinfolds, points, distances, hour, weekdays, repeat, weight_kg) and where the result would be wrong (max_hr > 0, e1rm > 0, deload_every >= 0, negative live minutes).
- film: removed media beats_per_bar / every_beats min 1, time_s min 0 (clamped), paperwork day min 1, max_pages_per_day > 0, work_days[] 0-6 (dropped / fallback), storyboard columns / rows 1-4 (clamped), process time_s / reference_time_s / start_s min 0, duck_db > 0 (0 -> 12); loosened to allow 0 (= fallback): media threshold / max_offset_s, process contrast / speed, timeline width / height / threshold. Kept: grade ranges (raise), end_s / font_size >= 0 (silent wrong output), rolls >= 0 (cut into the line), timecode values minItems 1 (raise), negative thresholds (every frame a cut / every candidate accepted).
