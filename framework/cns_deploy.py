"""Offline, single-namespace Kubernetes deployment engine for SwarmCNS.

Pure Python 3.9+ standard library module with zero network imports and lazy
YAML loading (PyYAML when installed, pure-stdlib ``cns_yaml_fallback``
otherwise).

Provides:
- ``evaluate_k8s_deploy_gate``: pure 256-state fail-closed security gate.
- ``validate_k8s_namespace`` and ``validate_external_postgres_url``.
- ``render_k8s_values`` and ``render_k8s_manifests`` for single-namespace
  deployments of ``cns-mcp``, ``campaigns-steward``, ``enclaves-custodian``,
  and conditional ``postgres`` (``bundled`` StatefulSet+PVC or ``external``
  TLS-required Secret wiring).
- ``audit_k8s_manifests``: static multi-document YAML security auditor.
- ``init_k8s_secrets``: locked, atomic out-of-band secret bootstrapper
  (``k8s-secret`` or secret-free ``external-secrets`` template).
- ``main_deploy``: CLI helper for ``cns deploy k8s | init-secrets | validate | targets | run``.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import hashlib
import json
import os
import re
import secrets
import stat
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

try:
    from _atomic import acquire_pidlock, read_text_safe
    import cns_storage
    import cns_storage_git  # noqa: F401 - registers default git_plain factory
except ImportError:  # pragma: no cover - package-relative fallback
    from ._atomic import acquire_pidlock, read_text_safe  # type: ignore[no-redef]
    from . import cns_storage  # type: ignore[no-redef]
    from . import cns_storage_git  # type: ignore[no-redef] # noqa: F401


K8S_DEPLOY_GATE_DECISIONS: tuple[str, ...] = (
    "deny_invalid_namespace",
    "deny_multi_namespace_escape",
    "deny_cluster_role_write",
    "deny_app_secret_write_access",
    "deny_in_app_dns_management",
    "deny_external_postgres_without_tls",
    "deny_unhardened_container",
    "deny_cloud_provider_lockin",
    "allow_k8s_deploy",
)

RESERVED_K8S_NAMESPACES: frozenset[str] = frozenset(
    {"kube-system", "kube-public", "kube-node-lease"}
)

ALLOWED_EXTERNAL_POSTGRES_SSLMODES: frozenset[str] = frozenset(
    {"require", "verify-ca", "verify-full"}
)

VALID_POSTGRES_MODES: tuple[str, ...] = ("bundled", "external")
VALID_SECRET_MODES: tuple[str, ...] = ("k8s-secret", "external-secrets")
VALID_TOKEN_PROFILES: tuple[str, ...] = (
    "readonly",
    "inbox_only",
    "cloud_worker",
    "owner_readonly",
    "primitives",
    "core",
    "cos",
    "full",
)

DEFAULT_K8S_NAMESPACE: str = "swarmcns"
DEFAULT_RELEASE_NAME: str = "swarmcns"
DEFAULT_IMAGE_REGISTRY: str = "ghcr.io/swarmcns"
DEFAULT_IMAGE_REPO: str = "ghcr.io/swarmcns/cns-mcp"
DEFAULT_SECRET_NAME: str = "swarmcns-secrets"
DEFAULT_CONFIGMAP_NAME: str = "swarmcns-config"
DEFAULT_SERVICE_ACCOUNT_NAME: str = "swarmcns-app"
DEFAULT_ROLE_NAME: str = "swarmcns-app-role"
DEFAULT_ROLE_BINDING_NAME: str = "swarmcns-app-rolebinding"
_K8S_RBAC_GROUP: str = "rbac.authorization.k8s.io"
DEFAULT_NETPOL_NAME: str = "swarmcns-default-isolation"
DEFAULT_RUN_AS_UID: int = 10001
DEFAULT_POSTGRES_RUN_AS_UID: int = 70
DEFAULT_MCP_PROXY_PORT: int = 8766
DEFAULT_MCP_INTERNAL_PORT: int = 18766
DEFAULT_STEWARD_PORT: int = 8080
DEFAULT_CUSTODIAN_PORT: int = 8090
DEFAULT_POSTGRES_PORT: int = 5432
DEFAULT_REPO_ROOT_MOUNT: str = "/var/lib/swarmcns/repo"
CLOUD_WORKER_DEFAULT_TTL_SECONDS: int = 14400
CLOUD_WORKER_MIN_TTL_SECONDS: int = 60
CLOUD_WORKER_MAX_TTL_SECONDS: int = 86400

_RFC1123_LABEL_RE = re.compile(r"[a-z0-9](?:[-a-z0-9]{0,61}[a-z0-9])?")
_BLOCK_SCALAR_HEADER_RE = re.compile(r":\s*[|>][+-]?\d*\s*$|^-\s*[|>][+-]?\d*\s*$")
_DOC_START_RE = re.compile(r"^---(?:\s|$)")
_DOC_END_RE = re.compile(r"^\.\.\.(?:\s|$)")
_SAFE_LABEL_VALUE_RE = re.compile(r"[A-Za-z0-9](?:[-_.A-Za-z0-9]{0,61}[A-Za-z0-9])?")
_SAFE_TOKEN_LABEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_SCOPE_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}")
_PG_URL_RE = re.compile(
    r"^(?P<scheme>postgres(?:ql)?)://(?P<rest>[^\s]+)$",
    re.IGNORECASE,
)
_LLM_KEY_NAME_RE = re.compile(r"[A-Z][A-Z0-9_]{1,63}")
_LLM_KEY_DEFAULT_NAME: str = "GEMINI_API_KEY"
_LLM_INPUT_MAX_BYTES: int = 65536
_LLM_EGRESS_ALLOWED_COMPONENTS: frozenset[str] = frozenset({"cns-mcp", "campaigns-steward"})
_ALL_KNOWN_COMPONENTS: tuple[str, ...] = (
    "cns-mcp",
    "campaigns-steward",
    "enclaves-custodian",
    "postgres",
)
_LLM_HTTPS_PORT: int = 443

_WORKLOAD_KINDS: frozenset[str] = frozenset(
    {"Deployment", "StatefulSet", "DaemonSet", "Job", "CronJob", "Pod", "ReplicaSet"}
)
_CLUSTER_SCOPED_DISALLOWED_KINDS: frozenset[str] = frozenset(
    {
        "ClusterRole",
        "ClusterRoleBinding",
        "CustomResourceDefinition",
        "StorageClass",
        "PersistentVolume",
        "ClusterSecretStore",
        "MutatingWebhookConfiguration",
        "ValidatingWebhookConfiguration",
    }
)
_SECRET_WRITE_VERBS: frozenset[str] = frozenset(
    {"create", "update", "patch", "delete", "deletecollection", "write", "*"}
)
_SECRET_WRITE_RESOURCES: frozenset[str] = frozenset(
    {"secrets", "secret", "*", "externalsecrets", "secretstores"}
)
_DNS_KEY_TOKENS: tuple[str, ...] = (
    "external-dns.alpha.kubernetes.io",
    "external-dns.kubernetes.io",
    "external-dns",
    "route53",
    "cloudflare.com/dns",
    "cloudflare-dns",
    "dns.cloudflare",
    "azure-dns",
    "azuredns",
    "azure.dns",
    "cloud.google.com/dns",
    "cloud-dns",
    "clouddns",
    "dns.alpha.kubernetes.io",
    "dns.kubernetes.io",
    "dns-management",
    "godaddy",
    "namecheap",
)
_DNS_KINDS: frozenset[str] = frozenset(
    {"DNSEndpoint", "ManagedZone", "DNSRecord", "DNSRecordSet", "RecordSet"}
)
_DNS_IMAGE_TOKENS: tuple[str, ...] = (
    "external-dns",
    "route53",
    "cloudflare-dns",
    "azure-dns",
    "certbot-dns-",
)
_CLOUD_API_GROUP_TOKENS: tuple[str, ...] = (
    "eks.amazonaws.com",
    "aws.upbound.io",
    "elbv2.k8s.aws",
    "services.k8s.aws",
    "networking.gke.io",
    "cloud.google.com",
    "aks.azure.com",
    "azure.com",
    "karpenter.sh",
    "karpenter.k8s.aws",
)
_CLOUD_ANNOTATION_PREFIXES: tuple[str, ...] = (
    "service.beta.kubernetes.io/aws-",
    "service.beta.kubernetes.io/azure-",
    "service.beta.kubernetes.io/gcp-",
    "service.beta.kubernetes.io/do-",
    "eks.amazonaws.com/",
    "cloud.google.com/",
    "iam.gke.io/",
    "azure.workload.identity/",
)
_CLOUD_STORAGE_CLASSES: frozenset[str] = frozenset(
    {
        "gp2",
        "gp3",
        "io1",
        "io2",
        "managed-csi",
        "managed-premium",
        "default-azure",
        "azurefile",
        "azurefile-csi",
        "aws-ebs",
        "gce-pd",
        "standard-rwo",
        "premium-rwo",
    }
)
_CLOUD_PROVISIONER_TOKENS: tuple[str, ...] = (
    "ebs.csi.aws.com",
    "efs.csi.aws.com",
    "disk.csi.azure.com",
    "file.csi.azure.com",
    "pd.csi.storage.gke.io",
    "kubernetes.io/aws-ebs",
    "kubernetes.io/azure-disk",
    "kubernetes.io/azure-file",
    "kubernetes.io/gce-pd",
)
_CLOUD_VOLUME_PLUGINS: frozenset[str] = frozenset(
    {"awsElasticBlockStore", "azureDisk", "azureFile", "gcePersistentDisk"}
)
_CLOUD_INGRESS_CLASSES: frozenset[str] = frozenset(
    {"alb", "aws-alb", "gce", "gce-internal", "azure/application-gateway"}
)
_PG_URL_ENV_NAMES: frozenset[str] = frozenset(
    {"DATABASE_URL", "CAMPAIGNS_DATABASE_URL", "POSTGRES_URL", "PGURL", "SWARMCNS_DATABASE_URL"}
)
_EXPLICIT_LLM_SECRET_KEYS: frozenset[str] = frozenset(
    {
        "GEMINI_API_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "CAMPAIGNS_LLM_API_KEY",
    }
)
_ISOLATED_NO_LLM_COMPONENTS: frozenset[str] = frozenset({"enclaves-custodian", "postgres"})
_LLM_SECRET_COMPONENTS: frozenset[str] = frozenset({"cns-mcp", "campaigns-steward"})
_PG_SSLMODE_ENV_NAMES: tuple[str, ...] = (
    "CNS_POSTGRES_SSLMODE",
    "SWARMCNS_POSTGRES_SSLMODE",
    "POSTGRES_SSLMODE",
    "PGSSLMODE",
)
_DNS_APP_LABEL_VALUES: frozenset[str] = frozenset({"kube-dns", "coredns"})
_SECRET_DB_URL_KEYS: tuple[str, ...] = ("database_url", "database-url")


def _get_cns_version() -> str:
    """Resolve shipped SwarmCNS version lazily without hardcoding a SemVer literal."""
    try:
        import cns_version  # noqa: PLC0415

        ver = getattr(cns_version, "CNS_VERSION", None)
        if isinstance(ver, str) and ver.strip():
            return ver.strip()
    except ImportError:
        try:
            from . import cns_version as pkg_cns_version  # noqa: PLC0415

            ver = getattr(pkg_cns_version, "CNS_VERSION", None)
            if isinstance(ver, str) and ver.strip():
                return ver.strip()
        except ImportError:
            return "0.0.0-unknown"
    return "0.0.0-unknown"


def _load_yaml_module() -> Any:
    """Lazily load PyYAML or fall back to pure-stdlib ``cns_yaml_fallback``."""
    try:
        import yaml  # noqa: PLC0415

        return yaml
    except ModuleNotFoundError:
        try:
            import cns_yaml_fallback  # noqa: PLC0415

            return cns_yaml_fallback
        except ImportError:
            from . import cns_yaml_fallback  # noqa: PLC0415

            return cns_yaml_fallback


def _split_yaml_documents(text: str) -> list[str]:
    """Split a multi-document YAML string on standalone ``---`` markers."""
    docs: list[str] = []
    current: list[str] = []
    block_indent: int | None = None

    for line in text.splitlines():
        if block_indent is not None:
            stripped = line.lstrip(" ")
            if not stripped:
                current.append(line)
                continue
            indent = len(line) - len(stripped)
            if indent > block_indent:
                current.append(line)
                continue
            block_indent = None

        if _DOC_START_RE.match(line):
            chunk = "\n".join(current).strip()
            if chunk:
                docs.append(chunk)
            current = []
            continue

        if _DOC_END_RE.match(line):
            chunk = "\n".join(current).strip()
            if chunk:
                docs.append(chunk)
            current = []
            continue

        current.append(line)
        stripped = line.lstrip(" ")
        if stripped and not stripped.startswith("#") and _BLOCK_SCALAR_HEADER_RE.search(stripped):
            block_indent = len(line) - len(stripped)

    tail = "\n".join(current).strip()
    if tail:
        docs.append(tail)
    return docs


def _yaml_safe_load_all(text: str) -> list[Any]:
    """Parse multi-document YAML safely using PyYAML or pure-stdlib fallback."""
    if not isinstance(text, str):
        raise ValueError("YAML input must be a string")
    yaml_mod = _load_yaml_module()
    if hasattr(yaml_mod, "safe_load_all"):
        return [doc for doc in yaml_mod.safe_load_all(text) if doc is not None]
    results: list[Any] = []
    for chunk in _split_yaml_documents(text):
        parsed = yaml_mod.safe_load(chunk)
        if parsed is not None:
            results.append(parsed)
    return results


def _yaml_safe_dump(data: Any) -> str:
    yaml_mod = _load_yaml_module()
    rendered = yaml_mod.safe_dump(data, sort_keys=False, allow_unicode=True)
    return str(rendered) if rendered.endswith("\n") else f"{rendered}\n"


def _yaml_safe_dump_all(docs: Sequence[Any]) -> str:
    yaml_mod = _load_yaml_module()
    if hasattr(yaml_mod, "safe_dump_all"):
        rendered = yaml_mod.safe_dump_all(list(docs), sort_keys=False, allow_unicode=True)
        return str(rendered) if rendered.endswith("\n") else f"{rendered}\n"
    chunks = [_yaml_safe_dump(doc).rstrip("\n") for doc in docs if doc is not None]
    return ("\n---\n".join(chunks) + "\n") if chunks else ""


def evaluate_k8s_deploy_gate(
    namespace_valid: bool,
    single_namespace_confined: bool,
    rbac_namespace_only: bool,
    app_secret_readonly_only: bool,
    zero_in_app_dns_management: bool,
    postgres_tls_valid: bool,
    containers_hardened: bool,
    no_cloud_lockin: bool,
) -> str:
    """Pure 256-state fail-closed security gate for Kubernetes deployments."""
    if not namespace_valid:
        return "deny_invalid_namespace"
    if not single_namespace_confined:
        return "deny_multi_namespace_escape"
    if not rbac_namespace_only:
        return "deny_cluster_role_write"
    if not app_secret_readonly_only:
        return "deny_app_secret_write_access"
    if not zero_in_app_dns_management:
        return "deny_in_app_dns_management"
    if not postgres_tls_valid:
        return "deny_external_postgres_without_tls"
    if not containers_hardened:
        return "deny_unhardened_container"
    if not no_cloud_lockin:
        return "deny_cloud_provider_lockin"
    return "allow_k8s_deploy"


def validate_k8s_namespace(ns: str) -> tuple[bool, str]:
    """Validate a Kubernetes namespace as a non-reserved RFC-1123 DNS label."""
    if not isinstance(ns, str) or not ns:
        return False, "namespace must be a non-empty string"
    if not _RFC1123_LABEL_RE.fullmatch(ns):
        return (
            False,
            "namespace must be an RFC-1123 DNS label (lowercase letters, digits, internal hyphens, max 63 chars)",
        )
    if ns in RESERVED_K8S_NAMESPACES:
        return False, f"namespace '{ns}' is reserved and cannot be used for SwarmCNS"
    return True, ""


def _parse_postgres_url(url: str) -> tuple[bool, dict[str, Any], str]:
    """Pure-stdlib PostgreSQL URL parser (zero network imports, never echoes secrets)."""
    if not isinstance(url, str) or not url:
        return False, {}, "external Postgres URL must be a non-empty string"
    if any(ord(ch) < 32 or ch.isspace() for ch in url):
        return False, {}, "external Postgres URL must not contain whitespace or control characters"
    match = _PG_URL_RE.fullmatch(url)
    if not match:
        return False, {}, "external Postgres URL must use the postgres:// or postgresql:// scheme"

    scheme = match.group("scheme").lower()
    rest = match.group("rest")
    # Strip fragment safely if present.
    if "#" in rest:
        rest = rest.split("#", 1)[0]

    if "?" in rest:
        before_query, query = rest.split("?", 1)
    else:
        before_query, query = rest, ""

    if "/" in before_query:
        authority, dbname = before_query.split("/", 1)
    else:
        authority, dbname = before_query, ""

    if not authority:
        return False, {}, "external Postgres URL is missing host authority"

    # Use rsplit on '@' so passwords containing literal '@' parse correctly.
    if "@" in authority:
        _userinfo, hostport = authority.rsplit("@", 1)
    else:
        hostport = authority

    if not hostport:
        return False, {}, "external Postgres URL is missing host"

    host = ""
    port: int | None = None
    if hostport.startswith("["):
        if "]" not in hostport:
            return False, {}, "external Postgres URL contains malformed IPv6 host"
        host, after_bracket = hostport[1:].split("]", 1)
        if not host:
            return False, {}, "external Postgres URL contains empty IPv6 host"
        if after_bracket:
            if not after_bracket.startswith(":"):
                return False, {}, "external Postgres URL contains malformed host port separator"
            port_str = after_bracket[1:]
            if not port_str.isdigit() or not (1 <= int(port_str) <= 65535):
                return False, {}, "external Postgres URL contains invalid port"
            port = int(port_str)
    elif ":" in hostport:
        host, port_str = hostport.rsplit(":", 1)
        if not host:
            return False, {}, "external Postgres URL is missing host"
        if not port_str.isdigit() or not (1 <= int(port_str) <= 65535):
            return False, {}, "external Postgres URL contains invalid port"
        port = int(port_str)
    else:
        host = hostport

    if not host:
        return False, {}, "external Postgres URL is missing host"

    sslmodes: list[str] = []
    params: dict[str, list[str]] = {}
    if query:
        for pair in query.split("&"):
            if not pair:
                continue
            if "=" in pair:
                raw_k, raw_v = pair.split("=", 1)
            else:
                raw_k, raw_v = pair, ""
            if "%" in raw_k or ";" in raw_k:
                return (
                    False,
                    {},
                    "external Postgres URL query parameter keys must not contain '%' or ';'",
                )
            key = raw_k.strip().lower()
            val = raw_v.strip().lower()
            if key == "sslmode" and ("%" in raw_v or ";" in raw_v):
                return (
                    False,
                    {},
                    "external Postgres URL sslmode must not contain '%' or ';'",
                )
            params.setdefault(key, []).append(val)
            if key == "sslmode":
                sslmodes.append(val)

    return (
        True,
        {
            "scheme": scheme,
            "host": host,
            "port": port,
            "dbname": dbname,
            "params": params,
            "sslmodes": sslmodes,
        },
        "",
    )


def redact_url_credentials(url: str) -> str:
    """Redact userinfo credentials in a DSN/URL for safe human display."""
    if not isinstance(url, str) or "://" not in url:
        return "<invalid-url>"
    scheme, rest = url.split("://", 1)
    if "@" not in rest:
        return url
    authority, suffix = (rest.split("/", 1)[0], "/" + rest.split("/", 1)[1]) if "/" in rest else (rest, "")
    if "@" not in authority:
        return url
    _userinfo, hostport = authority.rsplit("@", 1)
    return f"{scheme}://***:***@{hostport}{suffix}"


def validate_external_postgres_url(url: str) -> tuple[bool, str]:
    """Validate an external PostgreSQL URL requires TLS (never logs raw passwords)."""
    ok, parsed, reason = _parse_postgres_url(url)
    if not ok:
        return False, reason
    sslmodes = parsed["sslmodes"]
    if not sslmodes:
        return (
            False,
            "external Postgres URL must specify sslmode=require, verify-ca, or verify-full",
        )
    if len(set(sslmodes)) > 1:
        return False, "external Postgres URL contains conflicting sslmode parameters"
    sslmode = sslmodes[0]
    if sslmode not in ALLOWED_EXTERNAL_POSTGRES_SSLMODES:
        return (
            False,
            f"external Postgres URL sslmode '{sslmode}' is not allowed; use require, verify-ca, or verify-full",
        )
    return True, ""


def _resolve_registry_prefix(image_registry: str | None) -> str:
    if image_registry and image_registry.strip():
        clean = image_registry.strip().rstrip("/")
        if clean.endswith("/cns-mcp"):
            clean = clean[: -len("/cns-mcp")]
        return clean or DEFAULT_IMAGE_REGISTRY
    return DEFAULT_IMAGE_REGISTRY


def _resolve_image_repo(image_registry: str | None, component: str = "cns-mcp") -> str:
    return f"{_resolve_registry_prefix(image_registry)}/{component}"


def _resolve_component_tag(
    component_tag: str | None,
    fallback_tag: str | None,
    default_version: str,
) -> str:
    if isinstance(component_tag, str) and component_tag.strip():
        return component_tag.strip()
    if isinstance(fallback_tag, str) and fallback_tag.strip():
        return fallback_tag.strip()
    return default_version


def _component_secret_names(base_secret_name: str) -> dict[str, str]:
    return {
        "cns-mcp": f"{base_secret_name}-mcp",
        "campaigns-steward": f"{base_secret_name}-campaigns",
        "enclaves-custodian": f"{base_secret_name}-enclaves",
        "postgres": f"{base_secret_name}-postgres",
    }


def _is_llm_secret_key_name(key: str) -> bool:
    upper = key.strip().upper()
    return (
        upper in _EXPLICIT_LLM_SECRET_KEYS
        or upper.endswith("_API_KEY")
        or upper.endswith("_LLM_API_KEY")
    )


def _validate_render_options(
    namespace: str,
    postgres_mode: str,
    postgres_sslmode: str | None,
    external_postgres_url: str | None,
    secrets_mode: str,
    secret_name: str,
    replicas: int,
    release_name: str,
) -> str:
    ns_ok, ns_err = validate_k8s_namespace(namespace)
    if not ns_ok:
        raise ValueError(ns_err)
    if postgres_mode not in VALID_POSTGRES_MODES:
        raise ValueError(
            f"invalid postgres_mode {postgres_mode!r}; expected one of {', '.join(VALID_POSTGRES_MODES)}"
        )
    if secrets_mode not in VALID_SECRET_MODES:
        raise ValueError(
            f"invalid secrets_mode {secrets_mode!r}; expected one of {', '.join(VALID_SECRET_MODES)}"
        )
    if not _RFC1123_LABEL_RE.fullmatch(secret_name):
        raise ValueError("secret_name must be a valid RFC-1123 DNS label")
    if len(secret_name) + len("-campaigns") > 63:
        raise ValueError("secret_name must be <= 53 characters to fit per-component secret suffixes")
    if not _RFC1123_LABEL_RE.fullmatch(release_name):
        raise ValueError("release_name must be a valid RFC-1123 DNS label")
    if isinstance(replicas, bool) or not isinstance(replicas, int) or replicas < 1:
        raise ValueError("replicas must be a positive integer")

    effective_sslmode = postgres_sslmode.strip().lower() if isinstance(postgres_sslmode, str) else ""
    if postgres_mode == "external":
        if external_postgres_url is not None:
            pg_ok, pg_err = validate_external_postgres_url(external_postgres_url)
            if not pg_ok:
                raise ValueError(pg_err)
            _, parsed, _ = _parse_postgres_url(external_postgres_url)
            effective_sslmode = parsed["sslmodes"][0]
        else:
            if not effective_sslmode:
                effective_sslmode = "require"
            if effective_sslmode not in ALLOWED_EXTERNAL_POSTGRES_SSLMODES:
                raise ValueError(
                    "external postgres_mode requires postgres_sslmode in require, verify-ca, or verify-full"
                )
    else:
        if not effective_sslmode:
            effective_sslmode = "disable"
    return effective_sslmode


def render_k8s_values(
    namespace: str = DEFAULT_K8S_NAMESPACE,
    *,
    postgres_mode: str = "bundled",
    postgres_sslmode: str | None = None,
    external_postgres_url: str | None = None,
    image_registry: str | None = None,
    image_tag: str | None = None,
    mcp_image_tag: str | None = None,
    steward_image_tag: str | None = None,
    custodian_image_tag: str | None = None,
    storage_class: str | None = None,
    secrets_mode: str = "k8s-secret",
    secret_name: str = DEFAULT_SECRET_NAME,
    create_namespace: bool = False,
    replicas: int = 1,
    release_name: str = DEFAULT_RELEASE_NAME,
    allow_llm_https_egress: bool = False,
    as_dict: bool = False,
) -> str | dict[str, Any]:
    """Render a Helm ``values.yaml`` override for ``deploy/charts/swarmcns/``."""
    effective_sslmode = _validate_render_options(
        namespace,
        postgres_mode,
        postgres_sslmode,
        external_postgres_url,
        secrets_mode,
        secret_name,
        replicas,
        release_name,
    )
    default_version = _get_cns_version()
    base_tag = image_tag.strip() if isinstance(image_tag, str) and image_tag.strip() else default_version
    mcp_tag = _resolve_component_tag(mcp_image_tag, base_tag, default_version)
    steward_tag = _resolve_component_tag(steward_image_tag, base_tag, default_version)
    custodian_tag = _resolve_component_tag(custodian_image_tag, base_tag, default_version)
    secret_names = _component_secret_names(secret_name)
    registry = _resolve_registry_prefix(image_registry)
    clean_storage_class = storage_class.strip() if isinstance(storage_class, str) else ""

    ext_host = ""
    ext_port = DEFAULT_POSTGRES_PORT
    ext_db = "swarmcns"
    if postgres_mode == "external" and external_postgres_url is not None:
        ok_pg, parsed_pg, _ = _parse_postgres_url(external_postgres_url)
        if ok_pg:
            ext_host = str(parsed_pg.get("host") or "")
            if isinstance(parsed_pg.get("port"), int):
                ext_port = int(parsed_pg["port"])
            if parsed_pg.get("dbname"):
                ext_db = str(parsed_pg["dbname"])

    values: dict[str, Any] = {
        "namespace": {
            "create": bool(create_namespace),
            "name": namespace,
        },
        "imageRegistry": registry,
        "imagePullPolicy": "IfNotPresent",
        "serviceAccount": {
            "create": True,
            "name": DEFAULT_SERVICE_ACCOUNT_NAME,
            "automountServiceAccountToken": False,
        },
        "rbac": {
            "create": True,
        },
        "podSecurityContext": _hardened_pod_security_context(),
        "containerSecurityContext": _hardened_container_security_context(),
        "secrets": {
            "mode": secrets_mode,
            "existingSecretName": secret_name,
            "mcpSecretName": secret_names["cns-mcp"],
            "campaignsSecretName": secret_names["campaigns-steward"],
            "enclavesSecretName": secret_names["enclaves-custodian"],
            "postgresSecretName": secret_names["postgres"],
            "secretDefaultMode": 0o400,
        },
        "networkPolicy": {
            "enabled": True,
            "allowLlmHttpsEgress": bool(allow_llm_https_egress),
        },
        "cnsMcp": {
            "enabled": True,
            "replicaCount": replicas,
            "image": {
                "repository": "cns-mcp",
                "tag": mcp_tag,
            },
            "service": {"port": DEFAULT_MCP_PROXY_PORT},
            "internalPort": DEFAULT_MCP_INTERNAL_PORT,
        },
        "campaignsSteward": {
            "enabled": True,
            "replicaCount": replicas,
            "image": {
                "repository": "campaigns-steward",
                "tag": steward_tag,
            },
            "service": {"port": DEFAULT_STEWARD_PORT},
            "livenessProbe": {"path": "/healthz"},
            "readinessProbe": {"path": "/readyz"},
        },
        "enclavesCustodian": {
            "enabled": True,
            "replicaCount": replicas,
            "image": {
                "repository": "enclaves-custodian",
                "tag": custodian_tag,
            },
            "service": {"port": DEFAULT_CUSTODIAN_PORT},
            "livenessProbe": {"path": "/healthz"},
            "readinessProbe": {"path": "/readyz"},
            "persistence": {
                "enabled": True,
                "mountPath": "/data",
                "storageClassName": clean_storage_class,
                "size": "1Gi",
            },
        },
        "postgres": {
            "mode": postgres_mode,
            "bundled": {
                "service": {"port": DEFAULT_POSTGRES_PORT},
                "persistence": {
                    "storageClassName": clean_storage_class,
                    "size": "10Gi",
                },
            },
            "external": {
                "host": ext_host,
                "port": ext_port,
                "database": ext_db,
                "sslMode": effective_sslmode,
            },
        },
    }
    if as_dict:
        return values
    return _yaml_safe_dump(values)


def _hardened_pod_security_context(uid: int = DEFAULT_RUN_AS_UID) -> dict[str, Any]:
    return {
        "runAsNonRoot": True,
        "runAsUser": uid,
        "runAsGroup": uid,
        "fsGroup": uid,
        "seccompProfile": {"type": "RuntimeDefault"},
    }


def _hardened_container_security_context(uid: int = DEFAULT_RUN_AS_UID) -> dict[str, Any]:
    return {
        "runAsNonRoot": True,
        "runAsUser": uid,
        "runAsGroup": uid,
        "readOnlyRootFilesystem": True,
        "allowPrivilegeEscalation": False,
        "capabilities": {"drop": ["ALL"]},
        "seccompProfile": {"type": "RuntimeDefault"},
    }


def _base_labels(component: str, release_name: str, version: str) -> dict[str, str]:
    safe_ver = version if _SAFE_LABEL_VALUE_RE.fullmatch(version) else "0.0.0"
    return {
        "app.kubernetes.io/name": "swarmcns",
        "app.kubernetes.io/instance": release_name,
        "app.kubernetes.io/component": component,
        "app.kubernetes.io/version": safe_ver,
        "app.kubernetes.io/managed-by": "swarmcns-deploy",
    }


def _build_app_deployment(
    *,
    name: str,
    component: str,
    namespace: str,
    release_name: str,
    image: str,
    version: str,
    port: int,
    replicas: int,
    secret_name: str,
    postgres_mode: str,
    effective_sslmode: str,
    args: list[str] | None = None,
    extra_env: list[dict[str, Any]] | None = None,
    extra_volume_mounts: list[dict[str, Any]] | None = None,
    extra_volumes: list[dict[str, Any]] | None = None,
    liveness_path: str = "/health",
    readiness_path: str = "/readyz",
    include_database_url: bool = True,
) -> dict[str, Any]:
    labels = _base_labels(component, release_name, version)
    selector_labels = {
        "app.kubernetes.io/name": "swarmcns",
        "app.kubernetes.io/instance": release_name,
        "app.kubernetes.io/component": component,
    }
    env: list[dict[str, Any]] = [
        {"name": "CNS_NAMESPACE", "value": namespace},
        {"name": "CNS_POSTGRES_MODE", "value": postgres_mode},
        {"name": "CNS_POSTGRES_SSLMODE", "value": effective_sslmode},
        {"name": "SWARMCNS_POSTGRES_SSLMODE", "value": effective_sslmode},
        {"name": "SWARMCNS_COMPONENT", "value": component},
        {"name": "SWARMCNS_SECRET_DIR", "value": "/etc/swarmcns/secrets"},
    ]
    if include_database_url:
        env.append(
            {
                "name": "DATABASE_URL",
                "valueFrom": {
                    "secretKeyRef": {
                        "name": secret_name,
                        "key": "database_url",
                        "optional": False,
                    }
                },
            }
        )
    if extra_env:
        env.extend(extra_env)

    volume_mounts: list[dict[str, Any]] = [
        {
            "name": "secrets",
            "mountPath": "/etc/swarmcns/secrets",
            "readOnly": True,
        },
        {"name": "tmp", "mountPath": "/tmp"},
    ]
    if extra_volume_mounts:
        volume_mounts.extend(extra_volume_mounts)

    volumes: list[dict[str, Any]] = [
        {
            "name": "secrets",
            "secret": {
                "secretName": secret_name,
                "defaultMode": 0o400,
            },
        },
        {
            "name": "tmp",
            "emptyDir": {"medium": "Memory", "sizeLimit": "64Mi"},
        },
    ]
    if extra_volumes:
        volumes.extend(extra_volumes)

    container: dict[str, Any] = {
        "name": name,
        "image": image,
        "imagePullPolicy": "IfNotPresent",
        "securityContext": _hardened_container_security_context(),
        "ports": [{"name": "http", "containerPort": port, "protocol": "TCP"}],
        "env": env,
        "envFrom": [{"configMapRef": {"name": DEFAULT_CONFIGMAP_NAME}}],
        "livenessProbe": {
            "httpGet": {"path": liveness_path, "port": "http"},
            "initialDelaySeconds": 10,
            "periodSeconds": 20,
        },
        "readinessProbe": {
            "httpGet": {"path": readiness_path, "port": "http"},
            "initialDelaySeconds": 5,
            "periodSeconds": 10,
        },
        "resources": {
            "requests": {"cpu": "100m", "memory": "128Mi"},
            "limits": {"cpu": "500m", "memory": "512Mi"},
        },
        "volumeMounts": volume_mounts,
    }
    if args:
        container["args"] = list(args)

    return {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {
            "name": name,
            "namespace": namespace,
            "labels": labels,
        },
        "spec": {
            "replicas": replicas,
            "selector": {"matchLabels": selector_labels},
            "template": {
                "metadata": {"labels": labels},
                "spec": {
                    "serviceAccountName": DEFAULT_SERVICE_ACCOUNT_NAME,
                    "automountServiceAccountToken": False,
                    "securityContext": _hardened_pod_security_context(),
                    "containers": [container],
                    "volumes": volumes,
                },
            },
        },
    }


def _build_service(
    *,
    name: str,
    component: str,
    namespace: str,
    release_name: str,
    version: str,
    port: int,
    port_name: str = "http",
    headless: bool = False,
) -> dict[str, Any]:
    labels = _base_labels(component, release_name, version)
    selector_labels = {
        "app.kubernetes.io/name": "swarmcns",
        "app.kubernetes.io/instance": release_name,
        "app.kubernetes.io/component": component,
    }
    spec: dict[str, Any] = {
        "type": "ClusterIP",
        "selector": selector_labels,
        "ports": [{"name": port_name, "port": port, "targetPort": port, "protocol": "TCP"}],
    }
    if headless:
        spec["clusterIP"] = "None"
    return {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": {
            "name": name,
            "namespace": namespace,
            "labels": labels,
        },
        "spec": spec,
    }


def _build_postgres_statefulset(
    *,
    namespace: str,
    release_name: str,
    version: str,
    secret_name: str,
    storage_class: str | None,
) -> dict[str, Any]:
    labels = _base_labels("postgres", release_name, version)
    selector_labels = {
        "app.kubernetes.io/name": "swarmcns",
        "app.kubernetes.io/instance": release_name,
        "app.kubernetes.io/component": "postgres",
    }
    pvc_spec: dict[str, Any] = {
        "accessModes": ["ReadWriteOnce"],
        "resources": {"requests": {"storage": "10Gi"}},
    }
    if storage_class and storage_class.strip():
        pvc_spec["storageClassName"] = storage_class.strip()

    return {
        "apiVersion": "apps/v1",
        "kind": "StatefulSet",
        "metadata": {
            "name": "postgres",
            "namespace": namespace,
            "labels": labels,
        },
        "spec": {
            "serviceName": "postgres",
            "replicas": 1,
            "selector": {"matchLabels": selector_labels},
            "template": {
                "metadata": {"labels": labels},
                "spec": {
                    "serviceAccountName": DEFAULT_SERVICE_ACCOUNT_NAME,
                    "automountServiceAccountToken": False,
                    "securityContext": _hardened_pod_security_context(DEFAULT_POSTGRES_RUN_AS_UID),
                    "containers": [
                        {
                            "name": "postgres",
                            "image": "postgres:16-alpine",
                            "imagePullPolicy": "IfNotPresent",
                            "securityContext": _hardened_container_security_context(DEFAULT_POSTGRES_RUN_AS_UID),
                            "ports": [
                                {
                                    "name": "postgres",
                                    "containerPort": DEFAULT_POSTGRES_PORT,
                                    "protocol": "TCP",
                                }
                            ],
                            "env": [
                                {"name": "POSTGRES_DB", "value": "swarmcns"},
                                {"name": "POSTGRES_USER", "value": "swarmcns"},
                                {"name": "PGDATA", "value": "/var/lib/postgresql/data/pgdata"},
                                {
                                    "name": "POSTGRES_PASSWORD",
                                    "valueFrom": {
                                        "secretKeyRef": {
                                            "name": secret_name,
                                            "key": "postgres_password",
                                            "optional": False,
                                        }
                                    },
                                },
                            ],
                            "livenessProbe": {
                                "exec": {"command": ["pg_isready", "-U", "swarmcns"]},
                                "initialDelaySeconds": 15,
                                "periodSeconds": 20,
                            },
                            "readinessProbe": {
                                "exec": {"command": ["pg_isready", "-U", "swarmcns"]},
                                "initialDelaySeconds": 5,
                                "periodSeconds": 10,
                            },
                            "resources": {
                                "requests": {"cpu": "100m", "memory": "256Mi"},
                                "limits": {"cpu": "1000m", "memory": "1Gi"},
                            },
                            "volumeMounts": [
                                {"name": "postgres-data", "mountPath": "/var/lib/postgresql/data"},
                                {"name": "postgres-run", "mountPath": "/var/run/postgresql"},
                                {"name": "tmp", "mountPath": "/tmp"},
                                {
                                    "name": "secrets",
                                    "mountPath": "/etc/swarmcns/secrets",
                                    "readOnly": True,
                                },
                            ],
                        }
                    ],
                    "volumes": [
                        {
                            "name": "postgres-run",
                            "emptyDir": {"medium": "Memory", "sizeLimit": "16Mi"},
                        },
                        {
                            "name": "tmp",
                            "emptyDir": {"medium": "Memory", "sizeLimit": "64Mi"},
                        },
                        {
                            "name": "secrets",
                            "secret": {
                                "secretName": secret_name,
                                "defaultMode": 0o400,
                            },
                        },
                    ],
                },
            },
            "volumeClaimTemplates": [
                {
                    "metadata": {
                        "name": "postgres-data",
                        "namespace": namespace,
                        "labels": labels,
                    },
                    "spec": pvc_spec,
                }
            ],
        },
    }


def render_k8s_manifests(
    namespace: str = DEFAULT_K8S_NAMESPACE,
    *,
    postgres_mode: str = "bundled",
    postgres_sslmode: str | None = None,
    external_postgres_url: str | None = None,
    image_registry: str | None = None,
    image_tag: str | None = None,
    mcp_image_tag: str | None = None,
    steward_image_tag: str | None = None,
    custodian_image_tag: str | None = None,
    storage_class: str | None = None,
    secrets_mode: str = "k8s-secret",
    secret_name: str = DEFAULT_SECRET_NAME,
    create_namespace: bool = False,
    replicas: int = 1,
    release_name: str = DEFAULT_RELEASE_NAME,
    allow_llm_https_egress: bool = False,
) -> str:
    """Render complete, offline, single-namespace multi-document Kubernetes YAML."""
    effective_sslmode = _validate_render_options(
        namespace,
        postgres_mode,
        postgres_sslmode,
        external_postgres_url,
        secrets_mode,
        secret_name,
        replicas,
        release_name,
    )
    version = _get_cns_version()
    base_tag = image_tag.strip() if isinstance(image_tag, str) and image_tag.strip() else version
    mcp_tag = _resolve_component_tag(mcp_image_tag, base_tag, version)
    steward_tag = _resolve_component_tag(steward_image_tag, base_tag, version)
    custodian_tag = _resolve_component_tag(custodian_image_tag, base_tag, version)
    secret_names = _component_secret_names(secret_name)
    mcp_image = f"{_resolve_image_repo(image_registry, 'cns-mcp')}:{mcp_tag}"
    steward_image = f"{_resolve_image_repo(image_registry, 'campaigns-steward')}:{steward_tag}"
    custodian_image = f"{_resolve_image_repo(image_registry, 'enclaves-custodian')}:{custodian_tag}"

    docs: list[dict[str, Any]] = []
    if create_namespace:
        docs.append(
            {
                "apiVersion": "v1",
                "kind": "Namespace",
                "metadata": {
                    "name": namespace,
                    "labels": _base_labels("namespace", release_name, version),
                },
            }
        )

    docs.append(
        {
            "apiVersion": "v1",
            "kind": "ServiceAccount",
            "metadata": {
                "name": DEFAULT_SERVICE_ACCOUNT_NAME,
                "namespace": namespace,
                "labels": _base_labels("rbac", release_name, version),
            },
            "automountServiceAccountToken": False,
        }
    )

    docs.append(
        {
            "apiVersion": "rbac.authorization.k8s.io/v1",
            "kind": "Role",
            "metadata": {
                "name": DEFAULT_ROLE_NAME,
                "namespace": namespace,
                "labels": _base_labels("rbac", release_name, version),
            },
            "rules": [
                {
                    "apiGroups": [""],
                    "resources": ["configmaps"],
                    "verbs": ["get", "list", "watch"],
                }
            ],
        }
    )

    docs.append(
        {
            "apiVersion": "rbac.authorization.k8s.io/v1",
            "kind": "RoleBinding",
            "metadata": {
                "name": DEFAULT_ROLE_BINDING_NAME,
                "namespace": namespace,
                "labels": _base_labels("rbac", release_name, version),
            },
            "roleRef": {
                "apiGroup": _K8S_RBAC_GROUP,
                "kind": "Role",
                "name": DEFAULT_ROLE_NAME,
            },
            "subjects": [
                {
                    "kind": "ServiceAccount",
                    "name": DEFAULT_SERVICE_ACCOUNT_NAME,
                    "namespace": namespace,
                }
            ],
        }
    )

    docs.append(
        {
            "apiVersion": "v1",
            "kind": "ConfigMap",
            "metadata": {
                "name": DEFAULT_CONFIGMAP_NAME,
                "namespace": namespace,
                "labels": _base_labels("config", release_name, version),
            },
            "data": {
                "CNS_NAMESPACE": namespace,
                "CNS_POSTGRES_MODE": postgres_mode,
                "CNS_POSTGRES_SSLMODE": effective_sslmode,
                "SWARMCNS_POSTGRES_SSLMODE": effective_sslmode,
                "CNS_SECRET_MODE": secrets_mode,
                "CNS_MCP_SERVICE_NAME": "cns-mcp",
                "CNS_MCP_INTERNAL_PORT": str(DEFAULT_MCP_INTERNAL_PORT),
                "CNS_MCP_LISTEN_PORT": str(DEFAULT_MCP_PROXY_PORT),
                "CNS_REPO_ROOT": DEFAULT_REPO_ROOT_MOUNT,
            },
        }
    )

    egress_rules: list[dict[str, Any]] = [
        {"to": [{"podSelector": {}}]},
        {
            "ports": [
                {"protocol": "UDP", "port": 53},
                {"protocol": "TCP", "port": 53},
            ]
        },
    ]
    if postgres_mode == "external":
        egress_rules.append({"ports": [{"protocol": "TCP", "port": DEFAULT_POSTGRES_PORT}]})

    docs.append(
        {
            "apiVersion": "networking.k8s.io/v1",
            "kind": "NetworkPolicy",
            "metadata": {
                "name": DEFAULT_NETPOL_NAME,
                "namespace": namespace,
                "labels": _base_labels("network", release_name, version),
            },
            "spec": {
                "podSelector": {},
                "policyTypes": ["Ingress", "Egress"],
                "ingress": [{"from": [{"podSelector": {}}]}],
                "egress": egress_rules,
            },
        }
    )

    if allow_llm_https_egress:
        for llm_component in ("cns-mcp", "campaigns-steward"):
            docs.append(
                {
                    "apiVersion": "networking.k8s.io/v1",
                    "kind": "NetworkPolicy",
                    "metadata": {
                        "name": f"{release_name}-llm-https-egress-{llm_component}",
                        "namespace": namespace,
                        "labels": _base_labels(llm_component, release_name, version),
                    },
                    "spec": {
                        "podSelector": {
                            "matchLabels": {
                                "app.kubernetes.io/name": "swarmcns",
                                "app.kubernetes.io/instance": release_name,
                                "app.kubernetes.io/component": llm_component,
                            }
                        },
                        "policyTypes": ["Egress"],
                        "egress": [
                            {
                                "ports": [
                                    {"protocol": "TCP", "port": _LLM_HTTPS_PORT},
                                ]
                            }
                        ],
                    },
                }
            )

    # Workload 1: cns-mcp
    docs.append(
        _build_app_deployment(
            name="cns-mcp",
            component="cns-mcp",
            namespace=namespace,
            release_name=release_name,
            image=mcp_image,
            version=version,
            port=DEFAULT_MCP_PROXY_PORT,
            replicas=replicas,
            secret_name=secret_names["cns-mcp"],
            postgres_mode=postgres_mode,
            effective_sslmode=effective_sslmode,
            extra_env=[
                {"name": "CNS_MCP_SERVICE_NAME", "value": "cns-mcp"},
                {"name": "CNS_MCP_INTERNAL_PORT", "value": str(DEFAULT_MCP_INTERNAL_PORT)},
                {"name": "CNS_MCP_LISTEN_PORT", "value": str(DEFAULT_MCP_PROXY_PORT)},
                {"name": "CNS_MCP_LISTEN_HOST", "value": "0.0.0.0"},
                {"name": "CNS_REPO_ROOT", "value": DEFAULT_REPO_ROOT_MOUNT},
                {
                    "name": "CNS_MCP_TOKENS_SECRET_PATH",
                    "value": "/etc/swarmcns/secrets/mcp_http_tokens.json",
                },
                {
                    "name": "POD_IP",
                    "valueFrom": {"fieldRef": {"fieldPath": "status.podIP"}},
                },
                {
                    "name": "POD_NAMESPACE",
                    "valueFrom": {"fieldRef": {"fieldPath": "metadata.namespace"}},
                },
            ],
            extra_volume_mounts=[
                {
                    "name": "cns-local-memory",
                    "mountPath": f"{DEFAULT_REPO_ROOT_MOUNT}/.cns-local",
                }
            ],
            extra_volumes=[
                {
                    "name": "cns-local-memory",
                    "emptyDir": {"medium": "Memory", "sizeLimit": "16Mi"},
                }
            ],
        )
    )
    docs.append(
        _build_service(
            name="cns-mcp",
            component="cns-mcp",
            namespace=namespace,
            release_name=release_name,
            version=version,
            port=DEFAULT_MCP_PROXY_PORT,
        )
    )

    # Workload 2: campaigns-steward
    campaigns_secret = secret_names["campaigns-steward"]
    docs.append(
        _build_app_deployment(
            name="campaigns-steward",
            component="campaigns-steward",
            namespace=namespace,
            release_name=release_name,
            image=steward_image,
            version=version,
            port=DEFAULT_STEWARD_PORT,
            replicas=replicas,
            secret_name=campaigns_secret,
            postgres_mode=postgres_mode,
            effective_sslmode=effective_sslmode,
            liveness_path="/healthz",
            readiness_path="/readyz",
            extra_env=[
                {"name": "CAMPAIGNS_STEWARD_HOST", "value": "0.0.0.0"},
                {"name": "CAMPAIGNS_STEWARD_PORT", "value": str(DEFAULT_STEWARD_PORT)},
                {
                    "name": "CAMPAIGNS_DATABASE_URL",
                    "valueFrom": {
                        "secretKeyRef": {
                            "name": campaigns_secret,
                            "key": "database_url",
                            "optional": False,
                        }
                    },
                },
                {
                    "name": "CAMPAIGNS_STEWARD_REQUIRE_PG_TLS",
                    "value": "true" if postgres_mode == "external" else "false",
                },
            ],
            extra_volume_mounts=[
                {
                    "name": "cns-local-memory",
                    "mountPath": "/app/.cns-local",
                }
            ],
            extra_volumes=[
                {
                    "name": "cns-local-memory",
                    "emptyDir": {"medium": "Memory", "sizeLimit": "64Mi"},
                }
            ],
        )
    )
    docs.append(
        _build_service(
            name="campaigns-steward",
            component="campaigns-steward",
            namespace=namespace,
            release_name=release_name,
            version=version,
            port=DEFAULT_STEWARD_PORT,
        )
    )

    # Workload 3: enclaves-custodian
    custodian_pvc_spec: dict[str, Any] = {
        "accessModes": ["ReadWriteOnce"],
        "resources": {"requests": {"storage": "1Gi"}},
    }
    if storage_class and storage_class.strip():
        custodian_pvc_spec["storageClassName"] = storage_class.strip()
    docs.append(
        {
            "apiVersion": "v1",
            "kind": "PersistentVolumeClaim",
            "metadata": {
                "name": "enclaves-custodian-data",
                "namespace": namespace,
                "labels": _base_labels("enclaves-custodian", release_name, version),
            },
            "spec": custodian_pvc_spec,
        }
    )
    custodian_allowed_hosts = (
        f"enclaves-custodian,enclaves-custodian.{namespace}.svc,"
        f"enclaves-custodian.{namespace}.svc.cluster.local"
    )
    docs.append(
        _build_app_deployment(
            name="enclaves-custodian",
            component="enclaves-custodian",
            namespace=namespace,
            release_name=release_name,
            image=custodian_image,
            version=version,
            port=DEFAULT_CUSTODIAN_PORT,
            replicas=replicas,
            secret_name=secret_names["enclaves-custodian"],
            postgres_mode=postgres_mode,
            effective_sslmode=effective_sslmode,
            liveness_path="/healthz",
            readiness_path="/readyz",
            include_database_url=False,
            extra_env=[
                {"name": "CNS_ENC_CUSTODIAN_HOST", "value": "0.0.0.0"},
                {"name": "CNS_ENC_CUSTODIAN_PORT", "value": str(DEFAULT_CUSTODIAN_PORT)},
                {"name": "CNS_ENC_CUSTODIAN_ALLOW_NON_LOOPBACK", "value": "1"},
                {"name": "CNS_ENC_CUSTODIAN_STATE", "value": "/data/custodian_state.json"},
                {"name": "CNS_ENC_CUSTODIAN_ALLOWED_HOSTS", "value": custodian_allowed_hosts},
                {
                    "name": "CNS_ENC_CUSTODIAN_ADMIN_TOKEN_FILE",
                    "value": "/etc/swarmcns/secrets/CNS_ENC_CUSTODIAN_ADMIN_TOKEN",
                },
            ],
            extra_volume_mounts=[
                {
                    "name": "custodian-data",
                    "mountPath": "/data",
                }
            ],
            extra_volumes=[
                {
                    "name": "custodian-data",
                    "persistentVolumeClaim": {"claimName": "enclaves-custodian-data"},
                }
            ],
        )
    )
    docs.append(
        _build_service(
            name="enclaves-custodian",
            component="enclaves-custodian",
            namespace=namespace,
            release_name=release_name,
            version=version,
            port=DEFAULT_CUSTODIAN_PORT,
        )
    )

    # Workload 4 (conditional): bundled postgres StatefulSet + headless Service
    if postgres_mode == "bundled":
        docs.append(
            _build_postgres_statefulset(
                namespace=namespace,
                release_name=release_name,
                version=version,
                secret_name=secret_names["postgres"],
                storage_class=storage_class,
            )
        )
        docs.append(
            _build_service(
                name="postgres",
                component="postgres",
                namespace=namespace,
                release_name=release_name,
                version=version,
                port=DEFAULT_POSTGRES_PORT,
                port_name="postgres",
                headless=True,
            )
        )

    return _yaml_safe_dump_all(docs)


def _extract_pod_specs(doc: Mapping[str, Any]) -> list[dict[str, Any]]:
    kind = str(doc.get("kind") or "")
    spec = doc.get("spec")
    if not isinstance(spec, Mapping):
        return []
    if kind == "Pod":
        return [dict(spec)]
    if kind == "CronJob":
        job_tmpl = spec.get("jobTemplate")
        if isinstance(job_tmpl, Mapping):
            job_spec = job_tmpl.get("spec")
            if isinstance(job_spec, Mapping):
                tmpl = job_spec.get("template")
                if isinstance(tmpl, Mapping) and isinstance(tmpl.get("spec"), Mapping):
                    return [dict(tmpl["spec"])]
        return []
    if kind in _WORKLOAD_KINDS:
        tmpl = spec.get("template")
        if isinstance(tmpl, Mapping) and isinstance(tmpl.get("spec"), Mapping):
            return [dict(tmpl["spec"])]
    return []


def _iter_all_containers(pod_spec: Mapping[str, Any]) -> list[dict[str, Any]]:
    containers: list[dict[str, Any]] = []
    for key in ("initContainers", "containers", "ephemeralContainers"):
        raw = pod_spec.get(key)
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, Mapping):
                    containers.append(dict(item))
    return containers


def _is_secret_volume(vol: Mapping[str, Any]) -> bool:
    if isinstance(vol.get("secret"), Mapping):
        return True
    projected = vol.get("projected")
    if isinstance(projected, Mapping):
        sources = projected.get("sources")
        if isinstance(sources, list):
            for src in sources:
                if isinstance(src, Mapping) and isinstance(src.get("secret"), Mapping):
                    return True
    return False


def _audit_single_doc_metadata(
    doc: Mapping[str, Any],
    resource_id: str,
    expected_namespace: str,
    findings: list[dict[str, str]],
) -> tuple[bool, bool, bool, bool]:
    """Return (single_ns_ok, secret_ro_ok, zero_dns_ok, no_lockin_ok) for metadata/scope."""
    single_ns_ok = True
    secret_ro_ok = True
    zero_dns_ok = True
    no_lockin_ok = True

    kind = str(doc.get("kind") or "")
    api_version = str(doc.get("apiVersion") or "")
    api_group = api_version.split("/", 1)[0].lower() if "/" in api_version else ""
    metadata = doc.get("metadata") if isinstance(doc.get("metadata"), Mapping) else {}
    ns = metadata.get("namespace")

    if kind == "Namespace":
        ns_name = str(metadata.get("name") or "")
        if ns_name != expected_namespace:
            single_ns_ok = False
            findings.append(
                {
                    "check": "single_namespace_confined",
                    "severity": "error",
                    "resource": resource_id,
                    "message": f"Namespace '{ns_name}' escapes expected namespace '{expected_namespace}'",
                }
            )
    elif kind in _CLUSTER_SCOPED_DISALLOWED_KINDS:
        single_ns_ok = False
        findings.append(
            {
                "check": "single_namespace_confined",
                "severity": "error",
                "resource": resource_id,
                "message": f"Cluster-scoped resource '{kind}' is disallowed in single-namespace mode",
            }
        )
    else:
        if not isinstance(ns, str) or ns != expected_namespace:
            single_ns_ok = False
            findings.append(
                {
                    "check": "single_namespace_confined",
                    "severity": "error",
                    "resource": resource_id,
                    "message": f"Resource namespace {ns!r} does not match expected '{expected_namespace}'",
                }
            )

    if kind in _DNS_KINDS:
        zero_dns_ok = False
        findings.append(
            {
                "check": "zero_in_app_dns_management",
                "severity": "error",
                "resource": resource_id,
                "message": f"DNS management resource kind '{kind}' is forbidden",
            }
        )

    for token in _CLOUD_API_GROUP_TOKENS:
        if token in api_group:
            no_lockin_ok = False
            findings.append(
                {
                    "check": "no_cloud_lockin",
                    "severity": "error",
                    "resource": resource_id,
                    "message": f"Cloud-provider API group '{api_group}' introduces lock-in",
                }
            )

    # Check top-level metadata, CronJob jobTemplate metadata, and pod template metadata.
    meta_blocks: list[Mapping[str, Any]] = [metadata]
    spec = doc.get("spec") if isinstance(doc.get("spec"), Mapping) else {}
    tmpl = spec.get("template") if isinstance(spec.get("template"), Mapping) else {}
    if isinstance(tmpl.get("metadata"), Mapping):
        meta_blocks.append(tmpl["metadata"])
    if kind == "CronJob":
        job_tmpl = spec.get("jobTemplate") if isinstance(spec.get("jobTemplate"), Mapping) else {}
        if isinstance(job_tmpl.get("metadata"), Mapping):
            meta_blocks.append(job_tmpl["metadata"])
        job_spec = job_tmpl.get("spec") if isinstance(job_tmpl.get("spec"), Mapping) else {}
        job_pod_tmpl = job_spec.get("template") if isinstance(job_spec.get("template"), Mapping) else {}
        if isinstance(job_pod_tmpl.get("metadata"), Mapping):
            meta_blocks.append(job_pod_tmpl["metadata"])

    for meta in meta_blocks:
        for map_key in ("annotations", "labels"):
            mapping = meta.get(map_key)
            if not isinstance(mapping, Mapping):
                continue
            for raw_k, raw_v in mapping.items():
                k_low = str(raw_k).lower()
                v_low = str(raw_v).lower()
                if any(tok in k_low for tok in _DNS_KEY_TOKENS):
                    zero_dns_ok = False
                    findings.append(
                        {
                            "check": "zero_in_app_dns_management",
                            "severity": "error",
                            "resource": resource_id,
                            "message": f"Disallowed DNS management {map_key[:-1]} '{raw_k}'",
                        }
                    )
                if any(k_low.startswith(pref) for pref in _CLOUD_ANNOTATION_PREFIXES):
                    no_lockin_ok = False
                    findings.append(
                        {
                            "check": "no_cloud_lockin",
                            "severity": "error",
                            "resource": resource_id,
                            "message": f"Cloud-specific {map_key[:-1]} '{raw_k}' introduces lock-in",
                        }
                    )
                if k_low == "kubernetes.io/ingress.class" and v_low in _CLOUD_INGRESS_CLASSES:
                    no_lockin_ok = False
                    findings.append(
                        {
                            "check": "no_cloud_lockin",
                            "severity": "error",
                            "resource": resource_id,
                            "message": f"Cloud-specific ingress class '{raw_v}' introduces lock-in",
                        }
                    )
                if "secret" in k_low and "write" in k_low and v_low in ("true", "1", "yes"):
                    secret_ro_ok = False
                    findings.append(
                        {
                            "check": "app_secret_readonly_only",
                            "severity": "error",
                            "resource": resource_id,
                            "message": f"Secret write annotation '{raw_k}' is forbidden",
                        }
                    )

    if kind == "StorageClass":
        provisioner = str(doc.get("provisioner") or "").lower()
        if any(tok in provisioner for tok in _CLOUD_PROVISIONER_TOKENS):
            no_lockin_ok = False
            findings.append(
                {
                    "check": "no_cloud_lockin",
                    "severity": "error",
                    "resource": resource_id,
                    "message": f"Cloud-specific StorageClass provisioner '{provisioner}' introduces lock-in",
                }
            )

    if kind == "Ingress":
        ing_class = str(spec.get("ingressClassName") or "").strip().lower()
        if ing_class in _CLOUD_INGRESS_CLASSES:
            no_lockin_ok = False
            findings.append(
                {
                    "check": "no_cloud_lockin",
                    "severity": "error",
                    "resource": resource_id,
                    "message": f"Cloud-specific Ingress ingressClassName '{spec.get('ingressClassName')}' introduces lock-in",
                }
            )

    if kind == "PersistentVolumeClaim":
        sc_name = str(spec.get("storageClassName") or "").lower()
        if sc_name in _CLOUD_STORAGE_CLASSES or any(tok in sc_name for tok in _CLOUD_PROVISIONER_TOKENS):
            no_lockin_ok = False
            findings.append(
                {
                    "check": "no_cloud_lockin",
                    "severity": "error",
                    "resource": resource_id,
                    "message": f"Cloud-specific storageClassName '{sc_name}' introduces lock-in",
                }
            )

    return single_ns_ok, secret_ro_ok, zero_dns_ok, no_lockin_ok


def _netpol_selector_matches_component(pod_selector: Mapping[str, Any], component: str) -> bool:
    """Return True if a NetworkPolicy podSelector could match ``component`` (fail-closed)."""
    match_labels = pod_selector.get("matchLabels")
    if isinstance(match_labels, Mapping) and "app.kubernetes.io/component" in match_labels:
        if str(match_labels["app.kubernetes.io/component"]) != component:
            return False
    match_exprs = pod_selector.get("matchExpressions")
    if isinstance(match_exprs, list):
        for expr in match_exprs:
            if not isinstance(expr, Mapping):
                continue
            if str(expr.get("key") or "") != "app.kubernetes.io/component":
                continue
            op = str(expr.get("operator") or "")
            vals = [str(v) for v in (expr.get("values") or [])] if isinstance(expr.get("values"), list) else []
            if op == "In" and component not in vals:
                return False
            if op == "NotIn" and component in vals:
                return False
            if op == "DoesNotExist":
                return False
    return True


def _netpol_selector_scoped_to_llm_components(pod_selector: Mapping[str, Any]) -> bool:
    """Return True iff ``pod_selector`` positively restricts pods to LLM egress components."""
    matched = [c for c in _ALL_KNOWN_COMPONENTS if _netpol_selector_matches_component(pod_selector, c)]
    if not matched or any(c not in _LLM_EGRESS_ALLOWED_COMPONENTS for c in matched):
        return False

    positive_scoped = False
    match_labels = pod_selector.get("matchLabels")
    if isinstance(match_labels, Mapping) and "app.kubernetes.io/component" in match_labels:
        val = str(match_labels["app.kubernetes.io/component"])
        if val not in _LLM_EGRESS_ALLOWED_COMPONENTS:
            return False
        positive_scoped = True

    match_exprs = pod_selector.get("matchExpressions")
    if isinstance(match_exprs, list):
        for expr in match_exprs:
            if not isinstance(expr, Mapping):
                continue
            if str(expr.get("key") or "") != "app.kubernetes.io/component":
                continue
            op = str(expr.get("operator") or "")
            vals = [str(v) for v in (expr.get("values") or [])] if isinstance(expr.get("values"), list) else []
            if op == "In" and vals and all(v in _LLM_EGRESS_ALLOWED_COMPONENTS for v in vals):
                positive_scoped = True
            else:
                return False
    return positive_scoped


def _egress_rule_is_intra_namespace_only(rule: Mapping[str, Any], expected_namespace: str) -> bool:
    """Return True when an egress rule only allows peers inside ``expected_namespace``."""
    peers = rule.get("to")
    if not isinstance(peers, list) or not peers:
        return False
    for peer in peers:
        if not isinstance(peer, Mapping):
            return False
        if "ipBlock" in peer:
            return False
        ns_sel = peer.get("namespaceSelector")
        if ns_sel is not None:
            match_labels = (
                ns_sel.get("matchLabels")
                if isinstance(ns_sel, Mapping) and isinstance(ns_sel.get("matchLabels"), Mapping)
                else {}
            )
            if match_labels.get("kubernetes.io/metadata.name") != expected_namespace:
                return False
            if isinstance(ns_sel, Mapping) and ns_sel.get("matchExpressions"):
                return False
        if "podSelector" not in peer and ns_sel is None:
            return False
    return True


def _egress_rule_ports_match_strict(
    rule: Mapping[str, Any],
    *,
    allowed_port: int,
    allowed_protocols: frozenset[str],
    default_protocol: str = "TCP",
) -> bool:
    """Return True iff rule.ports is non-empty and every entry strictly matches port/protocol."""
    rule_ports = rule.get("ports")
    if not isinstance(rule_ports, list) or not rule_ports:
        return False
    for p in rule_ports:
        if not isinstance(p, Mapping):
            return False
        port = p.get("port")
        if isinstance(port, bool) or port != allowed_port:
            return False
        end_port = p.get("endPort")
        if end_port is not None and (isinstance(end_port, bool) or end_port != allowed_port):
            return False
        proto = str(p.get("protocol") or default_protocol).upper()
        if proto not in allowed_protocols:
            return False
    return True


def _egress_rule_allows_tcp_443(rule: Mapping[str, Any]) -> bool:
    """Return True if an egress rule permits TCP port 443 (including wildcard/empty ports)."""
    rule_ports = rule.get("ports")
    if not isinstance(rule_ports, list) or not rule_ports:
        return True
    for p in rule_ports:
        if not isinstance(p, Mapping):
            return True
        proto = str(p.get("protocol") or "TCP").upper()
        if proto != "TCP":
            continue
        port = p.get("port")
        if port is None:
            return True
        if isinstance(port, str) and port.lower() == "https":
            return True
        if isinstance(port, int) and not isinstance(port, bool):
            end_port = p.get("endPort")
            if end_port is None:
                if port == _LLM_HTTPS_PORT:
                    return True
            elif isinstance(end_port, int) and not isinstance(end_port, bool):
                if port <= _LLM_HTTPS_PORT <= end_port:
                    return True
    return False


def _resolve_workload_component(doc: Mapping[str, Any], name: str) -> str:
    metadata = doc.get("metadata") if isinstance(doc.get("metadata"), Mapping) else {}
    labels = metadata.get("labels") if isinstance(metadata.get("labels"), Mapping) else {}
    comp = labels.get("app.kubernetes.io/component")
    if isinstance(comp, str) and comp.strip():
        return comp.strip()
    spec = doc.get("spec") if isinstance(doc.get("spec"), Mapping) else {}
    tmpl = spec.get("template") if isinstance(spec.get("template"), Mapping) else {}
    tmpl_meta = tmpl.get("metadata") if isinstance(tmpl.get("metadata"), Mapping) else {}
    tmpl_labels = tmpl_meta.get("labels") if isinstance(tmpl_meta.get("labels"), Mapping) else {}
    t_comp = tmpl_labels.get("app.kubernetes.io/component")
    if isinstance(t_comp, str) and t_comp.strip():
        return t_comp.strip()
    stripped = name.strip()
    if stripped in _ALL_KNOWN_COMPONENTS:
        return stripped
    for known in _ALL_KNOWN_COMPONENTS:
        if stripped.endswith(f"-{known}"):
            return known
    return stripped


def _is_valid_secret_mode(val: Any) -> bool:
    return not isinstance(val, bool) and isinstance(val, int) and 0 <= val <= 0o400


def audit_k8s_manifests(
    yaml_text: str,
    *,
    expected_namespace: str = DEFAULT_K8S_NAMESPACE,
    postgres_mode: str = "bundled",
    allow_llm_https_egress: bool = False,
) -> dict[str, Any]:
    """Statically audit multi-document K8s YAML against all 8 security invariants."""
    findings: list[dict[str, str]] = []

    namespace_valid, ns_err = validate_k8s_namespace(expected_namespace)
    if not namespace_valid:
        findings.append(
            {
                "check": "namespace_valid",
                "severity": "error",
                "resource": "cluster/namespace",
                "message": ns_err,
            }
        )

    single_namespace_confined = True
    rbac_namespace_only = True
    app_secret_readonly_only = True
    zero_in_app_dns_management = True
    postgres_tls_valid = True
    containers_hardened = True
    no_cloud_lockin = True

    if postgres_mode not in VALID_POSTGRES_MODES:
        postgres_tls_valid = False
        findings.append(
            {
                "check": "postgres_tls_valid",
                "severity": "error",
                "resource": "config/postgres_mode",
                "message": f"Invalid postgres_mode {postgres_mode!r}",
            }
        )

    docs: list[Any] = []
    parse_error: str | None = None
    try:
        docs = _yaml_safe_load_all(yaml_text)
    except Exception as exc:  # noqa: BLE001 — typed YAML fallback errors vary by backend
        parse_error = f"{type(exc).__name__}: {exc}"

    if parse_error is not None:
        single_namespace_confined = False
        findings.append(
            {
                "check": "single_namespace_confined",
                "severity": "error",
                "resource": "manifest",
                "message": f"Failed to parse Kubernetes YAML: {parse_error}",
            }
        )
    elif not docs:
        single_namespace_confined = False
        findings.append(
            {
                "check": "single_namespace_confined",
                "severity": "error",
                "resource": "manifest",
                "message": "No Kubernetes resource documents found",
            }
        )

    saw_external_pg_tls = False
    component_secret_refs: dict[str, set[str]] = {}
    secret_docs_meta: list[tuple[str, str, str, str, str, list[str], bool]] = []

    for idx, raw_doc in enumerate(docs):
        if not isinstance(raw_doc, Mapping):
            single_namespace_confined = False
            findings.append(
                {
                    "check": "single_namespace_confined",
                    "severity": "error",
                    "resource": f"document[{idx}]",
                    "message": "Kubernetes manifest document must be a YAML mapping",
                }
            )
            continue

        kind = str(raw_doc.get("kind") or "")
        metadata = raw_doc.get("metadata") if isinstance(raw_doc.get("metadata"), Mapping) else {}
        name = str(metadata.get("name") or f"doc-{idx}")
        resource_id = f"{kind}/{name}" if kind else f"document[{idx}]"

        ns_ok, sec_ok, dns_ok, lockin_ok = _audit_single_doc_metadata(
            raw_doc, resource_id, expected_namespace, findings
        )
        single_namespace_confined = single_namespace_confined and ns_ok
        app_secret_readonly_only = app_secret_readonly_only and sec_ok
        zero_in_app_dns_management = zero_in_app_dns_management and dns_ok
        no_cloud_lockin = no_cloud_lockin and lockin_ok

        # RBAC checks
        if kind in ("ClusterRole", "ClusterRoleBinding"):
            rbac_namespace_only = False
            findings.append(
                {
                    "check": "rbac_namespace_only",
                    "severity": "error",
                    "resource": resource_id,
                    "message": f"'{kind}' is forbidden; use namespace-scoped Role and RoleBinding only",
                }
            )

        if kind == "ExternalSecret":
            es_spec = raw_doc.get("spec") if isinstance(raw_doc.get("spec"), Mapping) else {}
            store_ref = es_spec.get("secretStoreRef") if isinstance(es_spec.get("secretStoreRef"), Mapping) else {}
            store_kind = str(store_ref.get("kind") or "").strip()
            if store_kind.lower() != "secretstore":
                single_namespace_confined = False
                findings.append(
                    {
                        "check": "single_namespace_confined",
                        "severity": "error",
                        "resource": resource_id,
                        "message": (
                            f"ExternalSecret secretStoreRef.kind {store_kind!r} is forbidden; "
                            "must be namespace-scoped 'SecretStore'"
                        ),
                    }
                )

        if kind == "RoleBinding":
            role_ref = raw_doc.get("roleRef") if isinstance(raw_doc.get("roleRef"), Mapping) else {}
            if str(role_ref.get("kind") or "").strip().lower() == "clusterrole":
                rbac_namespace_only = False
                findings.append(
                    {
                        "check": "rbac_namespace_only",
                        "severity": "error",
                        "resource": resource_id,
                        "message": "RoleBinding referencing ClusterRole is forbidden",
                    }
                )
            subjects = raw_doc.get("subjects")
            if isinstance(subjects, list):
                for subj in subjects:
                    if isinstance(subj, Mapping):
                        s_ns = subj.get("namespace")
                        if s_ns is not None and str(s_ns) != expected_namespace:
                            single_namespace_confined = False
                            findings.append(
                                {
                                    "check": "single_namespace_confined",
                                    "severity": "error",
                                    "resource": resource_id,
                                    "message": f"RoleBinding subject namespace '{s_ns}' escapes '{expected_namespace}'",
                                }
                            )

        if kind in ("Role", "ClusterRole"):
            rules = raw_doc.get("rules")
            if isinstance(rules, list):
                for rule in rules:
                    if not isinstance(rule, Mapping):
                        continue
                    verbs = {str(v).lower() for v in (rule.get("verbs") or [])}
                    resources = {str(r).lower() for r in (rule.get("resources") or [])}
                    base_resources = {r.split("/", 1)[0] for r in resources}
                    api_groups = {str(g).lower() for g in (rule.get("apiGroups") or [])}
                    write_verbs = verbs & _SECRET_WRITE_VERBS
                    if write_verbs and (base_resources & _SECRET_WRITE_RESOURCES):
                        app_secret_readonly_only = False
                        findings.append(
                            {
                                "check": "app_secret_readonly_only",
                                "severity": "error",
                                "resource": resource_id,
                                "message": f"RBAC grants secret write verbs {sorted(write_verbs)} on {sorted(base_resources & _SECRET_WRITE_RESOURCES)}",
                            }
                        )
                    if write_verbs and any(
                        "vault" in g or "secrets.hashicorp.com" in g or "external-secrets.io" in g
                        for g in api_groups
                    ):
                        app_secret_readonly_only = False
                        findings.append(
                            {
                                "check": "app_secret_readonly_only",
                                "severity": "error",
                                "resource": resource_id,
                                "message": f"RBAC grants write verbs {sorted(write_verbs)} on secret API groups {sorted(api_groups)}",
                            }
                        )

        # NetworkPolicy single-namespace confinement & scoped LLM HTTPS egress
        if kind == "NetworkPolicy":
            np_spec = raw_doc.get("spec") if isinstance(raw_doc.get("spec"), Mapping) else {}
            np_pod_sel = (
                np_spec.get("podSelector")
                if isinstance(np_spec.get("podSelector"), Mapping)
                else {}
            )
            policy_types = np_spec.get("policyTypes")
            for direction, peer_key in (("ingress", "from"), ("egress", "to")):
                rules = np_spec.get(direction)
                if not isinstance(rules, list):
                    continue
                for rule in rules:
                    if not isinstance(rule, Mapping):
                        continue
                    is_dns_port53_only = False
                    if direction == "egress":
                        is_dns_port53_only = _egress_rule_ports_match_strict(
                            rule,
                            allowed_port=53,
                            allowed_protocols=frozenset({"UDP", "TCP"}),
                            default_protocol="UDP",
                        )
                        is_external_pg_only = postgres_mode == "external" and _egress_rule_ports_match_strict(
                            rule,
                            allowed_port=DEFAULT_POSTGRES_PORT,
                            allowed_protocols=frozenset({"TCP"}),
                            default_protocol="TCP",
                        )
                        is_intra_ns = _egress_rule_is_intra_namespace_only(rule, expected_namespace)
                        if not is_intra_ns and not is_dns_port53_only and not is_external_pg_only:
                            is_strict_443 = _egress_rule_ports_match_strict(
                                rule,
                                allowed_port=_LLM_HTTPS_PORT,
                                allowed_protocols=frozenset({"TCP"}),
                                default_protocol="TCP",
                            )
                            allows_443 = _egress_rule_allows_tcp_443(rule)
                            scoped_llm = _netpol_selector_scoped_to_llm_components(np_pod_sel)
                            if not allow_llm_https_egress:
                                single_namespace_confined = False
                                detail = (
                                    "TCP 443 egress" if allows_443 else "external egress"
                                )
                                findings.append(
                                    {
                                        "check": "single_namespace_confined",
                                        "severity": "error",
                                        "resource": resource_id,
                                        "message": (
                                            f"Unrequested {detail} rule present while "
                                            "allow_llm_https_egress is disabled"
                                        ),
                                    }
                                )
                            elif not is_strict_443:
                                single_namespace_confined = False
                                findings.append(
                                    {
                                        "check": "single_namespace_confined",
                                        "severity": "error",
                                        "resource": resource_id,
                                        "message": (
                                            "Opt-in LLM egress rule must restrict ports strictly to TCP 443"
                                        ),
                                    }
                                )
                            elif not scoped_llm:
                                single_namespace_confined = False
                                findings.append(
                                    {
                                        "check": "single_namespace_confined",
                                        "severity": "error",
                                        "resource": resource_id,
                                        "message": (
                                            "TCP 443 egress rule must be scoped strictly to "
                                            "cns-mcp and/or campaigns-steward pods "
                                            "(enclaves-custodian and postgres must remain zero-internet-egress)"
                                        ),
                                    }
                                )
                    peers = rule.get(peer_key)
                    if not isinstance(peers, list):
                        continue
                    for peer in peers:
                        if not isinstance(peer, Mapping):
                            continue
                        ns_sel = peer.get("namespaceSelector")
                        if ns_sel is not None:
                            match_labels = (
                                ns_sel.get("matchLabels")
                                if isinstance(ns_sel, Mapping) and isinstance(ns_sel.get("matchLabels"), Mapping)
                                else {}
                            )
                            pinned = match_labels.get("kubernetes.io/metadata.name")
                            pod_sel = peer.get("podSelector")
                            pod_labels = (
                                pod_sel.get("matchLabels")
                                if isinstance(pod_sel, Mapping) and isinstance(pod_sel.get("matchLabels"), Mapping)
                                else {}
                            )
                            targets_dns_pod = (
                                str(pod_labels.get("k8s-app") or "").lower() in _DNS_APP_LABEL_VALUES
                                or str(pod_labels.get("app.kubernetes.io/name") or "").lower() in _DNS_APP_LABEL_VALUES
                            )
                            allowed_dns_egress = (
                                direction == "egress"
                                and is_dns_port53_only
                                and (
                                    (pinned == "kube-system" and (not pod_labels or targets_dns_pod))
                                    or (not match_labels and targets_dns_pod)
                                )
                            )
                            if pinned != expected_namespace and not allowed_dns_egress:
                                single_namespace_confined = False
                                findings.append(
                                    {
                                        "check": "single_namespace_confined",
                                        "severity": "error",
                                        "resource": resource_id,
                                        "message": f"NetworkPolicy {direction} namespaceSelector escapes '{expected_namespace}'",
                                    }
                                )
            # Catch policyTypes including Egress with empty rule list (deny-all is safe; do nothing).
            _ = policy_types

        # ConfigMap Postgres TLS inspection
        if kind == "ConfigMap":
            cm_data = raw_doc.get("data") if isinstance(raw_doc.get("data"), Mapping) else {}
            for key_name in _PG_SSLMODE_ENV_NAMES:
                if key_name in cm_data:
                    val = str(cm_data[key_name]).strip().lower()
                    if postgres_mode == "external":
                        if val in ALLOWED_EXTERNAL_POSTGRES_SSLMODES:
                            saw_external_pg_tls = True
                        else:
                            postgres_tls_valid = False
                            findings.append(
                                {
                                    "check": "postgres_tls_valid",
                                    "severity": "error",
                                    "resource": resource_id,
                                    "message": f"{key_name}='{val}' is invalid for external Postgres; require require|verify-ca|verify-full",
                                }
                            )
            for key_name in _PG_URL_ENV_NAMES:
                if key_name in cm_data and isinstance(cm_data[key_name], str):
                    url_ok, url_err = validate_external_postgres_url(cm_data[key_name])
                    if postgres_mode == "external":
                        if url_ok:
                            saw_external_pg_tls = True
                        else:
                            postgres_tls_valid = False
                            findings.append(
                                {
                                    "check": "postgres_tls_valid",
                                    "severity": "error",
                                    "resource": resource_id,
                                    "message": f"{key_name} in ConfigMap failed TLS validation: {url_err}",
                                }
                            )

        # Secret database_url / database-url inspection (stringData and base64 data; never echo values)
        if kind == "Secret":
            s_data = raw_doc.get("stringData") if isinstance(raw_doc.get("stringData"), Mapping) else {}
            b64_data = raw_doc.get("data") if isinstance(raw_doc.get("data"), Mapping) else {}
            for db_key in _SECRET_DB_URL_KEYS:
                raw_db_url = s_data.get(db_key)
                if isinstance(raw_db_url, str) and postgres_mode == "external":
                    url_ok, url_err = validate_external_postgres_url(raw_db_url)
                    if url_ok:
                        saw_external_pg_tls = True
                    else:
                        postgres_tls_valid = False
                        findings.append(
                            {
                                "check": "postgres_tls_valid",
                                "severity": "error",
                                "resource": resource_id,
                                "message": f"Secret stringData[{db_key}] failed TLS validation: {url_err}",
                            }
                        )
                raw_b64 = b64_data.get(db_key)
                if isinstance(raw_b64, str) and postgres_mode == "external":
                    try:
                        decoded_url = base64.b64decode(raw_b64, validate=True).decode("utf-8")
                    except (ValueError, UnicodeDecodeError):
                        postgres_tls_valid = False
                        findings.append(
                            {
                                "check": "postgres_tls_valid",
                                "severity": "error",
                                "resource": resource_id,
                                "message": f"Secret data[{db_key}] is not valid base64 UTF-8",
                            }
                        )
                    else:
                        url_ok, url_err = validate_external_postgres_url(decoded_url)
                        if url_ok:
                            saw_external_pg_tls = True
                        else:
                            postgres_tls_valid = False
                            findings.append(
                                {
                                    "check": "postgres_tls_valid",
                                    "severity": "error",
                                    "resource": resource_id,
                                    "message": f"Secret data[{db_key}] failed TLS validation: {url_err}",
                                }
                            )

        # StatefulSet volumeClaimTemplates storageClass check
        if kind == "StatefulSet":
            st_spec = raw_doc.get("spec") if isinstance(raw_doc.get("spec"), Mapping) else {}
            vcts = st_spec.get("volumeClaimTemplates")
            if isinstance(vcts, list):
                for vct in vcts:
                    if not isinstance(vct, Mapping):
                        continue
                    vct_meta = vct.get("metadata") if isinstance(vct.get("metadata"), Mapping) else {}
                    vct_ns = vct_meta.get("namespace")
                    if vct_ns is not None and str(vct_ns) != expected_namespace:
                        single_namespace_confined = False
                        findings.append(
                            {
                                "check": "single_namespace_confined",
                                "severity": "error",
                                "resource": resource_id,
                                "message": f"volumeClaimTemplate namespace '{vct_ns}' escapes '{expected_namespace}'",
                            }
                        )
                    vct_spec = vct.get("spec") if isinstance(vct.get("spec"), Mapping) else {}
                    sc_name = str(vct_spec.get("storageClassName") or "").lower()
                    if sc_name in _CLOUD_STORAGE_CLASSES or any(
                        tok in sc_name for tok in _CLOUD_PROVISIONER_TOKENS
                    ):
                        no_cloud_lockin = False
                        findings.append(
                            {
                                "check": "no_cloud_lockin",
                                "severity": "error",
                                "resource": resource_id,
                                "message": f"Cloud-specific storageClassName '{sc_name}' in StatefulSet introduces lock-in",
                            }
                        )

        # ServiceAccount automount check (must be explicitly false)
        if kind == "ServiceAccount" and raw_doc.get("automountServiceAccountToken") is not False:
            app_secret_readonly_only = False
            findings.append(
                {
                    "check": "app_secret_readonly_only",
                    "severity": "error",
                    "resource": resource_id,
                    "message": "ServiceAccount must explicitly set automountServiceAccountToken: false",
                }
            )

        # Record Secret / ExternalSecret metadata for per-pod isolation checks.
        if kind in ("Secret", "ExternalSecret"):
            labels = metadata.get("labels") if isinstance(metadata.get("labels"), Mapping) else {}
            secret_comp = str(labels.get("app.kubernetes.io/component") or "").strip()
            secret_keys: list[str] = []
            target_name = ""
            has_data_from = False
            if kind == "Secret":
                sd = raw_doc.get("stringData") if isinstance(raw_doc.get("stringData"), Mapping) else {}
                bd = raw_doc.get("data") if isinstance(raw_doc.get("data"), Mapping) else {}
                secret_keys.extend(str(k) for k in sd.keys())
                secret_keys.extend(str(k) for k in bd.keys())
            else:
                es_spec_meta = raw_doc.get("spec") if isinstance(raw_doc.get("spec"), Mapping) else {}
                es_target = es_spec_meta.get("target") if isinstance(es_spec_meta.get("target"), Mapping) else {}
                raw_tname = es_target.get("name")
                if isinstance(raw_tname, str) and raw_tname.strip():
                    target_name = raw_tname.strip()
                es_data = es_spec_meta.get("data")
                if isinstance(es_data, list):
                    for entry in es_data:
                        if isinstance(entry, Mapping) and isinstance(entry.get("secretKey"), str):
                            secret_keys.append(entry["secretKey"])
                es_data_from = es_spec_meta.get("dataFrom")
                if es_data_from:
                    has_data_from = True
            secret_docs_meta.append(
                (resource_id, kind, name, target_name, secret_comp, secret_keys, has_data_from)
            )

        # Pod spec & container hardening checks
        workload_component = _resolve_workload_component(raw_doc, name)
        for pod_spec in _extract_pod_specs(raw_doc):
            if pod_spec.get("automountServiceAccountToken") is not False:
                app_secret_readonly_only = False
                findings.append(
                    {
                        "check": "app_secret_readonly_only",
                        "severity": "error",
                        "resource": resource_id,
                        "message": "Pod spec must explicitly set automountServiceAccountToken: false",
                    }
                )
            if pod_spec.get("hostNetwork") is True:
                containers_hardened = False
                findings.append(
                    {
                        "check": "containers_hardened",
                        "severity": "error",
                        "resource": resource_id,
                        "message": "hostNetwork: true is forbidden",
                    }
                )
            if pod_spec.get("hostPID") is True or pod_spec.get("hostIPC") is True:
                containers_hardened = False
                findings.append(
                    {
                        "check": "containers_hardened",
                        "severity": "error",
                        "resource": resource_id,
                        "message": "hostPID/hostIPC: true is forbidden",
                    }
                )

            secret_vol_names: set[str] = set()
            volumes = pod_spec.get("volumes")
            if isinstance(volumes, list):
                for vol in volumes:
                    if not isinstance(vol, Mapping):
                        continue
                    vname = str(vol.get("name") or "")
                    if _is_secret_volume(vol) and vname:
                        secret_vol_names.add(vname)
                    secret_cfg = vol.get("secret")
                    if isinstance(secret_cfg, Mapping):
                        s_name = secret_cfg.get("secretName")
                        if (
                            isinstance(s_name, str)
                            and s_name.strip()
                            and workload_component in _ALL_KNOWN_COMPONENTS
                        ):
                            component_secret_refs.setdefault(workload_component, set()).add(s_name.strip())
                        if "defaultMode" not in secret_cfg or not _is_valid_secret_mode(secret_cfg["defaultMode"]):
                            dm = secret_cfg.get("defaultMode")
                            app_secret_readonly_only = False
                            findings.append(
                                {
                                    "check": "app_secret_readonly_only",
                                    "severity": "error",
                                    "resource": resource_id,
                                    "message": (
                                        f"Secret volume '{vname or '<unnamed>'}' defaultMode {dm!r} "
                                        "must be explicitly set and <= 0o400 (256)"
                                    ),
                                }
                            )
                        s_items = secret_cfg.get("items")
                        if isinstance(s_items, list):
                            for item in s_items:
                                if isinstance(item, Mapping) and "mode" in item:
                                    im = item["mode"]
                                    if not _is_valid_secret_mode(im):
                                        app_secret_readonly_only = False
                                        findings.append(
                                            {
                                                "check": "app_secret_readonly_only",
                                                "severity": "error",
                                                "resource": resource_id,
                                                "message": (
                                                    f"Secret volume '{vname or '<unnamed>'}' item mode {im!r} "
                                                    "must be <= 0o400 (256)"
                                                ),
                                            }
                                        )
                    projected_cfg = vol.get("projected")
                    if isinstance(projected_cfg, Mapping):
                        sources = projected_cfg.get("sources")
                        has_secret_src = False
                        if isinstance(sources, list):
                            for src in sources:
                                if isinstance(src, Mapping) and isinstance(src.get("secret"), Mapping):
                                    has_secret_src = True
                                    ps_cfg = src["secret"]
                                    ps_name = ps_cfg.get("name")
                                    if (
                                        isinstance(ps_name, str)
                                        and ps_name.strip()
                                        and workload_component in _ALL_KNOWN_COMPONENTS
                                    ):
                                        component_secret_refs.setdefault(workload_component, set()).add(
                                            ps_name.strip()
                                        )
                                    ps_items = ps_cfg.get("items")
                                    if isinstance(ps_items, list):
                                        for item in ps_items:
                                            if isinstance(item, Mapping) and "mode" in item:
                                                im = item["mode"]
                                                if not _is_valid_secret_mode(im):
                                                    app_secret_readonly_only = False
                                                    findings.append(
                                                        {
                                                            "check": "app_secret_readonly_only",
                                                            "severity": "error",
                                                            "resource": resource_id,
                                                            "message": (
                                                                f"Projected Secret volume '{vname or '<unnamed>'}' "
                                                                f"item mode {im!r} must be <= 0o400 (256)"
                                                            ),
                                                        }
                                                    )
                        if has_secret_src and (
                            "defaultMode" not in projected_cfg
                            or not _is_valid_secret_mode(projected_cfg["defaultMode"])
                        ):
                            dm = projected_cfg.get("defaultMode")
                            app_secret_readonly_only = False
                            findings.append(
                                {
                                    "check": "app_secret_readonly_only",
                                    "severity": "error",
                                    "resource": resource_id,
                                    "message": (
                                        f"Projected Secret volume '{vname or '<unnamed>'}' defaultMode {dm!r} "
                                        "must be explicitly set and <= 0o400 (256)"
                                    ),
                                }
                            )
                    if "hostPath" in vol:
                        containers_hardened = False
                        findings.append(
                            {
                                "check": "containers_hardened",
                                "severity": "error",
                                "resource": resource_id,
                                "message": f"hostPath volume '{vname or '<unnamed>'}' is forbidden",
                            }
                        )
                    for plugin in _CLOUD_VOLUME_PLUGINS:
                        if plugin in vol:
                            no_cloud_lockin = False
                            findings.append(
                                {
                                    "check": "no_cloud_lockin",
                                    "severity": "error",
                                    "resource": resource_id,
                                    "message": f"Cloud-specific volume plugin '{plugin}' introduces lock-in",
                                }
                            )

            pod_sc = (
                pod_spec.get("securityContext")
                if isinstance(pod_spec.get("securityContext"), Mapping)
                else {}
            )
            pod_run_as_non_root = pod_sc.get("runAsNonRoot")
            pod_run_as_user = pod_sc.get("runAsUser")
            pod_seccomp = (
                pod_sc.get("seccompProfile", {}).get("type")
                if isinstance(pod_sc.get("seccompProfile"), Mapping)
                else None
            )

            for container in _iter_all_containers(pod_spec):
                cname = str(container.get("name") or "container")
                c_res = f"{resource_id}:{cname}"
                image_low = str(container.get("image") or "").lower()
                if any(tok in image_low for tok in _DNS_IMAGE_TOKENS):
                    zero_in_app_dns_management = False
                    findings.append(
                        {
                            "check": "zero_in_app_dns_management",
                            "severity": "error",
                            "resource": c_res,
                            "message": f"DNS management container image '{container.get('image')}' is forbidden",
                        }
                    )

                c_sc = (
                    container.get("securityContext")
                    if isinstance(container.get("securityContext"), Mapping)
                    else {}
                )
                eff_non_root = (
                    c_sc.get("runAsNonRoot") if "runAsNonRoot" in c_sc else pod_run_as_non_root
                )
                eff_uid = c_sc.get("runAsUser") if "runAsUser" in c_sc else pod_run_as_user
                eff_seccomp = (
                    c_sc.get("seccompProfile", {}).get("type")
                    if isinstance(c_sc.get("seccompProfile"), Mapping)
                    else pod_seccomp
                )

                if c_sc.get("privileged") is True:
                    containers_hardened = False
                    findings.append(
                        {
                            "check": "containers_hardened",
                            "severity": "error",
                            "resource": c_res,
                            "message": "privileged: true is forbidden",
                        }
                    )
                if eff_non_root is not True:
                    containers_hardened = False
                    findings.append(
                        {
                            "check": "containers_hardened",
                            "severity": "error",
                            "resource": c_res,
                            "message": "runAsNonRoot must be true",
                        }
                    )
                if eff_uid == 0:
                    containers_hardened = False
                    findings.append(
                        {
                            "check": "containers_hardened",
                            "severity": "error",
                            "resource": c_res,
                            "message": "runAsUser must not be root (0)",
                        }
                    )
                if c_sc.get("readOnlyRootFilesystem") is not True:
                    containers_hardened = False
                    findings.append(
                        {
                            "check": "containers_hardened",
                            "severity": "error",
                            "resource": c_res,
                            "message": "readOnlyRootFilesystem must be true",
                        }
                    )
                if c_sc.get("allowPrivilegeEscalation") is not False:
                    containers_hardened = False
                    findings.append(
                        {
                            "check": "containers_hardened",
                            "severity": "error",
                            "resource": c_res,
                            "message": "allowPrivilegeEscalation must be false",
                        }
                    )
                caps = c_sc.get("capabilities") if isinstance(c_sc.get("capabilities"), Mapping) else {}
                drop_caps = [str(c).upper() for c in (caps.get("drop") or [])]
                add_caps = [str(c).upper() for c in (caps.get("add") or [])]
                if "ALL" not in drop_caps:
                    containers_hardened = False
                    findings.append(
                        {
                            "check": "containers_hardened",
                            "severity": "error",
                            "resource": c_res,
                            "message": "capabilities.drop must include 'ALL'",
                        }
                    )
                if add_caps:
                    containers_hardened = False
                    findings.append(
                        {
                            "check": "containers_hardened",
                            "severity": "error",
                            "resource": c_res,
                            "message": f"capabilities.add must be empty (found {add_caps})",
                        }
                    )
                if eff_seccomp != "RuntimeDefault":
                    containers_hardened = False
                    findings.append(
                        {
                            "check": "containers_hardened",
                            "severity": "error",
                            "resource": c_res,
                            "message": "seccompProfile.type must be 'RuntimeDefault'",
                        }
                    )

                mounts = container.get("volumeMounts")
                if isinstance(mounts, list):
                    for mount in mounts:
                        if not isinstance(mount, Mapping):
                            continue
                        m_name = str(mount.get("name") or "")
                        if m_name in secret_vol_names and mount.get("readOnly") is not True:
                            app_secret_readonly_only = False
                            findings.append(
                                {
                                    "check": "app_secret_readonly_only",
                                    "severity": "error",
                                    "resource": c_res,
                                    "message": f"Secret volumeMount '{m_name}' must set readOnly: true",
                                }
                            )

                env_from_list = container.get("envFrom")
                if isinstance(env_from_list, list):
                    for ef in env_from_list:
                        if isinstance(ef, Mapping) and isinstance(ef.get("secretRef"), Mapping):
                            sr_name = ef["secretRef"].get("name")
                            if (
                                isinstance(sr_name, str)
                                and sr_name.strip()
                                and workload_component in _ALL_KNOWN_COMPONENTS
                            ):
                                component_secret_refs.setdefault(workload_component, set()).add(sr_name.strip())

                env_list = container.get("env")
                if isinstance(env_list, list):
                    for env_entry in env_list:
                        if not isinstance(env_entry, Mapping):
                            continue
                        val_from = env_entry.get("valueFrom")
                        if isinstance(val_from, Mapping) and isinstance(val_from.get("secretKeyRef"), Mapping):
                            skr_name = val_from["secretKeyRef"].get("name")
                            if (
                                isinstance(skr_name, str)
                                and skr_name.strip()
                                and workload_component in _ALL_KNOWN_COMPONENTS
                            ):
                                component_secret_refs.setdefault(workload_component, set()).add(skr_name.strip())
                        env_name = str(env_entry.get("name") or "")
                        env_val = env_entry.get("value")
                        if not isinstance(env_val, str):
                            continue
                        if env_name in _PG_URL_ENV_NAMES:
                            if postgres_mode == "external":
                                url_ok, url_err = validate_external_postgres_url(env_val)
                                if url_ok:
                                    saw_external_pg_tls = True
                                else:
                                    postgres_tls_valid = False
                                    findings.append(
                                        {
                                            "check": "postgres_tls_valid",
                                            "severity": "error",
                                            "resource": c_res,
                                            "message": f"{env_name} failed TLS validation: {url_err}",
                                        }
                                    )
                        elif env_name in _PG_SSLMODE_ENV_NAMES and postgres_mode == "external":
                            mode_low = env_val.strip().lower()
                            if mode_low in ALLOWED_EXTERNAL_POSTGRES_SSLMODES:
                                saw_external_pg_tls = True
                            else:
                                postgres_tls_valid = False
                                findings.append(
                                    {
                                        "check": "postgres_tls_valid",
                                        "severity": "error",
                                        "resource": c_res,
                                        "message": f"{env_name}='{env_val}' is invalid for external Postgres",
                                    }
                                )

    # Per-pod Secret isolation checks (enclaves-custodian and postgres must never share LLM Secrets or keys).
    llm_secret_refs = set()
    for llm_comp in _LLM_SECRET_COMPONENTS:
        llm_secret_refs |= component_secret_refs.get(llm_comp, set())
    isolated_secret_refs = set()
    for iso_comp in _ISOLATED_NO_LLM_COMPONENTS:
        iso_refs = component_secret_refs.get(iso_comp, set())
        isolated_secret_refs |= iso_refs
        shared = sorted(iso_refs & llm_secret_refs)
        if shared:
            app_secret_readonly_only = False
            findings.append(
                {
                    "check": "app_secret_readonly_only",
                    "severity": "error",
                    "resource": f"secret-isolation/{iso_comp}",
                    "message": (
                        f"Component '{iso_comp}' must not share Secret(s) {shared} "
                        "with cns-mcp or campaigns-steward"
                    ),
                }
            )

    for s_res_id, s_kind, s_name, s_target_name, s_comp, s_keys, s_has_data_from in secret_docs_meta:
        candidate_names = [n for n in (s_name, s_target_name) if n]
        is_isolated_target = s_comp in _ISOLATED_NO_LLM_COMPONENTS or any(
            n in isolated_secret_refs
            or n.endswith("-enclaves")
            or n.endswith("-enclaves-custodian")
            or n.endswith("-postgres")
            for n in candidate_names
        )
        if not is_isolated_target:
            continue
        if s_has_data_from:
            app_secret_readonly_only = False
            findings.append(
                {
                    "check": "app_secret_readonly_only",
                    "severity": "error",
                    "resource": s_res_id,
                    "message": (
                        f"{s_kind} '{s_target_name or s_name}' for isolated component must not use "
                        "spec.dataFrom bulk secret extraction"
                    ),
                }
            )
        bad_keys = sorted({k for k in s_keys if _is_llm_secret_key_name(k)})
        if bad_keys:
            app_secret_readonly_only = False
            findings.append(
                {
                    "check": "app_secret_readonly_only",
                    "severity": "error",
                    "resource": s_res_id,
                    "message": (
                        f"{s_kind} '{s_target_name or s_name}' for isolated component must not contain "
                        f"LLM API key(s): {', '.join(bad_keys)}"
                    ),
                }
            )

    if postgres_mode == "external" and postgres_tls_valid and not saw_external_pg_tls:
        postgres_tls_valid = False
        findings.append(
            {
                "check": "postgres_tls_valid",
                "severity": "error",
                "resource": "postgres",
                "message": "External Postgres manifests must declare TLS sslmode (require|verify-ca|verify-full)",
            }
        )

    decision = evaluate_k8s_deploy_gate(
        namespace_valid,
        single_namespace_confined,
        rbac_namespace_only,
        app_secret_readonly_only,
        zero_in_app_dns_management,
        postgres_tls_valid,
        containers_hardened,
        no_cloud_lockin,
    )
    return {
        "ok": decision == "allow_k8s_deploy",
        "decision": decision,
        "namespace": expected_namespace,
        "postgres_mode": postgres_mode,
        "allow_llm_https_egress": bool(allow_llm_https_egress),
        "document_count": len(docs),
        "checks": {
            "namespace_valid": namespace_valid,
            "single_namespace_confined": single_namespace_confined,
            "rbac_namespace_only": rbac_namespace_only,
            "app_secret_readonly_only": app_secret_readonly_only,
            "zero_in_app_dns_management": zero_in_app_dns_management,
            "postgres_tls_valid": postgres_tls_valid,
            "containers_hardened": containers_hardened,
            "no_cloud_lockin": no_cloud_lockin,
        },
        "findings": findings,
    }


def _anchor_store_for_path(path: Path, repo_root: Path | None) -> tuple[Path, str]:
    """Return ``(store_root, logical_key)`` anchored at ``repo_root`` when inside it."""
    if repo_root is not None:
        anchor = Path(repo_root).expanduser().resolve()
        candidate = path.expanduser()
        if not candidate.is_absolute():
            candidate = Path(os.path.normpath(str(anchor / candidate)))
        else:
            candidate = Path(os.path.normpath(str(candidate)))
        for cand in (candidate, candidate.resolve() if not candidate.is_symlink() else candidate):
            try:
                rel = cand.relative_to(anchor)
                return anchor, rel.as_posix()
            except ValueError:
                continue
    parent = path.expanduser().parent
    return parent, path.expanduser().name


def _read_via_spi(path: Path, *, repo_root: Path | None = None) -> str:
    """Read UTF-8 text from ``path`` via ``ArtifactStoreProvider.read()``."""
    store_root, logical_key = _anchor_store_for_path(path, repo_root)
    reg = cns_storage.StoreRegistry.for_repo(store_root)
    provider = reg.get_provider()
    ref = cns_storage.ObjRef(
        backend=provider.capabilities().backend_id,
        mount=str(getattr(provider, "mount_id", None) or cns_storage.DEFAULT_MOUNT),
        logical_key=logical_key,
    )
    res = provider.read(ref, viewer=cns_storage.ViewerContext.local_cli())
    return cns_storage.unwrap_readable(res).as_text()


def _write_via_spi(
    path: Path,
    text: str,
    *,
    mode: int | None = None,
    repo_root: Path | None = None,
) -> None:
    """Atomically write ``text`` to ``path`` via ``ArtifactStoreProvider.write_cas()``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise PermissionError(f"Refusing to write deployment artifact through symlink: {path}")
    store_root, logical_key = _anchor_store_for_path(path, repo_root)
    reg = cns_storage.StoreRegistry.for_repo(store_root)
    provider = reg.get_provider()
    ref = cns_storage.ObjRef(
        backend=provider.capabilities().backend_id,
        mount=str(getattr(provider, "mount_id", None) or cns_storage.DEFAULT_MOUNT),
        logical_key=logical_key,
    )
    scope = cns_storage.SCOPE_LOCAL_PRIVATE if mode == 0o600 else cns_storage.SCOPE_PUBLIC
    provider.write_cas(
        ref,
        text,
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id=scope,
        mode=mode,
    )
    if mode is not None and os.name != "nt":
        os.chmod(path, mode)


