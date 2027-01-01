"""
Tools of the cameras agent (declared in engine/domains/everyday/cameras/agent.py); their schemas, catalogues and
annotations are in tool_schemas.py, the shared helpers in tool_helpers.py.

Main loop (keyword-only, read-only, no network): camera_list, camera_events.
Agent only: discovery, configuration, snapshots, clips, motion, local vision analysis, PTZ, exports, retention,
live view, notifications, ONVIF event files, unattended motion watches (watch.py), and the Blink tools (online: each call asks the user's OK first through
online.ensure_online, D41).

Rules kept by the tools themselves:
  - every image / clip / measure is produced by ffmpeg, ONVIF or blinkpy, never by the model;
  - media are stored in CarlEgid's camera archive (archive.py) and a COPY (a hard link when possible) is put in the
    chat's outputs folder to be shown; nothing is overwritten; nothing is deleted (the retention moves files to
    CarlEgid's trash, after the user confirmed);
  - arming / disarming, PTZ moves, camera settings, the Blink login, notifications that send a photo out and the
    retention ask for an explicit confirmation (requires_confirmation: the dialog even for an "auto" tool);
  - passwords and URL credentials are never shown: redact_arguments() masks them, store.masked() cleans errors;
  - images are analysed only by the LOCAL vision model (vision.py), with no face recognition.
"""

from __future__ import annotations

# Split by responsibility into: common, blink_arm, blink_clips, blink_login, blink_snapshot, blink_status,
# camera_analyze, camera_archive_cleanup, camera_clip, camera_configure, camera_discover, camera_events,
# camera_export, camera_list, camera_live, camera_motion, camera_notify, camera_ptz, camera_read_events,
# camera_snapshot, camera_watch, catalog. Every name of the old module stays importable from here: its imports, then
# its definitions (re-exports).
# Each name is imported from its own module only when it is first read (engine/domains/framework/lazy_exports.py,
# I217 M2 g): loading one tool class loads that tool's module, not every tool of the agent.
from engine.domains.framework.lazy_exports import lazy_exports

__getattr__, __dir__ = lazy_exports(__name__, {
    "datetime": ("datetime", "timedelta"),
    "pathlib": ("Path",),
    "engine.domains.everyday.cameras": (
        "ffmpeg as ff", "motion as motion_check", "onvif", "vision", "tool_schemas as s",
    ),
    "engine.domains.everyday.cameras.archive": ("ArchiveItem", "CameraArchive"),
    "engine.domains.everyday.cameras.blink": ("BlinkError", "BlinkSession"),
    "engine.domains.everyday.cameras.modules": ("CameraModuleError", "module_snapshot", "modules"),
    "engine.domains.everyday.cameras.store": ("CameraStore", "masked", "slug"),
    "engine.core.i18n": ("msg",),
    "engine.domains.everyday.homeassistant.config": ("is_local_url",),
    "engine.storage.output_names": ("free_file",),
    "engine.tools.framework.base": ("PATH_SCOPE_READ", "ToolContext", "ToolResult"),
    "engine.domains.framework.domain_tool": ("DomainTool",),
    "engine.domains.everyday.cameras.tool_helpers": (
        "CLIP_EXTENSIONS", "GROUP", "IMAGE_EXTENSIONS", "MAX_ANALYSED", "_archive", "_camera", "_ffmpeg", "_grab",
        "_images_of", "_item_line", "_mask_args", "_require", "_store", "_unknown", "publish", "settings_of",
    ),
    "engine.domains.everyday.cameras.tools.common": ("_blink_ready", "_blink_service", "_session"),
    "engine.domains.everyday.cameras.tools.blink_arm": ("BlinkArmTool",),
    "engine.domains.everyday.cameras.tools.blink_clips": ("BlinkClipsTool",),
    "engine.domains.everyday.cameras.tools.blink_login": ("BlinkLoginTool",),
    "engine.domains.everyday.cameras.tools.blink_snapshot": ("BlinkSnapshotTool",),
    "engine.domains.everyday.cameras.tools.blink_status": ("BlinkStatusTool",),
    "engine.domains.everyday.cameras.tools.camera_analyze": ("CameraAnalyzeTool",),
    "engine.domains.everyday.cameras.tools.camera_archive_cleanup": ("CameraArchiveCleanupTool",),
    "engine.domains.everyday.cameras.tools.camera_clip": ("CameraClipTool",),
    "engine.domains.everyday.cameras.tools.camera_configure": ("CameraConfigureTool",),
    "engine.domains.everyday.cameras.tools.camera_discover": ("CameraDiscoverTool",),
    "engine.domains.everyday.cameras.tools.camera_events": ("CameraEventsTool",),
    "engine.domains.everyday.cameras.tools.camera_export": ("CameraExportTool",),
    "engine.domains.everyday.cameras.tools.camera_list": ("CameraListTool",),
    "engine.domains.everyday.cameras.tools.camera_live": ("CameraLiveTool",),
    "engine.domains.everyday.cameras.tools.camera_motion": ("CameraMotionTool",),
    "engine.domains.everyday.cameras.tools.camera_notify": ("CameraNotifyTool",),
    "engine.domains.everyday.cameras.tools.camera_ptz": ("CameraPtzTool",),
    "engine.domains.everyday.cameras.tools.camera_read_events": ("CameraReadEventsTool",),
    "engine.domains.everyday.cameras.tools.camera_snapshot": ("CameraSnapshotTool",),
    "engine.domains.everyday.cameras.tools.camera_watch": ("CameraWatchTool",),
    "engine.domains.everyday.cameras.tools.catalog": ("AGENT_TOOLS", "MAIN_TOOLS"),
}, modules=("json",))
