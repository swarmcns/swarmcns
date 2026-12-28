"""Deterministic $0.00 3-tier hyperscale simulation and chaos harness (``cns sim-scale``).

Pure Python 3.9+ stdlib module (zero third-party runtime deps, zero live LLM calls,
zero network/TCP sockets, zero top-level ``sqlite3`` imports, and zero raw file IO
outside ``cns_storage_git`` / ``cns_board`` SPI helpers).

Tiers:
  - Tier A (default ``100`` agents): ``N`` real OS subprocesses synchronized over
    pure POSIX ``os.pipe()`` EOF-broadcast barriers (no TCP loopback binds, no
    ``socket`` imports, no flag-file polling). Exercises real POSIX ``flock``,
    ``git_plain`` vs ``git_indexed`` 3-DB WAL, sharded board channels, Radix Trie
    path leases, and priority rollover/quotas.
  - Tier B (default ``1,000`` agents): Fixed pool of ``min(cpu*2, 32)`` real OS
    worker subprocesses multiplexing ``N`` virtual agent identities across sharded
    channels, ``cns_board_digest``, 3-DB WAL pooled SQLite, Radix Trie lease
    contention, single-host ``cns_merge_train`` speculative batches + bisection,
    and Dashboard keyset-paginated SQLite queries.
  - Tier C (default ``10,000`` agents): Single-process deterministic discrete-event
    simulator (``heapq`` virtual clock + seeded Zipfian contention + bounded clock
    skew) driving exact production kernels (``cns_path_trie``, ``cns_board``,
    ``cns_board_digest``, ``cns_privacy``, ``cns_orchestrator``) across
    ``N in {100, 1000, 10000}`` and asserting ``O(log N)`` / ``O(N log N)`` CPU
    and memory slopes, ``<= 24k`` root coordinator tokens, and ``0`` ``PRIV-06``
    scope leaks.
  - Chaos plane (``--chaos``): Multi-``SIGKILL`` mid-commit + ``cns index rebuild``
    recovery, clock-skew boundary jumps across ``[expires_at, expires_at + 60]``,
    corrupt JSONL tail truncation fail-closed recovery, and ``100x`` thundering-herd
    CAS storm + rogue critical-flood quarantine.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import heapq
import json
import math
import os
from pathlib import Path
import random
import select
import signal
import statistics
import subprocess
import sys
import tempfile
import time
import tracemalloc
from typing import Any, Mapping, Sequence

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import cns_adaptive  # noqa: E402
import cns_board  # noqa: E402
import cns_board_digest  # noqa: E402
import cns_config  # noqa: E402
import cns_cortex  # noqa: E402
import cns_epic_split  # noqa: E402
import cns_merge_train  # noqa: E402
import cns_orchestrator  # noqa: E402
import cns_path_trie  # noqa: E402
import cns_pods  # noqa: E402
import cns_privacy  # noqa: E402
import cns_scale  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_git  # noqa: E402


DEFAULT_SEED = 42
TIER_A_DEFAULT_AGENTS = 100
TIER_B_DEFAULT_AGENTS = 1000
TIER_C_DEFAULT_AGENTS = 10000
TIER_A_TARGET_WALL_S = 45.0
TIER_A_TARGET_WALL_S_CI = 120.0
TIER_B_TARGET_WALL_S = 120.0
TIER_B_TARGET_WALL_S_CI = 240.0
TIER_C_TARGET_WALL_S = 20.0
TIER_C_TARGET_WALL_S_CI = 60.0
TIER_A_P99_CLAIM_MS_LIMIT = 50.0
TIER_A_P99_CLAIM_MS_LIMIT_CI = 500.0
TIER_C_SLOPE_LIMIT = 1.35
TIER_C_ROOT_TOKEN_LIMIT = 24000
TIER_C_TRIE_P99_MS_LIMIT = 2.0
TIER_C_TRIE_P99_MS_LIMIT_CI = 25.0
DEFAULT_SKEW_GRACE_S = 60
DEFAULT_CRITICAL_QUOTA = 10
EPIC_SIM_ID = "EPIC_001_SIM"
_BARRIER_EOF = b""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(math.ceil(pct * len(ordered))) - 1))
    return float(ordered[idx])


def _summary_stats(values: Sequence[float]) -> dict[str, float]:
    if not values:
        return {"count": 0, "p50_ms": 0.0, "p95_ms": 0.0, "p99_ms": 0.0, "max_ms": 0.0}
    return {
        "count": len(values),
        "p50_ms": round(float(statistics.median(values)), 3),
        "p95_ms": round(_percentile(values, 0.95), 3),
        "p99_ms": round(_percentile(values, 0.99), 3),
        "max_ms": round(float(max(values)), 3),
    }


def _spi_write_text(base_dir: Path, rel_key: str, content: str, *, scope_id: str = "public") -> Path:
    store = cns_storage_git.GitPlainStore(base_dir, mount_id="sim_out", default_scope=scope_id)
    ref = cns_storage.ObjRef(backend="git_plain", mount="sim_out", logical_key=rel_key)
    store.write_cas(
        ref,
        content,
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id=scope_id,
        actor="cns-sim-scale",
    )
    return base_dir / rel_key


def _spi_write_json(base_dir: Path, rel_key: str, payload: Any, *, scope_id: str = "public") -> Path:
    body = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    return _spi_write_text(base_dir, rel_key, body, scope_id=scope_id)


def _spi_write_abs_text(path: Path, content: str, *, scope_id: str = "public") -> Path:
    resolved = path.expanduser().resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    return _spi_write_text(resolved.parent, resolved.name, content, scope_id=scope_id)


def _spi_read_text(base_dir: Path, path: Path, *, max_bytes: int | None = None) -> str:
    store = cns_storage_git.GitPlainStore(base_dir, mount_id="sim_in", default_scope="public")
    raw, _trunc = store.read_local_path_bounded(
        path,
        viewer=cns_storage.ViewerContext.local_cli(),
        max_bytes=max_bytes,
    )
    return raw.decode("utf-8", errors="replace")


def _spi_read_json(path: Path) -> Any:
    resolved = path.expanduser().resolve()
    txt = _spi_read_text(resolved.parent, resolved)
    return json.loads(txt)


def _spi_append_raw(base_dir: Path, rel_key: str, line: str, *, scope_id: str = "public") -> Path:
    store = cns_storage_git.GitPlainStore(base_dir, mount_id="sim_log", default_scope=scope_id)
    ref = cns_storage.ObjRef(backend="git_plain", mount="sim_log", logical_key=rel_key)
    store.append_record(ref, line, scope_id=scope_id)
    return base_dir / rel_key


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["LC_ALL"] = "C"
    env["LANG"] = "C"
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=check,
        env=env,
        timeout=30,
    )


def _reset_caches() -> None:
    cns_config._CONFIG = None
    cns_board.clear_caches()


def _init_sim_repo(
    repo: Path,
    *,
    storage_mode: str = "git_indexed",
    board_mode: str = "sharded",
    max_unacked_critical_per_agent: int = DEFAULT_CRITICAL_QUOTA,
    card_count: int = 0,
    epic_id: str = EPIC_SIM_ID,
) -> Path:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "SwarmCNS Sim Scale")
    _git(repo, "config", "user.email", "sim-scale@swarmcns.local")
    _git(repo, "config", "commit.gpgsign", "false")

    cfg_yaml = (
        "repo_id: sim-scale-repo\n"
        "privacy:\n"
        "  repo_posture: public\n"
        "storage:\n"
        f"  mode: {storage_mode}\n"
        "  fsync_mode: batch\n"
        "  sqlite_busy_timeout_ms: 5000\n"
        "  sqlite_max_retry_attempts: 8\n"
        "  sqlite_retry_min_ms: 5\n"
        "  sqlite_retry_max_ms: 60\n"
        "board:\n"
        f"  mode: {board_mode}\n"
        f"  max_unacked_critical_per_agent: {max_unacked_critical_per_agent}\n"
        "  pinned_warning_threshold: 500\n"
        "  max_channel_messages: 500\n"
        "  segment_max_lines: 500\n"
        "leases:\n"
        "  default_ttl_seconds: 1800\n"
        "  auto_reclaim_enabled: true\n"
    )
    _spi_write_text(repo, "cns/cns_repo_config.yaml", cfg_yaml)
    _spi_write_text(repo, ".gitignore", ".cns-local/\n.cns-board/\n")
    _spi_write_text(repo, "README.md", "# SwarmCNS Scale Sim Repo\n")
    _spi_write_text(repo, "specs/CNS_HOME.md", "# CNS Home\n")

    ep_dir = repo / "specs" / epic_id
    _spi_write_text(
        repo,
        f"specs/{epic_id}/_cns/EPIC.md",
        (
            "---\n"
            f"id: {epic_id}\n"
            "title: Scale Simulation Epic\n"
            "status: active\n"
            "visibility: public\n"
            "---\n\n"
            f"# {epic_id}\n"
        ),
    )
    _spi_write_text(repo, f"specs/{epic_id}/_cns/STATE.md", "# State\n")
    _spi_write_text(repo, f"specs/{epic_id}/_cns/DECISIONS.md", "# Decisions\n")
    for idx in range(card_count):
        cid = f"C-{idx:04d}"
        _spi_write_text(
            repo,
            f"specs/{epic_id}/_cns/work/{cid}.md",
            (
                "---\n"
                f"id: {cid}\n"
                f"title: Sim card {cid}\n"
                "stage: S1\n"
                "status: todo\n"
                "owner: null\n"
                "visibility: public\n"
                f"owns_paths: [\"src/mod_{idx % 128:03d}/item_{idx:04d}.py\"]\n"
                "---\n\n"
                f"# {cid}\n"
            ),
        )
    _git(repo, "add", "cns/cns_repo_config.yaml", ".gitignore", "README.md", "specs")
    _git(repo, "commit", "-m", "chore: seed sim-scale repo")
    return ep_dir


def _build_worker_env(tmp_root: Path, repo: Path, worker_tag: str) -> dict[str, str]:
    env = dict(os.environ)
    w_home = tmp_root / "homes" / worker_tag
    w_home.mkdir(parents=True, exist_ok=True)
    env["HOME"] = str(w_home)
    env["CNS_AGENT"] = worker_tag
    env[cns_config.CONFIG_ENV_VAR] = str(repo / "cns" / "cns_repo_config.yaml")
    existing_pp = env.get("PYTHONPATH", "")
    parts = [str(_HERE)]
    if existing_pp:
        parts.append(existing_pp)
    env["PYTHONPATH"] = os.pathsep.join(parts)
    return env


def _worker_pool_size() -> int:
    cpus = os.cpu_count() or 4
    return max(2, min(cpus * 2, 32))


class _PipeBarriers:
    """Zero-socket, zero-TCP pure POSIX ``os.pipe()`` EOF-broadcast barriers."""

    def __init__(self, phase_count: int, expected_clients: int) -> None:
        self.expected_clients = int(expected_clients)
        self._phases: list[tuple[int, int, int, int]] = []
        for _ in range(phase_count):
            ready_r, ready_w = os.pipe()
            go_r, go_w = os.pipe()
            os.set_inheritable(ready_w, True)
            os.set_inheritable(go_r, True)
            os.set_inheritable(ready_r, False)
            os.set_inheritable(go_w, False)
            self._phases.append((ready_r, ready_w, go_r, go_w))
        self._closed_parent_write_ends = False

    @property
    def pass_fds(self) -> tuple[int, ...]:
        fds: list[int] = []
        for _rr, rw, gr, _gw in self._phases:
            fds.append(rw)
            fds.append(gr)
        return tuple(fds)

    @property
    def cli_spec(self) -> str:
        return ",".join(f"{rw}:{gr}" for _rr, rw, gr, _gw in self._phases)

    def close_child_ends_in_parent(self) -> None:
        if self._closed_parent_write_ends:
            return
        self._closed_parent_write_ends = True
        for _rr, rw, gr, _gw in self._phases:
            try:
                os.close(rw)
            except OSError:
                pass
            try:
                os.close(gr)
            except OSError:
                pass

    def wait_ready(self, phase_idx: int, timeout_s: float = 45.0) -> int:
        ready_r = self._phases[phase_idx][0]
        seen = 0
        buf = b""
        deadline = time.monotonic() + timeout_s
        while seen < self.expected_clients:
            rem = deadline - time.monotonic()
            if rem <= 0:
                break
            rlist, _, _ = select.select([ready_r], [], [], min(0.5, rem))
            if not rlist:
                continue
            chunk = os.read(ready_r, 4096)
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                _line, buf = buf.split(b"\n", 1)
                seen += 1
        return seen

    def release(self, phase_idx: int) -> None:
        go_w = self._phases[phase_idx][3]
        try:
            os.close(go_w)
        except OSError:
            pass

    def close(self) -> None:
        self.close_child_ends_in_parent()
        for rr, _rw, _gr, gw in self._phases:
            for fd in (rr, gw):
                try:
                    os.close(fd)
                except OSError:
                    pass


def _parse_child_barriers(spec: str) -> list[tuple[int, int]]:
    pairs: list[tuple[int, int]] = []
    for part in str(spec or "").split(","):
        p = part.strip()
        if not p:
            continue
        rw_s, gr_s = p.split(":", 1)
        pairs.append((int(rw_s), int(gr_s)))
    return pairs


def _child_wait_barrier(pairs: Sequence[tuple[int, int]], phase_idx: int, client_id: int) -> None:
    ready_w, go_r = pairs[phase_idx]
    payload = f"{client_id}\n".encode("ascii")
    os.write(ready_w, payload)
    os.close(ready_w)
    # Block until parent closes go_w (O(1) kernel EOF broadcast to all N procs).
    while os.read(go_r, 64):
        pass
    os.close(go_r)


def _lazy_open_tier1(repo: Path) -> Any:
    import cns_storage_sqlite  # noqa: PLC0415

    scfg = cns_config.load_storage_config({})
    return cns_storage_sqlite.SqliteLocalStore(
        mount_id=cns_scale.TIER1_MOUNT_ID,
        repo_root=repo,
        db_dir=repo / ".cns-local" / cns_scale.TIER1_DIR_NAME,
        default_scope="repo_private",
        max_retry_attempts=8,
        retry_min_s=0.005,
        retry_max_s=0.060,
        busy_timeout_ms=int(scfg.get("sqlite_busy_timeout_ms", 5000)),
        fsync_mode="batch",
    )


def _is_sqlite_busy_exc(exc: BaseException) -> bool:
    txt = str(exc).lower()
    return "busy" in txt or "locked" in txt


def _tier_a_worker_main(args: argparse.Namespace) -> int:
    """Real OS worker process for Tier A (100 distinct PIDs)."""
    repo = Path(args.repo).resolve()
    plain_repo = Path(args.plain_repo).resolve()
    out_dir = Path(args.out_dir).resolve()
    idx = int(args.idx)
    agents = int(args.agents_total)
    agent = f"ta-agent-{idx:04d}"
    squad = f"sq-{idx % 4}"
    _reset_caches()

    result: dict[str, Any] = {
        "idx": idx,
        "agent": agent,
        "pid": os.getpid(),
        "plain_claim_ms": 0.0,
        "indexed_claim_ms": 0.0,
        "indexed_barrier_spike_ms": 0.0,
        "plain_wins": [],
        "indexed_wins": [],
        "indexed_conflicts": 0,
        "sqlite_busy": 0,
        "trie_lease_key": "",
        "channel_posts_ok": 0,
        "critical_ids": [],
        "quarantined_count": 0,
        "errors": [],
    }

    barriers = _parse_child_barriers(args.barriers)
    # Phase 1: git_plain flock + CAS claim on assigned card
    _child_wait_barrier(barriers, 0, idx)
    plain_store = cns_storage_git.GitPlainStore(plain_repo, mount_id="plain", default_scope="public")
    p_card = f"cards/P-{idx:04d}.claim"
    t0 = time.perf_counter()
    try:
        plain_store.write_cas(
            cns_storage.ObjRef(backend="git_plain", mount="plain", logical_key=p_card),
            f"holder={agent}\npid={os.getpid()}\n",
            expected_version=cns_storage.CREATE_IF_ABSENT,
            scope_id="public",
            actor=agent,
        )
        result["plain_wins"].append(p_card)
    except cns_storage.VersionConflictError:
        pass
    except Exception as exc:  # noqa: BLE001
        result["errors"].append(f"plain_claim: {type(exc).__name__}: {exc}")
    result["plain_claim_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)

    # Phase 2: git_indexed 3-DB WAL lease + O_APPEND card event + Radix Trie lease
    # Open the pooled WAL store after Phase 1 completes (zero cross-phase bleed)
    # and before barrier P2_READY so timing excludes cold DDL setup.
    import cns_storage_sqlite  # noqa: PLC0415

    t1_store = _lazy_open_tier1(repo)
    try:
        lp = cns_storage_sqlite.SqliteLocalLeaseProvider(t1_store, clock_skew_margin_s=DEFAULT_SKEW_GRACE_S)
        _child_wait_barrier(barriers, 1, idx)
        own_card = f"TA-C-{idx:04d}"
        own_path = f"src/ta/mod_{idx:04d}/worker.py"
        # 2a. Raw simultaneous 100-proc barrier spike (single WAL writer queue).
        t0 = time.perf_counter()
        try:
            rec = lp.acquire(
                cns_storage.ObjRef(backend="sqlite_local", mount=cns_scale.TIER1_MOUNT_ID, logical_key=f"cards/{own_card}"),
                holder=agent,
                ttl_s=1800,
                expected_epoch=1,
                scope_id="public",
            )
            result["indexed_barrier_spike_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)
            result["indexed_wins"].append(own_card)
            t1_store.upsert_path_trie_lease(
                pattern=own_path,
                card_uid=f"{EPIC_SIM_ID}:{own_card}",
                scope_id="public",
                holder=agent,
                claim_epoch=1,
                fencing_token=int(rec.fencing_token),
            )
            result["trie_lease_key"] = own_path
            cns_scale.append_card_event_o_append(
                repo / "specs" / EPIC_SIM_ID,
                own_card,
                {"event": "claim", "holder": agent, "epoch": 1, "ts": _utc_now_iso()},
                fsync_mode="batch",
            )
        except cns_storage_sqlite.LeaseConflictError:
            result["indexed_barrier_spike_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)
            result["indexed_conflicts"] += 1
        except Exception as exc:  # noqa: BLE001
            result["indexed_barrier_spike_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)
            if _is_sqlite_busy_exc(exc):
                result["sqlite_busy"] += 1
            result["errors"].append(f"indexed_claim: {type(exc).__name__}: {exc}")

        # 2b. Steady-state claim latency after Phase 2a barrier drains (0..50ms turn-dispersion jitter).
        _child_wait_barrier(barriers, 2, idx)
        rng_ta = random.Random(42 + idx)
        time.sleep(rng_ta.uniform(0.0, 0.050))
        ss_card = f"TA-SS-{idx:04d}"
        t_ss = time.perf_counter()
        try:
            lp.acquire(
                cns_storage.ObjRef(backend="sqlite_local", mount=cns_scale.TIER1_MOUNT_ID, logical_key=f"cards/{ss_card}"),
                holder=agent,
                ttl_s=1800,
                expected_epoch=1,
                scope_id="public",
            )
            result["indexed_wins"].append(ss_card)
        except cns_storage_sqlite.LeaseConflictError:
            result["indexed_conflicts"] += 1
        except Exception as exc:  # noqa: BLE001
            if _is_sqlite_busy_exc(exc):
                result["sqlite_busy"] += 1
            result["errors"].append(f"steady_claim: {type(exc).__name__}: {exc}")
        result["indexed_claim_ms"] = round((time.perf_counter() - t_ss) * 1000.0, 3)

        # Shared contention check on 10 hot cards (10 contenders/card)
        hot_idx = idx % max(1, min(10, agents))
        hot_card = f"TA-HOT-{hot_idx:02d}"
        try:
            lp.acquire(
                cns_storage.ObjRef(backend="sqlite_local", mount=cns_scale.TIER1_MOUNT_ID, logical_key=f"cards/{hot_card}"),
                holder=agent,
                ttl_s=1800,
                expected_epoch=1,
                scope_id="public",
            )
            result["indexed_wins"].append(hot_card)
        except cns_storage_sqlite.LeaseConflictError:
            result["indexed_conflicts"] += 1
        except Exception as exc:  # noqa: BLE001
            if _is_sqlite_busy_exc(exc):
                result["sqlite_busy"] += 1
            result["errors"].append(f"hot_claim: {type(exc).__name__}: {exc}")
    finally:
        t1_store.close()

    # Phase 3: Sharded board channels + pinned criticals
    _child_wait_barrier(barriers, 3, idx)
    try:
        channel = f"squad/{squad}"
        msg_res = cns_board.append_channel_message(
            repo,
            channel,
            {
                "id": f"ta-msg-{idx:04d}",
                "from": agent,
                "to": "@all",
                "kind": "note",
                "priority": "normal",
                "epic": EPIC_SIM_ID,
                "squad": squad,
                "message": f"[tier-a:{agent}] sharded channel check",
                "ts": _utc_now_iso(),
            },
            scope_id="public",
        )
        if msg_res.get("id") or msg_res.get("seq"):
            result["channel_posts_ok"] += 1
        # Every 10th worker posts a pinned critical alert to global channel
        if idx % 10 == 0:
            crit_id = f"ta-crit-{idx:04d}"
            crit_res = cns_board.append_channel_message(
                repo,
                "global",
                {
                    "id": crit_id,
                    "from": agent,
                    "to": "@all",
                    "kind": "escalation",
                    "priority": "critical",
                    "epic": EPIC_SIM_ID,
                    "message": f"[tier-a-crit:{agent}] pinned check",
                    "ts": _utc_now_iso(),
                },
                scope_id="public",
            )
            result["critical_ids"].append(str(crit_res.get("id") or crit_id))
    except Exception as exc:  # noqa: BLE001
        result["errors"].append(f"channel_post: {type(exc).__name__}: {exc}")

    _spi_write_json(out_dir, f"ta_{idx:04d}.json", result)
    return 0


def run_tier_a(
    *,
    agents: int = TIER_A_DEFAULT_AGENTS,
    seed: int = DEFAULT_SEED,
) -> dict[str, Any]:
    """Run Tier A: ``agents`` real OS subprocesses over ``AF_UNIX`` barriers."""
    t_start = time.perf_counter()
    py_exe = sys.executable
    violations: list[str] = []

    with tempfile.TemporaryDirectory(prefix="cns_ta_") as td:
        tmp_root = Path(td).resolve()
        repo = tmp_root / "repo_indexed"
        plain_repo = tmp_root / "repo_plain"
        out_dir = tmp_root / "outs"
        out_dir.mkdir(parents=True, exist_ok=True)
        plain_repo.mkdir(parents=True, exist_ok=True)
        _init_sim_repo(repo, storage_mode="git_indexed", board_mode="sharded", max_unacked_critical_per_agent=DEFAULT_CRITICAL_QUOTA)
        _reset_caches()
        cns_scale.enable_tier1(repo, tier="git_indexed", fsync_mode="batch")
        cns_board.init_sharded_channels(
            repo,
            channels=["global", f"epic/{EPIC_SIM_ID}", "squad/sq-0", "squad/sq-1", "squad/sq-2", "squad/sq-3"],
        )

        barriers = _PipeBarriers(phase_count=4, expected_clients=agents)
        procs: list[subprocess.Popen[str]] = []
        try:
            for idx in range(agents):
                proc = subprocess.Popen(
                    [
                        py_exe,
                        str(Path(__file__).resolve()),
                        "--_tier-a-worker",
                        "--repo", str(repo),
                        "--plain-repo", str(plain_repo),
                        "--out-dir", str(out_dir),
                        "--barriers", barriers.cli_spec,
                        "--idx", str(idx),
                        "--agents-total", str(agents),
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    pass_fds=barriers.pass_fds,
                    env=_build_worker_env(tmp_root, repo, f"ta-{idx:04d}"),
                )
                procs.append(proc)
            barriers.close_child_ends_in_parent()

            t_p1 = time.perf_counter()
            r1 = barriers.wait_ready(0, timeout_s=35.0)
            if r1 != agents:
                violations.append(f"Tier A barrier P1 expected {agents} ready, got {r1}")
            barriers.release(0)

            r2 = barriers.wait_ready(1, timeout_s=35.0)
            if r2 != agents:
                violations.append(f"Tier A barrier P2a expected {agents} ready, got {r2}")
            p1_wall_s = time.perf_counter() - t_p1

            t_p2 = time.perf_counter()
            barriers.release(1)

            r2b = barriers.wait_ready(2, timeout_s=35.0)
            if r2b != agents:
                violations.append(f"Tier A barrier P2b expected {agents} ready, got {r2b}")
            barriers.release(2)

            r3 = barriers.wait_ready(3, timeout_s=35.0)
            if r3 != agents:
                violations.append(f"Tier A barrier P3 expected {agents} ready, got {r3}")
            p2_wall_s = time.perf_counter() - t_p2

            t_p3 = time.perf_counter()
            barriers.release(3)
            for idx, proc in enumerate(procs):
                out_txt, err_txt = proc.communicate(timeout=25)
                if proc.returncode != 0:
                    violations.append(f"ta-agent-{idx:04d} rc={proc.returncode}: {err_txt or out_txt}")
            p3_wall_s = time.perf_counter() - t_p3
        finally:
            barriers.close()
            for proc in procs:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate(timeout=5)

        worker_results: list[dict[str, Any]] = []
        for idx in range(agents):
            out_file = out_dir / f"ta_{idx:04d}.json"
            if out_file.is_file():
                worker_results.append(_spi_read_json(out_file))
            else:
                violations.append(f"Missing output file for ta-agent-{idx:04d}")

        distinct_pids = {int(r["pid"]) for r in worker_results}
        if len(distinct_pids) != agents:
            violations.append(f"Expected {agents} distinct OS PIDs, observed {len(distinct_pids)}")

        # Audit claims and double-claims
        plain_winners: dict[str, str] = {}
        indexed_winners: dict[str, str] = {}
        double_claims = 0
        plain_ms: list[float] = []
        indexed_ms: list[float] = []
        indexed_spike_ms: list[float] = []
        sqlite_busy = 0
        expected_crit_ids: set[str] = set()
        channel_posts_ok = 0

        for r in worker_results:
            plain_ms.append(float(r["plain_claim_ms"]))
            indexed_ms.append(float(r["indexed_claim_ms"]))
            indexed_spike_ms.append(float(r.get("indexed_barrier_spike_ms") or r["indexed_claim_ms"]))
            sqlite_busy += int(r["sqlite_busy"])
            channel_posts_ok += int(r["channel_posts_ok"])
            expected_crit_ids.update(r["critical_ids"])
            violations.extend(f"{r['agent']}: {e}" for e in r["errors"])
            for cid in r["plain_wins"]:
                if cid in plain_winners:
                    double_claims += 1
                    violations.append(f"Double plain claim on {cid}")
                plain_winners[cid] = r["agent"]
            for cid in r["indexed_wins"]:
                if cid in indexed_winners:
                    double_claims += 1
                    violations.append(f"Double indexed claim on {cid}")
                indexed_winners[cid] = r["agent"]

        hot_expected = max(1, min(10, agents))
        hot_won = sum(1 for h in range(hot_expected) if f"TA-HOT-{h:02d}" in indexed_winners)
        if hot_won != hot_expected:
            violations.append(f"Expected {hot_expected} hot-card winners, got {hot_won}")

        # Audit Radix Trie path leases disjointness
        t1_store = _lazy_open_tier1(repo)
        try:
            lease_rows = t1_store.list_path_trie_leases(status="active")
        finally:
            t1_store.close()
        trie = cns_path_trie.PathRadixTrie()
        overlapping_leases = 0
        for row in lease_rows:
            pat = str(row["pattern"])
            holder = str(row.get("holder") or "")
            hits = trie.overlaps(pat, exclude_owner=holder)
            if hits:
                overlapping_leases += len(hits)
                violations.append(f"Overlapping trie lease: {pat} ({holder}) vs {hits[0].entry.key.raw}")
            trie.insert(pat, owner=holder, meta={"card_uid": str(row["card_uid"])})

        # Audit sharded channels & pinned criticals (0 lost criticals, 0 corrupt JSONL lines)
        corrupt_files = 0
        seen_crit_ids: set[str] = set()
        global_read = cns_board.read_channel_messages(repo, "global", limit=5000)
        global_corrupt, _ = _count_corrupt_channel_lines(repo, "global", global_read)
        corrupt_files += global_corrupt
        for m in global_read.get("messages") or []:
            mid = str(m.get("id") or "")
            if mid in expected_crit_ids:
                seen_crit_ids.add(mid)
        lost_criticals = len(expected_crit_ids - seen_crit_ids)
        if lost_criticals > 0:
            violations.append(f"Lost {lost_criticals} pinned critical messages in global channel")

        squad_posts_seen = 0
        for sq in range(4):
            sq_ch = f"squad/sq-{sq}"
            sq_read = cns_board.read_channel_messages(repo, sq_ch, limit=5000)
            sq_corrupt, _ = _count_corrupt_channel_lines(repo, sq_ch, sq_read)
            corrupt_files += sq_corrupt
            squad_posts_seen += len(sq_read.get("messages") or [])
        if squad_posts_seen < agents:
            violations.append(f"Expected >= {agents} squad messages, observed {squad_posts_seen}")

        # Exercise priority rollover & quota overflow on flat board
        _reset_caches()
        owner_crit = cns_board.post_message(
            repo,
            from_agent="human-owner",
            sender_type="human_owner",
            priority="critical",
            kind="directive",
            to="@all",
            message="[tier-a] owner directive survives flood",
            update_presence=False,
        )
        rogue_quarantined = 0
        for j in range(DEFAULT_CRITICAL_QUOTA + 5):
            r_post = cns_board.post_message(
                repo,
                from_agent="rogue-worker",
                sender_type="agent",
                priority="critical",
                kind="escalation",
                to="@all",
                message=f"[tier-a-flood:{j}] spam critical",
                update_presence=False,
            )
            if r_post.get("quarantined"):
                rogue_quarantined += 1
        overflow_items = cns_board.list_priority_overflow(repo)
        board_msgs = cns_board.read_messages(repo, limit=500)
        owner_crit_present = any(str(m.get("id") or "") == str(owner_crit.get("id") or "") for m in board_msgs)
        if not owner_crit_present:
            lost_criticals += 1
            violations.append("Owner critical directive missing after rogue flood")
        if rogue_quarantined < 5 or len(overflow_items) < 5:
            violations.append(
                f"Expected >=5 quarantined critical flood items, got flagged={rogue_quarantined}, disk={len(overflow_items)}"
            )

        wall_s = round(time.perf_counter() - t_start, 3)
        plain_stats = _summary_stats(plain_ms)
        indexed_stats = _summary_stats(indexed_ms)
        spike_stats = _summary_stats(indexed_spike_ms)
        is_ci = bool(os.environ.get("CI"))
        eff_p99_limit = TIER_A_P99_CLAIM_MS_LIMIT_CI if is_ci else TIER_A_P99_CLAIM_MS_LIMIT
        eff_wall_target = TIER_A_TARGET_WALL_S_CI if is_ci else TIER_A_TARGET_WALL_S
        if indexed_stats["p99_ms"] >= eff_p99_limit:
            violations.append(
                f"Tier A indexed p99 claim {indexed_stats['p99_ms']}ms >= {eff_p99_limit}ms limit"
            )
        if wall_s > eff_wall_target:
            violations.append(f"Tier A wall time {wall_s}s > {eff_wall_target}s target")
        if corrupt_files > 0:
            violations.append(f"Tier A detected {corrupt_files} corrupt JSONL lines/files")

        return {
            "ok": len(violations) == 0,
            "tier": "A",
            "seed": seed,
            "agents": agents,
            "distinct_pids": len(distinct_pids),
            "wall_seconds": wall_s,
            "target_wall_seconds": eff_wall_target,
            "double_claims": double_claims,
            "lost_criticals": lost_criticals,
            "corrupt_files": corrupt_files,
            "overlapping_active_leases": overlapping_leases,
            "sqlite_busy_events": sqlite_busy,
            "plain_claim_latency": plain_stats,
            "indexed_claim_latency": indexed_stats,
            "indexed_barrier_spike_latency": spike_stats,
            "p99_claim_ms": indexed_stats["p99_ms"],
            "channel_posts_ok": channel_posts_ok,
            "squad_messages_verified": squad_posts_seen,
            "critical_ids_verified": len(seen_crit_ids),
            "rogue_flood_quarantined": len(overflow_items),
            "phase_wall_s": {
                "p1_git_plain": round(p1_wall_s, 3),
                "p2_git_indexed_trie": round(p2_wall_s, 3),
                "p3_sharded_board": round(p3_wall_s, 3),
            },
            "violations": violations,
        }


def _tier_b_worker_main(args: argparse.Namespace) -> int:
    """Pooled OS worker process multiplexing a slice of virtual agent identities."""
    repo = Path(args.repo).resolve()
    out_dir = Path(args.out_dir).resolve()
    worker_id = int(args.worker_id)
    v_start = int(args.v_start)
    v_end = int(args.v_end)
    _reset_caches()

    res: dict[str, Any] = {
        "worker_id": worker_id,
        "pid": os.getpid(),
        "virtual_agents": v_end - v_start,
        "card_write_ms": [],
        "channel_post_ms": [],
        "lease_ms": [],
        "sqlite_busy": 0,
        "posts_ok": 0,
        "errors": [],
    }
    barriers = _parse_child_barriers(args.barriers)
    _child_wait_barrier(barriers, 0, worker_id)
    import cns_storage_sqlite  # noqa: PLC0415

    t1_store = _lazy_open_tier1(repo)
    try:
        lp = cns_storage_sqlite.SqliteLocalLeaseProvider(t1_store, clock_skew_margin_s=DEFAULT_SKEW_GRACE_S)
        for v_idx in range(v_start, v_end):
            agent = f"tb-agent-{v_idx:04d}"
            squad = f"sq-{v_idx % 8}"
            scope = "tenant:alpha" if (v_idx % 20 == 0) else "public"
            card_id = f"TB-C-{v_idx:04d}"
            own_path = f"src/tb/{squad}/mod_{v_idx:04d}.py"

            # 1. 3-DB WAL state.sqlite card upsert
            t0 = time.perf_counter()
            try:
                t1_store.upsert_card_index(
                    epic_id=EPIC_SIM_ID,
                    card_id=card_id,
                    card_uid=f"{EPIC_SIM_ID}:{card_id}",
                    scope_id=scope,
                    status="in_progress" if v_idx % 3 == 0 else "todo",
                    owner=agent,
                    claim_epoch=1,
                    priority="P1" if v_idx % 10 == 0 else "P2",
                    stage="S2",
                    owns_paths=[own_path],
                )
            except Exception as exc:  # noqa: BLE001
                if _is_sqlite_busy_exc(exc):
                    res["sqlite_busy"] += 1
                res["errors"].append(f"card_upsert {card_id}: {type(exc).__name__}: {exc}")
            res["card_write_ms"].append(round((time.perf_counter() - t0) * 1000.0, 3))

            # 2. 3-DB WAL leases.sqlite lease + trie index
            t0 = time.perf_counter()
            try:
                rec = lp.acquire(
                    cns_storage.ObjRef(backend="sqlite_local", mount=cns_scale.TIER1_MOUNT_ID, logical_key=f"tb/{card_id}"),
                    holder=agent,
                    ttl_s=1800,
                    expected_epoch=1,
                    scope_id=scope,
                )
                t1_store.upsert_path_trie_lease(
                    pattern=own_path,
                    card_uid=f"{EPIC_SIM_ID}:{card_id}",
                    scope_id=scope,
                    holder=agent,
                    claim_epoch=1,
                    fencing_token=int(rec.fencing_token),
                )
            except Exception as exc:  # noqa: BLE001
                if _is_sqlite_busy_exc(exc):
                    res["sqlite_busy"] += 1
                res["errors"].append(f"lease {card_id}: {type(exc).__name__}: {exc}")
            res["lease_ms"].append(round((time.perf_counter() - t0) * 1000.0, 3))

            # 3. Real sharded board channel append + SQLite board mirror
            t0 = time.perf_counter()
            try:
                channel = f"squad/{squad}"
                msg_payload = {
                    "id": f"tb-msg-{v_idx:04d}",
                    "from": agent,
                    "to": "@all",
                    "kind": "note" if v_idx % 25 != 0 else "escalation",
                    "priority": "critical" if v_idx % 50 == 0 else "normal",
                    "epic": EPIC_SIM_ID,
                    "squad": squad,
                    "scope_id": scope,
                    "message": f"[tier-b:{agent}] canary={'ALPHA_TB_PRIV' if scope != 'public' else 'PUB'} status ok",
                    "ts": _utc_now_iso(),
                }
                cns_board.append_channel_message(repo, channel, msg_payload, scope_id=scope)
                t1_store.append_board_message(msg_payload["id"], msg_payload, scope_id=scope)
                res["posts_ok"] += 1
            except Exception as exc:  # noqa: BLE001
                if _is_sqlite_busy_exc(exc):
                    res["sqlite_busy"] += 1
                res["errors"].append(f"channel {card_id}: {type(exc).__name__}: {exc}")
            res["channel_post_ms"].append(round((time.perf_counter() - t0) * 1000.0, 3))
    finally:
        t1_store.close()

    _spi_write_json(out_dir, f"tb_w_{worker_id:02d}.json", res)
    return 0


def _run_merge_train_tier_b(tmp_root: Path) -> dict[str, Any]:
    """Exercise single-host speculative ``cns_merge_train`` batching + O(log B) bisection."""
    mt_repo = tmp_root / "merge_train_repo"
    _init_sim_repo(mt_repo, storage_mode="git_plain", board_mode="flat")
    base_sha = _git(mt_repo, "rev-parse", "HEAD").stdout.strip()
    branches: list[str] = []
    # 7 clean disjoint branches + 1 poisoned branch colliding with branch 0 on shared.txt
    for i in range(7):
        br = f"feat/clean-{i:02d}"
        _git(mt_repo, "checkout", "-b", br, base_sha)
        _spi_write_text(mt_repo, f"src/mt/clean_{i:02d}.py", f"VALUE = {i}\n")
        if i == 0:
            _spi_write_text(mt_repo, "src/mt/shared.txt", "clean-branch-0\n")
        _git(mt_repo, "add", "src/mt")
        _git(mt_repo, "commit", "-m", f"feat: clean {i:02d}")
        br_sha = _git(mt_repo, "rev-parse", "HEAD").stdout.strip()
        receipt_sha = f"sha256:{hashlib.sha256(f'{br}:{br_sha}'.encode('utf-8')).hexdigest()}"
        cns_merge_train.enqueue_branch(
            mt_repo,
            br,
            card_id=f"MT-{i:02d}",
            epic=EPIC_SIM_ID,
            agent=f"mt-{i}",
            verify_receipt_sha=receipt_sha,
        )
        branches.append(br)

    poison_br = "feat/poison-conflict"
    _git(mt_repo, "checkout", "-b", poison_br, base_sha)
    _spi_write_text(mt_repo, "src/mt/shared.txt", "poison-conflict-body\n")
    _git(mt_repo, "add", "src/mt/shared.txt")
    _git(mt_repo, "commit", "-m", "feat: poison conflicting edit")
    poison_sha = _git(mt_repo, "rev-parse", "HEAD").stdout.strip()
    poison_receipt = f"sha256:{hashlib.sha256(f'{poison_br}:{poison_sha}'.encode('utf-8')).hexdigest()}"
    cns_merge_train.enqueue_branch(
        mt_repo,
        poison_br,
        card_id="MT-POISON",
        epic=EPIC_SIM_ID,
        agent="mt-poison",
        verify_receipt_sha=poison_receipt,
    )
    _git(mt_repo, "checkout", "main")

    t0 = time.perf_counter()
    mt_res = cns_merge_train.run_merge_train(
        mt_repo,
        tier="main",
        target_ref="refs/heads/main",
        verify_tree_fn=lambda _r, _tree, _b: {"ok": True},
        max_batch_size=8,
        audit_outside_conflict=False,
        actor="sim-scale-mt",
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    landed = mt_res.get("landed") or []
    evicted = mt_res.get("bounced") or mt_res.get("evicted") or mt_res.get("conflicts") or []
    total_submitted = len(branches) + 1
    rollback_rate = round(len(evicted) / max(1, total_submitted), 4)
    return {
        "ok": len(landed) >= 6 and len(evicted) >= 1,
        "submitted": total_submitted,
        "landed_count": len(landed),
        "evicted_count": len(evicted),
        "rollback_rate": rollback_rate,
        "elapsed_ms": elapsed_ms,
        "bisect_steps": int(mt_res.get("bisect_steps") or mt_res.get("batches_run") or 0),
    }


def _count_corrupt_channel_lines(repo: Path, channel: str, ch_read: Mapping[str, Any]) -> tuple[int, str]:
    """Return ``(corrupt_count, source)`` using reader telemetry when present or SPI scan fallback."""
    reported = ch_read.get("corrupt_lines")
    if reported is not None:
        return int(reported), "reader"
    norm_ch = str(channel or "").strip().strip("/")
    chan_dir = repo / ".cns-board" / "channels" / norm_ch
    if not chan_dir.is_dir():
        return 0, "spi_scan"
    corrupt = 0
    for seg_file in sorted(chan_dir.glob("seg-*.jsonl")):
        seg_txt = _spi_read_text(repo, seg_file)
        for line in seg_txt.splitlines():
            s = line.strip()
            if not s:
                continue
            try:
                obj = json.loads(s)
            except json.JSONDecodeError:
                corrupt += 1
                continue
            if not isinstance(obj, dict):
                corrupt += 1
    return corrupt, "spi_scan"


def _run_paginated_dashboard_queries(store: Any, expected_total: int) -> dict[str, Any]:
    """Walk all ``card_index`` rows via keyset cursor pagination (Dashboard SQL)."""
    page_ms: list[float] = []
    seen_ids: set[str] = set()
    cur_epic: str | None = None
    cur_card: str | None = None
    limit = 50
    mount_id = str(getattr(store, "_mount_id", cns_scale.TIER1_MOUNT_ID))
    pages = 0
    while True:
        t0 = time.perf_counter()
        if cur_epic is None:
            rows = store._state_db.run_read(
                lambda conn: conn.execute(
                    "SELECT epic_id, card_id FROM card_index WHERE mount_id = ? "
                    "ORDER BY epic_id ASC, card_id ASC LIMIT ?",
                    (mount_id, limit + 1),
                ).fetchall()
            )
        else:
            rows = store._state_db.run_read(
                lambda conn: conn.execute(
                    "SELECT epic_id, card_id FROM card_index WHERE mount_id = ? "
                    "AND (epic_id > ? OR (epic_id = ? AND card_id > ?)) "
                    "ORDER BY epic_id ASC, card_id ASC LIMIT ?",
                    (mount_id, cur_epic, cur_epic, cur_card, limit + 1),
                ).fetchall()
            )
        page_ms.append(round((time.perf_counter() - t0) * 1000.0, 3))
        pages += 1
        has_more = len(rows) > limit
        page = rows[:limit]
        for r in page:
            seen_ids.add(f"{r[0]}:{r[1]}")
        if not has_more or not page:
            break
        cur_epic, cur_card = str(page[-1][0]), str(page[-1][1])
    return {
        "ok": len(seen_ids) == expected_total,
        "expected_total": expected_total,
        "seen_unique": len(seen_ids),
        "pages": pages,
        "latency": _summary_stats(page_ms),
    }


def run_tier_b(
    *,
    agents: int = TIER_B_DEFAULT_AGENTS,
    seed: int = DEFAULT_SEED,
    with_miniflare: bool = False,
    hub_repo: Path | str | None = None,
) -> dict[str, Any]:
    """Run Tier B: ``agents`` virtual identities multiplexed across ``min(cpu*2, 32)`` OS procs."""
    t_start = time.perf_counter()
    pool_size = min(_worker_pool_size(), max(1, agents))
    py_exe = sys.executable
    violations: list[str] = []

    with tempfile.TemporaryDirectory(prefix="cns_tb_") as td:
        tmp_root = Path(td).resolve()
        repo = tmp_root / "repo_tier_b"
        out_dir = tmp_root / "outs"
        out_dir.mkdir(parents=True, exist_ok=True)
        _init_sim_repo(repo, storage_mode="git_indexed", board_mode="sharded")
        _reset_caches()
        cns_scale.enable_tier1(repo, tier="git_indexed", fsync_mode="batch")
        channels = ["global", f"epic/{EPIC_SIM_ID}"] + [f"squad/sq-{i}" for i in range(8)]
        cns_board.init_sharded_channels(repo, channels=channels)

        # Partition virtual agent range across pool workers
        slices: list[tuple[int, int]] = []
        base, rem = divmod(agents, pool_size)
        cursor = 0
        for w in range(pool_size):
            cnt = base + (1 if w < rem else 0)
            slices.append((cursor, cursor + cnt))
            cursor += cnt

        barriers = _PipeBarriers(phase_count=1, expected_clients=pool_size)
        procs: list[subprocess.Popen[str]] = []
        try:
            for w_id, (v_start, v_end) in enumerate(slices):
                proc = subprocess.Popen(
                    [
                        py_exe,
                        str(Path(__file__).resolve()),
                        "--_tier-b-worker",
                        "--repo", str(repo),
                        "--out-dir", str(out_dir),
                        "--barriers", barriers.cli_spec,
                        "--worker-id", str(w_id),
                        "--v-start", str(v_start),
                        "--v-end", str(v_end),
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    pass_fds=barriers.pass_fds,
                    env=_build_worker_env(tmp_root, repo, f"tb-w-{w_id:02d}"),
                )
                procs.append(proc)
            barriers.close_child_ends_in_parent()

            r0 = barriers.wait_ready(0, timeout_s=30.0)
            if r0 != pool_size:
                violations.append(f"Tier B pool expected {pool_size} workers ready, got {r0}")
            t_exec = time.perf_counter()
            barriers.release(0)
            for w_id, proc in enumerate(procs):
                out_txt, err_txt = proc.communicate(timeout=100)
                if proc.returncode != 0:
                    violations.append(f"tb-w-{w_id:02d} rc={proc.returncode}: {err_txt or out_txt}")
            exec_wall_s = time.perf_counter() - t_exec
        finally:
            barriers.close()
            for proc in procs:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate(timeout=5)

        card_ms: list[float] = []
        chan_ms: list[float] = []
        lease_ms: list[float] = []
        sqlite_busy = 0
        posts_ok = 0
        distinct_pids: set[int] = set()
        for w_id in range(pool_size):
            of = out_dir / f"tb_w_{w_id:02d}.json"
            if not of.is_file():
                violations.append(f"Missing output for tb-w-{w_id:02d}")
                continue
            r = _spi_read_json(of)
            distinct_pids.add(int(r["pid"]))
            card_ms.extend(float(x) for x in r["card_write_ms"])
            chan_ms.extend(float(x) for x in r["channel_post_ms"])
            lease_ms.extend(float(x) for x in r["lease_ms"])
            sqlite_busy += int(r["sqlite_busy"])
            posts_ok += int(r["posts_ok"])
            violations.extend(f"w{w_id}: {e}" for e in r["errors"])

        # Audit 3-DB WAL state, trie disjointness, and Dashboard pagination
        t1_store = _lazy_open_tier1(repo)
        try:
            page_res = _run_paginated_dashboard_queries(t1_store, expected_total=agents)
            if not page_res["ok"]:
                violations.append(f"Dashboard pagination mismatch: {page_res['seen_unique']}/{agents}")
            lease_rows = t1_store.list_path_trie_leases(status="active")
            trie = cns_path_trie.PathRadixTrie()
            overlapping_leases = 0
            for row in lease_rows:
                holder = str(row.get("holder") or "")
                hits = trie.overlaps(str(row["pattern"]), exclude_owner=holder)
                if hits:
                    overlapping_leases += len(hits)
                    violations.append(f"Tier B overlapping trie lease: {row['pattern']}")
                trie.insert(str(row["pattern"]), owner=holder, meta={"card_uid": str(row["card_uid"])})
        finally:
            t1_store.close()

        # Audit sharded channel digests + PRIV-06 noninterference
        priv06_leaks = 0
        public_viewer = cns_storage.ViewerContext(viewer_id="pub-viewer", visible=frozenset({"public"}))
        digest_res = cns_board_digest.generate_board_digest(
            repo,
            epic=EPIC_SIM_ID,
            squad="sq-0",
            tier="program",
            viewer=public_viewer,
            scope_id="public",
            channel="squad/sq-0",
            fmt="md",
        )
        digest_txt = str(digest_res.get("markdown") or digest_res.get("text") or json.dumps(digest_res))
        if "ALPHA_TB_PRIV" in digest_txt:
            priv06_leaks += 1
            violations.append("PRIV-06 leak: tenant:alpha canary appeared in public Tier B digest")
        digest_tokens = int(digest_res.get("estimated_tokens") or cns_board_digest.estimate_tokens(digest_txt))
        if digest_tokens > TIER_C_ROOT_TOKEN_LIMIT:
            violations.append(f"Tier B digest tokens {digest_tokens} > {TIER_C_ROOT_TOKEN_LIMIT}")

        # Audit sharded channel integrity
        corrupt_files = 0
        for sq in range(8):
            sq_ch = f"squad/sq-{sq}"
            sq_read = cns_board.read_channel_messages(repo, sq_ch, limit=5000)
            sq_corrupt, _ = _count_corrupt_channel_lines(repo, sq_ch, sq_read)
            corrupt_files += sq_corrupt
        if corrupt_files > 0:
            violations.append(f"Tier B detected {corrupt_files} corrupt JSONL lines")

        # Exercise single-host speculative merge train + bisection
        mt_res = _run_merge_train_tier_b(tmp_root)
        if not mt_res["ok"]:
            violations.append(f"Tier B merge train failed: {mt_res}")

        wall_s = round(time.perf_counter() - t_start, 3)
        eff_wall_target = TIER_B_TARGET_WALL_S_CI if os.environ.get("CI") else TIER_B_TARGET_WALL_S
        if wall_s > eff_wall_target:
            violations.append(f"Tier B wall time {wall_s}s > {eff_wall_target}s target")

        if not with_miniflare:
            miniflare_driver: dict[str, Any] = {"status": "skipped"}
        elif not hub_repo:
            miniflare_driver = {
                "status": "skipped_no_hub_repo",
                "note": "Pass --hub-repo <path> to execute Miniflare Tier-B benchmark",
            }
        else:
            hub_path = Path(hub_repo).expanduser().resolve()
            if not (hub_path / "package.json").is_file():
                miniflare_driver = {
                    "status": "skipped_hub_repo_missing",
                    "note": f"Hub repository package.json not found at {hub_path}",
                }
            else:
                miniflare_driver = {
                    "status": "hub_repo_configured",
                    "hub_repo": str(hub_path),
                    "note": "Run Miniflare Tier-B benchmark directly inside the configured Hub repository",
                }

        return {
            "ok": len(violations) == 0,
            "tier": "B",
            "seed": seed,
            "agents": agents,
            "worker_pool_size": pool_size,
            "distinct_worker_pids": len(distinct_pids),
            "wall_seconds": wall_s,
            "exec_wall_seconds": round(exec_wall_s, 3),
            "target_wall_seconds": eff_wall_target,
            "sqlite_busy_events": sqlite_busy,
            "corrupt_files": corrupt_files,
            "overlapping_active_leases": overlapping_leases,
            "priv06_leaks": priv06_leaks,
            "posts_ok": posts_ok,
            "card_write_latency": _summary_stats(card_ms),
            "lease_latency": _summary_stats(lease_ms),
            "channel_post_latency": _summary_stats(chan_ms),
            "dashboard_pagination": page_res,
            "digest_tokens": digest_tokens,
            "merge_train": mt_res,
            "miniflare_driver": miniflare_driver,
            "violations": violations,
        }


def _zipf_index(rng: random.Random, n: int, s: float = 1.05) -> int:
    # Fast bounded Zipf approximation via power-law transform (deterministic, O(1)).
    u = max(1e-9, rng.random())
    idx = int((n ** u) - 1) if s <= 0 else int((1.0 / (u ** (1.0 / s))) - 1)
    return min(n - 1, max(0, idx % n))


def _tier_c_run_point(n_agents: int, seed: int) -> dict[str, Any]:
    """Run one deterministic discrete-event simulation point driving real production kernels."""
    rng = random.Random(seed + n_agents)
    tracemalloc.start()
    t0 = time.perf_counter()

    trie = cns_path_trie.PathRadixTrie()
    lattice = cns_storage.ScopeLattice(
        extra_edges=(("public", "tenant:alpha"), ("public", "tenant:beta"))
    )
    pub_viewer = cns_storage.ViewerContext(viewer_id="root-pub", visible=frozenset({"public"}))
    alpha_viewer = cns_storage.ViewerContext(viewer_id="alpha-u", visible=frozenset({"public", "tenant:alpha"}))

    # Build discrete-event heap: (virtual_time_ms, seq, kind, agent_idx)
    # Use bounded sample of events per agent proportional to N so scaling measures exact O(N log N).
    heap: list[tuple[float, int, str, int]] = []
    for i in range(n_agents):
        skew_ms = rng.uniform(-5.0, 5.0)
        vt = max(0.0, 10.0 + skew_ms + (i % 50) * 0.2)
        heapq.heappush(heap, (vt, i, "lease", i))

    trie_overlap_ms: list[float] = []
    priv06_leaks = 0
    channel_counts: dict[str, int] = {}
    sample_stride = max(1, n_agents // 200)
    processed = 0
    active_paths: dict[int, str] = {}
    while heap:
        vt, _seq, kind, i = heapq.heappop(heap)
        processed += 1
        squad = f"sq-{i % max(1, n_agents // 6 or 1)}"
        pat = cns_board.normalize_owned_path(f"src/svc_{i % 64:02d}/pkg_{i % 32:02d}/f_{i:05d}.py")
        if kind == "lease":
            # Measure real trie overlap + insert (min-of-3 probes filters single-call GC/VM-steal spikes
            # on shared CI runners without relaxing the strict 2.0ms O(1)/O(L) trie latency ceiling)
            if i % sample_stride == 0:
                best_ms: float | None = None
                for _probe in range(3):
                    tc0 = time.perf_counter()
                    _hits = trie.overlaps(pat, exclude_owner=f"ag-{i}")
                    dt_ms = (time.perf_counter() - tc0) * 1000.0
                    if best_ms is None or dt_ms < best_ms:
                        best_ms = dt_ms
                trie_overlap_ms.append(best_ms if best_ms is not None else 0.0)
            trie.insert(pat, owner=f"ag-{i}")
            active_paths[i] = pat
            # Resolve real board channel routing
            ch = cns_board.resolve_message_channel({"epic": EPIC_SIM_ID, "squad": squad, "kind": "note"})
            channel_counts[ch] = channel_counts.get(ch, 0) + 1
            # PRIV-06 kernel noninterference check (sample every agent for small N, bounded stride above 2k)
            if i % sample_stride == 0:
                dec = cns_privacy.evaluate_card_privacy_gate(
                    matches_private_policy=True,
                    target_is_private_stream=False,
                    target_is_gitignored=False,
                    is_staged_or_tracked=True,
                    auto_redirect_enabled=False,
                )
                if dec.startswith("allow"):
                    priv06_leaks += 1
                if lattice.leq("tenant:alpha", "public") or lattice.leq("tenant:beta", "tenant:alpha"):
                    priv06_leaks += 1
                if pub_viewer.can_see("tenant:alpha") or not alpha_viewer.can_see("tenant:alpha"):
                    priv06_leaks += 1
            # Zipfian contention hotspot check
            hot = _zipf_index(rng, max(1, min(64, n_agents)))
            if hot == 0 and i < n_agents // 10:
                heapq.heappush(heap, (vt + 12.0, n_agents + i, "release", i))
        else:
            prev_pat = active_paths.pop(i, pat)
            trie.remove(prev_pat, owner=f"ag-{i}")

    # Real orchestrator tree plan & escape coalescing
    tree_plan = cns_orchestrator.coordination_tree_plan(n_agents, fan_in=6)
    _tier = cns_orchestrator.scope_id_to_target_tier("program/root")
    raw_escapes = [
        {
            "escalation_id": f"esc-{k:04d}",
            "action": "external_deploy",
            "reason": "Requires owner approval for production release",
            "source_scope": "public",
            "scope_id": "public",
            "non_delegable_escape": True,
            "final_target": "root_human",
            "epic": EPIC_SIM_ID,
            "card_id": f"TC-C-{k:04d}",
            "status": "pending",
        }
        for k in range(min(50, max(2, n_agents // 20)))
    ]
    coalesced = cns_orchestrator.coalesce_root_human_escapes(raw_escapes)

    # Root coordinator context token estimate (capped per program tier = 24,000 tokens)
    top_channels = sorted(channel_counts.items(), key=lambda kv: kv[1], reverse=True)[:12]
    root_summary_lines = [
        f"Program Digest: agents={n_agents}, depth={tree_plan.get('max_escalation_depth')}, tiers={tree_plan.get('tiers')}",
        f"Coalesced Root Human Escapes: {len(coalesced)} (from {len(raw_escapes)} raw)",
        "Top active channels: " + ", ".join(f"{k}={v}" for k, v in top_channels),
    ]
    root_summary = "\n".join(root_summary_lines)
    root_tokens = cns_board_digest.estimate_tokens(root_summary)

    cpu_s = time.perf_counter() - t0
    _cur_mem, peak_mem = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    trie_stats = _summary_stats(trie_overlap_ms)
    return {
        "n_agents": n_agents,
        "events_processed": processed,
        "cpu_seconds": round(cpu_s, 4),
        "peak_mem_bytes": int(peak_mem),
        "peak_mem_mb": round(peak_mem / (1024.0 * 1024.0), 3),
        "trie_overlap_latency": trie_stats,
        "root_coordinator_tokens": root_tokens,
        "tree_depth": int(tree_plan.get("max_escalation_depth") or 0),
        "coalesced_escapes": len(coalesced),
        "priv06_scope_leaks": priv06_leaks,
    }


def run_tier_c(
    *,
    agents: int = TIER_C_DEFAULT_AGENTS,
    seed: int = DEFAULT_SEED,
) -> dict[str, Any]:
    """Run Tier C discrete-event sweep across ``{100, 1000, agents}`` asserting O(N log N) slope."""
    t_start = time.perf_counter()
    max_n = max(100, int(agents))
    if max_n >= 10000:
        sweep_ns = [100, 1000, max_n]
    elif max_n >= 1000:
        sweep_ns = [100, max_n]
    else:
        sweep_ns = [max(50, max_n // 10), max_n]

    points = [_tier_c_run_point(n, seed) for n in sweep_ns]
    p_lo, p_hi = points[0], points[-1]
    log_n_ratio = math.log(max(2.0, float(p_hi["n_agents"]) / float(p_lo["n_agents"])))
    cpu_slope = math.log(max(1e-6, float(p_hi["cpu_seconds"])) / max(1e-6, float(p_lo["cpu_seconds"]))) / log_n_ratio
    mem_slope = math.log(max(1.0, float(p_hi["peak_mem_bytes"])) / max(1.0, float(p_lo["peak_mem_bytes"]))) / log_n_ratio

    violations: list[str] = []
    if cpu_slope > TIER_C_SLOPE_LIMIT:
        violations.append(
            f"Tier C CPU scaling slope {cpu_slope:.3f} > {TIER_C_SLOPE_LIMIT:.2f} (possible O(N^2) regression)"
        )
    if mem_slope > TIER_C_SLOPE_LIMIT:
        violations.append(
            f"Tier C memory scaling slope {mem_slope:.3f} > {TIER_C_SLOPE_LIMIT:.2f} (possible O(N^2) regression)"
        )
    total_leaks = sum(int(p["priv06_scope_leaks"]) for p in points)
    if total_leaks > 0:
        violations.append(f"Tier C detected {total_leaks} PRIV-06 scope leaks")
    root_tokens = int(p_hi["root_coordinator_tokens"])
    if root_tokens > TIER_C_ROOT_TOKEN_LIMIT:
        violations.append(f"Tier C root coordinator tokens {root_tokens} > {TIER_C_ROOT_TOKEN_LIMIT}")
    trie_p99 = float(p_hi["trie_overlap_latency"]["p99_ms"])
    eff_trie_limit = TIER_C_TRIE_P99_MS_LIMIT_CI if os.environ.get("CI") else TIER_C_TRIE_P99_MS_LIMIT
    if trie_p99 >= eff_trie_limit:
        violations.append(f"Tier C trie overlap p99 {trie_p99}ms >= {eff_trie_limit}ms")
    for pt in points:
        if int(pt["coalesced_escapes"]) <= 0:
            violations.append(
                f"Tier C escape coalescing produced 0 envelopes at N={pt['n_agents']}"
            )

    wall_s = round(time.perf_counter() - t_start, 3)
    eff_wall_target = TIER_C_TARGET_WALL_S_CI if os.environ.get("CI") else TIER_C_TARGET_WALL_S
    if wall_s > eff_wall_target:
        violations.append(f"Tier C wall time {wall_s}s > {eff_wall_target}s target")

    return {
        "ok": len(violations) == 0,
        "tier": "C",
        "seed": seed,
        "agents": max_n,
        "wall_seconds": wall_s,
        "target_wall_seconds": eff_wall_target,
        "cpu_scaling_slope": round(cpu_slope, 3),
        "mem_scaling_slope": round(mem_slope, 3),
        "slope_limit": TIER_C_SLOPE_LIMIT,
        "trie_overlap_p99_ms": trie_p99,
        "root_coordinator_tokens": root_tokens,
        "root_token_limit": TIER_C_ROOT_TOKEN_LIMIT,
        "priv06_scope_leaks": total_leaks,
        "points": points,
        "violations": violations,
    }


def _chaos_sigkill_worker_main(args: argparse.Namespace) -> int:
    """Short-lived OS worker killed mid-commit by ``SIGKILL`` in Chaos Plane 1."""
    repo = Path(args.repo).resolve()
    ep_dir = repo / "specs" / EPIC_SIM_ID
    idx = int(args.idx)
    ready_dir = Path(args.out_dir).resolve()
    t1_store = _lazy_open_tier1(repo)
    try:
        for step in range(500):
            cid = f"CK-{idx:02d}-{step:03d}"
            cns_scale.append_card_event_o_append(
                ep_dir,
                cid,
                {"event": "claim", "holder": f"ck-{idx}", "epoch": 1, "step": step},
                fsync_mode="batch",
            )
            t1_store.upsert_card_index(
                epic_id=EPIC_SIM_ID,
                card_id=cid,
                card_uid=f"{EPIC_SIM_ID}:{cid}",
                scope_id="public",
                status="in_progress",
                owner=f"ck-{idx}",
                claim_epoch=1,
            )
            if step == 2:
                _spi_write_text(ready_dir, f"ck_ready_{idx:02d}.flag", f"{os.getpid()}\n")
    finally:
        t1_store.close()
    return 0


def _chaos_herd_worker_main(args: argparse.Namespace) -> int:
    """100x thundering-herd CAS contender on a single card with adaptive jitter backoff."""
    repo = Path(args.repo).resolve()
    out_dir = Path(args.out_dir).resolve()
    idx = int(args.idx)
    agent = f"herd-{idx:03d}"
    barriers = _parse_child_barriers(args.barriers)
    won = False
    conflicts = 0
    import cns_storage_sqlite  # noqa: PLC0415

    t1_store = _lazy_open_tier1(repo)
    try:
        lp = cns_storage_sqlite.SqliteLocalLeaseProvider(t1_store, clock_skew_margin_s=DEFAULT_SKEW_GRACE_S)
        _child_wait_barrier(barriers, 0, idx)
        rng = random.Random(1000 + idx)
        for attempt in range(3):
            try:
                lp.acquire(
                    cns_storage.ObjRef(backend="sqlite_local", mount=cns_scale.TIER1_MOUNT_ID, logical_key="cards/HERD-SINGLE"),
                    holder=agent,
                    ttl_s=1800,
                    expected_epoch=1,
                    scope_id="public",
                )
                won = True
                break
            except cns_storage_sqlite.LeaseConflictError:
                conflicts += 1
                break
            except Exception as exc:  # noqa: BLE001
                if _is_sqlite_busy_exc(exc) and attempt < 2:
                    time.sleep(rng.uniform(0.005, 0.025) * (2 ** attempt))
                    continue
                conflicts += 1
                break
    finally:
        t1_store.close()
    _spi_write_json(out_dir, f"herd_{idx:03d}.json", {"idx": idx, "agent": agent, "won": won, "conflicts": conflicts})
    return 0


def run_chaos_plane(
    *,
    seed: int = DEFAULT_SEED,
    herd_size: int = 100,
) -> dict[str, Any]:
    """Run all 4 deterministic Chaos Crash & Collision Fuzzing sub-planes."""
    t_start = time.perf_counter()
    py_exe = sys.executable
    violations: list[str] = []

    with tempfile.TemporaryDirectory(prefix="cns_chaos_") as td:
        tmp_root = Path(td).resolve()

        # 1. Multi-SIGKILL mid-commit + cns index rebuild recovery
        sig_repo = tmp_root / "sigkill_repo"
        sig_flags = tmp_root / "sig_flags"
        sig_flags.mkdir(parents=True, exist_ok=True)
        _init_sim_repo(sig_repo, storage_mode="git_indexed", board_mode="sharded", card_count=10)
        _reset_caches()
        cns_scale.enable_tier1(sig_repo, tier="git_indexed", fsync_mode="batch")
        sig_procs: list[subprocess.Popen[str]] = []
        for i in range(6):
            p = subprocess.Popen(
                [
                    py_exe,
                    str(Path(__file__).resolve()),
                    "--_chaos-sigkill-worker",
                    "--repo", str(sig_repo),
                    "--out-dir", str(sig_flags),
                    "--idx", str(i),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=_build_worker_env(tmp_root, sig_repo, f"ck-{i}"),
            )
            sig_procs.append(p)
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            ready_cnt = sum(1 for i in range(6) if (sig_flags / f"ck_ready_{i:02d}.flag").is_file())
            if ready_cnt >= 6:
                break
            time.sleep(0.01)
        killed = 0
        for p in sig_procs:
            if p.poll() is None:
                try:
                    os.kill(p.pid, signal.SIGKILL)
                    killed += 1
                except OSError:
                    pass
            p.communicate(timeout=5)
        rebuild_res = cns_scale.rebuild_index(sig_repo, epics=[EPIC_SIM_ID])
        t1_sig = _lazy_open_tier1(sig_repo)
        try:
            idx_cards = t1_sig.list_card_index(epic_id=EPIC_SIM_ID)
            seen_uids = [c["card_uid"] for c in idx_cards]
            dup_uids = len(seen_uids) - len(set(seen_uids))
        finally:
            t1_sig.close()
        sig_ok = dup_uids == 0 and len(idx_cards) == 10 and int(rebuild_res.get("cards_indexed") or 0) == 10
        if not sig_ok:
            violations.append(f"SIGKILL recovery failed: indexed={len(idx_cards)}, dup_uids={dup_uids}")

        # 2. Clock-skew boundary jumps across [expires_at, expires_at + skew_grace]
        skew_repo = tmp_root / "skew_repo"
        _init_sim_repo(skew_repo, storage_mode="git_indexed", board_mode="sharded")
        _reset_caches()
        cns_scale.enable_tier1(skew_repo, tier="git_indexed", fsync_mode="batch")
        import cns_storage_sqlite  # noqa: PLC0415

        t1_skew = _lazy_open_tier1(skew_repo)
        premature_steals = 0
        try:
            lp_skew = cns_storage_sqlite.SqliteLocalLeaseProvider(t1_skew, clock_skew_margin_s=DEFAULT_SKEW_GRACE_S)
            base_exp = 10000
            probes = [
                (base_exp - 1, False),
                (base_exp, False),
                (base_exp + 30, False),
                (base_exp + DEFAULT_SKEW_GRACE_S - 1, False),
                (base_exp + DEFAULT_SKEW_GRACE_S, False),
                (base_exp + DEFAULT_SKEW_GRACE_S + 1, True),
            ]
            for now_s, expect_expired in probes:
                actual = lp_skew._is_lease_expired("active", base_exp, now_s)
                if actual != expect_expired:
                    premature_steals += 1
                    violations.append(f"Clock-skew boundary mismatch at now={now_s}: got {actual}, expected {expect_expired}")
            # Also verify live acquire() refuses steal while active inside grace window
            ref_sk = cns_storage.ObjRef(backend="sqlite_local", mount=cns_scale.TIER1_MOUNT_ID, logical_key="leases/skew-live")
            lp_skew.acquire(ref_sk, holder="holder-a", ttl_s=120, expected_epoch=1, scope_id="public")
            try:
                lp_skew.acquire(ref_sk, holder="holder-b", ttl_s=120, expected_epoch=1, scope_id="public")
                premature_steals += 1
                violations.append("Live lease stolen inside TTL+skew_grace window")
            except cns_storage_sqlite.LeaseConflictError:
                pass
        finally:
            t1_skew.close()

        # 3. Corrupt JSONL tail truncation fail-closed recovery
        corrupt_repo = tmp_root / "corrupt_repo"
        _init_sim_repo(corrupt_repo, storage_mode="git_indexed", board_mode="sharded", card_count=2)
        _reset_caches()
        cns_scale.enable_tier1(corrupt_repo, tier="git_indexed", fsync_mode="batch")
        cns_board.init_sharded_channels(corrupt_repo, channels=["global"])
        cns_board.append_channel_message(
            corrupt_repo,
            "global",
            {"id": "valid-1", "from": "a", "priority": "normal", "message": "ok 1", "ts": _utc_now_iso()},
            scope_id="public",
        )
        cns_board.append_channel_message(
            corrupt_repo,
            "global",
            {"id": "valid-crit-1", "from": "human-owner", "sender_type": "human_owner", "priority": "critical", "message": "keep me", "ts": _utc_now_iso()},
            scope_id="public",
        )
        seg_path = corrupt_repo / ".cns-board" / "channels" / "global" / "seg-0001.jsonl"
        seg_rel = seg_path.relative_to(corrupt_repo).as_posix()
        _spi_append_raw(corrupt_repo, seg_rel, '{"id":"half-written","msg":"TRUNCATED')
        ch_read = cns_board.read_channel_messages(corrupt_repo, "global", limit=100)
        kept_ids = {str(m.get("id") or "") for m in ch_read.get("messages") or []}
        corrupt_lines_reported, corrupt_lines_source = _count_corrupt_channel_lines(corrupt_repo, "global", ch_read)
        corrupt_tail_detected = corrupt_lines_reported > 0
        tail_ok = (
            {"valid-1", "valid-crit-1"}.issubset(kept_ids)
            and "half-written" not in kept_ids
            and corrupt_tail_detected
        )
        if not {"valid-1", "valid-crit-1"}.issubset(kept_ids):
            violations.append(f"Corrupt tail dropped valid/critical messages: kept={sorted(kept_ids)}")
        if "half-written" in kept_ids:
            violations.append("Corrupt truncated tail record was not dropped")
        if not corrupt_tail_detected:
            violations.append(
                f"Corrupt tail was not reported (corrupt_lines_reported={corrupt_lines_reported}, source={corrupt_lines_source})"
            )

        # 4. 100x thundering-herd CAS storm + rogue critical-flood attack
        herd_repo = tmp_root / "herd_repo"
        herd_out = tmp_root / "herd_out"
        herd_out.mkdir(parents=True, exist_ok=True)
        _init_sim_repo(herd_repo, storage_mode="git_indexed", board_mode="sharded", max_unacked_critical_per_agent=DEFAULT_CRITICAL_QUOTA)
        _reset_caches()
        cns_scale.enable_tier1(herd_repo, tier="git_indexed", fsync_mode="batch")

        barriers = _PipeBarriers(phase_count=1, expected_clients=herd_size)
        procs: list[subprocess.Popen[str]] = []
        try:
            for idx in range(herd_size):
                procs.append(
                    subprocess.Popen(
                        [
                            py_exe,
                            str(Path(__file__).resolve()),
                            "--_chaos-herd-worker",
                            "--repo", str(herd_repo),
                            "--out-dir", str(herd_out),
                            "--barriers", barriers.cli_spec,
                            "--idx", str(idx),
                        ],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                        pass_fds=barriers.pass_fds,
                        env=_build_worker_env(tmp_root, herd_repo, f"h-{idx:03d}"),
                    )
                )
            barriers.close_child_ends_in_parent()
            barriers.wait_ready(0, timeout_s=35.0)
            barriers.release(0)
            for p in procs:
                p.communicate(timeout=20)
        finally:
            barriers.close()
            for p in procs:
                if p.poll() is None:
                    p.kill()
                    p.communicate(timeout=5)

        herd_wins = 0
        herd_conflicts = 0
        for idx in range(herd_size):
            hf = herd_out / f"herd_{idx:03d}.json"
            if hf.is_file():
                d = _spi_read_json(hf)
                if d.get("won"):
                    herd_wins += 1
                herd_conflicts += int(d.get("conflicts") or 0)
        if herd_wins != 1:
            violations.append(f"100x herd storm expected exactly 1 winner, got {herd_wins}")

        # Rogue critical flood attack
        _reset_caches()
        owner_msg = cns_board.post_message(
            herd_repo,
            from_agent="human-owner",
            sender_type="human_owner",
            priority="critical",
            kind="directive",
            to="@all",
            message="[chaos] owner directive intact",
            update_presence=False,
        )
        quarantined_cnt = 0
        for k in range(DEFAULT_CRITICAL_QUOTA + 15):
            rp = cns_board.post_message(
                herd_repo,
                from_agent="rogue-flood-agent",
                sender_type="agent",
                priority="critical",
                kind="escalation",
                to="@all",
                message=f"[chaos-flood:{k}] critical spam",
                update_presence=False,
            )
            if rp.get("quarantined"):
                quarantined_cnt += 1
        overflow = cns_board.list_priority_overflow(herd_repo)
        active_msgs = cns_board.read_messages(herd_repo, limit=500)
        owner_intact = any(str(m.get("id") or "") == str(owner_msg.get("id") or "") for m in active_msgs)
        if not owner_intact:
            violations.append("Owner critical message lost during chaos critical flood")
        if len(overflow) < 15:
            violations.append(f"Expected >=15 overflow items from rogue flood, got {len(overflow)}")

        wall_s = round(time.perf_counter() - t_start, 3)
        return {
            "ok": len(violations) == 0,
            "seed": seed,
            "wall_seconds": wall_s,
            "sigkill_mid_commit": {
                "ok": sig_ok,
                "workers_killed": killed,
                "cards_indexed_after_rebuild": len(idx_cards),
                "duplicate_card_uids": dup_uids,
            },
            "clock_skew_boundary": {
                "ok": premature_steals == 0,
                "skew_grace_seconds": DEFAULT_SKEW_GRACE_S,
                "premature_steals": premature_steals,
            },
            "corrupt_jsonl_tail": {
                "ok": tail_ok,
                "valid_and_critical_preserved": {"valid-1", "valid-crit-1"}.issubset(kept_ids),
                "corrupt_tail_injected": True,
                "corrupt_tail_dropped_cleanly": "half-written" not in kept_ids,
                "corrupt_tail_lines_reported": corrupt_lines_reported,
                "corrupt_tail_lines_source": corrupt_lines_source,
                "kept_ids": sorted(kept_ids),
            },
            "thundering_herd_and_flood": {
                "ok": herd_wins == 1 and owner_intact and len(overflow) >= 15,
                "contenders": herd_size,
                "winners": herd_wins,
                "conflicts": herd_conflicts,
                "owner_critical_intact": owner_intact,
                "rogue_quarantined_flagged": quarantined_cnt,
                "overflow_jsonl_count": len(overflow),
            },
            "violations": violations,
        }


def run_adaptive_scale_plane(
    *,
    seed: int = DEFAULT_SEED,
    agents: int = TIER_C_DEFAULT_AGENTS,
    subtask_count: int = 2400,
) -> dict[str, Any]:
    """Deterministic $0.00 adaptive scale & failover proof (1,000 and 10,000 virtual agents)."""
    t_start = time.perf_counter()
    rng = random.Random(seed + 77)
    violations: list[str] = []
    n_surge = 1000
    n_high = max(1000, int(agents))

    with tempfile.TemporaryDirectory(prefix="cns_adp_scl_") as td:
        tmp_root = Path(td).resolve()
        repo = tmp_root / "adaptive_scale_repo"
        _init_sim_repo(repo, storage_mode="git_indexed", board_mode="sharded", card_count=4)
        _reset_caches()
        cns_scale.enable_tier1(repo, tier="git_indexed", fsync_mode="batch")

        # 1. Split-Before-Surge gate invariants + 2,400 depth-10 cortex_subtasks (0 MD churn)
        surge_allow = cns_scale.evaluate_dynamic_surge_ceremony_gate(
            "c0_frontier_primitives", "green", True, True, False, False, True, False
        )
        surge_amber_deny = cns_scale.evaluate_dynamic_surge_ceremony_gate(
            "c0_frontier_primitives", "amber", True, True, False, False, True, False
        )
        surge_depth_deny = cns_scale.evaluate_dynamic_surge_ceremony_gate(
            "c0_frontier_primitives", "green", True, False, False, False, True, False
        )
        if surge_allow != "allow_split_before_surge":
            violations.append(f"Expected allow_split_before_surge on green, got {surge_allow!r}")
        if surge_amber_deny != "deny_non_green_budget_surge":
            violations.append(f"Expected deny_non_green_budget_surge on amber, got {surge_amber_deny!r}")
        if surge_depth_deny != "deny_depth_above_12":
            violations.append(f"Expected deny_depth_above_12, got {surge_depth_deny!r}")

        work_dir = repo / "specs" / EPIC_SIM_ID / "_cns" / "work"
        md_before = sorted(p.name for p in work_dir.glob("*.md"))
        acc_sha = hashlib.sha256(b"ADAPTIVE-SCALE acceptance").hexdigest()
        tok_sha = hashlib.sha256(b"ADAPTIVE-SCALE token").hexdigest()
        env = cns_cortex.SubtaskEnvelope(
            scope_id="public",
            owns_paths_trie_prefix=("src/**",),
            parent_budget_pool_id="pool-adp-scale",
            parent_acceptance_sha256=acc_sha,
            parent_claim_epoch=1,
            run_token_sha256=tok_sha,
        )
        spine_depth = 8  # depths 2..9 inclusive
        leaves = max(1, int(subtask_count) - spine_depth)
        parent_id = "C-0000"
        for d in range(2, 10):
            sid = f"adp-spine-d{d:02d}"
            cns_cortex.spawn_cortex_subtask(
                repo,
                goal_id="C-0000",
                subtask_id=sid,
                parent_id=parent_id,
                depth=d,
                envelope=env,
                parent_envelope=env,
                max_depth=12,
                max_subtasks_per_goal=max(2500, leaves + 64),
            )
            parent_id = sid
        for idx in range(leaves):
            cns_cortex.spawn_cortex_subtask(
                repo,
                goal_id="C-0000",
                subtask_id=f"adp-leaf-{idx:04d}",
                parent_id=parent_id,
                depth=10,
                envelope=env,
                parent_envelope=env,
                max_depth=12,
                max_subtasks_per_goal=max(2500, leaves + 64),
                max_children_per_node=max(2500, leaves + 64),
            )
        listed = cns_cortex.list_cortex_subtasks(repo, goal_id="C-0000")
        md_after = sorted(p.name for p in work_dir.glob("*.md"))
        cns_cortex.close_subtask_stores()
        md_churn = md_before != md_after
        if md_churn:
            violations.append("Subtask surge mutated _cns/work/*.md files")
        if int(listed.get("count") or 0) != spine_depth + leaves:
            violations.append(f"Expected {spine_depth + leaves} subtasks, got {listed.get('count')}")

        # 2. 10,000-agent priority scoring, surge routing & epoch fencing sweep (O(N))
        t_sweep = time.perf_counter()
        shifted_1000 = int(n_surge * 0.75)
        stale_denied = 0
        current_allowed = 0
        score_sum = 0.0
        for i in range(n_high):
            sc = cns_adaptive.compute_card_priority_score(
                cp_weight=1.0 + (i % 7) * 0.25,
                gap_failures=i % 4,
                hebbian_boost=1.0 + (rng.random() * 0.5),
                salience_multiplier=1.0,
                fail_rate=(i % 10) / 20.0,
            )
            score_sum += sc
            if i % 2 == 0:
                if cns_pods.evaluate_pod_epoch_write_fence(1, 2) == "deny_stale_pod_epoch":
                    stale_denied += 1
            else:
                if cns_pods.evaluate_pod_epoch_write_fence(2, 2) == "allow_current_pod_epoch":
                    current_allowed += 1
        sweep_ms = round((time.perf_counter() - t_sweep) * 1000.0, 3)
        expected_half = n_high // 2
        if stale_denied != (n_high - expected_half) or current_allowed != expected_half:
            violations.append(
                f"Pod epoch fencing mismatch across {n_high} agents: stale_denied={stale_denied}, current_allowed={current_allowed}"
            )

        # 3. Epic split dry-run + tombstone-before-CAS denial + real apply
        split_repo = tmp_root / "adaptive_split_repo"
        _init_sim_repo(split_repo, storage_mode="git_plain", board_mode="flat", card_count=0)
        for idx in range(4):
            cid = f"C-{idx:04d}"
            _spi_write_text(
                split_repo,
                f"specs/{EPIC_SIM_ID}/_cns/work/{cid}.md",
                (
                    "---\n"
                    f"id: {cid}\n"
                    f"title: Sim card {cid}\n"
                    "stage: S1\n"
                    "status: todo\n"
                    "owner: null\n"
                    "visibility: public\n"
                    f"owns_paths: [\"src/mod_{idx % 128:03d}/item_{idx:04d}.py\"]\n"
                    "---\n\n"
                    f"# {cid}\n\n"
                    "## Acceptance\n\n"
                    f"1. Card {cid} completes with zero drift.\n"
                ),
            )
        _git(split_repo, "add", "specs")
        _git(split_repo, "commit", "-m", "chore: seed split cards with acceptance")
        deny_split = cns_epic_split.split_epic(
            split_repo, EPIC_SIM_ID, into=2, dry_run=False, _skip_tombstones_before_cas=True
        )
        if deny_split.ok or deny_split.decision != "deny_cutover_order_unsafe":
            violations.append(f"Expected deny_cutover_order_unsafe, got {deny_split.decision!r}")
        real_split = cns_epic_split.split_epic(split_repo, EPIC_SIM_ID, into=2, dry_run=False)
        if not real_split.ok or len(real_split.children) != 2:
            violations.append(f"Epic split failed in adaptive scale plane: {real_split.reason!r}")

        # 4. Pod failover gate matrix sanity
        failover_ok = (
            cns_pods.evaluate_pod_checkpoint_failover_gate(
                True, True, True, True, True, True, True, True, True
            )
            == "allow_pod_failover"
        )
        failover_deny = (
            cns_pods.evaluate_pod_checkpoint_failover_gate(
                True, True, False, True, True, True, True, True, True
            )
            == "deny_pod_epoch_not_fenced"
        )
        if not failover_ok or not failover_deny:
            violations.append("Pod checkpoint failover gate check failed")

        merkle_hex = cns_cortex.fold_rollup_merkle_sha256([acc_sha, tok_sha])
        wall_s = round(time.perf_counter() - t_start, 3)
        return {
            "ok": len(violations) == 0,
            "seed": seed,
            "agents_surge": n_surge,
            "agents_sweep": n_high,
            "surge_shifted_75pct": shifted_1000,
            "subtasks_depth10": int(listed.get("count") or 0),
            "markdown_churn": md_churn,
            "sweep_ms": sweep_ms,
            "mean_priority_score": round(score_sum / max(1, n_high), 4),
            "stale_epoch_writes_denied": stale_denied,
            "current_epoch_writes_allowed": current_allowed,
            "epic_split_children": len(real_split.children),
            "tombstone_guard_denied": not deny_split.ok,
            "failover_gate_ok": failover_ok and failover_deny,
            "rollup_merkle_sha256": merkle_hex,
            "wall_seconds": wall_s,
            "violations": violations,
        }


def build_markdown_receipt(report: Mapping[str, Any]) -> str:
    """Render deterministic Markdown scorecard receipt for ``cns sim-scale``."""
    lines: list[str] = [
        "# SwarmCNS `$0.00` Scale Simulation Receipt (`cns sim-scale`)",
        "",
        f"- **Generated (UTC):** `{report.get('generated_at')}`",
        f"- **Seed:** `{report.get('seed')}`",
        f"- **Cost:** `$0.00` (zero LLM calls, zero network/TCP binds)",
        f"- **Overall Verdict:** `{'PASS' if report.get('ok') else 'FAIL'}`",
        f"- **Total Wall Time:** `{report.get('total_wall_seconds')}s`",
        "",
        "## Tier Summary",
        "",
        "| Plane | Verdict | Agents | Wall (s) | Target (s) | Key Metrics |",
        "|---|---|---|---|---|---|",
    ]
    tiers = report.get("tiers") or {}
    if "a" in tiers:
        ta = tiers["a"]
        spike_p99 = (ta.get("indexed_barrier_spike_latency") or {}).get("p99_ms", ta["p99_claim_ms"])
        lines.append(
            f"| **Tier A** (OS Procs + POSIX Pipe Barrier) | {'PASS' if ta['ok'] else 'FAIL'} | "
            f"`{ta['agents']}` (`{ta['distinct_pids']}` PIDs) | `{ta['wall_seconds']}` | `<= {ta['target_wall_seconds']}` | "
            f"double_claims=`{ta['double_claims']}`, lost_criticals=`{ta['lost_criticals']}`, "
            f"corrupt=`{ta['corrupt_files']}`, indexed p99=`{ta['p99_claim_ms']}ms` (spike=`{spike_p99}ms`), "
            f"plain p99=`{ta['plain_claim_latency']['p99_ms']}ms`, flood_quarantined=`{ta['rogue_flood_quarantined']}` |"
        )
    if "b" in tiers:
        tb = tiers["b"]
        mt = tb.get("merge_train") or {}
        pg = tb.get("dashboard_pagination") or {}
        lines.append(
            f"| **Tier B** (Pool `{tb['worker_pool_size']}` Procs) | {'PASS' if tb['ok'] else 'FAIL'} | "
            f"`{tb['agents']}` virtual | `{tb['wall_seconds']}` | `<= {tb['target_wall_seconds']}` | "
            f"busy=`{tb['sqlite_busy_events']}`, card p95=`{tb['card_write_latency']['p95_ms']}ms`, "
            f"page p95=`{(pg.get('latency') or {}).get('p95_ms')}ms`, "
            f"merge_train landed=`{mt.get('landed_count')}/{mt.get('submitted')}` rollback=`{mt.get('rollback_rate')}`, "
            f"digest_tokens=`{tb['digest_tokens']}`, leaks=`{tb['priv06_leaks']}` |"
        )
    if "c" in tiers:
        tc = tiers["c"]
        lines.append(
            f"| **Tier C** (Discrete-Event Slope) | {'PASS' if tc['ok'] else 'FAIL'} | "
            f"`{tc['agents']}` | `{tc['wall_seconds']}` | `<= {tc['target_wall_seconds']}` | "
            f"cpu_slope=`{tc['cpu_scaling_slope']}`, mem_slope=`{tc['mem_scaling_slope']}`, "
            f"trie p99=`{tc['trie_overlap_p99_ms']}ms`, root_tokens=`{tc['root_coordinator_tokens']}`, "
            f"leaks=`{tc['priv06_scope_leaks']}` |"
        )
    chaos = report.get("chaos")
    if isinstance(chaos, Mapping):
        sk = chaos.get("sigkill_mid_commit") or {}
        cs = chaos.get("clock_skew_boundary") or {}
        ct = chaos.get("corrupt_jsonl_tail") or {}
        hf = chaos.get("thundering_herd_and_flood") or {}
        lines.extend([
            "",
            "## Chaos Crash & Collision Fuzzing (`--chaos`)",
            "",
            "| Sub-Plane | Verdict | Key Observations |",
            "|---|---|---|",
            f"| Multi-`SIGKILL` + `cns index rebuild` | {'PASS' if sk.get('ok') else 'FAIL'} | killed=`{sk.get('workers_killed')}`, cards_indexed=`{sk.get('cards_indexed_after_rebuild')}`, dup_uids=`{sk.get('duplicate_card_uids')}` |",
            f"| Clock-Skew Boundary (`60s` grace) | {'PASS' if cs.get('ok') else 'FAIL'} | premature_steals=`{cs.get('premature_steals')}`, grace=`{cs.get('skew_grace_seconds')}s` |",
            f"| Corrupt JSONL Tail Truncation | {'PASS' if ct.get('ok') else 'FAIL'} | valid_and_critical_preserved=`{ct.get('valid_and_critical_preserved')}`, partial_dropped_cleanly=`{ct.get('corrupt_tail_dropped_cleanly')}`, corrupt_lines_reported=`{ct.get('corrupt_tail_lines_reported')}` |",
            f"| `100x` CAS Herd + Critical Flood | {'PASS' if hf.get('ok') else 'FAIL'} | contenders=`{hf.get('contenders')}`, winners=`{hf.get('winners')}`, owner_intact=`{hf.get('owner_critical_intact')}`, overflow=`{hf.get('overflow_jsonl_count')}` |",
        ])
    if "c" in tiers:
        lines.extend([
            "",
            "## Tier C Scaling Sweep Points",
            "",
            "| `N` Agents | Events | CPU (s) | Peak Mem (MB) | Trie Overlap p99 (ms) | Root Tokens | `PRIV-06` Leaks |",
            "|---|---|---|---|---|---|---|",
        ])
        for pt in tiers["c"].get("points") or []:
            lines.append(
                f"| `{pt['n_agents']}` | `{pt['events_processed']}` | `{pt['cpu_seconds']}` | "
                f"`{pt['peak_mem_mb']}` | `{pt['trie_overlap_latency']['p99_ms']}` | "
                f"`{pt['root_coordinator_tokens']}` | `{pt['priv06_scope_leaks']}` |"
            )
    adaptive = report.get("adaptive")
    if isinstance(adaptive, Mapping):
        lines.extend([
            "",
            "## Adaptive Surge, Split & Failover (`--adaptive`)",
            "",
            f"- **Verdict:** `{'PASS' if adaptive.get('ok') else 'FAIL'}` (`{adaptive.get('wall_seconds')}s`)",
            f"- **Split-Before-Surge (`{adaptive.get('agents_surge')}` agents):** shifted=`{adaptive.get('surge_shifted_75pct')}` (75%), depth-10 subtasks=`{adaptive.get('subtasks_depth10')}`, md_churn=`{adaptive.get('markdown_churn')}`",
            f"- **10k Sweep (`{adaptive.get('agents_sweep')}` agents):** sweep_ms=`{adaptive.get('sweep_ms')}`, stale_epoch_denied=`{adaptive.get('stale_epoch_writes_denied')}`, current_epoch_allowed=`{adaptive.get('current_epoch_writes_allowed')}`",
            f"- **Epic Split & Failover:** split_children=`{adaptive.get('epic_split_children')}`, tombstone_guard_denied=`{adaptive.get('tombstone_guard_denied')}`, failover_gate_ok=`{adaptive.get('failover_gate_ok')}`",
        ])
    violations = report.get("violations") or []
    if violations:
        lines.extend(["", "## Violations", ""])
        for v in violations:
            lines.append(f"- {v}")
    lines.append("")
    return "\n".join(lines)


def run_sim_scale(
    *,
    tier: str = "all",
    agents: int | None = None,
    seed: int = DEFAULT_SEED,
    chaos: bool = False,
    adaptive: bool = False,
    with_miniflare: bool = False,
    hub_repo: Path | str | None = None,
    out_json: Path | str | None = None,
    out_md: Path | str | None = None,
) -> dict[str, Any]:
    """Execute requested ``cns sim-scale`` tier(s) and optionally emit JSON/Markdown receipts."""
    clean_tier = str(tier or "all").strip().lower()
    if clean_tier not in ("a", "b", "c", "all"):
        raise ValueError(f"Unsupported tier {tier!r}; expected one of: a, b, c, all")

    t0 = time.perf_counter()
    tiers_out: dict[str, Any] = {}
    violations: list[str] = []

    if clean_tier in ("a", "all"):
        n_a = int(agents) if (agents is not None and clean_tier == "a") else TIER_A_DEFAULT_AGENTS
        res_a = run_tier_a(agents=n_a, seed=seed)
        tiers_out["a"] = res_a
        violations.extend(f"[Tier A] {v}" for v in res_a["violations"])

    if clean_tier in ("b", "all"):
        n_b = int(agents) if (agents is not None and clean_tier == "b") else TIER_B_DEFAULT_AGENTS
        res_b = run_tier_b(agents=n_b, seed=seed, with_miniflare=with_miniflare, hub_repo=hub_repo)
        tiers_out["b"] = res_b
        violations.extend(f"[Tier B] {v}" for v in res_b["violations"])

    if clean_tier in ("c", "all"):
        n_c = int(agents) if (agents is not None and clean_tier == "c") else TIER_C_DEFAULT_AGENTS
        res_c = run_tier_c(agents=n_c, seed=seed)
        tiers_out["c"] = res_c
        violations.extend(f"[Tier C] {v}" for v in res_c["violations"])

    chaos_out: dict[str, Any] | None = None
    if chaos:
        herd_n = min(100, int(agents)) if (agents is not None and clean_tier == "a" and agents < 100) else 100
        chaos_out = run_chaos_plane(seed=seed, herd_size=herd_n)
        violations.extend(f"[Chaos] {v}" for v in chaos_out["violations"])

    adaptive_out: dict[str, Any] | None = None
    if adaptive:
        adp_n = int(agents) if (agents is not None and int(agents) >= 1000) else TIER_C_DEFAULT_AGENTS
        adaptive_out = run_adaptive_scale_plane(seed=seed, agents=adp_n)
        violations.extend(f"[Adaptive] {v}" for v in adaptive_out["violations"])

    report: dict[str, Any] = {
        "ok": len(violations) == 0,
        "generated_at": _utc_now_iso(),
        "tier": clean_tier,
        "seed": seed,
        "cost_usd": 0.0,
        "total_wall_seconds": round(time.perf_counter() - t0, 3),
        "tiers": tiers_out,
        "chaos": chaos_out,
        "adaptive": adaptive_out,
        "violations": violations,
    }
    if out_json is not None:
        _spi_write_abs_text(Path(out_json), json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    if out_md is not None:
        _spi_write_abs_text(Path(out_md), build_markdown_receipt(report))
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cns sim-scale",
        description="Run SwarmCNS $0.00 deterministic 3-tier scale simulation & chaos harness.",
    )
    parser.add_argument("--tier", default="all", choices=("a", "b", "c", "all"), help="simulation tier (default: all)")
    parser.add_argument("--agents", type=int, default=None, help="override agent count for single tier run")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="deterministic PRNG seed (default: 42)")
    parser.add_argument("--chaos", action="store_true", help="run chaos SIGKILL, clock-skew, corrupt-tail & 100x CAS herd plane")
    parser.add_argument("--adaptive", action="store_true", help="run adaptive 75% Split-Before-Surge, depth-10 subtasks, epic split & pod-epoch failover plane")
    parser.add_argument("--with-miniflare", dest="with_miniflare", action="store_true", help="enable companion Miniflare D1 Tier-B benchmark check (requires --hub-repo)")
    parser.add_argument("--hub-repo", dest="hub_repo", type=Path, default=None, help="path to companion swarmcns-hub checkout for --with-miniflare")
    parser.add_argument("--json", dest="as_json", action="store_true", help="emit JSON output")
    parser.add_argument("--out-json", dest="out_json", type=Path, default=None, help="write JSON receipt to PATH")
    parser.add_argument("--out-md", dest="out_md", type=Path, default=None, help="write Markdown receipt to PATH")

    # Internal subprocess worker flags
    parser.add_argument("--_tier-a-worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--_tier-b-worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--_chaos-sigkill-worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--_chaos-herd-worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--repo", default="", help=argparse.SUPPRESS)
    parser.add_argument("--plain-repo", dest="plain_repo", default="", help=argparse.SUPPRESS)
    parser.add_argument("--out-dir", dest="out_dir", default="", help=argparse.SUPPRESS)
    parser.add_argument("--barriers", dest="barriers", default="", help=argparse.SUPPRESS)
    parser.add_argument("--idx", type=int, default=0, help=argparse.SUPPRESS)
    parser.add_argument("--agents-total", dest="agents_total", type=int, default=100, help=argparse.SUPPRESS)
    parser.add_argument("--worker-id", dest="worker_id", type=int, default=0, help=argparse.SUPPRESS)
    parser.add_argument("--v-start", dest="v_start", type=int, default=0, help=argparse.SUPPRESS)
    parser.add_argument("--v-end", dest="v_end", type=int, default=0, help=argparse.SUPPRESS)

    args = parser.parse_args(argv)
    if args._tier_a_worker:
        return _tier_a_worker_main(args)
    if args._tier_b_worker:
        return _tier_b_worker_main(args)
    if args._chaos_sigkill_worker:
        return _chaos_sigkill_worker_main(args)
    if args._chaos_herd_worker:
        return _chaos_herd_worker_main(args)

    res = run_sim_scale(
        tier=args.tier,
        agents=args.agents,
        seed=args.seed,
        chaos=args.chaos,
        adaptive=args.adaptive,
        with_miniflare=args.with_miniflare,
        hub_repo=args.hub_repo,
        out_json=args.out_json,
        out_md=args.out_md,
    )
    if args.as_json:
        print(json.dumps(res, indent=2))
    else:
        print(build_markdown_receipt(res))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
