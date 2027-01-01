# Pluggable DeployTarget SPI

SwarmCNS ships a zero-dependency deployment target interface (`framework/cns_deploy_spi.py`) so you can run SwarmCNS on any runtime without adding cloud SDKs to core. The built-in `k8s` target wraps the offline Kubernetes generator (`framework/cns_deploy.py`), and external packages plug in via Python entry points.

## How It Works

Every adapter implements the `DeployTarget` protocol and exposes four attributes plus four lifecycle methods:

| Member | Purpose |
| :--- | :--- |
| `name` | Lowercase identifier (`^[a-z0-9][a-z0-9._-]{0,63}$`), unique across targets |
| `capabilities` | Non-empty set of lowercase capability tokens (for example, `provision`, `validate`, `edge_preview`) |
| `egress_policy` | One of `none`, `scoped_https`, `allowlist`, or `unrestricted` |
| `secret_isolation` | One of `readonly_mount`, `env_secret_ref`, `external_vault`, or `shared_plaintext` |
| `validate(spec)` | Verify configuration or rendered artifacts before touching any runtime |
| `provision(spec)` | Render or create deployment resources and return a result dict with `ok` |
| `status(spec)` | Report health or artifact metadata without returning raw secret values |
| `teardown(spec)` | Tear down resources cleanly, or fail closed if the target is offline-only |

## Fail-Closed Security Gate

Before any lifecycle method runs, `dispatch_deploy_target()` evaluates the 64-state `evaluate_deploy_target_gate()` (`formal/lean/CnsFormal/DeployTargetGateMatrix.lean`). If any check fails, dispatch stops immediately and never invokes your adapter:

1. **Target registered** — unknown targets return `deny_unregistered_target`.
2. **Posture valid** — repository posture must be `public`, `private_may_publish`, `private_team`, or `local_only`.
3. **PRIV-06 isolation** — private data cannot deploy to a public target or under a `public` / `private_may_publish` posture.
4. **Egress policy** — `none` and `allowlist` pass by default; `scoped_https` requires `--allow-scoped-https` and `unrestricted` requires `--allow-unrestricted-egress`.
5. **Secret isolation** — `shared_plaintext` is always rejected (`deny_secret_isolation`).
6. **Operation supported** — only `validate`, `provision`, `status`, and `teardown` are accepted.

## CLI Quick Start

```sh
cns deploy targets
cns deploy targets --json
cns deploy run --target k8s --op validate --namespace swarmcns
cns deploy run --target k8s --op provision --namespace swarmcns --output swarmcns.yaml --audit
cns sim-lab --suite deploy_spi --json
```

All existing Kubernetes commands (`cns deploy k8s`, `cns deploy init-secrets`, `cns deploy validate`) remain unchanged.

## Build a Drop-In Adapter in Under 60 Lines

The same pattern works for **Cloudflare Computer**, **Docker/Compose**, **Railway**, **Fly.io**, **Modal**, **E2B**, or internal company clouds. Keep any cloud SDK inside your adapter package so SwarmCNS core stays offline and dependency-free.

```python
from typing import Any, Mapping


class CustomDeployTarget:
    name = "my-runtime"
    capabilities = frozenset({"validate", "provision", "status", "teardown"})
    egress_policy = "allowlist"          # none | scoped_https | allowlist | unrestricted
    secret_isolation = "external_vault"  # readonly_mount | env_secret_ref | external_vault

    def validate(self, spec: Mapping[str, Any]) -> dict[str, Any]:
        env = spec.get("env", "staging")
        return {"ok": bool(env), "target": self.name, "env": env}

    def provision(self, spec: Mapping[str, Any]) -> dict[str, Any]:
        # Call your platform SDK here (Docker, Fly.io, Railway, Modal, E2B, Cloudflare, etc.)
        return {"ok": True, "target": self.name, "endpoint": spec.get("endpoint", "")}

    def status(self, spec: Mapping[str, Any]) -> dict[str, Any]:
        return {"ok": True, "target": self.name, "state": "ready"}

    def teardown(self, spec: Mapping[str, Any]) -> dict[str, Any]:
        return {"ok": True, "target": self.name, "removed": False}


def load_target() -> CustomDeployTarget:
    return CustomDeployTarget()
```

Expose the factory from your package's `pyproject.toml`:

```toml
[project.entry-points."swarmcns.deploy_targets"]
my-runtime = "my_pkg.deploy_adapter:load_target"
```

After installing your package (`pip install -e .`), `cns deploy targets` discovers it automatically. Entry points cannot shadow built-in targets like `k8s`, and broken third-party plugins are reported as diagnostics without blocking built-in discovery.

## Mapping Common Runtimes

| Runtime | Typical `egress_policy` | Typical `secret_isolation` | Notes |
| :--- | :--- | :--- | :--- |
| **Kubernetes** (built-in `k8s`) | `none` (`scoped_https` opt-in) | `readonly_mount` | Offline manifest/values generator + static security audit |
| **Docker / Compose** | `none` or `allowlist` | `readonly_mount` | Mount secrets from `0o600` files outside tracked Git dirs |
| **Cloudflare Computer** | `allowlist` | `external_vault` | Use Worker secrets/bindings; keep tokens out of source |
| **Railway / Fly.io** | `allowlist` | `env_secret_ref` | Reference platform-managed secret variables only |
| **Modal / E2B** | `scoped_https` or `allowlist` | `external_vault` | Require explicit `--allow-scoped-https` for outbound HTTPS |
| **Internal clouds** | `none` or `allowlist` | `external_vault` | Pair with `private_team` or `local_only` posture |

## Related Documentation

- [CLI Reference](CLI_REFERENCE.md) — full `cns deploy` flag tables
- [Portable Single-Namespace Kubernetes Deployment Handbook](handbooks/KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md) — built-in `k8s` target guide
- [Architecture Overview](ARCHITECTURE.md) — core module boundaries and security invariants
