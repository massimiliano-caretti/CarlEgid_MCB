"""Qualitative coding projects: REFI-QDA exchange files, QualCoder and Taguette projects (read only)."""

from __future__ import annotations

from engine.domains.humanities.social_science.modules import SocialModule
from engine.domains.humanities.social_science.tools import SocialCodingProjectTool

MODULE = SocialModule(
    key="qualitative",
    label="Qualitative coding (QDA)",
    summary=("qualitative coding projects read without changing them: the code tree, code frequencies, coded "
             "segments and memos of REFI-QDA, QualCoder and Taguette projects"),
    programs={
        "QualCoder": "transparent for reading: its project is an SQLite database read directly (never written)",
        "Taguette": "transparent for reading: SQLite database read directly; REFI-QDA export",
        "NVivo / ATLAS.ti / MAXQDA": "partial: commercial; their REFI-QDA (.qdpx / .qdc) exports are read",
    },
    tools=(SocialCodingProjectTool,),
    triggers=(
        "QualCoder", "Taguette", "NVivo", "ATLAS.ti", "MAXQDA", "REFI-QDA", "codifica qualitativa",
        "qualitative coding", "grounded theory", "analisi tematica", "thematic analysis", "codebook qualitativo",
        "qualitative codebook", "albero dei codici", "code tree",
    ),
    files=(".qdpx", ".qdc", ".qde", ".qda"),
    examples=(
        "leggi il progetto QualCoder e dimmi quali codici sono più usati",
        "summarise the codes and memos of this NVivo .qdpx export",
    ),
    file_formats=("REFI-QDA .qdpx / .qde / .qdc (read)", "QualCoder .qda SQLite (read)",
                  "Taguette .sqlite3 database (read)"),
    playbook="""### Module qualitative coding
1. social_coding_project reads the project (never writes it): report the code tree, how often each code is used,
   and quote coded segments as evidence. Counts come from the tool.
2. Coding new material: propose codes WITH the segments that justify them and let the user decide; mixed methods:
   code frequencies per group can go through social_describe_groups.""",
)
