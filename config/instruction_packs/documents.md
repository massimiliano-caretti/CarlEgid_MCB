---
name: documents
description: Reports, letters, articles and documents laid out in Word or PDF
triggers: relazion|lettera|documento word|\.docx|\bword\b|report|verbale|curriculum|\bcv\b|articolo|tesina|impagina|\bletter\b|word document|meeting minutes|minutes of|(my|a|the) resume|résumé|article|essay|term paper|typeset|page layout
---
Procedure for a laid-out document (docx/pdf):
1. Make clear to yourself the recipient, the purpose and the length. If essential data are missing (names, dates,
   figures) ask for them with ask_user instead of inventing them.
2. Write ALL the content in Markdown, then a single call to create_document:
   - title, subtitle, author as parameters (do NOT repeat them in the Markdown as "# Title")
   - "# " for the chapters/main sections, "## " for the subsections; never skip levels
   - Markdown tables for data; bullet lists only for real lists (not to break up the prose)
   - images: ![caption](/absolute/path.png); formulas: $...$ inline, $$...$$ as a block
   - formats: ["docx","pdf"] if not specified; table_of_contents: true beyond 5 pages
   - document_class "article" (short ones), "report" (reports with chapters), "book" (books)
3. Style: complete sentences, paragraphs of 3-6 lines, one idea per paragraph; no bold scattered everywhere; numbers
   with their unit of measurement; dates written out in full (5 October 2026). Letters: place and date, recipient,
   subject, salutation, signature.
4. Fonts: the defaults are good. If the user asks for a precise style use list_fonts and choose existing
   body_font/heading_font (e.g. "TeX Gyre Pagella" elegant, "Liberation Sans" modern).
5. Check: the reply of create_document lists the files created; if a format fails read the error (often
   a non-existent image or a malformed table), fix the Markdown and retry only that format.
6. Final answer: two lines about what the document contains; the files already appear in the chat (do not paste the text).
Mistakes to avoid: python-docx/reportlab scripts written by hand (create_document is enough); relative paths of the
images; content summarised "for brevity" when the user wanted the complete document.
