# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Client-side encrypted S3/R2 off-host replica & checkpoint sync for SwarmCNS.

Pure Python 3.9+ stdlib + sibling SwarmCNS modules (optional ``age`` CLI when
installed). Zero top-level network imports, zero top-level ``sqlite3`` imports,
zero raw file IO calls (local bundle & checkpoint persistence routes strictly
through ``cns_storage_git.GitPlainStore``), zero ``shell=True``, and zero
plaintext secret persistence or logging.

Capabilities:
  - Deterministic portable repository + optional ``.cns-local/`` checkpoint
    bundle creation (``build_replica_bundle``) using ``git bundle create --all``.
  - Strict ``PRIV-06`` fail-closed filtering: ``local_private`` artifacts and
    local checkpoints are NEVER bundled unless client-side encryption is enabled
    with a configured recipient or passphrase/key.
  - Client-side authenticated encryption (``encrypt_bundle_bytes`` /
    ``decrypt_bundle_bytes``):
      * ``stdlib-aead`` (default, zero external deps): PBKDF2-HMAC-SHA256 +
        domain-separated HMAC-SHA256 subkeys + HMAC-SHA256 counter-mode stream +
        Encrypt-then-MAC HMAC-SHA256 with random 128-bit salt/nonce and magic
        header ``CNSREP1\\n``. Constant-time MAC verification runs BEFORE
        decryption.
      * ``age``: optional ``age`` CLI using public-key recipient(s) on encrypt
        and identity file on decrypt (never passes secrets on argv).
  - S3/R2-compatible AWS Signature Version 4 signing (``build_sigv4_headers``)
    and SSRF-guarded lazy HTTPS operations (``s3_put_object``, ``s3_get_object``,
    ``s3_head_object``, ``s3_list_objects``) routed through
    ``cns_webhooks._PinnedSSRFHTTPSHandler`` (zero bare ``urlopen``).
  - Air-gapped local file/directory target support (``--bundle-out`` /
    ``file://``) and non-destructive ``restore_replica_bundle`` (verifies
    SHA-256 + MAC + member hashes before writing; never deletes existing files).
  - Declarative ``replica:`` config section in ``cns/cns_repo_config.yaml`` and
    CLI hooks ``register_replica_subparser(sub)`` / ``cmd_replica(args)``.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
import dataclasses
from datetime import datetime, timezone
import gzip
import hashlib
import hmac
import io
import json
import logging
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
from typing import Any

if __package__:
    from . import cns_config
    from . import cns_privacy
    from . import cns_secret_patterns
    from . import cns_storage
    from . import cns_storage_git
else:  # pragma: no cover - direct framework/ import path
    import cns_config  # type: ignore[no-redef]
    import cns_privacy  # type: ignore[no-redef]
    import cns_secret_patterns  # type: ignore[no-redef]
    import cns_storage  # type: ignore[no-redef]
    import cns_storage_git  # type: ignore[no-redef]

_LOGGER = logging.getLogger(__name__)


SCHEMA_VERSION: int = 1
BUNDLE_FORMAT: str = "cns-replica-bundle/v1"
MANIFEST_FILENAME: str = "manifest.json"
GIT_BUNDLE_FILENAME: str = "repo.bundle"

AEAD_MAGIC: bytes = b"CNSREP1\n"
AEAD_VERSION: int = 1
AEAD_CIPHER_ID: int = 1
DEFAULT_PBKDF2_ITERATIONS_FALLBACK: int = 210_000
DEFAULT_PBKDF2_ITERATIONS: int = DEFAULT_PBKDF2_ITERATIONS_FALLBACK
MIN_PBKDF2_ITERATIONS: int = 1_000
MAX_PBKDF2_ITERATIONS: int = 2_000_000
DEFAULT_GIT_TIMEOUT_S_FALLBACK: int = 120
DEFAULT_AGE_TIMEOUT_S_FALLBACK: int = 60
DEFAULT_S3_MAX_RETRIES_FALLBACK: int = 3
DEFAULT_S3_RETRY_BACKOFF_S_FALLBACK: float = 0.25
_RETRYABLE_HTTP_STATUSES: frozenset[int] = frozenset({429, 502, 503, 504})
AEAD_SALT_LEN: int = 16
AEAD_NONCE_LEN: int = 16
AEAD_TAG_LEN: int = 32
AEAD_HEADER_LEN: int = len(AEAD_MAGIC) + 1 + 1 + 4 + AEAD_SALT_LEN + AEAD_NONCE_LEN + 8  # 54 bytes
AGE_HEADER_PREFIX: bytes = b"age-encryption.org/v1"

DEFAULT_CIPHER: str = "stdlib-aead"
SUPPORTED_CIPHERS: tuple[str, ...] = ("stdlib-aead", "age", "none")

DEFAULT_REGION: str = "auto"
DEFAULT_PREFIX: str = "cns-replicas"
DEFAULT_ACCESS_KEY_ENV: str = "AWS_ACCESS_KEY_ID"
DEFAULT_SECRET_KEY_ENV: str = "AWS_SECRET_ACCESS_KEY"
DEFAULT_SESSION_TOKEN_ENV: str = "AWS_SESSION_TOKEN"
DEFAULT_PASSPHRASE_ENV: str = "CNS_REPLICA_PASSPHRASE"
DEFAULT_AGE_IDENTITY_ENV: str = "CNS_REPLICA_AGE_IDENTITY"
DEFAULT_TIMEOUT_SECONDS_FALLBACK: float = 30.0
DEFAULT_TIMEOUT_SECONDS: float = DEFAULT_TIMEOUT_SECONDS_FALLBACK
MIN_TIMEOUT_SECONDS: float = 1.0
MAX_TIMEOUT_SECONDS: float = 120.0
MAX_REDIRECTS: int = 3

# Separate replica bundle ceiling from GitPlainStore's 16 MiB Markdown cap.
DEFAULT_MAX_BUNDLE_BYTES_FALLBACK: int = 256 * 1024 * 1024  # 256 MiB
MAX_BUNDLE_BYTES: int = DEFAULT_MAX_BUNDLE_BYTES_FALLBACK
MAX_MANIFEST_BYTES: int = 4 * 1024 * 1024
MAX_ARCHIVE_MEMBERS: int = 10_000
MAX_LIST_KEYS: int = 1_000
MAX_LOCAL_CHECKPOINT_FILES: int = 5_000

_FORBIDDEN_CONFIG_SECRET_KEYS: frozenset[str] = frozenset({
    "access_key",
    "secret_key",
    "aws_secret_access_key",
    "aws_access_key_id",
    "session_token",
    "passphrase",
    "password",
    "private_key",
    "age_identity",
    "identity_key",
})

_LOCAL_PRIVATE_PREFIXES: tuple[str, ...] = (
    ".cns-local/",
    ".eos-local/",
    "internal/private/",
    "internal/founder-private/",
)

_EXCLUDED_CHECKPOINT_DIR_SEGMENTS: frozenset[str] = frozenset({
    "vault",
    "private",
    "secrets",
    "tokens",
})

_EXCLUDED_CHECKPOINT_FILENAMES: frozenset[str] = frozenset({
    "mcp_http_tokens.json",
    "a2a_tokens.json",
    "webhooks.yaml",
    "credentials.json",
    "credentials.yaml",
    "replica_keys.json",
    "replica_keys.yaml",
    "age_identity.txt",
    "identity.txt",
    "storage_scopes.json",
    "policy.json",
    "action_approvals.json",
    "privacy_policy.yaml",
    "privacy_policy.yml",
    "models.json",
})

_EXCLUDED_CHECKPOINT_SUFFIXES: tuple[str, ...] = (
    ".key",
    ".pem",
    ".p12",
    ".pfx",
    ".agekey",
    ".lock",
    ".tmp",
    ".sqlite-wal",
    ".sqlite-shm",
)

_EXCLUDED_CHECKPOINT_SUBSTRINGS: tuple[str, ...] = (
    "passphrase",
    "secret",
    "credential",
    "token",
    "action_approvals",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
)

_LOOPBACK_HOSTNAMES: frozenset[str] = frozenset({
    "localhost",
    "localhost.localdomain",
    "ip6-localhost",
    "ip6-loopback",
})

_BUCKET_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
_SAFE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_SENSITIVE_REDIRECT_HEADERS: frozenset[str] = frozenset({
    "authorization",
    "cookie",
    "x-amz-security-token",
    "x-amz-content-sha256",
    "x-amz-date",
    "x-api-key",
})


class ReplicaError(RuntimeError):
    """Base error for SwarmCNS replica operations."""


class ReplicaConfigError(ReplicaError, ValueError):
    """Raised when replica configuration or credentials are missing/invalid."""


class ReplicaPrivacyError(ReplicaError, PermissionError):
    """Raised when a replica operation would violate PRIV-06 boundaries."""


class ReplicaCryptoError(ReplicaError, ValueError):
    """Raised on encryption, decryption, cipher, or MAC verification failure."""


class ReplicaSSRFError(ReplicaError, ValueError):
    """Raised when a replica endpoint URL violates HTTPS or SSRF rules."""


class ReplicaIntegrityError(ReplicaError, ValueError):
    """Raised when bundle SHA-256, manifest, or archive member checks fail."""


class ReplicaHTTPError(ReplicaError):
    """Raised when an S3/R2 HTTP request returns an error status."""

    def __init__(self, status_code: int, message: str, *, body: str = "") -> None:
        super().__init__(message)
        self.status_code = int(status_code)
        self.body = body


# ---------------------------------------------------------------------------
# Internal helpers (Storage SPI, redaction, timestamps)
# ---------------------------------------------------------------------------

def _utc_now_iso(now: datetime | None = None) -> str:
    dt = now if now is not None else datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _clamp_timeout(raw: Any) -> float:
    if raw is None or isinstance(raw, bool):
        return DEFAULT_TIMEOUT_SECONDS
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT_SECONDS
    if val != val:  # NaN
        return DEFAULT_TIMEOUT_SECONDS
    return max(MIN_TIMEOUT_SECONDS, min(MAX_TIMEOUT_SECONDS, val))


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _redact_url(url: str) -> str:
    import urllib.parse  # noqa: PLC0415

    try:
        parsed = urllib.parse.urlsplit(str(url or ""))
        if not parsed.scheme or not parsed.netloc:
            return "<invalid-url>"
        host = parsed.hostname or ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        netloc = f"{host}:{parsed.port}" if parsed.port else host
        return f"{parsed.scheme.lower()}://{netloc}/<redacted>"
    except ValueError:
        return "<invalid-url>"


def _sanitize_error_text(exc: BaseException, raw_url: str, *, secrets: Sequence[str] = ()) -> str:
    msg = str(exc) or type(exc).__name__
    if raw_url:
        msg = msg.replace(raw_url, _redact_url(raw_url))
    for sec in secrets:
        if sec and len(sec) >= 4:
            msg = msg.replace(sec, "<redacted>")
    return msg


def _spi_store(
    root: Path,
    *,
    default_scope: str,
    max_artifact_bytes: int | None = None,
) -> cns_storage_git.GitPlainStore:
    store = cns_storage_git.GitPlainStore(
        root.expanduser().resolve(),
        default_scope=default_scope,
    )
    if max_artifact_bytes is not None and max_artifact_bytes > store._caps.max_artifact_bytes:  # noqa: SLF001
        store._caps = dataclasses.replace(  # noqa: SLF001
            store._caps,
            max_artifact_bytes=int(max_artifact_bytes),
        )
    return store


def _spi_read_bytes(
    path: Path,
    *,
    base_dir: Path | None = None,
    max_bytes: int = MAX_BUNDLE_BYTES,
) -> bytes:
    target = path.expanduser()
    if target.is_symlink():
        raise ReplicaError(f"Refusing symlinked input path: {path}")
    resolved = target.resolve()
    root = base_dir.expanduser().resolve() if base_dir is not None else resolved.parent
    store = _spi_store(
        root,
        default_scope=cns_storage.SCOPE_LOCAL_PRIVATE,
        max_artifact_bytes=max_bytes + 1,
    )
    data, truncated = store.read_local_path_bounded(
        resolved,
        viewer=cns_storage.ViewerContext.local_cli(),
        max_bytes=max_bytes + 1,
    )
    if truncated or len(data) > max_bytes:
        raise ReplicaError(f"Artifact exceeds max_bytes={max_bytes}: {resolved.name}")
    return data


def _spi_write_bytes(
    path: Path,
    data: bytes,
    *,
    base_dir: Path | None = None,
    scope_id: str = cns_storage.SCOPE_LOCAL_PRIVATE,
    mode: int = 0o600,
    overwrite: bool = True,
    max_bytes: int = MAX_BUNDLE_BYTES,
) -> cns_storage.WriteResult:
    if len(data) > max_bytes:
        raise ReplicaError(
            f"Bundle size ({len(data)} bytes) exceeds max_bytes={max_bytes}"
        )
    target = path.expanduser()
    if target.is_symlink():
        raise ReplicaError(f"Refusing symlinked output path: {path}")
    if base_dir is not None:
        root = base_dir.expanduser().resolve()
        try:
            rel = target.resolve().relative_to(root)
        except ValueError as exc:
            raise ReplicaError(f"Output path escapes base directory: {path}") from exc
        logical_key = rel.as_posix()
        default_scope = cns_storage.SCOPE_LOCAL_PRIVATE if scope_id == cns_storage.SCOPE_LOCAL_PRIVATE else cns_storage.SCOPE_PUBLIC
    else:
        resolved = target.resolve()
        root = resolved.parent
        logical_key = resolved.name
        # Align default_scope with scope_id so writing outside a repo does not
        # emit a stray .cns-local/storage_scopes.json sidecar file.
        default_scope = scope_id
    cns_storage.validate_logical_key(logical_key)
    root.mkdir(parents=True, exist_ok=True)
    store = _spi_store(root, default_scope=default_scope, max_artifact_bytes=max_bytes)
    ref = cns_storage.ObjRef(
        backend=cns_storage.DEFAULT_BACKEND,
        mount=cns_storage.DEFAULT_MOUNT,
        logical_key=logical_key,
    )
    expected: cns_storage.ExpectedVersion = (
        cns_storage.UNCONDITIONAL if overwrite else cns_storage.CREATE_IF_ABSENT
    )
    return store.write_cas(
        ref,
        data,
        expected_version=expected,
        scope_id=scope_id,
        mode=mode,
    )


