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


def _fused_adamw(torch, layer):
    try:
        return torch.optim.AdamW(layer.parameters(), lr=0.1, weight_decay=0.01, fused=True)
    except (RuntimeError, ValueError) as error:                       # a torch without fused AdamW on this device
        pytest.skip(f"fused AdamW unavailable: {error}")


def test_the_fused_optimizer_skips_a_flagged_step_on_the_device_exactly_like_dropped_gradients():
    """found_inf (the GradScaler's switch) makes torch's fused AdamW skip weights, moments and step count, so a step
    flagged on the device equals the dropped-gradient skip, and no host read is needed before optimizer.step()."""
    torch = pytest.importorskip("torch")

    def run(skip_on_device: bool):
        torch.manual_seed(0)
        layer = torch.nn.Linear(4, 3)
        optimizer = _fused_adamw(torch, layer)
        assert finite.device_skippable(optimizer, torch) is optimizer
        snapshots = []
        for batch in (torch.ones(2, 4), torch.tensor([[float("nan"), 1.0, 1.0, 1.0]] * 2), torch.ones(2, 4) * 2):
            layer(batch).pow(2).sum().backward()
            params = list(layer.parameters())
            grads = finite.gradients(params)
            norm = torch.nn.utils.clip_grad_norm_(params, 1.0)
            if skip_on_device:
                optimizer.found_inf = finite.nonfinite_flag(grads, torch, norm)
            elif not finite.all_finite(grads, torch):
                finite.drop_gradients(params)
            optimizer.step()
            optimizer.__dict__.pop("found_inf", None)
            optimizer.zero_grad(set_to_none=True)
            snapshots.append([p.detach().clone() for p in params] +
                             [v.clone() for v in optimizer.state[layer.weight].values()])
        return snapshots

    device, host = run(True), run(False)
    assert all(torch.equal(a, b) for step_a, step_b in zip(device, host) for a, b in zip(step_a, step_b))
    assert all(torch.equal(a, b) for a, b in zip(device[0], device[1]))      # the NaN step changed nothing
    assert not all(torch.equal(a, b) for a, b in zip(device[1], device[2]))  # the next one trains


def test_the_nonfinite_flag_needs_no_host_read_and_follows_the_norm():
    torch = pytest.importorskip("torch")
    good, bad = [torch.ones(3), torch.zeros(2)], [torch.ones(3), torch.tensor([float("inf"), 0.0])]
    assert float(finite.nonfinite_flag(good, torch)) == 0.0 and float(finite.nonfinite_flag(bad, torch)) == 1.0
    assert float(finite.nonfinite_flag([], torch, torch.tensor(float("nan")))) == 1.0
    assert float(finite.nonfinite_flag([], torch, torch.tensor(2.0))) == 0.0
    assert finite.nonfinite_flag([], torch) is None


def test_only_a_fused_adam_is_skipped_on_the_device():
    torch = pytest.importorskip("torch")
    layer = torch.nn.Linear(2, 2)
    assert finite.device_skippable(torch.optim.AdamW(layer.parameters(), foreach=False), torch) is None
    assert finite.device_skippable(torch.optim.SGD(layer.parameters(), lr=0.1), torch) is None
    fused = _fused_adamw(torch, layer)

    class Wrapper:                                                    # accelerate's AcceleratedOptimizer
        optimizer = fused
    assert finite.device_skippable(Wrapper(), torch) is fused
    assert finite.device_skippable(None, torch) is None
