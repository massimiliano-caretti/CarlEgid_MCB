"""
RG-13: the built-in skills (engine/memory/builtin_skills/) and the builder's guide carlegid-builder.

  - discovery: the engine's library (library_of) reads them last (a project / home skill of the same name wins); a
    library built without `builtin` (the tests' and the tools' own) has none, as before;
  - relevance: a built-in skill needs BUILTIN_MARGIN more similarity than a folder skill, or its name in the request,
    so an ordinary turn's prompt does not grow;
  - the machine's part: the LIVE_MARK line becomes the engine's address and the installed chat models with their
    context lengths, from the live registry; never a path; the body as on disk when the registry fails;
  - the prompt: one line "built into CarlEgid", the body inlined (models included) within the inline limit.
"""

from __future__ import annotations

import asyncio
import math
from pathlib import Path
from types import SimpleNamespace

from engine.llm.catalogue.model_registry import ModelInfo
from engine.memory import agent_skills, builtin_skills
from engine.memory.agent_skills import AgentSkillLibrary

NAME = "carlegid-builder"
MODELS = [
    ModelInfo(name="qwen3:8b", capabilities=["completion", "tools", "thinking"], context_length=40960),
    ModelInfo(name="gemma3:4b", capabilities=["completion", "vision"], context_length=131072),
    ModelInfo(name="bge-m3:latest", capabilities=["embedding"], context_length=8192),
    ModelInfo(name="local-coder:local", source="importable", gguf_path="/somewhere/private/model.gguf"),
    ModelInfo(name="tiny:local", source="llamacpp", gguf_path="/somewhere/private/tiny.gguf"),
]


def settings(tls=False, port=8780):
    return SimpleNamespace(agent=SimpleNamespace(portable_skills=True), memory=SimpleNamespace(embedding_model="e"),
                           server=SimpleNamespace(engine_host="127.0.0.1", engine_port=port, tls_enabled=tls))


def services_with(tmp_path, embed, models=MODELS, failing=False):
    async def list_models(check=False):
        if failing:
            raise RuntimeError("Ollama is not running")
        return list(models)

    services = SimpleNamespace(settings=settings(), ollama=SimpleNamespace(embed=embed),
                               models=SimpleNamespace(list_models=list_models))
    services.agent_skill_library = AgentSkillLibrary(home=lambda: tmp_path / "home", plugins=lambda: [],
                                                     builtin=builtin_skills.folders)
    return services


def angled(similarity: float) -> list[float]:
    return [similarity, math.sqrt(1 - similarity * similarity)]


OTHER_BUILTIN = "skill-creator"          # the other built-in skill (SKC-1): orthogonal to every query here


def embed_for(queries: dict[str, float]):
    """The skill's own text points along x; a query points at the given cosine from it (0 for any other query); the
    other built-in skills along a third axis, so they never match these queries."""
    async def embed(model, texts):
        vectors = []
        for text in texts:
            if NAME in text:
                vectors.append([1.0, 0.0, 0.0])
            elif OTHER_BUILTIN in text:
                vectors.append([0.0, 0.0, 1.0])
            else:
                score = next((value for key, value in queries.items() if key in text), 0.0)
                vectors.append([*angled(score), 0.0])
        return vectors
    return embed


# --------------------------------------------------------------------------- #
# Discovery
# --------------------------------------------------------------------------- #

def test_the_engine_library_has_the_builder_skill_last(tmp_path):
    services = SimpleNamespace(settings=settings())
    skills = agent_skills.library_of(services).discover(None)[0]
    builder = next(skill for skill in skills if skill.name == NAME)
    assert builder.source == agent_skills.SOURCE_BUILTIN and builder.model_invocable
    assert not builder.user_invocable              # not in the "/" menu (typing /carlegid-builder still loads it)
    assert {"reference/api.md", "reference/mcp.md", "examples/chat.py", "examples/chat.mjs"} <= set(builder.files)
    assert builtin_skills.LIVE_MARK in builder.body
    assert len(builder.body) < agent_skills.MAX_BODY_CHARS
    # a skill of the same name in the home wins over the built-in one
    own = tmp_path / "home" / ".agents" / "skills" / NAME
    own.mkdir(parents=True)
    (own / "SKILL.md").write_text(f"---\nname: {NAME}\ndescription: my own guide\n---\nMine.", encoding="utf-8")
    library = AgentSkillLibrary(home=lambda: tmp_path / "home", plugins=lambda: [], builtin=builtin_skills.folders)
    assert library.get(NAME).source == agent_skills.SOURCE_HOME
    # a library built without `builtin` (tests, tools) is the one of before
    assert AgentSkillLibrary(home=lambda: tmp_path / "nowhere", plugins=lambda: []).discover(None) == ([], [])


# --------------------------------------------------------------------------- #
# Relevance: only when the request is clearly about it
# --------------------------------------------------------------------------- #

def test_a_builtin_skill_needs_more_similarity(tmp_path):
    services = services_with(tmp_path, embed_for({"weak": 0.58, "strong": 0.8}))
    assert asyncio.run(agent_skills.search(services, "weak match", None)) == []       # above 0.55, below 0.62
    hits = asyncio.run(agent_skills.search(services, "strong match", None))
    assert [hit["name"] for hit in hits] == [NAME] and hits[0]["source"] == agent_skills.SOURCE_BUILTIN
    assert asyncio.run(agent_skills.search(services, "what is the weather in Rome", None)) == []
    # named in the request: offered without any similarity
    named = asyncio.run(agent_skills.search(services, "follow carlegid-builder to call the API", None))
    assert [hit["name"] for hit in named] == [NAME]
    # a network user never gets it
    assert asyncio.run(agent_skills.search(services, "strong match", None, restricted=True)) == []
    found = [{"name": "learned", "score": 0.6, "language": "python", "description": "d", "file_path": "f", "code": "x"}]
    assert asyncio.run(agent_skills.with_agent_skills(services, found, "weak match", None)) is found


