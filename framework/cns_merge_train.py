# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Single-host speculative Merge Train with O(log B) binary bisection.

Pure Python 3.9+ stdlib module (zero third-party deps, zero ``sqlite3``
imports, zero raw filesystem IO — all state persistence routes through
``cns_board._spi_*`` / ``cns_storage``).

Core guarantees:
  1. **Zero working-tree checkout:** Computes combined merge trees strictly in
     memory via ``git merge-tree --write-tree --name-only -z`` (Git >= 2.38,
     reusing ``cns_merge_audit.check_git_merge_tree_supported``) and
     ``git commit-tree``.
  2. **Adaptive batching (``4 -> 8 -> 16 -> 32``):** Scales up on clean full
     batches and halves cleanly on conflict/verification failures.
  3. **Deterministic ``O(log B)`` binary bisection:** Isolates the exact
     conflicting, failing, or ``outside_conflict``-violating branch(es) while
     landing every green sibling branch immediately.
  4. **Atomic 3-arg ``git update-ref`` CAS:** Lands verified batches strictly
     against ``expected_old_sha``; fails loudly on concurrent target movement.
  5. **Operator/Admin UI APIs:**
       - ``MergeTrainCasError(Exception)`` with ``status_code = 409``
       - ``get_merge_train_status(repo_root, *, tier="main", viewer=None) -> dict``
       - ``control_merge_train(repo_root, *, action, expected_epoch, actor,
         branch=None, batch_cap=None, reason="") -> dict``
  6. **Tier-2 open SPI re-exports:** ``LeaseProviderSPI``, ``BoardTransportSPI``,
     and ``CortexSyncSPI`` with zero artificial agent-count caps.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import re
import subprocess
from typing import Any, Callable, Mapping, Sequence

if __package__:
    from . import cns_board
    from . import cns_config
    from . import cns_hyperscale_gates
    from . import cns_merge_audit
    from . import cns_path_trie
    from . import cns_storage
else:  # pragma: no cover - direct framework/ import path
    import cns_board  # type: ignore[no-redef]
    import cns_config  # type: ignore[no-redef]
    import cns_hyperscale_gates  # type: ignore[no-redef]
    import cns_merge_audit  # type: ignore[no-redef]
    import cns_path_trie  # type: ignore[no-redef]
    import cns_storage  # type: ignore[no-redef]


VALID_TIERS: tuple[str, ...] = ("squad", "area", "main")
VALID_CONTROL_ACTIONS: tuple[str, ...] = (
    "pause",
    "resume",
    "retry_branch",
    "skip_branch",
    "set_batch_cap",
)
BATCH_LADDER: tuple[int, ...] = (4, 8, 16, 32)
EXTENDED_BATCH_LADDER: tuple[int, ...] = (4, 8, 16, 32, 64, 128)
MIN_BATCH_CAP: int = 1
DEFAULT_BATCH_CAP_FALLBACK: int = 32
DEFAULT_BATCH_CAP: int = DEFAULT_BATCH_CAP_FALLBACK
DEFAULT_DISJOINT_BATCH_CAP_FALLBACK: int = 64
HARD_MAX_DISJOINT_BATCH_CAP_FALLBACK: int = 128
MAX_BATCH_CAP: int = HARD_MAX_DISJOINT_BATCH_CAP_FALLBACK
DEFAULT_BATCH_SIZE_FALLBACK: int = 4
DEFAULT_BATCH_SIZE: int = DEFAULT_BATCH_SIZE_FALLBACK
DEFAULT_MERGE_TRAIN_CONFIG_FALLBACK: dict[str, Any] = {
    "batch_cap": DEFAULT_BATCH_CAP_FALLBACK,
    "disjoint_batch_cap": DEFAULT_DISJOINT_BATCH_CAP_FALLBACK,
    "max_batch_cap": HARD_MAX_DISJOINT_BATCH_CAP_FALLBACK,
    "initial_batch_size": DEFAULT_BATCH_SIZE_FALLBACK,
    "stale_contract_preflight": True,
}
_WARNED_MERGE_TRAIN_FALLBACK_ROOTS: set[str] = set()
_LOG = logging.getLogger(__name__)
_SCOPE_LATTICE = cns_storage.ScopeLattice()
MERGE_TRAIN_DIR_NAME: str = "merge_train"
_GIT_TIMEOUT_SECONDS: int = 30
_HEX_OID_RE = re.compile(r"^[0-9a-f]{40,64}$")
_RECEIPT_SHA_RE = re.compile(r"^(?:sha256:)?[0-9a-f]{40,64}$")
_UNSAFE_REF_RE = re.compile(r"[\x00-\x20\x7f~^:?*\[]|\.\.")


def load_merge_train_config(
    repo_root: Path | str,
    *,
    cfg: Mapping[str, Any] | None = None,
    warn_on_fallback: bool = True,
) -> dict[str, Any]:
    """Load declarative ``merge_train:`` settings from ``cns_repo_config.yaml``."""
    root = cns_board.resolve_primary_repo_root(repo_root)
    has_valid_repo_cfg = isinstance(cfg, Mapping) and bool(cfg)
    eff_cfg: Mapping[str, Any] = cfg if isinstance(cfg, Mapping) else {}
    if not eff_cfg:
        cfg_file = cns_config.resolve_repo_config_file(root)
        if cfg_file is not None and cfg_file.is_file() and not cfg_file.is_symlink():
            try:
                loaded = cns_config.load_repo_config(cfg_file, repo_root=root)
                if isinstance(loaded, Mapping) and loaded:
                    eff_cfg = loaded
                    has_valid_repo_cfg = True
            except Exception:  # noqa: BLE001
                eff_cfg = {}

    raw_mt = eff_cfg.get("merge_train") if isinstance(eff_cfg, Mapping) else None
    used_fallback = not isinstance(raw_mt, Mapping)
    if used_fallback:
        if warn_on_fallback and not has_valid_repo_cfg:
            key = str(root)
            if key not in _WARNED_MERGE_TRAIN_FALLBACK_ROOTS:
                _WARNED_MERGE_TRAIN_FALLBACK_ROOTS.add(key)
                _LOG.warning(
                    "Using DEFAULT_MERGE_TRAIN_CONFIG_FALLBACK for %s (configure 'merge_train:' in cns_repo_config.yaml)",
                    root,
                )
        src: Mapping[str, Any] = DEFAULT_MERGE_TRAIN_CONFIG_FALLBACK
    else:
        src = raw_mt  # type: ignore[assignment]

    max_cap = max(
        MIN_BATCH_CAP,
        min(
            HARD_MAX_DISJOINT_BATCH_CAP_FALLBACK,
            int(src.get("max_batch_cap", HARD_MAX_DISJOINT_BATCH_CAP_FALLBACK)),
        ),
    )
    std_cap = max(
        MIN_BATCH_CAP,
        min(max_cap, int(src.get("batch_cap", DEFAULT_BATCH_CAP_FALLBACK))),
    )
    disjoint_cap = max(
        std_cap,
        min(max_cap, int(src.get("disjoint_batch_cap", DEFAULT_DISJOINT_BATCH_CAP_FALLBACK))),
    )
    init_size = max(
        MIN_BATCH_CAP,
        min(max_cap, int(src.get("initial_batch_size", DEFAULT_BATCH_SIZE_FALLBACK))),
    )
    stale_preflight = src.get("stale_contract_preflight", True) is not False
    return {
        "batch_cap": std_cap,
        "disjoint_batch_cap": disjoint_cap,
        "max_batch_cap": max_cap,
        "initial_batch_size": init_size,
        "stale_contract_preflight": bool(stale_preflight),
        "used_fallback": used_fallback,
    }


def _normalize_contract_sha(raw: Any) -> str:
    clean = str(raw or "").strip().lower()
    if clean.startswith("sha256:"):
        clean = clean[len("sha256:") :]
    return clean


def _normalize_imported_contract_shas(raw: Any) -> dict[str, str]:
    """Normalize ``imported_contract_shas`` mapping or ``['key@sha', ...]`` list."""
    if raw is None:
        return {}
    out: dict[str, str] = {}
    if isinstance(raw, Mapping):
        for k, v in raw.items():
            ck = str(k or "").strip()
            cv = _normalize_contract_sha(v)
            if ck and cv:
                norm_k = cns_path_trie.parse_lease_key(ck).normalized
                out[norm_k] = cv
        return out
    if isinstance(raw, (list, tuple, set, frozenset)):
        for item in raw:
            s = str(item or "").strip()
            if "@" in s:
                k_part, v_part = s.rsplit("@", 1)
                ck = k_part.strip()
                cv = _normalize_contract_sha(v_part)
                if ck and cv:
                    norm_k = cns_path_trie.parse_lease_key(ck).normalized
                    out[norm_k] = cv
        return out
    raise ValueError("imported_contract_shas must be a mapping {key: sha} or sequence of 'key@sha'")


