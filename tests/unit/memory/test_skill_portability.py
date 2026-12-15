"""
SKC-1: skills that travel (engine/memory/skill_editor/portable.py, creator.py).

  - export -> import gives back the same files, byte for byte (a folder shaped like an anthropics/skills skill, with
    scripts/ and references/ and a binary asset);
  - an archive with the skill folder at its root, or SKILL.md at the root, imports; .skill and .zip alike;
  - untrusted input: zip-slip, absolute paths, symbolic links, encrypted members, too many / too large files, more
    than one skill are refused; scripts are written without the executable bit and never run;
  - an existing skill is never overwritten; a new name renames the frontmatter's name and the folder only;
  - the creator writes a new standard folder, refuses a non-standard draft and a taken name;
  - a learned skill's export follows the standard.
"""

from __future__ import annotations

import io
import os
import stat
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.memory import agent_skills, skill_spec
from engine.memory.agent_skills import AgentSkillLibrary
from engine.memory.skill_editor import creator, portable
from engine.memory.skill_editor.editor import EditorError

SKILL_MD = """---
name: pdf
description: Comprehensive PDF manipulation toolkit for extracting text and tables, creating new PDFs, merging and \
splitting documents. Use when Claude needs to fill in a PDF form or process PDF documents at scale.
license: Proprietary. LICENSE.txt has complete terms
---

# PDF Processing Guide

## Quick start
Run `scripts/check_fillable_fields.py` first. For forms read [FORMS.md](forms.md); the advanced API is in
[reference.md](references/reference.md).
"""
PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256))


def anthropic_shaped(root: Path) -> Path:
    folder = root / "pdf"
    (folder / "scripts").mkdir(parents=True)
    (folder / "references").mkdir()
    (folder / "assets").mkdir()
    (folder / "SKILL.md").write_text(SKILL_MD, encoding="utf-8")
    (folder / "forms.md").write_text("# Forms\n\nFill the fields one by one.\n", encoding="utf-8")
    (folder / "references" / "reference.md").write_text("# Reference\n\npypdf, pdfplumber.\n", encoding="utf-8")
    script = folder / "scripts" / "check_fillable_fields.py"
    script.write_text("import sys\nprint('fields of', sys.argv[1])\n", encoding="utf-8")
    script.chmod(0o755)
    (folder / "assets" / "logo.png").write_bytes(PNG)
    (folder / "LICENSE.txt").write_text("All rights reserved.\n", encoding="utf-8")
    return folder


def tree(folder: Path) -> dict[str, bytes]:
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in sorted(folder.rglob("*"))
            if path.is_file()}


def services_with(home: Path):
    return SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(portable_skills=True, forked_skills=False)),
                           agent_skill_library=AgentSkillLibrary(home=lambda: home, plugins=lambda: []))


def zip_of(members: dict[str, bytes], tweak=None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in members.items():
            info = zipfile.ZipInfo(name)
            if tweak:
                tweak(info)
            archive.writestr(info, data)
    return buffer.getvalue()


def test_an_anthropic_shaped_skill_validates_and_round_trips(tmp_path):
    source = anthropic_shaped(tmp_path / "from")
    package, data = portable.folder_archive(source)
    report = package.report(strict=True)
    assert report.ok, report.errors
    names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    assert "pdf/SKILL.md" in names and "pdf/scripts/check_fillable_fields.py" in names and "pdf/assets/logo.png" in names
    assert portable.archive_bytes(package) == data                          # the same skill, the same archive
    archive = tmp_path / "pdf.skill"
    archive.write_bytes(data)
    imported = portable.read_path(str(archive))
    target = portable.install(imported, tmp_path / "home" / ".agents" / "skills")
    assert tree(target) == tree(source)                                     # byte for byte
    script = target / "scripts" / "check_fillable_fields.py"
    assert not script.stat().st_mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)   # written, never executable
    assert agent_skills.AgentSkillLibrary(home=lambda: tmp_path / "home", plugins=lambda: []).get("pdf") is not None
    # a .zip of the same bytes, and the folder itself, import the same
    (tmp_path / "pdf.zip").write_bytes(data)
    assert portable.read_path(str(tmp_path / "pdf.zip")).files == imported.files
    assert portable.read_path(str(source)).files == imported.files
    assert portable.read_path(str(source / "SKILL.md")).folder == "pdf"


def test_an_existing_skill_is_never_overwritten_and_a_new_name_renames_only_the_name(tmp_path):
    source = anthropic_shaped(tmp_path / "from")
    root = tmp_path / "skills"
    package = portable.read_folder(source)
    portable.install(package, root)
    before = tree(root / "pdf")
    with pytest.raises(portable.SkillExists):
        portable.install(package, root)
    assert tree(root / "pdf") == before and [p.name for p in root.iterdir()] == ["pdf"]   # no leftover staging folder
    renamed = portable.renamed(package, "pdf-forms")
    assert renamed.folder == "pdf-forms" and renamed.report(strict=True).ok
    text = renamed.files["SKILL.md"].decode()
    assert text == SKILL_MD.replace("name: pdf\n", "name: pdf-forms\n")      # nothing else of the file changed
    assert {k: v for k, v in renamed.files.items() if k != "SKILL.md"} == \
        {k: v for k, v in package.files.items() if k != "SKILL.md"}


