#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fork-safe Stage 2 OIDC reporter and CAS auto-merge gate for SwarmCNS Hub.

Pure Python 3.9+ standard library only (zero external dependencies).
Designed to run in a trusted ``workflow_run`` job on the repository default branch
after a zero-secret ``pull_request`` Stage 1 job uploads size-capped artifacts.
"""

from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import hmac
import io
import ipaddress
import json
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

DEFAULT_HUB_URL = "https://hub.swarmcns.ai"
HUB_STAGING_KEY_ENV_VAR = "CNS_HUB_STAGING_KEY"
HUB_STAGING_KEY_HEADER = "X-Hub-Staging-Key"
MAX_ZIP_BYTES = 10 * 1024 * 1024
MAX_ENTRY_BYTES = 2 * 1024 * 1024
MAX_TOTAL_UNCOMPRESSED_BYTES = 10 * 1024 * 1024
MAX_ZIP_ENTRIES = 64
MAX_RAW_ENVELOPE_BYTES = 768 * 1024
MAX_GZIP_ENVELOPE_BYTES = 256 * 1024
MAX_API_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_SLOT_FILES = 15
MAX_SLOT_TOTAL_BYTES = 256 * 1024
MAX_PAGINATION_PAGES = 10
USER_AGENT = "cns-hub-report/1"

PROOF_ARTIFACT_CANDIDATES: tuple[str, ...] = ("cns-proof-packet", "eos-proof-packet")
PROOF_JSON_PREFERRED = "cns-proof-packet.json"
PROOF_JSON_LEGACY = "eos-proof-packet.json"
EVAL_JSON_NAME = "cns-hub-eval.json"
ATTESTATION_FILENAME = "cns-hub-attestation.json"
ENVELOPE_GZIP_FILENAME = "cns-hub-attestation.json.gz"
LENS_FILENAME = "cns-hub-lens.json"
LENS_GZIP_FILENAME = "cns-hub-lens.json.gz"
LENS_SCHEMA_VERSION = "cns.hub.lens.v1"
MAX_LENS_RAW_BYTES = 512 * 1024
MAX_LENS_GZIP_BYTES = 256 * 1024
VALID_LENS_KINDS: frozenset[str] = frozenset(
    {
        "lean-proof",
        "experiments-search",
        "reasoning-dialectic",
        "frontier",
        "custom-declarative",
    }
)
VALID_LENS_FRONTIER_MODES: frozenset[str] = frozenset({"problem_solving", "delivery"})
VALID_LENS_HEADLINE_METRICS: frozenset[str] = frozenset(
    {
        "lemmas_proved",
        "best_metric",
        "resolved_questions",
        "solved_count",
        "cards_done",
        "acceptance_rate",
    }
)
VALID_LENS_BLOCK_TYPES: frozenset[str] = frozenset(
    {
        "kpi_strip",
        "frontier_sparkline",
        "depth_histogram",
        "solution_tree",
        "trajectory_plot",
        "epistemic_feed",
        "gap_ledger",
        "key_value_table",
    }
)
VALID_LENS_EPISTEMIC_MARKS: frozenset[str] = frozenset({"kernel", "roundtrip", "agreement", "claim"})
VALID_LENS_NODE_STATES: frozenset[str] = frozenset(
    {"solved", "testing", "ready", "stuck", "backtracked", "blocked"}
)
VALID_LENS_TRAJECTORY_STATUSES: frozenset[str] = frozenset(
    {"keep", "beam_keep", "discard", "backtracked", "solved", "testing", "ready", "stuck", "blocked"}
)
VALID_LENS_FEED_ACTS: frozenset[str] = frozenset(
    {"question", "finding", "lemma", "refutation", "synthesis", "stuck", "plan", "answer", "decision", "claim"}
)
VALID_LENS_FEED_STANCES: frozenset[str] = frozenset({"supports", "disputes"})
_LENS_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_FORBIDDEN_LENS_KEYS: frozenset[str] = frozenset(
    {
        "html",
        "iframe",
        "script",
        "js",
        "code",
        "srcdoc",
        "sandboxed_iframe",
        "scope_id",
        "visible_scopes",
        "viewer_clearance_hash",
        "control_arms",
    }
)
_FORBIDDEN_LENS_MARKUP_RE = re.compile(
    r"(<\s*/?\s*(?:script|style|iframe|object|embed|svg|img|link|meta|base|form)\b|\b(?:javascript|vbscript|data)\s*:|\bon[a-z]{2,24}\s*=)",
    re.IGNORECASE,
)
_LENS_BIDI_CTRL_RE = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]"
)
BATCH_ATTESTATION_FILENAME = "cns-hub-batch-attestation.json"
BATCH_ENVELOPE_GZIP_FILENAME = "cns-hub-batch-attestation.json.gz"
BATCH_HEAT_SCHEMA_VERSION = 1
BATCH_HEAT_KIND = "batch_heat_attestation"
MIN_HEAT_BATCH_SIZE = 1
MAX_HEAT_BATCH_SIZE = 64
BATCH_LEAF_DOMAIN_PREFIX = b"\x00"
BATCH_NODE_DOMAIN_PREFIX = b"\x01"
VALID_EVAL_MODES: frozenset[str] = frozenset({"fast_gate", "full_bracket"})

DEFAULT_PROTECTED_PREFIXES: tuple[str, ...] = (
    ".github/",
    "cns/",
    "eos/",
    "evaluator/",
    "holdout/",
    "par_bots/",
)

AUTO_MERGE_MODES: frozenset[str] = frozenset(
    {
        "none",
        "pr_eval_only",
        "author_slot_dir",
        "lean_oracle",
        "skeptic_verified",
    }
)

VALID_WEIGHT_CLASSES: frozenset[str] = frozenset(
    {
        "open",
        "efficiency",
        "local_open_weight",
        "bot_bracket",
    }
)

VALID_VERIFICATION_ORACLES: frozenset[str] = frozenset(
    {
        "lean4_kernel",
        "deterministic_sandbox",
        "empirical_repro",
        "oss_catalyst",
    }
)

VALID_TELEMETRY_TRUST: frozenset[str] = frozenset(
    {
        "runner_metered",
        "no_net_sandbox_attested",
        "self_reported_local",
        "none",
    }
)

VALID_LEAN_AUDIT_FLAGS: tuple[str, ...] = (
    "verify_harness_defeq_ok",
    "lean4checker_ok",
    "metaprog_clean",
    "non_vacuity_linked",
    "standard_axioms_only",
)

_HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_BATCH_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_BATCH_SWARM_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(?:/[A-Za-z0-9][A-Za-z0-9._-]*)?$")
_BATCH_ENTRY_KEYS: tuple[str, ...] = (
    "pr_number",
    "commit_sha",
    "author_github_id",
    "submission_id",
    "eval_sha256",
    "metric_value",
    "passed",
    "weight_class",
    "eval_mode",
    "replay_sha256",
)
_BATCH_REQUIRED_ENVELOPE_KEYS: frozenset[str] = frozenset(
    {
        "schema_version",
        "kind",
        "swarm_slug",
        "heat_id",
        "epoch_pack_id",
        "merkle_root",
        "manifest_sha256",
        "entry_count",
        "entries",
        "proofs",
    }
)
_BATCH_PROOF_KEYS: frozenset[str] = frozenset(
    {"index", "pr_number", "commit_sha", "submission_id", "leaf_hash", "proof"}
)
_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_BIDI_TAG_RE = re.compile(r"[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069\U000e0000-\U000e007f]")
_CTRL_INLINE_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_CTRL_MULTILINE_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
_SLOT_SEGMENT_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_SLOT_PREFIX_RE = re.compile(r"^[a-z0-9][a-z0-9/_-]{0,63}$")
_SUBMISSION_COMMENT_RE = re.compile(
    r"<!--\s*cns-hub-submission:v1\s*(\{.*?\})\s*-->",
    re.DOTALL,
)
_NEXT_LINK_RE = re.compile(
    r'\s*<([^>]+)>\s*;\s*rel=["\']?next["\']?',
    re.IGNORECASE,
)
_LEGACY_TOKEN_RE = re.compile(
    r"(?<![a-z0-9])(?:eos[-_](?:proof|pr|local|board|site|epic)|epicos\.dev|agpl-3\.0)(?![a-z0-9])",
    re.IGNORECASE,
)

_AGE_BECH32_UPPER = "QPZRY9X8GF2TVDW0S3JN54KHCE6MUA7L"
_BEARER_PROSE_PHRASE_RE = re.compile(r"^[a-z]{1,18}(?:[./-][a-z]{1,18})+\.?$")
_BEARER_PREFIX_RE = re.compile(r"^bearer\s+(.+)$", re.IGNORECASE)

_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("openrouter_api_key", re.compile(r"\bsk-or-v1-[A-Za-z0-9]{20,}\b")),
    ("api_key", re.compile(r"\bsk-(?:proj-|ant-(?:api\d+-)?|live-|test-)?[A-Za-z0-9_-]{20,}\b")),
    ("groq_api_key", re.compile(r"\bgsk_[A-Za-z0-9]{20,}\b")),
    ("xai_api_key", re.compile(r"\bxai-[A-Za-z0-9_-]{20,}\b")),
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b")),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("stripe_key", re.compile(r"\b(?:[rs]k_live_[A-Za-z0-9]{16,}|whsec_[A-Za-z0-9]{16,})\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("sentry_token", re.compile(r"\bsntry[su]_[A-Za-z0-9_=+-]{16,}\b")),
    ("linear_key", re.compile(r"\blin_api_[A-Za-z0-9]{20,}\b")),
    ("notion_key", re.compile(r"\b(?:ntn_[A-Za-z0-9]{20,}|secret_[A-Za-z0-9]{20,})\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    ("cns_mcp_token", re.compile(r"\bcns_mcp_[A-Za-z0-9_-]{20,}\b")),
    (
        "bearer_token",
        re.compile(
            r"\bBearer\s+(?!(?-i:[a-z]{1,18}(?:[./-][a-z]{1,18})+\.?)(?![A-Za-z0-9._~+/=-]))[A-Za-z0-9._~+/-]{20,}=*",
            re.IGNORECASE,
        ),
    ),
    ("pem_private_key", re.compile(r"-----BEGIN (?:RSA |OPENSSH |EC |DSA |ENCRYPTED )?PRIVATE KEY-----")),
    (
        "db_credential_url",
        re.compile(
            r"\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|amqp)://[^:\s/@<>]+:[^@\s/<>]+@[A-Za-z0-9][^\s\"'<>]*",
            re.IGNORECASE,
        ),
    ),
    ("age_secret_key", re.compile(rf"\bAGE-SECRET-KEY-(?:PQ-)?1[{_AGE_BECH32_UPPER}]{{20,}}")),
    (
        "age_plugin_identity",
        re.compile(
            rf"\bAGE-PLUGIN-[A-Z0-9][A-Z0-9._+]{{0,63}}(?:-[A-Z0-9._+]{{1,64}}){{0,3}}"
            rf"-1[{_AGE_BECH32_UPPER}]{{10,}}"
        ),
    ),
)

_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_PAN_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])(?:"
    r"4\d{3}[ -]?\d{4}[ -]?\d{4}[ -]?\d{1,7}"
    r"|5[1-5]\d{2}[ -]?\d{4}[ -]?\d{4}[ -]?\d{4}"
    r"|2(?:2[2-9]\d|[3-6]\d{2}|7[01]\d|720)[ -]?\d{4}[ -]?\d{4}[ -]?\d{4}"
    r"|3[47]\d{2}[ -]?\d{6}[ -]?\d{5}"
    r"|3(?:0[0-5]|095|[689]\d|5(?:2[89]|[3-8]\d))\d[ -]?\d{4,6}[ -]?\d{4,6}"
    r"|6(?:011|2\d{2}|4[4-9]\d|5\d{2})[ -]?\d{4}[ -]?\d{4}[ -]?\d{4,7}"
    r")(?![A-Za-z0-9_-]|\.\d)"
)
_LOCAL_HOME_PATH_RE = re.compile(
    r"(?:/Users/[A-Za-z0-9._-]+/|/home/(?!linuxbrew/)[A-Za-z0-9._-]+/|[A-Za-z]:\\Users\\[A-Za-z0-9._-]+\\)"
)
_PRIV06_RE = re.compile(
    r"(?:\.(?:cns|eos)-local(?:/|\b)|internal/private(?:/|\b)|\blocal_private\b|\.private-provenance(?:/|\b))",
    re.IGNORECASE,
)


class ReporterError(RuntimeError):
    """Fail-closed error raised by the SwarmCNS Hub CI reporter."""

    def __init__(self, message: str, *, code: str = "reporter_error") -> None:
        super().__init__(message)
        self.code = code


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse HTTP redirects so OIDC/GitHub tokens never leak across origins."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        raise ReporterError(f"Refusing unexpected HTTP redirect (status {code}).", code="http_redirect_blocked")


class _ArtifactRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Follow GitHub artifact download redirects without leaking Bearer tokens."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        parsed = urllib.parse.urlparse(newurl)
        if parsed.scheme != "https":
            raise ReporterError("Refusing non-HTTPS artifact redirect.", code="insecure_redirect")
        new_req = urllib.request.Request(newurl, method="GET")
        new_req.add_header("User-Agent", USER_AGENT)
        return new_req


def _truthy(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    return str(val or "").strip().lower() in ("1", "true", "yes", "on")


def _positive_int(val: Any, *, field: str) -> int:
    if isinstance(val, bool) or not isinstance(val, int) or val <= 0:
        raise ReporterError(f"Expected positive integer for {field}.", code="invalid_field")
    return val


def _is_loopback_host(hostname: str) -> bool:
    low = hostname.strip().lower().rstrip(".")
    if low == "localhost":
        return True
    try:
        return ipaddress.ip_address(low).is_loopback
    except ValueError:
        return False


def normalize_hub_url(raw: str | None, *, allow_local: bool = False) -> tuple[str, str]:
    """Validate and normalize a Hub URL into ``(base_url, oidc_origin)``."""
    candidate = str(raw or "").strip() or DEFAULT_HUB_URL
    parsed = urllib.parse.urlparse(candidate)
    if parsed.username or parsed.password:
        raise ReporterError("Hub URL must not contain embedded credentials.", code="invalid_hub_url")
    if parsed.query or parsed.fragment:
        raise ReporterError("Hub URL must not contain query parameters or fragments.", code="invalid_hub_url")
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise ReporterError("Hub URL is missing a hostname.", code="invalid_hub_url")
    scheme = (parsed.scheme or "").lower()
    if scheme == "https":
        pass
    elif scheme == "http" and allow_local and _is_loopback_host(host):
        pass
    else:
        raise ReporterError(
            "Hub URL must use https:// (loopback http:// requires --allow-local-hub).",
            code="insecure_hub_url",
        )
    if not allow_local and _is_loopback_host(host):
        raise ReporterError(
            "Loopback Hub URL refused without explicit --allow-local-hub.",
            code="loopback_refused",
        )
    try:
        port = parsed.port
    except ValueError as exc:
        raise ReporterError("Hub URL has an invalid port.", code="invalid_hub_url") from exc
    default_port = 443 if scheme == "https" else 80
    netloc_host = f"[{host}]" if ":" in host else host
    netloc = f"{netloc_host}:{port}" if port and port != default_port else netloc_host
    origin = f"{scheme}://{netloc}"
    path = parsed.path.rstrip("/")
    # Accept either https://hub.swarmcns.ai or https://hub.swarmcns.ai/api/v1 without doubling /api/v1
    if path.endswith("/api/v1"):
        path = path[: -len("/api/v1")]
    base_url = f"{origin}{path}"
    return (base_url, origin)


def resolve_hub_url(cli_url: str = "", *, env: Mapping[str, str] | None = None, allow_local: bool = False) -> tuple[str, str]:
    """Resolve Hub URL from CLI arg -> CNS_HUB_URL env -> DEFAULT_HUB_URL."""
    environ = env if env is not None else os.environ
    raw = str(cli_url or "").strip() or str(environ.get("CNS_HUB_URL") or "").strip() or DEFAULT_HUB_URL
    return normalize_hub_url(raw, allow_local=allow_local)


def resolve_oidc_audience(cli_aud: str = "", *, hub_origin: str = "", env: Mapping[str, str] | None = None) -> str:
    """Resolve OIDC audience from CLI arg -> CNS_HUB_OIDC_AUDIENCE env -> hub_origin."""
    environ = env if env is not None else os.environ
    aud = str(cli_aud or "").strip() or str(environ.get("CNS_HUB_OIDC_AUDIENCE") or "").strip() or hub_origin
    if not aud:
        raise ReporterError("Missing OIDC audience.", code="invalid_oidc_audience")
    if any(ch.isspace() for ch in aud) or _CTRL_INLINE_RE.search(aud):
        raise ReporterError("OIDC audience contains invalid whitespace/control characters.", code="invalid_oidc_audience")
    return aud


def strip_bidi_and_control(text: str, *, allow_newlines: bool = False) -> str:
    """Strip ANSI escape codes, invisible BiDi/tag chars, and control characters."""
    cleaned = _ANSI_RE.sub("", str(text or ""))
    cleaned = _BIDI_TAG_RE.sub("", cleaned)
    pat = _CTRL_MULTILINE_RE if allow_newlines else _CTRL_INLINE_RE
    return pat.sub("", cleaned).strip()


def _luhn_valid(digits: str) -> bool:
    if len(digits) < 13 or len(digits) > 19 or not digits.isdigit() or len(set(digits)) == 1:
        return False
    total = 0
    for idx, ch in enumerate(digits[::-1]):
        num = ord(ch) - 48
        if idx % 2 == 1:
            num *= 2
            if num > 9:
                num -= 9
        total += num
    return total % 10 == 0


def _is_plausible_bearer_token(candidate: str) -> bool:
    raw = str(candidate or "").strip()
    m = _BEARER_PREFIX_RE.match(raw)
    token = m.group(1).strip() if m else raw
    if not token:
        return False
    if any(ch.isdigit() or ch.isupper() or ch in ("_", "=", "+", "~") for ch in token):
        return True
    return _BEARER_PROSE_PHRASE_RE.fullmatch(token) is None


def scan_sensitive_text(text: str) -> list[str]:
    """Return redacted category labels for secrets, hard PII, local home paths, or PRIV-06 leaks."""
    if not text:
        return []
    hits: list[str] = []
    for kind, pat in _SECRET_PATTERNS:
        for match in pat.finditer(text):
            if kind == "bearer_token" and not _is_plausible_bearer_token(match.group(0)):
                continue
            hits.append(kind)
            break
    if _SSN_RE.search(text):
        hits.append("ssn")
    for match in _PAN_RE.finditer(text):
        if _luhn_valid(re.sub(r"\D", "", match.group(0))):
            hits.append("payment_pan")
            break
    if _LOCAL_HOME_PATH_RE.search(text):
        hits.append("local_home_path")
    if _PRIV06_RE.search(text):
        hits.append("priv06_private_ref")
    return sorted(set(hits))


def scrub_and_validate_payload(obj: Any, *, _path: str = "root") -> Any:
    """Recursively strip BiDi/ANSI/control chars and fail closed on secrets, PRIV-06, or legacy names."""
    if isinstance(obj, str):
        cleaned = strip_bidi_and_control(obj, allow_newlines=False)
        hits = scan_sensitive_text(cleaned)
        if hits:
            raise ReporterError(
                f"Blocked sensitive content in { _path } ({', '.join(hits)}).",
                code="priv06_or_secret_leak",
            )
        if _LEGACY_TOKEN_RE.search(cleaned):
            raise ReporterError(
                f"Blocked legacy naming token in v1 Hub payload at {_path}.",
                code="legacy_token_in_v1_payload",
            )
        return cleaned
    if isinstance(obj, bool) or obj is None or isinstance(obj, (int, float)):
        return obj
    if isinstance(obj, list):
        return [scrub_and_validate_payload(item, _path=f"{_path}[{idx}]") for idx, item in enumerate(obj)]
    if isinstance(obj, Mapping):
        out: dict[str, Any] = {}
        for raw_k, raw_v in obj.items():
            key = strip_bidi_and_control(str(raw_k), allow_newlines=False)
            if not key:
                raise ReporterError(f"Empty key at {_path}.", code="invalid_payload")
            if _LEGACY_TOKEN_RE.search(key) or key.lower().startswith("eos_") or key.lower() == "eos":
                raise ReporterError(
                    f"Blocked legacy key {key!r} in v1 Hub payload at {_path}.",
                    code="legacy_token_in_v1_payload",
                )
            key_hits = scan_sensitive_text(key)
            if key_hits:
                raise ReporterError(
                    f"Blocked sensitive content in key at {_path} ({', '.join(key_hits)}).",
                    code="priv06_or_secret_leak",
                )
            out[key] = scrub_and_validate_payload(raw_v, _path=f"{_path}.{key}")
        return out
    raise ReporterError(f"Unsupported value type at {_path}: {type(obj).__name__}", code="invalid_payload")


def normalize_repo_rel_path(raw: str) -> str:
    """Validate and normalize a repository-relative POSIX path."""
    path = str(raw or "").strip()
    if not path:
        raise ReporterError("Empty repository-relative path.", code="invalid_path")
    if "\x00" in path or _BIDI_TAG_RE.search(path) or _CTRL_INLINE_RE.search(path):
        raise ReporterError("Path contains forbidden control or BiDi characters.", code="invalid_path")
    if "\\" in path or path.startswith("/") or re.match(r"^[A-Za-z]:", path):
        raise ReporterError("Path must be relative POSIX without backslashes.", code="invalid_path")
    parts = path.split("/")
    for part in parts:
        if part in ("", ".", ".."):
            raise ReporterError(f"Path contains forbidden traversal segment: {path!r}", code="path_traversal")
    return "/".join(parts)


def _normalize_prefix_list(extra_prefixes: Sequence[str] = ()) -> tuple[str, ...]:
    prefixes = list(DEFAULT_PROTECTED_PREFIXES)
    for raw in extra_prefixes:
        p = str(raw or "").strip()
        if not p:
            continue
        p = p.replace("\\", "/").lstrip("/")
        if p.endswith("/**"):
            p = p[:-2]
        if p.endswith("/*"):
            p = p[:-1]
        if p:
            prefixes.append(p.lower())
    return tuple(dict.fromkeys(prefixes))


def is_protected_path(path: str, extra_prefixes: Sequence[str] = ()) -> bool:
    """Return True when ``path`` touches any protected workflow, config, evaluator, or par-bot path."""
    norm = normalize_repo_rel_path(path)
    low = norm.lower()
    for pfx in _normalize_prefix_list(extra_prefixes):
        pfx_low = pfx.lower()
        if pfx_low.endswith("/"):
            if low.startswith(pfx_low) or low == pfx_low.rstrip("/"):
                return True
        elif low == pfx_low or low.startswith(pfx_low + "/"):
            return True
    return False


def _strip_workflow_ref_suffix(raw_path: str) -> str:
    """Strip optional ``@<ref>`` suffix that GitHub appends to ``workflow_run.path``."""
    val = str(raw_path or "").strip()
    if "@" in val:
        val, _, _ = val.partition("@")
    return normalize_repo_rel_path(val)


def extract_artifact_files(
    zip_bytes: bytes,
    *,
    allowed_names: frozenset[str],
    max_zip_bytes: int = MAX_ZIP_BYTES,
    max_entry_bytes: int = MAX_ENTRY_BYTES,
    max_total_bytes: int = MAX_TOTAL_UNCOMPRESSED_BYTES,
    max_entries: int = MAX_ZIP_ENTRIES,
) -> dict[str, bytes]:
    """Safely extract allowlisted basename files from a GitHub Actions artifact ZIP."""
    if len(zip_bytes) > max_zip_bytes:
        raise ReporterError(
            f"Artifact archive exceeds {max_zip_bytes} bytes.",
            code="zip_archive_too_large",
        )
    out: dict[str, bytes] = {}
    total_read = 0
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            infos = zf.infolist()
            if len(infos) > max_entries:
                raise ReporterError(
                    f"Artifact archive exceeds {max_entries} entries.",
                    code="zip_too_many_entries",
                )
            for info in infos:
                fname = info.filename
                if "\x00" in fname or "\\" in fname or fname.startswith("/") or ".." in fname.split("/"):
                    raise ReporterError(f"Unsafe ZIP entry path: {fname!r}", code="zip_unsafe_entry")
                # Reject symlinks stored via Unix external_attr
                unix_mode = (info.external_attr >> 16) & 0xFFFF
                if unix_mode and stat.S_ISLNK(unix_mode):
                    raise ReporterError(f"Symlink entry refused in artifact ZIP: {fname!r}", code="zip_symlink")
                if info.is_dir():
                    continue
                if info.file_size > max_entry_bytes:
                    raise ReporterError(
                        f"Artifact entry {fname!r} declared size exceeds {max_entry_bytes} bytes.",
                        code="zip_entry_too_large",
                    )
                base_name = os.path.basename(fname)
                if base_name not in allowed_names:
                    continue
                if base_name in out:
                    raise ReporterError(f"Duplicate artifact entry: {base_name!r}", code="zip_duplicate_entry")
                with zf.open(info, "r") as fh:
                    data = fh.read(max_entry_bytes + 1)
                if len(data) > max_entry_bytes:
                    raise ReporterError(
                        f"Artifact entry {base_name!r} actual size exceeds {max_entry_bytes} bytes.",
                        code="zip_entry_too_large",
                    )
                total_read += len(data)
                if total_read > max_total_bytes:
                    raise ReporterError(
                        f"Artifact total uncompressed bytes exceed {max_total_bytes}.",
                        code="zip_total_too_large",
                    )
                out[base_name] = data
    except zipfile.BadZipFile as exc:
        raise ReporterError("Invalid artifact ZIP archive.", code="zip_invalid") from exc
    return out


def load_proof_packet_from_artifacts(artifacts_map: Mapping[str, bytes]) -> tuple[dict[str, Any], str]:
    """Dual-read ``cns-proof-packet.json`` (preferred) or legacy ``eos-proof-packet.json``."""
    chosen_name = ""
    if PROOF_JSON_PREFERRED in artifacts_map:
        chosen_name = PROOF_JSON_PREFERRED
    elif PROOF_JSON_LEGACY in artifacts_map:
        chosen_name = PROOF_JSON_LEGACY
    else:
        raise ReporterError(
            "Missing cns-proof-packet.json (or legacy eos-proof-packet.json) in artifacts.",
            code="missing_proof_packet",
        )
    try:
        parsed = json.loads(artifacts_map[chosen_name].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReporterError(f"Invalid JSON in {chosen_name}.", code="invalid_proof_packet") from exc
    if not isinstance(parsed, dict):
        raise ReporterError(f"Expected JSON object in {chosen_name}.", code="invalid_proof_packet")
    if parsed.get("schema_version") != 1:
        raise ReporterError(f"Unsupported schema_version in {chosen_name}.", code="invalid_proof_packet")
    return (parsed, chosen_name)


def project_proof_packet_v1(raw_packet: Mapping[str, Any]) -> dict[str, Any]:
    """Project a proof packet onto a strict v1 SwarmCNS Hub allowlist (zero legacy tokens)."""
    verdict = strip_bidi_and_control(str(raw_packet.get("verdict") or "fail_no_linked_cards"))
    passed = bool(raw_packet.get("passed"))

    cards_raw = raw_packet.get("cards") if isinstance(raw_packet.get("cards"), list) else []
    cards_total = len(cards_raw)
    cards_done = sum(
        1 for c in cards_raw if isinstance(c, Mapping) and str(c.get("status") or "").strip().lower() == "done"
    )

    receipts_raw = raw_packet.get("receipts") if isinstance(raw_packet.get("receipts"), Mapping) else {}
    cm_raw = raw_packet.get("cross_model") if isinstance(raw_packet.get("cross_model"), Mapping) else {}
    signed_raw = raw_packet.get("signed_commits") if isinstance(raw_packet.get("signed_commits"), Mapping) else {}
    br_raw = raw_packet.get("blast_radius") if isinstance(raw_packet.get("blast_radius"), Mapping) else {}

    def _safe_int(val: Any) -> int:
        if isinstance(val, bool) or not isinstance(val, int) or val < 0:
            return 0
        return val

    writer_family = ""
    auditor_family = ""
    pairs = cm_raw.get("pairs") if isinstance(cm_raw.get("pairs"), list) else []
    if pairs and isinstance(pairs[0], Mapping):
        writer_family = strip_bidi_and_control(str(pairs[0].get("writer_family") or pairs[0].get("writer") or ""))[:64]
        auditor_family = strip_bidi_and_control(str(pairs[0].get("auditor_family") or pairs[0].get("auditor") or ""))[:64]

    projected: dict[str, Any] = {
        "verdict": verdict,
        "passed": passed,
        "strict_scope": bool(raw_packet.get("strict_scope")),
        "cards_total": cards_total,
        "cards_done": cards_done,
        "receipts_total": _safe_int(receipts_raw.get("total")),
        "receipts_valid": _safe_int(receipts_raw.get("valid")),
        "receipts_drifted": _safe_int(receipts_raw.get("drifted")),
        "cross_model_required": bool(cm_raw.get("required") or raw_packet.get("require_cross_model")),
        "cross_model_distinct": bool(cm_raw.get("distinct")),
        "signed_commits_required": bool(signed_raw.get("required") or raw_packet.get("require_signed_commits")),
        "signed_commits_verified": bool(signed_raw.get("all_signed") or signed_raw.get("verified")),
        "blast_radius_files": _safe_int(br_raw.get("changed_files") or br_raw.get("total_files")),
        "blast_radius_lines": _safe_int(br_raw.get("changed_lines") or br_raw.get("total_lines")),
        "base_policy_weakening_detected": bool(raw_packet.get("base_policy_weakening_detected")),
        "acceptance_tampered": bool(raw_packet.get("acceptance_tampered")),
        "skeptic_override_present": any(
            isinstance(c, Mapping)
            and isinstance(c.get("cross_model"), Mapping)
            and bool(c["cross_model"].get("skeptic_override"))
            for c in cards_raw
        ),
    }
    if writer_family:
        projected["writer_model_family"] = writer_family
    if auditor_family:
        projected["auditor_model_family"] = auditor_family
    return projected


def project_rig_json(raw_rig: Any) -> dict[str, Any]:
    """Project contributor rig metadata onto a safe, bounded allowlist."""
    if not isinstance(raw_rig, Mapping):
        return {"ide": "", "models": [], "harness_source": ""}
    ide = strip_bidi_and_control(str(raw_rig.get("ide") or ""))[:64]
    harness_source = strip_bidi_and_control(str(raw_rig.get("harness_source") or ""))[:64]
    models_out: list[str] = []
    raw_models = raw_rig.get("models")
    if isinstance(raw_models, list):
        for item in raw_models[:8]:
            m_clean = strip_bidi_and_control(str(item or ""))[:64]
            if m_clean and m_clean not in models_out:
                models_out.append(m_clean)
    return {
        "ide": ide,
        "models": models_out,
        "harness_source": harness_source,
    }


def project_eval_payload_v1(raw_eval: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Project optional ``cns-hub-eval.json`` onto a strict v1 Hub allowlist."""
    if raw_eval is None:
        return None
    if not isinstance(raw_eval, Mapping):
        raise ReporterError("Invalid cns-hub-eval.json structure.", code="invalid_eval_payload")

    oracle = strip_bidi_and_control(str(raw_eval.get("verification_oracle") or "deterministic_sandbox"))
    if oracle not in VALID_VERIFICATION_ORACLES:
        raise ReporterError(f"Unsupported verification_oracle: {oracle!r}", code="invalid_eval_payload")

    metric_dir = strip_bidi_and_control(str(raw_eval.get("metric_direction") or "maximize"))
    if metric_dir not in ("maximize", "minimize", "pass_fail"):
        raise ReporterError(f"Unsupported metric_direction: {metric_dir!r}", code="invalid_eval_payload")

    weight_class = strip_bidi_and_control(str(raw_eval.get("weight_class") or "open"))
    if weight_class not in VALID_WEIGHT_CLASSES:
        weight_class = "open"

    metric_val = raw_eval.get("metric_value")
    if metric_val is not None and (isinstance(metric_val, bool) or not isinstance(metric_val, (int, float))):
        raise ReporterError("eval.metric_value must be a number or null.", code="invalid_eval_payload")

    wall_clock = raw_eval.get("wall_clock_s")
    if wall_clock is not None and (isinstance(wall_clock, bool) or not isinstance(wall_clock, (int, float)) or wall_clock < 0):
        wall_clock = None

    cost_micros = raw_eval.get("verified_cost_usd_micros")
    if cost_micros is not None and (isinstance(cost_micros, bool) or not isinstance(cost_micros, int) or cost_micros < 0):
        cost_micros = None

    prov_days = raw_eval.get("provisional_window_days", 0)
    if isinstance(prov_days, bool) or not isinstance(prov_days, int) or prov_days < 0 or prov_days > 30:
        raise ReporterError("eval.provisional_window_days must be an integer in 0..30.", code="invalid_eval_payload")

    replay_sha = strip_bidi_and_control(str(raw_eval.get("replay_sha256") or "")).lower()
    if replay_sha and not _HEX64_RE.fullmatch(replay_sha):
        raise ReporterError("eval.replay_sha256 must be a 64-char hex digest.", code="invalid_eval_payload")

    out: dict[str, Any] = {
        "kind": strip_bidi_and_control(str(raw_eval.get("kind") or "github_action"))[:48],
        "verification_oracle": oracle,
        "metric_name": strip_bidi_and_control(str(raw_eval.get("metric_name") or ""))[:64],
        "metric_value": metric_val,
        "metric_direction": metric_dir,
        "passed": bool(raw_eval.get("passed")),
        "weight_class": weight_class,
        "provisional_window_days": prov_days,
    }
    if wall_clock is not None:
        out["wall_clock_s"] = round(float(wall_clock), 4)
    if cost_micros is not None:
        out["verified_cost_usd_micros"] = cost_micros
    if replay_sha:
        out["replay_sha256"] = replay_sha

    lean_raw = raw_eval.get("lean_audit")
    if isinstance(lean_raw, Mapping):
        lean_out: dict[str, Any] = {flag: bool(lean_raw.get(flag)) for flag in VALID_LEAN_AUDIT_FLAGS}
        locked_sha = strip_bidi_and_control(str(lean_raw.get("locked_statement_sha256") or "")).lower()
        if locked_sha and _HEX64_RE.fullmatch(locked_sha):
            lean_out["locked_statement_sha256"] = locked_sha
        raw_axioms = lean_raw.get("axioms")
        if isinstance(raw_axioms, list):
            lean_out["axioms"] = [
                strip_bidi_and_control(str(a))[:128]
                for a in raw_axioms[:64]
                if isinstance(a, str) and strip_bidi_and_control(a)
            ]
        out["lean_audit"] = lean_out
    elif oracle == "lean4_kernel":
        out["lean_audit"] = {flag: False for flag in VALID_LEAN_AUDIT_FLAGS}

    for audit_key in ("empirical_audit", "oracle_audit"):
        raw_audit = raw_eval.get(audit_key)
        if not isinstance(raw_audit, Mapping):
            continue
        proj: dict[str, Any] = {}
        for k, v in list(raw_audit.items())[:32]:
            key = strip_bidi_and_control(str(k))[:64]
            if not key:
                continue
            if isinstance(v, (bool, int, float)):
                proj[key] = v
            elif isinstance(v, str):
                proj[key] = strip_bidi_and_control(v)[:256]
            elif isinstance(v, list):
                bounded_list: list[Any] = []
                for item in v[:32]:
                    if isinstance(item, str):
                        bounded_list.append(strip_bidi_and_control(item)[:128])
                    elif isinstance(item, (bool, int, float)):
                        bounded_list.append(item)
                    elif isinstance(item, Mapping):
                        sub_item: dict[str, Any] = {}
                        for sk, sv in list(item.items())[:8]:
                            skey = strip_bidi_and_control(str(sk))[:48]
                            if not skey:
                                continue
                            if isinstance(sv, (bool, int, float)):
                                sub_item[skey] = sv
                            elif isinstance(sv, str):
                                sub_item[skey] = strip_bidi_and_control(sv)[:128]
                        bounded_list.append(sub_item)
                proj[key] = bounded_list
        if proj and len(json.dumps(proj, separators=(",", ":"))) <= 8192:
            out[audit_key] = proj

    tel_trust = strip_bidi_and_control(str(raw_eval.get("telemetry_trust") or "none"))
    out["telemetry_trust"] = tel_trust if tel_trust in VALID_TELEMETRY_TRUST else "none"

    if "eval_mode" in raw_eval and raw_eval.get("eval_mode") is not None:
        raw_mode = raw_eval.get("eval_mode")
        if not isinstance(raw_mode, str):
            raise ReporterError("eval.eval_mode must be a string.", code="invalid_eval_payload")
        eval_mode = strip_bidi_and_control(raw_mode).lower()
        if eval_mode not in VALID_EVAL_MODES:
            raise ReporterError(f"Unsupported eval_mode: {eval_mode!r}", code="invalid_eval_payload")
        out["eval_mode"] = eval_mode

    if "ranked_eligible" in raw_eval and raw_eval.get("ranked_eligible") is not None:
        raw_ranked = raw_eval.get("ranked_eligible")
        if not isinstance(raw_ranked, bool):
            raise ReporterError("eval.ranked_eligible must be a boolean.", code="invalid_eval_payload")
        out["ranked_eligible"] = raw_ranked

    return out


