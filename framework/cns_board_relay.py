# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Tier-2 BoardTransport relay adapters (Git-ref relay & SSRF-guarded HTTPS relay).

Pure Python 3.9+ stdlib module (zero third-party deps, zero top-level
``sqlite3`` imports, zero raw filesystem IO, zero artificial agent-count caps).

Implements ``cns_board.BoardTransport`` / ``cns_board.BoardTransportSPI``:
  1. ``GitRefBoardTransport`` — syncs pod presence and public channel messages
     over ``refs/cns/board/pods/<pod_id>`` and
     ``refs/cns/board/channels/<hash>`` via atomic 3-arg ``git update-ref``
     CAS, strictly excluding ``local_private`` and non-public scope records
     (``PRIV-06``).
  2. ``HttpBoardRelayTransport`` — pluggable HTTPS relay adapter with
     fail-closed SSRF/host allowlist validation (reusing
     ``cns_remote_transport``), injectable ``transport`` callable for
     zero-socket tests, strict ``PRIV-06`` filtering, and non-lossy
     per-sender unacked-critical quota preservation.
"""

from __future__ import annotations

from collections import deque
import hashlib
import json
import os
from pathlib import Path
import random
import re
import subprocess
import time
from typing import Any, Callable, Mapping, Optional, Sequence
import urllib.parse

if __package__:
    from . import cns_board
    from . import cns_remote_transport
    from . import cns_storage
else:  # pragma: no cover - direct framework/ import path
    import cns_board  # type: ignore[no-redef]
    import cns_remote_transport  # type: ignore[no-redef]
    import cns_storage  # type: ignore[no-redef]


BOARD_PODS_REF_PREFIX = "refs/cns/board/pods"
BOARD_CHANNELS_REF_PREFIX = "refs/cns/board/channels"
BOARD_BLOB_NAME = "board.json"
DEFAULT_MAX_UNACKED_CRITICAL_PER_AGENT = 25
DEFAULT_CAS_RETRIES = 6
DEFAULT_GIT_TIMEOUT_S = 30.0
MAX_DISPATCH_DEDUP_IDS = 2048
MAX_OVERFLOW_HISTORY = 500
CRITICAL_KINDS: frozenset[str] = frozenset({"directive", "escalation"})
_SAFE_POD_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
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
    env.setdefault("GIT_AUTHOR_NAME", "SwarmCNS Board Relay")
    env.setdefault("GIT_AUTHOR_EMAIL", "board-relay@swarmcns.local")
    env.setdefault("GIT_COMMITTER_NAME", "SwarmCNS Board Relay")
    env.setdefault("GIT_COMMITTER_EMAIL", "board-relay@swarmcns.local")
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


def _channel_ref(channel: str) -> str:
    clean = str(channel or "global").strip() or "global"
    digest = hashlib.sha256(clean.encode("utf-8")).hexdigest()[:24]
    return f"{BOARD_CHANNELS_REF_PREFIX}/{digest}"


def _pod_ref(pod_id: str) -> str:
    raw = str(pod_id or "default").strip() or "default"
    if _SAFE_POD_RE.match(raw) and ".." not in raw:
        return f"{BOARD_PODS_REF_PREFIX}/{raw}"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
    return f"{BOARD_PODS_REF_PREFIX}/pod-{digest}"


def _is_public_safe_record(record: Mapping[str, Any]) -> bool:
    """Fail-closed PRIV-06 guard: allow ONLY non-private, public-scope records onto public refs."""
    if bool(record.get("local_private")) or bool(record.get("private")) or bool(record.get("is_private")):
        return False
    vis = str(record.get("visibility") or "").strip().lower()
    if vis and vis != "public":
        return False
    raw_scope = str(record.get("scope_id") or "").strip()
    if raw_scope and raw_scope != cns_storage.SCOPE_PUBLIC:
        return False
    return True


def _is_pinned_critical(message: Mapping[str, Any]) -> bool:
    if bool(message.get("acked")) or bool(message.get("resolved")):
        return False
    prio = str(message.get("priority") or "").strip().lower()
    kind = str(message.get("kind") or "").strip().lower()
    if bool(message.get("needs_human")):
        return True
    return prio == "critical" or kind in CRITICAL_KINDS


def _is_unconditional_pinner(message: Mapping[str, Any]) -> bool:
    sender_type = str(message.get("sender_type") or "").strip().lower()
    return sender_type in ("human_owner", "leader") or bool(message.get("leader_verified"))


def _partition_with_critical_quota(
    messages: Sequence[Mapping[str, Any]],
    *,
    max_unacked_per_agent: int = DEFAULT_MAX_UNACKED_CRITICAL_PER_AGENT,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Preserve all messages without silent drops while capping non-leader unacked critical pins."""
    cap = max(1, int(max_unacked_per_agent))
    active: list[dict[str, Any]] = []
    overflow: list[dict[str, Any]] = []
    per_sender_count: dict[str, int] = {}

    for raw in messages:
        if not isinstance(raw, Mapping):
            continue
        msg = dict(raw)
        if _is_pinned_critical(msg) and not _is_unconditional_pinner(msg):
            sender = str(msg.get("from") or msg.get("sender") or msg.get("agent") or "unknown").strip() or "unknown"
            count = per_sender_count.get(sender, 0)
            if count >= cap:
                msg["overflow_reason"] = "priority_quota_exceeded"
                overflow.append(msg)
                continue
            per_sender_count[sender] = count + 1
        active.append(msg)
    return active, overflow


