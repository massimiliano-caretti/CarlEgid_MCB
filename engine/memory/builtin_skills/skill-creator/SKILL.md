---
name: skill-creator
description: "Guides the creation of a new Agent Skill (a SKILL.md folder in the open standard read by CarlEgid, Claude Code, claude.ai, Codex and Copilot): interviews the user, drafts SKILL.md with optional references and scripts, validates it, proposes test prompts and tunes the description so the skill triggers. Use when the user asks to create, write, package or improve a skill or a SKILL.md."
when_to_use: "The user wants to make a new skill, turn a procedure into a reusable skill, write a SKILL.md, or fix a skill that does not trigger."
license: "Apache-2.0"
user-invocable: false
---

# Creating an Agent Skill

A skill is a folder named like the skill, holding `SKILL.md` (YAML frontmatter, then Markdown instructions) and, when
useful, `references/`, `scripts/` and `assets/`. The rules of the standard and a checklist: `references/standard.md`.

## 1. Interview (short, one round if possible)
Ask only what is missing:
- What should the skill do, and what does a good result look like (format, files, where it is saved)?
- When should it trigger: the words a user would type, and what it must NOT be used for.
- Does it need fixed code (put it in `scripts/`) or long reference material (put it in `references/`)?

## 2. Draft
- `name`: lowercase letters, digits and single hyphens, at most 64 characters, equal to the folder name; never the
  words "anthropic" or "claude".
- `description`: at most 1024 characters, third person, says WHAT the skill does AND WHEN to use it (the model reads
  only this to decide), no XML tags.
- Body: imperative steps, one example, under about 500 lines. Move details to `references/<topic>.md` linked directly
  from SKILL.md (one level deep); put runnable code in `scripts/` and tell the model to run it, not to read it. Paths
  relative to the skill folder, with forward slashes.
- Template for the body: "When to use this skill", "Instructions" (numbered), "Examples", "Resources".

## 3. Validate
Check the draft against the checklist of `references/standard.md`. With the files on disk, run
`python scripts/validate.py <skill folder>` from this skill's folder (it uses CarlEgid's own validator; exit code 1 =
errors to fix). Fix every error; explain the warnings you keep.

## 4. Test prompts
Propose 2-3 realistic requests that SHOULD trigger the skill and 1 that should NOT. If a should-trigger request
would not match the description, rewrite the description with the user's own words (keep it under 1024 characters).
The owner can also test them in Skills > the skill > "Would a request select it?".

## 5. Save (only after the user agrees)
- Default place: `~/.agents/skills/<name>/` (every agent tool reads it); `~/.claude/skills/<name>/` for Claude Code
  only; `<project>/.agents/skills/<name>/` for one project.
- Write the files with your normal file tools (the user confirms each write). Never overwrite an existing skill
  folder: if the name is taken, propose another name.
- Or show the files and tell the user to paste them in Skills > New skill (it validates live and creates the folder).
- A finished skill can be exported from the Skills page as a `.zip` / `.skill` archive and used unchanged elsewhere.
