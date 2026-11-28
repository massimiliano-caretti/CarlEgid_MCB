"""The lists of the tools (registration)."""

from __future__ import annotations



from engine.domains.arts.film.tools.media import FilmMediaTool
from engine.domains.arts.film.tools.paperwork import FilmPaperworkTool
from engine.domains.arts.film.tools.process import FilmProcessTool
from engine.domains.arts.film.tools.screenplay import FilmScreenplayTool
from engine.domains.arts.film.tools.timecode import FilmTimecodeTool
from engine.domains.arts.film.tools.timeline import FilmTimelineTool


AGENT_TOOLS = (FilmTimecodeTool, FilmScreenplayTool, FilmPaperworkTool, FilmMediaTool, FilmTimelineTool,
               FilmProcessTool)
