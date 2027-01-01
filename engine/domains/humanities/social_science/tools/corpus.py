"""The SocialCorpusTool tool."""

from __future__ import annotations

import json
from pathlib import Path

from engine.core.platform.os_support import write_private_text
from engine.tools.framework.base import ToolContext, ToolResult

from engine.tools.framework.operations import OperationSpec

from engine.domains.humanities.social_science.tools.common import (
    CORPUS_SOURCE,
    OFFLINE_WRITE,
    TABLE_PATH,
    flat_schema,
    name_list,
    _SocialTool,
    _corpus_source,
    _existing,
    _json,
    _names,
    _outputs,
    _read_text,
)


def _document_text(path: Path) -> str:
    if path.suffix.lower() in (".txt", ".md", ".srt", ".vtt", ".csv"):
        return _read_text(path)
    from engine.knowledge.loaders.documents import load_document

    return "\n".join(section.text for section in load_document(path))


class SocialCorpusTool(_SocialTool):
    name = "social_corpus"
    module = "iramuteq"
    description = ("Builds an IRaMuTeQ corpus as a NEW .txt in the outputs folder (sources unchanged) and checks "
                   "its format: from_table (a text column + variable columns of a data table), from_documents (one "
                   "text per file, *doc_ variable), from_transcript ('Name: words' lines, also SRT / VTT; one text per "
                   "turn or per speaker, *speaker_), clean (removes '*', makes apostrophes and quotes plain), "
                   "anonymise (given names -> stable pseudonyms, e-mails and phone numbers masked; the mapping goes "
                   "to a separate file readable only by the user). Arguments per action: find_tools "
                   "'social_corpus <action>'.")
    path_arguments = ("path", "paths")
    operations = {
        "from_table": OperationSpec("One text per row of a table", {"type": "object", "properties": {
            "path": TABLE_PATH, "text_column": {"type": "string", "description": "The column holding the texts"},
            "variables": name_list("Columns written as starred variables")}, "required": ["path", "text_column"]}),
        "from_documents": OperationSpec("One text per document", {"type": "object", "properties": {
            "paths": name_list("The documents (.txt, .md, .srt, .vtt, .csv, or a document format CarlEgid reads)")},
            "required": ["paths"]}),
        "from_transcript": OperationSpec("Texts from a transcript with speakers", {"type": "object", "properties": {
            "path": {"type": "string", "description": "The transcript file"},
            "text": {"type": "string", "description": "The transcript itself, instead of a path"},
            "per": {"type": "string", "enum": ["turn", "speaker"], "default": "turn",
                    "description": "One text per turn or per speaker"},
            "extra": {"type": "object", "additionalProperties": {"type": ["string", "number"]},
                      "description": "Fixed variables of every text, e.g. {\"interview\": \"03\"}"},
            "skip_speakers": name_list("Speakers left out, e.g. the interviewer")}}),
        "clean": OperationSpec("A cleaned copy of a corpus", {"type": "object", "properties": CORPUS_SOURCE}),
        "anonymise": OperationSpec("A pseudonymised copy of a corpus + the private mapping file", {
            "type": "object", "properties": {
                **CORPUS_SOURCE, "names": name_list("Real names to replace (whole words, any case)"),
                "prefix": {"type": "string", "default": "Person", "description": "Pseudonym prefix"}}}),
    }
    operation_key = "action"
    input_schema = flat_schema(operations, {"path": {
        "type": "string", "description": "The source: a data table (from_table), a transcript (from_transcript) or "
                                         "an IRaMuTeQ corpus (clean, anonymise)"}})
    annotations = OFFLINE_WRITE

    async def execute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.social_science import corpus as iramuteq
        from engine.domains.humanities.social_science import data

        action = str(arguments.get("action") or "")
        mapping_file = None
        if action == "from_table":
            source = _existing(arguments, context)
            dataset = await data.load(source, context, labels=True)
            column = str(arguments.get("text_column") or "")
            if column not in dataset.columns:
                return ToolResult.failure(f"text_column {column!r} not in the table: {', '.join(dataset.columns)}")
            variables = _names(arguments.get("variables"))
            unknown = [n for n in variables if n not in dataset.columns]
            if unknown:
                return ToolResult.failure(f"unknown variables: {', '.join(unknown)}")
            text = iramuteq.write(iramuteq.from_rows(dataset.row_dicts(), column, variables))
            stem = f"{source.stem}_corpus"
        elif action == "from_documents":
            paths = [_existing({"p": p}, context, "p") for p in _names(arguments.get("paths"))]
            if not paths:
                return ToolResult.failure("give paths (the documents)")
            documents = [(path.stem, _document_text(path)) for path in paths]
            text = iramuteq.write(iramuteq.from_documents(documents))
            stem = "documents_corpus"
        elif action == "from_transcript":
            source_text, name = _corpus_source(arguments, context)
            built = iramuteq.from_transcript(source_text, per=str(arguments.get("per") or "turn"),
                                             extra=arguments.get("extra") or {},
                                             skip_speakers=_names(arguments.get("skip_speakers")))
            if not built.texts:
                return ToolResult.failure("no 'Name: words' turn found in the transcript")
            text, stem = iramuteq.write(built), f"{name}_corpus"
        elif action == "clean":
            source_text, name = _corpus_source(arguments, context)
            parsed, _issues = iramuteq.parse(source_text)
            for item in parsed.texts:
                item.body = iramuteq.clean_body(item.body)
            text, stem = iramuteq.write(parsed), f"{name}_clean"
        elif action == "anonymise":
            names = _names(arguments.get("names"))
            source_text, name = _corpus_source(arguments, context)
            text, mapping = iramuteq.anonymise(source_text, names, prefix=str(arguments.get("prefix") or "Person"))
            stem = f"{name}_anonymised"
            mapping_file = _outputs(context, f"{name}_pseudonyms_PRIVATE", ".json")
            write_private_text(mapping_file, json.dumps(mapping, ensure_ascii=False, indent=1))   # real names
        else:
            return ToolResult.failure("action: from_table | from_documents | from_transcript | clean | anonymise")
        out = _outputs(context, stem, ".txt")
        out.write_text(text, encoding="utf-8")
        report = iramuteq.check(text)
        summary = {"written": str(out), "texts": report["texts"], "words": report["words"],
                   "variables": report["variables"], "valid": report["valid"], "issues": report["issues"][:20]}
        if mapping_file:
            summary["mapping"] = (f"{mapping_file} (pseudonym -> real name; readable only by the user: keep it apart "
                                  "from the corpus, never share it)")
            summary["replaced"] = len(mapping)
        return ToolResult(_json(summary), files=[out])
