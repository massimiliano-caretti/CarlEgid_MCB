"""The lists of the tools (registration)."""

from __future__ import annotations



from engine.domains.arts.music.tools.analyse import MusicAnalyseTool
from engine.domains.arts.music.tools.audio import MusicAudioTool
from engine.domains.arts.music.tools.create import MusicCreateTool
from engine.domains.arts.music.tools.identify import MusicIdentifyTool
from engine.domains.arts.music.tools.intonation import MusicIntonationTool
from engine.domains.arts.music.tools.lyrics import MusicLyricsTool
from engine.domains.arts.music.tools.pitch import MusicPitchTool
from engine.domains.arts.music.tools.profile import MusicProfileTool
from engine.domains.arts.music.tools.theory import MusicTheoryTool
from engine.domains.arts.music.tools.voice import MusicVoiceTool


AGENT_TOOLS = (MusicTheoryTool, MusicPitchTool, MusicVoiceTool, MusicIntonationTool, MusicAnalyseTool,
               MusicLyricsTool, MusicProfileTool, MusicCreateTool, MusicAudioTool, MusicIdentifyTool)
