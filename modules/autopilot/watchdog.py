"""Deterministic <= 5s process-group watchdog for opt-in ``modules/autopilot/``.

Pure Python 3.9+ stdlib. Monitors spawned runner ``pid``/``pgid`` against
wall-clock timeouts and ``poll_halt_fn()`` (kill-switch, ``board_paused``,
or Red budget), enforcing ``SIGTERM -> grace_seconds -> SIGKILL`` over the
entire process group via ``os.killpg(pgid, ...)`` and reaping cleanly.
"""

from __future__ import annotations

import collections
import os
import re
import signal
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

for _cand in (_HERE.parent.parent, _HERE.parent.parent / "framework"):
    if (_cand / "cns_autopilot_kernel.py").is_file():
        if str(_cand) not in sys.path:
            sys.path.insert(0, str(_cand))
        break

import cns_autopilot_kernel  # noqa: E402

try:
    from . import runners  # noqa: E402
except ImportError:
    import runners  # type: ignore[no-redef]


DEFAULT_GRACE_SECONDS = 5.0
MIN_GRACE_SECONDS = 0.05
DEFAULT_POLL_INTERVAL = 0.025
DEFAULT_MAX_TAIL_BYTES = 8192
DEFAULT_HEARTBEAT_SECONDS = 60.0
DEFAULT_POST_KILL_QUIET_SECONDS = 0.20
DEFAULT_IDLE_TIMEOUT_SECONDS = 120.0
DEFAULT_REPEAT_OUTPUT_THRESHOLD = 25
DEFAULT_REPEAT_OUTPUT_WINDOW_SECONDS = 60.0
_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_SPINNER_GLYPHS = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏|/\\-*"
_QUIET_SKIP_DIRS = frozenset({".git", ".cns-local", ".cns-board", ".cns-chat", ".cns-site", ".eos-local", ".eos-board", ".eos-chat", ".eos-site", "__pycache__"})


def _normalize_stall_line(raw_line: str) -> str:
    """Normalize a single stdout/stderr line for repetitive-output loop detection."""
    cleaned = _ANSI_ESCAPE_RE.sub("", str(raw_line or "")).strip()
    cleaned = cleaned.strip(_SPINNER_GLYPHS).strip()
    if not cleaned:
        return ""
    norm_fn = getattr(cns_autopilot_kernel, "_normalize_retry_loop_text", None)
    if callable(norm_fn):
        return str(norm_fn(cleaned)).strip()
    return " ".join(cleaned.lower().split())


def _drain_stream(
    stream: Any,
    chunks: list[bytes],
    max_keep_bytes: int,
    *,
    stall_lock: threading.Lock | None = None,
    stall_state: dict[str, Any] | None = None,
    stream_name: str = "stdout",
    repeat_threshold: int = 0,
    repeat_window_seconds: float = DEFAULT_REPEAT_OUTPUT_WINDOW_SECONDS,
) -> None:
    if stream is None:
        return
    total = 0
    read_fn = getattr(stream, "read1", None)
    if not callable(read_fn):
        read_fn = stream.read
    try:
        while True:
            chunk = read_fn(4096)
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            while total > max_keep_bytes and len(chunks) > 1:
                dropped = chunks.pop(0)
                total -= len(dropped)
            if stall_lock is not None and stall_state is not None:
                now = time.monotonic()
                text_chunk = chunk.decode("utf-8", errors="replace") if repeat_threshold > 0 else ""
                with stall_lock:
                    stall_state["last_activity_ts"] = now
                    if repeat_threshold > 0 and text_chunk:
                        line_bufs = stall_state["line_buf"]
                        combined = str(line_bufs.get(stream_name) or "") + text_chunk
                        parts = re.split(r"[\r\n]+", combined)
                        if combined.endswith(("\n", "\r")):
                            line_bufs[stream_name] = ""
                            complete_lines = parts
                        else:
                            line_bufs[stream_name] = parts[-1] if parts else ""
                            complete_lines = parts[:-1]
                        events = stall_state["repeat_events"]
                        counts = stall_state["repeat_counts"]
                        for raw_line in complete_lines:
                            norm = _normalize_stall_line(raw_line)
                            if not norm:
                                continue
                            while events and (now - events[0][0]) > repeat_window_seconds:
                                _old_ts, old_norm = events.popleft()
                                new_cnt = counts.get(old_norm, 0) - 1
                                if new_cnt <= 0:
                                    counts.pop(old_norm, None)
                                else:
                                    counts[old_norm] = new_cnt
                            events.append((now, norm))
                            cur_cnt = counts.get(norm, 0) + 1
                            counts[norm] = cur_cnt
                            if cur_cnt >= repeat_threshold:
                                stall_state["repetitive_loop_detected"] = True
                                stall_state["repetitive_line_sample"] = norm[:160]
    except (OSError, ValueError):
        pass
    finally:
        try:
            stream.close()
        except OSError:
            pass


