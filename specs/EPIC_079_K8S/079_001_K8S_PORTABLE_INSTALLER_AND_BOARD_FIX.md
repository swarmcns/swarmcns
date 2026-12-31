---
id: SPEC_079_001_K8S
title: "Portable Single-Namespace Kubernetes Installer & Board Directive Visibility Fix"
epic: EPIC_079_K8S
work_sections:
  - "§1 Board Snapshot Clearance Default & Broadcast ATC Directive Protection"
  - "§2 Offline K8s Deploy Engine, Security Gate & Out-of-Band Secret Bootstrap"
  - "§3 Cloud-Agnostic Single-Namespace Helm Chart, OCI Dockerfile & Registry Workflows"
  - "§4 Formal Verification (Lean 4 #129, TLA+ #30), $0 Sim-Lab #32 & CI Ratchets"
  - "§5 Documentation, Handbook #60 & Assistant Knowledge Synchronization"
---

# SPEC_079_001_K8S — Portable Single-Namespace Kubernetes Installer & Board Directive Visibility Fix

## §1 Board Snapshot Clearance Default & Broadcast ATC Directive Protection
<!-- eos:work card:S1-01 -->

### Problem Statement

Remote HTTP MCP clients (e.g., Grokbot agents calling `cns_board_snapshot` over Streamable-HTTP MCP with a bearer token whose `allowed_scopes` and profile grant access to `repo_private` or `local_private` scopes) experienced two compounding bugs:

1. **Implicit `exclude_private` mismatch:** `cns_board_snapshot`'s tool schema states `exclude_private` defaults to `false`, yet `_resolve_exclude_private_req()` forced `True` for all HTTP read calls when `exclude_private` was omitted, even when the authenticated token explicitly held non-public `allowed_scopes` and a profile cleared for scoped non-public access (`owner_readonly`, `primitives`, `core`, `cos`, `full`).
2. **Broadcast ATC/control directives dropped as private:** When `exclude_private=True` ran `filter_board_records_for_private()` and `_filter_board_messages_and_snapshot_for_viewer()`, broadcast `[ATC -> GROKBOTS: HOLD|RESUME]` / `[CONTROL -> ...]` directives (`kind: "directive"`, `to: "@all"`, no private `epic`/`card`/`paths`, no private `scope_id`) were dropped whenever prose incidentally matched a private epic/repo/path token — causing bots to miss `RESUME` (staying paused indefinitely) or miss `HOLD` (writing during maintenance).

### Contract & Security Invariants

1. **Clearance-matched default on `cns_board_snapshot`:**
   - In `_resolve_exclude_private_req(server, args, *, for_resource=False, for_write=False, default_from_clearance=False)`:
     - Explicit `args["exclude_private"]` ALWAYS wins (caller passing `exclude_private=True` always filters).
     - `server_allowed` subset of `{"public"}` -> ALWAYS returns `True`.
     - `server.profile in ("readonly", "inbox_only")` -> ALWAYS returns `True`.
     - `multi_user=True` -> `_resolve_server_viewer()` STILL enforces `ceil_exclude=True`.
     - `server.profile == "cloud_worker"` -> `local_private` STILL unconditionally stripped; `allowed_scopes` intersection applies.
     - On HTTP (`is_http=True`), when `default_from_clearance=True` (used by `_tool_board_snapshot`) and `_profile_allows_scoped_nonpublic(server)` and `server_allowed is not None` and `not frozenset(server_allowed).issubset({"public"})`: returns `False` so `eff_viewer` intersects with `server_allowed` (e.g., `["public", "repo_private"]` sees `public + repo_private`, STILL cannot see `local_private`; `["public"]` or `None` STILL fails closed to public-only).
   - Existing HTTP fail-closed behavior for other read tools (`cns_overview`, etc.) when `default_from_clearance=False` remains unchanged, preserving all existing tests and security contracts.
