"""File formats and language packs."""

from __future__ import annotations

from dataclasses import dataclass, field




@dataclass
class Model3DSettings:
    """
    3D files (engine/formats/mesh3d, the create_3d_model tool, inspect_file on STL / OBJ / 3MF / glTF / G-code / .blend...).
    Blender and slicers are optional: used only when installed (never installed by CarlEgid).
    """
    build_volume_mm: list[float] = field(default_factory=lambda: [220.0, 220.0, 250.0])   # printer bed x y and height
    min_feature_mm: float = 0.8              # parts thinner than this are flagged (about two nozzle widths)
    overhang_angle_deg: float = 45.0         # surfaces facing down more steeply need supports
    segments: int = 48                       # segments of the round shapes (cylinders, spheres...)
    preview_px: int = 640                    # width of the PNG previews (height 3/4 of it)
    blender: str = ""                        # path of the blender program; "" = found on the PATH
    blender_timeout_s: float = 180
    slicer: str = ""                         # path of a slicer (prusa-slicer, orca-slicer, slic3r, CuraEngine); "" = PATH
    slicer_config: str = ""                  # printer profile: PrusaSlicer/Orca .ini or .json, CuraEngine .def.json
    slicer_timeout_s: float = 300
    describe_attachments: bool = True        # an uploaded 3D file gets a one-line description (format, size, parts)
    open_viewer: bool = False                # create_3d_model / inspect_file open the interactive 3D viewer in the right panel
    # TODO_LIST OBJ-3: create_3d_model with a photo reconstructs one object with TripoSR (MIT) on the GPU, through the
    # likeness guard, always marked as invented geometry (engine/tools/media/photo_mesh.py); off: a clear refusal
    photo_to_3d: bool = False
    photo_python: str = ""                   # the media environment's python; "" = ~/miniforge3/envs/carlegid_media/bin/python
    photo_model_dir: str = ""                # TripoSR's folder (config.yaml, model.ckpt, dino-vitb16/); "" = <paths.models_dir>/TripoSR
    photo_resolution: int = 256              # marching-cubes grid of the surface (256: about 15 s and 2 GB of VRAM)
    photo_timeout_s: float = 600


@dataclass
class Scene3DSettings:
    """
    3D scenes and videos rendered by Blender from a short spec (engine/formats/scene3d, the create_3d_scene tool,
    docs/SCENE3D.md). Off by default: with enabled false the tool is not even registered. Blender is the one of
    model3d.blender (never installed by CarlEgid).
    """
    enabled: bool = False                    # the create_3d_scene tool (3D animations rendered with Blender, GPU)
    max_seconds: float = 60                  # longest video one call may render
    default_quality: str = "standard"        # preview (960x540) | standard (1280x720) | high (1920x1080)
    # auto (EEVEE on the GPU, Cycles on the GPU for glass and water or high quality, Cycles on the CPU when the GPU is
    # not usable) | eevee (always EEVEE on the GPU) | cycles (always Cycles on the CPU)
    render: str = "auto"
    assets_dir: str = "~/.local/share/carlegid/assets3d"   # read-only assets the kits may use (animations, models)
    timeout_s: float = 1800                  # longest Blender run (build + render) of one video
    threads: int = 0                         # CPU threads of a Cycles render (0 = all)
    keep_frames: bool = False                # keep the rendered PNG frames after the MP4 is made (resume / editing)
    # an object the library does not know is built by Blender code the chat's model writes, checked (size, origin,
    # front +X, budget, manifold) and fitted, its preview read by the vision model (TODO_LIST OBJ-1); off: a simple shape
    object_code: bool = False


