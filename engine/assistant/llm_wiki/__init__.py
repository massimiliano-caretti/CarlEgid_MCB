"""
The LLM Wiki (TODO_LIST LW1, docs/LLM_WIKI.md): a knowledge base of plain markdown that the model writes and the
wiki's own code keeps honest. One package, one switch (llm_wiki.enabled, off by default):

  pages.py        the file format: a YAML record + markdown, slugs, [[links]], content hashes
  store.py        one wiki: immutable sources (new versions, never edits), pages with provenance and revisions,
                  their history, answers filed back as pages
  catalogue.py    index.md (rebuilt) and log.md (append only)
  search.py       the in-memory BM25 index of the pages (the chat archive's, engine/agents/virtual_context)
  claims.py       the dated / counted claims a page states, compared without a model
  check.py        the health check: contradictions, gaps, orphans, stale, altered, unsourced, drift, old
  schema_text.py  the SCHEMA.md a new wiki starts with
  layout.py       where each wiki lives (the owner's, an account's) and the one Wiki object per folder
  tools/          wiki_read, wiki_search, wiki_add, wiki_check (canonical tool model)
  register.py     the registry and `carlegid mcp-serve` wiring, only when on

The wiki never calls a model: the model that writes is the caller of wiki_add, named on every page it writes.
"""
