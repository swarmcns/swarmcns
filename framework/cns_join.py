# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Consent-first, zero-diff ``cns join`` orchestration engine (SwarmCNS v2.8.0).

Execution order (fail-closed):
  1. Route ``--invite`` / invite tokens cleanly to ``cns team join``.
  2. Refuse uninitialized repositories loudly with 1-line ``cns init`` guidance.
  3. Run pure-Python ``cns_trust.verify_repo_security(root)`` BEFORE any Git subprocess.
  4. Check ``cns_config.check_min_cns_version(root, mutating=False)`` (warn on read-only).
  5. Check ``git check-ignore`` + symlink safety for ``.cns-board/`` and ``.cns-local/``.
  6. Evaluate ``cns_trust.evaluate_cns_join_consent_gate(...)`` before writing local state.
  7. Fetch live ``refs/cns/leases/*`` and ``refs/cns/board`` / ``refs/cns/users/*`` read-only
     (zero worktree writes if unignored; graceful read-only fallback on forks/offline).
  8. Publish presence ONLY with explicit consent (``--yes`` or interactive TTY approval),
     writable remote, and ``PRIV-06`` / ``cns_privacy.evaluate_ref_sync_privacy_gate`` allow.
  9. Print rich payoff with ``<untrusted_peer_presence>``, ``<untrusted_remote_lease>``,
     and ``<untrusted_peer_message>`` fencing for remote content.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
import time
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import cns_board
import cns_config
import cns_privacy
import cns_remote_leases
import cns_trust

_ANSI_ESC_RE = re.compile(
    r"\x1b(?:\][^\x07\x1b]*(?:\x07|\x1b\\)|\[[0-?]*[ -/]*[@-~]|[@-Z\\-_])"
)
_CTRL_BIDI_RE = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]"
)
_UNTRUSTED_CLOSE_RE = re.compile(r"<\s*/?\s*untrusted_", re.IGNORECASE)
_INVITE_SCHEMES = ("cns-invite://", "eos-invite://")
_DEFAULT_MESSAGE_LIMIT = 8
_DEFAULT_READY_LIMIT = 10


def _sanitize_fenced_text(raw: Any, *, max_len: int = 512) -> str:
    """Strip ANSI escapes, control/bidi characters, and ``</untrusted_`` tag breakouts."""
    text = str(raw or "")
    text = _ANSI_ESC_RE.sub("", text)
    text = _CTRL_BIDI_RE.sub("", text)
    text = _UNTRUSTED_CLOSE_RE.sub("[neutralized-untrusted-tag]", text)
    text = text.replace("\r", " ").strip()
    if len(text) > max_len:
        text = text[: max_len - 1] + "…"
    return text


def _fence_tag(tag: str, body: str, *, author: str = "") -> str:
    safe_author = _sanitize_fenced_text(author, max_len=64).replace('"', "'")
    safe_body = _sanitize_fenced_text(body, max_len=600)
    if safe_author:
        return f'<{tag} author="{safe_author}">{safe_body}</{tag}>'
    return f"<{tag}>{safe_body}</{tag}>"


def is_invite_token(value: str | None) -> bool:
    if not value:
        return False
    low = str(value).strip().lower()
    return any(low.startswith(prefix) for prefix in _INVITE_SCHEMES)


def _git_safe_cmd(root: Path, args: list[str], *, timeout: float = 5.0) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["SSH_ASKPASS_REQUIRE"] = "never"
    return subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-C", str(root), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
        check=False,
    )


def _is_git_repo(root: Path) -> bool:
    return (root / ".git").exists()


def _check_local_dirs_gitignored(root: Path) -> dict[str, Any]:
    """Verify ``.cns-board/`` and ``.cns-local/`` are gitignored and not symlinks."""
    board_path = root / ".cns-board"
    local_path = root / ".cns-local"
    board_symlink = board_path.is_symlink()
    local_symlink = local_path.is_symlink()
    if board_symlink or local_symlink:
        return {
            "ok": False,
            "board_ignored": False,
            "local_ignored": False,
            "board_symlink": board_symlink,
            "local_symlink": local_symlink,
            "reason": "symlink_detected",
        }
    if not _is_git_repo(root):
        bi = cns_config._gitignore_ignores_dir_name(root, ".cns-board")
        li = cns_config._gitignore_ignores_dir_name(root, ".cns-local")
        return {
            "ok": bool(bi and li),
            "board_ignored": bool(bi),
            "local_ignored": bool(li),
            "board_symlink": False,
            "local_symlink": False,
            "reason": "non_git_gitignore_check" if (bi and li) else "unignored_local_dirs",
        }
    try:
        b_proc = _git_safe_cmd(root, ["check-ignore", "-q", ".cns-board/"])
        l_proc = _git_safe_cmd(root, ["check-ignore", "-q", ".cns-local/"])
        bi = b_proc.returncode == 0
        li = l_proc.returncode == 0
        return {
            "ok": bool(bi and li),
            "board_ignored": bool(bi),
            "local_ignored": bool(li),
            "board_symlink": False,
            "local_symlink": False,
            "reason": "ok" if (bi and li) else "unignored_local_dirs",
        }
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "ok": False,
            "board_ignored": False,
            "local_ignored": False,
            "board_symlink": False,
            "local_symlink": False,
            "reason": f"check_ignore_failed:{exc}",
        }


def _external_cache_dir(root: Path) -> Path:
    digest = hashlib.sha256(str(root.resolve()).encode("utf-8")).hexdigest()[:16]
    return cns_config.global_home_dir() / "repos" / digest


def _is_repo_initialized(root: Path) -> bool:
    if cns_config.resolve_repo_config_file(root) is not None:
        return True
    if (root / "cns" / "cns_repo_config.yaml").is_file():
        return True
    if (root / "eos" / "cns_repo_config.yaml").is_file():
        return True
    if (root / "cns" / "eos_repo_config.yaml").is_file():
        return True
    if (root / "eos" / "eos_repo_config.yaml").is_file():
        return True
    if (root / "specs" / "CNS_HOME.md").is_file():
        return True
    if (root / "specs" / "EOS_HOME.md").is_file():
        return True
    return False


def _is_safe_ref_segment(seg: str) -> bool:
    return bool(seg) and "/" not in seg and ".." not in seg and not seg.startswith(".") and not any(ch.isspace() for ch in seg)


