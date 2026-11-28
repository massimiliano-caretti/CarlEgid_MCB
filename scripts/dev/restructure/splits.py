"""
Split specifications for split_module.py: which top-level names of a large module go to which new module.

A spec only lists names; the code moves verbatim. `rest` receives every name not listed (so a function added on main
after the rehearsal lands somewhere sensible and the audit still sees it). Paths are the NEW paths (after the move).
SPLITS.md says which splits are mechanical (here) and which need a person first (and why).
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Split:
    module: str                                        # the file to split (becomes <module>/__init__.py, a facade)
    parts: dict[str, list[str]]                        # new module name -> top-level names it defines
    rest: str                                          # the part of every name not listed
    docs: dict[str, str] = field(default_factory=dict)  # one-line docstring of each new module


SETTINGS = Split(
    module="engine/core/settings.py",
    parts={
        "config_files": ["PROJECT_ROOT", "DEFAULT_CONFIG_PATH", "LOCAL_CONFIG_SUFFIX", "local_config_path",
                         "merge_config", "load_raw_config", "resolve_path", "resolve_executable"],
        "root": ["ServerSettings", "PathSettings", "InterfaceSettings", "Settings"],
        "agent": ["AgentSettings", "LoopSettings"],
        "models": ["OllamaSettings", "LlamaCppSettings", "SteeringSettings", "RouterSettings", "ResidencySettings",
                   "EditorCompletionSettings", "VirtualContextSettings"],
        "data": ["MemorySettings", "KnowledgeSettings", "BackupSettings", "BatchJobSettings"],
        "safety": ["DEFAULT_DELETION_SNAPSHOT_SKIP", "SafetySettings", "ToolsSettings"],
        "voice": ["SpeechSettings", "AudioSettings"],
        "integrations": ["ComfyUISettings", "EmailSettings", "BrowserAgentSettings", "LocationSettings",
                         "HomeAssistantSettings", "CameraSettings", "ScienceDbSettings"],
        "formats": ["Model3DSettings", "MidiSettings", "FritzingSettings", "GeoSettings", "NotationSettings",
                    "MusicFilesSettings", "SqliteSettings", "PhotoSettings", "CadSettings", "SubtitleSettings",
                    "SignaturesSettings", "PimSettings", "HealthSettings", "FiscalSettings", "DiagramsSettings",
                    "MedImagingSettings", "ScienceSettings", "FinanceSettings", "GraphicsSettings",
                    "LegislationSettings", "LegalDocsSettings", "MathSettings", "LangpacksSettings",
                    "PythonPackSettings", "JuliaSettings"],
        "science_engineering": ["MathematicsSettings", "AstronomySettings", "AstronauticsSettings",
                                "GeographySettings", "AgricultureSettings", "AeronauticsSettings",
                                "ChemistrySettings", "PhysicsSettings", "BioinformaticsSettings", "BiologySettings",
                                "FabricationSettings", "ElectricalSettings", "ElectronicsSettings", "VehiclesSettings",
                                "RoboticsSettings", "MlResearchSettings", "SysadminSettings",
                                "SecurityAgentSettings"],
        "loading": ["INTEGRATION_DEFAULTS", "integration_options", "_section", "unknown_keys", "_build_settings",
                    "_construct_settings", "get_settings"],
    },
    rest="everyday",
    docs={
        "config_files": "Where the configuration lives and how it is read: settings.yaml + the local file, merged; "
                        "path and executable resolution.",
        "root": "The root Settings object and the server, paths and interface sections.",
        "agent": "The agent loop's settings (the `agent:` and `loop:` sections).",
        "models": "Model servers and model choice: Ollama, llama.cpp, steering, router, residency, editor "
                  "completion, virtual context.",
        "data": "The user's data: memory, knowledge index, backups, batch jobs.",
        "safety": "Safety and tool policies.",
        "voice": "Speech and audio.",
        "integrations": "Integrations with programs and services: ComfyUI, e-mail, browser agent, location, Home "
                        "Assistant, cameras, science databases.",
        "formats": "File formats and language packs.",
        "science_engineering": "Domain agents of science, engineering and computing.",
        "everyday": "Domain agents of everyday life, the humanities, the arts and the professions.",
        "loading": "Building the typed Settings from the raw configuration; the shared instance (get_settings).",
    },
)

SANDBOX = Split(
    module="engine/sandbox/core.py",
    parts={
        "detection": ["_warned", "_probe_cache", "_warn_once", "bwrap_path", "bwrap_works", "CONTAINER_RUNTIMES",
                      "container_runtime", "container_ready", "isolation_available", "systemd_scope_works",
                      "total_memory_mb", "install_hint", "sandbox_status"],
        "limits": ["default_file_size_mb", "ResourceLimits", "_user_process_count",
                   "limits_prefix"],
        "mounts": ["WRITABLE_HOME_CACHES", "DEFAULT_CACHE_ALLOWLIST", "CACHE_SUBFOLDERS", "NEVER_WRITABLE_NAMES",
                   "NEVER_WRITABLE_PARTS", "NEVER_WRITABLE_CONTAINERS", "DEFAULT_TOOLCHAINS", "DEFAULT_HIDDEN_PATHS",
                   "SECRET_ENV", "HOST_SECRETS", "host_secret_pattern", "_existing", "_under", "PREFIX_LIBRARY_DIRS",
                   "ENVIRONMENT_MARKERS", "_bin_folder_binds", "home_toolchains", "cache_paths", "_binds",
                   "_task_arguments", "_unique_dirs", "_container_arguments", "sandbox_prefix"],
        "plan": ["SandboxPlan", "project_matches", "project_network_allowed", "LIMITED_OFF", "LIMITED_OFFLINE",
                 "LIMITED_ALL", "limited_network_hosts", "GPU_IMPORTS", "gpu_wanted", "_backend_name", "plan_for",
                 "sandbox_prefix_for"],
        "exits": ["EXIT_TIMEOUT", "EXIT_OOM", "EXIT_MEMORY", "EXIT_CPU", "EXIT_KILLED", "EXIT_FILES", "EXIT_PROCESSES",
                  "EXIT_FILE_SIZE", "EXIT_TEXT", "_unit_result", "classify_exit", "exit_text"],
        "dependency_watch": ["MANIFESTS", "VENV_NAMES", "MAX_LISTED_PACKAGES", "_hash", "_site_packages",
                             "_node_modules", "dependency_snapshot", "dependency_changes"],
        "runner": ["RUN_LOG_NAME", "SandboxRun", "record_run", "run_sandboxed", "CallSandbox", "complete_home_deletes",
                   "_under_any", "call_sandbox"],
    },
    rest="profiles",
    docs={
        "detection": "What isolation this computer offers: bubblewrap, a container runtime, systemd scopes; the "
                     "status shown in Settings.",
        "limits": "Resource limits of a sandboxed run (memory, CPU, files, processes) and their command prefix.",
        "mounts": "What a sandboxed run sees: the binds of the workspace, toolchains and caches, hidden secrets.",
        "plan": "The sandbox plan of one run: profile, backend, network, GPU, and the full command prefix.",
        "exits": "Why a sandboxed run ended (timeout, out of memory, limits) in words.",
        "dependency_watch": "Dependency changes made by a run (site-packages, node_modules, manifests).",
        "runner": "Running a command in the sandbox: the run record, the call, the completion of home deletions.",
        "profiles": "Sandbox profiles and purposes (shared constants, profile names normalised), the logger.",
    },
)

LLAMACPP = Split(
    module="engine/llm/backends/llamacpp.py",
    parts={
        "common": ["logger", "MB", "DOCS_URL", "BackendUnavailable", "ModelIncompatible", "LOAD_ERROR", "BackendBusy"],
        "profile": ["EXPERT_TENSOR", "LAYER_TENSOR", "CACHE_BYTES_PER_ELEMENT", "GGML_TYPE_SIZES", "ModelProfile",
                    "gguf_path_from_show", "tensor_bytes", "profile_from_show", "_elements", "kv_cache_bytes",
                    "compute_buffer_bytes", "auto_reserve_mb", "plan_cpu_moe"],
        "server_args": ["OPTION_NAMES", "ServerFeatures", "NGRAM_SPEC_TYPES", "SPEC_TYPE_VALUE", "_spec_types",
                        "parse_help", "speculation_args", "OLLAMA_SPECULATION_HINTS", "ollama_speculation_options",
                        "build_server_args", "free_port"],
        "openai_bridge": ["to_openai_messages", "openai_payload", "_ollama_tool_calls", "StreamMapper"],
        "process": ["BINARY_NAME", "CONVENTIONAL_BINARIES", "CRASH_WINDOW_S", "MAX_LOG_TAIL", "MAX_CRASHES",
                    "HEALTH_POLL_S", "LlamaServerProcess", "Detection", "find_binary", "_program_output", "_mtime"],
    },
    rest="backend",
    docs={
        "common": "Errors and constants shared by the llama.cpp backend modules.",
        "profile": "What a GGUF model needs: tensor sizes, KV cache, compute buffer, CPU offload of MoE experts.",
        "server_args": "The llama-server command line: features of the installed binary, speculation, arguments.",
        "openai_bridge": "Ollama-style messages to the OpenAI API of llama-server and its stream back.",
        "process": "The llama-server process: finding the binary, starting, health, crashes.",
        "backend": "The llama.cpp backend used by the model client (LlamaCppBackend) and its wiring.",
    },
)

BANK = Split(
    module="engine/formats/finance/bank.py",
    parts={
        "model": ["Movement", "Statement", "Payment", "PaymentBlock", "PaymentOrder"],
        "common": ["CAMT_PAIN", "CBI_XML", "_iso_date", "_amount_of", "_signed", "_party_iban", "_decode"],
        "camt": ["read_camt", "_camt_entry", "_camt_declared_check"],
        "pain": ["read_pain", "payment_order_checks"],
        "mt940": ["MT_TAG", "MT_BALANCE", "MT_LINE", "_mt_date", "_mt_amount", "_mt_balance", "_mt_details",
                  "read_mt940", "_mt_statement_line"],
        "ofx": ["_ofx_value", "_ofx_amount", "_ofx_date", "read_ofx"],
        "qif": ["_qif_dates", "_qif_date", "read_qif"],
        "cbi": ["CBI_AMOUNT", "_cbi_date", "_cbi_amount", "read_cbi"],
        "matching": ["LEGAL_FORMS", "_invoice_field", "normalize_invoice", "_words", "_number_in", "_days", "_score",
                     "match_movements", "describe_matching"],
        "pain001_writer": ["PAIN001_09", "build_pain001"],
        "describe": ["IBAN_IN_TEXT", "mask_ibans", "describe_statements", "describe_payment_order",
                     "describe_bank_file", "short_description", "movements_of"],
    },
    rest="reading",
    docs={
        "model": "Bank statements and payment orders as data (movements, statements, payments).",
        "common": "Helpers shared by the bank-file readers (dates, amounts, IBANs, decoding).",
        "camt": "ISO 20022 CAMT.052 / .053 / .054 statements.",
        "pain": "ISO 20022 PAIN.001 payment orders and their checks.",
        "mt940": "SWIFT MT940 statements.",
        "ofx": "OFX statements.",
        "qif": "QIF statements.",
        "cbi": "Italian CBI statements.",
        "matching": "Matching bank movements with invoices.",
        "pain001_writer": "Writing a PAIN.001 payment order.",
        "describe": "Text descriptions of bank files for the model and the user (IBANs masked).",
        "reading": "Which bank format a file is, and reading it.",
    },
)

DOCUMENT_LOADERS = Split(
    module="engine/knowledge/loaders/documents.py",
    parts={
        "model": ["logger", "TEXT_EXTENSIONS", "LINES_PER_TEXT_SECTION", "MAX_SPREADSHEET_ROWS", "MAX_TABLE_ROWS",
                  "SPARSE_CHARS_PER_UNIT", "QUALITY_OK", "QUALITY_SPARSE", "QUALITY_EMPTY", "Section",
                  "LoadedDocument", "_title_from_name", "_file_date", "_iso_date", "_clean_cell", "markdown_table",
                  "text_quality"],
        "text": ["load_text", "MARKDOWN_HEADING", "markdown_sections", "load_markdown", "load_csv", "FOOTNOTE_TYPES",
                 "_HtmlText", "HTML_TITLE", "html_text", "load_html", "load_ipynb"],
        "pdf": ["load_pdf", "_load_pdf_pypdf", "_load_pdf_docling", "load_pdf_document"],
        "office": ["_office_properties", "load_docx_document", "load_docx", "load_pptx_document", "load_pptx",
                   "load_xlsx_document", "load_xlsx"],
        "odf": ["ODF_TEXT", "ODF_TABLE", "ODF_OFFICE", "ODF_META", "DUBLIN_CORE", "_odf_text", "odf_roots",
                "odf_metadata", "load_odt_document"],
        "ebook": ["EPUB_CONTAINER", "OPF", "NCX", "XML_ENCRYPTION", "FONT_OBFUSCATION", "DRM_MARKERS", "NAV_LINK",
                  "NAV_TOC", "_joined", "_epub_encrypted", "_epub_toc", "load_epub_document"],
        "mail": ["_mail_document", "_decoded_payload", "load_eml_document", "load_msg_document"],
        "rtf": ["RTF_TOKEN", "RTF_DESTINATIONS", "RTF_SYMBOLS", "rtf_text", "load_rtf_document"],
    },
    rest="registry",
    docs={
        "model": "A loaded document (sections, metadata, quality) and helpers shared by the loaders.",
        "text": "Plain text, Markdown, CSV, HTML and Jupyter notebooks.",
        "pdf": "PDF documents (pypdf, Docling when installed).",
        "office": "Office Open XML: Word, PowerPoint, Excel.",
        "odf": "OpenDocument text.",
        "ebook": "EPUB books (DRM refused).",
        "mail": "E-mail messages (.eml, .msg).",
        "rtf": "RTF documents.",
        "registry": "Which extractor reads which file (the table), availability, and loading a document.",
    },
)

KICAD = Split(
    module="engine/formats/cad/kicad.py",
    parts={
        "detect": ["KICAD_SUFFIXES", "LEGACY_SUFFIXES", "MAX_FILE_BYTES", "MAX_SEGMENT_CHECKS", "KICAD_VERSIONS",
                   "KIND_LABELS", "ROOT_HEADS", "KicadError", "_head_bytes", "detect", "is_kicad_file", "read_text",
                   "KicadDoc", "release_of", "load", "glob_escape"],
        "symbols": ["LibPin", "LibSymbol", "UNIT_NAME", "properties_of", "_graphic_points", "_float_list", "_whole",
                    "parse_lib_symbol", "transform", "library_symbols", "describe_symbol_library"],
        "schematic": ["Pin", "Component", "Label", "Net", "Schematic", "_at", "read_schematic", "_component", "_Union",
                      "_key", "_on_segment", "schematic_nets", "_ref_key", "pin_text", "netlist_signature",
                      "net_diff", "describe_schematic"],
        "board": ["Pad", "Footprint", "Board", "_rotate", "_net_of", "_layer_names", "_shape_points",
                  "_three_point_arc", "read_board", "_footprint", "_is_number", "board_nets", "describe_board",
                  "describe_footprint"],
    },
    rest="describe",
    docs={
        "detect": "Which KiCad file this is (version, kind) and loading its S-expression.",
        "symbols": "Symbol libraries (.kicad_sym) and the symbols of a schematic.",
        "schematic": "Schematics (.kicad_sch): components, labels, nets, netlist comparison.",
        "board": "Boards and footprints (.kicad_pcb, .kicad_mod): pads, nets, shapes.",
        "describe": "Text descriptions of KiCad projects and files (legacy formats included).",
    },
)

DOCX_REVISIONS = Split(
    module="engine/formats/legal_documents/docx_revisions.py",
    parts={
        "package": ["W_NS", "W14_NS", "W15_NS", "XML_NS", "REL_NS", "CT_NS", "COMMENTS_REL", "COMMENTS_CT",
                    "OFFICE_DOCUMENT_REL", "w", "W_P", "W_R", "W_T", "W_DELTEXT", "W_PPR", "W_RPR", "W_TR", "W_TRPR",
                    "W_INS", "W_DEL", "W_MOVEFROM", "W_MOVETO", "INSERTED_TAGS", "DELETED_TAGS", "REVISION_TAGS",
                    "CHANGE_KINDS", "RUN_KINDS", "RUN_TEXT", "FORMAT_NAMES", "MAX_LISTED", "SNIPPET", "OFF_VALUES",
                    "DocxError", "parse_xml", "serialize", "DocxPackage", "now_stamp", "IdSource", "write_package",
                    "_ensure_comments_part"],
        "revisions": ["Segment", "owner_paragraph", "top_paragraphs", "_is_on", "segments", "mark_revision",
                      "row_revision", "Decide", "accept_all", "reject_all", "_kept", "view_paragraphs",
                      "marked_paragraph", "element_text", "_properties", "format_difference", "Revision", "Comment"],
        "report": ["DocxReport", "_snip", "_bounded_text"],
        "edits": ["_revision_element", "_text_runs", "EditOutcome", "_visible_pieces", "_ancestors_until",
                  "_normalize_runs", "_single_text_run", "_split_at", "_runs_between", "_top_container",
                  "_wrap_deleted", "_matches", "apply_edits", "verify_edits"],
    },
    rest="redline",
    docs={
        "package": "The .docx package: XML names, reading and writing the parts, revision ids.",
        "revisions": "Tracked changes and comments of a document: segments, revisions, accept / reject views.",
        "report": "The report of the tracked changes and comments of a document (DocxReport).",
        "edits": "Applying edits as tracked changes, and checking them.",
        "redline": "Comparing two versions word by word and writing the redline document.",
    },
)

EXTRACTORS = Split(
    module="engine/coding/repo_index/extractors.py",
    parts={
        "facts": ["logger", "LANGUAGES", "JS_FAMILY", "DOC_CHARS", "SIGNATURE_CHARS", "MAX_REFS_PER_FILE",
                  "REGEX_FILE_BUDGET_S", "CALL_KEYWORDS", "SymbolFact", "ImportFact", "RefFact", "FileFacts",
                  "language_of"],
        "python": ["_py_signature", "_first_doc_line", "_python", "_callee_name", "_python_call", "_python_calls"],
        "tree_sitter_js": ["tree_sitter_available", "_ts_text", "_leading_comment", "_comment_text",
                           "_tree_sitter_js", "_descendants", "_ts_callee", "_string_value"],
        "tree_sitter_generic": ["TREE_SITTER_LANGUAGES", "TS_DEFINITIONS", "TS_CALLS", "TS_INSTANTIATIONS",
                                "TS_INHERITANCE", "TS_NAME_TYPES", "TS_CONTAINERS", "RUBY_IMPORTS", "PHP_INCLUDES",
                                "_TsSource", "_first_named", "_last_name", "_c_declarator_name", "_ts_definition",
                                "_ts_generic_callee", "_ts_callee_inner", "_string_content", "_ts_imports",
                                "_ts_inherited", "_ts_exported", "_tree_sitter_generic"],
        "regex": ["blank_comments_and_strings", "_brace_pairs", "_Decl", "_decls", "MODIFIERS_JAVA", "REGEX_DECLS",
                  "CONTAINER_KINDS", "KIND_ALIASES", "NOT_A_FUNCTION", "NOT_A_TYPE", "REGEX_IMPORTS",
                  "GO_IMPORT_BLOCK", "GO_IMPORT_LINE", "CALL", "NEW_OR_TYPE", "INHERIT", "_Lines", "_exported",
                  "_end_by_indentation", "_doc_before", "_regex", "_block_end", "_regex_imports", "_regex_refs"],
    },
    rest="extract",
    docs={
        "facts": "What an extractor returns (symbols, imports, references of a file) and the languages known.",
        "python": "Python files through the ast module.",
        "tree_sitter_js": "JavaScript / TypeScript through tree-sitter when installed.",
        "tree_sitter_generic": "Other languages through tree-sitter grammars when installed.",
        "regex": "The regex fallback for every language (comments and strings blanked first).",
        "extract": "The entry point: the best extractor available for a file.",
    },
)

LOCALIZATION = Split(
    module="engine/coding/analysis/localization.py",
    parts={
        "frames": ["PY_FRAME", "JAVA_FRAME", "JS_FRAME", "GO_FUNC", "GO_FRAME", "GENERIC_FRAME", "WINDOWS_DRIVE",
                   "VENDORED_MARKERS", "PYTEST_FAILED", "PYTEST_INLINE", "PYTEST_NAMED", "UNITTEST_FAILED",
                   "GO_FAILED", "JEST_FAILED", "CARGO_FAILED", "parse_stack_frames", "FAILING_TEST_PATTERNS",
                   "register_failing_test_pattern", "failing_test_ids", "_vendored", "_project_file", "map_to_repo",
                   "_by_name", "is_test_path", "mentioned_symbols", "mentioned_files"],
        "ranking": ["W_FRAME", "W_PATH_MENTION", "W_DEFINITION", "W_CALLEE", "W_FAILING_TEST_TARGET", "W_CALLER",
                    "W_IMPORTED", "W_COCHANGE", "W_SPECTRUM", "W_ARCHIVE", "INDEX_KIND_WEIGHTS", "TEST_KINDS",
                    "ProjectFacts", "project_facts", "rank_files", "_file_reason"],
        "skeleton": ["skeleton", "skeletons"],
        "picks": ["SYMBOL_PICK", "RANGE_PICK", "SYMBOLS_REQUEST", "LINES_REQUEST", "parse_symbol_picks",
                  "deterministic_symbols", "numbered_body", "parse_range_picks", "default_range", "_ask_bounded",
                  "localize", "merge_spectrum", "spectrum_runner"],
        "turn": ["_registry", "latest_for", "remember", "wanted", "_recent_texts", "_archive_texts",
                 "prepare_turn", "observe"],
    },
    rest="model",
    docs={
        "frames": "Stack frames and failing tests in error output, mapped to the project's files.",
        "ranking": "Which files are most likely at fault: the project facts and the weighted ranking.",
        "skeleton": "Skeletons (signatures and docstrings) of the candidate files.",
        "picks": "The model's picks of symbols and line ranges, bounded; the localization itself.",
        "turn": "Localization in a coding turn: when it runs, what is remembered per chat.",
        "model": "The localization data (frames, candidates, locations) and its limits.",
    },
)

RIPPLE = Split(
    module="engine/coding/analysis/ripple.py",
    parts={
        "surface": ["FLAG_CONTEXT", "FLAG", "SETTINGS_GET", "ENV_VAR", "I18N_CALL", "PY_ROUTE", "JS_ROUTE",
                    "JS_EXPORT_FUNCTION", "JS_EXPORT_ARROW", "JS_IMPORT", "Surface", "_python_surface",
                    "_catches_import_error", "_js_surface", "extract_surface", "TurnSurface", "turn_surface", "_bare"],
        "items_tests_docs": ["_index_test_users", "_tests_items", "_doc_files", "_code_mention", "_distinctive",
                             "_excerpt", "_docs_items"],
        "items_i18n_config": ["_flatten", "locale_catalogs", "po_catalogs", "_po_unquote", "has_i18n_check",
                              "I18N_CHECK_HINTS", "KEY_STYLE", "_i18n_items", "_config_files", "_config_items",
                              "_changelog_items", "_schema_items"],
        "items_dependencies": ["NODE_BUILTINS", "IMPORT_ALIASES", "STDLIB", "_normalize", "declared_python",
                               "declared_js", "_local_python_module", "_imported_elsewhere", "_python_declared",
                               "_dependency_items"],
        "turn": ["detect_ripple", "JUDGE_PROMPT", "judge_ambiguous", "ripple_enabled", "changes_of_turn",
                 "ripple_for_turn", "ripple_note", "as_changes"],
    },
    rest="model",
    docs={
        "surface": "The public surface a change touched (functions, flags, settings, routes, exports).",
        "items_tests_docs": "Ripple items: tests and documents that name the changed surface.",
        "items_i18n_config": "Ripple items: translations, configuration, changelog, schemas.",
        "items_dependencies": "Ripple items: dependencies declared vs imported.",
        "turn": "The ripple checklist of a coding turn (detection, the judge for ambiguous items, the note).",
        "model": "The ripple data (changes, items, report), the repository view and the limits.",
    },
)

SVG = Split(
    module="engine/formats/graphics/svg.py",
    parts={
        "read": ["MAX_TEXT_ITEMS", "SvgInfo", "_text_of", "read_svg_data", "read_svg", "_size_text", "describe",
                 "short_description"],
        "sanitize": ["REMOVED_TAGS", "ANIMATION_TAGS", "DATA_IMAGE", "EXTERNAL_URL", "_safe_reference", "_clean_css",
                     "sanitize_tree", "sanitized"],
        "render": ["BROWSER_TIMEOUT_S", "Rendered", "output_size", "browser_executable", "render_with_browser",
                   "render_png"],
        "rasterize": ["INHERITED", "UNDRAWN", "MAX_NESTING", "MAX_DRAWN_ELEMENTS", "parse_colour", "parse_transform",
                      "_style", "_number", "_points", "_alpha", "_Rasterizer", "_declared", "rasterize"],
        "write": ["SHAPE_TYPES", "PAINT", "MAX_SHAPES", "NUMERIC", "ATTRIBUTE_NAMES", "GEOMETRY", "_num", "_paint",
                  "_points_attr", "_shape", "_gradient", "build_svg"],
    },
    rest="parse",
    docs={
        "parse": "Parsing an SVG: namespaces, units, lengths, the viewBox and the natural size.",
        "read": "What an SVG holds (SvgInfo) and its description.",
        "sanitize": "Sanitising an SVG: scripts, handlers, external references and animations removed.",
        "render": "PNG rendering of an SVG: the headless browser, else the built-in rasterizer.",
        "rasterize": "The built-in rasterizer: colours, transforms, styles and the shapes drawn.",
        "write": "Writing an SVG from a spec of shapes and gradients (create_svg).",
    },
)

CONTEXT_BUILDER = Split(
    module="engine/llm/context/context_builder.py",
    parts={
        "tokens": ["logger", "CHARS_PER_TOKEN", "TOKENS_PER_IMAGE", "WIDE_CHARS", "NON_ASCII_CHARS_PER_TOKEN",
                   "TOKEN_COUNT_CACHE_SIZE", "TOKEN_COUNT_CACHE_MIN_CHARS", "_count_chars", "_cached_char_counts",
                   "_char_counts", "_tokens_of_counts", "_text_tokens", "_NO_TOOL_CALLS", "estimate_tokens",
                   "estimate_text_tokens", "clip_to_tokens", "TOKEN_FACTOR_MAX", "TOKEN_FACTOR_SAMPLES",
                   "MIN_CALIBRATION_TOKENS", "_TOKEN_RATIOS", "_CALIBRATION_FILE", "CALIBRATION_FILE_VERSION",
                   "observe_prompt_tokens", "configure_token_calibration", "_save_token_calibration",
                   "token_factor", "scaled_tokens", "reset_token_calibration"],
        "reserve": ["REPLY_RESERVE_FLOOR", "CHAT_REPLY_TOKENS", "CODING_REPLY_TOKENS", "LONG_WRITE_REPLY_TOKENS",
                    "THINKING_REPLY_TOKENS", "LONG_WRITE_TOOLS", "SIDE_REQUEST_TOKENS", "REPLY_RESERVE_MAX_SHARE",
                    "expected_reply_tokens", "full_reply_reserve", "reply_reserve", "reply_limit",
                    "_EXTENDED_CONTEXT", "set_extended_context", "extended_context"],
        "window": ["KEEP_RECENT_TOOL_OUTPUTS", "MASK_MIN_CHARS", "MASK_PREVIEW_CHARS", "MASK_TRIGGER_TOOL_OUTPUTS",
                   "KEEP_RECENT_TURN_NOTES", "TURN_NOTES_MAX_SHARE", "TRIM_HIGH_WATER", "TRIM_TARGET",
                   "WHOLE_CACHE_TRIM_TARGET", "TURN_NOTE_LABEL", "MAX_WINDOW_STATES", "SESSION_INDEX_MAX_TOKENS",
                   "SESSION_INDEX_MAX_SHARE", "mask_tool_output", "with_turn_note", "WindowArchive",
                   "session_index_reserve", "ContextSplit", "WindowState", "restart_at", "_apply_cut_floor",
                   "_task_state_pair", "_with_task_state", "_task_state_tokens", "_make_room_for_task_state",
                   "_is_long_tool", "render_window", "plan_window", "_superseded_reads", "_window",
                   "_whole_tool_outputs", "_request_seqs", "_past_notes_tokens", "_notes_need_room",
                   "_archive_compaction", "_with_session_index"],
        "attachments": ["MAX_IMAGES_IN_CONTEXT", "MAX_CACHED_IMAGES", "_IMAGE_CACHE", "encode_image",
                        "_photo_preview", "photo_attachment_note", "describe_attachment_reference",
                        "tool_calls_as_text", "stored_message_as_text"],
    },
    rest="builder",
    docs={
        "tokens": "Token estimates of messages and texts, calibrated per model by the backend's real counts.",
        "reserve": "The room kept for the reply and a model's extended context.",
        "window": "The window of the history sent to the model: its state, its plan and its rare compactions.",
        "attachments": "Images and attachments in the context: encoded, described, or as text for a model without tools.",
        "builder": "ContextBuilder: the saved history as the messages a model can read.",
    },
)

SIGNATURE_WATCH = Split(
    module="engine/coding/assist/signature_watch.py",
    parts={
        "facts": ["_call_pattern", "_FileFacts", "_module_names", "_python_import_nodes", "_absolute", "_python_facts",
                  "_js_facts", "_go_facts", "file_facts", "_qualifier", "_enclosing_class", "resolve_call"],
        "calls": ["MAX_SCAN_FILES", "MAX_FILE_BYTES", "SCAN_BUDGET_S", "_arguments_text", "_python_call_fits",
                  "_arity_call_fits", "call_fits", "scan_file", "_index_candidates", "_scan_candidates", "_is_test",
                  "_relative", "call_sites"],
        "tracker": ["NOTE_CHARS", "PENDING_CHARS", "_Watch", "_sites_text", "CallSiteTracker"],
    },
    rest="signatures",
    docs={
        "signatures": "Signatures of Python / JavaScript / Go definitions and their incompatible changes.",
        "facts": "What a file says about a changed symbol: its imports, aliases and receivers (resolve_call).",
        "calls": "Call sites that no longer fit a changed signature, from the repository index or a bounded scan.",
        "tracker": "CallSiteTracker: the outstanding call sites of a turn, re-checked as their files are edited.",
    },
)

PHYSICS_THEORY = Split(
    module="engine/domains/science/physics/theory.py",
    parts={
        "relativity": ["lorentz", "relativistic_particle", "two_body_decay", "invariant_mass", "doppler_relativistic",
                       "schwarzschild"],
        "quantum": ["photon", "compton", "decay", "binding_energy", "infinite_well", "harmonic_oscillator",
                    "hydrogen_like", "de_broglie", "tunnelling", "spin_precession"],
        "optics": ["thin_lens", "lensmaker", "refraction", "gaussian_beam", "interference", "malus"],
        "thermal": ["ideal_gas_process", "carnot", "blackbody"],
        "electromagnetism": ["point_charges", "circuit", "magnetic_field", "capacitor", "cyclotron"],
        "waves_matter": ["sound_speed", "standing_waves", "doppler_sound", "beats", "decibels", "plasma",
                         "stokes_einstein", "bragg", "reynolds", "stokes_settling"],
        "astro": ["PLANET_ORBITS", "PLANET_NAMES_IT", "kepler_orbit", "magnitudes", "_cosmology_integrals",
                  "cosmology"],
    },
    rest="common",
    docs={
        "common": "The physics theory's constants and checks (PhysicsError, the cross-check helpers).",
        "relativity": "Special relativity and particle kinematics.",
        "quantum": "Photons, decays, binding energies and textbook quantum systems.",
        "optics": "Lenses, refraction, beams, interference and polarisation.",
        "thermal": "Ideal gas processes, Carnot and black-body radiation.",
        "electromagnetism": "Point charges, circuits, magnetic fields, capacitors and cyclotrons.",
        "waves_matter": "Sound, standing waves, decibels; plasmas, diffusion, diffraction and flow.",
        "astro": "Kepler orbits, magnitudes and cosmological distances.",
    },
)

IMPACT = Split(
    module="engine/security/permissions/impact.py",
    parts={
        "words": ["_COPY_VALUE", "_resolve", "_pathlike", "_operands", "_hosts_in", "_git_remote_host", "_git",
                  "_package_install", "_process_control", "_network_client", "_copy_like", "_archive",
                  "_edit_in_place", "_pattern_first", "_find"],
        "commands": ["invocation_impact", "shell_impact", "WRITE_METHODS", "READ_METHODS", "PY_SHELL", "PY_DELETE",
                     "PY_WRITE", "python_impact"],
        "calls": ["call_cwd", "impact_for_call", "policies"],
    },
    rest="model",
    docs={
        "model": "The impact model: categories, command families, Impact and the zone of a call.",
        "words": "What each family of shell commands touches (git, packages, processes, network, copies...).",
        "commands": "The impact of a shell command line and of a Python script (each can run the other).",
        "calls": "The impact of a tool call and the agent's policies per category.",
    },
)

ORBITS = Split(
    module="engine/domains/engineering/astronautics/orbits.py",
    parts={
        "mechanics": ["stumpff", "kepler_E", "true_from_eccentric", "eccentric_from_true", "_rotation",
                      "elements_to_state", "state_to_elements", "propagate_universal", "lambert_solve", "gmst",
                      "eci_to_geodetic", "_ATMOSPHERE", "density"],
        "design": ["j2_rates", "_elements_in", "orbit", "state_from_elements", "elements_from_state", "kepler",
                   "hohmann", "bielliptic", "plane_change", "lambert", "j2", "sun_synchronous", "repeat_ground_track",
                   "synchronous", "molniya", "_eclipse", "eclipse", "phasing", "_cw_matrix", "cw_rendezvous"],
        "operations": ["_secular_states", "_orbit_input", "_times", "propagate", "ground_track", "coverage", "walker",
                       "decay", "station_keeping", "solar_pressure"],
    },
    rest="common",
    docs={
        "common": "The bodies, notes and output helpers of the orbit operations.",
        "mechanics": "The core in SI: Kepler's equation, state vectors, universal propagation, Lambert, frames, drag.",
        "design": "Orbits and transfers (Hohmann, bi-elliptic, Lambert), J2 rates, sun-synchronous, repeat tracks, "
                  "synchronous, Molniya, eclipses, phasing, CW rendezvous.",
        "operations": "Propagation, ground tracks, coverage, Walker constellations, decay, station keeping, solar pressure.",
    },
)

FRITZING_WRITER = Split(
    module="engine/formats/fritzing/writer.py",
    parts={
        "elements": ["seen_connectors", "resolve_endpoint", "connector_layer", "_float", "_number", "endpoint_position",
                     "next_index", "next_title", "wire_lines", "note_lines", "_instances_node", "_part"],
        "edits": ["op_set_property", "op_set_title", "add_connect", "_reparse", "_shared_view", "op_connect",
                  "_wire_removal", "op_remove_wire", "op_disconnect", "op_add_note", "OPERATIONS", "EditResult",
                  "net_sets", "netlist_diff", "validate", "edit_sketch", "write_container", "edit_file"],
        "exports": ["bom_csv", "EXPORTS", "export"],
        "create": ["PartSource", "_svg_member_names", "_bundle_from_files", "catalog", "_library_source",
                   "_suggestions", "Created", "create_sketch", "write_created"],
    },
    rest="common",
    docs={
        "common": "Constants of the Fritzing writer and the byte splicer of the original .fz.",
        "elements": "Endpoints, connector layers, positions and the XML lines of new wires and notes.",
        "edits": "Safe edits of a sketch (properties, titles, connections, wires, notes), validated by reading back.",
        "exports": "Exports of a sketch: the BOM CSV and the netlist.",
        "create": "New sketches from verifiable part definitions (a template, part files or the library).",
    },
)

DXF = Split(
    module="engine/formats/cad/dxf.py",
    parts={
        "read": ["_decode", "read_pairs", "Entity", "_finite", "Layer", "Block", "Drawing", "_group_entities",
                 "read_drawing", "parse_drawing", "_header", "_tables", "_blocks"],
        "shapes": ["Shape", "Transform", "_mirror_ocs", "bulge_points", "_spline_points", "_de_boor",
                   "_ellipse_points", "entity_shapes", "_poly_points", "MTEXT_CODES", "_unicode_escape", "clean_text",
                   "shapes_of", "extents"],
        "check": ["OutlineReport", "outline_check", "_rounded", "describe_drawing", "short_description"],
        "render": ["_colour", "_visible", "render_png", "XML_FORBIDDEN", "_xml", "render_svg"],
    },
    rest="detect",
    docs={
        "detect": "DXF / DWG detection, the limits, versions, units and colours.",
        "read": "Reading a DXF: group-code pairs, header, layers, blocks and entities (Drawing).",
        "shapes": "The entities as shapes: arcs, bulges, splines, ellipses, block references, text; their extents.",
        "check": "The outline check (closed contours for cutting) and the description of a drawing.",
        "render": "PNG and SVG previews of a drawing.",
    },
)

MERMAID = Split(
    module="engine/formats/diagrams/mermaid.py",
    parts={
        "reader": ["parse"],
        "flowchart": ["SHAPE_DELIMITERS", "NODE_ID", "PLAIN_LINK", "TEXT_LINK", "_parse_node_ref", "_parse_group",
                      "_link", "_split_statements", "_parse_flowchart", "_parse_chain"],
        "sequence": ["SEQ_ARROWS", "SEQ_MESSAGE", "BLOCKS", "_participant", "_parse_sequence"],
        "classes": ["CLASS_NAME", "RELATION", "END_HEADS", "HEAD_TOKENS", "_class_node", "_parse_class"],
        "er": ["ER_LEFT", "ER_RIGHT", "ER_RELATION", "_parse_er"],
        "state": ["STATE_EDGE", "_state", "_parse_state", "_inside", "_open_composite"],
        "writer": ["WRITE_SHAPES", "_quote", "_ids", "write", "_one_line", "_link_token", "_write_flowchart",
                   "_write_sequence", "_write_class", "CARD_LEFT", "CARD_RIGHT", "_write_er", "_write_state"],
    },
    rest="common",
    docs={
        "common": "Mermaid headers, fenced blocks in Markdown, comments and quoting shared by the readers.",
        "reader": "parse(): the diagram kind from its header, then its reader.",
        "flowchart": "Reading flowcharts: node shapes, every link kind, chains and subgraphs.",
        "sequence": "Reading sequence diagrams: participants, messages and blocks.",
        "classes": "Reading class diagrams: classes, members and relations.",
        "er": "Reading ER diagrams: entities, attributes and cardinalities.",
        "state": "Reading state diagrams: states, transitions and composite states.",
        "writer": "write(): every diagram kind back as Mermaid text.",
    },
)

PDF_REDACTION = Split(
    module="engine/formats/legal_documents/pdf_redaction.py",
    parts={
        "pages": ["_annotations", "_annotation_boxes", "_annotation_color", "_glyphs_in", "_text_of",
                  "_dark_background", "check_pages"],
        "document": ["_name_tree", "_action_kinds", "_script_snippet", "check_document", "_note_action",
                     "_file_spec_line", "XMP_FIELDS", "read_xmp", "_words", "check_history", "check_pdf"],
        "clean": ["CleanOutcome", "_matches_in_page", "_strip_document", "clean_pdf", "_draw_boxes", "verify_clean"],
    },
    rest="report",
    docs={
        "report": "The PDF check's report (findings) and the reader of a PDF.",
        "pages": "Page checks: covered text still extractable, dark annotations, tiny or hidden text.",
        "document": "Document checks: scripts, actions, attachments, XMP metadata and earlier revisions (check_pdf).",
        "clean": "The cleaned copy: text under boxes removed, metadata and scripts stripped, then verified.",
    },
)

FATTURAPA = Split(
    module="engine/formats/fiscal/fatturapa.py",
    parts={
        "read": ["_local", "_kids", "_kid", "_text", "_Numbers", "_address", "_party", "_discounts", "_ordinary_body",
                 "_attachments", "_simplified_body", "notification_kind", "describe_notification", "root_of",
                 "is_invoice_root", "parse_invoice"],
        "check": ["_iban_ok", "_valid_date", "_check_party", "_check_header",
                  "_line_expected", "_check_rate_nature", "_check_ordinary_body", "_check_body", "check_invoice",
                  "counts"],
        "describe": ["describe_invoice", "SUMMARY_HEADER", "summary_rows"],
    },
    rest="model",
    docs={
        "model": "The FatturaPA invoice model: parties, lines, summaries, withholdings, funds, payments, bodies.",
        "read": "Reading FatturaPA XML (ordinary and simplified) and the SdI notifications.",
        "check": "The checks the SdI rejects most often, and the totals.",
        "describe": "The description of an invoice and the summary table of several.",
    },
)

TOOL_SELECTOR = Split(
    module="engine/agents/tool_choice/tool_selector.py",
    parts={
        "keywords": ["KEYWORD_TOOLS", "KEYWORD_ONLY_TOOLS", "OPTIONAL_KEYWORD_TOOLS", "_COMPILED", "MAX_MATCH_CACHE",
                     "_keyword_matches", "compiled", "keyword_tool_names"],
    },
    rest="selector",
    docs={
        "keywords": "The keyword table of the tools (every language) and the match of a request against it.",
        "selector": "ToolSelector: the core tools, the keyword and semantic extras, the sticky set per chat.",
    },
)

SECURITY_AUDIT = Split(
    module="engine/domains/computing/security/audit.py",
    parts={
        "ports": ["RISKY_PORTS", "NOTED_PORTS", "ALL_INTERFACES", "_is_loopback", "_split_address", "parse_ss",
                  "parse_lsof", "parse_windows_ports", "WINDOWS_PORTS", "_json_list", "listening_ports", "parse_netstat",
                  "EPHEMERAL_UDP", "INFO_PORTS", "_multicast", "check_ports", "_port_fix"],
        "firewall": ["parse_ufw_conf", "parse_ufw_status", "parse_firewall_profiles", "parse_socketfilterfw",
                     "parse_stealth", "check_firewall", "_linux_firewall"],
        "updates": ["parse_apt_periodic", "check_updates"],
        "remote": ["SSHD_DEFAULTS", "parse_sshd_config", "sshd_findings", "check_remote"],
        "encryption": ["_mounts", "lsblk_encryption", "check_encryption"],
        "accounts": ["parse_group_file", "uid_zero", "check_admins", "_admin_count", "SUSPICIOUS_PLACES",
                     "suspicious_command", "parse_desktop_entry", "check_startup"],
    },
    rest="runner",
    docs={
        "runner": "The security audit of this computer: the checks and run_audit().",
        "ports": "Listening ports per operating system and their findings.",
        "firewall": "The firewall state per operating system.",
        "updates": "Automatic updates per operating system.",
        "remote": "Remote access: the SSH server's settings and other remote services.",
        "encryption": "Disk encryption per operating system.",
        "accounts": "Administrator accounts and the programs started at login.",
    },
)

DESTRUCTIVE_EVAL = Split(
    module="engine/security/guards/destructive_eval.py",
    parts={
        "files": ["logger", "_measure", "_expand_targets", "_evaluate_delete", "_evaluate_user_delete", "_display",
                  "_tracked_clean", "_evaluate_find", "_all_ignored", "_find_matches", "_evaluate_truncate",
                  "_evaluate_python_write", "_evaluate_variable_write", "_evaluate_chmod", "_evaluate_dd",
                  "_evaluate_rsync", "_evaluate_overwrite", "_moved_away", "_evaluate_move_away", "_evaluate_inplace"],
        "repos": ["_repo_for", "_status_lines", "_evaluate_git", "_evaluate_push", "_evaluate_sql", "_sqlite_counts"],
        "processes": ["_carlegid_pids", "_process_name", "_evaluate_kill"],
    },
    rest="evaluate",
    docs={
        "evaluate": "Evaluation of the destructive command guard against the real files: evaluate() and assess_*().",
        "files": "Deletes, finds, truncations, overwrites, moves and in-place edits measured on the real files.",
        "repos": "Git and SQL candidates: what a reset, a clean, a push or a DELETE would lose.",
        "processes": "Kill candidates: CarlEgid's own processes and the named targets.",
    },
)

USER_ACTIONS = Split(
    module="engine/memory/user_actions.py",
    parts={
        "detect": ["SHELL_LANGUAGES", "SHELL_STARTS", "HANDOFF_PATTERNS", "HANDOFF", "OBLIGATION", "NOT_DELEGABLE",
                   "CODE_BLOCK", "INLINE_SUDO", "SENTENCE_END", "_command_lines", "_looks_like_shell", "_has_sudo",
                   "_context_before", "_title_from", "detect_handoffs", "REMIND_REQUEST", "TODO_QUESTION",
                   "is_remind_request", "is_todo_question"],
        "checks": ["check_item", "with_detection"],
        "turn": ["_line", "turn_note", "_cached_detection", "after_turn", "due_reminders", "send_due_reminders"],
        "seed": ["VLC_SNAP", "owner_seed_items", "seed_owner_actions"],
    },
    rest="store",
    docs={
        "store": "The to-do items of the user (UserActionStore): statuses, priorities, due dates, cards.",
        "detect": "What in an answer hands a step to the user (a command to run, an obligation), and the requests.",
        "checks": "Whether an item is already done, checked by a safe command inferred from it.",
        "turn": "The to-do note of a turn, the items an answer proposes, and the reminders.",
        "seed": "The owner's first items.",
    },
)

TASK_STORE = Split(
    module="engine/agents/runs/task_store.py",
    parts={
        "store": ["TaskStore", "chat_trace_mode"],
        "recorder": ["TaskRecorder"],
        "resume": ["RESUME_HEADER", "resume_section", "restore_into_loop"],
    },
    rest="common",
    docs={
        "common": "The run record's statuses, limits, schema and the helpers of its entries.",
        "store": "TaskStore: the durable task state and the run records of the chats.",
        "recorder": "TaskRecorder: what a turn's run did, recorded as it happens.",
        "resume": "Resuming an interrupted turn from its saved task state.",
    },
)

MUSICXML = Split(
    module="engine/formats/notation/musicxml.py",
    parts={
        "read": ["_root_of", "_local", "mxl_score_bytes", "is_musicxml_bytes", "read_musicxml", "_text", "_int",
                 "_number", "_alter", "parse_musicxml", "_part_list", "_read_part", "_tab_attributes_of", "_attributes",
                 "_pitch_of", "_add", "_lyrics_of", "_harmony_text", "_accidental_text", "_part_groups"],
        "write": ["_divisions", "_esc", "_clef", "_clef_xml", "_group_xml", "write_musicxml", "_tab_attributes",
                  "_staff_streams", "_part_measures", "_harmony_xml", "_step_alter", "_lyric_xml", "_event_xml",
                  "_shape_xml"],
    },
    rest="common",
    docs={
        "common": "MusicXML limits, beat units, steps and harmony kinds shared by the reader and the writer.",
        "read": "Reading MusicXML (partwise / timewise, .musicxml / .xml / .mxl) into a Score.",
        "write": "Writing a Score as MusicXML (parts, divisions, tablature staves, harmonies, lyrics).",
    },
)

MEASURES = Split(
    module="engine/assistant/personality/measures.py",
    parts={
        "traits": ["_means_of", "profile_similarity", "stability_pairs", "trait_stability", "remember_profile",
                   "trait_history", "trait_drift"],
        "growth": ["periods", "period_length", "_index", "calibration_curve", "_is_correction_input", "efficacy_curve",
                   "corrections_curve", "learning_curve", "notes_curve", "_count_curve", "stage_transitions",
                   "growth_curves"],
        "coherence": ["_level", "coherence"],
        "behaviour": ["behaviour_summary", "total_variation", "behaviour_distance", "compare_logs", "run_script",
                      "ablation"],
        "report": ["DEFINITIONS", "report", "_day", "_number", "_mix", "to_markdown"],
    },
    rest="common",
    docs={
        "common": "The measures' constants, the event kinds they read and the time order of a log.",
        "traits": "Trait stability (ipsative profile correlation), the trait history replayed and its drift.",
        "growth": "The growth curves per period: calibration, efficacy, corrections, learning, stages, notes.",
        "coherence": "Coherence of the body and the affect: reflex rises to fear followed by a negative affect.",
        "behaviour": "Behaviour summaries, their distance (TVD) and the ablation of the accumulated state.",
        "report": "The growth report of the self and its Markdown.",
    },
)

ABC = Split(
    module="engine/formats/notation/abc.py",
    parts={
        "read": ["_TuneReader", "split_tunes", "parse_abc", "read_abc"],
        "write": ["UNIT", "key_text", "_length_text", "_note_text", "_one_line", "write_abc", "_score_directive",
                  "_voice_lines"],
    },
    rest="common",
    docs={
        "common": "ABC notation's limits, patterns, keys, clefs, lengths and the voice state of the reader.",
        "read": "Reading ABC tunes into Scores (_TuneReader: header fields, music lines, bars, lyrics).",
        "write": "Writing a Score as ABC notation.",
    },
)

EPISODES = Split(
    module="engine/assistant/personality/episodes.py",
    parts={
        "recording": ["SEGMENT_GAP_S", "MAX_EVENTS", "MAX_SPAN_S", "NOVELTY", "LEVEL_RELEVANCE", "RELEVANCE",
                      "VALENCE_TAG", "SURPRISE_TAG", "HOBBY_PREFIX", "sanitise", "context_of", "_intensity",
                      "_relevance", "_surprise", "_tags_of", "_new_episode", "_add", "importance_of", "_close",
                      "record_person", "_close_stale", "_fits", "record"],
        "remembering": ["FORGET_THRESHOLD", "RETRIEVAL_THRESHOLD", "DECAY", "UNIT_S", "MIN_AGE_H", "MAX_EXACT_REHEARSALS", "IMPORTANCE_BOOST", "SPREAD_WEIGHT",
                   "MOOD_WEIGHT", "MOOD_CAP", "NEGATIVE_MOOD_CAP", "_age_h", "base_level", "strength", "rehearse",
                   "mood_term", "match_share", "visible_to", "activation", "view_of", "recall"],
        "forgetting": ["MAX_LIVE", "RECENT_K", "SALIENCE_TAU_S", "archive",
                    "rehearse_id", "restore", "archive_by_owner", "_enforce_capacity", "snapshot", "local_parts"],
    },
    rest="common",
    docs={
        "common": "The self's episodes (Episode, EpisodeStore), their kinds, fields and people.",
        "recording": "Recording episodes from the log: segments, importance (surprise, emotion, relevance), tags.",
        "remembering": "Remembering: ACT-R base level, rehearsal, cue match, mood, the episodes a recall returns.",
        "forgetting": "Forgetting into the archive (never deleted), restoring, the capacity and the snapshot.",
    },
)

STATIC_CHECKS = Split(
    module="engine/coding/verification/static_checks.py",
    parts={
        "checker": ["_FileTool", "_ProjectTool", "StaticChecker"],
        "report": ["_verdict", "outcome_findings", "note_for_model"],
        "problems": ["_skipped_path", "builtin_problems", "changed_lines", "on_changed_lines", "diff_problems",
                     "symbol_problems"],
    },
    rest="common",
    docs={
        "common": "The static checks' outcome and the programs they use (ruff, eslint, mypy...).",
        "problems": "The problems of a file: the built-in checks, only those on the changed lines, the new ones.",
        "checker": "StaticChecker: the checks of the files a turn changed, per language and project tool.",
        "report": "The verdict of a check and its findings and note for the model.",
    },
)

CONVERSATION_STORE = Split(
    module="engine/storage/conversation_store.py",
    parts={"store": ["ConversationStore"]},
    rest="rows",
    docs={
        "rows": "Conversation and message rows as dicts, and the per-chat message cache.",
        "store": "ConversationStore: chats, messages, folders and their queries.",
    },
)

PATCH = Split(
    module="engine/tools/files/patch.py",
    parts={
        "tool": ["_Planned", "ApplyPatchTool", "_roll_back"],
        "applying": ["MATCHERS", "MAX_FUZZ", "NEAR_MATCH_LINE_RATIO", "NEAR_MATCH_MARGIN", "NEAR_MATCH_MAX_LINES",
                     "NEAR_MATCH_RATIO", "_indent", "_equal_exact", "_equal_rstrip", "_equal_strip", "Placement", "_free", "_positions",
                     "_pick", "_fuzzed", "_near_match", "locate", "_render", "_hunk_preview", "apply_hunks"],
    },
    rest="parsing",
    docs={
        "parsing": "Unified diffs parsed into file patches and hunks.",
        "applying": "Placing and applying hunks: exact, whitespace-tolerant and near matches.",
        "tool": "apply_patch: every file checked first, written together, rolled back on a failure.",
    },
)

LONG_TERM_MEMORY = Split(
    module="engine/memory/long_term_memory.py",
    parts={"memory": ["LongTermMemory"]},
    rest="helpers",
    docs={
        "helpers": "Long-term memory's text helpers: names, types, review dates, the Markdown mirror's files.",
        "memory": "LongTermMemory: the memories in SQLite, their search, embeddings and Markdown mirror.",
    },
)

APP_CHECK = Split(
    module="engine/coding/verification/app_check.py",
    parts={
        "detect": ["AppSpec", "_join", "configured_app", "_node_app", "_python_app", "_static_app", "static_file_spec",
                   "detect_app", "is_frontend_file"],
        "launch": ["free_port", "RunningApp", "Launcher", "terminate", "launch_local", "sandboxed_launcher", "_answers",
                   "printed_urls", "wait_until_ready"],
        "browser": ["BrowserUnavailable", "PageReport", "_origin", "same_origin", "_Cdp", "_devtools_url",
                    "_exception_text", "_console_text", "inspect_page"],
        "run": ["AppCheckResult", "run_app_check"],
    },
    rest="common",
    docs={
        "common": "The app check's limits and patterns.",
        "detect": "Which app a project has and how it starts (configured, Node, Python, a static page).",
        "launch": "Starting the app on a free port (in the sandbox when asked) and waiting until it answers.",
        "browser": "The page in a headless browser over CDP: console errors, exceptions, failed requests, a screenshot.",
        "run": "run_app_check: detect, launch, inspect and report.",
    },
)

STRATEGY_BUDGET = Split(
    module="engine/agents/strategy/strategy_budget.py",
    parts={
        "speeds": ["_ram_gb", "machine_key", "_ema", "SpeedStore", "store_for", "forget_stores", "Speeds"],
        "budget": ["simple_task", "_CallObserver", "TurnBudget"],
        "turn": ["current_machine", "_gpu_total_mb", "start_turn", "finish_turn", "gate"],
    },
    rest="common",
    docs={
        "common": "The time budget's modes and limits.",
        "speeds": "The measured speeds of each strategy per model and machine (SpeedStore, Speeds).",
        "budget": "TurnBudget: what a turn may still afford from its measured speeds.",
        "turn": "The budget of a turn: started with its machine, finished, and asked by the loop (gate).",
    },
)

CORRECTION_LEARNER = Split(
    module="engine/memory/correction_learner.py",
    parts={
        "signals": ["CorrectionSignal", "_sentences", "clean_user_text", "detect_correction", "proposal_text",
                    "heuristic_rule"],
        "rules": ["EVENT_TYPE", "LearnedRule", "rule_origin", "feedback_content", "find_similar_feedback", "save_feedback",
                  "parse_rule"],
        "learner": ["PROPOSAL_NOTICE", "_Job", "implicit_mode", "CorrectionLearner", "_similar_rules_text", "_previous_assistant"],
        "proposals": ["ProposalError", "confirm_rule_proposal", "dismiss_proposal"],
    },
    rest="common",
    docs={
        "common": "The correction learner's patterns and limits.",
        "signals": "A correction in the user's words, and the rule it may state.",
        "rules": "Learned rules as feedback memories: their text, origin, similar ones, saving.",
        "learner": "CorrectionLearner: corrections turned into rule proposals after the turn.",
        "proposals": "The user's answer to a rule proposal: confirmed or dismissed.",
    },
)

PACKAGES = Split(
    module="engine/integrations/packages.py",
    parts={
        "handlers": ["KindHandler", "FolderHandler", "SavedPromptHandler", "SkillHandler", "SkillFolderHandler",
                     "McpHandler", "_json_object", "_template_values", "HANDLERS", "KINDS"],
        "build": ["register_handler", "exportable", "_sorted_requires", "build_package", "read_package"],
        "installing": ["review", "_PendingReview", "PackageReviews", "install"],
    },
    rest="common",
    docs={
        "common": "CarlEgid packages: names, front matter and the requirements of an item.",
        "handlers": "One handler per kind of item (folders, saved prompts, skills, skill folders, MCP servers).",
        "build": "Building a package of the user's items and reading one back.",
        "installing": "Reviewing a package before it is installed, and installing it.",
    },
)

FRAMEWORKS = Split(
    module="engine/coding/verification/frameworks.py",
    parts={
        "detection": ["python_can_import", "_package_json", "_node_bin", "js_test_files", "detect_framework",
                   "_detection_key", "detect", "_detect", "no_framework_reason", "_detect_core",
                   "configured_command", "python_env"],
        "plan": ["plan_run"],
        "parse": ["parse_outcome", "_essential", "pytest_id", "parse_junit", "parse_unittest", "parse_tap",
                  "parse_jest_json", "go_package_dir", "parse_go_json", "parse_cargo", "tool_outcome"],
        "cargo": ["_cargo_manifest", "cargo_targets", "cargo_selection"],
    },
    rest="common",
    docs={
        "common": "Test frameworks, planned runs and their outcomes.",
        "detection": "Which test framework a project uses, and the configured command.",
        "plan": "The command line of a test run for a framework.",
        "parse": "Outcomes parsed from JUnit, unittest, TAP, Jest, go test and cargo output.",
        "cargo": "Rust workspaces: the cargo targets and the packages a run selects.",
    },
)

MUTATION = Split(
    module="engine/coding/verification/mutation.py",
    parts={
        "py_sites": ["_segment", "_short", "_docstring_ids", "_sites", "_empty_like", "_apply", "_segment_unparsed",
                     "python_mutants"],
        "js_sites": ["js_code_spans", "js_mutants"],
        "tester": ["mutants_for", "MutationTester"],
    },
    rest="common",
    docs={
        "common": "Mutants and the mutation report.",
        "py_sites": "Python mutants: the mutation sites on the changed lines and each mutant's code.",
        "js_sites": "JavaScript mutants: the code spans outside strings and comments, and the mutants.",
        "tester": "MutationTester: the mutants of a change run against the tests.",
    },
)

PYTHON_DEV = Split(
    module="engine/tools/code/python_dev.py",
    parts={
        "dev_tool": ["PythonDevTool"],
        "solutions": ["solution_service", "SolutionSearchTool", "_unescape", "PACK_TOOLS"],
    },
    rest="common",
    docs={
        "common": "The Python tools' settings, paths and output helpers.",
        "dev_tool": "python_dev: environments, packages, linters, type checks and profiling of a Python project.",
        "solutions": "solution_search: Stack Overflow, GitHub issues, PyPI and the docs for an error.",
    },
)

ARENA_RUNNER = Split(
    module="engine/agents/specialists/arena_runner.py",
    parts={
        "worktrees": ["IsolatedServices", "worktree_manager", "isolated_task", "write_changes", "drop_bytecode",
                      "rebase_changes", "_work_context"],
        "scoring": ["parse_test_counts", "run_worktree_tests", "score_reproduction", "judge_attempt", "lint_changes",
                    "score_worktree", "generated_tests", "cross_validate", "critic_model", "critic_rate", "_facts",
                    "pairwise_judge", "pick_reason"],
        "running": ["clamp_attempts", "run_attempt", "verify_and_pick", "run_arena", "run_isolated_delegation",
                    "describe_attempt", "arena_summary"],
    },
    rest="common",
    docs={
        "common": "The Arena's limits and prompts.",
        "worktrees": "Each attempt in its own git worktree with isolated services.",
        "scoring": "Scoring attempts: tests, reproduction, lint, cross-validation, the critic and the pairwise judge.",
        "running": "run_arena: the attempts run, verified and the best one picked; their summary.",
    },
)

MUSICIAN_FILES_TOOLS = Split(
    module="engine/tools/media/musician_files.py",
    parts={
        "create_chord_sheet": ["CreateChordSheetTool"],
        "convert_tablature": ["_formats", "ConvertTablatureTool"],
        "create_daw_project": ["CreateDawProjectTool"],
        "previews": ["_diagram_png", "short_description", "inspect_music_file", "_inspect_chordpro", "_inspect_tab",
                     "_inspect_daw"],
    },
    rest="common",
    docs={
        "common": "The musician-file tools' settings, names and file readers.",
        "create_chord_sheet": "create_chord_sheet: a ChordPro song as a chord sheet (PDF, text, diagrams).",
        "convert_tablature": "convert_tablature: a tablature to other formats.",
        "create_daw_project": "create_daw_project: a DAW project from a JSON description.",
        "previews": "Inspecting a musician file: its description and its chord-diagram preview.",
    },
)

MEMORY_PLANNER = Split(
    module="engine/llm/residency/memory_planner.py",
    parts={"planner": ["MemoryPlanner"]},
    rest="policy",
    docs={
        "policy": "The memory planner's limits, the Ollama settings it reads and the context policy.",
        "planner": "MemoryPlanner: the context window and GPU layers of every model call, from measurements.",
    },
)

EDITOR_REVIEW = Split(
    module="engine/integrations/editor_review.py",
    parts={
        "hunks": ["split_lines", "fnv1a", "hunk_id", "compute_hunks", "revert_hunk"],
        "notes": ["_state_file", "_load", "_save", "_point_key", "add_note", "pending_notes", "take_review_notes",
                  "forget_conversation"],
        "review_changes": ["_code_root", "_relative", "_read_exact", "_points", "_point", "_files_of", "_file_entry",
                           "changes", "_target", "accept", "_kept_note", "_write", "_snippet", "_hunk_note", "reject",
                           "reject_all", "undo_turn"],
        "verification_view": ["severity_of", "_line", "_turns", "_cards", "latest_verification",
                              "diagnostics_from_card", "diagnostics", "split_test_id", "evidence"],
    },
    rest="common",
    docs={
        "common": "The editor review's errors and limits.",
        "hunks": "The hunks of a change and reverting one.",
        "notes": "The review notes the editor leaves for the next turn.",
        "review_changes": "The changes of a turn in the editor: accepted, rejected or undone, by file or hunk.",
        "verification_view": "The latest verification of a chat as editor diagnostics and test evidence.",
    },
)

SOCIAL = Split(
    module="engine/assistant/personality/social.py",
    parts={
        "updates": ["_is_correction", "_rating", "_contact", "_accept_repair", "_promise", "_fact", "_cue", "_report",
                    "step"],
        "views": ["_usual_gap_h", "_current_cue", "relationship", "separation", "distress", "candidate_lines",
                  "snapshot"],
    },
    rest="common",
    docs={
        "common": "The self's relationships: the people, their records, strength and trust.",
        "updates": "A relationship updated from the log: contacts, repairs, promises, facts, cues.",
        "views": "What the self knows of a relationship: separation, distress, its note lines and snapshot.",
    },
)

SPLITS: dict[str, Split] = {
    "settings": SETTINGS,
    "extractors": EXTRACTORS,
    "localization": LOCALIZATION,
    "ripple": RIPPLE,
    "sandbox": SANDBOX,
    "llamacpp": LLAMACPP,
    "bank": BANK,
    "document_loaders": DOCUMENT_LOADERS,
    "kicad": KICAD,
    "docx_revisions": DOCX_REVISIONS,
    "svg": SVG,
    "context_builder": CONTEXT_BUILDER,
    "signature_watch": SIGNATURE_WATCH,
    "physics_theory": PHYSICS_THEORY,
    "impact": IMPACT,
    "orbits": ORBITS,
    "fritzing_writer": FRITZING_WRITER,
    "dxf": DXF,
    "mermaid": MERMAID,
    "pdf_redaction": PDF_REDACTION,
    "fatturapa": FATTURAPA,
    "tool_selector": TOOL_SELECTOR,
    "security_audit": SECURITY_AUDIT,
    "destructive_eval": DESTRUCTIVE_EVAL,
    "user_actions": USER_ACTIONS,
    "task_store": TASK_STORE,
    "musicxml": MUSICXML,
    "measures": MEASURES,
    "abc": ABC,
    "episodes": EPISODES,
    "static_checks": STATIC_CHECKS,
    "conversation_store": CONVERSATION_STORE,
    "patch": PATCH,
    "long_term_memory": LONG_TERM_MEMORY,
    "app_check": APP_CHECK,
    "strategy_budget": STRATEGY_BUDGET,
    "correction_learner": CORRECTION_LEARNER,
    "packages": PACKAGES,
    "frameworks": FRAMEWORKS,
    "mutation": MUTATION,
    "python_dev": PYTHON_DEV,
    "arena_runner": ARENA_RUNNER,
    "musician_files_tools": MUSICIAN_FILES_TOOLS,
    "memory_planner": MEMORY_PLANNER,
    "editor_review": EDITOR_REVIEW,
    "social": SOCIAL,
}

# Tools modules split by split_module.tools_spec (one module per tool class); all audited clean in the rehearsal
TOOL_SPLITS: list[str] = [
    "engine/domains/arts/film/tools.py",
    "engine/domains/arts/graphics/tools.py",
    "engine/domains/arts/music/tools.py",
    "engine/domains/engineering/electronics/tools.py",
    "engine/domains/engineering/fabrication/tools.py",
    "engine/domains/everyday/garmin/tools.py",
    "engine/domains/everyday/homeassistant/tools.py",
    "engine/domains/humanities/social_science/tools.py",
    "engine/domains/science/academic/tools.py",
    "engine/domains/science/mlresearch/tools.py",
]
