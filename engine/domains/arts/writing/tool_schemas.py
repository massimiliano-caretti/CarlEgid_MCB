"""
Descriptions and input schemas of the writing agent's tools (engine/domains/arts/writing/tools/) and the operation
catalogue of writing_print. Every default, bound and enum here is the one the tool's run() applies (checked against
the code).
"""

from __future__ import annotations

from engine.tools.framework.operations import OperationSpec

SOURCE_PROPERTIES = {
    "path": {"type": "string", "description": "File or project to read: .md / .txt / .fountain, a document (.docx, "
                                              ".odt, .rtf, .epub, .pdf...), a Scrivener project (.scriv / .scrivx), "
                                              "a Manuskript .msk, a novelWriter folder or nwProject.nwx"},
    "text": {"type": "string", "description": "The text itself, instead of a path (ignored when path is given; "
                                              "chapters split at headings or lines such as 'Chapter 3'; at most "
                                              "2,000,000 characters)"},
}
LANGUAGE_GUESSED = ("Language code: 'it' or 'en' (other codes are accepted); guessed from the text when omitted "
                    "(a text under 20 words, or without a clear majority, counts as unknown)")

READABILITY = {"type": "object", "properties": {
    **SOURCE_PROPERTIES,
    "language": {"type": "string", "description": LANGUAGE_GUESSED + ". 'it' gives GULPEASE, 'en' Flesch + "
                                                                     "Flesch-Kincaid, any language LIX"},
    "per_chapter": {"type": "boolean", "default": True,
                    "description": "Also the indexes of each chapter (when there is more than one)"}},
    "required": []}

STATS = {"type": "object", "properties": {
    **SOURCE_PROPERTIES,
    "target_words": {"type": "integer", "minimum": 0,
                     "description": "Word target of the writing goal (words); 0 or omitted = no goal in the result"},
    "deadline": {"type": "string", "format": "date",
                 "description": "Deadline of the goal, YYYY-MM-DD (used with target_words: words per day needed, "
                               "today and the deadline both counted)"},
    "reading_wpm": {"type": "integer",
                    "description": "Reading speed in words per minute for the reading time; 0 or omitted: the "
                                   "writing.reading_wpm setting (230 unless the user changed it); a negative "
                                   "value counts as 1"}},
    "required": []}

MANUSCRIPT = {"type": "object", "properties": {
    "path": SOURCE_PROPERTIES["path"],
    "chapter": {"type": "integer", "minimum": 0,
                "description": "1-based chapter number: return that chapter's text instead of the outline (0 or "
                               "omitted: the outline; a number past the last chapter is refused)"}},
    "required": ["path"]}

CONTINUITY = {"type": "object", "properties": {
    **SOURCE_PROPERTIES,
    "day_first": {"type": "boolean", "default": True,
                  "description": "Numeric dates such as 03/04/2025 are day/month/year (false: month/day/year)"}},
    "required": []}

PROOFREAD = {"type": "object", "properties": {
    **SOURCE_PROPERTIES,
    "language": {"type": "string", "description": LANGUAGE_GUESSED + ". Picks the style rules, the LanguageTool "
                                                                     "language and the Hunspell dictionary"},
    "checks": {"anyOf": [{"type": "array", "items": {"type": "string", "enum": ["style", "grammar", "spelling"]}},
                         {"type": "string"}],
               "description": "Which checks to run: a list of style, grammar, spelling, or one string of these "
                              "names separated by commas / spaces; omitted or empty = all three"}},
    "required": []}

HEADLINES = {"type": "object", "properties": {
    "variants": {"type": "array", "items": {"type": "string"}, "minItems": 1,
                 "description": "The headline / title variants to compare (blank ones are skipped)"},
    "keyword": {"type": "string",
                "description": "Keyword each variant should contain (case-insensitive); its position is reported"},
    "limit": {"type": "integer", "minimum": 0,
              "description": "Length limit in characters; 0 or omitted: the writing.headline_limit setting (60 "
                             "unless the user changed it: the length search results show in full)"},
    "news": {"type": "boolean", "default": False,
             "description": "Also the news / crime-reporting checks: wording that presumes guilt, labels that "
                            "identify minors or victims"}},
    "required": ["variants"]}

