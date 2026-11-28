"""
Translation & localisation (the "translation" domain agent, engine/domains/humanities/translation/agent.py).

  units.py         the segment model shared by every format (Unit, Catalogue) and the draft marking
  placeholders.py  placeholders, tags and escapes found, protected for machine translation and checked afterwards
  formats.py       localisation files: XLIFF 1.2 / 2.x (+ .sdlxliff / .mqxliff read), PO / POT / MO, Qt .ts,
                   Android strings.xml, iOS .strings / .xcstrings, JSON / YAML / .properties
  documents.py     documents translated through their XML (DOCX / ODT / PPTX / XLSX) and subtitles (SRT / VTT)
  memory.py        translation memories (SQLite, TMX in / out, fuzzy match scores, bilingual import, alignment)
  terms.py         term bases (SQLite, TBX and CSV glossaries in / out, term lookup in a segment)
  qa.py            QA checks (placeholders, tags, numbers, untranslated, terminology, length, spaces, punctuation
                   per language, consistency, back-translation spot check), CarlEgid's own catalogues
  mt.py            local machine translation drafts (Argos Translate, OPUS-MT through CTranslate2) when installed

Every number, score and check is computed here, never written by the model; machine and model translations are
always marked as drafts to review.
"""
