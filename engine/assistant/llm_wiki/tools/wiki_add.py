"""The wiki_add tool: a source kept as read, a page written or revised, an answer filed back, a page rebuilt from
its sources (kind "rebuild": the one wiki call that asks a model, the turn's or the one named, rebuild.py)."""

from __future__ import annotations

import logging

from engine.assistant.llm_wiki import rebuild
from engine.assistant.llm_wiki.store import Wiki, WikiError
from engine.assistant.llm_wiki.tools import schemas as s
from engine.assistant.llm_wiki.tools.common import GROUP, off_loop, refused, wiki_of, writer_of
from engine.tools.framework.base import Tool, ToolContext, ToolResult

logger = logging.getLogger(__name__)

def _add(wiki: Wiki, arguments: dict, model: str, by: str) -> str:
    kind = str(arguments.get("kind") or "note")
    title, text = str(arguments.get("title") or ""), str(arguments.get("text") or "")
    if not text.strip():
        raise WikiError("text is needed: the source as read, the page's body or the answer")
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


def _rebuild_model(context: ToolContext, arguments: dict) -> str:
    """The model that rewrites: the one named, else the turn's, else the chat's default (mcp-serve has no turn)."""
    settings = getattr(context.services, "settings", None)
    default = str(getattr(getattr(settings, "ollama", None), "default_model", "") or "")
    return str(arguments.get("model") or context.model_name or default).strip()


async def _rebuild(wiki: Wiki, context: ToolContext, arguments: dict, by: str) -> str:
    model = _rebuild_model(context, arguments)
    if not model:
        raise WikiError("no model to rebuild with: name one in 'model'")
    client = getattr(context.services, "ollama", None)
    if client is None:
        raise WikiError("no model server here: the rebuild needs a local model")

    async def write(prompt: list[dict]) -> str:
        try:
            reply = await client.chat(model, prompt, think=False)
        except Exception as exc:                          # noqa: BLE001 - told to the caller, the page unchanged
            logger.warning("Wiki rebuild: %s did not answer: %s", model, exc)
            raise WikiError(f"the model {model} did not answer ({type(exc).__name__}): the page is unchanged") from exc
        return str((reply or {}).get("content") or "")

    done = await rebuild.rebuild(wiki, str(arguments.get("title") or ""), write, model, by,
                                 bool(arguments.get("latest")))
    line = (f"Page `{done['slug']}` rebuilt from its sources {', '.join(done['sources'])} (revision "
            f"{done['revision']}, written by {model}; the earlier revision is kept in its history).")
    if done["left_out"]:
        line += " Not used: " + "; ".join(f"{item['source']} ({item['why']})" for item in done["left_out"]) + "."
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
                   "can be traced), linking subjects as [[Title]]; 'answer' files an answer under its question; "
                   "'rebuild' has a local model rewrite a drifted, altered or stale page from its sources only. A "
                   "revision keeps the earlier one. Pass expected_revision when rewriting. Local, never deletes.")
    input_schema = s.ADD_SCHEMA
    annotations = s.ADDING

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        wiki, why = wiki_of(context)
        if wiki is None:
            return refused(why)
        model, by = writer_of(context, arguments)
        try:
            if arguments.get("kind") == "rebuild":
                return ToolResult(await _rebuild(wiki, context, arguments, by))
            return ToolResult(await off_loop(_add, wiki, arguments, model, by))
        except WikiError as error:
            return refused(str(error))
        except FileExistsError:
            return refused("another writer added this source version at the same moment: add it again")
