"""
The fixed words of an exported page, in the interface language the export asks for (the interface's own catalogues,
engine/core/i18n.localized); English when the language is unknown or a catalogue lacks the line.
"""

from __future__ import annotations

from engine.core.i18n import localized, mark, msg

USER, ASSISTANT = mark("User"), mark("Assistant")
REASONING = mark("Reasoning")
TOOL = mark("Tool {name}")
TOOL_FAILED = mark("Tool {name} (failed)")
USES_TOOL = mark("Uses the tool {name}")
EARLIER_ANSWER = mark("Earlier version {number} of the answer")
EARLIER_BRANCH = mark("Earlier branch {number}")
NOT_SHOWN = mark("Not shown in the chat")
EXPORTED = mark("Exported from CarlEgid on {date}")
MESSAGES = mark("{count} messages")
SOURCES = mark("Sources")
# An artifact card, named as the user knows it: an Applice, or a static kind's own name (the groups of
# engine/assistant/artifacts/naming.py, kept here so the export does not import the artifacts' core)
ARTIFACT = {"applice": mark("Applice: {title}"), "document": mark("Document: {title}"), "mermaid": mark("Diagram: {title}"),
            "code": mark("Code: {title}"), "svg": mark("SVG image: {title}")}
OVER_CAP = mark("{name} ({size}): not embedded, over the {limit} limit of an export")
UNAVAILABLE = mark("{name}: not embedded, the file is not available")
CUT = mark("(cut: {count} more characters)")
DOWNLOAD = mark("Download {name} ({size})")


def artifact_words(kind) -> str:
    """The line template of an artifact card of this kind (an Applice unless the kind keeps its own name)."""
    return ARTIFACT.get(str(kind or ""), ARTIFACT["applice"])


class Words:
    """words(TEMPLATE, **params): the line in the export's language (cached per template and parameters)."""

    def __init__(self, language: str = "") -> None:
        self.language = language
        self._cache: dict[tuple, str] = {}

    def __call__(self, template: str, **params) -> str:
        key = (template, *sorted(params.items()))
        found = self._cache.get(key)
        if found is None:
            found = self._cache[key] = localized(msg(template, **params), self.language)
        return found


def file_size(size: int) -> str:
    """1.2 MB, 340 KB, 12 B."""
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    return f"{size // 1024} KB" if size >= 1024 else f"{size} B"