def assert_ranked_attestation_eligible(payload: Mapping[str, Any]) -> None:
    """Fail closed if a payload marks itself as ``fast_gate`` or ``ranked_eligible=False``."""
    if not isinstance(payload, Mapping):
        return
    candidates: list[tuple[str, Mapping[str, Any]]] = [("top-level", payload)]
    eval_obj = payload.get("eval")
    if isinstance(eval_obj, Mapping):
        candidates.append(("eval", eval_obj))
    for scope, obj in candidates:
        raw_mode = obj.get("eval_mode")
        if isinstance(raw_mode, str) and strip_bidi_and_control(raw_mode).lower() == "fast_gate":
            raise ReporterError(
                f"Refusing ranked attestation for {scope} eval_mode='fast_gate'.",
                code="fast_gate_not_ranked_eligible",
            )
        if obj.get("ranked_eligible") is False:
            raise ReporterError(
                f"Refusing ranked attestation when {scope} ranked_eligible is false.",
                code="fast_gate_not_ranked_eligible",
            )


_BATCH_MAX_SAFE_INTEGER = (1 << 53) - 1


def _format_es_number(value: float) -> str:
    """Format a finite IEEE-754 float identically to ES2015 Number::toString / RFC 8785."""
    if not math.isfinite(value):
        raise ReporterError("Non-finite float in canonical JSON.", code="invalid_batch_manifest")
    if value == 0.0:
        return "0"
    sign = "-" if value < 0 else ""
    abs_val = abs(value)

    text = repr(abs_val)
    if "e" in text or "E" in text:
        mantissa, exp_part = text.lower().split("e", 1)
        exp_int = int(exp_part)
    else:
        mantissa = text
        exp_int = 0

    if "." in mantissa:
        int_part, frac_part = mantissa.split(".", 1)
        digits = int_part + frac_part
        frac_len = len(frac_part)
    else:
        digits = mantissa
        frac_len = 0

    digits = digits.lstrip("0")
    if not digits:
        return "0"
    scale = exp_int - frac_len
    trimmed = digits.rstrip("0")
    scale += len(digits) - len(trimmed)
    digits = trimmed
    k = len(digits)
    n = scale + k

    if k <= n <= 21:
        return f"{sign}{digits}{'0' * (n - k)}"
    if 0 < n <= 21:
        return f"{sign}{digits[:n]}.{digits[n:]}"
    if -6 < n <= 0:
        return f"{sign}0.{'0' * (-n)}{digits}"
    exp = n - 1
    exp_sign = "+" if exp >= 0 else "-"
    if k == 1:
        return f"{sign}{digits}e{exp_sign}{abs(exp)}"
    return f"{sign}{digits[0]}.{digits[1:]}e{exp_sign}{abs(exp)}"


