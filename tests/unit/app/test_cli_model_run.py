"""
`carlegid run MODEL [question]` (integrations/cli/carlegid_cli/model_run.py): an installed model is used at once; a
missing one is downloaded ONLY after the owner typed "yes" to a prompt naming its size and licence. The download
program is always a fake recorder here: nothing is ever downloaded, no network, no engine.
"""

from __future__ import annotations

import argparse
import io
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PROJECT_ROOT / "integrations" / "cli"))

from carlegid_cli import app, inputs, model_run  # noqa: E402
from carlegid_cli.client import EngineError  # noqa: E402

CATALOGUE = {"models": [{"name": "qwen3:8b", "size_gb": 5.2, "licence": "Apache 2.0",
                         "fit": {"verdict": "gpu", "usable_ctx": 32768}}],
             "proposals": {}}


class FakeClient:
    base_url = "http://127.0.0.1:1"

    def __init__(self, installed=(), status=0):
        self.installed, self.status, self.calls = list(installed), status, []

    def get(self, path):
        self.calls.append(("GET", path))
        if path.startswith("/api/models"):
            return [{"name": name} for name in self.installed]
        if self.status:
            raise EngineError(self.status, "reserved for the owner")
        return CATALOGUE

    def post(self, path, body=None):
        self.calls.append(("POST", path))
        return []


class Session:
    def __init__(self, client):
        self.client, self.err, self.model, self.errors = client, io.StringIO(), None, []
        self.options = argparse.Namespace(prompter=None)

    def error(self, text):
        self.errors.append(text)

    def info(self, text):
        self.err.write(text + "\n")


class Pull:
    """The `ollama pull` stand-in: records the command, never runs anything."""

    def __init__(self, code=0):
        self.commands, self.code = [], code

    def __call__(self, argv):
        self.commands.append(argv)
        return self.code


def offer(session, name, answer, *, free_gb=100.0, pull=None, which="/usr/bin/ollama"):
    asked = []
    prompter = None if answer is None else (lambda question: asked.append(question) or answer)
    code = model_run.offer_download(session, name, prompter, runner=pull or Pull(), which=lambda program: which,
                                    disk_free=lambda folder: int(free_gb * model_run.GB))
    return code, asked


# --------------------------------------------------------------------------- #
# Which form of run
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("words, expected", [
    (["qwen3:8b"], "qwen3:8b"), (["hf.co/org/Repo-GGUF:Q4_K_M", "hi"], "hf.co/org/Repo-GGUF:Q4_K_M"),
    (["llama3.2:latest"], "llama3.2:latest"), (["llama3.2"], None), (["fix the bug"], None), (["-"], None), ([], None)])
def test_model_reference(words, expected):
    assert inputs.model_reference(words) == expected


def test_a_project_or_a_recipe_keeps_the_coding_forms():
    parser = argparse.ArgumentParser()
    for project, recipe in (("/p", None), (None, "r.yaml")):
        args = argparse.Namespace(project=project, recipe=recipe, prompt=["qwen3:8b"], params=None, image=None,
                                  output_schema=None)
        inputs.check_run(parser, args)
        assert args.model_form is False


def test_run_without_anything_is_still_a_usage_error():
    with pytest.raises(SystemExit) as stopped:
        app.main(["run", "--engine", "http://127.0.0.1:1"], stdin=io.StringIO(), stdout=io.StringIO(),
                 stderr=io.StringIO(), prompter=None)
    assert stopped.value.code == 2


# --------------------------------------------------------------------------- #
# Installed: used at once
# --------------------------------------------------------------------------- #

def test_an_installed_model_answers_the_question(monkeypatch):
    seen = {}
    monkeypatch.setattr(app, "cmd_ask", lambda session, args, stdin: seen.update(model=session.model,
                                                                                   prompt=args.prompt) or 0)
    monkeypatch.setattr(model_run, "offer_download", lambda *a, **k: pytest.fail("no download for an installed model"))
    session = Session(FakeClient(installed=["qwen3:8b"]))
    args = argparse.Namespace(prompt=["qwen3:8b", "hello", "there"])
    assert model_run.cmd_run_model(session, args, io.StringIO()) == 0
    assert seen == {"model": "qwen3:8b", "prompt": ["hello", "there"]}
    assert "/v1" in session.err.getvalue()


