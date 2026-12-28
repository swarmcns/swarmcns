# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Tier-2 Distributed LeaseProvider implementations (Git-ref CAS & HTTP/HTTPS JSON CAS).

Pure Python 3.9+ stdlib module (zero third-party deps, zero top-level
``sqlite3`` imports, zero raw filesystem IO, zero artificial agent-count caps).

Provides:
  1. ``GitRefLeaseProvider`` — atomic 3-arg ``git update-ref`` CAS fencing
     leases over ``refs/cns/leases/<shard>/<hash>`` (works on bare mirrors or
     local repos, zero working-tree mutation).
  2. ``HttpLeaseProvider`` — pluggable HTTPS JSON CAS client with fail-closed
     SSRF/host allowlist validation (reusing ``cns_remote_transport``) and an
     injectable ``transport`` callable for zero-socket unit tests.
  3. ``load_lease_provider(repo_root, cfg)`` — resolves built-in providers or
     policy-allowlisted ``module:Class`` plugins via ``allowed_lease_providers``.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import time
from typing import Any, Callable, ContextManager, Iterator, Mapping, Optional
import urllib.parse
import uuid

if __package__:
    from . import cns_config
    from . import cns_multipod
    from . import cns_remote_transport
    from . import cns_storage
    from . import cns_storage_leases
else:  # pragma: no cover - direct framework/ import path
    import cns_config  # type: ignore[no-redef]
    import cns_multipod  # type: ignore[no-redef]
    import cns_remote_transport  # type: ignore[no-redef]
    import cns_storage  # type: ignore[no-redef]
    import cns_storage_leases  # type: ignore[no-redef]

StalePodEpochError = cns_multipod.StalePodEpochError
_HOLDER_POD_EPOCH_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]{0,63})@(?:epoch_)?(\d+):")


LEASE_REF_PREFIX = "refs/cns/leases"
MUTEX_REF_PREFIX = "refs/cns/leases/mutex"
LEASE_BLOB_NAME = "lease.json"
MIN_LEASE_TTL_S = 60
MAX_LEASE_TTL_S = 86_400
DEFAULT_CAS_RETRIES = 6
DEFAULT_CLOCK_SKEW_GRACE_S = 60
DEFAULT_GIT_TIMEOUT_S = 30.0
_ZERO_OID_SHA1 = "0" * 40
_HEX_OID_RE = re.compile(r"^[0-9a-f]{40,64}$")
_GIT_PLUMBING_SAFE_FLAGS: tuple[str, ...] = (
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "core.fsmonitor=false",
)

HttpTransportFn = Callable[
    [str, str, Optional[dict[str, Any]], dict[str, str]],
    tuple[int, dict[str, Any]],
]


def _git_env() -> dict[str, str]:
    env = dict(os.environ)
    env["LC_ALL"] = "C"
    env["LANG"] = "C"
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_PAGER"] = "cat"
    env.setdefault("GIT_AUTHOR_NAME", "SwarmCNS Lease")
    env.setdefault("GIT_AUTHOR_EMAIL", "lease@swarmcns.local")
    env.setdefault("GIT_COMMITTER_NAME", "SwarmCNS Lease")
    env.setdefault("GIT_COMMITTER_EMAIL", "lease@swarmcns.local")
    return env


def _run_git(
    cwd: Path,
    args: list[str],
    *,
    git_bin: str | None = None,
    input_bytes: bytes | None = None,
    timeout: float = DEFAULT_GIT_TIMEOUT_S,
) -> subprocess.CompletedProcess[bytes]:
    exe = git_bin or "git"
    return subprocess.run(
        [exe, *_GIT_PLUMBING_SAFE_FLAGS, *args],
        cwd=str(cwd),
        env=_git_env(),
        input=input_bytes,
        capture_output=True,
        timeout=timeout,
        check=False,
    )


def _lease_ref_for(resource: cns_storage.ObjRef, *, prefix: str = LEASE_REF_PREFIX) -> str:
    digest = hashlib.sha256(resource.uri.encode("utf-8")).hexdigest()
    shard = digest[:2]
    return f"{prefix}/{shard}/{digest[:32]}"


def _validate_holder(holder: str) -> str:
    clean = str(holder or "").strip()
    if not clean:
        raise cns_storage_leases.LeaseError("holder must not be empty", code="invalid_holder")
    return clean


def _validate_ttl(ttl_s: int) -> int:
    if isinstance(ttl_s, bool) or not isinstance(ttl_s, int):
        raise cns_storage_leases.LeaseError(f"ttl_s must be an integer, got {ttl_s!r}", code="invalid_ttl")
    if ttl_s < MIN_LEASE_TTL_S or ttl_s > MAX_LEASE_TTL_S:
        raise cns_storage_leases.LeaseError(
            f"ttl_s must be between {MIN_LEASE_TTL_S} and {MAX_LEASE_TTL_S}, got {ttl_s}",
            code="invalid_ttl",
        )
    return int(ttl_s)


def _record_from_payload(
    resource: cns_storage.ObjRef,
    payload: Mapping[str, Any],
    *,
    raw_ref: str | None = None,
) -> cns_storage_leases.LeaseRecord:
    raw_status = str(payload.get("status") or "active").strip().lower()
    if raw_status not in cns_storage_leases.VALID_LEASE_STATUSES:
        raw_status = "expired"
    token = int(payload.get("fencing_token") or 1)
    claim_epoch = payload.get("claim_epoch")
    return cns_storage_leases.LeaseRecord(
        resource=resource,
        holder=str(payload.get("holder") or ""),
        fencing_token=max(1, token),
        status=raw_status,  # type: ignore[arg-type]
        claim_epoch=int(claim_epoch) if isinstance(claim_epoch, int) and not isinstance(claim_epoch, bool) else None,
        ttl_s=int(payload.get("ttl_s") or 0),
        acquired_at_epoch=float(payload.get("acquired_at_epoch") or 0.0),
        renewed_at_epoch=float(payload.get("renewed_at_epoch") or 0.0),
        expires_at_epoch=float(payload.get("expires_at_epoch") or 0.0),
        lease_id=str(payload.get("lease_id") or ""),
        revoked_by=str(payload["revoked_by"]) if payload.get("revoked_by") else None,
        revoke_reason=str(payload["revoke_reason"]) if payload.get("revoke_reason") else None,
        lock_kind="ttl_lease",
        raw_ref=raw_ref or (str(payload["raw_ref"]) if payload.get("raw_ref") else None),
    )


def _parse_holder_pod_epoch(holder: str) -> tuple[str | None, int | None]:
    m = _HOLDER_POD_EPOCH_RE.match(str(holder or "").strip())
    if not m:
        return None, None
    return m.group(1), int(m.group(2))


def _record_to_payload(
    rec: cns_storage_leases.LeaseRecord,
    *,
    pod_id: str | None = None,
    pod_epoch: int | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "version": 1,
        "resource_uri": rec.resource.uri,
        "holder": rec.holder,
        "fencing_token": int(rec.fencing_token),
        "status": rec.status,
        "claim_epoch": rec.claim_epoch,
        "ttl_s": int(rec.ttl_s),
        "acquired_at_epoch": float(rec.acquired_at_epoch),
        "renewed_at_epoch": float(rec.renewed_at_epoch),
        "expires_at_epoch": float(rec.expires_at_epoch),
        "lease_id": rec.lease_id,
        "revoked_by": rec.revoked_by,
        "revoke_reason": rec.revoke_reason,
        "lock_kind": "ttl_lease",
    }
    if pod_id is not None and str(pod_id).strip():
        out["pod_id"] = str(pod_id).strip()
    if pod_epoch is not None:
        out["pod_epoch"] = int(pod_epoch)
    return out