def _merge_dedup_messages(
    existing: Sequence[Mapping[str, Any]],
    incoming: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    seen: set[str] = set()
    merged: list[dict[str, Any]] = []
    for item in (*existing, *incoming):
        if not isinstance(item, Mapping):
            continue
        msg = dict(item)
        mid = str(msg.get("id") or "").strip()
        if not mid:
            mid = hashlib.sha256(
                json.dumps(msg, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest()[:16]
            msg["id"] = mid
        if mid in seen:
            continue
        seen.add(mid)
        merged.append(msg)
    return merged


# ---------------------------------------------------------------------------
# 1. GitRefBoardTransport
# ---------------------------------------------------------------------------


def _message_dedup_key(message: Mapping[str, Any]) -> str:
    mid = str(message.get("id") or "").strip()
    if mid:
        return f"id:{mid}"
    return "sha:" + hashlib.sha256(
        json.dumps(dict(message), sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:24]


class _BoundedDedupRing:
    """Bounded FIFO set of recently dispatched message keys (max ``maxlen``)."""

    def __init__(self, maxlen: int = MAX_DISPATCH_DEDUP_IDS) -> None:
        self._maxlen = max(1, int(maxlen))
        self._order: deque[str] = deque()
        self._seen: set[str] = set()

    def contains(self, key: str) -> bool:
        return key in self._seen

    def add(self, key: str) -> None:
        if key in self._seen:
            return
        if len(self._order) >= self._maxlen:
            oldest = self._order.popleft()
            self._seen.discard(oldest)
        self._order.append(key)
        self._seen.add(key)


class GitRefBoardTransport(cns_board.BoardTransport):
    """Git-ref CAS ``BoardTransport`` over ``refs/cns/board/pods/*`` and ``channels/*``."""

    def __init__(
        self,
        repo_root: Path | str,
        config: dict[str, Any] | None = None,
        *,
        git_bin: str | None = None,
        cas_retries: int = DEFAULT_CAS_RETRIES,
    ) -> None:
        root = Path(repo_root).expanduser().resolve()
        super().__init__(root, config or {})
        self._git_bin = git_bin
        self._cas_retries = max(1, int(cas_retries))
        self._max_unacked_critical = max(
            1,
            int(
                self.config.get("max_unacked_critical_per_agent")
                or DEFAULT_MAX_UNACKED_CRITICAL_PER_AGENT
            ),
        )
        self._dispatched_ids = _BoundedDedupRing(MAX_DISPATCH_DEDUP_IDS)

    def _read_ref(self, ref_name: str) -> tuple[str | None, dict[str, Any] | None]:
        rev = _run_git(
            self.repo_root,
            ["rev-parse", "--verify", f"{ref_name}^{{commit}}"],
            git_bin=self._git_bin,
        )
        if rev.returncode != 0:
            return None, None
        oid = rev.stdout.decode("utf-8", errors="replace").strip()
        if not _HEX_OID_RE.match(oid):
            return None, None
        blob = _run_git(
            self.repo_root,
            ["show", f"{oid}:{BOARD_BLOB_NAME}"],
            git_bin=self._git_bin,
        )
        if blob.returncode != 0:
            return oid, None
        try:
            parsed = json.loads(blob.stdout.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return oid, None
        return oid, dict(parsed) if isinstance(parsed, dict) else None

    def _write_ref_cas(
        self,
        ref_name: str,
        payload: Mapping[str, Any],
        expected_old_oid: str | None,
    ) -> tuple[bool, str]:
        body = (json.dumps(dict(payload), sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
        hp = _run_git(self.repo_root, ["hash-object", "-w", "--stdin"], git_bin=self._git_bin, input_bytes=body)
        if hp.returncode != 0:
            return False, hp.stderr.decode("utf-8", errors="replace").strip()
        blob_oid = hp.stdout.decode("utf-8", errors="replace").strip()

        tp = _run_git(
            self.repo_root,
            ["mktree"],
            git_bin=self._git_bin,
            input_bytes=f"100644 blob {blob_oid}\t{BOARD_BLOB_NAME}\n".encode("utf-8"),
        )
        if tp.returncode != 0:
            return False, tp.stderr.decode("utf-8", errors="replace").strip()
        tree_oid = tp.stdout.decode("utf-8", errors="replace").strip()

        cargs = ["commit-tree", tree_oid]
        if expected_old_oid:
            cargs.extend(["-p", expected_old_oid])
        cp = _run_git(self.repo_root, cargs, git_bin=self._git_bin, input_bytes=b"cns board relay\n")
        if cp.returncode != 0:
            return False, cp.stderr.decode("utf-8", errors="replace").strip()
        new_oid = cp.stdout.decode("utf-8", errors="replace").strip()

        old_arg = expected_old_oid if expected_old_oid else ("0" * len(new_oid))
        up = _run_git(
            self.repo_root,
            ["update-ref", "-m", "cns board relay cas", ref_name, new_oid, old_arg],
            git_bin=self._git_bin,
        )
        if up.returncode != 0:
            return False, up.stderr.decode("utf-8", errors="replace").strip()
        return True, ""

    def on_presence_updated(self, record: dict[str, Any]) -> None:
        if not isinstance(record, dict) or not _is_public_safe_record(record):
            return None
        pod_id = str(record.get("pod_id") or self.config.get("pod_id") or "default").strip() or "default"
        agent_key = str(record.get("session_key") or record.get("agent") or record.get("id") or pod_id).strip()
        ref_name = _pod_ref(pod_id)
        for attempt in range(self._cas_retries):
            old_oid, doc = self._read_ref(ref_name)
            payload = dict(doc) if isinstance(doc, dict) else {"version": 1, "pod_id": pod_id, "presence": {}}
            pres = dict(payload.get("presence") or {})
            pres[agent_key] = dict(record)
            payload["presence"] = pres
            payload["updated_at"] = time.time()
            ok, _err = self._write_ref_cas(ref_name, payload, old_oid)
            if ok:
                return None
            time.sleep(min(0.02 * (2 ** attempt), 0.2) * (0.5 + random.random() * 0.5))
        raise RuntimeError("GitRefBoardTransport CAS retry budget exhausted")

    def on_message_posted(self, message: dict[str, Any]) -> None:
        if not isinstance(message, dict):
            return None
        channel = str(message.get("channel") or "global").strip() or "global"
        self.on_channel_message_posted(channel, message)
        return None

    def on_channel_message_posted(self, channel: str, message: dict[str, Any]) -> None:
        if not isinstance(message, dict) or not _is_public_safe_record(message):
            return None
        dedup_key = _message_dedup_key(message)
        if self._dispatched_ids.contains(dedup_key):
            return None
        clean_ch = str(channel or "global").strip() or "global"
        ref_name = _channel_ref(clean_ch)
        for attempt in range(self._cas_retries):
            old_oid, doc = self._read_ref(ref_name)
            payload = (
                dict(doc)
                if isinstance(doc, dict)
                else {"version": 1, "channel": clean_ch, "next_seq": 1, "messages": [], "overflow": []}
            )
            existing_msgs = list(payload.get("messages") or [])
            existing_overflow = list(payload.get("overflow") or [])
            next_seq = int(payload.get("next_seq") or (len(existing_msgs) + len(existing_overflow) + 1))

            msg_copy = dict(message)
            msg_copy.setdefault("channel", clean_ch)
            if not isinstance(msg_copy.get("seq"), int):
                msg_copy["seq"] = next_seq
                next_seq += 1
            else:
                next_seq = max(next_seq, int(msg_copy["seq"]) + 1)

            merged = _merge_dedup_messages([*existing_msgs, *existing_overflow], [msg_copy])
            active, overflow = _partition_with_critical_quota(
                merged, max_unacked_per_agent=self._max_unacked_critical
            )
            payload["channel"] = clean_ch
            payload["next_seq"] = next_seq
            payload["messages"] = active
            payload["overflow"] = overflow
            payload["updated_at"] = time.time()
            ok, _err = self._write_ref_cas(ref_name, payload, old_oid)
            if ok:
                self._dispatched_ids.add(dedup_key)
                return None
            time.sleep(min(0.02 * (2 ** attempt), 0.2) * (0.5 + random.random() * 0.5))
        raise RuntimeError("GitRefBoardTransport CAS retry budget exhausted")

    def _list_refs(self, prefix: str) -> list[str]:
        proc = _run_git(
            self.repo_root,
            ["for-each-ref", "--format=%(refname)", f"{prefix}/"],
            git_bin=self._git_bin,
        )
        if proc.returncode != 0:
            return []
        return [line.strip() for line in proc.stdout.decode("utf-8", errors="replace").splitlines() if line.strip()]

    def pull_remote(self) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
        presence: dict[str, dict[str, Any]] = {}
        messages: list[dict[str, Any]] = []
        for pref in self._list_refs(BOARD_PODS_REF_PREFIX):
            _oid, doc = self._read_ref(pref)
            if isinstance(doc, dict) and isinstance(doc.get("presence"), Mapping):
                for k, v in doc["presence"].items():
                    if isinstance(v, Mapping) and _is_public_safe_record(v):
                        presence[str(k)] = dict(v)
        for cref in self._list_refs(BOARD_CHANNELS_REF_PREFIX):
            _oid, doc = self._read_ref(cref)
            if isinstance(doc, dict):
                raw_msgs = list(doc.get("messages") or [])
                messages.extend(
                    dict(m) for m in raw_msgs if isinstance(m, Mapping) and _is_public_safe_record(m)
                )
        return presence, _merge_dedup_messages([], messages)

    def pull_channel_remote(self, channel: str, *, since_seq: int = 0) -> list[dict[str, Any]]:
        clean_ch = str(channel or "global").strip() or "global"
        _oid, doc = self._read_ref(_channel_ref(clean_ch))
        if not isinstance(doc, dict):
            return []
        out: list[dict[str, Any]] = []
        for m in doc.get("messages") or []:
            if not isinstance(m, Mapping) or not _is_public_safe_record(m):
                continue
            seq = int(m.get("seq") or 0)
            if seq > int(since_seq):
                out.append(dict(m))
        return out

    def pull_channel_overflow(self, channel: str) -> list[dict[str, Any]]:
        """Inspect non-lossy unacked-critical quota overflow messages for ``channel``."""
        clean_ch = str(channel or "global").strip() or "global"
        _oid, doc = self._read_ref(_channel_ref(clean_ch))
        if not isinstance(doc, dict):
            return []
        return [
            dict(m) for m in (doc.get("overflow") or [])
            if isinstance(m, Mapping) and _is_public_safe_record(m)
        ]


# ---------------------------------------------------------------------------
# 2. HttpBoardRelayTransport (SSRF-guarded HTTPS relay + quota preservation)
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


class HttpBoardRelayTransport(cns_board.BoardTransport):
    """Pluggable HTTPS ``BoardTransport`` relay with SSRF allowlist & critical-quota preservation."""

    def __init__(
        self,
        repo_root: Path | str,
        config: dict[str, Any] | None = None,
        *,
        transport: HttpTransportFn | None = None,
    ) -> None:
        root = Path(repo_root).expanduser().resolve()
        cfg = dict(config or {})
        super().__init__(root, cfg)
        self._transport = transport or cfg.get("transport")
        self._allowed_hosts = frozenset(
            str(h).strip().lower().rstrip(".") for h in (cfg.get("allowed_hosts") or ()) if str(h or "").strip()
        )
        if not self._allowed_hosts:
            raise cns_board.BoardPolicyError(
                "HttpBoardRelayTransport requires a non-empty allowed_hosts allowlist (fail-closed)"
            )
        base_url = str(cfg.get("base_url") or "").strip().rstrip("/")
        validated_url, _ips = cns_remote_transport.resolve_and_validate_outbound_url(
            base_url,
            allowed_hosts=self._allowed_hosts,
            repo_root=root,
            resolve_dns=(self._transport is None),
        )
        self._base_url = validated_url.rstrip("/")
        self._auth_token = cfg.get("auth_token")
        self._timeout_s = max(1.0, float(cfg.get("timeout_s") or 10.0))
        self._max_unacked_critical = max(
            1,
            int(cfg.get("max_unacked_critical_per_agent") or DEFAULT_MAX_UNACKED_CRITICAL_PER_AGENT),
        )
        self._allow_non_public = bool(cfg.get("allow_non_public", False))
        self._sent_per_sender_critical: dict[str, int] = {}
        self._dispatched_ids = _BoundedDedupRing(MAX_DISPATCH_DEDUP_IDS)
        self.last_overflow: list[dict[str, Any]] = []

    def reset_sender_critical_quota(self, sender: str | None = None) -> None:
        """Reset unacked-critical quota counters for one sender or all senders."""
        if sender is None:
            self._sent_per_sender_critical.clear()
        else:
            self._sent_per_sender_critical.pop(str(sender).strip(), None)

    def _record_overflow(self, items: Sequence[dict[str, Any]]) -> None:
        if not items:
            return
        self.last_overflow.extend(items)
        if len(self.last_overflow) > MAX_OVERFLOW_HISTORY:
            self.last_overflow = self.last_overflow[-MAX_OVERFLOW_HISTORY:]

    @property
    def base_url(self) -> str:
        return self._base_url

    def _allowed_record(self, record: Mapping[str, Any]) -> bool:
        if self._allow_non_public:
            return True
        return _is_public_safe_record(record)

    def _request(self, method: str, endpoint: str, payload: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        url = f"{self._base_url}/{endpoint.lstrip('/')}"
        validated_url, validated_ips = cns_remote_transport.resolve_and_validate_outbound_url(
            url,
            allowed_hosts=self._allowed_hosts,
            repo_root=self.repo_root,
            resolve_dns=(self._transport is None),
        )
        headers: dict[str, str] = {"Accept": "application/json"}
        if self._auth_token:
            headers["Authorization"] = f"Bearer {self._auth_token}"
        if self._transport is not None:
            return self._transport(method, validated_url, payload, headers)
        return _default_pinned_https_request(
            method,
            validated_url,
            payload,
            headers,
            allowed_hosts=self._allowed_hosts,
            repo_root=self.repo_root,
            timeout_s=self._timeout_s,
        )

    def on_presence_updated(self, record: dict[str, Any]) -> None:
        if not isinstance(record, dict) or not self._allowed_record(record):
            return None
        self._request("POST", "v1/board/presence", {"record": dict(record)})
        return None

    def on_message_posted(self, message: dict[str, Any]) -> None:
        if not isinstance(message, dict):
            return None
        channel = str(message.get("channel") or "global").strip() or "global"
        self.on_channel_message_posted(channel, message)
        return None

    def on_channel_message_posted(self, channel: str, message: dict[str, Any]) -> None:
        if not isinstance(message, dict) or not self._allowed_record(message):
            return None
        dedup_key = _message_dedup_key(message)
        if self._dispatched_ids.contains(dedup_key):
            return None
        clean_ch = str(channel or "global").strip() or "global"
        msg = dict(message)
        msg.setdefault("channel", clean_ch)
        is_overflow = False
        quota_sender: str | None = None
        if _is_pinned_critical(msg) and not _is_unconditional_pinner(msg):
            sender = str(msg.get("from") or msg.get("sender") or msg.get("agent") or "unknown").strip() or "unknown"
            count = self._sent_per_sender_critical.get(sender, 0)
            if count >= self._max_unacked_critical:
                msg["overflow_reason"] = "priority_quota_exceeded"
                is_overflow = True
            else:
                quota_sender = sender
        self._request(
            "POST",
            "v1/board/messages",
            {"channel": clean_ch, "message": msg, "overflow": is_overflow},
        )
        self._dispatched_ids.add(dedup_key)
        if is_overflow:
            self._record_overflow([dict(msg)])
        elif quota_sender is not None:
            self._sent_per_sender_critical[quota_sender] = self._sent_per_sender_critical.get(quota_sender, 0) + 1
        return None

    def pull_remote(self) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
        status, body = self._request("GET", "v1/board/pull", None)
        if status != 200:
            return {}, []
        raw_pres = body.get("presence") if isinstance(body.get("presence"), Mapping) else {}
        presence = {
            str(k): dict(v)
            for k, v in raw_pres.items()
            if isinstance(v, Mapping) and self._allowed_record(v)
        }
        raw_msgs = body.get("messages") if isinstance(body.get("messages"), list) else []
        filtered = [dict(m) for m in raw_msgs if isinstance(m, Mapping) and self._allowed_record(m)]
        active, overflow = _partition_with_critical_quota(
            filtered, max_unacked_per_agent=self._max_unacked_critical
        )
        if overflow:
            self._record_overflow(overflow)
        return presence, active

    def pull_channel_remote(self, channel: str, *, since_seq: int = 0) -> list[dict[str, Any]]:
        clean_ch = str(channel or "global").strip() or "global"
        q = urllib.parse.urlencode({"channel": clean_ch, "since_seq": int(since_seq)})
        status, body = self._request("GET", f"v1/board/channel?{q}", None)
        if status != 200:
            return []
        raw_msgs = body.get("messages") if isinstance(body.get("messages"), list) else []
        filtered = [
            dict(m)
            for m in raw_msgs
            if isinstance(m, Mapping)
            and self._allowed_record(m)
            and int(m.get("seq") or 0) > int(since_seq)
        ]
        active, overflow = _partition_with_critical_quota(
            filtered, max_unacked_per_agent=self._max_unacked_critical
        )
        if overflow:
            self._record_overflow(overflow)
        return active


__all__ = [
    "BOARD_BLOB_NAME",
    "BOARD_CHANNELS_REF_PREFIX",
    "BOARD_PODS_REF_PREFIX",
    "DEFAULT_MAX_UNACKED_CRITICAL_PER_AGENT",
    "GitRefBoardTransport",
    "HttpBoardRelayTransport",
    "HttpTransportFn",
    "MAX_DISPATCH_DEDUP_IDS",
    "MAX_OVERFLOW_HISTORY",
]
