"""
Descriptions, input schemas, action catalogues and annotations of the clinical psychology tools
(engine/domains/humanities/psychology/tools/), kept apart so the tool module stays small. Every default, limit and
side effect stated here is the one tools.py, store.py, scales.py, criteria.py and reports.py apply.
"""

from __future__ import annotations

from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec

SCOPES = ("conversation", "transcripts", "questionnaires", "audio", "video", "photos")
NO_ARGUMENTS = {"type": "object", "properties": {}}
GATES = ("Needs the professional's declaration in this chat (psych_session declare) and a chat model that runs "
         "locally (refused with an online model).")
PER_ACTION = "Arguments per action: find_tools '{tool} <action>'."

CASE = {"type": "string", "description": "Case id (psych_session action=status lists the cases)"}
TRANSCRIPT = {"type": "string", "description": "Session transcript file: .txt / .md ('Name: words' lines), .srt / "
                                               ".vtt, .eaf (ELAN) or .docx"}
TEXT = {"type": "string", "description": "The session text instead of a file ('Name: words' lines; unlabelled text "
                                         "is one turn of an unnamed speaker)"}
SCALE = {"type": "string", "description": "Scale key: phq9, gad7, who5, audit, pcl5, asrs (case, spaces, '-' and "
                                          "'_' are ignored: 'PHQ-9' works)"}
STRINGS = {"type": "array", "items": {"type": "string"}}


def _strings(description: str) -> dict:
    return dict(STRINGS, description=description)


def flat_schema(operations: dict, required: list[str], shared: dict | None = None) -> dict:
    """A flat action tool: the action enum (required: run() has no default) and every operation's properties."""
    properties: dict = {}
    for spec in operations.values():
        properties.update(spec.args.get("properties") or {})
    properties.update(shared or {})
    action = {"type": "string", "enum": list(operations), "description": "What to do (see the description)"}
    return {"type": "object", "properties": {"action": action, **properties}, "required": ["action", *required]}


# Every tool of the agent runs offline: no network call anywhere in the psychology package or its helper
OFFLINE_READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True,
                               open_world_hint=False)
OFFLINE_APPEND = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                 open_world_hint=False)
# psych_session: delete_case removes a case from the store (to CarlEgid's trash); declare / decide / risk_review
# replace an earlier declaration / decision / review
OFFLINE_REPLACING = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False,
                                    open_world_hint=False)

# --------------------------------------------------------------------------- psych_reference
REFERENCE_DESCRIPTION = (
    "Clinical reference that touches no patient data and needs no professional declaration: scales (the scales "
    "psych_scale scores), items (a scale's patient-facing questions and options, no scoring), icd11 (category lookup "
    "by code prefix or title words, up to 25: the WHO release file in psychology.icd11_release when set, else a "
    "built-in subset of common mental-health codes), training_cases / training_case (fictional cases; reveal=true "
    "adds the answer key) and training_evaluate (ICD-11 code proposals, best first, checked against the key). Reads "
    "only, writes nothing. " + PER_ACTION.format(tool="psych_reference"))
REFERENCE_OPERATIONS = {
    "scales": OperationSpec("The scales: key, name, what they measure, item count, score range, licence",
                            NO_ARGUMENTS),
    "items": OperationSpec("A scale as the patient sees it: instruction, items, option labels", {
        "type": "object", "properties": {"scale": SCALE}, "required": ["scale"]}),
    "icd11": OperationSpec("ICD-11 categories by code prefix or title words (up to 25)", {
        "type": "object", "properties": {"query": {
            "type": "string", "default": "",
            "description": "A code prefix (e.g. '6A7') or words that must all appear in the title; empty: the first "
                           "25 categories"}}}),
    "training_cases": OperationSpec("The fictional training cases (id, title)", NO_ARGUMENTS),
    "training_case": OperationSpec("One fictional case: transcript and questionnaire answers", {
        "type": "object", "properties": {
            "training_case": {"type": "string", "description": "Training case id (from training_cases)"},
            "reveal": {"type": "boolean", "default": False, "description": "Also return the answer key"}},
        "required": ["training_case"]}),
    "training_evaluate": OperationSpec("Proposals against a training case's key: rank of the hit, scale totals", {
        "type": "object", "properties": {
            "training_case": {"type": "string", "description": "Training case id (from training_cases)"},
            "proposals": _strings("ICD-11 codes, best first (the first word of each entry is the code; a parent or "
                                  "child of the key's code counts)") | {"default": []}},
        "required": ["training_case"]}),
}
REFERENCE_SCHEMA = flat_schema(REFERENCE_OPERATIONS, [])

