"""
Settings of the Skill Creator's evaluation loop (engine/memory/skill_evals/): test runs of a SKILL.md with and without
it, their grades, the benchmark and the description loop. Everything starts from the owner's click on the page, never
by itself. builtin_skills says which of CarlEgid's own skills exist. A base class of AgentSettings (agent.py), read as
`settings.agent.<name>`.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class SkillEvalSettings:
    # skill_evals: the Skill Creator's evaluation routes and page (owner only). False = the routes answer 404
    skill_evals: bool = True
    # skill_evals_repetitions: how many times each case runs in each configuration by default (1 to 5)
    skill_evals_repetitions: int = 1
    # skill_evals_grader_model: the model that grades the free-text statements, judges blind comparisons and drafts
    # improvements; "" = the model the runs use
    skill_evals_grader_model: str = ""
    # skill_evals_max_steps: the most steps of one run (a case's max_turns may only lower it)
    skill_evals_max_steps: int = 30
    # skill_evals_run_timeout_s: the most seconds of one run (a case's timeout_seconds may only lower it)
    skill_evals_run_timeout_s: int = 900
    # skill_evals_computer_access: the runs may use the code and shell tools inside their own working folder (every
    # permission dialog is still refused at once: nobody answers it). False = file and read tools only
    skill_evals_computer_access: bool = True
    # builtin_skills: the skills shipped with CarlEgid (engine/memory/builtin_skills/). proven = the measured ones |
    # all = also those still on trial (metadata carlegid-trial) | off = none (engine/memory/skill_examples.py)
    builtin_skills: str = "proven"
