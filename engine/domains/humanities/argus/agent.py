"""
The "argus" domain agent: forensic analysis of persuasion and manipulation (docs/ARGUS.md). Its five tools are
keyword-gated main-loop tools (argus.md `main_tools` / `main_keywords`), so a simple request runs them without a
delegation; the agent is offered for the deeper work (several sources, a web article, a long recording). Not owner
only: it reads only the text it is given and the user's own chat files (path rules as for read_file).
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import ENGINE, PROGRAM, Dependency

PIP = "pip install {name}   (in CarlEgid's Python environment)"

AGENT = load_agent(
    Path(__file__).with_name("argus.md"),
    dependencies=(
        Dependency("faster_whisper", "faster-whisper", ENGINE, "faster_whisper",
                   "transcription of recordings (CarlEgid's speech recogniser)", "MIT",
                   {"any": PIP.format(name="faster-whisper")}, url="https://github.com/SYSTRAN/faster-whisper"),
        Dependency("ffmpeg", "FFmpeg", PROGRAM, "ffmpeg", "decoding mp3 / m4a / ogg / video audio (else PyAV)",
                   "LGPL-2.1+ / GPL-2.0+", {"linux": "sudo apt install ffmpeg", "windows": "winget install Gyan.FFmpeg",
                                            "macos": "brew install ffmpeg"}, url="https://ffmpeg.org"),
        Dependency("pypdf", "pypdf", ENGINE, "pypdf", "text of PDF files to analyse", "BSD-3-Clause",
                   {"any": PIP.format(name="pypdf")}, url="https://pypdf.readthedocs.io"),
        Dependency("docx", "python-docx", ENGINE, "docx", "text of Word files to analyse", "MIT",
                   {"any": PIP.format(name="python-docx")}, url="https://python-docx.readthedocs.io"),
    ),
)
