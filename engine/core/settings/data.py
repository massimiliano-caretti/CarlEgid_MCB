"""The user's data: memory, knowledge index, backups, batch jobs."""

from __future__ import annotations

from dataclasses import dataclass




@dataclass
class BackupSettings:
    """Backups of data/ (engine/maintenance/backup_manager.py); encrypted with a passphrase kept OUTSIDE the data folder."""
    encrypt: bool = False
    passphrase_env_var: str = "CARLEGID_BACKUP_PASSPHRASE"   # the passphrase from this environment variable...
    passphrase_file: str = ""                                # ...or from this file (e.g. ~/.config/carlegid/backup.key)
    # Every store of data/ by the manifest (engine/maintenance/backup_manifest.py: MCP configuration, skills,
    # domain records; credentials only in an encrypted archive); false = chats, memories and four JSON files as before
    all_stores: bool = True


@dataclass
class MemorySettings:
    embedding_model: str = "bge-m3"
    # An OpenAI-compatible /v1/embeddings server (llama.cpp `llama-server --embeddings`) serving embedding_model, for
    # models the installed Ollama cannot load (engine/llm/backends/embedding_prompts.py). "" = Ollama, as before
    embedding_server: str = ""
    auto_extract: bool = True
    learn_corrections: bool = True        # corrections / lasting preferences of the user -> feedback memories
    # Implicit corrections (revert, undo, discarded plan, "no, not like that" without "from now on"): propose | off
    implicit_corrections: str = "propose"
    proposal_expiry_days: float = 7       # rule / knowledge proposals not confirmed by then expire
    label_meanings: bool = False          # R25.7 (memory/label_meanings.py): a label you define ("by 'light version' I mean ...") is proposed as its agreed meaning, in the open project; a new definition revises it; saved only when you confirm
    user_actions: bool = True             # "To do for you": the user's own to-do list (memory/user_actions.py)
    user_action_detection: str = "propose"  # hand-offs found in the answers: propose | off
    # "Remind me now and then that ..." (memory/user_actions/asked.py): hours between two reminders of the same item
    # ("every day" / "every week" said in the message win)
    user_action_remind_hours: float = 6
    recall_top_k: int = 6
    min_similarity: float = 0.45
    summary_model: str = "qwen3.5:4b"
    # A short status in the chat when older messages leave the window into the summary at the start of a turn (shown
    # once per fold, never sent to the model)
    fold_notice: bool = True
    # PERF-1b: the summary prepared after a turn for the next cut is predicted as the next turn start will cut (a new
    # request after the answer, the past turn's note dropped, the session index's room): fewer prepared summaries thrown
    # away, but a turn may then see a different summary than with false (off: the prediction as before)
    next_cut_with_request: bool = False
    # RG-5 (engine/memory/long_term_memory/files.py): every memory also a Markdown file in the account's folder, edited
    # by hand in any editor (a lazy check when the memories are used, never a thread at start-up); false = no files
    memory_files: bool = False
    memory_files_debounce_s: float = 1.0
    # Review date of new memories (days; 0 = never): facts (project / reference), preferences and feedback rules.
    # Identity facts get no review date. Overdue memories are flagged in the memory panel (Keep / Delete).
    review_days_fact: float = 180
    review_days_feedback: float = 365
    # Instruction file of the owner on disk, read besides the "Permanent instructions" of the memory panel (owner's
    # chats only; its "@path" imports stay inside its folder). "" = none; a missing file changes nothing
    user_instructions_file: str = "~/.carlegid/CarlEgid.md"
    # Claude Code's user-level instructions, read after it when agent.read_claude_home is on (owner only; "" = none)
    claude_instructions_file: str = "~/.claude/CLAUDE.md"
    # "Remember where I put this": with the camera on, the remember_where / recall_where tools save the frame with the
    # vision model's description, the time and (owner, location lookup on) the approximate place as a memory with a
    # photo (images in <data_dir>/memory_photos). On by default; off: the tools are not registered and the prompts
    # stay unchanged
    photo_memories: bool = True
    # "Picking up where you left off" in the morning briefing (engine/assistant/personal/pick_up.py): up to 5 cards from recent
    # chats, open to-dos, interrupted work and memory interests, with thumbs up/down. On by default; off = the
    # briefing without that section
    briefing_pick_up: bool = True
    # The memory extractor never stores what the ASSISTANT says about itself (its alertness, feelings, body, sleep,
    # where the computer seems to be) as a fact about the user (engine/memory/self_statements.py, the fix of
    # 2026-10-15): a deterministic check before saving, no prompt change. false = every extracted item saved as before
    skip_self_statements: bool = True
    # ...nor its own ANSWER to a question of the user as a fact (engine/memory/answer_claims.py, 2026-11-17: a "who
    # is ...?" answered wrongly from nothing, saved, then told the next day). false = saved as before
    skip_answer_claims: bool = True
    # ...nor a fact whose names only the assistant's words hold ("your project at <a place>?" became "the user
    # works at <the place>", 2026-11-17; engine/memory/plan_dates.py names_from_answer). false = saved as before
    skip_answer_names: bool = True
    # Dated plans keep their dates (engine/memory/plan_dates.py, 2026-11-24): the extraction prompt's rule, the dates an
    # extracted item lost written back from the user's message, "a plan, <dates>: not begun yet" in the memory index and
    # the memories of a turn, the index's rule that a plan not begun is never the present and the person's work comes
    # only from the memories, and memories marked superseded left out. false = prompts and memories as before
    plan_dates: bool = True
    # ...and the same rule written in the extraction prompt (the assistant's self-statements and an IP-based place are
    # never facts about the user). A prompt change: false = the extraction prompt as before
    self_statement_rule: bool = False
    # Retired 2026-12-07 (CarlEgid has no persons): the legacy profile names were never saved as the user's friend,
    # partner or relative (engine/memory/person_memories.py, a check before saving). Off; true = the check as before
    skip_persons_as_relations: bool = False
    # Retired 2026-12-07: ...and those names written in the extraction prompt. Off; true = the prompt as before
    persons_rule: bool = False
    # "casa di X" / "X's home" in the user's message: an extracted "near X" becomes "near X's home" (X stays a person,
    # never a place) and the extraction prompt says so (engine/memory/home_place.py; before 2026-12-07 part of the
    # persons check). false = items saved as written and no such line in the prompt
    home_place: bool = True
    # A request naming a day (domani, venerdì, tra 3 giorni: engine/memory/date_words.py) searches with the absolute
    # date added and brings the memories that write it. false = the search as before
    dated_recall: bool = True
    # The "Upcoming" line of the time orientation: dated plans and calendar events of the next 7 days, computed by code
    # (engine/memory/upcoming.py). false = no line
    upcoming_line: bool = True
    # The extractor refuses placeholder names, its prompt's own example, a memory holding the list of known memories
    # and one-word junk (memory_extractor.junk_reason). false = saved as before
    skip_junk: bool = True
    # A confirmed "Giulia (non Gïulia)" wins over the older spelling in the memories shown to the model; the stored
    # memories do not change (engine/memory/name_corrections.py). false = shown as written
    name_corrections: bool = True
    # The memories section of the prompt labels a memory's type in words ("[about the user]" instead of "[user]",
    # which reads as "said by the user"). A prompt change: false = the labels as before
    labelled_types: bool = False
    # The memory index and the memories section say that the memories' names and [labels] are internal, never written
    # in an answer (an answer cited "[user-interest-orchestral-compositions]", 2026-10-16). A prompt change: false = as
    # before
    names_rule: bool = False
    # ...and the final answer of a personal chat turn loses the exact memory names and [type] labels this turn's prompt
    # gave it (engine/memory/answer_names.py: deterministic, never other bracketed text such as a web citation [1]).
    # false = the answers as before
    strip_names: bool = False
    # SG-8 (engine/memory/reference_checks): a file, function, setting, program or local address a recalled memory names
    # is checked before the memory reaches the model; a stale one is marked "[stale: ...]" where it is written (the
    # owner's turns only) and offered in the memory panel (Update / Delete / Ignore). false = the memories as before
    reference_checks: bool = True
    # EV-4 (engine/memory/memory_dating.py): a memory past the day the user said it holds until is left out of the
    # turn's memories and of the index (the panel keeps it), a fact stated more than 90 days ago is labelled "as of
    # <day>", and a request naming a past period ("in May") also gets what a recalled memory said then. The dates are
    # recorded anyway. A prompt change: false = the memories as before
    dated_memory: bool = False


