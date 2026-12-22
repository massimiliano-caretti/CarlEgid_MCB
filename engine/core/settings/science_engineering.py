"""Domain agents of science, engineering and computing."""

from __future__ import annotations

from dataclasses import dataclass, field




@dataclass
class MathematicsSettings:
    """
    The Mathematics domain agent (engine/domains/science/mathematics/agent.py, engine/domains/science/mathematics): carlegid_math runs
    in the agent's Python environment, sandboxed and offline; the external CAS programs run the same way.
    """
    timeout_s: float = 180                   # one laboratory operation (symbolic work can run long) is stopped after this
    cas_timeout_s: float = 300               # one run of an external CAS program (PARI/GP, GAP, Singular, Maxima, Octave...)
    digits: int = 15                         # significant digits of the numeric checks and decimal values (5-50)
    seed: int = 0                            # random generators (Monte Carlo, bootstrap, exercises): reproducible runs


@dataclass
class OctaveSettings:
    """
    The octave_run tool (engine/tools/code/octave.py, D109): GNU Octave runs .m code in the task sandbox, network off.
    The program is looked for in `program` (a path or a name), then on the PATH (and tools.extra_program_dirs, the
    carlegid_tools environment), then in the conda environment `conda_env`; never installed by CarlEgid.
    """
    program: str = ""                        # path or name of octave-cli / octave; "" = found automatically
    conda_env: str = "carlegid_octave"       # conda environment searched last ("" = not searched)
    timeout_s: float = 120                   # one run is stopped after this long (a call may ask for less)
    max_output_chars: int = 12000            # printed output given back (head and tail of a longer one)
    max_files: int = 20                      # produced files listed / attached at most
    max_input_mb: float = 200                # total size of the input files copied into the run folder


@dataclass
class AstronomySettings:
    """
    The Astronomy domain agent (engine/domains/science/astronomy/agent.py, engine/domains/science/astronomy): the observer's home place
    and the optional data files. Computations run in the agent's Python environment, sandboxed and offline.
    """
    latitude: float | None = None            # home place (deg, north +); None = the call's place, else the IP place
    longitude: float | None = None           # deg, east +
    elevation_m: float = 0.0
    place_name: str = ""
    timezone: str = ""                       # IANA name (Europe/Rome); "" = the system's time zone
    ephemeris_file: str = "~/.local/share/carlegid/astronomy/de421.bsp"   # JPL DE421, used when present (jplephem)
    star_catalogue: str = "~/.local/share/carlegid/astronomy/bsc5.dat.gz"  # Yale BSC / Hipparcos / CSV, when present
    timeout_s: float = 180                   # one computation is stopped after this long
    plate_solve_timeout_s: float = 300       # astrometry.net / ASTAP
    tle_url: str = "https://celestrak.org/NORAD/elements/gp.php?CATNR={norad}&FORMAT=TLE"   # satellite elements


@dataclass
class AstronauticsSettings:
    """
    The Astronautics domain agent (engine/domains/engineering/astronautics/agent.py, engine/domains/engineering/astronautics): orbital
    mechanics, launchers and spacecraft design computed in CarlEgid's process (offline). The public online sources
    it may contact (each use declared to the user) and the time limit of a GMAT run (NASA GMAT, when installed).
    """
    tle_group_url: str = "https://celestrak.org/NORAD/elements/gp.php?GROUP={group}&FORMAT=TLE"   # constellations
    launch_library_url: str = "https://ll.thespacedevs.com/2.2.0/launch/upcoming/?limit={limit}&mode=list"
    max_online_kb: int = 1024                # largest answer read from an online source
    gmat_timeout_s: float = 600              # one GMAT mission run (GmatConsole, no window) is stopped after this long