def _read_remote_board_memory_only(
    root: Path,
    *,
    remote: str,
    timeout_seconds: float,
) -> dict[str, Any]:
    """Fetch remote board/user/control refs into Git object db only (zero worktree writes) and decode in memory."""
    fetched = False
    offline = False
    error = ""
    sessions: dict[str, dict[str, Any]] = {}
    messages: list[dict[str, Any]] = []
    seen_msg_ids: set[str] = set()
    reservations: dict[str, dict[str, Any]] = {}
    ref_now = datetime.now(timezone.utc)

    try:
        ls_ok, ls_oids, ls_err = cns_board._ls_remote_board_refs(root, remote, timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        return {
            "fetched": False,
            "offline": True,
            "read_only": True,
            "error": f"git ls-remote {remote} timed out after {timeout_seconds}s",
            "sessions": sessions,
            "messages": messages,
            "reservations": reservations,
        }

    if not ls_ok:
        err_txt = str(ls_err or "").strip()
        if any(tok in err_txt.lower() for tok in ("could not resolve", "connection refused", "network is unreachable", "timed out")):
            offline = True
        error = cns_remote_leases._sanitize_error_urls(err_txt)
        return {
            "fetched": False,
            "offline": offline,
            "read_only": True,
            "error": error,
            "sessions": sessions,
            "messages": messages,
            "reservations": reservations,
        }

    fetch_specs: list[str] = []
    tracking_refs: list[str] = []
    for rname in sorted(ls_oids.keys()):
        t_ref: str | None = None
        if rname == cns_board.CANONICAL_GIT_BOARD_REF:
            t_ref = "refs/cns/_cache/join_ro_board"
        elif rname == cns_board.DEFAULT_GIT_BOARD_REF:
            t_ref = "refs/eos/_cache/join_ro_board"
        elif rname == cns_board.CANONICAL_CONTROL_GIT_REF:
            t_ref = "refs/cns/_cache/join_ro_control"
        elif rname == cns_board.CONTROL_GIT_REF:
            t_ref = "refs/eos/_cache/join_ro_control"
        elif rname.startswith(cns_board.CANONICAL_USER_REFS_PREFIX):
            handle = rname[len(cns_board.CANONICAL_USER_REFS_PREFIX):]
            if _is_safe_ref_segment(handle):
                t_ref = f"refs/cns/_cache/join_ro_users/{handle}"
        elif rname.startswith(cns_board.USER_REFS_PREFIX):
            handle = rname[len(cns_board.USER_REFS_PREFIX):]
            if _is_safe_ref_segment(handle):
                t_ref = f"refs/eos/_cache/join_ro_users/{handle}"
        if t_ref is not None:
            fetch_specs.append(f"+{rname}:{t_ref}")
            tracking_refs.append(t_ref)

    if fetch_specs:
        try:
            proc = _git_safe_cmd(
                root,
                ["fetch", "--no-tags", "--force", remote, *fetch_specs],
                timeout=timeout_seconds,
            )
        except subprocess.TimeoutExpired:
            offline = True
            error = f"git fetch {remote} timed out after {timeout_seconds}s"
        else:
            if proc.returncode == 0:
                fetched = True
                for t_ref in tracking_refs:
                    rs, rm_list, rr, _rc = cns_board._read_git_ref_board(root, t_ref)
                    for sk, sv in rs.items():
                        if not isinstance(sv, dict):
                            continue
                        san_s = cns_board._sanitize_remote_presence(sv, ref_now)
                        cur_s = sessions.get(sk)
                        cur_dt = cns_board._parse_iso(str(cur_s.get("last_seen") or "")) if cur_s is not None else None
                        new_dt = cns_board._parse_iso(str(san_s.get("last_seen") or ""))
                        if cur_s is None or (new_dt is not None and (cur_dt is None or new_dt > cur_dt)):
                            sessions[sk] = san_s
                    for rm in rm_list:
                        if not isinstance(rm, dict):
                            continue
                        mid = str(rm.get("id") or "")
                        if mid and mid in seen_msg_ids:
                            continue
                        san_m = cns_board._sanitize_remote_message(
                            cns_board._strip_remote_trust_keys(rm),
                            ref_now,
                            sig_verified=False,
                            leader_verified=False,
                        )
                        if mid:
                            seen_msg_ids.add(mid)
                        messages.append(san_m)
                    for rk, rv in rr.items():
                        if not isinstance(rv, dict):
                            continue
                        san_r = cns_board._sanitize_remote_reservation(rv, ref_now)
                        if rk not in reservations:
                            reservations[rk] = san_r
            else:
                err_txt = (proc.stderr or proc.stdout or "").strip()
                if any(tok in err_txt.lower() for tok in ("could not resolve", "connection refused", "network is unreachable", "timed out")):
                    offline = True
                error = cns_remote_leases._sanitize_error_urls(err_txt)
    else:
        fetched = True

    return {
        "fetched": fetched,
        "offline": offline,
        "read_only": True,
        "error": error,
        "sessions": sessions,
        "messages": messages,
        "reservations": reservations,
    }


def _collect_ready_cards(root: Path, epic_mod: Any | None, *, limit: int = _DEFAULT_READY_LIMIT) -> list[dict[str, str]]:
    if epic_mod is None:
        return []
    ready_out: list[dict[str, str]] = []
    try:
        epics = epic_mod._iter_repo_epics_for_board(root)
    except Exception:  # noqa: BLE001
        return []
    for ep in epics:
        try:
            cards, _issues = epic_mod.load_cards(ep)
            by_id = {c.id: c for c in cards}
            for c in cards:
                if getattr(c, "status", "") != "todo":
                    continue
                deps = getattr(c, "depends_on", None) or ()
                all_done = True
                for dep in deps:
                    d_obj = by_id.get(dep)
                    if d_obj is not None and getattr(d_obj, "status", "") not in ("done", "dropped", "moved"):
                        all_done = False
                        break
                if all_done:
                    ready_out.append({
                        "epic": ep.name,
                        "epic_path": ep.display(ep.root),
                        "card_id": c.id,
                        "title": _sanitize_fenced_text(getattr(c, "title", ""), max_len=100),
                    })
                    if len(ready_out) >= limit:
                        return ready_out
        except Exception:  # noqa: BLE001
            continue
    return ready_out


def _default_agent_handle(root: Path, cfg: dict[str, Any]) -> str:
    try:
        ident = cns_config.resolve_local_identity(root, cfg)
        h = str(ident.get("handle") or "").strip()
        if h:
            return h
    except Exception:  # noqa: BLE001
        pass
    user = os.environ.get("USER") or os.environ.get("USERNAME") or "dev"
    clean = re.sub(r"[^A-Za-z0-9._-]", "-", user).strip("-") or "dev"
    return clean[:48]


def _prompt_yes_no(prompt: str, *, input_fn: Callable[[str], str] | None = None) -> bool:
    reader = input_fn if input_fn is not None else input
    try:
        ans = reader(prompt).strip().lower()
    except (EOFError, KeyboardInterrupt):
        return False
    return ans in ("y", "yes")


def _format_sync_status_label(status: str) -> str:
    mapping = {
        "live_read_write": "live read-write",
        "read_only_fork": "read-only fork",
        "read_only_preview": "read-only preview (no consent to publish presence)",
        "read_only_external_cache": "read-only (local dirs unignored; zero worktree writes)",
        "offline": "offline",
        "local_only": "local only (no remote configured)",
    }
    return mapping.get(status, status)


def _fence_presence_row(row: dict[str, Any]) -> str:
    agent = _sanitize_fenced_text(row.get("agent") or "unknown", max_len=64)
    role = _sanitize_fenced_text(row.get("role") or "standalone", max_len=32)
    card = _sanitize_fenced_text(row.get("card") or "idle", max_len=64)
    paths = row.get("owns_paths") or []
    paths_txt = f" owns={','.join(_sanitize_fenced_text(p, max_len=80) for p in paths[:6])}" if paths else ""
    summary = f"{agent} [{role}] on {card}{paths_txt}"
    if row.get("remote_ingested"):
        return _fence_tag("untrusted_peer_presence", summary, author=agent)
    return summary


def _fence_message_row(msg: dict[str, Any]) -> str:
    sender = _sanitize_fenced_text(msg.get("from_agent") or "unknown", max_len=64)
    to = _sanitize_fenced_text(msg.get("to") or "@all", max_len=64)
    kind = _sanitize_fenced_text(msg.get("kind") or "note", max_len=24)
    body = _sanitize_fenced_text(msg.get("message") or "", max_len=300)
    raw = f"[{kind}] {sender} -> {to}: {body}"
    if msg.get("remote_ingested"):
        return _fence_tag("untrusted_peer_message", raw, author=sender)
    return raw


def _setup_ide_interactive(root: Path, *, yes: bool, is_tty: bool, input_fn: Callable[[str], str] | None) -> dict[str, Any]:
    """Optional [y/N] IDE MCP/hook setup (never automatic)."""
    if not yes and not is_tty:
        return {"requested": False, "configured": False, "note": "skipped (non-interactive)"}
    if not yes:
        if not _prompt_yes_no("Configure optional local SwarmCNS MCP/hook guidance? [y/N]: ", input_fn=input_fn):
            return {"requested": True, "configured": False, "note": "declined by user"}
    return {
        "requested": True,
        "configured": False,
        "hint": f"Run `cns mcp --repo {root}` or `cns init --repo {root} --dry-run` to inspect client setup.",
    }


_QUOTA_EVAL_KWARGS: frozenset[str] = frozenset({
    "limits",
    "used_5h_pct",
    "used_weekly_pct",
    "hub_used_5h_pct",
    "hub_used_weekly_pct",
    "on_ac_power",
    "user_idle_seconds",
    "user_active",
    "free_disk_gb",
    "ram_used_pct",
    "strict_telemetry",
})


def _evaluate_join_volunteer_guards(
    workspace_root: Path,
    *,
    share_pct: float | None,
    check_lane: bool,
    volunteer_limits_path: Path | str | None,
    lane_check_kwargs: Mapping[str, Any] | None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, dict[str, Any] | None]:
    """Run optional ``--share`` / ``--check-lane`` volunteer guards (lazy import).

    Returns ``(failure_result_or_none, lane_check_result_or_none, quota_result_or_none)``.
    """
    if share_pct is None and not check_lane:
        return (None, None, None)

    import cns_lane_check  # noqa: PLC0415

    if share_pct is not None:
        try:
            cns_lane_check.validate_share_pct(share_pct, field_name="--share")
        except cns_lane_check.VolunteerLimitsError as exc:
            return (
                {
                    "ok": False,
                    "status": "invalid_volunteer_share",
                    "exit_code": 2,
                    "repo_root": str(workspace_root),
                    "error": str(exc),
                },
                None,
                None,
            )

    extra = dict(lane_check_kwargs or {})
    if check_lane:
        lc_res = cns_lane_check.run_lane_check(
            workspace_root,
            limits_path=volunteer_limits_path,
            share_override=share_pct,
            **extra,
        )
        q_res = lc_res.get("quota") if isinstance(lc_res.get("quota"), dict) else None
        if not lc_res.get("ok"):
            return (
                {
                    "ok": False,
                    "status": "lane_check_failed",
                    "exit_code": 2,
                    "repo_root": str(workspace_root),
                    "lane_check": lc_res,
                    "volunteer_quota": q_res,
                    "error": cns_lane_check.format_lane_check_report(lc_res),
                },
                lc_res,
                q_res,
            )
        return (None, lc_res, q_res)

    q_kwargs = {k: v for k, v in extra.items() if k in _QUOTA_EVAL_KWARGS}
    q_res = cns_lane_check.evaluate_volunteer_quota(
        limits_path=volunteer_limits_path,
        share_override=share_pct,
        **q_kwargs,
    )
    if not q_res.get("allow"):
        reasons = ", ".join(q_res.get("reasons") or ["quota_halted"])
        return (
            {
                "ok": False,
                "status": "volunteer_quota_halted",
                "exit_code": 2,
                "repo_root": str(workspace_root),
                "volunteer_quota": q_res,
                "error": f"Volunteer quota halt: {reasons}",
            },
            None,
            q_res,
        )
    return (None, None, q_res)


def run_cns_join(
    repo_root: Path | str,
    *,
    agent: str | None = None,
    invite_token: str | None = None,
    remote: str | None = None,
    timeout_seconds: float | None = None,
    yes: bool = False,
    read_only: bool = False,
    setup_ide: bool = False,
    share_pct: float | None = None,
    check_lane: bool = False,
    volunteer_limits_path: Path | str | None = None,
    lane_check_kwargs: Mapping[str, Any] | None = None,
    message_limit: int = _DEFAULT_MESSAGE_LIMIT,
    ready_limit: int = _DEFAULT_READY_LIMIT,
    no_prompt: bool = False,
    is_tty: bool | None = None,
    input_fn: Callable[[str], str] | None = None,
    invite_handler: Callable[[str], int] | None = None,
    epic_mod: Any | None = None,
) -> dict[str, Any]:
    """Run consent-first zero-diff ``cns join`` on ``repo_root``."""
    root = Path(repo_root).expanduser().resolve()
    eff_tty = sys.stdin.isatty() if is_tty is None else bool(is_tty)

    # 1. Route --invite / invite tokens cleanly to `cns team join`
    eff_invite = str(invite_token or "").strip()
    if not eff_invite and is_invite_token(agent):
        eff_invite = str(agent).strip()
        agent = None
    if eff_invite:
        if callable(invite_handler):
            rc = int(invite_handler(eff_invite))
            return {
                "ok": rc == 0,
                "status": "delegated_to_team_join",
                "exit_code": rc,
                "repo_root": str(root),
                "message": "Delegated invite redemption to `cns team join`.",
            }
        return {
            "ok": True,
            "status": "delegated_to_team_join",
            "exit_code": 0,
            "repo_root": str(root),
            "next_command": "cns team join <invite-token>",
            "message": "Invite token detected. Use `cns team join <invite-token>` to redeem it.",
        }

    # 2. Refuse uninitialized repos loudly (never silently write tracked files)
    if not _is_repo_initialized(root):
        return {
            "ok": False,
            "status": "uninitialized",
            "exit_code": 1,
            "repo_root": str(root),
            "error": f"Repository {root} is not initialized for SwarmCNS. Run `cns init --repo .` first.",
            "next_command": f"cns init --repo {root}",
        }

    # 3. Pure-Python security verification FIRST (zero Git subprocesses!)
    sec_report = cns_trust.verify_repo_security(root)
    repo_security_ok = bool(sec_report.get("ok"))
    if not repo_security_ok:
        decision = cns_trust.evaluate_cns_join_consent_gate(
            repo_security_ok=False,
            local_dirs_gitignored=False,
            human_consent_granted=False,
            min_version_ok=False,
            remote_writable=False,
            write_presence_requested=False,
        )
        return {
            "ok": False,
            "status": "security_blocked",
            "decision": decision,
            "exit_code": 2,
            "repo_root": str(root),
            "security": sec_report,
            "error": "Repository security verification failed; aborting `cns join` before any Git subprocess.",
        }

    # 3b. Optional volunteer cap (--share) & isolation probe (--check-lane) before any Git subprocess.
    vol_fail, lane_check_res, volunteer_quota_res = _evaluate_join_volunteer_guards(
        root,
        share_pct=share_pct,
        check_lane=bool(check_lane),
        volunteer_limits_path=volunteer_limits_path,
        lane_check_kwargs=lane_check_kwargs,
    )
    if vol_fail is not None:
        return vol_fail

    # 4. Version skew check (warn on read-only join, never brick reading)
    cfg = cns_config.load_repo_config(repo_root=root)
    runtime_mode = cns_config.get_repo_runtime_mode(root, cfg)
    ver_check = cns_config.check_min_cns_version(root, mutating=False, cfg=cfg)
    min_version_ok = bool(ver_check.get("ok", True))

    # 5. Check gitignore + symlink safety on .cns-board/ and .cns-local/
    ig_info = _check_local_dirs_gitignored(root)
    local_dirs_gitignored = bool(ig_info.get("ok"))
    ext_cache_dir = str(_external_cache_dir(root)) if not local_dirs_gitignored else None

    # 6. Resolve sync config and cached remote writability
    sync_cfg = cns_config.load_sync_config(cfg=cfg, repo_root=root)
    eff_remote = str(remote or sync_cfg.get("remote") or "origin").strip() or "origin"
    eff_timeout = float(timeout_seconds if timeout_seconds is not None else (sync_cfg.get("timeout_seconds") or 8))
    has_remote = cns_remote_leases._has_git_remote_offline(root, eff_remote)

    sync_state = cns_remote_leases.read_sync_state(root) if local_dirs_gitignored else {}
    now_ep = time.time()
    cached_writable = sync_state.get("remote_writable")
    cached_checked = sync_state.get("writable_checked_at")
    ro_cached = (
        cached_writable is False
        and isinstance(cached_checked, (int, float))
        and (now_ep - float(cached_checked) < cns_remote_leases.REMOTE_WRITABLE_CACHE_TTL_SECONDS)
    )
    remote_writable_est = bool(has_remote and not ro_cached)

    # 7. Consent determination (non-TTY without --yes stays strictly read-only)
    eff_agent = str(agent or "").strip() or _default_agent_handle(root, cfg)
    if read_only:
        human_consent = False
        write_presence_requested = False
    elif yes:
        human_consent = True
        write_presence_requested = True
    elif eff_tty and not no_prompt:
        human_consent = _prompt_yes_no(
            f"Publish your presence as '{eff_agent}' to this repository's swarm board? [y/N]: ",
            input_fn=input_fn,
        )
        write_presence_requested = human_consent
    else:
        human_consent = False
        write_presence_requested = False

    join_decision = cns_trust.evaluate_cns_join_consent_gate(
        repo_security_ok=repo_security_ok,
        local_dirs_gitignored=local_dirs_gitignored,
        human_consent_granted=human_consent,
        min_version_ok=min_version_ok,
        remote_writable=remote_writable_est,
        write_presence_requested=write_presence_requested,
    )

    # 8. Fetch remote leases + board (read-only first; never dirty unignored worktrees)
    leases_result: dict[str, Any] = {
        "ok": True,
        "offline": not has_remote,
        "read_only": not remote_writable_est,
        "leases": [],
        "active": [],
        "clock_skew_warnings": [],
        "error": None,
    }
    if has_remote:
        try:
            leases_result = cns_remote_leases.list_remote_leases_batched(
                root,
                remote=eff_remote,
                timeout_seconds=eff_timeout,
                now_epoch=now_ep,
            )
        except Exception as exc:  # noqa: BLE001
            leases_result = {
                "ok": False,
                "offline": True,
                "read_only": True,
                "leases": [],
                "active": [],
                "clock_skew_warnings": [],
                "error": cns_remote_leases._sanitize_error_urls(str(exc)),
            }

    board_sync_res: dict[str, Any] = {
        "fetched": False,
        "pushed": False,
        "read_only": not remote_writable_est,
        "offline": not has_remote,
        "error": None,
    }
    sessions_list: list[dict[str, Any]] = []
    messages_list: list[dict[str, Any]] = []
    presence_published = False
    warnings: list[str] = []

    if not min_version_ok and ver_check.get("message"):
        warnings.append(str(ver_check["message"]))
    if not local_dirs_gitignored:
        warnings.append(
            "Local dirs (.cns-board/, .cns-local/) are not gitignored or contain a symlink; "
            f"staying strictly read-only with zero worktree writes (external cache: {ext_cache_dir})."
        )
    for sw in leases_result.get("clock_skew_warnings") or []:
        warnings.append(f"Clock skew warning on {sw.get('ref')}: {sw.get('message') or sw.get('reason')}")

    # Determine PRIV-06 gate for presence push
    priv_posture = cns_privacy.load_privacy_policy(root).get("repo_posture", "private_may_publish")
    posture_allows_rp = str(priv_posture) in ("private_team", "local_only")
    priv_push_gate = cns_privacy.evaluate_ref_sync_privacy_gate(
        op="push_board",
        repo_security_ok=repo_security_ok,
        scope="public",
        posture_allows_repo_private=posture_allows_rp,
        has_secret_or_priv06=False,
        remote_push_writable=remote_writable_est,
    )

    if local_dirs_gitignored:
        if has_remote:
            try:
                board_sync_res = cns_board.sync_git_ref(
                    root,
                    remote=eff_remote,
                    pull_only=True,
                    read_only_fallback=True,
                    timeout_seconds=eff_timeout,
                )
            except Exception as exc:  # noqa: BLE001
                board_sync_res = {
                    "fetched": False,
                    "pushed": False,
                    "read_only": True,
                    "offline": True,
                    "error": cns_remote_leases._sanitize_error_urls(str(exc)),
                }

        # Publish presence ONLY when consent gate + privacy gate + writable remote all allow
        can_write_local = join_decision in (
            "allow_join_and_push_presence",
            "allow_join_local_only",
            "allow_join_local_read_only_remote",
        )
        if can_write_local and human_consent:
            try:
                cns_board.record_presence(
                    root,
                    agent=eff_agent,
                    status="active",
                    role="standalone",
                    tool="cli",
                    note="joined via cns join",
                )
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"Failed to record local presence: {exc}")

        if (
            join_decision == "allow_join_and_push_presence"
            and priv_push_gate == "allow_push_board"
            and has_remote
            and not board_sync_res.get("offline")
        ):
            try:
                push_res = cns_board.sync_git_ref(
                    root,
                    remote=eff_remote,
                    pull_only=False,
                    read_only_fallback=True,
                    timeout_seconds=eff_timeout,
                )
                board_sync_res = push_res
                presence_published = bool(push_res.get("pushed"))
                if push_res.get("read_only"):
                    cns_remote_leases.write_sync_state(
                        root,
                        {
                            **cns_remote_leases.read_sync_state(root),
                            "remote_writable": False,
                            "writable_checked_at": now_ep,
                            "last_error": str(push_res.get("error") or "permission_denied"),
                        },
                    )
                elif push_res.get("pushed"):
                    cns_remote_leases.write_sync_state(
                        root,
                        {
                            **cns_remote_leases.read_sync_state(root),
                            "remote_writable": True,
                            "writable_checked_at": now_ep,
                        },
                    )
            except Exception as exc:  # noqa: BLE001
                board_sync_res["read_only"] = True
                board_sync_res["pushed"] = False
                board_sync_res["error"] = cns_remote_leases._sanitize_error_urls(str(exc))
                warnings.append(f"Remote presence push fell back to read-only: {board_sync_res['error']}")

        try:
            sessions_list = cns_board.list_presence(root, include_inactive=False)
        except Exception:  # noqa: BLE001
            sessions_list = []
        try:
            meta = cns_board.read_messages_with_meta(root, limit=max(1, int(message_limit)))
            messages_list = list(meta.get("messages") or [])
        except Exception:  # noqa: BLE001
            messages_list = []
    else:
        # Zero worktree writes: fetch board into git object db only and decode in memory
        if has_remote:
            ro_board = _read_remote_board_memory_only(root, remote=eff_remote, timeout_seconds=eff_timeout)
            board_sync_res = {
                "fetched": ro_board["fetched"],
                "pushed": False,
                "read_only": True,
                "offline": ro_board["offline"],
                "error": ro_board["error"],
            }
            sessions_list = list((ro_board.get("sessions") or {}).values())
            raw_msgs = list(ro_board.get("messages") or [])
            messages_list = raw_msgs[-max(1, int(message_limit)) :]

    # Compute final sync status
    if not has_remote:
        sync_status = "local_only"
    elif board_sync_res.get("offline") and leases_result.get("offline"):
        sync_status = "offline"
    elif not local_dirs_gitignored:
        sync_status = "read_only_external_cache"
    elif board_sync_res.get("read_only") or ro_cached:
        sync_status = "read_only_fork"
    elif presence_published or (remote_writable_est and human_consent):
        sync_status = "live_read_write"
    else:
        sync_status = "read_only_preview"

    active_locks = list(leases_result.get("active") or [])
    ready_cards = _collect_ready_cards(root, epic_mod, limit=max(1, int(ready_limit)))

    ide_setup: dict[str, Any] = {"requested": False, "configured": False}
    if setup_ide or (eff_tty and not no_prompt and not yes):
        ide_setup = _setup_ide_interactive(root, yes=bool(setup_ide and yes), is_tty=eff_tty, input_fn=input_fn)

    next_commands = [
        f"cns claim <CARD_ID> --agent {eff_agent} --epic <EPIC_DIR>",
        f'cns board post --from {eff_agent} --message "Starting work on <CARD_ID>"',
        "cns board tail",
        "cns ui",
    ]
    if ready_cards:
        first = ready_cards[0]
        next_commands[0] = f"cns claim {first['card_id']} --agent {eff_agent} --epic {first['epic_path']}"

    res_payload: dict[str, Any] = {
        "ok": True,
        "status": "joined",
        "exit_code": 0,
        "repo_root": str(root),
        "agent": eff_agent,
        "runtime_mode": runtime_mode,
        "sync_status": sync_status,
        "sync_status_label": _format_sync_status_label(sync_status),
        "remote": eff_remote,
        "has_remote": has_remote,
        "join_decision": join_decision,
        "privacy_push_gate": priv_push_gate,
        "presence_published": presence_published,
        "local_dirs_gitignored": local_dirs_gitignored,
        "external_cache_dir": ext_cache_dir,
        "security": {
            "ok": repo_security_ok,
            "status": sec_report.get("status"),
            "warnings": list(sec_report.get("warnings") or []),
        },
        "version_check": ver_check,
        "active_teammates": sessions_list,
        "locked_files": active_locks,
        "ready_cards": ready_cards,
        "recent_messages": messages_list,
        "warnings": warnings,
        "board_sync": board_sync_res,
        "leases_summary": {
            "ok": bool(leases_result.get("ok")),
            "offline": bool(leases_result.get("offline")),
            "read_only": bool(leases_result.get("read_only")),
            "active_count": len(active_locks),
            "error": leases_result.get("error"),
        },
        "ide_setup": ide_setup,
        "next_commands": next_commands,
    }
    if lane_check_res is not None:
        res_payload["lane_check"] = lane_check_res
    if volunteer_quota_res is not None:
        res_payload["volunteer_quota"] = volunteer_quota_res
    return res_payload