def _decode_tail(chunks: list[bytes], max_tail_bytes: int) -> str:
    if not chunks:
        return ""
    raw = b"".join(chunks)
    if len(raw) > max_tail_bytes:
        raw = raw[-max_tail_bytes:]
    text = raw.decode("utf-8", errors="replace")
    return cns_autopilot_kernel.scrub_secrets(text)


def _normalize_halt_signal(raw: Any) -> str:
    if raw is None or raw is False:
        return ""
    if raw is True:
        return "halt_requested"
    if isinstance(raw, tuple) and len(raw) >= 1:
        if not raw[0]:
            return ""
        reason = str(raw[1] if len(raw) > 1 else "").strip()
        return reason or "halt_requested"
    text = str(raw).strip()
    return text


def _signal_process_group(pgid: int, sig: int, proc: subprocess.Popen[bytes]) -> None:
    self_pgid = os.getpgrp() if hasattr(os, "getpgrp") else -1
    if hasattr(os, "killpg") and pgid > 1 and pgid != self_pgid:
        try:
            os.killpg(pgid, sig)
            return
        except ProcessLookupError:
            return
        except PermissionError:
            pass
        except OSError:
            pass
    try:
        if sig == signal.SIGKILL:
            proc.kill()
        else:
            proc.terminate()
    except ProcessLookupError:
        pass
    except OSError:
        pass


