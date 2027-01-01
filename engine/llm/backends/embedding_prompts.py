"""
Task prompts of the embedding models that need them, and the optional embedding server.

Prompts
  EmbeddingGemma (1 and 2) is trained with short task prefixes (model card, huggingface.co/google/embeddinggemma-2):
  a search query is embedded as "task: search result | query: <text>" (code search: "task: code retrieval | ..."),
  a document as "title: none | text: <text>". The prompts belong to the MODEL, not to a setting: they apply only when
  memory.embedding_model names an EmbeddingGemma model, so switching them always changes the model name too (every
  vector cache and index is keyed by it, and engine/maintenance/embedding_migration.py re-embeds the stored vectors).
  Any other model (bge-m3, nomic-embed-text...) gets its texts unchanged: the same strings, the same list object.
  The client adds the document prefix to every text it embeds (OllamaClient.embed); the search sites pass their
  query through query_text(), which adds the query prefix (a text that already carries one is left alone by the
  client). Symmetric uses (classification, similarity between two texts of the same kind) get the document prefix
  on both sides, which keeps them comparable.

Server (memory.embedding_server)
  "" = every embedding through Ollama /api/embed (as before). A URL = an OpenAI-compatible /v1/embeddings server
  (llama.cpp's `llama-server --embeddings --pooling mean`) serving memory.embedding_model, for models the installed
  Ollama cannot load (EmbeddingGemma 2 needs a llama.cpp build with its architecture, `gemma-embedding2`; Ollama 0.34
  refuses the GGUF). CarlEgid never starts that server: docs/EMBEDDINGGEMMA2_EVAL.md has the command line.
"""

from __future__ import annotations

from typing import Any

QUERY_MARK = "task: "
QUERY_PROMPT = "task: {task} | query: {text}"
DOCUMENT_PROMPT = "title: none | text: {text}"
SEARCH = "search result"
CODE = "code retrieval"


def prompted(model: str) -> bool:
    """True for the models trained with task prompts (EmbeddingGemma)."""
    return "embeddinggemma" in str(model or "").lower()


def as_documents(model: str, texts: list[str]) -> list[str]:
    """The texts as the model wants them indexed (a model without prompts: the same list, unchanged)."""
    if not prompted(model):
        return texts
    return [text if text.startswith(QUERY_MARK) else DOCUMENT_PROMPT.format(text=text) for text in texts]


def query_text(model: str, text: str, task: str = SEARCH) -> str:
    """A search query as the model wants it (a model without prompts: the text unchanged)."""
    return QUERY_PROMPT.format(task=task, text=text) if prompted(model) else text


async def server_embed(http: Any, url: str, texts: list[str], timeout_s: float = 120) -> list[list[float]]:
    """Vectors from an OpenAI-compatible /v1/embeddings server, in the order of the texts."""
    response = await http.post(f"{url.rstrip('/')}/v1/embeddings", timeout=timeout_s, json={"input": texts})
    if response.status_code != 200:
        raise RuntimeError(f"embedding server {url}: HTTP {response.status_code} {response.text[:200]}")
    rows = sorted(response.json().get("data", []), key=lambda row: row.get("index", 0))
    return [row["embedding"] for row in rows]
