"""
The destructive-action guard on Julia and R cells of a CodiCEBook (engine/security/guards/destructive_julia_r.py):
deletes, moves, forced copies and shell commands are found by reading the calls (a literal path judged as the shell's,
a computed one asked, fail closed), never in comments or inside strings; a plain computation asks nothing; a delete
of a user's file outside the notebook's folder waits for the owner's confirmation, as a Python cell's.
"""

from __future__ import annotations

from engine.security.guards.destructive_guard import GuardEnv, assess_candidates
from engine.security.guards.destructive_julia_r import julia_candidates, language_candidates, r_candidates


def _seen(found):
    return [(c.kind, c.invocation.argv, c.recursive, bool(c.data.get("unknown_targets"))) for c in found]


def test_julia_calls_are_found_and_text_is_not():
    assert _seen(julia_candidates("x = 1 + 1\nplot(x)")) == []
    assert _seen(julia_candidates('rm("data.csv")')) == [("delete", ["rm", "data.csv"], False, False)]
    assert _seen(julia_candidates('Base.rm(out; recursive=true)')) == [("delete", [], True, True)]
    assert _seen(julia_candidates('rm("$folder/x")')) == [("delete", [], False, True)]       # interpolated: computed
    assert _seen(julia_candidates('mv("a.txt", "b.txt")')) == [("overwrite", ["mv", "a.txt", "b.txt"], False, False)]
    assert _seen(julia_candidates('cp("a", "b"; force=true)')) == [("overwrite", ["cp", "a", "b"], False, False)]
    assert _seen(julia_candidates('cp("a", "b")')) == []                                    # refuses to overwrite
    assert _seen(julia_candidates('run(`rm -rf /data/x`)'))[0][:3] == ("delete", ["rm", "-rf", "/data/x"], True)
    assert _seen(julia_candidates("run(command)")) == [("unknown", [], False, False)]        # a computed command
    assert _seen(julia_candidates(";rm -rf build"))[0][:2] == ("delete", ["rm", "-rf", "build"])   # shell mode
    assert _seen(julia_candidates('ccall(:unlink, Cint, (Cstring,), "x")')) == [("unknown", [], False, False)]
    assert _seen(julia_candidates('# rm("x")\n#= rm("y") =#\nprintln("rm(\\"z\\")")')) == []
    assert _seen(julia_candidates("y = A' * B'; rm(\"k\")")) == [("delete", ["rm", "k"], False, False)]   # adjoints
    assert _seen(julia_candidates('read("file.csv", String)')) == []
    assert all(candidate.data["python"] for candidate in julia_candidates('rm(p)'))         # computed: asked


def test_r_calls_are_found_and_text_is_not():
    assert _seen(r_candidates("x <- 1 + 1\nsummary(x)")) == []
    assert _seen(r_candidates('unlink("a.csv")')) == [("delete", ["rm", "a.csv"], False, False)]
    assert _seen(r_candidates("unlink(d, recursive = TRUE)")) == [("delete", [], True, True)]
    assert _seen(r_candidates('file.remove("a", "b")')) == [("delete", ["rm", "a"], False, False),
                                                           ("delete", ["rm", "b"], False, False)]
    assert _seen(r_candidates("fs::dir_delete('out')")) == [("delete", ["rm", "-r", "out"], True, False)]
    assert _seen(r_candidates('file.rename("a", "b")')) == [("overwrite", ["mv", "a", "b"], False, False)]
    assert _seen(r_candidates('file.copy("a", "b", overwrite = TRUE)')) == [("overwrite", ["cp", "a", "b"], False, False)]
    assert _seen(r_candidates('file.copy("a", "b")')) == []
    assert _seen(r_candidates('system("rm -rf x")'))[0][:3] == ("delete", ["rm", "-rf", "x"], True)
    assert _seen(r_candidates('system2("rm", c("-rf", "x"))'))[0][:3] == ("delete", ["rm", "-rf", "x"], True)
    assert _seen(r_candidates('system2("ls")')) == []
    assert _seen(r_candidates('system(paste("rm", f))')) == [("unknown", [], False, False)]
    assert _seen(r_candidates('system2("rm", args = c("-f", f))')) == [("unknown", [], False, False)]
    assert _seen(r_candidates("tools::pskill(123)")) == [("kill", ["kill", "123"], False, False)]
    assert _seen(r_candidates('# unlink("x")\nprint("unlink(x)")')) == []
    assert language_candidates("r", ['unlink("a")', "1"]) and not language_candidates("julia", ['unlink("a")'][1:])


def test_a_delete_outside_the_notebook_folder_waits_for_the_owner(tmp_path):
    folder = tmp_path / "codicebook" / "nb"
    folder.mkdir(parents=True)
    precious = tmp_path / "results.csv"
    precious.write_text("x")
    env = GuardEnv(cwd=folder, workspace=folder, deletion_guard=True)
    for language, code in (("julia", f'rm("{precious}")'), ("r", f'unlink("{precious}")'),
                           ("julia", "rm(somewhere; recursive=true)"), ("r", f'system("rm -rf {tmp_path}")')):
        assessment = assess_candidates(language_candidates(language, [code]), env)
        assert assessment.requires_confirmation, (language, code)
    for language, code in (("julia", "x = sum(1:10)"), ("r", "x <- mean(c(1, 2, 3))")):
        assert not assess_candidates(language_candidates(language, [code]), env).requires_confirmation
