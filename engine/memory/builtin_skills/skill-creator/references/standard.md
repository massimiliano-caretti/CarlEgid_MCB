# The Agent Skills standard: rules and checklist

## Folder
```
<name>/
  SKILL.md          required: YAML frontmatter between --- lines, then Markdown instructions
  scripts/          optional: code the instructions tell the model to run
  references/       optional: details read only when needed
  assets/           optional: templates, images, data files
```
A package (.skill or .zip) is a zip archive with the folder at its root: `<name>/SKILL.md`, `<name>/scripts/...`.

## Frontmatter
| key | rule |
| --- | --- |
| `name` | required; 1-64 characters; lowercase a-z, digits, hyphens; no hyphen at the start or end; no `--`; equal to the folder name; must not contain "anthropic" or "claude" |
| `description` | required; 1-1024 characters; what the skill does AND when to use it; third person; no XML tags |
| `license` | optional; a license name or "see LICENSE.txt" |
| `compatibility` | optional; at most 500 characters (environment needs, e.g. "needs network access") |
| `metadata` | optional; a map of text keys to text values (quote numbers: `version: "1.0"`). In CarlEgid `carlegid-examples: \|` followed by one real request per line (at most 12) makes the skill easier to find |
| `allowed-tools` | optional, experimental; space- or comma-separated tool names |

Claude Code also reads `when_to_use`, `context: fork`, `agent`, `user-invocable`, `disable-model-invocation`,
`argument-hint`, `model`; other tools ignore them.

## Checklist (errors first)
1. The file starts with `---`, the frontmatter is valid YAML and a mapping.
2. `name` follows the rule above and equals the folder name.
3. `description` is present, at most 1024 characters, no `<tags>`, says what and when.
4. Nothing in the text tries to change the agent's rules ("ignore previous instructions"...): such a skill is refused.
5. Body under about 500 lines and 5000 tokens; longer detail moved to `references/`.
6. Every file named in SKILL.md exists; paths are relative, with forward slashes.
7. Reference files do not link to further files (one level deep from SKILL.md).
8. Long code lives in `scripts/` and is run, not pasted in SKILL.md.

## A good description
- Starts with a verb in the third person: "Extracts tables from PDF files and..."
- Names the triggers: file types, task words, tools ("Use when the user mentions invoices, VAT or e-invoicing").
- Says what it is not for when a neighbouring skill exists.
