"""
Library of learned skills (procedural memory).

When a task is completed with a script that works, the script is saved as a
"skill": name, description of what it does, code. Faced with a similar task
CarlEgid finds the skill again (semantic search) and reuses or adapts it,
instead of rewriting everything from scratch.

Every skill is also a file in data/skills/<name>.py, readable and directly
executable.
"""

from __future__ import annotations

import json
import logging
import math
import re
from pathlib import Path
from typing import Any

from engine.core.ids import new_id, utc_now_iso
from engine.llm.backends import embedding_prompts
from engine.llm.backends.ollama_client import OllamaClient
from engine.memory.vector_cache import EmbeddingMatrixCache
from engine.storage.database import Database

logger = logging.getLogger(__name__)

DUPLICATE_SIMILARITY = 0.9
MAX_CODE_IN_PROMPT = 1500
# Skills distilled from a conversation ("turn this chat into an automation"): a written procedure, not a script
PROCEDURE_LANGUAGE = "procedure"
# Portable SKILL.md folders found on disk (engine/memory/agent_skills.py): listed with the learned skills, never stored
AGENT_SKILL_LANGUAGE = "agent_skill"


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


def skill_slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:50] or "skill"


def embedding_text(name: str, description: str, trigger: str = "") -> str:
    """The text a skill is matched by: "name. description", then its trigger when it has one (the skills editor's
    "when to use"; without one the text, and so the vector, is the one of before)."""
    text = f"{name}. {description}"
    return f"{text}\n{trigger}" if trigger else text


def _skill_file_text(description: str, code: str, language: str) -> tuple[str, str]:
    """(file suffix, content): scripts are .py files, procedures Markdown files."""
    if language == PROCEDURE_LANGUAGE:
        return ".md", f"<!-- {description} -->\n\n{code}\n"
    return ".py", f'"""\n{description}\n"""\n\n{code}\n'


def _row_to_dict(row, score: float | None = None) -> dict[str, Any]:
    data = {key: row[key] for key in ("id", "user_id", "name", "description", "language", "code", "file_path",
                                      "use_count", "created_at", "updated_at")}
    try:
        data["trigger"] = row["when_to_use"]          # the skills editor's trigger (main migration step 23)
    except (IndexError, KeyError):                    # a row read without the column
        data["trigger"] = ""
    if score is not None:
        data["score"] = round(score, 3)
    return data


