"""
RT-9's switches wired at the engine's start (engine/app/container.py; imported only when one of them is on). Each
one off leaves its backend attribute None: the command lines and the behaviour of before, byte for byte.

  engines.llamacpp_router        llamacpp/router_host.py: llama-server in llama.cpp's router mode (a preset from the
                                 catalogue, the measured reserve as its memory margin); router_compare.py is RT-10's
                                 comparison with CarlEgid's own manager
  engines.adaptive_parallel      adaptive_slots.py: more slots only where the last start left measured headroom for
                                 their measured KV cache; back to llamacpp.parallel after any failure
  engines.drafter_per_task       engine/llm/speeds/drafter_net.py: a drafter kept per kind of turn by its measured net
                                 gain, its VRAM measured with it (refines llamacpp.draft_rule, which must be on)
  engines.param_autocalibration  param_tuner.py: each start with the last good options of its build, weights and GPU;
                                 the search (param_space.py, calibration_params.py) runs only when RT-10 or the
                                 calibration invokes it with the GPU free
"""

from __future__ import annotations

from engine.core.service_views import ModelAccess


def attach(services: ModelAccess) -> None:
    engines = services.settings.engines
    backend = getattr(services, "llamacpp", None)          # None: a profile without the llama.cpp backend
    if backend is None:
        return
    data_dir = services.settings.paths.data_dir
    if engines.llamacpp_router:
        from engine.llm.backends.llamacpp.router_host import RouterHost

        backend.router = RouterHost(backend, data_dir)
    if engines.adaptive_parallel:
        from engine.llm.engines.adaptive_slots import SlotPlanner

        backend.slot_planner = SlotPlanner(data_dir)
    if engines.drafter_per_task:
        from engine.llm.speeds import drafter_net

        backend.drafter_net = drafter_net
    if engines.param_autocalibration:
        from engine.llm.engines.param_tuner import ParamTuner

        backend.param_tuner = ParamTuner(data_dir)


__all__ = ["attach"]
