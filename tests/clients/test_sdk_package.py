"""
Package and stability of carlegid_sdk (S6, docs/SDK_PLAN.md section 8):
  - one version: carlegid_sdk.__version__ (version.py, read by pyproject.toml), carlegid_client.__version__, the
    carlegid-client alias (same version, depends on exactly that carlegid-sdk), and a CHANGELOG.md section for it;
  - the distribution is carlegid-sdk with the carlegid-sdk command; both import packages are shipped;
  - renamed options: the old form accepted with a DeprecationWarning naming the new one and the removal version
    (constructor, copy(), reading and setting the attribute); both forms at once a TypeError; the request body
    carries the value under the engine's field as before.
"""

from __future__ import annotations

import re
import tomllib
import warnings
from pathlib import Path

import pytest

import tests.support.in_memory_engine  # noqa: F401  (puts integrations/python-client on sys.path)
import carlegid_client
import carlegid_sdk
from carlegid_sdk import CarlEgidOptions, compat
from carlegid_sdk.options import RENAMED_OPTIONS

PACKAGE = Path(__file__).resolve().parents[2] / "integrations" / "python-client"


def test_one_version_everywhere():
    version = carlegid_sdk.__version__
    assert re.fullmatch(r"\d+\.\d+\.\d+", version)
    assert carlegid_client.__version__ == version
    project = tomllib.loads((PACKAGE / "pyproject.toml").read_text())
    assert project["project"]["name"] == "carlegid-sdk" and project["project"]["dynamic"] == ["version"]
    assert project["tool"]["setuptools"]["dynamic"]["version"] == {"attr": "carlegid_sdk.version.__version__"}
    assert project["project"]["scripts"] == {"carlegid-sdk": "carlegid_sdk.cli:main"}
    assert set(project["tool"]["setuptools"]["packages"]) == {"carlegid_sdk", "carlegid_client"}
    alias = tomllib.loads((PACKAGE / "carlegid-client-alias" / "pyproject.toml").read_text())["project"]
    assert alias["name"] == "carlegid-client" and alias["version"] == version
    assert alias["dependencies"] == [f"carlegid-sdk=={version}"]
    changelog = (PACKAGE / "CHANGELOG.md").read_text()
    assert f"## {version} (" in changelog
    assert "CHANGELOG.md" in (PACKAGE / "README.md").read_text()


def test_renamed_option_in_the_constructor():
    with pytest.warns(DeprecationWarning, match=r"'max_steps' is deprecated since carlegid-sdk 0\.4\.0 and goes "
                                                r"away in 2\.0\.0: use 'max_turns'") as caught:
        options = CarlEgidOptions(max_steps=7, system_prompt_append="Be brief.")
    assert len(caught) == 2 and all(w.filename == __file__ for w in caught)     # the warning points at the caller
    assert options.max_turns == 7 and options.append_system_prompt == "Be brief."
    body = options.body("hi", None)
    assert body["max_steps"] == 7 and body["system_prompt_append"] == "Be brief."


def test_renamed_option_copy_and_attributes():
    options = CarlEgidOptions(max_turns=3)
    with pytest.warns(DeprecationWarning):
        changed = options.copy(max_steps=5)
    assert changed.max_turns == 5 and options.max_turns == 3
    with pytest.warns(DeprecationWarning):
        assert changed.max_steps == 5
    with pytest.warns(DeprecationWarning):
        changed.system_prompt_append = "x"
    assert changed.append_system_prompt == "x" and "system_prompt_append" not in vars(changed)
    with warnings.catch_warnings():
        warnings.simplefilter("error")                    # the current names never warn
        CarlEgidOptions(max_turns=2, append_system_prompt="y").copy(model="m")
    with pytest.raises(AttributeError):
        changed.not_an_option  # noqa: B018


def test_both_forms_is_an_error():
    with pytest.raises(TypeError, match="not both"):
        CarlEgidOptions(max_steps=1, max_turns=2)
    with pytest.raises(TypeError):
        CarlEgidOptions(no_such_option=1)


def test_the_helper_on_another_class():
    from dataclasses import dataclass

    @dataclass
    class Thing:
        size: int = 0

    compat.accept_renamed(Thing, {"length": compat.renamed("length", "size", since="1.0.0", removed_in="2.0.0")})
    with pytest.warns(DeprecationWarning, match="Thing: 'length'"):
        assert Thing(length=4).size == 4
    assert set(RENAMED_OPTIONS) == {"max_steps", "system_prompt_append"}
    assert isinstance(RENAMED_OPTIONS["max_steps"], carlegid_sdk.Renamed)