def _format_canonical_json(obj: Any) -> str:
    if obj is None:
        return "null"
    if isinstance(obj, bool):
        return "true" if obj else "false"
    if isinstance(obj, int):
        if abs(obj) > _BATCH_MAX_SAFE_INTEGER:
            try:
                fval = float(obj)
            except OverflowError as exc:
                raise ReporterError("Integer exceeds IEEE-754 finite range in canonical JSON.", code="invalid_batch_manifest") from exc
            return _format_es_number(fval)
        return str(obj)
    if isinstance(obj, float):
        return _format_es_number(obj)
    if isinstance(obj, str):
        return json.dumps(obj, ensure_ascii=True)
    if isinstance(obj, (list, tuple)):
        return "[" + ",".join(_format_canonical_json(item) for item in obj) + "]"
    if isinstance(obj, Mapping):
        items = sorted(((str(k), v) for k, v in obj.items()), key=lambda kv: kv[0])
        return "{" + ",".join(f"{json.dumps(k, ensure_ascii=True)}:{_format_canonical_json(v)}" for k, v in items) + "}"
    raise ReporterError(f"Unsupported value type in canonical JSON: {type(obj).__name__}", code="invalid_batch_manifest")


def _batch_canonical_json_bytes(obj: Any) -> bytes:
    """Serialize ``obj`` deterministically as compact ASCII JSON bytes with RFC 8785 floats."""
    return _format_canonical_json(obj).encode("utf-8")


def _batch_require_positive_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ReporterError(f"{field_name} must be a positive integer.", code="invalid_batch_manifest")
    return int(value)


def _batch_require_hex(value: Any, field_name: str, pattern: re.Pattern[str], length: int) -> str:
    if not isinstance(value, str):
        raise ReporterError(
            f"{field_name} must be a {length}-char lowercase hex string.",
            code="invalid_batch_manifest",
        )
    norm = value.strip().lower()
    if not pattern.fullmatch(norm):
        raise ReporterError(
            f"{field_name} must be a {length}-char lowercase hex string.",
            code="invalid_batch_manifest",
        )
    return norm


def _batch_require_token(value: Any, field_name: str, max_len: int = 128) -> str:
    if not isinstance(value, str):
        raise ReporterError(f"{field_name} must be a non-empty string.", code="invalid_batch_manifest")
    norm = value.strip()
    if not norm or len(norm) > max_len or not _BATCH_SAFE_TOKEN_RE.fullmatch(norm):
        raise ReporterError(
            f"{field_name} contains invalid characters or exceeds {max_len} chars.",
            code="invalid_batch_manifest",
        )
    return norm


def _batch_require_swarm_slug(value: Any) -> str:
    if not isinstance(value, str):
        raise ReporterError("swarm_slug must be a non-empty string.", code="invalid_batch_manifest")
    norm = value.strip()
    if not norm or len(norm) > 128 or ".." in norm or not _BATCH_SWARM_SLUG_RE.fullmatch(norm):
        raise ReporterError(
            "swarm_slug must match owner/repo without '..' or invalid characters.",
            code="invalid_batch_manifest",
        )
    return norm


def _batch_require_finite_metric(value: Any) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ReporterError("metric_value must be a finite int or float.", code="invalid_batch_manifest")
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ReporterError("metric_value must be finite (no NaN/Inf).", code="invalid_batch_manifest")
        if value == 0.0:
            return 0
        if value.is_integer() and abs(value) <= _BATCH_MAX_SAFE_INTEGER:
            return int(value)
    return value


def _batch_hash_leaf(entry_dict: Mapping[str, Any]) -> str:
    return hashlib.sha256(BATCH_LEAF_DOMAIN_PREFIX + _batch_canonical_json_bytes(dict(entry_dict))).hexdigest()


def _batch_hash_node(left_hex: str, right_hex: str) -> str:
    left_norm = _batch_require_hex(left_hex, "left_hash", _HEX64_RE, 64)
    right_norm = _batch_require_hex(right_hex, "right_hash", _HEX64_RE, 64)
    return hashlib.sha256(
        BATCH_NODE_DOMAIN_PREFIX + bytes.fromhex(left_norm) + bytes.fromhex(right_norm)
    ).hexdigest()


def _batch_compute_merkle_tree(leaf_hashes: Sequence[str]) -> tuple[str, list[list[dict[str, str]]]]:
    """Build a binary Merkle tree with odd-node promotion (no self-duplication)."""
    if not leaf_hashes:
        raise ReporterError("Cannot build Merkle tree from empty leaf list.", code="invalid_batch_manifest")
    level = [_batch_require_hex(h, f"leaf_hashes[{idx}]", _HEX64_RE, 64) for idx, h in enumerate(leaf_hashes)]
    proofs: list[list[dict[str, str]]] = [[] for _ in range(len(level))]
    groups: list[list[int]] = [[i] for i in range(len(level))]
    while len(level) > 1:
        next_level: list[str] = []
        next_groups: list[list[int]] = []
        for i in range(0, len(level), 2):
            if i + 1 < len(level):
                left_h = level[i]
                right_h = level[i + 1]
                for leaf_idx in groups[i]:
                    proofs[leaf_idx].append({"position": "right", "hash": right_h})
                for leaf_idx in groups[i + 1]:
                    proofs[leaf_idx].append({"position": "left", "hash": left_h})
                next_level.append(_batch_hash_node(left_h, right_h))
                next_groups.append(groups[i] + groups[i + 1])
            else:
                next_level.append(level[i])
                next_groups.append(groups[i])
        level = next_level
        groups = next_groups
    return level[0], proofs


def _batch_verify_merkle_proof(
    leaf_hash_hex: str,
    proof: Sequence[Mapping[str, Any]],
    expected_root_hex: str,
) -> bool:
    try:
        current = _batch_require_hex(leaf_hash_hex, "leaf_hash_hex", _HEX64_RE, 64)
        expected = _batch_require_hex(expected_root_hex, "expected_root_hex", _HEX64_RE, 64)
    except ReporterError:
        return False
    if not isinstance(proof, Sequence) or isinstance(proof, (str, bytes)):
        return False
    for step in proof:
        if not isinstance(step, Mapping) or set(step.keys()) != {"position", "hash"}:
            return False
        position = step.get("position")
        sibling = step.get("hash")
        if position not in ("left", "right"):
            return False
        try:
            sibling_norm = _batch_require_hex(sibling, "sibling_hash", _HEX64_RE, 64)
        except ReporterError:
            return False
        if position == "left":
            current = _batch_hash_node(sibling_norm, current)
        else:
            current = _batch_hash_node(current, sibling_norm)
    return hmac.compare_digest(current, expected)


def _batch_compute_manifest_sha256(
    *,
    swarm_slug: str,
    heat_id: str,
    epoch_pack_id: str,
    merkle_root: str,
    entry_dicts: Sequence[Mapping[str, Any]],
) -> str:
    manifest_core = {
        "schema_version": BATCH_HEAT_SCHEMA_VERSION,
        "kind": BATCH_HEAT_KIND,
        "swarm_slug": swarm_slug,
        "heat_id": heat_id,
        "epoch_pack_id": epoch_pack_id,
        "merkle_root": merkle_root,
        "entry_count": len(entry_dicts),
        "entries": list(entry_dicts),
    }
    return hashlib.sha256(_batch_canonical_json_bytes(manifest_core)).hexdigest()


def _batch_normalize_entry(raw: Any, idx: int) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise ReporterError(f"entries[{idx}]: entry must be a JSON object.", code="invalid_batch_manifest")
    assert_ranked_attestation_eligible(raw)
    extra = set(raw.keys()) - set(_BATCH_ENTRY_KEYS)
    if extra:
        raise ReporterError(
            f"entries[{idx}]: unexpected keys {sorted(extra)}.",
            code="invalid_batch_manifest",
        )
    required = set(_BATCH_ENTRY_KEYS) - {"replay_sha256"}
    missing = required - set(raw.keys())
    if missing:
        raise ReporterError(
            f"entries[{idx}]: missing required keys {sorted(missing)}.",
            code="invalid_batch_manifest",
        )
    raw_mode = raw["eval_mode"]
    if not isinstance(raw_mode, str) or raw_mode.strip() not in VALID_EVAL_MODES:
        raise ReporterError(
            f"entries[{idx}]: eval_mode must be one of {sorted(VALID_EVAL_MODES)}, got {raw_mode!r}.",
            code="invalid_batch_manifest",
        )
    mode_norm = raw_mode.strip()
    if mode_norm != "full_bracket":
        raise ReporterError(
            f"entries[{idx}]: ranked batch heat envelope requires eval_mode='full_bracket', got {mode_norm!r}.",
            code="fast_gate_not_ranked_eligible",
        )
    passed = raw["passed"]
    if not isinstance(passed, bool):
        raise ReporterError(f"entries[{idx}]: passed must be a boolean.", code="invalid_batch_manifest")
    raw_replay = raw.get("replay_sha256")
    if raw_replay is None or (isinstance(raw_replay, str) and not raw_replay.strip()):
        replay_norm: str | None = None
    else:
        replay_norm = _batch_require_hex(raw_replay, f"entries[{idx}].replay_sha256", _HEX64_RE, 64)
    weight_class = _batch_require_token(raw["weight_class"], f"entries[{idx}].weight_class", 64)
    if weight_class not in VALID_WEIGHT_CLASSES:
        raise ReporterError(
            f"entries[{idx}]: weight_class must be one of {sorted(VALID_WEIGHT_CLASSES)}, got {weight_class!r}.",
            code="invalid_batch_manifest",
        )
    canonical = {
        "pr_number": _batch_require_positive_int(raw["pr_number"], f"entries[{idx}].pr_number"),
        "commit_sha": _batch_require_hex(raw["commit_sha"], f"entries[{idx}].commit_sha", _HEX40_RE, 40),
        "author_github_id": _batch_require_positive_int(
            raw["author_github_id"], f"entries[{idx}].author_github_id"
        ),
        "submission_id": _batch_require_token(raw["submission_id"], f"entries[{idx}].submission_id", 128),
        "eval_sha256": _batch_require_hex(raw["eval_sha256"], f"entries[{idx}].eval_sha256", _HEX64_RE, 64),
        "metric_value": _batch_require_finite_metric(raw["metric_value"]),
        "passed": passed,
        "weight_class": weight_class,
        "eval_mode": mode_norm,
        "replay_sha256": replay_norm,
    }
    if dict(raw) != canonical or type(raw["metric_value"]) is not type(canonical["metric_value"]):
        raise ReporterError(
            f"entries[{idx}]: entry is not in canonical form.",
            code="invalid_batch_manifest",
        )
    return canonical