class SkillLibrary:
    def __init__(self, database: Database, client: OllamaClient, embedding_model: str, skills_dir: Path):
        self._db = database
        self._client = client
        self._embedding_model = embedding_model
        self._dir = skills_dir
        self._dir.mkdir(parents=True, exist_ok=True)
        self._vectors = EmbeddingMatrixCache(database, "skills")

    def invalidate_cache(self) -> None:
        """After writes made outside this class (e.g. the embedding migration): the vectors are read again."""
        self._vectors.invalidate()

    async def _embed(self, text: str) -> list[float] | None:
        try:
            vectors = await self._client.embed(self._embedding_model, [text])
            return vectors[0] if vectors else None
        except Exception as exc:
            logger.warning("Skill embedding not available: %s", exc)
            return None

    # ------------------------------------------------------------------ #
    # Saving
    # ------------------------------------------------------------------ #

    async def save(self, name: str, description: str, code: str, user_id: str | None, language: str = "python",
                   deduplicate: bool = True) -> dict[str, Any]:
        """
        Saves a skill (or updates it, if an almost identical skill already exists).
        deduplicate=False always creates a new skill (an automation owns its skill: editing it must not change another).
        """
        description, code = description.strip(), code.strip()
        embedding = await self._embed(embedding_text(name, description))
        existing = await self._find_duplicate(embedding, user_id) if embedding and deduplicate else None
        if existing and existing.get("trigger"):     # its trigger, written in the skills editor, stays in its vector
            embedding = await self._embed(embedding_text(existing["name"], description, existing["trigger"])) or embedding
        slug = existing["name"] if existing else self._unique_slug(skill_slug(name))
        suffix, content = _skill_file_text(description, code, language)
        file_path = self._dir / f"{slug}{suffix}"
        file_path.write_text(content, encoding="utf-8")
        now = utc_now_iso()
        with self._db.transaction() as conn:
            if existing:
                conn.execute("UPDATE skills SET description = ?, language = ?, code = ?, file_path = ?, embedding = ?, "
                             "updated_at = ? WHERE id = ?",
                             (description, language, code, str(file_path), json.dumps(embedding) if embedding else None,
                              now, existing["id"]))
                skill_id = existing["id"]
            else:
                skill_id = new_id()
                conn.execute(
                    """INSERT INTO skills (id, user_id, name, description, language, code, file_path, embedding,
                                           use_count, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)""",
                    (skill_id, user_id, slug, description, language, code, str(file_path),
                     json.dumps(embedding) if embedding else None, now, now),
                )
        if existing and existing.get("file_path") and Path(existing["file_path"]) != file_path:
            Path(existing["file_path"]).unlink(missing_ok=True)      # language changed: the old file is stale
        self._vectors.invalidate(user_id)
        return self.get(skill_id)

    async def update(self, skill_id: str, user_id: str | None, description: str, code: str) -> dict[str, Any] | None:
        """Rewrites description and content of a skill of the user (name and file stay the same)."""
        skill = self.get(skill_id)
        if not skill or skill["user_id"] != user_id:
            return None
        description, code = description.strip(), code.strip()
        embedding = await self._embed(embedding_text(skill["name"], description, skill.get("trigger") or ""))
        Path(skill["file_path"]).write_text(_skill_file_text(description, code, skill["language"])[1], encoding="utf-8")
        with self._db.transaction() as conn:
            conn.execute("UPDATE skills SET description = ?, code = ?, embedding = COALESCE(?, embedding), updated_at = ? WHERE id = ?",
                         (description, code, json.dumps(embedding) if embedding else None, utc_now_iso(), skill_id))
        self._vectors.invalidate(user_id)
        return self.get(skill_id)

    async def edit(self, skill_id: str, user_id: str | None, *, name: str, description: str, trigger: str,
                   code: str) -> dict[str, Any] | None:
        """
        The skills editor's save (UNS-15): name, description, trigger and content of a skill of the user. A new name
        renames its file too (never over another file: ValueError); the vector is computed again only when what it
        is matched by changed. None when the skill is not the user's.
        """
        skill = self.get(skill_id)
        if not skill or skill["user_id"] != user_id:
            return None
        name, description, trigger, code = name.strip(), description.strip(), trigger.strip(), code.strip()
        if name != skill["name"] and self._db.query("SELECT 1 FROM skills WHERE name = ? AND id != ?", (name, skill_id)):
            raise ValueError("name already used")
        suffix, content = _skill_file_text(description, code, skill["language"])
        old_path = Path(skill["file_path"])
        file_path = self._dir / f"{name}{suffix}" if name != skill["name"] else old_path
        if file_path != old_path and file_path.exists():
            raise ValueError("a file with this name already exists")
        embedding = None
        if embedding_text(name, description, trigger) != embedding_text(skill["name"], skill["description"],
                                                                         skill.get("trigger") or ""):
            embedding = await self._embed(embedding_text(name, description, trigger))
        if file_path != old_path and old_path.is_file():
            old_path.rename(file_path)             # a rename moves the file (its earlier text stays in the versions)
        file_path.write_text(content, encoding="utf-8")
        with self._db.transaction() as conn:
            conn.execute("UPDATE skills SET name = ?, description = ?, when_to_use = ?, code = ?, file_path = ?, "
                         "embedding = COALESCE(?, embedding), updated_at = ? WHERE id = ?",
                         (name, description, trigger, code, str(file_path),
                          json.dumps(embedding) if embedding else None, utc_now_iso(), skill_id))
        self._vectors.invalidate(user_id)
        return self.get(skill_id)

    def _unique_slug(self, slug: str) -> str:
        candidate, counter = slug, 2
        while self._db.query("SELECT 1 FROM skills WHERE name = ?", (candidate,)):
            candidate = f"{slug}_{counter}"
            counter += 1
        return candidate

    def _scored(self, embedding: list[float], user_id: str | None) -> list[tuple[float, Any]]:
        """(similarity, row) of every skill of the user with a vector, in table order; rows are read only for
        the candidates when the cached matrix is usable (`min_similarity` filter applied by the callers)."""
        scores = self._vectors.scores(user_id, embedding)
        if scores is None:
            return [(_cosine(embedding, json.loads(row["embedding"])), row)
                    for row in self._db.query("SELECT * FROM skills WHERE embedding IS NOT NULL AND user_id IS ?", (user_id,))]
        return [(score, skill_id) for skill_id, score in scores]

    def _rows_by_id(self, ids: list[str]) -> dict[str, Any]:
        if not ids:
            return {}
        placeholders = ", ".join("?" for _ in ids)
        return {row["id"]: row for row in self._db.query(f"SELECT * FROM skills WHERE id IN ({placeholders})", tuple(ids))}

    async def _find_duplicate(self, embedding: list[float], user_id: str | None) -> dict[str, Any] | None:
        scores = self._vectors.scores(user_id, embedding)
        if scores is not None:
            best_id, best_score = None, 0.0
            for skill_id, score in scores:
                if score > best_score:
                    best_id, best_score = skill_id, score
            return self.get(best_id) if best_id is not None and best_score >= DUPLICATE_SIMILARITY else None
        best, best_score = None, 0.0
        for row in self._db.query("SELECT * FROM skills WHERE embedding IS NOT NULL AND user_id IS ?", (user_id,)):
            score = _cosine(embedding, json.loads(row["embedding"]))
            if score > best_score:
                best, best_score = row, score
        return _row_to_dict(best) if best is not None and best_score >= DUPLICATE_SIMILARITY else None

    # ------------------------------------------------------------------ #
    # Search and management
    # ------------------------------------------------------------------ #

    async def search(self, query: str, user_id: str | None, top_k: int = 3, min_similarity: float = 0.55,
                     count: bool = True) -> list[dict[str, Any]]:
        """The user's skills relevant to the query, best first; count=False (the skills editor's test) leaves the
        use counts as they are."""
        embedding = await self._embed(embedding_prompts.query_text(self._embedding_model, query))
        if not embedding:
            return []
        scored = sorted((s for s in self._scored(embedding, user_id) if s[0] >= min_similarity),
                        key=lambda s: s[0], reverse=True)[:top_k]
        if scored and isinstance(scored[0][1], str):            # fast path: ids, read the few rows needed
            rows = self._rows_by_id([skill_id for _, skill_id in scored])
            scored = [(score, rows[skill_id]) for score, skill_id in scored if skill_id in rows]
        if scored and count:
            with self._db.transaction() as conn:
                conn.executemany("UPDATE skills SET use_count = use_count + 1 WHERE id = ?", [(row["id"],) for _, row in scored])
        return [_row_to_dict(row, score) for score, row in scored]

    def get(self, skill_id: str) -> dict[str, Any] | None:
        rows = self._db.query("SELECT * FROM skills WHERE id = ?", (skill_id,))
        return _row_to_dict(rows[0]) if rows else None

    def list(self, user_id: str | None) -> list[dict[str, Any]]:
        rows = self._db.query("SELECT * FROM skills WHERE user_id IS ? ORDER BY use_count DESC, updated_at DESC", (user_id,))
        return [_row_to_dict(r) for r in rows]

    def delete(self, skill_id: str, user_id: str | None) -> bool:
        skill = self.get(skill_id)
        if not skill or skill["user_id"] != user_id:
            return False
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM skills WHERE id = ?", (skill_id,))
        self._vectors.invalidate(user_id)
        Path(skill["file_path"]).unlink(missing_ok=True)
        return True


