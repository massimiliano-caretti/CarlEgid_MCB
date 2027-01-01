"""
Reusable environments of a project (T46, the local equivalent of cloud task environments).

  spec.py     the project's .carlegid/environment.yaml: base (host sandbox or an image), setup script, plain
              variables, secret names, network policy (none | registries | domains), resources; strict validation
  setup.py    the setup run once and cached by a key (an image layer with Podman / Docker, a cache folder with
              bubblewrap), its log; never a secret, never a pull a person did not ask for
  runtime.py  RunEnvironment: how every sandboxed run of a container task's attempt runs in the environment
              (engine/sandbox/core/plan.py reads services.sandbox_environment)

The attempts themselves (N parallel copies of the project, each a background sub-agent) are run by
engine/agents/delegation/container_tasks.py.
"""