@dataclass
class MidiSettings:
    """
    MIDI files (engine/formats/midi, the create_midi tool, inspect_file / summarize_document on .mid / .midi / .kar, the
    listening route GET /api/files/{id}/midi.wav). fluidsynth and SoundFonts are optional: used only when installed
    and configured (never installed by CarlEgid); otherwise the built-in numpy synthesizer renders the WAV.
    """
    soundfont: str = ""                      # path of a .sf2 / .sf3 SoundFont; "" = found in the usual SoundFont folders
    fluidsynth: str = ""                     # path of the fluidsynth program; "" = found on the PATH (used with soundfont)
    sample_rate: int = 22050                 # WAV renderings (mono, 16 bit)
    max_seconds: float = 600                 # longest score create_midi accepts, and longest WAV rendering
    max_notes: int = 20000                   # most notes in one create_midi score
    max_listed_notes: int = 300              # note-listing lines in a description (chords count as one line)
    max_file_mb: int = 16                    # larger .mid files are not read
    render_wav: bool = True                  # create_midi also writes a WAV to listen to
    render_timeout_s: float = 120            # fluidsynth time limit
    preview_px: int = 1000                   # width of the piano-roll PNG
    describe_attachments: bool = True        # an uploaded MIDI file gets a one-line description (tracks, tempo, length)
    # auto = fluidsynth + a SoundFont when both are found (midi.soundfont or the usual SoundFont folders), else the
    # built-in synthesizer; builtin = always the built-in synthesizer
    synth: str = "auto"


@dataclass
class FritzingSettings:
    """
    Fritzing sketches (engine/formats/fritzing, edit_fritzing / create_fritzing, inspect_file on .fzz / .fz / .fzp / .fzpz).
    Fritzing itself is optional: its parts library, when found, gives the pin names and buses of the core parts.
    """
    parts_dir: str = ""                      # Fritzing's parts folder (fritzing-parts); "" = the usual install folders
    auto_detect_parts: bool = True           # look for the parts library in the usual install folders
    describe_attachments: bool = True        # an uploaded Fritzing file gets a one-line description (parts, nets)
    diagram_px: int = 1000                   # width of the PNG connection diagram


@dataclass
class GeoSettings:
    """
    Geographic and sport files (engine/formats/geodata, create_geo_file / convert_geo_file, inspect_file / summarize_document on
    .geojson / .gpx / .kml / .kmz / .shp and the activities .fit / .tcx). Pure readers and writers: no GDAL, no FIT
    SDK, no map tiles downloaded.
    """
    max_file_mb: int = 128                   # larger geographic files are not read
    max_points: int = 5_000_000              # most coordinates read from one file (all features and tracks)
    max_listed: int = 40                     # features / tracks listed one by one in a description
    preview_px: int = 1000                   # width of the map preview PNG
    describe_attachments: bool = True        # an uploaded geographic file gets a one-line description


@dataclass
class NotationSettings:
    """
    Sheet music (engine/formats/notation, the create_score tool, inspect_file / summarize_document on .musicxml / .mxl /
    MusicXML .xml / .abc / .mscz / .mscx). An engraved PDF needs LilyPond or MuseScore: used only when installed
    (never installed by CarlEgid); without one, create_score says what to install.
    """
    engraver: str = "auto"                   # auto | lilypond | musescore | none (the program making the PDF)
    lilypond: str = ""                       # path of the lilypond program; "" = PATH and the usual install folders
    musescore: str = ""                      # path of mscore / MuseScore; "" = PATH and the usual install folders
    engrave_timeout_s: float = 180           # time limit of each engraving program run
    max_file_mb: int = 16                    # larger score files are not read
    max_notes: int = 200000                  # most notes read from one score file
    max_listed_measures: int = 16            # measures of the note listing in a description
    quantize: str = "auto"                   # grid of a MIDI file made notation: auto (16ths or 8th triplets), 1/16, 1/8...
    describe_attachments: bool = True        # an uploaded score file gets a one-line description (parts, key, length)
    lilypond_source: str = "musicxml2ly"     # LilyPond PDF from: musicxml2ly (the MusicXML) | carlegid (CarlEgid's own .ly)
    audiveris: str = ""                      # path of Audiveris (sheet-music recognition); "" = PATH and the usual folders
    omr_timeout_s: float = 600               # time limit of one Audiveris run (a scanned page or PDF)
    omr_max_file_mb: int = 100               # larger scans / PDFs are not given to Audiveris


