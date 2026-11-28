# File-format items — patterns to reuse

Follow IMPLEMENT_GUIDE.md in this folder first. The item texts are in TODO.md section "2. To implement".

- New formats: readers in their own package/module (examples: engine/formats/mesh3d, engine/formats/midi, engine/formats/fritzing,
  engine/formats/notation, engine/formats/geodata, engine/formats/cad, engine/formats/photos, engine/formats/sqlite, engine/formats/pim, engine/formats/diagrams, engine/formats/health,
  engine/knowledge/loaders/ebooks.py, engine/sandbox/helpers/pylib/carlegid_data.py for formats read in the agent env),
  wired into inspect_file (engine/tools/files/inspect.py InspectFileTool), summarize_document
  (engine/tools/media/understanding.py), the uploads' one-line description (engine/api/routes/files/files.py: add your
  describer to the `upload_describers()` list, behind a `<section>.describe_attachments` setting), and for text-like
  documents the knowledge EXTRACTORS (engine/knowledge/loaders/documents.py).
- Untrusted input: zip limits through archive_tools (check_listing, member_target) or engine/formats/common/safety.py
  (SafeZip, safe_xml); XML with entity declarations refused; bounded sizes, element counts, time; never execute content.
- Optional programs: engine/core/program_paths.which() (PATH, tools.extra_program_dirs, the carlegid_tools conda env,
  ~/.local/opt/<pkg>/bin) and engine/knowledge/format_programs.run_program (sandboxed, timeouts, "install X" messages).
- New tools: keyword-selected only (engine/agents/tool_choice/tool_selector.py KEYWORD_TOOLS + KEYWORD_ONLY_TOOLS), several
  languages, avoiding common words; prompts of unrelated turns byte-identical (test it); policy like create_document in
  config/settings.yaml; outputs into the chat's outputs folder, never overwriting, never deleting user files.
- Previews: PNG with Pillow (engine/formats/mesh3d/preview.py, engine/formats/midi/render.py), the right canvas panel when useful
  (interface/js/components/code_canvas.js, model3d_viewer.js, diagram_view.js).
- Sensitive data: engine/security/privacy/sensitive.py mark_sensitive(context, "health"|"legal"|"financial", source) and the
  standard notices (built by the "confidential" group; engine/formats/health/privacy.py mark_health_data / health_data_marked
  are thin wrappers). Identifiers masked in what the model sees unless the user asks.
- New per-file routes: per user (owned_conversation) with a test that another user gets 404.
