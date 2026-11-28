"""
Tools of the "teacher" domain agent (engine/domains/humanities/teacher/agent.py; the computations are in engine/domains/humanities/teacher).

They exist only in the agent's runs, except teach_due (how many flashcards / course reviews are due today), a
keyword-only main-loop read. Every number, date, grade, interval and score they return is computed by code.

Each tool's description, action catalogue, schema and annotations: tool_schemas.py.

Writes: only the teacher's own store (<data_dir>/teaching/<user>, engine/domains/humanities/teacher/store.py) and NEW files in the
chat's outputs folder (never an existing file, never a deletion), so the tools are "auto" like `remember`; forgetting
a learner asks first and moves the data to the trash. The owner and, with teacher.network_users, the users connected
from the network: each user has only their own store (<data_dir>/teaching/<their id>), and the central access guard
(engine/tools/framework/access_guard.py) keeps a network user's `path` arguments inside the folders of their own chats.
"""

from __future__ import annotations

# Split by responsibility into: common, cards, course, due, learner, memory, plan, quiz, reading, sources. Every
# name of the old module stays importable from here: its imports, then its definitions (re-exports).
# Each name is imported from its own module only when it is first read (engine/domains/framework/lazy_exports.py,
# I217 M2 g): loading one tool class loads that tool's module, not every tool of the agent.
from engine.domains.framework.lazy_exports import lazy_exports

__getattr__, __dir__ = lazy_exports(__name__, {
    "datetime": ("date", "datetime"),
    "pathlib": ("Path",),
    "engine.domains.framework": ("dependencies", "online"),
    "engine.coding.workspace.paths": ("resolve_code_path",),
    "engine.domains.humanities.teacher": (
        "anki", "courses", "mnemonics", "pages", "planning", "quizzes", "reading", "sources", "srs",
        "tool_schemas as schemas",
    ),
    "engine.domains.humanities.teacher.store": ("TeachingStore", "slug"),
    "engine.tools.framework.base": ("PATH_SCOPE_READ", "ToolContext", "ToolResult"),
    "engine.domains.framework.domain_tool": ("DomainTool", "finish", "to_json"),
    "engine.tools.files.files": ("is_sensitive_path",),
    "engine.tools.media.subtitles": ("unique_output",),
    "engine.formats.common.budget": ("check_size",),
    "engine.domains.humanities.teacher.tools.common": (
        "_TeachTool", "_agent", "_language", "_read_text", "_store", "_write_output", "network_access",
        "teacher_settings",
    ),
    "engine.domains.humanities.teacher.tools.cards": ("TeachCardsTool",),
    "engine.domains.humanities.teacher.tools.course": ("TeachCourseTool",),
    "engine.domains.humanities.teacher.tools.due": ("TeachDueTool",),
    "engine.domains.humanities.teacher.tools.learner": ("TeachLearnerTool",),
    "engine.domains.humanities.teacher.tools.memory": ("TeachMemoryTool",),
    "engine.domains.humanities.teacher.tools.plan": ("TeachPlanTool",),
    "engine.domains.humanities.teacher.tools.quiz": ("TeachQuizTool",),
    "engine.domains.humanities.teacher.tools.reading": ("TeachReadingTool",),
    "engine.domains.humanities.teacher.tools.sources": ("TeachSourcesTool",),
}, modules=("csv", "io", "re"))