@dataclass
class MusicFilesSettings:
    """
    Chord sheets, tablatures and DAW projects (engine/formats/musician_files: create_chord_sheet, convert_tablature,
    create_daw_project, inspect_file / summarize_document on .cho / .gp3-5 / .gpx / .gp / .tab / .rpp / .ardour /
    .aup3 / .mmp(z) / .h2song / .als). The songbook PDF uses LuaLaTeX when installed (a Pillow PDF otherwise).
    """
    describe_attachments: bool = True        # an uploaded chord sheet / tablature / DAW project gets a one-line description
    max_file_mb: int = 64                    # larger files are not read
    max_notes: int = 200000                  # most notes read from one tablature
    chord_instrument: str = "guitar"         # chord diagrams: guitar | ukulele | baritone ukulele | mandolin | banjo | bass
    songbook_engine: str = "auto"            # auto (LuaLaTeX, else Pillow) | lualatex | pillow
    body_font: str = ""                      # font of the songbook PDF ("" = DejaVu Serif)
    tab_staff: str = "both"                  # MusicXML of a fretted part: both (standard + TAB staves) | tab (TAB only)


@dataclass
class SqliteSettings:
    """
    SQLite databases (engine/formats/sqlite: query_sqlite, edit_sqlite, inspect_file / summarize_document on any file with
    the SQLite header). Reading is read-only and bounded; writes go to a copy unless the user names the database.
    """
    query_timeout_s: float = 30              # a read-only query / the description is interrupted after this
    count_timeout_s: float = 5               # row count of ONE table in a description ("count stopped" after it)
    write_timeout_s: float = 300             # the whole transaction of an edit_sqlite call
    max_rows: int = 200                      # rows a query returns to the model (the text says when there are more)
    max_export_rows: int = 100000            # rows a query writes to a CSV in the outputs folder (export_csv)
    sample_rows: int = 5                     # first rows shown per table in a description
    max_tables: int = 100                    # tables / views described in detail
    describe_attachments: bool = True        # an uploaded database gets a one-line description (tables, rows)


@dataclass
class PhotoSettings:
    """
    Photo formats the models and the browser cannot open (engine/formats/photos): PSD / PSB, camera RAW (embedded JPEG
    preview), OpenEXR, HEIF / HEIC / AVIF. inspect_file / summarize_document describe them, convert_photo converts
    them, and the image tools receive a converted preview. pillow-heif / rawpy are used only when installed.
    """
    vision_previews: bool = True             # a vision model gets a JPEG / PNG preview of these files (never the raw bytes)
    vision_max_px: int = 2048                # longest side of that preview
    preview_px: int = 1600                   # longest side of the chat preview and of inspect_file's preview PNG
    max_file_mb: int = 2048                  # larger photo files are not read (files are memory-mapped, not loaded)
    max_megapixels: int = 120                # larger images are not decoded (a PSD then shows its thumbnail)
    max_layers_listed: int = 300             # PSD layers listed in a description
    max_layers_exported: int = 200           # PSD layers convert_photo exports as PNG


@dataclass
class CadSettings:
    """
    CAD and electronics files (engine/formats/cad): KiCad schematics / boards / libraries / projects, Gerber + Excellon, DXF
    (inspect_file, summarize_document, edit_kicad, create_kicad_schematic, create_dxf; DWG detected only). KiCad
    itself is optional: its symbol libraries, when found, are a verifiable source of symbols for new schematics.
    """
    kicad_symbols_dir: str = ""              # KiCad's symbols folder; "" = KICAD*_SYMBOL_DIR or the usual install folders
    auto_detect_kicad: bool = True           # look for KiCad's symbol libraries in the usual install folders
    describe_attachments: bool = True        # an uploaded CAD file gets a one-line description (components, size...)
    preview_px: int = 1200                   # width of the PNG previews
    max_file_mb: int = 64                    # larger files are not read