# --------------------------------------------------------------------------- psych_session
SESSION_DESCRIPTION = (
    "The clinical gates and the professional's decisions, kept encrypted on this computer (needs the cryptography "
    "package). status: this chat's declaration and the case list; declare: the professional's name, profession and "
    "optional registration for this chat (replaces an earlier one); consent: records the patient's informed consent "
    "and creates a case, or adds it to `case`; decide: the professional's decision on a proposed diagnosis (replaces "
    "an earlier one); risk_review: the professional's note on a risk flag (the flag stays); retention: cases past "
    "their retention (deletes nothing); delete_case: moves the case file to CarlEgid's trash (restorable); audit: the "
    "last 200 entries of the encrypted audit log. consent, decide, risk_review and delete_case ask the user first. "
    "Every action except status and declare needs the declaration; patient actions need a local chat model. "
    + PER_ACTION.format(tool="psych_session"))
_RETENTION = {"type": "integer", "default": 0,
              "description": "Days to keep the case, counted from its creation (0 or less: until the professional "
                             "deletes it). Replaces the case's retention, also when absent; nothing is deleted "
                             "automatically"}
SESSION_OPERATIONS = {
    "status": OperationSpec("Whether a professional declared in this chat; the cases (id, label, created, sessions, "
                            "open risk flags, retention) only once declared", NO_ARGUMENTS),
    "declare": OperationSpec("Record the professional's declaration for this chat (audited; replaces an earlier one)", {
        "type": "object", "properties": {
            "name": {"type": "string", "description": "The professional's name"},
            "profession": {"type": "string", "description": "e.g. psychologist, psychiatrist"},
            "registration": {"type": "string", "default": "", "description": "Registration number (optional)"}},
        "required": ["name", "profession"]}),
    "consent": OperationSpec("Record the patient's informed consent: a new case, or appended to `case` (earlier "
                             "consents stay in its history)", {
        "type": "object", "properties": {
            "scope": {"type": "array", "items": {"type": "string", "enum": list(SCOPES)},
                      "description": "What may be analysed (at least one)"},
            "case": {"type": "string", "description": "Existing case id to update (unset: a new case is created)"},
            "label": {"type": "string", "default": "case",
                      "description": "New case: a pseudonym, never the real name (first 60 characters kept)"},
            "how_kept": {"type": "string", "default": "encrypted on this computer, professional-only access",
                         "description": "How the data are kept, as told to the patient"},
            "retention_days": _RETENTION},
        "required": ["scope"]}),
    "decide": OperationSpec("Record the professional's decision on a PROPOSED diagnosis (replaces an earlier one)", {
        "type": "object", "properties": {
            "case": CASE,
            "proposal": {"type": "string", "description": "Proposal id (from psych_criteria propose)"},
            "decision": {"type": "string", "enum": ["confirmed", "corrected", "rejected"],
                         "description": "The professional's decision (never decided for them)"},
            "text": {"type": "string", "default": "", "description": "The professional's comment or correction"}},
        "required": ["case", "proposal", "decision"]}),
    "risk_review": OperationSpec("Record the professional's review of a risk flag (replaces an earlier review; the "
                                 "flag stays)", {
        "type": "object", "properties": {
            "case": CASE,
            "flag": {"type": "string", "description": "Risk flag id (from the alert, or psych_case summary)"},
            "text": {"type": "string", "description": "The professional's own review note"}},
        "required": ["case", "flag", "text"]}),
    "retention": OperationSpec("Cases kept longer than their retention (nothing is deleted)", NO_ARGUMENTS),
    "delete_case": OperationSpec("Move a case's encrypted file to CarlEgid's trash (restorable from the Trash view)", {
        "type": "object", "properties": {"case": CASE}, "required": ["case"]}),
    "audit": OperationSpec("The last 200 audit entries (time, action, chat, case, professional, short detail)",
                           NO_ARGUMENTS),
}
SESSION_SCHEMA = flat_schema(SESSION_OPERATIONS, [], {
    "case": {"type": "string", "description": "Case id (consent: the case to update; unset there: a new case)"},
    "text": {"type": "string", "description": "The professional's own note (decide: optional; risk_review: required)"}})

# --------------------------------------------------------------------------- psych_scale
SCALE_DESCRIPTION = (
    "Scores a validated screening scale (phq9, gad7, who5, audit, pcl5, asrs) with its published scoring and "
    "cut-offs, computed by CarlEgid's code: from answers (option indices) or from one respondent's row of a "
    "questionnaire export (path, columns, row). Unanswered items leave the total unset (no proration). With case "
    "(the consent must cover questionnaires) the result is appended to this chat's session of the encrypted case. "
    "Risk items answered (e.g. PHQ-9 item 9 above 0) give an alert with the configured emergency numbers and, with a "
    "case, a stored risk flag. A screening score is not a diagnosis; for the patient-facing questions use "
    "psych_reference items. " + GATES)