2. **Broadcast ATC/control directive protection (`is_broadcast_control_directive`):**
   - Pure helper `framework/cns_board.py:is_broadcast_control_directive(row)` returns `True` iff:
     - `kind` is `"directive"` (case-insensitive)
     - `scope_id` is empty/`None`/`"public"` and `private` is not `True`
     - `epic`, `from_epic`, `to_epic`, `epic_id`, `card`, `card_id`, `card_uid`, `uid`, `paths`, `owns_paths` are all empty/None
     - `to` targets broadcast (`@all`, `@bots`, `@grokbots`, or starts with `@all`)
     - Message text (unwrapped if fenced) starts with `^\[(?:ATC|CONTROL)\s*->\s*[^\]\r\n]{1,64}\]` (case-insensitive).
   - Broadcast ATC/control directives are NEVER inferred as `local_private` on post, and NEVER dropped by `is_board_record_private()` or `_is_board_row_out_of_scope()`.
   - **PRIV-06 redaction under `exclude_private=True`:** If a public-only viewer reads a broadcast control directive whose prose incidentally contains a `local_private` path or private token from `scope`, the directive is **preserved** (never dropped), while incidental private-scope tokens/paths in its body are scrubbed to `[redacted]` (preserving the `[ATC -> ...]` / `[CONTROL -> ...]` header intact).

---

## §2 Offline K8s Deploy Engine, Security Gate & Out-of-Band Secret Bootstrap
<!-- eos:work card:S1-02 -->

### `framework/cns_deploy.py` (100% Pure-Stdlib, Zero Network Imports)

1. **Pure 256-State Finite Security Gate (`evaluate_k8s_deploy_gate`):**
   - Deterministic fail-closed gate exported live to `formal/lean/CnsFormal/K8sDeployGateMatrix.lean` (`#129`):
     - `namespace_valid: bool` — RFC-1123 DNS label (`^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$`), rejecting reserved system namespaces (`kube-system`, `kube-public`, `kube-node-lease`).
     - `single_namespace_confined: bool` — every rendered resource belongs strictly to the single configured namespace.
     - `rbac_namespace_only: bool` — strictly `Role` + `RoleBinding` in the single namespace; zero `ClusterRole` / `ClusterRoleBinding`.
     - `app_secret_readonly_only: bool` — running pods only mount read-only K8s `Secret` / External Secrets; zero Secret/Vault write verbs or IAM.
     - `zero_in_app_dns_management: bool` — zero ExternalDNS, Route53, Cloudflare DNS, Azure DNS, or registrar annotations/controllers.
     - `postgres_tls_valid: bool` — `postgres.mode == "bundled"` OR (`postgres.mode == "external"` with `sslmode` in `{"require", "verify-ca", "verify-full"}`).
     - `containers_hardened: bool` — every container sets `runAsNonRoot: true`, `readOnlyRootFilesystem: true`, `allowPrivilegeEscalation: false`, `capabilities.drop: ["ALL"]`, `seccompProfile.type: RuntimeDefault`.
     - `no_cloud_lockin: bool` — zero required AWS/Azure/GCP-only APIs, CRDs, or hardcoded cloud StorageClasses.
   - Verdicts (strict precedence):
     `deny_invalid_namespace`, `deny_multi_namespace_escape`, `deny_cluster_role_write`, `deny_app_secret_write_access`, `deny_in_app_dns_management`, `deny_external_postgres_without_tls`, `deny_unhardened_container`, `deny_cloud_provider_lockin`, `allow_k8s_deploy`.
2. **Manifest & Values Renderer + Static Manifest Auditor:**
   - `render_k8s_values(...)`: produces clean `values.yaml` override for `deploy/charts/swarmcns/` for any namespace (default `swarmcns`), `postgres.mode` (`bundled` | `external`), optional `image_registry`, and optional `storage_class`.
   - `render_k8s_manifests(...)`: pure-Python offline renderer generating complete, valid multi-document Kubernetes YAML (works with or without `helm` installed) for single-namespace deployment of `campaigns-steward`, `enclaves-custodian`, `cns-mcp`, and conditional `postgres` StatefulSet + PVC (`bundled`) or external Postgres Secret wiring (`external` with `sslmode=require`).
   - `audit_k8s_manifests(yaml_text, *, expected_namespace, postgres_mode)`: parses any rendered K8s YAML (whether from `helm template` or `render_k8s_manifests`), evaluates all 8 security booleans, calls `evaluate_k8s_deploy_gate(...)`, and returns structured findings + verdict.
