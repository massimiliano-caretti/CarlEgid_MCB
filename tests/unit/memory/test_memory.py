"""
Wave 2, F-C2 (engine/memory): the 8000-char cap of the permanent instructions never cuts the learned-rules block,
the skill library's dedupe path updates language and file path too.
"""

from __future__ import annotations

from engine.memory.feedback_learner import BLOCK_END, BLOCK_START, replace_block
from engine.memory.user_instructions import MAX_INSTRUCTIONS_CHARS, UserInstructions


def test_learned_block_survives_the_cap(tmp_path, caplog):
    instructions = UserInstructions(tmp_path / "INSTRUCTIONS.md")
    user_part = "# Permanent instructions\n" + "x" * (MAX_INSTRUCTIONS_CHARS + 500)
    saved = instructions.write(replace_block(user_part, ["Be brief.", "Use tables."]))
    assert len(saved) <= MAX_INSTRUCTIONS_CHARS
    assert BLOCK_START in saved and BLOCK_END in saved and "- Use tables." in saved
    assert saved.startswith("# Permanent instructions\nxxx")       # the user's part is the one truncated
    assert "truncated" in caplog.text


def test_block_in_the_middle_keeps_text_after_it_when_room(tmp_path):
    instructions = UserInstructions(tmp_path / "INSTRUCTIONS.md")
    text = replace_block("head", ["Rule."]) + "\ntail\n"
    assert instructions.write(text) == text                          # under the cap: unchanged


def test_text_without_block_is_cut_as_before(tmp_path):
    instructions = UserInstructions(tmp_path / "INSTRUCTIONS.md")
    text = "y" * (MAX_INSTRUCTIONS_CHARS + 10)
    assert instructions.write(text) == text[:MAX_INSTRUCTIONS_CHARS]


# ---------------------------------------------------------------------------
# engine/knowledge/mail_source.folder_slug
# ---------------------------------------------------------------------------

def test_folder_slug_no_collision_between_lossy_and_literal_names():
    from engine.knowledge.mail_source import folder_slug
    folders = ["Work/A", "Work_A"]
    slugs = [folder_slug(f, folders) for f in folders]
    assert len(set(slugs)) == 2
    assert slugs[1] == "Work_A"                                       # the literal name keeps its prefix
    assert slugs[0].startswith("Work_A_") and slugs[0] == folder_slug("Work/A", folders)   # stable


def test_folder_slug_unchanged_without_collision():
    from engine.knowledge.mail_source import folder_slug
    assert folder_slug("[Gmail]/Sent Mail", ["INBOX", "[Gmail]/Sent Mail"]) == "Gmail_Sent_Mail"
    assert folder_slug("Work/A") == "Work_A"


def test_sync_mailbox_keeps_both_colliding_folders(tmp_path):
    from engine.knowledge import mail_source

    class FakeImap:
        def __init__(self):
            self.folder = None

        def status(self, folder, what):
            return "OK", [b'"x" (UIDVALIDITY 1)']

        def select(self, folder, readonly=True):
            self.folder = folder
            return "OK", [b"1"]

        def uid(self, command, *args):
            if command == "search":
                return "OK", [b"7"]
            body = self.folder.encode()
            return "OK", [(b"1 (UID 7 BODY[] {%d}" % len(body), body), b")"]

        def logout(self):
            pass

    stats = mail_source.sync_mailbox(None, ["Work/A", "Work_A"], tmp_path, connect=lambda account: FakeImap())
    assert stats["added"] == 2
    assert len(list(tmp_path.glob("*.eml"))) == 2


# ---------------------------------------------------------------------------
# engine/memory/skill_library.SkillLibrary.save (dedupe path)
# ---------------------------------------------------------------------------

def test_dedupe_updates_language_and_file_path(tmp_path):
    import asyncio
    from pathlib import Path

    from engine.memory.skill_library import PROCEDURE_LANGUAGE, SkillLibrary
    from engine.storage.database import Database

    class SameVector:
        async def embed(self, model, texts):
            return [[1.0, 0.0, 0.0] for _ in texts]

    database = Database(tmp_path / "carlegid.db")
    try:
        library = SkillLibrary(database, SameVector(), "fake", tmp_path / "skills")

        async def scenario():
            first = await library.save("report", "weekly report", "print(1)", "alice")
            second = await library.save("report", "weekly report", "1. Open the file", "alice",
                                        language=PROCEDURE_LANGUAGE)
            return first, second

        first, second = asyncio.run(scenario())
        assert second["id"] == first["id"]                          # deduplicated
        assert second["language"] == PROCEDURE_LANGUAGE
        assert second["file_path"].endswith(".md") and Path(second["file_path"]).read_text().endswith("1. Open the file\n")
        assert not Path(first["file_path"]).exists()                # the stale .py file is not left behind
    finally:
        database.close()