def _normalize_repo_rel(raw_path: str) -> str:
    clean = str(raw_path or "").replace("\\", "/").strip()
    if not clean or "\x00" in clean or clean.startswith("/"):
        raise ReplicaIntegrityError(f"Unsafe archive member path: {raw_path!r}")
    parts = PurePosixPath(clean).parts
    if not parts or any(part in ("", ".", "..") for part in parts):
        raise ReplicaIntegrityError(f"Traversal/invalid archive member path: {raw_path!r}")
    return PurePosixPath(*parts).as_posix()


def _is_local_private_rel(rel_posix: str) -> bool:
    norm = rel_posix.replace("\\", "/").lstrip("./")
    return any(norm.startswith(prefix) or norm == prefix.rstrip("/") for prefix in _LOCAL_PRIVATE_PREFIXES)


def _is_excluded_checkpoint_file(rel_posix: str) -> bool:
    """Return True if full relative path violates checkpoint allow/deny boundaries."""
    lower = rel_posix.replace("\\", "/").lstrip("./").lower()
    parts = PurePosixPath(lower).parts
    if not parts:
        return True
    dir_parts = parts[:-1]
    if any(seg in _EXCLUDED_CHECKPOINT_DIR_SEGMENTS for seg in dir_parts):
        return True
    name = parts[-1]
    if name in _EXCLUDED_CHECKPOINT_FILENAMES:
        return True
    if name == ".env" or name.startswith(".env."):
        return True
    if any(name.endswith(suf) for suf in _EXCLUDED_CHECKPOINT_SUFFIXES):
        return True
    if any(tok in name for tok in _EXCLUDED_CHECKPOINT_SUBSTRINGS):
        return True
    return False


def _has_raw_secret_bytes(data: bytes) -> bool:
    """Return True if ``data`` appears to contain a raw credential pattern."""
    if not data:
        return False
    text = data.decode("utf-8", errors="ignore")
    if not text:
        return False
    return bool(cns_secret_patterns.has_raw_credential(text))


def _posture_to_scope(posture: str) -> str:
    norm = str(posture or "").strip().lower()
    if norm == "public":
        return cns_storage.SCOPE_PUBLIC
    if norm == "local_only":
        return cns_storage.SCOPE_LOCAL_PRIVATE
    if norm in ("private_team", "private_may_publish"):
        return cns_storage.SCOPE_REPO_PRIVATE
    return cns_storage.SCOPE_REPO_PRIVATE


# ---------------------------------------------------------------------------
# Declarative config (cns/cns_repo_config.yaml -> replica:)
# ---------------------------------------------------------------------------

