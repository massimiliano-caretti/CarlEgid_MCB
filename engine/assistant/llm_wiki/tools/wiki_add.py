"""The wiki_add tool: a source kept as read, a page written or revised, an answer filed back."""

from __future__ import annotations

from engine.assistant.llm_wiki.store import Wiki, WikiError
from engine.assistant.llm_wiki.tools import schemas as s
from engine.assistant.llm_wiki.tools.common import GROUP, off_loop, refused, wiki_of, writer_of
from engine.tools.framework.base import Tool, ToolContext, ToolResult


def _add(wiki: Wiki, arguments: dict, model: str, by: str) -> str:
    kind = str(arguments.get("kind") or "note")
    title, text = str(arguments.get("title") or ""), str(arguments.get("text") or "")
    if kind == "source":
        done = wiki.add_source(title, text, str(arguments.get("origin") or "document"), str(arguments.get("url") or ""),
                               by)
        if done["status"] == "unchanged":
            return f"Source `{done['id']}` already holds this text (version {done['version']}): nothing added."
        replaced = f", a new version of `{done['replaces']}`" if done.get("replaces") else ""
        return (f"Source `{done['id']}` kept (version {done['version']}{replaced}). Cite it as sources "
                f"[\"{done['id']}\"] in the pages written from it.")
    sources, pages = list(arguments.get("sources") or []), list(arguments.get("pages") or [])
    if kind == "answer":
        done = wiki.file_answer(title, text, pages, sources, model, by)
    else:
        expected = arguments.get("expected_revision")
        done = wiki.write_page(title, text, kind, sources, pages, model, by,
                               int(expected) if expected is not None else None, str(arguments.get("summary") or ""))
    line = f"Page `{done['slug']}` {done['status']} (revision {done['revision']}, written by {model})."
    if done["missing_links"]:
        line += " Links to pages not written yet: " + ", ".join(done["missing_links"]) + "."
    return line


class WikiAddTool(Tool):
    name = "wiki_add"
    group = GROUP
    read_only = False
    keyword_only = True
    description = ("Adds to the LLM Wiki. kind 'source': keeps a text as it was read (never edited; a changed text "
                   "becomes a new version). Other kinds: writes or revises a page in markdown from the sources and "
                   "pages it names (required: the page records them with the model and author, so a wrong claim "
                   "can be traced), linking subjects as [[Title]]; 'answer' files an answer under its question. A "
                   "revision keeps the earlier one. Pass expected_revision when rewriting. Local, never deletes.")
    input_schema = s.ADD_SCHEMA
    annotations = s.ADDING

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        wiki, why = wiki_of(context)
        if wiki is None:
            return refused(why)
        model, by = writer_of(context, arguments)
        try:
            return ToolResult(await off_loop(_add, wiki, arguments, model, by))
        except WikiError as error:
            return refused(str(error))
        except FileExistsError:
            return refused("another writer added this source version at the same moment: add it again")
