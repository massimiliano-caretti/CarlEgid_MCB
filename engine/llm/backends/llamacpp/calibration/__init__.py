"""
Bounded self-calibration of llama-server's -t / -tb / -ub at natural starts on an idle CPU (P3-17, off by default:
llamacpp.self_calibration). search.py: the bounded coordinate search (pure); probe.py: core counts, fingerprint,
CPU idleness; store.py: the states per machine fingerprint + model; mixin.py: the wiring into LlamaCppBackend.
"""