TRANSCRIPT = {"type": "object", "properties": {
    "path": {"type": "string", "description": "The transcript: .srt, .vtt or a text file with 'Name:' turns "
                                              "(at most 20 MB)"},
    "rename": {"type": "object", "additionalProperties": {"type": "string"},
               "description": "Speaker labels mapped to names, e.g. {\"SPEAKER_00\": \"Interviewer\"}"},
    "interviewer": {"type": "string",
                    "description": "Speaker whose turns become the questions in qa style (the label or its new "
                                   "name); when omitted the first speaker"},
    "style": {"type": "string", "enum": ["qa", "script"], "default": "qa",
              "description": "qa = **Q:** / **A (name):** paragraphs; script = NAME: text lines"},
    "clean": {"type": "boolean", "default": False,
              "description": "Remove hesitations (ehm, um, uh...) and stutters; false keeps the words verbatim"},
    "merge": {"type": "boolean", "default": True,
              "description": "Join consecutive turns of the same speaker"},
    "timestamps": {"type": "boolean", "default": True,
                   "description": "Put each turn's start time [hh:mm:ss] when the source has it"},
    "title": {"type": "string", "description": "Heading written at the top of the file (none when omitted)"}},
    "required": ["path"]}

CONVERT = {"type": "object", "properties": {
    "path": {"type": "string", "description": "The document to convert (not changed)"},
    "to": {"type": "string", "description": "Target file extension, e.g. docx, epub, pdf, mobi, md (a leading dot "
                                            "and any case are accepted)"},
    "via": {"type": "string", "enum": ["auto", "pandoc", "libreoffice", "calibre"], "default": "auto",
            "description": "Program to use; auto picks one that can do the conversion and is installed"}},
    "required": ["path", "to"]}

EPUB = {"type": "object", "properties": {
    "path": {"type": "string", "description": "The manuscript: Markdown / text file, document, Scrivener / "
                                              "Manuskript / novelWriter project (each chapter becomes one XHTML file)"},
    "title": {"type": "string", "description": "Book title; when omitted the manuscript's own title"},
    "author": {"type": "string", "description": "Author name (dc:creator)"},
    "language": {"type": "string", "default": "it", "description": "Language tag of the book, e.g. it, en, en-GB"},
    "isbn": {"type": "string", "description": "ISBN-10 or ISBN-13 (hyphens / spaces allowed): check digit verified, "
                                              "stored as urn:isbn ISBN-13; omitted = a urn:uuid identifier"},
    "publisher": {"type": "string", "description": "Publisher name (dc:publisher)"},
    "date": {"type": "string", "description": "Publication date YYYY or YYYY-MM-DD (dc:date)"},
    "description": {"type": "string", "description": "Blurb (dc:description)"},
    "rights": {"type": "string", "description": "Rights statement, e.g. '© 2026 Name' (dc:rights)"},
    "cover": {"type": "string", "description": "Cover image path, JPEG or PNG"}},
    "required": ["path"]}

NEWS_EXPORT = {"type": "object", "properties": {
    "format": {"type": "string", "enum": ["nitf", "newsml"], "default": "nitf",
               "description": "nitf = IPTC NITF 3.6; newsml = IPTC NewsML-G2 newsItem"},
    "headline": {"type": "string", "description": "Main headline"},
    "subheadline": {"type": "string", "description": "Second headline (NITF hl2, NewsML sub-headline)"},
    "byline": {"type": "string", "description": "Author line, e.g. 'di Anna Rossi'"},
    "city": {"type": "string", "description": "City of the dateline"},
    "date": {"type": "string", "description": "Story date, ISO YYYY-MM-DD or YYYY-MM-DDTHH:MM; now (UTC) when "
                                              "omitted"},
    "abstract": {"type": "string", "description": "Summary paragraph"},
    "keywords": {"type": "array", "items": {"type": "string"},
                 "description": "Keywords (NITF key-list, NewsML subjects)"},
    "language": {"type": "string", "default": "it", "description": "Language tag of the story, e.g. it, en"},
    "slugline": {"type": "string", "description": "Short story slug; also the file name (else the headline's "
                                                  "first 40 characters)"},
    "body": {"type": "string", "description": "The story text, paragraphs separated by blank lines"}},
    "required": ["headline", "body"]}

