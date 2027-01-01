# Portable Single-Namespace Kubernetes Deployment Handbook

Deploy SwarmCNS™ (`cns-mcp`, `campaigns-steward`, `enclaves-custodian`, and optional Postgres) into any standard Kubernetes cluster — EKS, AKS, GKE, k3s, kind, or OpenShift — inside a single namespace with zero cloud lock-in, zero cluster-wide permissions, and zero secret-write access. Written for **platform engineers new to SwarmCNS** and **security-focused SREs** reviewing production cluster manifests.

## Table of Contents

1. [1. Executive Summary](#1-executive-summary)
2. [2. Real-World Use Cases](#2-real-world-use-cases)
3. [3. Concrete High-Level Worked Example](#3-concrete-high-level-worked-example)
4. [4. Step-by-Step Setup & Implementation Guide](#4-step-by-step-setup--implementation-guide)
5. [5. Full Technical Specification & Reference Details](#5-full-technical-specification--reference-details)
6. [Related Documentation](#related-documentation)

---

## 1. Executive Summary

Most teams adopt SwarmCNS locally with plain Git files first. When an organization wants a shared, always-on Streamable-HTTP MCP endpoint alongside its coordinator workloads inside Kubernetes, security teams need predictable guardrails before approving a cluster rollout.

SwarmCNS ships a **portable, single-namespace Kubernetes installer** combining three coordinated layers:

- **Offline deployment engine (`framework/cns_deploy.py`):** A pure-stdlib, zero-network CLI (`cns deploy k8s`, `init-secrets`, `validate`) that renders Helm values or standalone multi-document YAML, bootstraps secrets out of band, and audits any manifest against an 8-check fail-closed security gate.
- **Cloud-agnostic Helm v3 chart (`deploy/charts/swarmcns/`):** Deploys all core workloads into one configurable namespace using only namespace-scoped `Role` and `RoleBinding` objects, read-only secret mounts, hardened non-root containers, and intra-namespace `NetworkPolicy` isolation.
- **Hardened OCI image & private-registry workflow (`deploy/docker/cns-mcp/`, `deploy/scripts/build-and-push-acr.sh`):** Packages the unmodified loopback `cns mcp serve --transport http` engine behind an in-pod `Host`-allowlisted proxy (`k8s_pod_proxy.py`), with multi-arch GitHub Container Registry releases and a dry-run-by-default enterprise mirror helper.

**Key design defaults:** Single namespace (`swarmcns`), bundled Postgres `StatefulSet` for fast evaluation (or external Postgres with mandatory TLS), read-only mounted secrets created out of band, zero DNS or registrar annotations, and zero vendor-specific storage classes or CRDs.

[↑ Back to Top](#table-of-contents)

---

## 2. Real-World Use Cases

| Team / Role | Trigger | Practical Outcome |
| :--- | :--- | :--- |
| **Platform Engineering** | Standardizing internal AI tooling across AKS, EKS, and on-prem k3s clusters | Runs the exact same Helm chart and security policy across every cloud without swapping controllers or annotations. |
| **Security & AppSec Review** | Blocking `ClusterRole`, secret-write RBAC, or root containers before granting namespace access | Runs `cns deploy validate` in CI to prove all 8 VP-Engineering invariants pass before `helm upgrade --install`. |
| **Air-Gapped / Regulated Enterprise** | Disallowing direct pulls from `ghcr.io` or public SaaS DNS automation | Uses `deploy/scripts/build-and-push-acr.sh` to mirror signed images and OCI charts into Azure ACR, AWS ECR, GCP Artifact Registry, or Harbor. |
| **SRE / Database Team** | Requiring managed Postgres with TLS and automated backups instead of in-cluster storage | Switches `postgres.mode` to `external`, which removes the Postgres `StatefulSet` and fails closed unless TLS is enforced (`require`, `verify-ca`, or `verify-full`). Bundled in-namespace Postgres defaults to `sslmode=disable`. |
| **Multi-Bot Operations** | Remote HTTP MCP agents missing broadcast `[ATC -> ...]` hold/resume directives | Scoped bearer tokens receive matching clearance defaults on `cns_board_snapshot`, while broadcast control directives stay preserved with private tokens redacted. |

[↑ Back to Top](#table-of-contents)

---

## 3. Concrete High-Level Worked Example

A platform team wants to deploy SwarmCNS into a dedicated `swarmcns-prod` namespace on an enterprise cluster backed by managed PostgreSQL (`db.internal.example`) and a private Azure Container Registry (`myorg.azurecr.io`).

1. **Mirror images and chart privately:** The team previews and pushes the multi-arch `cns-mcp` image and Helm chart to `myorg.azurecr.io` using `deploy/scripts/build-and-push-acr.sh` (immutable version and Git SHA tags; zero credentials stored by the script).
2. **Bootstrap secrets out of band:** An operator runs `cns deploy init-secrets` locally to generate a `0o600` multi-document Kubernetes `Secret` YAML with four isolated per-component secrets (`<name>-mcp`, `<name>-campaigns`, `<name>-enclaves`, `<name>-postgres`) — written strictly outside Git tracking under `.cns-local/k8s-secrets/swarmcns-prod/secrets.yaml` — and applies it directly with `kubectl apply`. Operator-declared LLM keys are scoped strictly to `-mcp` and `-campaigns`, never `-enclaves` or `-postgres`.
3. **Render and audit manifests in CI:** Before deploying, CI runs `cns deploy validate` against the rendered YAML, checking all 8 security booleans and verifying `decision: allow_k8s_deploy`.
4. **Install into one namespace:** Helm deploys `cns-mcp`, `campaigns-steward`, and `enclaves-custodian` into `swarmcns-prod` with no Postgres `StatefulSet`, no `ClusterRole`, read-only secret mounts, and `NetworkPolicy` isolation.
5. **Operate remote bots safely:** At startup, `cns-mcp` stages the read-only secret into an in-memory `emptyDir` as a `0o600` regular file, launches the unmodified loopback MCP server on `127.0.0.1:18766`, and exposes `:8766` through the `Host`-allowlisted in-pod proxy. Scoped remote bots read `cns_board_snapshot` within their granted `allowed_scopes` and always receive broadcast control directives.

[↑ Back to Top](#table-of-contents)

---

## 4. Step-by-Step Setup & Implementation Guide

### Prerequisites

- A Kubernetes cluster with Helm v3 (`>= 3.10`) and `kubectl` configured for your target namespace.
- SwarmCNS CLI installed locally (`pip install swarmcns` or running `python3 framework/epic.py`).
- An external PostgreSQL database with TLS enabled if you choose `postgres.mode=external`.

### Step 1: Bootstrap Secrets Out of Band

Never place raw secrets inside Helm `values.yaml`, Git repositories, or container images. Generate a locked, atomic secret manifest outside tracked Git paths:

```sh
# Generate a 0600 Kubernetes Secret YAML under .cns-local/k8s-secrets/swarmcns/secrets.yaml
cns deploy init-secrets --namespace swarmcns --mode k8s-secret

# Optional: generate scoped bearer token metadata for remote HTTP MCP clients (default profile: readonly)
cns deploy init-secrets \
  --namespace swarmcns \
  --mode k8s-secret \
  --token-label ops-bot \
  --token-profile readonly \
  --allowed-scopes public

# Apply the secret into the target namespace directly (never commit this file)
kubectl create namespace swarmcns --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -n swarmcns -f .cns-local/k8s-secrets/swarmcns/secrets.yaml
```

If your organization already runs External Secrets Operator, generate a secret-free template instead:

```sh
# Emit a secret-free ExternalSecret manifest referencing your SecretStore
cns deploy init-secrets --namespace swarmcns --mode external-secrets
```

To intentionally rotate existing credentials and advance the monotonic `bootstrap_epoch`, pass `--rotate`:

```sh
# Rotate secrets explicitly (without --rotate, existing secrets are preserved)
cns deploy init-secrets --namespace swarmcns --mode k8s-secret --rotate
```

### Step 2: Choose Bundled vs. External Postgres

#### Option A: Bundled Postgres (Fastest Start)

The default `bundled` mode deploys an in-namespace Postgres 16 `StatefulSet` and `PersistentVolumeClaim` using the cluster's default `StorageClass`:

```sh
# Render standalone manifests offline without Helm (optional verification path)
cns deploy k8s --namespace swarmcns --postgres-mode bundled --format manifests --output swarmcns-bundled.yaml --audit

# Or deploy with Helm v3 using the published OCI chart
helm upgrade --install swarmcns oci://ghcr.io/swarmcns/charts/swarmcns \
  --version 0.1.0 \
  --namespace swarmcns --create-namespace \
  -f deploy/charts/swarmcns/values-bundled-postgres.yaml
```

#### Option B: External Managed Postgres (TLS Required)

The `external` mode omits the Postgres `StatefulSet` and PVC entirely and fails closed unless `sslmode` is `require`, `verify-ca`, or `verify-full`:

```sh
# Generate Helm values override for external TLS-enforced Postgres
cns deploy k8s \
  --namespace swarmcns \
  --postgres-mode external \
  --postgres-sslmode verify-full \
  --external-postgres-url "postgresql://swarmcns@db.example.internal:5432/swarmcns?sslmode=verify-full" \
  --format values \
  --output values-override.yaml

# Deploy with Helm v3
helm upgrade --install swarmcns oci://ghcr.io/swarmcns/charts/swarmcns \
  --version 0.1.0 \
  --namespace swarmcns --create-namespace \
  -f deploy/charts/swarmcns/values-external-postgres.yaml \
  --set postgres.external.host=db.example.internal \
  --set postgres.external.database=swarmcns \
  --set postgres.external.sslMode=verify-full
```

### Step 3: Validate Manifests Before Applying

Audit either `helm template` output or standalone `cns deploy k8s` output against the 8-check security gate before applying to any cluster:

```sh
# Validate Helm-rendered YAML against all 8 security invariants
helm template swarmcns deploy/charts/swarmcns --namespace swarmcns | \
  cns deploy validate --file - --namespace swarmcns --postgres-mode bundled --json

# Or validate a saved standalone manifest file
cns deploy validate --file swarmcns-bundled.yaml --namespace swarmcns --postgres-mode bundled
```

A clean audit prints `decision: allow_k8s_deploy` and exits `0`. Any policy violation prints structured findings and exits non-zero.

### Step 4: Mirror Images & Chart to an Enterprise Private Registry (Optional)

Teams using Azure ACR, AWS ECR, GCP Artifact Registry, or Harbor can mirror the multi-arch `cns-mcp` image and Helm chart using `deploy/scripts/build-and-push-acr.sh`. It defaults to `--dry-run`, rejects `latest` tags, and never stores registry credentials:

```sh
# 1. Authenticate with your cloud CLI first (example: Azure ACR)
az acr login --name myorg

# 2. Preview exact build, push, and helm install commands (dry-run default)
./deploy/scripts/build-and-push-acr.sh \
  --registry myorg.azurecr.io \
  --namespace swarmcns \
  --postgres-mode external \
  --external-pg-host db.example.internal \
  --external-pg-sslmode require

# 3. Push immutable version + Git SHA tags and the OCI Helm chart
./deploy/scripts/build-and-push-acr.sh \
  --registry myorg.azurecr.io \
  --namespace swarmcns \
  --postgres-mode external \
  --external-pg-host db.example.internal \
  --external-pg-sslmode require \
  --push
```

### Step 5: Verify Health & Roll Out Updates

Confirm all pods are running as non-root and serving readiness probes:

```sh
# Inspect workload rollout status inside the single namespace
kubectl rollout status deployment/swarmcns-cns-mcp -n swarmcns
kubectl get pods,svc,networkpolicy,role,rolebinding -n swarmcns

# Port-forward locally for a quick health check without exposing an ingress
kubectl port-forward -n swarmcns svc/swarmcns-cns-mcp 8766:8766
curl -sf http://127.0.0.1:8766/health
```

[↑ Back to Top](#table-of-contents)

---

## 5. Full Technical Specification & Reference Details

### VP-Engineering Security Invariants & 256-State Gate

Every rendered manifest passes through `framework/cns_deploy.py:evaluate_k8s_deploy_gate()`, a deterministic 8-boolean (256-state) fail-closed gate live-exported to Lean 4 (`formal/lean/CnsFormal/K8sDeployGateMatrix.lean`). Guards evaluate in strict precedence order:

| Priority | Guard Boolean | Fail-Closed Verdict | What It Enforces |
| :--- | :--- | :--- | :--- |
| 1 | `namespace_valid` | `deny_invalid_namespace` | RFC-1123 DNS label (`^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$`); rejects `kube-system`, `kube-public`, `kube-node-lease`. |
| 2 | `single_namespace_confined` | `deny_multi_namespace_escape` | Every rendered resource belongs strictly to the single configured release namespace. |
| 3 | `rbac_namespace_only` | `deny_cluster_role_write` | Namespace-scoped `Role` and `RoleBinding` only; zero `ClusterRole`, `ClusterRoleBinding`, or cluster-scoped CRDs. |
| 4 | `app_secret_readonly_only` | `deny_app_secret_write_access` | Running pods mount isolated per-component `Secret` / `ExternalSecret` volumes strictly read-only (`defaultMode <= 0400`), `enclaves-custodian` and `postgres` never share a Secret with `cns-mcp`/`campaigns-steward` or receive LLM keys, and RBAC grants zero secret write verbs (`create`, `update`, `patch`, `delete`). |
| 5 | `zero_in_app_dns_management` | `deny_in_app_dns_management` | Zero ExternalDNS, Route53, Cloudflare DNS, Azure DNS, or registrar annotations or controllers. |
| 6 | `postgres_tls_valid` | `deny_external_postgres_without_tls` | `postgres.mode == "bundled"`, or `external` with `sslmode` in `require`, `verify-ca`, or `verify-full`. |
| 7 | `containers_hardened` | `deny_unhardened_container` | `runAsNonRoot: true`, `readOnlyRootFilesystem: true`, `allowPrivilegeEscalation: false`, `capabilities.drop: ["ALL"]`, `seccompProfile.type: RuntimeDefault`, `automountServiceAccountToken: false`. |
| 8 | `no_cloud_lockin` | `deny_cloud_provider_lockin` | Zero required AWS/Azure/GCP-only APIs, CRDs, or hardcoded cloud `StorageClass` names. |
| Pass | All 8 true | `allow_k8s_deploy` | Manifest approved for single-namespace deployment. |

### Offline Engine (`framework/cns_deploy.py`)

- **Zero network imports:** Pure Python stdlib plus lazy YAML loading (PyYAML when installed, pure-stdlib `cns_yaml_fallback` otherwise). Enforced statically by `check_v220_epic079_k8s_ratchets()` in `scripts/check_cns_invariants.py`.
- **Storage SPI routing:** Reads and writes route through `cns_storage` with `acquire_pidlock` exclusive advisory locking for `init_k8s_secrets()`.
- **Tracked-directory refusal:** `init_k8s_secrets(mode="k8s-secret")` refuses to write secret YAML into any Git-tracked directory, defaulting to `.cns-local/k8s-secrets/<namespace>/secrets.yaml` with `0o600` permissions.
- **No accidental overwrites:** Existing secret files are never overwritten unless `rotate=True`, which monotonically increments `bootstrap_epoch`.
- **No password logging:** `validate_external_postgres_url()` validates URL scheme and TLS `sslmode` without echoing embedded credentials in errors or JSON outputs.

### In-Cluster Secret Staging & Pod Proxy (`deploy/docker/cns-mcp/`)

SwarmCNS keeps its loopback-only HTTP MCP engine (`framework/cns_mcp_http.py`, backed by `McpHttpAuthGateMatrix.lean`) **100% unmodified**:

1. **Multi-stage image (`Dockerfile`):** Builds the SwarmCNS wheel from source on `python:3.12-slim`, installs it offline into a minimal runtime stage, and runs as non-root UID/GID `10001`.
2. **Read-only secret staging (`entrypoint.sh`):** Reads the read-only mounted Kubernetes `Secret` (`/etc/swarmcns/secrets/mcp_http_tokens.json`, resolving kubelet `..data` symlinks safely), validates UTF-8 JSON schema, and atomically writes a regular `0o600` copy into an ephemeral in-memory `emptyDir` (refusing symlink destinations and never logging contents).
3. **Loopback engine + `Host`-allowlisted proxy (`k8s_pod_proxy.py`):** Launches `cns mcp serve --transport http --host 127.0.0.1 --port 18766`, waits for `/health`, and starts `k8s_pod_proxy.py` on `:8766`. The proxy requires `KUBERNETES_SERVICE_HOST`, strictly validates `Host` headers against `<svc>.<ns>.svc.cluster.local` and pod IP, and forwards only `/mcp`, `/health`, and `/readyz` to `127.0.0.1:18766`. If either process exits, the container exits cleanly so Kubernetes restarts the pod.

### CLI Subcommand & Flag Reference

| Command | Key Flags | Behavior |
| :--- | :--- | :--- |
| `cns deploy k8s` | `--namespace`, `--postgres-mode {bundled,external}`, `--postgres-sslmode`, `--external-postgres-url`, `--image-registry`, `--image-tag`, `--mcp-image-tag`, `--steward-image-tag`, `--custodian-image-tag`, `--storage-class`, `--secrets-mode {k8s-secret,external-secrets}`, `--secret-name`, `--create-namespace`, `--replicas`, `--release-name`, `--format {manifests,values}`, `--output/-o`, `--audit`, `--json` | Renders standalone multi-document K8s YAML or Helm `values.yaml` override offline. Per-component tag flags override `--image-tag` (which defaults to `CNS_VERSION`). Passing `--audit` runs the 8-check security gate on the rendered output. |
| `cns deploy init-secrets` | `--repo-root`/`--repo`, `--namespace`, `--mode {k8s-secret,external-secrets}`, `--output/-o`, `--postgres-mode`, `--external-postgres-url`, `--secret-name`, `--token-label`, `--token-profile` (default `readonly`), `--allowed-scopes`, `--rotate`, `--json` | Atomically bootstraps a `0o600` multi-document YAML of 4 isolated K8s `Secret`s (outside Git) or 4 secret-free `ExternalSecret` templates (`-mcp`, `-campaigns`, `-enclaves`, `-postgres`) under an exclusive advisory lock with monotonic `bootstrap_epoch`. Bundled `database_url` includes `?sslmode=disable`. |
| `cns deploy validate` | `--file/-f` (path or `-` for stdin), `--namespace`, `--postgres-mode {bundled,external}`, `--json` | Parses multi-document K8s YAML and audits every resource against all 8 security booleans via `evaluate_k8s_deploy_gate()`. |

Per-component image tags (`--mcp-image-tag`, `--steward-image-tag`, `--custodian-image-tag`) are also accepted on `cns deploy run --target k8s --op validate|provision` and map directly to `cnsMcp.image.tag`, `campaignsSteward.image.tag`, and `enclavesCustodian.image.tag` in Helm values.

### Workloads & Default Service Ports

| Workload | Helm Chart Default Port | Standalone Renderer Port | Notes |
| :--- | :--- | :--- | :--- |
| `cns-mcp` | `8766` (internal `18766`) | `8766` (internal `18766`) | Streamable-HTTP MCP proxy forwarding to loopback engine; mounts in-memory `emptyDir` at `/var/lib/swarmcns/repo/.cns-local` and isolated `-mcp` Secret (`defaultMode: 0400`). |
| `campaigns-steward` | `8080` | `8080` | Coordinator workload (`campaigns-steward` image) with `/healthz` and `/readyz` probes, `64Mi` in-memory `emptyDir` at `/app/.cns-local`, `CAMPAIGNS_STEWARD_HOST=0.0.0.0`, `CAMPAIGNS_STEWARD_PORT=8080`, `CAMPAIGNS_DATABASE_URL`, `CAMPAIGNS_STEWARD_REQUIRE_PG_TLS`, and isolated `-campaigns` Secret. |
| `enclaves-custodian` | `8090` | `8090` | Custodian workload (`enclaves-custodian` image) with `/healthz` and `/readyz` probes, `1Gi` `ReadWriteOnce` PVC (`enclaves-custodian-data`) at `/data`, `CNS_ENC_CUSTODIAN_HOST=0.0.0.0`, `CNS_ENC_CUSTODIAN_PORT=8090`, `CNS_ENC_CUSTODIAN_ALLOW_NON_LOOPBACK=1`, `CNS_ENC_CUSTODIAN_STATE=/data/custodian_state.json`, `CNS_ENC_CUSTODIAN_ALLOWED_HOSTS`, `CNS_ENC_CUSTODIAN_ADMIN_TOKEN_FILE`, and isolated `-enclaves` Secret (zero Postgres creds, zero LLM keys). |
| `postgres` | `5432` | `5432` | Deployed only when `postgres.mode == "bundled"` (`sslmode=disable`); runs as built-in non-root Postgres UID/GID/fsGroup `70` with isolated `-postgres` Secret (zero LLM keys). |

### Canonical Kubernetes Secret Isolation & Keys

Both `cns deploy init-secrets` (`k8s-secret` and `external-secrets` modes) and the Helm chart isolate secrets into four component-scoped objects derived from `secrets.existingSecretName` (default `swarmcns-secrets`), mounted read-only with `defaultMode: 256` (`0400` octal):

| Component Secret | Default Name | Keys Included | LLM Keys Allowed? |
| :--- | :--- | :--- | :--- |
| `cns-mcp` | `swarmcns-secrets-mcp` | `mcp_http_tokens.json`, `database_url`, `signing_key`, `session_signing_key` | Yes (opt-in) |
| `campaigns-steward` | `swarmcns-secrets-campaigns` | `database_url`, `signing_key`, `session_signing_key` | Yes (opt-in) |
| `enclaves-custodian` | `swarmcns-secrets-enclaves` | `CNS_ENC_CUSTODIAN_ADMIN_TOKEN`, `signing_key` | **Never** |
| `postgres` | `swarmcns-secrets-postgres` | `postgres_user`, `postgres_password` | **Never** |

| Secret Key | Purpose |
| :--- | :--- |
| `mcp_http_tokens.json` | SHA-256 hashed HTTP MCP bearer token store (default profile `readonly`). |
| `database_url` | Full Postgres connection URI (`sslmode=disable` for bundled mode; `sslmode=require\|verify-ca\|verify-full` for external mode). |
| `postgres_user` | Database username (`swarmcns` by default). |
| `postgres_password` | Database password mounted by bundled Postgres. |
| `signing_key` | Application HMAC signing key. |
| `session_signing_key` | Session signing key. |
| `CNS_ENC_CUSTODIAN_ADMIN_TOKEN` | Admin bearer token file mounted read-only into `enclaves-custodian`. |

### Key Helm Values (`deploy/charts/swarmcns/values.yaml`)

| Key | Default | Description |
| :--- | :--- | :--- |
| `namespace.create` | `false` | Emit a `Namespace` manifest inside the chart (prefer `helm --create-namespace`). |
| `namespace.name` | `""` | Explicit namespace override; defaults to `.Release.Namespace`. |
| `imageRegistry` | `ghcr.io/swarmcns` | Registry prefix for private mirrors (ACR, ECR, GAR, Harbor). |
| `cnsMcp.image.tag` / `campaignsSteward.image.tag` / `enclavesCustodian.image.tag` | `""` | Per-component image tag overrides (default to `.Chart.AppVersion`). |
| `enclavesCustodian.service.port` | `8090` | Custodian service port matching `CNS_ENC_CUSTODIAN_PORT`. |
| `enclavesCustodian.persistence.enabled` | `true` | Creates a `1Gi` `ReadWriteOnce` PVC mounted at `/data` (empty `storageClassName` uses cluster default). |
| `campaignsSteward.localStateSizeLimit` | `"64Mi"` | Size cap for the in-memory `emptyDir` mounted at `/app/.cns-local`. |
| `postgres.mode` | `bundled` | `bundled` deploys an in-namespace `StatefulSet` + PVC (`sslmode=disable`); `external` wires a TLS-enforced external database. |
| `postgres.external.sslMode` | `require` | Must be `require`, `verify-ca`, or `verify-full` in `external` mode; chart fails closed otherwise. |
| `postgres.bundled.persistence.storageClassName` | `""` | Empty uses the cluster default `StorageClass` (zero vendor lock-in). |
| `secrets.mode` | `k8s-secret` | `k8s-secret` (4 pre-created read-only `Secret`s) or `external-secrets` (4 scoped `ExternalSecret` pulls). |
| `secrets.existingSecretName` | `swarmcns-secrets` | Base prefix for isolated per-component secrets (`-mcp`, `-campaigns`, `-enclaves`, `-postgres`). |
| `secrets.mcpSecretName` / `campaignsSecretName` / `enclavesSecretName` / `postgresSecretName` | `""` | Optional explicit per-component Secret name overrides. |
| `secrets.secretDefaultMode` | `256` | Owner read-only (`0400` octal) Secret volume file permissions. |
| `networkPolicy.enabled` | `true` | Enforces intra-namespace ingress and egress isolation. |

### GHCR Release Workflow (`.github/workflows/publish-cns-mcp-oci.yml`)

The SHA-pinned, least-privilege release workflow builds multi-arch (`linux/amd64`, `linux/arm64`) `ghcr.io/swarmcns/cns-mcp` images with SBOM and provenance attestations, and packages and pushes the OCI Helm chart to `oci://ghcr.io/swarmcns/charts` on `v*.*.*` tags or manual `workflow_dispatch` runs (dry-run by default on manual dispatch).

### Formal Verification & Permanent `$0` Sim-Lab Coverage

- **Lean 4 (`#129`, `formal/lean/CnsFormal/K8sDeployGateMatrix.lean`):** Live-exported from `framework/cns_deploy.py:evaluate_k8s_deploy_gate()` with **9 theorems** (`table_matches_model` plus all 8 safety/precedence theorems), `0 sorry`, and `0 axiom`.
- **TLA+ / TLC (`#30`, `formal/tla/CnsK8sSecretBootstrapLock.tla`):** Models concurrent `init_k8s_secrets` lock acquisition, monotonic `bootstrap_epoch` rotation, and read-only pod secret mounting. Verified with `CnsK8sSecretBootstrapLock_Fixed.cfg` (`42` states, PASS) and `CnsK8sSecretBootstrapLock_Buggy.cfg` (`6` states, expected violation FAIL).
- **`$0` Sim-Lab (`#32`, `k8s_portable_deploy_and_security_gates`):** Run via `cns sim-lab --suite k8s` (or `--suite all`, `32` scenarios total). Exercises bundled and external rendering, hostile manifest rejection (`ClusterRole`, secret write verbs, DNS annotations, missing TLS, root containers), secret bootstrap idempotency, rotation, tracked-directory refusal, and board control directive visibility.
- **CI Ratchet (`check_v220_epic079_k8s_ratchets`):** Blocks network imports in `cns_deploy.py`, `ClusterRole`/`ClusterRoleBinding`, secret write verbs, DNS annotations, privileged/writable containers, and missing formal registrations.

### Remote HTTP MCP Board Snapshot & Broadcast Control Directives

Alongside Kubernetes deployment, remote HTTP MCP clients benefit from two coordinated visibility fixes:

- **Clearance-matched default on `cns_board_snapshot`:** When an HTTP bearer token carries explicit non-public `allowed_scopes` and a profile cleared for scoped non-public access (and `multi_user` is false), omitting `exclude_private` resolves to `false` so viewer clearance governs visibility — matching the tool schema. Explicit `exclude_private: true`, public-only or `None` scopes, `readonly`, `inbox_only`, and `multi_user` remain strictly fail-closed, and other HTTP read tools keep their existing defaults.
- **Broadcast control directive preservation:** Pure helper `is_broadcast_control_directive()` in `framework/cns_board.py` identifies unscoped broadcast `[ATC -> ...]` and `[CONTROL -> ...]` directives (`kind: "directive"`, broadcast target `@all`/`@bots`/`@grokbots`, no private `epic`/`card`/`paths` or `scope_id`). They are never tagged `local_private` or dropped during filtering; when `exclude_private` is active, incidental private tokens or paths inside the body are scrubbed to `[redacted]` while preserving the directive header intact.

### Troubleshooting & Honest Operational Limits

- **`deny_invalid_namespace`:** Use a lowercase RFC-1123 label (`swarmcns`, `swarmcns-prod`) and never target `kube-system`, `kube-public`, or `kube-node-lease`.
- **`deny_external_postgres_without_tls`:** Set `--postgres-sslmode require`, `verify-ca`, or `verify-full` (or include `?sslmode=require` in `--external-postgres-url`).
- **`init-secrets` refuses output path:** Default output is `.cns-local/k8s-secrets/<namespace>/secrets.yaml` (gitignored). Do not point `--output` inside a Git-tracked directory.
- **Secret updates do not auto-restart pods:** Rotating a Kubernetes `Secret` updates mounted files asynchronously; trigger `kubectl rollout restart deployment/swarmcns-cns-mcp -n <ns>` so `entrypoint.sh` re-stages the `0o600` in-memory token store.
- **No built-in Ingress or TLS termination:** SwarmCNS intentionally does not manage DNS, certificates, or cluster Ingress controllers. Expose `cns-mcp:8766` through your organization's existing Ingress, Gateway API, mesh, or tunnel.

[↑ Back to Top](#table-of-contents)

---

## Related Documentation

- [Cloud Workers & Sandbox Handbook](CLOUD_WORKERS_AND_SANDBOX_HANDBOOK.md)
- [Chief of Staff MCP Handbook](CHIEF_OF_STAFF_MCP_HANDBOOK.md)
- [Hyperscale Swarms & Self-Hosting Scaling Handbook](HYPERSCALE_SWARMS_HANDBOOK.md)
- [Formal Verification Handbook](FORMAL_VERIFICATION_HANDBOOK.md)
- [Installation Guide](../INSTALLATION.md) · [CLI Reference](../CLI_REFERENCE.md) · [Architecture](../ARCHITECTURE.md) · [Security Model](../../SECURITY.md) · [Verification](../VERIFICATION.md)

[↑ Back to Top](#table-of-contents)