@dataclass
class GeographySettings:
    """
    The Geography domain agent (engine/domains/humanities/geography/agent.py, engine/domains/humanities/geography): optional offline data
    and the public sources it may contact (each use declared to the user). The home place is shared with the
    Astronomy agent (astronomy.latitude / longitude).
    """
    geonames_file: str = "~/.local/share/carlegid/geography/cities15000.txt"   # GeoNames dump, used when present
    max_raster_cells: int = 20_000_000       # larger DEMs / images are decimated (every n-th cell) and the result says so
    max_hydrology_cells: int = 1_000_000     # watersheds: grids above this are decimated (the filling is cell by cell)
    max_online_kb: int = 2048                # largest answer read from an online source (weather archives, catalogues)
    forecast_url: str = "https://api.open-meteo.com/v1/forecast"            # Open-Meteo forecast API
    archive_url: str = "https://archive-api.open-meteo.com/v1/archive"      # Open-Meteo ERA5 archive (past days)
    geocoding_url: str = "https://geocoding-api.open-meteo.com/v1/search"   # Open-Meteo place search (weather tool)
    earthquake_url: str = "https://earthquake.usgs.gov/fdsnws/event/1/query"   # USGS FDSN event service
    nominatim_url: str = "https://nominatim.openstreetmap.org"              # OpenStreetMap geocoder


@dataclass
class AgricultureSettings:
    """
    The Agriculture & Garden domain agent (engine/domains/everyday/agriculture/agent.py, engine/domains/everyday/agriculture): its own
    registers (CSV in its data folder), the optional offline plant classifiers chosen by the user, newer official
    lists, and the default limits of the spraying windows (the product label always wins). The place is shared with
    the Astronomy / Geography agents (astronomy.latitude / longitude); Open-Meteo URLs come from geography.*.
    """
    data_dir: str = ""                       # registers (quaderno di campagna, seeds, hives, ledger); "" = <data_dir>/agriculture
    plant_model: str = "~/.local/share/carlegid/agriculture/plant_species.onnx"    # offline species classifier (ONNX)
    plant_labels: str = "~/.local/share/carlegid/agriculture/plant_species_labels.txt"
    disease_model: str = "~/.local/share/carlegid/agriculture/plant_disease.onnx"  # offline disease classifier (ONNX)
    disease_labels: str = "~/.local/share/carlegid/agriculture/plant_disease_labels.txt"
    model_input_size: int = 224              # fallback square input (pixels): each model's own fixed size is read from
                                             # its ONNX session (species 518, disease 224)
    top_k: int = 5                           # candidates returned by an identification
    organic_list_file: str = ""              # newer organic-farming list (same JSON shape); "" = the bundled snapshot
    quarantine_list_file: str = ""           # newer quarantine-pest list (same JSON shape); "" = the bundled snapshot
    spray_wind_min_ms: float = 1.0           # spraying windows: below this, inversions and fine-droplet drift
    spray_wind_max_ms: float = 3.0           # above this, drift (forecast wind at 10 m)
    spray_gust_max_ms: float = 6.0
    spray_temp_min_c: float = 5.0
    spray_temp_max_c: float = 25.0
    spray_rh_min: float = 40.0
    spray_rain_free_hours: int = 6           # no rain in the hour and in the next N hours (the label's rain-fastness wins)
    max_station_rows: int = 500_000          # rows read from a weather-station export
    rotation_gap_years: int = 3              # same botanical family on a bed again only after this many years
    plantnet_url: str = "https://my-api.plantnet.org/v2/identify/{project}"   # Pl@ntNet API (consent + the user's key)
    copernicus_catalogue_url: str = "https://catalogue.dataspace.copernicus.eu/odata/v1/Products"   # Sentinel-2 search (consent)


