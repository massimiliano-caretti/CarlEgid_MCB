"""
Integrations with programs and services: ComfyUI, e-mail, browser agent, location, Home Assistant, cameras, science
databases.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any




@dataclass
class ComfyUISettings:
    base_url: str = "http://127.0.0.1:8188"
    root_dir: Path = Path.home() / "ComfyUI"
    python_executable: Path = Path("python3")
    autostart: bool = True
    extra_args: list[str] = field(default_factory=list)
    startup_timeout_s: float = 240
    generation_timeout_s: float = 1800
    free_llm_vram_before: bool = True
    free_comfy_vram_after: bool = True
    edit_keep_unmasked: bool = True          # edit_image with an area: the picture's own pixels outside it (no VAE pass)
    image_model: dict[str, Any] = field(default_factory=dict)
    reference_model: dict[str, Any] = field(default_factory=dict)   # FLUX.2 [klein]: pictures keeping a reference's subject
    video_model: dict[str, Any] = field(default_factory=dict)
    music_model: dict[str, Any] = field(default_factory=dict)
    # A photo asked: the photo preset's steps and size (engine/integrations/comfyui/photo_preset.py, chosen by the GPU's
    # memory); {steps, width, height} override it, {enabled: false} keeps the model's own (the photo prompt stays)
    photo_preset: dict[str, Any] = field(default_factory=dict)


@dataclass
class EmailSettings:
    address: str = ""
    username: str = ""
    password_env_var: str = "CHATBOT_EMAIL_PASSWORD"
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 465
    imap_host: str = "imap.gmail.com"
    imap_port: int = 993
    smtp_security: str = "auto"              # auto (port 587: STARTTLS, otherwise TLS from the start) | ssl | starttls
    auth: str = "password"                   # password (password_env_var) | oauth2 (engine/security/auth/mail_oauth.py)
    oauth_provider: str = "microsoft"        # oauth2: microsoft (Outlook.com, Microsoft 365) | google (Gmail)
    oauth_tenant: str = "common"             # microsoft: common | consumers | organizations | the tenant id or domain
    ca_file: str = ""                        # PEM certificate / CA of a self-signed or private mail server, trusted
                                             # besides the system's (engine/security/auth/mail_tls.py); "" = none


@dataclass
class BrowserAgentSettings:
    """
    Browser agent (the `browser` tool, engine/integrations/browser): opens pages, clicks, fills and submits forms in a real browser
    driven through Playwright (detected, never installed). Submits, purchases, bookings, deletions, log-ins and account
    changes always need the user's explicit confirmation; network users never get it.
    """
    enabled: str = "auto"                    # auto (when Playwright and a browser are installed) | off
    headless: bool = True                    # false = a visible window on this computer (the tool can also ask for one)
    allowed_domains: list[str] = field(default_factory=list)   # non-empty = ONLY these sites (subdomains included)
    blocked_domains: list[str] = field(default_factory=list)   # never opened (also as redirects or page resources)
    allow_private_network: bool = False      # true = the owner allows local / private network addresses (routers, NAS...)
    idle_timeout_s: float = 600              # a chat's browser closes after this long without actions
    max_elements: int = 80                   # interactive elements listed per snapshot
    max_text_chars: int = 3000               # visible text of the page given with each snapshot
    navigation_timeout_s: float = 30
    action_timeout_s: float = 15
    # Site-provided tools (WebMCP, A63-18: engine/integrations/browser/webmcp.py): discovered only on request, bound to
    # the page's origin and address, every call revalidated and checked by the MCP permission rules; off = never read
    webmcp: bool = False
    # The user's own browser through the CarlEgid extension (target user_browser): only while the user switched it on in
    # the extension's popup; off = never. Sites: blocked always wins, allowed overrides the denied categories
    user_browser: str = "auto"
    user_browser_allowed_sites: list[str] = field(default_factory=list)
    user_browser_blocked_sites: list[str] = field(default_factory=list)
    user_browser_blocked_categories: list[str] = field(default_factory=lambda: ["banking"])


@dataclass
class LocationSettings:
    """Where the computer is (engine/core/awareness/location_awareness.py), for weather, local time and nearby places."""
    # auto = at start and then at most hourly, the public IP is geolocated through public services (ipwho.is,
    # ipinfo.io) for the system prompt; off = no automatic request to them (the prompt keeps only the
    # local clues: time zone and language); the explicit locate_me tool still asks them when it is used
    lookup: str = "auto"


@dataclass
class ScienceDbSettings:
    """
    Read-only queries to scientific databases (engine/integrations/science_databases, the science_db tool): NCBI, UniProt, Ensembl, RCSB PDB,
    AlphaFold DB, SIMBAD, VizieR, Gaia, MAST, NASA ADS, arXiv. Keys never live here: only the names of the
    environment variables (or the protected files data/secrets/ncbi_api_key and data/secrets/ads_api_token).
    """
    max_download_mb: float = 5               # bigger answers / files only after the user confirms with the size shown
    max_confirmed_download_mb: float = 2048  # hard cap even after the confirmation
    max_results: int = 10                    # records / rows per query when the model gives none
    max_rows: int = 200                      # most records / rows one query may ask for
    max_radius_arcmin: float = 30            # cone searches (SIMBAD, VizieR, Gaia, MAST) are bounded to this radius
    max_output_chars: int = 6000             # compact answer given to the model (the raw answer is saved whole)
    timeout_s: float = 60
    rate_limits: dict[str, float] = field(default_factory=dict)   # requests/s per service, overriding the defaults
    ncbi_api_key_env: str = "NCBI_API_KEY"   # optional: 10 requests/s instead of 3
    ncbi_email: str = ""                     # optional contact address NCBI asks tools to send
    ads_token_env: str = "ADS_API_TOKEN"     # NASA ADS works only with the user's token


@dataclass
class CameraSettings:
    """
    Cameras agent (engine/domains/everyday/cameras, engine/domains/everyday/cameras/agent.py): RTSP / ONVIF cameras of the local network,
    Blink (online, only after the user's OK), a local archive of snapshots / clips / events. Owner only; images are
    analysed only by a LOCAL vision model; nothing runs unless the agent is asked; no continuous recording.
    """
    rtsp_transport: str = "tcp"              # tcp | udp: transport of the RTSP streams read by ffmpeg
    capture_timeout_s: int = 20              # a snapshot / frame grab slower than this is abandoned
    clip_max_seconds: int = 60               # longest clip one call may record
    discovery_timeout_s: float = 3.0         # ONVIF WS-Discovery: how long to listen for answers on the LAN
    motion_threshold: float = 0.06           # frame-difference motion: share of changed pixels (0-1) that counts as motion
    retention_days: int = 30                 # archive items older than this are proposed for CarlEgid's trash (0 = keep)
    live_max_minutes: int = 10               # a live view (MJPEG) stops by itself after this long
    live_fps: int = 5                        # frames per second of the live view
    hls_transcode: bool = False              # HLS view: encode to H.264 (an H.265 camera) instead of copying
    blink_live_max_seconds: int = 120        # a Blink live view stops by itself after this (Blink may end it before)
    # camera_watch: unattended motion snapshots for a bounded time (started only on the user's confirmation)
    watch_max_hours: float = 12              # longest watch
    watch_min_interval_s: float = 15         # checks of one watch are at least this far apart
    watch_max_snapshots_per_hour: int = 60   # per camera: a tree in the wind cannot fill the disk
    watch_max_failures: int = 10             # a camera failing this many checks in a row is left out of the watch


@dataclass
class HomeAssistantSettings:
    """
    Home Assistant domain agent (engine/domains/everyday/homeassistant). Nothing is contacted until the owner sets the URL and the token
    (Settings > Integrations > Home Assistant, which writes data/homeassistant/connection.json and the secret file;
    the values below are only the defaults). The token is never written here.
    """
    url: str = ""                            # http://homeassistant.local:8123 (Settings wins); "" = not configured
    verify_tls: bool = True                  # check the https certificate (a self-signed one: ca_bundle, or false)
    # PEM file of the certificate authority that signed Home Assistant's certificate (a self-signed or private-CA
    # https): checked against it, instead of turning verify_tls off; "" = the system's authorities
    ca_bundle: str = ""
    timeout_s: float = 15.0                  # one request / WebSocket command
    mass_change_threshold: int = 3           # a call acting on more entities shows the list and asks first
    critical_entities: list[str] = field(default_factory=list)   # more entities that ALWAYS ask (besides locks, alarms...)
    # "entity_id:service" pairs (e.g. "lock.front_door:lock") that an unattended CarlEgid run (automation, schedule,
    # channel) may perform without a person; any other security-relevant action is refused when nobody can confirm it
    unattended_rules: list[str] = field(default_factory=list)
    # Network users the owner opens the agent to: {user_id: {areas: [...], entities: [...], control: true}}
    # (Settings wins); everyone else never sees it
    network_users: dict = field(default_factory=dict)
    history_max_days: int = 92               # longest period of a history / statistics question
    max_states_listed: int = 300             # entities listed at most in one answer