@dataclass
class KnowledgeSettings:
    """Private-document search (engine/knowledge/): retrieval, reranking, OCR, grounding of document answers."""
    contextual_headers: bool = True          # title / section path / date prepended to every chunk before embedding
    # auto (the first available: llamacpp, local, ollama) | llamacpp | local | ollama (only that one) | off
    reranker: str = "auto"
    # "" = detect (a reranker GGUF in paths.models_dir / the Hub cache, a bge-reranker / cross-encoder on disk, or an
    # Ollama *rerank* model); a .gguf path (or a folder holding one) = that GGUF on llama-server
    reranker_model: str = ""
    rerank_candidates: int = 24              # fused candidates the cross-encoder reorders
    # The reranker's own llama-server --reranking (engine/knowledge/reranker_server.py): started at the first rerank,
    # never with the engine
    reranker_gpu_layers: int = 0             # 0 = CPU only (the GPUs hidden: never the chat model's VRAM); -1 = all
    reranker_threads: int = 0                # 0 = min(8, half of the logical CPUs)
    reranker_context: int = 4096             # tokens: one slot of 2048 per (question, excerpt) pair, 2 slots
    reranker_idle_s: float = 300             # stopped after this much time without a rerank (0 = with the engine)
    # Seconds a rerank on it may take: once its speed is measured, only the first candidates that fit (at least 4);
    # a request over 3x this (15 s at least) keeps the fused order, and a search waits that long at most for the
    # server's start (then the fused order; it goes on starting for the next search). 0 = every candidate, no budget
    reranker_budget_s: float = 5
    ocr: str = "auto"                        # auto (Tesseract, else the vision model) | tesseract | vision | granite_docling | off
    pdf_extractor: str = "auto"              # FEAT-22: auto | pypdf | pdftotext | docling | granite_docling (documents/pdf.py)
    # Granite-Docling v2 (engine/knowledge/granite_docling.py) for hard documents: auto (pdf_extractor and ocr) reads
    # the poor or scanned pages with it first; false = auto as before
    granite_docling: bool = False
    granite_docling_python: str = ""         # carlegid_media interpreter; "" = ~/miniforge3/envs/carlegid_media/bin/python
    granite_docling_model: str = ""          # "" = <paths.models_dir>/granite-docling-v2-500m (never downloaded)
    granite_docling_device: str = "auto"     # auto (the GPU with 3 GB free beside the chat model's plan, else the CPU) | cpu | cuda
    granite_docling_max_new_tokens: int = 4096   # cap on the DocLang tokens of one page
    granite_docling_gpu_budget_mb: float = 2500  # its CUDA memory cap on the GPU (+ ~500 MB of CUDA context)
    granite_docling_gpu_idle_s: float = 120      # on the GPU it stops after this long unused (0 = its usual idle time)
    ocr_images: bool = True                  # index images of documents (photos, scans) through OCR
    ocr_max_pages: int = 50                  # scanned pages read per PDF
    ocr_vision_pages_per_run: int = 40       # pages the vision model reads per indexing run (the rest: next run)
    query_decomposition: str = "auto"        # auto (multi-part questions only) | off
    decomposition_model: str = ""            # small model for the split ("" = ollama.title_model); never evicts
    grounding_check: bool = True             # document answers: sentences not backed by an excerpt are flagged
    neighbour_chunks: int = 1                # search_documents: chunks before/after each excerpt added while the output fits
    whole_document_chars: int = 32000        # read_document (FEAT-6): characters of one document per call, the rest by `start`
    whole_small_document_chars: int = 6000   # FEAT-6: a collection's "whole small documents": a document up to this long goes
    whole_documents_total_chars: int = 24000  # whole into the automatic document context, all of them together at most this
    grounding_regenerate: bool = False       # unsupported sentences found: one more call rewrites the answer (delivered after it)
    # RAG-NLI (engine/knowledge/claim_nli.py): the document check also reads each sentence with its closest excerpt
    # sentences through a multilingual NLI model on the CPU; a contradicted one is flagged too, never a flag removed.
    # false = the check as before
    claim_nli: bool = False
    claim_nli_model: str = ""                # "" = <paths.models_dir>/mDeBERTa-v3-base-xnli-multilingual (never downloaded)
    claim_nli_python: str = ""               # "" = ~/miniforge3/envs/carlegid_media/bin/python (torch + transformers)
    # EV-5 (engine/knowledge/value_conflicts.py): two retrieved excerpts giving different values for the same subject are
    # named together, with their sources, after the excerpts (units converted, periods and document dates checked, no
    # model; unresolved stays unresolved). A prompt change: false = the excerpts as before
    value_conflicts: bool = False
    # Document connectors synced into the index (PC-4.5, engine/knowledge/connector_source.py): a remote file larger
    # than this is not copied (the indexer's own limit is 15 MB); one sync downloads at most this much (the rest at
    # the next one); at most this many items of one source are mirrored
    connector_max_file_mb: float = 15
    connector_max_sync_mb: float = 500
    connector_max_items: int = 5000
    # FEAT-22 (engine/knowledge/vector_stores/): collections may be kept in PostgreSQL + pgvector through a helper in
    # its own venv, copied there after each indexing and searched there (any failure: the local index answers).
    # false = every collection in the local index, as before
    pgvector: bool = False
    vector_store: str = "local"              # local | pgvector: the store of the collections that do not choose one
    pgvector_dsn: str = ""                   # "" = postgresql://carlegid@127.0.0.1:8805/carlegid; never a password here
    pgvector_password_file: str = ""         # "" = <data>/pgvector/password (mode 600)
    pgvector_python: str = ""                # "" = ~/.local/opt/carlegid-pg/bin/python (psycopg + pgvector)
    pgvector_ef_search: int = 200            # HNSW candidates walked per search (recall@40 0.993 at 10k, 0.9996 at 50k)
    pgvector_exact_below: int = 2000         # a namespace up to this many records is scanned exactly (recall 1)


@dataclass
class StorageSettings:
    """Where the chats and the Entity's data are kept (the data folder; engine/core/persons.py for the rollback)."""
    # Retired, read by nothing: the chat spaces are gone (every chat is in the main file); kept so an older local
    # settings file that sets it still loads; removed in a later version
    chat_spaces: bool = False
    # The legacy person profiles (engine/core/legacy_ids.py, persons.py): false = only the Entity, CarlEgid, in the
    # data folder itself (no card, body or studies read, nothing moved); true = read as before (the rollback)
    legacy_persons: bool = False


@dataclass
class BatchJobSettings:
    """Nightly batch jobs (engine/assistant/scheduler/batch_jobs.py): "process this folder tonight"."""
    window: str = "01:00-06:00"             # local hours when the jobs may run (may cross midnight, e.g. 22:00-06:00)
    model: str = ""                          # "" = ollama.default_model (the resident model is used when it would evict)
    max_files: int = 500                     # files selected per job
    max_chars_per_file: int = 24000          # text of each file given to the model (longer files are cut)
    max_parts_per_file: int = 1              # > 1: a longer file is processed in up to this many parts (batch_parts.py)
    check_interval_s: float = 60             # how often the scheduler looks for work
