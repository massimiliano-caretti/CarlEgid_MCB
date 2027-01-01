"""
Clinical psychology support for a qualified professional (the "psychology" domain agent,
engine/domains/humanities/psychology/agent.py; its tools are in engine/domains/humanities/psychology/tools/).

The professional reads and decides: everything here produces PROPOSALS and MEASURES for them, never a diagnosis for
the patient. The pieces, each unit-testable alone:

  scales.py        validated free scales (PHQ-9, GAD-7, WHO-5, AUDIT, PCL-5, ASRS v1.1 screener): items, scoring with the
                   published cut-offs and citations, risk items flagged; answers from a call or a questionnaire export
  criteria.py      ICD-11 codes / titles (built-in subset + the WHO release file the user loads), criteria mapping:
                   every quoted piece of evidence is checked VERBATIM against the transcript, then the threshold rule
                   (count, required criteria, duration, impairment) is applied by code
  risk.py          risk screen of transcripts and notes (suicide, self-harm, harm to others, command hallucinations):
                   over-inclusive on purpose, an alert for the professional with the emergency numbers; never closed by
                   the agent
  observation.py   measurable behaviour from body / face landmarks and from the voice: activity, periodic (repetitive)
                   movements, sudden brief movements, head orientation toward the camera, facial movement range, pauses
                   and speaking share; each value with its limits, never "emotion reading"
  transcripts.py   session transcripts (TXT / Markdown / SRT / VTT / ELAN .eaf / DOCX) as speaker turns
  store.py         the case store: one ENCRYPTED file per case (AES-256-GCM), the professional's declarations, an
                   encrypted audit log; per CarlEgid user, on this computer only
  reports.py       drafts for the professional (formulation, clinical record, referral letter: Markdown / DOCX), the
                   longitudinal trend (SVG chart), the anonymised research export (CSV for the social-science agent)
                   and a FHIR Bundle of the scale scores
  training.py      fictional cases with known answers: training mode for students and the accuracy check before use
"""

SUPPORT_NOTE = ("Decision support for a qualified professional: it supports and does not replace the professional's "
                "clinical judgement. Proposals only, to be confirmed, corrected or rejected by the professional; never "
                "shown to the patient.")
LEGAL_NOTE = ("Legal note: in the EU a diagnostic tool can fall under the Medical Device Regulation (EU 2017/745) and "
              "the AI Act (high-risk use; emotion recognition is banned in workplaces and schools). CarlEgid is not a "
              "certified medical device: the professional remains fully responsible for every assessment, diagnosis "
              "and decision, and for the patient's informed consent.")