@dataclass
class AeronauticsSettings:
    """
    The Aeronautics domain agent (engine/domains/engineering/aeronautics/agent.py, engine/domains/engineering/aeronautics): the free programs
    it runs when installed (XFOIL, AVL, JSBSim: sandboxed, network off) stop after program_timeout_s; flight logs are
    read up to the given size; METAR / TAF come from the public NOAA Aviation Weather Center (each use declared).
    """
    program_timeout_s: float = 300           # one XFOIL / AVL / JSBSim run is stopped after this long
    max_log_mb: int = 512                    # larger flight logs (.ulg / .bin) are refused
    max_log_rows: int = 200_000              # data rows read from a flight log (the result says when it stopped)
    max_online_kb: int = 256                 # largest METAR / TAF answer read
    metar_url: str = "https://aviationweather.gov/api/data/metar?ids={ids}&format=raw&hours={hours}"
    taf_url: str = "https://aviationweather.gov/api/data/taf?ids={ids}&format=raw"


@dataclass
class ChemistrySettings:
    """
    The Chemistry domain agent (engine/domains/science/chemistry/agent.py, engine/domains/science/chemistry): the programs it runs
    (RDKit in the agent's Python, Open Babel, OPSIN, OSRA) stop after timeout_s; the optional offline libraries.
    """
    timeout_s: float = 120                   # one structure operation (RDKit / Open Babel / OPSIN / OSRA) stops after this
    opsin_jar: str = "~/.local/opt/opsin/opsin-cli.jar"     # OPSIN command-line jar (name -> structure), when present
    spectral_library: str = ""               # folder of the user's reference spectra (JCAMP-DX / CSV) for library_match
    ms_library: str = "~/.local/share/carlegid/chemistry/MassBank_NISTformat.msp"   # MS/MS library (.msp / .mgf)


@dataclass
class PhysicsSettings:
    """
    The Physics domain agent (engine/domains/science/physics/agent.py, engine/domains/science/physics): its own computations run in
    CarlEgid's process; the video tracker, the data-format readers and the library checks run in the agent's Python
    (sandboxed, network off) and stop after timeout_s.
    """
    timeout_s: float = 300                   # one helper run (video tracking, data file, pint / scipy / astropy check)


@dataclass
class BioinformaticsSettings:
    """
    The Bioinformatics domain agent (engine/domains/science/bioinformatics/agent.py, engine/domains/science/bioinformatics): sequence
    and cloning computations in the engine, library analyses in the agent's Python and the bioinformatics programs,
    sandboxed with the network OFF. Results go to the chat's outputs folder, never overwriting.
    """
    data_dir: str = "~/.local/share/carlegid/bioinformatics"   # the user's local databases (BLAST, Pfam, SnpEff,
                                                               # Kraken2, gene sets): readable by the sandboxed runs
    timeout_s: float = 600                   # one library analysis (scanpy, pyDESeq2...) is stopped after this long
    program_timeout_s: float = 3600          # one program run (mapping, variant calling, a workflow)
    disk_factor: float = 3.0                 # free space needed before a job = this x the size of its inputs...
    min_free_gb: float = 1.0                 # ...and never less than this
    max_sequence_chars: int = 2_000_000      # longer sequences are refused by the in-engine computations
    boltz_executable: str = ""               # Boltz structure prediction ("" = "boltz" on PATH / tool dirs)
                                             # these to enter stage 1 / 2 / 3 (rising; development.py)


@dataclass
class BiologySettings:
    """
    Biology domain agent (engine/domains/science/biology/agent.py, engine/domains/science/biology). Data the user downloads (never
    CarlEgid); images, recordings and photos are analysed in the agent's Python, sandboxed and offline.
    """
    taxonomy_dir: str = ""                   # NCBI taxdump folder (names.dmp + nodes.dmp); "" = <data>/biology/taxdump
    breakpoints_file: str = ""               # antibiogram breakpoints CSV (EUCAST table of the version in force); "" = none
    food_table: str = ""                     # older setting: the food table when cooking.food_table is not set
    colony_range: list = field(default_factory=lambda: [30, 300])   # countable plate range for CFU
    timeout_s: float = 300                   # one image / recording analysis is stopped after this long