3. **Out-of-Band Secret Bootstrap (`init_k8s_secrets`):**
   - Generates strong cryptographic keys locally (`secrets.token_urlsafe(32)` + SHA-256 hashed MCP bearer tokens for `mcp_http_tokens.json` + Postgres credentials + HMAC/signing keys) under an exclusive `0o600` advisory lock (`flock` / `msvcrt`) with atomic temp-file-and-rename writes.
   - Modes: `k8s-secret` (writes `0o600` K8s `Secret` YAML strictly outside tracked Git paths — default `.cns-local/k8s-secrets/<namespace>/secrets.yaml`, refusing tracked repo directories!) or `external-secrets` (writes secret-free `ExternalSecret` placeholder template).
   - Never overwrites existing secrets unless `rotate=True` (fenced by monotonic `bootstrap_epoch`, verified in TLA+ `#30`).
4. **In-Cluster Read-Only Secret Bootstrap & Pod Proxy (`deploy/docker/cns-mcp/`):**
   - Preserves constitutional `framework/cns_mcp_http.py` (loopback-only `127.0.0.1` + `McpHttpAuthGateMatrix.lean`) **100% unmodified**.
   - At container start, `deploy/docker/cns-mcp/entrypoint.sh` stages the read-only mounted Kubernetes `Secret` (`/etc/swarmcns/secrets/mcp_http_tokens.json`, `readOnly: true`, `0o400`) into an ephemeral `emptyDir` (`medium: Memory`, `0o700`) as a regular `0o600` file (resolving kubelet `..data` symlinks safely without any Secret write permissions or disk persistence), launches unmodified loopback `cns mcp serve --transport http --host 127.0.0.1 --port 18766`, and runs `deploy/docker/cns-mcp/k8s_pod_proxy.py` on `:8766` (requiring `KUBERNETES_SERVICE_HOST`, strict `Host` header validation for `<svc>.<ns>.svc.cluster.local` + `$POD_IP`, forwarding `/mcp` + `/health` + `/readyz` strictly to `127.0.0.1:18766`).

---

## §3 Cloud-Agnostic Single-Namespace Helm Chart, OCI Dockerfile & Registry Workflows
<!-- eos:work card:S1-03 -->

1. **Helm v3 Chart (`deploy/charts/swarmcns/`):**
   - `Chart.yaml` (`apiVersion: v2`, `type: application`, `version: 0.1.0`, `appVersion: "2.19.1"`), `values.yaml`, `values-bundled-postgres.yaml`, `values-external-postgres.yaml`, `.helmignore`, `README.md`.
   - Single configurable namespace (`{{ .Release.Namespace }}`, optional `namespace.create: false` / `namespace.name: swarmcns`).
   - All 4 workloads: `cns-mcp`, `campaigns-steward`, `enclaves-custodian`, and conditional `postgres` StatefulSet + PVC (`postgres.mode: bundled` default; `postgres.mode: external` omits StatefulSet/PVC and enforces `sslmode` in `require|verify-ca|verify-full` via Helm `fail`).
   - Strict VP-Engineering security posture: `Role` + `RoleBinding` only (zero `ClusterRole`), read-only mounted `Secret` / `ExternalSecret` only (zero Secret write RBAC/IAM), zero DNS/registrar management, `automountServiceAccountToken: false`, `runAsNonRoot: true`, `readOnlyRootFilesystem: true`, `allowPrivilegeEscalation: false`, `capabilities.drop: ["ALL"]`, `seccompProfile.type: RuntimeDefault`, intra-namespace `NetworkPolicy`.
