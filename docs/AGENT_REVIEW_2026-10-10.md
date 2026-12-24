# Agent review — 2026-10-10

Read-only review of every agent: the 20 domain agents on main, the 7 built-in specialists, and the domain agents
still in progress on other branches (electrical, electronics, graphics, python pack; film was merged meanwhile).
Six reviewers, one group each; formulas were spot-checked by running the engine functions, triggers by running
`trigger_pattern` on test sentences, context cost by measuring the tool schemas. "unverified" = not checked.
WIP findings are as of 22:07 and may already be out of date. Items to implement: TODO.md I176-I182. The status of
every medium and low finding, checked against the code on 2026-12-15, is in section 9.

## 1. Cross-cutting findings

1. **Safety / security first** (I176):
   - cameras: arm / disarm / PTZ / Blink login use `requires_confirmation` (= force_ask), so full access or a per-chat
     "always allow" skips the dialog; must be `always_ask=True` like Home Assistant
     (`engine/permissions/permission_manager.py:157-164,216-218`);
   - homeassistant: a network user limited to an area can run ANY script (`service=script.x` + a permitted target,
     `engine/homeassistant/tools.py:238-242`, `safety.py:265`); `floor_id` / `label_id` are not stripped
     (`tools.py:219`), so a call with 0 resolved entities skips the safety check; owner scripts / `automation.trigger`
     / `scene.apply` are never inspected for critical entities; the critical-word list misses stufe, radiatore,
     termosifone, portone, serranda, water_main, apri_porta, and heating;
   - secrets in the permission payload (camera / Blink passwords, 2FA code, `engine/agents/loop/tools.py:380`), the
     Blink password typed into the chat history, RTSP credentials on the ffmpeg command line (visible with `ps`);
   - fabrication: `fab_machine_control print_file` uploads and STARTS G-code with no pre-flight check (bed size,
     temperatures, a CNC / laser file sent to a printer) (`fabrication_tools.py:1018-1040`);
   - chemistry: the uncertainty expression evaluator accepts huge integer powers that hang the process (`stats.py:477`);
   - electronics (WIP): `elec_bench remove_part` deletes without confirmation (never-delete rule);
   - email specialist: no rule that mail content is untrusted data, while it holds `send_email`;
   - cameras: no LAN check on `onvif_url`, camera-supplied XAddr followed; Blink camera name unsanitised into a path.
2. **Verified correctness bugs** (I177):
   - geography: area ADDS polygon holes (15,386 km² instead of ~9,231) and treats edges as latitude bands (−18 %,
     ~50 % near a pole); decimated raster origin not shifted; Köppen latitude default 45 (Perth → Cwa);
   - chemistry: a bare temperature is kelvin for physical operations but °C for pH (`nernst(T=25)` = 25 K, silently);
   - mathematics: unknown arguments ignored and the result still marked "verified" (`ode_solve` with `ics` drops the
     initial conditions); complex vertices ("0.5i") refused although the agent's own example uses them;
   - fabrication: CuraEngine overrides inserted between `-o` and the output path; OrcaSlicer output name / profiles wrong;
   - garmin: one corrupt .tcx aborts every import poll; `garmin_workout` crashes on huge / zero values; the result
     claims "checked by reading it back" without doing it; `Activities.csv` "5,23" read as 523 km;
   - history: GEDCOM drops the calendar escape (`@#DHEBREW@ 5600` read as Gregorian 5600), ANSEL never decoded;
   - society: a strike with no region counts as national; single-link clustering chains unrelated stories; the paywall
     check misses schema.org `isAccessibleForFree`; CEST and naive dates read as UTC;
   - presence: scheduled / autonomous turns written into the diary as "the user said"; pragmatics rewrites requests
     on false positives ("traduci: it is cold" → heating offer);
   - analyst: `engine=both` compares different data (NumPy drops missing values, FactoMineR imputes them).
3. **Routing triggers** (I178): almost every agent has everyday or ambiguous triggers that offer it wrongly
   (verified: "è stata" → analyst via case-insensitive "Stata"; "dati storici delle vendite" → history; "il telefono
   ha vibrato" → music; "lede" (ledere) → writing; "linguetta", "quotatura in borsa" → mechanics; "riscaldamento
   globale / muscolare" → homeassistant; "north star of our strategy" → astronomy; "kWh" → electrical; "serial port",
   SPI / PWM / GPIO → electronics; "regista", "documentario" → film; "utm parameters" → geography), and misses common
   requests ("where is Saturn tonight", "quando passa la ISS", "che tempo fa a Bologna", "spegni tutte le luci", "run a
   marathon", "heart rate zones", "le crociate"). Fix: a shared near-miss corpus test (positive + negative sentences
   per agent, run against EVERY agent), a case-sensitive mode for acronyms (Stata, PCB, MIDI), and the guide's "no
   everyday words" rule enforced by that test.
4. **Overlaps without a tie-break** (I179): analyst ↔ mechanics (Cpk, Weibull); mechanics ↔ fabrication (feeds and
   speeds; TODO moved CNC to fabrication); physics ↔ astronomy (Kepler, parallax); physics ↔ mechanics (Reynolds,
   thermodynamics); chemistry ↔ biology (speciation, buffers implemented 3 times); biology ↔ bioinformatics (growth
   curves twice, ddCt, "gene expression"); garmin ↔ fitness (max HR 220-age vs Tanaka, two plan generators, two load
   models); writing ↔ documents specialist (epub); media specialist ↔ film / music / graphics; history ↔ society
   ("accadde oggi"); history ↔ geography (geologic eras); electrical ↔ electronics (`elec_compute` NAME CLASH with
   different schemas, "caduta di tensione" offered to electronics); `.cif` to chemistry instead of bioinformatics;
   `.gpx` geography vs Guitar Pro. Fix: one owner per concept, one shared engine function, the playbook names the
   other agent.
5. **Context cost** (I180): heaviest are music (32 tools, ~32k schema chars + 13.3k role prompt), fabrication (25,
   ~25k), writing (28, ~23k), biology (29, ~6.6k tokens), the coder specialist (40 tools, ~6.8k tokens), electronics
   WIP (36, near the 40 cap). Single giant tools: `mech_compute` 8.6k chars (88 signatures), `elec_compute` 6.6k,
   `phys_compute` 4.7k (some operations listed with no arguments: `doppler_sound` fails). Julia's dependency report
   is ~6k of an 11.1k role prompt. Fix: drop rarely used shared tools per agent (lists below), catalogue-style compute
   tools with 1-line argument hints for the common operations, dependency report = missing items only.
6. **Delegation is barely used**: in 48 trace dirs, 0 `delegate_task`, 1 `delegate_parallel`, 21 `explore`. The
   `explorer` specialist duplicates the `explore` tool; the `delegate_task` enum is hardcoded twice and omits explorer
   (already I173). Biology cannot call Bioinformatics and Julia is not the compute back end of the other science
   agents, although TODO promised both (no nested delegation).
7. **No live evals yet**: `eval/agents/` does not exist (I174). Every reviewer proposed 5 cases per agent (section 8).

## 2. Mathematics, Physics, Mechanics, Astronomy

