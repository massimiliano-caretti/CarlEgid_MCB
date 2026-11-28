"""SPSS module: data files with labels, SPSS syntax written / run headless with PSPP / read / fixed / translated."""

from __future__ import annotations

from engine.domains.humanities.social_science.modules import SocialModule
from engine.domains.humanities.social_science.modules.deps import OPENPYXL, PANDAS, PSPP, PSPP_OUTPUT, PYREADSTAT, R_HAVEN
from engine.domains.humanities.social_science.tools import SocialSpssTool

MODULE = SocialModule(
    key="spss",
    label="SPSS / PSPP",
    summary=("SPSS data (.sav / .zsav / .por) with labels and missing values, SPSS syntax written for the request, "
             "run headless with GNU PSPP and explained, syntax read / fixed / translated, output read"),
    programs={
        "PSPP": "transparent: `pspp file.sps -o out.txt` headless; pspp-output converts .spv",
        "SPSS": "partial: commercial; the same .sps runs in it, its .sav / .spv / exported output is read",
        "Stata / SAS": "partial: their data files are read (.dta, .sas7bdat, .xpt); syntax translated as text",
    },
    tools=(SocialSpssTool,),
    triggers=(
        "SPSS", "PSPP", "sintassi spss", "spss syntax", "re:(?-i:\\bStata\\b)", "do-file", "SAS dataset",
        "alfa di cronbach", "cronbach's alpha", "cronbach alpha", "test t di student", "student's t-test",
        "anova a una via", "one-way anova", "test del chi quadrato", "chi-square test", "mann-whitney",
        "kruskal-wallis", "analisi di affidabilità",
        "reliability analysis", "tabella di contingenza", "crosstabulation", "crosstabs",
    ),
    files=(".sav", ".zsav", ".por", ".sps", ".spv", ".dta", ".do", ".sas7bdat", ".xpt"),
    examples=(
        "scrivi la sintassi SPSS per un chi quadrato tra genere e titolo di studio e eseguila",
        "run a reliability analysis (Cronbach's alpha) on items q1-q8 of survey.sav",
    ),
    dependencies=(PSPP, PSPP_OUTPUT, PYREADSTAT, PANDAS, OPENPYXL, R_HAVEN),
    file_formats=("SPSS .sav / .zsav / .por (read / write with labels and missing values)",
                  "SPSS syntax .sps (read / write / run)", "SPSS output .spv (read via pspp-output), HTML / text",
                  "Stata .dta (read / write), .do (read)", "SAS .sas7bdat / .xpt (read)"),
    playbook="""### Module SPSS / PSPP
1. Look at the data first (social_read_data: labels, value labels, missing codes) so the syntax uses the real names.
2. Write the syntax with social_spss action=syntax (steps) or your own text; run it with action=run. PSPP's errors come
   back with the line: fix the syntax and run again. HOST and ERASE are refused.
3. Explain the output tables that PSPP computed: report statistic, df, p, effect size (Cramér's V, eta², r) and write
   the APA-style paragraph and table FROM those numbers only. Where PSPP lacks a procedure (it says "not
   implemented"), say so and run the equivalent with social_run_r.
4. Syntax the user brings: read it, explain it, fix it; translate SPSS <-> R <-> Python <-> Stata as text, and
   run the translation when possible to show both give the same numbers. The .sps written here runs in SPSS too.""",
)
