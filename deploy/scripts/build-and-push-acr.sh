#!/usr/bin/env bash
# Portable build & push helper for enterprise private registries (ACR, ECR, GAR, Harbor).
# Dry-run is the default. Pass --push explicitly after authenticating with your registry CLI.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
CHART_DIR="${REPO_ROOT}/deploy/charts/swarmcns"
DOCKERFILE="${REPO_ROOT}/deploy/docker/cns-mcp/Dockerfile"

REGISTRY="${REGISTRY:-}"
PROVIDER=""
REPOSITORY="swarmcns/cns-mcp"
CHART_REPOSITORY="swarmcns/charts"
VERSION_TAG=""
PLATFORMS="linux/amd64,linux/arm64"
NAMESPACE="swarmcns"
POSTGRES_MODE="bundled"
EXTERNAL_PG_HOST="postgres.example.internal"
EXTERNAL_PG_SSLMODE="require"
RELEASE_NAME="swarmcns"
DO_PUSH="false"

usage() {
  cat <<'EOF'
Usage: build-and-push-acr.sh --registry <host> [options]

Portable OCI image & Helm chart build/push helper for Azure ACR, AWS ECR,
GCP Artifact Registry, Harbor, or any OCI-compliant private registry.

Defaults to --dry-run (prints exact commands without building or pushing).
Zero credentials are stored or read by this script.

Options:
  --registry <host>            Target registry host (e.g. myorg.azurecr.io)
  --provider <name>            acr | ecr | gar | harbor | generic (auto-detected)
  --repository <path>          Image repository path (default: swarmcns/cns-mcp)
  --chart-repository <path>    OCI Helm chart prefix (default: swarmcns/charts)
  --tag <version>              Immutable version tag (default: Chart.yaml appVersion)
  --platforms <list>           Target platforms (default: linux/amd64,linux/arm64)
  --namespace <name>           Kubernetes namespace (default: swarmcns)
  --release <name>             Helm release name (default: swarmcns)
  --postgres-mode <mode>       bundled | external (default: bundled)
  --external-pg-host <host>    External Postgres host (when --postgres-mode external)
  --external-pg-sslmode <mode> require | verify-ca | verify-full (default: require)
  --dry-run                    Print commands without pushing (default)
  --push                       Execute build, push, and Helm chart push
  -h, --help                   Show this help message
EOF
}

require_arg() {
  if [[ $# -lt 2 ]]; then
    echo "ERROR: Option $1 requires a value." >&2
    exit 2
  fi
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --registry)
      require_arg "$@"
      REGISTRY="${2:-}"
      shift 2
      ;;
    --provider)
      require_arg "$@"
      PROVIDER="${2:-}"
      shift 2
      ;;
    --repository)
      require_arg "$@"
      REPOSITORY="${2:-}"
      shift 2
      ;;
    --chart-repository)
      require_arg "$@"
      CHART_REPOSITORY="${2:-}"
      shift 2
      ;;
    --tag)
      require_arg "$@"
      VERSION_TAG="${2:-}"
      shift 2
      ;;
    --platforms)
      require_arg "$@"
      PLATFORMS="${2:-}"
      shift 2
      ;;
    --namespace)
      require_arg "$@"
      NAMESPACE="${2:-}"
      shift 2
      ;;
    --release)
      require_arg "$@"
      RELEASE_NAME="${2:-}"
      shift 2
      ;;
    --postgres-mode)
      require_arg "$@"
      POSTGRES_MODE="${2:-}"
      shift 2
      ;;
    --external-pg-host)
      require_arg "$@"
      EXTERNAL_PG_HOST="${2:-}"
      shift 2
      ;;
    --external-pg-sslmode)
      require_arg "$@"
      EXTERNAL_PG_SSLMODE="${2:-}"
      shift 2
      ;;
    --dry-run)
      DO_PUSH="false"
      shift
      ;;
    --push)
      DO_PUSH="true"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "ERROR: Unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [[ -z "$REGISTRY" ]]; then
  echo "ERROR: --registry <host> is required (or set REGISTRY env var)." >&2
  exit 2
fi

REGISTRY="${REGISTRY%/}"
REGISTRY="${REGISTRY#https://}"
REGISTRY="${REGISTRY#http://}"

if [[ ! "$REGISTRY" =~ ^[A-Za-z0-9][A-Za-z0-9._:/-]*$ ]]; then
  echo "ERROR: Invalid registry hostname: ${REGISTRY}" >&2
  exit 2
