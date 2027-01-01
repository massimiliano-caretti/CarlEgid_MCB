"""
RT-7's switches wired at the engine's start (engine/app/container.py; imported only when one of them is on).

  engines.adaptive_keep_alive      keep_alive.py: Ollama's keep_alive per request, llama-server's idle stop
  engines.predict_context_growth   chat_growth.py: a llama-server start covers the chat's next turns
  engines.slot_across_swaps        llamacpp/slot_keep.py: a model's slot kept across a swap or an idle stop
  engines.small_model_coexistence  residency/coexistence.py: the embedding model (here) and the reranker (its own
                                   config, reranker_server.llama_config) beside CarlEgid's llama-server
  engines.native_suspend           native_suspend.py (RT-8, with engines.runtime_coordinator): llama-server sleeps by
                                   itself at its idle limit and is left asleep when that is measured cheaper; the
                                   servers' side is attached with the coordinator (coordinator.attach)
agent.stable_agent_prefix (an agent's prompt across its runs) is read by the specialist runner itself.
"""

from __future__ import annotations

from functools import partial

from engine.core.service_views import ModelAccess


def attach(services: ModelAccess) -> None:
    engines = services.settings.engines
    backend = getattr(services, "llamacpp", None)          # None: a profile without the llama.cpp backend
    if engines.adaptive_keep_alive:
        from engine.llm.engines import keep_alive

        policy = keep_alive.policy()
        services.ollama.keep_alive_for = policy.ollama_keep_alive
        if backend is not None:
            backend.keep_alive_policy = policy
    if backend is None:
        return
    if engines.predict_context_growth:
        from engine.llm.engines.chat_growth import ChatGrowth

        backend.growth_predictor = ChatGrowth(int(getattr(engines, "predict_growth_turns", 3) or 3))
    if engines.slot_across_swaps:
        from engine.llm.backends.llamacpp.slot_keep import SlotKeeper

        backend.slot_keeper = SlotKeeper(backend)
    if engines.small_model_coexistence:
        from engine.llm.residency import coexistence

        services.ollama.small_model_beside = partial(coexistence.embedding_beside, backend, services.ollama)
        backend.small_models_give_way = partial(coexistence.give_way, backend)
    if engines.native_suspend and engines.runtime_coordinator:
        from engine.llm.engines.native_suspend import attach_backend

        attach_backend(backend, services.settings.paths.data_dir)
