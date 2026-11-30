"""
The non-finite step guard (scripts/training/lora_finite.py):

  - a finite step resets the count; NaN / inf steps are skipped, and MAX_IN_A_ROW of them in a row stop the run with
    a reason that says what to do;
  - a skipped step leaves the weights AND AdamW's moments exactly as they were (torch, CPU), and the next finite
    step trains as if the bad batch had never been drawn.
"""

from __future__ import annotations

import importlib

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("training")
finite = importlib.import_module("lora_finite")


def test_skips_count_and_three_in_a_row_stop():
    guard = finite.FiniteGuard()
    assert guard.record(1, True) == ""
    assert guard.record(2, False) == "skip" and guard.record(3, True) == ""      # one bad batch: skipped, go on
    assert [guard.record(step, False) for step in (4, 5, 6)] == ["skip", "skip", "stop"]
    assert guard.summary() == {"nonfinite_steps": 4, "nonfinite_at": [2, 4, 5, 6]}
    assert "3 steps in a row" in guard.reason() and "learning rate" in guard.reason()


def test_a_skipped_step_changes_nothing_and_the_next_one_trains_as_without_it():
    torch = pytest.importorskip("torch")

    def model_and_optimizer():
        torch.manual_seed(0)
        layer = torch.nn.Linear(4, 3)
        return layer, torch.optim.AdamW(layer.parameters(), lr=0.1)

    def train(layer, optimizer, batch):
        layer(batch).pow(2).sum().backward()
        params = list(layer.parameters())
        if not finite.all_finite(finite.gradients(params), torch):
            assert finite.drop_gradients(params) == 2
        optimizer.step()
        optimizer.zero_grad(set_to_none=True)

    good = torch.ones(2, 4)
    bad = torch.tensor([[float("nan"), 1.0, 1.0, 1.0], [1.0, float("inf"), 1.0, 1.0]])
    clean, clean_opt = model_and_optimizer()
    hit, hit_opt = model_and_optimizer()
    train(clean, clean_opt, good)
    train(hit, hit_opt, good)
    before = [p.detach().clone() for p in hit.parameters()]
    moments = {k: v.clone() for k, v in hit_opt.state[hit.weight].items()}
    train(hit, hit_opt, bad)                                             # skipped
    assert all(torch.equal(a, b) for a, b in zip(before, hit.parameters()))
    assert all(torch.equal(moments[k], hit_opt.state[hit.weight][k]) for k in moments)
    train(clean, clean_opt, good * 2)
    train(hit, hit_opt, good * 2)
    assert all(torch.equal(a, b) for a, b in zip(clean.parameters(), hit.parameters()))
    assert all(torch.isfinite(p).all() for p in hit.parameters())
    assert finite.all_finite([], torch)
