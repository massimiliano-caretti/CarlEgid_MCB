"""
system_volume: volume and mute of the computer's default audio output (not the media player next to the chat,
which media_control drives).

Backends, the first one available wins (all free and already part of the operating system, nothing to install):

  Linux    wpctl (PipeWire) -> pactl (PulseAudio / pipewire-pulse) -> amixer (ALSA)
  macOS    osascript (AppleScript "volume settings")
  Windows  PowerShell + the Core Audio COM interface (IAudioEndpointVolume)

The volume is a percentage 0-100: never above 100 (amplification distorts and can damage speakers).
"Up" on a muted output also unmutes it: otherwise the user would still hear nothing.
"""

from __future__ import annotations

import re
import shutil
import sys

from engine.core.i18n import msg
from engine.core.platform.probes import run_quick
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec

ACTIONS = ("status", "set", "up", "down", "mute", "unmute")
DEFAULT_STEP = 10                     # percentage points of "up" / "down" without a value
COMMAND_TIMEOUT_S = 10.0

WINDOWS_AUDIO = r"""
Add-Type -TypeDefinition @'
using System.Runtime.InteropServices;
[Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IAudioEndpointVolume {
  int f(); int g(); int h(); int i();
  int SetMasterVolumeLevelScalar(float level, System.Guid context);
  int j();
  int GetMasterVolumeLevelScalar(out float level);
  int k(); int l(); int m(); int n();
  int SetMute([MarshalAs(UnmanagedType.Bool)] bool mute, System.Guid context);
  int GetMute(out bool mute);
}
[Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDevice { int Activate(ref System.Guid id, int context, int parameters, out IAudioEndpointVolume volume); }
[Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDeviceEnumerator { int f(); int GetDefaultAudioEndpoint(int flow, int role, out IMMDevice device); }
[ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")] class MMDeviceEnumerator { }
public class CarlEgidAudio {
  static IAudioEndpointVolume Endpoint() {
    var enumerator = new MMDeviceEnumerator() as IMMDeviceEnumerator;
    IMMDevice device = null;
    Marshal.ThrowExceptionForHR(enumerator.GetDefaultAudioEndpoint(0, 1, out device));
    IAudioEndpointVolume volume = null;
    var id = typeof(IAudioEndpointVolume).GUID;
    Marshal.ThrowExceptionForHR(device.Activate(ref id, 23, 0, out volume));
    return volume;
  }
  public static float Volume {
    get { float v = -1; Marshal.ThrowExceptionForHR(Endpoint().GetMasterVolumeLevelScalar(out v)); return v; }
    set { Marshal.ThrowExceptionForHR(Endpoint().SetMasterVolumeLevelScalar(value, System.Guid.Empty)); }
  }
  public static bool Mute {
    get { bool m; Marshal.ThrowExceptionForHR(Endpoint().GetMute(out m)); return m; }
    set { Marshal.ThrowExceptionForHR(Endpoint().SetMute(value, System.Guid.Empty)); }
  }
}
'@
"""


class VolumeError(Exception):
    pass


def _clamp(value: float) -> int:
    return max(0, min(100, int(round(value))))


async def _run(args: list[str]) -> str:
    code, output = await run_quick(args, timeout=COMMAND_TIMEOUT_S)
    if code != 0:
        raise VolumeError(f"{args[0]} failed (exit code {code})")
    return output


def backend() -> str | None:
    """Name of the volume backend of this computer, None when there is none."""
    if sys.platform == "darwin":
        return "osascript" if shutil.which("osascript") else None
    if sys.platform.startswith("win"):
        return "powershell" if shutil.which("powershell") or shutil.which("pwsh") else None
    return next((name for name in ("wpctl", "pactl", "amixer") if shutil.which(name)), None)


async def read_state(name: str) -> tuple[int, bool]:
    """(volume 0-100, muted) of the default output."""
    if name == "wpctl":
        output = await _run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"])
        match = re.search(r"Volume:\s*([\d.]+)", output)
        if not match:
            raise VolumeError(f"unexpected wpctl output: {output.strip()[:120]}")
        return _clamp(float(match.group(1)) * 100), "MUTED" in output
    if name == "pactl":
        volume = await _run(["pactl", "get-sink-volume", "@DEFAULT_SINK@"])
        mute = await _run(["pactl", "get-sink-mute", "@DEFAULT_SINK@"])
        percents = [int(value) for value in re.findall(r"(\d+)%", volume)]
        if not percents:
            raise VolumeError(f"unexpected pactl output: {volume.strip()[:120]}")
        return _clamp(sum(percents) / len(percents)), bool(re.search(r"Mute:\s*(yes|sì|si|oui|ja|sí)", mute, re.I))
    if name == "amixer":
        output = await _run(["amixer", "get", "Master"])
        percents = [int(value) for value in re.findall(r"\[(\d+)%\]", output)]
        if not percents:
            raise VolumeError(f"unexpected amixer output: {output.strip()[:120]}")
        return _clamp(sum(percents) / len(percents)), "[off]" in output
    if name == "osascript":
        output = await _run(["osascript", "-e", "set s to get volume settings",
                             "-e", "return (output volume of s as text) & \" \" & (output muted of s as text)"])
        volume, _, muted = output.strip().partition(" ")
        if not volume.isdigit():
            raise VolumeError(f"unexpected osascript output: {output.strip()[:120]}")
        return _clamp(int(volume)), muted.strip() == "true"
    output = await _powershell("'{0} {1}' -f [int]([CarlEgidAudio]::Volume * 100), [CarlEgidAudio]::Mute")
    volume, _, muted = output.strip().partition(" ")
    if not volume.isdigit():
        raise VolumeError(f"unexpected PowerShell output: {output.strip()[:120]}")
    return _clamp(int(volume)), muted.strip().lower() == "true"