@dataclass
class SubtitleSettings:
    """Subtitles written or edited by the `subtitles` tool (engine/formats/subtitles): the limits used to split and validate."""
    max_chars_per_line: int = 42             # common broadcast / streaming guideline (37-42)
    max_lines: int = 2
    max_cue_s: float = 7.0                   # longer cues are split
    min_cue_s: float = 0.8                   # shorter cues are flagged, and joined by the merge action
    max_chars_per_s: float = 21.0            # reading speed above which a cue is flagged
    merge_gap_ms: int = 500                  # merge joins cues at most this far apart


@dataclass
class VideoSettings:
    """
    analyze_video (engine/tools/media/understanding.py, video_watch.py; the owner, 2026-10-27: "analyse a video, its
    images AND its audio"). Off = the frames one every 20 s and the speech as one block, as before.
    """
    scene_frames: bool = False               # frames at the middle of the shots (ffmpeg scene cuts), not at fixed steps
    scene_threshold: float = 0.3             # ffmpeg scene score of a cut (measured: 38 of 38 cuts of a sketch, none false)
    scene_max_s: float = 7200                # longer videos keep the fixed steps (the cut search decodes every frame)
    timed_transcript: bool = False           # the speech with its times, woven with the frames into one timeline
    sound_events: bool = False               # music and sounds besides speech (CED-tiny, ONNX on the CPU) when the model is there
    sound_model_dir: str = ""                # folder of model.onnx + config.json; "" = <paths.models_dir>/ced-tiny
    sound_min_score: float = 0.25            # a sound is told from this probability on
    sound_max_s: float = 7200                # longest part of the audio listened to for sounds
    inspect_max_s: float = 20.0              # analyze_video range (a closer look): seconds decoded per look, longer refused
    inspect_max_calls: int = 7               # model calls per look: frames described + 1 transcription of the range


@dataclass
class SignaturesSettings:
    """Digital signatures, time-stamps, PEC and PCT envelopes (engine/formats/signatures: digital_signature, pec_mail, pct_check)."""
    max_file_mb: int = 512                   # larger signed files / PEC messages are not read
    trust_list_file: str = ""                # local EU trusted list (TS 119 612 XML), PEM bundle or folder; "" = none
    revocation_timeout_s: float = 15.0       # each OCSP / CRL request when the user asks for a revocation check
    pct_max_envelope_mb: float = 30.0        # PCT envelope size limit of the technical specifications (keep current)
    max_listed: int = 50                     # PEC sendings listed in one answer
    describe_attachments: bool = True        # an uploaded .p7m / .p7s / .tsd / .m7m / .tsr / PEC .eml gets one line


@dataclass
class PimSettings:
    """Mail archives, calendars and contacts files (engine/formats/pim: inspect_file, mail_archive, calendar_contacts)."""
    max_file_mb: int = 2048                  # larger mail archives are not read
    max_messages: int = 20000                # messages read from one archive (the rest is noted)
    max_listed: int = 50                     # threads / results / entries listed in one answer
    describe_attachments: bool = True        # an uploaded .mbox / .pst / .ics / .vcf gets a one-line description