def validate_batch_manifest_for_post(manifest: Mapping[str, Any]) -> tuple[dict[str, Any], bytes, str]:
    """Validate and scrub a Tier-1 batch heat Merkle manifest for ``POST /api/v1/attestations/batch``."""
    if not isinstance(manifest, Mapping):
        raise ReporterError("Batch manifest must be a JSON object.", code="invalid_batch_manifest")

    assert_ranked_attestation_eligible(manifest)
    raw_entries_pre = manifest.get("entries")
    if isinstance(raw_entries_pre, list):
        for pre_entry in raw_entries_pre:
            if isinstance(pre_entry, Mapping):
                assert_ranked_attestation_eligible(pre_entry)

    missing = _BATCH_REQUIRED_ENVELOPE_KEYS - set(manifest.keys())
    if missing:
        raise ReporterError(
            f"Batch manifest missing required keys: {sorted(missing)}.",
            code="invalid_batch_manifest",
        )
    extra = set(manifest.keys()) - _BATCH_REQUIRED_ENVELOPE_KEYS
    if extra:
        raise ReporterError(
            f"Batch manifest contains unexpected keys: {sorted(extra)}.",
            code="invalid_batch_manifest",
        )

    if manifest["schema_version"] != BATCH_HEAT_SCHEMA_VERSION or isinstance(manifest["schema_version"], bool):
        raise ReporterError(
            f"Batch manifest schema_version must be {BATCH_HEAT_SCHEMA_VERSION}.",
            code="invalid_batch_manifest",
        )
    if manifest["kind"] != BATCH_HEAT_KIND:
        raise ReporterError(
            f"Batch manifest kind must be {BATCH_HEAT_KIND!r}.",
            code="invalid_batch_manifest",
        )

    swarm_slug = _batch_require_swarm_slug(manifest["swarm_slug"])
    heat_id = _batch_require_token(manifest["heat_id"], "heat_id", 128)
    epoch_pack_id = _batch_require_token(manifest["epoch_pack_id"], "epoch_pack_id", 64)
    claimed_root = _batch_require_hex(manifest["merkle_root"], "merkle_root", _HEX64_RE, 64)
    claimed_manifest = _batch_require_hex(manifest["manifest_sha256"], "manifest_sha256", _HEX64_RE, 64)

    raw_entries = manifest["entries"]
    raw_proofs = manifest["proofs"]
    entry_count = manifest["entry_count"]
    if isinstance(entry_count, bool) or not isinstance(entry_count, int):
        raise ReporterError("Batch manifest entry_count must be an integer.", code="invalid_batch_manifest")
    if not isinstance(raw_entries, list) or not isinstance(raw_proofs, list):
        raise ReporterError("Batch manifest entries and proofs must be JSON arrays.", code="invalid_batch_manifest")
    if entry_count != len(raw_entries) or entry_count != len(raw_proofs):
        raise ReporterError(
            f"Batch manifest entry_count mismatch (entry_count={entry_count}, entries={len(raw_entries)}, proofs={len(raw_proofs)}).",
            code="invalid_batch_manifest",
        )
    if entry_count < MIN_HEAT_BATCH_SIZE or entry_count > MAX_HEAT_BATCH_SIZE:
        raise ReporterError(
            f"Batch manifest entry_count {entry_count} outside allowed bounds [{MIN_HEAT_BATCH_SIZE}, {MAX_HEAT_BATCH_SIZE}].",
            code="invalid_batch_manifest",
        )

    canonical_entries: list[dict[str, Any]] = []
    seen_pr_commit: set[tuple[int, str]] = set()
    seen_submission_ids: set[str] = set()
    prev_sort_key: tuple[int, str, str] | None = None
    for idx, raw_entry in enumerate(raw_entries):
        entry = _batch_normalize_entry(raw_entry, idx)
        dedupe_key = (entry["pr_number"], entry["commit_sha"])
        if dedupe_key in seen_pr_commit:
            raise ReporterError(
                f"entries[{idx}]: duplicate (pr_number, commit_sha): {dedupe_key}.",
                code="invalid_batch_manifest",
            )
        if entry["submission_id"] in seen_submission_ids:
            raise ReporterError(
                f"entries[{idx}]: duplicate submission_id: {entry['submission_id']!r}.",
                code="invalid_batch_manifest",
            )
        seen_pr_commit.add(dedupe_key)
        seen_submission_ids.add(entry["submission_id"])
        sort_key = (entry["pr_number"], entry["commit_sha"], entry["submission_id"])
        if prev_sort_key is not None and sort_key <= prev_sort_key:
            raise ReporterError(
                f"entries[{idx}]: entries must be strictly sorted by (pr_number, commit_sha, submission_id).",
                code="invalid_batch_manifest",
            )
        prev_sort_key = sort_key
        canonical_entries.append(entry)

    leaf_hashes = [_batch_hash_leaf(d) for d in canonical_entries]
    computed_root, computed_proofs = _batch_compute_merkle_tree(leaf_hashes)
    if not hmac.compare_digest(computed_root, claimed_root):
        raise ReporterError(
            f"Batch manifest merkle_root mismatch (expected {computed_root}, got {claimed_root}).",
            code="batch_merkle_mismatch",
        )

    computed_manifest = _batch_compute_manifest_sha256(
        swarm_slug=swarm_slug,
        heat_id=heat_id,
        epoch_pack_id=epoch_pack_id,
        merkle_root=claimed_root,
        entry_dicts=canonical_entries,
    )
    if not hmac.compare_digest(computed_manifest, claimed_manifest):
        raise ReporterError(
            f"Batch manifest manifest_sha256 mismatch (expected {computed_manifest}, got {claimed_manifest}).",
            code="batch_manifest_digest_mismatch",
        )

    for idx, (entry, proof_rec) in enumerate(zip(canonical_entries, raw_proofs)):
        if not isinstance(proof_rec, Mapping) or set(proof_rec.keys()) != _BATCH_PROOF_KEYS:
            raise ReporterError(f"proofs[{idx}]: invalid proof record schema.", code="invalid_batch_manifest")
        if proof_rec["index"] != idx or isinstance(proof_rec["index"], bool):
            raise ReporterError(f"proofs[{idx}]: index mismatch.", code="batch_merkle_mismatch")
        if proof_rec["pr_number"] != entry["pr_number"] or proof_rec["commit_sha"] != entry["commit_sha"]:
            raise ReporterError(f"proofs[{idx}]: pr_number/commit_sha mismatch.", code="batch_merkle_mismatch")
        if proof_rec["submission_id"] != entry["submission_id"]:
            raise ReporterError(f"proofs[{idx}]: submission_id mismatch.", code="batch_merkle_mismatch")
        if not isinstance(proof_rec["leaf_hash"], str) or not hmac.compare_digest(
            proof_rec["leaf_hash"], leaf_hashes[idx]
        ):
            raise ReporterError(f"proofs[{idx}]: leaf_hash mismatch.", code="batch_merkle_mismatch")
        if proof_rec["proof"] != computed_proofs[idx]:
            raise ReporterError(
                f"proofs[{idx}]: proof path does not match canonical Merkle tree.",
                code="batch_merkle_mismatch",
            )
        if not _batch_verify_merkle_proof(proof_rec["leaf_hash"], proof_rec["proof"], claimed_root):
            raise ReporterError(f"proofs[{idx}]: merkle proof verification failed.", code="batch_merkle_mismatch")

    clean_manifest = scrub_and_validate_payload(
        {
            "schema_version": BATCH_HEAT_SCHEMA_VERSION,
            "kind": BATCH_HEAT_KIND,
            "swarm_slug": swarm_slug,
            "heat_id": heat_id,
            "epoch_pack_id": epoch_pack_id,
            "merkle_root": claimed_root,
            "manifest_sha256": claimed_manifest,
            "entry_count": entry_count,
            "entries": canonical_entries,
            "proofs": raw_proofs,
        }
    )
    raw_bytes = _batch_canonical_json_bytes(clean_manifest)
    if len(raw_bytes) > MAX_RAW_ENVELOPE_BYTES:
        raise ReporterError(
            f"Canonical batch manifest exceeds {MAX_RAW_ENVELOPE_BYTES} raw bytes.",
            code="envelope_raw_too_large",
        )
    digest = hashlib.sha256(raw_bytes).hexdigest()
    return (clean_manifest, raw_bytes, digest)


def _reject_json_constant(value: str) -> Any:
    raise ReporterError(f"Non-finite JSON constant in batch manifest: {value!r}.", code="invalid_batch_manifest")


def _load_batch_manifest_file(path_str: str) -> dict[str, Any]:
    path = Path(str(path_str or "").strip())
    if not path_str or not path.is_file() or path.is_symlink():
        raise ReporterError(f"Batch manifest file not found or symlinked: {path}", code="missing_batch_manifest")
    with path.open("rb") as fh:
        raw = fh.read(MAX_RAW_ENVELOPE_BYTES + 1)
    if len(raw) > MAX_RAW_ENVELOPE_BYTES:
        raise ReporterError(
            f"Batch manifest exceeds {MAX_RAW_ENVELOPE_BYTES} raw bytes.",
            code="envelope_raw_too_large",
        )
    try:
        parsed = json.loads(raw.decode("utf-8"), parse_constant=_reject_json_constant)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReporterError(f"Invalid JSON in batch manifest {path}.", code="invalid_batch_manifest") from exc
    if not isinstance(parsed, dict):
        raise ReporterError("Batch manifest must be a JSON object.", code="invalid_batch_manifest")
    return parsed


def extract_submission_comment_meta(pr_body: str) -> dict[str, Any]:
    """Safely parse optional ``<!-- cns-hub-submission:v1 {...} -->`` metadata from PR body."""
    m = _SUBMISSION_COMMENT_RE.search(str(pr_body or ""))
    if not m:
        return {}
    raw_json = m.group(1)
    if len(raw_json) > 8192:
        return {}
    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError:
        return {}
    if not isinstance(parsed, Mapping):
        return {}
    out: dict[str, Any] = {}
    wc = strip_bidi_and_control(str(parsed.get("weight_class") or ""))
    if wc in VALID_WEIGHT_CLASSES:
        out["weight_class"] = wc
    if isinstance(parsed.get("telemetry_opt_in"), bool):
        out["telemetry_opt_in"] = parsed["telemetry_opt_in"]
    if isinstance(parsed.get("rig_json"), Mapping):
        out["rig_json"] = project_rig_json(parsed["rig_json"])
    return out


def verify_triggering_run(
    triggering_run: Mapping[str, Any],
    *,
    expected_stage1_workflow_path: str,
    expected_head_sha: str,
) -> dict[str, Any]:
    """Verify Stage 1 ``workflow_run`` triggering run metadata (defeats decoy workflow names)."""
    event = str(triggering_run.get("event") or "").strip().lower()
    if event != "pull_request":
        raise ReporterError(
            f"Expected triggering_run.event == 'pull_request', got {event!r}.",
            code="invalid_triggering_event",
        )
    status = str(triggering_run.get("status") or "").strip().lower()
    conclusion = str(triggering_run.get("conclusion") or "").strip().lower()
    if status != "completed" or conclusion != "success":
        raise ReporterError(
            f"Stage 1 run did not succeed cleanly (status={status!r}, conclusion={conclusion!r}).",
            code="stage1_not_success",
        )
    expected_path = normalize_repo_rel_path(expected_stage1_workflow_path)
    actual_path = _strip_workflow_ref_suffix(str(triggering_run.get("path") or ""))
    if actual_path != expected_path:
        raise ReporterError(
            f"triggering_run.path mismatch (expected {expected_path!r}, got {actual_path!r}).",
            code="workflow_path_mismatch",
        )
    exp_sha = str(expected_head_sha or "").strip().lower()
    if not _HEX40_RE.fullmatch(exp_sha):
        raise ReporterError("Invalid workflow_run head_sha.", code="invalid_head_sha")
    run_head_sha = str(triggering_run.get("head_sha") or "").strip().lower()
    if run_head_sha != exp_sha:
        raise ReporterError(
            "triggering_run.head_sha does not match workflow_run.head_sha.",
            code="head_sha_mismatch",
        )
    run_id = _positive_int(triggering_run.get("id"), field="triggering_run.id")
    run_attempt = triggering_run.get("run_attempt", 1)
    if isinstance(run_attempt, bool) or not isinstance(run_attempt, int) or run_attempt <= 0:
        run_attempt = 1
    return {
        "triggering_run_id": run_id,
        "triggering_run_attempt": run_attempt,
        "triggering_workflow_path": actual_path,
        "head_sha": exp_sha,
    }


def verify_live_pr_and_files(
    pr_obj: Mapping[str, Any],
    pr_files: Sequence[Mapping[str, Any]],
    *,
    default_branch: str,
    expected_head_sha: str,
    packet_head_sha: str,
    extra_protected_prefixes: Sequence[str] = (),
    expected_stage1_workflow_sha: str = "",
    actual_stage1_workflow_sha: str = "",
    allow_author_slot_only: bool = False,
) -> dict[str, Any]:
    """Verify live PR state, default base branch, head SHA binding, pr.user.id, and protected paths."""
    state = str(pr_obj.get("state") or "").strip().lower()
    if state != "open":
        raise ReporterError(f"Live PR state is {state!r} (expected 'open').", code="pr_not_open")
    base_obj = pr_obj.get("base") if isinstance(pr_obj.get("base"), Mapping) else {}
    head_obj = pr_obj.get("head") if isinstance(pr_obj.get("head"), Mapping) else {}
    base_ref = str(base_obj.get("ref") or "").strip()
    if not default_branch or base_ref != default_branch:
        raise ReporterError(
            f"PR base.ref ({base_ref!r}) does not match default branch ({default_branch!r}).",
            code="base_branch_not_default",
        )
    exp_sha = str(expected_head_sha or "").strip().lower()
    pkt_sha = str(packet_head_sha or "").strip().lower()
    live_sha = str(head_obj.get("sha") or "").strip().lower()
    if not _HEX40_RE.fullmatch(exp_sha):
        raise ReporterError("Missing or invalid workflow_run.head_sha.", code="invalid_head_sha")
    if not pkt_sha or pkt_sha != exp_sha:
        raise ReporterError(
            "Proof packet head_sha does not match workflow_run.head_sha.",
            code="packet_head_sha_mismatch",
        )
    if not live_sha or live_sha != exp_sha:
        raise ReporterError(
            "Live PR head.sha does not match workflow_run.head_sha (possible force-push).",
            code="live_pr_head_sha_mismatch",
        )
    if expected_stage1_workflow_sha:
        exp_wf_sha = expected_stage1_workflow_sha.strip().lower()
        act_wf_sha = actual_stage1_workflow_sha.strip().lower()
        if not _HEX40_RE.fullmatch(exp_wf_sha) or act_wf_sha != exp_wf_sha:
            raise ReporterError(
                "Stage 1 workflow blob SHA on default branch does not match pinned SHA.",
                code="workflow_blob_sha_mismatch",
            )

    user_obj = pr_obj.get("user") if isinstance(pr_obj.get("user"), Mapping) else {}
    # Strictly anchor contributor identity to live pr.user.id (never workflow_run.actor_id).
    pr_author_id = _positive_int(user_obj.get("id"), field="pr.user.id")
    pr_author_handle = strip_bidi_and_control(str(user_obj.get("login") or ""))[:64]
    pr_number = _positive_int(pr_obj.get("number"), field="pr.number")

    normalized_paths: list[str] = []
    for entry in pr_files:
        raw_name = str(entry.get("filename") or "")
        norm_name = normalize_repo_rel_path(raw_name)
        if is_protected_path(norm_name, extra_prefixes=extra_protected_prefixes):
            raise ReporterError(
                f"PR modifies protected path: {norm_name!r}",
                code="protected_path_modified",
            )
        prev_name = entry.get("previous_filename")
        if prev_name:
            norm_prev = normalize_repo_rel_path(str(prev_name))
            if is_protected_path(norm_prev, extra_prefixes=extra_protected_prefixes):
                raise ReporterError(
                    f"PR renames protected path: {norm_prev!r}",
                    code="protected_path_modified",
                )
        normalized_paths.append(norm_name)

    _ = allow_author_slot_only
    base_sha = str(base_obj.get("sha") or "").strip().lower()
    return {
        "pr_number": pr_number,
        "pr_author_id": pr_author_id,
        "pr_author_handle": pr_author_handle,
        "base_ref": base_ref,
        "base_sha": base_sha if _HEX40_RE.fullmatch(base_sha) else "",
        "head_sha": exp_sha,
        "changed_paths": normalized_paths,
    }