SCALE_SCHEMA = {"type": "object", "properties": {
    "scale": SCALE,
    "case": {"type": "string", "description": "Case id: store the result there (unset: scored, nothing stored)"},
    "answers": {"type": "array", "items": {"type": ["integer", "null"]},
                "description": "Option index per item in item order (0 = first option; -1 or null = not answered; "
                               "missing trailing items count as not answered)"},
    "path": {"type": "string", "description": "Instead of answers: a questionnaire export, CSV (delimiter detected, "
                                              "header row) or Excel .xlsx / .xlsm (first sheet)"},
    "columns": _strings("With path: the item columns in item order, one per item (cells: option label, index or "
                        "points)"),
    "row": {"type": "integer", "minimum": 0, "default": 0, "description": "With path: 0-based data row of the "
                                                                          "respondent"}},
    "required": ["scale"]}

# --------------------------------------------------------------------------- psych_criteria
CRITERIA_DESCRIPTION = (
    "Maps diagnostic criteria against a session and stores PROPOSED diagnoses in the encrypted case (the consent must "
    "cover transcripts when a transcript file is given, otherwise conversation). map: the model gives each "
    "criterion's status and quoted evidence; CarlEgid's code finds every quote verbatim as whole words (case, "
    "spacing, quote marks normalised) in the transcript or text, does not count quotes said only by "
    "clinician_speakers, applies the threshold rule and answers threshold reached / not reached / undetermined; the "
    "mapping is stored and the other speakers' turns are risk-screened (alert and stored flag on a match). propose: "
    "stores a PROPOSED diagnosis for the professional's psych_session decide. source dsm5tr is accepted only when "
    "psychology.dsm_file points to the professional's licensed copy. " + GATES + " "
    + PER_ACTION.format(tool="psych_criteria"))
_CRITERION = {"type": "object", "properties": {
    "id": {"type": ["string", "integer"], "description": "Criterion id, used by the rule (unset: C1, C2...)"},
    "text": {"type": "string", "description": "The criterion"},
    "status": {"type": "string", "enum": ["met", "not_met", "not_explored"], "default": "not_explored",
               "description": "The model's proposed status; met without a verified patient quote becomes "
                              "met_unverified"},
    "evidence": _strings("Verbatim quotes from the transcript (at least 3 characters each)"),
    "duration": {"type": ["string", "number"], "description": "How long it has been present, as reported"},
    "note": {"type": "string", "description": "A short note"}}}
_RULE = {"type": "object", "description": "The threshold rule (unset: criteria mapped only, no outcome)",
         "properties": {
             "min_met": {"type": "integer", "description": "At least this many verified met criteria"},
             "count_of": _strings("Criterion ids min_met counts among (unset: all)"),
             "required_all": _strings("Criterion ids that must all be met"),
             "required_any": _strings("Criterion ids of which at least one must be met"),
             "duration_required_weeks": {"type": "number", "description": "Minimum duration, weeks"},
             "duration_observed_weeks": {"type": "number", "description": "Observed duration, weeks (unset: open)"},
             "impairment_required": {"type": "boolean", "description": "Functional impairment is required"},
             "impairment_observed": {"type": "boolean", "description": "Functional impairment observed (unset: "
                                                                       "open)"}}}
CRITERIA_OPERATIONS = {
    "map": OperationSpec("Check each criterion's quotes in the transcript and apply the threshold rule; stored", {
        "type": "object", "properties": {
            "transcript": TRANSCRIPT, "text": TEXT,
            "criteria": {"type": "array", "items": _CRITERION, "description": "The criteria with status and quotes"},
            "rule": _RULE,
            "clinician_speakers": _strings("Speaker names of the clinicians: their quotes are not the patient's "
                                           "evidence and their turns are not risk-screened")}}),
    "propose": OperationSpec("Store a PROPOSED diagnosis pending the professional's decision (needs code or title)", {
        "type": "object", "properties": {
            "code": {"type": "string", "description": "Category code, e.g. 6A70"},
            "title": {"type": "string", "description": "Category title"},
            "confidence": {"type": "string", "enum": ["low", "moderate", "high"], "default": "low",
                           "description": "The model's confidence"},
            "uncertainty": _strings("Main sources of uncertainty"),
            "differentials": _strings("Differential diagnoses to consider"),
            "explore_next": _strings("What to explore in the next session"),
            "mapping": {"type": "string", "description": "Id of the stored mapping the proposal rests on"}}}),
}
CRITERIA_SCHEMA = flat_schema(CRITERIA_OPERATIONS, ["case"], {
    "case": CASE,
    "source": {"type": "string", "enum": ["icd11", "dsm5tr"], "default": "icd11",
               "description": "Classification: ICD-11 (WHO), or DSM-5-TR only from psychology.dsm_file"}})