def batch_paths_are_trie_disjoint(entries: Sequence[Mapping[str, Any]]) -> bool:
    """Return True iff every entry declares non-empty ``owns_paths`` that are pairwise disjoint in ``PathRadixTrie``."""
    if len(entries) <= 1:
        return bool(entries and entries[0].get("owns_paths"))
    trie = cns_path_trie.PathRadixTrie()
    for idx, entry in enumerate(entries):
        raw_owns = entry.get("owns_paths")
        if not isinstance(raw_owns, (list, tuple)) or not raw_owns:
            return False
        owner_tag = f"entry:{idx}:{entry.get('branch') or idx}"
        parsed_keys: list[cns_path_trie.LeaseKey] = []
        for pat in raw_owns:
            clean_pat = str(pat or "").strip()
            if not clean_pat:
                continue
            try:
                pk = cns_path_trie.parse_lease_key(clean_pat)
            except ValueError:
                return False
            parsed_keys.append(pk)
        if not parsed_keys:
            return False
        for pk in parsed_keys:
            for hit in trie.overlaps(pk):
                if hit.entry.owner != owner_tag:
                    return False
        for pk in parsed_keys:
            trie.insert(pk, owner=owner_tag)
    return True


def _is_valid_receipt_sha(value: str) -> bool:
    clean = str(value or "").strip().lower()
    return bool(clean and _RECEIPT_SHA_RE.match(clean))


def _parse_simple_front_matter(text: str) -> dict[str, Any]:
    """Parse minimal YAML front-matter keys needed for fail-closed scope resolution."""
    if not text.startswith("---"):
        return {}
    lines = text.splitlines()
    if len(lines) < 3 or lines[0].strip() != "---":
        return {}
    out: dict[str, Any] = {}
    for line in lines[1:]:
        stripped = line.strip()
        if stripped == "---":
            break
        if ":" not in stripped or stripped.startswith("#"):
            continue
        k, v = stripped.split(":", 1)
        key = k.strip()
        val = v.strip().strip('"').strip("'")
        low = val.lower()
        if low == "true":
            out[key] = True
        elif low == "false":
            out[key] = False
        else:
            out[key] = val
    return out


def _scope_from_front_matter(meta: Mapping[str, Any]) -> str | None:
    if not meta:
        return None
    if bool(meta.get("local_private")) or bool(meta.get("private")):
        raw_s = str(meta.get("scope_id") or "").strip()
        if raw_s and raw_s != cns_storage.SCOPE_PUBLIC and cns_storage.is_valid_scope_id(raw_s):
            return raw_s
        return cns_storage.SCOPE_LOCAL_PRIVATE
    raw_scope = str(meta.get("scope_id") or "").strip()
    if raw_scope and raw_scope != cns_storage.SCOPE_PUBLIC and cns_storage.is_valid_scope_id(raw_scope):
        return raw_scope
    vis = str(meta.get("visibility") or "").strip().lower()
    if vis in ("local_private", "private", "repo_private"):
        return cns_storage.SCOPE_LOCAL_PRIVATE if vis in ("local_private", "private") else "repo_private"
    return None


def _candidate_epic_dirs(root: Path, epic_name: str) -> list[Path]:
    safe_epic = Path(epic_name).name
    if not safe_epic or safe_epic in (".", ".."):
        return []
    candidates = [
        root / "specs" / safe_epic,
        root / ".cns-local" / "private" / safe_epic,
        root / ".cns-local" / "private" / "specs" / safe_epic,
        root / "internal" / "private" / safe_epic,
        root / "internal" / "private" / "specs" / safe_epic,
    ]
    return candidates


def _stricter_scope(scope_a: str | None, scope_b: str | None) -> str | None:
    """Return the stricter of two scopes, failing closed to ``local_private`` on incomparable isolated scopes."""
    a = str(scope_a or "").strip() or None
    b = str(scope_b or "").strip() or None
    if a is None:
        return b
    if b is None:
        return a
    if a == b:
        return a
    if a == cns_storage.SCOPE_LOCAL_PRIVATE or b == cns_storage.SCOPE_LOCAL_PRIVATE:
        return cns_storage.SCOPE_LOCAL_PRIVATE
    core_rank = {
        cns_storage.SCOPE_PUBLIC: 0,
        cns_storage.SCOPE_REPO_PRIVATE: 1,
        cns_storage.SCOPE_LOCAL_PRIVATE: 2,
    }
    if a in core_rank and b in core_rank:
        return a if core_rank[a] >= core_rank[b] else b
    if a in (cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE):
        return b
    if b in (cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE):
        return a
    # Two distinct isolated scopes (e.g. tenant:a vs tenant:b) are incomparable: fail closed.
    return cns_storage.SCOPE_LOCAL_PRIVATE


def _read_scope_from_md(
    root: Path,
    md_path: Path,
    *,
    viewer: cns_storage.ViewerContext | None = None,
) -> str | None:
    """Read a Markdown artifact's declared scope via Storage SPI, failing closed on lock/redaction."""
    try:
        cns_storage_mod, prov = cns_board._spi_provider(root)
        # Never elevate to local_cli() just to classify scope: probe with caller viewer or public_only(),
        # relying on ArtifactLockedError.scope_id (or local_private fallback) when non-public.
        probe_viewer = (
            viewer
            if viewer is not None
            else cns_storage_mod.ViewerContext.public_only(viewer_id="merge_train_scope_probe")
        )
        raw, _trunc = prov.read_local_path_bounded(
            md_path,
            viewer=probe_viewer,
        )
        txt = raw.decode("utf-8", errors="replace")
        return _scope_from_front_matter(_parse_simple_front_matter(txt))
    except cns_storage.ArtifactLockedError as exc:
        locked_scope = str(getattr(exc, "scope_id", "") or "").strip()
        if locked_scope and cns_storage.is_valid_scope_id(locked_scope):
            return locked_scope
        return cns_storage.SCOPE_LOCAL_PRIVATE
    except Exception:  # noqa: BLE001
        return cns_storage.SCOPE_LOCAL_PRIVATE


def _resolve_entry_scope(
    root: Path,
    entry: Mapping[str, Any],
    *,
    viewer: cns_storage.ViewerContext | None = None,
) -> str:
    raw_scope = str(entry.get("scope_id") or "").strip()
    resolved: str | None = None
    if raw_scope and cns_storage.is_valid_scope_id(raw_scope):
        resolved = raw_scope
        if resolved == cns_storage.SCOPE_LOCAL_PRIVATE:
            return cns_storage.SCOPE_LOCAL_PRIVATE
    epic_name = str(entry.get("epic") or "").strip()
    card_id = str(entry.get("card_id") or "").strip()
    if epic_name:
        for ep_dir in _candidate_epic_dirs(root, epic_name):
            if not ep_dir.is_dir():
                continue
            try:
                if cns_config._is_private_epic_root(ep_dir, repo_root=root):
                    return cns_storage.SCOPE_LOCAL_PRIVATE
            except Exception:  # noqa: BLE001
                return cns_storage.SCOPE_LOCAL_PRIVATE
            # Check private subdir paths directly
            rel_parts = ep_dir.relative_to(root).parts
            if ".cns-local" in rel_parts or ("internal" in rel_parts and "private" in rel_parts):
                return cns_storage.SCOPE_LOCAL_PRIVATE
            for state_sub in ("_cns", "_eos"):
                ep_scope: str | None = None
                c_scope: str | None = None
                ep_md = ep_dir / state_sub / "EPIC.md"
                if ep_md.is_file():
                    ep_scope = _read_scope_from_md(root, ep_md, viewer=viewer)
                if card_id:
                    safe_card = Path(card_id).name
                    card_md = ep_dir / state_sub / "work" / f"{safe_card}.md"
                    if card_md.is_file():
                        c_scope = _read_scope_from_md(root, card_md, viewer=viewer)
                combined = _stricter_scope(ep_scope, c_scope)
                if combined is not None:
                    resolved = _stricter_scope(resolved, combined)
                    if resolved == cns_storage.SCOPE_LOCAL_PRIVATE:
                        return cns_storage.SCOPE_LOCAL_PRIVATE
    if resolved and cns_storage.is_valid_scope_id(resolved):
        return resolved
    return cns_storage.SCOPE_PUBLIC


def _default_merge_train_viewer(
    viewer: cns_storage.ViewerContext | None,
) -> cns_storage.ViewerContext:
    """Return explicit caller viewer or core-tiers-only viewer (never custom mount:/tenant:/stream:)."""
    if viewer is not None:
        return viewer
    return cns_storage.ViewerContext.create(
        viewer_id="merge_train_local",
        visible=frozenset(cns_storage.CORE_SCOPE_TIERS),
    )

# Optional Tier-2 SPI re-exports (zero artificial agent-count caps).
try:
    if __package__:
        from .cns_storage_leases import LeaseProviderSPI
    else:  # pragma: no cover
        from cns_storage_leases import LeaseProviderSPI  # type: ignore[no-redef]
except ImportError:  # pragma: no cover
    LeaseProviderSPI = None  # type: ignore[assignment,misc]

try:
    BoardTransportSPI = cns_board.BoardTransportSPI
except AttributeError:  # pragma: no cover
    BoardTransportSPI = None  # type: ignore[assignment,misc]

try:
    if __package__:
        from .cns_cortex import CortexSyncSPI
    else:  # pragma: no cover
        from cns_cortex import CortexSyncSPI  # type: ignore[no-redef]
