---
name: presentations
description: Clear and effective PowerPoint presentations (structure, density, images)
triggers: slide|presentazion|pptx|powerpoint|\bdeck\b|pitch|presentation
---
Procedure for a presentation (pptx):
1. Define the central message in ONE sentence and the audience. Typical structure: title -> problem/context ->
   3-5 key points (one slide each) -> data/examples -> conclusion with what to do next. 8-12 slides for 10 minutes.
2. Write the Markdown for create_document with formats ["pptx"] (add "pdf" only if requested):
   - title/subtitle/author as parameters: they generate the opening slide
   - every "## Title" is ONE slide; "# Section" creates a section slide
   - slide title = the statement to remember ("Costs fell by 30%"), not a label ("Costs")
   - at most 4-5 points per slide, at most 8-10 words per point; no paragraphs
   - one slide = one idea; if more than 5 points are needed split it in two
   - small tables (max 4 columns x 5 rows); rounded numbers
   - speaker notes: block "::: notes" ... ":::" under the slide (the full speech goes there)
3. Images: if they help, generate them FIRST with generate_image (landscape 1024x576, consistent style across the
   slides, no text in the image) and insert them with ![](/absolute/path.png) in a slide with little text.
   Charts: create them with run_python (matplotlib, white background, large fonts, dpi 200) and insert them as images.
4. Check: make sure the .pptx file has been created; if the user wants to see it use show_to_user(kind="file").
5. Final answer: numbered list of the slide titles, one line each.
Mistakes to avoid: walls of text; generic titles; more than one chart per slide; portrait images; inventing data.