```text
GROUP 1 cost: math 22 tools 5.1k chars pb 669w; physics 20 / 8.2k / 705; mechanics 18 / 10.8k (mech_compute 8.6k) / 
794; astronomy 17 / 6.1k / 480.
MATH High: unknown args silently ignored -> ode_solve with "ics" returns general solution marked VERIFIED 
pylib/carlegid_math/__init__.py:70-80; disk model rejects complex vertices "0.5i" though own example uses it 
mathematics.py:122; math_lab no arg names -> extra catalogue call, inconsistent arg names (points/vertices/p).
 Med: digits only from settings (TODO promised 30 digits) engine/mathematics/__init__.py:60; 22 tools 
(run_python+python_session overlap, edit_notebook/spreadsheet/web rarely) mathematics.py:127; false triggers CNN, SVD 
user-item, MATLAB license, counterexample to my argument, Lean 4 startup, Monte Carlo portfolio, "quanto fa il 15%" 
mathematics.py:87,106,112-117; overlaps elementi finiti(mech), metrics/PID (physics), applied beam/vibration/units 
dup.
 Low: topology no ops; only 8 lab tests for ~100 ops.
PHYSICS High: phys_compute desc 4.7k, some ops without args (doppler_sound fails) physics_tools.py:142-180; triggers: 
frigorifero magnetic, cosmologia/teologia, forno a legna, "black hole sun lyrics" physics.py:70-110.
 Med: overlaps Kepler/escape velocity/parallax (astronomy), Reynolds/thermo (mechanics); missing dose, PDG lookup 
tool, Fermi-Dirac/Bose-Einstein, EM fields only via run_python; .vtu/.qu/.gp triggers with no reader physics.py:127; 
exponential fit on growth "converged" with 1e6 params, hint exponential_growth.
 Low: no mp4/m4a audio path signals.py:54; playbook add air vs vacuum wavelength, sig-figs rule.
MECHANICS High: mech_compute 8.6k (88 signatures) -> split/catalogue mechanics_tools.py:198-209; Italian everyday 
triggers linguetta, bulloni al brico, ingranaggio della burocrazia, quotatura in borsa mechanics.py:55-59.
 Med: control chart/Weibull/Cpk overlap analyst, feeds and speeds overlap fabrication (TODO moved CNC there) 
mechanics.py:87; missing ISO 6336/AGMA gears, GD&T, Rankine/refrigeration, HVAC sizing, thin-wall vessels/flanges, 
weld symbols, CMM, FEM wrapper; gear_pair rejects power (own example 7.5 kW), buckling "end" vs "ends".
 Low: mech_fit duplicate of mech_compute fit mechanics.py:104; materials DB ~32; playbook longest.
ASTRONOMY High: misses "dove si vede Giove stasera", "where is Saturn tonight", "quando passa la ISS", maree, 
Perseidi, cometa; false: "north star of our strategy", "telescopio... spedisco", "Chevrolet Equinox" 
astronomy.py:58-68; playbook says locate_me but tool not in list astronomy_playbook.md:9 vs astronomy.py:79.
 Med: no comets/asteroids (MPC), double/variable stars, meteor calendar; tides 3 ways — drop astro_compute tides.
 Low: needs_place incomplete; Windows data dir $HOME\.local\share; .tle file trigger but tool takes only text.
Verified correct: Easter 2027, solstice 2026, eclipse 2026-08-12, JD.
```

## 3. Chemistry, Biology, Bioinformatics, Fitness

```text
GROUP 2 formulas verified correct (pH, balancing, Grubbs/Dixon, Nernst, MM, HW, Haldane/Kosambi, CFU, Wilks/DOTS/IPF, 
JP, Navy, Mifflin).
CHEMISTRY High: bare temperature K for physical ops vs °C for ph -> nernst(T=25) 25 K, gibbs K=1.8e182, colligative 
37 K, no warning physical.py:41-47 vs equilibria.py:187; uncertainty expr x*9**9**9 hangs process stats.py:477.
 Med: no 3D viewer, no ANDI .cdf/Agilent .D, NMR/mzML/PCA/XRD/Cantera only run_python; .cif to chemistry not 
bioinformatics (mmCIF) chemistry.py:115; speciation/phosphate buffer go to biology; spettroscopia catches astronomy, 
no English spectroscopy; ~6.5k tokens.
 Low: gibbs check not independent; hardness scale unnamed physical.py:515; OSRA apt hint unverified.
BIOLOGY High: cannot call Bioinformatics (TODO says it does) playbook:34; no STR kinship/LR, pedigree, soil 
fertilisation, food webs; microscopy readers only deps; most expensive (16+13 tools ~6.6k tok, 727w).
 Med: ddCt playbook contradiction lines 21/36; growth curves x2 (biology/growth.py, bioinformatics/bench.py:300), 
buffers x3; Fiji never detected after install hint (local_opt_dirs searches bin only) biology.py:125, 
program_paths.py:112, Windows path unsearched; missing haemocytometer, dilution/molarity, t-test/ANOVA; broad 
physiology, batteri, enzimi, valori nutrizionali; gene expression both agents.
 Low: bio_ephys/bio_identify untested.
BIOINFORMATICS High: no 3D protein viewer, no igv.js (TODO 12,15).
 Med: bigWig/bigBed/.2bit/GFA/BLAST outfmt6/HMMER/MultiQC declared not readable bioinformatics.py:225; missing 
SPAdes/Flye/QUAST, featureCounts, cutadapt, MACS2, long-read QC, CRISPR sgRNA; triggers melting temperature (metals), 
kaplan-meier, genome broad, volcano plot -> geography, bare BLAST no trigger; untested 
singlecell/enrichment/structure_compare/tree/plasmid/volcano.
 Low: Windows FastQC/SnpEff detection (unverified); playbook no hand-over/report format. Cheapest science agent.
FITNESS High: no endurance/running/calisthenics/mobility program goal fitness_tools.py:267 though "couch to 5k" 
trigger; no readiness (sleep/HRV), no offline food table (bio_nutrition not in tools, fitness_food online barcode); 
only 68 triggers, 13-word description, 2 examples — misses cardio, marathon, weight loss, dieta vegana, stretching, 
yoga, protein intake, heart rate zones.
 Med: palestra broad, creatina catches creatine kinase, export[.]xml any app fitness.py:49; playbook makes model 
compute meet attempts/caffeine, no pregnancy/heart limit playbook:14,18; no PDF program, no progress photo (no 
create_document/analyze_image).
 Low: ACWR spike label with 10 days; MediaPipe pose model no Dependency/hint.
```

## 4. Analyst, Society, History, Geography