# --------------------------------------------------------------------------- psych_risk
RISK_DESCRIPTION = (
    "Screens a session transcript (path) or text for phrases of suicide, self-harm, harm to others and command "
    "hallucinations with an over-inclusive Italian / English phrase list (negations are not removed): an alert for "
    "the professional with the configured emergency numbers, never a risk assessment. With case (the consent must "
    "cover transcripts for a file, otherwise conversation) a match is stored as a risk flag in this chat's session "
    "until psych_session risk_review records the professional's review; without case nothing is stored. "
    + GATES)
RISK_SCHEMA = {"type": "object", "properties": {
    "case": {"type": "string", "description": "Case id: store a flag there on a match (unset: nothing stored)"},
    "transcript": TRANSCRIPT, "text": TEXT,
    "speakers": _strings("Screen only these speakers' turns (names, case ignored; unset: everyone)")}}

# --------------------------------------------------------------------------- psych_observe
OBSERVE_DESCRIPTION = (
    "Measurable behaviour descriptors from a session recording, computed offline by CarlEgid's code and stored in "
    "the encrypted case (the consent must cover video and / or audio). Video: landmarks from MediaPipe in a sandboxed "
    "helper without network (needs opencv and mediapipe), then activity, rhythmic movements, time stamps of sudden "
    "brief movements to review, head-toward-camera share, facial movement range. Audio (WAV; other formats converted "
    "with FFmpeg): speaking share, pauses, speech rate (from words), pitch and loudness with Praat (parselmouth) when "
    "installed. Optional programs: availability in doctor / capability discovery. Temporary files stay in "
    "CarlEgid's scratch and are removed. Descriptors, not emotions or a diagnosis. " + GATES)
OBSERVE_SCHEMA = {"type": "object", "properties": {
    "case": CASE,
    "path": {"type": "string", "description": "The recording: video .mp4 .mov .mkv .avi .webm .m4v or audio .wav "
                                              ".mp3 .m4a .flac .ogg .opus .aac"},
    "media": {"type": "string", "enum": ["auto", "video", "audio", "both"], "default": "auto",
              "description": "What to measure (auto: from the file extension; both: the video and its sound track)"},
    "words": {"type": "integer", "description": "Word count of the session transcript, for the speech rate "
                                                "(unset or 0: no rate)"}},
    "required": ["case", "path"]}

# --------------------------------------------------------------------------- psych_case
CASE_DESCRIPTION = (
    "Case outputs for the professional from the encrypted case store: summary (the case, its latest consent and "
    "every session, returned only), trend (scale totals across sessions plus an SVG chart), report (a DRAFT to "
    "review and sign: the agent's sections plus the stored scales, proposals with decisions and risk flags, as "
    "Markdown or DOCX; DOCX needs python-docx), export research (an anonymised CSV of the scale totals of every "
    "case: random case codes, relative days, no labels, dates or free text) and export fhir (a FHIR R4 Bundle JSON "
    "of the case's scale totals, Observations with status preliminary). Files are new, NOT encrypted, in the chat's "
    "outputs folder (a numbered name instead of overwriting); reports and exports are audited. " + GATES + " "
    + PER_ACTION.format(tool="psych_case"))
CASE_OPERATIONS = {
    "summary": OperationSpec("The case, its latest consent and every session (nothing written)", {
        "type": "object", "properties": {"case": CASE}, "required": ["case"]}),
    "trend": OperationSpec("Scale totals across sessions and a new SVG chart in the outputs folder", {
        "type": "object", "properties": {"case": CASE}, "required": ["case"]}),
    "report": OperationSpec("A DRAFT report as a new Markdown or DOCX file in the outputs folder", {
        "type": "object", "properties": {
            "case": CASE,
            "kind": {"type": "string", "enum": ["formulation", "record", "referral"], "default": "formulation",
                     "description": "Case formulation, clinical record or referral letter"},
            "sections": {"type": "object", "additionalProperties": {"type": "string"},
                         "description": "The narrative sections the agent wrote, {heading: text}, in order"},
            "format": {"type": "string", "enum": ["md", "docx"], "default": "md", "description": "File format"}},
        "required": ["case"]}),
    "export": OperationSpec("research: anonymised CSV of every case; fhir: FHIR R4 Bundle JSON of one case", {
        "type": "object", "properties": {
            "export": {"type": "string", "enum": ["research", "fhir"], "description": "Which export"},
            "case": {"type": "string", "description": "Case id (fhir only; research covers every case)"}},
        "required": ["export"]}),
}
CASE_SCHEMA = flat_schema(CASE_OPERATIONS, [], {
    "case": {"type": "string", "description": "Case id (every action but export research)"}})
