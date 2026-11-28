"""
The skills editor (UNS-15): a skill's name, description, trigger and body edited from the Memory panel's skills tab,
with checks, the model's view of the draft, kept versions with restore, and a test of whether a request selects it.

Two kinds of skill, one editor:
  - a LEARNED skill (engine/memory/skill_library.py, CarlEgid's own store: the `skills` table and data/skills/): per
    user, a network user edits only his own; its trigger is `skills.when_to_use`;
  - a skill FOLDER (engine/memory/agent_skills.py: SKILL.md in the open project or the home folder): the owner's only,
    edited IN PLACE only after his confirmation, a minimal change of its frontmatter (`name`, `description`,
    `when_to_use`; the other keys, comments and layout as they were) and its body; refused when the file changed on
    disk since it was opened. A plugin's skill is read-only (its plugin owns the file).

Files:
  versions.py    skill_versions: every state a save or a restore replaced, newest first; restore puts one back
  skill_file.py  the raw SKILL.md: split, minimal render, its hash, an atomic write
  checks.py      the checks of a draft (the discovery's own parser for a file) and the model's view of it
  matching.py    "test": the turn's own skill search on a sample request (no chat model, use counts untouched)
  editor.py      load / save / restore of both kinds, the in-place confirmation and the stale-file check

What a skill folder says stays untrusted whatever is edited: its body reaches the prompt only through
agent_skills.agent_skill_block, labelled with SKILL_GUARD, and an edit that looks like an instruction injection is
refused by the same check the discovery uses. The trigger is matched (with the name and description) but never shown
to the model, so a skill without one is matched and prompted exactly as before.
"""