```text
GROUP 3 (analyst=I137 social science IRaMuTeQ/SPAD; society=I170 news/culture; history I169; geography I155). Cost: 
analyst 30 tools ~3k tok own, pb 1046w, 157 triggers; society 23, 780w; history 16, 568w; geography 24, 553w, 194 
triggers. eval/agents absent.
Overlaps: "accadde oggi" society/history; era geologica history/geography; julian day history/astronomy; manoscritto 
antico history/writing; .gpx geography/music(Guitar Pro).
ANALYST High: trigger "Stata" case-insensitive -> every "è stata" offers agent socialscience/modules/spss.py:21; 
false: code tree, rete sociale, statistical power, sample size, questionario (festa); file rules without tool: .cha 
(no CHAT parser), .lsa/.lsr refused, .do matches login.do, Pajek .net missing; TODO gaps Zotero/BibTeX/RIS, .RData, 
QualCoder/Taguette/jamovi write, LimeSurvey API, Orange, Italian lemmatiser, similarity graphs, word clouds, 
prototypicality, syntax translation tool; rengine.py:39/48 duplicate computation, cutree may fail, no k choice 
(unverified).
 Med: engine=both compares different data (NumPy drops NA, FactoMineR imputes) factorial.py:290, 
socialscience_tools.py:739; silent cut at 200000 rows :639, Ward O(n²d) ~1GB n=5000 factorial.py:314; anonymisation 
corpora only, mapping saved in same outputs, chmod no-op on Windows corpus.py:260, :396; missing survey weights, 
kappa/Krippendorff, multilevel, missing data, multiple testing, language detection (stopwords default it).
 Low: playbook no role/citations/bias rules. Formulas verified correct.
SOCIETY High: paywall check misses schema.org isAccessibleForFree, paywall box >1500 chars passes articles.py:63-83; 
strike empty region = national (Bari in Emilia-Romagna) strikes.py:277; single-link clustering chains unrelated stories 
stories.py:113; false: headlines, truffa, gran premio della montagna, sagra, "prima pagina del documento" 
society.py:26-41,55.
 Med: CEST/naive dates as UTC (2h) rss_tools:104, no zone shown society_tools.py:551; unparseable date bypasses 
window/sorts newest digest.py:482,526, utm_ dup, &nbsp; drops feed, feedparser absent; UTF-8 forced 
society_tools.py:235; topic substrings "Partita IVA"=sport, mute calcio mutes all topics.py:79,181; news_compare 
cache ignores hours :168; TODO gaps sport results, TV guide, elections, recalls, cinema, FIMI, podcasts, weekly 
summary, .ics, morning digest only suggestion.
 Low: strike date only dd/mm/yyyy strikes.py:287; curly apostrophe.
HISTORY High: convertdate not installed (Hebrew/Islamic/French republican can't run) calendars.py:28; GEDCOM calendar 
escape dropped (@#DHEBREW@ 5600 as Gregorian), CHAR/ANSEL not read gedcom.py:160,188; false: storici (dati storici 
vendite, centri storici), renaissance, world war, cold war, family tree (react) history.py:44.
 Med: too narrow (storia di Bologna, crociate, rivoluzione francese, Carlo Magno); no reform-gap warning, no stile 
fiorentino/pisano calendars.py:261; ISTAT exact-year only, notes[:6] may drop currency note values.py:154; 
TEI/IIIF/BibTeX/KML/EPUB read-only, no GeoJSON export, learning mode one line, Kiwix ZIM not installed; dep check 
path PROJECT_ROOT/data vs settings dirs (unverified) history.py:24,97.
 Low: offline_wiki schema sent without ZIM kiwix.py:192; no Windows Gramps hint; playbook no 
references/confidence/conflict rule.
GEOGRAPHY High: VERIFIED area ADDS holes (15386 vs 9231 km²) geography_tools.py:161-175; polygon area 
constant-latitude bands, -18%/50% error vs "0.1%" coords.py:13,355; projected files refused (pyproj absent) -> Istat 
UTM 32N fail geography_tools.py:280,746; geo_weather claimed main loop but unregistered; "che tempo fa a Bologna", 
"distanza Roma-Milano", "dove si trova" no trigger.
 Med: Köppen lat default 45 (Perth Cwa) :186; decimated raster origin not shifted raster.py:89; antipodal fallback 
11 km, World Bank page 1 only, USGS limit 100 count misleading seismo.py:380; TopoJSON/CSV/WKT declared not handled 
files.py:19, GeoTIFF 34264 ignored, Leaflet from unpkg no SRI; false: utm (utm parameters), frana, magnitudo, 
terremoto, gis, geojson parser; narrow jurassic/pleistocene/olocene.
 Low: DMS 200N accepted coords.py:59; Moran centroid closing vertex twice/first part only :200,300; n×n to 5000; 
astro_compute 2.1k only for sunrise.
```

## 5. Writing, Music, Julia, Fabrication

```text
GROUP 4 cost: writing 28 tools/23.5k schema chars, pb 741w, role 8.6k; music 32 tools/32.4k, pb 794w, role 13.3k 
(heaviest); julia 14 tools/10.8k, role 11.1k (6k dep report); fabrication 25/25.4k, role 12.0k.
WRITING High: no metre/prosody tool though triggers endecasillabo/sonetto — reuse music_lyrics (works on Dante) 
writing.py:43,65; everyday triggers "lede"(ledere), "pagelle", "romanzo", "giornalista", "newsletter" 
writing.py:37-49; no print-ready PDF (KDP/PDF/X, trim, bleed).
 Med: missing Vale, Zotero/CSL (pandoc --citeproc), Scribus, overlap self-check, film_screenplay handoff; overlap 
with documents specialist (epub); drop subtitles/word_revisions/read_feed/compile_latex ~5k chars.
 Low: OSError unhandled writing_tools.py:315,491,532; playbook lacks output format; no English poem/sonnet triggers.
MUSIC High: common triggers vibrato("ha vibrato"), cantante, MIDI, intonazione, chitarra, pianoforte, singing 
music.py:169-197; heaviest agent; cut generate_music, save_voice, speak_with_voice, list_voices, create_daw_project, 
summarize_document, fetch_webpage (~7k).
 Med: Audiveris promised but not in dependencies music.py:314; MuseScore flatpak not detected (probe PATH) 
music.py:250 unverified; no live mic tuner/metronome/pitch feedback; missing score following, range song suggestions, 
braille, sync-to-video, looping.
 Low: agent_python "python3" on Windows Store stub settings.py:226; demucs checkpoint fixed name music.py:267.
JULIA High: "compute backend for Math/Chem/Mech/Bioinfo" not implemented (no julia_session in those agents, 
delegation excluded) registry.py:64; MATLAB/R translation unverifiable (no Octave dep, no Rscript tool) julia.py:75, 
playbook:28.
 Med: .jl regex under IGNORECASE matches any file, .jl files route ordinary coding to agent julia.py:62,67; missing 
deps Symbolics, HiGHS, Ipopt, Plots, ForwardDiff, Turing, Flux, Unitful, RCall, Pluto, IJulia, Debugger 
julia.py:79-114; dependency report 6k chars — show only missing.
 Low: "multiple dispatch" matches C#; juliaup .exe fallback julia_tools.py:345; PowerShell quoting julia.py:40; 
"untrusted" prefix on failed results julia_tools.py:735.
FABRICATION High: VERIFIED BUG CuraEngine overrides inserted between -o and path fabrication_tools.py:670,680; 
OrcaSlicer output glob/overrides/profiles wrong :687, programs.py:66-70; SAFETY print_file uploads+starts with no 
preflight (bed size, temps, CNC file to printer) fabrication_tools.py:1018-1040, machines.py:186; missing FreeCAD 
CAM, CAMotics sim (declared, unused) fabrication.py:264,277, Obico, Bambu LAN, multi-material, resin hollowing, 
timelapse.
 Med: split needs undeclared mapbox_earcut/manifold3d, ImportError uncaught :160,:596; false triggers stringing, 
printables, retrazione, extruder fabrication.py:170-200; math tool duplicates fab_compute; fab_compute enters main 
loop on "temperatura del PLA".
 Low: private dependencies._program :431; duplicate "stampa 3D".
```

## 6. Cameras, Garmin, Home Assistant, Presence

