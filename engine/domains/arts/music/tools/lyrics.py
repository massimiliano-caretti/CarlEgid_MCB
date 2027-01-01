"""The MusicLyricsTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec

from engine.domains.arts.music.tools.common import _MusicTool, _json, _path

_TEXT = {"type": "string", "description": "The lyrics (stanzas separated by blank lines), or the .lrc text; used when "
                                          "path is not given"}
_PATH = {"type": "string", "description": "A text or .lrc file holding the lyrics (wins over text; first 500,000 "
                                          "characters)"}
_LANGUAGE = {"type": "string", "description": "Language code of the lyrics: it = Italian metric rules, any other code "
                                              "= English rules; omitted = guessed from the text"}
_TRANSLATION = {"type": "string", "description": "compare: the translated lyrics, one line per original line"}
_TRANSLATION_LANGUAGE = {"type": "string", "description": "compare: language code of the translation (it or other, "
                                                          "as language); omitted = guessed"}


class MusicLyricsTool(_MusicTool):
    name = "music_lyrics"
    group = "files"
    read_only = True
    path_scope = "file_read"
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    description = ("Lyrics counted by CarlEgid's rules: analyse = per line the syllables (Italian METRIC syllables "
                   "with synalepha, line ending and metre name; English syllables by hyphenation dictionary or "
                   "vowel groups, no stress) and the rhyme scheme of each stanza; compare = a song and its "
                   "translation line by line (syllable counts and differences, for singable translations); read_lrc "
                   "= the tags and timed lines of a synced .lrc file. Text comes from text or from a file (path). "
                   "Rule-based counts: a sung line can merge or split syllables on held notes. To write an .lrc file "
                   "use music_create lrc. Returns JSON; changes nothing.")
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
    operation_key = "action"
    operations = {
        "analyse": OperationSpec("Syllables, metre and rhyme scheme per line and stanza", {
            "type": "object", "properties": {"text": _TEXT, "path": _PATH, "language": _LANGUAGE}}),
        "compare": OperationSpec("Syllable counts of a song and its translation, line by line", {
            "type": "object", "properties": {"text": _TEXT, "path": _PATH, "translation": _TRANSLATION,
                                             "language": _LANGUAGE, "translation_language": _TRANSLATION_LANGUAGE},
            "required": ["translation"]}),
        "read_lrc": OperationSpec("Tags and timed lines of a synced-lyrics .lrc file", {
            "type": "object", "properties": {"path": _PATH, "text": _TEXT}}),
    }
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": list(operations), "default": "analyse",
                   "description": "analyse, compare (with translation) or read_lrc"},
        "text": _TEXT, "translation": _TRANSLATION, "language": _LANGUAGE,
        "translation_language": _TRANSLATION_LANGUAGE, "path": _PATH}}

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.music import lyrics

        action = str(arguments.get("action") or "analyse")
        path = _path(arguments, context, required=False)
        text = path.read_text(encoding="utf-8", errors="replace")[:500_000] if path else str(arguments.get("text") or "")
        if action == "read_lrc":
            return ToolResult(_json(lyrics.parse_lrc(text)))
        if action == "compare":
            return ToolResult(_json(lyrics.compare_translation(text, str(arguments.get("translation") or ""),
                                                               str(arguments.get("language") or ""),
                                                               str(arguments.get("translation_language") or ""))))
        return ToolResult(_json(lyrics.analyse(text, str(arguments.get("language") or ""))))
