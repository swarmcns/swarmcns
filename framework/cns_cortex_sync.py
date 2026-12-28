# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Cross-Pod Shared Cortex Delta Sync Adapters (Tier 2).

Pure Python 3.9+ stdlib module (zero third-party deps, zero top-level
``sqlite3`` imports, zero raw file IO — all repository persistence routes
through ``cns_board._spi_*``, and zero artificial agent-count caps).

Implements :class:`cns_cortex.CortexSync` (``CortexSyncSPI``):
  1. :class:`GitRefCortexSync`: cross-pod delta sync over bare/shared Git
     mirror refs ``refs/cns/cortex/<scope_hash>/<pod_id>`` with incremental
     ``since_seq`` / per-pod cursors and strict ``PRIV-06`` isolation
     (``local_private`` facts are NEVER exported to or pulled from Git refs).
  2. :class:`HttpCortexDeltaSync`: optional R2/HTTP delta mirror adapter with
     fail-closed SSRF host allowlist validation and injectable ``transport``
     callable for deterministic unit tests (zero live sockets required).
  3. :func:`sync_cortex_wave`: executes one cross-pod sync wave pulling remote
     ``PROVED`` / ``LANDED`` / ``DEAD_END`` / ``NEEDED_LEMMA`` /
     ``STRATEGY_PIVOT`` deltas into local Cortex (feeding ``cns_recall.py``
     Hebbian recall), auto-superseding competing local ``race:<K>`` semantic
     leases, emitting ``card_superseded`` wakeups, computing sync lag seconds,
     and updating pod heartbeat telemetry (delegating to ``cns_multipod`` when
     available, with safe fallback to ``.cns-board/fleet/pods.json``).
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import inspect
import ipaddress
import json
from pathlib import Path
import re
import shutil
import subprocess
import time
from typing import Any, Callable, Mapping, Optional, Sequence
import urllib.parse

if __package__:
    from . import cns_board
    from . import cns_cortex
    from . import cns_storage
else:  # pragma: no cover - direct framework/ import path
    import cns_board  # type: ignore[no-redef]
    import cns_cortex  # type: ignore[no-redef]
    import cns_storage  # type: ignore[no-redef]


CORTEX_REF_PREFIX: str = "refs/cns/cortex"
CORTEX_RECEIPT_REF_PREFIX: str = "refs/cns/cortex-receipts"
FLEET_DIR_NAME: str = "fleet"
FLEET_PODS_FILENAME: str = "pods.json"
SYNC_CURSOR_FILENAME: str = "sync_cursors.json"
MAX_DELTA_LIMIT: int = 5000
MAX_SEEN_FACT_IDS: int = 10_000
MAX_HTTP_RESPONSE_BYTES: int = 16 * 1024 * 1024
MAX_SYNC_RECEIPT_BYTES: int = 256 * 1024
MAX_CAS_RETRIES: int = 5
ZERO_OID: str = "0" * 40

_SCOPE_LATTICE = cns_storage.ScopeLattice()
_HEX_OID_RE = re.compile(r"^[0-9a-f]{40,64}$")
_POD_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_METADATA_HOST_DENYLIST: frozenset[str] = frozenset(
    {
        "metadata.google.internal",
        "metadata.goog",
        "169.254.169.254",
        "169.254.170.2",
        "fd00:ec2::254",
    }
)

HttpTransport = Callable[
    [str, str, Mapping[str, str], Optional[bytes]],
    tuple[int, Mapping[str, str], bytes],
]


class CortexSyncError(cns_cortex.CortexError):
    """Raised when a cross-pod Cortex delta sync operation fails."""

    status_code: int = 502


class CortexSyncSecurityError(cns_cortex.CortexPermissionError):
    """Raised when SSRF or PRIV-06 scope isolation checks fail closed."""

    status_code: int = 403


def _utc_now_iso() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _now_epoch_float() -> float:
    return time.time()


