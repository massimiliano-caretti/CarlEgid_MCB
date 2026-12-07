# The LLM Wiki (TODO_LIST LW1)

A knowledge base of plain markdown files that a model writes and CarlEgid's own code keeps honest. It is a module
of its own (`engine/assistant/llm_wiki/`, one switch: `llm_wiki.enabled`, off by default) and is reachable as MCP
tools through `carlegid mcp-serve`, so CarlEgid, its agents and any MCP client read and write the same pages.

Status: built OFF (G:001.02xx, branch `lw1-llm-wiki`). Off, nothing is imported, registered, offered or written:
the tool registry, the keyword offers, the prompts and the MCP server's tool list are unchanged.

## 1. Research

Sources read on 2026-11-14 (web search and fetch):

- The idea file: A. Karpathy, "LLM Wiki", GitHub gist 442a6bf555914893e9891c11519de94f (4 April 2026). Three
  layers: raw sources (immutable, the truth), a wiki of model-written markdown pages (summaries, entities,
  concepts, comparisons, an overview), and a schema file of conventions refined by the human and the model. Three
  operations: ingest (one source touches 10-15 pages, an index and a log updated), query (answer from the pages,
  with citations; good answers filed back as pages), lint (contradictions, stale claims, orphans, concepts named
  but not written, missing cross-references, gaps). The index file is said to work up to "~100 sources, ~hundreds
  of pages"; beyond that a search tool (BM25 / vectors) is suggested. It is deliberately abstract: no code.
- P. Laban, T. Schnabel, J. Neville, "LLMs Corrupt Your Documents When You Delegate", arXiv:2604.15597 (April
  2026), read through the summary at dev.classmethod.jp ("llm-knowledge-base-document-corruption-revisit"). On
  DELEGATE-52 (52 domains, 2-5k-token documents, repeated edit round trips) errors were sparse but severe and
  compounded: after 20 interactions about 25% of documents were corrupted; reconstruction fell from 94-97% at 2
  rounds to 71-81% at 20; longer documents degraded faster (GPT 5.4: 91% at 1k tokens, 60% at 10k); tool use did
  not help. The summary's mitigations: periodic rebuilds from the raw sources, a limit on write-backs, round-trip
  regression checks.
- Practitioner and forum critiques (mpt.solutions "what broke when I ran it at real scale", aksel.mataroa.blog,
  Hacker News item 47640875, a Medium piece "LLM Wiki is a bad idea"): the wiki compounds staleness as well as
  knowledge and has no check against its own past (a drift linter was the fix); a summary of a summary drifts
  (second-order errors); one model compiling, maintaining and querying is a closed loop where an error persists
  ("frozen errors"); index.md stops fitting the context at a few hundred pages; keeping consistency when sources
  disagree is acknowledged and not solved; the result depends on which model wrote what, and two runs differ
  (nondeterminism).

What this means for the design (each limit and what answers it here):

| Known limit | Answer in CarlEgid |
|---|---|
| Summary drift (rewrites of rewrites) | every page records its revision; `wiki_check` flags pages rewritten more than `rewrite_limit` times (drift) and pages resting only on other pages (unsourced); the conventions say: write from the sources, not from an earlier summary |
| Frozen errors (a wrong claim repeated, never traced) | provenance is required: a page names the source ids (with their content hash) or the pages (with their revision) it rests on, and the model and author that wrote it; the deterministic contradiction check compares dated / counted claims across pages; earlier revisions are kept to compare and restore |
| Stale pages | sources are never edited: a changed document is a new version (`name~2`); a page citing an older version, or a page revised after it was cited, is stale; a source file edited by hand no longer matches its hash (altered) |
| Nondeterminism | the wiki calls a model only for a rebuild the caller asks for; writes, search and check are deterministic code, so the same wiki gives the same report; who wrote what with which model is on every page; `expected_revision` refuses a rewrite of a page another writer changed meanwhile |
| index.md does not scale | the index is a catalogue for people; the model searches with BM25 (`wiki_search`), measured at 2000 pages below |
| Silent corruption by long edits | `max_page_chars` keeps pages short (split into concept pages); the history keeps the earlier revisions so a corrupted rewrite can be undone; a drifted page is rebuilt from its sources only (section 5b) |

Original, not copied: the idea file is a pattern written for an agent to implement; nothing here is taken from
another implementation. Names (sources / pages / history, provenance records, `wiki_*` tools, the check sections),
the record format and the checks are CarlEgid's own.

## 2. Pieces of CarlEgid reused

- The canonical tool model (docs/TOOL_MODEL.md): four tools, one per file, `input_schema` + declared
  `ToolAnnotations`, read through `Tool.definition()`; the strict argument check, the permission path and the audit
  are the agent loop's own.