def format_join_payoff(result: dict[str, Any]) -> str:
    """Format the human-readable ``cns join`` payoff with untrusted-content fencing."""
    if not result.get("ok"):
        return str(result.get("error") or result.get("status") or "cns join failed")
    if result.get("status") == "delegated_to_team_join":
        return str(result.get("message") or "Delegated to `cns team join`.")

    lines: list[str] = [
        f"SwarmCNS joined: {result.get('repo_root')}",
        f"  runtime: {result.get('runtime_mode')} | sync: {result.get('sync_status_label')} | agent: {result.get('agent')}",
        f"  security: {((result.get('security') or {}).get('status') or 'ok')} | presence published: {'yes' if result.get('presence_published') else 'no (read-only)'}",
    ]
    vol_q = result.get("volunteer_quota")
    if isinstance(vol_q, dict):
        eff_share = (vol_q.get("effective_limits") or {}).get("share_pct")
        lines.append(f"  volunteer quota: {vol_q.get('verdict')} (share={eff_share}%)")
    if isinstance(result.get("lane_check"), dict):
        lines.append(f"  lane-check: {result['lane_check'].get('status')}")
    for w in result.get("warnings") or []:
        lines.append(f"  WARN: {w}")

    teammates = result.get("active_teammates") or []
    lines.append("")
    lines.append(f"Active teammates ({len(teammates)}):")
    if not teammates:
        lines.append("  (none)")
    else:
        for row in teammates[:15]:
            lines.append("  - " + _fence_presence_row(row))

    locks = result.get("locked_files") or []
    lines.append("")
    lines.append(f"Locked files / remote leases ({len(locks)}):")
    if not locks:
        lines.append("  (none)")
    else:
        for lk in locks[:15]:
            fenced = str(lk.get("fenced_summary") or "").strip()
            if not fenced:
                owns = ",".join(lk.get("owns_paths") or [])
                raw = f"{lk.get('epic_id')}/{lk.get('card_id')} held by {lk.get('holder')} owns={owns}"
                fenced = _fence_tag("untrusted_remote_lease", raw, author=str(lk.get("holder") or ""))
            lines.append("  - " + fenced)

    ready = result.get("ready_cards") or []
    lines.append("")
    lines.append(f"Ready cards ({len(ready)}):")
    if not ready:
        lines.append("  (none found)")
    else:
        for rc in ready[:10]:
            lines.append(f"  - {rc.get('epic')}/{rc.get('card_id')}: {rc.get('title')}")

    msgs = result.get("recent_messages") or []
    lines.append("")
    lines.append(f"Recent swarm messages ({len(msgs)}):")
    if not msgs:
        lines.append("  (none)")
    else:
        for m in msgs:
            lines.append("  - " + _fence_message_row(m))

    lines.append("")
    lines.append("Next commands:")
    for cmd in result.get("next_commands") or []:
        lines.append(f"  {cmd}")

    ide = result.get("ide_setup") or {}
    if ide.get("hint"):
        lines.append("")
        lines.append(f"IDE setup: {ide['hint']}")

    return "\n".join(lines)