except ImportError:  # pragma: no cover
    CortexSyncSPI = None  # type: ignore[assignment,misc]


class MergeTrainError(RuntimeError):
    """Base error for speculative merge train operations."""

    status_code: int = 400


class MergeTrainCasError(MergeTrainError):
    """Raised on merge-train control or ref CAS epoch mismatch."""

    status_code: int = 409

    def __init__(
        self,
        message: str,
        *,
        tier: str = "main",
        expected_epoch: int | None = None,
        actual_epoch: int | None = None,
    ) -> None:
        super().__init__(message)
        self.tier = tier
        self.expected_epoch = expected_epoch
        self.actual_epoch = actual_epoch


def _utc_now_iso() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _git_env() -> dict[str, str]:
    env = dict(os.environ)
    env["LC_ALL"] = "C"
    env["LANG"] = "C"
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_PAGER"] = "cat"
    env.setdefault("GIT_AUTHOR_NAME", "SwarmCNS Merge Train")
    env.setdefault("GIT_AUTHOR_EMAIL", "merge-train@swarmcns.local")
    env.setdefault("GIT_COMMITTER_NAME", "SwarmCNS Merge Train")
    env.setdefault("GIT_COMMITTER_EMAIL", "merge-train@swarmcns.local")
    return env


def _run_git(
    repo_root: Path,
    args: Sequence[str],
    *,
    timeout: int = _GIT_TIMEOUT_SECONDS,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo_root),
        env=_git_env(),
        input=input_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def _validate_tier(tier: str) -> str:
    clean = str(tier or "main").strip().lower()
    if clean not in VALID_TIERS:
        raise ValueError(f"Invalid tier {tier!r}; expected one of {', '.join(VALID_TIERS)}")
    return clean


def _validate_ref_name(ref: str, *, label: str = "ref") -> str:
    clean = str(ref or "").strip()
    if not clean:
        raise ValueError(f"{label} must not be empty")
    if clean.startswith("-") or _UNSAFE_REF_RE.search(clean):
        raise ValueError(f"Invalid {label}: {ref!r}")
    return clean


def _resolve_root(repo_root: Path | str) -> Path:
    return cns_board.resolve_primary_repo_root(repo_root)


def _train_dir(root: Path) -> Path:
    return cns_board.board_dir(root) / MERGE_TRAIN_DIR_NAME


def _state_path(root: Path, tier: str) -> Path:
    return _train_dir(root) / f"{tier}.json"


def _lock_path(root: Path, tier: str) -> Path:
    return _train_dir(root) / f"{tier}.lock"


def _default_state(tier: str, *, mt_cfg: Mapping[str, Any] | None = None) -> dict[str, Any]:
    init_cap = int(mt_cfg["batch_cap"]) if isinstance(mt_cfg, Mapping) and "batch_cap" in mt_cfg else DEFAULT_BATCH_CAP
    init_size = (
        int(mt_cfg["initial_batch_size"])
        if isinstance(mt_cfg, Mapping) and "initial_batch_size" in mt_cfg
        else min(init_cap, DEFAULT_BATCH_SIZE)
    )
    return {
        "version": 1,
        "tier": tier,
        "epoch": 0,
        "paused": False,
        "batch_size": init_size,
        "batch_cap": init_cap,
        "queue": [],
        "landed": [],
        "bounced": [],
        "skipped": [],
        "last_run": None,
        "history": [],
        "updated_at": _utc_now_iso(),
    }


def _load_state_unlocked(
    root: Path,
    tier: str,
    *,
    cfg: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    mt_cfg = load_merge_train_config(root, cfg=cfg, warn_on_fallback=False)
    max_cap = max(MIN_BATCH_CAP, min(MAX_BATCH_CAP, int(mt_cfg.get("max_batch_cap", MAX_BATCH_CAP))))
    raw = cns_board._spi_read_text(root, _state_path(root, tier))
    if not raw:
        return _default_state(tier, mt_cfg=mt_cfg)
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            state = _default_state(tier, mt_cfg=mt_cfg)
            state.update(parsed)
            state["tier"] = tier
            state["epoch"] = int(state.get("epoch") or 0)
            raw_cap = parsed.get("batch_cap")
            eff_cap = int(raw_cap) if raw_cap is not None else int(mt_cfg["batch_cap"])
            state["batch_cap"] = max(MIN_BATCH_CAP, min(max_cap, eff_cap))
            raw_bsize = parsed.get("batch_size")
            eff_bsize = int(raw_bsize) if raw_bsize is not None else int(mt_cfg["initial_batch_size"])
            # Preserve disjoint batch_size (64..128) across reloads by clamping to max_cap, not batch_cap.
            state["batch_size"] = max(MIN_BATCH_CAP, min(max_cap, eff_bsize))
            return state
    except ValueError:
        pass
    return _default_state(tier, mt_cfg=mt_cfg)


def _save_state_unlocked(root: Path, tier: str, state: dict[str, Any]) -> None:
    state["updated_at"] = _utc_now_iso()
    # Keep bounded history to prevent unbounded file growth.
    if isinstance(state.get("history"), list) and len(state["history"]) > 200:
        state["history"] = state["history"][-200:]
    if isinstance(state.get("landed"), list) and len(state["landed"]) > 500:
        state["landed"] = state["landed"][-500:]
    backing_scope = cns_storage.SCOPE_PUBLIC
    for bucket in ("queue", "landed", "bounced", "skipped"):
        entries = state.get(bucket)
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, Mapping):
                continue
            sc = str(entry.get("scope_id") or cns_storage.SCOPE_PUBLIC).strip()
            if sc != cns_storage.SCOPE_PUBLIC:
                backing_scope = cns_storage.SCOPE_LOCAL_PRIVATE
                break
        if backing_scope != cns_storage.SCOPE_PUBLIC:
            break
    cns_board._spi_write_json(
        root,
        _state_path(root, tier),
        state,
        scope_id=backing_scope,
        indent=2,
    )