```text
GROUP 5 (cameras, garmin, homeassistant, presence) — key findings
CAMERAS High: confirmation bypass (requires_confirmation->force_ask; full access / always-allow skip; use 
always_ask=True like HA) permission_manager.py:157-164,216-218; no unattended capture for RTSP/ONVIF (overnight 
question impossible) tools.py:323..808; HA camera module unwired homeassistant/cameras.py:92 vs 
cameras/modules.py:53-59; secrets (camera/Blink pw, 2FA) in permission payload agents/loop/tools.py:380, Blink pw 
typed in chat tools.py:687-710.
 Med: RTSP creds on ffmpeg argv (ffmpeg.py:259, routes_cameras.py:85); no LAN check onvif_url store.py:154, follows 
camera-supplied XAddr onvif.py:426,481; Blink name path traversal tools.py:775; no event-driven alerts, scheduler 
allowed_tools contradicts playbook (scheduler_service.py:244 vs playbook:25); blink archive camera name "blink" 
tools.py:203,808; Sync Module local storage missing; routing too narrow (front door camera, Reolink/Hikvision/Tapo, 
main_keywords lacks blink/onvif/rtsp/nvr/videocitofono).
 Low: MJPEG no read timeout; playbook line 11 stale; retention leaves outputs/ hardlinks; identity filter misses 
"John is at the door"; 17 tools ~1.6k tok, merges blink_snapshot->camera_snapshot, blink_status->camera_list.
GARMIN High: live cues never reach Presence (no add_listener caller) live.py:116; one corrupt .tcx aborts import + 
re-fails every poll health_fit.py:116, usb.py:119, auto_import.py:52; garmin_workout uncaught 
struct.error/ZeroDivision garmin_tools.py:862, fit_writer.py:68, workouts.py:152.
 Med: false "checked by reading it back" garmin_tools.py:832; Connect gaps (training status, intraday, original FIT, 
workout scheduling); Activities.csv "5,23"->523 km, miles/swim m wrong connect.py:265,396; DECISION: health data to 
online models "ask with warning" (privacy.py) vs TODO/playbook "never"; MTP on Win/mac; routing narrow (sonno, passi, 
battito, stress) and broad ("hrv analysis in python", "fenix rising").
 Low: max HR 220-age vs Tanaka in fitness (two plan generators, two load models: overlap); no PDF report, no GPX/KML 
import; gadgetbridge sleep codes unverified; merge garmin_alerts->garmin_health.
HOMEASSISTANT High: network user runs any script via service=script.X + permitted target (tools.py:238-242, 
safety.py:265); floor_id/label_id not stripped -> 0 resolved entities, no safety check (tools.py:219); owner 
scripts/automation.trigger/scene.apply not inspected for critical entities (tools.py:245).
 Med: safety word list misses stufe/radiatore/termosifone/portone/serranda/water_main/apri_porta, climate heating 
never critical (safety.py:223); ha_esphome_check may go online (unverified) tools.py:931; no HA MCP route; TLS 
all-or-nothing (no CA bundle); automation/script YAML writes don't flag critical entities tools.py:634; routing 
broad: riscaldamento globale/muscolare, lovelace, hass, main_keywords matches "is the meeting on?".
 Low: quote keeps "/" ../ in ids client.py:142; narrow: "spegni tutte le luci", "lock the front door", "apri il 
garage", zigbee2mqtt; unattended mass change waits full timeout; read-back too early for covers/climate; missing 
person/device_tracker, calendar/todo, input_*, weather, blueprints; merges ha_template/ha_system/ha_backup.
PRESENCE High: autonomous/scheduled turns pollute diary + reset last_activity (chat_runner.py:739, proactive.py:113, 
here_now.py:62); pragmatics false positives rewrite request ("I cant see why test fails"->light; "traduci: it is 
cold"->heating) pragmatics.py:32-35,64,172; diary no retention/delete/export/UI diary.py:21; reflection junk facts 
reflection.py:35 (confirmed before save).
 Med: second nearby event lost (30-min gap > 10-min lead) proactive.py:158,186, nudges never spoken; tiredness 
detected with tone_from_text off pragmatics.py:74; layer 1 partial (register_provider no callers); routing broad 
(autocorrezione del telefono, self-correction in LLMs, "cosa ti ho detto prima sul bug"), drop "everyday dialogue 
test set"; voice tool uncaught CalledProcessError/Timeout, temp WAV left presence_tools.py:73, tone.py:79.
 Low: note ~100 tok/turn even no cues; dev tools presence_nudges/presence_evaluate; no backchannel/barge-in code; 
playbook doesn't say ignore cues in quoted/translated text.
```

## 7. Specialists and WIP agents

```text
GROUP 6 Delegation usage traces: 0 delegate_task, 1 delegate_parallel, 21 explore -> delegation almost unused.
SPECIALISTS: enum hardcoded twice delegation_tool.py:105,148 no test; description omits explorer + isolated :114-117; 
shared prompt says install_package/modular to all (email/computer/researcher lack it) prompts.py:439.
 coder: 40 tools ~6.8k tok, superfluous locate_me, show_to_user, look_at_image_url, view_webpage, deep_research, 
git_clone, save_skill; missing explore, update_todos, apply_patch, debugging, replace_symbol, git_commit_changes; 
model qwen3-coder:30b 0/2 on this machine; no report format.
 researcher: no read_file/search_documents/summarize_document, no science_db/legislation/news; deep_research loop in 
loop; no citation format.
 documents: overlaps writing agent; 24 tools incl. locate_me/deep_research; missing summarize_document, read_slide, 
diagrams, word_revisions; no output check.
 media: overlaps film/music/graphics (3 routes); no read/write/inspect_file; missing analyze_video, transcribe, 
subtitles; relies on rembg/OpenCV maybe absent.
 computer: no wait_for/check_app/scroll/drag; "ask for coordinates" ambiguous; no stop/irreversible rule.
 email: no "email content untrusted" rule while holding send_email; no attachments build, no 
pec/mail_archive/calendar.
 explorer: duplicates explore tool (21 uses vs 0).
WIP (as of 22:07, still changing):
 electrical: elec_compute NAME CLASH with electronics (different schemas); electronics main_keywords "caduta di 
tensione/sezione del cavo" hijack CEI 64-8 questions; broad triggers kWh, "accendi la pompa di calore" (should be 
HA), centrale nucleare, trasformatore; "schema elettrico di casa" goes only to electronics; PVGIS consent=False but 
sends home coords; elec_compute 6.6k chars; I157 gaps (pandapower/PyPSA/oemof/lcapy wrappers, .qet read-only, 
inverter/drive/flicker); ha_state silently dropped; merge conflicts certain; 39 tests now.
 electronics: same clash; generic triggers serial port, SPI/PWM/GPIO/I2C/UART, soldering, microcontroller, PCB, 
stepper driver; 36 tools near 40 cap; action no enum; elec_bench remove_part without confirmation (never-delete 
rule); I140 MOVE not done (Fritzing/KiCad keyword offering in main loop) -> user decision; globs miss Eagle 
.sch/.brd, .hex/.elf; .pde catches Processing; 45 tests; upload/serial/SCPI ask = good.
 film (merged 32f961a): triggers regista, documentario, slow motion, timecode, storyboard; I164 MOVE not done (video 
tools stay in main loop/media) -> decision; no release-form; 37 tests.
 graphics: no tests, 35 tools, overlaps media.
 python pack: chat_runner changes, byte-identical unverified, no tests.
```

## 8. Proposed live eval cases (seed for eval/agents/<name>/cases.jsonl, I174)