@dataclass
class HealthSettings:
    """
    Health files (engine/formats/health: biosignals EDF / BDF / WFDB / HL7 aECG, HL7 v2 messages, FHIR resources): inspect_file,
    summarize_document, read_health_file. Patient identifiers are masked in what the model reads unless the user
    asks; a chat that read health data makes every expert call ask first with a health-data warning.
    """
    describe_attachments: bool = True        # an uploaded health file gets a one-line description (no identifiers)
    max_file_mb: int = 4096                  # larger files are not read (signals are memory-mapped, never loaded whole)
    plot_seconds: float = 10.0               # window of the plotted traces when none is asked
    plot_max_channels: int = 16              # channels drawn in one picture (the rest is noted)
    plot_px: int = 1600                      # width of the traces picture
    max_listed: int = 200                    # resources / segments / results listed in one answer
    # The Health agent (engine/domains/everyday/health/agent.py): the user's own record, encrypted at rest
    key_file: str = "~/.config/carlegid/health.key"   # AES key of the record (CARLEGID_HEALTH_KEY env var wins)
    medicines_file: str = ""                 # local CSV list of medicines (e.g. AIFA open data); "" = default path
    interactions_file: str = ""              # local CSV of interacting ingredient pairs (an open dataset the user
                                             # chose); "" = default path; none is shipped
    aifa_dir: str = ""                       # AIFA PA_confezioni.csv + atc.csv (ingredients per pack, ATC names);
                                             # "" = ~/.local/share/carlegid/health/aifa
    ddinter_dir: str = ""                    # DDInter 2.0 ddinter_downloads_code_<X>.csv (CC BY-NC-SA 4.0, personal
                                             # use); "" = ~/.local/share/carlegid/health/ddinter
    schedule_country: str = "IT"             # vaccination / screening table used when none is asked


@dataclass
class FiscalSettings:
    """Italian tax files (engine/formats/fiscal: inspect_file, fiscal_files): FatturaPA, LIPE, receipts, AdE supplies."""
    max_invoices: int = 2000                 # invoices read from one zip / folder (the rest is noted)
    max_full: int = 5                        # invoices shown in full in one answer (the others one line each)
    max_lines: int = 200                     # invoice lines listed per document
    describe_attachments: bool = True        # an uploaded invoice / AdE file gets a one-line description
    # A person's codice fiscale and every IBAN are masked in what the model is shown (the summary file keeps them)
    mask_personal_ids: bool = True


@dataclass
class DiagramsSettings:
    """
    Diagrams (engine/formats/diagrams, create_diagram, inspect_file on draw.io / Mermaid / PlantUML / Graphviz files).
    The real renderers (Graphviz dot, PlantUML, mermaid-cli) are optional and used only when installed.
    """
    describe_attachments: bool = True        # an uploaded diagram file gets a one-line description
    open_canvas: bool = True                 # create_diagram / inspect_file show the SVG in the right canvas panel
    renderer: str = "auto"                   # auto = a .dot / .puml / .mmd source drawn by its real program when installed; builtin = always CarlEgid's drawing
    layout_engine: str = "builtin"           # builtin | graphviz (dot's positions for CarlEgid's drawing, when dot is installed)
    edges: str = "orthogonal"                # orthogonal | straight (CarlEgid's layout)
    png_theme: str = "light"                 # light | dark (the SVG follows the theme by itself)
    png_max_px: int = 4000                   # longer side of the PNG preview
    dot: str = ""                            # path of Graphviz dot ("" = PATH, tools.extra_program_dirs, the carlegid_tools env)
    plantuml_jar: str = ""                   # path of plantuml.jar ("" = a plantuml command or the usual install folders)
    mmdc: str = ""                           # path of mermaid-cli's mmdc ("" = PATH)


@dataclass
class MedImagingSettings:
    """
    Medical images (engine/formats/medical_imaging: DICOM files, series, DICOMDIR folders; NIfTI, NRRD, MetaImage, Analyze):
    inspect_file, medical_image, anonymize_dicom, the slice viewer of the right panel. CarlEgid is not a medical
    device: every result says so. Health data stays on this computer: a chat that read such files never goes to a
    remote model (remote_calls: refuse, the default; "ask" = always the dialog with a health-data warning, even when
    expert_calls_approval is auto); the medical tools refuse to answer to a chat model that runs remotely.
    """
    describe_attachments: bool = True        # an uploaded medical image gets a one-line description (no identifiers)
    open_canvas: bool = True                 # the slice viewer opens in the right canvas panel
    remote_calls: str = "refuse"             # refuse (default) | ask: a remote model for a chat with health data
    max_file_mb: int = 2048                  # larger files are not read
    max_files: int = 4000                    # files read from one folder / DICOMDIR
    max_voxels: int = 0                      # voxels of a volume in memory; 0 = from the free memory (larger ones are read with a stride)
    preview_px: int = 512                    # longer side of a slice in the PNG previews
    cine_max_frames: int = 300               # frames of an ultrasound cine written to GIF / MP4
    cache_mb: int = 2048                     # slice viewer volumes kept in data/cache/medimaging (oldest removed first)


