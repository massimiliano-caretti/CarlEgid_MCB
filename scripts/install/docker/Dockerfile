# syntax=docker/dockerfile:1
# =====================================================================
#  CarlEgid's image: the engine and the web interface (one image, two services in compose.yaml), with Ollama as a
#  sibling service. Build from the repository root (compose.yaml does it):
#    docker compose -f scripts/install/docker/compose.yaml up -d --build
#  - runs as the unprivileged user "carlegid" (UID / GID build arguments, 1000 by default); the program files stay
#    owned by root, so CarlEgid cannot rewrite its own code
#  - data, local settings and logs in the volume /var/lib/carlegid (data/ of the tree points there); models in /models
#    and llama.cpp builds in /opt/llama.cpp, both mounted from outside: nothing of the user's is inside the image
#  - Python packages from the hash-locked requirements (pip --require-hashes): PROFILE full | minimal | coding
#  - VULKAN=1 adds the Vulkan loader and Mesa's drivers (AMD / Intel GPUs for a Vulkan llama.cpp build)
#  - no model, voice or llama.cpp build is downloaded (the owner mounts his own)
#  - healthy when the engine answers GET /api/version (scripts/install/docker/healthcheck.py)
# =====================================================================
ARG PYTHON_IMAGE=python:3.12-slim-bookworm
FROM ${PYTHON_IMAGE}

ARG PROFILE=full
ARG VULKAN=0
ARG UID=1000
ARG GID=1000

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN set -eux; \
    packages="ca-certificates git ripgrep ffmpeg libgomp1"; \
    if [ "$VULKAN" = "1" ]; then packages="$packages libvulkan1 mesa-vulkan-drivers"; fi; \
    apt-get update; \
    apt-get install -y --no-install-recommends $packages; \
    rm -rf /var/lib/apt/lists/*

WORKDIR /opt/carlegid
COPY requirements/ requirements/
RUN set -eux; \
    case "$PROFILE" in full) lock=requirements/engine.hashes.txt ;; \
                       minimal|coding) lock="requirements/engine-$PROFILE.hashes.txt" ;; \
                       *) echo "unknown PROFILE $PROFILE (full, minimal, coding)" >&2; exit 2 ;; esac; \
    pip install --require-hashes --no-deps -r "$lock"

RUN set -eux; \
    groupadd --gid "$GID" carlegid; \
    useradd --uid "$UID" --gid "$GID" --create-home --shell /usr/sbin/nologin carlegid; \
    mkdir -p /var/lib/carlegid/data /models /opt/llama.cpp; \
    chown -R carlegid:carlegid /var/lib/carlegid

COPY . .
RUN set -eux; \
    rm -rf data; ln -s /var/lib/carlegid/data data; \
    chmod 0755 scripts/install/docker/entrypoint.sh

ENV CARLEGID_STATE=/var/lib/carlegid \
    CARLEGID_LOCAL_CONFIG=/var/lib/carlegid/settings.local.yaml \
    CARLEGID_HOME=/opt/carlegid \
    CARLEGID_PYTHON=/usr/local/bin/python

USER carlegid
VOLUME ["/var/lib/carlegid"]
HEALTHCHECK --interval=30s --timeout=10s --start-period=180s --retries=3 \
    CMD ["python", "/opt/carlegid/scripts/install/docker/healthcheck.py", "engine"]
ENTRYPOINT ["/opt/carlegid/scripts/install/docker/entrypoint.sh"]
CMD ["engine"]