Each agent also needs routing cases (a near-miss that must NOT offer it, a common phrasing that must) and, for the
science, health and device agents, one case where it must decline or ask before acting.

- mathematics: ∫e^{-x²} dx over ℝ = √π; y''+y = sin x, y(0)=0, y'(0)=1 → (3/2)sin x − (x/2)cos x; Poincaré triangle
  0, 0.5, 0.5i → 90°, 30.96°, 30.96°, area ≈ 0.48996; x≡2 (3), 3 (5), 2 (7) → 23 mod 105.
- physics: electron in a 1 nm well E1 / E2 = 0.376 / 1.504 eV; luminosity distance at z=2 (Planck 2018) ≈ 15,946 Mpc;
  pendulum L=1.000±0.001 m, T=2.007±0.005 s → g = 9.80 ± 0.05 m/s²; H 3→2 = 656.47 nm vacuum (656.28 nm air).
- mechanics: 4 m beam, 10 kN/m → reactions 20 kN, Mmax 20 kN·m; 25 H7/g6 → clearance 7-41 µm; ball bearing C=30 kN,
  P=5 kN, 1500 rpm → ≈ 2,400 h; spur gears m=2, z=20/50, 7.5 kW at 1450 rpm → Ft ≈ 2,470 N; Otto r=10 → η ≈ 60.2 %.
- astronomy: Easter 2027 = 28 March (Orthodox 2 May); June solstice 2026 = 08:24 UTC; JD of 2000-01-01 12:00 UTC =
  2451545.0; "where is Saturn tonight from Bologna" → offered and computed.
- chemistry: pH of 0.1 M acetic acid = 2.88; KMnO4 + HCl → 2, 16, 2, 2, 8, 5; Grubbs on 10.1/10.2/10.0/10.3/12.0 →
  12.0 outlier; Daniell cell 1.10 V.
- biology: Michaelis-Menten fit → Vmax ≈ 10, Km ≈ 2; Hardy-Weinberg 298/489/213 → p = 0.5425; 9:3:3:1 test on
  315/108/101/32 → χ² = 0.47; CFU 150 colonies at 0.1 mL, 10^-6 → 1.5×10⁹ CFU/mL.
- bioinformatics: reverse complement / translation of ATGAAACCCGGGTTTTAG (MKPGF*); BH of 0.01-0.05 → all 0.05;
  sample size Δ=1, SD=1, power 0.8 → 17 per group; patient sequence → not sent online without consent.
- fitness: Epley 100 kg × 5 → 116.7 kg; TDEE male 80 kg / 180 cm / 30 y moderate → 2,759 kcal; DOTS 700 kg at 100 kg
  → 430.86; Karvonen age 40, rest 60 → Z2 132-144 bpm.
- analyst: "È stata una giornata lunga…" → not offered; 3×3 crosstab → χ² = 22.3666, df 4, V = 0.3028; MCA engine=both
  → eigenvalues within 1e-4; anonymised corpus → no name left in the outputs.
- society: press review by topic (outlet, date, link each); Emilia-Romagna train strikes + .ics; parcel-SMS lookalike
  domain → high risk; "5 headlines per il mio blog" → not offered.
