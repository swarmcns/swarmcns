# syntax=docker/dockerfile:1.7
# Reproducible multi-stage OCI image for SwarmCNS cns-mcp (loopback engine + in-pod proxy).
# Build from the repository root:
#   docker build -f deploy/docker/cns-mcp/Dockerfile -t ghcr.io/swarmcns/cns-mcp:2.19.1 .

ARG PYTHON_IMAGE=python:3.12-slim

FROM ${PYTHON_IMAGE} AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /build

COPY pyproject.toml README.md LICENSE LICENSE-APACHE CHANGELOG.md requirements.txt ./
COPY swarmcns_pkg ./swarmcns_pkg
COPY framework ./framework
COPY modules ./modules
COPY instructions ./instructions
COPY plugins/opencode-swarmcns ./plugins/opencode-swarmcns

RUN python -m pip install --no-cache-dir "hatchling>=1.25" build \
    && python -m build --wheel --no-isolation --outdir /wheels \
    && python -m pip wheel --no-cache-dir --wheel-dir /wheels "PyYAML>=6.0.4,<7"

FROM ${PYTHON_IMAGE} AS runtime

ARG CNS_VERSION=2.19.1
ARG VCS_REF=unknown
ARG BUILD_DATE=unknown

LABEL org.opencontainers.image.title="swarmcns-cns-mcp" \
      org.opencontainers.image.description="Hardened single-namespace SwarmCNS Streamable-HTTP MCP server with in-pod Host-allowlisted reverse proxy." \
      org.opencontainers.image.url="https://swarmcns.ai" \
      org.opencontainers.image.source="https://github.com/swarmcns/swarmcns" \
      org.opencontainers.image.vendor="SwarmCNS" \
      org.opencontainers.image.licenses="FSL-1.1-ALv2" \
      org.opencontainers.image.version="${CNS_VERSION}" \
      org.opencontainers.image.revision="${VCS_REF}" \
      org.opencontainers.image.created="${BUILD_DATE}"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    HOME=/var/lib/swarmcns \
    CNS_REPO_ROOT=/var/lib/swarmcns/repo \
    CNS_MCP_TOKENS_SECRET_PATH=/etc/swarmcns/secrets/mcp_http_tokens.json \
    CNS_MCP_INTERNAL_PORT=18766 \
    CNS_MCP_LISTEN_HOST=0.0.0.0 \
    CNS_MCP_LISTEN_PORT=8766 \
    CNS_MCP_PROFILE=readonly \
    CNS_MCP_RATE_LIMIT=60 \
    CNS_MCP_AGENT=cns-mcp

RUN groupadd --gid 10001 swarmcns \
    && useradd --uid 10001 --gid 10001 --home-dir /var/lib/swarmcns --shell /usr/sbin/nologin --create-home swarmcns \
    && mkdir -p /var/lib/swarmcns/repo/.cns-local /etc/swarmcns/secrets \
    && chown -R 10001:10001 /var/lib/swarmcns /etc/swarmcns \
    && chmod 0700 /var/lib/swarmcns/repo /var/lib/swarmcns/repo/.cns-local \
    && chmod 0750 /etc/swarmcns/secrets

COPY --from=builder /wheels /wheels
RUN python -m pip install --no-cache-dir --no-index --find-links=/wheels swarmcns \
    && rm -rf -- /wheels

COPY --chmod=0555 deploy/docker/cns-mcp/entrypoint.sh /usr/local/bin/cns-mcp-entrypoint.sh
COPY --chmod=0555 deploy/docker/cns-mcp/k8s_pod_proxy.py /usr/local/bin/k8s_pod_proxy.py

USER 10001:10001
WORKDIR /var/lib/swarmcns

EXPOSE 8766

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python3", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8766/health', timeout=3).read()"]

ENTRYPOINT ["/usr/local/bin/cns-mcp-entrypoint.sh"]
