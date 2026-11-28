"""
The doctor's row of the fine-tuning feature (engine/core/features.py "finetuning", I213 as an I217 feature module):
whether the feature runs and which packages of its training Python (engine/core/feature_packages.py ELSEWHERE:
mlresearch.python, else agent.python_executable) are there. Probed with find_spec in that interpreter (one cached
subprocess, engine/domains/framework/dependencies.py): nothing is imported, installed or downloaded.

  ok     the feature runs and every package a run needs (torch, transformers, peft, accelerate) is there
  info   the feature is off, or a run's package is missing: plans, status, lists and results still work, a start
         says what is missing (the hint: what to install there, by the owner)
"""

from __future__ import annotations

import asyncio

from engine.core.i18n import msg
from engine.core.service_views import SettingsView
from engine.maintenance.doctor import INFO, OK, check

FEATURE = "finetuning"


def _dependencies():
    from engine.core.feature_packages import ELSEWHERE
    from engine.domains.framework.spec import PYTHON, Dependency

    where = ELSEWHERE[FEATURE]
    return [Dependency(p.module, p.distribution, PYTHON, p.module, "fine-tuning runs", "", optional=not p.required,
                       python_setting=where.python_setting) for p in where.packages]


def training_packages(settings) -> tuple[list[str], list[str], list[str]]:
    """(found, missing required, missing optional) distributions of the training Python (cached probe)."""
    from engine.domains.framework import dependencies

    found, required, optional = [], [], []
    for status in dependencies.check(_dependencies(), settings):
        name = status.dependency.label
        (found if status.installed else optional if status.dependency.optional else required).append(name)
    return found, required, optional


async def finetuning_check(services: SettingsView) -> dict:
    """The fine-tuning feature: off, or on with the training Python's packages."""
    from engine.core.features import active

    title = msg("Fine-tuning")
    if FEATURE not in active(services.settings):
        return check("finetuning", "system", INFO, title, msg("Off"), "features.profile / features.disabled")
    found, required, optional = await asyncio.to_thread(training_packages, services.settings)
    if required:
        return check("finetuning", "system", INFO, title,
                     msg("Plans and status work; a training run needs: {missing}", missing=", ".join(required)),
                     f"in the training Python (mlresearch.python, else agent.python_executable): pip install "
                     f"{' '.join(required)} (CarlEgid installs nothing)")
    return check("finetuning", "system", OK, title,
                 msg("Training Python ready: {found}; optional, not installed: {missing}", found=", ".join(found),
                     missing=", ".join(optional) or "-"))
