"""
Laboratory statistics for analytical chemistry, computed with numpy and the standard library only (the engine's own
environment has no SciPy): every test returns its statistic, the critical value, the p-value where it exists and the
conclusion at the stated significance level, so the model reports instead of judging.

Distributions: Student t, F and normal through the regularised incomplete beta function (continued fraction,
Lentz's method) and math.erf; quantiles by bisection on the CDF. Checked in the tests against the printed tables.

Regression / calibration (Miller & Miller, ICH Q2(R2), Eurachem):
  ordinary or weighted least squares (weights normalised to mean 1), slope / intercept with standard deviations and
  confidence intervals, s(y/x), r and R², residuals (standardised), LOD = 3.3 s(y/x) / b and LOQ = 10 s(y/x) / b
  (ICH Q2 "standard deviation of the response and the slope"), x0 of an unknown with its standard deviation and
  confidence interval, Mandel's fitting test of linearity (quadratic vs linear), standard addition (x-intercept and
  its standard deviation), internal standard (the ratio of the signals). Check: the closed-form fit agrees with
  numpy.linalg.lstsq.
Outliers: Grubbs (two-sided, n >= 3), Dixon Q (r10, n 3-10, Rorabacher's table), Cochran C (variances).
Tests: t (one sample vs a reference, two samples pooled or Welch, paired), F (variances), one-way ANOVA with the
ISO 5725 repeatability, between-group and intermediate / reproducibility standard deviations, recovery, control
charts (warning 2s, action 3s and run rules), Bland-Altman method comparison.
Uncertainty (GUM, JCGM 100): a measurement function written as an expression, sensitivity coefficients by central
differences, the budget (contributions and shares), Welch-Satterthwaite effective degrees of freedom, expanded
uncertainty, CHECKED by a Monte Carlo propagation (JCGM 101) of the same function; correlations are not modelled.
Significant figures: the uncertainty rounded to two significant figures and the value to the same decimal place.
"""

# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: distributions, regression, significance, uncertainty. Every name of the old module
# stays importable from here: its imports, then its definitions (re-exports).
import ast
import math
from typing import Any, Callable, Sequence

import numpy as np

from engine.domains.science.chemistry.stats.distributions import (
    StatsError, _array, _betacf, _quantile, betainc, describe, f_cdf, f_ppf, normal_cdf, normal_ppf, t_cdf, t_ppf,
)
from engine.domains.science.chemistry.stats.regression import (
    _public, calibration, linear_fit, mandel_test, standard_addition,
)
from engine.domains.science.chemistry.stats.significance import (
    DIXON_R10, anova, bland_altman, cochran, control_chart, dixon, f_test, grubbs, recovery, t_test,
)
from engine.domains.science.chemistry.stats.uncertainty import (
    _ALLOWED, _FUNCTIONS, _standard_uncertainty, compile_expression, round_sig, round_to_uncertainty,
    uncertainty_budget,
)