# --------------------------------------------------------------------------- #
# The machine's part, filled from the live registry
# --------------------------------------------------------------------------- #

def test_the_live_line_lists_the_chat_models_without_paths():
    body = f"# Guide\n\n{builtin_skills.LIVE_MARK} fallback text\n\n## Next"
    filled = builtin_skills.fill(body, MODELS, settings(tls=True, port=9100))
    assert builtin_skills.LIVE_MARK not in filled and "fallback text" not in filled
    assert "https://127.0.0.1:9100/v1" in filled
    assert "- `gemma3:4b`: 131072 tokens; vision" in filled
    assert "- `qwen3:8b`: 40960 tokens; tools, thinking" in filled
    assert "- `tiny:local`: context not reported" in filled                   # a local GGUF served by llama-server
    assert "bge-m3" not in filled and "local-coder" not in filled             # embedding-only, not installed
    assert "/somewhere" not in filled and filled.endswith("## Next")
    assert filled.index("gemma3") < filled.index("qwen3")                      # by name
    many = [ModelInfo(name=f"m{i:02d}:1b", context_length=4096) for i in range(builtin_skills.MAX_MODELS + 3)]
    assert "and 3 more: GET /v1/models" in builtin_skills.fill(body, many, settings())
    assert "none installed yet" in builtin_skills.fill(body, [], settings())
    assert builtin_skills.fill("no mark here", MODELS, settings()) == "no mark here"


def test_search_fills_the_body_and_the_prompt_inlines_it(tmp_path):
    from engine.memory.skill_library import MAX_CODE_IN_PROMPT, skills_prompt_section

    services = services_with(tmp_path, embed_for({"strong": 0.9}))
    hit = asyncio.run(agent_skills.search(services, "strong match", None))[0]
    assert "- `qwen3:8b`: 40960 tokens" in hit["code"] and builtin_skills.LIVE_MARK not in hit["code"]
    section = skills_prompt_section([hit])
    assert f"- {NAME}: " in section and "(skill built into CarlEgid; instructions: " in section
    assert "### Best match: carlegid-builder" in section and "qwen3:8b" in section
    assert "read the SKILL.md file for the rest" not in section          # the whole guide fits, models included
    many = [ModelInfo(name=f"family-model-{i:02d}:14b-instruct", capabilities=["completion", "tools", "thinking"],
                      context_length=131072) for i in range(30)]
    crowded = services_with(tmp_path, embed_for({"strong": 0.9}), models=many)
    body = asyncio.run(agent_skills.search(crowded, "strong match", None))[0]["code"]
    assert len(body) <= 2 * MAX_CODE_IN_PROMPT, "the guide with the most models listed must fit the inline limit"
    # the registry fails: the body as it is on disk (it says how to list the models)
    failing = services_with(tmp_path, embed_for({"strong": 0.9}), failing=True)
    plain = asyncio.run(agent_skills.search(failing, "strong match", None))[0]["code"]
    assert builtin_skills.LIVE_MARK in plain and "GET /v1/models" in plain


def test_the_skill_folder_holds_only_generated_files():
    folder = Path(builtin_skills.FOLDER) / NAME
    files = sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*")
                   if path.is_file() and "__pycache__" not in path.parts)
    assert files == ["SKILL.md", "examples/chat.mjs", "examples/chat.py", "reference/api.md", "reference/mcp.md"]


def test_a_package_never_carries_a_builtin_skill(tmp_path):
    from engine.integrations.packages.handlers import SkillFolderHandler

    services = services_with(tmp_path, embed_for({}))
    assert services.agent_skill_library.get(NAME) is not None
    assert [item["name"] for item in SkillFolderHandler().list(services, None)] == []


def test_the_skill_creator_is_built_in_and_offered_only_when_clearly_asked(tmp_path):
    """SKC-1: the chat's Skill Creator is a standard SKILL.md folder, read only, out of the "/" menu (typing its name
    still loads it), offered with the built-in margin: an ordinary request never carries it."""
    from engine.memory.skill_editor import portable

    services = SimpleNamespace(settings=settings())
    creator = next(s for s in agent_skills.library_of(services).discover(None)[0] if s.name == OTHER_BUILTIN)
    assert creator.source == agent_skills.SOURCE_BUILTIN and creator.model_invocable and not creator.user_invocable
    assert {"references/standard.md", "scripts/validate.py"} <= set(creator.files)
    assert portable.read_folder(Path(creator.folder)).report(strict=True).ok

    async def embed(model, texts):                 # the creator's text along x; a request at the given cosine
        return [[1.0, 0.0, 0.0] if OTHER_BUILTIN in text else [0.0, 0.0, 1.0] if NAME in text else
                [*angled(0.8 if "make me a skill" in text else 0.6 if "weak" in text else 0.0), 0.0] for text in texts]

    library = AgentSkillLibrary(home=lambda: tmp_path / "home", plugins=lambda: [], builtin=builtin_skills.folders)
    services = SimpleNamespace(settings=settings(), ollama=SimpleNamespace(embed=embed), agent_skill_library=library)
    found = asyncio.run(agent_skills.search(services, "make me a skill for invoices", None))
    assert OTHER_BUILTIN in [hit["name"] for hit in found]
    assert asyncio.run(agent_skills.search(services, "weak match", None)) == []          # 0.6 < 0.55 + margin
    assert asyncio.run(agent_skills.search(services, "what is the weather in Rome", None)) == []
