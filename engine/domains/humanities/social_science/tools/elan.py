"""The SocialElanTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.operations import OperationSpec

from engine.domains.humanities.social_science.tools.common import (
    OFFLINE_WRITE,
    flat_schema,
    name_list,
    _SocialTool,
    _existing,
    _json,
    _names,
    _outputs,
    _path,
    _read_text,
)


class SocialElanTool(_SocialTool):
    name = "social_elan"
    module = "elan"
    description = ("ELAN annotation files: action=read (tiers and annotations of an .eaf), from_transcript (an "
                   "SRT / VTT transcript with speakers -> an .eaf with one tier per speaker, linked to the media), "
                   "to_corpus (an .eaf -> an IRaMuTeQ corpus, one text per annotation with *speaker_). Written "
                   "files are new files in the outputs folder; the source is not changed.")
    path_arguments = ("path", "media")
    operations = {
        "read": OperationSpec("Tiers and annotations of an .eaf", {"type": "object", "properties": {}}),
        "from_transcript": OperationSpec("An .eaf from an SRT / VTT transcript", {"type": "object", "properties": {
            "media": {"type": "string", "description": "The audio / video file the .eaf links to"}}}),
        "to_corpus": OperationSpec("An IRaMuTeQ corpus from an .eaf", {"type": "object", "properties": {
            "tiers": name_list("Tiers kept (unset: all)")}}),
    }
    operation_key = "action"
    input_schema = flat_schema(operations, {"path": {
        "type": "string", "description": "The .eaf (read, to_corpus) or the SRT / VTT transcript with speaker names "
                                         "(from_transcript)"}}, ("action", "path"))
    annotations = OFFLINE_WRITE

    async def execute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.social_science import corpus as iramuteq
        from engine.domains.humanities.social_science import formats

        source = _existing(arguments, context)
        action = str(arguments.get("action") or "")
        if action == "read":
            document = formats.read_eaf(source)
            summary = {"media": document["media"], "annotations": document["annotations"],
                       "tiers": {name: {"annotations": len(items), "first": items[:5]}
                                 for name, items in document["tiers"].items()}}
            return ToolResult(_json(summary))
        if action == "from_transcript":
            tiers = formats.eaf_from_transcript(_read_text(source))
            media = _path(arguments, context, "media")
            out = _outputs(context, source.stem, ".eaf")
            out.write_text(formats.write_eaf(tiers, media.as_uri() if media else ""), encoding="utf-8")
            return ToolResult(_json({"written": str(out), "tiers": {k: len(v) for k, v in tiers.items()}}),
                              files=[out])
        if action == "to_corpus":
            document = formats.read_eaf(source)
            keep = set(_names(arguments.get("tiers"))) or set(document["tiers"])
            texts = [iramuteq.text_with({"speaker": tier}, item["text"])
                     for tier, items in document["tiers"].items() if tier in keep
                     for item in sorted(items, key=lambda i: i.get("start_ms") or 0) if item["text"]]
            out = _outputs(context, f"{source.stem}_corpus", ".txt")
            out.write_text(iramuteq.write(iramuteq.Corpus(texts)), encoding="utf-8")
            return ToolResult(_json({"written": str(out), "texts": len(texts)}), files=[out])
        return ToolResult.failure("action: read | from_transcript | to_corpus")