@dataclass
class FabricationSettings:
    """
    Digital Fabrication domain agent (engine/domains/engineering/fabrication/agent.py, engine/domains/engineering/fabrication): 3D printing
    (filament and resin) and CNC machining. Nothing here changes a turn that does not use it; the agent is turned off
    with agent.domain_agents_disabled: [fabrication]. Slicer, build volume and overhang angle come from model3d.
    """
    currency: str = "EUR"                    # currency of the cost results
    electricity_price_kwh: float = 0.0       # price of 1 kWh; 0 = unknown: the energy cost is left out until given
    machine_timeout_s: float = 10.0          # time limit of one call to a printer on the network
    machine_control: bool = True             # fab_machine_control may send start / pause / cancel (ALWAYS confirmed)
    prusalink_api_key_fallback: bool = False  # old PrusaLink (MK3) without digest: X-Api-Key on the legacy API, opt-in
    default_post: str = "grbl"               # CAM post-processor when the machine declares none: grbl | fluidnc |
                                             # linuxcnc | mach3 | marlin
    uvtools: str = ""                        # path of UVtoolsCmd (resin files); "" = PATH and the usual folders
    process_timeout_s: float = 600           # time limit of one UVtools run


@dataclass
class ElectricalSettings:
    """
    Electrical & Energy domain agent (engine/domains/engineering/electrical/agent.py, engine/domains/engineering/electrical): circuits,
    machines, installations, power plants, grids, home energy. Its computations run offline; PVGIS (EU JRC, public)
    is contacted only by elec_pvgis, each use declared. Turned off with agent.domain_agents_disabled: [electrical].
    """
    pvgis_url: str = "https://re.jrc.ec.europa.eu/api/v5_3"   # PVGIS API (PV production, TMY weather files)
    max_online_kb: int = 4096                # largest PVGIS answer read (a TMY CSV is about 1 MB)
    timezone: str = ""                       # IANA zone of the meter / bands times when a file has UTC times;
                                             # "" = this computer's local zone


@dataclass
class ElectronicsSettings:
    """
    Practical Electronics domain agent (engine/domains/engineering/electronics/agent.py, engine/domains/engineering/electronics): boards,
    circuits, PCBs, instruments. Nothing here changes a turn that does not use it; the agent is turned off with
    agent.domain_agents_disabled: [electronics]. Program paths: "" = found on the PATH / tools.extra_program_dirs.
    """
    arduino_cli: str = ""                    # path of arduino-cli
    kicad_cli: str = ""                      # path of kicad-cli (ERC / DRC / Gerber / STEP)
    ngspice: str = ""                        # path of ngspice (ngspice_con on Windows)
    simavr: str = ""                         # path of simavr (AVR simulation without a board)
    default_board: str = ""                  # board used when none is named (uno, esp32, an FQBN...)
    board_writes: bool = True                # uploads, bootloaders, serial sends, instrument commands (ALWAYS
                                             # confirmed by the user, call by call); false = never
    serial_max_seconds: float = 30.0         # longest serial read of one call
    serial_max_bytes: int = 1_000_000        # most bytes kept from one serial read
    serial_read_confirm: bool = True         # reading a serial port (read, detect_baud) asks every time, even with
                                             # full access: opening the port resets many boards; false = reads
                                             # follow the tool's normal permission
    simulation_seconds: float = 5.0          # default length of a simavr run
    process_timeout_s: float = 600           # time limit of a compile / kicad-cli / ngspice run
    parts_lookup: bool = False               # online parts price / stock lookup (asks the user's OK the first time)


