"""
The CarlEgid GitHub Action (integrations/github-action):
  - action.yml parses, is a composite action, declares the required inputs (prompt, engine-url) and every input
    of the README, passes each input to the step and exposes the outputs (result, json, conversation-id, exit-code);
  - run_action.py builds the `carlegid ask` / `carlegid run` command from the inputs (flags, stdin context, the
    token only in the environment), refuses wrong inputs, parses the CLI's json / stream-json output and writes
    GITHUB_OUTPUT with multi-line values intact; a run against a fake CLI;
  - the example workflows parse: the review is posted with gh in its own step, the issue's fix is pushed and proposed
    as a pull request in its own step, only after the owner's label (the action never pushes or comments); every
    example gives the action only inputs it declares and never permission-mode full.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

ACTION = Path(__file__).resolve().parents[2] / "integrations" / "github-action"
spec = importlib.util.spec_from_file_location("run_action", ACTION / "run_action.py")
run_action = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run_action)

INPUTS = {"prompt", "engine-url", "token", "command", "model", "permission-mode", "allowed-tools", "disallowed-tools",
          "max-turns", "output-format", "append-system-prompt", "context-file", "cwd", "resume", "python",
          "fail-on-error"}


def env(**inputs: str) -> dict[str, str]:
    base = {"prompt": "Review this", "engine-url": "https://127.0.0.1:8780", **inputs}
    return {f"INPUT_{name.upper().replace('-', '_')}": value for name, value in base.items()} | {"PATH": "/usr/bin"}


# --------------------------------------------------------------------------- #
# action.yml
# --------------------------------------------------------------------------- #

def test_action_yml_declares_the_inputs_outputs_and_one_composite_step():
    action = yaml.safe_load((ACTION / "action.yml").read_text(encoding="utf-8"))
    assert action["runs"]["using"] == "composite" and action["name"] and action["description"]
    assert set(action["inputs"]) == INPUTS
    assert {name for name, item in action["inputs"].items() if item.get("required")} == {"prompt", "engine-url"}
    assert set(action["outputs"]) == {"result", "json", "conversation-id", "exit-code"}
    (step,) = action["runs"]["steps"]
    assert step["id"] == "carlegid" and step["shell"] == "bash" and "run_action.py" in step["run"]
    for name in INPUTS:                                    # every input reaches the step as INPUT_*
        assert step["env"][f"INPUT_{name.upper().replace('-', '_')}"] == f"${{{{ inputs.{name} }}}}"
    assert "token" not in step["run"]                      # the secret is never on a command line
    readme = (ACTION / "README.md").read_text(encoding="utf-8")
    assert all(f"`{name}`" in readme for name in INPUTS | set(action["outputs"]))


def test_the_example_review_workflow_posts_with_gh_in_its_own_step():
    workflow = yaml.safe_load((ACTION / "examples" / "review-pr.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["review"]["steps"]
    assert "self-hosted" in workflow["jobs"]["review"]["runs-on"]
    carlegid = next(step for step in steps if "github-action" in str(step.get("uses", "")))
    assert carlegid["with"]["permission-mode"] == "plan" and carlegid["with"]["token"] == "${{ secrets.CARLEGID_TOKEN }}"
    post = steps[-1]
    assert "gh pr comment" in post["run"] and "steps.review.outputs.result" in post["env"]["REVIEW"]
    assert "exit-code != '1'" in post["if"]                  # a refused call (2) still posts the written review
    assert workflow["permissions"] == {"contents": "read", "pull-requests": "write"}


def test_the_issue_example_proposes_a_pull_request_only_after_the_owners_label():
    workflow = yaml.safe_load((ACTION / "examples" / "issue-to-pr.yml").read_text(encoding="utf-8"))
    job = workflow["jobs"]["fix"]
    assert "self-hosted" in job["runs-on"] and "github.actor == github.repository_owner" in job["if"]
    steps = job["steps"]
    index = next(i for i, step in enumerate(steps) if "github-action" in str(step.get("uses", "")))
    carlegid = steps[index]["with"]
    assert carlegid["command"] == "run" and carlegid["permission-mode"] == "accept_edits"
    assert "bash" not in carlegid["allowed-tools"].split(",")              # it edits files, it runs no command
    assert not any("git push" in str(step.get("run", "")) for step in steps[:index])
    opened = steps[index + 1]
    assert "gh pr create" in opened["run"] and "git push" in opened["run"] and "exit-code != '1'" in opened["if"]
    assert "git reset -q -- CarlEgid.md" in opened["run"]       # CarlEgid's own new project notes stay out
    assert "gh pr create --draft" in opened["run"]               # a draft: marking it ready stays with the owner
    assert workflow["permissions"] == {"contents": "write", "pull-requests": "write", "issues": "write"}


@pytest.mark.parametrize("example", sorted((ACTION / "examples").glob("*.yml")), ids=lambda path: path.name)
def test_every_example_gives_the_action_only_its_inputs(example):
    inputs = set(yaml.safe_load((ACTION / "action.yml").read_text(encoding="utf-8"))["inputs"])
    workflow = yaml.safe_load(example.read_text(encoding="utf-8"))
    uses = [step for job in workflow["jobs"].values() for step in job["steps"]
            if str(step.get("uses", "")).endswith("integrations/github-action@v1")]
    assert uses and all(set(step["with"]) <= inputs and step["with"].get("permission-mode") != "full" for step in uses)
    assert all(step["uses"].startswith("OWNER/CarlEgid_MCB/") for step in uses)       # this repository's name


# --------------------------------------------------------------------------- #
# The command
# --------------------------------------------------------------------------- #

def test_the_command_built_from_the_inputs():
    argv = run_action.build_command(env(model="qwen3", **{
        "permission-mode": "plan", "allowed-tools": "Read,Bash(git diff:*)", "disallowed-tools": "WebFetch",
        "max-turns": "25", "cwd": "/work", "append-system-prompt": "Be terse.", "context-file": "/tmp/pr.diff",
        "python": "/usr/bin/python3", "token": "secret-token"}))
    assert argv[:5] == ["/usr/bin/python3", "-m", "carlegid_cli", "ask", "-"]
    assert argv[5] == "Review this"
    pairs = dict(zip(argv[6::2], argv[7::2]))
    assert pairs == {"--engine": "https://127.0.0.1:8780", "--permission-mode": "plan", "--output-format": "json",
                     "--model": "qwen3", "--max-turns": "25", "--cwd": "/work",
                     "--allowed-tools": "Read,Bash(git diff:*)", "--disallowed-tools": "WebFetch",
                     "--append-system-prompt": "Be terse."}
    assert "secret-token" not in argv
    child = run_action.cli_environment(env(token="secret-token"))
    assert child["CARLEGID_TOKEN"] == "secret-token" and not any(key.startswith("INPUT_") for key in child)
    assert str(run_action.CLI_DIR) in child["PYTHONPATH"]
    run = run_action.build_command(env(command="run", **{"output-format": "stream-json"}))
    assert run[3] == "run" and run[run.index("--output-format") + 1] == "stream-json" and "-" not in run


@pytest.mark.parametrize("wrong", [{"prompt": ""}, {"engine-url": ""}, {"command": "push"},
                                   {"permission-mode": "yolo"}, {"output-format": "xml"}, {"max-turns": "many"}])
def test_wrong_inputs_are_refused(wrong):
    with pytest.raises(ValueError):
        run_action.build_command(env(**wrong))


def test_the_output_of_the_cli_becomes_the_step_outputs(tmp_path):
    final = {"type": "result", "conversation_id": "c9", "result": "Line one\nLine two", "exit_code": 0}
    parsed = run_action.parse_output("noise\n" + json.dumps(final) + "\n", "json")
    assert parsed["result"] == "Line one\nLine two" and parsed["conversation-id"] == "c9"
    assert json.loads(parsed["json"]) == final
    lines = "\n".join(json.dumps(e) for e in ({"type": "conversation", "conversation": {"id": "c2"}},
                                               {"type": "token", "text": "Hel"}, {"type": "token", "text": "lo"}))
    assert run_action.parse_output(lines, "stream-json")["result"] == "Hello"
    assert run_action.parse_output("", "json") == {"result": "", "json": "", "conversation-id": ""}
    output = tmp_path / "out"
    run_action.write_outputs(str(output), {"result": "a\nb", "exit-code": "0"})
    text = output.read_text()
    delimiter = text.split("<<", 1)[1].split("\n", 1)[0]
    assert text.startswith(f"result<<{delimiter}\na\nb\n{delimiter}\n") and "exit-code<<" in text


def test_a_run_against_a_fake_cli(tmp_path, capsys, monkeypatch):
    fake = tmp_path / "fakecli" / "carlegid_cli"
    fake.mkdir(parents=True)
    (fake / "__init__.py").write_text("")
    (fake / "__main__.py").write_text(
        "import json, os, sys\n"
        "context = sys.stdin.read()\n"
        "print(json.dumps({'type': 'result', 'conversation_id': 'c5', 'exit_code': 2, 'result': "
        "'argv=' + ' '.join(sys.argv[1:4]) + ' ctx=' + context + ' token=' + os.environ.get('CARLEGID_TOKEN', '')}))\n"
        "sys.exit(2)\n")
    diff = tmp_path / "pr.diff"
    diff.write_text("+added line")
    outputs = tmp_path / "github_output"
    environment = env(token="tok", python=sys.executable, **{"context-file": str(diff)}) | {
        "GITHUB_OUTPUT": str(outputs)}
    monkeypatch.setattr(run_action, "CLI_DIR", fake.parent)      # the fake CLI package instead of the real one
    assert run_action.main(environment) == 2               # a denied permission fails the step
    text = outputs.read_text()
    assert "argv=ask - Review this ctx=+added line token=tok" in text and "exit-code<<" in text and "\n2\n" in text
    assert run_action.main(environment | {"INPUT_FAIL_ON_ERROR": "false"}) == 0
    capsys.readouterr()
