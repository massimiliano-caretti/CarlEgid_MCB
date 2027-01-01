"""
Argus: forensic analysis of persuasion, propaganda, manipulation and indoctrination in texts and audio
(docs/ARGUS.md). One core, four entries (CarlEgid chat tools, the argus agent, mcp-serve, its own MCP server).

  taxonomy/       the catalogue as data (families A-M, Walton's critical questions, the owner's cues and examples,
                  inferences.py: the argument pass's kinds, checks and contrastive pairs)
  lexicon/        the IT / EN lexicons and the length-preserving fold
  lexical.py      the deterministic layer (markers, passives, nominalisations, numbers, quotes, repetition)
  injection.py    instructions aimed at an AI analyser inside the text (reported, never followed)
  rules.py        the findings rules can make alone
  chunking.py     sentence-aware chunks with overlap
  quotes.py       the verbatim gate: model quotes located in the source (offsets computed by code)
  gateway.py      model access (CarlEgid's Ollama client; a stub for tests)
  prompts.py      the analyst's charter and the passes' prompts (the text always fenced as DATA)
  schemas.py      the JSON schemas of the passes (Ollama format)
  passes.py       step 1 neutral reading, step 2 extraction / classification, verification, the sceptic
  arguments.py    the argument pass: each argument laid out, its inference kind checked (argus.argument_pass, off)
  synthesis.py    steps 3-6: framing, omissions, narrative, discourse, assessment, synthesis
  scoring.py      the reproducible scores
  report.py       the report object (report_parts.py: its deterministic parts; inoculation.py: tips)
  render.py       Markdown, IT / EN
  pipeline.py     one text, start to end
  compare.py      several sources (log-odds salience, omissions), the opposite-source reading aid
  prosody.py      delivery of a recording (rate, pauses, loudness, pitch, emphasis)
  audio.py        Whisper transcript + prosody + the analysis
  texts.py        text of txt / md / html / docx / pdf / srt / vtt files
  store.py        saved analyses per user
  service.py      the facade shared by main_tools.py and server.py
  main_tools.py   CarlEgid's tools, keyword-gated (tool_schemas.py: their schemas)
  server.py       the standalone MCP server (official SDK)
  evaluation.py   the scorer of the labelled corpus (eval/argus)
  agent.py        the domain agent (argus.md: declaration and playbook)
"""
