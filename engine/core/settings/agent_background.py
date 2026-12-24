"""
Settings of the background work of the chats and of the notices that a chat needs the person (2026-11-06): a
background task that finishes wakes its idle chat (engine/agents/chat/background_wake.py) and a chat waiting for
the person tells them outside the page (engine/agents/chat/attention.py). A base class of AgentSettings (agent.py),
read as `settings.agent.<name>` like every other agent setting.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class BackgroundWorkSettings:
    # background_wake: a background task of a chat (shell_session start) that finishes while the chat has no turn
    # running starts a turn of that chat on an engine note (exit code, last lines, output path), like Claude Code's
    # task notifications; during a turn the step note of background_exit_notes stays. False = as before
    background_wake: bool = True
    background_wake_per_hour: int = 6          # turns a chat may be woken for in an hour (beyond: the next turn's note)
    background_wake_network_users: bool = False    # the chats of users connected from the network may be woken too
    # background_commands: run_shell's long commands go on in the background instead of being refused or stopped
    # (engine/tools/code/background_commands.py, like Claude Code's "run in background"): a long-lived command (a
    # development server, a watcher, tail -f) after a first look at its output, any other one still running at its time
    # limit. Each becomes a named background process of the chat terminal (shell_session logs / stop / watch reach it)
    # and is stopped when the chat is deleted, its project closes or changes, the engine stops, or after its lifetime.
    # False = as before (a foreground server is refused, a command at its time limit is stopped)
    background_commands: bool = False
    background_commands_max: int = 3               # running at once per user (beyond: refused / stopped as before)
    background_commands_first_look_s: float = 10   # a long-lived command's output shown before it goes on alone
    background_commands_max_minutes: float = 120   # each one is stopped after this long (0 = only with its chat)
    background_commands_log_mb: int = 50           # its log stops growing past this size (the output is still read)
    # background_agents_max: delegate_task(background=true) runs working at once (engine/agents/delegation/background.py);
    # the others wait in a queue, and every run waits while a chat turn holds its model (one GPU)
    background_agents_max: int = 2
    # project_gpu_generations: model generations at once inside one project run by several agents
    # (engine/agents/projects/concurrency.py); its tests, file and CPU work overlap them. 1 = one at a time
    project_gpu_generations: int = 1
    # project_patch_checks: the integrated patch of a project gets its integration checks (engine/agents/projects/
    # checks.py: the project's tests on exactly the combined change, in a scratch worktree) before it is offered as
    # verified. False = the diff only, shown and applied as unverified
    project_patch_checks: bool = True
    # project_patch_baseline: the checks also run the whole suite on the base when the combined change passes, so a
    # test failing before and passing after is a measured reproduction ("reproduced and fixed"); doubles their time.
    # False = the base runs only when the combined change has failures (to tell the pre-existing ones apart)
    project_patch_baseline: bool = False
    # project_fixed_base: every worker of a project (and its checks) starts from one snapshot fixed when the project is
    # created: the folder's commit plus its local changes, kept under refs/carlegid/projects/<id> (engine/agents/
    # projects/base.py). False = each worker copies the folder as it finds it when it starts
    project_fixed_base: bool = True
    # project_long_runs (A63-01): a project may be created as a LONG RUN (engine/agents/projects/long_run.py): a
    # wall-clock deadline, a checkpoint after every safe point (goal, evidence, budget left, pending decisions, the
    # next step), Pause / Resume / Cancel on the board, new tasks wait while a chat turn runs, and a run cut by a
    # restart resumes by itself after its folder and its account are checked again. False = no long run (as before)
    project_long_runs: bool = False
    # project_long_run_hours: a long run's deadline when its project names none (clamped to 24 hours)
    project_long_run_hours: float = 4.0
    # Finished sub-agent runs kept on disk for delegate_task(continue=<run>) in later turns (agent.delegation_resume,
    # engine/agents/delegation/run_records.py): dropped after this many hours, the newest N per chat, none over N KB
    delegation_resume_max_age_hours: float = 24
    delegation_resume_max_runs: int = 8
    delegation_resume_max_kb: int = 512
    # workflows: scripted multi-agent workflows (engine/agents/workflows): "/workflow:<name>" and run_workflow start
    # one as a background run of the chat. False = no menu entries, the tool refuses
    workflows: bool = True
    # ultra_effort: a request the effort estimate calls deep / heavy fans out its independent sub-tasks to background
    # sub-agents (engine/agents/workflows/ultra.py) and synthesises their reports. False = the turn is unchanged
    ultra_effort: bool = False
    # notify_command: the person's own command run when a chat needs them (a permission asked, an ask_user question,
    # a turn woken by a background task finished), with CARLEGID_EVENT, CARLEGID_CHAT and CARLEGID_TITLE in its
    # environment (never in its command line). Owner's chats only. "" = none
    notify_command: str = ""
