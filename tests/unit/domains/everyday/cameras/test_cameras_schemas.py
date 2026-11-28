"""
The cameras tools' schemas are the real contract under strict validation (tool_schemas.py): calls the code accepts
still validate (defaults the code applies are optional), calls that would fail anyway are refused with the shape,
the operation catalogues (camera_configure, camera_export, blink_login, camera_watch) check the chosen action, and
camera_archive_cleanup without apply is a dry run that moves nothing.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.domains.everyday.cameras import tools
from engine.tools.framework.arguments import tool_argument_check


def _check(tool_class, arguments):
    return tool_argument_check(tool_class(), arguments, True)


@pytest.mark.parametrize("tool_class, arguments", [
    (tools.CameraClipTool, {"camera": "porch"}),                                   # seconds defaults to 10
    (tools.CameraEventsTool, {"limit": "5", "kind": "Motion", "relevant_only": "true"}),
    (tools.CameraConfigureTool, {"name": "Porch", "rtsp_url": "rtsp://cam/stream"}),   # action defaults to add
    (tools.CameraConfigureTool, {"action": "remove", "name": "Porch"}),
    (tools.CameraExportTool, {}),                                                  # format defaults to csv
    (tools.CameraExportTool, {"format": "jpeg", "item_id": "abc", "second": "2"}),
    (tools.CameraExportTool, {"format": "json", "camera": "porch", "since": "2026-10-01"}),
    (tools.CameraWatchTool, {"action": "status"}),
    (tools.CameraWatchTool, {"action": "start", "cameras": "porch", "hours": "2"}),
    (tools.BlinkLoginTool, {"action": "login"}),
    (tools.BlinkLoginTool, {"action": "login", "password": "typed in the chat"}),  # the tool itself refuses it
    (tools.BlinkArmTool, {"armed": True}),                                         # target defaults to system
    (tools.BlinkClipsTool, {}),
    (tools.CameraPtzTool, {"camera": "porch", "pan": "0.5", "seconds": 1}),
    (tools.CameraArchiveCleanupTool, {}),
    (tools.CameraNotifyTool, {"text": "a courier at the door", "channel": "telegram", "item_id": "abc"}),
])
def test_calls_the_code_accepts_still_validate(tool_class, arguments):
    assert _check(tool_class, arguments).violations == []


@pytest.mark.parametrize("tool_class, arguments, missing", [
    (tools.CameraExportTool, {"format": "gif"}, "item_id"),
    (tools.CameraExportTool, {"format": "mp4"}, "item_id"),
    (tools.BlinkLoginTool, {"action": "verify"}, "code"),
    (tools.CameraWatchTool, {"action": "stop"}, "id"),
    (tools.CameraWatchTool, {}, "action"),
    (tools.BlinkArmTool, {"target": "camera", "name": "Porch"}, "armed"),
    (tools.CameraSnapshotTool, {}, "camera"),
])
def test_calls_that_would_fail_are_refused_with_the_missing_argument(tool_class, arguments, missing):
    violations = _check(tool_class, arguments).violations
    assert violations and any(missing in v for v in violations)


def test_bounds_refuse_only_what_the_code_rejects():
    # rejected by run(): a negative clip length, an empty notification; a format the code would silently replace
    assert _check(tools.CameraSnapshotTool, {"camera": "porch", "format": "gif"}).violations
    assert _check(tools.CameraClipTool, {"camera": "porch", "seconds": -5}).violations
    assert _check(tools.CameraNotifyTool, {"text": ""}).violations


@pytest.mark.parametrize("tool_class, arguments", [
    (tools.CameraEventsTool, {"limit": 0}),                                        # 0 -> 30
    (tools.CameraEventsTool, {"limit": -3}),                                       # search() counts it as 1
    (tools.CameraClipTool, {"camera": "porch", "seconds": 0}),                     # 0 -> 10
    (tools.CameraExportTool, {"format": "jpeg", "item_id": "abc", "second": -2}),  # ffmpeg seek clamped to 0
    (tools.BlinkClipsTool, {"limit": 0}),                                          # 0 -> 10
    (tools.BlinkClipsTool, {"limit": -1}),                                         # download_clips: max(1, limit)
    (tools.CameraMotionTool, {"camera": "porch", "seconds": 120}),                 # clamped to 30
    (tools.CameraPtzTool, {"camera": "porch", "pan": 3, "seconds": 60}),           # clamped to 1 and 5 s
])
def test_values_the_code_clamps_or_defaults_pass(tool_class, arguments):
    assert _check(tool_class, arguments).violations == []


def test_every_property_is_described_and_the_annotations_are_declared():
    for tool_class in (*tools.MAIN_TOOLS, *tools.AGENT_TOOLS):
        definition = tool_class().definition()
        for name, spec in definition.input_schema["properties"].items():
            assert spec.get("description"), (definition.name, name)
        assert "annotations" in tool_class.__dict__, definition.name
    cleanup = tools.CameraArchiveCleanupTool().definition()
    assert cleanup.input_schema["properties"]["apply"]["default"] is False
    assert cleanup.annotations.destructive_hint is True and cleanup.annotations.open_world_hint is False
    assert tools.CameraSnapshotTool().definition().annotations.open_world_hint is True
    assert tools.CameraEventsTool().definition().annotations.read_only_hint is True


def test_cleanup_without_apply_is_a_dry_run(tmp_path):
    from engine.domains.everyday.cameras.archive import CameraArchive

    archive = CameraArchive(tmp_path)
    old_file = archive.media_path("garden", "clip", "mp4")
    old_file.write_bytes(b"old clip")
    archive.add("garden", "clip", [old_file], time="2020-01-01T10:00:00+00:00")
    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=str(tmp_path)), cameras=None)
    context = SimpleNamespace(services=SimpleNamespace(settings=settings), conversation_id="chat-1")

    result = asyncio.run(tools.CameraArchiveCleanupTool().run({}, context))
    assert result.ok and "1 items older than 30 days" in result.output and "apply=true" in result.output
    assert old_file.exists() and not archive.items()[0].trashed