ONIX = {"type": "object", "properties": {
    "title": {"type": "string", "description": "Book title"},
    "subtitle": {"type": "string", "description": "Subtitle"},
    "isbn": {"type": "string", "description": "The book's ISBN-13 or ISBN-10 as assigned by the ISBN agency "
                                              "(check digit verified; written as ISBN-13)"},
    "contributors": {"type": "array", "items": {"type": "array", "items": {"type": "string"}},
                     "description": "Contributors as [name, role] pairs (an empty pair is skipped, items after "
                                   "the role are ignored); role: author (when omitted), editor, "
                                   "translator, illustrator, foreword, photographer, curator, the Italian autore / "
                                   "curatore / traduttore / illustratore, or an ONIX code such as A01"},
    "form": {"type": "string", "default": "paperback",
             "description": "Product form: paperback, hardback, ebook (= epub), pdf, audiobook, or a two-letter "
                            "ONIX code"},
    "language": {"type": "string", "default": "it",
                 "description": "Language: ISO 639-1 (it, en, fr...) or ISO 639-2/B three-letter code"},
    "pages": {"type": "integer", "minimum": 0,
              "description": "Page count (ONIX Extent); 0 or omitted = not stated"},
    "subjects": {"type": "array", "items": {"type": "string"},
                 "description": "Thema subject codes, the first one the main subject"},
    "description": {"type": "string", "description": "Blurb (ONIX TextType 03)"},
    "publisher": {"type": "string", "description": "Publisher name"},
    "publication_date": {"type": "string", "format": "date",
                         "description": "Publication date YYYY-MM-DD (status 'active'; omitted = 'forthcoming')"},
    "price": {"type": "number", "minimum": 0,
              "description": "Retail price including tax, in currency; given = a supply detail is written"},
    "currency": {"type": "string", "default": "EUR", "description": "ISO 4217 currency code of the price"},
    "countries": {"type": "array", "items": {"type": "string"}, "default": ["IT"],
                  "description": "ISO 3166-1 alpha-2 codes of the market where the price applies (used with "
                                 "price)"}},
    "required": ["title", "isbn"]}

WORDPRESS = {"type": "object", "properties": {
    "title": {"type": "string", "description": "Post title"},
    "markdown": {"type": "string", "description": "The post body in light Markdown (headings, paragraphs, "
                                                  "*italic*, **bold**, quotes), converted to HTML"},
    "status": {"type": "string", "enum": ["draft", "publish", "future", "pending", "private"], "default": "draft",
               "description": "WordPress post status: draft unless the user asked for another; future needs date"},
    "date": {"type": "string", "description": "Publication date-time in the site's local time, ISO "
                                              "YYYY-MM-DDTHH:MM:SS (required for status future)"},
    "excerpt": {"type": "string", "description": "Post excerpt"}},
    "required": ["title", "markdown"]}

METRE = {"type": "object", "properties": {
    "path": {"type": "string", "description": "A plain-text file with the poem (read as UTF-8 text, first 500,000 "
                                              "characters); wins over text"},
    "text": {"type": "string", "description": "The poem itself, one line per verse, stanzas separated by blank "
                                              "lines"},
    "language": {"type": "string", "description": "'it' = Italian metric syllables; any other code uses the "
                                                  "English rules; guessed from the text (Italian when unclear) "
                                                  "when omitted"}},
    "required": []}

_PRINT_PATH = {"type": "string", "description": "check: the interior PDF; build: the manuscript (Markdown, DOCX, "
                                                "ODT, RTF, HTML, EPUB or another format Pandoc reads; not .tex)"}
