"""
The analyst's survey weights, inter-rater agreement and multilevel models (agent review I181): reached through
social_run_r (no new tool or operation). The statistics module declares the R packages (survey, irr, lme4) so
social_modules gives their install commands, and its playbook names the functions and the design-based errors;
nlme, shipped with every R, fits a two-level model on data with a known group effect (when R is on this computer).
"""

from __future__ import annotations

import shutil
import subprocess

import pytest

from engine.domains.humanities.social_science.modules.statistics import MODULE


def test_the_packages_and_the_playbook():
    keys = {dependency.key for dependency in MODULE.dependencies}
    assert {"r_survey", "r_irr", "r_lme4"} <= keys
    for words in ("svydesign", "kappa2", "kappam.fleiss", "nlme::lme", "lmer", "ICC", "design-based"):
        assert words in MODULE.playbook, words


@pytest.mark.skipif(shutil.which("Rscript") is None, reason="R is not installed")
def test_a_two_level_model_with_nlme_shipped_with_r():
    code = ("set.seed(1); g <- rep(1:20, each = 10); u <- rnorm(20, 0, 2)[g]; y <- 5 + u + rnorm(200, 0, 1); "
            "if (!requireNamespace('nlme', quietly = TRUE)) quit(status = 3); "
            "m <- nlme::lme(y ~ 1, random = ~ 1 | g); v <- as.numeric(nlme::VarCorr(m)[, 'Variance']); "
            "cat(round(v[1] / sum(v), 2))")
    done = subprocess.run(["Rscript", "-e", code], capture_output=True, text=True, timeout=120)
    if done.returncode == 3:
        pytest.skip("this R has no nlme")
    assert done.returncode == 0, done.stderr
    assert 0.6 < float(done.stdout.strip()) < 0.9            # ICC of the planted group effect (4 / 5 = 0.8)
