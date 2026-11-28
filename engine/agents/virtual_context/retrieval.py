"""
Retrieval over the session archive: hybrid search (BM25 + embeddings when available) and the cheap extraction of
the references (file paths, symbols, error signatures, test ids) that drives the automatic recall.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np

from engine.agents.virtual_context.index import tokenize

# Hybrid score: BM25 normalised to the best hit, cosine similarity of the embeddings (when both exist)
BM25_WEIGHT = 0.6
EMBEDDING_WEIGHT = 0.4
MAX_REFERENCES = 16

TEST_ID = re.compile(r"[\w./-]+\.py::[\w:\[\]./-]+")
PATH = re.compile(r"(?<![\w/.-])(?:[\w.-]+/)*[\w-]+\.(?:py|pyi|js|jsx|mjs|ts|tsx|java|kt|go|rs|c|h|cc|cpp|hpp|cs|rb|php|"
                  r"swift|scala|lua|sh|json|ya?ml|toml|ini|cfg|conf|env|md|rst|txt|csv|sql|html|css|xml|lock|log)\b")
ERROR = re.compile(r"\b([A-Z][A-Za-z]*(?:Error|Exception|Warning|Failure))\b(?::\s*([^\n]{1,100}))?")
SNAKE = re.compile(r"\b[A-Za-z][A-Za-z0-9]*_[A-Za-z0-9_]*[A-Za-z0-9]\b")
CAMEL = re.compile(r"\b[a-z]+[A-Z][A-Za-z0-9]*\b|\b[A-Z][a-z0-9]+[A-Z][A-Za-z0-9]*\b")
QUOTED = re.compile(r"['\"`]([A-Za-z_][\w.-]{3,60})['\"`]")
COMMON = {
    "__init__", "__main__", "__name__", "self", "None", "True", "False", "site_packages", "test_session",
    "pytest_runtest", "sys_path", "os_path", "max_lines", "start_line", "byte_offset", "tool_call", "tool_calls",
}


@dataclass
class Hit:
    chunk_id: int
    number: int                 # archive handle of the item the chunk belongs to
    score: float
    text: str
    label: str = ""
    tool_name: str | None = None
    path: str | None = None
    turn: int | None = None
    step: int | None = None
    matched: list[str] = field(default_factory=list)


def extract_references(text: str, limit: int = MAX_REFERENCES) -> list[str]:
    """Distinctive strings of a text, most specific first: test ids, paths, error signatures, symbols."""
    found: list[str] = []

    def add(value: str) -> None:
        value = value.strip().strip(".,:;()[]{}'\"`")
        if len(value) >= 4 and value not in COMMON and value not in found:
            found.append(value)

    for match in TEST_ID.finditer(text):
        add(match.group(0))
    for match in PATH.finditer(text):
        if "site-packages" not in match.group(0) and not match.group(0).startswith("/usr/"):
            add(match.group(0))
    for match in ERROR.finditer(text):
        add(match.group(1))
        message = (match.group(2) or "").strip()
        for word in QUOTED.findall(message):
            add(word)
    for match in QUOTED.finditer(text):
        if "_" in match.group(1) or any(ch.isupper() for ch in match.group(1)[1:]):
            add(match.group(1))
    for pattern in (SNAKE, CAMEL):
        for match in pattern.finditer(text):
            add(match.group(0))
    return found[:limit]


def cosine(matrix: np.ndarray, vector: np.ndarray) -> np.ndarray:
    matrix = matrix / (np.linalg.norm(matrix, axis=1, keepdims=True) + 1e-9)
    vector = vector / (np.linalg.norm(vector) + 1e-9)
    return matrix @ vector


def hybrid_rank(bm25: list[tuple[int, float]], embedded: dict[int, bytes], query_vector: list[float] | None,
                ) -> list[tuple[int, float]]:
    """Merges the BM25 ranking with the cosine similarity of the chunks that have an embedding."""
    if not bm25:
        return []
    best = bm25[0][1] or 1.0
    scores = {chunk_id: BM25_WEIGHT * score / best for chunk_id, score in bm25}
    if query_vector is not None and embedded:
        vector = np.asarray(query_vector, dtype=np.float32).ravel()
        # Only vectors of the query's dimension (chunks embedded by an earlier embedding model are skipped)
        vectors = {chunk_id: np.frombuffer(embedded[chunk_id], dtype=np.float32) for chunk_id in scores
                   if chunk_id in embedded and len(embedded[chunk_id] or b"") == vector.shape[0] * 4}
        if vectors and vector.shape[0]:
            ids = list(vectors)
            matrix = np.stack([vectors[i] for i in ids])
            for chunk_id, similarity in zip(ids, cosine(matrix, vector)):
                scores[chunk_id] += EMBEDDING_WEIGHT * max(0.0, float(similarity))
    else:
        scores = {chunk_id: score / BM25_WEIGHT for chunk_id, score in scores.items()}
    return sorted(scores.items(), key=lambda item: item[1], reverse=True)


def normalized(text: str) -> str:
    return " ".join(text.split())


def present_in(window_text: str, chunk_text: str) -> bool:
    """The chunk is already in the window (a later copy of the same file, a previous recall...)."""
    body = normalized(chunk_text)
    if len(body) < 40:
        return body in window_text
    probes = [body[:120], body[len(body) // 2: len(body) // 2 + 120], body[-120:]]
    return all(probe in window_text for probe in probes)


def query_tokens(text: str) -> list[str]:
    return tokenize(text)