_PRINT_TRIM = {"type": "string", "description": "Trim size, e.g. 5x8, 5.5x8.5, 6x9, 6.14x9.21, 7x10, 8.5x11, a5, "
                                                "a4, b5, or WxH in inches / WxHmm / WxHcm (3-12 x 4-15 inches)"}
_PRINT_BLEED = {"type": "boolean", "default": False,
                "description": "Pages print to the edge: page size = trim + 0.125 in wide, + 0.25 in tall"}
_PRINT_PAPER = {"type": "string", "enum": ["white", "cream", "colour", "color"], "default": "white",
                "description": "Paper of the spine-width rule (cover size)"}
PRINT_OPERATIONS = {
    "check": OperationSpec(
        "Check a print PDF: page sizes vs trim (+ bleed), page count 24-828, fonts not embedded, odd page count; "
        "with the required margins and the cover size for its page count",
        {"type": "object", "properties": {"path": _PRINT_PATH, "trim": _PRINT_TRIM, "bleed": _PRINT_BLEED,
                                          "paper": _PRINT_PAPER},
         "required": ["path", "trim"]}),
    "build": OperationSpec(
        "Write the interior's LaTeX with Pandoc (book class, trim, bleed, margins for the estimated page count) "
        "into the outputs folder; compile it with compile_latex (lualatex), then check the PDF",
        {"type": "object", "properties": {
            "path": _PRINT_PATH, "trim": _PRINT_TRIM, "bleed": _PRINT_BLEED,
            "pages": {"type": "integer", "default": 200,
                      "description": "Estimated page count, for the inside (gutter) margin (0: 200; under 24 counts "
                                     "as 24; over 828 is refused)"},
            "font": {"type": "string", "description": "Main font name for LuaLaTeX (an installed system font); "
                                                      "omitted = the LaTeX default font"}},
         "required": ["path", "trim"]}),
    "cover": OperationSpec(
        "Spine width and full cover size (with bleed) from trim, page count and paper",
        {"type": "object", "properties": {
            "trim": _PRINT_TRIM, "paper": _PRINT_PAPER,
            "pages": {"type": "integer", "minimum": 1, "description": "The book's page count"}},
         "required": ["trim"]}),
}
PRINT = {"type": "object", "properties": {
    "action": {"type": "string", "enum": list(PRINT_OPERATIONS), "description": "check | build | cover (see the "
                                                                                "description)"},
    "path": _PRINT_PATH, "trim": _PRINT_TRIM, "bleed": _PRINT_BLEED,
    "pages": {"type": "integer",
              "description": "Page count: cover = the book's pages (at least 1); build = the estimate for the "
                             "gutter (0 or omitted: 200; under 24 counts as 24)"},
    "paper": _PRINT_PAPER,
    "font": {"type": "string", "description": "build: main font name for LuaLaTeX (an installed system font)"}},
    "required": ["action", "trim"]}


# Descriptions (each one checked against the tool's run() and the functions it calls)

READABILITY_DESCRIPTION = ("Readability indexes of a text or manuscript computed by CarlEgid's code from counted "
                           "sentences, words, letters and syllables: GULPEASE (Italian), Flesch reading ease + "
                           "Flesch-Kincaid grade (English), LIX (every language; the only index for languages other "
                           "than Italian / English), with the reading bands, in total and per chapter. Use "
                           "writing_stats for counts, reading time and goals, writing_proofread for grammar / style "
                           "findings. English syllables come from the Pyphen hyphenation dictionary when installed, "
                           "else a vowel-group rule (the result names the counter; the two can differ by a few "
                           "points); under 100 words the indexes are unstable (noted). Input: path or text. Returns "
                           "JSON; changes nothing.")

STATS_DESCRIPTION = ("Counted statistics of a text or manuscript, in total and per chapter: words, characters with / "
                     "without spaces, sentences, paragraphs, sentence lengths, dialogue share, reading time, cartelle "
                     "editoriali (1,800 characters each), standard pages (250 words each); for the whole text lexical "
                     "variety, the most repeated content words and the spread of chapter lengths. With target_words "
                     "(and a deadline) also the writing goal: words left, percent done, words per day to the "
                     "deadline. Use writing_readability for readability indexes, writing_manuscript for the outline "
                     "or a chapter's text. Input: path or text. Returns JSON; changes nothing.")