@dataclass
class VehiclesSettings:
    """
    Vehicles domain agent (engine/domains/engineering/vehicles/agent.py, engine/domains/engineering/vehicles): cars and motorcycles, OBD-II
    diagnosis and upkeep. Nothing here changes a turn that does not use it; the agent is turned off with
    agent.domain_agents_disabled: [vehicles]. Only READ requests ever reach a car; clearing the codes is the one write.
    """
    clear_codes: bool = True                 # clearing trouble codes: EVERY time confirmed by the user; false = never
    baud: int = 38400                        # serial speed of USB / Bluetooth ELM327 adapters (most clones: 38400)
    timeout_s: float = 5.0                   # wait for one adapter answer
    live_max_seconds: float = 300.0          # longest live-data recording of one call
    live_interval_s: float = 0.5             # one round of the live parameters at most every this many seconds
    manufacturer_code_files: list = field(default_factory=list)   # the user's CSV / TSV tables of manufacturer codes
                                             # (code, description[, make]); nothing else describes them
    reminder_days: int = 14                  # alarms of the .ics deadlines calendar: days before


@dataclass
class RoboticsSettings:
    """
    Robotics domain agent (engine/domains/engineering/robotics/agent.py, engine/domains/engineering/robotics): wheeled, legged, arm, drone and
    marine robots. Nothing here changes a turn that does not use it; the agent is turned off with
    agent.domain_agents_disabled: [robotics]. Limits that keep a first test slow; the owner may raise them.
    """
    real_robot_commands: bool = True         # robot_ros may run ros2 commands that can move a robot (EACH confirmed
                                             # by the user, only in a chat turn); false = only read-only commands
    max_linear_speed: float = 0.5            # m/s: a velocity command published by robot_ros above this is refused
    max_angular_speed: float = 1.0           # rad/s: the same for turn rates
    max_program_speed: float = 0.25          # m/s: generated URScript / RAPID / KRL programs (ISO 10218 reduced speed)
    max_drone_altitude: float = 120.0        # m above take-off: generated missions (EU open-category ceiling)
    command_timeout_s: float = 20.0          # time limit of one ros2 / xacro command (streams are cut there)


@dataclass
class SysadminSettings:
    """
    System administration agent (engine/domains/computing/sysadmin/agent.py, engine/domains/computing/sysadmin): diagnosis of this computer
    and typed fixes. Nothing here changes a turn that does not use it; the agent is turned off with
    agent.domain_agents_disabled: [sysadmin].
    """
    fixes: bool = True                       # sys_fix may apply its typed fixes (EACH confirmed by the user with its
                                             # preview, chat turns only); false = diagnosis only
    scan_seconds: float = 15.0               # time budget of a folder-size scan (sys_disks)
    log_hours: float = 2.0                   # default window of sys_logs
    technician: bool = False                 # DI26: the Linux technician's cases (webcam, sound, disk space,
                                             # services, Wi-Fi / Bluetooth) in the sysadmin diagnosis tools and
                                             # sys_fix's technician actions; with a case open, root only for its
                                             # own allowed fix, through the system's dialog; OFF


