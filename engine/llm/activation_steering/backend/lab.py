"""Research lab of the steering backend: build a direction, compare scales (owner, Settings > Steering)."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import AsyncIterator

import httpx

from engine.core.i18n import msg
from engine.llm.activation_steering.directions import LayerSpecError, parse_layers

from engine.llm.activation_steering.backend.models import SCALE_LIMIT, SteeredModel, SteeringError, _error_text


class LabMixin:
    """Direction building and scale sweeps with the loaded model of the worker; state set in SteeringBackend.__init__."""

    # ------------------------------------------------------------------ #
    # Research lab: build a direction, compare scales (owner, Settings > Steering)
    # ------------------------------------------------------------------ #

    def _lab_model(self, name: str) -> SteeredModel:
        item = self.get(name)
        if item is None:
            raise KeyError(name)
        if self._active or self._generation_lock.locked():
            raise SteeringError(msg("The steered model is busy (a chat answer or another job): try again when it has finished"))
        return item

    def direction_target(self, file_name: str, overwrite: bool = False) -> Path:
        """<directions_dir>/<name>.f32 for a built direction; ValueError for paths or an existing file without overwrite."""
        name = (file_name or "").strip()
        if name.lower().endswith(".f32"):
            name = name[:-4]
        if not name or name.startswith(".") or "/" in name or "\\" in name or os.sep in name or "\0" in name:
            raise ValueError(msg("Invalid file name: {name} (a plain name, no folders)", name=file_name))
        path = self.directions_dir / f"{name}.f32"
        if path.exists() and not overwrite:
            raise ValueError(msg("{name} already exists: tick overwrite to replace it", name=path.name))
        return path

    def build_direction(self, model: str, file_name: str, targets: list[str], contrasts: list[str],
                        component: str = "ffn", pair_normalize: bool = False, orthogonalize: bool = True,
                        overwrite: bool = False) -> AsyncIterator[dict]:
        """
        Checks the request now (KeyError / ValueError / SteeringError) and returns the event stream: progress
        {done, total}..., then done {path, shape}. The worker writes the .f32 + metadata .json into directions_dir.
        """
        item = self._lab_model(model)
        targets = [p.strip() for p in targets if p.strip()]
        contrasts = [p.strip() for p in contrasts if p.strip()]
        if not targets or not contrasts:
            raise ValueError(msg("Write at least one target prompt and one contrast prompt"))
        if component not in ("ffn", "attn"):
            raise ValueError(msg("Unknown component: {value}", value=component))
        self.validate(item)
        path = self.direction_target(file_name, overwrite)
        metadata = {"component": f"{component}_out", "model": item.path, "steered_model": item.name,
            "target_prompts": len(targets), "contrast_prompts": len(contrasts), "pairs": min(len(targets), len(contrasts)),
            "pair_normalize": bool(pair_normalize), "orthogonalize_control_mean": bool(orthogonalize), "thinking": False,
            "date": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "built_with": "CarlEgid Settings > Steering",
            "note": "runtime positive scale suppresses this direction; negative scale amplifies it"}
        body = {"targets": targets, "contrasts": contrasts, "component": component, "pair_normalize": bool(pair_normalize),
                "orthogonalize": bool(orthogonalize), "out": str(path), "metadata": metadata}
        return self._lab_stream(item, "/build", body)

    def sweep(self, model: str, prompts: list[str], scales: list[float] | str, tokens: int = 160,
              layers: str | None = None) -> AsyncIterator[dict]:
        """Checks the request now and returns the stream: one result {prompt, scale, text, words} per pair, then done."""
        item = self._lab_model(model)
        prompts = [p.strip() for p in prompts if p.strip()]
        if isinstance(scales, str):
            scales = [s for s in scales.replace(";", ",").split(",") if s.strip()]
        try:
            values = [max(-SCALE_LIMIT, min(SCALE_LIMIT, float(s))) for s in scales]
        except (TypeError, ValueError):
            raise ValueError(msg("Scales must be numbers separated by commas, e.g. -1,0,0.5,1,2")) from None
        if not prompts or not values:
            raise ValueError(msg("Write at least one prompt and one scale"))
        if not item.direction:
            raise ValueError(msg("{model} has no direction file: set one before comparing scales", model=item.name))
        folder = self.validate(item)
        if layers:
            try:
                parse_layers(layers, folder.n_layers)
            except LayerSpecError as exc:
                raise ValueError(msg("Invalid layers: {error}", error=exc)) from exc
        body = {"prompts": prompts, "scales": values, "tokens": max(1, min(int(tokens or 160), 4096)),
                "layers": (layers or "").strip() or None, "attn_scale": 0.0}
        return self._lab_stream(item, "/sweep", body)

    async def _lab_stream(self, item: SteeredModel, path: str, body: dict) -> AsyncIterator[dict]:
        """Same GPU coordination as an answer: shared GPU use, then the worker (loaded if needed) for this job only."""
        timeout = httpx.Timeout(float(getattr(self._settings, "request_timeout_s", 900) or 900), connect=10)
        from engine.llm.residency.gpu_coordinator import shared_use    # counted as "steering" (RT-2)

        async with shared_use(self._ollama.gpu, "steering"):
            async with self._generation_lock:
                worker = await self._ensure_worker(item)
                self._active += 1
                self._last_used = time.time()
                try:
                    async with httpx.AsyncClient(timeout=timeout) as client:
                        async with client.stream("POST", f"{worker.base_url}{path}", headers=worker.headers,
                                                 json=body) as response:
                            if response.status_code != 200:
                                raise SteeringError(msg("Steering worker error: {error}", error=_error_text(
                                    response, (await response.aread()).decode(errors="replace"))))
                            async for line in response.aiter_lines():
                                if not line.strip():
                                    continue
                                event = json.loads(line)
                                if event.get("type") == "error":
                                    raise SteeringError(msg("Steering worker error: {error}", error=event.get("error")))
                                yield event
                finally:
                    self._active = max(0, self._active - 1)
                    self._last_used = time.time()
