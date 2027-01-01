---
name: scientific-latex
description: Scientific articles and documents in LaTeX (formulas, bibliography, figures)
triggers: latex|\.tex\b|paper|articolo scientifico|bibliografi|bibtex|teorema|formule|equazion|tikz|beamer|scientific article|bibliograph|theorem|formulas|formulae|equation
---
Procedure for a LaTeX document:
1. For simple documents (a report with formulas) create_document with formats ["pdf","latex"] is enough: the Markdown
   accepts $...$ and $$...$$. Write LaTeX by hand only if packages or a custom layout are needed.
2. LaTeX by hand: write the file with write_file in outputs/name.tex, then compile_latex(path). The engine is LuaLaTeX:
   - minimal preamble: \documentclass{article}, \usepackage{fontspec}, \usepackage[italian]{babel} (with the language
     of the document: italian, english...), amsmath, amssymb, graphicx, booktabs, hyperref (last).
     NO inputenc/fontenc (they are not needed with LuaLaTeX)
   - \directlua, \write18, \openout are not allowed (blocked for security)
   - figures: \includegraphics[width=0.8\linewidth]{/absolute/path.png} inside figure with \caption and \label
   - tables with booktabs (\toprule, \midrule, \bottomrule), never vertical lines
   - numbered equations with equation/align, referenced with \eqref; define the symbols at their first appearance
3. Bibliography: for a few entries use thebibliography with \bibitem in the file (a single compilation). Cite only
   real works: look up the references on the web (web_search) and verify authors, year and title; never invent DOIs.
4. If compile_latex returns errors: read the FIRST error line ("! ..." and the line number), fix only that point
   with edit_file, recompile. Typical errors: special character not escaped (% & _ #), environment not
   closed, missing package (replace it with an equivalent one).
5. Check that the PDF exists and show it with show_to_user(kind="file") if the user wants to see it.
