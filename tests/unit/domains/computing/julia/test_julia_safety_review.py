"""
The Julia destructive guard against the misses found in the review of 2026-10-29: rm as a value, command literals
run by readchomp / eachline / |> run, pipelines of non-literal commands, character literals that look like quotes,
and files overwritten by write / open.
"""

from __future__ import annotations

import pytest

from engine.domains.computing.julia import safety
from engine.security.guards.destructive_model import GuardEnv


@pytest.fixture()
def env(tmp_path):
    (tmp_path / "data.csv").write_text("1,2\n")
    return GuardEnv(cwd=tmp_path, workspace=tmp_path / "ws")


@pytest.mark.parametrize("code", [
    'foreach(rm, readdir("out"; join=true))',
    "map(Base.Filesystem.unlink, files)",
    "readchomp(`rm -rf data.csv`)", "readlines(`rm data.csv`)", "for l in eachline(`rm data.csv`) end",
    "readline(`rm data.csv`)",
    "`rm data.csv` |> run", "cmd |> run", "foreach(run, cmds)",
    'run(pipeline(cmd, stdout="log.txt"))', 'run(pipeline(`ls`, stdout="data.csv"))', 'run(pipeline(`ls`, "data.csv"))',
    "c = '\"'; rm(\"data.csv\")", "c = '`'; rm(\"data.csv\")",
    'write("data.csv", "x")', 'p = "data.csv"; write(p, "x")', 'write(joinpath(d, "a.txt"), "x")',
    'open("data.csv", "w") do io; write(io, 1); end', 'open(io -> write(io, 1), "data.csv", "w")',
    'f = open("data.csv"; write=true)', "open(path, \"w\")",
])
def test_destructive_julia_asks(code, env):
    assert safety.assess_julia(code, env).requires_confirmation, code


@pytest.mark.parametrize("code", [
    "`ls` |> run", "run(pipeline(`ls`, stdout=devnull))", 'open("data.csv") do io; read(io, String); end',
    'write(stdout, "x")', 'io = IOBuffer(); write(io, 1)', 'write("new.txt", "x")', 'open("data.csv", "a") do io end',
    "success = true; x = A' * b", "println('#', 1); y = 2", "x = 1  # it's fine",
])
def test_harmless_julia_does_not_ask(code, env):
    assert not safety.assess_julia(code, env).requires_confirmation, code


def test_character_literals_do_not_open_strings():
    assert safety.strip_comments("println('#', 1) # c\nz = '\\'' # d") == "println('#', 1) \nz = '\\'' "
    calls = safety.destructive_calls("q = '\"'\nrm(\"a.txt\")\nr = A'\n")
    assert [(c.text, c.shell) for c in calls] == [('rm("a.txt")', "rm a.txt")]


def test_function_values_only_where_a_function_is_passed():
    for code in ("foreach(rm, xs)", "f = rm", "cmds .|> run", "g = run ∘ f", "map(mv, a, b)"):
        assert safety.destructive_calls(code), code
    for code in ("ok = success\nif success println(1) end", "x == rm", "success::Bool = true", "run = 3"):
        assert safety.destructive_calls(code) == [], code
