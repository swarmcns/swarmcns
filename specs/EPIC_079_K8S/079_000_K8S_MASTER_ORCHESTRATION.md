# EPIC_079_K8S — Master Orchestration: Portable K8s Installer & Board Directive Fix

**Epic ID:** `EPIC_079_K8S`  
**Spec:** [`079_001_K8S_PORTABLE_INSTALLER_AND_BOARD_FIX.md`](079_001_K8S_PORTABLE_INSTALLER_AND_BOARD_FIX.md)  
**Live State:** [`_cns/STATE.md`](_cns/STATE.md) · [`_cns/DECISIONS.md`](_cns/DECISIONS.md)

## Objective

Deliver two high-priority platform upgrades in one clean, formally verified epic:

1. **Wave 1 P1 Bug Roll-In (`S1-01`, promoted from `INB-20261231-013`):** Fix `cns_board_snapshot` so its implicit `exclude_private` default matches its documented schema (`false` when viewer/token clearance allows, fail-closed otherwise) AND broadcast ATC/control directives (`[ATC -> ...]` / `[CONTROL -> ...]`) addressed to bots are never mistakenly dropped as private while strictly preserving `PRIV-06` non-interference.
2. **Portable, Cloud-Agnostic Single-Namespace Kubernetes Installer (`S1-02`, `S1-03`, `S2-01`, `S2-02`, `S3-01`):** Ship `cns deploy k8s` / `cns deploy init-secrets` / `cns deploy validate`, a production-ready cloud-agnostic Helm v3 chart (`deploy/charts/swarmcns/`) deploying `campaigns-steward`, `enclaves-custodian`, `cns-mcp`, and pluggable `postgres.mode: bundled | external` (`sslmode=require`) into a single configurable namespace (default `swarmcns`), a reproducible OCI Dockerfile (`deploy/docker/cns-mcp/Dockerfile`), GHCR OCI release workflow (`.github/workflows/publish-cns-mcp-oci.yml`), enterprise ACR/private registry push script (`deploy/scripts/build-and-push-acr.sh`), strictly gated in-cluster read-only Secret mount support in `framework/cns_mcp_http.py`, live-exported Lean 4 `#129` (`K8sDeployGateMatrix.lean`), paired TLA+ `#30` (`CnsK8sSecretBootstrapLock.tla`), `$0` Sim-Lab `#32` (`k8s_portable_deploy_and_security_gates`), AST/manifest CI ratchets, and Handbook `#60` (`KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md`).

## Execution DAG

- **Wave 1 (Parallel `workspace: "share"`, Gemini Helium High):**
  - `S1-01`: Fix `cns_board_snapshot` clearance default & broadcast ATC/control directive visibility (`framework/cns_mcp.py`, `framework/cns_board.py`, `framework/streams.py`).
  - `S1-02`: Implement offline `framework/cns_deploy.py` (`evaluate_k8s_deploy_gate`, `init_k8s_secrets`, `render_k8s_values`, `render_k8s_manifests`, `audit_k8s_manifests`) + in-cluster read-only Secret support in `framework/cns_mcp_http.py`.
  - `S1-03`: Author cloud-agnostic Helm v3 chart (`deploy/charts/swarmcns/`), reproducible `cns-mcp` OCI Dockerfile (`deploy/docker/cns-mcp/`), GHCR workflow (`.github/workflows/publish-cns-mcp-oci.yml`), and enterprise ACR build/push script (`deploy/scripts/build-and-push-acr.sh`).
- **Wave 2 (Depends on Wave 1):**
  - `S2-01`: Wire `cns deploy` CLI (`framework/epic.py`), live-export Lean 4 `#129` (`K8sDeployGateMatrix.lean`), add paired TLA+ `#30` (`CnsK8sSecretBootstrapLock.tla`), add `$0` Sim-Lab `#32` (`framework/cns_sim.py`), and add AST/manifest CI ratchets (`scripts/check_cns_invariants.py`).
  - `S2-02`: Add Handbook `#60`, sync Architecture/Platform Map/CLI Reference/Installation/Assistant Knowledge/`cns_control.py`/`README.md` + `docs/i18n/` + `specs/CNS_HOME.md` + `docs/VERIFICATION.md`.
- **Wave 3 (Depends on Wave 2):**
  - `S3-01`: Deep Multi-Plane Cross-Seam Bug Hunt, full pytest/Lean/TLC/Sim-Lab/Docker/manifest verification, Cold Cross-Model `@verifier` (`Gemini Carbon (Medium)`) `VERDICT: PASS (0 P0, 0 P1, 0 P2)`, `ship-check --strict`, push `origin/main`, set Sentinel `epic_079_k8s_done` `READY`, and post ATC handoff.

## Non-Goals

- Cutting or pushing a new PyPI/GitHub SemVer release tag (version stays at `2.19.1` on `main`; ATC coordinates the release train).
- Adding cloud-provider-specific Terraform/Pulumi modules, ExternalDNS/registrar automation, or pod-side secret write permissions.