def test_a_root_level_skill_md_archive_imports_under_its_name(tmp_path):
    package = portable.read_archive(zip_of({"SKILL.md": SKILL_MD.encode(), "forms.md": b"# Forms\n",
                                            "references/reference.md": b"x"}))
    assert package.folder == "pdf" and package.report(strict=True).ok


@pytest.mark.parametrize("members", [
    {"../evil/SKILL.md": b"x"}, {"/etc/SKILL.md": b"x"}, {"pdf/../../x": b"x", "pdf/SKILL.md": b"x"},
    {"pdf\\SKILL.md": b"x"}, {"C:/pdf/SKILL.md": b"x"}])
def test_unsafe_archive_paths_are_refused(members):
    with pytest.raises(portable.PackageProblem) as caught:
        portable.read_archive(zip_of(members))
    assert caught.value.status == 400


def test_symbolic_links_encryption_and_sizes_are_refused(tmp_path, monkeypatch):
    def link(info):
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
    with pytest.raises(portable.PackageProblem, match="symbolic link"):
        portable.read_archive(zip_of({"pdf/SKILL.md": SKILL_MD.encode(), "pdf/secret": b"/etc/passwd"}, link))

    plain = bytearray(zip_of({"pdf/SKILL.md": SKILL_MD.encode()}))
    central = plain.index(b"PK\x01\x02")
    plain[central + 8] |= 0x1                                   # the central directory says: encrypted
    with pytest.raises(portable.PackageProblem):
        portable.read_archive(bytes(plain))
    source = anthropic_shaped(tmp_path / "from")
    os.symlink("/etc/passwd", source / "references" / "passwd")
    with pytest.raises(portable.PackageProblem, match="symbolic link"):
        portable.read_folder(source)
    monkeypatch.setattr(portable, "MAX_FILES", 3)
    with pytest.raises(portable.PackageProblem, match="too large"):
        portable.read_archive(zip_of({f"pdf/f{i}.md": b"x" for i in range(5)} | {"pdf/SKILL.md": b"x"}))
    monkeypatch.setattr(portable, "MAX_FILES", 200)
    monkeypatch.setattr(portable, "MAX_FILE_BYTES", 1000)
    bomb = zip_of({"pdf/SKILL.md": SKILL_MD.encode(), "pdf/big.bin": b"\0" * 5000})
    with pytest.raises(portable.PackageProblem, match="too large"):
        portable.read_archive(bomb)


def test_more_than_one_skill_nothing_found_and_not_a_zip(tmp_path):
    two = zip_of({"a/SKILL.md": b"x", "b/SKILL.md": b"y"})
    with pytest.raises(portable.PackageProblem, match="more than one skill"):
        portable.read_archive(two)
    with pytest.raises(portable.PackageProblem) as caught:
        portable.read_archive(zip_of({"a/readme.md": b"x"}))
    assert caught.value.status == 404
    with pytest.raises(portable.PackageProblem, match="not a valid zip"):
        portable.read_archive(b"not a zip")
    (tmp_path / "skill.tar").write_bytes(b"x")
    with pytest.raises(portable.PackageProblem, match="Only .skill and .zip"):
        portable.read_path(str(tmp_path / "skill.tar"))
    with pytest.raises(portable.PackageProblem, match="full path"):
        portable.read_path("relative/path")


def test_a_non_standard_import_is_checked_and_refused(tmp_path):
    home = tmp_path / "home"
    bad = portable.Package(folder="My_Skill", files={"SKILL.md": b"---\nname: My_Skill\ndescription: does it\n---\nx"})
    found = creator.bring_in(services_with(home), bad, location="home_agents", name="", dry_run=True,
                             project_root=None, home=home)
    assert not found["imported"] and any(item["key"].startswith("Name: only") for item in found["errors"])
    with pytest.raises(EditorError) as caught:
        creator.bring_in(services_with(home), bad, location="home_agents", name="", dry_run=False, project_root=None,
                         home=home)
    assert caught.value.status == 400 and not (home / ".agents" / "skills").exists()
    fixed = creator.bring_in(services_with(home), bad, location="home_agents", name="my-skill", dry_run=False,
                             project_root=None, home=home)
    assert fixed["imported"] and Path(fixed["path"]).read_text().startswith("---\nname: my-skill\n")
    with pytest.raises(EditorError) as taken:
        creator.bring_in(services_with(home), bad, location="home_agents", name="my-skill", dry_run=False,
                         project_root=None, home=home)
    assert taken.value.status == 409