2. **Reproducible `cns-mcp` OCI Image (`deploy/docker/cns-mcp/`):**
   - Multi-stage `Dockerfile` (`python:3.12-slim`), builds SwarmCNS wheel from repo root, installs offline wheel into minimal runtime stage, runs as non-root UID `10001`, `HEALTHCHECK` against `/health`, `entrypoint.sh` invoking `cns-mcp` / `cns mcp serve --transport http --in-cluster`.
3. **GHCR Release Workflow (`.github/workflows/publish-cns-mcp-oci.yml`):**
   - SHA-pinned GitHub Actions, least-privilege permissions, builds multi-arch (`linux/amd64`, `linux/arm64`) `ghcr.io/swarmcns/cns-mcp` + SBOM/provenance attestation + OCI Helm chart push on `v*.*.*` tags and `workflow_dispatch`.
4. **Enterprise ACR / Private Registry Build & Push Script (`deploy/scripts/build-and-push-acr.sh`):**
   - Portable script supporting Azure ACR, AWS ECR, GCP Artifact Registry, and Harbor; dry-run by default (`--dry-run` / `--push`), immutable version + Git SHA tags, zero stored credentials, emits exact `helm upgrade --install` command.

---

## §4 Formal Verification (Lean 4 #129, TLA+ #30), $0 Sim-Lab #32 & CI Ratchets
<!-- eos:work card:S2-01 -->

1. **CLI Wiring (`framework/epic.py`):** Lazy-loaded `cns deploy k8s | init-secrets | validate` subcommands (`0ms` Tier-0 startup overhead).
2. **Live-Exported Lean 4 `#129` (`formal/lean/CnsFormal/K8sDeployGateMatrix.lean`):** Generated by `scripts/export_cns_tables_to_lean.py --write` directly from `cns_deploy.evaluate_k8s_deploy_gate`, verified under `python3 -O scripts/export_cns_tables_to_lean.py --check` and `lake --dir formal/lean build` (`0 sorry`, `0 axiom`, `table_matches_model` + 8 VP-Engineering safety theorems).
3. **Paired TLA+ `#30` (`formal/tla/CnsK8sSecretBootstrapLock.tla`):** Models concurrent `cns deploy init-secrets` lock acquisition, monotonic rotation epochs, and read-only pod secret mount non-interference; verified with `_Fixed.cfg` (PASS) and `_Buggy.cfg` (expected invariant violation) via `scripts/run_tlc.py`.
4. **`$0` Sim-Lab `#32` (`k8s_portable_deploy_and_security_gates` in `framework/cns_sim.py`):** Exercises bundled & external Postgres manifest rendering, hostile manifest rejection (ClusterRole, Secret write, DNS annotations, missing `sslmode=require`, root container), out-of-band `init-secrets` idempotency + rotation + tracked-dir refusal, in-cluster read-only Secret mount + Bearer auth, and `cns_board_snapshot` ATC directive visibility.
5. **CI Ratchet (`check_v220_epic079_k8s_ratchets` in `scripts/check_cns_invariants.py`):** Enforces `cns_deploy.py` offline purity, Helm chart security invariants (zero `ClusterRole`, zero Secret write verbs, zero DNS management, non-root/read-only rootfs), and Lean `#129` / TLA+ `#30` registration.

---

## §5 Documentation, Handbook #60 & Assistant Knowledge Synchronization
<!-- eos:work card:S2-02 -->

- New Handbook `#60`: `docs/handbooks/KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md` + `docs/handbooks/README.md` (`59 -> 60`).
- Sync `docs/ARCHITECTURE.md`, `docs/PLATFORM_ARCHITECTURE_MAP.md`, `docs/CLI_REFERENCE.md`, `docs/INSTALLATION.md`, `framework/CNS_ASSISTANT_KNOWLEDGE.md`, `framework/cns_control.py`, `tests/test_cns_assistant.py`, `README.md` (+ `docs/i18n/README.*.md` SHA-256 sync), `specs/CNS_HOME.md`, and `docs/VERIFICATION.md`.
