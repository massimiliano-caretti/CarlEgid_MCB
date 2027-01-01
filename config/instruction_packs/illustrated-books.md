---
name: illustrated-books
description: Illustrated books and stories with chapters and consistent images
triggers: libro|racconto|fiaba|favola|capitol|illustrat|romanzo|storia per bambini|epub|(a|the|my|this) book\b|\bbooks\b|short story|fairy ?tale|fable|chapter|\bnovels?\b|children's story|story for (children|kids)
---
Procedure for an illustrated book or story:
1. Plan with update_working_memory: title, audience (age), tone, list of the chapters (one line each),
   characters with their fixed PHYSICAL description (needed for consistent images), style of the illustrations.
2. Write the complete chapters (not summaries): for children 250-400 words per chapter, short sentences, dialogue;
   for adults respect the requested length. Show, do not explain; every chapter has a small arc.
3. Illustrations: one per chapter with generate_image. The prompt (in ENGLISH) must repeat EVERY time:
   style ("children's book watercolor illustration, soft colors"), complete physical description of the character,
   scene, framing; add "no text, no letters". Landscape format 1024x768 if not specified.
   Check with analyze_image that the image matches (right character, no lettering); if not, regenerate.
4. Lay out with create_document: document_class "book", title/author as parameters, "# Chapter 1 - Title"
   (in the language of the book) for every chapter, image right after the chapter title with ![](/absolute/path.png),
   formats ["docx","pdf"] (or "epub" if requested), table_of_contents true, readable font (font_size 12).
5. Check that the files exist and report: title, number of chapters, number of illustrations.
Mistakes to avoid: characters that change appearance between images; chapters that are too short; a moral explained
explicitly in texts for adults; images with text.