async def _powershell(script: str) -> str:
    program = shutil.which("powershell") or shutil.which("pwsh") or "powershell"
    return await _run([program, "-NoProfile", "-NonInteractive", "-Command", WINDOWS_AUDIO + script])


async def write_state(name: str, volume: int | None, muted: bool | None) -> None:
    """Sets the volume (0-100) and/or the mute of the default output."""
    if name == "wpctl":
        if volume is not None:
            await _run(["wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", f"{volume / 100:.2f}"])
        if muted is not None:
            await _run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1" if muted else "0"])
    elif name == "pactl":
        if volume is not None:
            await _run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{volume}%"])
        if muted is not None:
            await _run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "1" if muted else "0"])
    elif name == "amixer":
        if volume is not None:
            await _run(["amixer", "-q", "set", "Master", f"{volume}%"])
        if muted is not None:
            await _run(["amixer", "-q", "set", "Master", "mute" if muted else "unmute"])
    elif name == "osascript":
        if volume is not None:
            await _run(["osascript", "-e", f"set volume output volume {volume}"])
        if muted is not None:
            await _run(["osascript", "-e", f"set volume output muted {'true' if muted else 'false'}"])
    else:
        steps = []
        if volume is not None:
            steps.append(f"[CarlEgidAudio]::Volume = {volume / 100:.2f}")
        if muted is not None:
            steps.append(f"[CarlEgidAudio]::Mute = ${'true' if muted else 'false'}")
        if steps:
            await _powershell("; ".join(steps))


def target(action: str, value: str, current: int) -> tuple[int | None, bool | None]:
    """(new volume or None, new mute or None) of an action; ValueError on a bad value."""
    if action == "mute":
        return None, True
    if action == "unmute":
        return None, False
    if action in ("up", "down"):
        step = abs(int(value)) if value else DEFAULT_STEP
        return _clamp(current + step if action == "up" else current - step), (False if action == "up" else None)
    if not re.fullmatch(r"[+-]?\d{1,3}", value):
        raise ValueError("set needs value: 0-100, or '+10' / '-10'")
    number = _clamp(current + int(value) if value[0] in "+-" else int(value))
    return number, (False if number > 0 else None)


def describe(volume: int, muted: bool) -> str:
    return f"{volume}%{' (muted)' if muted else ''}"


class SystemVolumeTool(Tool):
    name = "system_volume"
    group = "computer"
    description = (
        "Reads or changes the COMPUTER's output volume (0-100%, clamped; up and set above 0 unmute); every change "
        "asks. The chat's player: media_control."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(ACTIONS), "description": "Action"},
            "value": {"type": "string", "description": "set: 0-100 or '+10'; up/down: step"},
        },
        "required": ["action"],
    }
    _VALUE = {"type": "string", "description": "A percentage 0-100, or '+10' / '-10' relative to the current one"}
    operation_key = "action"
    operations = {
        "status": OperationSpec("The current volume and mute state"),
        "set": OperationSpec("Set the volume (absolute or relative)", {
            "type": "object", "required": ["value"], "properties": {"value": _VALUE}}),
        "up": OperationSpec("Raise the volume by value points (10 when omitted) and unmute"),
        "down": OperationSpec("Lower the volume by value points (10 when omitted)"),
        "mute": OperationSpec("Mute the output"),
        "unmute": OperationSpec("Unmute the output"),
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def always_confirm(self, arguments: dict, context: ToolContext) -> bool:
        # The computer's speakers are hardware: a change asks every time, even with full access (D64); status is free
        return arguments.get("action") != "status"

    def permission_summary(self, arguments: dict) -> str:
        action = str(arguments.get("action") or "")
        if action == "status":
            return msg("Read the volume of the computer's speakers")
        return msg("Change the volume of the computer's speakers: {action} {value}", action=action,
                   value=str(arguments.get("value") if arguments.get("value") is not None else "").strip())

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        action = arguments.get("action")
        value = str(arguments.get("value") if arguments.get("value") is not None else "").strip().rstrip("%")
        if action not in ACTIONS:
            return ToolResult.failure(f"unknown action; use one of: {', '.join(ACTIONS)}")
        name = backend()
        if name is None:
            return ToolResult.failure("no volume control program found on this computer "
                                      "(Linux: wpctl, pactl or amixer; macOS: osascript; Windows: PowerShell)")
        try:
            volume, muted = await read_state(name)
            if action == "status":
                return ToolResult(f"System volume: {describe(volume, muted)}")
            try:
                new_volume, new_muted = target(action, value, volume)
            except ValueError as exc:
                return ToolResult.failure(str(exc))
            await write_state(name, new_volume if new_volume != volume else None,
                              new_muted if new_muted is not None and new_muted != muted else None)
            after_volume, after_muted = await read_state(name)
        except VolumeError as exc:
            return ToolResult.failure(f"system volume not changed: {exc}")
        note = " (already at the maximum: 100%)" if action == "up" and volume == 100 and not muted else ""
        if muted and not after_muted:
            note += " (the audio was muted: now unmuted)"
        return ToolResult(f"System volume: {describe(volume, muted)} -> {describe(after_volume, after_muted)}{note}")