def _parse_iso_epoch(raw: str | None) -> float | None:
    text = str(raw or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _sanitize_pod_id(pod_id: str) -> str:
    clean = str(pod_id or "").strip()
    if not _POD_ID_RE.match(clean):
        raise ValueError(
            f"Invalid pod_id {pod_id!r}; must match {_POD_ID_RE.pattern}"
        )
    return clean


def _scope_hash(scope_id: str) -> str:
    norm = cns_storage.normalize_scope_id(scope_id)
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def _normalize_scope(
    scope_id: str | None,
    *,
    default: str = cns_storage.SCOPE_PUBLIC,
) -> str:
    raw = str(scope_id or "").strip()
    if not raw:
        return default
    return cns_storage.normalize_scope_id(raw)


def _resolve_root(repo_root: Path | str) -> Path:
    return cns_board.resolve_primary_repo_root(repo_root)


def _resolve_git_bin(git_bin: str | None) -> str:
    cand = str(git_bin or "").strip() or shutil.which("git") or "git"
    return cand


def _run_git(
    git_bin: str,
    cwd: Path,
    args: Sequence[str],
    *,
    input_bytes: bytes | None = None,
    timeout_s: float = 15.0,
) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(
            [git_bin, *args],
            cwd=str(cwd),
            input=input_bytes,
            capture_output=True,
            timeout=timeout_s,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise CortexSyncError(f"git {' '.join(args)} failed: {exc}") from exc


def _is_private_or_metadata_ip(host: str) -> bool:
    low = host.strip().lower().strip("[]")
    if low in _METADATA_HOST_DENYLIST:
        return True
    try:
        ip = ipaddress.ip_address(low)
    except ValueError:
        return False
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def _validate_relay_url(
    base_url: str,
    *,
    allowed_hosts: Sequence[str] | None,
    allow_insecure_http: bool = False,
) -> str:
    """Validate HTTP/HTTPS delta mirror URL against strict SSRF allowlist (fail-closed)."""
    raw = str(base_url or "").strip()
    if not raw:
        raise CortexSyncSecurityError("HTTP Cortex relay base_url is required")
    parsed = urllib.parse.urlsplit(raw)
    scheme = (parsed.scheme or "").lower()
    if scheme == "https":
        pass
    elif scheme == "http" and allow_insecure_http:
        pass
    else:
        raise CortexSyncSecurityError(
            f"Disallowed scheme {scheme!r} for HTTP Cortex relay (https required)"
        )
    if parsed.username or parsed.password:
        raise CortexSyncSecurityError(
            "Embedded credentials in HTTP Cortex relay URL are forbidden"
        )
    if parsed.query or parsed.fragment:
        raise CortexSyncSecurityError(
            "HTTP Cortex relay base_url must not contain query or fragment components"
        )
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise CortexSyncSecurityError("HTTP Cortex relay URL is missing hostname")
    if host in _METADATA_HOST_DENYLIST:
        raise CortexSyncSecurityError(
            f"Host {host!r} is denied by SSRF metadata protection"
        )
    norm_allowed = {
        str(h or "").strip().lower().rstrip(".")
        for h in (allowed_hosts or ())
        if str(h or "").strip()
    }
    if not norm_allowed:
        raise CortexSyncSecurityError(
            "HTTP Cortex relay requires a non-empty allowed_hosts allowlist (fail-closed)"
        )
    host_norm = host.rstrip(".")
    if host_norm not in norm_allowed:
        raise CortexSyncSecurityError(
            f"Host {host!r} is not in allowed_hosts allowlist"
        )
    if _is_private_or_metadata_ip(host_norm):
        # Even if listed, metadata/link-local IPs are always blocked.
        try:
            ip_obj = ipaddress.ip_address(host_norm.strip("[]"))
            if ip_obj.is_link_local or ip_obj.is_unspecified or ip_obj.is_multicast:
                raise CortexSyncSecurityError(
                    f"Link-local/unspecified host {host!r} is forbidden"
                )
        except ValueError:
            pass
        if not allow_insecure_http:
            raise CortexSyncSecurityError(
                f"Private/loopback IP literal {host!r} requires explicit allow_insecure_http=True"
            )
    if parsed.port is not None and not (1 <= parsed.port <= 65535):
        raise CortexSyncSecurityError(f"Invalid port {parsed.port!r} in relay URL")
    path = (parsed.path or "").rstrip("/")
    if ".." in path.split("/"):
        raise CortexSyncSecurityError("Path traversal segments in relay base_url are forbidden")
    netloc = parsed.netloc
    return urllib.parse.urlunsplit((scheme, netloc, path, "", ""))


def _is_local_private_scope(scope_id: str | None) -> bool:
    norm = _normalize_scope(scope_id, default=cns_storage.SCOPE_LOCAL_PRIVATE)
    return norm == cns_storage.SCOPE_LOCAL_PRIVATE


def _fact_identity_key(fact: Mapping[str, Any]) -> str:
    payload = fact.get("payload") if isinstance(fact.get("payload"), Mapping) else {}
    remote_fid = str(payload.get("remote_fact_id") or "").strip()
    if remote_fid:
        return remote_fid
    fid = str(fact.get("fact_id") or "").strip()
    origin_pod = str(fact.get("origin_pod_id") or payload.get("origin_pod_id") or "").strip()
    if origin_pod and fid:
        return f"{origin_pod}:{fid}"
    return fid


def _serialize_fact_for_sync(
    fact: Mapping[str, Any],
    *,
    pod_id: str,
) -> dict[str, Any]:
    raw_type = str(fact.get("fact_type") or "").strip().upper()
    if raw_type not in cns_cortex.VALID_FACT_TYPES:
        raise ValueError(f"Invalid fact_type {raw_type!r}")
    target_key = str(fact.get("target_key") or "").strip()
    if not target_key:
        raise ValueError("target_key is required for cortex sync")
    norm_scope = _normalize_scope(
        fact.get("scope_id"),
        default=cns_storage.SCOPE_LOCAL_PRIVATE,
    )
    seq = int(fact.get("seq") or 0)
    origin_pod = _sanitize_pod_id(str(fact.get("origin_pod_id") or pod_id))
    origin_seq = int(fact.get("origin_seq") or seq)
    fact_id = str(fact.get("fact_id") or "").strip()
    if not fact_id:
        digest = hashlib.sha256(
            f"{origin_pod}|{origin_seq}|{raw_type}|{target_key}".encode("utf-8")
        ).hexdigest()[:10]
        fact_id = f"CTX-{origin_seq:06d}-{digest}"
    payload = dict(fact.get("payload") or {}) if isinstance(fact.get("payload"), Mapping) else {}
    rec: dict[str, Any] = {
        "seq": seq,
        "origin_seq": origin_seq,
        "origin_pod_id": origin_pod,
        "fact_id": fact_id,
        "fact_type": raw_type,
        "target_key": target_key,
        "approach_hash": str(fact.get("approach_hash") or "").strip(),
        "scope_id": norm_scope,
        "author": str(fact.get("author") or "").strip(),
        "verify_receipt_sha": str(fact.get("verify_receipt_sha") or "").strip(),
        "payload": payload,
        "created_at": str(fact.get("created_at") or _utc_now_iso()),
    }
    encoded = json.dumps(rec, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(encoded) > cns_cortex.MAX_FACT_BYTES:
        raise ValueError(
            f"Cortex sync fact exceeds MAX_FACT_BYTES ({len(encoded)} > {cns_cortex.MAX_FACT_BYTES})"
        )
    return rec


def _iter_all_cortex_facts(
    repo_root: Path,
    *,
    viewer: cns_storage.ViewerContext,
    page_size: int = 1000,
) -> list[dict[str, Any]]:
    """Paginate ``list_cortex_facts`` across all visible facts in ascending ``seq`` order."""
    eff_page = max(1, min(1000, int(page_size)))
    cursor: str | None = None
    seen_cursors: set[str] = set()
    by_id: dict[str, dict[str, Any]] = {}
    fallback_rows: list[dict[str, Any]] = []
    while True:
        listed = cns_cortex.list_cortex_facts(
            repo_root,
            viewer=viewer,
            limit=eff_page,
            cursor=cursor,
        )
        for rec in listed.get("facts") or []:
            if not isinstance(rec, Mapping):
                continue
            fid = str(rec.get("fact_id") or "").strip()
            if fid:
                by_id[fid] = dict(rec)
            else:
                fallback_rows.append(dict(rec))
        has_more = bool(listed.get("has_more"))
        next_cursor = listed.get("next_cursor")
        if not has_more or next_cursor is None:
            break
        nc_str = str(next_cursor).strip()
        if not nc_str or nc_str in seen_cursors:
            break
        seen_cursors.add(nc_str)
        cursor = nc_str
    rows = list(by_id.values()) + fallback_rows
    rows.sort(
        key=lambda r: (
            int(r.get("seq") or 0),
            str(r.get("fact_id") or ""),
        )
    )
    return rows


def _ensure_bare_mirror(mirror_path: Path, git_bin: str) -> None:
    if (mirror_path / "HEAD").is_file() or (mirror_path / ".git").exists():
        return
    raise CortexSyncError(f"Git mirror repository does not exist at {mirror_path}")


class GitRefCortexSync:
    """Cross-pod Shared Cortex Delta Sync over ``refs/cns/cortex/<scope_hash>/<pod_id>``."""

    supports_per_pod_cursor: bool = True

    def __init__(
        self,
        repo_root: Path | str,
        mirror_path: Path | str,
        *,
        pod_id: str = "pod-local",
        git_bin: str | None = None,
    ) -> None:
        self.repo_root = _resolve_root(repo_root)
        self.mirror_path = Path(mirror_path).expanduser().resolve()
        self.pod_id = _sanitize_pod_id(pod_id)
        self.git_bin = _resolve_git_bin(git_bin)

    def _read_ref_oid(self, ref_name: str) -> str:
        proc = _run_git(
            self.git_bin,
            self.mirror_path,
            ["rev-parse", "--verify", "--quiet", ref_name],
        )
        if proc.returncode != 0:
            return ZERO_OID
        oid = proc.stdout.decode("utf-8", errors="replace").strip()
        return oid if _HEX_OID_RE.match(oid) else ZERO_OID

    def _read_ref_records(self, oid: str) -> list[dict[str, Any]]:
        if not oid or oid == ZERO_OID:
            return []
        proc = _run_git(self.git_bin, self.mirror_path, ["cat-file", "-p", oid])
        if proc.returncode != 0:
            raise CortexSyncError(
                f"Failed to read cortex blob {oid}: "
                f"{proc.stderr.decode('utf-8', errors='replace').strip()}"
            )
        out: list[dict[str, Any]] = []
        for raw_line in proc.stdout.decode("utf-8", errors="replace").splitlines():
            s = raw_line.strip()
            if not s:
                continue
            try:
                obj = json.loads(s)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                out.append(obj)
        return out

    def _write_ref_records_cas(
        self,
        ref_name: str,
        new_records: Sequence[Mapping[str, Any]],
    ) -> dict[str, Any]:
        for attempt in range(MAX_CAS_RETRIES):
            old_oid = self._read_ref_oid(ref_name)
            existing = self._read_ref_records(old_oid)
            merged_by_id: dict[str, dict[str, Any]] = {}
            for rec in existing:
                rid = str(rec.get("fact_id") or "")
                if rid:
                    merged_by_id[rid] = dict(rec)
            added = 0
            for rec in new_records:
                rid = str(rec.get("fact_id") or "")
                if not rid:
                    continue
                if rid not in merged_by_id:
                    added += 1
                merged_by_id[rid] = dict(rec)
            if added == 0 and old_oid != ZERO_OID:
                return {
                    "ref_name": ref_name,
                    "oid": old_oid,
                    "added": 0,
                    "total_facts": len(merged_by_id),
                }
            ordered = sorted(
                merged_by_id.values(),
                key=lambda r: (
                    int(r.get("origin_seq") or r.get("seq") or 0),
                    str(r.get("fact_id") or ""),
                ),
            )
            blob = (
                "\n".join(
                    json.dumps(r, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
                    for r in ordered
                )
                + ("\n" if ordered else "")
            ).encode("utf-8")
            hp = _run_git(
                self.git_bin,
                self.mirror_path,
                ["hash-object", "-w", "--stdin"],
                input_bytes=blob,
            )
            if hp.returncode != 0:
                raise CortexSyncError(
                    f"git hash-object failed: {hp.stderr.decode('utf-8', errors='replace').strip()}"
                )
            new_oid = hp.stdout.decode("utf-8", errors="replace").strip()
            if not _HEX_OID_RE.match(new_oid):
                raise CortexSyncError(f"Invalid OID from git hash-object: {new_oid!r}")
            # Atomic 3-arg update-ref CAS (old_oid=ZERO_OID asserts ref does not exist yet).
            up = _run_git(
                self.git_bin,
                self.mirror_path,
                ["update-ref", ref_name, new_oid, old_oid],
            )
            if up.returncode == 0:
                return {
                    "ref_name": ref_name,
                    "oid": new_oid,
                    "added": added,
                    "total_facts": len(ordered),
                    "bytes": len(blob),
                }
            if attempt + 1 < MAX_CAS_RETRIES:
                time.sleep(0.01 * (2**attempt))
        raise CortexSyncError(
            f"CAS conflict updating {ref_name} after {MAX_CAS_RETRIES} retries"
        )

    def _write_receipt_ref(
        self,
        scope_id: str,
        verify_receipt_sha: str,
        raw_bytes: bytes,
    ) -> str | None:
        if _is_local_private_scope(scope_id):
            return None
        sha_hex = cns_cortex._normalize_sha256_hex(verify_receipt_sha)
        if sha_hex is None or not raw_bytes or len(raw_bytes) > MAX_SYNC_RECEIPT_BYTES:
            return None
        if not cns_cortex._parse_and_validate_receipt_bytes(raw_bytes, sha_hex).get("valid"):
            return None
        ref_name = f"{CORTEX_RECEIPT_REF_PREFIX}/{_scope_hash(scope_id)}/{sha_hex}"
        if self._read_ref_oid(ref_name) != ZERO_OID:
            return ref_name
        hp = _run_git(
            self.git_bin,
            self.mirror_path,
            ["hash-object", "-w", "--stdin"],
            input_bytes=raw_bytes,
        )
        if hp.returncode != 0:
            return None
        new_oid = hp.stdout.decode("utf-8", errors="replace").strip()
        if not _HEX_OID_RE.match(new_oid):
            return None
        up = _run_git(
            self.git_bin,
            self.mirror_path,
            ["update-ref", ref_name, new_oid],
        )
        return ref_name if up.returncode == 0 else None

    def _hydrate_receipt_from_mirror(
        self,
        scope_id: str,
        verify_receipt_sha: str,
    ) -> bool:
        if _is_local_private_scope(scope_id):
            return False
        sha_hex = cns_cortex._normalize_sha256_hex(verify_receipt_sha)
        if sha_hex is None:
            return False
        ref_name = f"{CORTEX_RECEIPT_REF_PREFIX}/{_scope_hash(scope_id)}/{sha_hex}"
        oid = self._read_ref_oid(ref_name)
        if not oid or oid == ZERO_OID:
            return False
        proc = _run_git(self.git_bin, self.mirror_path, ["cat-file", "-p", oid])
        if proc.returncode != 0:
            return False
        blob_bytes = proc.stdout
        if not blob_bytes or len(blob_bytes) > MAX_SYNC_RECEIPT_BYTES:
            return False
        cached = cns_cortex.cache_verified_cortex_receipt_bytes(
            self.repo_root,
            blob_bytes,
            sha_hex,
            scope_id=scope_id,
        )
        return bool(cached.get("valid"))

    def push_facts(self, facts: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        """Push non-``local_private`` facts (and verified receipt blobs) to ``refs/cns/cortex*``."""
        _ensure_bare_mirror(self.mirror_path, self.git_bin)
        by_scope: dict[str, list[dict[str, Any]]] = {}
        skipped_private = 0
        receipt_refs_written = 0
        for raw_fact in facts:
            if not isinstance(raw_fact, Mapping):
                continue
            scope = _normalize_scope(
                raw_fact.get("scope_id"),
                default=cns_storage.SCOPE_LOCAL_PRIVATE,
            )
            # PRIV-06 strict isolation: local_private facts NEVER leave the local pod.
            if _is_local_private_scope(scope):
                skipped_private += 1
                continue
            norm = _serialize_fact_for_sync(raw_fact, pod_id=self.pod_id)
            by_scope.setdefault(scope, []).append(norm)
            rcpt_sha = str(norm.get("verify_receipt_sha") or "").strip()
            if rcpt_sha:
                scope_viewer = cns_storage.ViewerContext.create(
                    f"cortex-push:{self.pod_id}",
                    visible=frozenset({scope, cns_storage.SCOPE_PUBLIC}),
                )
                rcpt_bytes = cns_cortex.read_verified_cortex_receipt_bytes(
                    self.repo_root,
                    rcpt_sha,
                    scope_id=scope,
                    viewer=scope_viewer,
                )
                if rcpt_bytes is not None and self._write_receipt_ref(scope, rcpt_sha, rcpt_bytes):
                    receipt_refs_written += 1

        pushed = 0
        refs_written: list[dict[str, Any]] = []
        for scope, recs in sorted(by_scope.items()):
            ref_name = f"{CORTEX_REF_PREFIX}/{_scope_hash(scope)}/{self.pod_id}"
            info = self._write_ref_records_cas(ref_name, recs)
            info["scope_id"] = scope
            refs_written.append(info)
            pushed += int(info.get("added") or 0)
        return {
            "ok": True,
            "pod_id": self.pod_id,
            "pushed": pushed,
            "receipt_refs_written": receipt_refs_written,
            "skipped_private": skipped_private,
            "refs": refs_written,
        }

    def pull_facts(
        self,
        since_seq: int = 0,
        *,
        scope_id: str | None = None,
        limit: int = 500,
        pod_cursors: Mapping[str, int] | None = None,
        exclude_pod: str | None = None,
    ) -> list[dict[str, Any]]:
        """Pull incremental Cortex deltas from all sibling pods in the given scope."""
        _ensure_bare_mirror(self.mirror_path, self.git_bin)
        eff_scope = _normalize_scope(scope_id) if scope_id else cns_storage.SCOPE_PUBLIC
        if _is_local_private_scope(eff_scope):
            raise CortexSyncSecurityError(
                "Refusing to pull local_private facts from shared Git mirror (PRIV-06)"
            )
        eff_limit = max(1, min(MAX_DELTA_LIMIT, int(limit)))
        min_seq = max(0, int(since_seq))
        prefix = f"{CORTEX_REF_PREFIX}/{_scope_hash(eff_scope)}/"

        fp = _run_git(
            self.git_bin,
            self.mirror_path,
            ["for-each-ref", "--format=%(refname) %(objectname)", prefix],
        )
        if fp.returncode != 0:
            raise CortexSyncError(
                f"git for-each-ref {prefix} failed: "
                f"{fp.stderr.decode('utf-8', errors='replace').strip()}"
            )

        rows: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for line in fp.stdout.decode("utf-8", errors="replace").splitlines():
            parts = line.strip().split()
            if len(parts) != 2:
                continue
            ref_name, oid = parts
            ref_pod = ref_name.rsplit("/", 1)[-1]
            if exclude_pod and ref_pod == exclude_pod:
                continue
            pod_min = min_seq
            if pod_cursors and ref_pod in pod_cursors:
                pod_min = max(pod_min, int(pod_cursors.get(ref_pod) or 0))
            for rec in self._read_ref_records(oid):
                rec_scope = _normalize_scope(
                    rec.get("scope_id"),
                    default=cns_storage.SCOPE_LOCAL_PRIVATE,
                )
                # Defense in depth: never accept local_private or incomparable scopes.
                if _is_local_private_scope(rec_scope):
                    continue
                if rec_scope != eff_scope and not _SCOPE_LATTICE.leq(rec_scope, eff_scope):
                    continue
                rec_origin = str(rec.get("origin_pod_id") or ref_pod)
                if exclude_pod and rec_origin == exclude_pod:
                    continue
                rec_seq = int(rec.get("origin_seq") or rec.get("seq") or 0)
                if rec_seq <= pod_min:
                    continue
                rec_key = f"{rec_origin}:{rec.get('fact_id') or rec_seq}"
                if rec_key in seen_ids:
                    continue
                seen_ids.add(rec_key)
                item = dict(rec)
                item["origin_pod_id"] = rec_origin
                item["origin_seq"] = rec_seq
                rcpt_sha = str(item.get("verify_receipt_sha") or "").strip()
                if rcpt_sha:
                    if not self._hydrate_receipt_from_mirror(rec_scope, rcpt_sha) and rec_scope != eff_scope:
                        self._hydrate_receipt_from_mirror(eff_scope, rcpt_sha)
                rows.append(item)

        rows.sort(
            key=lambda r: (
                int(r.get("origin_seq") or r.get("seq") or 0),
                str(r.get("origin_pod_id") or ""),
                str(r.get("fact_id") or ""),
            )
        )
        return rows[:eff_limit]

    def sync_snapshot(
        self,
        repo_root: Path | str,
        *,
        viewer: cns_storage.ViewerContext | None = None,
    ) -> dict[str, Any]:
        """Export local visible non-``local_private`` facts into the shared Git mirror."""
        eff_root = _resolve_root(repo_root)
        eff_viewer = viewer if viewer is not None else cns_storage.ViewerContext.local_cli()
        facts = _iter_all_cortex_facts(eff_root, viewer=eff_viewer)
        push_res = self.push_facts(facts)
        return {
            "ok": True,
            "pod_id": self.pod_id,
            "mirror_path": str(self.mirror_path),
            "inspected": len(facts),
            **push_res,
        }


def _default_http_transport(
    method: str,
    url: str,
    headers: Mapping[str, str],
    body: bytes | None,
    *,
    allowed_hosts: frozenset[str] = frozenset(),
    timeout_s: float = 15.0,
) -> tuple[int, Mapping[str, str], bytes]:
    """Send HTTPS request via the repository's sanctioned SSRF-pinned opener."""
    if __package__:
        from . import cns_remote_transport  # type: ignore[attr-defined]  # noqa: PLC0415
    else:  # pragma: no cover
        import cns_remote_transport  # type: ignore[import-not-found]  # noqa: PLC0415

    opener = cns_remote_transport._build_ssrf_safe_opener(
        allowed_hosts=allowed_hosts,
        resolve_dns=True,
    )
    ur_req = cns_remote_transport.urllib.request
    ur_err = cns_remote_transport.urllib.error
    req = ur_req.Request(
        url,
        data=body,
        headers=dict(headers),
        method=method.upper(),
    )
    try:
        with opener.open(req, timeout=timeout_s) as resp:
            status = int(getattr(resp, "status", 200))
            resp_hdrs = {k.lower(): v for k, v in resp.headers.items()}
            data = resp.read(MAX_HTTP_RESPONSE_BYTES + 1)
            if len(data) > MAX_HTTP_RESPONSE_BYTES:
                raise CortexSyncError("HTTP Cortex relay response exceeded size limit")
            return status, resp_hdrs, data
    except ur_err.HTTPError as exc:
        err_body = exc.read(64 * 1024) if hasattr(exc, "read") else b""
        return int(exc.code), {}, err_body
    except (ur_err.URLError, OSError, TimeoutError, cns_remote_transport.RemoteTransportError) as exc:
        raise CortexSyncError(f"HTTP Cortex relay request failed: {exc}") from exc


class HttpCortexDeltaSync:
    """Optional R2/HTTP Shared Cortex delta mirror adapter with SSRF fail-closed validation."""

    supports_per_pod_cursor: bool = False

    def __init__(
        self,
        repo_root: Path | str,
        base_url: str,
        *,
        pod_id: str = "pod-local",
        allowed_hosts: Sequence[str] | None = None,
        transport: HttpTransport | None = None,
        allow_insecure_http: bool = False,
        auth_token: str | None = None,
        timeout_s: float = 15.0,
    ) -> None:
        self.repo_root = _resolve_root(repo_root)
        self.pod_id = _sanitize_pod_id(pod_id)
        self.allowed_hosts = frozenset(
            str(h or "").strip().lower().rstrip(".")
            for h in (allowed_hosts or ())
            if str(h or "").strip()
        )
        self.base_url = _validate_relay_url(
            base_url,
            allowed_hosts=list(self.allowed_hosts),
            allow_insecure_http=allow_insecure_http,
        )
        self.allow_insecure_http = bool(allow_insecure_http)
        self._auth_token = str(auth_token or "").strip() or None
        self._timeout_s = max(1.0, float(timeout_s))
        self._transport: HttpTransport = transport or (
            lambda m, u, h, b: _default_http_transport(
                m,
                u,
                h,
                b,
                allowed_hosts=self.allowed_hosts,
                timeout_s=self._timeout_s,
            )
        )

    def _headers(self, *, json_body: bool = False) -> dict[str, str]:
        hdrs: dict[str, str] = {
            "Accept": "application/json",
            "X-CNS-Pod-ID": self.pod_id,
        }
        if json_body:
            hdrs["Content-Type"] = "application/json"
        if self._auth_token:
            hdrs["Authorization"] = f"Bearer {self._auth_token}"
        return hdrs

    def push_facts(self, facts: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        """Push non-``local_private`` facts to the configured HTTP/R2 delta mirror."""
        outbound: list[dict[str, Any]] = []
        skipped_private = 0
        for raw_fact in facts:
            if not isinstance(raw_fact, Mapping):
                continue
            scope = _normalize_scope(
                raw_fact.get("scope_id"),
                default=cns_storage.SCOPE_LOCAL_PRIVATE,
            )
            if _is_local_private_scope(scope):
                skipped_private += 1
                continue
            norm_item = _serialize_fact_for_sync(raw_fact, pod_id=self.pod_id)
            rcpt_sha = str(norm_item.get("verify_receipt_sha") or "").strip()
            raw_inline_blob = raw_fact.get("verify_receipt_blob")
            if isinstance(raw_inline_blob, str) and raw_inline_blob and rcpt_sha:
                sha_hex = cns_cortex._normalize_sha256_hex(rcpt_sha)
                blob_bytes = raw_inline_blob.encode("utf-8")
                if (
                    sha_hex is not None
                    and len(blob_bytes) <= MAX_SYNC_RECEIPT_BYTES
                    and cns_cortex._parse_and_validate_receipt_bytes(blob_bytes, sha_hex).get("valid")
                ):
                    norm_item["verify_receipt_blob"] = raw_inline_blob
            elif rcpt_sha:
                scope_viewer = cns_storage.ViewerContext.create(
                    f"http-cortex-push:{self.pod_id}",
                    visible=frozenset({scope, cns_storage.SCOPE_PUBLIC}),
                )
                rcpt_bytes = cns_cortex.read_verified_cortex_receipt_bytes(
                    self.repo_root,
                    rcpt_sha,
                    scope_id=scope,
                    viewer=scope_viewer,
                )
                if rcpt_bytes is not None and len(rcpt_bytes) <= MAX_SYNC_RECEIPT_BYTES:
                    norm_item["verify_receipt_blob"] = rcpt_bytes.decode("utf-8")
            outbound.append(norm_item)
        if not outbound:
            return {
                "ok": True,
                "pod_id": self.pod_id,
                "pushed": 0,
                "skipped_private": skipped_private,
            }
        url = f"{self.base_url}/v1/cortex/facts"
        body = json.dumps(
            {"pod_id": self.pod_id, "facts": outbound},
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        status, _hdrs, resp_bytes = self._transport(
            "POST",
            url,
            self._headers(json_body=True),
            body,
        )
        if not (200 <= int(status) < 300):
            raise CortexSyncError(
                f"HTTP Cortex push failed with status {status}: "
                f"{resp_bytes.decode('utf-8', errors='replace')[:200]}"
            )
        parsed: dict[str, Any] = {}
        if resp_bytes:
            try:
                raw_obj = json.loads(resp_bytes.decode("utf-8", errors="replace"))
                if isinstance(raw_obj, dict):
                    parsed = raw_obj
            except json.JSONDecodeError as exc:
                raise CortexSyncError(f"Invalid JSON from HTTP Cortex push: {exc}") from exc
        pushed_count = int(parsed.get("pushed", len(outbound)))
        return {
            "ok": True,
            "pod_id": self.pod_id,
            "pushed": pushed_count,
            "skipped_private": skipped_private,
        }

    def pull_facts(
        self,
        since_seq: int = 0,
        *,
        scope_id: str | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        """Pull incremental Cortex deltas from the HTTP/R2 delta mirror."""
        eff_scope = _normalize_scope(scope_id) if scope_id else cns_storage.SCOPE_PUBLIC
        if _is_local_private_scope(eff_scope):
            raise CortexSyncSecurityError(
                "Refusing to pull local_private facts over HTTP Cortex relay (PRIV-06)"
            )
        eff_limit = max(1, min(MAX_DELTA_LIMIT, int(limit)))
        qs = urllib.parse.urlencode(
            {
                "scope_id": eff_scope,
                "since_seq": str(max(0, int(since_seq))),
                "limit": str(eff_limit),
                "exclude_pod": self.pod_id,
            }
        )
        url = f"{self.base_url}/v1/cortex/facts?{qs}"
        status, _hdrs, resp_bytes = self._transport(
            "GET",
            url,
            self._headers(json_body=False),
            None,
        )
        if not (200 <= int(status) < 300):
            raise CortexSyncError(
                f"HTTP Cortex pull failed with status {status}: "
                f"{resp_bytes.decode('utf-8', errors='replace')[:200]}"
            )
        try:
            payload = json.loads(resp_bytes.decode("utf-8", errors="replace"))
        except json.JSONDecodeError as exc:
            raise CortexSyncError(f"Invalid JSON from HTTP Cortex pull: {exc}") from exc
        raw_list: list[Any]
        if isinstance(payload, list):
            raw_list = payload
        elif isinstance(payload, dict) and isinstance(payload.get("facts"), list):
            raw_list = list(payload["facts"])
        else:
            raise CortexSyncError("HTTP Cortex pull returned unexpected payload shape")

        rows: list[dict[str, Any]] = []
        min_seq = max(0, int(since_seq))
        for raw_rec in raw_list:
            if not isinstance(raw_rec, Mapping):
                continue
            rec_scope = _normalize_scope(
                raw_rec.get("scope_id"),
                default=cns_storage.SCOPE_LOCAL_PRIVATE,
            )
            if _is_local_private_scope(rec_scope):
                continue
            if rec_scope != eff_scope and not _SCOPE_LATTICE.leq(rec_scope, eff_scope):
                continue
            rec_seq = int(raw_rec.get("origin_seq") or raw_rec.get("seq") or 0)
            if rec_seq <= min_seq:
                continue
            item = dict(raw_rec)
            raw_blob = item.pop("verify_receipt_blob", None)
            rcpt_sha = str(item.get("verify_receipt_sha") or "").strip()
            if isinstance(raw_blob, str) and raw_blob and rcpt_sha:
                blob_bytes = raw_blob.encode("utf-8")
                if len(blob_bytes) <= MAX_SYNC_RECEIPT_BYTES:
                    cns_cortex.cache_verified_cortex_receipt_bytes(
                        self.repo_root,
                        blob_bytes,
                        rcpt_sha,
                        scope_id=rec_scope,
                    )
            item["scope_id"] = rec_scope
            item["origin_seq"] = rec_seq
            item["origin_pod_id"] = str(raw_rec.get("origin_pod_id") or "remote")
            rows.append(item)

        rows.sort(
            key=lambda r: (
                int(r.get("origin_seq") or r.get("seq") or 0),
                str(r.get("origin_pod_id") or ""),
                str(r.get("fact_id") or ""),
            )
        )
        return rows[:eff_limit]

    def sync_snapshot(
        self,
        repo_root: Path | str,
        *,
        viewer: cns_storage.ViewerContext | None = None,
    ) -> dict[str, Any]:
        """Export local visible non-``local_private`` facts to the HTTP/R2 delta mirror."""
        eff_root = _resolve_root(repo_root)
        eff_viewer = viewer if viewer is not None else cns_storage.ViewerContext.local_cli()
        facts = _iter_all_cortex_facts(eff_root, viewer=eff_viewer)
        push_res = self.push_facts(facts)
        return {
            "ok": True,
            "pod_id": self.pod_id,
            "base_url": self.base_url,
            "inspected": len(facts),
            **push_res,
        }


def _cursor_state_path(
    root: Path,
    *,
    scope_id: str = cns_storage.SCOPE_PUBLIC,
) -> Path:
    eff_scope = _normalize_scope(scope_id)
    fname = f"sync_cursors_{_scope_hash(eff_scope)}.json"
    return cns_board.board_dir(root) / cns_cortex.CORTEX_DIR_NAME / fname


def _fleet_pods_path(root: Path) -> Path:
    return cns_board.board_dir(root) / FLEET_DIR_NAME / FLEET_PODS_FILENAME


def _load_cursor_state(
    root: Path,
    *,
    scope_id: str = cns_storage.SCOPE_PUBLIC,
) -> dict[str, Any]:
    eff_scope = _normalize_scope(scope_id)
    raw = cns_board._spi_read_text(root, _cursor_state_path(root, scope_id=eff_scope))
    default: dict[str, Any] = {
        "version": 1,
        "scope_id": eff_scope,
        "last_seq": 0,
        "last_seq_by_pod": {},
        "last_pushed_seq": 0,
        "seen_fact_ids": [],
        "last_sync_at": "",
        "last_lag_s": 0.0,
    }
    if not raw:
        return default
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            default.update(parsed)
    except json.JSONDecodeError:
        pass
    default["scope_id"] = eff_scope
    if not isinstance(default.get("last_seq_by_pod"), dict):
        default["last_seq_by_pod"] = {}
    if not isinstance(default.get("seen_fact_ids"), list):
        default["seen_fact_ids"] = []
    return default


def _save_cursor_state(
    root: Path,
    state: dict[str, Any],
    *,
    scope_id: str = cns_storage.SCOPE_PUBLIC,
) -> None:
    eff_scope = _normalize_scope(scope_id)
    seen = list(state.get("seen_fact_ids") or [])
    if len(seen) > MAX_SEEN_FACT_IDS:
        state["seen_fact_ids"] = seen[-MAX_SEEN_FACT_IDS:]
    state["scope_id"] = eff_scope
    state["updated_at"] = _utc_now_iso()
    cns_board._spi_write_json(
        root,
        _cursor_state_path(root, scope_id=eff_scope),
        state,
        scope_id=eff_scope,
        indent=2,
        mode=0o600,
    )


def _record_pod_heartbeat(
    root: Path,
    *,
    pod_id: str,
    domain: str,
    active_agents: int | None,
    cortex_sync_lag_s: float,
    mirror_health: Mapping[str, Any] | None,
    scope_id: str,
    status: str = "healthy",
) -> dict[str, Any]:
    """Update pod heartbeat via ``cns_multipod`` when importable, else fallback SPI write."""
    eff_agents = int(active_agents) if active_agents is not None else None
    eff_mh = dict(mirror_health) if isinstance(mirror_health, Mapping) else None
    mp_mod: Any = None
    try:
        if __package__:
            from . import cns_multipod as _mp_mod  # type: ignore[attr-defined]  # noqa: PLC0415
            mp_mod = _mp_mod
        else:  # pragma: no cover
            import cns_multipod as _mp_mod2  # type: ignore[import-not-found]  # noqa: PLC0415
            mp_mod = _mp_mod2
    except ImportError:
        mp_mod = None
    if mp_mod is not None and hasattr(mp_mod, "register_pod_heartbeat"):
        try:
            return mp_mod.register_pod_heartbeat(
                root,
                pod_id=pod_id,
                domain=domain,
                active_agents=eff_agents,
                cortex_sync_lag_s=round(float(cortex_sync_lag_s), 3),
                mirror_health=eff_mh,
                status=status,
                scope_id=scope_id,
            )
        except (TypeError, ValueError) as exc:
            # Allow seamless fallback when an older cns_multipod rejects None telemetry.
            if eff_agents is not None or "active_agents" not in str(exc):
                raise

    pods_path = _fleet_pods_path(root)
    raw = cns_board._spi_read_text(root, pods_path)
    doc: dict[str, Any] = {"version": 1, "pods": {}}
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                doc.update(parsed)
        except json.JSONDecodeError:
            pass
    if not isinstance(doc.get("pods"), dict):
        doc["pods"] = {}
    now_iso = _utc_now_iso()
    now_ep = _now_epoch_float()
    existing = doc["pods"].get(pod_id)
    prev_agents = int(existing.get("active_agents") or 0) if isinstance(existing, dict) else 0
    prev_max = int(existing.get("max_agents_hint") or 200) if isinstance(existing, dict) else 200
    prev_mh = existing.get("mirror_health") if isinstance(existing, dict) else None
    entry: dict[str, Any] = {
        "pod_id": pod_id,
        "domain": domain,
        "scope_id": scope_id,
        "status": status,
        "active_agents": max(0, eff_agents if eff_agents is not None else prev_agents),
        "max_agents_hint": prev_max,
        "cortex_sync_lag_s": round(max(0.0, float(cortex_sync_lag_s)), 3),
        "mirror_health": eff_mh if eff_mh is not None else prev_mh,
        "last_heartbeat_at": now_iso,
        "last_heartbeat_epoch": int(now_ep),
        "heartbeat_epoch": now_ep,
    }
    doc["pods"][pod_id] = entry
    doc["updated_at"] = now_iso
    backing_scope = (
        cns_storage.SCOPE_LOCAL_PRIVATE
        if any(
            isinstance(p, Mapping)
            and _normalize_scope(p.get("scope_id"), default=cns_storage.SCOPE_LOCAL_PRIVATE)
            != cns_storage.SCOPE_PUBLIC
            for p in doc["pods"].values()
        )
        else cns_storage.SCOPE_PUBLIC
    )
    cns_board._spi_write_json(
        root,
        pods_path,
        doc,
        scope_id=backing_scope,
        indent=2,
        mode=0o600,
    )
    return {"ok": True, "pod": entry}


def _pull_with_adapter(
    sync_adapter: cns_cortex.CortexSync,
    *,
    scope_id: str,
    since_seq: int,
    pod_cursors: Mapping[str, int],
    limit: int,
    pod_id: str,
) -> list[dict[str, Any]]:
    sig_params: dict[str, inspect.Parameter] = {}
    has_var_kw = False
    try:
        sig = inspect.signature(sync_adapter.pull_facts)
        sig_params = dict(sig.parameters)
        has_var_kw = any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig_params.values()
        )
    except (TypeError, ValueError):
        pass
    kwargs: dict[str, Any] = {"scope_id": scope_id, "limit": limit}
    use_per_pod = bool(getattr(sync_adapter, "supports_per_pod_cursor", False))
    if use_per_pod and (has_var_kw or "pod_cursors" in sig_params):
        kwargs["pod_cursors"] = dict(pod_cursors)
        eff_since = 0
    else:
        eff_since = since_seq
    if has_var_kw or "exclude_pod" in sig_params:
        kwargs["exclude_pod"] = pod_id
    return list(sync_adapter.pull_facts(eff_since, **kwargs))


def sync_cortex_wave(
    repo_root: Path | str,
    sync_adapter: cns_cortex.CortexSync,
    *,
    pod_id: str,
    scope_id: str = cns_storage.SCOPE_PUBLIC,
    domain: str = "default",
    viewer: cns_storage.ViewerContext | None = None,
    max_pull: int = 500,
    export_local: bool = True,
    post_board_message: bool = False,
    active_agents: int | None = None,
    mirror_health: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Run one cross-pod Shared Cortex sync wave into local Cortex & Hebbian recall."""
    clean_pod = _sanitize_pod_id(pod_id)
    eff_scope = _normalize_scope(scope_id)
    if _is_local_private_scope(eff_scope):
        raise CortexSyncSecurityError(
            "Refusing to run cross-pod Cortex sync wave on local_private scope (PRIV-06)"
        )
    root = _resolve_root(repo_root)
    eff_viewer = (
        viewer
        if viewer is not None
        else cns_storage.ViewerContext.create(
            f"cortex-sync:{clean_pod}",
            visible=frozenset({eff_scope}),
        )
    )
    if not eff_viewer.can_see(eff_scope):
        raise CortexSyncSecurityError(
            f"Viewer {eff_viewer.viewer_id!r} lacks clearance for scope {eff_scope!r}"
        )

    cursor_state = _load_cursor_state(root, scope_id=eff_scope)
    seen_list = list(cursor_state.get("seen_fact_ids") or [])
    seen_set: set[str] = set(seen_list)
    last_seq = int(cursor_state.get("last_seq") or 0)
    last_seq_by_pod: dict[str, int] = {
        str(k): int(v or 0)
        for k, v in (cursor_state.get("last_seq_by_pod") or {}).items()
    }
    last_pushed_seq = int(cursor_state.get("last_pushed_seq") or 0)

    pushed = 0
    skipped_private_out = 0
    if export_local:
        all_local_facts = _iter_all_cortex_facts(root, viewer=eff_viewer)
        local_new: list[dict[str, Any]] = []
        max_local_seq = last_pushed_seq
        for rec in all_local_facts:
            seq = int(rec.get("seq") or 0)
            if seq <= last_pushed_seq:
                continue
            rec_scope = _normalize_scope(
                rec.get("scope_id"),
                default=cns_storage.SCOPE_LOCAL_PRIVATE,
            )
            if _is_local_private_scope(rec_scope):
                skipped_private_out += 1
                continue
            if rec_scope != eff_scope:
                continue
            payload = rec.get("payload") if isinstance(rec.get("payload"), Mapping) else {}
            if payload.get("origin_pod_id") and str(payload.get("origin_pod_id")) != clean_pod:
                # Avoid re-echoing remote facts imported from another pod in this scope.
                max_local_seq = max(max_local_seq, seq)
                continue
            norm_out = dict(rec)
            norm_out["origin_pod_id"] = clean_pod
            norm_out["origin_seq"] = seq
            local_new.append(norm_out)
            max_local_seq = max(max_local_seq, seq)
        if local_new:
            push_res = sync_adapter.push_facts(local_new)
            pushed = int(push_res.get("pushed") or 0)
            skipped_private_out += int(push_res.get("skipped_private") or 0)
            last_pushed_seq = max_local_seq
        else:
            last_pushed_seq = max_local_seq

    remote_facts = _pull_with_adapter(
        sync_adapter,
        scope_id=eff_scope,
        since_seq=last_seq,
        pod_cursors=last_seq_by_pod,
        limit=max_pull,
        pod_id=clean_pod,
    )

    now_ep = _now_epoch_float()
    ingested = 0
    skipped_private_in = 0
    skipped_duplicate = 0
    superseded_leases: list[dict[str, Any]] = []
    superseded_wakeups: list[dict[str, Any]] = []
    lags: list[float] = []

    for rfact in remote_facts:
        if not isinstance(rfact, Mapping):
            continue
        r_scope = _normalize_scope(
            rfact.get("scope_id"),
            default=cns_storage.SCOPE_LOCAL_PRIVATE,
        )
        if _is_local_private_scope(r_scope) or (
            r_scope != eff_scope and not _SCOPE_LATTICE.leq(r_scope, eff_scope)
        ):
            skipped_private_in += 1
            continue
        origin_pod = str(rfact.get("origin_pod_id") or "remote").strip()
        if origin_pod == clean_pod:
            skipped_duplicate += 1
            continue
        origin_seq = int(rfact.get("origin_seq") or rfact.get("seq") or 0)
        id_key = _fact_identity_key(rfact)
        if id_key and id_key in seen_set:
            skipped_duplicate += 1
            if origin_seq > last_seq_by_pod.get(origin_pod, 0):
                last_seq_by_pod[origin_pod] = origin_seq
            last_seq = max(last_seq, origin_seq)
            continue

        ftype = str(rfact.get("fact_type") or "").strip().upper()
        if ftype not in cns_cortex.VALID_FACT_TYPES:
            continue
        target_key = str(rfact.get("target_key") or "").strip()
        if not target_key:
            continue

        created_ts = _parse_iso_epoch(str(rfact.get("created_at") or ""))
        if created_ts is not None:
            lags.append(max(0.0, now_ep - created_ts))

        base_payload = (
            dict(rfact.get("payload") or {})
            if isinstance(rfact.get("payload"), Mapping)
            else {}
        )
        raw_holder = str(base_payload.get("holder") or rfact.get("author") or "winner").strip()
        remote_holder = raw_holder if raw_holder.startswith(f"{origin_pod}:") else f"{origin_pod}:{raw_holder}"
        merged_payload = {
            **base_payload,
            "remote_fact_id": str(rfact.get("fact_id") or id_key),
            "origin_pod_id": origin_pod,
            "origin_seq": origin_seq,
            "holder": remote_holder,
            "synced_at": _utc_now_iso(),
        }
        # Respect MAX_FACT_BYTES cleanly when adding provenance fields.
        if len(json.dumps(merged_payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > (
            cns_cortex.MAX_FACT_BYTES - 512
        ):
            merged_payload = {
                "remote_fact_id": str(rfact.get("fact_id") or id_key),
                "origin_pod_id": origin_pod,
                "origin_seq": origin_seq,
                "holder": remote_holder,
                "summary": str(base_payload.get("summary") or base_payload.get("signature") or "")[:240],
                "synced_at": _utc_now_iso(),
            }

        rcpt_sha_in = str(rfact.get("verify_receipt_sha") or "").strip()
        raw_inline_rcpt = rfact.get("verify_receipt_blob")
        if isinstance(raw_inline_rcpt, str) and raw_inline_rcpt and rcpt_sha_in:
            rcpt_bytes_in = raw_inline_rcpt.encode("utf-8")
            if len(rcpt_bytes_in) <= MAX_SYNC_RECEIPT_BYTES:
                cns_cortex.cache_verified_cortex_receipt_bytes(
                    root,
                    rcpt_bytes_in,
                    rcpt_sha_in,
                    scope_id=eff_scope,
                )

        pub_res = cns_cortex.publish_fact(
            root,
            fact_type=ftype,
            target_key=target_key,
            payload=merged_payload,
            scope_id=eff_scope,
            approach_hash=str(rfact.get("approach_hash") or ""),
            verify_receipt_sha=rcpt_sha_in,
            author=remote_holder,
            holder=remote_holder,
            viewer=eff_viewer,
            post_board_message=post_board_message,
        )
        ingested += 1
        if id_key:
            seen_set.add(id_key)
            seen_list.append(id_key)
        if origin_seq > last_seq_by_pod.get(origin_pod, 0):
            last_seq_by_pod[origin_pod] = origin_seq
        last_seq = max(last_seq, origin_seq)
        superseded_leases.extend(list(pub_res.get("superseded_leases") or []))
        superseded_wakeups.extend(list(pub_res.get("superseded_wakeups") or []))

    sync_lag_s = round(max(lags), 3) if lags else 0.0
    cursor_state["last_seq"] = last_seq
    cursor_state["last_seq_by_pod"] = last_seq_by_pod
    cursor_state["last_pushed_seq"] = last_pushed_seq
    cursor_state["seen_fact_ids"] = seen_list
    cursor_state["last_sync_at"] = _utc_now_iso()
    cursor_state["last_lag_s"] = sync_lag_s
    _save_cursor_state(root, cursor_state, scope_id=eff_scope)

    hb_res = _record_pod_heartbeat(
        root,
        pod_id=clean_pod,
        domain=domain,
        active_agents=active_agents,
        cortex_sync_lag_s=sync_lag_s,
        mirror_health=mirror_health,
        scope_id=eff_scope,
    )

    return {
        "ok": True,
        "pod_id": clean_pod,
        "scope_id": eff_scope,
        "pushed": pushed,
        "pulled": len(remote_facts),
        "ingested": ingested,
        "skipped_private": skipped_private_out + skipped_private_in,
        "skipped_duplicate": skipped_duplicate,
        "superseded_leases": superseded_leases,
        "superseded_wakeups": superseded_wakeups,
        "cortex_sync_lag_s": sync_lag_s,
        "last_seq": last_seq,
        "last_seq_by_pod": dict(last_seq_by_pod),
        "heartbeat": hb_res.get("pod") if isinstance(hb_res, Mapping) else None,
    }
