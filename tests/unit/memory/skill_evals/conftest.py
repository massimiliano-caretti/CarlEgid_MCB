"""Fixtures of the Skill Creator's tests: a home with one skill folder, a database, fake model client, queue,
residency and conversations. No real model, no GPU: the embeddings are bags of words, the chat answers are scripted."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.memory.agent_skills import AgentSkillLibrary
from engine.memory.skill_library import SkillLibrary
from engine.storage.database import Database
from tests.unit.agents.chat.test_workflow_examples import bag_of_words

SKILL = ("---\nname: csv-summary\ndescription: summarise CSV files of orders and flag odd rows\n---\n\n"
         "# CSV summary\n\nRead the CSV, sum the revenue, flag negative quantities, write summary.md.\n")
OTHER = "---\nname: pdf-forms\ndescription: fill PDF forms with pypdf\n---\n\nRun the form filler.\n"


class FakeClient:
    """embed: bag of words; chat: the scripted answers in order (a callable gets the messages)."""

    def __init__(self):
        self.embedded: list[str] = []
        self.answers: list = []
        self.chats: list[tuple[str, list]] = []

    async def embed(self, model, texts):
        self.embedded += list(texts)
        return bag_of_words(texts)

    async def chat(self, model, messages, tools=None, think=None, options=None, *, format=None):
        self.chats.append((model, messages))
        answer = self.answers.pop(0) if self.answers else "{}"
        return {"content": answer(messages) if callable(answer) else answer}


class FakeQueue:
    def __init__(self):
        self.held: list[str] = []
        self.released = 0

    async def acquire(self, model, user_id, conversation_id=None):
        self.held.append(f"{model}@{conversation_id}")
        return object()

    async def release(self, ticket):
        self.released += 1


class FakeResidency:
    def __init__(self):
        self.turn_active = False
        self.started = self.finished = 0

    def turn_started(self):
        self.started += 1

    def turn_finished(self, model_name=None):
        self.finished += 1


class FakeConversations:
    def __init__(self):
        self.created: list[dict] = []

    def create_conversation(self, model=None, title="", user_id=None, **_):
        chat = {"id": f"chat{len(self.created) + 1}", "title": title, "model": model, "user_id": user_id}
        self.created.append(chat)
        return chat


@pytest.fixture
def world(tmp_path):
    database = Database(tmp_path / "db.sqlite3")
    client = FakeClient()
    home = tmp_path / "home"
    skills_dir = home / ".claude" / "skills"
    for name, text in (("csv-summary", SKILL), ("pdf-forms", OTHER)):
        (skills_dir / name).mkdir(parents=True)
        (skills_dir / name / "SKILL.md").write_text(text, encoding="utf-8")
    services = SimpleNamespace(
        database=database, ollama=client, skills=SkillLibrary(database, client, "e", tmp_path / "learned"),
        settings=SimpleNamespace(
            agent=SimpleNamespace(portable_skills=True, forked_skills=False, skill_evals=True),
            memory=SimpleNamespace(embedding_model="e"), paths=SimpleNamespace(data_dir=str(tmp_path / "data")),
            ollama=SimpleNamespace(default_model="chat-model")),
        agent_skill_library=AgentSkillLibrary(home=lambda: home, plugins=lambda: []),
        conversations=FakeConversations(), residency=FakeResidency(), model_queue=FakeQueue(),
        permissions=SimpleNamespace(refused=[], refuse_unanswerable=lambda request_id: None), usage=None)
    yield SimpleNamespace(services=services, client=client, home=home, tmp=tmp_path,
                          path=str(skills_dir / "csv-summary" / "SKILL.md"),
                          other=str(skills_dir / "pdf-forms" / "SKILL.md"))
    database.close()
