"""
Writing & Communication: the computed parts of the "writing" domain agent (engine/domains/arts/writing/agent.py).

  text         words, sentences, paragraphs, a light Italian / English guess
  readability  GULPEASE (Italian), Flesch reading ease + Flesch-Kincaid grade (English), LIX (any language)
  manuscripts  Scrivener (.scriv, read), Manuskript (.msk), novelWriter projects, and documents, as chapters
  stats        word counts, characters, cartelle, pages, reading time, dialogue share, repetitions, writing goals
  continuity   names, ages, looks, dates and the timeline across the chapters, with an issues report
  proofing     LanguageTool and Hunspell when installed, CarlEgid's own style rules always
  headlines    headline variants measured side by side (length, keyword, clickbait, presumption of innocence)
  transcripts  interview transcripts (SRT / VTT / text) edited into Q&A or a script, every change counted
  publishing   EPUB 3 build and structure check, NITF, NewsML-G2, ONIX 3.0, ISBN check digits
  convert      Pandoc / LibreOffice / Calibre conversions through the sandboxed program paths
  wordpress    a post created on the user's WordPress site (only on confirmation, draft by default)
"""