MANUSCRIPT_DESCRIPTION = ("Reads a manuscript and returns its outline: chapters with word counts, total words, the "
                          "project's character names and the reader's notes; with chapter=N that chapter's text "
                          "instead (cut to 24,000 characters). Reads Scrivener projects (.scriv / .scrivx: the Draft "
                          "folder only), Manuskript (.msk), novelWriter projects, Markdown / text and documents "
                          "(DOCX, ODT, RTF, EPUB, PDF...); chapters of a document are split at headings or lines such "
                          "as 'Chapter 3'. Nothing is written into the project. For analyses of the same sources use "
                          "writing_stats, writing_continuity, writing_readability.")

CONTINUITY_DESCRIPTION = ("Continuity check across a manuscript's chapters by CarlEgid's rule-based extraction "
                          "(Italian and English, no model): name variants differing by a letter or by accents, a "
                          "character's ages that cannot all be true, eye / hair colours that change, dates that do "
                          "not exist, weekdays that do not match the date, chapters whose dates go back in time "
                          "(flashback or mistake). Returns JSON: the issues (severity error or check), the timeline "
                          "per chapter and the names found with their counts, so what was not recognised is visible "
                          "too. The extraction is heuristic: issues are leads to verify. Input: path or text. Changes "
                          "nothing.")

PROOFREAD_DESCRIPTION = ("Lists style, grammar and spelling findings of a text or manuscript; nothing is corrected. "
                         "Style: CarlEgid's own rules (doubled words, spacing around punctuation, very long "
                         "sentences, a word repeated close together, mixed quote styles, Italian wrong accents and "
                         "euphonic d, common English slips). Grammar: LanguageTool, run locally, when installed. "
                         "Spelling: Hunspell with a dictionary for the language when installed (on some OSes spelling "
                         "comes from LanguageTool instead). Availability of these programs: see doctor / capability "
                         "discovery; a missing one is named in the result's notes. Returns JSON: findings (first "
                         "300), counts per source, notes. Use writing_readability for readability, writing_continuity "
                         "for consistency across chapters.")

HEADLINES_DESCRIPTION = ("Measures headline / title variants side by side with CarlEgid's rules: characters vs a "
                         "length limit, words, keyword position, numbers, questions, words in capitals, exclamation "
                         "marks, clickbait phrases, near-duplicate variants and, with news=true, wording that "
                         "presumes guilt or labels minors / victims (Italian and English word lists). Returns JSON "
                         "with the variants ordered by a stated rule (fewest warnings, fits the limit, keyword "
                         "earliest, shorter); it predicts no click rates. The variants come from the user or the "
                         "model: this tool only measures them.")

TRANSCRIPT_DESCRIPTION = ("Edits an interview transcript (.srt, .vtt, or text with 'Name:' turns) into Q&A or a NAME: "
                          "script, written as a new Markdown file in the chat's outputs folder; the source is not "
                          "changed. Edits, each counted in the report: speaker labels renamed, consecutive turns of "
                          "one speaker merged, and only with clean=true hesitations (ehm, um, uh...) and stutters "
                          "removed; otherwise the words stay verbatim. Turn start times are kept so every quote can "
                          "be checked against the recording. For an audio recording run transcribe_audio first. "
                          "Returns the file path, the change report and the start of the text.")

CONVERT_DESCRIPTION = ("Converts a document to another format with Pandoc, LibreOffice or Calibre (ebook-convert), "
                       "writing a new file in the chat's outputs folder; the source is not changed. Targets: Pandoc "
                       "md, docx, odt, rtf, html, tex, epub, jats / xml, dbk, txt; LibreOffice pdf, docx, odt, rtf, "
                       "txt; Calibre epub, mobi, azw3, pdf, docx, txt, fb2. via=auto picks the program (e-book "
                       "targets: Calibre; pdf: LibreOffice for office documents, Calibre for e-books; the rest "
                       "Pandoc, then LibreOffice). Uses these programs when installed (availability: see doctor / "
                       "capability discovery); they run locally. Use writing_epub to build a checked EPUB with "
                       "metadata from a manuscript, writing_print for print-ready paperbacks.")