def test_the_creator_writes_a_new_standard_folder(tmp_path):
    home, project = tmp_path / "home", tmp_path / "project"
    services = services_with(home)
    assert [item["id"] for item in creator.locations(None, home)] == ["home_agents", "home_claude"]
    assert [item["id"] for item in creator.locations(project, home)][2:] == ["project_agents", "project_claude"]
    fields = {"location": "home_claude", "name": "weekly-report",
              "description": "Builds the weekly sales report from the CSV exports. Use when the user asks for the "
                             "weekly report or the sales summary.",
              "body": skill_spec.template_body("weekly-report") + "\nSee [the columns](references/columns.md).\n",
              "files": {"references/columns.md": "# Columns\n\ndate, amount\n"}}
    checked = creator.check_draft(services, fields, None, home)
    assert checked["errors"] == [] and checked["path"] == str(home / ".claude" / "skills" / "weekly-report")
    assert agent_skills.SKILL_GUARD in checked["block"] and "### Best match: weekly-report" in checked["section"]
    created = creator.create(services, fields, None, home)
    folder = Path(created["folder"])
    assert sorted(tree(folder)) == ["SKILL.md", "references/columns.md"]
    assert portable.read_folder(folder).report(strict=True).ok
    with pytest.raises(EditorError) as again:
        creator.create(services, fields, None, home)
    assert again.value.status == 409
    for bad in ({"name": "Weekly Report"}, {"description": ""}, {"files": {"../x.md": "x"}}, {"location": "nowhere"},
                {"location": "project_agents"}):
        with pytest.raises(EditorError) as refused:
            creator.create(services, {**fields, "name": "other", **bad}, None, home)
        assert refused.value.status == 400, bad
    assert sorted(p.name for p in (home / ".claude" / "skills").iterdir()) == ["weekly-report"]


def test_export_refuses_a_non_standard_folder_and_redacts_secrets(tmp_path):
    folder = tmp_path / "my_skill"
    folder.mkdir()
    (folder / "SKILL.md").write_text("---\nname: my_skill\ndescription: does things for the user when asked\n---\n"
                                     "x\n", encoding="utf-8")
    with pytest.raises(EditorError) as caught:
        creator.export_archive(str(folder / "SKILL.md"))
    assert caught.value.status == 400
    good = tmp_path / "token-skill"
    good.mkdir()
    secret = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
    (good / "SKILL.md").write_text("---\nname: token-skill\ndescription: Calls the API with the token when the user "
                                   f"asks for it\n---\nUse the token {secret}.\n", encoding="utf-8")
    name, data = creator.export_archive(str(good / "SKILL.md"))
    text = zipfile.ZipFile(io.BytesIO(data)).read("token-skill/SKILL.md").decode()
    assert name == "token-skill" and secret not in text


def test_a_learned_skills_export_follows_the_standard():
    files = agent_skills.skill_folder_files({"name": "claude_monthly_report", "language": "procedure",
                                             "description": "Builds the <b>monthly</b> report when the user asks",
                                             "code": "1. collect"})
    package = portable.Package(folder="monthly-report", files={k: v.encode() for k, v in files.items()})
    assert package.report(strict=True).ok, package.report(strict=True).errors
    folder, data = agent_skills.skill_folder_zip({"name": "claude_monthly_report", "language": "procedure",
                                                  "description": "d" * 30, "code": "1. collect"})
    assert folder == "monthly-report" and "monthly-report/SKILL.md" in zipfile.ZipFile(io.BytesIO(data)).namelist()


def test_spec_status_of_folders(tmp_path):
    source = anthropic_shaped(tmp_path)
    assert creator.spec_status(str(source / "SKILL.md"))["standard"] is True
    (source / "SKILL.md").write_text(SKILL_MD.replace("name: pdf", "name: PDF"), encoding="utf-8")
    status = creator.spec_status(str(source / "SKILL.md"))
    assert status["standard"] is False and status["errors"] >= 1 and status["first"]


def test_a_skills_test_cases_are_not_among_its_bundled_files(tmp_path):
    """SKC-2's evals/ at the root of a skill are its test cases, not files the skill uses: the "Bundled files" line of
    an inlined skill leaves them out (a nested evals/ folder is an ordinary folder)."""
    from engine.memory import agent_skills

    folder = tmp_path / "csv-summary"
    (folder / "evals" / "one").mkdir(parents=True)
    (folder / "evals" / "one" / "prompt.md").write_text("p")
    (folder / "references" / "evals").mkdir(parents=True)
    (folder / "references" / "evals" / "notes.md").write_text("n")
    (folder / "SKILL.md").write_text("---\nname: csv-summary\ndescription: d\n---\nbody\n")
    assert agent_skills.bundled_files(folder) == ["references/evals/notes.md"]