fi

if [[ ! "$NAMESPACE" =~ ^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$ ]]; then
  echo "ERROR: Invalid RFC-1123 namespace: ${NAMESPACE}" >&2
  exit 2
fi

case "$NAMESPACE" in
  kube-system|kube-public|kube-node-lease)
    echo "ERROR: Refusing reserved system namespace: ${NAMESPACE}" >&2
    exit 2
    ;;
esac

case "$POSTGRES_MODE" in
  bundled|external) ;;
  *)
    echo "ERROR: --postgres-mode must be bundled or external, got: ${POSTGRES_MODE}" >&2
    exit 2
    ;;
esac

if [[ "$POSTGRES_MODE" == "external" ]]; then
  case "$EXTERNAL_PG_SSLMODE" in
    require|verify-ca|verify-full) ;;
    *)
      echo "ERROR: External Postgres requires --external-pg-sslmode in require|verify-ca|verify-full, got: ${EXTERNAL_PG_SSLMODE}" >&2
      exit 2
      ;;
  esac
fi

if [[ -z "$PROVIDER" ]]; then
  case "$REGISTRY" in
    *.azurecr.io|*.azurecr.io/*) PROVIDER="acr" ;;
    *.amazonaws.com|*.amazonaws.com/*) PROVIDER="ecr" ;;
    *-docker.pkg.dev|*-docker.pkg.dev/*) PROVIDER="gar" ;;
    *harbor*) PROVIDER="harbor" ;;
    *) PROVIDER="generic" ;;
  esac
fi

case "$PROVIDER" in
  acr|ecr|gar|harbor|generic) ;;
  *)
    echo "ERROR: Unsupported --provider: ${PROVIDER}" >&2
    exit 2
    ;;
esac

if [[ -z "$VERSION_TAG" ]]; then
  if [[ -f "${CHART_DIR}/Chart.yaml" ]]; then
    VERSION_TAG="$(sed -nE 's/^appVersion:[[:space:]]*"?([^"]*)"?[[:space:]]*$/\1/p' "${CHART_DIR}/Chart.yaml" | head -n 1)"
  fi
fi

if [[ -z "$VERSION_TAG" || "$VERSION_TAG" == "latest" ]]; then
  echo "ERROR: An explicit immutable --tag (not 'latest') is required." >&2
  exit 2
fi

if [[ ! "$VERSION_TAG" =~ ^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$ ]]; then
  echo "ERROR: Invalid version tag: ${VERSION_TAG}" >&2
  exit 2
fi

CHART_VERSION="0.1.0"
if [[ -f "${CHART_DIR}/Chart.yaml" ]]; then
  CHART_VERSION="$(sed -nE 's/^version:[[:space:]]*"?([^"]*)"?[[:space:]]*$/\1/p' "${CHART_DIR}/Chart.yaml" | head -n 1)"
fi

GIT_SHA="unknown"
if command -v git >/dev/null 2>&1 && git -C "$REPO_ROOT" rev-parse --short=12 HEAD >/dev/null 2>&1; then
  GIT_SHA="$(git -C "$REPO_ROOT" rev-parse --short=12 HEAD)"
fi

IMAGE_BASE="${REGISTRY}/${REPOSITORY}"
VERSION_REF="${IMAGE_BASE}:${VERSION_TAG}"
SHA_REF="${IMAGE_BASE}:sha-${GIT_SHA}"
CHART_OCI_REF="oci://${REGISTRY}/${CHART_REPOSITORY}"
BUILD_DATE="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

print_login_hint() {
  case "$PROVIDER" in
    acr)
      local acr_host="${REGISTRY%%/*}"
      local acr_name="${acr_host%%.azurecr.io}"
      echo "Login hint (Azure ACR): az acr login --name ${acr_name}"
      ;;
    ecr)
      local ecr_host="${REGISTRY%%/*}"
      echo "Login hint (AWS ECR): aws ecr get-login-password --region <region> | docker login --username AWS --password-stdin ${ecr_host}"
      ;;
    gar)
      local gar_host="${REGISTRY%%/*}"
      echo "Login hint (GCP Artifact Registry): gcloud auth configure-docker ${gar_host}"
      ;;
    harbor)
      echo "Login hint (Harbor): docker login ${REGISTRY} && helm registry login ${REGISTRY}"
      ;;
    generic)
      echo "Login hint (OCI registry): docker login ${REGISTRY} && helm registry login ${REGISTRY}"
      ;;
  esac
}

echo "=== SwarmCNS Private Registry Build & Push ==="
echo "Mode:       $(if [[ "$DO_PUSH" == "true" ]]; then echo "PUSH"; else echo "DRY-RUN"; fi)"
echo "Provider:   ${PROVIDER}"
echo "Registry:   ${REGISTRY}"
echo "Image tags: ${VERSION_REF}, ${SHA_REF}"
echo "Chart OCI:  ${CHART_OCI_REF}/swarmcns:${CHART_VERSION}"
echo "Platforms:  ${PLATFORMS}"
echo "Namespace:  ${NAMESPACE}"
echo "Postgres:   ${POSTGRES_MODE}"
print_login_hint
echo ""

BUILD_CMD=(
  docker buildx build
  --platform "${PLATFORMS}"
  --file "${DOCKERFILE}"
  --build-arg "CNS_VERSION=${VERSION_TAG}"
  --build-arg "VCS_REF=${GIT_SHA}"
  --build-arg "BUILD_DATE=${BUILD_DATE}"
  --tag "${VERSION_REF}"
  --tag "${SHA_REF}"
  --push
  "${REPO_ROOT}"
)

if [[ "$DO_PUSH" == "true" ]]; then
  command -v docker >/dev/null 2>&1 || { echo "ERROR: docker is required for --push" >&2; exit 1; }
  command -v helm >/dev/null 2>&1 || { echo "ERROR: helm is required for --push" >&2; exit 1; }
  TMP_OUT="$(mktemp -d)"
  trap 'rm -rf -- "${TMP_OUT:?}"' EXIT
  echo "Running: ${BUILD_CMD[*]}"
  "${BUILD_CMD[@]}"
  helm lint "${CHART_DIR}"
  helm package "${CHART_DIR}" --app-version "${VERSION_TAG}" --destination "${TMP_OUT}"
  helm push "${TMP_OUT}/swarmcns-${CHART_VERSION}.tgz" "${CHART_OCI_REF}"
else
  echo "[dry-run] Would run:"
  printf '  %q' "${BUILD_CMD[@]}"
  printf '\n'
  echo "  helm lint ${CHART_DIR}"
  echo "  helm package ${CHART_DIR} --app-version ${VERSION_TAG} --destination <tmp-dir>"
  echo "  helm push <tmp-dir>/swarmcns-${CHART_VERSION}.tgz ${CHART_OCI_REF}"
fi

echo ""
echo "=== Helm Install / Upgrade Command ==="
IMAGE_REGISTRY_PREFIX="${IMAGE_BASE%/*}"
IMAGE_REPO_NAME="${IMAGE_BASE##*/}"
# NOTE: This script builds and pushes only cns-mcp. Mirror companion images
# (campaigns-steward, enclaves-custodian) into your registry separately before
# overriding top-level imageRegistry.
if [[ "$POSTGRES_MODE" == "external" ]]; then
  cat <<EOF
helm upgrade --install ${RELEASE_NAME} ${CHART_OCI_REF}/swarmcns \\
  --version ${CHART_VERSION} \\
  --namespace ${NAMESPACE} --create-namespace \\
  -f deploy/charts/swarmcns/values-external-postgres.yaml \\
  --set cnsMcp.image.registry=${IMAGE_REGISTRY_PREFIX} \\
  --set cnsMcp.image.repository=${IMAGE_REPO_NAME} \\
  --set cnsMcp.image.tag=${VERSION_TAG} \\
  --set postgres.external.host=${EXTERNAL_PG_HOST} \\
  --set postgres.external.sslMode=${EXTERNAL_PG_SSLMODE}
EOF
else
  cat <<EOF
helm upgrade --install ${RELEASE_NAME} ${CHART_OCI_REF}/swarmcns \\
  --version ${CHART_VERSION} \\
  --namespace ${NAMESPACE} --create-namespace \\
  -f deploy/charts/swarmcns/values-bundled-postgres.yaml \\
  --set cnsMcp.image.registry=${IMAGE_REGISTRY_PREFIX} \\
  --set cnsMcp.image.repository=${IMAGE_REPO_NAME} \\
  --set cnsMcp.image.tag=${VERSION_TAG}
EOF
fi
