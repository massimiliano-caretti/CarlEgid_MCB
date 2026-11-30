"""
The non-finite step guard of the fine-tuning worker: a step whose gradients hold a NaN or an infinity is SKIPPED
(the adapter is never written with it), counted, and said in the run's log; several such steps in a row stop the
run with a clear reason instead of training on.

Without it the HF Trainer clips a NaN gradient norm (every gradient becomes NaN), AdamW writes NaN into every adapter
weight and its moments, and the run goes on to the end with a dead adapter; the logged loss even hides it
(logging_nan_inf_filter replaces a NaN loss with the running mean).

How a step is skipped: after clipping, before optimizer.step(), every trainable parameter's gradient is set to None.
PyTorch's optimizers leave a parameter without a gradient untouched (weights, moments and step count), so the step
is exactly as if that batch had not been drawn. One device-to-host read per optimizer step (the gradients' finite
flag); the Trainer already reads the gradient norm every step when it logs every step.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

MAX_IN_A_ROW = 3


@dataclass
class FiniteGuard:
    max_in_a_row: int = MAX_IN_A_ROW
    skipped: int = 0
    in_a_row: int = 0
    steps: list[int] = field(default_factory=list)       # the optimizer steps skipped (first 50 kept)

    def record(self, step: int, finite: bool) -> str:
        """After one optimizer step's check: '' (go on), 'skip' or 'stop'."""
        if finite:
            self.in_a_row = 0
            return ""
        self.skipped += 1
        self.in_a_row += 1
        if len(self.steps) < 50:
            self.steps.append(int(step))
        return "stop" if self.in_a_row >= self.max_in_a_row else "skip"

    def reason(self) -> str:
        return (f"training diverged: the gradients were NaN or infinite in {self.in_a_row} steps in a row "
                f"(steps skipped so far: {self.skipped}); lower the learning rate or check the data")

    def summary(self) -> dict:
        return {"nonfinite_steps": self.skipped, "nonfinite_at": list(self.steps)}


def gradients(parameters: Iterable[Any]) -> list:
    return [p.grad for p in parameters if getattr(p, "grad", None) is not None]


def all_finite(grads: list, torch: Any) -> bool:
    """One read to the host: every gradient value finite."""
    if not grads:
        return True
    norms = torch._foreach_norm(grads) if hasattr(torch, "_foreach_norm") else [g.norm() for g in grads]
    return bool(torch.isfinite(torch.stack([n.float() for n in norms])).all())


def drop_gradients(parameters: Iterable[Any]) -> int:
    """The step skipped: no parameter has a gradient, so the optimizer touches none of them."""
    count = 0
    for p in parameters:
        if getattr(p, "grad", None) is not None:
            p.grad = None
            count += 1
    return count
