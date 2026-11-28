"""
A fake Hugging Face Hub for the Model Hub tests (UNS-9): an httpx.MockTransport answering the few API paths the page
uses, with a small repository of a GGUF model (two quantisations, a projector, config.json, a README) and every request
recorded. No network: the transport never opens a socket.
"""

from __future__ import annotations

import hashlib
import json
import struct

import httpx

SHA = "a" * 40
REPO = "acme/tiny-chat-GGUF"
BASE = "acme/tiny-chat"
CONFIG = {"architectures": ["TinyForCausalLM"], "model_type": "tiny", "num_hidden_layers": 4, "hidden_size": 256,
          "num_attention_heads": 4, "num_key_value_heads": 2, "head_dim": 64, "max_position_embeddings": 8192,
          "intermediate_size": 512, "hidden_act": "silu", "vocab_size": 1000, "torch_dtype": "bfloat16"}


def gguf_header(layers: int = 4) -> bytes:
    """A GGUF v3 header with the keys the estimate reads, then a long vocabulary (cut by a Range read)."""
    def string(text: str) -> bytes:
        data = text.encode()
        return struct.pack("<Q", len(data)) + data

    keys = [("general.architecture", 8, string("tiny")), ("general.name", 8, string("Tiny Chat")),
            ("general.file_type", 4, struct.pack("<I", 15)), ("tiny.block_count", 4, struct.pack("<I", layers)),
            ("tiny.embedding_length", 4, struct.pack("<I", 256)), ("tiny.attention.head_count", 4, struct.pack("<I", 4)),
            ("tiny.attention.head_count_kv", 4, struct.pack("<I", 2)), ("tiny.context_length", 4, struct.pack("<I", 8192))]
    vocabulary = struct.pack("<IQ", 8, 5000) + b"".join(string(f"token{i}") for i in range(5000))
    body = b"".join(string(key) + struct.pack("<I", kind) + value for key, kind, value in keys)
    return b"GGUF" + struct.pack("<IQQ", 3, 0, len(keys) + 1) + body + string("tokenizer.ggml.tokens") + vocabulary


def payload(name: str, size: int = 4096) -> bytes:
    seed = hashlib.sha256(name.encode()).digest()
    return (seed * (size // len(seed) + 1))[:size]


class FakeHub:
    def __init__(self, files: dict[str, bytes] | None = None, gated: bool = False, auto_map: dict | None = None,
                 token: str = ""):
        self.requests: list[httpx.Request] = []
        self.gated = gated
        self.token = token                            # a gated repository's files are served with this Bearer token
        self.auto_map = auto_map or {}
        self.fail_after: int | None = None            # a transfer cut after this many bytes (once)
        self.ignore_range = False
        self.files = files if files is not None else {
            "tiny-chat-Q4_K_M.gguf": gguf_header() + payload("q4", 6000),
            "tiny-chat-Q8_0.gguf": gguf_header() + payload("q8", 11000),
            "mmproj-tiny-F16.gguf": gguf_header() + payload("mm", 500),
            "pytorch_model.bin": payload("bin", 900),
            "README.md": b"# Tiny chat\nA test model.",
        }
        self.configs = {BASE: CONFIG}

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def downloads(self) -> list[str]:
        """The file transfers asked of the repository (its small config / card reads of the base model excluded)."""
        return [str(request.url) for request in self.requests if f"/{REPO}/resolve/" in request.url.path]

    def _sibling(self, name: str, data: bytes) -> dict:
        row = {"rfilename": name, "size": len(data)}
        if name.endswith((".gguf", ".bin")):
            row["lfs"] = {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
        else:
            row["blobId"] = hashlib.sha1(f"blob {len(data)}\0".encode() + data, usedforsecurity=False).hexdigest()
        return row

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path in ("/api/models", "/api/datasets"):
            query = request.url.params.get("search", "")
            items = [{"id": REPO, "downloads": 12400, "likes": 30, "trendingScore": 5, "pipeline_tag": "text-generation",
                      "library_name": "gguf", "tags": ["gguf", "license:apache-2.0"], "lastModified": "2026-11-01"},
                     {"id": BASE, "downloads": 900, "likes": 3, "tags": ["safetensors", "license:mit"]}]
            items = [item for item in items if query.lower() in item["id"].lower()]
            headers = {} if request.url.params.get("cursor") else \
                {"link": '<https://huggingface.co/api/models?cursor=NEXT1&limit=24>; rel="next"'}
            return httpx.Response(200, json=items, headers=headers)
        if path == f"/api/models/{REPO}":
            return httpx.Response(200, json={
                "id": REPO, "sha": SHA, "gated": "manual" if self.gated else False, "downloads": 12400, "likes": 30,
                "pipeline_tag": "text-generation", "library_name": "gguf", "tags": ["gguf", "license:apache-2.0"],
                "cardData": {"license": "apache-2.0", "base_model": BASE}, "gguf": {"total": 10_000_000, "context_length": 8192},
                "config": {"model_type": "tiny", "auto_map": self.auto_map} if self.auto_map else {},
                "siblings": [self._sibling(name, data) for name, data in self.files.items()]})
        if path.startswith("/api/models/"):
            return httpx.Response(404, json={"error": "Repository not found"})
        if f"/{BASE}/resolve/" in path and path.endswith("/config.json"):
            return httpx.Response(200, content=json.dumps(self.configs[BASE]).encode())
        if f"/{REPO}/resolve/{SHA}/" in path:
            name = path.split(f"/resolve/{SHA}/", 1)[1]
            data = self.files.get(name)
            if data is None:
                return httpx.Response(404)
            if self.gated and not (self.token and request.headers.get("authorization") == f"Bearer {self.token}"):
                return httpx.Response(401)
            ranged = request.headers.get("range")
            if ranged and not self.ignore_range:
                start, _, end = ranged.removeprefix("bytes=").partition("-")
                start = int(start)
                stop = int(end) + 1 if end else len(data)
                if start >= len(data):
                    return httpx.Response(416)
                return httpx.Response(206, content=data[start:stop])
            if self.fail_after is not None:
                cut, self.fail_after = self.fail_after, None
                return httpx.Response(200, stream=_Cut(data, cut), headers={"content-length": str(len(data))})
            return httpx.Response(200, content=data)
        return httpx.Response(404)


class _Cut(httpx.AsyncByteStream):
    """A body that breaks after `cut` bytes (a dropped connection)."""

    def __init__(self, data: bytes, cut: int):
        self.data, self.cut = data, cut

    async def __aiter__(self):
        yield self.data[:self.cut]
        raise httpx.ReadError("connection dropped")
