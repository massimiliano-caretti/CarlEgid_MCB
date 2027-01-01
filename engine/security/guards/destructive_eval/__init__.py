"""
Evaluation of the destructive command guard (security/destructive_guard.py) against the real files.

evaluate() turns a structural Candidate (destructive_rules.py) into a Finding with a preview of what would
be lost (paths and sizes of a delete, uncommitted changes and commits of a git operation, remote commits of
a force push, row counts of the SQLite tables a statement hits, processes not started by CarlEgid...), or
None when nothing would be lost, so no confirmation is needed. Paths are resolved from the folder the
command runs in, `cd` included. assess_shell() / assess_python() collect the findings of a whole action
into an Assessment.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: files, processes, repos, evaluate. Every name of the old module stays importable
# from here: its imports, then its definitions (re-exports).
import glob
import logging
import os
import re
import sqlite3
import subprocess
import tempfile
import time
from pathlib import Path

from engine.core.i18n import msg
from engine.security.guards.destructive_model import (
    PREVIEW_PATHS, SEVERITY_FULL, SEVERITY_LIGHT, T_BRANCH, T_CHMOD, T_CLEAN, T_COMMITS_RESET, T_DELETE,
    T_DELETE_LIGHT, T_DELETE_UNKNOWN, T_DISK, T_DYNAMIC, T_GENERIC, T_INLINE, T_KILL, T_POWER, T_PUSH, T_PUSH_UNKNOWN, T_SQL, T_STASH,
    T_MOVE_AWAY, T_TRUNCATE, T_UNCOMMITTED, T_UNINSTALL, T_WRITE_OUTSIDE, T_WRITE_UNKNOWN, WALK_LIMIT, WALK_SECONDS, Assessment,
    Finding, GuardEnv, _critical, _git, _inside, _is_build_output, expand_variables, git_toplevel, human_size)
from engine.security.guards.destructive_rules import Candidate, detect, python_candidates, shell_candidates, shlex_split
from engine.security.shell.shell_parse import SimpleCommand
from engine.security.shell.shell_unwrap import brace_expand, unwrap

from engine.security.guards.destructive_eval.files import (
    _all_ignored,
    _display,
    _evaluate_chmod,
    _evaluate_dd,
    _evaluate_delete,
    _evaluate_find,
    _evaluate_inplace,
    _evaluate_move_away,
    _evaluate_overwrite,
    _evaluate_python_write,
    _evaluate_rsync,
    _evaluate_truncate,
    _evaluate_user_delete,
    _evaluate_variable_write,
    _expand_targets,
    _find_matches,
    _measure,
    _moved_away,
    _tracked_clean,
    logger,
)
from engine.security.guards.destructive_eval.processes import (
    _evaluate_kill,
    _carlegid_pids,
    _process_name,
)
from engine.security.guards.destructive_eval.repos import (
    _evaluate_git,
    _evaluate_push,
    _evaluate_sql,
    _repo_for,
    _sqlite_counts,
    _status_lines,
)
from engine.security.guards.destructive_eval.evaluate import (
    _evaluate_dynamic_command,
    assess_candidates,
    assess_python,
    assess_shell,
    evaluate,
)
