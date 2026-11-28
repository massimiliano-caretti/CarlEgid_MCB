"""The lists of the tools (registration)."""

from __future__ import annotations



from engine.domains.everyday.cameras.tools.blink_arm import BlinkArmTool
from engine.domains.everyday.cameras.tools.blink_clips import BlinkClipsTool
from engine.domains.everyday.cameras.tools.blink_login import BlinkLoginTool
from engine.domains.everyday.cameras.tools.blink_snapshot import BlinkSnapshotTool
from engine.domains.everyday.cameras.tools.blink_status import BlinkStatusTool
from engine.domains.everyday.cameras.tools.camera_analyze import CameraAnalyzeTool
from engine.domains.everyday.cameras.tools.camera_archive_cleanup import CameraArchiveCleanupTool
from engine.domains.everyday.cameras.tools.camera_clip import CameraClipTool
from engine.domains.everyday.cameras.tools.camera_configure import CameraConfigureTool
from engine.domains.everyday.cameras.tools.camera_discover import CameraDiscoverTool
from engine.domains.everyday.cameras.tools.camera_events import CameraEventsTool
from engine.domains.everyday.cameras.tools.camera_export import CameraExportTool
from engine.domains.everyday.cameras.tools.camera_list import CameraListTool
from engine.domains.everyday.cameras.tools.camera_live import CameraLiveTool
from engine.domains.everyday.cameras.tools.camera_motion import CameraMotionTool
from engine.domains.everyday.cameras.tools.camera_notify import CameraNotifyTool
from engine.domains.everyday.cameras.tools.camera_ptz import CameraPtzTool
from engine.domains.everyday.cameras.tools.camera_read_events import CameraReadEventsTool
from engine.domains.everyday.cameras.tools.camera_snapshot import CameraSnapshotTool
from engine.domains.everyday.cameras.tools.camera_watch import CameraWatchTool


MAIN_TOOLS = (CameraListTool, CameraEventsTool)
AGENT_TOOLS = (CameraDiscoverTool, CameraConfigureTool, CameraSnapshotTool, CameraClipTool, CameraMotionTool,
               CameraAnalyzeTool, CameraPtzTool, CameraReadEventsTool, CameraExportTool, CameraArchiveCleanupTool,
               CameraLiveTool, CameraNotifyTool, BlinkLoginTool, BlinkStatusTool, BlinkArmTool, BlinkSnapshotTool,
               BlinkClipsTool, CameraWatchTool)
