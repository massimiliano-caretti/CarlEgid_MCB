"""
Curated engineering knowledge of a code project, split by concern (engine/coding/turn/project_knowledge.py is the facade
that re-exports every name; import from there).
  - base.py: constants, file helpers, source walk, location and parsing of the knowledge file, prompt section
  - detection.py: commands and conventions (deterministic)
  - conventions_langs.py: the other languages (conventions_common.py, conventions_native.py: Go / Rust / C/C++,
    conventions_managed.py: Java/Kotlin / C#)
  - conventions_digest.py: compact digest of the detected conventions for the prompt of projects that document none
  - architecture.py: architecture and critical modules
  - generation.py: generation of the sections (deterministic + one optional model call)
  - proposals.py: proposals, written only on confirmation
  - folder_instructions.py: per-folder instructions
  - imports.py: "@path" imports of the instruction files (fenced, depth-limited)
  - init_draft.py: the "/init" draft of CarlEgid.md (a proposal with its diff)
  - cutoff.py: knowledge-cutoff rule
"""