def _next_adaptive_batch_size(
    current: int,
    *,
    batch_cap: int,
    all_clean: bool,
    ran_full_batch: bool,
    disjoint_trie: bool = False,
) -> int:
    """Scale adaptive batch size along ``4 -> 8 -> 16 -> 32 [-> 64 -> 128 on disjoint trie]``; halve on failure."""
    cap = max(MIN_BATCH_CAP, min(MAX_BATCH_CAP, int(batch_cap)))
    cur = max(MIN_BATCH_CAP, min(cap, int(current)))
    ladder = EXTENDED_BATCH_LADDER if (disjoint_trie or cap > DEFAULT_BATCH_CAP_FALLBACK) else BATCH_LADDER
    if all_clean:
        if not ran_full_batch:
            return cur
        for step in ladder:
            if step > cur:
                return min(cap, step)
        return cap
    return max(MIN_BATCH_CAP, min(cap, max(1, cur // 2)))


def _resolve_commit_oid(root: Path, ref_or_sha: str) -> tuple[str | None, str]:
    safe = _validate_ref_name(ref_or_sha, label="git ref")
    proc = _run_git(root, ["rev-parse", "--verify", f"{safe}^{{commit}}"])
    if proc.returncode != 0:
        return None, (proc.stderr or "").strip() or f"cannot resolve {safe}"
    oid = (proc.stdout or "").strip()
    if not _HEX_OID_RE.match(oid):
        return None, f"invalid commit OID for {safe}: {oid!r}"
    return oid, ""


def _resolve_commit_oids_batch(root: Path, refs: Sequence[str]) -> dict[str, str]:
    """Batch-resolve branch/ref commit OIDs via one ``git rev-parse`` subprocess when possible."""
    clean_refs: list[str] = []
    seen: set[str] = set()
    for r in refs:
        try:
            sr = _validate_ref_name(r, label="git ref")
        except ValueError:
            continue
        if sr not in seen:
            seen.add(sr)
            clean_refs.append(sr)
    if not clean_refs:
        return {}
    proc = _run_git(root, ["rev-parse", *(f"{sr}^{{commit}}" for sr in clean_refs)])
    if proc.returncode == 0:
        lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
        if len(lines) == len(clean_refs) and all(_HEX_OID_RE.match(ln) for ln in lines):
            return dict(zip(clean_refs, lines))
    out: dict[str, str] = {}
    for sr in clean_refs:
        oid, _err = _resolve_commit_oid(root, sr)
        if oid is not None:
            out[sr] = oid
    return out


def _speculative_merge_two(
    root: Path,
    base_commit: str,
    branch_commit: str,
    branch_name: str,
) -> dict[str, Any]:
    """Merge ``branch_commit`` onto ``base_commit`` strictly in memory (zero checkout)."""
    mt = _run_git(
        root,
        ["merge-tree", "--write-tree", "--name-only", "-z", base_commit, branch_commit],
    )
    if mt.returncode not in (0, 1):
        return {
            "ok": False,
            "reason": "merge_tree_error",
            "diagnostic": (mt.stderr or mt.stdout or "").strip(),
            "conflicted_paths": [],
            "tree_oid": "",
            "commit_oid": "",
        }
    had_conflicts = mt.returncode == 1
    tree_oid, conflicts, parse_err = cns_merge_audit._parse_merge_tree_output(
        mt.stdout or "", had_conflicts=had_conflicts
    )
    if parse_err:
        return {
            "ok": False,
            "reason": "merge_tree_parse_error",
            "diagnostic": parse_err,
            "conflicted_paths": conflicts,
            "tree_oid": "",
            "commit_oid": "",
        }
    if had_conflicts:
        return {
            "ok": False,
            "reason": "merge_conflict",
            "diagnostic": f"Conflict merging {branch_name}: {', '.join(conflicts)}",
            "conflicted_paths": conflicts,
            "tree_oid": tree_oid,
            "commit_oid": "",
        }
    msg = f"merge-train: merge {branch_name}\n"
    ct = _run_git(
        root,
        ["commit-tree", tree_oid, "-p", base_commit, "-p", branch_commit],
        input_text=msg,
    )
    if ct.returncode != 0:
        return {
            "ok": False,
            "reason": "commit_tree_error",
            "diagnostic": (ct.stderr or "").strip(),
            "conflicted_paths": [],
            "tree_oid": tree_oid,
            "commit_oid": "",
        }
    commit_oid = (ct.stdout or "").strip()
    if not _HEX_OID_RE.match(commit_oid):
        return {
            "ok": False,
            "reason": "commit_tree_invalid_oid",
            "diagnostic": f"invalid commit-tree output: {commit_oid!r}",
            "conflicted_paths": [],
            "tree_oid": tree_oid,
            "commit_oid": "",
        }
    return {
        "ok": True,
        "reason": "",
        "diagnostic": "",
        "conflicted_paths": [],
        "tree_oid": tree_oid,
        "commit_oid": commit_oid,
    }


def _evaluate_outside_conflict_if_merge(
    root: Path,
    branch_commit: str,
) -> dict[str, Any]:
    """Audit a branch tip with ``cns_merge_audit`` if it is itself a merge commit."""
    res = cns_merge_audit.audit_merge_commit(root, branch_commit)
    status = str(res.get("status") or "")
    if status == "not_a_merge":
        return {"ok": True, "status": "not_a_merge", "outside_conflict_paths": []}
    if status == "clean":
        return {"ok": True, "status": "clean", "outside_conflict_paths": []}
    outside = list(res.get("outside_conflict_paths") or [])
    if status == "outside_conflict" or outside:
        return {
            "ok": False,
            "status": "outside_conflict",
            "outside_conflict_paths": outside,
            "diagnostic": f"outside_conflict edit(s) detected: {', '.join(outside)}",
        }
    return {
        "ok": False,
        "status": status or "audit_error",
        "outside_conflict_paths": outside,
        "diagnostic": str(res.get("diagnostic") or "outside_conflict audit failed"),
    }


def _run_verify_fn(
    verify_tree_fn: Callable[[Path, str, list[dict[str, Any]]], Any] | None,
    root: Path,
    tree_oid: str,
    entries: list[dict[str, Any]],
) -> tuple[bool, str]:
    if verify_tree_fn is None:
        return True, ""
    try:
        out = verify_tree_fn(root, tree_oid, entries)
    except Exception as exc:  # noqa: BLE001
        return False, f"verify_tree_fn raised: {exc}"
    if isinstance(out, tuple) and len(out) >= 2:
        return bool(out[0]), str(out[1] or "")
    return bool(out), "" if out else "verification failed"


def _atomic_update_ref_cas(
    root: Path,
    target_ref: str,
    new_oid: str,
    expected_old_oid: str,
    *,
    reason: str = "cns merge-train atomic land",
) -> tuple[bool, str]:
    """Perform atomic 3-arg ``git update-ref`` CAS against ``expected_old_oid``."""
    safe_ref = _validate_ref_name(target_ref, label="target_ref")
    if not _HEX_OID_RE.match(new_oid):
        return False, f"invalid new_oid: {new_oid!r}"
    if not _HEX_OID_RE.match(expected_old_oid):
        return False, f"invalid expected_old_oid: {expected_old_oid!r}"
    proc = _run_git(
        root,
        ["update-ref", "-m", reason, safe_ref, new_oid, expected_old_oid],
    )
    if proc.returncode != 0:
        return False, (proc.stderr or proc.stdout or "").strip() or "update-ref CAS failed"
    return True, ""


def enqueue_branch(
    repo_root: Path | str,
    branch: str,
    *,
    tier: str = "main",
    card_id: str = "",
    epic: str = "",
    agent: str = "",
    verify_receipt_sha: str = "",
    scope_id: str | None = None,
    expected_sha: str | None = None,
    owns_paths: Sequence[str] | None = None,
    imported_contract_shas: Mapping[str, str] | Sequence[str] | None = None,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Enqueue a verified task branch into the speculative merge train queue."""
    eff_tier = _validate_tier(tier)
    safe_branch = _validate_ref_name(branch, label="branch")
    root = _resolve_root(repo_root)
    commit_oid, err = _resolve_commit_oid(root, safe_branch)
    if commit_oid is None:
        raise MergeTrainError(f"Cannot enqueue branch {safe_branch!r}: {err}")
    if expected_sha and commit_oid != expected_sha.strip():
        raise MergeTrainCasError(
            f"Branch {safe_branch!r} moved: expected {expected_sha}, got {commit_oid}",
            tier=eff_tier,
        )

    raw_scope = str(scope_id or "").strip()
    eff_scope = (
        cns_storage.normalize_scope_id(raw_scope)
        if raw_scope
        else _resolve_entry_scope(root, {"epic": epic, "card_id": card_id}, viewer=viewer)
    )
    if viewer is not None and not viewer.can_see(eff_scope):
        raise PermissionError(f"Viewer cannot enqueue branch {safe_branch!r} in scope {eff_scope!r}")
    clean_receipt = str(verify_receipt_sha or "").strip()
    clean_owns: list[str] | None = (
        [str(p).strip() for p in owns_paths if str(p).strip()]
        if owns_paths is not None
        else None
    )
    clean_contracts: dict[str, str] | None = (
        _normalize_imported_contract_shas(imported_contract_shas)
        if imported_contract_shas is not None
        else None
    )
    entry: dict[str, Any] = {
        "branch": safe_branch,
        "commit_oid": commit_oid,
        "card_id": str(card_id or "").strip(),
        "epic": str(epic or "").strip(),
        "agent": str(agent or "").strip(),
        "verify_receipt_sha": clean_receipt,
        "scope_id": eff_scope,
        "enqueued_at": _utc_now_iso(),
        "retries": 0,
    }
    if clean_owns is not None:
        entry["owns_paths"] = clean_owns
    if clean_contracts is not None:
        entry["imported_contract_shas"] = clean_contracts

    with cns_board._flock_path(_lock_path(root, eff_tier)):
        state = _load_state_unlocked(root, eff_tier)
        existing = [q for q in state["queue"] if q.get("branch") == safe_branch]
        if existing:
            target = existing[0]
            changed = False
            if target.get("commit_oid") != commit_oid:
                target["commit_oid"] = commit_oid
                changed = True
            if clean_receipt and target.get("verify_receipt_sha") != clean_receipt:
                target["verify_receipt_sha"] = clean_receipt
                changed = True
            if clean_owns is not None and target.get("owns_paths") != clean_owns:
                target["owns_paths"] = clean_owns
                changed = True
            if clean_contracts is not None and target.get("imported_contract_shas") != clean_contracts:
                target["imported_contract_shas"] = clean_contracts
                changed = True
            merged_scope = (
                _stricter_scope(str(target.get("scope_id") or "").strip() or None, eff_scope)
                or eff_scope
            )
            if target.get("scope_id") != merged_scope:
                target["scope_id"] = merged_scope
                changed = True
            if card_id and target.get("card_id") != str(card_id).strip():
                target["card_id"] = str(card_id).strip()
                changed = True
            if epic and target.get("epic") != str(epic).strip():
                target["epic"] = str(epic).strip()
                changed = True
            if agent and target.get("agent") != str(agent).strip():
                target["agent"] = str(agent).strip()
                changed = True
            if changed:
                target["refreshed_at"] = _utc_now_iso()
                state["epoch"] += 1
                _save_state_unlocked(root, eff_tier, state)
                return {
                    "ok": True,
                    "status": "refreshed",
                    "tier": eff_tier,
                    "entry": dict(target),
                    "epoch": state["epoch"],
                }
            return {
                "ok": True,
                "status": "already_queued",
                "tier": eff_tier,
                "entry": dict(target),
                "epoch": state["epoch"],
            }
        state["queue"].append(entry)
        state["epoch"] += 1
        _save_state_unlocked(root, eff_tier, state)
        return {
            "ok": True,
            "status": "enqueued",
            "tier": eff_tier,
            "entry": entry,
            "epoch": state["epoch"],
        }


def get_merge_train_status(
    repo_root: Path | str,
    *,
    tier: str = "main",
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Return current speculative merge train status for ``tier``, filtered by ``viewer`` (PRIV-06)."""
    eff_tier = _validate_tier(tier)
    root = _resolve_root(repo_root)
    state = _load_state_unlocked(root, eff_tier)
    git_check = cns_merge_audit.check_git_merge_tree_supported(root)
    eff_viewer = _default_merge_train_viewer(viewer)

    scope_memo: dict[tuple[str, str, str], str] = {}

    def _entry_scope_cached(item: Mapping[str, Any]) -> str:
        raw_sc = str(item.get("scope_id") or "").strip()
        ep = str(item.get("epic") or "").strip()
        cid = str(item.get("card_id") or "").strip()
        if not ep and raw_sc and cns_storage.is_valid_scope_id(raw_sc):
            return raw_sc
        mkey = (raw_sc, ep, cid)
        cached_sc = scope_memo.get(mkey)
        if cached_sc is not None:
            return cached_sc
        resolved_sc = _resolve_entry_scope(root, item, viewer=viewer)
        scope_memo[mkey] = resolved_sc
        return resolved_sc

    def _visible_all(entries: Sequence[Any]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for item in entries:
            if not isinstance(item, dict):
                continue
            if eff_viewer.can_see(_entry_scope_cached(item)):
                out.append(dict(item))
        return out

    def _visible_tail_and_count(entries: Sequence[Any], *, tail_limit: int = 20) -> tuple[int, list[dict[str, Any]]]:
        """Filter from the tail so recent slices avoid materializing/copying 500 historical dicts."""
        tail_rev: list[dict[str, Any]] = []
        total_vis = 0
        for item in reversed(entries):
            if not isinstance(item, dict):
                continue
            if not eff_viewer.can_see(_entry_scope_cached(item)):
                continue
            total_vis += 1
            if len(tail_rev) < tail_limit:
                tail_rev.append(dict(item))
        tail_rev.reverse()
        return total_vis, tail_rev

    vis_queue = _visible_all(state.get("queue") or [])
    landed_count, vis_landed_tail = _visible_tail_and_count(state.get("landed") or [], tail_limit=20)
    bounced_count, vis_bounced_tail = _visible_tail_and_count(state.get("bounced") or [], tail_limit=20)
    skipped_count, _ = _visible_tail_and_count(state.get("skipped") or [], tail_limit=0)
    return {
        "ok": True,
        "tier": eff_tier,
        "epoch": int(state["epoch"]),
        "paused": bool(state["paused"]),
        "batch_size": int(state["batch_size"]),
        "batch_cap": int(state["batch_cap"]),
        "queue_length": len(vis_queue),
        "queue": vis_queue,
        "landed_count": landed_count,
        "landed": vis_landed_tail,
        "bounced_count": bounced_count,
        "bounced": vis_bounced_tail,
        "skipped_count": skipped_count,
        "last_run": state.get("last_run"),
        "git_merge_tree_supported": bool(git_check.get("supported")),
        "git_version": str(git_check.get("version_str") or ""),
        "updated_at": state.get("updated_at"),
    }


def control_merge_train(
    repo_root: Path | str,
    *,
    action: str,
    expected_epoch: int,
    actor: str,
    tier: str = "main",
    branch: str | None = None,
    batch_cap: int | None = None,
    imported_contract_shas: Mapping[str, str] | Sequence[str] | None = None,
    owns_paths: Sequence[str] | None = None,
    verify_receipt_sha: str | None = None,
    reason: str = "",
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Execute a CAS-guarded merge-train operator control action.

    Actions: ``pause | resume | retry_branch | skip_branch | set_batch_cap``.
    """
    eff_tier = _validate_tier(tier)
    clean_action = str(action or "").strip().lower()
    if clean_action not in VALID_CONTROL_ACTIONS:
        raise ValueError(
            f"Invalid action {action!r}; expected one of {', '.join(VALID_CONTROL_ACTIONS)}"
        )
    clean_actor = str(actor or "").strip()
    if not clean_actor:
        raise ValueError("actor is required")

    root = _resolve_root(repo_root)
    eff_viewer = _default_merge_train_viewer(viewer)
    with cns_board._flock_path(_lock_path(root, eff_tier)):
        state = _load_state_unlocked(root, eff_tier)
        actual_epoch = int(state["epoch"])
        if actual_epoch != int(expected_epoch):
            raise MergeTrainCasError(
                f"Merge train CAS mismatch on tier={eff_tier!r}: "
                f"expected_epoch={expected_epoch}, actual_epoch={actual_epoch}",
                tier=eff_tier,
                expected_epoch=int(expected_epoch),
                actual_epoch=actual_epoch,
            )

        detail: dict[str, Any] = {}
        if clean_action == "pause":
            state["paused"] = True
        elif clean_action == "resume":
            state["paused"] = False
        elif clean_action == "set_batch_cap":
            if batch_cap is None or isinstance(batch_cap, bool) or not isinstance(batch_cap, int):
                raise ValueError(f"batch_cap must be an integer between {MIN_BATCH_CAP} and {MAX_BATCH_CAP}")
            if batch_cap < MIN_BATCH_CAP or batch_cap > MAX_BATCH_CAP:
                raise ValueError(f"batch_cap must be between {MIN_BATCH_CAP} and {MAX_BATCH_CAP}")
            state["batch_cap"] = int(batch_cap)
            state["batch_size"] = min(int(state["batch_size"]), int(batch_cap))
            detail["batch_cap"] = int(batch_cap)
        elif clean_action == "retry_branch":
            clean_branch = _validate_ref_name(branch or "", label="branch")
            bounced = list(state.get("bounced") or [])
            match_idx = next(
                (i for i, b in enumerate(bounced) if b.get("branch") == clean_branch),
                None,
            )
            if match_idx is None:
                raise MergeTrainError(f"Branch {clean_branch!r} not found in bounced list")
            target_item = bounced[match_idx]
            target_scope = _resolve_entry_scope(root, target_item, viewer=viewer)
            if not eff_viewer.can_see(target_scope):
                raise PermissionError(f"Viewer cannot access branch {clean_branch!r} in scope {target_scope!r}")
            item = bounced.pop(match_idx)
            state["bounced"] = bounced
            commit_oid, err = _resolve_commit_oid(root, clean_branch)
            prev_oid = str(item.get("commit_oid") or "")
            eff_oid = commit_oid or prev_oid
            if err and not eff_oid:
                raise MergeTrainError(f"Cannot retry branch {clean_branch!r}: {err}")
            eff_receipt = (
                str(verify_receipt_sha).strip()
                if verify_receipt_sha is not None
                else str(item.get("verify_receipt_sha") or "")
            )
            requeue: dict[str, Any] = {
                "branch": clean_branch,
                "commit_oid": eff_oid,
                "card_id": str(item.get("card_id") or ""),
                "epic": str(item.get("epic") or ""),
                "agent": str(item.get("agent") or ""),
                "verify_receipt_sha": eff_receipt,
                "scope_id": target_scope,
                "enqueued_at": _utc_now_iso(),
                "retries": int(item.get("retries") or 0) + 1,
            }
            if owns_paths is not None:
                requeue["owns_paths"] = [str(p).strip() for p in owns_paths if str(p).strip()]
            elif item.get("owns_paths") is not None:
                requeue["owns_paths"] = list(item["owns_paths"])

            if imported_contract_shas is not None:
                norm_pins = _normalize_imported_contract_shas(imported_contract_shas)
                if norm_pins:
                    requeue["imported_contract_shas"] = norm_pins
                detail["contract_pins_refreshed"] = True
            elif eff_oid != prev_oid:
                detail["stale_contract_pins_cleared"] = bool(item.get("imported_contract_shas"))
            elif item.get("imported_contract_shas") is not None:
                requeue["imported_contract_shas"] = dict(item["imported_contract_shas"])

            state["queue"].append(requeue)
            detail["branch"] = clean_branch
        elif clean_action == "skip_branch":
            clean_branch = _validate_ref_name(branch or "", label="branch")
            queue = list(state.get("queue") or [])
            bounced = list(state.get("bounced") or [])
            q_idx = next(
                (i for i, q in enumerate(queue) if q.get("branch") == clean_branch),
                None,
            )
            b_idx = next(
                (i for i, b in enumerate(bounced) if b.get("branch") == clean_branch),
                None,
            )
            if q_idx is not None:
                target_scope = _resolve_entry_scope(root, queue[q_idx], viewer=viewer)
                if not eff_viewer.can_see(target_scope):
                    raise PermissionError(f"Viewer cannot access branch {clean_branch!r} in scope {target_scope!r}")
                item = queue.pop(q_idx)
                state["queue"] = queue
                skipped_from = "queue"
            elif b_idx is not None:
                target_scope = _resolve_entry_scope(root, bounced[b_idx], viewer=viewer)
                if not eff_viewer.can_see(target_scope):
                    raise PermissionError(f"Viewer cannot access branch {clean_branch!r} in scope {target_scope!r}")
                item = bounced.pop(b_idx)
                state["bounced"] = bounced
                skipped_from = "bounced"
            else:
                raise MergeTrainError(f"Branch {clean_branch!r} not found in queue or bounced list")
            item["scope_id"] = target_scope
            item["skipped_from"] = skipped_from
            item["skipped_by"] = clean_actor
            item["skipped_reason"] = str(reason or "")
            item["skipped_at"] = _utc_now_iso()
            state.setdefault("skipped", []).append(item)
            detail["branch"] = clean_branch
            detail["skipped_from"] = skipped_from

        state["epoch"] = actual_epoch + 1
        state.setdefault("history", []).append(
            {
                "action": clean_action,
                "actor": clean_actor,
                "reason": str(reason or ""),
                "epoch": state["epoch"],
                "detail": detail,
                "ts": _utc_now_iso(),
            }
        )
        _save_state_unlocked(root, eff_tier, state)
        return {
            "ok": True,
            "tier": eff_tier,
            "action": clean_action,
            "epoch": state["epoch"],
            "paused": bool(state["paused"]),
            "batch_cap": int(state["batch_cap"]),
            "batch_size": int(state["batch_size"]),
            "queue_length": len(state.get("queue") or []),
            "detail": detail,
        }


def _try_speculative_batch(
    root: Path,
    base_commit: str,
    batch: list[dict[str, Any]],
    *,
    verify_tree_fn: Callable[[Path, str, list[dict[str, Any]]], Any] | None,
    prefix_cache: dict[tuple[str, tuple[str, ...]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Attempt to merge ``batch`` sequentially in memory and verify the final combined tree."""
    curr_commit = base_commit
    curr_tree = ""
    oid_chain: list[str] = []
    for entry in batch:
        b_name = str(entry["branch"])
        b_oid = str(entry["commit_oid"])
        oid_chain.append(b_oid)
        ckey = (base_commit, tuple(oid_chain))
        if prefix_cache is not None and ckey in prefix_cache:
            mres = prefix_cache[ckey]
        else:
            mres = _speculative_merge_two(root, curr_commit, b_oid, b_name)
            if prefix_cache is not None:
                prefix_cache[ckey] = mres
        if not mres["ok"]:
            return {
                "ok": False,
                "failure_kind": mres["reason"],
                "failed_branch": b_name,
                "conflicted_paths": list(mres.get("conflicted_paths") or []),
                "diagnostic": str(mres.get("diagnostic") or ""),
                "head_commit": "",
                "tree_oid": str(mres.get("tree_oid") or ""),
            }
        curr_commit = str(mres["commit_oid"])
        curr_tree = str(mres["tree_oid"])

    v_ok, v_diag = _run_verify_fn(verify_tree_fn, root, curr_tree, batch)
    if not v_ok:
        return {
            "ok": False,
            "failure_kind": "verify_failed",
            "failed_branch": "",
            "conflicted_paths": [],
            "diagnostic": v_diag,
            "head_commit": "",
            "tree_oid": curr_tree,
        }
    return {
        "ok": True,
        "failure_kind": "",
        "failed_branch": "",
        "conflicted_paths": [],
        "diagnostic": "",
        "head_commit": curr_commit,
        "tree_oid": curr_tree,
    }


def _emit_landed_cortex_facts_best_effort(
    root: Path,
    landed_entries: Sequence[Mapping[str, Any]],
    *,
    tier: str,
    target_ref: str,
    actor: str,
) -> None:
    if not landed_entries:
        return
    try:
        if __package__:
            from . import cns_cortex
        else:  # pragma: no cover - direct framework/ import path
            import cns_cortex  # type: ignore[no-redef]
    except Exception:  # noqa: BLE001
        return
    for item in landed_entries:
        try:
            branch = str(item.get("branch") or "")
            if not branch:
                continue
            item_scope = _resolve_entry_scope(root, item)
            cns_cortex.publish_fact(
                root,
                fact_type="LANDED",
                target_key=f"branch:{branch}",
                payload={
                    "summary": f"Landed {branch} on {target_ref} (tier={tier})",
                    "card_id": str(item.get("card_id") or ""),
                    "landed_commit": str(item.get("landed_commit") or ""),
                    "tier": tier,
                },
                scope_id=item_scope,
                verify_receipt_sha=str(item.get("verify_receipt_sha") or ""),
                author=actor,
                post_board_message=False,
            )
        except Exception:  # noqa: BLE001
            continue


def _collect_landed_contract_hazards(
    root: Path,
    *,
    entry_scopes: set[str],
) -> dict[str, dict[str, list[dict[str, Any]]]]:
    """Load visible ``CONTRACT_CHANGED`` (folded to latest ``seq`` per ``(scope, key)``) and ``FALSIFIED(rank=3)`` facts."""
    if not entry_scopes:
        return {}
    try:
        if __package__:
            from . import cns_cortex
        else:  # pragma: no cover
            import cns_cortex  # type: ignore[no-redef]
    except Exception:  # noqa: BLE001
        return {}

    falsified_by_scope_key: dict[tuple[str, str], list[dict[str, Any]]] = {}
    latest_contract_by_scope_key: dict[tuple[str, str], dict[str, Any]] = {}
    historical_old_shas_by_scope_key: dict[tuple[str, str], set[str]] = {}
    probe_scopes = set(entry_scopes) | {cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE}
    viewer = cns_storage.ViewerContext.create(
        viewer_id="merge_train_stale_contract_preflight",
        visible=frozenset(probe_scopes),
    )

    cursor: str | None = None
    seen_cursors: set[str] = set()
    while True:
        try:
            listed = cns_cortex.list_cortex_facts(root, viewer=viewer, limit=1000, cursor=cursor)
        except Exception:  # noqa: BLE001
            break
        for rec in listed.get("facts") or ():
            if not isinstance(rec, Mapping) or rec.get("invalidated"):
                continue
            ftype = str(rec.get("fact_type") or "").strip().upper()
            if ftype not in ("CONTRACT_CHANGED", "FALSIFIED"):
                continue
            f_sc = cns_storage.normalize_scope_id(
                str(rec.get("scope_id") or cns_storage.SCOPE_LOCAL_PRIVATE)
            )
            payload = rec.get("payload") if isinstance(rec.get("payload"), Mapping) else {}
            if ftype == "FALSIFIED":
                rcpt_sha = str(rec.get("verify_receipt_sha") or "").strip()
                rank_val = payload.get("rank")
                mark_val = str(payload.get("epistemic_mark") or "").strip().lower()
                is_rank3 = (
                    payload.get("receipt_verified") is True
                    or (rank_val == 3 and not isinstance(rank_val, bool) and (not rcpt_sha or payload.get("receipt_verified") is not False))
                    or (mark_val == "kernel" and payload.get("receipt_verified") is not False)
                )
                if not is_rank3 and rcpt_sha:
                    ver = cns_cortex.verify_cortex_receipt(root, rcpt_sha, scope_id=f_sc, viewer=viewer)
                    is_rank3 = bool(ver.get("valid"))
                if not is_rank3:
                    continue

            tkey_raw = str(rec.get("target_key") or "").strip()
            if not tkey_raw:
                continue
            try:
                norm_tkey = cns_path_trie.parse_lease_key(tkey_raw).normalized
            except ValueError:
                norm_tkey = tkey_raw
            old_sha = _normalize_contract_sha(
                payload.get("old_sha") or payload.get("old_contract_sha") or payload.get("old_sha8")
            )
            new_sha = _normalize_contract_sha(
                payload.get("new_sha")
                or payload.get("new_contract_sha")
                or payload.get("contract_sha")
                or payload.get("new_sha8")
            )
            rec_seq = int(rec.get("seq") or 0)
            rec_fid = str(rec.get("fact_id") or "")
            skey = (f_sc, norm_tkey)
            if ftype == "FALSIFIED":
                falsified_by_scope_key.setdefault(skey, []).append(
                    {
                        "fact_id": rec_fid,
                        "fact_type": ftype,
                        "scope_id": f_sc,
                        "target_key": norm_tkey,
                        "old_sha": old_sha,
                        "new_sha": new_sha,
                        "seq": rec_seq,
                    }
                )
            else:
                if old_sha:
                    historical_old_shas_by_scope_key.setdefault(skey, set()).add(old_sha)
                prev_latest = latest_contract_by_scope_key.get(skey)
                if prev_latest is None or (rec_seq, rec_fid) >= (int(prev_latest["seq"]), str(prev_latest["fact_id"])):
                    latest_contract_by_scope_key[skey] = {
                        "fact_id": rec_fid,
                        "fact_type": "CONTRACT_CHANGED",
                        "scope_id": f_sc,
                        "target_key": norm_tkey,
                        "old_sha": old_sha,
                        "new_sha": new_sha,
                        "seq": rec_seq,
                    }

        has_more = bool(listed.get("has_more"))
        next_cursor = listed.get("next_cursor")
        if not has_more or next_cursor is None:
            break
        nc_str = str(next_cursor).strip()
        if not nc_str or nc_str in seen_cursors:
            break
        seen_cursors.add(nc_str)
        cursor = nc_str

    hazards_by_fact_scope: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for (f_sc, norm_tkey), f_list in falsified_by_scope_key.items():
        hazards_by_fact_scope.setdefault(f_sc, {}).setdefault(norm_tkey, []).extend(f_list)
    for (f_sc, norm_tkey), latest_cc in latest_contract_by_scope_key.items():
        cc_rec = dict(latest_cc)
        cc_rec["historical_old_shas"] = sorted(
            historical_old_shas_by_scope_key.get((f_sc, norm_tkey), set())
        )
        hazards_by_fact_scope.setdefault(f_sc, {}).setdefault(norm_tkey, []).append(cc_rec)
    return hazards_by_fact_scope


def _check_entry_stale_contracts(
    entry: Mapping[str, Any],
    *,
    entry_scope: str,
    hazards_by_fact_scope: Mapping[str, Mapping[str, list[dict[str, Any]]]],
) -> list[dict[str, Any]]:
    """Intersect ``entry['imported_contract_shas']`` against visible ``ScopeLattice.leq`` landed contract hazards."""
    imported = _normalize_imported_contract_shas(entry.get("imported_contract_shas"))
    if not imported:
        return []
    hits: list[dict[str, Any]] = []
    for fact_scope, by_key in hazards_by_fact_scope.items():
        # Zero-Back-Edge PRIV-06: local_private contract deltas NEVER evict or touch public branches!
        if fact_scope != entry_scope and not _SCOPE_LATTICE.leq(fact_scope, entry_scope):
            continue
        for imp_key, pinned_sha in imported.items():
            for haz in by_key.get(imp_key, ()):
                if haz["fact_type"] == "FALSIFIED":
                    hits.append(
                        {
                            "key": imp_key,
                            "imported_sha": pinned_sha,
                            "hazard_type": "FALSIFIED",
                            "fact_id": haz["fact_id"],
                        }
                    )
                else:
                    h_new = haz["new_sha"]
                    hist_olds = haz.get("historical_old_shas") or ([haz["old_sha"]] if haz.get("old_sha") else [])
                    is_stale = False
                    if h_new:
                        if not (h_new.startswith(pinned_sha) or pinned_sha.startswith(h_new)):
                            is_stale = True
                    elif any(
                        ho and (ho.startswith(pinned_sha) or pinned_sha.startswith(ho))
                        for ho in hist_olds
                    ):
                        is_stale = True
                    if is_stale:
                        hits.append(
                            {
                                "key": imp_key,
                                "imported_sha": pinned_sha,
                                "landed_new_sha": h_new,
                                "hazard_type": "CONTRACT_CHANGED",
                                "fact_id": haz["fact_id"],
                            }
                        )
    return hits


def run_merge_train(
    repo_root: Path | str,
    *,
    tier: str = "main",
    target_ref: str = "refs/heads/main",
    verify_tree_fn: Callable[[Path, str, list[dict[str, Any]]], Any] | None = None,
    max_batch_size: int | None = None,
    audit_outside_conflict: bool = True,
    allow_unverified: bool = False,
    stale_contract_preflight: bool | None = None,
    actor: str = "merge-train",
    cfg: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Dequeue up to ``B`` branches, preflight-evict ``STALE_CONTRACT``, merge speculatively, bisect on failure, and CAS-update ``target_ref``.

    Enforces Lean #98 ``evaluate_merge_train_batch_gate`` on every candidate and batch.
    Scales effective ``MAX_BATCH_CAP`` from ``32`` up to configured ``disjoint_batch_cap`` (``64..128``)
    when ``PathRadixTrie`` proves queued candidate ``owns_paths`` are pairwise disjoint.
    """
    eff_tier = _validate_tier(tier)
    safe_target = _validate_ref_name(target_ref, label="target_ref")
    root = _resolve_root(repo_root)
    mt_cfg = load_merge_train_config(root, cfg=cfg, warn_on_fallback=False)
    eff_stale_preflight = (
        bool(stale_contract_preflight)
        if stale_contract_preflight is not None
        else bool(mt_cfg["stale_contract_preflight"])
    )

    git_check = cns_merge_audit.check_git_merge_tree_supported(root)
    if not git_check["supported"]:
        return {
            "ok": False,
            "status": "git_version_unsupported",
            "tier": eff_tier,
            "diagnostic": str(git_check["diagnostic"]),
            "landed": [],
            "bounced": [],
            "stale_contract_evicted": [],
            "bisect_steps": 0,
        }

    landed_entries: list[dict[str, Any]] = []
    bounced_entries: list[dict[str, Any]] = []
    bisect_bounced_entries: list[dict[str, Any]] = []
    stale_evicted_entries: list[dict[str, Any]] = []
    summary: dict[str, Any] = {}
    final_epoch = 0

    with cns_board._flock_path(_lock_path(root, eff_tier)):
        state = _load_state_unlocked(root, eff_tier, cfg=cfg)
        if state["paused"]:
            return {
                "ok": True,
                "status": "paused",
                "tier": eff_tier,
                "epoch": state["epoch"],
                "landed": [],
                "bounced": [],
                "stale_contract_evicted": [],
                "bisect_steps": 0,
            }
        queue = list(state.get("queue") or [])
        if not queue:
            return {
                "ok": True,
                "status": "empty",
                "tier": eff_tier,
                "epoch": state["epoch"],
                "landed": [],
                "bounced": [],
                "stale_contract_evicted": [],
                "bisect_steps": 0,
            }

        std_cap = int(state["batch_cap"])
        disjoint_cap = max(std_cap, int(mt_cfg["disjoint_batch_cap"]))
        probe_len = min(
            len(queue),
            disjoint_cap,
            int(max_batch_size) if max_batch_size is not None else int(state["batch_size"]),
        )
        disjoint_probe_len = min(
            len(queue),
            disjoint_cap,
            int(max_batch_size) if max_batch_size is not None else max(probe_len, min(disjoint_cap, int(state["batch_size"]) * 2)),
        )
        is_disjoint_prefix = disjoint_probe_len > 0 and batch_paths_are_trie_disjoint(queue[:disjoint_probe_len])
        effective_cap = disjoint_cap if is_disjoint_prefix else std_cap
        if max_batch_size is not None:
            eff_b = min(effective_cap, int(max_batch_size))
        else:
            eff_b = min(effective_cap, int(state["batch_size"]))
        eff_b = max(MIN_BATCH_CAP, eff_b)
        batch = queue[:eff_b]
        remaining_queue = queue[eff_b:]

        resolved_oids = _resolve_commit_oids_batch(
            root,
            [safe_target, *(str(e.get("branch") or "") for e in batch)],
        )
        base_oid = resolved_oids.get(safe_target)
        base_err = ""
        if base_oid is None:
            base_oid, base_err = _resolve_commit_oid(root, safe_target)
        if base_oid is None:
            return {
                "ok": False,
                "status": "target_ref_missing",
                "tier": eff_tier,
                "diagnostic": base_err,
                "landed": [],
                "bounced": [],
                "stale_contract_evicted": [],
                "bisect_steps": 0,
            }

        bisect_steps = 0
        pending_branches: set[str] = {str(e["branch"]) for e in batch}

        def _persist_incremental_unlocked() -> None:
            state["queue"] = [e for e in batch if str(e["branch"]) in pending_branches] + remaining_queue
            state["landed"] = list(state.get("landed") or [])
            state["bounced"] = list(state.get("bounced") or [])
            state["epoch"] = int(state["epoch"]) + 1
            _save_state_unlocked(root, eff_tier, state)

        hazards_by_scope: dict[str, dict[str, list[dict[str, Any]]]] = {}
        if eff_stale_preflight and any(e.get("imported_contract_shas") for e in batch):
            batch_scopes = {_resolve_entry_scope(root, e) for e in batch}
            hazards_by_scope = _collect_landed_contract_hazards(root, entry_scopes=batch_scopes)

        clean_candidates: list[dict[str, Any]] = []
        for entry in batch:
            b_name = str(entry["branch"])
            b_oid = resolved_oids.get(b_name)
            r_err = ""
            if b_oid is None:
                b_oid, r_err = _resolve_commit_oid(root, b_name)
            if b_oid is None:
                pending_branches.discard(b_name)
                b_rec = {
                    **entry,
                    "reason": "branch_missing",
                    "diagnostic": r_err,
                    "conflicted_paths": [],
                    "outside_conflict_paths": [],
                    "bounced_at": _utc_now_iso(),
                }
                bounced_entries.append(b_rec)
                state.setdefault("bounced", []).append(b_rec)
                continue
            entry = {**entry, "commit_oid": b_oid}

            if eff_stale_preflight and entry.get("imported_contract_shas"):
                entry_sc = _resolve_entry_scope(root, entry)
                stale_hits = _check_entry_stale_contracts(
                    entry,
                    entry_scope=entry_sc,
                    hazards_by_fact_scope=hazards_by_scope,
                )
                if stale_hits:
                    pending_branches.discard(b_name)
                    stale_keys_str = ", ".join(h["key"] for h in stale_hits)
                    b_rec = {
                        **entry,
                        "reason": "stale_contract",
                        "eviction_code": "STALE_CONTRACT",
                        "requeue_eligible": True,
                        "stale_contracts": stale_hits,
                        "diagnostic": f"STALE_CONTRACT pre-bisect short-circuit on {stale_keys_str}",
                        "conflicted_paths": [],
                        "outside_conflict_paths": [],
                        "bounced_at": _utc_now_iso(),
                    }
                    stale_evicted_entries.append(b_rec)
                    bounced_entries.append(b_rec)
                    state.setdefault("bounced", []).append(b_rec)
                    continue
            receipt_ok = bool(allow_unverified) or _is_valid_receipt_sha(str(entry.get("verify_receipt_sha") or ""))
            outside_ok = True
            outside_paths: list[str] = []
            outside_diag = ""
            outside_status = ""
            if receipt_ok and audit_outside_conflict:
                aud = _evaluate_outside_conflict_if_merge(root, b_oid)
                if not aud["ok"]:
                    outside_ok = False
                    outside_status = str(aud["status"])
                    outside_paths = list(aud.get("outside_conflict_paths") or [])
                    outside_diag = str(aud.get("diagnostic") or "")
            pre_gate = cns_hyperscale_gates.evaluate_merge_train_batch_gate(
                merge_tree_clean=True,
                batch_ci_green=True,
                outside_conflict_clean=outside_ok,
                batch_size_gt_1=False,
                base_head_match=True,
                receipt_sha_valid=receipt_ok,
            )
            if pre_gate != "land_batch":
                pending_branches.discard(b_name)
                b_reason = pre_gate if pre_gate == "deny_invalid_receipt" else (outside_status or pre_gate)
                b_diag = (
                    "Missing or invalid verify_receipt_sha (pass allow_unverified=True only for local tests)"
                    if pre_gate == "deny_invalid_receipt"
                    else outside_diag
                )
                b_rec = {
                    **entry,
                    "reason": b_reason,
                    "diagnostic": b_diag,
                    "conflicted_paths": [],
                    "outside_conflict_paths": outside_paths,
                    "bounced_at": _utc_now_iso(),
                }
                bounced_entries.append(b_rec)
                state.setdefault("bounced", []).append(b_rec)
                continue
            clean_candidates.append(entry)

        curr_base_oid = base_oid
        prefix_merge_cache: dict[tuple[str, tuple[str, ...]], dict[str, Any]] = {}

        def _bisect_and_land(entries: list[dict[str, Any]]) -> None:
            nonlocal curr_base_oid, bisect_steps
            if not entries:
                return
            bisect_steps += 1
            res = _try_speculative_batch(
                root,
                curr_base_oid,
                entries,
                verify_tree_fn=verify_tree_fn,
                prefix_cache=prefix_merge_cache,
            )
            merge_ok = bool(res["ok"]) or str(res.get("failure_kind")) == "verify_failed"
            ci_ok = bool(res["ok"]) or str(res.get("failure_kind")) != "verify_failed"
            live_oid, _ = _resolve_commit_oid(root, safe_target)
            base_ok = live_oid == curr_base_oid
            receipt_ok = bool(allow_unverified) or all(
                _is_valid_receipt_sha(str(e.get("verify_receipt_sha") or "")) for e in entries
            )
            gate_dec = cns_hyperscale_gates.evaluate_merge_train_batch_gate(
                merge_tree_clean=merge_ok,
                batch_ci_green=ci_ok,
                outside_conflict_clean=True,
                batch_size_gt_1=(len(entries) > 1),
                base_head_match=base_ok,
                receipt_sha_valid=receipt_ok,
            )
            if gate_dec == "land_batch":
                cas_ok, cas_err = _atomic_update_ref_cas(
                    root,
                    safe_target,
                    str(res["head_commit"]),
                    curr_base_oid,
                    reason=f"cns merge-train ({eff_tier}): land {len(entries)} branch(es)",
                )
                if not cas_ok:
                    raise MergeTrainCasError(
                        f"Atomic CAS update failed for {safe_target}: {cas_err}",
                        tier=eff_tier,
                    )
                curr_base_oid = str(res["head_commit"])
                ts = _utc_now_iso()
                for item in entries:
                    pending_branches.discard(str(item["branch"]))
                    l_rec = {
                        **item,
                        "landed_commit": curr_base_oid,
                        "landed_at": ts,
                        "tier": eff_tier,
                    }
                    landed_entries.append(l_rec)
                    state.setdefault("landed", []).append(l_rec)
                # Persist immediately after each clean half lands so a later CAS failure
                # never leaves already-landed branches orphaned in state["queue"].
                _persist_incremental_unlocked()
                return
            if gate_dec == "rebase_stale_base":
                raise MergeTrainCasError(
                    f"Target ref {safe_target} moved concurrently (expected {curr_base_oid}, got {live_oid})",
                    tier=eff_tier,
                )
            if gate_dec == "deny_invalid_receipt" or gate_dec == "evict_branch" or len(entries) == 1:
                bad = entries[0]
                pending_branches.discard(str(bad["branch"]))
                b_rec = {
                    **bad,
                    "reason": str(res.get("failure_kind") or gate_dec),
                    "diagnostic": str(res.get("diagnostic") or ""),
                    "conflicted_paths": list(res.get("conflicted_paths") or []),
                    "outside_conflict_paths": [],
                    "bounced_at": _utc_now_iso(),
                }
                bounced_entries.append(b_rec)
                bisect_bounced_entries.append(b_rec)
                state.setdefault("bounced", []).append(b_rec)
                return
            # Deterministic O(log B) binary bisection.
            mid = len(entries) // 2
            _bisect_and_land(entries[:mid])
            _bisect_and_land(entries[mid:])

        if clean_candidates:
            _bisect_and_land(clean_candidates)

        if clean_candidates:
            all_clean = len(bisect_bounced_entries) == 0
            ran_full = len(batch) >= eff_b
            next_b = _next_adaptive_batch_size(
                int(state["batch_size"]),
                batch_cap=effective_cap,
                all_clean=all_clean,
                ran_full_batch=ran_full,
                disjoint_trie=is_disjoint_prefix,
            )
        elif stale_evicted_entries and len(bounced_entries) == len(stale_evicted_entries):
            all_clean = True
            next_b = min(effective_cap, int(state["batch_size"]))
        else:
            all_clean = False
            next_b = _next_adaptive_batch_size(
                int(state["batch_size"]),
                batch_cap=effective_cap,
                all_clean=False,
                ran_full_batch=False,
                disjoint_trie=is_disjoint_prefix,
            )
        state["queue"] = remaining_queue
        max_cfg_cap = int(mt_cfg.get("max_batch_cap", MAX_BATCH_CAP))
        state["batch_size"] = min(max_cfg_cap, next_b) if is_disjoint_prefix else min(int(state["batch_cap"]), next_b)
        state["epoch"] = int(state["epoch"]) + 1
        summary = {
            "status": "landed" if (landed_entries and not bounced_entries) else ("partial" if landed_entries else "bounced"),
            "tier": eff_tier,
            "target_ref": safe_target,
            "old_oid": base_oid,
            "new_oid": curr_base_oid,
            "batch_attempted": len(batch),
            "effective_batch_cap": effective_cap,
            "disjoint_trie_batch": is_disjoint_prefix,
            "landed_count": len(landed_entries),
            "bounced_count": len(bounced_entries),
            "stale_contract_evicted_count": len(stale_evicted_entries),
            "bisect_steps": bisect_steps,
            "next_batch_size": next_b,
            "actor": actor,
            "ts": _utc_now_iso(),
        }
        state["last_run"] = summary
        state.setdefault("history", []).append(summary)
        final_epoch = int(state["epoch"])
        _save_state_unlocked(root, eff_tier, state)

    # Best-effort LANDED fact emission to Shared Cortex outside merge-train lock.
    _emit_landed_cortex_facts_best_effort(
        root,
        landed_entries,
        tier=eff_tier,
        target_ref=safe_target,
        actor=actor,
    )

    return {
        "ok": True,
        **summary,
        "epoch": final_epoch,
        "landed": landed_entries,
        "bounced": bounced_entries,
        "stale_contract_evicted": stale_evicted_entries,
    }


def promote_branch_to_tier(
    repo_root: Path | str,
    branch: str,
    *,
    tier: str = "area",
    target_ref: str = "refs/heads/main",
    card_id: str = "",
    epic: str = "",
    agent: str = "",
    verify_receipt_sha: str = "",
    scope_id: str | None = None,
    owns_paths: Sequence[str] | None = None,
    imported_contract_shas: Mapping[str, str] | Sequence[str] | None = None,
    verify_tree_fn: Callable[[Path, str, list[dict[str, Any]]], Any] | None = None,
    max_batch_size: int | None = None,
    audit_outside_conflict: bool = True,
    allow_unverified: bool = False,
    stale_contract_preflight: bool | None = None,
    actor: str = "merge-train",
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Enqueue a single integration branch into ``tier`` and run the merge train onto ``target_ref``."""
    enq = enqueue_branch(
        repo_root,
        branch,
        tier=tier,
        card_id=card_id,
        epic=epic,
        agent=agent,
        verify_receipt_sha=verify_receipt_sha,
        scope_id=scope_id,
        owns_paths=owns_paths,
        imported_contract_shas=imported_contract_shas,
        viewer=viewer,
    )
    run_res = run_merge_train(
        repo_root,
        tier=tier,
        target_ref=target_ref,
        verify_tree_fn=verify_tree_fn,
        max_batch_size=max_batch_size,
        audit_outside_conflict=audit_outside_conflict,
        allow_unverified=allow_unverified,
        stale_contract_preflight=stale_contract_preflight,
        actor=actor,
    )
    return {
        "ok": bool(run_res.get("ok")),
        "enqueue": enq,
        **run_res,
    }