def _collect_scoped_candidate_pids(
    *,
    self_pid: int,
    root_pid: int | None = None,
    pgid: int | None = None,
    include_orphans: bool = False,
) -> list[int]:
    """Collect descendant and process-group PIDs without dumping host-wide process environments."""
    self_pgid = os.getpgrp() if hasattr(os, "getpgrp") else -1
    uid_args = ["-u", str(os.getuid())] if hasattr(os, "getuid") else ["-ax"]
    try:
        ps_tree = subprocess.run(
            ["ps", *uid_args, "-o", "pid=,ppid=,pgid="],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        ps_tree = None

    children_by_ppid: dict[int, list[int]] = {}
    pgid_members: set[int] = set()
    orphan_pids: list[int] = []
    if ps_tree is not None and ps_tree.returncode == 0 and ps_tree.stdout:
        for raw in ps_tree.stdout.splitlines():
            parts = raw.strip().split()
            if len(parts) < 3 or not (parts[0].isdigit() and parts[1].isdigit() and parts[2].isdigit()):
                continue
            p_val, pp_val, pg_val = int(parts[0]), int(parts[1]), int(parts[2])
            if p_val <= 1 or p_val == self_pid:
                continue
            children_by_ppid.setdefault(pp_val, []).append(p_val)
            if pgid is not None and pgid > 1 and pgid != self_pgid and pg_val == pgid:
                pgid_members.add(p_val)
            if include_orphans and pp_val == 1:
                orphan_pids.append(p_val)

    seeds: list[int] = [self_pid]
    if root_pid is not None and root_pid > 1 and root_pid != self_pid:
        seeds.append(int(root_pid))
    visited: set[int] = set()
    queue = collections.deque(seeds)
    while queue:
        cur = queue.popleft()
        for ch in children_by_ppid.get(cur, ()):
            if ch not in visited and ch > 1 and ch != self_pid:
                visited.add(ch)
                queue.append(ch)
    visited.update(pgid_members)
    if include_orphans and not visited and orphan_pids:
        visited.update(orphan_pids[:64])
    return sorted(visited)


def sweep_descendants_by_run_token(
    run_token: str,
    *,
    sig: int = signal.SIGKILL,
    root_pid: int | None = None,
    pgid: int | None = None,
) -> list[int]:
    """Best-effort sweep of surviving descendant processes tagged with ``CNS_RUN_TOKEN=<token>``."""
    token = str(run_token or "").strip()
    if not token:
        return []
    self_pid = os.getpid()
    killed: list[int] = []
    marker = f"CNS_RUN_TOKEN={token}"

    proc_root = Path("/proc")
    if proc_root.is_dir():
        marker_b = marker.encode("utf-8")
        scoped_pids = _collect_scoped_candidate_pids(
            self_pid=self_pid,
            root_pid=root_pid,
            pgid=pgid,
            include_orphans=(root_pid is None and pgid is None),
        )
        iter_pids: Sequence[int]
        if scoped_pids:
            iter_pids = scoped_pids
        elif root_pid is None and pgid is None:
            try:
                iter_pids = [int(e.name) for e in proc_root.iterdir() if e.name.isdigit()]
            except OSError:
                iter_pids = ()
        else:
            iter_pids = ()
        for pid in iter_pids:
            if pid <= 1 or pid == self_pid:
                continue
            try:
                env_bytes = (proc_root / str(pid) / "environ").read_bytes()
            except OSError:
                continue
            if marker_b in env_bytes.split(b"\x00"):
                try:
                    os.kill(pid, sig)
                    killed.append(pid)
                except OSError:
                    pass
        return killed

    # Non-/proc POSIX (e.g. macOS): inspect ONLY scoped descendant/pgid PIDs via `ps -E -p` (never host-wide `-ax`).
    candidate_pids = _collect_scoped_candidate_pids(
        self_pid=self_pid,
        root_pid=root_pid,
        pgid=pgid,
        include_orphans=(root_pid is None and pgid is None),
    )
    if not candidate_pids:
        return killed
    for start_idx in range(0, len(candidate_pids), 64):
        batch_pids = candidate_pids[start_idx : start_idx + 64]
        pid_csv = ",".join(str(p) for p in batch_pids)
        try:
            ps_proc = subprocess.run(
                ["ps", "-E", "-p", pid_csv, "-o", "pid=,command="],
                capture_output=True,
                text=True,
                timeout=2.0,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if ps_proc.returncode != 0 or not ps_proc.stdout:
            continue
        for line in ps_proc.stdout.splitlines():
            if marker not in line:
                continue
            tok = line.strip().split(None, 1)[0] if line.strip() else ""
            if not tok.isdigit():
                continue
            pid = int(tok)
            if pid <= 1 or pid == self_pid:
                continue
            try:
                os.kill(pid, sig)
                killed.append(pid)
            except OSError:
                pass
    return killed


def _sample_worktree_mtime(work_dir: Path, *, max_entries: int = 2000) -> tuple[int, int]:
    """Return ``(max_mtime_ns, visited_count)`` over ``work_dir`` without following symlinks."""
    max_ns = 0
    count = 0
    stack: list[Path] = [work_dir]
    while stack and count < max_entries:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    if count >= max_entries:
                        break
                    if entry.name in _QUIET_SKIP_DIRS:
                        continue
                    try:
                        if entry.is_symlink():
                            continue
                        st = entry.stat(follow_symlinks=False)
                        count += 1
                        if st.st_mtime_ns > max_ns:
                            max_ns = st.st_mtime_ns
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                    except OSError:
                        continue
        except OSError:
            continue
    return max_ns, count


def run_post_kill_quiet_check(
    work_dir: Path | str,
    *,
    quiet_seconds: float = DEFAULT_POST_KILL_QUIET_SECONDS,
    pgid: int = -1,
    proc: subprocess.Popen[bytes] | None = None,
    run_token: str = "",
) -> dict[str, Any]:
    """Verify worktree mtime remains quiet for ``200ms`` post-kill; resweep if writers lingered."""
    wpath = Path(work_dir).expanduser().resolve()
    eff_quiet = max(0.05, float(quiet_seconds))
    t0 = time.monotonic()
    before = _sample_worktree_mtime(wpath)
    time.sleep(eff_quiet)
    after = _sample_worktree_mtime(wpath)
    reswept = False
    if after != before:
        reswept = True
        if proc is not None:
            _signal_process_group(pgid, signal.SIGKILL, proc)
        sweep_descendants_by_run_token(
            run_token,
            sig=signal.SIGKILL,
            root_pid=int(proc.pid) if proc is not None else None,
            pgid=pgid if pgid > 1 else None,
        )
        time.sleep(eff_quiet)
        after2 = _sample_worktree_mtime(wpath)
        quiet_ok = after2 == after
    else:
        quiet_ok = True
    return {
        "quiet_ok": quiet_ok,
        "reswept": reswept,
        "quiet_ms": max(0, int(round((time.monotonic() - t0) * 1000.0))),
    }


def check_spawn_stall_breaker(
    total_spawns: int,
    distinct_waves: int,
    verified_wins: int,
    *,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate the ``spawn_stall_breaker`` fuse via ``cns_adaptive`` (``>32`` spawns / ``0`` wins)."""
    try:
        import cns_adaptive as _cns_adaptive
        return _cns_adaptive.check_spawn_stall_breaker(
            total_spawns,
            distinct_waves,
            verified_wins,
            config=config,
        )
    except ImportError:
        spawns = max(0, int(total_spawns))
        waves = max(0, int(distinct_waves))
        wins = max(0, int(verified_wins))
        tripped = spawns > 32 and waves >= 2 and wins == 0
        return {
            "tripped": tripped,
            "gate_decision": "freeze_spawn_stall_breaker" if tripped else "allow_spawn",
            "reason": (
                f"spawn_stall_breaker tripped: {spawns} spawns (>32) across {waves} waves with 0 verified wins"
                if tripped
                else ""
            ),
            "total_spawns": spawns,
            "max_spawns": 32,
            "distinct_waves": waves,
            "min_waves": 2,
            "verified_wins": wins,
        }


def run_with_watchdog(
    argv: Sequence[str],
    *,
    cwd: Path | str,
    env: Mapping[str, str] | None = None,
    timeout_seconds: float = 300.0,
    grace_seconds: float = DEFAULT_GRACE_SECONDS,
    poll_halt_fn: Callable[[], Any] | None = None,
    poll_interval: float = DEFAULT_POLL_INTERVAL,
    stdin_text: str | None = None,
    max_tail_bytes: int = DEFAULT_MAX_TAIL_BYTES,
    repo_root: Path | str | None = None,
    on_spawn: Callable[[int, int], Any] | None = None,
    prompt_arg_indices: Sequence[int] = (),
    heartbeat_fn: Callable[[], Any] | None = None,
    heartbeat_interval: float = DEFAULT_HEARTBEAT_SECONDS,
    status_report_fn: Callable[[], Any] | None = None,
    quiet_seconds: float = DEFAULT_POST_KILL_QUIET_SECONDS,
    run_token: str | None = None,
    idle_timeout_seconds: float = DEFAULT_IDLE_TIMEOUT_SECONDS,
    repeat_output_threshold: int = DEFAULT_REPEAT_OUTPUT_THRESHOLD,
    repeat_output_window_seconds: float = DEFAULT_REPEAT_OUTPUT_WINDOW_SECONDS,
    spawn_stall_probe_fn: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Run ``argv`` in a dedicated session/pgid under deterministic watchdog supervision.

    Monitors child ``pid``/``pgid`` until exit, ``timeout_seconds``, or
    ``poll_halt_fn()`` returning a truthy halt reason. On halt or timeout:
    sends ``SIGTERM`` via ``os.killpg(pgid, signal.SIGTERM)``, waits up to
    ``grace_seconds`` (default ``5.0s``), escalates surviving processes to
    ``SIGKILL`` via ``os.killpg(pgid, signal.SIGKILL)``, reaps cleanly, and
    returns a structured receipt.
    """
    clean_argv = runners.validate_runner_argv(argv, prompt_arg_indices=prompt_arg_indices)
    eff_timeout = float(timeout_seconds)
    if eff_timeout <= 0.0:
        raise ValueError("timeout_seconds must be > 0")
    eff_grace = max(MIN_GRACE_SECONDS, float(grace_seconds))
    eff_poll = max(0.005, min(float(poll_interval), 0.25))
    eff_tail = max(256, int(max_tail_bytes))
    eff_idle_timeout = max(0.0, float(idle_timeout_seconds or 0.0))
    eff_repeat_threshold = max(0, int(repeat_output_threshold or 0))
    eff_repeat_window = max(1.0, float(repeat_output_window_seconds or DEFAULT_REPEAT_OUTPUT_WINDOW_SECONDS))

    work_dir = Path(cwd).expanduser().resolve()
    if not work_dir.is_dir():
        raise ValueError(f"Watchdog cwd does not exist: {work_dir}")

    safe_env = (
        runners.scrub_forbidden_env(env)
        if env is not None
        else runners.build_runner_env(repo_root=repo_root, worktree_path=work_dir, run_token=run_token)
    )
    eff_run_token = str(run_token or safe_env.get("CNS_RUN_TOKEN") or uuid.uuid4().hex).strip()
    safe_env["CNS_RUN_TOKEN"] = eff_run_token
    eff_hb_interval = max(0.05, float(heartbeat_interval))

    t0 = time.monotonic()
    proc = runners.launch_runner(
        clean_argv,
        cwd=work_dir,
        env=safe_env,
        stdin_pipe=(stdin_text is not None),
        repo_root=repo_root,
        prompt_arg_indices=prompt_arg_indices,
    )

    pid = int(proc.pid)
    try:
        pgid = int(os.getpgid(pid)) if hasattr(os, "getpgid") else pid
    except OSError:
        pgid = pid

    if on_spawn is not None:
        try:
            on_spawn(pid, pgid)
        except Exception as exc:  # noqa: BLE001 — fail-closed: kill child immediately
            _signal_process_group(pgid, signal.SIGKILL, proc)
            sweep_descendants_by_run_token(eff_run_token, sig=signal.SIGKILL, root_pid=pid, pgid=pgid)
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                pass
            quiet_res = run_post_kill_quiet_check(
                work_dir,
                quiet_seconds=quiet_seconds,
                pgid=pgid,
                proc=proc,
                run_token=eff_run_token,
            )
            elapsed_ms = max(0, int(round((time.monotonic() - t0) * 1000.0)))
            return {
                "exit_code": -signal.SIGKILL,
                "halted": True,
                "halt_reason": f"on_spawn_failed:{cns_autopilot_kernel.scrub_secrets(str(exc))}",
                "escalated_sigkill": True,
                "elapsed_ms": elapsed_ms,
                "pid": pid,
                "pgid": pgid,
                "run_token": eff_run_token,
                "quiet_check_ok": quiet_res["quiet_ok"],
                "heartbeat_count": 0,
                "stdout_tail": "",
                "stderr_tail": "",
            }

    stdout_chunks: list[bytes] = []
    stderr_chunks: list[bytes] = []
    stall_lock = threading.Lock()
    stall_state: dict[str, Any] = {
        "last_activity_ts": t0,
        "line_buf": {"stdout": "", "stderr": ""},
        "repeat_events": collections.deque(),
        "repeat_counts": {},
        "repetitive_loop_detected": False,
        "repetitive_line_sample": "",
    }
    last_mtime_sample: tuple[int, int] | None = None
    last_mtime_check_ts = t0
    out_thread = threading.Thread(
        target=_drain_stream,
        args=(proc.stdout, stdout_chunks, eff_tail * 4),
        kwargs={
            "stall_lock": stall_lock,
            "stall_state": stall_state,
            "stream_name": "stdout",
            "repeat_threshold": eff_repeat_threshold,
            "repeat_window_seconds": eff_repeat_window,
        },
        daemon=True,
    )
    err_thread = threading.Thread(
        target=_drain_stream,
        args=(proc.stderr, stderr_chunks, eff_tail * 4),
        kwargs={
            "stall_lock": stall_lock,
            "stall_state": stall_state,
            "stream_name": "stderr",
            "repeat_threshold": eff_repeat_threshold,
            "repeat_window_seconds": eff_repeat_window,
        },
        daemon=True,
    )
    out_thread.start()
    err_thread.start()

    if stdin_text is not None and proc.stdin is not None:
        try:
            proc.stdin.write(stdin_text.encode("utf-8"))
            proc.stdin.flush()
        except OSError:
            pass
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass

    deadline = t0 + eff_timeout
    last_hb = t0
    heartbeat_count = 0
    halted = False
    halt_reason = ""
    escalated_sigkill = False

    while True:
        rc = proc.poll()
        if rc is not None:
            break

        now = time.monotonic()
        if (heartbeat_fn is not None or status_report_fn is not None) and (now - last_hb) >= eff_hb_interval:
            last_hb = now
            if heartbeat_fn is not None:
                try:
                    heartbeat_fn()
                    heartbeat_count += 1
                except Exception:  # noqa: BLE001
                    pass
            if status_report_fn is not None:
                try:
                    status_report_fn()
                except Exception:  # noqa: BLE001
                    pass
            elif heartbeat_fn is not None and repo_root is not None:
                try:
                    cns_autopilot_kernel.maybe_emit_scheduled_status_report(
                        repo_root,
                        now_ts=time.time(),
                        run_token=eff_run_token,
                        state="running",
                        once=False,
                    )
                except Exception:  # noqa: BLE001
                    pass

        if poll_halt_fn is not None:
            try:
                raw_halt = poll_halt_fn()
            except Exception as exc:  # noqa: BLE001 — fail-closed on halt probe failure
                raw_halt = f"poll_halt_error:{exc}"
            reason = _normalize_halt_signal(raw_halt)
            if reason:
                halted = True
                halt_reason = reason
                break

        if spawn_stall_probe_fn is not None:
            try:
                sb_raw = spawn_stall_probe_fn()
            except Exception as exc:  # noqa: BLE001 — fail-closed on stall probe failure
                sb_raw = {"tripped": True, "reason": f"spawn_stall_probe_error:{exc}"}
            if isinstance(sb_raw, Mapping) and bool(sb_raw.get("tripped")):
                halted = True
                halt_reason = "spawn_stall_breaker"
                break
            if isinstance(sb_raw, bool) and sb_raw:
                halted = True
                halt_reason = "spawn_stall_breaker"
                break

        now = time.monotonic()
        if eff_repeat_threshold > 0:
            with stall_lock:
                rep_detected = bool(stall_state["repetitive_loop_detected"])
            if rep_detected:
                halted = True
                halt_reason = "repetitive_output_loop"
                break

        if eff_idle_timeout > 0.0:
            with stall_lock:
                last_act = float(stall_state["last_activity_ts"])
            idle_elapsed = now - last_act
            probe_interval = min(5.0, max(0.05, eff_idle_timeout * 0.2))
            if idle_elapsed >= (eff_idle_timeout * 0.8) and (now - last_mtime_check_ts) >= probe_interval:
                cur_mtime = _sample_worktree_mtime(work_dir)
                last_mtime_check_ts = now
                if last_mtime_sample is None:
                    last_mtime_sample = cur_mtime
                elif cur_mtime != last_mtime_sample:
                    last_mtime_sample = cur_mtime
                    with stall_lock:
                        stall_state["last_activity_ts"] = max(float(stall_state["last_activity_ts"]), now)
                        last_act = float(stall_state["last_activity_ts"])
                    idle_elapsed = now - last_act
            if idle_elapsed >= eff_idle_timeout:
                # Final worktree mtime cross-check before firing so silent disk-active builds are never false-killed.
                cur_mtime = _sample_worktree_mtime(work_dir)
                last_mtime_check_ts = now
                if last_mtime_sample is not None and cur_mtime != last_mtime_sample:
                    last_mtime_sample = cur_mtime
                    with stall_lock:
                        stall_state["last_activity_ts"] = max(float(stall_state["last_activity_ts"]), now)
                else:
                    halted = True
                    halt_reason = "idle_stdout_stall"
                    break

        if now >= deadline:
            halted = True
            halt_reason = "timeout"
            break

        next_stop = deadline
        if eff_idle_timeout > 0.0:
            with stall_lock:
                cur_act = float(stall_state["last_activity_ts"])
            next_stop = min(next_stop, cur_act + eff_idle_timeout)
        sleep_for = min(eff_poll, max(0.005, next_stop - now))
        time.sleep(sleep_for)

    quiet_check_ok = True
    if halted:
        _signal_process_group(pgid, signal.SIGTERM, proc)
        grace_deadline = time.monotonic() + eff_grace
        while proc.poll() is None and time.monotonic() < grace_deadline:
            time.sleep(min(0.02, max(0.005, grace_deadline - time.monotonic())))

        if proc.poll() is None:
            escalated_sigkill = True
            _signal_process_group(pgid, signal.SIGKILL, proc)
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                pass
        sweep_descendants_by_run_token(eff_run_token, sig=signal.SIGKILL, root_pid=pid, pgid=pgid)
        quiet_res = run_post_kill_quiet_check(
            work_dir,
            quiet_seconds=quiet_seconds,
            pgid=pgid,
            proc=proc,
            run_token=eff_run_token,
        )
        quiet_check_ok = bool(quiet_res["quiet_ok"])
    else:
        try:
            proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            pass

    exit_code = proc.returncode if proc.returncode is not None else -signal.SIGKILL
    out_thread.join(timeout=1.0)
    err_thread.join(timeout=1.0)
    elapsed_ms = max(0, int(round((time.monotonic() - t0) * 1000.0)))
    with stall_lock:
        rep_sample = str(stall_state.get("repetitive_line_sample") or "")

    res_payload: dict[str, Any] = {
        "exit_code": int(exit_code),
        "halted": bool(halted),
        "halt_reason": halt_reason,
        "escalated_sigkill": bool(escalated_sigkill),
        "elapsed_ms": elapsed_ms,
        "pid": pid,
        "pgid": pgid,
        "run_token": eff_run_token,
        "quiet_check_ok": quiet_check_ok,
        "heartbeat_count": heartbeat_count,
        "idle_timeout_seconds": eff_idle_timeout,
        "repeat_output_threshold": eff_repeat_threshold,
        "stdout_tail": _decode_tail(stdout_chunks, eff_tail),
        "stderr_tail": _decode_tail(stderr_chunks, eff_tail),
    }
    if rep_sample:
        res_payload["repetitive_line_sample"] = cns_autopilot_kernel.scrub_secrets(rep_sample)
    return res_payload


__all__ = [
    "DEFAULT_GRACE_SECONDS",
    "DEFAULT_HEARTBEAT_SECONDS",
    "DEFAULT_IDLE_TIMEOUT_SECONDS",
    "DEFAULT_MAX_TAIL_BYTES",
    "DEFAULT_POLL_INTERVAL",
    "DEFAULT_POST_KILL_QUIET_SECONDS",
    "DEFAULT_REPEAT_OUTPUT_THRESHOLD",
    "DEFAULT_REPEAT_OUTPUT_WINDOW_SECONDS",
    "MIN_GRACE_SECONDS",
    "check_spawn_stall_breaker",
    "run_post_kill_quiet_check",
    "run_with_watchdog",
    "sweep_descendants_by_run_token",
]