def _evaluate_fence(
    resource: cns_storage.ObjRef,
    rec: cns_storage_leases.LeaseRecord | None,
    *,
    holder: str,
    fencing_token: int,
    claim_epoch: int | None = None,
    now_epoch: float | None = None,
) -> cns_storage_leases.FenceVerdict:
    now = time.time() if now_epoch is None else float(now_epoch)
    exists = rec is not None
    revoked = bool(rec is not None and rec.status == "revoked")
    expired = bool(rec is None or rec.status == "released" or rec.is_expired(now))
    holder_matches = bool(rec is not None and rec.holder == holder)
    token_current = bool(rec is not None and int(rec.fencing_token) == int(fencing_token))
    decision = cns_storage_leases.evaluate_multi_mount_lease_gate(
        is_revoke_op=False,
        actor_is_human=False,
        mount_order_monotonic=True,
        lease_exists=exists,
        lease_revoked=revoked,
        lease_expired=expired,
        holder_matches=holder_matches,
        fencing_token_current=token_current,
    )
    allowed = decision == "allow_write"
    reason = ""
    if allowed and claim_epoch is not None and rec is not None and rec.claim_epoch is not None:
        if int(claim_epoch) < int(rec.claim_epoch):
            allowed = False
            decision = "deny_stale_claim_epoch"
            reason = f"Stale claim_epoch {claim_epoch} < current {rec.claim_epoch}"
    elif not allowed:
        reason = f"Fence check denied: {decision}"
    return cns_storage_leases.FenceVerdict(
        allowed=allowed,
        code=decision,
        reason=reason,
        resource=resource,
        holder=holder,
        fencing_token=int(fencing_token),
        current_token=rec.fencing_token if rec is not None else None,
        claim_epoch=claim_epoch,
        lease=rec,
    )


# ---------------------------------------------------------------------------
# 1. GitRefLeaseProvider (atomic 3-arg git update-ref CAS on bare mirrors)
# ---------------------------------------------------------------------------


def _extract_server_now_epoch(
    body: Mapping[str, Any] | None,
    rec_data: Mapping[str, Any] | None = None,
) -> float | None:
    """Extract a positive finite server-reported epoch timestamp when provided."""
    for src in (body, rec_data):
        if not isinstance(src, Mapping):
            continue
        for key in ("server_now_epoch", "now_epoch"):
            val = src.get(key)
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                fval = float(val)
                if math.isfinite(fval) and fval > 0.0:
                    return fval
    return None


