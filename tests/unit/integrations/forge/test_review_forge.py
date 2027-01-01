"""Review r10: GitLab client fields and query strings, CI log summary on large logs."""

import asyncio
import time
from pathlib import Path

from engine.integrations.forge import ci
from engine.integrations.forge.gitlab import GitLabClient


def _client(calls):
    client = GitLabClient(Path("."), "glab", "gitlab.com")

    async def fake_run_json(*args, **kwargs):
        calls.append(list(args))
        if "merge_requests?" in " ".join(args):
            return []
        return {"iid": 1, "web_url": "https://gitlab.com/x/-/merge_requests/1"}

    client.run_json = fake_run_json
    return client


def _flag_of(args, value):
    return args[args.index(value) - 1]


def test_model_title_starting_with_at_is_never_read_as_a_local_file():
    calls = []
    client = _client(calls)
    asyncio.run(client.pr_create("@/etc/passwd", "body text", "main", "feat/x", False))
    args = calls[0]
    assert _flag_of(args, "title=@/etc/passwd") == "-f"               # raw string, not glab's @file upload
    description = next(a for a in args if a.startswith("description=@"))
    assert _flag_of(args, description) == "-F"                         # the private body file is still uploaded


def test_title_containing_equals_at_stays_a_raw_field():
    calls = []
    client = _client(calls)
    asyncio.run(client.pr_edit(3, "a=@/home/user/.ssh/id_rsa", None))
    assert _flag_of(calls[0], "title=a=@/home/user/.ssh/id_rsa") == "-f"


def test_branch_name_is_encoded_in_the_merge_request_query():
    calls = []
    client = _client(calls)
    asyncio.run(client.pr_for_branch("feat/a+b&state=closed"))
    path = calls[0][1]
    assert "source_branch=feat%2Fa%2Bb%26state%3Dclosed" in path
    assert path.count("state=") == 1


def test_ci_log_summary_is_fast_on_a_long_noisy_log():
    log = "\n".join(f"error: line {i} failed" for i in range(8000))
    started = time.monotonic()
    failures = ci.summarize_log(log)
    assert time.monotonic() - started < 1.0
    assert failures and len(failures[0].lines) <= ci.MAX_LINES_PER_STEP
    assert failures[0].lines[-1] == "error: line 7999 failed"