def _validate_hub_clone_url(
    raw_url: str,
    *,
    expected_slug: str | None = None,
    allow_local: bool = False,
    resolve_dns: bool = False,
) -> str:
    """Validate an untrusted remote clone URL before passing it to ``git clone``."""
    from urllib.parse import urlsplit

    import cns_webhooks  # noqa: PLC0415

    cleaned = str(raw_url or "").strip()
    if not cleaned:
        raise ValueError("Clone URL must not be empty")
    if cleaned.startswith("-") or any(ch.isspace() or ord(ch) < 0x20 for ch in cleaned):
        raise ValueError(f"Unsafe clone URL rejected: {cleaned!r}")
    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() != "https":
        raise ValueError(f"Hub clone URL must use https:// scheme (got {parsed.scheme!r})")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Hub clone URL must not embed credentials")
    if not parsed.hostname:
        raise ValueError("Hub clone URL is missing a hostname")
    if not allow_local:
        try:
            cns_webhooks.validate_webhook_url(cleaned, allow_private=False, resolve_dns=resolve_dns)
        except cns_webhooks.WebhookError as exc:
            raise ValueError(f"Unsafe Hub clone URL rejected: {exc}") from exc
        host = parsed.hostname.lower().rstrip(".")
        if host != "github.com":
            raise ValueError(f"Hub clone URL must target github.com (got {host!r})")
        if parsed.port not in (None, 443):
            raise ValueError(f"Hub clone URL must use default HTTPS port (got {parsed.port!r})")
        if parsed.query or parsed.fragment:
            raise ValueError("Hub clone URL must not include query string or fragment")
        path = parsed.path or ""
        if expected_slug:
            if "/" not in expected_slug:
                raise ValueError(f"Invalid expected_slug: {expected_slug!r}")
            exp_owner, exp_repo = expected_slug.split("/", 1)
            allowed_paths = {
                f"/{exp_owner.lower()}/{exp_repo.lower()}",
                f"/{exp_owner.lower()}/{exp_repo.lower()}.git",
            }
            if path.lower() not in allowed_paths:
                raise ValueError(
                    f"Hub clone URL path {path!r} does not match expected slug {expected_slug!r}"
                )
        else:
            if not re.fullmatch(r"/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:\.git)?", path) or ".." in path.split("/"):
                raise ValueError(f"Hub clone URL path is not a valid GitHub repo path: {path!r}")
    return cleaned


