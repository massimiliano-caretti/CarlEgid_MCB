"""The MusicIdentifyTool tool."""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.framework.domain_tool import DomainTool

from engine.domains.arts.music.tools.common import _json, _path, _prefix, _require, music_settings
from engine.domains.arts.music.tools import common as _common_module   # patched names: read at call time
from engine.core.service_views import SettingsView


AUDIO_SUFFIXES = (".wav", ".wave", ".aif", ".aiff", ".flac", ".mp3", ".ogg", ".oga", ".opus", ".m4a", ".aac",
                  ".wma", ".mka")
MAX_IDENTIFY_FILES = 300


# --------------------------------------------------------------------------- #
# Identification
# --------------------------------------------------------------------------- #

class MusicIdentifyTool(DomainTool):
    name = "music_identify"
    group = "files"
    path_scope = "file_read"
    path_arguments = ("path", "folder")
    description = ("Audio fingerprints with Chromaprint (fpcalc, offline): give path for one song's fingerprint and, "
                   "with online=true, its identification through AcoustID / MusicBrainz; or give folder to find "
                   "duplicate songs in a music folder (subfolders included, at most 300 files; nothing is deleted). "
                   "The online lookup asks the user's OK first, needs the user's own AcoustID application key and "
                   "the music.acoustid_lookup setting, and sends the fingerprint and duration, not the audio. Needs "
                   "fpcalc, used when installed (availability: see doctor / capability discovery). For key, tempo or "
                   "loudness use music_analyse. Returns JSON; changes no file.")
    annotations = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=True)
    input_schema = {"type": "object", "properties": {
        "path": {"type": "string", "description": "One audio file to fingerprint (used when folder is not given)"},
        "folder": {"type": "string", "description": "A music folder to search for duplicates (wins over path)"},
        "online": {"type": "boolean", "default": False,
                   "description": "path only: also identify the song online (AcoustID / MusicBrainz)"},
        "threshold": {"type": "number", "default": 0.85,
                      "description": "folder only: fingerprint similarity (scale 0-1, 1 = identical) from which two "
                                     "files count as duplicates; 0 = 0.85"}},
        "required": []}

    def remote_destination(self, arguments: dict, context: ToolContext) -> str:
        from engine.domains.arts.music.acoustid import LOOKUP_URL

        return LOOKUP_URL if arguments.get("online") else ""

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.music import MusicError

        problem = _require(context, ["fpcalc"])
        if problem:
            return ToolResult.failure(problem)
        try:
            if arguments.get("folder"):
                return await asyncio.to_thread(self._duplicates, arguments, context)
            fingerprint = await asyncio.to_thread(self._fingerprint, _path(arguments, context), context, False)
            result = {"file": str(arguments.get("path")), "duration_s": fingerprint.get("duration"),
                      "fingerprint_chars": len(str(fingerprint.get("fingerprint", "")))}
            if arguments.get("online"):
                result["matches"] = await self._lookup(fingerprint, context)
            return ToolResult(_json(result))
        except (MusicError, OSError) as exc:
            return ToolResult.failure(str(exc))

    @staticmethod
    def _fpcalc() -> str:
        from engine.core.platform.program_paths import which

        return str(which("fpcalc") or "fpcalc")

    def _fingerprint(self, path: Path, context: ToolContext, raw: bool) -> dict:
        from engine.domains.arts.music.practice import fpcalc_command, parse_fpcalc

        program = self._fpcalc()
        run = _common_module._run(fpcalc_command(program, path, raw), _prefix(context, program, [path]),
                   float(music_settings(context).process_timeout_s))
        return parse_fpcalc(run.stdout)

    async def _lookup(self, fingerprint: dict, context: ToolContext) -> list[dict] | str:
        from engine.domains.framework import online
        from engine.domains.arts.music.agent import ACOUSTID
        from engine.integrations.channels.base import SecretStore
        from engine.domains.arts.music import acoustid

        if not music_settings(context).acoustid_lookup:
            return "online identification is turned off (music.acoustid_lookup: false)"
        services: SettingsView = context.services
        store = SecretStore(Path(services.settings.paths.data_dir) / "secrets", acoustid.SECRET_FILE,
                            acoustid.SECRET_ENV)
        key = store.token()
        if not key:
            return ("No AcoustID application key: the user gets a free one at https://acoustid.org/new-application "
                    f"and saves it in {store.path} (or the environment variable {acoustid.SECRET_ENV}). Never ask "
                    "for it in the chat.")
        refusal = await online.ensure_online(context, ACOUSTID, "identify a song from its audio fingerprint")
        if refusal:
            return refusal
        data = await acoustid.lookup(key, str(fingerprint["fingerprint"]), float(fingerprint.get("duration") or 0))
        return acoustid.matches(data) or "no match in AcoustID"

    def _duplicates(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.music import MusicError
        from engine.domains.arts.music.practice import fingerprint_similarity

        folder = _path(arguments, context, "folder")
        if not folder.is_dir():
            raise MusicError(f"{folder} is not a folder")
        files = sorted(p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in AUDIO_SUFFIXES)
        skipped = max(0, len(files) - MAX_IDENTIFY_FILES)
        files = files[:MAX_IDENTIFY_FILES]
        prints = {}
        for path in files:
            try:
                prints[path] = self._fingerprint(path, context, True)
            except MusicError:
                continue
        threshold = float(arguments.get("threshold") or 0.85)
        pairs = []
        names = list(prints)
        for i, first in enumerate(names):
            for second in names[i + 1:]:
                da, db = prints[first].get("duration") or 0, prints[second].get("duration") or 0
                if abs(float(da) - float(db)) > 10:
                    continue
                score = fingerprint_similarity(prints[first]["fingerprint"], prints[second]["fingerprint"])
                if score >= threshold:
                    pairs.append({"a": str(first.relative_to(folder)), "b": str(second.relative_to(folder)),
                                  "similarity": score})
        return ToolResult(_json({"folder": str(folder), "files_checked": len(prints), "not_checked": skipped,
                                 "duplicates": pairs, "threshold": threshold,
                                 "note": "Nothing was deleted: the user decides what to keep."}))