- The MCP server side (`engine/integrations/mcp_server.exposed_tools`): with the wiki on, its tools join the list
  `carlegid mcp-serve` offers; calls go through the same `run_call` permission path, strict check and audit.
- The BM25 index of the chat archive (`engine/agents/virtual_context/index.py`: `Bm25Index`, the code-aware
  `tokenize` port). The knowledge index (`engine/knowledge`) was considered and not used: it is per user, chunked,
  embedding-based and SQLite-backed, built for documents; the wiki's pages are short, whole and rewritten often, so
  an in-memory BM25 with tombstones is cheaper and needs no model.
- The one corrections registry (`engine/assistant/corrections/registry.py`): with `llm_wiki.record_corrections` on,
  each contradiction `wiki_check` finds is counted as kind `wiki_contradiction`, source `wiki` (no text).
- The keyword offers of the tool selector (as the home-safety tools): the four tools are offered when a request
  names the wiki, in the interface languages.

## 3. Storage

One folder per wiki: `<data>/llm_wiki/main` (the owner's, also the one `carlegid mcp-serve` serves, since its calls
run in the owner's chat) and `<data>/llm_wiki/users/<account id>` for another account when `llm_wiki.user_wikis`
is on. Network turns of another account never reach the owner's wiki.

    SCHEMA.md            the conventions, written once, then the owner's (never rewritten)
    sources/<id>.md      a YAML record (title, origin, url, sha256, chars, version, added_at / added_by,
                         replaces) + the text as read; created with O_EXCL, never overwritten
    pages/<slug>.md      a YAML record (title, kind, summary, sources [{id, sha256}], pages [{slug, revision}],
                         revision, created {model, by, at}, written {model, by, at}) + the markdown body
    history/<slug>/NNNNN.md   the earlier revisions (the newest `history_keep`)
    index.md             the catalogue, one line per page by kind (rebuilt on every write)
    log.md               "date | event | name | by | detail", append only

Page kinds: summary, concept, entity, answer, overview, note. A page links a subject as `[[Its title]]`; a fact
other pages may contradict goes in a `## Facts` section as `- attribute: value` (or `- [[Subject]] attribute:
value`). Every operation runs under the wiki's lock in a worker thread (`asyncio.to_thread`).

## 4. Operations and tools

| Tool | Does | Hints |
|---|---|---|
| `wiki_read` | a page with its record (or an earlier revision), a source (`source:<id>`), `SCHEMA`, `index`, `log` | readOnly, idempotent, openWorld false |
| `wiki_search` | BM25 over titles (weight 3) and bodies; kind filter | readOnly, idempotent, openWorld false |
| `wiki_add` | `kind: source` keeps a text (same text = same source, changed = new version); other kinds write or revise a page (provenance required, `expected_revision` for rewrites); `kind: answer` files an answer under its question; `kind: rebuild` rewrites a page from its sources (section 5b) | destructive false, idempotent false, openWorld false |
| `wiki_check` | the health check (below) | readOnly, idempotent, openWorld false |

Model-written pages: the summary and concept writing that needs a model is done by the agent that calls
`wiki_add` (CarlEgid's turn, an agent's turn, an MCP client); the wiki records `model` (the turn's model,
or the one the caller names) and `by` (author / agent / account). There is no background model call: the one model
call of the wiki is a rebuild that a caller asks for (section 5b).

Scoping: the owner's turns (and `carlegid mcp-serve`, which runs in the owner's chat) use `main`; another account
gets its own wiki only with `llm_wiki.user_wikis`; otherwise the tools refuse with the reason. Default permissions
(set only when on, a policy in `agent.permissions` wins): all four `auto` (wiki_add only adds files inside the
wiki's folder, and a revision keeps the earlier one).

## 5. Check

Deterministic, no model (`check.py`, `claims.py`):

- contradictions: claims (subject, attribute, value) from Facts lines and from prose sentences naming one subject
  with a dated or counted verb (born, died, founded, published, released, population, in the interface languages
  the vocabulary covers); two pages disagree when their years differ (1809 and 1809-02-12 agree), their numbers
  are more than 1% apart, or two texts differ once case and punctuation are dropped;
- gaps: `[[links]]` to pages not written, the most wanted first;
- orphans: pages nothing links to (overviews and answers excepted);
- stale: a cited source has a newer version, or a cited page was revised after it was cited;
- altered: a cited source whose text no longer hashes to its record;
- unsourced: pages resting only on other pages;
- drift: pages rewritten more than `rewrite_limit` times since they were written or last rebuilt;
- old: pages not rewritten for `stale_days` days.

## 5b. Rebuild from the sources

`wiki_add` with `kind: rebuild` and the page's title (`engine/assistant/llm_wiki/rebuild.py`), for a page the check
flags as drift, altered or stale:

1. Plan (no model): every source the page cites is found by the content hash the page recorded: the cited version
   when its text still hashes to its record and to the cited hash, else another version of the same document holding
   exactly that hash; a hand-edited file is never read. With `latest: true` the newest intact version of each
   document is read instead (a stale page brought up to date). A page with no intact source (it rests only on other
   pages, or every source was edited by hand) is refused with the reason: nothing to rebuild from.
2. Prompt: the instructions (write from these sources only, keep numbers and dates as written, link with
   `[[...]]`, a `## Facts` section), the page's title, kind and the titles it linked to (as hints), and the sources'
   text, capped at 24,000 characters in all. The page's earlier text is never given to the model, so a wrong claim
   of an earlier revision cannot survive the rebuild.
3. The model: the one named in `model`, else the turn's, else `ollama.default_model` (`carlegid mcp-serve` has no
   turn), with thinking off. A model that fails, or an empty answer, writes nothing.