def validate_author_slot_files(
    pr_files: Sequence[Mapping[str, Any]],
    *,
    pr_author_id: int,
    slot_prefix: str = "bots/u",
    tree_modes: Mapping[str, str | Mapping[str, Any]] | None = None,
    tree_sizes: Mapping[str, int] | None = None,
    max_files: int = MAX_SLOT_FILES,
    max_total_bytes: int = MAX_SLOT_TOTAL_BYTES,
) -> tuple[bool, str]:
    """Validate immutable ``bots/u<pr.user.id>/`` path lock and ``100644``-only Git modes."""
    uid = _positive_int(pr_author_id, field="pr.user.id")
    prefix_clean = str(slot_prefix or "bots/u").strip().replace("\\", "/")
    if not _SLOT_PREFIX_RE.fullmatch(prefix_clean):
        return (False, "invalid_slot_prefix")
    allowed_dir = f"{prefix_clean}{uid}/"
    if not pr_files:
        return (False, "empty_pr_files")
    if len(pr_files) > max_files:
        return (False, "slot_file_count_exceeded")

    total_size = 0
    for entry in pr_files:
        raw_name = str(entry.get("filename") or "")
        try:
            norm = normalize_repo_rel_path(raw_name)
        except ReporterError:
            return (False, "invalid_path")
        if norm.lower().startswith("par_bots/"):
            return (False, "par_bots_protected")
        if not norm.startswith(allowed_dir):
            return (False, "slot_user_id_mismatch")
        rel_inside = norm[len(allowed_dir) :]
        if not rel_inside:
            return (False, "empty_slot_relpath")
        for seg in rel_inside.split("/"):
            if seg.startswith(".") or not _SLOT_SEGMENT_RE.fullmatch(seg):
                return (False, "invalid_slot_segment")
        prev_name = entry.get("previous_filename")
        if prev_name:
            try:
                norm_prev = normalize_repo_rel_path(str(prev_name))
            except ReporterError:
                return (False, "invalid_previous_path")
            if not norm_prev.startswith(allowed_dir):
                return (False, "slot_rename_outside_dir")
        status = str(entry.get("status") or "").strip().lower()
        mode_val: Any = entry.get("mode")
        tree_entry = tree_modes.get(norm) if (tree_modes is not None and status != "removed") else None
        tree_size: Any = None
        if isinstance(tree_entry, Mapping):
            if mode_val is None:
                mode_val = tree_entry.get("mode")
            tree_size = tree_entry.get("size")
        elif mode_val is None and tree_entry is not None:
            mode_val = tree_entry
        if status != "removed":
            if mode_val is None:
                return (False, "missing_git_file_mode")
            if str(mode_val).strip() != "100644":
                return (False, "non_100644_file_mode")
            byte_size: Any = None
            if isinstance(tree_sizes, Mapping) and norm in tree_sizes:
                byte_size = tree_sizes.get(norm)
            elif tree_size is not None:
                byte_size = tree_size
            elif entry.get("bytes") is not None:
                byte_size = entry.get("bytes")
            elif entry.get("size") is not None:
                byte_size = entry.get("size")
            if isinstance(byte_size, bool) or not isinstance(byte_size, int) or byte_size < 0:
                return (False, "missing_slot_file_size")
            total_size += byte_size
    if total_size > max_total_bytes:
        return (False, "slot_size_exceeded")
    return (True, "ok")


def _validate_replay_leaves(node: Any, depth: int = 0) -> bool:
    if depth > 8:
        return False
    if isinstance(node, bool):
        return False
    if isinstance(node, int):
        return True
    if isinstance(node, list):
        return all(_validate_replay_leaves(item, depth + 1) for item in node)
    if isinstance(node, Mapping):
        return all(
            isinstance(k, str) and _validate_replay_leaves(v, depth + 1)
            for k, v in node.items()
        )
    return False


def _is_safe_lens_url(raw: str) -> bool:
    s = raw.strip()
    if not s:
        return True
    if len(s) > 512 or _LENS_BIDI_CTRL_RE.search(s) or any(ch in s for ch in ("\r", "\n", "\t")):
        return False
    if s.startswith(("#", "/")):
        return not s.startswith("//")
    if s.startswith(("./", "../")):
        return True
    parsed = urllib.parse.urlparse(s)
    if parsed.scheme.lower() not in ("http", "https"):
        return False
    return bool(parsed.hostname) and parsed.username is None and parsed.password is None


def validate_hub_lens_payload(
    raw_lens: Any,
    *,
    max_bytes: int = MAX_LENS_RAW_BYTES,
) -> tuple[dict[str, Any], bytes, str]:
    """Validate a ``cns.hub.lens.v1`` snapshot (Tier-1 Declarative ONLY, <=512 KiB, PRIV-06-safe)."""
    if not isinstance(raw_lens, Mapping):
        raise ReporterError("Lens snapshot must be a JSON object.", code="invalid_lens_payload")
    if raw_lens.get("schema_version") != LENS_SCHEMA_VERSION:
        raise ReporterError(
            f"Lens snapshot schema_version must be {LENS_SCHEMA_VERSION!r}.",
            code="invalid_lens_payload",
        )
    lens_id = str(raw_lens.get("lens_id") or "")
    if not lens_id or ".." in lens_id or not _LENS_ID_RE.fullmatch(lens_id):
        raise ReporterError(f"Invalid lens_id: {lens_id!r}.", code="invalid_lens_payload")
    if raw_lens.get("lens_kind") not in VALID_LENS_KINDS:
        raise ReporterError(
            f"Invalid lens_kind: {raw_lens.get('lens_kind')!r}.",
            code="invalid_lens_payload",
        )
    if raw_lens.get("frontier_mode") not in VALID_LENS_FRONTIER_MODES:
        raise ReporterError(
            f"Invalid frontier_mode: {raw_lens.get('frontier_mode')!r}.",
            code="invalid_lens_payload",
        )
    if raw_lens.get("headline_metric") not in VALID_LENS_HEADLINE_METRICS:
        raise ReporterError(
            f"Invalid headline_metric: {raw_lens.get('headline_metric')!r}.",
            code="invalid_lens_payload",
        )
    for req_str in ("headline_label", "headline_value", "generated_at"):
        if not isinstance(raw_lens.get(req_str), str):
            raise ReporterError(f"Lens {req_str} must be a string.", code="invalid_lens_payload")
    if not isinstance(raw_lens.get("truncated"), bool):
        raise ReporterError("Lens truncated must be a boolean.", code="invalid_lens_payload")
    gap_count = raw_lens.get("gap_count")
    if isinstance(gap_count, bool) or not isinstance(gap_count, int) or gap_count < 0:
        raise ReporterError("Lens gap_count must be a non-negative integer.", code="invalid_lens_payload")
    sparkline = raw_lens.get("sparkline")
    if not isinstance(sparkline, list):
        raise ReporterError("Lens sparkline must be a list.", code="invalid_lens_payload")
    for idx, val in enumerate(sparkline):
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
            raise ReporterError(f"Lens sparkline[{idx}] must be a finite number.", code="invalid_lens_payload")
    ep_counts = raw_lens.get("epistemic_counts")
    if not isinstance(ep_counts, Mapping):
        raise ReporterError("Lens epistemic_counts must be an object.", code="invalid_lens_payload")
    for mk in VALID_LENS_EPISTEMIC_MARKS:
        mv = ep_counts.get(mk)
        if isinstance(mv, bool) or not isinstance(mv, int) or mv < 0:
            raise ReporterError(
                f"Lens epistemic_counts.{mk} must be a non-negative integer.",
                code="invalid_lens_payload",
            )
    blocks = raw_lens.get("blocks")
    if not isinstance(blocks, list):
        raise ReporterError("Lens blocks must be a list.", code="invalid_lens_payload")
    for b_idx, block in enumerate(blocks):
        if not isinstance(block, Mapping):
            raise ReporterError(f"Lens blocks[{b_idx}] must be an object.", code="invalid_lens_payload")
        btype = block.get("type")
        if btype not in VALID_LENS_BLOCK_TYPES:
            raise ReporterError(
                f"Lens blocks[{b_idx}].type {btype!r} is not an allowed Tier-1 primitive.",
                code="invalid_lens_payload",
            )
        if btype == "solution_tree":
            for j, node in enumerate(block.get("nodes") or ()):
                if not isinstance(node, Mapping):
                    raise ReporterError(f"Lens blocks[{b_idx}].nodes[{j}] must be an object.", code="invalid_lens_payload")
                if node.get("state") not in VALID_LENS_NODE_STATES:
                    raise ReporterError(f"Lens blocks[{b_idx}].nodes[{j}].state invalid.", code="invalid_lens_payload")
                if node.get("epistemic_mark") not in VALID_LENS_EPISTEMIC_MARKS:
                    raise ReporterError(f"Lens blocks[{b_idx}].nodes[{j}].epistemic_mark invalid.", code="invalid_lens_payload")
        elif btype == "trajectory_plot":
            for j, pt in enumerate(block.get("points") or ()):
                if not isinstance(pt, Mapping):
                    raise ReporterError(f"Lens blocks[{b_idx}].points[{j}] must be an object.", code="invalid_lens_payload")
                if pt.get("status") not in VALID_LENS_TRAJECTORY_STATUSES:
                    raise ReporterError(f"Lens blocks[{b_idx}].points[{j}].status invalid.", code="invalid_lens_payload")
                if pt.get("epistemic_mark") not in VALID_LENS_EPISTEMIC_MARKS:
                    raise ReporterError(f"Lens blocks[{b_idx}].points[{j}].epistemic_mark invalid.", code="invalid_lens_payload")
        elif btype == "epistemic_feed":
            for j, ent in enumerate(block.get("entries") or ()):
                if not isinstance(ent, Mapping):
                    raise ReporterError(f"Lens blocks[{b_idx}].entries[{j}] must be an object.", code="invalid_lens_payload")
                if ent.get("act") not in VALID_LENS_FEED_ACTS:
                    raise ReporterError(f"Lens blocks[{b_idx}].entries[{j}].act invalid.", code="invalid_lens_payload")
                if ent.get("epistemic_mark") not in VALID_LENS_EPISTEMIC_MARKS:
                    raise ReporterError(f"Lens blocks[{b_idx}].entries[{j}].epistemic_mark invalid.", code="invalid_lens_payload")
                if "stance" in ent and ent["stance"] not in VALID_LENS_FEED_STANCES:
                    raise ReporterError(f"Lens blocks[{b_idx}].entries[{j}].stance invalid.", code="invalid_lens_payload")
        elif btype == "gap_ledger":
            for j, gap in enumerate(block.get("gaps") or ()):
                if not isinstance(gap, Mapping):
                    raise ReporterError(f"Lens blocks[{b_idx}].gaps[{j}] must be an object.", code="invalid_lens_payload")
                if gap.get("epistemic_mark") not in VALID_LENS_EPISTEMIC_MARKS:
                    raise ReporterError(f"Lens blocks[{b_idx}].gaps[{j}].epistemic_mark invalid.", code="invalid_lens_payload")

    def _walk(obj: Any, path: str) -> None:
        if isinstance(obj, Mapping):
            for k, v in obj.items():
                ks = str(k)
                if ks in _FORBIDDEN_LENS_KEYS:
                    raise ReporterError(f"Forbidden key {ks!r} in lens snapshot at {path}.", code="invalid_lens_payload")
                if ks == "kind" and v == "sandboxed_iframe":
                    raise ReporterError("Tier-2 sandboxed_iframe lenses are forbidden on public Hub.", code="invalid_lens_payload")
                if ks == "href" and isinstance(v, str) and not _is_safe_lens_url(v):
                    raise ReporterError(f"Unsafe href URL in lens snapshot at {path}.href.", code="invalid_lens_payload")
                _walk(v, f"{path}.{ks}")
        elif isinstance(obj, list):
            for i, item in enumerate(obj):
                _walk(item, f"{path}[{i}]")
        elif isinstance(obj, str):
            if _LENS_BIDI_CTRL_RE.search(obj):
                raise ReporterError(f"Forbidden BiDi/control char in lens snapshot at {path}.", code="invalid_lens_payload")
            if _FORBIDDEN_LENS_MARKUP_RE.search(obj):
                raise ReporterError(f"Forbidden HTML/script/iframe markup in lens snapshot at {path}.", code="invalid_lens_payload")
        elif isinstance(obj, float) and not math.isfinite(obj):
            raise ReporterError(f"Non-finite number in lens snapshot at {path}.", code="invalid_lens_payload")

    _walk(raw_lens, "$")
    cleaned = scrub_and_validate_payload(raw_lens, _path="lens")
    raw_bytes = json.dumps(cleaned, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False).encode("utf-8")
    if len(raw_bytes) > max_bytes:
        raise ReporterError(
            f"Lens snapshot size {len(raw_bytes)} exceeds {max_bytes} byte limit.",
            code="lens_too_large",
        )
    digest = hashlib.sha256(raw_bytes).hexdigest()
    return (cleaned, raw_bytes, digest)


def load_hub_lens_file(path_str: str, *, max_bytes: int = MAX_LENS_RAW_BYTES) -> tuple[dict[str, Any], bytes, str]:
    """Load and validate a ``cns.hub.lens.v1`` JSON file (refuses symlinks and oversize files)."""
    raw_path = str(path_str or "").strip()
    if not raw_path:
        raise ReporterError("Missing lens snapshot path.", code="missing_lens_snapshot")
    path = Path(raw_path)
    if path.is_symlink() or not path.is_file():
        raise ReporterError(f"Lens snapshot file not found or symlinked: {path}", code="missing_lens_snapshot")
    with path.open("rb") as fh:
        raw = fh.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ReporterError(f"Lens snapshot exceeds {max_bytes} byte limit.", code="lens_too_large")
    try:
        parsed = json.loads(raw.decode("utf-8"), parse_constant=_reject_json_constant)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReporterError(f"Invalid JSON in lens snapshot {path}.", code="invalid_lens_payload") from exc
    return validate_hub_lens_payload(parsed, max_bytes=max_bytes)