def _git_safe_clone(clone_url: str, dest_dir: Path, *, timeout: float = 120.0) -> subprocess.CompletedProcess[str]:
    """Clone an untrusted Hub repository with hooks and fsmonitor disabled."""
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["SSH_ASKPASS_REQUIRE"] = "never"
    return subprocess.run(
        [
            "git",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "core.fsmonitor=false",
            "clone",
            "--",
            clone_url,
            str(dest_dir),
        ],
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
        check=False,
    )


def _extract_hub_v13_guidance(
    manifest_obj: Mapping[str, Any] | None,
    *,
    local_manifest: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Extract strictly validated optional Hub v1.3 join guidance (silent when absent).

    Authoritative local ``cns/hub.yaml`` keys take precedence over remote metadata.
    Invalid or unsafe remote values are dropped fail-closed before constructing
    any suggested CLI preview command.
    """
    import cns_hub  # noqa: PLC0415

    guidance: dict[str, Any] = {}
    remote_m = manifest_obj if isinstance(manifest_obj, Mapping) else {}
    local_m = local_manifest if isinstance(local_manifest, Mapping) else {}

    topo_source = local_m if "topology_preset" in local_m else remote_m
    topo_preset = cns_hub.normalize_hub_topology_preset(topo_source)
    if topo_preset is not None:
        if topo_preset == "custom":
            topo_cmd = "cns topology plan --topology-file cns/topology.yaml --json"
        else:
            topo_cmd = f"cns topology plan --preset {topo_preset} --json"
        guidance["topology_preset"] = topo_preset
        guidance["topology_guidance"] = {
            "preset": topo_preset,
            "command": topo_cmd,
        }

    rubric_source = local_m if "micro_swarm_rubric" in local_m else remote_m
    if "micro_swarm_rubric" in rubric_source:
        raw_rubric = rubric_source.get("micro_swarm_rubric")
        norm_rubric = cns_hub.normalize_micro_swarm_rubric(raw_rubric) if isinstance(raw_rubric, Mapping) else None
        if norm_rubric is not None:
            # Verify rubric strings carry no secrets, PRIV-06 hits, host paths, or BiDi/ctrl chars.
            all_clean = True
            safe_criteria: list[str] = []
            for crit in norm_rubric.get("criteria") or []:
                sec_e, bidi_e, _fmt_e = cns_hub._scan_text_violations(  # noqa: SLF001
                    crit,
                    field="micro_swarm_rubric.criteria",
                    forbid_html=True,
                )
                if sec_e or bidi_e:
                    all_clean = False
                    break
                safe_criteria.append(_sanitize_fenced_text(crit, max_len=cns_hub.HUB_MICRO_SWARM_RUBRIC_CRITERION_MAX_CHARS))
            if all_clean:
                prim = norm_rubric["primitive"]
                max_usd = norm_rubric["max_usd_per_burst"]
                dry_run_cmd = (
                    f"cns micro-swarm run --primitive {prim} "
                    f"--items-file <items.json> --max-usd-per-burst {max_usd:g} --json"
                )
                guidance["micro_swarm_rubric"] = {
                    "primitive": prim,
                    "criteria": safe_criteria,
                    "criteria_count": len(safe_criteria),
                    "max_usd_per_burst": max_usd,
                    "advisory_only": True,
                    "cred_effect": "none",
                    "dry_run_command": dry_run_cmd,
                }

    suggested_cmds: list[str] = []
    if "topology_guidance" in guidance:
        suggested_cmds.append(guidance["topology_guidance"]["command"])
    if "micro_swarm_rubric" in guidance:
        suggested_cmds.append(guidance["micro_swarm_rubric"]["dry_run_command"])
    if suggested_cmds:
        guidance["suggested_commands"] = suggested_cmds
    return guidance


def _format_hub_v13_guidance_lines(guidance: Mapping[str, Any]) -> list[str]:
    """Render concise human-readable preview/scaffolding lines (empty list when absent)."""
    lines: list[str] = []
    topo_g = guidance.get("topology_guidance")
    if isinstance(topo_g, Mapping) and topo_g.get("preset"):
        lines.append(
            f"  topology preset: {topo_g['preset']} -> preview: {topo_g['command']}"
        )
    rubric = guidance.get("micro_swarm_rubric")
    if isinstance(rubric, Mapping) and rubric.get("primitive"):
        crit_list = rubric.get("criteria") or []
        crit_preview = ""
        if crit_list:
            fenced_items = ", ".join(
                _fence_tag("untrusted_hub_rubric_criterion", str(c))
                for c in crit_list[:6]
            )
            extra = f" (+{len(crit_list) - 6} more)" if len(crit_list) > 6 else ""
            crit_preview = f" criteria=[{fenced_items}{extra}]"
        lines.append(
            f"  micro-swarm rubric (advisory only, zero Cred effect): "
            f"primitive={rubric['primitive']} max_usd_per_burst={rubric.get('max_usd_per_burst', 0.25):g}"
            f"{crit_preview}"
        )
        lines.append(f"    dry-run preview: {rubric['dry_run_command']}")
    return lines


def _detect_mcp_agent_context(explicit: bool = False) -> bool:
    if explicit:
        return True
    env_flag = str(os.environ.get("CNS_MCP_AGENT") or "").strip().lower()
    return env_flag in ("1", "true", "yes")


def run_hub_join(
    slug: str,
    *,
    hub_url: str | None = None,
    allow_local_hub: bool = False,
    target_dir: Path | str | None = None,
    agent: str | None = None,
    ide: str | None = None,
    bracket: str | None = None,
    card: str | None = None,
    sandbox: bool = True,
    unsafe_host_checkout: bool = False,
    ack_host_risk: bool = False,
    share_pct: float | None = None,
    check_lane: bool = False,
    volunteer_limits_path: Path | str | None = None,
    lane_check_kwargs: Mapping[str, Any] | None = None,
    yes: bool = False,
    no_prompt: bool = False,
    timeout_seconds: float = 10.0,
    is_tty: bool | None = None,
    input_fn: Callable[[str], str] | None = None,
    is_mcp_agent: bool = False,
    client: Any = None,
    clone_fn: Callable[[str, Path], tuple[bool, str]] | None = None,
    sandbox_runner: Callable[[Path, list[str]], int] | None = None,
    epic_mod: Any | None = None,
) -> dict[str, Any]:
    """Sandbox-first, consent-gated join flow for SwarmCNS Hub swarms (Lean 4 #93).

    Non-hub ``run_cns_join`` remains 100% zero-network; Hub imports happen lazily here.
    """
    import shutil

    import cns_hub  # noqa: PLC0415
    import cns_hub_client  # noqa: PLC0415
    import cns_sandbox  # noqa: PLC0415

    eff_tty = sys.stdin.isatty() if is_tty is None else bool(is_tty)
    eff_human_interactive = bool(eff_tty and not no_prompt)
    eff_mcp_agent = _detect_mcp_agent_context(is_mcp_agent)
    sandbox_active = not bool(unsafe_host_checkout) and bool(sandbox)
    if unsafe_host_checkout:
        sandbox_active = False

    # 1. Validate slug upfront (fail closed before network or filesystem ops).
    try:
        clean_slug = cns_hub_client.validate_hub_slug(slug)
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "status": "invalid_slug",
            "exit_code": 2,
            "error": str(exc),
        }

    owner_name, repo_name = clean_slug.split("/", 1)
    raw_dest = Path(target_dir).expanduser() if target_dir is not None else (Path.cwd() / repo_name)
    dest_dir = raw_dest.resolve()

    # 1b. Pre-flight volunteer quota (--share) & isolation check (--check-lane) before network/clone.
    hub_vol_fail, hub_lane_check_res, hub_vol_quota_res = _evaluate_join_volunteer_guards(
        dest_dir if dest_dir.exists() else Path.cwd().resolve(),
        share_pct=share_pct,
        check_lane=bool(check_lane),
        volunteer_limits_path=volunteer_limits_path,
        lane_check_kwargs=lane_check_kwargs,
    )
    if hub_vol_fail is not None:
        return {**hub_vol_fail, "slug": clean_slug}

    # 2. Fetch remote metadata via SSRF-pinned client and fence all untrusted strings.
    try:
        hub_cli = (
            client
            if client is not None
            else cns_hub_client.HubClient(
                hub_url=hub_url,
                allow_local_hub=allow_local_hub,
                timeout_seconds=timeout_seconds,
            )
        )
        info = hub_cli.get_swarm(clean_slug)
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "status": "hub_fetch_failed",
            "exit_code": 1,
            "slug": clean_slug,
            "error": f"Failed to fetch Hub swarm {clean_slug}: {exc}",
        }

    manifest_obj = info.get("manifest") if isinstance(info.get("manifest"), dict) else info
    fenced_manifest = str(
        info.get("fenced_manifest")
        or cns_hub_client.fence_hub_manifest({**dict(manifest_obj), "slug": clean_slug})
    )
    pre_v13_guidance = _extract_hub_v13_guidance(manifest_obj)
    pre_v13_lines = _format_hub_v13_guidance_lines(pre_v13_guidance)
    pre_v13_block = ("\n" + "\n".join(pre_v13_lines)) if pre_v13_lines else ""
    if isinstance(manifest_obj, dict) and "hub_opt_in" in manifest_obj:
        hub_opt_in_active = bool(manifest_obj["hub_opt_in"])
    elif "hub_opt_in" in info:
        hub_opt_in_active = bool(info["hub_opt_in"])
    else:
        hub_opt_in_active = True

    if not hub_opt_in_active:
        decision = cns_hub.evaluate_hub_join_sandbox_gate(
            verify_repo_ok=False,
            sandbox_active=sandbox_active,
            human_interactive=eff_human_interactive,
            ack_host_risk=bool(ack_host_risk),
            is_mcp_agent=eff_mcp_agent,
            hub_opt_in_active=False,
        )
        return {
            "ok": False,
            "status": "hub_opted_out",
            "decision": decision,
            "exit_code": 2,
            "slug": clean_slug,
            "fenced_manifest": fenced_manifest,
            "error": f"Swarm {clean_slug} has hub_opt_in=false; refusing join.",
        }

    # 3. Pre-check gate #93 for --unsafe-host-checkout BEFORE cloning or touching disk.
    if not sandbox_active:
        pre_decision = cns_hub.evaluate_hub_join_sandbox_gate(
            verify_repo_ok=True,
            sandbox_active=False,
            human_interactive=eff_human_interactive,
            ack_host_risk=bool(ack_host_risk),
            is_mcp_agent=eff_mcp_agent,
            hub_opt_in_active=True,
        )
        if pre_decision != "allow_unsafe_host_checkout":
            return {
                "ok": False,
                "status": pre_decision,
                "decision": pre_decision,
                "exit_code": 2,
                "slug": clean_slug,
                "fenced_manifest": fenced_manifest,
                "sandbox_active": False,
                "error": (
                    f"Blocked --unsafe-host-checkout ({pre_decision}). "
                    "External Hub swarms default to --sandbox OCI isolation; "
                    "host checkout requires an interactive human terminal and --ack-host-risk."
                ),
            }

    # 4. Require explicit consent (interactive confirmation or --yes for sandboxed join).
    if not sandbox_active:
        # Always require explicit interactive confirmation for unsafe host checkout (even if --yes passed).
        confirmed = _prompt_yes_no(
            f"WARNING: Joining untrusted Hub swarm {clean_slug} directly on your HOST without OCI sandboxing.\n"
            f"{fenced_manifest}{pre_v13_block}\n"
            f"Destination: {dest_dir}\n"
            "Type 'yes' to accept host checkout risk and continue [y/N]: ",
            input_fn=input_fn,
        )
        if not confirmed:
            cancel_res: dict[str, Any] = {
                "ok": False,
                "status": "cancelled",
                "exit_code": 1,
                "slug": clean_slug,
                "fenced_manifest": fenced_manifest,
                "sandbox_active": False,
                "error": "Unsafe host checkout cancelled by user.",
            }
            cancel_res.update(pre_v13_guidance)
            return cancel_res
    elif not yes:
        if eff_human_interactive:
            confirmed = _prompt_yes_no(
                f"Join Hub swarm {clean_slug} in --sandbox mode?\n"
                f"{fenced_manifest}{pre_v13_block}\n"
                f"Destination: {dest_dir}\n"
                "Continue? [y/N]: ",
                input_fn=input_fn,
            )
            if not confirmed:
                cancel_sb: dict[str, Any] = {
                    "ok": False,
                    "status": "cancelled",
                    "exit_code": 1,
                    "slug": clean_slug,
                    "fenced_manifest": fenced_manifest,
                    "sandbox_active": True,
                    "error": "Hub join cancelled by user.",
                }
                cancel_sb.update(pre_v13_guidance)
                return cancel_sb
        else:
            consent_res: dict[str, Any] = {
                "ok": False,
                "status": "consent_required",
                "exit_code": 1,
                "slug": clean_slug,
                "fenced_manifest": fenced_manifest,
                "sandbox_active": True,
                "error": "Non-interactive `cns hub join` requires --yes after reviewing the fenced manifest.",
            }
            consent_res.update(pre_v13_guidance)
            return consent_res

    # 5. Safe clone if destination is not already a git repository.
    raw_clone_url = str(info.get("clone_url") or info.get("repo_url") or f"https://github.com/{owner_name}/{repo_name}.git")
    cloned = False
    if not (dest_dir / ".git").exists():
        if clone_fn is not None:
            ok_clone, clone_err = clone_fn(raw_clone_url, dest_dir)
            if not ok_clone:
                return {
                    "ok": False,
                    "status": "clone_failed",
                    "exit_code": 1,
                    "slug": clean_slug,
                    "fenced_manifest": fenced_manifest,
                    "error": f"Failed to clone {clean_slug}: {clone_err}",
                }
            cloned = True
        else:
            try:
                safe_clone_url = _validate_hub_clone_url(
                    raw_clone_url,
                    expected_slug=clean_slug,
                    resolve_dns=True,
                )
            except ValueError as exc:
                return {
                    "ok": False,
                    "status": "invalid_clone_url",
                    "exit_code": 2,
                    "slug": clean_slug,
                    "fenced_manifest": fenced_manifest,
                    "error": str(exc),
                }
            if dest_dir.exists() and any(dest_dir.iterdir()):
                return {
                    "ok": False,
                    "status": "dest_not_empty",
                    "exit_code": 1,
                    "slug": clean_slug,
                    "fenced_manifest": fenced_manifest,
                    "error": f"Destination directory exists and is not empty: {dest_dir}",
                }
            try:
                c_proc = _git_safe_clone(safe_clone_url, dest_dir)
            except (OSError, subprocess.TimeoutExpired) as exc:
                return {
                    "ok": False,
                    "status": "clone_failed",
                    "exit_code": 1,
                    "slug": clean_slug,
                    "fenced_manifest": fenced_manifest,
                    "error": f"git clone failed: {exc}",
                }
            if c_proc.returncode != 0:
                return {
                    "ok": False,
                    "status": "clone_failed",
                    "exit_code": 1,
                    "slug": clean_slug,
                    "fenced_manifest": fenced_manifest,
                    "error": f"git clone failed: {(c_proc.stderr or c_proc.stdout).strip()}",
                }
            cloned = True

    # 5b. Re-verify workspace symlinks & sibling repos after a fresh clone when --check-lane is active.
    if cloned and check_lane:
        post_fail, post_lc, post_q = _evaluate_join_volunteer_guards(
            dest_dir,
            share_pct=share_pct,
            check_lane=True,
            volunteer_limits_path=volunteer_limits_path,
            lane_check_kwargs=lane_check_kwargs,
        )
        if post_fail is not None:
            return {**post_fail, "slug": clean_slug, "cloned": True}
        hub_lane_check_res = post_lc
        hub_vol_quota_res = post_q

    # 6. Pure-Python security verification & local hub_opt_in re-check BEFORE sandbox launch.
    hub_yaml_path = dest_dir / cns_hub.HUB_MANIFEST_REL_PATH
    if hub_yaml_path.is_symlink():
        return {
            "ok": False,
            "status": "security_blocked",
            "decision": "deny_unverified_repo",
            "exit_code": 2,
            "slug": clean_slug,
            "repo_root": str(dest_dir),
            "fenced_manifest": fenced_manifest,
            "sandbox_active": sandbox_active,
            "error": "Repository cns/hub.yaml must not be a symlink; refusing Hub join.",
        }
    parsed_hub_yaml: dict[str, Any] | None = None
    if hub_yaml_path.is_file():
        try:
            import cns_storage  # noqa: PLC0415

            _reg = cns_storage.StoreRegistry.for_repo(dest_dir)
            _ref = _reg.to_ref(hub_yaml_path.resolve(), repo_root=dest_dir, for_write=False)
            _readable = cns_storage.unwrap_readable(
                _reg.get_provider(_ref.mount).read(_ref, viewer=cns_storage.ViewerContext.local_cli())
            )
            raw_hub_yaml = (
                _readable.content.decode("utf-8", errors="replace")
                if isinstance(_readable.content, bytes)
                else str(_readable.content)
            )
            parsed_hub_yaml, _hub_parse_errs, _hub_bidi_errs = cns_hub.parse_hub_manifest_text(raw_hub_yaml)
        except Exception:
            parsed_hub_yaml = None
        if isinstance(parsed_hub_yaml, dict) and parsed_hub_yaml.get("hub_opt_in") is False:
            hub_opt_in_active = False

    v13_guidance = _extract_hub_v13_guidance(manifest_obj, local_manifest=parsed_hub_yaml)

    sec_report = cns_trust.verify_repo_security(dest_dir)
    verify_repo_ok = bool(sec_report.get("ok"))
    gate_decision = cns_hub.evaluate_hub_join_sandbox_gate(
        verify_repo_ok=verify_repo_ok,
        sandbox_active=sandbox_active,
        human_interactive=eff_human_interactive,
        ack_host_risk=bool(ack_host_risk),
        is_mcp_agent=eff_mcp_agent,
        hub_opt_in_active=hub_opt_in_active,
    )
    if not gate_decision.startswith("allow_"):
        return {
            "ok": False,
            "status": "security_blocked" if (hub_opt_in_active and not verify_repo_ok) else gate_decision,
            "decision": gate_decision,
            "exit_code": 2,
            "slug": clean_slug,
            "repo_root": str(dest_dir),
            "fenced_manifest": fenced_manifest,
            "sandbox_active": sandbox_active,
            "security": sec_report,
            "error": (
                f"Swarm {clean_slug} has hub_opt_in=false in cns/hub.yaml; refusing Hub join."
                if not hub_opt_in_active
                else (
                    "Repository security verification failed; refusing Hub join."
                    if not verify_repo_ok
                    else f"Hub join blocked by sandbox gate ({gate_decision})."
                )
            ),
        }

    # 7. Hand off to --sandbox OCI isolation (default) or explicit human-approved host join.
    docker_args: list[str] = []
    docker_available = bool(shutil.which("docker"))
    sandbox_exit_code: int | None = None
    if sandbox_active:
        docker_args = cns_sandbox.build_docker_run_args(
            dest_dir,
            command=["cns", "join", "--read-only", "--no-prompt"],
            interactive=False,
            network="none",
        )
        if sandbox_runner is not None:
            sandbox_exit_code = int(sandbox_runner(dest_dir, docker_args))
            if sandbox_exit_code != 0:
                return {
                    "ok": False,
                    "status": "sandbox_failed",
                    "decision": gate_decision,
                    "exit_code": sandbox_exit_code or 1,
                    "slug": clean_slug,
                    "hub_url": getattr(hub_cli, "base_url", None),
                    "repo_root": str(dest_dir),
                    "cloned": cloned,
                    "sandbox_active": True,
                    "docker_available": docker_available,
                    "docker_args": docker_args,
                    "sandbox_exit_code": sandbox_exit_code,
                    "fenced_manifest": fenced_manifest,
                    "security": {
                        "ok": verify_repo_ok,
                        "status": sec_report.get("status"),
                        "warnings": list(sec_report.get("warnings") or []),
                    },
                    "error": f"Sandbox runner exited with status {sandbox_exit_code}.",
                }
            join_res = run_cns_join(
                dest_dir,
                agent=agent,
                yes=False,
                read_only=True,
                no_prompt=True,
                is_tty=False,
                epic_mod=epic_mod,
            )
        elif not docker_available:
            return {
                "ok": False,
                "status": "sandbox_unavailable",
                "decision": gate_decision,
                "exit_code": 2,
                "slug": clean_slug,
                "hub_url": getattr(hub_cli, "base_url", None),
                "repo_root": str(dest_dir),
                "cloned": cloned,
                "sandbox_active": True,
                "docker_available": False,
                "docker_args": docker_args,
                "sandbox_exit_code": None,
                "fenced_manifest": fenced_manifest,
                "security": {
                    "ok": verify_repo_ok,
                    "status": sec_report.get("status"),
                    "warnings": list(sec_report.get("warnings") or []),
                },
                "error": (
                    "Docker is not available for --sandbox OCI isolation. "
                    "Install/start Docker (or Colima) and retry, or pass --unsafe-host-checkout --ack-host-risk "
                    "from an interactive human terminal."
                ),
            }
        else:
            try:
                sb_proc = subprocess.run(
                    docker_args,
                    capture_output=True,
                    text=True,
                    timeout=120.0,
                    check=False,
                )
                sandbox_exit_code = int(sb_proc.returncode)
            except (OSError, subprocess.TimeoutExpired) as exc:
                return {
                    "ok": False,
                    "status": "sandbox_failed",
                    "decision": gate_decision,
                    "exit_code": 1,
                    "slug": clean_slug,
                    "hub_url": getattr(hub_cli, "base_url", None),
                    "repo_root": str(dest_dir),
                    "cloned": cloned,
                    "sandbox_active": True,
                    "docker_available": True,
                    "docker_args": docker_args,
                    "sandbox_exit_code": None,
                    "fenced_manifest": fenced_manifest,
                    "security": {
                        "ok": verify_repo_ok,
                        "status": sec_report.get("status"),
                        "warnings": list(sec_report.get("warnings") or []),
                    },
                    "error": f"Failed to execute Docker sandbox: {exc}",
                }
            if sandbox_exit_code != 0:
                return {
                    "ok": False,
                    "status": "sandbox_failed",
                    "decision": gate_decision,
                    "exit_code": sandbox_exit_code or 1,
                    "slug": clean_slug,
                    "hub_url": getattr(hub_cli, "base_url", None),
                    "repo_root": str(dest_dir),
                    "cloned": cloned,
                    "sandbox_active": True,
                    "docker_available": True,
                    "docker_args": docker_args,
                    "sandbox_exit_code": sandbox_exit_code,
                    "fenced_manifest": fenced_manifest,
                    "security": {
                        "ok": verify_repo_ok,
                        "status": sec_report.get("status"),
                        "warnings": list(sec_report.get("warnings") or []),
                    },
                    "error": f"Docker sandbox exited with status {sandbox_exit_code}: {(sb_proc.stderr or sb_proc.stdout).strip()}",
                }
            join_res = {
                "ok": True,
                "status": "sandbox_completed",
                "exit_code": 0,
                "stdout": sb_proc.stdout,
                "stderr": sb_proc.stderr,
            }
    else:
        join_res = run_cns_join(
            dest_dir,
            agent=agent,
            yes=bool(yes),
            read_only=not bool(yes),
            no_prompt=bool(no_prompt),
            is_tty=eff_tty,
            input_fn=input_fn,
            epic_mod=epic_mod,
        )

    hub_res_payload: dict[str, Any] = {
        "ok": bool(join_res.get("ok")),
        "status": "joined_hub" if join_res.get("ok") else str(join_res.get("status") or "join_failed"),
        "decision": gate_decision,
        "exit_code": 0 if join_res.get("ok") else int(join_res.get("exit_code", 1)),
        "slug": clean_slug,
        "hub_url": getattr(hub_cli, "base_url", None),
        "repo_root": str(dest_dir),
        "cloned": cloned,
        "sandbox_active": sandbox_active,
        "docker_available": docker_available,
        "docker_args": docker_args,
        "sandbox_exit_code": sandbox_exit_code,
        "ide": ide,
        "bracket": bracket,
        "card": card,
        "fenced_manifest": fenced_manifest,
        "security": {
            "ok": verify_repo_ok,
            "status": sec_report.get("status"),
            "warnings": list(sec_report.get("warnings") or []),
        },
        "join": join_res,
    }
    if hub_lane_check_res is not None:
        hub_res_payload["lane_check"] = hub_lane_check_res
    if hub_vol_quota_res is not None:
        hub_res_payload["volunteer_quota"] = hub_vol_quota_res
    if v13_guidance:
        hub_res_payload.update(v13_guidance)
    return hub_res_payload


def format_hub_join_payoff(result: Mapping[str, Any]) -> str:
    """Format human-readable output for ``cns hub join`` / ``cns join --hub``."""
    v13_lines = _format_hub_v13_guidance_lines(result)
    if not result.get("ok"):
        lines = [str(result.get("error") or result.get("status") or "cns hub join failed")]
        if result.get("fenced_manifest"):
            lines.append("  " + str(result["fenced_manifest"]))
        lines.extend(v13_lines)
        return "\n".join(lines)
    mode_lbl = "sandbox (OCI --network=none)" if result.get("sandbox_active") else "unsafe-host-checkout (human-acked)"
    lines = [
        f"Hub swarm joined: {result.get('slug')} -> {result.get('repo_root')}",
        f"  mode: {mode_lbl} | gate: {result.get('decision')} | cloned: {'yes' if result.get('cloned') else 'existing'}",
    ]
    vol_q = result.get("volunteer_quota")
    if isinstance(vol_q, dict):
        eff_share = (vol_q.get("effective_limits") or {}).get("share_pct")
        lines.append(f"  volunteer quota: {vol_q.get('verdict')} (share={eff_share}%)")
    if isinstance(result.get("lane_check"), dict):
        lines.append(f"  lane-check: {result['lane_check'].get('status')}")
    if result.get("fenced_manifest"):
        lines.append("  " + str(result["fenced_manifest"]))
    lines.extend(v13_lines)
    if result.get("bracket"):
        lines.append(f"  bracket: {result['bracket']}")
    if result.get("card"):
        lines.append(f"  card: {result['card']}")
    if result.get("ide"):
        lines.append(f"  ide: {result['ide']}")
    join_inner = result.get("join")
    if isinstance(join_inner, dict) and join_inner.get("status") != "sandbox_completed":
        lines.append("")
        lines.append(format_join_payoff(join_inner))
    elif isinstance(join_inner, dict) and join_inner.get("stdout"):
        lines.append("")
        lines.append(str(join_inner["stdout"]).rstrip())
    return "\n".join(lines)


__all__ = [
    "format_hub_join_payoff",
    "format_join_payoff",
    "is_invite_token",
    "run_cns_join",
    "run_hub_join",
]