# Progressive disclosure: the relevant skills are listed (name, description, file); the code of the single best match
# is inlined only when it is this similar to the request, the others are read on demand (read_file / search_skills)
INLINE_SKILL_SIMILARITY = 0.72
PROCEDURE_EXCERPT_CHARS = 200
SKILLS_HEADER = ("## Skills already developed and working [skill library] (reuse or adapt them instead of rewriting "
                 "from scratch; read a skill's file with read_file, or use search_skills, when you need one)")


def is_clear(skill: dict[str, Any], threshold: float = INLINE_SKILL_SIMILARITY) -> bool:
    """Its body goes in the prompt: at the bar, or, with example requests, when it clearly leads (skill_examples.clear)."""
    return bool(skill.get("clear")) if skill.get("examples") else skill["score"] >= threshold


def inline_skill(skills: list[dict[str, Any]], threshold: float = INLINE_SKILL_SIMILARITY) -> dict[str, Any] | None:
    """The single skill whose code goes in the prompt: the best match, only above `threshold` (None without a score)."""
    # a skill folder that runs as a sub-agent (agent_skills.py "fork") is never inlined: run_skill runs it
    scored = [s for s in skills if isinstance(s.get("score"), (int, float)) and not s.get("fork")]
    if not scored:
        return None
    best = max(scored, key=lambda s: s["score"])
    return best if is_clear(best, threshold) else None


