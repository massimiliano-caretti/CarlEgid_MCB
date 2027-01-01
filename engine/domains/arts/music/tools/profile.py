"""The MusicProfileTool tool."""

from __future__ import annotations

import json

from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec

from engine.domains.arts.music.tools.common import _MusicTool, _json, load_profile, profile_path

_RANGE = {"type": "string", "description": "set: the vocal range as low-high note names, e.g. A2-E4"}
_TESSITURA = {"type": "string", "description": "set: the comfortable range as low-high, e.g. C3-C4"}
_VOICE_TYPE = {"type": "string", "description": "set: the voice type, free text (e.g. baritone)"}
_NOTES = {"type": "string", "description": "set: free notes about the voice (the first 500 characters are kept)"}


class MusicProfileTool(_MusicTool):
    name = "music_profile"
    group = "general"
    description = ("The singer's voice profile kept by CarlEgid per user (a JSON file in CarlEgid's data folder): "
                   "action=get reads it; action=set saves voice_range (measured with music_voice action=range) and "
                   "optional tessitura, voice type and notes, replacing the saved profile. music_create (warm_up, "
                   "sight_singing) and music_theory fit_key use the saved range when no voice_range is given. "
                   "Offline.")
    annotations = ToolAnnotations(destructive_hint=True, idempotent_hint=True, open_world_hint=False)
    operation_key = "action"
    operations = {
        "get": OperationSpec("The saved profile (or a note that none is saved yet)"),
        "set": OperationSpec("Saves the profile, replacing the previous one", {
            "type": "object", "properties": {"voice_range": _RANGE, "tessitura": _TESSITURA,
                                             "voice_type": _VOICE_TYPE, "notes": _NOTES},
            "required": ["voice_range"]}),
    }
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": list(operations), "default": "get",
                   "description": "get = read the saved profile; set = save a new one"},
        "voice_range": _RANGE, "tessitura": _TESSITURA, "voice_type": _VOICE_TYPE, "notes": _NOTES}}

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from datetime import datetime

        from engine.formats.midi.theory import note_name
        from engine.domains.arts.music.melody import parse_range

        if str(arguments.get("action")) != "set":
            profile = load_profile(context)
            return ToolResult(_json(profile) if profile else "No voice profile saved yet: measure the range with "
                                                              "music_voice action=range, then save it here.")
        low, high = parse_range(str(arguments.get("voice_range") or ""))
        profile = {"range": f"{note_name(low)}-{note_name(high)}", "low_midi": low, "high_midi": high,
                   "voice_type": str(arguments.get("voice_type") or ""), "notes": str(arguments.get("notes") or "")[:500],
                   "saved": datetime.now().isoformat(timespec="seconds")}
        if arguments.get("tessitura"):
            t_low, t_high = parse_range(str(arguments["tessitura"]))
            profile["tessitura"] = f"{note_name(t_low)}-{note_name(t_high)}"
        target = profile_path(context)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(".tmp")
        temporary.write_text(json.dumps(profile, ensure_ascii=False, indent=1), encoding="utf-8")
        temporary.replace(target)
        return ToolResult(_json({"saved": profile}))
