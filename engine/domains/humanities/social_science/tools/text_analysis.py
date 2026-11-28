"""The SocialTextAnalysisTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.operations import OperationSpec

from engine.domains.humanities.social_science.tools.common import (
    CORPUS_SOURCE, OFFLINE_READ, _SocialTool, _corpus_source, _json, flat_schema)

_CONTENT = {"type": "boolean", "default": True, "description": "Leave function words out of the lists"}
_MIN_FREQUENCY = {"type": "integer", "default": 3, "description": "Smallest frequency kept"}


class SocialTextAnalysisTool(_SocialTool):
    name = "social_text_analysis"
    module = "iramuteq"
    read_only = True
    description = ("Textometry of an IRaMuTeQ corpus (path or inline text), computed by CarlEgid's code: check "
                   "(format errors with line numbers, texts, variables), lexicon (occurrences, forms, hapax, top "
                   "forms), specificities of a variable's modalities (Lafon hypergeometric score + chi2), concordance "
                   "of a form, repeated segments. Word forms, no lemmatisation; changes nothing. Reinert classes: "
                   "social_reinert. Arguments per action: find_tools 'social_text_analysis <action>'.")
    operations = {
        "check": OperationSpec("Format check of the corpus", {"type": "object", "properties": CORPUS_SOURCE}),
        "lexicon": OperationSpec("Occurrences, forms, hapax, top forms", {"type": "object", "properties": {
            **CORPUS_SOURCE, "top": {"type": "integer", "default": 50, "description": "Forms listed"},
            "content_only": _CONTENT}}),
        "specificities": OperationSpec("Specific forms of each modality of a variable", {
            "type": "object", "properties": {
                **CORPUS_SOURCE, "variable": {"type": "string", "description": "The variable (without '*')"},
                "top": {"type": "integer", "default": 20, "description": "Forms listed per modality"},
                "min_frequency": _MIN_FREQUENCY, "content_only": _CONTENT}, "required": ["variable"]}),
        "concordance": OperationSpec("Contexts of a word form", {"type": "object", "properties": {
            **CORPUS_SOURCE, "form": {"type": "string", "description": "The word form"},
            "top": {"type": "integer", "default": 50, "description": "Contexts listed"}}, "required": ["form"]}),
        "segments": OperationSpec("Repeated segments", {"type": "object", "properties": {
            **CORPUS_SOURCE, "top": {"type": "integer", "default": 50, "description": "Segments listed"},
            "min_frequency": _MIN_FREQUENCY, "content_only": _CONTENT}}),
    }
    operation_key = "action"
    input_schema = flat_schema(operations, {"top": {
        "type": "integer", "description": "Items listed (unset: 50; specificities: 20 per modality)"}})
    annotations = OFFLINE_READ

    async def execute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.social_science import corpus as iramuteq
        from engine.domains.humanities.social_science import textstats

        source, _name = _corpus_source(arguments, context)
        action = str(arguments.get("action") or "")
        if action == "check":
            return ToolResult(_json(iramuteq.check(source)))
        parsed, issues = iramuteq.parse(source)
        if not parsed.texts:
            return ToolResult.failure("no '****' line: this is not an IRaMuTeQ corpus (use social_corpus to build one)")
        content = bool(arguments.get("content_only", True))
        top = int(arguments.get("top") or 0)
        if action == "lexicon":
            result = textstats.lexicon(parsed, top=top or 50, content_only=content)
        elif action == "specificities":
            result = textstats.specificities(parsed, str(arguments.get("variable") or "").lstrip("*"), top=top or 20,
                                             min_frequency=int(arguments.get("min_frequency") or 3),
                                             content_only=content)
        elif action == "concordance":
            result = textstats.concordance(parsed, str(arguments.get("form") or ""), limit=top or 50)
        elif action == "segments":
            result = textstats.repeated_segments(parsed, min_frequency=int(arguments.get("min_frequency") or 3),
                                                 top=top or 50, content_only=content)
        else:
            return ToolResult.failure("action: check | lexicon | specificities | concordance | segments")
        if issues:
            result["corpus_issues"] = len(issues)
        return ToolResult(_json(result))