class GitRefLeaseProvider:
    """Sharded Git-ref CAS :class:`cns_storage_leases.LeaseProvider` (zero artificial caps)."""

    def __init__(
        self,
        mirror_path: Path | str,
        *,
        repo_root: Path | str | None = None,
        git_bin: str | None = None,
        mount_id: str = cns_storage.DEFAULT_MOUNT,
        cas_retries: int = DEFAULT_CAS_RETRIES,
        clock_skew_grace_s: int = DEFAULT_CLOCK_SKEW_GRACE_S,
        pod_id: str | None = None,
        pod_epoch: int | None = None,
    ) -> None:
        cns_storage.validate_mount_id(mount_id)
        if isinstance(clock_skew_grace_s, bool) or not isinstance(clock_skew_grace_s, int) or clock_skew_grace_s < 0:
            raise ValueError(f"clock_skew_grace_s must be a non-negative integer, got {clock_skew_grace_s!r}")
        self._mirror_path = Path(mirror_path).expanduser().resolve()
        self._repo_root = Path(repo_root).expanduser().resolve() if repo_root is not None else None
        self._git_bin = git_bin
        self._mount_id = mount_id
        self._cas_retries = max(1, int(cas_retries))
        self._clock_skew_grace_s = int(clock_skew_grace_s)
        clean_pod = str(pod_id).strip() if (pod_id is not None and str(pod_id).strip()) else None
        self._pod_id: str | None = clean_pod
        if pod_epoch is not None:
            if isinstance(pod_epoch, bool) or not isinstance(pod_epoch, int) or pod_epoch < 1:
                raise ValueError(f"pod_epoch must be a positive integer, got {pod_epoch!r}")
            self._pod_epoch: int | None = int(pod_epoch)
        elif clean_pod is not None:
            self._pod_epoch = cns_multipod.current_pod_epoch(
                clean_pod,
                carrier_path=self._mirror_path,
                repo_root=self._repo_root,
                git_bin=self._git_bin,
            )
        else:
            self._pod_epoch = None
        self._caps = cns_storage_leases.LeaseCapabilities(
            supports_fencing_tokens=True,
            supports_ttl=True,
            supports_remote_cas=True,
            authoritative_clock="none",
            lock_granularity="ref",
            lock_kind="ttl_lease",
        )

    @property
    def pod_id(self) -> str | None:
        return self._pod_id

    @property
    def pod_epoch(self) -> int | None:
        return self._pod_epoch

    def _verify_writer_pod_epoch(
        self,
        *,
        pod_id: str | None = None,
        pod_epoch: int | None = None,
        holder: str = "",
        surface: str = "git_ref_lease_write",
    ) -> tuple[str | None, int | None]:
        h_pod, h_ep = _parse_holder_pod_epoch(holder)
        eff_pod = (
            str(pod_id).strip()
            if (pod_id is not None and str(pod_id).strip())
            else (h_pod or self._pod_id)
        )
        eff_epoch = (
            pod_epoch
            if pod_epoch is not None
            else (h_ep if h_ep is not None else self._pod_epoch)
        )
        if eff_pod is None:
            if eff_epoch is not None:
                raise ValueError("pod_epoch requires pod_id to be specified")
            return None, None
        verified = cns_multipod.assert_pod_epoch_current(
            eff_pod,
            eff_epoch,
            carrier_path=self._mirror_path,
            repo_root=self._repo_root,
            surface=surface,
            git_bin=self._git_bin,
        )
        return eff_pod, verified

    @property
    def mirror_path(self) -> Path:
        return self._mirror_path

    @property
    def clock_skew_grace_s(self) -> int:
        return self._clock_skew_grace_s

    def _is_active_with_skew(self, rec: cns_storage_leases.LeaseRecord, now: float) -> bool:
        if rec.status != "active" or rec.expires_at_epoch <= 0:
            return False
        return now < (rec.expires_at_epoch + float(self._clock_skew_grace_s))

    def capabilities(self) -> cns_storage_leases.LeaseCapabilities:
        return self._caps

    def _read_ref(self, ref_name: str) -> tuple[str | None, dict[str, Any] | None]:
        rev_proc = _run_git(
            self._mirror_path,
            ["rev-parse", "--verify", f"{ref_name}^{{commit}}"],
            git_bin=self._git_bin,
        )
        if rev_proc.returncode != 0:
            return None, None
        oid = rev_proc.stdout.decode("utf-8", errors="replace").strip()
        if not _HEX_OID_RE.match(oid):
            raise cns_storage_leases.LeaseError(
                f"Corrupt lease ref {ref_name!r}: invalid commit OID {oid!r}",
                code="corrupt_lease_blob",
            )
        blob_proc = _run_git(
            self._mirror_path,
            ["show", f"{oid}:{LEASE_BLOB_NAME}"],
            git_bin=self._git_bin,
        )
        if blob_proc.returncode != 0:
            err = blob_proc.stderr.decode("utf-8", errors="replace").strip()
            raise cns_storage_leases.LeaseError(
                f"Unreadable lease blob for {ref_name!r} at {oid}: {err or 'git show failed'}",
                code="corrupt_lease_blob",
            )
        try:
            parsed = json.loads(blob_proc.stdout.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise cns_storage_leases.LeaseError(
                f"Corrupt JSON lease blob for {ref_name!r} at {oid}: {exc}",
                code="corrupt_lease_blob",
            ) from exc
        if not isinstance(parsed, dict):
            raise cns_storage_leases.LeaseError(
                f"Corrupt lease blob for {ref_name!r} at {oid}: expected JSON object",
                code="corrupt_lease_blob",
            )
        return oid, dict(parsed)

    def _write_ref_cas(
        self,
        ref_name: str,
        payload: Mapping[str, Any],
        expected_old_oid: str | None,
    ) -> tuple[bool, str, str]:
        body = (json.dumps(dict(payload), sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
        hash_proc = _run_git(
            self._mirror_path,
            ["hash-object", "-w", "--stdin"],
            git_bin=self._git_bin,
            input_bytes=body,
        )
        if hash_proc.returncode != 0:
            return False, "", hash_proc.stderr.decode("utf-8", errors="replace").strip()
        blob_oid = hash_proc.stdout.decode("utf-8", errors="replace").strip()

        tree_input = f"100644 blob {blob_oid}\t{LEASE_BLOB_NAME}\n".encode("utf-8")
        tree_proc = _run_git(
            self._mirror_path,
            ["mktree"],
            git_bin=self._git_bin,
            input_bytes=tree_input,
        )
        if tree_proc.returncode != 0:
            return False, "", tree_proc.stderr.decode("utf-8", errors="replace").strip()
        tree_oid = tree_proc.stdout.decode("utf-8", errors="replace").strip()

        commit_args = ["commit-tree", tree_oid]
        if expected_old_oid:
            commit_args.extend(["-p", expected_old_oid])
        commit_proc = _run_git(
            self._mirror_path,
            commit_args,
            git_bin=self._git_bin,
            input_bytes=b"cns lease cas update\n",
        )
        if commit_proc.returncode != 0:
            return False, "", commit_proc.stderr.decode("utf-8", errors="replace").strip()
        new_oid = commit_proc.stdout.decode("utf-8", errors="replace").strip()

        old_arg = expected_old_oid if expected_old_oid else ("0" * len(new_oid))
        upd_proc = _run_git(
            self._mirror_path,
            ["update-ref", "-m", "cns lease cas", ref_name, new_oid, old_arg],
            git_bin=self._git_bin,
        )
        if upd_proc.returncode != 0:
            return False, "", upd_proc.stderr.decode("utf-8", errors="replace").strip()
        return True, new_oid, ""

    @contextlib.contextmanager
    def acquire_mutex(
        self,
        mount_id: str,
        scope: cns_storage_leases.MutexScope,
        *,
        key: str,
        shared: bool = False,
        pod_id: str | None = None,
        pod_epoch: int | None = None,
    ) -> Iterator[cns_storage_leases.MutexHandle]:
        mid = cns_storage.validate_mount_id(mount_id)
        if scope not in cns_storage_leases.VALID_MUTEX_SCOPES:
            raise ValueError(f"Invalid mutex scope: {scope!r}")
        eff_pod, eff_pod_ep = self._verify_writer_pod_epoch(
            pod_id=pod_id,
            pod_epoch=pod_epoch,
            surface="git_ref_lease_mutex",
        )
        res = cns_storage.ObjRef(
            backend=cns_storage.DEFAULT_BACKEND,
            mount=mid,
            logical_key=f"mutex/{scope}/{hashlib.sha256(str(key).encode('utf-8')).hexdigest()[:24]}",
        )
        ref_name = _lease_ref_for(res, prefix=MUTEX_REF_PREFIX)
        holder = f"mutex:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        acquired: cns_storage_leases.LeaseRecord | None = None
        last_err: Exception | None = None
        for attempt in range(self._cas_retries):
            try:
                self._verify_writer_pod_epoch(
                    pod_id=eff_pod,
                    pod_epoch=pod_epoch if pod_epoch is not None else self._pod_epoch,
                    surface="git_ref_lease_mutex",
                )
                old_oid, payload = self._read_ref(ref_name)
                now = time.time()
                existing = _record_from_payload(res, payload, raw_ref=ref_name) if payload else None
                if existing is not None and self._is_active_with_skew(existing, now):
                    raise cns_storage_leases.LeaseConflictError(
                        f"Mutex {ref_name} held by {existing.holder}",
                        code="deny_active_lease_held",
                    )
                next_tok = (existing.fencing_token + 1) if existing is not None else 1
                rec = cns_storage_leases.LeaseRecord(
                    resource=res,
                    holder=holder,
                    fencing_token=next_tok,
                    status="active",
                    ttl_s=60,
                    acquired_at_epoch=now,
                    renewed_at_epoch=now,
                    expires_at_epoch=now + 60.0,
                    lease_id=uuid.uuid4().hex,
                    lock_kind="ttl_lease",
                    raw_ref=ref_name,
                )
                ok, _oid, err = self._write_ref_cas(
                    ref_name,
                    _record_to_payload(rec, pod_id=eff_pod, pod_epoch=eff_pod_ep),
                    old_oid,
                )
                if ok:
                    acquired = rec
                    break
                last_err = cns_storage_leases.LeaseConflictError(err or "CAS race", code="deny_cas_conflict")
            except cns_storage_leases.LeaseConflictError as exc:
                last_err = exc
            time.sleep(min(0.05 * (attempt + 1), 0.25) * (0.5 + random.random() * 0.5))
        if acquired is None:
            raise last_err or cns_storage_leases.LeaseConflictError(
                f"Unable to acquire mutex {ref_name}", code="deny_cas_conflict"
            )
        try:
            yield cns_storage_leases.MutexHandle(
                mount_id=mid,
                scope=scope,
                key=str(key),
                shared=bool(shared),
                lock_kind="ttl_lease",
                acquired_at_epoch=acquired.acquired_at_epoch,
                token=f"{acquired.fencing_token}:{acquired.lease_id}",
            )
        finally:
            try:
                old_oid, payload = self._read_ref(ref_name)
                if payload and payload.get("holder") == holder and int(payload.get("fencing_token") or 0) == acquired.fencing_token:
                    rel_rec = cns_storage_leases.LeaseRecord(
                        resource=res,
                        holder=holder,
                        fencing_token=acquired.fencing_token,
                        status="released",
                        ttl_s=acquired.ttl_s,
                        acquired_at_epoch=acquired.acquired_at_epoch,
                        renewed_at_epoch=time.time(),
                        expires_at_epoch=time.time(),
                        lease_id=acquired.lease_id,
                        lock_kind="ttl_lease",
                        raw_ref=ref_name,
                    )
                    self._write_ref_cas(
                        ref_name,
                        _record_to_payload(rel_rec, pod_id=eff_pod, pod_epoch=eff_pod_ep),
                        old_oid,
                    )
            except Exception:  # noqa: BLE001
                pass

    def acquire(
        self,
        resource: cns_storage.ObjRef,
        *,
        holder: str,
        ttl_s: int = cns_storage_leases.DEFAULT_LEASE_TTL_S,
        expected_epoch: int | None = None,
        expected_token: int | None = None,
        pod_id: str | None = None,
        pod_epoch: int | None = None,
    ) -> cns_storage_leases.LeaseRecord:
        clean_holder = _validate_holder(holder)
        eff_ttl = _validate_ttl(ttl_s)
        eff_pod, eff_pod_ep = self._verify_writer_pod_epoch(
            pod_id=pod_id,
            pod_epoch=pod_epoch,
            holder=clean_holder,
            surface="git_ref_lease_acquire",
        )
        ref_name = _lease_ref_for(resource)
        last_err = ""
        for attempt in range(self._cas_retries):
            eff_pod, eff_pod_ep = self._verify_writer_pod_epoch(
                pod_id=pod_id,
                pod_epoch=pod_epoch,
                holder=clean_holder,
                surface="git_ref_lease_acquire",
            )
            old_oid, payload = self._read_ref(ref_name)
            existing = _record_from_payload(resource, payload, raw_ref=ref_name) if payload else None
            now = time.time()

            if expected_token is not None:
                if existing is None:
                    raise cns_storage_leases.LeaseConflictError(
                        f"Lease {resource.uri} missing; expected_token={expected_token}",
                        code="deny_missing_lease",
                    )
                if int(existing.fencing_token) != int(expected_token):
                    raise cns_storage_leases.LeaseConflictError(
                        f"Lease {resource.uri} token mismatch: expected {expected_token}, got {existing.fencing_token}",
                        code="deny_stale_fencing_token",
                    )

            if (
                expected_epoch is not None
                and existing is not None
                and existing.claim_epoch is not None
                and int(expected_epoch) < int(existing.claim_epoch)
            ):
                raise cns_storage_leases.LeaseConflictError(
                    f"Lease {resource.uri} claim_epoch regression: {expected_epoch} < {existing.claim_epoch}",
                    code="deny_epoch_regression",
                )

            if existing is not None and self._is_active_with_skew(existing, now):
                raise cns_storage_leases.LeaseConflictError(
                    f"Lease {resource.uri} is actively held by {existing.holder!r}",
                    code="deny_active_lease_held",
                    details={"holder": existing.holder, "fencing_token": existing.fencing_token},
                )

            next_token = (existing.fencing_token + 1) if existing is not None else 1
            rec = cns_storage_leases.LeaseRecord(
                resource=resource,
                holder=clean_holder,
                fencing_token=next_token,
                status="active",
                claim_epoch=int(expected_epoch) if expected_epoch is not None else None,
                ttl_s=eff_ttl,
                acquired_at_epoch=now,
                renewed_at_epoch=now,
                expires_at_epoch=now + float(eff_ttl),
                lease_id=uuid.uuid4().hex,
                lock_kind="ttl_lease",
                raw_ref=ref_name,
            )
            ok, _oid, err = self._write_ref_cas(
                ref_name,
                _record_to_payload(rec, pod_id=eff_pod, pod_epoch=eff_pod_ep),
                old_oid,
            )
            if ok:
                return rec
            last_err = err
            time.sleep(min(0.02 * (2 ** attempt), 0.2) * (0.5 + random.random() * 0.5))

        raise cns_storage_leases.LeaseConflictError(
            f"CAS conflict acquiring lease {resource.uri}: {last_err}",
            code="deny_cas_conflict",
        )

    def renew(
        self,
        resource: cns_storage.ObjRef,
        *,
        holder: str,
        fencing_token: int,
        ttl_s: int = cns_storage_leases.DEFAULT_LEASE_TTL_S,
        pod_id: str | None = None,
        pod_epoch: int | None = None,
    ) -> cns_storage_leases.LeaseRecord:
        clean_holder = _validate_holder(holder)
        eff_ttl = _validate_ttl(ttl_s)
        eff_pod, eff_pod_ep = self._verify_writer_pod_epoch(
            pod_id=pod_id,
            pod_epoch=pod_epoch,
            holder=clean_holder,
            surface="git_ref_lease_renew",
        )
        ref_name = _lease_ref_for(resource)
        last_err = ""
        for attempt in range(self._cas_retries):
            eff_pod, eff_pod_ep = self._verify_writer_pod_epoch(
                pod_id=pod_id,
                pod_epoch=pod_epoch,
                holder=clean_holder,
                surface="git_ref_lease_renew",
            )
            old_oid, payload = self._read_ref(ref_name)
            if payload is None or old_oid is None:
                raise cns_storage_leases.LeaseConflictError(
                    f"Lease {resource.uri} does not exist",
                    code="deny_missing_lease",
                )
            rec_pod = str(payload.get("pod_id") or "").strip() or None
            rec_pod_ep = payload.get("pod_epoch")
            if rec_pod is not None and isinstance(rec_pod_ep, int) and not isinstance(rec_pod_ep, bool):
                cns_multipod.assert_pod_epoch_current(
                    rec_pod,
                    int(rec_pod_ep),
                    carrier_path=self._mirror_path,
                    repo_root=self._repo_root,
                    surface="git_ref_lease_renew:stored_epoch",
                    git_bin=self._git_bin,
                )
            existing = _record_from_payload(resource, payload, raw_ref=ref_name)
            now = time.time()
            if existing.status == "revoked":
                raise cns_storage_leases.LeaseConflictError(
                    f"Lease {resource.uri} is revoked", code="deny_revoked_lease"
                )
            if not existing.is_active(now):
                raise cns_storage_leases.LeaseConflictError(
                    f"Lease {resource.uri} is expired or released", code="deny_invalid_or_expired_lease"
                )
            if existing.holder != clean_holder or int(existing.fencing_token) != int(fencing_token):
                raise cns_storage_leases.LeaseConflictError(
                    f"Lease {resource.uri} holder/token mismatch", code="deny_holder_or_token_mismatch"
                )
            rec = cns_storage_leases.LeaseRecord(
                resource=resource,
                holder=clean_holder,
                fencing_token=existing.fencing_token,
                status="active",
                claim_epoch=existing.claim_epoch,
                ttl_s=eff_ttl,
                acquired_at_epoch=existing.acquired_at_epoch,
                renewed_at_epoch=now,
                expires_at_epoch=now + float(eff_ttl),
                lease_id=existing.lease_id,
                lock_kind="ttl_lease",
                raw_ref=ref_name,
            )
            ok, _oid, err = self._write_ref_cas(
                ref_name,
                _record_to_payload(
                    rec,
                    pod_id=eff_pod or rec_pod,
                    pod_epoch=eff_pod_ep if eff_pod_ep is not None else rec_pod_ep,
                ),
                old_oid,
            )
            if ok:
                return rec
            last_err = err
            time.sleep(min(0.02 * (2 ** attempt), 0.2) * (0.5 + random.random() * 0.5))
        raise cns_storage_leases.LeaseConflictError(
            f"CAS conflict renewing lease {resource.uri}: {last_err}", code="deny_cas_conflict"
        )

    def release(
        self,
        resource: cns_storage.ObjRef,
        *,
        holder: str,
        fencing_token: int,
        pod_id: str | None = None,
        pod_epoch: int | None = None,
    ) -> cns_storage_leases.LeaseRecord:
        clean_holder = _validate_holder(holder)
        eff_pod, eff_pod_ep = self._verify_writer_pod_epoch(
            pod_id=pod_id,
            pod_epoch=pod_epoch,
            holder=clean_holder,
            surface="git_ref_lease_release",
        )
        ref_name = _lease_ref_for(resource)
        last_err = ""
        for attempt in range(self._cas_retries):
            eff_pod, eff_pod_ep = self._verify_writer_pod_epoch(
                pod_id=pod_id,
                pod_epoch=pod_epoch,
                holder=clean_holder,
                surface="git_ref_lease_release",
            )
            old_oid, payload = self._read_ref(ref_name)
            if payload is None or old_oid is None:
                raise cns_storage_leases.LeaseConflictError(
                    f"Lease {resource.uri} does not exist", code="deny_missing_lease"
                )
            rec_pod = str(payload.get("pod_id") or "").strip() or None
            rec_pod_ep = payload.get("pod_epoch")
            if rec_pod is not None and isinstance(rec_pod_ep, int) and not isinstance(rec_pod_ep, bool):
                cns_multipod.assert_pod_epoch_current(
                    rec_pod,
                    int(rec_pod_ep),
                    carrier_path=self._mirror_path,
                    repo_root=self._repo_root,
                    surface="git_ref_lease_release:stored_epoch",
                    git_bin=self._git_bin,
                )
            existing = _record_from_payload(resource, payload, raw_ref=ref_name)
            if existing.status != "active":
                raise cns_storage_leases.LeaseConflictError(
                    f"Lease {resource.uri} is not active (status={existing.status})",
                    code="deny_invalid_or_expired_lease",
                )
            if existing.holder != clean_holder or int(existing.fencing_token) != int(fencing_token):
                raise cns_storage_leases.LeaseConflictError(
                    f"Lease {resource.uri} holder/token mismatch", code="deny_holder_or_token_mismatch"
                )
            now = time.time()
            rec = cns_storage_leases.LeaseRecord(
                resource=resource,
                holder=clean_holder,
                fencing_token=existing.fencing_token,
                status="released",
                claim_epoch=existing.claim_epoch,
                ttl_s=existing.ttl_s,
                acquired_at_epoch=existing.acquired_at_epoch,
                renewed_at_epoch=now,
                expires_at_epoch=now,
                lease_id=existing.lease_id,
                lock_kind="ttl_lease",
                raw_ref=ref_name,
            )
            ok, _oid, err = self._write_ref_cas(
                ref_name,
                _record_to_payload(
                    rec,
                    pod_id=eff_pod or rec_pod,
                    pod_epoch=eff_pod_ep if eff_pod_ep is not None else rec_pod_ep,
                ),
                old_oid,
            )
            if ok:
                return rec
            last_err = err
            time.sleep(min(0.02 * (2 ** attempt), 0.2) * (0.5 + random.random() * 0.5))
        raise cns_storage_leases.LeaseConflictError(
            f"CAS conflict releasing lease {resource.uri}: {last_err}", code="deny_cas_conflict"
        )

    def inspect(self, resource: cns_storage.ObjRef) -> cns_storage_leases.LeaseRecord | None:
        ref_name = _lease_ref_for(resource)
        _oid, payload = self._read_ref(ref_name)
        if not payload:
            return None
        return _record_from_payload(resource, payload, raw_ref=ref_name)

    def revoke(
        self,
        resource: cns_storage.ObjRef,
        *,
        actor: str,
        actor_kind: str,
        reason: str,
    ) -> cns_storage_leases.LeaseRecord:
        if str(actor_kind or "").strip().lower() != "human":
            raise cns_storage_leases.LeasePermissionError(
                "Lease revocation requires actor_kind='human'",
                code="deny_revoke_requires_human",
            )
        clean_reason = str(reason or "").strip()
        if not clean_reason:
            raise cns_storage_leases.LeaseError(
                "Lease revocation requires a non-empty reason",
                code="deny_missing_revoke_reason",
            )
        clean_actor = str(actor or "").strip()
        if not clean_actor:
            raise cns_storage_leases.LeaseError("actor must not be empty", code="invalid_actor")

        ref_name = _lease_ref_for(resource)
        last_err = ""
        for attempt in range(self._cas_retries):
            old_oid, payload = self._read_ref(ref_name)
            if payload is None or old_oid is None:
                raise cns_storage_leases.LeaseConflictError(
                    f"Lease {resource.uri} does not exist", code="deny_missing_lease"
                )
            existing = _record_from_payload(resource, payload, raw_ref=ref_name)
            now = time.time()
            rec = cns_storage_leases.LeaseRecord(
                resource=resource,
                holder=existing.holder,
                fencing_token=existing.fencing_token + 1,
                status="revoked",
                claim_epoch=existing.claim_epoch,
                ttl_s=existing.ttl_s,
                acquired_at_epoch=existing.acquired_at_epoch,
                renewed_at_epoch=now,
                expires_at_epoch=now,
                lease_id=existing.lease_id,
                revoked_by=clean_actor,
                revoke_reason=clean_reason,
                lock_kind="ttl_lease",
                raw_ref=ref_name,
            )
            ok, _oid, err = self._write_ref_cas(ref_name, _record_to_payload(rec), old_oid)
            if ok:
                return rec
            last_err = err
            time.sleep(min(0.02 * (2 ** attempt), 0.2) * (0.5 + random.random() * 0.5))
        raise cns_storage_leases.LeaseConflictError(
            f"CAS conflict revoking lease {resource.uri}: {last_err}", code="deny_cas_conflict"
        )

    def fence_check(
        self,
        resource: cns_storage.ObjRef,
        *,
        holder: str,
        fencing_token: int,
        claim_epoch: int | None = None,
        pod_id: str | None = None,
        pod_epoch: int | None = None,
    ) -> cns_storage_leases.FenceVerdict:
        ref_name = _lease_ref_for(resource)
        _oid, payload = self._read_ref(ref_name)
        rec = _record_from_payload(resource, payload, raw_ref=ref_name) if payload else None
        try:
            self._verify_writer_pod_epoch(
                pod_id=pod_id,
                pod_epoch=pod_epoch,
                holder=holder,
                surface="git_ref_lease_fence_check",
            )
            if payload is not None:
                rec_pod = str(payload.get("pod_id") or "").strip() or None
                rec_pod_ep = payload.get("pod_epoch")
                if rec_pod is not None and isinstance(rec_pod_ep, int) and not isinstance(rec_pod_ep, bool):
                    cns_multipod.assert_pod_epoch_current(
                        rec_pod,
                        int(rec_pod_ep),
                        carrier_path=self._mirror_path,
                        repo_root=self._repo_root,
                        surface="git_ref_lease_fence_check:stored_epoch",
                        git_bin=self._git_bin,
                    )
        except StalePodEpochError as exc:
            return cns_storage_leases.FenceVerdict(
                allowed=False,
                code="deny_stale_pod_epoch",
                reason=str(exc),
                resource=resource,
                holder=holder,
                fencing_token=int(fencing_token),
                current_token=rec.fencing_token if rec is not None else None,
                claim_epoch=claim_epoch,
                lease=rec,
            )
        return _evaluate_fence(
            resource,
            rec,
            holder=holder,
            fencing_token=fencing_token,
            claim_epoch=claim_epoch,
        )

    def reap_fenced_pod_leases(
        self,
        pod_id: str,
        *,
        fenced_epoch: int,
    ) -> dict[str, Any]:
        """Reap active TTL and mutex leases bound to ``pod_id`` at ``epoch <= fenced_epoch`` after CAS fencing."""
        safe_pod = cns_multipod._validate_safe_token(pod_id, label="pod_id")
        if isinstance(fenced_epoch, bool) or not isinstance(fenced_epoch, int) or fenced_epoch < 1:
            raise ValueError(f"fenced_epoch must be a positive integer, got {fenced_epoch!r}")
        cur_ep = cns_multipod.current_pod_epoch(
            safe_pod,
            carrier_path=self._mirror_path,
            repo_root=self._repo_root,
            git_bin=self._git_bin,
        )
        if cur_ep <= fenced_epoch:
            raise StalePodEpochError(
                f"Refusing to reap leases for {safe_pod!r} at epoch={fenced_epoch}: current_pod_epoch={cur_ep} is not fenced",
                pod_id=safe_pod,
                writer_epoch=fenced_epoch,
                current_epoch=cur_ep,
                surface="reap_fenced_pod_leases",
                code="deny_pod_epoch_not_fenced",
            )

        ls_proc = _run_git(
            self._mirror_path,
            ["for-each-ref", "--format=%(refname)", f"{LEASE_REF_PREFIX}/"],
            git_bin=self._git_bin,
        )
        if ls_proc.returncode != 0:
            err = ls_proc.stderr.decode("utf-8", errors="replace").strip()
            raise cns_storage_leases.LeaseError(f"git for-each-ref failed: {err}", code="reap_scan_failed")

        reaped_refs: list[str] = []
        for raw_ref in ls_proc.stdout.decode("utf-8", errors="replace").splitlines():
            ref_name = raw_ref.strip()
            if not ref_name:
                continue
            for _attempt in range(self._cas_retries):
                old_oid, payload = self._read_ref(ref_name)
                if old_oid is None or payload is None:
                    break
                if str(payload.get("status") or "").lower() != "active":
                    break
                rec_pod = str(payload.get("pod_id") or "").strip()
                holder_str = str(payload.get("holder") or "")
                h_pod, h_ep = _parse_holder_pod_epoch(holder_str)
                res_uri = str(payload.get("resource_uri") or "")
                matches_pod = (
                    rec_pod == safe_pod
                    or h_pod == safe_pod
                    or holder_str.startswith(f"{safe_pod}:")
                    or f"://{safe_pod}/" in res_uri
                )
                if not matches_pod:
                    break
                raw_ep = payload.get("pod_epoch")
                lease_ep = (
                    int(raw_ep)
                    if isinstance(raw_ep, int) and not isinstance(raw_ep, bool)
                    else (h_ep if h_ep is not None else 1)
                )
                if lease_ep > fenced_epoch:
                    break
                updated = dict(payload)
                updated["status"] = "expired"
                updated["fencing_token"] = int(payload.get("fencing_token") or 1) + 1
                updated["expires_at_epoch"] = 0.0
                updated["renewed_at_epoch"] = time.time()
                updated["revoke_reason"] = f"reaped_fenced_pod_epoch:{fenced_epoch}"
                ok, _new_oid, _err = self._write_ref_cas(ref_name, updated, old_oid)
                if ok:
                    reaped_refs.append(ref_name)
                    break

        return {
            "ok": True,
            "pod_id": safe_pod,
            "fenced_epoch": fenced_epoch,
            "current_pod_epoch": cur_ep,
            "reaped_count": len(reaped_refs),
            "reaped_refs": reaped_refs,
        }


def reap_fenced_pod_leases(
    mirror_path: Path | str,
    pod_id: str,
    *,
    fenced_epoch: int,
    repo_root: Path | str | None = None,
    git_bin: str | None = None,
) -> dict[str, Any]:
    """Convenience wrapper reaping ``epoch <= fenced_epoch`` orphan leases for ``pod_id`` on ``mirror_path``."""
    provider = GitRefLeaseProvider(mirror_path, repo_root=repo_root, git_bin=git_bin)
    return provider.reap_fenced_pod_leases(pod_id, fenced_epoch=fenced_epoch)


# ---------------------------------------------------------------------------
# 2. HttpLeaseProvider (SSRF-guarded JSON CAS client, injectable transport)
# ---------------------------------------------------------------------------


def _default_pinned_https_request(
    method: str,
    url: str,
    payload: Optional[dict[str, Any]],
    headers: dict[str, str],
    *,
    allowed_hosts: frozenset[str],
    repo_root: Optional[Path] = None,
    timeout_s: float = 10.0,
) -> tuple[int, dict[str, Any]]:
    try:
        resp = cns_remote_transport.http_request(
            url,
            method=method,
            headers=headers,
            json_body=payload,
            timeout_seconds=timeout_s,
            allowed_hosts=allowed_hosts,
            repo_root=repo_root,
            resolve_dns=True,
        )
    except cns_remote_transport.RemoteTransportHTTPError as exc:
        raw_body = str(exc.body or "")
        try:
            parsed_err = json.loads(raw_body) if raw_body.strip().startswith("{") else {"error": raw_body}
        except ValueError:
            parsed_err = {"error": raw_body}
        return int(exc.status), parsed_err if isinstance(parsed_err, dict) else {"error": raw_body}
    status = int(resp.get("status") or 200)
    parsed = resp.get("json")
    if isinstance(parsed, dict):
        return status, parsed
    return status, {"data": parsed} if parsed is not None else {}


class HttpLeaseProvider:
    """Pluggable HTTPS JSON CAS :class:`cns_storage_leases.LeaseProvider` with strict SSRF checks."""

    def __init__(
        self,
        base_url: str,
        *,
        repo_root: Path | str | None = None,
        allowed_hosts: list[str] | tuple[str, ...] | set[str] | frozenset[str] | None = None,
        transport: HttpTransportFn | None = None,
        mount_id: str = cns_storage.DEFAULT_MOUNT,
        auth_token: str | None = None,
        timeout_s: float = 10.0,
        pod_id: str | None = None,
        pod_epoch: int | None = None,
        carrier_path: Path | str | None = None,
    ) -> None:
        cns_storage.validate_mount_id(mount_id)
        self._repo_root = Path(repo_root).expanduser().resolve() if repo_root is not None else None
        self._carrier_path = Path(carrier_path).expanduser().resolve() if carrier_path is not None else None
        clean_pod = str(pod_id).strip() if (pod_id is not None and str(pod_id).strip()) else None
        self._pod_id: str | None = clean_pod
        if pod_epoch is not None:
            if isinstance(pod_epoch, bool) or not isinstance(pod_epoch, int) or pod_epoch < 1:
                raise ValueError(f"pod_epoch must be a positive integer, got {pod_epoch!r}")
            self._pod_epoch: int | None = int(pod_epoch)
        elif clean_pod is not None:
            self._pod_epoch = cns_multipod.current_pod_epoch(
                clean_pod,
                carrier_path=self._carrier_path,
                repo_root=self._repo_root,
            )
        else:
            self._pod_epoch = None
        self._allowed_hosts = frozenset(
            str(h).strip().lower().rstrip(".") for h in (allowed_hosts or ()) if str(h or "").strip()
        )
        if not self._allowed_hosts:
            raise cns_storage_leases.LeasePermissionError(
                "HttpLeaseProvider requires a non-empty allowed_hosts allowlist (fail-closed)",
                code="ssrf_host_not_allowlisted",
            )
        self._transport = transport
        self._mount_id = mount_id
        self._auth_token = auth_token
        self._timeout_s = max(1.0, float(timeout_s))
        cleaned_base = str(base_url or "").strip().rstrip("/")
        # Validate immediately (fail-closed before any call).
        validated_url, _ips = cns_remote_transport.resolve_and_validate_outbound_url(
            cleaned_base,
            allowed_hosts=self._allowed_hosts,
            repo_root=self._repo_root,
            resolve_dns=(self._transport is None),
        )
        self._base_url = validated_url.rstrip("/")
        self._caps = cns_storage_leases.LeaseCapabilities(
            supports_fencing_tokens=True,
            supports_ttl=True,
            supports_remote_cas=True,
            authoritative_clock="db_server",
            lock_granularity="row",
            lock_kind="ttl_lease",
        )

    @property
    def pod_id(self) -> str | None:
        return self._pod_id

    @property
    def pod_epoch(self) -> int | None:
        return self._pod_epoch

    def _verify_writer_pod_epoch(
        self,
        *,
        pod_id: str | None = None,
        pod_epoch: int | None = None,
        holder: str = "",
        surface: str = "http_lease_write",
    ) -> tuple[str | None, int | None]:
        h_pod, h_ep = _parse_holder_pod_epoch(holder)
        eff_pod = (
            str(pod_id).strip()
            if (pod_id is not None and str(pod_id).strip())
            else (h_pod or self._pod_id)
        )
        eff_epoch = (
            pod_epoch
            if pod_epoch is not None
            else (h_ep if h_ep is not None else self._pod_epoch)
        )
        if eff_pod is None:
            return None, None
        verified = cns_multipod.assert_pod_epoch_current(
            eff_pod,
            eff_epoch,
            carrier_path=self._carrier_path,
            repo_root=self._repo_root,
            surface=surface,
        )
        return eff_pod, verified

    @property
    def base_url(self) -> str:
        return self._base_url

    def capabilities(self) -> cns_storage_leases.LeaseCapabilities:
        return self._caps

    def _request(
        self,
        method: str,
        endpoint: str,
        payload: dict[str, Any] | None = None,
        *,
        pod_id: str | None = None,
        pod_epoch: int | None = None,
    ) -> tuple[int, dict[str, Any]]:
        url = f"{self._base_url}/{endpoint.lstrip('/')}"
        validated_url, validated_ips = cns_remote_transport.resolve_and_validate_outbound_url(
            url,
            allowed_hosts=self._allowed_hosts,
            repo_root=self._repo_root,
            resolve_dns=(self._transport is None),
        )
        del validated_ips
        headers: dict[str, str] = {"Accept": "application/json"}
        if self._auth_token:
            headers["Authorization"] = f"Bearer {self._auth_token}"
        eff_pod = pod_id or self._pod_id
        eff_ep = pod_epoch if pod_epoch is not None else self._pod_epoch
        if eff_pod:
            headers["X-CNS-Pod-ID"] = str(eff_pod)
        if eff_ep is not None:
            headers["X-CNS-Pod-Epoch"] = str(eff_ep)
        if self._transport is not None:
            return self._transport(method, validated_url, payload, headers)
        return _default_pinned_https_request(
            method,
            validated_url,
            payload,
            headers,
            allowed_hosts=self._allowed_hosts,
            repo_root=self._repo_root,
            timeout_s=self._timeout_s,
        )

    def _handle_error(self, status: int, body: Mapping[str, Any], action: str) -> None:
        msg = str(body.get("error") or body.get("reason") or f"HTTP {status} during lease {action}")
        code = str(body.get("code") or f"http_{status}")
        if code in ("deny_stale_pod_epoch", "stale_pod_epoch"):
            raise StalePodEpochError(
                msg,
                pod_id=str(body.get("pod_id") or self._pod_id or ""),
                writer_epoch=body.get("writer_epoch", self._pod_epoch),
                current_epoch=body.get("current_epoch"),
                surface=f"http_lease_{action}",
                code="deny_stale_pod_epoch",
                details=body,
            )
        if status == 409:
            raise cns_storage_leases.LeaseConflictError(msg, code=code, details=body)
        if status in (401, 403):
            raise cns_storage_leases.LeasePermissionError(msg, code=code, details=body)
        raise cns_storage_leases.LeaseError(msg, code=code, details=body)

    def acquire_mutex(
        self,
        mount_id: str,
        scope: cns_storage_leases.MutexScope,
        *,
        key: str,
        shared: bool = False,
    ) -> ContextManager[cns_storage_leases.MutexHandle]:
        raise cns_storage.UnsupportedCapabilityError(
            "HttpLeaseProvider provides fenced remote TTL leases, not short-lived OS mutexes."
        )

    def acquire(
        self,
        resource: cns_storage.ObjRef,
        *,
        holder: str,
        ttl_s: int = cns_storage_leases.DEFAULT_LEASE_TTL_S,
        expected_epoch: int | None = None,
        expected_token: int | None = None,
        pod_id: str | None = None,
        pod_epoch: int | None = None,
    ) -> cns_storage_leases.LeaseRecord:
        clean_holder = _validate_holder(holder)
        eff_ttl = _validate_ttl(ttl_s)
        eff_pod, eff_pod_ep = self._verify_writer_pod_epoch(
            pod_id=pod_id,
            pod_epoch=pod_epoch,
            holder=clean_holder,
            surface="http_lease_acquire",
        )
        req_body: dict[str, Any] = {
            "resource_uri": resource.uri,
            "holder": clean_holder,
            "ttl_s": eff_ttl,
            "expected_epoch": expected_epoch,
            "expected_token": expected_token,
        }
        if eff_pod is not None:
            req_body["pod_id"] = eff_pod
        if eff_pod_ep is not None:
            req_body["pod_epoch"] = eff_pod_ep
        status, body = self._request(
            "POST",
            "v1/leases/acquire",
            req_body,
            pod_id=eff_pod,
            pod_epoch=eff_pod_ep,
        )
        if status not in (200, 201):
            self._handle_error(status, body, "acquire")
        rec_data = body.get("lease") if isinstance(body.get("lease"), Mapping) else body
        return _record_from_payload(resource, rec_data)

    def renew(
        self,
        resource: cns_storage.ObjRef,
        *,
        holder: str,
        fencing_token: int,
        ttl_s: int = cns_storage_leases.DEFAULT_LEASE_TTL_S,
        pod_id: str | None = None,
        pod_epoch: int | None = None,
    ) -> cns_storage_leases.LeaseRecord:
        clean_holder = _validate_holder(holder)
        eff_ttl = _validate_ttl(ttl_s)
        eff_pod, eff_pod_ep = self._verify_writer_pod_epoch(
            pod_id=pod_id,
            pod_epoch=pod_epoch,
            holder=clean_holder,
            surface="http_lease_renew",
        )
        req_body: dict[str, Any] = {
            "resource_uri": resource.uri,
            "holder": clean_holder,
            "fencing_token": int(fencing_token),
            "ttl_s": eff_ttl,
        }
        if eff_pod is not None:
            req_body["pod_id"] = eff_pod
        if eff_pod_ep is not None:
            req_body["pod_epoch"] = eff_pod_ep
        status, body = self._request(
            "POST",
            "v1/leases/renew",
            req_body,
            pod_id=eff_pod,
            pod_epoch=eff_pod_ep,
        )
        if status != 200:
            self._handle_error(status, body, "renew")
        rec_data = body.get("lease") if isinstance(body.get("lease"), Mapping) else body
        return _record_from_payload(resource, rec_data)

    def release(
        self,
        resource: cns_storage.ObjRef,
        *,
        holder: str,
        fencing_token: int,
        pod_id: str | None = None,
        pod_epoch: int | None = None,
    ) -> cns_storage_leases.LeaseRecord:
        clean_holder = _validate_holder(holder)
        eff_pod, eff_pod_ep = self._verify_writer_pod_epoch(
            pod_id=pod_id,
            pod_epoch=pod_epoch,
            holder=clean_holder,
            surface="http_lease_release",
        )
        req_body: dict[str, Any] = {
            "resource_uri": resource.uri,
            "holder": clean_holder,
            "fencing_token": int(fencing_token),
        }
        if eff_pod is not None:
            req_body["pod_id"] = eff_pod
        if eff_pod_ep is not None:
            req_body["pod_epoch"] = eff_pod_ep
        status, body = self._request(
            "POST",
            "v1/leases/release",
            req_body,
            pod_id=eff_pod,
            pod_epoch=eff_pod_ep,
        )
        if status != 200:
            self._handle_error(status, body, "release")
        rec_data = body.get("lease") if isinstance(body.get("lease"), Mapping) else body
        return _record_from_payload(resource, rec_data)

    def inspect(self, resource: cns_storage.ObjRef) -> cns_storage_leases.LeaseRecord | None:
        q = urllib.parse.urlencode({"resource_uri": resource.uri})
        status, body = self._request("GET", f"v1/leases/inspect?{q}", None)
        if status == 404 or body.get("exists") is False:
            return None
        if status != 200:
            self._handle_error(status, body, "inspect")
        rec_data = body.get("lease") if isinstance(body.get("lease"), Mapping) else body
        if not isinstance(rec_data, Mapping) or not rec_data.get("holder"):
            return None
        return _record_from_payload(resource, rec_data)

    def revoke(
        self,
        resource: cns_storage.ObjRef,
        *,
        actor: str,
        actor_kind: str,
        reason: str,
    ) -> cns_storage_leases.LeaseRecord:
        if str(actor_kind or "").strip().lower() != "human":
            raise cns_storage_leases.LeasePermissionError(
                "Lease revocation requires actor_kind='human'",
                code="deny_revoke_requires_human",
            )
        clean_reason = str(reason or "").strip()
        if not clean_reason:
            raise cns_storage_leases.LeaseError(
                "Lease revocation requires a non-empty reason",
                code="deny_missing_revoke_reason",
            )
        status, body = self._request(
            "POST",
            "v1/leases/revoke",
            {
                "resource_uri": resource.uri,
                "actor": str(actor or "").strip(),
                "actor_kind": "human",
                "reason": clean_reason,
            },
        )
        if status != 200:
            self._handle_error(status, body, "revoke")
        rec_data = body.get("lease") if isinstance(body.get("lease"), Mapping) else body
        return _record_from_payload(resource, rec_data)

    def fence_check(
        self,
        resource: cns_storage.ObjRef,
        *,
        holder: str,
        fencing_token: int,
        claim_epoch: int | None = None,
        pod_id: str | None = None,
        pod_epoch: int | None = None,
    ) -> cns_storage_leases.FenceVerdict:
        def _deny_stale_epoch(
            exc: StalePodEpochError,
            rec_obj: cns_storage_leases.LeaseRecord | None = None,
            cur_tok: int | None = None,
        ) -> cns_storage_leases.FenceVerdict:
            return cns_storage_leases.FenceVerdict(
                allowed=False,
                code="deny_stale_pod_epoch",
                reason=str(exc),
                resource=resource,
                holder=holder,
                fencing_token=int(fencing_token),
                current_token=(rec_obj.fencing_token if rec_obj is not None else cur_tok),
                claim_epoch=claim_epoch,
                lease=rec_obj,
            )

        def _assert_stored_lease_epoch(rec_map: Mapping[str, Any] | None) -> None:
            if not isinstance(rec_map, Mapping):
                return
            rec_pod = str(rec_map.get("pod_id") or "").strip() or None
            rec_pod_ep = rec_map.get("pod_epoch")
            if (
                rec_pod is not None
                and isinstance(rec_pod_ep, int)
                and not isinstance(rec_pod_ep, bool)
                and (self._carrier_path is not None or self._repo_root is not None)
            ):
                cns_multipod.assert_pod_epoch_current(
                    rec_pod,
                    int(rec_pod_ep),
                    carrier_path=self._carrier_path,
                    repo_root=self._repo_root,
                    surface="http_lease_fence_check:stored_epoch",
                )

        try:
            eff_pod, eff_pod_ep = self._verify_writer_pod_epoch(
                pod_id=pod_id,
                pod_epoch=pod_epoch,
                holder=holder,
                surface="http_lease_fence_check",
            )
        except StalePodEpochError as exc:
            return _deny_stale_epoch(exc)

        # Prefer server-authoritative /v1/leases/fence or server_now_epoch from /v1/leases/inspect.
        req_payload: dict[str, Any] = {
            "resource_uri": resource.uri,
            "holder": str(holder or "").strip(),
            "fencing_token": int(fencing_token),
            "claim_epoch": claim_epoch,
        }
        if eff_pod is not None:
            req_payload["pod_id"] = eff_pod
        if eff_pod_ep is not None:
            req_payload["pod_epoch"] = eff_pod_ep

        status, body = self._request(
            "POST",
            "v1/leases/fence",
            req_payload,
            pod_id=eff_pod,
            pod_epoch=eff_pod_ep,
        )
        if status == 200 and isinstance(body, Mapping):
            rec_data = body.get("lease") if isinstance(body.get("lease"), Mapping) else None
            rec = _record_from_payload(resource, rec_data) if rec_data and rec_data.get("holder") else None
            try:
                _assert_stored_lease_epoch(rec_data)
            except StalePodEpochError as exc:
                return _deny_stale_epoch(exc, rec, body.get("current_token"))
            if isinstance(body.get("allowed"), bool):
                return cns_storage_leases.FenceVerdict(
                    allowed=bool(body["allowed"]),
                    code=str(body.get("code") or ("allow_write" if body["allowed"] else "deny_fence")),
                    reason=str(body.get("reason") or ""),
                    resource=resource,
                    holder=holder,
                    fencing_token=int(fencing_token),
                    current_token=rec.fencing_token if rec is not None else body.get("current_token"),
                    claim_epoch=claim_epoch,
                    lease=rec,
                )
            server_now = _extract_server_now_epoch(body, rec_data)
            if rec is not None or server_now is not None:
                return _evaluate_fence(
                    resource,
                    rec,
                    holder=holder,
                    fencing_token=fencing_token,
                    claim_epoch=claim_epoch,
                    now_epoch=server_now,
                )
        elif status not in (404, 405, 501):
            try:
                self._handle_error(status, body, "fence")
            except StalePodEpochError as exc:
                return _deny_stale_epoch(exc)

        q = urllib.parse.urlencode({"resource_uri": resource.uri})
        istatus, ibody = self._request(
            "GET",
            f"v1/leases/inspect?{q}",
            None,
            pod_id=eff_pod,
            pod_epoch=eff_pod_ep,
        )
        if istatus == 404 or (isinstance(ibody, Mapping) and ibody.get("exists") is False):
            return _evaluate_fence(
                resource,
                None,
                holder=holder,
                fencing_token=fencing_token,
                claim_epoch=claim_epoch,
                now_epoch=_extract_server_now_epoch(ibody if isinstance(ibody, Mapping) else None),
            )
        if istatus != 200:
            try:
                self._handle_error(istatus, ibody, "inspect")
            except StalePodEpochError as exc:
                return _deny_stale_epoch(exc)
        rec_data = ibody.get("lease") if isinstance(ibody.get("lease"), Mapping) else ibody
        rec = (
            _record_from_payload(resource, rec_data)
            if isinstance(rec_data, Mapping) and rec_data.get("holder")
            else None
        )
        try:
            _assert_stored_lease_epoch(rec_data if isinstance(rec_data, Mapping) else None)
        except StalePodEpochError as exc:
            return _deny_stale_epoch(exc, rec)
        server_now = _extract_server_now_epoch(ibody, rec_data if isinstance(rec_data, Mapping) else None)
        return _evaluate_fence(
            resource,
            rec,
            holder=holder,
            fencing_token=fencing_token,
            claim_epoch=claim_epoch,
            now_epoch=server_now,
        )


# ---------------------------------------------------------------------------
# 3. Policy-Gated Loader
# ---------------------------------------------------------------------------


def load_lease_provider(
    repo_root: Path | str,
    cfg: Mapping[str, Any] | None = None,
) -> cns_storage_leases.LeaseProvider:
    """Resolve configured ``LeaseProvider`` respecting local ``allowed_lease_providers`` policy."""
    root = Path(repo_root).expanduser().resolve()
    raw_cfg = dict(cfg) if isinstance(cfg, Mapping) else {}
    lease_cfg = raw_cfg.get("leases") if isinstance(raw_cfg.get("leases"), Mapping) else raw_cfg
    spec = str(lease_cfg.get("provider") or "git_plain").strip()

    if spec in ("", "git_plain"):
        return cns_storage_leases.GitPlainLeaseProvider(root)
    if spec == "git_ref":
        mirror_path = lease_cfg.get("mirror_path")
        if not mirror_path:
            raise cns_storage_leases.LeaseError(
                "leases.mirror_path is required when leases.provider='git_ref'",
                code="invalid_config",
            )
        return GitRefLeaseProvider(
            mirror_path=str(mirror_path),
            repo_root=root,
            pod_id=lease_cfg.get("pod_id"),
            pod_epoch=lease_cfg.get("pod_epoch"),
        )
    if spec in ("http", "https"):
        base_url = str(lease_cfg.get("base_url") or "").strip()
        if not base_url:
            raise cns_storage_leases.LeaseError(
                "leases.base_url is required when leases.provider='http'/'https'",
                code="invalid_config",
            )
        return HttpLeaseProvider(
            base_url=base_url,
            repo_root=root,
            allowed_hosts=lease_cfg.get("allowed_hosts"),
            transport=lease_cfg.get("transport"),
            auth_token=lease_cfg.get("auth_token"),
            pod_id=lease_cfg.get("pod_id"),
            pod_epoch=lease_cfg.get("pod_epoch"),
            carrier_path=lease_cfg.get("carrier_path"),
        )

    if ":" not in spec:
        raise ValueError(
            f"Invalid leases.provider {spec!r}; use 'git_plain', 'git_ref', 'http', or 'module.path:ClassName'"
        )
    policy = cns_config.load_local_policy(root)
    allowed = policy.get("allowed_lease_providers") or []
    if spec not in allowed:
        raise cns_storage_leases.LeasePermissionError(
            f"Refusing unallowlisted leases.provider {spec!r}; "
            f"add {spec!r} to allowed_lease_providers in .cns-local/policy.json or ~/.cns/local_policy.json.",
            code="provider_not_allowlisted",
        )
    mod_name, cls_name = spec.split(":", 1)
    mod = sys.modules.get(mod_name)
    if mod is not None and hasattr(mod, cls_name):
        cls = getattr(mod, cls_name)
        try:
            return cls(root, dict(lease_cfg))
        except TypeError:
            return cls(repo_root=root, config=dict(lease_cfg))
    return cns_storage_leases.resolve_lease_provider(
        root,
        provider_id=spec,
        config=raw_cfg,
    )


__all__ = [
    "DEFAULT_CAS_RETRIES",
    "DEFAULT_CLOCK_SKEW_GRACE_S",
    "GitRefLeaseProvider",
    "HttpLeaseProvider",
    "HttpTransportFn",
    "LEASE_BLOB_NAME",
    "LEASE_REF_PREFIX",
    "MAX_LEASE_TTL_S",
    "MIN_LEASE_TTL_S",
    "MUTEX_REF_PREFIX",
    "StalePodEpochError",
    "load_lease_provider",
    "reap_fenced_pod_leases",
]