def skill_line(skill: dict[str, Any]) -> str:
    """One line of the skills section: name, description, file (procedures: a short excerpt of the text)."""
    if skill.get("language") == AGENT_SKILL_LANGUAGE:          # a SKILL.md folder (engine/memory/agent_skills.py)
        from engine.memory.agent_skills import agent_skill_line
        return agent_skill_line(skill)
    if skill.get("language") == PROCEDURE_LANGUAGE:
        text = " ".join(str(skill.get("code") or "").split())
        excerpt = text if len(text) <= PROCEDURE_EXCERPT_CHARS else text[:PROCEDURE_EXCERPT_CHARS].rstrip() + "..."
        return f"- {skill['name']}: {skill['description']} (procedure, file: {skill['file_path']}) {excerpt}".rstrip()
    return f"- {skill['name']}: {skill['description']} (file: {skill['file_path']})"


def skill_code_block(skill: dict[str, Any]) -> str:
    """Body of the inlined best match (procedures as text, scripts in a code block)."""
    if skill.get("language") == AGENT_SKILL_LANGUAGE:          # labelled as project data that cannot change any rule
        from engine.memory.agent_skills import agent_skill_block
        body = str(skill.get("code") or "")
        limit = 2 * MAX_CODE_IN_PROMPT
        return agent_skill_block({**skill, "code": body if len(body) <= limit
                                  else body[:limit].rstrip() + "\n[... read the SKILL.md file for the rest]"})
    code = skill["code"] if len(skill["code"]) <= MAX_CODE_IN_PROMPT else skill["code"][:MAX_CODE_IN_PROMPT] + "\n# ... (see file)"
    if skill.get("language") == PROCEDURE_LANGUAGE:
        return f"### Best match: {skill['name']} (procedure)\n{code}"
    return f"### Best match: {skill['name']}\n```python\n{code}\n```"


def skills_prompt_section(skills: list[dict[str, Any]], inline: dict[str, Any] | None | bool = True) -> str:
    """
    Relevant skills to show to the agent in the note of the turn.
    inline: True picks the best match above INLINE_SKILL_SIMILARITY; a skill dict inlines that one; None/False none.
    """
    if not skills:
        return ""
    chosen = inline_skill(skills) if inline is True else (inline or None)
    lines = "\n".join(skill_line(skill) for skill in skills)
    section = f"{SKILLS_HEADER}\n{lines}"
    return f"{section}\n\n{skill_code_block(chosen)}" if chosen else section
