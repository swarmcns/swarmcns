# SwarmCNS Helm Chart (Single-Namespace, Cloud-Agnostic)

Deploy `cns-mcp`, `campaigns-steward`, `enclaves-custodian`, and either a bundled Postgres `StatefulSet` or an external TLS-enforced Postgres database inside a single Kubernetes namespace.

## Security Posture

- **Single namespace only:** `Role` and `RoleBinding` scoped strictly to the release namespace; zero `ClusterRole` or `ClusterRoleBinding`.
- **Read-only secrets:** Running pods mount pre-created Kubernetes `Secret` (or `ExternalSecret` read-only pull) volumes as read-only; zero secret-write RBAC verbs.
- **Zero DNS management:** No ExternalDNS, Route53, Cloudflare DNS, Azure DNS, or registrar annotations.
- **Hardened containers:** Application containers run as non-root UID `10001` and bundled Postgres runs as non-root UID `70` (`postgres:16-alpine`), all with `readOnlyRootFilesystem: true`, `allowPrivilegeEscalation: false`, `capabilities.drop: ["ALL"]`, `seccompProfile.type: RuntimeDefault`, and `automountServiceAccountToken: false`.
- **Cloud-agnostic:** `storageClassName` is optional and empty by default so any cluster's default storage class works out of the box.

## Quick Start

### Bundled Postgres (default)

```bash
helm upgrade --install swarmcns oci://ghcr.io/swarmcns/charts/swarmcns \
  --version 0.1.0 \
  --namespace swarmcns --create-namespace \
  -f values-bundled-postgres.yaml
```

### External Postgres (TLS required)

```bash
helm upgrade --install swarmcns oci://ghcr.io/swarmcns/charts/swarmcns \
  --version 0.1.0 \
  --namespace swarmcns --create-namespace \
  -f values-external-postgres.yaml \
  --set postgres.external.host=db.example.internal \
  --set postgres.external.database=swarmcns
```

External Postgres requires `postgres.external.sslMode` to be one of `require`, `verify-ca`, or `verify-full`. The chart fails closed at render time for any weaker setting.

## Secrets Setup

Create the per-component Secrets (`<existingSecretName>-mcp`, `<existingSecretName>-campaigns`, `<existingSecretName>-enclaves`, `<existingSecretName>-postgres`, default prefix `swarmcns-secrets`) out of band before installing using `cns deploy init-secrets --namespace swarmcns`, or set `secrets.mode=external-secrets` to pull read-only from your existing namespace-scoped `SecretStore` (`ClusterSecretStore` is blocked by chart validation). All Secret volumes mount read-only with `defaultMode: 256` (`0400`).

Per-component Secret keys (enforcing zero LLM keys on `enclaves-custodian` and `postgres`):
- **`swarmcns-secrets-mcp`**: `mcp_http_tokens.json`, `database_url`, `signing_key`, `session_signing_key`, plus optional operator-selected LLM keys.
- **`swarmcns-secrets-campaigns`**: `database_url`, `signing_key`, `session_signing_key`, plus optional operator-selected LLM keys.
- **`swarmcns-secrets-enclaves`**: `CNS_ENC_CUSTODIAN_ADMIN_TOKEN`, `signing_key` (zero LLM keys, zero database credentials).
- **`swarmcns-secrets-postgres`**: `postgres_user`, `postgres_password` (zero LLM keys).

## Configuration Overview

| Key | Default | Description |
| --- | --- | --- |
| `namespace.create` | `false` | Create the namespace manifest in-chart (prefer `helm --create-namespace`). |
| `namespace.name` | `""` | Optional explicit namespace name; defaults to `.Release.Namespace`. |
| `imageRegistry` | `ghcr.io/swarmcns` | Default container registry for private mirrors (ACR, ECR, GAR, Harbor). |
| `postgres.mode` | `bundled` | `bundled` deploys an in-namespace StatefulSet; `external` wires TLS-enforced external DB. |
| `postgres.external.sslMode` | `require` | Must be `require`, `verify-ca`, or `verify-full` when `postgres.mode=external`. |
| `secrets.mode` | `k8s-secret` | `k8s-secret` (pre-created read-only Secret) or `external-secrets` (`ExternalSecret` pull). |
| `secrets.externalSecrets.llmKeyNames` | `[]` | Optional uppercase LLM key names (`^[A-Z][A-Z0-9_]{1,63}$`) pulled via `ExternalSecret`. |
| `networkPolicy.enabled` | `true` | Enforce intra-namespace ingress/egress NetworkPolicies. |
| `networkPolicy.allowLlmHttpsEgress` | `false` | Opt-in TCP `443` egress strictly for `cns-mcp` and `campaigns-steward` pods (`enclaves-custodian` and `postgres` stay zero-internet-egress). |
| `postgres.bundled.persistence.storageClassName` | `""` | Empty uses cluster default StorageClass (no vendor lock-in). |
