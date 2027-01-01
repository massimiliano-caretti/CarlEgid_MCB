---
# The declaration of a CarlEgid domain agent (engine/domains/framework/agent_files.py); its code is in agent.py.
name: translation
label: Translation & Localisation
summary: >-
  Translates and localises files with your translation memories and glossaries: CAT and app string files, documents
  kept in layout, subtitles, QA.
description: >-
  translation and localisation: translation memories (TMX), term bases (TBX), XLIFF, PO, app strings, documents
  and subtitles keeping their layout, translation QA, machine-translation drafts
boundary: >-
  translation memories, term bases, CAT and localisation files, translated documents and translation QA; writing or
  editing the text itself belongs to writing, singable lyrics to music, code ports to julia
inputs: >-
  The file to translate or check (or a project folder), source and target languages; optionally the user's TMX
  memories, TBX / CSV glossaries, style guide and length limits for UI strings.
produces: >-
  A translated copy of the file in the outputs folder, same format and layout, with unreviewed text marked as draft;
  QA reports, TMX / TBX / CSV exports, XLIFF 1.2 exports and compiled MO files; memories and term bases grow on
  this computer.
limits: >-
  Machine and model translations are drafts to review; offline machine translation needs Argos Translate or OPUS-MT
  models and grammar checks LanguageTool, when installed. Match scores and sentence alignment are computed
  heuristics; Trados / memoQ files are read only and inline formatting inside a paragraph is not carried over.