EPUB_DESCRIPTION = ("Builds an EPUB 3 e-book from a manuscript (Markdown / text / document / Scrivener / Manuskript / "
                    "novelWriter; one XHTML file per chapter) into the chat's outputs folder and validates it: "
                    "CarlEgid's structure check (mimetype, container, package, manifest files, spine), plus epubcheck "
                    "when installed (availability: see doctor / capability discovery). Metadata: title, author, "
                    "language, ISBN (check digit verified, stored as ISBN-13; without one a urn:uuid identifier), "
                    "publisher, date, description, rights, a JPEG / PNG cover. Chapter text is read as light Markdown "
                    "(headings, *italic*, **bold**, scene breaks, quotes). Use writing_convert for plain conversions "
                    "(e.g. EPUB to MOBI). Returns the file path and both check results.")

NEWS_EXPORT_DESCRIPTION = ("Writes a news story as an IPTC NITF 3.6 document or a NewsML-G2 newsItem (XML) into the "
                           "chat's outputs folder: headline, subheadline, byline, city (dateline), date, abstract, "
                           "keywords, slugline and the body split into paragraphs at blank lines. Built by CarlEgid's "
                           "own code, offline. Returns the file path and the start of the XML. For headline wording "
                           "use writing_headlines, for book metadata writing_onix.")

ONIX_DESCRIPTION = ("Writes an ONIX for Books 3.0 (reference tags) record of one book into the chat's outputs folder: "
                    "ISBN-13 (check digit verified; an ISBN-10 is converted), product form, title / subtitle, "
                    "contributors with roles, language, page count, Thema subject codes, blurb, publisher, publishing "
                    "status and date and, with a price, a supply detail (price incl. tax, currency, countries). Code "
                    "lists: EDItEUR ONIX 3.0. ISBNs come from the ISBN agency: never make one up. Built by CarlEgid's "
                    "own code, offline; returns the file path and the start of the XML. For the e-book itself use "
                    "writing_epub.")

WORDPRESS_DESCRIPTION = ("Creates one post on the user's own WordPress site (settings writing.wordpress_url and "
                         "writing.wordpress_user) through its REST API, from light Markdown converted to HTML; status "
                         "draft unless the user asks for publish, future (needs date), pending or private. Every call "
                         "asks the user to confirm, needs the online consent for the WordPress service and an "
                         "application password the user saved in CarlEgid's secrets (never ask for it in the chat). "
                         "The site must use https (http only on localhost). Each call creates a new post; nothing is "
                         "updated or deleted. Returns the post id, status and link.")

METRE_DESCRIPTION = ("Scans the metre of a poem with CarlEgid's rules (the Music agent's lyrics engine): per line "
                     "Italian metric syllables (synalepha, line ending, metre name such as endecasillabo) or English "
                     "syllable counts (stress not computed), rhyme letters and the scheme of each stanza; for the "
                     "poem the metres counted, the stanza shape, the closed form when the computed counts and schemes "
                     "fit one (sonetto / sonnet, ottava rima, terza rima, quartine, distici) and the lines off the "
                     "main metre. Input: text, or path to a plain-text file. Returns JSON; changes nothing.")

PRINT_DESCRIPTION = ("Print-ready paperbacks by Amazon KDP's paperback rules (the result names the rule set: compare "
                     "with another printer's rules). action=check reads a PDF: page sizes vs trim (+ bleed), page "
                     "count 24-828, fonts not embedded, odd page count; with the required margins for that page count "
                     "(not measured from the content) and the cover size. action=build: Pandoc (when installed; "
                     "availability: see doctor / capability discovery) writes the interior's LaTeX (book class, trim, "
                     "bleed, gutter for the estimated pages) into the chat's outputs folder; compile it with "
                     "compile_latex (lualatex), then run check on the PDF. action=cover: spine width and full cover "
                     "size from trim, page count and paper. Each action's arguments are in its operation catalogue.")
