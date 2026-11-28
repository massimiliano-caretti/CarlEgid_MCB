"""The WritingProofreadTool tool."""

from __future__ import annotations

from pathlib import Path

from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.arts.writing import tool_schemas as schemas

from engine.domains.arts.writing.tools.common import _ReadTool, _agent, _json, _manuscript, writing_settings


class WritingProofreadTool(_ReadTool):
    name = "writing_proofread"
    description = schemas.PROOFREAD_DESCRIPTION
    input_schema = schemas.PROOFREAD

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.framework import dependencies
        from engine.core.platform.program_paths import which
        from engine.domains.arts.writing import proofing
        from engine.domains.arts.writing.text import guess_language

        manuscript = _manuscript(arguments, context)
        text = manuscript.text
        language = str(arguments.get("language") or guess_language(text) or "")
        raw_checks = arguments.get("checks")
        if isinstance(raw_checks, str):                 # "grammar" or "style, spelling": names, not letters
            raw_checks = raw_checks.replace(",", " ").split()
        checks = {str(check).strip().lower() for check in raw_checks or ()} or {"style", "grammar", "spelling"}
        settings = writing_settings(context)
        findings, notes = [], []
        if "style" in checks:
            findings += proofing.style_findings(text, language, settings.long_sentence_words)
        agent = _agent()
        by_key = {dep.key: dep for dep in agent.dependencies}
        if "grammar" in checks:
            command = proofing.find_languagetool(settings.languagetool_jar)
            if command:
                try:
                    findings += proofing.languagetool_check(text, language, command)
                    notes.append("grammar: LanguageTool (" + Path(command[-1]).name + ")")
                except ValueError as exc:
                    notes.append(f"grammar: LanguageTool failed: {exc}")
            else:
                wanted = [d for d in agent.dependencies if d.key.startswith("languagetool")
                          and dependencies.applies(d)]
                notes += [dependencies.missing_message(d) for d in wanted[:1]]
        if "spelling" in checks:
            program = which("hunspell")
            dictionary = proofing.find_dictionary(language or "it")
            if program and dictionary:
                try:
                    findings += proofing.hunspell_check(text, dictionary, str(program))
                    notes.append(f"spelling: Hunspell ({dictionary.stem})")
                except ValueError as exc:
                    notes.append(f"spelling: Hunspell failed: {exc}")
            elif dependencies.applies(by_key["hunspell"]):
                dictionaries = [d for d in agent.dependencies if d.key.startswith("hunspell_it")
                                and dependencies.applies(d)]
                missing = by_key["hunspell"] if not program else (dictionaries[0] if dictionaries else None)
                notes.append(dependencies.missing_message(missing) if missing else
                             f"spelling: no Hunspell dictionary for {language or 'it'} on this computer")
            else:
                notes.append("spelling: on this OS the spelling check comes from LanguageTool (grammar check)")
        result = {"language": language or "unknown", "findings": [f.to_dict() for f in findings[:300]],
                  "counts": {}, "notes": notes}
        for finding in findings:
            result["counts"][finding.source] = result["counts"].get(finding.source, 0) + 1
        return ToolResult(_json(result))