def generate_hub_lens_via_cli(
    repo_root: str | Path,
    *,
    lens_id: str = "",
    max_bytes: int = MAX_LENS_RAW_BYTES,
    cns_bin: str = "",
    timeout: int = 60,
) -> tuple[dict[str, Any], bytes, str]:
    """Invoke ``cns frontier export --format hub-lens`` and validate the emitted snapshot."""
    exe = cns_bin.strip() or shutil.which("cns") or ""
    if not exe:
        raise ReporterError(
            "Unable to locate 'cns' CLI for --generate-lens (install swarmcns or pass --lens-snapshot).",
            code="cns_cli_missing",
        )
    root = Path(repo_root).expanduser().resolve()
    cmd: list[str] = [
        exe,
        "frontier",
        "export",
        "--format",
        "hub-lens",
        "--repo",
        str(root),
        "--max-bytes",
        str(int(max_bytes)),
        "--json",
    ]
    clean_lens_id = str(lens_id or "").strip()
    if clean_lens_id:
        if ".." in clean_lens_id or not _LENS_ID_RE.fullmatch(clean_lens_id):
            raise ReporterError(f"Invalid --lens-id: {clean_lens_id!r}.", code="invalid_lens_id")
        cmd.extend(["--lens", clean_lens_id])
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ReporterError(f"Failed to invoke cns frontier export: {exc}", code="lens_export_failed") from exc
    if proc.returncode != 0:
        err_snip = strip_bidi_and_control((proc.stderr or proc.stdout or "").strip())[:240]
        raise ReporterError(
            f"cns frontier export exited {proc.returncode}: {err_snip}",
            code="lens_export_failed",
        )
    raw_out = (proc.stdout or "").encode("utf-8")
    if len(raw_out) > max_bytes:
        raise ReporterError(f"Exported lens snapshot exceeds {max_bytes} bytes.", code="lens_too_large")
    try:
        parsed = json.loads(proc.stdout, parse_constant=_reject_json_constant)
    except json.JSONDecodeError as exc:
        raise ReporterError("cns frontier export returned invalid JSON.", code="invalid_lens_payload") from exc
    return validate_hub_lens_payload(parsed, max_bytes=max_bytes)


def gzip_lens_snapshot(raw_bytes: bytes) -> bytes:
    """Compress and cap a validated lens JSON payload."""
    if len(raw_bytes) > MAX_LENS_RAW_BYTES:
        raise ReporterError("Lens snapshot raw JSON exceeds 512 KiB cap.", code="lens_too_large")
    gz = gzip.compress(raw_bytes, compresslevel=9, mtime=0)
    if len(gz) > MAX_LENS_GZIP_BYTES:
        raise ReporterError("Lens snapshot gzip exceeds 256 KiB cap.", code="lens_gzip_too_large")
    return gz