def load_replica_config(
    repo_root: Path | str,
    *,
    overrides: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Load the declarative ``replica:`` config block without secrets."""
    root = Path(repo_root).expanduser().resolve()
    full_cfg = cns_config.load_repo_config(repo_root=root)
    raw_replica = full_cfg.get("replica") if isinstance(full_cfg, dict) else None
    if raw_replica is None:
        raw_map: dict[str, Any] = {}
    elif isinstance(raw_replica, Mapping):
        raw_map = dict(raw_replica)
    else:
        raise ReplicaConfigError(
            f"replica config in cns_repo_config.yaml must be a mapping, got {type(raw_replica).__name__}"
        )

    for key in raw_map:
        if str(key).strip().lower() in _FORBIDDEN_CONFIG_SECRET_KEYS:
            raise ReplicaConfigError(
                f"Refusing secret key {key!r} inside tracked cns_repo_config.yaml; "
                "use *_env environment variable references instead"
            )

    if overrides:
        for k, v in overrides.items():
            if v is not None:
                raw_map[k] = v

    cipher = str(raw_map.get("cipher") or DEFAULT_CIPHER).strip().lower()
    if cipher not in SUPPORTED_CIPHERS:
        raise ReplicaConfigError(
            f"Unsupported replica cipher {cipher!r}; expected one of {SUPPORTED_CIPHERS}"
        )

    raw_recipients = raw_map.get("age_recipients")
    recipients: list[str] = []
    if isinstance(raw_recipients, (list, tuple)):
        recipients = [str(r).strip() for r in raw_recipients if str(r).strip()]
    single_recipient = str(raw_map.get("age_recipient") or "").strip()
    if single_recipient and single_recipient not in recipients:
        recipients.insert(0, single_recipient)

    repo_id = str(raw_map.get("repo_id") or full_cfg.get("repo_id") or root.name).strip() or "repo"
    privacy_cfg = full_cfg.get("privacy") if isinstance(full_cfg.get("privacy"), Mapping) else {}
    repo_posture = str(privacy_cfg.get("repo_posture") or "unknown").strip()
    repo_posture_pinned = False
    repo_posture_pin_ok = False
    repo_posture_pin_reason = "unverified"
    try:
        policy = cns_privacy.load_privacy_policy(root)
        pol_posture = str(policy.get("repo_posture") or "").strip()
        if pol_posture and pol_posture != "unknown":
            repo_posture = pol_posture
        pin_res = cns_privacy.verify_repo_privacy_pin(root, policy=policy)
        repo_posture_pin_ok = bool(pin_res.get("ok", False))
        repo_posture_pinned = bool(pin_res.get("pinned", False)) and repo_posture_pin_ok
        repo_posture_pin_reason = str(pin_res.get("reason") or ("pinned" if repo_posture_pinned else "unpinned"))
    except Exception as exc:  # noqa: BLE001
        repo_posture_pin_ok = False
        repo_posture_pinned = False
        repo_posture_pin_reason = f"privacy_policy_error:{type(exc).__name__}"

    raw_max_bundle = raw_map.get("max_bundle_bytes")
    max_bundle_bytes = (
        int(raw_max_bundle)
        if isinstance(raw_max_bundle, int) and not isinstance(raw_max_bundle, bool) and raw_max_bundle > 0
        else DEFAULT_MAX_BUNDLE_BYTES_FALLBACK
    )
    raw_pbkdf2 = raw_map.get("pbkdf2_iterations")
    pbkdf2_iterations = (
        max(MIN_PBKDF2_ITERATIONS, min(MAX_PBKDF2_ITERATIONS, int(raw_pbkdf2)))
        if isinstance(raw_pbkdf2, int) and not isinstance(raw_pbkdf2, bool)
        else DEFAULT_PBKDF2_ITERATIONS_FALLBACK
    )
    raw_git_to = raw_map.get("git_timeout_s")
    git_timeout_s = (
        max(5, int(raw_git_to))
        if isinstance(raw_git_to, (int, float)) and not isinstance(raw_git_to, bool) and raw_git_to > 0
        else DEFAULT_GIT_TIMEOUT_S_FALLBACK
    )
    raw_age_to = raw_map.get("age_timeout_s")
    age_timeout_s = (
        max(5, int(raw_age_to))
        if isinstance(raw_age_to, (int, float)) and not isinstance(raw_age_to, bool) and raw_age_to > 0
        else DEFAULT_AGE_TIMEOUT_S_FALLBACK
    )
    raw_retries = raw_map.get("s3_max_retries")
    s3_max_retries = (
        max(0, min(10, int(raw_retries)))
        if isinstance(raw_retries, int) and not isinstance(raw_retries, bool)
        else DEFAULT_S3_MAX_RETRIES_FALLBACK
    )
    raw_backoff = raw_map.get("s3_retry_backoff_s")
    s3_retry_backoff_s = (
        max(0.0, min(10.0, float(raw_backoff)))
        if isinstance(raw_backoff, (int, float)) and not isinstance(raw_backoff, bool)
        else DEFAULT_S3_RETRY_BACKOFF_S_FALLBACK
    )

    return {
        "repo_id": repo_id,
        "repo_posture": repo_posture,
        "repo_posture_pinned": repo_posture_pinned,
        "repo_posture_pin_ok": repo_posture_pin_ok,
        "repo_posture_pin_reason": repo_posture_pin_reason,
        "endpoint": str(raw_map.get("endpoint") or "").strip(),
        "bucket": str(raw_map.get("bucket") or "").strip(),
        "region": str(raw_map.get("region") or DEFAULT_REGION).strip() or DEFAULT_REGION,
        "prefix": str(raw_map.get("prefix") or DEFAULT_PREFIX).strip().strip("/"),
        "cipher": cipher,
        "access_key_env": str(raw_map.get("access_key_env") or DEFAULT_ACCESS_KEY_ENV).strip(),
        "secret_key_env": str(raw_map.get("secret_key_env") or DEFAULT_SECRET_KEY_ENV).strip(),
        "session_token_env": str(raw_map.get("session_token_env") or DEFAULT_SESSION_TOKEN_ENV).strip(),
        "passphrase_env": str(raw_map.get("passphrase_env") or DEFAULT_PASSPHRASE_ENV).strip(),
        "age_recipients": recipients,
        "age_recipient_file": str(raw_map.get("age_recipient_file") or "").strip(),
        "age_identity_file": str(raw_map.get("age_identity_file") or "").strip(),
        "age_identity_env": str(raw_map.get("age_identity_env") or DEFAULT_AGE_IDENTITY_ENV).strip(),
        "include_local_checkpoints": bool(raw_map.get("include_local_checkpoints", False)),
        "allow_local_endpoint": bool(raw_map.get("allow_local_endpoint", False)),
        "path_style": bool(raw_map.get("path_style", True)),
        "timeout_seconds": _clamp_timeout(raw_map.get("timeout_seconds")),
        "max_bundle_bytes": max_bundle_bytes,
        "pbkdf2_iterations": pbkdf2_iterations,
        "git_timeout_s": git_timeout_s,
        "age_timeout_s": age_timeout_s,
        "s3_max_retries": s3_max_retries,
        "s3_retry_backoff_s": s3_retry_backoff_s,
    }


def _resolve_env_secret(env_var_name: str, *, env: Mapping[str, str] | None = None) -> str:
    clean_name = str(env_var_name or "").strip()
    if not clean_name:
        return ""
    src = env if env is not None else os.environ
    return str(src.get(clean_name, ""))


# ---------------------------------------------------------------------------
# Client-side authenticated encryption (stdlib-aead & optional age CLI)
# ---------------------------------------------------------------------------

def detect_bundle_cipher(data: bytes) -> str | None:
    """Return ``'stdlib-aead'``, ``'age'``, or ``None`` if plaintext/unrecognized."""
    if not isinstance(data, (bytes, bytearray)):
        return None
    raw = bytes(data)
    if raw.startswith(AEAD_MAGIC):
        return "stdlib-aead"
    if raw.startswith(AGE_HEADER_PREFIX):
        return "age"
    return None


def is_encrypted_bundle(data: bytes) -> bool:
    """Return True when ``data`` carries a recognized encrypted bundle envelope."""
    return detect_bundle_cipher(data) is not None


def _derive_aead_subkeys(
    passphrase_bytes: bytes,
    salt: bytes,
    iterations: int,
) -> tuple[bytes, bytes]:
    master = hashlib.pbkdf2_hmac("sha256", passphrase_bytes, salt, iterations, dklen=32)
    enc_key = hmac.new(master, b"cns-replica-enc-v1\x01", hashlib.sha256).digest()
    mac_key = hmac.new(master, b"cns-replica-mac-v1\x01", hashlib.sha256).digest()
    return enc_key, mac_key


def _sha256_ctr_xor(enc_key: bytes, nonce: bytes, data: bytes) -> bytes:
    """Stream XOR using HMAC-SHA256(enc_key, nonce || uint64_be(counter))."""
    out = bytearray(len(data))
    mv = memoryview(data)
    block_idx = 0
    offset = 0
    total = len(data)
    while offset < total:
        keystream = hmac.new(
            enc_key,
            nonce + block_idx.to_bytes(8, "big"),
            hashlib.sha256,
        ).digest()
        chunk_len = min(32, total - offset)
        for i in range(chunk_len):
            out[offset + i] = mv[offset + i] ^ keystream[i]
        offset += chunk_len
        block_idx += 1
    return bytes(out)


def _compute_aead_tag(mac_key: bytes, header: bytes, ciphertext: bytes, aad: bytes) -> bytes:
    mac = hmac.new(mac_key, digestmod=hashlib.sha256)
    mac.update(header)
    if aad:
        mac.update(len(aad).to_bytes(4, "big"))
        mac.update(aad)
    else:
        mac.update(b"\x00\x00\x00\x00")
    mac.update(ciphertext)
    return mac.digest()


def _encrypt_stdlib_aead(
    plaintext: bytes,
    passphrase: str | bytes,
    *,
    iterations: int = DEFAULT_PBKDF2_ITERATIONS,
    aad: bytes = b"",
) -> bytes:
    if isinstance(passphrase, str):
        key_bytes = passphrase.encode("utf-8")
    elif isinstance(passphrase, (bytes, bytearray)):
        key_bytes = bytes(passphrase)
    else:
        raise ReplicaCryptoError("Passphrase/key must be str or bytes")
    if not key_bytes:
        raise ReplicaCryptoError("Passphrase/key must not be empty")
    if not isinstance(iterations, int) or isinstance(iterations, bool):
        raise ReplicaCryptoError("PBKDF2 iterations must be an integer")
    if not (MIN_PBKDF2_ITERATIONS <= iterations <= MAX_PBKDF2_ITERATIONS):
        raise ReplicaCryptoError(
            f"PBKDF2 iterations must be in [{MIN_PBKDF2_ITERATIONS}, {MAX_PBKDF2_ITERATIONS}]"
        )

    salt = os.urandom(AEAD_SALT_LEN)
    nonce = os.urandom(AEAD_NONCE_LEN)
    enc_key, mac_key = _derive_aead_subkeys(key_bytes, salt, iterations)
    ciphertext = _sha256_ctr_xor(enc_key, nonce, plaintext)
    header = (
        AEAD_MAGIC
        + bytes([AEAD_VERSION, AEAD_CIPHER_ID])
        + iterations.to_bytes(4, "big")
        + salt
        + nonce
        + len(plaintext).to_bytes(8, "big")
    )
    tag = _compute_aead_tag(mac_key, header, ciphertext, aad)
    return header + ciphertext + tag


def _decrypt_stdlib_aead(
    blob: bytes,
    passphrase: str | bytes,
    *,
    aad: bytes = b"",
) -> bytes:
    if isinstance(passphrase, str):
        key_bytes = passphrase.encode("utf-8")
    elif isinstance(passphrase, (bytes, bytearray)):
        key_bytes = bytes(passphrase)
    else:
        raise ReplicaCryptoError("Passphrase/key must be str or bytes")
    if not key_bytes:
        raise ReplicaCryptoError("Passphrase/key must not be empty")

    min_len = AEAD_HEADER_LEN + AEAD_TAG_LEN
    if len(blob) < min_len:
        raise ReplicaCryptoError("Encrypted bundle is truncated or malformed")
    if not blob.startswith(AEAD_MAGIC):
        raise ReplicaCryptoError("Encrypted bundle has invalid magic header")

    idx = len(AEAD_MAGIC)
    version = blob[idx]
    cipher_id = blob[idx + 1]
    if version != AEAD_VERSION or cipher_id != AEAD_CIPHER_ID:
        raise ReplicaCryptoError(
            f"Unsupported CNSREP envelope version={version} cipher_id={cipher_id}"
        )
    iterations = int.from_bytes(blob[idx + 2 : idx + 6], "big")
    if not (MIN_PBKDF2_ITERATIONS <= iterations <= MAX_PBKDF2_ITERATIONS):
        raise ReplicaCryptoError("Encrypted bundle specifies out-of-range PBKDF2 iterations")

    salt = blob[idx + 6 : idx + 6 + AEAD_SALT_LEN]
    nonce = blob[idx + 6 + AEAD_SALT_LEN : idx + 6 + AEAD_SALT_LEN + AEAD_NONCE_LEN]
    pt_len = int.from_bytes(blob[AEAD_HEADER_LEN - 8 : AEAD_HEADER_LEN], "big")
    expected_total = AEAD_HEADER_LEN + pt_len + AEAD_TAG_LEN
    if len(blob) != expected_total:
        raise ReplicaCryptoError("Encrypted bundle length mismatch (truncated or trailing bytes)")

    header = blob[:AEAD_HEADER_LEN]
    ciphertext = blob[AEAD_HEADER_LEN : AEAD_HEADER_LEN + pt_len]
    tag = blob[AEAD_HEADER_LEN + pt_len :]

    enc_key, mac_key = _derive_aead_subkeys(key_bytes, salt, iterations)
    expected_tag = _compute_aead_tag(mac_key, header, ciphertext, aad)
    if not hmac.compare_digest(expected_tag, tag):
        raise ReplicaCryptoError(
            "MAC verification failed: bundle is corrupted, tampered, or key is incorrect"
        )
    return _sha256_ctr_xor(enc_key, nonce, ciphertext)


def age_cli_available() -> bool:
    """Return True if the ``age`` CLI binary is installed on PATH."""
    return shutil.which("age") is not None


def _encrypt_age(
    plaintext: bytes,
    *,
    recipients: Sequence[str] = (),
    recipient_file: str | Path | None = None,
    timeout: int = DEFAULT_AGE_TIMEOUT_S_FALLBACK,
) -> bytes:
    age_bin = shutil.which("age")
    if not age_bin:
        raise ReplicaCryptoError(
            "age CLI is not installed on PATH; install age or use --cipher stdlib-aead"
        )
    cmd: list[str] = [age_bin, "--encrypt"]
    clean_recipients = [str(r).strip() for r in recipients if str(r).strip()]
    for rcpt in clean_recipients:
        cmd.extend(["-r", rcpt])
    if recipient_file:
        rpath = Path(recipient_file).expanduser()
        if rpath.is_symlink() or not rpath.is_file():
            raise ReplicaCryptoError(f"Invalid age recipient file: {recipient_file}")
        cmd.extend(["-R", str(rpath)])
    if not clean_recipients and not recipient_file:
        raise ReplicaCryptoError("age encryption requires at least one recipient or recipient_file")

    proc = subprocess.run(
        cmd,
        input=plaintext,
        capture_output=True,
        shell=False,
        check=False,
        timeout=timeout,
    )
    if proc.returncode != 0:
        stderr_txt = proc.stderr.decode("utf-8", errors="replace").strip()
        raise ReplicaCryptoError(f"age encryption failed (rc={proc.returncode}): {stderr_txt}")
    return proc.stdout


def _decrypt_age(
    ciphertext: bytes,
    *,
    identity_file: str | Path | None = None,
    timeout: int = DEFAULT_AGE_TIMEOUT_S_FALLBACK,
) -> bytes:
    age_bin = shutil.which("age")
    if not age_bin:
        raise ReplicaCryptoError(
            "age CLI is not installed on PATH; cannot decrypt age-encrypted bundle"
        )
    if not identity_file:
        raise ReplicaCryptoError("age decryption requires an identity_file")
    ipath = Path(identity_file).expanduser()
    if ipath.is_symlink() or not ipath.is_file():
        raise ReplicaCryptoError(f"Invalid age identity file: {identity_file}")
    proc = subprocess.run(
        [age_bin, "--decrypt", "-i", str(ipath)],
        input=ciphertext,
        capture_output=True,
        shell=False,
        check=False,
        timeout=timeout,
    )
    if proc.returncode != 0:
        stderr_txt = proc.stderr.decode("utf-8", errors="replace").strip()
        raise ReplicaCryptoError(f"age decryption failed (rc={proc.returncode}): {stderr_txt}")
    return proc.stdout


def encrypt_bundle_bytes(
    plaintext: bytes,
    *,
    cipher: str = DEFAULT_CIPHER,
    passphrase: str | bytes | None = None,
    recipient: str | None = None,
    recipients: Sequence[str] = (),
    recipient_file: str | Path | None = None,
    iterations: int = DEFAULT_PBKDF2_ITERATIONS,
    age_timeout_s: int = DEFAULT_AGE_TIMEOUT_S_FALLBACK,
    aad: bytes = b"",
) -> bytes:
    """Encrypt replica bundle bytes using ``stdlib-aead`` or ``age``."""
    eff_cipher = str(cipher or DEFAULT_CIPHER).strip().lower()
    if eff_cipher == "stdlib-aead":
        if passphrase is None:
            raise ReplicaCryptoError("stdlib-aead encryption requires a passphrase/key")
        return _encrypt_stdlib_aead(plaintext, passphrase, iterations=iterations, aad=aad)
    if eff_cipher == "age":
        all_rcpts = list(recipients)
        if recipient and str(recipient).strip() not in all_rcpts:
            all_rcpts.insert(0, str(recipient).strip())
        return _encrypt_age(
            plaintext,
            recipients=all_rcpts,
            recipient_file=recipient_file,
            timeout=age_timeout_s,
        )
    raise ReplicaCryptoError(f"Unsupported encryption cipher {cipher!r}; expected 'stdlib-aead' or 'age'")


def decrypt_bundle_bytes(
    ciphertext: bytes,
    *,
    cipher: str | None = None,
    passphrase: str | bytes | None = None,
    identity_file: str | Path | None = None,
    age_timeout_s: int = DEFAULT_AGE_TIMEOUT_S_FALLBACK,
    aad: bytes = b"",
) -> bytes:
    """Decrypt replica bundle bytes after authenticating the envelope."""
    detected = detect_bundle_cipher(ciphertext)
    eff_cipher = str(cipher).strip().lower() if cipher else (detected or "")
    if not eff_cipher:
        raise ReplicaCryptoError("Unable to detect encrypted bundle cipher")
    if eff_cipher == "stdlib-aead":
        if passphrase is None:
            raise ReplicaCryptoError("stdlib-aead decryption requires a passphrase/key")
        return _decrypt_stdlib_aead(ciphertext, passphrase, aad=aad)
    if eff_cipher == "age":
        return _decrypt_age(ciphertext, identity_file=identity_file, timeout=age_timeout_s)
    raise ReplicaCryptoError(f"Unsupported decryption cipher {eff_cipher!r}")


# ---------------------------------------------------------------------------
# Deterministic portable bundle builder (PRIV-06 enforced)
# ---------------------------------------------------------------------------

def _run_git(repo_root: Path, args: Sequence[str], *, timeout: int = 60) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(repo_root), *args],
        capture_output=True,
        shell=False,
        check=False,
        timeout=timeout,
    )


def _list_bundle_refs(repo_root: Path, *, timeout: int = 15) -> list[str]:
    """Enumerate explicit refspecs excluding ``refs/stash`` and local-only CNS/EOS prefixes."""
    proc = _run_git(repo_root, ["for-each-ref", "--format=%(refname)"], timeout=timeout)
    if proc.returncode != 0:
        stderr = proc.stderr.decode("utf-8", errors="replace").strip()
        raise ReplicaError(f"git for-each-ref failed (rc={proc.returncode}): {stderr}")
    local_only_prefixes = tuple(cns_privacy._LOCAL_ONLY_CNS_REF_PREFIXES)  # noqa: SLF001
    refs: list[str] = []
    for raw_line in proc.stdout.decode("utf-8", errors="replace").splitlines():
        ref = raw_line.strip()
        if not ref:
            continue
        if ref == "refs/stash" or ref.startswith("refs/stash/"):
            continue
        if ref.startswith(local_only_prefixes):
            continue
        refs.append(ref)
    return sorted(refs)


def _git_head_and_refs(repo_root: Path) -> tuple[str, str, int]:
    head_proc = _run_git(repo_root, ["rev-parse", "HEAD"], timeout=15)
    if head_proc.returncode != 0:
        stderr = head_proc.stderr.decode("utf-8", errors="replace").strip()
        raise ReplicaError(f"Repository has no valid HEAD commit to bundle: {stderr}")
    head_oid = head_proc.stdout.decode("utf-8", errors="replace").strip()
    local_only_prefixes = tuple(cns_privacy._LOCAL_ONLY_CNS_REF_PREFIXES)  # noqa: SLF001
    refs_proc = _run_git(repo_root, ["show-ref"], timeout=15)
    refs_lines: list[str] = []
    for line in refs_proc.stdout.decode("utf-8", errors="replace").splitlines():
        clean = line.strip()
        if not clean:
            continue
        parts = clean.split(None, 1)
        if len(parts) == 2:
            rname = parts[1].strip()
            if rname == "refs/stash" or rname.startswith("refs/stash/") or rname.startswith(local_only_prefixes):
                continue
        refs_lines.append(clean)
    refs_lines.sort()
    refs_digest = _sha256_hex(("\n".join(refs_lines) + ("\n" if refs_lines else "")).encode("utf-8"))
    return head_oid, refs_digest, len(refs_lines)


def collect_local_checkpoint_files(
    repo_root: Path | str,
    *,
    max_total_bytes: int = MAX_BUNDLE_BYTES // 2,
) -> list[tuple[str, bytes]]:
    """Collect non-symlink, credential-filtered ``.cns-local/`` checkpoint files sorted by path."""
    root = Path(repo_root).expanduser().resolve()
    local_dir = cns_config.resolve_repo_state_dir(root, ".cns-local", ".eos-local")
    if local_dir.is_symlink() or not local_dir.is_dir():
        return []

    collected: list[tuple[str, bytes]] = []
    total_bytes = 0
    for dirpath, dirnames, filenames in os.walk(str(local_dir), followlinks=False):
        dirnames[:] = sorted(
            d
            for d in dirnames
            if not (Path(dirpath) / d).is_symlink()
            and d.lower() not in _EXCLUDED_CHECKPOINT_DIR_SEGMENTS
        )
        for fname in sorted(filenames):
            fpath = Path(dirpath) / fname
            if fpath.is_symlink() or not fpath.is_file():
                continue
            rel = fpath.relative_to(root).as_posix()
            if _is_excluded_checkpoint_file(rel):
                continue
            if len(collected) >= MAX_LOCAL_CHECKPOINT_FILES:
                raise ReplicaError(
                    f"Local checkpoint file count exceeds limit ({MAX_LOCAL_CHECKPOINT_FILES})"
                )
            remaining = max_total_bytes - total_bytes
            if remaining <= 0:
                raise ReplicaError(
                    f"Local checkpoint payload exceeds limit ({max_total_bytes} bytes)"
                )
            raw = _spi_read_bytes(fpath, base_dir=root, max_bytes=remaining)
            if _has_raw_secret_bytes(raw):
                _LOGGER.warning("Skipping local checkpoint %s containing raw credential pattern", rel)
                continue
            total_bytes += len(raw)
            collected.append((rel, raw))
    collected.sort(key=lambda item: item[0])
    return collected


def _write_deterministic_tar_gz(
    entries: Sequence[tuple[str, bytes]],
    *,
    file_entries: Sequence[tuple[str, Path, int]] = (),
) -> bytes:
    """Create a byte-for-byte deterministic ``.tar.gz`` streaming temp files where supplied."""
    all_items: list[tuple[str, bytes | Path, int]] = [
        *((name, data, len(data)) for name, data in entries),
        *((name, fpath, fsize) for name, fpath, fsize in file_entries),
    ]
    all_items.sort(key=lambda item: item[0])
    with tempfile.SpooledTemporaryFile(max_size=4 * 1024 * 1024) as spooled:
        with gzip.GzipFile(filename="", mode="wb", fileobj=spooled, mtime=0) as gz:
            with tarfile.open(fileobj=gz, mode="w", format=tarfile.PAX_FORMAT) as tf:
                for arcname, source, size in all_items:
                    norm_name = _normalize_repo_rel(arcname)
                    info = tarfile.TarInfo(name=norm_name)
                    info.size = size
                    info.mtime = 0
                    info.mode = 0o600 if _is_local_private_rel(norm_name) else 0o644
                    info.uid = 0
                    info.gid = 0
                    info.uname = ""
                    info.gname = ""
                    if isinstance(source, bytes):
                        tf.addfile(info, io.BytesIO(source))
                    else:
                        store_dir = source.parent.resolve()
                        store = _spi_store(
                            store_dir,
                            default_scope=cns_storage.SCOPE_PUBLIC,
                            max_artifact_bytes=max(size + 1, cns_storage.DEFAULT_MAX_ARTIFACT_BYTES),
                        )
                        raw_data, _trunc = store.read_local_path_bounded(
                            source.resolve(),
                            viewer=cns_storage.ViewerContext.local_cli(),
                            max_bytes=size + 1,
                        )
                        tf.addfile(info, io.BytesIO(raw_data))
        spooled.seek(0)
        return spooled.read()


def _extract_verified_archive(
    archive_bytes: bytes,
    *,
    max_total_bytes: int = MAX_BUNDLE_BYTES,
) -> tuple[dict[str, Any], bytes | None, list[tuple[str, bytes]]]:
    """Safely parse and SHA-256-verify a replica ``.tar.gz`` archive in memory."""
    members: dict[str, bytes] = {}
    total_size = 0
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(archive_bytes), mode="rb") as gz:
            with tarfile.open(fileobj=gz, mode="r:") as tf:
                count = 0
                for info in tf.getmembers():
                    count += 1
                    if count > MAX_ARCHIVE_MEMBERS:
                        raise ReplicaIntegrityError("Archive exceeds maximum member count")
                    if info.issym() or info.islnk() or info.isdev() or not info.isfile():
                        raise ReplicaIntegrityError(
                            f"Refusing non-regular archive member: {info.name!r}"
                        )
                    norm_name = _normalize_repo_rel(info.name)
                    if norm_name in members:
                        raise ReplicaIntegrityError(f"Duplicate archive member: {norm_name!r}")
                    if info.size < 0 or total_size + info.size > max_total_bytes:
                        raise ReplicaIntegrityError("Archive expanded size exceeds safety cap")
                    extracted = tf.extractfile(info)
                    if extracted is None:
                        raise ReplicaIntegrityError(f"Unreadable archive member: {norm_name!r}")
                    data = extracted.read(info.size + 1)
                    if len(data) != info.size:
                        raise ReplicaIntegrityError(f"Archive member size mismatch: {norm_name!r}")
                    total_size += len(data)
                    members[norm_name] = data
    except ReplicaIntegrityError:
        raise
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise ReplicaIntegrityError(f"Malformed replica archive: {exc}") from exc

    manifest_raw = members.get(MANIFEST_FILENAME)
    if manifest_raw is None:
        raise ReplicaIntegrityError(f"Replica archive missing {MANIFEST_FILENAME}")
    if len(manifest_raw) > MAX_MANIFEST_BYTES:
        raise ReplicaIntegrityError("Manifest exceeds size limit")
    try:
        manifest = json.loads(manifest_raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReplicaIntegrityError(f"Invalid manifest JSON: {exc}") from exc
    if not isinstance(manifest, dict) or manifest.get("format") != BUNDLE_FORMAT:
        raise ReplicaIntegrityError(f"Unsupported replica bundle format: {manifest.get('format')!r}")

    git_bundle = members.get(GIT_BUNDLE_FILENAME)
    expected_git_hash = manifest.get("git_bundle_sha256")
    if expected_git_hash:
        if git_bundle is None:
            raise ReplicaIntegrityError(f"Manifest declares {GIT_BUNDLE_FILENAME} but it is missing")
        if _sha256_hex(git_bundle) != expected_git_hash:
            raise ReplicaIntegrityError(f"SHA-256 mismatch for {GIT_BUNDLE_FILENAME}")

    entries_meta = manifest.get("entries") or []
    if not isinstance(entries_meta, list):
        raise ReplicaIntegrityError("Manifest 'entries' must be a list")
    checkpoint_entries: list[tuple[str, bytes]] = []
    seen_declared: set[str] = set()
    for meta in entries_meta:
        if not isinstance(meta, dict):
            raise ReplicaIntegrityError("Invalid manifest entry object")
        rel = _normalize_repo_rel(str(meta.get("path") or ""))
        expected_sha = str(meta.get("sha256") or "")
        expected_size = meta.get("size_bytes")
        raw = members.get(rel)
        if raw is None:
            raise ReplicaIntegrityError(f"Archive missing declared entry: {rel}")
        if not _SHA256_HEX_RE.match(expected_sha) or _sha256_hex(raw) != expected_sha:
            raise ReplicaIntegrityError(f"SHA-256 mismatch for entry: {rel}")
        if isinstance(expected_size, int) and len(raw) != expected_size:
            raise ReplicaIntegrityError(f"Size mismatch for entry: {rel}")
        seen_declared.add(rel)
        checkpoint_entries.append((rel, raw))

    allowed_extras = {MANIFEST_FILENAME, GIT_BUNDLE_FILENAME} | seen_declared
    unexpected = sorted(set(members.keys()) - allowed_extras)
    if unexpected:
        raise ReplicaIntegrityError(f"Archive contains undeclared members: {unexpected[:5]}")

    return manifest, git_bundle, checkpoint_entries


def build_replica_bundle(
    repo_root: Path | str,
    *,
    include_local_checkpoints: bool = False,
    encrypted: bool = False,
    has_encryption_key: bool = False,
    include_git: bool = True,
    repo_id: str | None = None,
    max_bundle_bytes: int | None = None,
    extra_local_private_entries: Sequence[tuple[str, bytes]] = (),
) -> tuple[bytes, dict[str, Any]]:
    """Build a deterministic portable replica archive (strictly PRIV-06 filtered).

    Fail-closed invariant: ``local_private`` artifacts (including
    ``include_local_checkpoints=True`` or ``extra_local_private_entries``) are
    NEVER included unless ``encrypted=True`` AND ``has_encryption_key=True``.
    """
    root = Path(repo_root).expanduser().resolve()
    if not root.is_dir():
        raise ReplicaError(f"Repository root does not exist: {root}")

    if (include_local_checkpoints or extra_local_private_entries) and not (encrypted and has_encryption_key):
        raise ReplicaPrivacyError(
            "PRIV-06 refusal: local_private artifacts/checkpoints cannot be included "
            "unless client-side encryption is enabled with a configured key or recipient"
        )

    cfg = load_replica_config(root)
    eff_repo_id = str(repo_id or cfg["repo_id"]).strip() or "repo"
    eff_posture = str(cfg["repo_posture"])
    eff_max_bytes = int(max_bundle_bytes if max_bundle_bytes is not None else cfg["max_bundle_bytes"])
    git_timeout = int(cfg.get("git_timeout_s") or DEFAULT_GIT_TIMEOUT_S_FALLBACK)

    payload_entries: list[tuple[str, bytes, str]] = []
    if include_local_checkpoints:
        for rel, raw in collect_local_checkpoint_files(root, max_total_bytes=eff_max_bytes // 2):
            payload_entries.append((rel, raw, cns_storage.SCOPE_LOCAL_PRIVATE))
    for raw_rel, raw_data in extra_local_private_entries:
        norm_rel = _normalize_repo_rel(raw_rel)
        data_bytes = bytes(raw_data)
        if _is_excluded_checkpoint_file(norm_rel) or _has_raw_secret_bytes(data_bytes):
            raise ReplicaPrivacyError(
                f"PRIV-06 refusal: refusing sensitive/credential entry {norm_rel!r}"
            )
        payload_entries.append((norm_rel, data_bytes, cns_storage.SCOPE_LOCAL_PRIVATE))

    # Defense-in-depth: re-check every member against PRIV-06 before packing.
    for rel, data, scope in payload_entries:
        if (scope == cns_storage.SCOPE_LOCAL_PRIVATE or _is_local_private_rel(rel)) and not (
            encrypted and has_encryption_key
        ):
            raise ReplicaPrivacyError(
                f"PRIV-06 refusal: refusing unencrypted local_private member {rel!r}"
            )
        if _is_excluded_checkpoint_file(rel) or _has_raw_secret_bytes(data):
            raise ReplicaPrivacyError(
                f"PRIV-06 refusal: refusing excluded or credential-bearing member {rel!r}"
            )

    posture_scope = _posture_to_scope(eff_posture)
    included_scopes = sorted(
        {
            *([posture_scope] if include_git else []),
            *(scope for _rel, _data, scope in payload_entries),
        }
    )
    entries_manifest = [
        {
            "path": rel,
            "sha256": _sha256_hex(data),
            "size_bytes": len(data),
            "scope": scope,
        }
        for rel, data, scope in sorted(payload_entries, key=lambda item: item[0])
    ]

    head_oid = ""
    refs_sha256 = ""
    refs_count = 0
    with tempfile.TemporaryDirectory(prefix="cns-replica-git-") as tmp:
        tmp_dir = Path(tmp)
        file_entries: list[tuple[str, Path, int]] = []
        git_bundle_sha = ""
        git_bundle_size = 0
        if include_git:
            head_oid, refs_sha256, refs_count = _git_head_and_refs(root)
            explicit_refs = _list_bundle_refs(root, timeout=min(git_timeout, 30))
            bundle_refs = ["HEAD", *(r for r in explicit_refs if r != "HEAD")]
            tmp_bundle = tmp_dir / GIT_BUNDLE_FILENAME
            proc = _run_git(root, ["bundle", "create", str(tmp_bundle), *bundle_refs], timeout=git_timeout)
            if proc.returncode != 0:
                stderr = proc.stderr.decode("utf-8", errors="replace").strip()
                raise ReplicaError(f"git bundle create failed (rc={proc.returncode}): {stderr}")
            git_bundle_bytes = _spi_read_bytes(tmp_bundle, base_dir=tmp_dir, max_bytes=eff_max_bytes)
            git_bundle_size = len(git_bundle_bytes)
            git_bundle_sha = _sha256_hex(git_bundle_bytes)
            file_entries.append((GIT_BUNDLE_FILENAME, tmp_bundle, git_bundle_size))
            del git_bundle_bytes

        manifest: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "format": BUNDLE_FORMAT,
            "repo_id": eff_repo_id,
            "repo_posture": eff_posture,
            "include_git": bool(include_git),
            "head_oid": head_oid,
            "refs_sha256": refs_sha256,
            "refs_count": refs_count,
            "git_bundle_sha256": git_bundle_sha,
            "git_bundle_size_bytes": git_bundle_size,
            "include_local_checkpoints": bool(include_local_checkpoints),
            "included_scopes": included_scopes,
            "entries": entries_manifest,
            "entry_count": len(entries_manifest),
        }
        manifest_bytes = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")

        tar_entries: list[tuple[str, bytes]] = [(MANIFEST_FILENAME, manifest_bytes)]
        for rel, data, _scope in payload_entries:
            tar_entries.append((rel, data))

        archive_bytes = _write_deterministic_tar_gz(tar_entries, file_entries=file_entries)

    if len(archive_bytes) > eff_max_bytes:
        raise ReplicaError(
            f"Compressed replica bundle ({len(archive_bytes)} bytes) exceeds max_bundle_bytes={eff_max_bytes}"
        )
    manifest["archive_sha256"] = _sha256_hex(archive_bytes)
    manifest["archive_size_bytes"] = len(archive_bytes)
    return archive_bytes, manifest


# ---------------------------------------------------------------------------
# SSRF validation & AWS Signature Version 4 (S3 / Cloudflare R2)
# ---------------------------------------------------------------------------

def _is_strictly_loopback_ip(ip_obj: Any) -> bool:
    import ipaddress  # noqa: PLC0415

    if isinstance(ip_obj, ipaddress.IPv6Address):
        if ip_obj.ipv4_mapped is not None:
            return ip_obj.ipv4_mapped.is_loopback
        if ip_obj.sixtofour is not None or ip_obj.teredo is not None:
            return False
    return bool(ip_obj.is_loopback)


def _is_loopback_hostname(hostname: str) -> bool:
    import urllib.parse  # noqa: PLC0415

    if __package__:
        from . import cns_webhooks  # noqa: PLC0415
    else:
        import cns_webhooks  # type: ignore[no-redef]  # noqa: PLC0415

    clean = hostname.strip().lower().rstrip(".")
    if clean in _LOOPBACK_HOSTNAMES or clean.endswith(".localhost"):
        return True
    parsed = cns_webhooks._parse_ip_with_optional_scope(urllib.parse.unquote(clean))  # noqa: SLF001
    if parsed is not None:
        ip_obj, scope = parsed
        return (not scope) and _is_strictly_loopback_ip(ip_obj)
    return False


def validate_replica_endpoint(
    url: str,
    *,
    allow_local_endpoint: bool = False,
    resolve_dns: bool = True,
) -> tuple[str, list[str]]:
    """Validate an S3/R2 replica URL against HTTPS & strict SSRF invariants.

    - ``allow_local_endpoint=False`` (default): HTTPS only, no credentials,
      rejects loopback, RFC1918 private, link-local / cloud metadata, multicast,
      unspecified, and reserved IP ranges (literal and DNS-resolved).
    - ``allow_local_endpoint=True``: permits ``http://`` or ``https://`` ONLY
      when every literal/resolved IP is strictly loopback (``127.0.0.0/8`` or
      ``::1``). RFC1918 private and cloud metadata IPs remain blocked.
    """
    import urllib.parse  # noqa: PLC0415

    if __package__:
        from . import cns_webhooks  # noqa: PLC0415
    else:
        import cns_webhooks  # type: ignore[no-redef]  # noqa: PLC0415

    if not isinstance(url, str):
        raise ReplicaSSRFError("Replica endpoint URL must be a string")
    cleaned = url.strip()
    if not cleaned:
        raise ReplicaSSRFError("Replica endpoint URL must not be empty")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F or ch.isspace() for ch in cleaned):
        raise ReplicaSSRFError("Replica endpoint URL must not contain whitespace or control characters")

    parsed = urllib.parse.urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if parsed.username is not None or parsed.password is not None:
        raise ReplicaSSRFError("Replica endpoint URL must not embed credentials")
    try:
        _ = parsed.port
    except ValueError as exc:
        raise ReplicaSSRFError(f"Invalid port in replica endpoint URL: {exc}") from exc

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise ReplicaSSRFError("Replica endpoint URL is missing a valid hostname")

    if not allow_local_endpoint:
        try:
            validated = cns_webhooks.validate_webhook_url(
                cleaned,
                allow_private=False,
                resolve_dns=False,
            )
            if resolve_dns:
                return cns_webhooks.resolve_and_validate_webhook_url(
                    validated,
                    allow_private=False,
                    resolve_dns=True,
                )
            return validated, []
        except cns_webhooks.WebhookError as exc:
            raise ReplicaSSRFError(str(exc)) from exc

    # allow_local_endpoint=True: allow loopback http/https; keep non-loopback strict.
    if scheme not in ("http", "https"):
        raise ReplicaSSRFError(f"Replica endpoint must use https:// (or loopback http://): got {scheme!r}")

    if not _is_loopback_hostname(hostname):
        if scheme != "https":
            raise ReplicaSSRFError(
                "Plaintext http:// is only allowed for strictly loopback endpoints"
            )
        try:
            if resolve_dns:
                return cns_webhooks.resolve_and_validate_webhook_url(
                    cleaned,
                    allow_private=False,
                    resolve_dns=True,
                )
            return cns_webhooks.validate_webhook_url(
                cleaned,
                allow_private=False,
                resolve_dns=False,
            ), []
        except cns_webhooks.WebhookError as exc:
            raise ReplicaSSRFError(str(exc)) from exc

    # Loopback endpoint: check literal or resolved IPs are strictly loopback.
    parsed_literal = cns_webhooks._parse_ip_with_optional_scope(urllib.parse.unquote(hostname))  # noqa: SLF001
    if parsed_literal is not None:
        ip_obj, scope = parsed_literal
        if scope or not _is_strictly_loopback_ip(ip_obj):
            raise ReplicaSSRFError(f"Blocked non-loopback local replica host: {_redact_url(cleaned)}")
        return cleaned, [str(ip_obj)]

    if not resolve_dns:
        return cleaned, []

    https_check = cleaned if scheme == "https" else ("https://" + cleaned[len("http://") :])
    try:
        _checked, ips = cns_webhooks.resolve_and_validate_webhook_url(
            https_check,
            allow_private=True,
            resolve_dns=True,
        )
    except cns_webhooks.WebhookError as exc:
        raise ReplicaSSRFError(str(exc)) from exc

    for raw_ip in ips:
        parsed_ip = cns_webhooks._parse_ip_with_optional_scope(raw_ip)  # noqa: SLF001
        if parsed_ip is None or parsed_ip[1] or not _is_strictly_loopback_ip(parsed_ip[0]):
            raise ReplicaSSRFError(
                f"Loopback replica host {hostname!r} resolved to non-loopback IP {raw_ip!r}"
            )
    return cleaned, ips


def _validate_bucket_name(bucket: str) -> str:
    clean = str(bucket or "").strip().lower()
    if not clean or ".." in clean or not _BUCKET_NAME_RE.fullmatch(clean):
        raise ReplicaConfigError(f"Invalid S3/R2 bucket name: {bucket!r}")
    return clean


def _validate_object_key(key: str) -> str:
    clean = str(key or "").replace("\\", "/").lstrip("/")
    if not clean or "\x00" in clean or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in clean):
        raise ReplicaConfigError(f"Invalid S3/R2 object key: {key!r}")
    parts = clean.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise ReplicaConfigError(f"Unsafe S3/R2 object key segment: {key!r}")
    return clean


def build_s3_object_url(
    endpoint: str,
    bucket: str,
    key: str = "",
    *,
    path_style: bool = True,
) -> str:
    """Build an S3/R2 object or bucket URL without mutating query parameters."""
    import urllib.parse  # noqa: PLC0415

    clean_endpoint = str(endpoint or "").strip().rstrip("/")
    parsed = urllib.parse.urlsplit(clean_endpoint)
    if not parsed.scheme or not parsed.netloc:
        raise ReplicaConfigError(f"Invalid replica endpoint: {endpoint!r}")
    if parsed.query or parsed.fragment:
        raise ReplicaConfigError("Replica endpoint must not contain query parameters or fragments")
    clean_bucket = _validate_bucket_name(bucket)
    encoded_key = ""
    if key:
        clean_key = _validate_object_key(key)
        encoded_key = urllib.parse.quote(clean_key, safe="/-_.~")

    base_path = parsed.path.rstrip("/")
    if path_style:
        path = f"{base_path}/{clean_bucket}" + (f"/{encoded_key}" if encoded_key else "")
        netloc = parsed.netloc
    else:
        netloc = f"{clean_bucket}.{parsed.netloc}"
        path = f"{base_path}/{encoded_key}" if encoded_key else (base_path or "/")
    return urllib.parse.urlunsplit((parsed.scheme.lower(), netloc, path, "", ""))


def _hmac_sha256(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def _sigv4_signing_key(secret_key: str, date_stamp: str, region: str, service: str) -> bytes:
    k_date = _hmac_sha256(("AWS4" + secret_key).encode("utf-8"), date_stamp)
    k_region = _hmac_sha256(k_date, region)
    k_service = _hmac_sha256(k_region, service)
    return _hmac_sha256(k_service, "aws4_request")


def _sigv4_canonical_uri(path: str) -> str:
    import urllib.parse  # noqa: PLC0415

    if not path:
        return "/"
    unquoted = urllib.parse.unquote(path)
    return urllib.parse.quote(unquoted, safe="/-_.~")


def _sigv4_canonical_query(query: str) -> str:
    import urllib.parse  # noqa: PLC0415

    if not query:
        return ""
    pairs = urllib.parse.parse_qsl(query, keep_blank_values=True)
    encoded = [
        (urllib.parse.quote(k, safe="-_.~"), urllib.parse.quote(v, safe="-_.~"))
        for k, v in pairs
    ]
    encoded.sort()
    return "&".join(f"{k}={v}" for k, v in encoded)


def _collapse_ws(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip())


def build_sigv4_headers(
    method: str,
    url: str,
    *,
    access_key: str,
    secret_key: str,
    region: str = DEFAULT_REGION,
    service: str = "s3",
    payload: bytes = b"",
    headers: Mapping[str, str] | None = None,
    session_token: str | None = None,
    now: datetime | None = None,
) -> dict[str, str]:
    """Compute AWS Signature Version 4 headers for S3/R2 requests (pure stdlib)."""
    import urllib.parse  # noqa: PLC0415

    if not access_key or not secret_key:
        raise ReplicaConfigError("S3/R2 access_key and secret_key are required for SigV4 signing")
    dt = now if now is not None else datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    dt_utc = dt.astimezone(timezone.utc)
    amz_date = dt_utc.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = dt_utc.strftime("%Y%m%d")

    parsed = urllib.parse.urlsplit(url)
    host = parsed.netloc
    if not host:
        raise ReplicaConfigError(f"Cannot sign URL without host: {url!r}")

    payload_hash = _sha256_hex(payload)
    merged: dict[str, str] = {}
    if headers:
        for k, v in headers.items():
            merged[str(k).strip().lower()] = _collapse_ws(str(v))
    merged["host"] = host.lower()
    merged["x-amz-content-sha256"] = payload_hash
    merged["x-amz-date"] = amz_date
    if session_token:
        merged["x-amz-security-token"] = _collapse_ws(session_token)

    sorted_keys = sorted(merged.keys())
    canonical_headers = "".join(f"{k}:{merged[k]}\n" for k in sorted_keys)
    signed_headers = ";".join(sorted_keys)
    canonical_uri = _sigv4_canonical_uri(parsed.path)
    canonical_query = _sigv4_canonical_query(parsed.query)

    canonical_request = "\n".join([
        method.upper(),
        canonical_uri,
        canonical_query,
        canonical_headers,
        signed_headers,
        payload_hash,
    ])
    credential_scope = f"{date_stamp}/{region}/{service}/aws4_request"
    string_to_sign = "\n".join([
        "AWS4-HMAC-SHA256",
        amz_date,
        credential_scope,
        _sha256_hex(canonical_request.encode("utf-8")),
    ])
    signing_key = _sigv4_signing_key(secret_key, date_stamp, region, service)
    signature = hmac.new(signing_key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

    out_headers: dict[str, str] = {}
    if headers:
        for k, v in headers.items():
            out_headers[str(k)] = _collapse_ws(str(v))
    out_headers["Host"] = host
    out_headers["X-Amz-Content-Sha256"] = payload_hash
    out_headers["X-Amz-Date"] = amz_date
    if session_token:
        out_headers["X-Amz-Security-Token"] = _collapse_ws(session_token)
    out_headers["Authorization"] = (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )
    return out_headers


def _resolve_s3_credentials(
    cfg: Mapping[str, Any],
    *,
    access_key: str | None = None,
    secret_key: str | None = None,
    session_token: str | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[str, str, str | None]:
    ak = access_key if access_key is not None else _resolve_env_secret(str(cfg.get("access_key_env") or DEFAULT_ACCESS_KEY_ENV), env=env)
    sk = secret_key if secret_key is not None else _resolve_env_secret(str(cfg.get("secret_key_env") or DEFAULT_SECRET_KEY_ENV), env=env)
    st = session_token if session_token is not None else (_resolve_env_secret(str(cfg.get("session_token_env") or DEFAULT_SESSION_TOKEN_ENV), env=env) or None)
    if not ak or not sk:
        raise ReplicaConfigError(
            f"Missing S3/R2 credentials in env vars "
            f"{cfg.get('access_key_env') or DEFAULT_ACCESS_KEY_ENV} / "
            f"{cfg.get('secret_key_env') or DEFAULT_SECRET_KEY_ENV}"
        )
    return ak, sk, st


def _build_replica_opener(
    *,
    allow_local_endpoint: bool = False,
    pinned_ips: dict[str, str] | None = None,
) -> Any:
    """Build an SSRF-safe ``OpenerDirector`` (pinned HTTPS; loopback-only HTTP if opted in)."""
    import ssl  # noqa: PLC0415
    import urllib.parse  # noqa: PLC0415
    import urllib.request  # noqa: PLC0415

    if __package__:
        from . import cns_webhooks  # noqa: PLC0415
    else:
        import cns_webhooks  # type: ignore[no-redef]  # noqa: PLC0415

    ip_map = dict(pinned_ips) if pinned_ips else {}

    class _ReplicaRedirectHandler(urllib.request.HTTPRedirectHandler):
        max_repeats = 2
        max_redirections = MAX_REDIRECTS

        def redirect_request(
            self,
            req: Any,
            fp: Any,
            code: int,
            msg: str,
            headers: Any,
            newurl: str,
        ) -> Any:
            old_scheme = urllib.parse.urlsplit(req.full_url).scheme.lower()
            new_scheme = urllib.parse.urlsplit(newurl).scheme.lower()
            if old_scheme == "https" and new_scheme != "https":
                if fp is not None:
                    fp.close()
                raise ReplicaSSRFError("Refusing HTTPS-to-HTTP redirect downgrade on replica request")
            try:
                checked, ips = validate_replica_endpoint(
                    newurl,
                    allow_local_endpoint=allow_local_endpoint,
                    resolve_dns=True,
                )
                host = (urllib.parse.urlsplit(checked).hostname or "").strip().lower().rstrip(".")
                if host and ips:
                    ip_map[host] = ips[0]
            except Exception:
                if fp is not None:
                    fp.close()
                raise
            next_req = super().redirect_request(req, fp, code, msg, headers, newurl)
            if next_req is not None:
                for hdr_map in (next_req.headers, getattr(next_req, "unredirected_hdrs", {})):
                    for key in list(hdr_map.keys()):
                        if key.lower() in _SENSITIVE_REDIRECT_HEADERS:
                            next_req.remove_header(key)
            return next_req

    opener = urllib.request.OpenerDirector()
    opener.add_handler(urllib.request.UnknownHandler())
    ssl_ctx = ssl.create_default_context()
    opener.add_handler(
        cns_webhooks._PinnedSSRFHTTPSHandler(  # noqa: SLF001
            context=ssl_ctx,
            allow_private=allow_local_endpoint,
            pinned_ips=ip_map,
        )
    )
    if allow_local_endpoint:
        opener.add_handler(urllib.request.HTTPHandler())
    opener.add_handler(urllib.request.HTTPDefaultErrorHandler())
    opener.add_handler(_ReplicaRedirectHandler())
    opener.add_handler(urllib.request.HTTPErrorProcessor())
    return opener


def _s3_request(
    method: str,
    url: str,
    *,
    access_key: str,
    secret_key: str,
    region: str = DEFAULT_REGION,
    session_token: str | None = None,
    payload: bytes = b"",
    extra_headers: Mapping[str, str] | None = None,
    allow_local_endpoint: bool = False,
    resolve_dns: bool = True,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    max_response_bytes: int = MAX_BUNDLE_BYTES + 1024,
    max_retries: int = DEFAULT_S3_MAX_RETRIES_FALLBACK,
    retry_backoff_s: float = DEFAULT_S3_RETRY_BACKOFF_S_FALLBACK,
    opener: Any | None = None,
    now: datetime | None = None,
) -> tuple[int, dict[str, str], bytes]:
    import urllib.error  # noqa: PLC0415
    import urllib.parse  # noqa: PLC0415
    import urllib.request  # noqa: PLC0415

    # Always validate URL against SSRF policy before issuing or signing.
    checked_url, ips = validate_replica_endpoint(
        url,
        allow_local_endpoint=allow_local_endpoint,
        resolve_dns=resolve_dns if opener is None else False,
    )
    signed_headers = build_sigv4_headers(
        method,
        checked_url,
        access_key=access_key,
        secret_key=secret_key,
        region=region,
        payload=payload,
        headers=extra_headers,
        session_token=session_token,
        now=now,
    )
    host = (urllib.parse.urlsplit(checked_url).hostname or "").strip().lower().rstrip(".")
    pinned = {host: ips[0]} if (host and ips) else {}
    eff_opener = opener if opener is not None else _build_replica_opener(
        allow_local_endpoint=allow_local_endpoint,
        pinned_ips=pinned,
    )
    secrets_to_scrub = [access_key, secret_key, session_token or ""]
    eff_retries = max(0, int(max_retries))
    eff_backoff = max(0.0, float(retry_backoff_s))

    for attempt in range(eff_retries + 1):
        req = urllib.request.Request(
            checked_url,
            data=payload if method.upper() in ("PUT", "POST") else None,
            headers=signed_headers,
            method=method.upper(),
        )
        try:
            resp = eff_opener.open(req, timeout=_clamp_timeout(timeout))
            try:
                status = int(getattr(resp, "status", None) or resp.getcode() or 200)
                resp_headers = {str(k).lower(): str(v) for k, v in (resp.headers.items() if getattr(resp, "headers", None) else [])}
                if status in _RETRYABLE_HTTP_STATUSES and attempt < eff_retries:
                    delay = min(30.0, eff_backoff * (2 ** attempt))
                    if delay > 0:
                        time.sleep(delay)
                    continue
                body = resp.read(max_response_bytes + 1) if method.upper() != "HEAD" else b""
                if len(body) > max_response_bytes:
                    raise ReplicaError(f"S3/R2 response exceeded max_response_bytes={max_response_bytes}")
                return status, resp_headers, body
            finally:
                if hasattr(resp, "close"):
                    resp.close()
        except urllib.error.HTTPError as exc:
            err_code = int(getattr(exc, "code", 0) or 0)
            if err_code in _RETRYABLE_HTTP_STATUSES and attempt < eff_retries:
                try:
                    exc.close()
                except Exception:
                    pass
                delay = min(30.0, eff_backoff * (2 ** attempt))
                if delay > 0:
                    time.sleep(delay)
                continue
            err_body = ""
            try:
                raw_err = exc.read(4096)
                err_body = raw_err.decode("utf-8", errors="replace") if raw_err else ""
            except Exception:
                err_body = ""
            safe_msg = _sanitize_error_text(
                ReplicaHTTPError(err_code, f"S3/R2 {method.upper()} {_redact_url(checked_url)} returned HTTP {err_code}"),
                checked_url,
                secrets=secrets_to_scrub,
            )
            raise ReplicaHTTPError(err_code, safe_msg, body=_sanitize_error_text(RuntimeError(err_body), checked_url, secrets=secrets_to_scrub)) from exc
        except ReplicaError:
            raise
        except Exception as exc:
            safe_msg = _sanitize_error_text(exc, checked_url, secrets=secrets_to_scrub)
            raise ReplicaError(f"S3/R2 {method.upper()} failed for {_redact_url(checked_url)}: {safe_msg}") from exc
    raise ReplicaError(f"S3/R2 {method.upper()} exhausted retries for {_redact_url(checked_url)}")


def s3_put_object(
    endpoint: str,
    bucket: str,
    key: str,
    data: bytes,
    *,
    access_key: str,
    secret_key: str,
    region: str = DEFAULT_REGION,
    session_token: str | None = None,
    content_type: str = "application/octet-stream",
    path_style: bool = True,
    allow_local_endpoint: bool = False,
    resolve_dns: bool = True,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    max_retries: int = DEFAULT_S3_MAX_RETRIES_FALLBACK,
    retry_backoff_s: float = DEFAULT_S3_RETRY_BACKOFF_S_FALLBACK,
    opener: Any | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Upload bytes to an S3/R2 object key using SigV4."""
    url = build_s3_object_url(endpoint, bucket, key, path_style=path_style)
    status, headers, _body = _s3_request(
        "PUT",
        url,
        access_key=access_key,
        secret_key=secret_key,
        region=region,
        session_token=session_token,
        payload=data,
        extra_headers={
            "Content-Type": content_type,
            "Content-Length": str(len(data)),
        },
        allow_local_endpoint=allow_local_endpoint,
        resolve_dns=resolve_dns,
        timeout=timeout,
        max_retries=max_retries,
        retry_backoff_s=retry_backoff_s,
        opener=opener,
        now=now,
    )
    return {
        "status": status,
        "bucket": _validate_bucket_name(bucket),
        "key": _validate_object_key(key),
        "size_bytes": len(data),
        "sha256": _sha256_hex(data),
        "etag": headers.get("etag", "").strip('"'),
    }


def s3_get_object(
    endpoint: str,
    bucket: str,
    key: str,
    *,
    access_key: str,
    secret_key: str,
    region: str = DEFAULT_REGION,
    session_token: str | None = None,
    path_style: bool = True,
    allow_local_endpoint: bool = False,
    resolve_dns: bool = True,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    max_response_bytes: int = MAX_BUNDLE_BYTES + 1024,
    max_retries: int = DEFAULT_S3_MAX_RETRIES_FALLBACK,
    retry_backoff_s: float = DEFAULT_S3_RETRY_BACKOFF_S_FALLBACK,
    opener: Any | None = None,
    now: datetime | None = None,
) -> tuple[bytes, dict[str, str]]:
    """Download bytes from an S3/R2 object key using SigV4."""
    url = build_s3_object_url(endpoint, bucket, key, path_style=path_style)
    _status, headers, body = _s3_request(
        "GET",
        url,
        access_key=access_key,
        secret_key=secret_key,
        region=region,
        session_token=session_token,
        allow_local_endpoint=allow_local_endpoint,
        resolve_dns=resolve_dns,
        timeout=timeout,
        max_response_bytes=max_response_bytes,
        max_retries=max_retries,
        retry_backoff_s=retry_backoff_s,
        opener=opener,
        now=now,
    )
    return body, headers


def s3_head_object(
    endpoint: str,
    bucket: str,
    key: str,
    *,
    access_key: str,
    secret_key: str,
    region: str = DEFAULT_REGION,
    session_token: str | None = None,
    path_style: bool = True,
    allow_local_endpoint: bool = False,
    resolve_dns: bool = True,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    opener: Any | None = None,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Return metadata for an S3/R2 object key, or ``None`` on HTTP 404."""
    url = build_s3_object_url(endpoint, bucket, key, path_style=path_style)
    try:
        status, headers, _body = _s3_request(
            "HEAD",
            url,
            access_key=access_key,
            secret_key=secret_key,
            region=region,
            session_token=session_token,
            allow_local_endpoint=allow_local_endpoint,
            resolve_dns=resolve_dns,
            timeout=timeout,
            opener=opener,
            now=now,
        )
    except ReplicaHTTPError as exc:
        if exc.status_code == 404:
            return None
        raise
    content_length = headers.get("content-length", "")
    return {
        "exists": True,
        "status": status,
        "bucket": _validate_bucket_name(bucket),
        "key": _validate_object_key(key),
        "size_bytes": int(content_length) if content_length.isdigit() else None,
        "etag": headers.get("etag", "").strip('"'),
        "last_modified": headers.get("last-modified", ""),
    }


def _parse_list_objects_xml(raw_xml: bytes) -> list[dict[str, Any]]:
    import xml.etree.ElementTree as ET  # noqa: PLC0415

    text = raw_xml.decode("utf-8", errors="strict")
    lower = text.lower()
    if "<!doctype" in lower or "<!entity" in lower:
        raise ReplicaIntegrityError("Refusing S3 ListObjectsV2 XML containing DTD/ENTITY declaration")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ReplicaIntegrityError(f"Invalid S3 ListObjectsV2 XML: {exc}") from exc

    def _strip_ns(tag: str) -> str:
        return tag.split("}", 1)[1] if "}" in tag else tag

    items: list[dict[str, Any]] = []
    for elem in root:
        if _strip_ns(elem.tag) != "Contents":
            continue
        row: dict[str, Any] = {}
        for child in elem:
            ctag = _strip_ns(child.tag)
            if ctag == "Key":
                row["key"] = (child.text or "").strip()
            elif ctag == "Size":
                val = (child.text or "").strip()
                row["size_bytes"] = int(val) if val.isdigit() else 0
            elif ctag == "LastModified":
                row["last_modified"] = (child.text or "").strip()
            elif ctag == "ETag":
                row["etag"] = (child.text or "").strip().strip('"')
        if row.get("key"):
            items.append(row)
    return items


def s3_list_objects(
    endpoint: str,
    bucket: str,
    *,
    prefix: str = "",
    max_keys: int = MAX_LIST_KEYS,
    access_key: str,
    secret_key: str,
    region: str = DEFAULT_REGION,
    session_token: str | None = None,
    path_style: bool = True,
    allow_local_endpoint: bool = False,
    resolve_dns: bool = True,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    opener: Any | None = None,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """List objects in an S3/R2 bucket prefix using ``ListObjectsV2``."""
    import urllib.parse  # noqa: PLC0415

    base_url = build_s3_object_url(endpoint, bucket, "", path_style=path_style)
    params: dict[str, str] = {
        "list-type": "2",
        "max-keys": str(max(1, min(MAX_LIST_KEYS, int(max_keys)))),
    }
    if prefix:
        params["prefix"] = prefix.lstrip("/")
    query = urllib.parse.urlencode(sorted(params.items()))
    url = f"{base_url}?{query}"
    _status, _headers, body = _s3_request(
        "GET",
        url,
        access_key=access_key,
        secret_key=secret_key,
        region=region,
        session_token=session_token,
        allow_local_endpoint=allow_local_endpoint,
        resolve_dns=resolve_dns,
        timeout=timeout,
        max_response_bytes=4 * 1024 * 1024,
        opener=opener,
        now=now,
    )
    return _parse_list_objects_xml(body)


# ---------------------------------------------------------------------------
# Target parsing & high-level sync / restore / status workflows
# ---------------------------------------------------------------------------

def _parse_s3_uri(uri: str) -> tuple[str, str]:
    clean = str(uri or "").strip()
    if not clean.startswith("s3://"):
        raise ReplicaConfigError(f"Expected s3:// URI, got {uri!r}")
    rest = clean[len("s3://") :]
    bucket, _, key_or_prefix = rest.partition("/")
    return _validate_bucket_name(bucket), key_or_prefix.strip("/")


def _parse_file_uri(uri: str) -> Path:
    import urllib.parse  # noqa: PLC0415

    parsed = urllib.parse.urlsplit(str(uri or "").strip())
    if parsed.scheme.lower() != "file":
        raise ReplicaConfigError(f"Expected file:// URI, got {uri!r}")
    if parsed.netloc not in ("", "localhost"):
        raise ReplicaConfigError(f"Unsupported non-local file:// host: {parsed.netloc!r}")
    raw_path = urllib.parse.unquote(parsed.path)
    if not raw_path:
        raise ReplicaConfigError(f"Empty path in file:// URI: {uri!r}")
    return Path(raw_path).expanduser()


def _resolve_crypto_inputs(
    cfg: Mapping[str, Any],
    *,
    cipher: str | None = None,
    allow_unencrypted: bool = False,
    passphrase: str | bytes | None = None,
    recipient: str | None = None,
    recipients: Sequence[str] = (),
    recipient_file: str | Path | None = None,
    identity_file: str | Path | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    eff_cipher = str(cipher or cfg.get("cipher") or DEFAULT_CIPHER).strip().lower()
    if eff_cipher not in SUPPORTED_CIPHERS:
        raise ReplicaConfigError(f"Unsupported cipher {eff_cipher!r}")
    if eff_cipher == "none":
        if not allow_unencrypted:
            raise ReplicaPrivacyError(
                "Unencrypted replica bundles require explicit --allow-unencrypted "
                "(and never permit local_private checkpoints)"
            )
        return {"encrypted": False, "cipher": "none", "has_key": False}

    if eff_cipher == "stdlib-aead":
        secret = (
            passphrase
            if passphrase is not None
            else _resolve_env_secret(str(cfg.get("passphrase_env") or DEFAULT_PASSPHRASE_ENV), env=env)
        )
        has_key = bool(secret)
        return {
            "encrypted": True,
            "cipher": "stdlib-aead",
            "has_key": has_key,
            "passphrase": secret if has_key else None,
        }

    # age
    all_rcpts = list(cfg.get("age_recipients") or [])
    for r in recipients:
        rs = str(r).strip()
        if rs and rs not in all_rcpts:
            all_rcpts.append(rs)
    if recipient and str(recipient).strip() not in all_rcpts:
        all_rcpts.insert(0, str(recipient).strip())
    eff_rcpt_file = str(recipient_file or cfg.get("age_recipient_file") or "").strip() or None
    eff_ident_file = (
        str(
            identity_file
            or cfg.get("age_identity_file")
            or _resolve_env_secret(str(cfg.get("age_identity_env") or DEFAULT_AGE_IDENTITY_ENV), env=env)
            or ""
        ).strip()
        or None
    )
    return {
        "encrypted": True,
        "cipher": "age",
        "has_key": bool(all_rcpts or eff_rcpt_file),
        "recipients": all_rcpts,
        "recipient_file": eff_rcpt_file,
        "identity_file": eff_ident_file,
    }


def _bundle_extension(cipher: str, encrypted: bool) -> str:
    if not encrypted or cipher == "none":
        return ".tar.gz"
    if cipher == "age":
        return ".tar.gz.age"
    return ".tar.gz.cnsrep"


def sync_replica(
    repo_root: Path | str,
    *,
    target: str | None = None,
    bundle_out: Path | str | None = None,
    include_local_checkpoints: bool | None = None,
    cipher: str | None = None,
    allow_unencrypted: bool = False,
    passphrase: str | bytes | None = None,
    recipient: str | None = None,
    recipients: Sequence[str] = (),
    recipient_file: str | Path | None = None,
    endpoint: str | None = None,
    bucket: str | None = None,
    prefix: str | None = None,
    region: str | None = None,
    access_key: str | None = None,
    secret_key: str | None = None,
    session_token: str | None = None,
    allow_local_endpoint: bool | None = None,
    path_style: bool | None = None,
    dry_run: bool = False,
    iterations: int = DEFAULT_PBKDF2_ITERATIONS,
    opener: Any | None = None,
    env: Mapping[str, str] | None = None,
    now: datetime | None = None,
    include_git: bool = True,
    extra_local_private_entries: Sequence[tuple[str, bytes]] = (),
) -> dict[str, Any]:
    """Build, optionally encrypt, and sync a replica bundle to local file or S3/R2."""
    root = Path(repo_root).expanduser().resolve()
    cfg = load_replica_config(root)
    eff_include_local = (
        bool(cfg["include_local_checkpoints"])
        if include_local_checkpoints is None
        else bool(include_local_checkpoints)
    )
    eff_allow_local_ep = (
        bool(cfg["allow_local_endpoint"])
        if allow_local_endpoint is None
        else bool(allow_local_endpoint)
    )
    eff_path_style = bool(cfg["path_style"]) if path_style is None else bool(path_style)

    crypto = _resolve_crypto_inputs(
        cfg,
        cipher=cipher,
        allow_unencrypted=allow_unencrypted,
        passphrase=passphrase,
        recipient=recipient,
        recipients=recipients,
        recipient_file=recipient_file,
        env=env,
    )

    if (eff_include_local or extra_local_private_entries) and not (crypto["encrypted"] and crypto["has_key"]):
        raise ReplicaPrivacyError(
            "PRIV-06 refusal: local_private artifacts/checkpoints require encryption "
            "with a configured passphrase env var or age recipient"
        )
    if crypto["encrypted"] and not crypto["has_key"]:
        if crypto["cipher"] == "stdlib-aead":
            raise ReplicaCryptoError(
                f"Missing encryption passphrase in env var {cfg['passphrase_env']}"
            )
        raise ReplicaCryptoError("age encryption requires a configured recipient or recipient_file")

    # Determine and validate destination BEFORE invoking git bundle or encryption
    # so SSRF/config errors fail fast without touching disk or git history.
    local_dest_raw: Path | None = None
    local_dest_is_dir = False
    eff_endpoint = ""
    eff_region = ""
    eff_bucket = ""
    eff_prefix = ""
    if bundle_out is not None:
        local_dest_raw = Path(bundle_out).expanduser()
        local_dest_is_dir = local_dest_raw.is_dir() or str(bundle_out).endswith(("/", os.sep))
    elif target and str(target).strip().startswith("file://"):
        local_dest_raw = _parse_file_uri(str(target))
        local_dest_is_dir = local_dest_raw.is_dir() or str(target).endswith("/")
    else:
        eff_endpoint = str(endpoint or cfg["endpoint"]).strip()
        eff_region = str(region or cfg["region"] or DEFAULT_REGION).strip()
        eff_bucket = str(bucket or cfg["bucket"]).strip()
        eff_prefix = str(prefix if prefix is not None else cfg["prefix"]).strip().strip("/")
        if target and str(target).strip().startswith("s3://"):
            uri_bucket, uri_prefix = _parse_s3_uri(str(target))
            eff_bucket = uri_bucket
            if uri_prefix:
                eff_prefix = uri_prefix
        elif target and not eff_endpoint:
            eff_endpoint = str(target).strip()

        if not eff_endpoint or not eff_bucket:
            raise ReplicaConfigError(
                "No replica destination configured; pass --bundle-out <path> or configure replica.endpoint + replica.bucket"
            )
    # Fail closed on SSRF BEFORE checking posture pin or building git bundles!
    if local_dest_raw is None:
        validate_replica_endpoint(
            eff_endpoint,
            allow_local_endpoint=eff_allow_local_ep,
            resolve_dns=False,
        )
        eff_bucket = _validate_bucket_name(eff_bucket)

    # Unencrypted replica bundles are allowed ONLY on verified pinned `public` repos
    # and never when local checkpoints or private entries are included.
    if crypto["cipher"] == "none":
        if eff_include_local or extra_local_private_entries:
            raise ReplicaPrivacyError(
                "PRIV-06 refusal: local_private artifacts/checkpoints require encryption"
            )
        if not cfg.get("repo_posture_pin_ok") or not cfg.get("repo_posture_pinned") or str(cfg.get("repo_posture") or "").lower() != "public":
            raise ReplicaPrivacyError(
                "PRIV-06 refusal: unencrypted replica sync (--cipher none) is allowed only "
                f"when repo_posture is pinned 'public' (got posture={cfg.get('repo_posture')!r}, "
                f"pinned={cfg.get('repo_posture_pinned')}, reason={cfg.get('repo_posture_pin_reason')!r})"
            )

    eff_iterations = int(iterations if iterations != DEFAULT_PBKDF2_ITERATIONS else cfg["pbkdf2_iterations"])

    # Build archive deterministically (PRIV-06 re-verified inside).
    archive_bytes, manifest = build_replica_bundle(
        root,
        include_local_checkpoints=eff_include_local,
        encrypted=bool(crypto["encrypted"]),
        has_encryption_key=bool(crypto["has_key"]),
        include_git=include_git,
        repo_id=cfg["repo_id"],
        max_bundle_bytes=int(cfg["max_bundle_bytes"]),
        extra_local_private_entries=extra_local_private_entries,
    )

    if crypto["encrypted"]:
        outbound_bytes = encrypt_bundle_bytes(
            archive_bytes,
            cipher=crypto["cipher"],
            passphrase=crypto.get("passphrase"),
            recipients=crypto.get("recipients") or (),
            recipient_file=crypto.get("recipient_file"),
            iterations=eff_iterations,
            age_timeout_s=int(cfg.get("age_timeout_s") or DEFAULT_AGE_TIMEOUT_S_FALLBACK),
        )
    else:
        outbound_bytes = archive_bytes

    bundle_sha256 = _sha256_hex(outbound_bytes)
    head_short = (manifest.get("head_oid") or "nogit")[:12]
    ext = _bundle_extension(crypto["cipher"], bool(crypto["encrypted"]))
    filename = f"{cfg['repo_id']}-{head_short}-{bundle_sha256[:12]}{ext}"

    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "action": "sync",
        "dry_run": bool(dry_run),
        "repo_id": cfg["repo_id"],
        "repo_posture": cfg["repo_posture"],
        "head_oid": manifest.get("head_oid", ""),
        "refs_sha256": manifest.get("refs_sha256", ""),
        "encrypted": bool(crypto["encrypted"]),
        "cipher": crypto["cipher"],
        "included_scopes": manifest.get("included_scopes", []),
        "entry_count": manifest.get("entry_count", 0),
        "archive_sha256": manifest.get("archive_sha256", ""),
        "bundle_sha256": bundle_sha256,
        "size_bytes": len(outbound_bytes),
        "timestamp": _utc_now_iso(now),
    }

    if local_dest_raw is not None:
        local_dest = (local_dest_raw / filename) if local_dest_is_dir else local_dest_raw
        result["target_type"] = "local_file"
        result["bundle_path"] = str(local_dest.resolve())
        if not dry_run:
            scope_id = (
                cns_storage.SCOPE_LOCAL_PRIVATE
                if (crypto["encrypted"] or eff_include_local)
                else cns_storage.SCOPE_PUBLIC
            )
            mode = 0o600 if scope_id == cns_storage.SCOPE_LOCAL_PRIVATE else 0o644
            _spi_write_bytes(
                local_dest,
                outbound_bytes,
                scope_id=scope_id,
                mode=mode,
                overwrite=True,
                max_bytes=MAX_BUNDLE_BYTES,
            )
            result["written"] = True
        else:
            result["written"] = False
        return result

    object_key = "/".join(p for p in (eff_prefix, cfg["repo_id"], filename) if p)
    result["target_type"] = "s3"
    result["endpoint_redacted"] = _redact_url(eff_endpoint)
    result["bucket"] = eff_bucket
    result["region"] = eff_region
    result["object_key"] = _validate_object_key(object_key)

    if dry_run:
        result["uploaded"] = False
        return result

    ak, sk, st = _resolve_s3_credentials(
        cfg,
        access_key=access_key,
        secret_key=secret_key,
        session_token=session_token,
        env=env,
    )
    put_meta = s3_put_object(
        eff_endpoint,
        eff_bucket,
        object_key,
        outbound_bytes,
        access_key=ak,
        secret_key=sk,
        region=eff_region,
        session_token=st,
        path_style=eff_path_style,
        allow_local_endpoint=eff_allow_local_ep,
        timeout=float(cfg["timeout_seconds"]),
        max_retries=int(cfg.get("s3_max_retries", DEFAULT_S3_MAX_RETRIES_FALLBACK)),
        retry_backoff_s=float(cfg.get("s3_retry_backoff_s", DEFAULT_S3_RETRY_BACKOFF_S_FALLBACK)),
        opener=opener,
        now=now,
    )
    result["uploaded"] = True
    result["etag"] = put_meta.get("etag", "")
    result["status"] = put_meta.get("status", 200)
    return result


def restore_replica_bundle(
    bundle_source: str | Path,
    target_dir: str | Path,
    *,
    cipher: str | None = None,
    passphrase: str | bytes | None = None,
    identity_file: str | Path | None = None,
    restore_local_checkpoints: bool = False,
    overwrite: bool = False,
    expected_sha256: str | None = None,
    endpoint: str | None = None,
    bucket: str | None = None,
    region: str | None = None,
    access_key: str | None = None,
    secret_key: str | None = None,
    session_token: str | None = None,
    allow_local_endpoint: bool = False,
    path_style: bool = True,
    opener: Any | None = None,
    env: Mapping[str, str] | None = None,
    repo_root_for_config: Path | None = None,
) -> dict[str, Any]:
    """Verify, decrypt, and non-destructively restore a replica bundle into ``target_dir``."""
    cfg = load_replica_config(repo_root_for_config) if repo_root_for_config else {
        "access_key_env": DEFAULT_ACCESS_KEY_ENV,
        "secret_key_env": DEFAULT_SECRET_KEY_ENV,
        "session_token_env": DEFAULT_SESSION_TOKEN_ENV,
        "passphrase_env": DEFAULT_PASSPHRASE_ENV,
        "age_identity_file": "",
        "age_identity_env": DEFAULT_AGE_IDENTITY_ENV,
        "region": DEFAULT_REGION,
        "endpoint": "",
        "timeout_seconds": DEFAULT_TIMEOUT_SECONDS,
    }
    source_str = str(bundle_source).strip()
    if source_str.startswith("s3://"):
        uri_bucket, uri_key = _parse_s3_uri(source_str)
        eff_endpoint = str(endpoint or cfg.get("endpoint") or "").strip()
        if not eff_endpoint:
            raise ReplicaConfigError("s3:// restore requires --endpoint or replica.endpoint in config")
        ak, sk, st = _resolve_s3_credentials(
            cfg,
            access_key=access_key,
            secret_key=secret_key,
            session_token=session_token,
            env=env,
        )
        raw_bytes, _hdrs = s3_get_object(
            eff_endpoint,
            uri_bucket,
            uri_key,
            access_key=ak,
            secret_key=sk,
            region=str(region or cfg.get("region") or DEFAULT_REGION),
            session_token=st,
            path_style=path_style,
            allow_local_endpoint=allow_local_endpoint,
            timeout=float(cfg.get("timeout_seconds") or DEFAULT_TIMEOUT_SECONDS),
            opener=opener,
        )
    elif source_str.startswith("file://"):
        local_path = _parse_file_uri(source_str)
        raw_bytes = _spi_read_bytes(local_path, max_bytes=MAX_BUNDLE_BYTES + 1024)
    else:
        local_path = Path(source_str).expanduser()
        raw_bytes = _spi_read_bytes(local_path, max_bytes=MAX_BUNDLE_BYTES + 1024)

    actual_bundle_sha = _sha256_hex(raw_bytes)
    if expected_sha256:
        clean_expected = expected_sha256.strip().lower()
        if clean_expected.startswith("sha256:"):
            clean_expected = clean_expected[len("sha256:") :]
        if not hmac.compare_digest(actual_bundle_sha, clean_expected):
            raise ReplicaIntegrityError(
                f"Bundle SHA-256 mismatch: expected {clean_expected}, got {actual_bundle_sha}"
            )

    detected = detect_bundle_cipher(raw_bytes)
    if detected is not None or (cipher and cipher.lower() != "none"):
        eff_cipher = cipher or detected
        eff_pass = (
            passphrase
            if passphrase is not None
            else (_resolve_env_secret(str(cfg.get("passphrase_env") or DEFAULT_PASSPHRASE_ENV), env=env) or None)
        )
        eff_ident = (
            identity_file
            or cfg.get("age_identity_file")
            or _resolve_env_secret(str(cfg.get("age_identity_env") or DEFAULT_AGE_IDENTITY_ENV), env=env)
            or None
        )
        archive_bytes = decrypt_bundle_bytes(
            raw_bytes,
            cipher=eff_cipher,
            passphrase=eff_pass,
            identity_file=eff_ident,
        )
        was_encrypted = True
        used_cipher = str(eff_cipher)
    else:
        archive_bytes = raw_bytes
        was_encrypted = False
        used_cipher = "none"

    manifest, git_bundle_bytes, checkpoint_entries = _extract_verified_archive(archive_bytes)

    dest = Path(target_dir).expanduser()
    if dest.is_symlink():
        raise ReplicaError(f"Refusing symlinked restore target directory: {target_dir}")
    dest_resolved = dest.resolve()

    git_action = "none"
    if git_bundle_bytes is not None:
        with tempfile.TemporaryDirectory(prefix="cns-replica-restore-") as tmp:
            tmp_dir = Path(tmp)
            tmp_bundle = tmp_dir / GIT_BUNDLE_FILENAME
            _spi_write_bytes(
                tmp_bundle,
                git_bundle_bytes,
                base_dir=tmp_dir,
                scope_id=cns_storage.SCOPE_PUBLIC,
                mode=0o600,
                overwrite=True,
                max_bytes=MAX_BUNDLE_BYTES,
            )
            if not dest_resolved.exists() or not any(dest_resolved.iterdir()):
                dest_resolved.parent.mkdir(parents=True, exist_ok=True)
                proc = subprocess.run(
                    ["git", "clone", str(tmp_bundle), str(dest_resolved)],
                    capture_output=True,
                    shell=False,
                    check=False,
                    timeout=120,
                )
                if proc.returncode != 0:
                    stderr = proc.stderr.decode("utf-8", errors="replace").strip()
                    raise ReplicaError(f"git clone from bundle failed (rc={proc.returncode}): {stderr}")
                git_action = "cloned"
            elif (dest_resolved / ".git").exists():
                # Non-destructive fetch into isolated remote refs namespace.
                proc = _run_git(
                    dest_resolved,
                    ["fetch", str(tmp_bundle), "refs/heads/*:refs/remotes/replica/*"],
                    timeout=120,
                )
                if proc.returncode != 0:
                    stderr = proc.stderr.decode("utf-8", errors="replace").strip()
                    raise ReplicaError(f"git fetch from bundle failed (rc={proc.returncode}): {stderr}")
                git_action = "fetched_into_replica_refs"
            else:
                raise ReplicaError(
                    f"Restore target directory is non-empty and not a Git repository: {dest_resolved}"
                )
    else:
        dest_resolved.mkdir(parents=True, exist_ok=True)

    restored_files: list[str] = []
    skipped_existing: list[str] = []
    if restore_local_checkpoints and checkpoint_entries:
        for rel, data in checkpoint_entries:
            norm_rel = _normalize_repo_rel(rel)
            if _is_excluded_checkpoint_file(norm_rel) or _has_raw_secret_bytes(data):
                continue
            target_file = dest_resolved / norm_rel
            if target_file.exists() and not overwrite:
                skipped_existing.append(norm_rel)
                continue
            _spi_write_bytes(
                target_file,
                data,
                base_dir=dest_resolved,
                scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
                mode=0o600,
                overwrite=overwrite,
                max_bytes=MAX_BUNDLE_BYTES,
            )
            restored_files.append(norm_rel)

    return {
        "schema_version": SCHEMA_VERSION,
        "action": "restore",
        "target_dir": str(dest_resolved),
        "repo_id": manifest.get("repo_id", ""),
        "head_oid": manifest.get("head_oid", ""),
        "encrypted": was_encrypted,
        "cipher": used_cipher,
        "bundle_sha256": actual_bundle_sha,
        "archive_sha256": _sha256_hex(archive_bytes),
        "git_action": git_action,
        "checkpoint_entries_available": len(checkpoint_entries),
        "restored_local_files": restored_files,
        "skipped_existing_files": skipped_existing,
    }


def replica_status(
    repo_root: Path | str,
    *,
    bundle_path: str | Path | None = None,
    check_remote: bool = False,
    allow_local_endpoint: bool | None = None,
    opener: Any | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Return redacted replica configuration, crypto readiness, and optional remote status."""
    root = Path(repo_root).expanduser().resolve()
    cfg = load_replica_config(root)
    eff_allow_local_ep = (
        bool(cfg["allow_local_endpoint"])
        if allow_local_endpoint is None
        else bool(allow_local_endpoint)
    )
    ak_set = bool(_resolve_env_secret(cfg["access_key_env"], env=env))
    sk_set = bool(_resolve_env_secret(cfg["secret_key_env"], env=env))
    pass_set = bool(_resolve_env_secret(cfg["passphrase_env"], env=env))
    age_avail = age_cli_available()

    head_oid = ""
    refs_count = 0
    git_ok = False
    try:
        head_oid, _refs_sha, refs_count = _git_head_and_refs(root)
        git_ok = True
    except ReplicaError:
        git_ok = False

    status: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "action": "status",
        "repo_id": cfg["repo_id"],
        "repo_posture": cfg["repo_posture"],
        "git_ready": git_ok,
        "head_oid": head_oid,
        "refs_count": refs_count,
        "endpoint_redacted": _redact_url(cfg["endpoint"]) if cfg["endpoint"] else "",
        "bucket": cfg["bucket"],
        "region": cfg["region"],
        "prefix": cfg["prefix"],
        "cipher": cfg["cipher"],
        "include_local_checkpoints": cfg["include_local_checkpoints"],
        "allow_local_endpoint": eff_allow_local_ep,
        "age_cli_available": age_avail,
        "credentials_env": {
            "access_key_env": cfg["access_key_env"],
            "access_key_set": ak_set,
            "secret_key_env": cfg["secret_key_env"],
            "secret_key_set": sk_set,
            "passphrase_env": cfg["passphrase_env"],
            "passphrase_set": pass_set,
        },
        "age_recipients_count": len(cfg["age_recipients"]),
    }

    if bundle_path is not None:
        bp = Path(bundle_path).expanduser()
        if bp.is_file() and not bp.is_symlink():
            raw = _spi_read_bytes(bp, max_bytes=MAX_BUNDLE_BYTES + 1024)
            status["local_bundle"] = {
                "path": str(bp.resolve()),
                "exists": True,
                "size_bytes": len(raw),
                "sha256": _sha256_hex(raw),
                "encrypted": is_encrypted_bundle(raw),
                "detected_cipher": detect_bundle_cipher(raw) or "none",
            }
        else:
            status["local_bundle"] = {"path": str(bp), "exists": False}

    if check_remote and cfg["endpoint"] and cfg["bucket"] and ak_set and sk_set:
        ak, sk, st = _resolve_s3_credentials(cfg, env=env)
        prefix = "/".join(p for p in (cfg["prefix"], cfg["repo_id"]) if p)
        objects = s3_list_objects(
            cfg["endpoint"],
            cfg["bucket"],
            prefix=prefix,
            access_key=ak,
            secret_key=sk,
            region=cfg["region"],
            session_token=st,
            path_style=cfg["path_style"],
            allow_local_endpoint=eff_allow_local_ep,
            timeout=float(cfg["timeout_seconds"]),
            opener=opener,
        )
        status["remote"] = {
            "reachable": True,
            "prefix": prefix,
            "object_count": len(objects),
            "objects": objects[:20],
        }

    return status


# ---------------------------------------------------------------------------
# CLI registration & handler (lazy-wired from framework/epic.py)
# ---------------------------------------------------------------------------

def register_replica_subparser(subparsers: Any) -> Any:
    """Register ``cns replica status|sync|restore`` subcommands."""
    rep_p = subparsers.add_parser(
        "replica",
        help="encrypted off-host S3/R2 or portable local bundle replica sync & restore",
    )
    rep_sub = rep_p.add_subparsers(dest="replica_action", required=True)

    st_p = rep_sub.add_parser("status", help="inspect redacted replica config and readiness")
    st_p.add_argument("--repo", type=Path, default=None, help="repository root (defaults to cwd)")
    st_p.add_argument("--bundle-in", dest="bundle_in", type=Path, default=None, help="optional local bundle file to inspect")
    st_p.add_argument("--check-remote", dest="check_remote", action="store_true", help="list matching objects on configured S3/R2 target")
    st_p.add_argument("--allow-local-endpoint", dest="allow_local_endpoint", action="store_true", default=None, help="allow loopback http:// endpoint for local testing")
    st_p.add_argument("--json", dest="as_json", action="store_true", help="emit JSON output")

    sy_p = rep_sub.add_parser("sync", help="build, encrypt, and sync a replica bundle")
    sy_p.add_argument("--repo", type=Path, default=None, help="repository root (defaults to cwd)")
    sy_p.add_argument("--target", default=None, help="destination URI (s3://bucket/prefix or file:///path)")
    sy_p.add_argument("--bundle-out", dest="bundle_out", type=Path, default=None, help="write portable bundle to local file/directory")
    sy_p.add_argument("--endpoint", default=None, help="S3/R2 HTTPS endpoint override")
    sy_p.add_argument("--bucket", default=None, help="S3/R2 bucket override")
    sy_p.add_argument("--prefix", default=None, help="S3/R2 key prefix override")
    sy_p.add_argument("--region", default=None, help="S3/R2 region override (default: auto)")
    sy_p.add_argument("--cipher", choices=SUPPORTED_CIPHERS, default=None, help="encryption cipher (default: stdlib-aead)")
    sy_p.add_argument("--recipient", action="append", default=[], help="age public-key recipient (repeatable)")
    sy_p.add_argument("--recipient-file", dest="recipient_file", type=Path, default=None, help="age recipients file")
    sy_p.add_argument("--include-local-checkpoints", dest="include_local_checkpoints", action="store_true", default=None, help="include PRIV-06 filtered .cns-local/ checkpoints (requires encryption)")
    sy_p.add_argument("--allow-unencrypted", dest="allow_unencrypted", action="store_true", help="explicitly permit unencrypted non-private bundle export")
    sy_p.add_argument("--allow-local-endpoint", dest="allow_local_endpoint", action="store_true", default=None, help="allow loopback http:// endpoint for local testing")
    sy_p.add_argument("--dry-run", dest="dry_run", action="store_true", help="validate and preview bundle without writing or uploading")
    sy_p.add_argument("--json", dest="as_json", action="store_true", help="emit JSON output")

    rs_p = rep_sub.add_parser("restore", help="verify, decrypt, and non-destructively restore a replica bundle")
    rs_p.add_argument("--repo", type=Path, default=None, help="optional repository root for config lookup")
    rs_p.add_argument("--from", dest="bundle_source", required=True, help="source local path, file:// URI, or s3://bucket/key URI")
    rs_p.add_argument("--target-dir", dest="target_dir", type=Path, required=True, help="destination directory (never deletes existing files)")
    rs_p.add_argument("--endpoint", default=None, help="S3/R2 HTTPS endpoint for s3:// restore")
    rs_p.add_argument("--region", default=None, help="S3/R2 region override")
    rs_p.add_argument("--cipher", choices=("stdlib-aead", "age", "none"), default=None, help="override detected cipher")
    rs_p.add_argument("--identity-file", dest="identity_file", type=Path, default=None, help="age identity file for decryption")
    rs_p.add_argument("--restore-local-checkpoints", dest="restore_local_checkpoints", action="store_true", help="restore verified .cns-local/ checkpoint files (0o600)")
    rs_p.add_argument("--overwrite", action="store_true", help="allow overwriting existing .cns-local/ checkpoint files")
    rs_p.add_argument("--expected-sha256", dest="expected_sha256", default=None, help="require exact bundle SHA-256 before decrypting")
    rs_p.add_argument("--allow-local-endpoint", dest="allow_local_endpoint", action="store_true", help="allow loopback http:// endpoint for local testing")
    rs_p.add_argument("--json", dest="as_json", action="store_true", help="emit JSON output")

    return rep_p


def _format_human(payload: Mapping[str, Any]) -> str:
    action = str(payload.get("action") or "replica")
    if action == "status":
        lines = [
            f"Replica status — repo={payload.get('repo_id')} posture={payload.get('repo_posture')}",
            f"  git_ready={payload.get('git_ready')} head={str(payload.get('head_oid') or '')[:12]} refs={payload.get('refs_count')}",
            f"  cipher={payload.get('cipher')} age_cli={payload.get('age_cli_available')} include_local={payload.get('include_local_checkpoints')}",
            f"  endpoint={payload.get('endpoint_redacted') or '(unset)'} bucket={payload.get('bucket') or '(unset)'} prefix={payload.get('prefix') or '(none)'}",
        ]
        creds = payload.get("credentials_env") or {}
        lines.append(
            f"  env: {creds.get('access_key_env')}={creds.get('access_key_set')} "
            f"{creds.get('secret_key_env')}={creds.get('secret_key_set')} "
            f"{creds.get('passphrase_env')}={creds.get('passphrase_set')}"
        )
        return "\n".join(lines)
    if action == "sync":
        prefix = "[DRY-RUN] " if payload.get("dry_run") else ""
        dest = payload.get("bundle_path") or f"{payload.get('endpoint_redacted')}/{payload.get('bucket')}/{payload.get('object_key')}"
        return (
            f"{prefix}Replica sync — dest={dest}\n"
            f"  encrypted={payload.get('encrypted')} cipher={payload.get('cipher')} "
            f"size={payload.get('size_bytes')}B sha256={payload.get('bundle_sha256')}\n"
            f"  scopes={','.join(payload.get('included_scopes') or [])} entries={payload.get('entry_count')}"
        )
    return (
        f"Replica restore — target={payload.get('target_dir')} git={payload.get('git_action')}\n"
        f"  encrypted={payload.get('encrypted')} cipher={payload.get('cipher')} "
        f"sha256={payload.get('bundle_sha256')}\n"
        f"  restored_local={len(payload.get('restored_local_files') or [])} "
        f"skipped_existing={len(payload.get('skipped_existing_files') or [])}"
    )


def cmd_replica(args: Any) -> int:
    """CLI handler for ``cns replica status|sync|restore``."""
    action = str(getattr(args, "replica_action", "") or "").strip()
    raw_repo = getattr(args, "repo", None)
    repo_root = Path(raw_repo).expanduser().resolve() if raw_repo else Path.cwd().resolve()
    as_json = bool(getattr(args, "as_json", False))

    try:
        if action == "status":
            result = replica_status(
                repo_root,
                bundle_path=getattr(args, "bundle_in", None),
                check_remote=bool(getattr(args, "check_remote", False)),
                allow_local_endpoint=getattr(args, "allow_local_endpoint", None),
            )
        elif action == "sync":
            result = sync_replica(
                repo_root,
                target=getattr(args, "target", None),
                bundle_out=getattr(args, "bundle_out", None),
                include_local_checkpoints=getattr(args, "include_local_checkpoints", None),
                cipher=getattr(args, "cipher", None),
                allow_unencrypted=bool(getattr(args, "allow_unencrypted", False)),
                recipients=getattr(args, "recipient", ()) or (),
                recipient_file=getattr(args, "recipient_file", None),
                endpoint=getattr(args, "endpoint", None),
                bucket=getattr(args, "bucket", None),
                prefix=getattr(args, "prefix", None),
                region=getattr(args, "region", None),
                allow_local_endpoint=getattr(args, "allow_local_endpoint", None),
                dry_run=bool(getattr(args, "dry_run", False)),
            )
        elif action == "restore":
            result = restore_replica_bundle(
                getattr(args, "bundle_source"),
                getattr(args, "target_dir"),
                cipher=getattr(args, "cipher", None),
                identity_file=getattr(args, "identity_file", None),
                restore_local_checkpoints=bool(getattr(args, "restore_local_checkpoints", False)),
                overwrite=bool(getattr(args, "overwrite", False)),
                expected_sha256=getattr(args, "expected_sha256", None),
                endpoint=getattr(args, "endpoint", None),
                region=getattr(args, "region", None),
                allow_local_endpoint=bool(getattr(args, "allow_local_endpoint", False)),
                repo_root_for_config=repo_root if raw_repo else None,
            )
        else:
            raise ReplicaConfigError(f"Unknown replica subcommand: {action!r}")
    except ReplicaError as exc:
        if as_json:
            print(json.dumps({"ok": False, "error_type": type(exc).__name__, "error": str(exc)}, indent=2))
        else:
            print(f"error: {exc}")
        return 1

    if as_json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(_format_human(result))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    register_replica_subparser(sub)
    args = ap.parse_args(["replica", *(argv or [])] if not (argv and argv[0] == "replica") else argv)
    return cmd_replica(args)


__all__ = [
    "AEAD_CIPHER_ID",
    "AEAD_HEADER_LEN",
    "AEAD_MAGIC",
    "AEAD_NONCE_LEN",
    "AEAD_SALT_LEN",
    "AEAD_TAG_LEN",
    "AEAD_VERSION",
    "BUNDLE_FORMAT",
    "DEFAULT_CIPHER",
    "DEFAULT_PBKDF2_ITERATIONS",
    "DEFAULT_PREFIX",
    "DEFAULT_REGION",
    "MAX_BUNDLE_BYTES",
    "ReplicaConfigError",
    "ReplicaCryptoError",
    "ReplicaError",
    "ReplicaHTTPError",
    "ReplicaIntegrityError",
    "ReplicaPrivacyError",
    "ReplicaSSRFError",
    "SCHEMA_VERSION",
    "SUPPORTED_CIPHERS",
    "age_cli_available",
    "build_replica_bundle",
    "build_s3_object_url",
    "build_sigv4_headers",
    "cmd_replica",
    "collect_local_checkpoint_files",
    "decrypt_bundle_bytes",
    "detect_bundle_cipher",
    "encrypt_bundle_bytes",
    "is_encrypted_bundle",
    "load_replica_config",
    "main",
    "register_replica_subparser",
    "replica_status",
    "restore_replica_bundle",
    "s3_get_object",
    "s3_head_object",
    "s3_list_objects",
    "s3_put_object",
    "sync_replica",
    "validate_replica_endpoint",
]
