# Lease-RAG API image. Multi-stage: the build stage installs the hash-locked runtime dependencies
# into a virtual environment; the final stage copies only that environment and the source.
# The base image is pinned by digest (python:3.12-slim). Update the digest by hand, verified with
# `docker buildx imagetools inspect python:3.12-slim` (docs/devsecops/ci-cd.md, Maintenance).
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS build

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

COPY requirements/runtime.txt /tmp/runtime.txt
# --require-hashes: every package must match a hash in the lock file.
# --only-binary: no source builds, so no compiler is needed in any stage.
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --require-hashes --only-binary=:all: -r /tmp/runtime.txt \
    && /opt/venv/bin/pip uninstall --yes pip


FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS final

# Install the operating-system security updates published since the base image was built
# (P-11b: the image-scan job fails on HIGH/CRITICAL findings that have a fix).
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd --system --gid 10001 lease \
    && useradd --system --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin lease \
    && mkdir -p /quarantine \
    && chown 10001:10001 /quarantine \
    && chmod 0700 /quarantine

COPY --from=build /opt/venv /opt/venv
COPY src/lease_rag /app/src/lease_rag
# The SQL migrations travel with the image; only the migration job, with its own credentials,
# runs them: python -m lease_rag.infrastructure.migrate
COPY migrations /app/migrations

ENV PATH="/opt/venv/bin:${PATH}" \
    PYTHONPATH=/app/src \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
USER 10001:10001
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=2).status == 200 else 1)"]

# --no-access-log: the server's access log would write query strings; the application writes its
# own access line without them. --ws none: the API has no WebSocket endpoint; with it off, an
# upgrade request is handled as plain HTTP by the application instead of being rejected and
# logged, query string included, by the server. --no-proxy-headers: uvicorn must not rewrite the
# client address from X-Forwarded-For; the application applies its own trusted-proxy rule
# (LEASE_TRUSTED_PROXIES, docs/design/phase3b-plan.md section 9.2). Configuration comes from
# LEASE_* variables only.
CMD ["uvicorn", "lease_rag.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--no-server-header", "--ws", "none", "--no-proxy-headers"]
