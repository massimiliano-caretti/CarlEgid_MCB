"""Statistics apps: R for SEM / power / jamovi analyses, jamovi and JASP files, LimeSurvey survey structures."""

from __future__ import annotations

from engine.domains.humanities.social_science.modules import SocialModule
from engine.domains.humanities.social_science.modules.deps import (R_HAVEN, R_IRR, R_JMV, R_LAVAAN, R_LME4, R_PWR,
                                                                  R_SURVEY, RSCRIPT)
from engine.domains.humanities.social_science.tools import SocialRunRTool, SocialStatsFileTool

MODULE = SocialModule(
    key="statistics",
    label="Statistics apps (R, jamovi, JASP, G*Power, lavaan, LimeSurvey)",
    summary=("R run headless for what the other tools do not cover (SEM / CFA, power analysis, jamovi analyses, "
             "survey weights, inter-rater agreement, multilevel models), "
             "jamovi / JASP files and LimeSurvey survey structures read"),
    programs={
        "lavaan": "transparent: SEM / CFA / path models in R (social_run_r)",
        "jamovi": "transparent: its analyses run headless with the jmv R package; .omv files read",
        "JASP": "partial: no official headless runner; the same analyses in R, .jasp files read",
        "G*Power": "partial: GUI only; the same power / sample-size computations with pwr in R",
        "LimeSurvey": "partial: survey structure .lss and response exports read; its RemoteControl API is not used",
    },
    tools=(SocialRunRTool, SocialStatsFileTool),
    triggers=(
        "lavaan", "jamovi", "re:\\bJASP\\b", "G*Power", "gpower", "LimeSurvey", "equazioni strutturali",
        "structural equation model", "structural equation modelling", "analisi fattoriale confermativa",
        "confirmatory factor analysis", "analisi di potenza statistica",
        "dimensione del campione", "sample size calculation", "potenza statistica", "statistical power",
    ),
    files=(".omv", ".jasp", ".lss", ".lsa", ".lsr"),
    examples=(
        "quanti partecipanti mi servono per un t-test con effetto medio e potenza 0.8?",
        "fit a CFA with lavaan on the six items of my questionnaire",
    ),
    dependencies=(RSCRIPT, R_HAVEN, R_LAVAAN, R_PWR, R_JMV, R_SURVEY, R_IRR, R_LME4),
    file_formats=("jamovi .omv (read)", "JASP .jasp (read)", "LimeSurvey .lss structure (read), .lsa / .lsr archives "
                  "and response exports CSV / SPSS (read)", "R scripts .R (write)", "R data .rds (read)"),
    playbook="""### Module statistics (R and the statistics apps)
1. social_run_r runs R with a fixed seed in the sandbox: print every number you will report (summary(),
   fitMeasures(), pwr.t.test()...). Never write a value R did not print.
2. Power / sample size (G*Power's job): pwr (pwr.t.test, pwr.anova.test, pwr.chisq.test, pwr.r.test) with the
   effect size stated and justified. SEM / CFA: lavaan with fit indices (CFI, TLI, RMSEA with CI, SRMR) and
   standardized loadings. jamovi analyses: jmv functions give the same tables as the app.
3. jamovi / JASP / LimeSurvey files: social_stats_file reads them; analyse their data exports with the other tools.
4. Also in social_run_r: survey weights with survey (svydesign with weights / strata / ids, then svymean, svytable,
   svyglm: design-based errors; lm(weights=) gives no valid survey errors); agreement with irr (kappa2, kappam.fleiss,
   icc) or Cohen's kappa by its formula; multilevel models with nlme::lme (always with R) or lme4 (lmer / glmer),
   reporting the ICC and the random-effect variances. A package missing: social_modules names its install command.""",
)