def post_lens_snapshot(
    hub_url: str,
    swarm_slug: str,
    gz_bytes: bytes,
    oidc_jwt: str,
    *,
    allow_local: bool = False,
    staging_key: str | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    """POST gzipped verified ``cns.hub.lens.v1`` snapshot with OIDC JWT to Hub."""
    base_url, _ = normalize_hub_url(hub_url, allow_local=allow_local)
    clean_slug = str(swarm_slug or "").strip().strip("/")
    if not clean_slug or ".." in clean_slug or not _BATCH_SWARM_SLUG_RE.fullmatch(clean_slug):
        raise ReporterError(f"Invalid swarm slug for lens upload: {swarm_slug!r}.", code="invalid_swarm_slug")
    raw_bytes = _decompress_and_cap_envelope(gz_bytes, max_raw_bytes=MAX_LENS_RAW_BYTES)
    try:
        decoded = json.loads(raw_bytes.decode("utf-8"), parse_constant=_reject_json_constant)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReporterError("Invalid JSON in gzipped lens snapshot.", code="invalid_lens_payload") from exc
    validate_hub_lens_payload(decoded, max_bytes=MAX_LENS_RAW_BYTES)
    quoted_slug = "/".join(urllib.parse.quote(seg, safe="") for seg in clean_slug.split("/"))
    endpoint = f"{base_url}/api/v1/swarms/{quoted_slug}/lens"
    headers = {
        "Authorization": f"Bearer {oidc_jwt}",
        "Content-Type": "application/json",
        "Content-Encoding": "gzip",
        **_staging_key_headers(staging_key=staging_key, env=env),
    }
    status, body, _ = _http_json(
        endpoint,
        method="POST",
        headers=headers,
        body=gz_bytes,
        timeout=20,
        allow_local=allow_local,
    )
    return (status, body)


def build_canonical_attestation(
    *,
    swarm_slug: str,
    repo_full_name: str,
    github_repo_id: int | None,
    default_branch: str,
    workflow_run_id: int,
    run_attempt: int,
    runner_environment: str,
    triggering_info: Mapping[str, Any],
    pr_info: Mapping[str, Any],
    proof_v1: Mapping[str, Any],
    eval_v1: Mapping[str, Any] | None,
    rig_json: Mapping[str, Any],
    auto_merge_mode: str,
    submission_meta: Mapping[str, Any] | None = None,
    replay_payload: Mapping[str, Any] | None = None,
    lens_payload: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], bytes, str]:
    """Build canonical, PRIV-06-scrubbed ``cns-hub-attestation.json`` bytes and SHA-256."""
    mode = str(auto_merge_mode or "pr_eval_only").strip()
    if mode not in AUTO_MERGE_MODES:
        raise ReporterError(f"Unsupported auto_merge_mode: {mode!r}", code="invalid_auto_merge_mode")

    sub_meta_in = submission_meta or {}
    sub_meta_out: dict[str, Any] = {
        "telemetry_opt_in": bool(sub_meta_in.get("telemetry_opt_in", False)),
    }
    if sub_meta_in.get("weight_class") in VALID_WEIGHT_CLASSES:
        sub_meta_out["weight_class"] = sub_meta_in["weight_class"]
    elif eval_v1 and eval_v1.get("weight_class") in VALID_WEIGHT_CLASSES:
        sub_meta_out["weight_class"] = eval_v1["weight_class"]

    wf_run_id_int = _positive_int(workflow_run_id, field="workflow_run_id")
    trig_run_id_int = _positive_int(triggering_info.get("triggering_run_id"), field="triggering_run_id")
    if wf_run_id_int == trig_run_id_int:
        raise ReporterError(
            "Stage 2 workflow_run_id must differ from Stage 1 triggering_run_id.",
            code="run_id_matches_triggering",
        )
    envelope: dict[str, Any] = {
        "schema_version": 1,
        "swarm_slug": strip_bidi_and_control(swarm_slug),
        "repo_full_name": strip_bidi_and_control(repo_full_name),
        "github_repo_id": _positive_int(github_repo_id, field="github_repo_id") if github_repo_id is not None else None,
        "default_branch": strip_bidi_and_control(default_branch),
        "pr_number": _positive_int(pr_info.get("pr_number"), field="pr_number"),
        "pr_author_id": _positive_int(pr_info.get("pr_author_id"), field="pr_author_id"),
        "pr_author_handle": strip_bidi_and_control(str(pr_info.get("pr_author_handle") or ""))[:64],
        "head_sha": str(pr_info.get("head_sha") or "").strip().lower(),
        "base_sha": str(pr_info.get("base_sha") or "").strip().lower(),
        "workflow_run_id": wf_run_id_int,
        "run_attempt": _positive_int(run_attempt, field="run_attempt"),
        "triggering_run_id": trig_run_id_int,
        "triggering_workflow_path": str(triggering_info.get("triggering_workflow_path") or ""),
        "runner_environment": strip_bidi_and_control(runner_environment or "github-hosted")[:48],
        "auto_merge_mode": mode,
        "proof": dict(proof_v1),
        "eval": dict(eval_v1) if eval_v1 is not None else None,
        "rig_json": project_rig_json(rig_json),
        "submission_meta": sub_meta_out,
    }
    if replay_payload is not None:
        if not isinstance(replay_payload, Mapping) or not _validate_replay_leaves(replay_payload):
            raise ReporterError(
                "Replay payload must be an integer-only JSON object (depth <= 8).",
                code="invalid_replay_payload",
            )
        envelope["replay"] = dict(replay_payload)
    if lens_payload is not None:
        if proof_v1.get("passed") is not True:
            raise ReporterError(
                "Refusing to attach mission lens snapshot to a failed or unverified attestation.",
                code="unverified_lens_rejected",
            )
        if isinstance(eval_v1, Mapping) and (
            eval_v1.get("eval_mode") == "fast_gate" or eval_v1.get("ranked_eligible") is False
        ):
            raise ReporterError(
                "Refusing to attach mission lens snapshot to a fast_gate / unranked attestation.",
                code="unverified_lens_rejected",
            )
        cleaned_lens, _lens_bytes, _lens_sha = validate_hub_lens_payload(lens_payload)
        envelope["lens"] = cleaned_lens
    assert_ranked_attestation_eligible(envelope)
    clean_envelope = scrub_and_validate_payload(envelope)
    raw_bytes = json.dumps(clean_envelope, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    if len(raw_bytes) > MAX_RAW_ENVELOPE_BYTES:
        raise ReporterError(
            f"Canonical attestation exceeds {MAX_RAW_ENVELOPE_BYTES} raw bytes.",
            code="envelope_raw_too_large",
        )
    digest = hashlib.sha256(raw_bytes).hexdigest()
    return (clean_envelope, raw_bytes, digest)


def gzip_and_cap_envelope(
    raw_bytes: bytes,
    *,
    max_raw_bytes: int = MAX_RAW_ENVELOPE_BYTES,
    max_gzip_bytes: int = MAX_GZIP_ENVELOPE_BYTES,
) -> bytes:
    """Gzip canonical envelope bytes and enforce raw/compressed Hub ingestion caps."""
    if len(raw_bytes) > max_raw_bytes:
        raise ReporterError(
            f"Attestation raw payload exceeds {max_raw_bytes} bytes.",
            code="envelope_raw_too_large",
        )
    gz_bytes = gzip.compress(raw_bytes, mtime=0)
    if len(gz_bytes) > max_gzip_bytes:
        raise ReporterError(
            f"Attestation gzipped payload exceeds {max_gzip_bytes} bytes.",
            code="envelope_gzip_too_large",
        )
    return gz_bytes


def _http_json(
    url: str,
    *,
    method: str = "GET",
    headers: Mapping[str, str] | None = None,
    body: bytes | None = None,
    timeout: int = 20,
    allow_local: bool = False,
    allow_github_redirect: bool = False,
) -> tuple[int, dict[str, Any], Mapping[str, str]]:
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https":
        if not (parsed.scheme == "http" and allow_local and _is_loopback_host(host)):
            raise ReporterError(f"Refusing non-HTTPS request to {host!r}.", code="insecure_http")
    req = urllib.request.Request(url, data=body, method=method)
    req.add_header("User-Agent", USER_AGENT)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    handler = _ArtifactRedirectHandler() if allow_github_redirect else _NoRedirectHandler()
    handlers: list[urllib.request.BaseHandler] = [handler]
    if allow_local and _is_loopback_host(host):
        handlers.insert(0, urllib.request.ProxyHandler({}))
    opener = urllib.request.build_opener(*handlers)
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read(MAX_API_RESPONSE_BYTES + 1)
            if len(raw) > MAX_API_RESPONSE_BYTES:
                raise ReporterError("HTTP response exceeded size cap.", code="http_response_too_large")
            data = json.loads(raw.decode("utf-8")) if raw else {}
            return (int(resp.status), data if isinstance(data, dict) else {"_items": data}, resp.headers)
    except urllib.error.HTTPError as exc:
        err_body = exc.read(8192).decode("utf-8", errors="replace")
        try:
            err_json = json.loads(err_body)
        except json.JSONDecodeError:
            err_json = {"message": err_body[:240]}
        return (int(exc.code), err_json if isinstance(err_json, dict) else {"message": err_body[:240]}, exc.headers)


def _fetch_paginated_github(
    start_url: str,
    *,
    headers: Mapping[str, str],
    key_name: str | None = None,
    max_pages: int = MAX_PAGINATION_PAGES,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    url: str | None = start_url
    for _ in range(max_pages):
        if not url:
            break
        status, payload, resp_hdrs = _http_json(url, headers=headers, timeout=20)
        if status >= 400:
            raise ReporterError(f"GitHub API request failed (HTTP {status}).", code="github_api_error")
        if key_name:
            batch = payload.get(key_name)
            if isinstance(batch, list):
                items.extend(x for x in batch if isinstance(x, dict))
        elif isinstance(payload.get("_items"), list):
            items.extend(x for x in payload["_items"] if isinstance(x, dict))
        link_val = resp_hdrs.get("Link") or resp_hdrs.get("link") or ""
        next_url: str | None = None
        for part in link_val.split(","):
            m = _NEXT_LINK_RE.match(part.strip())
            if m and m.group(1).startswith("https://api.github.com/"):
                next_url = m.group(1)
                break
        url = next_url
    if url is not None:
        raise ReporterError(
            f"GitHub API pagination exceeded max_pages ({max_pages}); refusing truncated results.",
            code="github_pagination_truncated",
        )
    return items


def _download_github_artifact_zip(
    download_url: str,
    *,
    token: str,
    max_zip_bytes: int = MAX_ZIP_BYTES,
) -> bytes:
    parsed = urllib.parse.urlparse(download_url)
    if parsed.scheme != "https" or (parsed.hostname or "").lower() != "api.github.com":
        raise ReporterError("Refusing artifact download outside api.github.com.", code="invalid_artifact_url")
    req = urllib.request.Request(
        download_url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": USER_AGENT,
        },
        method="GET",
    )
    opener = urllib.request.build_opener(_ArtifactRedirectHandler())
    with opener.open(req, timeout=30) as resp:
        data = resp.read(max_zip_bytes + 1)
    if len(data) > max_zip_bytes:
        raise ReporterError(f"Artifact archive exceeds {max_zip_bytes} bytes.", code="zip_archive_too_large")
    return data


def mint_oidc_jwt(
    audience: str,
    *,
    env: Mapping[str, str] | None = None,
    allow_local: bool = False,
) -> str:
    """Mint a short-lived GitHub Actions OIDC JWT bound to ``audience``."""
    environ = env if env is not None else os.environ
    req_url = str(environ.get("ACTIONS_ID_TOKEN_REQUEST_URL") or "").strip()
    req_tok = str(environ.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN") or "").strip()
    if not req_url or not req_tok:
        raise ReporterError(
            "Missing ACTIONS_ID_TOKEN_REQUEST_URL / ACTIONS_ID_TOKEN_REQUEST_TOKEN (requires id-token: write).",
            code="missing_oidc_env",
        )
    sep = "&" if "?" in req_url else "?"
    full_url = f"{req_url}{sep}audience={urllib.parse.quote(audience, safe='')}"
    status, data, _ = _http_json(
        full_url,
        headers={"Authorization": f"Bearer {req_tok}"},
        timeout=15,
        allow_local=allow_local,
    )
    if status != 200 or not isinstance(data.get("value"), str) or not data["value"].strip():
        raise ReporterError(f"Failed to mint GitHub OIDC JWT (HTTP {status}).", code="oidc_mint_failed")
    return data["value"].strip()


def _staging_key_headers(
    *,
    staging_key: str | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Return optional ``X-Hub-Staging-Key`` header for Wave 3.5 Sim Lab requests."""
    if staging_key is not None:
        val = str(staging_key).strip()
    else:
        environ = env if env is not None else os.environ
        val = str(environ.get(HUB_STAGING_KEY_ENV_VAR) or "").strip()
    return {HUB_STAGING_KEY_HEADER: val} if val else {}


def _decompress_and_cap_envelope(
    gz_bytes: bytes,
    *,
    max_raw_bytes: int = MAX_RAW_ENVELOPE_BYTES,
) -> bytes:
    """Safely decompress a gzipped envelope up to ``max_raw_bytes``."""
    if len(gz_bytes) > MAX_GZIP_ENVELOPE_BYTES:
        raise ReporterError("Gzipped envelope exceeds 256 KiB cap.", code="envelope_gzip_too_large")
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(gz_bytes), mode="rb") as gzf:
            raw = gzf.read(max_raw_bytes + 1)
    except (OSError, EOFError, gzip.BadGzipFile) as exc:
        raise ReporterError("Invalid gzipped attestation envelope.", code="invalid_envelope_gzip") from exc
    if len(raw) > max_raw_bytes:
        raise ReporterError(
            f"Attestation raw payload exceeds {max_raw_bytes} bytes.",
            code="envelope_raw_too_large",
        )
    return raw


def post_attestation(
    hub_url: str,
    gz_bytes: bytes,
    oidc_jwt: str,
    *,
    allow_local: bool = False,
    staging_key: str | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    """POST gzipped canonical attestation envelope with OIDC JWT to Hub."""
    base_url, _ = normalize_hub_url(hub_url, allow_local=allow_local)
    raw_bytes = _decompress_and_cap_envelope(gz_bytes)
    try:
        decoded = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReporterError("Invalid JSON in gzipped attestation envelope.", code="invalid_envelope") from exc
    if not isinstance(decoded, Mapping):
        raise ReporterError("Attestation envelope must be a JSON object.", code="invalid_envelope")
    assert_ranked_attestation_eligible(decoded)
    endpoint = f"{base_url}/api/v1/attestations"
    headers = {
        "Authorization": f"Bearer {oidc_jwt}",
        "Content-Type": "application/json",
        "Content-Encoding": "gzip",
        **_staging_key_headers(staging_key=staging_key, env=env),
    }
    status, body, _ = _http_json(
        endpoint,
        method="POST",
        headers=headers,
        body=gz_bytes,
        timeout=20,
        allow_local=allow_local,
    )
    return (status, body)


def post_batch_attestation(
    hub_url: str,
    gz_bytes: bytes,
    oidc_jwt: str,
    *,
    allow_local: bool = False,
    staging_key: str | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    """POST gzipped canonical batch heat attestation manifest with OIDC JWT to Hub."""
    base_url, _ = normalize_hub_url(hub_url, allow_local=allow_local)
    raw_bytes = _decompress_and_cap_envelope(gz_bytes)
    try:
        decoded = json.loads(raw_bytes.decode("utf-8"), parse_constant=_reject_json_constant)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReporterError(
            "Invalid JSON in gzipped batch attestation envelope.",
            code="invalid_batch_manifest",
        ) from exc
    validate_batch_manifest_for_post(decoded)
    endpoint = f"{base_url}/api/v1/attestations/batch"
    headers = {
        "Authorization": f"Bearer {oidc_jwt}",
        "Content-Type": "application/json",
        "Content-Encoding": "gzip",
        **_staging_key_headers(staging_key=staging_key, env=env),
    }
    status, body, _ = _http_json(
        endpoint,
        method="POST",
        headers=headers,
        body=gz_bytes,
        timeout=20,
        allow_local=allow_local,
    )
    return (status, body)


def check_runtime_status_auto_merge_allowed(
    hub_url: str,
    *,
    env: Mapping[str, str] | None = None,
    allow_local: bool = False,
    staging_key: str | None = None,
) -> tuple[bool, str]:
    """Fail-closed check against env ``CNS_AUTO_MERGE_PAUSED`` and ``GET /api/v1/runtime-status``."""
    environ = env if env is not None else os.environ
    if _truthy(environ.get("CNS_AUTO_MERGE_PAUSED", "false")):
        return (False, "env_auto_merge_paused")
    base_url, _ = normalize_hub_url(hub_url, allow_local=allow_local)
    status_url = f"{base_url}/api/v1/runtime-status"
    try:
        status, data, _ = _http_json(
            status_url,
            headers=_staging_key_headers(staging_key=staging_key, env=environ) or None,
            timeout=10,
            allow_local=allow_local,
        )
    except (ReporterError, urllib.error.URLError, TimeoutError, ValueError):
        return (False, "runtime_status_unreachable")
    if status != 200 or not isinstance(data, dict):
        return (False, f"runtime_status_http_{status}")
    if data.get("auto_merge_paused") is not False:
        return (False, "hub_auto_merge_paused")
    return (True, "ok")


def evaluate_auto_merge(
    *,
    auto_merge_mode: str,
    envelope: Mapping[str, Any],
    pr_files: Sequence[Mapping[str, Any]],
    author_slot_prefix: str = "bots/u",
    tree_modes: Mapping[str, str | Mapping[str, Any]] | None = None,
    tree_sizes: Mapping[str, int] | None = None,
    check_runs: Sequence[Mapping[str, Any]] = (),
    reviews: Sequence[Mapping[str, Any]] = (),
    trusted_skeptic_source: str = "",
) -> tuple[bool, str]:
    """Evaluate mechanical auto-merge eligibility for the configured mode."""
    mode = str(auto_merge_mode or "pr_eval_only").strip()
    if mode not in AUTO_MERGE_MODES:
        return (False, "invalid_auto_merge_mode")
    if mode in ("none", "pr_eval_only"):
        return (False, "mode_no_merge")

    proof = envelope.get("proof") if isinstance(envelope.get("proof"), Mapping) else {}
    eval_obj = envelope.get("eval") if isinstance(envelope.get("eval"), Mapping) else None
    if not bool(proof.get("passed")) or str(proof.get("verdict") or "") != "pass_verified":
        return (False, "proof_not_pass_verified")
    if bool(proof.get("base_policy_weakening_detected")) or bool(proof.get("acceptance_tampered")):
        return (False, "policy_or_acceptance_tampered")
    if eval_obj is not None and not bool(eval_obj.get("passed")):
        return (False, "eval_failed")

    pr_author_id = envelope.get("pr_author_id")
    head_sha = str(envelope.get("head_sha") or "").strip().lower()
    if not isinstance(pr_author_id, int) or isinstance(pr_author_id, bool) or pr_author_id <= 0:
        return (False, "invalid_pr_author_id")
    if not _HEX40_RE.fullmatch(head_sha):
        return (False, "invalid_head_sha")

    if mode == "author_slot_dir":
        return validate_author_slot_files(
            pr_files,
            pr_author_id=pr_author_id,
            slot_prefix=author_slot_prefix,
            tree_modes=tree_modes,
            tree_sizes=tree_sizes,
        )

    if mode == "lean_oracle":
        if not eval_obj or eval_obj.get("verification_oracle") != "lean4_kernel":
            return (False, "lean_oracle_missing")
        if int(eval_obj.get("provisional_window_days") or 0) > 0:
            return (False, "provisional_window_active")
        lean_audit = eval_obj.get("lean_audit") if isinstance(eval_obj.get("lean_audit"), Mapping) else {}
        if not all(lean_audit.get(flag) is True for flag in VALID_LEAN_AUDIT_FLAGS):
            return (False, "lean_audit_incomplete")
        return (True, "ok")

    if mode == "skeptic_verified":
        if bool(proof.get("skeptic_override_present")):
            return (False, "skeptic_override_forbidden")
        if not bool(proof.get("cross_model_distinct")):
            return (False, "cross_model_not_distinct")
        src = str(trusted_skeptic_source or "").strip()
        if src:
            for cr in check_runs:
                if (
                    str(cr.get("name") or "").strip() == src
                    and str(cr.get("status") or "").strip().lower() == "completed"
                    and str(cr.get("conclusion") or "").strip().lower() == "success"
                    and str(cr.get("head_sha") or "").strip().lower() == head_sha
                ):
                    return (True, "ok_check_run")
        for rev in reviews:
            reviewer = rev.get("user") if isinstance(rev.get("user"), Mapping) else {}
            reviewer_id = reviewer.get("id")
            if (
                str(rev.get("state") or "").strip().upper() == "APPROVED"
                and str(rev.get("commit_id") or "").strip().lower() == head_sha
                and isinstance(reviewer_id, int)
                and not isinstance(reviewer_id, bool)
                and reviewer_id != pr_author_id
            ):
                return (True, "ok_review")
        return (False, "trusted_skeptic_approval_missing")

    return (False, "unsupported_mode")


def squash_merge_pr_cas(
    api_base: str,
    pr_number: int,
    evaluated_head_sha: str,
    token: str,
    *,
    allow_local: bool = False,
) -> tuple[int, dict[str, Any]]:
    """Atomically squash-merge a PR bound to exact ``evaluated_head_sha`` (TOCTOU defense)."""
    head_sha = str(evaluated_head_sha or "").strip().lower()
    if not _HEX40_RE.fullmatch(head_sha):
        raise ReporterError("Invalid evaluated_head_sha for CAS merge.", code="invalid_head_sha")
    pr_num = _positive_int(pr_number, field="pr_number")
    payload = json.dumps({"merge_method": "squash", "sha": head_sha}).encode("utf-8")
    status, body, _ = _http_json(
        f"{api_base.rstrip('/')}/pulls/{pr_num}/merge",
        method="PUT",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
        },
        body=payload,
        timeout=20,
        allow_local=allow_local,
    )
    return (status, body)


def _fetch_tree_modes(api_base: str, head_sha: str, *, headers: Mapping[str, str]) -> dict[str, dict[str, Any]]:
    status, data, _ = _http_json(
        f"{api_base}/git/trees/{head_sha}?recursive=1",
        headers=headers,
        timeout=20,
    )
    if status != 200:
        raise ReporterError(f"Failed to fetch Git tree modes (HTTP {status}).", code="github_tree_error")
    if data.get("truncated") is True:
        raise ReporterError("GitHub tree listing is truncated; refusing incomplete mode/size check.", code="github_tree_truncated")
    raw_tree = data.get("tree")
    if not isinstance(raw_tree, list):
        raise ReporterError("GitHub tree response missing 'tree' list.", code="github_tree_error")
    entries: dict[str, dict[str, Any]] = {}
    for entry in raw_tree:
        if not isinstance(entry, Mapping):
            continue
        p = entry.get("path")
        m = entry.get("mode")
        if isinstance(p, str) and isinstance(m, str):
            info: dict[str, Any] = {"mode": m}
            sz = entry.get("size")
            if isinstance(sz, int) and not isinstance(sz, bool) and sz >= 0:
                info["size"] = sz
            entries[p] = info
    return entries


def _fetch_blob_sha(api_base: str, rel_path: str, ref: str, *, headers: Mapping[str, str]) -> str:
    quoted_path = urllib.parse.quote(normalize_repo_rel_path(rel_path), safe="/")
    quoted_ref = urllib.parse.quote(ref, safe="")
    status, data, _ = _http_json(
        f"{api_base}/contents/{quoted_path}?ref={quoted_ref}",
        headers=headers,
        timeout=15,
    )
    if status != 200 or not isinstance(data.get("sha"), str):
        raise ReporterError(f"Failed to fetch workflow blob SHA on {ref!r} (HTTP {status}).", code="workflow_blob_error")
    return data["sha"].strip().lower()


def _set_output(name: str, value: str) -> None:
    name_s = str(name)
    val_s = str(value)
    if any(ch in name_s for ch in ("\r", "\n", "\x00")) or any(ch in val_s for ch in ("\r", "\n", "\x00")):
        raise ReporterError("Refusing newline or NUL character in GITHUB_OUTPUT.", code="invalid_output_value")
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a", encoding="utf-8") as fh:
            fh.write(f"{name_s}={val_s}\n")


def _parse_event_payload() -> dict[str, Any]:
    event_path = os.environ.get("GITHUB_EVENT_PATH", "").strip()
    if event_path and Path(event_path).is_file():
        return json.loads(Path(event_path).read_text(encoding="utf-8"))
    raw = os.environ.get("GH_EVENT_JSON", "").strip()
    if raw:
        return json.loads(raw)
    raise ReporterError("Missing GITHUB_EVENT_PATH / GH_EVENT_JSON.", code="missing_event_payload")


def _do_prepare_batch(args: argparse.Namespace) -> int:
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_manifest = _load_batch_manifest_file(args.batch_manifest)
    clean_manifest, raw_bytes, digest = validate_batch_manifest_for_post(raw_manifest)
    gz_bytes = gzip_and_cap_envelope(raw_bytes)

    att_path = out_dir / BATCH_ATTESTATION_FILENAME
    gz_path = out_dir / BATCH_ENVELOPE_GZIP_FILENAME
    ctx_path = out_dir / "cns-hub-batch-context.json"
    att_path.write_bytes(raw_bytes)
    gz_path.write_bytes(gz_bytes)
    ctx_path.write_text(
        json.dumps(
            {
                "mode": "batch",
                "swarm_slug": clean_manifest["swarm_slug"],
                "heat_id": clean_manifest["heat_id"],
                "epoch_pack_id": clean_manifest["epoch_pack_id"],
                "entry_count": clean_manifest["entry_count"],
                "merkle_root": clean_manifest["merkle_root"],
                "manifest_sha256": clean_manifest["manifest_sha256"],
                "attestation_sha256": digest,
            },
            sort_keys=True,
        ),
        encoding="utf-8",
    )

    _set_output("attestation-path", str(att_path))
    _set_output("attestation-sha256", digest)
    _set_output("manifest-sha256", clean_manifest["manifest_sha256"])
    _set_output("envelope-path", str(gz_path))
    print(
        f"Prepared {att_path.name} "
        f"(sha256={digest}, manifest_sha256={clean_manifest['manifest_sha256']}, "
        f"entries={clean_manifest['entry_count']}, raw={len(raw_bytes)}B, gz={len(gz_bytes)}B)"
    )
    return 0


def _do_submit_batch(args: argparse.Namespace) -> int:
    hub_url, hub_origin = resolve_hub_url(args.hub_url, allow_local=args.allow_local_hub)
    audience = resolve_oidc_audience(args.oidc_audience, hub_origin=hub_origin)
    raw_manifest = _load_batch_manifest_file(args.batch_manifest)
    clean_manifest, raw_bytes, digest = validate_batch_manifest_for_post(raw_manifest)
    out_dir = Path(args.out_dir).resolve()
    prepared_path = out_dir / BATCH_ATTESTATION_FILENAME
    if prepared_path.is_file():
        prepared_digest = hashlib.sha256(prepared_path.read_bytes()).hexdigest()
        if not hmac.compare_digest(prepared_digest, digest):
            raise ReporterError(
                "Prepared batch attestation does not match --batch-manifest digest.",
                code="batch_manifest_digest_mismatch",
            )
    gz_bytes = gzip_and_cap_envelope(raw_bytes)

    http_status = 0
    manifest_sha256 = clean_manifest["manifest_sha256"]
    if args.dry_run:
        print(
            f"DRY RUN: would POST {len(gz_bytes)}B gzipped batch attestation "
            f"(entries={clean_manifest['entry_count']}, manifest_sha256={manifest_sha256}) "
            f"to {hub_url}/api/v1/attestations/batch (aud={audience})"
        )
    else:
        oidc_jwt = mint_oidc_jwt(audience, allow_local=args.allow_local_hub)
        http_status, resp_body = post_batch_attestation(
            hub_url,
            gz_bytes,
            oidc_jwt,
            allow_local=args.allow_local_hub,
        )
        if http_status < 200 or http_status >= 300:
            raise ReporterError(
                f"Hub batch attestation POST failed (HTTP {http_status}): "
                f"{strip_bidi_and_control(str(resp_body.get('error') or resp_body.get('message') or ''))[:160]}",
                code="hub_post_failed",
            )
        print(f"Posted batch attestation to Hub (HTTP {http_status}, manifest_sha256={manifest_sha256}).")
    _set_output("http-status", str(http_status))
    _set_output("manifest-sha256", manifest_sha256)
    _set_output("auto-merge-result", "skipped:batch_mode")
    return 0


def _do_prepare(args: argparse.Namespace) -> int:
    if str(getattr(args, "batch_manifest", "") or "").strip():
        return _do_prepare_batch(args)
    repo = str(args.repo or os.environ.get("GITHUB_REPOSITORY") or "").strip()
    token = str(os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or "").strip()
    if not repo or not token:
        raise ReporterError("Missing repository or GitHub token.", code="missing_github_context")

    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    event_doc = _parse_event_payload()
    wf_run = event_doc.get("workflow_run") if isinstance(event_doc.get("workflow_run"), Mapping) else {}
    repo_obj = event_doc.get("repository") if isinstance(event_doc.get("repository"), Mapping) else {}
    default_branch = str(repo_obj.get("default_branch") or "main").strip()
    github_repo_id = repo_obj.get("id") if isinstance(repo_obj.get("id"), int) else None
    triggering_run_id = _positive_int(wf_run.get("id"), field="workflow_run.id")
    stage2_run_id_raw = str(os.environ.get("GITHUB_RUN_ID") or "").strip()
    if not stage2_run_id_raw:
        raise ReporterError(
            "Missing GITHUB_RUN_ID for Stage 2 workflow_run context.",
            code="missing_stage2_run_id",
        )
    try:
        stage2_run_id = _positive_int(int(stage2_run_id_raw), field="GITHUB_RUN_ID")
    except ValueError as exc:
        raise ReporterError(f"Invalid GITHUB_RUN_ID: {stage2_run_id_raw!r}", code="invalid_stage2_run_id") from exc
    if stage2_run_id == triggering_run_id:
        raise ReporterError(
            "Stage 2 GITHUB_RUN_ID must differ from Stage 1 triggering workflow_run.id.",
            code="run_id_matches_triggering",
        )
    stage2_attempt_raw = str(os.environ.get("GITHUB_RUN_ATTEMPT") or "").strip()
    if stage2_attempt_raw:
        try:
            run_attempt = _positive_int(int(stage2_attempt_raw), field="GITHUB_RUN_ATTEMPT")
        except ValueError as exc:
            raise ReporterError(
                f"Invalid GITHUB_RUN_ATTEMPT: {stage2_attempt_raw!r}",
                code="invalid_stage2_run_attempt",
            ) from exc
    else:
        run_attempt = 1
    head_sha = str(wf_run.get("head_sha") or "").strip().lower()
    runner_env = str(os.environ.get("RUNNER_ENVIRONMENT") or "github-hosted").strip()

    triggering_info = verify_triggering_run(
        wf_run,
        expected_stage1_workflow_path=args.stage1_workflow_path,
        expected_head_sha=head_sha,
    )

    api_base = f"https://api.github.com/repos/{repo}"
    gh_headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
    }

    artifacts = _fetch_paginated_github(
        f"{api_base}/actions/runs/{triggering_run_id}/artifacts?per_page=100",
        headers=gh_headers,
        key_name="artifacts",
    )
    proof_names = (args.proof_artifact_name, *PROOF_ARTIFACT_CANDIDATES)
    proof_art = next((a for a in artifacts if a.get("name") in proof_names and not a.get("expired")), None)
    eval_art = next((a for a in artifacts if a.get("name") == args.eval_artifact_name and not a.get("expired")), None)
    if proof_art is None and eval_art is None:
        raise ReporterError("No proof packet or eval artifact found on workflow_run.", code="missing_proof_artifact")

    extracted: dict[str, bytes] = {}
    if proof_art is not None:
        proof_zip = _download_github_artifact_zip(str(proof_art["archive_download_url"]), token=token)
        extracted.update(
            extract_artifact_files(
                proof_zip,
                allowed_names=frozenset({PROOF_JSON_PREFERRED, PROOF_JSON_LEGACY, EVAL_JSON_NAME}),
            )
        )
    if eval_art is not None:
        eval_zip = _download_github_artifact_zip(str(eval_art["archive_download_url"]), token=token)
        extracted.update(extract_artifact_files(eval_zip, allowed_names=frozenset({EVAL_JSON_NAME})))

    raw_eval: dict[str, Any] | None = None
    if EVAL_JSON_NAME in extracted:
        raw_eval = json.loads(extracted[EVAL_JSON_NAME].decode("utf-8"))

    raw_packet: dict[str, Any]
    if PROOF_JSON_PREFERRED in extracted or PROOF_JSON_LEGACY in extracted:
        raw_packet, _ = load_proof_packet_from_artifacts(extracted)
    else:
        if raw_eval is None:
            raise ReporterError("No proof packet artifact found on workflow_run.", code="missing_proof_artifact")
        eval_passed = bool(raw_eval.get("passed"))
        raw_packet = {
            "schema_version": 1,
            "verdict": "pass" if eval_passed else "fail",
            "passed": eval_passed,
            "head_sha": head_sha,
            "pr_number": raw_eval.get("pr_number"),
            "approved_base_monotonic": bool(raw_eval.get("approved_base_monotonic", True)),
        }

    # Resolve verified PR number from workflow_run.pull_requests or artifact metadata
    pr_number: int | None = None
    pkt_pr = raw_packet.get("pr_number")
    if isinstance(pkt_pr, int) and not isinstance(pkt_pr, bool) and pkt_pr > 0:
        pr_number = pkt_pr
    elif isinstance(raw_eval, Mapping):
        ev_pr = raw_eval.get("pr_number")
        if isinstance(ev_pr, int) and not isinstance(ev_pr, bool) and ev_pr > 0:
            pr_number = ev_pr
    wf_prs = wf_run.get("pull_requests") if isinstance(wf_run.get("pull_requests"), list) else []
    sha_matched_prs = [
        p for p in wf_prs if isinstance(p, Mapping) and str(((p.get("head") or {}).get("sha")) or "").lower() == head_sha
    ]
    if pr_number is not None and sha_matched_prs:
        if not any(p.get("number") == pr_number for p in sha_matched_prs):
            raise ReporterError("Artifact pr_number conflicts with workflow_run.pull_requests.", code="pr_number_spoof")
    elif pr_number is None and sha_matched_prs:
        cand = sha_matched_prs[0].get("number")
        if isinstance(cand, int) and not isinstance(cand, bool) and cand > 0:
            pr_number = cand
    if pr_number is None:
        raise ReporterError("Could not determine verified PR number for workflow_run.", code="missing_pr_number")

    pr_status, pr_obj, _ = _http_json(f"{api_base}/pulls/{pr_number}", headers=gh_headers, timeout=15)
    if pr_status != 200:
        raise ReporterError(f"Failed to fetch live PR #{pr_number} (HTTP {pr_status}).", code="github_pr_error")
    pr_files = _fetch_paginated_github(f"{api_base}/pulls/{pr_number}/files?per_page=100", headers=gh_headers)

    actual_wf_sha = ""
    if args.expected_stage1_workflow_sha:
        actual_wf_sha = _fetch_blob_sha(api_base, args.stage1_workflow_path, default_branch, headers=gh_headers)

    extra_protected = [x.strip() for x in str(args.protected_paths or "").split(",") if x.strip()]
    pr_info = verify_live_pr_and_files(
        pr_obj,
        pr_files,
        default_branch=default_branch,
        expected_head_sha=head_sha,
        packet_head_sha=str(raw_packet.get("head_sha") or ""),
        extra_protected_prefixes=extra_protected,
        expected_stage1_workflow_sha=args.expected_stage1_workflow_sha,
        actual_stage1_workflow_sha=actual_wf_sha,
    )

    sub_meta = extract_submission_comment_meta(str(pr_obj.get("body") or ""))
    rig_source = sub_meta.get("rig_json") or (raw_eval.get("rig_json") if isinstance(raw_eval, Mapping) else {})
    if proof_art is None and isinstance(pr_files, list):
        raw_packet["blast_radius_lines"] = sum(
            int(f.get("additions") or 0) + int(f.get("deletions") or 0)
            for f in pr_files
            if isinstance(f, Mapping)
        )
    proof_v1 = project_proof_packet_v1(raw_packet)
    eval_v1 = project_eval_payload_v1(raw_eval)
    if eval_v1 is not None:
        assert_ranked_attestation_eligible({"eval": eval_v1})
    replay_payload = (
        raw_eval.get("replay")
        if isinstance(raw_eval, Mapping) and isinstance(raw_eval.get("replay"), Mapping)
        else None
    )

    lens_obj: dict[str, Any] | None = None
    lens_raw_bytes: bytes | None = None
    lens_sha256 = ""
    lens_snapshot_arg = str(getattr(args, "lens_snapshot", "") or "").strip()
    generate_lens = bool(getattr(args, "generate_lens", False))
    if lens_snapshot_arg and generate_lens:
        raise ReporterError("Specify either --lens-snapshot or --generate-lens, not both.", code="invalid_lens_options")
    if (lens_snapshot_arg or generate_lens) and proof_v1.get("passed") is not True:
        raise ReporterError(
            "Refusing to attach mission lens snapshot for a failed/unverified Stage-1 proof.",
            code="unverified_lens_rejected",
        )
    if lens_snapshot_arg:
        lens_obj, lens_raw_bytes, lens_sha256 = load_hub_lens_file(lens_snapshot_arg)
    elif generate_lens:
        lens_repo_root = str(getattr(args, "lens_repo_root", ".") or ".").strip() or "."
        lens_id = str(getattr(args, "lens_id", "") or "").strip()
        lens_obj, lens_raw_bytes, lens_sha256 = generate_hub_lens_via_cli(
            lens_repo_root,
            lens_id=lens_id,
        )

    envelope, raw_bytes, digest = build_canonical_attestation(
        swarm_slug=args.swarm_slug or repo,
        repo_full_name=repo,
        github_repo_id=github_repo_id,
        default_branch=default_branch,
        workflow_run_id=stage2_run_id,
        run_attempt=run_attempt,
        runner_environment=runner_env,
        triggering_info=triggering_info,
        pr_info=pr_info,
        proof_v1=proof_v1,
        eval_v1=eval_v1,
        rig_json=rig_source,
        auto_merge_mode=args.auto_merge_mode,
        submission_meta=sub_meta,
        replay_payload=replay_payload,
        lens_payload=lens_obj,
    )
    gz_bytes = gzip_and_cap_envelope(raw_bytes)

    att_path = out_dir / ATTESTATION_FILENAME
    gz_path = out_dir / ENVELOPE_GZIP_FILENAME
    ctx_path = out_dir / "cns-hub-context.json"
    att_path.write_bytes(raw_bytes)
    gz_path.write_bytes(gz_bytes)
    if lens_raw_bytes is not None:
        lens_path = out_dir / LENS_FILENAME
        lens_gz_path = out_dir / LENS_GZIP_FILENAME
        lens_path.write_bytes(lens_raw_bytes)
        lens_gz_path.write_bytes(gzip_lens_snapshot(lens_raw_bytes))
        _set_output("lens-path", str(lens_path))
        _set_output("lens-sha256", lens_sha256)
    ctx_path.write_text(
        json.dumps(
            {
                "repo": repo,
                "swarm_slug": args.swarm_slug or repo,
                "pr_number": pr_info["pr_number"],
                "pr_author_id": pr_info["pr_author_id"],
                "head_sha": pr_info["head_sha"],
                "attestation_sha256": digest,
                "lens_sha256": lens_sha256,
                "pr_files": pr_files,
            },
            sort_keys=True,
        ),
        encoding="utf-8",
    )

    _set_output("attestation-path", str(att_path))
    _set_output("attestation-sha256", digest)
    _set_output("envelope-path", str(gz_path))
    _set_output("pr-number", str(pr_info["pr_number"]))
    _set_output("pr-author-id", str(pr_info["pr_author_id"]))
    _set_output("head-sha", pr_info["head_sha"])
    print(f"Prepared {att_path.name} (sha256={digest}, raw={len(raw_bytes)}B, gz={len(gz_bytes)}B)")
    _ = envelope
    return 0


def _do_submit(args: argparse.Namespace) -> int:
    if str(getattr(args, "batch_manifest", "") or "").strip():
        return _do_submit_batch(args)
    hub_url, hub_origin = resolve_hub_url(args.hub_url, allow_local=args.allow_local_hub)
    audience = resolve_oidc_audience(args.oidc_audience, hub_origin=hub_origin)
    out_dir = Path(args.out_dir).resolve()
    att_path = out_dir / ATTESTATION_FILENAME
    ctx_path = out_dir / "cns-hub-context.json"
    if not att_path.is_file() or not ctx_path.is_file():
        raise ReporterError("Missing prepared attestation/context files; run 'prepare' first.", code="missing_prepared")

    raw_bytes = att_path.read_bytes()
    envelope = json.loads(raw_bytes.decode("utf-8"))
    assert_ranked_attestation_eligible(envelope)
    ctx = json.loads(ctx_path.read_text(encoding="utf-8"))
    gz_bytes = gzip_and_cap_envelope(raw_bytes)

    http_status = 0
    if args.dry_run:
        print(f"DRY RUN: would POST {len(gz_bytes)}B gzipped attestation to {hub_url}/api/v1/attestations (aud={audience})")
    else:
        oidc_jwt = mint_oidc_jwt(audience, allow_local=args.allow_local_hub)
        http_status, resp_body = post_attestation(hub_url, gz_bytes, oidc_jwt, allow_local=args.allow_local_hub)
        if http_status < 200 or http_status >= 300:
            raise ReporterError(
                f"Hub attestation POST failed (HTTP {http_status}): {strip_bidi_and_control(str(resp_body.get('error') or resp_body.get('message') or ''))[:160]}",
                code="hub_post_failed",
            )
        print(f"Posted attestation to Hub (HTTP {http_status}).")
    _set_output("http-status", str(http_status))

    # Optional autonomous CAS squash-merge
    merge_mode = str(args.auto_merge_mode or envelope.get("auto_merge_mode") or "pr_eval_only").strip()
    if merge_mode in ("none", "pr_eval_only"):
        _set_output("auto-merge-result", "skipped:mode_no_merge")
        return 0

    allowed, pause_reason = check_runtime_status_auto_merge_allowed(hub_url, allow_local=args.allow_local_hub)
    if not allowed:
        _set_output("auto-merge-result", f"paused:{pause_reason}")
        print(f"Auto-merge halted fail-closed: {pause_reason}")
        return 0

    repo = str(ctx.get("repo") or "").strip()
    token = str(os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or "").strip()
    if not repo or not token:
        raise ReporterError("Missing GitHub repo/token for auto-merge.", code="missing_github_context")

    api_base = f"https://api.github.com/repos/{repo}"
    gh_headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
    pr_files = ctx.get("pr_files") if isinstance(ctx.get("pr_files"), list) else []
    head_sha = str(envelope.get("head_sha") or "").strip().lower()
    tree_modes: dict[str, dict[str, Any]] | None = None
    check_runs: list[dict[str, Any]] = []
    reviews: list[dict[str, Any]] = []
    if merge_mode == "author_slot_dir":
        tree_modes = _fetch_tree_modes(api_base, head_sha, headers=gh_headers)
    elif merge_mode == "skeptic_verified":
        pr_num = int(envelope["pr_number"])
        st_cr, cr_data, _ = _http_json(f"{api_base}/commits/{head_sha}/check-runs", headers=gh_headers, timeout=15)
        if st_cr == 200 and isinstance(cr_data.get("check_runs"), list):
            check_runs = cr_data["check_runs"]
        reviews = _fetch_paginated_github(f"{api_base}/pulls/{pr_num}/reviews?per_page=100", headers=gh_headers)

    ok_merge, reason = evaluate_auto_merge(
        auto_merge_mode=merge_mode,
        envelope=envelope,
        pr_files=pr_files,
        author_slot_prefix=args.author_slot_prefix,
        tree_modes=tree_modes,
        check_runs=check_runs,
        reviews=reviews,
        trusted_skeptic_source=args.trusted_skeptic_source,
    )
    if not ok_merge:
        _set_output("auto-merge-result", f"denied:{reason}")
        print(f"Auto-merge denied: {reason}")
        return 0

    if args.dry_run:
        _set_output("auto-merge-result", f"dry_run:{reason}")
        print(f"DRY RUN: would CAS squash-merge PR #{envelope['pr_number']} at sha={head_sha}")
        return 0

    m_status, _ = squash_merge_pr_cas(
        api_base,
        int(envelope["pr_number"]),
        head_sha,
        token,
        allow_local=args.allow_local_hub,
    )
    if m_status < 200 or m_status >= 300:
        _set_output("auto-merge-result", f"merge_failed_http_{m_status}")
        raise ReporterError(f"CAS squash-merge failed (HTTP {m_status}).", code="cas_merge_failed")
    _set_output("auto-merge-result", "merged")
    print(f"Merged PR #{envelope['pr_number']} with atomic sha={head_sha}.")
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="SwarmCNS Hub two-stage fork-safe OIDC CI reporter.")
    parser.add_argument("command", choices=("prepare", "submit", "run"))
    parser.add_argument("--out-dir", default=os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), "cns-hub-report"))
    parser.add_argument("--repo", default="")
    parser.add_argument("--swarm-slug", default="")
    parser.add_argument("--hub-url", default="")
    parser.add_argument("--oidc-audience", default="")
    parser.add_argument("--allow-local-hub", action="store_true")
    parser.add_argument("--stage1-workflow-path", default=".github/workflows/cns-hub-eval.yml")
    parser.add_argument("--expected-stage1-workflow-sha", default="")
    parser.add_argument("--proof-artifact-name", default="cns-proof-packet")
    parser.add_argument("--eval-artifact-name", default="cns-hub-eval")
    parser.add_argument("--auto-merge-mode", default="pr_eval_only", choices=sorted(AUTO_MERGE_MODES))
    parser.add_argument("--author-slot-prefix", default="bots/u")
    parser.add_argument("--trusted-skeptic-source", default="")
    parser.add_argument("--protected-paths", default="")
    parser.add_argument("--batch-manifest", default="")
    parser.add_argument("--generate-lens", action="store_true")
    parser.add_argument("--lens-id", default="")
    parser.add_argument("--lens-snapshot", default="")
    parser.add_argument("--lens-repo-root", default=".")
    parser.add_argument("--dry-run", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "prepare":
            return _do_prepare(args)
        if args.command == "submit":
            return _do_submit(args)
        rc = _do_prepare(args)
        if rc != 0:
            return rc
        return _do_submit(args)
    except ReporterError as exc:
        print(f"ERROR [{exc.code}]: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