4. Keep: the answer (without a thinking block, a code fence or a repeated title line) becomes a new revision through
   the ordinary write path, with `expected_revision` = the planned one (a writer that got there first wins and the
   rebuild is refused); the record gets `sources` with their hashes, the model, and `rebuilt: {previous_revision,
   revision, at, sources, left_out}`. The earlier revision stays in `history/`. The drift count restarts from the
   rebuild (`generation()`: the writes since the last rebuild), and later ordinary revisions keep the `rebuilt` record.

Tests: `tests/unit/assistant/llm_wiki/test_rebuild.py` (a fake model: only the cited sources reach it, never the
earlier text; provenance and history; drift restarts; a hand-edited source is skipped and another version with the
cited hash is used; `latest`; a racing rewrite wins; an empty answer writes nothing; the prompt cap) and
`test_wiki_tools.py::test_rebuild_through_wiki_add_with_the_turns_model`.

## 6. Measurements

`python scripts/bench/llm_wiki_bench.py --pages 2000` (offline, a temporary folder; 2000 concept pages of ~230
words, 4 links and one Facts line each, 201 sources; every 97th page contradicts its subject's other pages),
two runs on the development laptop, 2026-11-14:

| Measure | Run 1 | Run 2 |
|---|---|---|
| build 2000 pages (per page) | 5.66 s (2.83 ms) | 5.51 s (2.75 ms) |
| cold load from disk | 374 ms | 358 ms |
| search p50 / p95 | 1.84 / 2.11 ms | 1.85 / 3.48 ms |
| one new page on the full wiki | 5.5 ms | 5.7 ms |
| one rewrite on the full wiki | 5.5 ms | 6.1 ms |
| full check | 284 ms | 233 ms |
| longest event-loop stall (5 ms ticker, 50 writes + 50 searches + a check off the loop) | 10.7 ms | 10.3 ms |
| disk | 5.2 MB | 5.2 MB |

2026-12-01, with the rebuild (the same bench, now also the wiki's own share of one rebuild with an instant fake
model: plan + prompt + the new revision on the full wiki), on a machine under heavy load from other jobs (load
average 70-77 on 20 threads), before (HEAD) and after interleaved, two runs each: before check 1199 / 901 ms, search
p50 3.6 / 6.2 ms, write 12.9 / 23.7 ms; after check 645 / 1241 ms, search p50 5.1 / 10.2 ms, write 13.7 / 28.0 ms;
the rebuild's wiki share 45.5 / 45.8 ms with a 3,713-character prompt. The spread between runs of the same code is
larger than any difference between before and after: no regression is measurable (the off path is unchanged, the
check adds one dictionary read per page for the drift count).

The check found exactly the planted 63 contradictions (21 off pages x 3 twins), the 500 missing subject pages and
38 orphans. The loop never came near the 250 ms limit. A write's cost is mostly index.md (2000 lines rebuilt);
the cold load is paid once per engine, in a worker thread, at the first wiki call.

## 7. Ties

- P32 / P33 (memory history and map): the page history (`history/`) and the provenance records are the same shape
  P32 wants for memories (who / what changed it, compare, restore) and the link graph is a map P33 can draw; when
  those land, the wiki can show its pages in the same views.
- The one corrections registry: contradictions counted with `record_corrections`.

## 8. Before switching it on

1. A/B on real use: ingest of a few real documents by the chat model (qwen3.5:9b) vs. without the wiki, on
   questions answered from them; measure answer correctness, citations, and the check's findings after N rounds.
2. Done 2026-12-01: the rebuild from the sources (section 5b). Left: a round-trip check of filed answers.
3. Done 2026-12-01 on the staging copy: `carlegid mcp-serve` with a scripted MCP client (initialize, tools/list,
   wiki_add source and page, wiki_search, wiki_read, wiki_check, a refused rebuild):
   docs/research/2026-12-01-chat_memory-channels-groups-wiki.md.
4. Dropped: the synthetic persons' readings as sources (CarlEgid has no synthetic persons).