@dataclass
class ScienceSettings:
    """
    Scientific files (engine/formats/scientific_files: FASTA / FASTQ, SAM / BAM / CRAM, VCF / BCF, BED / GFF / GTF, AnnData / loom /
    10x .mtx, PDB / mmCIF, FITS, infrared spectra, whole-slide images): inspect_file, summarize_document, read_slide.
    Large files are described from a bounded scan (the totals of the whole file estimated). Whole-slide images are
    health data: label / macro images never read unless the user asks, identifying properties masked.
    """
    describe_attachments: bool = True        # an uploaded scientific file gets a one-line description
    scan_mb: int = 256                       # decompressed MB read from one text file (larger files: a sample)
    max_records: int = 5_000_000             # records read from one file (reads, variants, features...)
    scan_seconds: float = 20.0               # time spent scanning one file
    preview_px: int = 1200                   # longer side of the FITS image preview
    plot_px: int = 1400                      # width of the spectrum plots
    max_peaks: int = 25                      # peaks listed in a spectrum's peak table
    thumbnail_px: int = 1024                 # longer side of a whole-slide thumbnail


@dataclass
class FinanceSettings:
    """
    Accounting and bank files (engine/formats/finance: inspect_file, financial_files): XBRL / iXBRL statements, bank files
    (CBI, camt, pain, MT940, OFX, QIF) and SAF-T. Every result is a technical check, not tax / financial advice.
    """
    describe_attachments: bool = True        # an uploaded statement / bank file / SAF-T gets a one-line description
    max_file_mb: int = 200                   # larger files are not read
    max_listed: int = 50                     # movements / facts / accounts listed in one answer
    match_threshold: int = 50                # minimum score of a movement-invoice match (amount 50, number 30, name 20...)


@dataclass
class GraphicsSettings:
    """
    Graphics formats (engine/formats/graphics: create_svg, convert_graphic, inspect_file on SVG, Krita / OpenRaster / GIMP,
    fonts, palettes, icons, animations, multi-page TIFF, Lottie, Illustrator / EPS, JPEG XL). GIMP and Ghostscript
    are used only when installed.
    """
    describe_attachments: bool = True        # an uploaded graphics file gets a one-line description
    open_canvas: bool = True                 # create_svg / inspect_file on an SVG show it in the right canvas panel
    svg_renderer: str = "auto"               # auto = CarlEgid's headless browser (Playwright Chromium, JavaScript off, offline) when installed; builtin = CarlEgid's rasterizer
    gimp: str = "auto"                       # auto = GIMP from PATH / extra program folders; off; or a path
    gimp_allow_snap: bool = False            # a snap GIMP runs outside bubblewrap (snap confinement, network not blocked)
    ghostscript: str = "auto"                # auto = gs from PATH; off; or a path (EPS and PostScript .ai)
    preview_px: int = 1600                   # longest side of the preview images
    max_file_mb: int = 512                   # larger graphics files are not read
    max_megapixels: int = 120                # larger images / canvases are not decoded
    max_layers: int = 500                    # layers read from one layered file
    max_frames: int = 1000                   # frames / pages read or written
    max_elements: int = 500_000              # elements of one SVG


@dataclass
class LegislationSettings:
    """Laws in Akoma Ntoso / Normattiva (NIR) XML (engine/formats/legislation, the legislation tool, inspect_file)."""
    describe_attachments: bool = True        # an uploaded law gets a one-line description