def test_without_a_question_the_chat_opens(monkeypatch):
    seen = {}
    monkeypatch.setattr(app, "cmd_chat", lambda session, args: seen.update(model=session.model) or 0)
    session = Session(FakeClient(installed=["llama3.2:latest"]))
    assert model_run.cmd_run_model(session, argparse.Namespace(prompt=["llama3.2"]), io.StringIO()) == 0
    assert seen == {"model": "llama3.2:latest"}


# --------------------------------------------------------------------------- #
# Not installed: consent first
# --------------------------------------------------------------------------- #

def test_the_prompt_names_size_licence_and_fit_and_yes_pulls():
    session, pull = Session(FakeClient()), Pull()
    code, asked = offer(session, "qwen3:8b", "yes", pull=pull)
    text = session.err.getvalue()
    assert code == 0 and asked and "5.2 GB" in text and "Apache 2.0" in text and "whole on the GPU" in text
    assert pull.commands == [["/usr/bin/ollama", "pull", "qwen3:8b"]]
    assert ("POST", "/api/models/refresh") in session.client.calls


@pytest.mark.parametrize("answer", ["y", "", "no", None])
def test_anything_but_a_typed_yes_downloads_nothing(answer):
    session, pull = Session(FakeClient()), Pull()
    code, _ = offer(session, "qwen3:8b", answer, pull=pull)
    assert code == 2 and pull.commands == []
    if answer is None:
        assert "ollama pull qwen3:8b" in session.errors[-1]


def test_not_enough_disk_refuses_before_asking():
    session, pull = Session(FakeClient()), Pull()
    code, asked = offer(session, "qwen3:8b", "yes", free_gb=3.0, pull=pull)
    assert code == 1 and not asked and pull.commands == [] and "not enough disk" in session.errors[-1]


def test_an_unknown_word_is_never_offered_for_download():
    session, pull = Session(FakeClient()), Pull()
    code, asked = offer(session, "fix", "yes", pull=pull)
    assert code == 1 and not asked and pull.commands == [] and "--project" in session.errors[-1]


def test_an_explicit_reference_outside_the_catalogue_says_unknown():
    session, pull = Session(FakeClient()), Pull()
    code, _ = offer(session, "hf.co/org/repo:Q4_K_M", "yes", pull=pull)
    assert code == 0 and "unknown" in session.err.getvalue() and "model's card" in session.err.getvalue()


def test_only_the_owner_may_add_a_model():
    session, pull = Session(FakeClient(status=403)), Pull()
    code, asked = offer(session, "qwen3:8b", "yes", pull=pull)
    assert code == 2 and not asked and pull.commands == [] and "only the owner" in session.errors[-1]


def test_no_ollama_program_and_a_failed_pull_are_errors():
    session = Session(FakeClient())
    assert offer(session, "qwen3:8b", "yes", which=None)[0] == 1
    assert offer(session, "qwen3:8b", "yes", pull=Pull(code=1))[0] == 1


def test_the_ollama_models_folder():
    assert model_run.ollama_models_folder({"OLLAMA_MODELS": str(PROJECT_ROOT)}) == PROJECT_ROOT


@pytest.mark.skipif(sys.platform == "win32", reason="pseudo-terminals are POSIX")
def test_tty_prompter_reads_a_real_terminal():
    """A terminal cannot seek: opened "r+" in text mode it raised, and every consent question was skipped (2026-12-01)."""
    import os

    from carlegid_cli.turn import tty_prompter

    master, slave = os.openpty()
    try:
        prompt = tty_prompter(os.ttyname(slave))
        assert prompt is not None
        os.write(master, b"no\n")
        assert prompt("Download it? Type yes to agree: ").strip() == "no"
        assert b"Download it?" in os.read(master, 1024)
    finally:
        os.close(master)
        os.close(slave)


def test_tty_prompter_without_a_terminal_is_none(tmp_path):
    from carlegid_cli.turn import tty_prompter

    assert tty_prompter(str(tmp_path / "no-such-terminal")) is None
