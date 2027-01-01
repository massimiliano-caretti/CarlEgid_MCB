---
name: lang-r
description: R projects and packages (renv, testthat, lintr, styler, R Markdown / Quarto)
triggers: rscript|\bcran\b|renv|testthat|devtools|roxygen|lintr|styler|tidyverse|dplyr|ggplot|data\.frame|tibble|r markdown|rmarkdown|\.rmd|quarto|shiny|vettori|vector
---
Procedure for R work:
1. Environment: renv projects use renv::restore() (downloads: user's OK first); never install.packages without the
   user's OK.
2. Verify with programs: lang_check action=build (every .R file parses), action=lint (lintr), action=format_check
   (styler dry run); tests with testthat (devtools::test(), or testthat::test_file for one file).
3. Code: vectorised operations; preallocate instead of growing objects in loops; explicit namespaces (pkg::fun) in
   package code; roxygen2 comments for exported functions.
4. Numbers, tables and plots come from running R, never estimated; set a seed for anything random.
5. Packages: DESCRIPTION Imports for every used package, R CMD check clean before a release.
6. Asked to search online: solution_search (CRAN docs, rdocumentation, Stack Overflow, GitHub); verify by running the tests.
