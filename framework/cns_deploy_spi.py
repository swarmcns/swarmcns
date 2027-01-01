"""Pluggable DeployTarget SPI for SwarmCNS.

Pure Python 3.9+ standard library module with zero network imports and lazy
``importlib.metadata`` discovery (zero import-time overhead when only built-in
targets are used).

Provides:
- :class:`DeployTarget`: runtime-checkable protocol defining the portable
  deployment adapter contract (``name``, ``capabilities``, ``egress_policy``,
  ``secret_isolation``, ``provision``, ``validate``, ``status``, ``teardown``).
- :func:`evaluate_deploy_target_gate`: pure 64-state fail-closed security gate
  enforcing target registration, repository posture, PRIV-06 isolation, egress
  policy, secret isolation, and operation support.
- Built-in target registry with the offline single-namespace ``k8s`` target
  wrapping :mod:`cns_deploy`.
- Lazy ``importlib.metadata`` entry-point discovery for group
  ``"swarmcns.deploy_targets"``.
- :func:`dispatch_deploy_target`: fail-closed generic dispatcher that evaluates
  the security gate before invoking any adapter lifecycle method.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import AbstractSet, Any, Mapping, Protocol, runtime_checkable


DEPLOY_TARGET_SPI_VERSION: str = "1.0"
DEPLOY_TARGET_ENTRY_POINT_GROUP: str = "swarmcns.deploy_targets"

VALID_EGRESS_POLICIES: tuple[str, ...] = (
    "none",
    "scoped_https",
    "allowlist",
    "unrestricted",
)

VALID_SECRET_ISOLATION_MODES: tuple[str, ...] = (
    "readonly_mount",
    "env_secret_ref",
    "external_vault",
    "shared_plaintext",
)

VALID_DEPLOY_POSTURES: tuple[str, ...] = (
    "public",
    "private_may_publish",
    "private_team",
    "local_only",
)

VALID_DEPLOY_OPERATIONS: tuple[str, ...] = (
    "validate",
    "provision",
    "status",
    "teardown",
)

DEPLOY_TARGET_GATE_DECISIONS: tuple[str, ...] = (
    "deny_unregistered_target",
    "deny_invalid_posture",
    "deny_priv06_violation",
    "deny_egress_policy",
    "deny_secret_isolation",
    "deny_unsupported_operation",
    "allow_deploy_target",
)

_TARGET_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_CAPABILITY_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_PUBLIC_POSTURES: frozenset[str] = frozenset({"public", "private_may_publish"})
_SAFE_SECRET_ISOLATION_MODES: frozenset[str] = frozenset(
    {"readonly_mount", "env_secret_ref", "external_vault"}
)

_REGISTRY_LOCK = threading.RLock()
_BUILTIN_TARGETS: dict[str, DeployTarget] = {}
_BUILTIN_SOURCES: dict[str, str] = {}
_CUSTOM_TARGETS: dict[str, DeployTarget] = {}
_CUSTOM_SOURCES: dict[str, str] = {}


@runtime_checkable
class DeployTarget(Protocol):
    """Contract implemented by built-in and pluggable deployment targets."""

    name: str
    capabilities: AbstractSet[str]
    egress_policy: str
    secret_isolation: str

    def provision(self, spec: Mapping[str, Any]) -> dict[str, Any]:
        """Render or provision deployment resources from ``spec``."""
        ...

    def validate(self, spec: Mapping[str, Any]) -> dict[str, Any]:
        """Validate ``spec`` or rendered artifacts against security invariants."""
        ...

    def status(self, spec: Mapping[str, Any]) -> dict[str, Any]:
        """Return target status metadata without leaking secret values."""
        ...

    def teardown(self, spec: Mapping[str, Any]) -> dict[str, Any]:
        """Tear down or decline destructive teardown of target resources."""
        ...


@dataclass(frozen=True)
class DeployTargetDescriptor:
    """Safe, serializable metadata describing a discovered deployment target."""

    name: str
    source: str
    capabilities: tuple[str, ...]
    egress_policy: str
    secret_isolation: str
    operations: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "source": self.source,
            "capabilities": list(self.capabilities),
            "egress_policy": self.egress_policy,
            "secret_isolation": self.secret_isolation,
            "operations": list(self.operations),
        }


def evaluate_deploy_target_gate(
    target_registered: bool,
    posture_valid: bool,
    priv06_safe: bool,
    egress_policy_ok: bool,
    secret_isolation_ok: bool,
    operation_supported: bool,
) -> str:
    """Pure 64-state fail-closed security gate for pluggable deploy targets."""
    if not target_registered:
        return "deny_unregistered_target"
    if not posture_valid:
        return "deny_invalid_posture"
    if not priv06_safe:
        return "deny_priv06_violation"
    if not egress_policy_ok:
        return "deny_egress_policy"
    if not secret_isolation_ok:
        return "deny_secret_isolation"
    if not operation_supported:
        return "deny_unsupported_operation"
    return "allow_deploy_target"


def is_posture_valid(posture: str) -> bool:
    """Return True iff ``posture`` is a known SwarmCNS privacy posture."""
    return isinstance(posture, str) and posture in VALID_DEPLOY_POSTURES


def is_posture_priv06_safe(
    posture: str,
    *,
    target_is_public: bool = False,
    contains_private_data: bool = False,
) -> bool:
    """Check PRIV-06 posture isolation fail-closed.

    Private data may never be deployed to a public target or under a ``public``
    or ``private_may_publish`` repository posture.
    """
    if not is_posture_valid(posture):
        return False
    if contains_private_data and (bool(target_is_public) or posture in _PUBLIC_POSTURES):
        return False
    return True


def is_egress_policy_allowed(
    egress_policy: str,
    *,
    allow_scoped_https: bool = False,
    allow_unrestricted: bool = False,
) -> bool:
    """Check whether a target egress policy satisfies current operator opt-ins."""
    if not isinstance(egress_policy, str) or egress_policy not in VALID_EGRESS_POLICIES:
        return False
    if egress_policy in ("none", "allowlist"):
        return True
    if egress_policy == "scoped_https":
        return bool(allow_scoped_https or allow_unrestricted)
    if egress_policy == "unrestricted":
        return bool(allow_unrestricted)
    return False


def is_secret_isolation_allowed(secret_isolation: str) -> bool:
    """Check whether a target secret isolation mode prevents plaintext sharing."""
    return (
        isinstance(secret_isolation, str)
        and secret_isolation in _SAFE_SECRET_ISOLATION_MODES
    )


def _normalize_capabilities(raw: Any) -> tuple[str, ...]:
    if isinstance(raw, (str, bytes)):
        raise ValueError("DeployTarget.capabilities must be a collection of strings, not a bare string")
    try:
        items = list(raw)
    except TypeError as exc:
        raise ValueError("DeployTarget.capabilities must be iterable") from exc
    if not items:
        raise ValueError("DeployTarget.capabilities must not be empty")
    normalized: set[str] = set()
    for item in items:
        if not isinstance(item, str) or not _CAPABILITY_RE.fullmatch(item):
            raise ValueError(f"invalid capability token {item!r}")
        normalized.add(item)
    return tuple(sorted(normalized))


def validate_deploy_target(target: Any) -> DeployTargetDescriptor:
    """Validate a candidate ``DeployTarget`` instance and return its descriptor."""
    name = getattr(target, "name", None)
    if not isinstance(name, str) or not _TARGET_NAME_RE.fullmatch(name):
        raise ValueError(
            f"DeployTarget.name must match {_TARGET_NAME_RE.pattern!r}, got {name!r}"
        )

    capabilities = _normalize_capabilities(getattr(target, "capabilities", None))

    egress_policy = getattr(target, "egress_policy", None)
    if not isinstance(egress_policy, str) or egress_policy not in VALID_EGRESS_POLICIES:
        raise ValueError(
            f"DeployTarget.egress_policy must be one of {VALID_EGRESS_POLICIES}, got {egress_policy!r}"
        )

    secret_isolation = getattr(target, "secret_isolation", None)
    if (
        not isinstance(secret_isolation, str)
        or secret_isolation not in VALID_SECRET_ISOLATION_MODES
    ):
        raise ValueError(
            f"DeployTarget.secret_isolation must be one of {VALID_SECRET_ISOLATION_MODES}, "
            f"got {secret_isolation!r}"
        )

    for op in VALID_DEPLOY_OPERATIONS:
        fn = getattr(target, op, None)
        if not callable(fn):
            raise ValueError(f"DeployTarget {name!r} is missing callable method {op!r}")

    return DeployTargetDescriptor(
        name=name,
        source="unknown",
        capabilities=capabilities,
        egress_policy=egress_policy,
        secret_isolation=secret_isolation,
        operations=VALID_DEPLOY_OPERATIONS,
    )


def _import_cns_deploy() -> Any:
    """Lazily import ``cns_deploy`` to avoid circular import overhead."""
    try:
        import cns_deploy  # noqa: PLC0415

        return cns_deploy
    except ImportError:
        from . import cns_deploy  # type: ignore[no-redef]  # noqa: PLC0415

        return cns_deploy


def _parse_strict_bool(value: Any, field_name: str, *, default: bool = False) -> bool:
    """Strictly parse a boolean spec field without treating ``'false'`` as ``True``."""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        low = value.strip().lower()
        if low == "true":
            return True
        if low == "false":
            return False
    raise ValueError(f"invalid boolean value for {field_name!r}: {value!r}")


def _parse_strict_replicas(value: Any, *, default: int = 1) -> int:
    """Strictly parse replicas without coercing ``0`` or ``bool`` to ``1``."""
    if value is None:
        return default
    if isinstance(value, bool):
        raise ValueError(f"invalid replicas value (boolean not allowed): {value!r}")
    return int(value)


class K8sDeployTarget:
    """Built-in offline single-namespace Kubernetes ``DeployTarget`` adapter."""

    name: str = "k8s"
    capabilities: frozenset[str] = frozenset(
        {
            "offline_render",
            "static_audit",
            "helm_values",
            "secret_bootstrap",
            "single_namespace",
            "bundled_postgres",
            "external_postgres_tls",
            "network_policy",
            "validate",
            "provision",
            "status",
        }
    )
    egress_policy: str = "none"
    secret_isolation: str = "readonly_mount"

    def validate(self, spec: Mapping[str, Any]) -> dict[str, Any]:
        cns_deploy = _import_cns_deploy()
        namespace = str(spec.get("namespace") or cns_deploy.DEFAULT_K8S_NAMESPACE)
        postgres_mode = str(spec.get("postgres_mode") or "bundled")
        allow_llm_https_egress = _parse_strict_bool(
            spec.get("allow_llm_https_egress"), "allow_llm_https_egress", default=False
        )

        yaml_text = spec.get("manifests")
        if yaml_text is None:
            yaml_text = spec.get("yaml")
        if yaml_text is None and spec.get("file"):
            file_arg = str(spec["file"])
            yaml_text = cns_deploy._read_via_spi(Path(file_arg).expanduser())

        if yaml_text is None:
            yaml_text = cns_deploy.render_k8s_manifests(
                namespace=namespace,
                postgres_mode=postgres_mode,
                postgres_sslmode=spec.get("postgres_sslmode"),
                external_postgres_url=spec.get("external_postgres_url"),
                image_registry=spec.get("image_registry"),
                image_tag=spec.get("image_tag"),
                mcp_image_tag=spec.get("mcp_image_tag"),
                steward_image_tag=spec.get("steward_image_tag"),
                custodian_image_tag=spec.get("custodian_image_tag"),
                storage_class=spec.get("storage_class"),
                secrets_mode=str(spec.get("secrets_mode") or "k8s-secret"),
                secret_name=str(spec.get("secret_name") or cns_deploy.DEFAULT_SECRET_NAME),
                create_namespace=_parse_strict_bool(
                    spec.get("create_namespace"), "create_namespace", default=False
                ),
                replicas=_parse_strict_replicas(spec.get("replicas"), default=1),
                release_name=str(spec.get("release_name") or cns_deploy.DEFAULT_RELEASE_NAME),
                allow_llm_https_egress=allow_llm_https_egress,
            )

        audit = cns_deploy.audit_k8s_manifests(
            str(yaml_text),
            expected_namespace=namespace,
            postgres_mode=postgres_mode,
            allow_llm_https_egress=allow_llm_https_egress,
        )
        return dict(audit)

    def provision(self, spec: Mapping[str, Any]) -> dict[str, Any]:
        cns_deploy = _import_cns_deploy()
        namespace = str(spec.get("namespace") or cns_deploy.DEFAULT_K8S_NAMESPACE)
        postgres_mode = str(spec.get("postgres_mode") or "bundled")
        fmt = str(spec.get("format") or "manifests")
        if fmt not in ("manifests", "values"):
            raise ValueError(f"invalid k8s format {fmt!r}; expected 'manifests' or 'values'")
        allow_llm_https_egress = _parse_strict_bool(
            spec.get("allow_llm_https_egress"), "allow_llm_https_egress", default=False
        )
        do_audit = _parse_strict_bool(spec.get("audit"), "audit", default=True)

        kwargs: dict[str, Any] = {
            "namespace": namespace,
            "postgres_mode": postgres_mode,
            "postgres_sslmode": spec.get("postgres_sslmode"),
            "external_postgres_url": spec.get("external_postgres_url"),
            "image_registry": spec.get("image_registry"),
            "image_tag": spec.get("image_tag"),
            "mcp_image_tag": spec.get("mcp_image_tag"),
            "steward_image_tag": spec.get("steward_image_tag"),
            "custodian_image_tag": spec.get("custodian_image_tag"),
            "storage_class": spec.get("storage_class"),
            "secrets_mode": str(spec.get("secrets_mode") or "k8s-secret"),
            "secret_name": str(spec.get("secret_name") or cns_deploy.DEFAULT_SECRET_NAME),
            "create_namespace": _parse_strict_bool(
                spec.get("create_namespace"), "create_namespace", default=False
            ),
            "replicas": _parse_strict_replicas(spec.get("replicas"), default=1),
            "release_name": str(spec.get("release_name") or cns_deploy.DEFAULT_RELEASE_NAME),
            "allow_llm_https_egress": allow_llm_https_egress,
        }

        if fmt == "values":
            rendered = str(cns_deploy.render_k8s_values(**kwargs))
            audit_result: dict[str, Any] | None = None
        else:
            rendered = str(cns_deploy.render_k8s_manifests(**kwargs))
            audit_result = (
                dict(
                    cns_deploy.audit_k8s_manifests(
                        rendered,
                        expected_namespace=namespace,
                        postgres_mode=postgres_mode,
                        allow_llm_https_egress=allow_llm_https_egress,
                    )
                )
                if do_audit
                else None
            )
            if audit_result is not None and not audit_result.get("ok"):
                return {
                    "ok": False,
                    "mode": "offline",
                    "format": fmt,
                    "namespace": namespace,
                    "audit": audit_result,
                }

        output_path = spec.get("output_path") or spec.get("output")
        result: dict[str, Any] = {
            "ok": True,
            "mode": "offline",
            "format": fmt,
            "namespace": namespace,
            "postgres_mode": postgres_mode,
            "egress_policy": "scoped_https" if allow_llm_https_egress else self.egress_policy,
            "secret_isolation": self.secret_isolation,
        }
        if audit_result is not None:
            result["audit"] = audit_result
        if output_path:
            out_path = Path(str(output_path)).expanduser()
            cns_deploy._write_via_spi(out_path, rendered, repo_root=cns_deploy._find_git_root(out_path))
            result["output_path"] = str(out_path)
        else:
            result["content"] = rendered
        return result

    def status(self, spec: Mapping[str, Any]) -> dict[str, Any]:
        cns_deploy = _import_cns_deploy()
        namespace = str(spec.get("namespace") or cns_deploy.DEFAULT_K8S_NAMESPACE)
        postgres_mode = str(spec.get("postgres_mode") or "bundled")
        allow_llm_https_egress = _parse_strict_bool(
            spec.get("allow_llm_https_egress"), "allow_llm_https_egress", default=False
        )
        ns_ok, ns_err = cns_deploy.validate_k8s_namespace(namespace)

        payload: dict[str, Any] = {
            "ok": bool(ns_ok),
            "mode": "offline",
            "target": self.name,
            "namespace": namespace,
            "namespace_valid": bool(ns_ok),
            "postgres_mode": postgres_mode,
            "egress_policy": "scoped_https" if allow_llm_https_egress else self.egress_policy,
            "secret_isolation": self.secret_isolation,
            "live_cluster_queried": False,
        }
        if not ns_ok:
            payload["error"] = ns_err

        output_path = spec.get("output_path") or spec.get("output") or spec.get("file")
        if output_path:
            p = Path(str(output_path)).expanduser()
            payload["output_path"] = str(p)
            payload["artifact_exists"] = p.is_file()
        return payload

    def teardown(self, spec: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "ok": False,
            "supported": False,
            "mode": "offline",
            "target": self.name,
            "namespace": str(spec.get("namespace") or "swarmcns"),
            "error": (
                "Offline k8s target never deletes cluster resources autonomously; "
                "run kubectl delete or helm uninstall explicitly."
            ),
        }


def ensure_builtin_targets() -> None:
    """Register built-in deployment targets idempotently."""
    with _REGISTRY_LOCK:
        if "k8s" not in _BUILTIN_TARGETS:
            k8s_target = K8sDeployTarget()
            validate_deploy_target(k8s_target)
            _BUILTIN_TARGETS["k8s"] = k8s_target
            _BUILTIN_SOURCES["k8s"] = "builtin"


def register_deploy_target(
    target: DeployTarget,
    *,
    builtin: bool = False,
    source: str = "custom",
    allow_override: bool = False,
) -> DeployTargetDescriptor:
    """Validate and register a ``DeployTarget`` in the in-process registry."""
    desc = validate_deploy_target(target)
    with _REGISTRY_LOCK:
        ensure_builtin_targets()
        if builtin:
            if desc.name in _BUILTIN_TARGETS and not allow_override:
                raise ValueError(f"built-in deploy target {desc.name!r} is already registered")
            _BUILTIN_TARGETS[desc.name] = target
            _BUILTIN_SOURCES[desc.name] = source or "builtin"
            return DeployTargetDescriptor(
                name=desc.name,
                source=_BUILTIN_SOURCES[desc.name],
                capabilities=desc.capabilities,
                egress_policy=desc.egress_policy,
                secret_isolation=desc.secret_isolation,
                operations=desc.operations,
            )

        if desc.name in _BUILTIN_TARGETS:
            raise ValueError(
                f"custom deploy target {desc.name!r} cannot shadow built-in target"
            )
        if desc.name in _CUSTOM_TARGETS and not allow_override:
            raise ValueError(f"deploy target {desc.name!r} is already registered")
        _CUSTOM_TARGETS[desc.name] = target
        _CUSTOM_SOURCES[desc.name] = source or "custom"
        return DeployTargetDescriptor(
            name=desc.name,
            source=_CUSTOM_SOURCES[desc.name],
            capabilities=desc.capabilities,
            egress_policy=desc.egress_policy,
            secret_isolation=desc.secret_isolation,
            operations=desc.operations,
        )


def unregister_deploy_target(name: str) -> bool:
    """Remove a custom deploy target by name (refuses removing built-in targets)."""
    with _REGISTRY_LOCK:
        ensure_builtin_targets()
        if name in _BUILTIN_TARGETS:
            raise ValueError(f"cannot unregister built-in deploy target {name!r}")
        removed = _CUSTOM_TARGETS.pop(name, None) is not None
        _CUSTOM_SOURCES.pop(name, None)
        return removed


def clear_custom_deploy_targets() -> None:
    """Clear all runtime-registered custom deploy targets (built-ins stay intact)."""
    with _REGISTRY_LOCK:
        _CUSTOM_TARGETS.clear()
        _CUSTOM_SOURCES.clear()


def _load_entry_points(group: str = DEPLOY_TARGET_ENTRY_POINT_GROUP) -> list[Any]:
    """Lazily query ``importlib.metadata`` entry points for ``group``."""
    import importlib.metadata  # noqa: PLC0415

    eps = importlib.metadata.entry_points()
    if hasattr(eps, "select"):
        return list(eps.select(group=group))
    if isinstance(eps, Mapping):
        return list(eps.get(group, ()))
    return [ep for ep in eps if getattr(ep, "group", None) == group]


def _resolve_entry_point_targets(loaded: Any) -> list[Any]:
    """Normalize a loaded entry-point object into one or more target candidates."""
    if isinstance(loaded, DeployTarget):
        return [loaded]
    if callable(loaded):
        produced = loaded()
        if produced is None:
            return []
        if isinstance(produced, DeployTarget):
            return [produced]
        if isinstance(produced, (list, tuple, set)):
            return list(produced)
        return [produced]
    if isinstance(loaded, (list, tuple, set)):
        return list(loaded)
    return [loaded]


def discover_deploy_targets_with_diagnostics(
    *,
    include_entry_points: bool = True,
    entry_points_loader: Any = None,
) -> tuple[dict[str, DeployTarget], dict[str, str], list[dict[str, str]]]:
    """Discover built-in, custom, and entry-point ``DeployTarget`` adapters.

    Returns ``(targets_by_name, sources_by_name, diagnostics)`` without allowing
    untrusted or broken entry points to crash built-in discovery or shadow
    built-in targets.
    """
    ensure_builtin_targets()
    diagnostics: list[dict[str, str]] = []
    with _REGISTRY_LOCK:
        targets: dict[str, DeployTarget] = dict(_BUILTIN_TARGETS)
        sources: dict[str, str] = dict(_BUILTIN_SOURCES)
        custom_snapshot = list(_CUSTOM_TARGETS.items())
        custom_sources = dict(_CUSTOM_SOURCES)

    for name, target in custom_snapshot:
        if name in targets:
            continue
        try:
            desc = validate_deploy_target(target)
            if desc.name != name:
                raise ValueError(
                    f"custom target {name!r} mutated its name to {desc.name!r}"
                )
            if desc.name in _BUILTIN_TARGETS or desc.name in targets:
                raise ValueError(
                    f"custom target {desc.name!r} collides with already registered target"
                )
            targets[desc.name] = target
            sources[desc.name] = custom_sources.get(name, "custom")
        except Exception as exc:  # noqa: BLE001
            diagnostics.append(
                {
                    "entry_point": f"custom:{name}",
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
    if include_entry_points:
        loader = entry_points_loader or _load_entry_points
        try:
            eps = list(loader(DEPLOY_TARGET_ENTRY_POINT_GROUP))
        except TypeError:
            try:
                eps = list(loader())
            except Exception as exc:  # noqa: BLE001
                diagnostics.append(
                    {
                        "entry_point": "<loader>",
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                )
                eps = []
        except Exception as exc:  # noqa: BLE001
            diagnostics.append(
                {
                    "entry_point": "<loader>",
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
            eps = []

        for ep in eps:
            ep_name = str(getattr(ep, "name", "<unnamed>"))
            try:
                loaded = ep.load()
                candidates = _resolve_entry_point_targets(loaded)
                if not candidates:
                    raise ValueError("entry point returned no DeployTarget instances")
                staged: dict[str, DeployTarget] = {}
                for candidate in candidates:
                    desc = validate_deploy_target(candidate)
                    if desc.name in _BUILTIN_TARGETS:
                        raise ValueError(
                            f"entry point {ep_name!r} cannot shadow built-in target {desc.name!r}"
                        )
                    if desc.name in targets or desc.name in staged:
                        raise ValueError(
                            f"entry point {ep_name!r} collides with already registered target {desc.name!r}"
                        )
                    staged[desc.name] = candidate
                for staged_name, staged_target in staged.items():
                    targets[staged_name] = staged_target
                    sources[staged_name] = f"entry_point:{ep_name}"
            except Exception as exc:  # noqa: BLE001
                diagnostics.append(
                    {
                        "entry_point": ep_name,
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                )

    return targets, sources, diagnostics


def discover_deploy_targets(
    *,
    include_entry_points: bool = True,
    entry_points_loader: Any = None,
) -> dict[str, DeployTarget]:
    """Return mapping of target name to discovered ``DeployTarget`` adapter."""
    targets, _sources, _diagnostics = discover_deploy_targets_with_diagnostics(
        include_entry_points=include_entry_points,
        entry_points_loader=entry_points_loader,
    )
    return targets


def get_deploy_target(
    name: str,
    *,
    include_entry_points: bool = True,
    entry_points_loader: Any = None,
) -> DeployTarget | None:
    """Look up a single discovered deploy target by name."""
    if not isinstance(name, str) or not name:
        return None
    targets = discover_deploy_targets(
        include_entry_points=include_entry_points,
        entry_points_loader=entry_points_loader,
    )
    return targets.get(name)


def list_deploy_targets(
    *,
    include_entry_points: bool = True,
    entry_points_loader: Any = None,
) -> list[dict[str, Any]]:
    """Return sorted JSON-safe descriptors for all discovered deploy targets."""
    targets, sources, _diagnostics = discover_deploy_targets_with_diagnostics(
        include_entry_points=include_entry_points,
        entry_points_loader=entry_points_loader,
    )
    out: list[dict[str, Any]] = []
    for name in sorted(targets):
        desc = validate_deploy_target(targets[name])
        out.append(
            DeployTargetDescriptor(
                name=desc.name,
                source=sources.get(name, "unknown"),
                capabilities=desc.capabilities,
                egress_policy=desc.egress_policy,
                secret_isolation=desc.secret_isolation,
                operations=desc.operations,
            ).to_dict()
        )
    return out


def _effective_egress_policy(target: DeployTarget, spec: Mapping[str, Any]) -> str:
    """Compute effective egress policy for gate evaluation.

    For the built-in ``k8s`` target, opting in to ``allow_llm_https_egress``
    upgrades the effective policy from ``"none"`` to ``"scoped_https"`` so it
    explicitly passes through the fail-closed egress gate.
    """
    base = str(getattr(target, "egress_policy", ""))
    if getattr(target, "name", "") == "k8s":
        try:
            allow_llm = _parse_strict_bool(
                spec.get("allow_llm_https_egress"), "allow_llm_https_egress", default=False
            )
        except ValueError:
            return "invalid"
        if allow_llm:
            return "scoped_https"
    return base


def dispatch_deploy_target(
    target_name: str,
    operation: str,
    spec: Mapping[str, Any] | None = None,
    *,
    posture: str = "private_may_publish",
    target_is_public: bool = False,
    contains_private_data: bool = False,
    allow_scoped_https: bool = False,
    allow_unrestricted_egress: bool = False,
    include_entry_points: bool = True,
    entry_points_loader: Any = None,
) -> dict[str, Any]:
    """Evaluate all fail-closed gates and dispatch ``operation`` on ``target_name``.

    Never invokes the target adapter when any gate denies execution.
    """
    eff_spec: dict[str, Any] = dict(spec) if isinstance(spec, Mapping) else {}
    targets, sources, diagnostics = discover_deploy_targets_with_diagnostics(
        include_entry_points=include_entry_points,
        entry_points_loader=entry_points_loader,
    )
    target = targets.get(target_name) if isinstance(target_name, str) else None
    target_registered = target is not None
    posture_ok = is_posture_valid(posture)
    priv06_ok = is_posture_priv06_safe(
        posture,
        target_is_public=target_is_public,
        contains_private_data=contains_private_data,
    )

    if target is not None:
        eff_egress = _effective_egress_policy(target, eff_spec)
        eff_secret = str(getattr(target, "secret_isolation", ""))
        egress_ok = is_egress_policy_allowed(
            eff_egress,
            allow_scoped_https=allow_scoped_https,
            allow_unrestricted=allow_unrestricted_egress,
        )
        secret_ok = is_secret_isolation_allowed(eff_secret)
        op_supported = (
            isinstance(operation, str)
            and operation in VALID_DEPLOY_OPERATIONS
            and callable(getattr(target, operation, None))
        )
    else:
        eff_egress = ""
        eff_secret = ""
        egress_ok = False
        secret_ok = False
        op_supported = False

    decision = evaluate_deploy_target_gate(
        target_registered=target_registered,
        posture_valid=posture_ok,
        priv06_safe=priv06_ok,
        egress_policy_ok=egress_ok,
        secret_isolation_ok=secret_ok,
        operation_supported=op_supported,
    )

    checks = {
        "target_registered": target_registered,
        "posture_valid": posture_ok,
        "priv06_safe": priv06_ok,
        "egress_policy_ok": egress_ok,
        "secret_isolation_ok": secret_ok,
        "operation_supported": op_supported,
    }

    if decision != "allow_deploy_target" or target is None:
        payload: dict[str, Any] = {
            "ok": False,
            "decision": decision,
            "target": str(target_name),
            "operation": str(operation),
            "egress_policy": eff_egress,
            "secret_isolation": eff_secret,
            "checks": checks,
        }
        if diagnostics:
            payload["diagnostics"] = diagnostics
        return payload

    try:
        op_fn = getattr(target, operation)
        raw_result = op_fn(eff_spec)
        if not isinstance(raw_result, dict):
            raise TypeError(
                f"DeployTarget {target.name!r}.{operation}() must return dict, got {type(raw_result).__name__}"
            )
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "decision": decision,
            "target": target.name,
            "source": sources.get(target.name, "unknown"),
            "operation": operation,
            "egress_policy": eff_egress,
            "secret_isolation": eff_secret,
            "checks": checks,
            "error": f"{type(exc).__name__}: {exc}",
        }

    ok_flag = bool(raw_result.get("ok", True))
    out: dict[str, Any] = {
        "ok": ok_flag,
        "decision": decision,
        "target": target.name,
        "source": sources.get(target.name, "unknown"),
        "operation": operation,
        "egress_policy": eff_egress,
        "secret_isolation": eff_secret,
        "checks": checks,
        "result": raw_result,
    }
    if diagnostics:
        out["diagnostics"] = diagnostics
    return out


__all__ = [
    "DEPLOY_TARGET_ENTRY_POINT_GROUP",
    "DEPLOY_TARGET_GATE_DECISIONS",
    "DEPLOY_TARGET_SPI_VERSION",
    "DeployTarget",
    "DeployTargetDescriptor",
    "K8sDeployTarget",
    "VALID_DEPLOY_OPERATIONS",
    "VALID_DEPLOY_POSTURES",
    "VALID_EGRESS_POLICIES",
    "VALID_SECRET_ISOLATION_MODES",
    "clear_custom_deploy_targets",
    "discover_deploy_targets",
    "discover_deploy_targets_with_diagnostics",
    "dispatch_deploy_target",
    "ensure_builtin_targets",
    "evaluate_deploy_target_gate",
    "get_deploy_target",
    "is_egress_policy_allowed",
    "is_posture_priv06_safe",
    "is_posture_valid",
    "is_secret_isolation_allowed",
    "list_deploy_targets",
    "register_deploy_target",
    "unregister_deploy_target",
    "validate_deploy_target",
]