def _atomic_write_0600(path: Path, text: str, *, repo_root: Path | None = None) -> None:
    if path.is_symlink():
        raise PermissionError(f"Refusing to write secret material through symlink: {path}")
    _write_via_spi(path, text, mode=0o600, repo_root=repo_root)


@contextlib.contextmanager
def _exclusive_advisory_lock(lock_path: Path, *, timeout_seconds: float = 10.0) -> Iterator[int]:
    """Acquire an exclusive 0o600 advisory lock via ``_atomic.acquire_pidlock``."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    if lock_path.is_symlink():
        raise PermissionError(f"Refusing symlink lock path: {lock_path}")
    deadline = time.monotonic() + max(0.1, float(timeout_seconds))
    payload = f"pid={os.getpid()}\n".encode("utf-8")
    cm: Any = None
    fd: int | None = None
    while True:
        cand = acquire_pidlock(lock_path, content=payload, mode=0o600)
        try:
            fd = cand.__enter__()
            cm = cand
            break
        except BlockingIOError as exc:
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Timed out waiting for secret bootstrap lock: {lock_path}") from exc
            time.sleep(0.02)
    try:
        yield int(fd) if fd is not None else -1
    finally:
        if cm is not None:
            cm.__exit__(None, None, None)


def _find_git_root(path: Path) -> Path | None:
    candidate = path.resolve() if path.exists() else path.parent.resolve()
    for current in (candidate, *candidate.parents):
        if (current / ".git").exists():
            return current
    return None


def _refuse_tracked_git_path(target_path: Path, mode: str) -> None:
    """Strictly refuse writing secret material into `.git` or tracked/unignored Git paths."""
    resolved = target_path.resolve()
    if ".git" in resolved.parts:
        raise PermissionError(f"Refusing to write Kubernetes secret file inside .git: {resolved}")

    git_root = _find_git_root(resolved)
    if git_root is None:
        return

    try:
        rel = str(resolved.relative_to(git_root))
    except ValueError:
        return

    # Always refuse already-tracked files in both modes.
    ls_res = subprocess.run(
        ["git", "-C", str(git_root), "ls-files", "--error-unmatch", "--", rel],
        capture_output=True,
        text=True,
        check=False,
    )
    if ls_res.returncode == 0:
        raise PermissionError(
            f"Refusing to write Kubernetes secrets to tracked Git path '{rel}' inside {git_root}"
        )

    # For k8s-secret mode (raw credentials), also require the target path to be gitignored.
    if mode == "k8s-secret":
        chk_res = subprocess.run(
            ["git", "-C", str(git_root), "check-ignore", "-q", "--", rel],
            capture_output=True,
            text=True,
            check=False,
        )
        if chk_res.returncode != 0:
            raise PermissionError(
                f"Refusing to write raw Kubernetes Secret YAML to non-ignored Git path '{rel}' "
                f"(use .cns-local/k8s-secrets/<namespace>/secrets.yaml or a path outside Git)"
            )


def _refuse_symlink_output_path(raw_target: Path, base_dir: Path) -> None:
    """Refuse symlinks on ``raw_target`` and any ancestor under ``base_dir`` before ``.resolve()``."""
    if not raw_target.is_absolute():
        cur = base_dir
        for part in raw_target.parts:
            cur = cur / part
            if cur.is_symlink():
                raise PermissionError(f"Refusing symlink path in secret output: {cur}")
        return

    norm = Path(os.path.normpath(str(raw_target)))
    if raw_target.is_symlink() or norm.is_symlink():
        raise PermissionError(f"Refusing symlink path in secret output: {raw_target}")
    # Check ancestors strictly beneath base_dir (or non-system symlinks elsewhere).
    cur_check = norm
    while cur_check != cur_check.parent:
        if cur_check == base_dir:
            break
        if cur_check.is_symlink():
            # Allow macOS root-level firmlinks/symlinks (/var -> /private/var, /tmp -> /private/tmp, /etc -> /private/etc).
            if str(cur_check) in ("/var", "/tmp", "/etc"):
                break
            raise PermissionError(f"Refusing symlink path in secret output: {cur_check}")
        cur_check = cur_check.parent


def _read_bootstrap_state(state_path: Path, *, repo_root: Path | None = None) -> dict[str, Any]:
    if not state_path.exists():
        return {"bootstrap_epoch": 0}
    try:
        parsed = json.loads(_read_via_spi(state_path, repo_root=repo_root))
        if isinstance(parsed, dict):
            epoch = parsed.get("bootstrap_epoch", 0)
            if isinstance(epoch, int) and not isinstance(epoch, bool) and epoch >= 0:
                return parsed
    except (OSError, ValueError, cns_storage.ArtifactNotFoundError) as exc:
        raise PermissionError(f"Corrupt or unreadable bootstrap state at {state_path}: {exc}") from exc
    return {"bootstrap_epoch": 0}


def _normalize_llm_key_names(raw: Sequence[str] | str | None) -> list[str]:
    """Validate and deduplicate operator-supplied LLM secret key names."""
    if raw is None:
        return []
    items = [raw] if isinstance(raw, str) else list(raw)
    result: list[str] = []
    for entry in items:
        if not isinstance(entry, str):
            raise ValueError(f"invalid LLM key name {entry!r}; expected uppercase identifier")
        if not entry.strip():
            raise ValueError("LLM key name must not be empty")
        for part in entry.split(","):
            name = part.strip()
            if not name:
                raise ValueError("LLM key name must not be empty")
            if not _LLM_KEY_NAME_RE.fullmatch(name):
                raise ValueError(
                    f"invalid LLM key name {name!r}; must match ^[A-Z][A-Z0-9_]{{1,63}}$"
                )
            if name not in result:
                result.append(name)
    return result


def _read_regular_secret_input_file(raw_path: Path | str, *, label: str) -> str:
    """Safely read an operator-supplied secret input file without symlinks or echoing."""
    path = Path(raw_path).expanduser()
    if path.is_symlink():
        raise PermissionError(f"Refusing symlink path for {label}: {path}")
    _refuse_symlink_output_path(
        path,
        Path(path.anchor) if path.is_absolute() else Path.cwd().resolve(),
    )
    try:
        lstat = os.lstat(path)
    except FileNotFoundError as exc:
        raise ValueError(f"{label} does not exist: {path}") from exc
    except OSError as exc:
        raise ValueError(f"{label} is not accessible: {path}") from exc
    if not stat.S_ISREG(lstat.st_mode):
        raise ValueError(f"{label} must be a regular file: {path}")
    if lstat.st_size > _LLM_INPUT_MAX_BYTES:
        raise ValueError(f"{label} exceeds maximum allowed size ({_LLM_INPUT_MAX_BYTES} bytes)")
    try:
        return read_text_safe(path, encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"Failed to read {label} as UTF-8: {path}") from exc


def _parse_llm_env_file(
    raw_path: Path | str,
    *,
    requested_names: Sequence[str] | None = None,
) -> dict[str, str]:
    """Parse an explicit operator-supplied dotenv file without reading ``os.environ``."""
    text = _read_regular_secret_input_file(raw_path, label="--llm-env-file")
    req_list = list(requested_names or [])
    req_set = set(req_list)
    parsed: dict[str, str] = {}

    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export ") and "=" in line:
            line = line[len("export ") :].strip()
        if "=" not in line:
            raise ValueError(f"malformed entry on line {lineno} in --llm-env-file (expected KEY=VALUE)")
        key_raw, val_raw = line.split("=", 1)
        key = key_raw.strip()
        if req_set and key not in req_set:
            continue
        if not _LLM_KEY_NAME_RE.fullmatch(key):
            raise ValueError(
                f"invalid LLM key name on line {lineno} in --llm-env-file; "
                "must match ^[A-Z][A-Z0-9_]{1,63}$"
            )
        val = val_raw.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        if not val.strip():
            raise ValueError(f"LLM key {key!r} in --llm-env-file must not be empty")
        if key in parsed:
            raise ValueError(f"duplicate LLM key {key!r} in --llm-env-file")
        parsed[key] = val

    if req_list:
        missing = [name for name in req_list if name not in parsed]
        if missing:
            raise ValueError(
                f"requested LLM key(s) not found in --llm-env-file: {', '.join(missing)}"
            )
        return {name: parsed[name] for name in req_list}

    if not parsed:
        raise ValueError("--llm-env-file contains no valid KEY=VALUE entries")
    return parsed


def _read_llm_key_file(
    raw_path: Path | str,
    *,
    requested_names: Sequence[str] | None = None,
) -> dict[str, str]:
    """Read a single raw LLM key from an explicit operator-supplied file."""
    req_list = list(requested_names or [])
    if len(req_list) > 1:
        raise ValueError("--llm-key-file supports at most one --llm-key-name")
    key_name = req_list[0] if req_list else _LLM_KEY_DEFAULT_NAME
    text = _read_regular_secret_input_file(raw_path, label="--llm-key-file")
    value = text.strip()
    if not value or "\n" in value or "\r" in value:
        raise ValueError("--llm-key-file must contain a single non-empty key value")
    return {key_name: value}


def _resolve_operator_llm_keys(
    *,
    mode: str,
    llm_env_file: Path | str | None,
    llm_key_file: Path | str | None,
    llm_key_names: Sequence[str] | str | None,
) -> tuple[dict[str, str], list[str]]:
    """Resolve explicit operator-selected LLM keys without touching ``os.environ``."""
    if llm_env_file is not None and llm_key_file is not None:
        raise ValueError("cannot combine --llm-env-file and --llm-key-file")
    names = _normalize_llm_key_names(llm_key_names)

    if mode == "external-secrets":
        if llm_env_file is not None:
            parsed = _parse_llm_env_file(llm_env_file, requested_names=names)
            return {}, list(parsed.keys())
        if llm_key_file is not None:
            parsed = _read_llm_key_file(llm_key_file, requested_names=names)
            return {}, list(parsed.keys())
        return {}, names

    if llm_env_file is not None:
        parsed = _parse_llm_env_file(llm_env_file, requested_names=names)
        return parsed, list(parsed.keys())
    if llm_key_file is not None:
        parsed = _read_llm_key_file(llm_key_file, requested_names=names)
        return parsed, list(parsed.keys())
    if names:
        raise ValueError(
            "k8s-secret mode with --llm-key-name requires --llm-env-file or --llm-key-file "
            "(ambient environment variables are never harvested)"
        )
    return {}, []


def init_k8s_secrets(
    repo_root: Path | str | None = None,
    *,
    namespace: str = DEFAULT_K8S_NAMESPACE,
    mode: str = "k8s-secret",
    output_path: Path | str | None = None,
    postgres_mode: str = "bundled",
    external_postgres_url: str | None = None,
    secret_name: str = DEFAULT_SECRET_NAME,
    token_label: str = "k8s-default",
    token_profile: str = "readonly",
    allowed_scopes: Sequence[str] | None = None,
    token_ttl: int | None = None,
    in_cluster_repo_root: str | None = None,
    llm_env_file: Path | str | None = None,
    llm_key_file: Path | str | None = None,
    llm_key_names: Sequence[str] | str | None = None,
    rotate: bool = False,
    lock_timeout_seconds: float = 10.0,
) -> dict[str, Any]:
    """Bootstrap Kubernetes secrets out-of-band under an exclusive 0o600 lock.

    - ``mode="k8s-secret"`` writes a ``0o600`` Secret YAML strictly outside
      tracked/unignored Git directories (default
      ``.cns-local/k8s-secrets/<namespace>/secrets.yaml``). Only the SHA-256
      hash of the generated MCP HTTP bearer token is persisted in
      ``mcp_http_tokens.json``; the raw bearer token is returned once in memory.
    - ``mode="external-secrets"`` writes a secret-free ``ExternalSecret``
      placeholder template with zero raw credentials on disk.
    - Existing secret manifests are never overwritten unless ``rotate=True``
      (fenced by monotonic ``bootstrap_epoch``).
    """
    ns_ok, ns_err = validate_k8s_namespace(namespace)
    if not ns_ok:
        raise ValueError(ns_err)
    if mode not in VALID_SECRET_MODES:
        raise ValueError(
            f"invalid secret bootstrap mode {mode!r}; expected one of {', '.join(VALID_SECRET_MODES)}"
        )
    if postgres_mode not in VALID_POSTGRES_MODES:
        raise ValueError(
            f"invalid postgres_mode {postgres_mode!r}; expected one of {', '.join(VALID_POSTGRES_MODES)}"
        )
    if not _RFC1123_LABEL_RE.fullmatch(secret_name):
        raise ValueError("secret_name must be a valid RFC-1123 DNS label")
    if len(secret_name) + len("-campaigns") > 63:
        raise ValueError("secret_name must be <= 53 characters to fit per-component secret suffixes")
    if not _SAFE_TOKEN_LABEL_RE.fullmatch(token_label):
        raise ValueError("token_label must match [A-Za-z0-9][A-Za-z0-9._-]{0,63}")
    if token_profile not in VALID_TOKEN_PROFILES:
        raise ValueError(
            f"invalid token_profile {token_profile!r}; expected one of {', '.join(VALID_TOKEN_PROFILES)}"
        )

    eff_scopes: list[str]
    if allowed_scopes is not None:
        cleaned: list[str] = []
        for item in allowed_scopes:
            if not isinstance(item, str) or not _SCOPE_ID_RE.fullmatch(item):
                raise ValueError(f"invalid ScopeId in allowed_scopes: {item!r}")
            if item not in cleaned:
                cleaned.append(item)
        if not cleaned:
            raise ValueError("allowed_scopes must not be empty when explicitly specified")
        eff_scopes = sorted(cleaned)
    else:
        eff_scopes = ["public", "repo_private"] if token_profile in ("owner_readonly", "core", "cos", "full") else ["public"]

    if token_profile == "cloud_worker" and "local_private" in eff_scopes:
        raise ValueError("local_private scope is forbidden for cloud_worker tokens")

    eff_token_ttl: int | None = None
    eff_in_cluster_repo_root: str | None = None
    eff_repo_root_sha256: str | None = None
    if token_profile == "cloud_worker":
        if token_ttl is None:
            eff_token_ttl = CLOUD_WORKER_DEFAULT_TTL_SECONDS
        elif isinstance(token_ttl, bool) or not isinstance(token_ttl, int):
            raise ValueError(
                f"cloud_worker token_ttl must be an integer between "
                f"{CLOUD_WORKER_MIN_TTL_SECONDS} and {CLOUD_WORKER_MAX_TTL_SECONDS}"
            )
        elif token_ttl < CLOUD_WORKER_MIN_TTL_SECONDS or token_ttl > CLOUD_WORKER_MAX_TTL_SECONDS:
            raise ValueError(
                f"cloud_worker token_ttl={token_ttl} out of allowed range "
                f"[{CLOUD_WORKER_MIN_TTL_SECONDS}, {CLOUD_WORKER_MAX_TTL_SECONDS}]"
            )
        else:
            eff_token_ttl = int(token_ttl)
        raw_in_cluster_root = (
            in_cluster_repo_root.strip()
            if isinstance(in_cluster_repo_root, str) and in_cluster_repo_root.strip()
            else DEFAULT_REPO_ROOT_MOUNT
        )
        eff_in_cluster_repo_root = str(Path(raw_in_cluster_root).expanduser().resolve())
        eff_repo_root_sha256 = hashlib.sha256(eff_in_cluster_repo_root.encode("utf-8")).hexdigest()
    elif token_ttl is not None:
        if isinstance(token_ttl, bool) or not isinstance(token_ttl, int) or token_ttl < CLOUD_WORKER_MIN_TTL_SECONDS:
            raise ValueError(f"token_ttl must be an integer >= {CLOUD_WORKER_MIN_TTL_SECONDS}")
        eff_token_ttl = int(token_ttl)

    if postgres_mode == "external" and external_postgres_url is not None:
        pg_ok, pg_err = validate_external_postgres_url(external_postgres_url)
        if not pg_ok:
            raise ValueError(pg_err)

    llm_secret_values, resolved_llm_key_names = _resolve_operator_llm_keys(
        mode=mode,
        llm_env_file=llm_env_file,
        llm_key_file=llm_key_file,
        llm_key_names=llm_key_names,
    )

    base_dir = Path(repo_root).expanduser().resolve() if repo_root is not None else Path.cwd().resolve()
    if output_path is not None:
        raw_target = Path(output_path).expanduser()
        _refuse_symlink_output_path(raw_target, base_dir)
        joined = raw_target if raw_target.is_absolute() else (base_dir / raw_target)
        target = Path(os.path.normpath(str(joined)))
    else:
        filename = "secrets.yaml" if mode == "k8s-secret" else "external-secret.yaml"
        target = base_dir / ".cns-local" / "k8s-secrets" / namespace / filename
        _refuse_symlink_output_path(Path(".cns-local") / "k8s-secrets" / namespace / filename, base_dir)

    _refuse_tracked_git_path(target, mode)

    lock_path = target.parent / f".{target.name}.lock"
    state_path = target.parent / ".bootstrap_state.json"

    with _exclusive_advisory_lock(lock_path, timeout_seconds=lock_timeout_seconds):
        _refuse_tracked_git_path(target, mode)
        state = _read_bootstrap_state(state_path, repo_root=base_dir)
        current_epoch = int(state.get("bootstrap_epoch", 0))

        secret_names = _component_secret_names(secret_name)
        if target.exists() and not rotate:
            file_mode = stat.S_IMODE(target.lstat().st_mode) if os.name != "nt" else 0o600
            return {
                "ok": True,
                "created": False,
                "rotated": False,
                "mode": mode,
                "namespace": namespace,
                "secret_name": secret_name,
                "secret_names": secret_names,
                "output_path": str(target),
                "bootstrap_epoch": current_epoch,
                "file_mode": oct(file_mode),
                "token_label": token_label,
                "token_fingerprint": state.get("token_fingerprint"),
                "bearer_token": None,
                "llm_key_names": list(state.get("llm_key_names") or []),
            }

        is_rotation = target.exists() and rotate
        new_epoch = current_epoch + 1
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat().replace("+00:00", "Z")
        raw_token: str | None = None
        token_fingerprint: str | None = None
        token_expires_at: str | None = None
        cns_ver = _get_cns_version()
        manifests: list[dict[str, Any]] = []

        if mode == "k8s-secret":
            raw_token = f"cns_mcp_{secrets.token_urlsafe(32)}"
            token_sha256 = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
            token_fingerprint = token_sha256[:12]
            pg_user = "swarmcns"
            pg_password = secrets.token_urlsafe(32)
            signing_key = secrets.token_urlsafe(32)
            session_key = secrets.token_urlsafe(32)
            custodian_admin_token = secrets.token_urlsafe(32)

            if postgres_mode == "external":
                if external_postgres_url is not None:
                    db_url = external_postgres_url
                else:
                    db_url = (
                        "postgresql://<db-user>:<db-password>@<db-host>:5432/swarmcns"
                        "?sslmode=require"
                    )
            else:
                db_url = (
                    f"postgresql://swarmcns:{pg_password}"
                    f"@postgres.{namespace}.svc.cluster.local:{DEFAULT_POSTGRES_PORT}/swarmcns"
                    "?sslmode=disable"
                )

            token_entry: dict[str, Any] = {
                "label": token_label,
                "profile": token_profile,
                "allowed_scopes": eff_scopes,
                "token_sha256": token_sha256,
                "fingerprint": token_fingerprint,
                "created_at": now_iso,
                "rotated_at": now_iso if is_rotation else None,
                "revoked": False,
            }
            if token_profile == "cloud_worker" and eff_token_ttl is not None and eff_repo_root_sha256 is not None:
                token_expires_at = (now_dt + timedelta(seconds=eff_token_ttl)).isoformat().replace("+00:00", "Z")
                token_entry["ttl_seconds"] = eff_token_ttl
                token_entry["expires_at"] = token_expires_at
                token_entry["repo_root_sha256"] = eff_repo_root_sha256
                token_entry["bind_epic"] = None
                token_entry["bind_card"] = None
            elif eff_token_ttl is not None:
                token_expires_at = (now_dt + timedelta(seconds=eff_token_ttl)).isoformat().replace("+00:00", "Z")
                token_entry["ttl_seconds"] = eff_token_ttl
                token_entry["expires_at"] = token_expires_at

            tokens_payload = {
                "schema_version": 1,
                "updated_at": now_iso,
                "tokens": {
                    token_label: token_entry,
                },
            }

            mcp_string_data: dict[str, str] = {
                "mcp_http_tokens.json": json.dumps(tokens_payload, indent=2) + "\n",
                "database_url": db_url,
                "signing_key": signing_key,
                "session_signing_key": session_key,
            }
            campaigns_string_data: dict[str, str] = {
                "database_url": db_url,
                "signing_key": signing_key,
                "session_signing_key": session_key,
            }
            for llm_k, llm_v in llm_secret_values.items():
                mcp_string_data[llm_k] = llm_v
                campaigns_string_data[llm_k] = llm_v

            enclaves_string_data: dict[str, str] = {
                "CNS_ENC_CUSTODIAN_ADMIN_TOKEN": custodian_admin_token,
                "signing_key": signing_key,
            }
            postgres_string_data: dict[str, str] = {
                "postgres_user": pg_user,
                "postgres_password": pg_password,
            }

            per_component_secrets = (
                ("cns-mcp", secret_names["cns-mcp"], mcp_string_data),
                ("campaigns-steward", secret_names["campaigns-steward"], campaigns_string_data),
                ("enclaves-custodian", secret_names["enclaves-custodian"], enclaves_string_data),
                ("postgres", secret_names["postgres"], postgres_string_data),
            )
            for comp, comp_secret_name, comp_data in per_component_secrets:
                manifests.append(
                    {
                        "apiVersion": "v1",
                        "kind": "Secret",
                        "type": "Opaque",
                        "metadata": {
                            "name": comp_secret_name,
                            "namespace": namespace,
                            "annotations": {
                                "swarmcns.ai/bootstrap-epoch": str(new_epoch),
                                "swarmcns.ai/managed-out-of-band": "true",
                            },
                            "labels": _base_labels(comp, DEFAULT_RELEASE_NAME, cns_ver),
                        },
                        "stringData": comp_data,
                    }
                )
        else:
            llm_es_entries = [
                {
                    "secretKey": llm_k,
                    "remoteRef": {"key": f"swarmcns/{namespace}/{llm_k}"},
                }
                for llm_k in resolved_llm_key_names
            ]
            per_component_es: tuple[tuple[str, str, list[dict[str, Any]]], ...] = (
                (
                    "cns-mcp",
                    secret_names["cns-mcp"],
                    [
                        {
                            "secretKey": "mcp_http_tokens.json",
                            "remoteRef": {"key": f"swarmcns/{namespace}/mcp_http_tokens.json"},
                        },
                        {
                            "secretKey": "database_url",
                            "remoteRef": {"key": f"swarmcns/{namespace}/database_url"},
                        },
                        {
                            "secretKey": "signing_key",
                            "remoteRef": {"key": f"swarmcns/{namespace}/signing_key"},
                        },
                        {
                            "secretKey": "session_signing_key",
                            "remoteRef": {"key": f"swarmcns/{namespace}/session_signing_key"},
                        },
                        *llm_es_entries,
                    ],
                ),
                (
                    "campaigns-steward",
                    secret_names["campaigns-steward"],
                    [
                        {
                            "secretKey": "database_url",
                            "remoteRef": {"key": f"swarmcns/{namespace}/database_url"},
                        },
                        {
                            "secretKey": "signing_key",
                            "remoteRef": {"key": f"swarmcns/{namespace}/signing_key"},
                        },
                        {
                            "secretKey": "session_signing_key",
                            "remoteRef": {"key": f"swarmcns/{namespace}/session_signing_key"},
                        },
                        *llm_es_entries,
                    ],
                ),
                (
                    "enclaves-custodian",
                    secret_names["enclaves-custodian"],
                    [
                        {
                            "secretKey": "CNS_ENC_CUSTODIAN_ADMIN_TOKEN",
                            "remoteRef": {"key": f"swarmcns/{namespace}/CNS_ENC_CUSTODIAN_ADMIN_TOKEN"},
                        },
                        {
                            "secretKey": "signing_key",
                            "remoteRef": {"key": f"swarmcns/{namespace}/signing_key"},
                        },
                    ],
                ),
                (
                    "postgres",
                    secret_names["postgres"],
                    [
                        {
                            "secretKey": "postgres_user",
                            "remoteRef": {"key": f"swarmcns/{namespace}/postgres_user"},
                        },
                        {
                            "secretKey": "postgres_password",
                            "remoteRef": {"key": f"swarmcns/{namespace}/postgres_password"},
                        },
                    ],
                ),
            )
            for comp, comp_secret_name, es_data in per_component_es:
                manifests.append(
                    {
                        "apiVersion": "external-secrets.io/v1beta1",
                        "kind": "ExternalSecret",
                        "metadata": {
                            "name": comp_secret_name,
                            "namespace": namespace,
                            "annotations": {
                                "swarmcns.ai/bootstrap-epoch": str(new_epoch),
                                "swarmcns.ai/managed-out-of-band": "true",
                            },
                            "labels": _base_labels(comp, DEFAULT_RELEASE_NAME, cns_ver),
                        },
                        "spec": {
                            "refreshInterval": "1h",
                            "secretStoreRef": {
                                "name": "REPLACE_WITH_SECRET_STORE",
                                "kind": "SecretStore",
                            },
                            "target": {
                                "name": comp_secret_name,
                                "creationPolicy": "Owner",
                                "template": {"type": "Opaque"},
                            },
                            "data": es_data,
                        },
                    }
                )

        rendered_yaml = _yaml_safe_dump_all(manifests)
        _atomic_write_0600(target, rendered_yaml, repo_root=base_dir)
        manifest_sha256 = hashlib.sha256(rendered_yaml.encode("utf-8")).hexdigest()
        new_state = {
            "schema_version": 1,
            "bootstrap_epoch": new_epoch,
            "mode": mode,
            "namespace": namespace,
            "secret_name": secret_name,
            "secret_names": secret_names,
            "postgres_mode": postgres_mode,
            "token_label": token_label if mode == "k8s-secret" else None,
            "token_fingerprint": token_fingerprint,
            "llm_key_names": list(resolved_llm_key_names),
            "manifest_sha256": manifest_sha256,
            "updated_at": now_iso,
        }
        _atomic_write_0600(state_path, json.dumps(new_state, indent=2) + "\n", repo_root=base_dir)
        file_mode = stat.S_IMODE(target.lstat().st_mode) if os.name != "nt" else 0o600
        result_payload: dict[str, Any] = {
            "ok": True,
            "created": not is_rotation,
            "rotated": is_rotation,
            "mode": mode,
            "namespace": namespace,
            "secret_name": secret_name,
            "secret_names": secret_names,
            "output_path": str(target),
            "bootstrap_epoch": new_epoch,
            "file_mode": oct(file_mode),
            "token_label": token_label if mode == "k8s-secret" else None,
            "token_fingerprint": token_fingerprint,
            "bearer_token": raw_token,
            "llm_key_names": list(resolved_llm_key_names),
        }
        if mode == "k8s-secret" and token_profile == "cloud_worker":
            result_payload["ttl_seconds"] = eff_token_ttl
            result_payload["expires_at"] = token_expires_at
            result_payload["repo_root_sha256"] = eff_repo_root_sha256
            result_payload["in_cluster_repo_root"] = eff_in_cluster_repo_root
            result_payload["bind_epic"] = None
            result_payload["bind_card"] = None
        return result_payload


def _build_deploy_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cns deploy",
        description="Offline single-namespace Kubernetes deployment engine for SwarmCNS.",
    )
    sub = parser.add_subparsers(dest="deploy_cmd", required=True)

    p_k8s = sub.add_parser("k8s", help="Render Helm values.yaml or standalone K8s manifests.")
    p_k8s.add_argument("--namespace", default=DEFAULT_K8S_NAMESPACE)
    p_k8s.add_argument("--postgres-mode", choices=VALID_POSTGRES_MODES, default="bundled")
    p_k8s.add_argument("--postgres-sslmode", default=None)
    p_k8s.add_argument("--external-postgres-url", default=None)
    p_k8s.add_argument("--image-registry", default=None)
    p_k8s.add_argument("--image-tag", default=None)
    p_k8s.add_argument("--mcp-image-tag", default=None)
    p_k8s.add_argument("--steward-image-tag", default=None)
    p_k8s.add_argument("--custodian-image-tag", default=None)
    p_k8s.add_argument("--storage-class", default=None)
    p_k8s.add_argument("--secrets-mode", choices=VALID_SECRET_MODES, default="k8s-secret")
    p_k8s.add_argument("--secret-name", default=DEFAULT_SECRET_NAME)
    p_k8s.add_argument("--create-namespace", action="store_true")
    p_k8s.add_argument("--replicas", type=int, default=1)
    p_k8s.add_argument("--release-name", default=DEFAULT_RELEASE_NAME)
    p_k8s.add_argument(
        "--allow-llm-https-egress",
        action="store_true",
        help="Opt in to TCP 443 egress ONLY for cns-mcp and campaigns-steward pods.",
    )
    p_k8s.add_argument("--format", choices=("manifests", "values"), default="manifests")
    p_k8s.add_argument("--output", "-o", default=None)
    p_k8s.add_argument("--audit", action="store_true")
    p_k8s.add_argument("--json", action="store_true")

    p_sec = sub.add_parser("init-secrets", help="Bootstrap out-of-band K8s secrets safely.")
    p_sec.add_argument("--repo-root", "--repo", dest="repo_root", default=None)
    p_sec.add_argument("--namespace", default=DEFAULT_K8S_NAMESPACE)
    p_sec.add_argument("--mode", choices=VALID_SECRET_MODES, default="k8s-secret")
    p_sec.add_argument("--output", "-o", default=None)
    p_sec.add_argument("--postgres-mode", choices=VALID_POSTGRES_MODES, default="bundled")
    p_sec.add_argument("--external-postgres-url", default=None)
    p_sec.add_argument("--secret-name", default=DEFAULT_SECRET_NAME)
    p_sec.add_argument("--token-label", default="k8s-default")
    p_sec.add_argument("--token-profile", choices=VALID_TOKEN_PROFILES, default="readonly")
    p_sec.add_argument("--allowed-scopes", default=None, help="Comma-separated ScopeId list")
    p_sec.add_argument("--token-ttl", type=int, default=None, help="Token TTL in seconds (60..86400 for cloud_worker; default 14400)")
    p_sec.add_argument("--in-cluster-repo-root", default=None, help=f"In-cluster repo root mount path for cloud_worker binding (default {DEFAULT_REPO_ROOT_MOUNT})")
    p_sec.add_argument(
        "--llm-env-file",
        default=None,
        help="Explicit dotenv file with operator-selected LLM API keys (never reads os.environ).",
    )
    p_sec.add_argument(
        "--llm-key-file",
        default=None,
        help="Explicit file containing a single raw LLM API key (never reads os.environ).",
    )
    p_sec.add_argument(
        "--llm-key-name",
        action="append",
        default=None,
        help="Repeatable or comma-separated LLM key name matching ^[A-Z][A-Z0-9_]{1,63}$.",
    )
    p_sec.add_argument("--rotate", action="store_true")
    p_sec.add_argument("--json", action="store_true")

    p_val = sub.add_parser("validate", help="Audit rendered K8s YAML against security invariants.")
    p_val.add_argument("--file", "-f", required=True, help="YAML file path, or '-' for stdin")
    p_val.add_argument("--namespace", default=DEFAULT_K8S_NAMESPACE)
    p_val.add_argument("--postgres-mode", choices=VALID_POSTGRES_MODES, default="bundled")
    p_val.add_argument(
        "--allow-llm-https-egress",
        action="store_true",
        help="Permit scoped TCP 443 egress strictly for cns-mcp and campaigns-steward pods.",
    )
    p_val.add_argument("--json", action="store_true")

    p_tgt = sub.add_parser("targets", help="List discovered pluggable DeployTarget adapters.")
    p_tgt.add_argument(
        "--no-entry-points",
        action="store_true",
        help="List only built-in and runtime-registered targets without scanning entry points.",
    )
    p_tgt.add_argument("--json", action="store_true")

    p_run = sub.add_parser(
        "run",
        help="Dispatch validate, provision, status, or teardown on a DeployTarget fail-closed.",
    )
    p_run.add_argument("--target", required=True, help="Target name (e.g. k8s)")
    p_run.add_argument(
        "--op",
        choices=("validate", "provision", "status", "teardown"),
        default="validate",
        help="Lifecycle operation to dispatch (default: validate)",
    )
    p_run.add_argument(
        "--spec",
        default=None,
        help="Optional JSON spec file path, or '-' for stdin.",
    )
    p_run.add_argument("--namespace", default=None)
    p_run.add_argument("--postgres-mode", choices=VALID_POSTGRES_MODES, default=None)
    p_run.add_argument("--postgres-sslmode", default=None)
    p_run.add_argument("--external-postgres-url", default=None)
    p_run.add_argument("--image-registry", default=None)
    p_run.add_argument("--image-tag", default=None)
    p_run.add_argument("--mcp-image-tag", default=None)
    p_run.add_argument("--steward-image-tag", default=None)
    p_run.add_argument("--custodian-image-tag", default=None)
    p_run.add_argument("--storage-class", default=None)
    p_run.add_argument("--secrets-mode", choices=VALID_SECRET_MODES, default=None)
    p_run.add_argument("--secret-name", default=None)
    p_run.add_argument("--create-namespace", action="store_true")
    p_run.add_argument("--replicas", type=int, default=None)
    p_run.add_argument("--release-name", default=None)
    p_run.add_argument("--format", choices=("manifests", "values"), default=None)
    p_run.add_argument("--output", "-o", default=None)
    p_run.add_argument("--file", "-f", default=None, help="Optional input manifest file path for validate.")
    p_run.add_argument("--audit", action="store_true")
    p_run.add_argument(
        "--allow-llm-https-egress",
        action="store_true",
        help="Opt in to scoped TCP 443 egress for LLM calls (upgrades k8s egress policy to scoped_https).",
    )
    p_run.add_argument(
        "--posture",
        choices=("public", "private_may_publish", "private_team", "local_only"),
        default=None,
        help="Repository privacy posture checked by the PRIV-06 deploy gate (default: resolved from repo config, fail-closed to private_may_publish).",
    )
    p_run.add_argument("--target-is-public", action="store_true")
    p_run.add_argument("--contains-private-data", action="store_true")
    p_run.add_argument("--allow-scoped-https", action="store_true")
    p_run.add_argument("--allow-unrestricted-egress", action="store_true")
    p_run.add_argument("--no-entry-points", action="store_true")
    p_run.add_argument("--json", action="store_true")

    return parser


def _resolve_deploy_posture(explicit_posture: str | None) -> str:
    """Resolve repository privacy posture fail-closed to ``private_may_publish``."""
    if explicit_posture:
        return explicit_posture
    try:
        try:
            import cns_privacy  # noqa: PLC0415
        except ImportError:
            from . import cns_privacy  # type: ignore[no-redef]  # noqa: PLC0415
        repo_root = _find_git_root(Path.cwd()) or Path.cwd()
        resolved = cns_privacy.resolve_repo_posture(repo_root)
        posture = str(resolved.get("posture") or "").strip()
        if posture in ("public", "private_may_publish", "private_team", "local_only"):
            return posture
    except (ImportError, OSError, ValueError, KeyError, TypeError):
        return "private_may_publish"
    return "private_may_publish"


def _load_deploy_spi() -> Any:
    """Lazily import ``cns_deploy_spi`` to keep base ``cns deploy k8s`` startup minimal."""
    try:
        import cns_deploy_spi  # noqa: PLC0415

        return cns_deploy_spi
    except ImportError:
        from . import cns_deploy_spi  # type: ignore[no-redef]  # noqa: PLC0415

        return cns_deploy_spi


def main_deploy(args: Sequence[str] | argparse.Namespace | None = None) -> int:
    """CLI entry helper for ``cns deploy k8s | init-secrets | validate | targets | run``."""
    parser = _build_deploy_parser()
    if isinstance(args, argparse.Namespace):
        ns = args
    else:
        argv = list(sys.argv[1:] if args is None else args)
        ns = parser.parse_args(argv)

    cmd = getattr(ns, "deploy_cmd", "")
    try:
        if cmd == "k8s":
            if ns.format == "values":
                rendered = str(
                    render_k8s_values(
                        namespace=ns.namespace,
                        postgres_mode=ns.postgres_mode,
                        postgres_sslmode=ns.postgres_sslmode,
                        external_postgres_url=ns.external_postgres_url,
                        image_registry=ns.image_registry,
                        image_tag=ns.image_tag,
                        mcp_image_tag=ns.mcp_image_tag,
                        steward_image_tag=ns.steward_image_tag,
                        custodian_image_tag=ns.custodian_image_tag,
                        storage_class=ns.storage_class,
                        secrets_mode=ns.secrets_mode,
                        secret_name=ns.secret_name,
                        create_namespace=ns.create_namespace,
                        replicas=ns.replicas,
                        release_name=ns.release_name,
                        allow_llm_https_egress=ns.allow_llm_https_egress,
                    )
                )
                audit_result: dict[str, Any] | None = None
            else:
                rendered = render_k8s_manifests(
                    namespace=ns.namespace,
                    postgres_mode=ns.postgres_mode,
                    postgres_sslmode=ns.postgres_sslmode,
                    external_postgres_url=ns.external_postgres_url,
                    image_registry=ns.image_registry,
                    image_tag=ns.image_tag,
                    mcp_image_tag=ns.mcp_image_tag,
                    steward_image_tag=ns.steward_image_tag,
                    custodian_image_tag=ns.custodian_image_tag,
                    storage_class=ns.storage_class,
                    secrets_mode=ns.secrets_mode,
                    secret_name=ns.secret_name,
                    create_namespace=ns.create_namespace,
                    replicas=ns.replicas,
                    release_name=ns.release_name,
                    allow_llm_https_egress=ns.allow_llm_https_egress,
                )
                audit_result = (
                    audit_k8s_manifests(
                        rendered,
                        expected_namespace=ns.namespace,
                        postgres_mode=ns.postgres_mode,
                        allow_llm_https_egress=ns.allow_llm_https_egress,
                    )
                    if ns.audit
                    else None
                )
                if audit_result is not None and not audit_result["ok"]:
                    if ns.json:
                        sys.stdout.write(json.dumps(audit_result, indent=2) + "\n")
                    else:
                        sys.stderr.write(f"DENIED: {audit_result['decision']}\n")
                        for finding in audit_result["findings"]:
                            sys.stderr.write(
                                f"  - [{finding['check']}] {finding['resource']}: {finding['message']}\n"
                            )
                    return 2

            if ns.output:
                out_path = Path(ns.output).expanduser()
                _write_via_spi(out_path, rendered, repo_root=_find_git_root(out_path))
                if ns.json:
                    payload: dict[str, Any] = {
                        "ok": True,
                        "format": ns.format,
                        "namespace": ns.namespace,
                        "output_path": str(out_path),
                    }
                    if audit_result is not None:
                        payload["audit"] = audit_result
                    sys.stdout.write(json.dumps(payload, indent=2) + "\n")
                else:
                    sys.stdout.write(f"Wrote {ns.format} to {out_path}\n")
            elif ns.json:
                payload = {
                    "ok": True,
                    "format": ns.format,
                    "namespace": ns.namespace,
                    "content": rendered,
                }
                if audit_result is not None:
                    payload["audit"] = audit_result
                sys.stdout.write(json.dumps(payload, indent=2) + "\n")
            else:
                sys.stdout.write(rendered)
            return 0

        if cmd == "init-secrets":
            scopes = (
                [s.strip() for s in ns.allowed_scopes.split(",") if s.strip()]
                if ns.allowed_scopes
                else None
            )
            result = init_k8s_secrets(
                repo_root=ns.repo_root,
                namespace=ns.namespace,
                mode=ns.mode,
                output_path=ns.output,
                postgres_mode=ns.postgres_mode,
                external_postgres_url=ns.external_postgres_url,
                secret_name=ns.secret_name,
                token_label=ns.token_label,
                token_profile=ns.token_profile,
                allowed_scopes=scopes,
                token_ttl=ns.token_ttl,
                in_cluster_repo_root=ns.in_cluster_repo_root,
                llm_env_file=ns.llm_env_file,
                llm_key_file=ns.llm_key_file,
                llm_key_names=ns.llm_key_name,
                rotate=ns.rotate,
            )
            if ns.json:
                sys.stdout.write(json.dumps(result, indent=2) + "\n")
            else:
                action = "Rotated" if result["rotated"] else ("Created" if result["created"] else "Kept existing")
                sys.stdout.write(
                    f"{action} {result['mode']} manifest at {result['output_path']} "
                    f"(namespace={result['namespace']}, epoch={result['bootstrap_epoch']}, mode={result['file_mode']})\n"
                )
                if result.get("token_fingerprint"):
                    sys.stdout.write(f"MCP token fingerprint: {result['token_fingerprint']}\n")
                if result.get("llm_key_names"):
                    sys.stdout.write(
                        f"LLM key names included: {', '.join(result['llm_key_names'])}\n"
                    )
                if result.get("bearer_token"):
                    sys.stdout.write(
                        f"MCP bearer token (shown once — save now): {result['bearer_token']}\n"
                        "Only the SHA-256 digest is stored on disk; re-run with --rotate to replace it.\n"
                    )
            return 0

        if cmd == "validate":
            yaml_text = sys.stdin.read() if ns.file == "-" else _read_via_spi(Path(ns.file))
            result = audit_k8s_manifests(
                yaml_text,
                expected_namespace=ns.namespace,
                postgres_mode=ns.postgres_mode,
                allow_llm_https_egress=ns.allow_llm_https_egress,
            )
            if ns.json:
                sys.stdout.write(json.dumps(result, indent=2) + "\n")
            else:
                status = "ALLOW" if result["ok"] else "DENY"
                sys.stdout.write(f"{status}: {result['decision']} ({result['document_count']} documents)\n")
                for finding in result["findings"]:
                    sys.stdout.write(
                        f"  - [{finding['check']}] {finding['resource']}: {finding['message']}\n"
                    )
            return 0 if result["ok"] else 1

        if cmd == "targets":
            spi = _load_deploy_spi()
            targets_map, sources_map, diagnostics = spi.discover_deploy_targets_with_diagnostics(
                include_entry_points=not ns.no_entry_points,
            )
            items = []
            for tname in sorted(targets_map):
                desc = spi.validate_deploy_target(targets_map[tname])
                items.append(
                    spi.DeployTargetDescriptor(
                        name=desc.name,
                        source=sources_map.get(tname, "unknown"),
                        capabilities=desc.capabilities,
                        egress_policy=desc.egress_policy,
                        secret_isolation=desc.secret_isolation,
                        operations=desc.operations,
                    ).to_dict()
                )
            payload = {
                "ok": True,
                "spi_version": spi.DEPLOY_TARGET_SPI_VERSION,
                "entry_point_group": spi.DEPLOY_TARGET_ENTRY_POINT_GROUP,
                "targets": items,
                "diagnostics": diagnostics,
            }
            if ns.json:
                sys.stdout.write(json.dumps(payload, indent=2) + "\n")
            else:
                for item in items:
                    caps = ", ".join(item["capabilities"])
                    sys.stdout.write(
                        f"{item['name']} ({item['source']}) "
                        f"egress={item['egress_policy']} "
                        f"secrets={item['secret_isolation']} "
                        f"caps=[{caps}]\n"
                    )
                for diag in diagnostics:
                    sys.stderr.write(
                        f"warning: entry point {diag['entry_point']}: {diag['error']}\n"
                    )
            return 0

        if cmd == "run":
            spi = _load_deploy_spi()
            spec: dict[str, Any] = {}
            if ns.spec:
                raw_spec = sys.stdin.read() if ns.spec == "-" else _read_via_spi(Path(ns.spec))
                parsed_spec = json.loads(raw_spec)
                if not isinstance(parsed_spec, dict):
                    raise ValueError("--spec JSON must be an object")
                spec.update(parsed_spec)

            for flag_name, spec_key in (
                ("namespace", "namespace"),
                ("postgres_mode", "postgres_mode"),
                ("postgres_sslmode", "postgres_sslmode"),
                ("external_postgres_url", "external_postgres_url"),
                ("image_registry", "image_registry"),
                ("image_tag", "image_tag"),
                ("mcp_image_tag", "mcp_image_tag"),
                ("steward_image_tag", "steward_image_tag"),
                ("custodian_image_tag", "custodian_image_tag"),
                ("storage_class", "storage_class"),
                ("secrets_mode", "secrets_mode"),
                ("secret_name", "secret_name"),
                ("replicas", "replicas"),
                ("release_name", "release_name"),
                ("format", "format"),
                ("output", "output_path"),
                ("file", "file"),
            ):
                val = getattr(ns, flag_name, None)
                if val is not None:
                    spec[spec_key] = val
            if ns.create_namespace:
                spec["create_namespace"] = True
            if ns.audit:
                spec["audit"] = True
            if ns.allow_llm_https_egress:
                spec["allow_llm_https_egress"] = True

            resolved_posture = _resolve_deploy_posture(ns.posture)
            result = spi.dispatch_deploy_target(
                ns.target,
                ns.op,
                spec,
                posture=resolved_posture,
                target_is_public=ns.target_is_public,
                contains_private_data=ns.contains_private_data,
                allow_scoped_https=ns.allow_scoped_https or (ns.target == "k8s" and ns.allow_llm_https_egress),
                allow_unrestricted_egress=ns.allow_unrestricted_egress,
                include_entry_points=not ns.no_entry_points,
            )
            if ns.json:
                sys.stdout.write(json.dumps(result, indent=2) + "\n")
            else:
                if result["decision"] != "allow_deploy_target":
                    sys.stderr.write(
                        f"DENIED: {result['decision']} "
                        f"(target={result['target']}, op={result['operation']})\n"
                    )
                elif result["ok"]:
                    sys.stdout.write(
                        f"OK: target={result['target']} op={result['operation']} "
                        f"decision={result['decision']}\n"
                    )
                else:
                    err = result.get("error") or (result.get("result") or {}).get("error") or "operation failed"
                    sys.stderr.write(
                        f"FAILED: target={result['target']} op={result['operation']}: {err}\n"
                    )
            if result["decision"] != "allow_deploy_target":
                return 2
            return 0 if result["ok"] else 1

        sys.stderr.write(f"Unknown deploy subcommand: {cmd}\n")
        return 2
    except (ValueError, PermissionError, OSError, TimeoutError) as exc:
        if getattr(ns, "json", False):
            sys.stdout.write(json.dumps({"ok": False, "error": str(exc)}, indent=2) + "\n")
        else:
            sys.stderr.write(f"Error: {exc}\n")
        return 1


__all__ = [
    "ALLOWED_EXTERNAL_POSTGRES_SSLMODES",
    "DEFAULT_CONFIGMAP_NAME",
    "DEFAULT_CUSTODIAN_PORT",
    "DEFAULT_IMAGE_REGISTRY",
    "DEFAULT_IMAGE_REPO",
    "DEFAULT_K8S_NAMESPACE",
    "DEFAULT_MCP_INTERNAL_PORT",
    "DEFAULT_MCP_PROXY_PORT",
    "DEFAULT_NETPOL_NAME",
    "DEFAULT_POSTGRES_PORT",
    "DEFAULT_POSTGRES_RUN_AS_UID",
    "DEFAULT_RELEASE_NAME",
    "DEFAULT_REPO_ROOT_MOUNT",
    "DEFAULT_ROLE_BINDING_NAME",
    "DEFAULT_ROLE_NAME",
    "DEFAULT_RUN_AS_UID",
    "DEFAULT_SECRET_NAME",
    "DEFAULT_SERVICE_ACCOUNT_NAME",
    "DEFAULT_STEWARD_PORT",
    "K8S_DEPLOY_GATE_DECISIONS",
    "RESERVED_K8S_NAMESPACES",
    "VALID_POSTGRES_MODES",
    "VALID_SECRET_MODES",
    "VALID_TOKEN_PROFILES",
    "audit_k8s_manifests",
    "evaluate_k8s_deploy_gate",
    "init_k8s_secrets",
    "main_deploy",
    "redact_url_credentials",
    "render_k8s_manifests",
    "render_k8s_values",
    "validate_external_postgres_url",
    "validate_k8s_namespace",
]
