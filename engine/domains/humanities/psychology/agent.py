"""
The "psychology" domain agent: clinical psychology decision support SUPERVISED by a qualified professional
(psychologist / psychiatrist). The logic is in engine/domains/humanities/psychology, the tools in engine/domains/humanities/psychology/tools/.

It produces proposals for the professional, never a diagnosis for the patient: validated free scales scored with
their published cut-offs, criteria mapping (ICD-11 built in, DSM-5-TR only from the professional's own licensed copy)
with every quote checked verbatim against the transcript, differentials and what to explore next with a confidence
level, measurable behavioural descriptors from video and voice (offline), a risk screen that alerts the professional
and is never closed by the agent, longitudinal trends, drafts to review and sign, an anonymised research export
(read by the social-science agent) and fictional training cases with known answers.

Gates in every session: the professional's declaration (recorded and audited), the patient's informed consent for
what is analysed, the professional's decision on every proposal. Owner only, plus the network users the owner lists
in psychology.professional_users. Special-category health data: encrypted at rest on this computer, the chat marked
as holding health data, never sent to an online model.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import ENGINE, PROGRAM, PYTHON, Dependency
from engine.domains.humanities.psychology.tools import (PsychCaseTool, PsychCriteriaTool, PsychObserveTool, PsychReferenceTool,
                                           PsychRiskTool, PsychScaleTool, PsychSessionTool, network_access)

ENGINE_PIP = "python -m pip install {name}   (in CarlEgid's engine environment)"
AGENT_PIP = "python -m pip install {name}   (in the agent's Python environment, agent.python_executable)"

AGENT = load_agent(
    Path(__file__).with_name("psychology.md"),
    agent_tools=(PsychReferenceTool, PsychSessionTool, PsychScaleTool, PsychCriteriaTool, PsychRiskTool,
                 PsychObserveTool, PsychCaseTool),
    dependencies=(
        Dependency("cryptography", "cryptography (AES-GCM)", ENGINE, "cryptography",
                   "encrypts the case store at rest", "Apache-2.0 / BSD-3-Clause",
                   {"any": ENGINE_PIP.format(name="cryptography")}, url="https://cryptography.io", optional=False),
        Dependency("numpy", "NumPy", ENGINE, "numpy", "movement and voice measures", "BSD-3-Clause",
                   {"any": ENGINE_PIP.format(name="numpy")}, url="https://numpy.org"),
        Dependency("python_docx", "python-docx", ENGINE, "docx", "reads DOCX transcripts, writes DOCX drafts", "MIT",
                   {"any": ENGINE_PIP.format(name="python-docx")}, url="https://python-docx.readthedocs.io"),
        Dependency("openpyxl", "openpyxl", ENGINE, "openpyxl", "questionnaire exports and ICD-11 tables in Excel",
                   "MIT", {"any": ENGINE_PIP.format(name="openpyxl")}),
        Dependency("opencv", "OpenCV (Python)", PYTHON, "cv2", "reads the frames of session videos", "Apache-2.0",
                   {"any": AGENT_PIP.format(name="opencv-python")}, url="https://opencv.org"),
        Dependency("mediapipe", "MediaPipe Pose + Face Mesh (Python)", PYTHON, "mediapipe",
                   "body and face landmarks for the behavioural observation (offline)", "Apache-2.0",
                   {"any": AGENT_PIP.format(name="mediapipe")}, url="https://ai.google.dev/edge/mediapipe"),
        Dependency("parselmouth", "Praat (parselmouth)", ENGINE, "parselmouth", "pitch and loudness of the voice",
                   "GPL-3.0+", {"any": ENGINE_PIP.format(name="praat-parselmouth")},
                   url="https://parselmouth.readthedocs.io"),
        Dependency("ffmpeg", "FFmpeg", PROGRAM, "ffmpeg", "converts session recordings (MP3 / MP4 / M4A) to WAV",
                   "LGPL-2.1+ / GPL-2.0+",
                   {"linux": "sudo apt install ffmpeg", "windows": "winget install Gyan.FFmpeg",
                    "macos": "brew install ffmpeg"}, url="https://ffmpeg.org"),
    ),
    network_access=network_access,
)
