"""The HATemplateTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.everyday.homeassistant.tools.common import HATool, MAX_OUTPUT


class HATemplateTool(HATool):
    name = "ha_template"
    read_only = True
    owner_tool = True
    description = ("Home Assistant: render a Jinja template on the server and return the text (counts, sums and "
                   "filters over the states, computed by Home Assistant). Read only.")
    annotations = ToolAnnotations(read_only_hint=True, open_world_hint=True)
    input_schema = {"type": "object", "properties": {"template": {"type": "string", "description": "The Jinja "
                                                                                                  "template"}},
                    "required": ["template"]}

    async def act(self, client, session, arguments, context):
        return ToolResult(truncate(await client.template(str(arguments.get("template") or "")), MAX_OUTPUT))