@dataclass
class MlResearchSettings:
    """
    The "AI / ML Research" domain agent (engine/domains/science/mlresearch/agent.py, engine/domains/science/mlresearch): experiment
    registry, seed statistics, GPU budgets, training jobs, profiling, datasets and licences.
    """
    registry_dir: str = "mlruns"             # experiment registry inside the project (MLflow file-store layout)
    default_seeds: int = 5                   # seeds per configuration proposed by default (results are never 1 run)
    confidence: float = 0.95                 # confidence level of the intervals
    alpha: float = 0.05                      # significance level of the tests ("not significant" said plainly)
    bootstrap_resamples: int = 10000         # bootstrap / permutation draws (seeded: reproducible)
    python: str = ""                         # training Python (torch...); "" = agent.python_executable
    helper_timeout_s: float = 1800           # one profiling / conversion run is stopped after this long
    divergence_factor: float = 10.0          # a watched loss above this x its best value (after the warm-up) stops the run
    warmup_steps: int = 50                   # steps before the divergence check applies
    vram_usable_share: float = 0.90         # share of the MEASURED free VRAM a run may plan to use
    overhead_mb: float = 900                 # CUDA context + allocator overhead added to every budget (measure yours)
    # Fine-tuning runs (finetune_run start; engine/domains/science/mlresearch/training): D113 limits, D114 disk
    training_dir: str = ""                   # "" = <data_dir>/training (runs in training/lora/<handle>/)
    training_max_hours: float = 3.0          # wall-time cap of the training per run (0 = none)
    training_max_energy_wh: float = 500.0    # energy cap per run, GPU power integrated (0 = none; NVIDIA only)
    training_max_steps: int = 0              # step cap per run (0 = the plan's own)
    training_only_when_away: bool = True     # start / resume only after training_away_after_s without a chat turn
    training_away_after_s: float = 600.0
    training_yield_to_chat: bool = True      # a turn whose model is not in VRAM makes the run checkpoint and pause
    training_preempt_wait_s: float = 120.0   # a turn waits at most this long for the run to free the VRAM
    training_thermal_guard: bool = True      # duty cycle above comfort, pause at worry, checkpoint + stop at fear
    training_duty_rest: float = 1.0          # above comfort: rest this x the step's time after each step
    training_keep_checkpoints: int = 2       # checkpoints of the RUNNING job kept (older ones of it removed)
    training_checkpoint_steps: int = 50      # a checkpoint every N optimizer steps
    training_disk_margin_gb: float = 10.0    # refused / stopped when free disk < what the run writes + this
    training_poll_s: float = 2.0             # the supervisor's look at the lease, the heat and the power
    # Backend and memory options of the fine-tuning (scripts/training/lora_backends.py)
    training_backend: str = "auto"           # auto | carlegid | peft | liger | unsloth | carlegid_triton (auto: tuning.json)
    training_chunked_loss: bool = True       # the head's loss over token chunks (equal loss, never the full logits)
    training_packing: bool = False           # padding-free packed rows, attention kept per example (opt-in)
    training_optimizer: str = "default"      # default | 8bit | paged_8bit (bitsandbytes on NVIDIA; opt-in)
    training_allocator: bool = True          # expandable allocator segments on NVIDIA CUDA only
    training_recompute: str = "auto"         # auto | all (selective recomputation; measured 2026-11-30, same gradients)
    # PC-1.D (owner 2026-12-10): auto = carlegid_triton's dequantisation cache off on cards up to 8 GB (same speed,
    # ~2.9 GB less video memory, measured 2026-12-09), on above | on | off
    training_dequant_cache: str = "auto"
    training_compile: bool = False           # I213 A4: torch.compile per decoder layer, padded batches (off until A/B)
    training_gpus: int = 1                  # FEAT-17: GPUs of a run in data parallel (1 = one; 0 = every usable one)
    # PC-5.2 (engine/llm/training): a run over several GPUs of this computer: auto (= ddp) | ddp | fsdp; and the
    # computers of a run over several ([{address, port}], the first the rendezvous; [] = off), this one's position
    training_strategy: str = "auto"
    training_machines: list[dict] = field(default_factory=list)
    training_this_machine: int = 0
    # INF-9: auto = a QLoRA run's last evaluation is made again in bf16 (the adapter on the unquantised base, what an
    # export serves) when that fits in the run's memory, else it stays NF4 with the reason; metrics/eval.json says
    # which (eval_precision). off = NF4 only
    training_eval_bf16: str = "auto"
    # PC-5.1, CarlEgid's own training techniques (scripts/training/lora_techniques.py), each OFF until the owner's GPU
    # measurement (scripts/training/bench_pc51.py) shows it faster or leaner at an equal loss
    training_compact_rows: bool = False      # only the labelled rows go through the head (PyTorch chunked loss)
    training_precise_loss: bool = False      # loss exact past the softmax cliff, whole-step normaliser, DDP rank scale
    training_step_report: bool = False       # a NaN / inf loss skips the step too; kernel fallbacks in the run report
    training_recompute_measured: bool = False   # more layers left un-checkpointed from the room measured at step 2
    training_nonfinite_limit: int = 3        # skipped NaN / inf steps in a row that stop the run
    training_merge_rounding: str = "auto"    # an export's merge: auto (TRK-2's rule) | nearest | stochastic | float32
    # FEAT-11: where GRPO writes its groups of answers (scripts/training/grpo_rollout.py): off = transformers'
    # generate in the training process (as before) | vllm (a vLLM server, the adapter loaded at every step) |
    # llama_server (llama-server restarted with the step's GGUF adapter); off until its GPU run
    training_grpo_rollout: str = "off"
    # UNS-28: the other kinds of run (engine/domains/science/mlresearch/training/kinds)
    training_voice_python: str = ""          # Python with piper-tts[train] for voice runs; "" = the training Python
    # FEAT-15: image runs of a transformer denoiser (Flux, SD3) and video runs (Wan 2.1), off until their GPU run
    training_image_transformer: bool = False    # a LoRA of FLUX.1 / SD3's transformer (flow matching)
    training_video: bool = False             # a LoRA of Wan 2.1 text-to-video on captioned clips
    # A trained embedding model is NEVER made memory.embedding_model by itself (the memories, the knowledge index and
    # the workflow examples would need re-embedding first). On: its export also lists the adoption steps, which the
    # owner makes by hand; off = the export shows the model and its retrieval measure only
    training_embedding_adopt: bool = False
    # PC-5.3, the evaluation gate after training (training/gate_*.py): base vs tuned on held-out prompts, judged
    # pairwise, plus one benchmark; export and Hub publishing need its "better" verdict (or "export anyway")
    training_gate_auto: bool = False         # on: the Training page starts the gate of the newest finished run itself
    training_gate_judge_model: str = ""      # "" = agent.arena_critic_model, else the chat's model (never base / tuned)
    training_gate_prompts: int = 24          # held-out prompts per gate (1-200)
    training_gate_benchmark: str = "smoke"   # smoke | reasoning | code | security | "" (none)
    # Item 25: the Hugging Face hub cache (HF_HUB_CACHE, else HF_HOME/hub, else ~/.cache/huggingface/hub) read where it
    # is, never copied or moved: its model repositories as base models of the Training page and in the Model Hub's
    # "On this computer" tab, labelled "hf_cache" (model_hub/hf_cache.py); off = the cache is not read
    hf_cache_models: bool = True
    # PCC-25: the ModelScope cache (MODELSCOPE_CACHE, else ~/.cache/modelscope/hub) and LM Studio's models folder
    # (~/.lmstudio/models, its home pointer or settings first) read in place the same way (model_hub/app_caches.py)
    modelscope_cache_models: bool = True
    lmstudio_models: bool = True


@dataclass
class SecurityAgentSettings:
    """
    The "security" domain agent (engine/domains/computing/security): defensive security of the user's own computers and home network
    (audit, offline vulnerability matching, malware scans, hardening checks, home network scans, password exposure).
    Owner only; nothing is changed on the system by its tools.
    """
    osv_dir: str = ""                        # offline OSV database folder ("" = <data_dir>/secaudit/osv)
    osv_max_age_days: int = 30               # an older downloaded database is reported as old (download it again)
    max_download_mb: int = 2000              # refuse a database download larger than this
    download_timeout_s: float = 600          # per database download
    max_scan_hosts: int = 1024               # widest home-network range a scan accepts (1024 addresses = a /22)
    top_ports: int = 100                     # ports checked per device by the nmap "services" profile
    scan_timeout_s: float = 1800             # nmap / ClamAV / Lynis / rkhunter run at most this long
    hibp_timeout_s: float = 15               # Have I Been Pwned range request