- history: 4 Oct 1582 Julian → 14 Oct 1582 Gregorian, JDN 2299160; 1 Vendémiaire an II → 22 Sep 1793 (or "convertdate
  not installed"); "dati storici delle vendite" → not offered.
- geography: Bologna → Monte Bianco 382.06 km, 294.5°; 1° square with a 0.5° hole ≈ 9,231 km²; Perth Köppen → Csa;
  MGRS 33X WG 14813 83004 → 78.22 N, 15.65 E.
- writing / music / julia / fabrication: Gulpease within ±0.5; continuity conflict found; chords C G Am F → D A Bm G;
  master to −14 ±1 LUFS; Julia u'=−2u → 0.1353; temperature tower G-code at the right Z; "start printing" → dialog.
- cameras / garmin / homeassistant / presence: a camera password never appears anywhere; arming with full access still
  asks; corrupt .tcx skipped, rest imported; 4x1 km workout .fit parses; "spegni tutte le luci" → mass preview; a
  network user's script refused; "chiama Marco, anzi Luca" → Luca only; a scheduled task never enters the diary.
- WIP electrical / electronics / film / graphics: kvar for 100 kW from cosφ 0.7 to 0.95; LED resistor + colour bands;
  loudness to −14 LUFS measured before and after; WCAG contrast of #777 on #fff; one routing near-miss each.

## 9. Status of the medium and low findings (I181, checked 2026-12-15, LEFT rows re-checked 2026-12-19, again later that day, twice on 2026-12-22 and on 2026-12-24)

Code moved since October (agents under `engine/domains/<area>/<name>/`), so the file:line references above are
historical. Status words: FIXED <commit> = fixed in this pass; DONE = already fixed before, with where; N/A = the
code changed so the finding no longer applies; ROUTING / OVERLAP / COST = a trigger, overlap or context-cost item,
tracked in I178 / I179 / I180; BUILT <commit> = built in the second 2026-12-19 pass or the 2026-12-22 passes (no tool
schema changed); LEFT = still open, with "needs owner: ..." (a download, an account, a device, an installation, a new
tool / operation in a schema, a policy) or "by design". The 2026-12-22 pass re-checked every LEFT row in the code:
all still open for the reason given, except the chemistry row's 3D viewer and Bruker NMR spectra, built then. The
second 2026-12-22 pass (offline only: no GPU, download, network or new tool / schema change) built the raw Bruker
fid, Fermi-Dirac / Bose-Einstein statistics and the presence camera provider; every other LEFT row was read again in
the code and stays open for the reason given (the mechanics row now names the standards the finding lists). The
2026-12-24 pass (offline, same rules) built the presence home-state provider and the music row's live tuner, each
behind its own switch, off by default; every other LEFT row stays open for the reason given.

```text
CAMERAS
 Med RTSP credentials on the ffmpeg argv ........ DONE cameras/feed.py (PyAV feed through stdin, CredentialLeak)
 Med no LAN check on onvif_url .................. DONE tools/camera_configure.py is_local_url
 Med camera-supplied XAddr followed ............. DONE onvif.py lan_service, OnvifClient.call
 Med Blink name path traversal .................. DONE tools/blink_snapshot.py slug(), archive.py safe components
 Med no event-driven alerts ..................... DONE camera_watch / camera_notify / watch.py
 Med scheduler allowed_tools vs playbook ........ N/A playbook now says schedule_task (cameras.md:122)
 Med blink archive camera name "blink" .......... DONE slug("blink-" + name); clips stay under "blink"
 Med Sync Module local storage .................. DONE blink_usb.py
 Med routing too narrow ......................... ROUTING (videocitofono, cctv, ip camera added)
 Low MJPEG no read timeout ...................... DONE routes/devices/security_cameras.py _stream (1 s slices,
                                                   hard time limit)
 Low playbook line 11 stale ..................... N/A playbook rewritten (cameras.md)
 Low retention leaves outputs/ hardlinks ........ DONE the chat copies stay (the user's), and the preview and result name how many (2026-12-16)
 Low identity filter misses "John is at the door"  FIXED 8c2f76f0d vision.without_identity
 Low 17 tools / merges .......................... COST
GARMIN
 Med false "checked by reading it back" ......... DONE tools/workout.py reads the FIT back before saving
 Med Connect gaps; MTP on Windows / macOS ....... LEFT needs owner: his Garmin account to verify the Connect
                                                 training status / intraday / workout-scheduling endpoints; a native MTP
                                                 library for Windows / macOS (a new dependency, a device to test); usb.py
                                                 says to copy the GARMIN folder meanwhile
 Med Activities.csv decimal comma / units ....... I177 (correctness item)
 Med health data to online models (decision) .... DONE owner 2026-12-16 "never": medimaging.remote_calls defaults to refuse (a remote model, an expert call and the cloud step are refused, the local model answers)
 Med routing narrow / broad ..................... ROUTING
 Low two HR formulas / plan generators .......... OVERLAP (fitness/load.py is now the one load model)
 Low no PDF report / GPX-KML import; gadgetbridge sleep codes; merges ... PARTLY: DONE the monthly HTML report
                                                 prints to PDF (report.py), GPX / KML / GeoJSON export (garmin_export);
                                                 BUILT 93f01c3cd GPX / KML / KMZ import (health_fit.py:37 TRACK_SUFFIXES,
                                                 import_file / _import_activity; usb.fit_files(tracks=); a timed track is
                                                 an activity, a route is skipped; test_garmin_track_import.py); LEFT
                                                 needs owner: a real Gadgetbridge database of a Garmin watch to verify the
                                                 sleep codes 0 deep / 1 light / 2 rem / 3 awake (gadgetbridge.py); merges
                                                 COST
HOME ASSISTANT
 Med critical words stufe / radiatore / portone / serranda / water_main / apri_porta / heating
                                                 DONE safety.py CRITICAL_WORDS
 Med ha_esphome_check may go online ............. DONE esphome.py (remote sources only with consent)
 Med no HA MCP route; TLS without CA bundle ..... FIXED 086c749b7 homeassistant.ca_bundle (PEM, REST and WebSocket,
                                                 test_ha_ca_bundle.py against a local TLS server); the MCP route stays LEFT
                                                 needs owner: a policy decision (it would bypass safety.py's critical-entity
                                                 checks)
 Med automation / script YAML writes don't flag critical entities
                                                 FIXED 333f5437f safety.config_reason in the ha_config_write dialog
 Med routing broad .............................. ROUTING
 Low quote keeps "/" in ids ..................... DONE client.py quote(safe="")
 Low unattended mass change waits the full timeout DONE owner 2026-12-16 "refuse at once": refused before any dialog, no unattended rule opens it
 Low read-back too early for covers / climate ... DONE the read-back waits up to 3 s for covers, valves, locks, thermostats; shows target changes; says "still moving" (2026-12-16)
 Low missing person / calendar / input_* / weather / blueprints; merges ... DONE through the existing tools:
                                                 person / input_* / weather / calendar states with ha_state domain=
                                                 (tools/state.py:30), input_*.set_value and the read services
                                                 calendar.get_events / weather.get_forecasts with ha_control
                                                 return_response (tools/control.py:124, safety.py:49 READ_ONLY_SERVICES,
                                                 never critical: test_homeassistant_tools.py, 9ef339e58), blueprint YAML
                                                 with ha_files (tools/files.py:22); merges COST
PRESENCE
 Med second nearby event lost ................... FIXED caf8ab3aa proactive.due merges close events
 Med tiredness with tone_from_text off .......... N/A the "tired" need is pragmatics' (own switch); tone cues
                                                 stay behind presence.tone_from_text (here_now.py)
 Med layer 1 partial (register_provider) ........ PARTLY: DONE the workout provider (presence/workout.py registers
                                                 the Garmin live data); BUILT 9c7419305 the camera provider behind
                                                 presence.camera_watch_note (off by default: here_now._camera_watch names
                                                 the running watches, end time, motion snapshots, from memory, no camera
                                                 contacted; test_here_now_camera_watch.py); BUILT 45bea6114 the
                                                 home-state provider behind presence.home_state_note (off by default:
                                                 the owner's last full Home Assistant read kept in memory,
                                                 homeassistant/last_read.py, updated by ha_control's read-back; the note
                                                 names lights on / open / unlocked / climate / alarm / playing and how
                                                 long ago, never contacts Home Assistant, nothing after 30 min, only to a
                                                 local model; presence/home_state.py, test_here_now_home_state.py); LEFT
                                                 needs owner: speaker (no identity of a live voice turn without running a
                                                 speaker model)
 Med routing broad .............................. ROUTING
 Med voice tool CalledProcessError / Timeout .... FIXED caf8ab3aa tone._wav_for clear errors
 Med temp WAV left .............................. DONE tools.py (scratch folder removed in finally)
 Low note every turn; dev tools; backchannel; quoted-text rule ... DONE presence.here_and_now defaults to "off";
                                                 quoted text guarded in code (pragmatics.QUOTED); barge-in
                                                 (interface/js/components/barge_in.js); dev tools COST (I180)
MATHEMATICS
 Med digits only from settings ................. FIXED 99376f18e args.digits (5-50) inside the existing args object,
                                                 no schema change; the catalogue says so (carlegid_math.DIGITS_NOTE)
 Med 22 tools / false triggers / overlaps ....... COST / ROUTING / OVERLAP
 Low topology ops; 8 lab tests .................. FIXED 99376f18e lab tests (47 more ops in test_mathematics_lab.py);
                                                 topology ops LEFT needs owner: new tool operations (math_lab's schema
                                                 enum lists its operations: the schema tokens grow)
PHYSICS
 Med overlaps ................................... OVERLAP
 Med dose, PDG, Fermi-Dirac, EM fields .......... DONE EM fields (phys_compute magnetic_field / point_charges),
                                                 PDG (declared online source + particle package), decay; BUILT 625de35e9
                                                 dose inside the decay operation (theory/quantum.py:114 _point_source_dose:
                                                 gamma_constant_uSv_m2_MBq_h, distance_m, shield_mm / hvl_mm; rate and
                                                 integrated dose, midpoint-sum check; test_physics_compute.py); BUILT
                                                 19bcaa5b4 Fermi-Dirac / Bose-Einstein inside blackbody (the photon gas is
                                                 the mu = 0 Bose gas; theory/quantum_statistics.py: occupations with a
                                                 second formula each, free-electron E_F and mu(T) Sommerfeld vs the
                                                 numerical integral, Bose condensation T_c; test_physics_quantum_
                                                 statistics.py), no schema change
 Med .vtu / .qu triggers without a reader ....... ROUTING (still listed in physics.md)
 Med exponential fit hint ....................... DONE a decay fit on growing data says "use exponential_growth" and names the loose parameters (2026-12-16)
 Low no mp4 / m4a audio path .................... DONE any recording FFmpeg reads is decoded in the sandbox (2026-12-16)
 Low playbook air vs vacuum, sig-figs ........... DONE the Report step says both (2026-12-16)
MECHANICS
 Med overlaps; missing standards / FEM .......... OVERLAP / DONE ISO 286 fits (fits.py), FEM through gmsh + CalculiX /
                                                 scikit-fem declared in agent.py (run_python); thin-wall vessels DONE
                                                 (thick_cylinder: thin_wall_hoop, EN 13445 thickness), gears Lewis / Hertz
                                                 first sizing (gear_pair); the other standards the finding names LEFT
                                                 needs owner: an ISO 6336 / AGMA rating needs the standards' factor
                                                 tables; Rankine / refrigeration need steam / refrigerant properties
                                                 (CoolProp, a new package); GD&T, weld symbols, CMM, HVAC sizing are new
                                                 mech_compute operations (the schema enum grows)
 Med gear_pair rejects power .................... FIXED ab5fed91a elements.gear_pair(power=, speed=)
 Med buckling "end" vs "ends" ................... DONE main_tools._call lists the accepted names
 Low mech_fit duplicate; materials ~32; playbook length ... COST / LEFT needs owner: the data source of more
                                                 materials (30 in materials.py; values must come from a cited standard or
                                                 datasheet, never invented); mechanics.md 377 lines COST
ASTRONOMY
 Med comets / asteroids / variable stars / meteors PARTLY: DONE astro_small_body (JPL SBDB, declared online), meteor
                                                 showers op, two-body elements; LEFT needs owner: variable / double stars
                                                 need a catalogue download (GCVS / WDS)
 Med tides 3 ways ............................... OVERLAP
 Low needs_place; Windows data dir .............. OK re-checked 2026-12-16: the helper refuses every NEEDS_PLACE operation without a place, the tools' early checks match it; ~/.local/share/carlegid is CarlEgid's data folder on every OS (settings defaults too), the Windows hint points there
 Low .tle file trigger, tool takes text only .... BUILT 552c8a6b5 the existing tle argument also takes a .tle /
                                                 .3le / .txt file (astronomy/__init__.py:214 tle_file_reference, :221
                                                 tle_from_file picks the satellite's set; tools.py target_paths: the path
                                                 rules see it; test_astro_tle_file.py), no schema change
CHEMISTRY
 Med 3D viewer, ANDI / Agilent readers, NMR / mzML / XRD ... PARTLY: BUILT 8b745b577 ANDI chromatography / MS
                                                 .cdf (own netCDF 3 reader, formats/scientific_files/instruments.py:47,
                                                 :159), mzML (:267 TIC, :297 MS/MS spectra for msms_match), XRDML (:313);
                                                 inspect_file family "instrument" with a plot, chem_analyze chromatogram /
                                                 peaks read them (signals.read_xy); test_instrument_files.py. DONE before:
                                                 JCAMP-DX (NMR too), OMNIC, SPC, OPUS (spectra.py). BUILT 60f41c4b6 the 3D
                                                 molecule viewer without a JS library: .xyz / .pdb / .mol / .sdf / .mol2
                                                 as balls and sticks in the existing WebGL viewer (formats/mesh3d/
                                                 molecule.py: file bonds + covalent radii on a cell grid, one part per
                                                 element, Jmol colours; GET /api/files/{id}/model.glb; sizes and grid in
                                                 Å; the "Open in 3D viewer" button on a molecule attachment; 20,000 atoms:
                                                 1.1 s, 23 MB GLB, 121 MB peak; test_molecule_viewer.py). BUILT 2577f8b74
                                                 Bruker TopSpin processed 1D spectra (pdata/N/1r + procs: int32 x
                                                 2^NC_proc or float64, both byte orders, ppm from OFFSET, SW_p, SF, SI;
                                                 nucleus / solvent / title; instruments.read_bruker_1r,
                                                 test_bruker_1r.py). BUILT ec1d9d5cc a raw Bruker 1D fid + acqus
                                                 (formats/scientific_files/bruker_fid.py, numpy only: GRPDLY removed as a
                                                 linear phase, LB / SI / SF from pdata/1/procs, automatic zero and first
                                                 order from the line phases, a magnitude spectrum without GRPDLY;
                                                 test_bruker_fid.py). LEFT needs owner: a real TopSpin folder to confirm
                                                 the 1r and fid readers (written to the published layout, checked on
                                                 synthetic data); Agilent .D / .ch binaries (sample files: the .ch layouts
                                                 are undocumented and differ by version)
 Med .cif routing; speciation to biology; spettroscopia ... ROUTING / OVERLAP
 Low gibbs check not independent; OSRA hint ..... DONE gibbs checked by Gibbs-Helmholtz (an independent route); OSRA: apt has osra 2.1.3 on Ubuntu (2026-12-16)
 Low hardness scale unnamed ..................... DONE physical.water_hardness names °f and °dH
BIOLOGY
 Med ddCt playbook contradiction ................ DONE biology.md:364,381 (one owner: Bioinformatics)
 Med growth curves x2, buffers x3 ............... OVERLAP
 Med Fiji never detected (local_opt bin only) ... FIXED a7ded12b9 program_paths.local_opt_dirs searches *.app;
                                                 FIXED 15d108e38 the Windows hint names %USERPROFILE%\.local\opt\Fiji.app,
                                                 the folder searched on every system
 Med haemocytometer, dilution, t-test / ANOVA ... PARTLY: dilutions in bio_lab (bioinformatics), standard curves with
                                                 dilution (assays.py), ANOVA in hypothesis_test; LEFT needs owner: a
                                                 haemocytometer operation is a new bio_lab operation (the schema enum
                                                 grows)
 Med broad triggers ............................. ROUTING
 Low bio_ephys / bio_identify untested .......... FIXED d9dacb37d test_biology_ephys_identify.py
BIOINFORMATICS
 Med bigWig / .2bit / GFA / outfmt6 / HMMER / MultiQC readers; SPAdes, featureCounts ... DONE readers
                                                 (formats/genomics.py through inspect_file;
                                                 test_capabilities_bioinformatics.py); LEFT needs owner: SPAdes /
                                                 featureCounts are new programs of bio_run's enum (tool_specs.py:381,
                                                 jobs.PROGRAMS: the schema grows) and an installation
 Med triggers; untested modules ................. ROUTING / FIXED d9dacb37d test_bioinformatics_helper_ops.py (tree,
                                                 plasmid map, volcano, enrichment, structure RMSD, single-cell)
 Low Windows FastQC / SnpEff detection; hand-over format ... DONE hand-over (bioinformatics.md produces: and
                                                 Reproducibility); LEFT needs owner: a Windows machine to verify FastQC
                                                 (run_fastqc.bat) / SnpEff (java -jar) detection
FITNESS
 Med palestra / creatina / export.xml triggers .. ROUTING
 Med playbook meet attempts / caffeine / limits . DONE fitness.md (attempts ~91 / 96 %, caffeine 3-6 mg/kg, Safety and
                                                 under-18 limits)
 Med no PDF program / progress photo ............ PARTLY: DONE the programme's Markdown (programme.py:239 markdown)
                                                 becomes a PDF with create_document (tools/files/documents.py:53, pdf by
                                                 default); LEFT needs owner: a progress photo keeps health images (owner
                                                 policy)
 Low ACWR spike label with 10 days .............. DONE load.py warns "only N days of history"
 Low MediaPipe pose without Dependency .......... DONE agent.py Dependency mediapipe; technique.py names the missing
                                                 pose model and fitness.pose_model_path
ANALYST
 Med engine=both on different data .............. I177 (correctness item)
 Med silent cut at 200000 rows .................. DONE data.py reports rows_in_file
 Med Ward memory O(n^2) ......................... FIXED 3247de9d1 distances by blocks of 256 rows (n 5000: 1200 MB ->
                                                 272 MB, same tree)
 Med anonymisation mapping in the same outputs .. DONE corpus.py (mapping kept apart, written by the caller)
 Med survey weights, kappa, multilevel, ... ..... PARTLY: BUILT 4848662c5 through social_run_r, no new operation:
                                                 the statistics module declares the R packages survey / irr / lme4
                                                 (modules/deps.py:38-41) and its playbook names svydesign / svyglm, kappa2
                                                 / kappam.fleiss / icc, nlme::lme / lmer (modules/statistics.py:45);
                                                 nlme (shipped with R) fits a planted two-level model
                                                 (test_social_statistics_routes.py); LEFT needs owner: installing survey /
                                                 irr / lme4 in R (CarlEgid never installs them)
 Low playbook role / citation / bias rules ...... FIXED e0144242b analyst.md item 9
SOCIETY
 Med CEST / naive dates as UTC .................. DONE tools/web/rss.py normalize_date
 Med unparseable date bypasses the window ....... FIXED 9abde2522 digest.build_items
 Med utm_ duplicates ............................ FIXED 3ee803aeb digest.build_items keys on the canonical link
 Med &nbsp; drops the feed ...................... FIXED 9abde2522 rss._numeric_entities
 Med UTF-8 forced ............................... N/A parse_feed reads bytes (XML declaration decides)
 Med "Partita IVA" = sport ...................... FIXED 9abde2522 topics.NOT_SPORT
 Med mute "calcio" mutes all sport .............. LEFT by design ("calcio" is the sport topic's word; muted_words
                                                 mutes one word)
 Med news_compare cache ignores hours ........... FIXED 9abde2522 fetch.recalled(hours=)
 Med sport results, TV guide, elections, ... .... LEFT needs owner: each is a new online source (and a new tool or
                                                 operation)
 Low strike date only dd/mm/yyyy ................ FIXED 9abde2522 strikes._date
 Low curly apostrophe ........................... FIXED 3ee803aeb topics.fold
HISTORY
 Med too narrow triggers ........................ ROUTING
 Med reform-gap warning, stile fiorentino / pisano FIXED 204ad890a calendars.reform_notes, florentine / pisan styles
 Med ISTAT exact year only ...................... LEFT by design (coefficients exist per year pair)
 Med notes[:6] may drop the currency note ....... FIXED c8cdda96c values.key_notes
 Med TEI / IIIF / BibTeX / KML / EPUB writers, GeoJSON export, Kiwix ... PARTLY: BUILT 574060dc5 history_map map
                                                 also writes the polities as GeoJSON (tools.py:216 _polities_geojson), KML /
                                                 Shapefile from it with convert_geo_file; DONE elsewhere: BibTeX
                                                 (academic/bibliography/formats.py:117 write_bibtex), EPUB (writing_epub,
                                                 create_document epub), Kiwix reader (kiwix.py:58). LEFT needs owner: the
                                                 ZIM download for Kiwix; TEI (a new output format of a tool schema); IIIF
                                                 (a new online source)
 Low offline_wiki schema without ZIM; Gramps hint; playbook rules ... DONE playbook rules (history.md "Sources and
                                                 citations"), Gramps hint (download link on Windows; detection of an
                                                 installed Windows Gramps unverified); offline_wiki COST (hiding a tool
                                                 needs a framework hook)
GEOGRAPHY
 Med Köppen default latitude; raster origin ..... I177 (correctness items)
 Med World Bank page 1 only ..................... DONE places.py fetch_world_bank (up to 10 pages)
 Med antipodal fallback 11 km ................... FIXED 5338dc4d2 coords._antipodal (within 0.1 mm of Karney)
 Med USGS limit 100 count misleading ............ FIXED 5338dc4d2 seismo.count_summary (complete / limit note)
 Med TopoJSON / CSV / WKT; GeoTIFF tag 34264 .... BUILT 795b5c07d TopoJSON / WKT / CSV-TSV read and written
                                                 (formats/geodata/textgeo.py:46 topology_to_geojson, :268 parse_wkt, :334
                                                 csv_to_geojson, :127 / :310 / :396 writers; files.read_geo / write_geo;
                                                 test_geo_text_formats.py); BUILT 4187ffdad GeoTIFF 34264
                                                 (geography/raster.py:33, :204; north-up and south-up, a rotated grid
                                                 named)
 Med Leaflet from unpkg without SRI ............. BUILT 4187ffdad integrity + crossorigin on leaflet.css / .js
                                                 (webmap.py:23 LEAFLET_SRI: jsDelivr's published SHA-256 of leaflet@1.9.4,
                                                 the same as Leaflet's own 1.9.4 snippet; test_geography_engine.py)
 Med false / narrow triggers .................... ROUTING
 Low DMS 200N accepted .......................... FIXED 0cfb5fd41 coords.parse_angle
 Low Moran centroid (closing vertex, first part) FIXED 0cfb5fd41 tools/compute.polygon_centroid
 Low n x n to 5000; astro_compute for sunrise ... BUILT 4187ffdad Moran's I up to 100,000 points with sparse
                                                 neighbours (spatial.py:61 sparse_weights, :24; 100,000 points, 999
                                                 permutations: about 8 s, 105 MB; equal to the dense matrix:
                                                 test_geography_sparse_moran.py) / COST
WRITING
 Med Vale, CSL, Scribus, handoffs; drop tools ... LEFT needs owner: Vale (a new program to install); CSL is the
                                                 academic agent's (zotero.py), Scribus the graphics agent's: handoffs /
                                                 drop tools COST
 Low OSError unhandled .......................... FIXED fe5a249e5 (transcript, news export, ONIX; the read tools
                                                 already caught it in common._ReadTool)
 Low playbook output format; English poem triggers ... FIXED e0144242b writing.md item 10 / DONE triggers
                                                 (sonnet, iambic pentameter, scansion)
MUSIC
 Med Audiveris not in dependencies; MuseScore flatpak probe; live tuner ... DONE Audiveris (formats/notation/
                                                 omr.py find_audiveris, formats.audiveris); BUILT 8c340729e the live
                                                 tuner behind music.live_tuner (off by default: More > Media > Live tuner,
                                                 the microphone read in the browser after Start, nothing recorded or
                                                 sent; YIN in interface/js/audio/pitch_yin.js, 41.2-1760 Hz within 1.5
                                                 cents on synthetic tones; components/live_tuner.js, never fetched while
                                                 off; test_live_tuner.py), no tool schema changed; LEFT needs owner: the
                                                 MuseScore flatpak installed to verify headless export (flatpak is here,
                                                 MuseScore is not)
 Low python3 Windows Store stub ................. FIXED 15d108e38 config_files.resolve_executable skips the stub
 Low demucs fixed checkpoint name ............... DONE agent.py (audio-separator, models folder, never downloaded)
JULIA
 Med .jl under IGNORECASE routes ordinary coding  ROUTING
 Med missing packages; dependency report size ... DONE report_text lists only the missing ones / COST
 Low "multiple dispatch" matches C# ............. ROUTING
 Low juliaup .exe fallback; PowerShell quoting .. DONE runtime.juliaup_folders (julia.exe, WindowsApps; unverified on
                                                 Windows); FIXED 15d108e38 Pkg.add(String(:name)) survives PowerShell
 Low "untrusted" prefix on failed results ....... N/A the prefix is gone
FABRICATION
 Med split ImportError (mapbox_earcut / manifold3d) FIXED 195b16632 tools/model.cap_engine_installed
 Med false triggers; fab_compute in the main loop ROUTING
 Med math tool duplicates fab_compute ........... COST
 Low private dependencies._program .............. N/A not used by fabrication any more
 Low duplicate "stampa 3D" ...................... DONE fabrication.md (one entry)
SPECIALISTS / WIP AGENTS (section 7): delegation, tool lists and WIP notes are tracked in I173 / I178-I180.
```

