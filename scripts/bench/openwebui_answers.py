"""
Open WebUI's answers to the private-document questions (TODO.md LAUNCH PLAN L7.1; step 2 of the comparison recipe in
scripts/bench/run_rag_bench.py): the exported fixtures are uploaded into a fresh Open WebUI knowledge collection,
every question is asked with that collection attached, the same chat model, temperature 0, and the answers are
written as JSONL for `run_rag_bench.py --score-answers` -- the same scoring as CarlEgid's own answers.

The API is Open WebUI's own, read from its source (0.12.4, routers/files.py and routers/knowledge.py, 2026-10-26;
checked again on 0.14.0, 2026-12-09, with utils/middleware.py's citation numbering and utils/payload.py's params):
  POST /api/v1/files/                       multipart "file"            -> {"id", ...}
  GET  /api/v1/files/{id}/process/status    -> {"status": pending | completed | failed}
  POST /api/v1/knowledge/create             {"name", "description"}     -> {"id", ...}
  POST /api/v1/knowledge/{id}/file/add      {"file_id"}
  POST /api/chat/completions                OpenAI format + "files": [{"type": "collection", "id"}]; "params" go
                                            to Ollama's options ("think" to its root); the non-streaming answer
                                            carries "sources", each document numbered for citation as the model
                                            saw it ([n] or [n#p] in the answer)
The API key is read from the environment (OPENWEBUI_API_KEY) and never printed.

    python scripts/bench/run_rag_bench.py --export-fixtures /tmp/rag_docs --export-questions /tmp/rag_q.jsonl
    OPENWEBUI_API_KEY=... python scripts/bench/openwebui_answers.py --docs /tmp/rag_docs --questions /tmp/rag_q.jsonl \\
        --model qwen3.5:4b --out /tmp/openwebui_answers.jsonl
    python scripts/bench/run_rag_bench.py --score-answers /tmp/openwebui_answers.jsonl --out openwebui.json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

import httpx

PROCESS_WAIT_S = 600


class OpenWebUI:
    def __init__(self, client: httpx.Client, base: str, key: str):
        self.client, self.base = client, base.rstrip("/")
        self.headers = {"Authorization": f"Bearer {key}"}

    def _json(self, method: str, path: str, **kwargs) -> dict:
        response = self.client.request(method, f"{self.base}{path}", headers=self.headers, **kwargs)
        response.raise_for_status()
        return response.json()

    def collection(self, name: str) -> str:
        return self._json("POST", "/api/v1/knowledge/create",
                          json={"name": name, "description": "CarlEgid L7.1 comparison"})["id"]

    def upload(self, path: Path, wait_s: float = PROCESS_WAIT_S, poll_s: float = 1.0) -> str:
        with path.open("rb") as handle:
            file_id = self._json("POST", "/api/v1/files/", files={"file": (path.name, handle)})["id"]
        deadline = time.monotonic() + wait_s
        while time.monotonic() < deadline:
            status = self._json("GET", f"/api/v1/files/{file_id}/process/status").get("status")
            if status == "completed":
                return file_id
            if status == "failed":
                raise RuntimeError(f"Open WebUI could not process {path.name}")
            time.sleep(poll_s)
        raise TimeoutError(f"{path.name} not processed within {wait_s:.0f} s")

    def add(self, collection: str, file_id: str) -> None:
        self._json("POST", f"/api/v1/knowledge/{collection}/file/add", json={"file_id": file_id})

    def ask(self, model: str, question: str, collection: str) -> str:
        return self.ask_full(model, question, [collection])[0]

    def ask_full(self, model: str, question: str, collections: list[str], params: dict | None = None
                 ) -> tuple[str, list[dict]]:
        """(answer, sources) of one question with these knowledge bases attached; params: Ollama options."""
        body = {"model": model, "stream": False, "temperature": 0, "messages": [{"role": "user", "content": question}],
                "files": [{"type": "collection", "id": item} for item in collections]}
        if params:
            body["params"] = dict(params)
        data = self._json("POST", "/api/chat/completions", timeout=900, json=body)
        answer = str(((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
        return answer, list(data.get("sources") or [])


CITED = re.compile(r"\[(\d{1,3})(?:#\d+)?\]")


def citation_names(sources: list[dict]) -> dict[int, str]:
    """{citation number: file name} as Open WebUI numbered the documents for the model (one number per distinct
    document source, in order, unless the source already carries its numbers: get_citation_ids)."""
    numbers: dict[str, int] = {}
    names: dict[int, str] = {}
    for source in sources:
        saved = source.get("citation_ids") if isinstance(source.get("citation_ids"), list) else []
        for index, meta in enumerate(source.get("metadata") or []):
            key = meta.get("source") or (source.get("source") or {}).get("id") or "N/A"
            number = saved[index] if index < len(saved) and isinstance(saved[index], int) else \
                numbers.get(key) or max(numbers.values(), default=0) + 1
            numbers[key] = number
            names[number] = str(meta.get("name") or meta.get("source") or (source.get("source") or {}).get("name"))
    return names


def cited_files(answer: str, sources: list[dict], files: list[str]) -> list[str]:
    """The fixture files (relative paths) an Open WebUI answer cites by number; file names written in the text are
    added by the scorer (run_rag_bench.cited_sources), as for CarlEgid's answers."""
    names = citation_names(sources)
    by_name = {Path(relative).name: relative for relative in files}
    found = set()
    for number in CITED.findall(answer):
        name = names.get(int(number))
        if name and Path(name).name in by_name:
            found.add(by_name[Path(name).name])
    return sorted(found)


def run(owui: OpenWebUI, docs: Path, questions: list[dict], model: str, poll_s: float = 1.0) -> list[dict]:
    collection = owui.collection(f"carlegid-l7-{time.strftime('%Y%m%d-%H%M%S')}")
    for path in sorted(item for item in docs.rglob("*") if item.is_file()):
        owui.add(collection, owui.upload(path, poll_s=poll_s))
    return [{"id": item["id"], "answer": owui.ask(model, item["question"], collection)} for item in questions]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--docs", type=Path, required=True)
    parser.add_argument("--questions", type=Path, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--base", default="http://127.0.0.1:8080")
    args = parser.parse_args(argv)
    key = os.environ.get("OPENWEBUI_API_KEY", "")
    if not key:
        print("set OPENWEBUI_API_KEY (Open WebUI > Settings > Account > API keys)", file=sys.stderr)
        return 2
    questions = [json.loads(line) for line in args.questions.read_text(encoding="utf-8").splitlines() if line.strip()]
    with httpx.Client(timeout=120) as client:
        answers = run(OpenWebUI(client, args.base, key), args.docs, questions, args.model)
    args.out.write_text("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in answers), encoding="utf-8")
    print(f"{len(answers)} answers -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