@dataclass
class MathSettings:
    """
    The math tool (engine/tools/code/math.py): SymPy / pint run in the agent's Python environment, sandboxed.
    """
    timeout_s: float = 60                    # one computation is stopped after this long (simplify can run forever)
    digits: int = 15                         # significant digits of the decimal values and of the numeric roots


@dataclass
class LegalDocsSettings:
    """
    Legal document checks (engine/formats/legal_documents: word_revisions, pdf_redaction_check). The tools only read the given files
    and write new ones into the chat's outputs folder; nothing here changes existing behaviour unless turned on.
    """
    describe_attachments: bool = False       # an uploaded .docx / PDF gets a one-line review note (tracked changes, covered text...)
    max_pdf_pages: int = 500                 # pages of a PDF checked / cleaned at most


@dataclass
class JuliaSettings:
    """
    Julia support (engine/domains/computing/julia): the Julia language pack of the coding turns (a Julia project gets the Julia tools
    and a short note, chosen once per chat; every other project is untouched) and the "julia" domain agent (turned off
    with agent.domain_agents_disabled: [julia]). Nothing is installed: Julia and its packages are the user's.
    """
    pack: bool = True                        # coding turns on a Julia project get the Julia tools + note
    executable: str = ""                     # julia to use ("" = PATH, then juliaup's folders)
    threads: str = "auto"                    # --threads of the session and the runs ("auto", a number, "" = Julia's 1)
    revise: bool = True                      # load Revise in the persistent session when it is installed
    session_idle_minutes: float = 30         # a chat's Julia session unused this long is stopped
    timeout_s: float = 900                   # one session call / test run / Pkg run / check
    gpu_min_free_fraction: float = 0.2       # CUDA work is not started below this share of free VRAM (GPU shared)
    sysimage: str = ""                       # a sysimage (julia_pkg sysimage) the session starts with ("" = none)
    online_search: str = "ask"               # julia_search (Discourse, GitHub, docs): ask | auto | off


@dataclass
class LangpacksSettings:
    """
    The main-language packs of the coding turns (engine/coding/language_packs: JavaScript / TypeScript + web, SQL,
    Java / JVM, C / C++, .NET, Go, Rust, PHP, Ruby, shell, Dart, R): a project in one of these languages gets, chosen
    once per chat, lang_check (+ the SQL tools for SQL projects; solution_search when the request asks for it), a short note and the language's
    guide when the request matches it. Every other project is untouched. Nothing is ever installed.
    """
    enabled: bool = True                     # off = every project as without these packs
    disabled: list[str] = field(default_factory=list)   # single packs turned off, e.g. [sql, shell]
    online_search: str = "ask"               # solution_search in these projects (Stack Overflow, GitHub, docs): ask | auto | off
    timeout_s: float = 300                   # one lang_check run (lint / format / build / audit)
    # sql_database on a CSV / Parquet / JSON file: files up to this size are loaded into DuckDB's memory and every
    # other file access is turned off before the query runs; larger files are read in place with access limited to
    # that one file (DuckDB 1.3+, else refused)
    duckdb_memory_mb: int = 200


@dataclass
class PythonPackSettings:
    """
    The Python language pack of the coding turns (engine/coding/language_packs/python.py, engine/coding/python_pack): a
    Python project's coding turns get a short note once per chat, python_session for notebook / data projects, and the
    python_dev / solution_search tools when the request asks for them. Nothing is installed: the optional programs
    (mypy, pyright, radon, vulture, pip-audit, py-spy, coverage...) are used when they are there.
    """
    pack: bool = True                        # Python projects get the pack (off = their coding turns as before)
    session_when_relevant: bool = True       # python_session joins the coding turns of notebook / data projects
    drop_elsewhere: bool = False             # lookup_api / install_package leave the coding turns of non-Python projects
    online_search: str = "ask"               # solution_search (GitHub, Stack Overflow, PyPI, docs): ask | auto | off
    timeout_s: float = 600                   # one python_dev run (type check, profile, debugger, audit, build...)