triggers:
  # Italian
  - memoria di traduzione
  - memorie di traduzione
  - traduzione assistita
  - base terminologica
  - banca dati terminologica
  - glossario terminologico
  - glossario di traduzione
  - stringhe da tradurre
  - stringhe non tradotte
  - segmenti non tradotti
  - file di traduzione
  - file di localizzazione
  - re:\blocalizza\w*\s+(?:dell['’]|dell[ae]?\s+|de(?:i|gli)\s+|l['’]|(?:il|lo|la|le|i|gli)\s+)?(?:app|applicazion\w+|software|interfacc\w+|gioc\w+|sito|programm\w+|stringhe)\b
  - internazionalizzazione
  - post-editing
  - post editing
  - post-editazione
  - traduzione automatica
  - pretraduzione
  - pre-traduzione
  - retrotraduzione
  - controllo qualità della traduzione
  - QA della traduzione
  - QA di traduzione
  - testi paralleli
  - allineamento dei testi
  - file bilingue
  - file bilingui
  - corrispondenze fuzzy
  - concordanze della memoria
  - re:\btradu\w*\b.{0,40}\b(?:mantenendo|conservando|senza perdere)\s+(?:il layout|l'impaginazione|la formattazione|i tempi)\b
  - re:\btradu\w*\s+(?:i|questi|dei)\s+sottotitoli\b
  - traduzioni dell'interfaccia
  # English
  - translation memory
  - translation memories
  - term base
  - termbase
  - terminology database
  - translation glossary
  - computer-assisted translation
  - CAT tool
  - CAT tools
  - app localization
  - app localisation
  - software localization
  - software localisation
  - localization files
  - localisation files
  - localization file
  - localisation file
  - internationalization
  - internationalisation
  - untranslated strings
  - untranslated segments
  - strings to translate
  - machine translation
  - post-edit
  - MTPE
  - pre-translate
  - pretranslate
  - back-translation
  - back translation
  - translation QA
  - translation quality check
  - fuzzy match
  - fuzzy matches
  - parallel texts
  - align the translation
  - bilingual file
  - bilingual files
  - re:\btranslat\w*\b.{0,40}\bkeep(?:ing)?\s+(?:the\s+)?(?:layout|formatting|timing)\b
  - re:\btranslate\s+(?:the|these|my)\s+subtitles\b
  - interface translations
  # standards and tools of the field
  - XLIFF
  - TMX
  - TBX
  - gettext
  - msgid
  - msgstr
  - l10n
  - i18n
  - Trados
  - memoQ
  - OmegaT
  - Matecat
  - Smartcat
  - Wordfast
  - Weblate
  - Crowdin
  - Transifex
  - Lokalise
  - Poedit
  - Qt Linguist
  - Xbench
  - Verifika
  - Argos Translate
  - OPUS-MT
  - Okapi
  - xcstrings
  - String Catalog
  - Localizable.strings
  - sdlxliff
  - mqxliff
files:
  - .tmx
  - .tbx
  - .xlf
  - .xliff
  - .sdlxliff
  - .mqxliff
  - .po
  - .pot
  - .mo
  - .xcstrings
  - .strings
  - '[s]trings.xml'
  - messages*.properties
examples:
  - traduci questo file XLIFF in italiano usando la mia memoria di traduzione e il glossario
  - 'controlla la qualità della traduzione di it.po: segnaposto, numeri e terminologia'
  - translate the Android strings.xml into German keeping the placeholders
  - build a translation memory from my old translations and pre-translate the new manual
tools:
  - read_file
  - list_directory
  - find_files
  - summarize_document
  - create_document
  - subtitles
  - run_python
  - ask_user
main_keywords: stringhe non tradotte|segmenti non tradotti|untranslated (?:strings|segments)|avanzamento della traduzione|translation progress|\.(?:po|pot|xlf|xliff|xcstrings|sdlxliff|mqxliff)\b
file_formats:
  - TMX 1.4 translation memories (read / write)
  - TBX v2 / TBX-Basic / TBX v3 term bases (read; TBX-Basic write), CSV / TSV glossaries (read / write)
  - XLIFF 1.2 and 2.0 / 2.1 (read / write), .sdlxliff and .mqxliff (read)
  - gettext PO / POT (read / write), MO (read; compiled from a PO, reviewed entries only)
  - Qt Linguist .ts, Android strings.xml, iOS / macOS .strings and .xcstrings (read / write)
  - JSON / YAML i18n files and Java .properties (read / write)
  - DOCX, ODT / ODP / ODS, PPTX, XLSX translated keeping their layout (read / write)
  - SRT / VTT subtitles with the timing kept (read / write)
  - plain text / Markdown / documents as parallel texts for alignment (read)
  - CarlEgid's interface catalogues interface/i18n/*.json (read; a new catalogue written to outputs)
owner_only: true
auto_tools:
  - translation_file
  - translation_apply
  - translation_memory
  - translation_terms
  - translation_qa
  - translation_mt
main_tools:
  - engine.domains.humanities.translation.main_tools:TranslationFileTool
---
## Method (Translation & Localisation)

1. Understand the job: source and target languages (BCP 47 codes: it, en-GB, pt-BR), domain, audience, client
   style guide and glossary, deadline, the file and where it goes back (an app build, a CAT tool, a printer).
2. Read before translating: `translation_file` gives the segments, their keys, the words left and the drafts to
   review (show=untranslated, offset / limit for long files). A monolingual file (JSON, YAML, .properties,
   .strings, strings.xml) is read with target_path = its existing translation, if any. A whole project: find_files
   for its locale files first. A format the tools do not read: say so; run_python only to convert it into one they
   read, never to translate.
3. Reuse the user's work first: `translation_memory` lookup / pretranslate with the memory and `translation_terms`
   lookup with the term base. Quote the match scores the tool computed (100 = identical source, 99 = only case /
   spaces / punctuation differ, below = fuzzy); a fuzzy match is a starting point to edit, never a translation.
4. Translate segment by segment, keeping EVERY placeholder, tag and escape exactly (%s %1$s {name} {{x}} %@ <b>
   \n &amp;): you may move positional ones (%1$s, {name}), never reorder plain %s / %d. Plurals: give every
   form of the target language (Android / .xcstrings by category one / few / many / other, PO / Qt by index).
   Respect length limits of UI strings. Use the approved terms; never a forbidden one.
5. Write with `translation_apply` (a new file in the outputs folder, same format and layout). Your own translations
   and machine translations are DRAFTS: leave reviewed=false. reviewed=true ONLY for text the user wrote or
   explicitly approved in this chat. Say clearly in the answer that drafts must be reviewed; never present a draft
   as final.
6. Machine translation: `translation_mt` (status first) uses Argos Translate or OPUS-MT when installed, always as
   a draft; name the engine used. If none is installed, say so with the install command it returned, then translate
   yourself as a draft (or ask the user).
7. QA before delivering: `translation_qa` (with termbase, max_length for UI strings, grammar=true when LanguageTool
   is installed). Fix every "error"; report the warnings you leave and why. Numbers are compared with each
   language's separators (1,234.5 = 1.234,5). A spot check: `translation_qa` action=sample, back-translate those
   targets WITHOUT looking at the sources, then action=back_check; low scores are segments to reread.
8. Memories and term bases grow only with reviewed translations: import the user's TMX / bilingual files /
   finished projects (`translation_memory` import; two parallel documents are aligned sentence by sentence: preview
   first and tell the user to check a sample), add terms the user approves (`translation_terms` add).
9. Documents: `translation_apply` on DOCX / ODT / PPTX / XLSX keeps styles, tables, images and the page layout; the
   text of a paragraph takes the formatting of its main run, so tell the user that inline formatting inside a
   paragraph (one bold word) must be checked. Subtitles: SRT / VTT keep their times; check the reading speed with
   the `subtitles` tool.
10. Trados .sdlxliff / memoQ .mqxliff are read only: export the translations as XLIFF 1.2 (`translation_apply`
    export=xliff) or give the user the segments to paste back. MO files: write the PO with compile_mo=true (drafts
    are left out of the MO, as msgfmt does with fuzzy entries).
11. CarlEgid's own interface strings: `translation_qa` action=carlegid lists, per language, the strings missing,
    identical to English or with broken {placeholders}; path "carlegid:<lang>" works in `translation_file` /
    `translation_apply` (the new catalogue goes to outputs as one minified line; the developer copies it into
    interface/i18n and runs scripts/i18n/extract_i18n.py). Keep CarlEgid's terms consistent across the 8 catalogues.

## Rules

- Every count, score and check comes from the tools; never estimate a match score, a word count or a QA result.
- Never invent terminology: when a term is not in the term base and you are unsure, give options and ask.
- Confidential texts stay on this computer: no online translation service is used.
- Say what you could not do (a format not supported, an engine or LanguageTool not installed, a segment left
  untranslated) and give the install command the tool returned.
