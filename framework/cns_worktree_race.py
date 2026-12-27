# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Best-of-N worktree race, ranked SHA-256 compare, and atomic CAS land engine.

Pure Python 3.9+ stdlib + sibling SwarmCNS modules only. Coordinates isolated
candidate worktrees forked from an immutable ``fork_sha``, binds verification
receipts strictly to each slot's clean commit SHA, evaluates the finite
deterministic land gate (ready for Lean 4 ``WorktreeRaceLandGateMatrix.lean``),
and lands winners via detached ``--no-ff`` merge + atomic 3-arg
``git update-ref`` CAS without ever deleting loser branches.

Manifests live in ``0o600`` ``.cns-local/worktree_races/<race_id>.json`` (with
dual-read for legacy ``.eos-local/``) written via the Storage SPI
(``ArtifactStoreProvider.write_cas``) under ``cns_worktree.worktree_lineage_lock``.
"""

from __future__ import annotations

import contextlib
import datetime as _dt
import json
import os
import re
import secrets
import subprocess
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

try:
    import cns_config
    import cns_proof
    import cns_storage
    import cns_storage_git  # noqa: F401 - registers default git_plain backend
    import cns_worktree
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_config, cns_proof, cns_storage, cns_worktree
    from . import cns_storage_git  # type: ignore[no-redef,F401]


WORKTREE_RACE_MANIFEST_VERSION: int = 1
DEFAULT_MAX_RACE_SLOTS: int = 8
RACE_BRANCH_PREFIX: str = "cns/race"
RACE_MANIFEST_DIRNAME: str = "worktree_races"
RACE_EXCLUDE_PATTERN: str = ".cns-local/worktree_races/"
_GIT_TIMEOUT_SECONDS: int = 60

VERIFY_STATE_RANK: dict[str, int] = {
    "verified": 3,
    "not_run": 2,
    "stale": 1,
    "failed": 0,
}

WORKTREE_RACE_LAND_GATE_DECISIONS: tuple[str, ...] = (
    "allow_land_detached_cas",
    "allow_land_checked_out",
    "deny_winner_dirty",
    "deny_head_sha_mismatch",
    "deny_base_drift",
    "deny_unverified_winner",
    "deny_checked_out_target_unsafe",
    "deny_loser_branch_deletion",
)

_HEX_OID_RE = re.compile(r"^[0-9a-f]{40,64}$")
_SHA256_HEX_RE = re.compile(r"^(?:sha256:)?([0-9a-fA-F]{64})$")
_SAFE_RACE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SAFE_LABEL_CLEAN_RE = re.compile(r"[^a-z0-9-]+")
_CTRL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")


class WorktreeRaceError(RuntimeError):
    """Raised when a worktree race operation fails validation or refuses unsafe state."""


def evaluate_worktree_race_land_gate(
    winner_is_clean: bool,
    head_matches_expected: bool,
    base_matches_expected: bool,
    allow_base_advance: bool,
    winner_verified: bool,
    allow_unverified: bool,
    target_checked_out: bool,
    target_clean_and_allowed: bool,
    request_delete_loser_branches: bool = False,
) -> dict[str, Any]:
    """Pure 512-state finite decision matrix for ``cns worktree land``.

    Guarantees (matching Lean 4 ``WorktreeRaceLandGateMatrix.lean``):
      - Requesting loser-branch deletion is always refused.
      - Dirty winner worktree is always refused.
      - Winner HEAD != expected SHA is always refused.
      - Base drift without explicit ``allow_base_advance`` is always refused.
      - Unverified winner without explicit ``allow_unverified`` is always refused.
      - Checked-out target without clean tree + explicit opt-in is always refused.
      - ``delete_loser_branches`` is ``False`` on every possible input.
    """
    if bool(request_delete_loser_branches):
        return {
            "decision": "deny_loser_branch_deletion",
            "allow": False,
            "delete_loser_branches": False,
        }
    if not bool(winner_is_clean):
        return {
            "decision": "deny_winner_dirty",
            "allow": False,
            "delete_loser_branches": False,
        }
    if not bool(head_matches_expected):
        return {
            "decision": "deny_head_sha_mismatch",
            "allow": False,
            "delete_loser_branches": False,
        }
    if not bool(base_matches_expected) and not bool(allow_base_advance):
        return {
            "decision": "deny_base_drift",
            "allow": False,
            "delete_loser_branches": False,
        }
    if not bool(winner_verified) and not bool(allow_unverified):
        return {
            "decision": "deny_unverified_winner",
            "allow": False,
            "delete_loser_branches": False,
        }
    if bool(target_checked_out):
        if not bool(target_clean_and_allowed):
            return {
                "decision": "deny_checked_out_target_unsafe",
                "allow": False,
                "delete_loser_branches": False,
            }
        return {
            "decision": "allow_land_checked_out",
            "allow": True,
            "delete_loser_branches": False,
        }
    return {
        "decision": "allow_land_detached_cas",
        "allow": True,
        "delete_loser_branches": False,
    }


def _utc_iso() -> str:
    return (
        _dt.datetime.now(tz=_dt.timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _utc_compact_ts() -> str:
    return _dt.datetime.now(tz=_dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _has_control_chars(value: str) -> bool:
    return bool(_CTRL_CHAR_RE.search(value))


def _sanitize_label(raw: str, *, fallback: str) -> str:
    cleaned = str(raw or "").strip().lower()
    cleaned = _SAFE_LABEL_CLEAN_RE.sub("-", cleaned)
    cleaned = re.sub(r"-{2,}", "-", cleaned).strip("-")
    if len(cleaned) > 32:
        cleaned = cleaned[:32].rstrip("-")
    return cleaned or fallback


def _validate_race_id(race_id: str) -> str:
    clean = str(race_id or "").strip()
    if (
        not clean
        or _has_control_chars(clean)
        or ".." in clean
        or "/" in clean
        or "\\" in clean
        or not _SAFE_RACE_ID_RE.fullmatch(clean)
    ):
        raise WorktreeRaceError(f"Invalid race_id {race_id!r}")
    return clean


def _normalize_branch_name(ref: str) -> str:
    clean = str(ref or "").strip()
    if clean.startswith("refs/heads/"):
        clean = clean[len("refs/heads/") :]
    return clean


def _git_env() -> dict[str, str]:
    env = dict(os.environ)
    env["LC_ALL"] = "C"
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_OPTIONAL_LOCKS"] = "0"
    return env


def _run_git(
    cwd: Path,
    args: Sequence[str],
    *,
    env: dict[str, str] | None = None,
    timeout: int = _GIT_TIMEOUT_SECONDS,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        shell=False,
        env=env if env is not None else _git_env(),
        timeout=timeout,
    )


def _resolve_commit_oid(primary: Path, ref: str, *, label: str) -> str:
    clean = str(ref or "").strip()
    if not clean or _has_control_chars(clean) or clean.startswith("-"):
        raise WorktreeRaceError(f"Invalid {label}: {ref!r}")
    proc = _run_git(primary, ["rev-parse", "--verify", "--quiet", f"{clean}^{{commit}}"])
    oid = proc.stdout.strip().lower()
    if proc.returncode != 0 or not _HEX_OID_RE.fullmatch(oid):
        raise WorktreeRaceError(f"Cannot resolve {label} {ref!r} to a commit in {primary}")
    return oid


def _resolve_base_ref(primary: Path, base_ref: str | None) -> tuple[str, str]:
    """Return ``(base_branch_name, fork_sha)``."""
    raw = str(base_ref or "").strip()
    if not raw:
        cfg_wt = cns_worktree.get_worktree_settings(primary)
        raw = str(cfg_wt.get("default_target") or "").strip()
    if not raw:
        sym = _run_git(primary, ["symbolic-ref", "--quiet", "--short", "HEAD"])
        if sym.returncode == 0 and sym.stdout.strip():
            raw = sym.stdout.strip()
        else:
            raw = "HEAD"
    if _has_control_chars(raw) or raw.startswith("-"):
        raise WorktreeRaceError(f"Invalid base_ref {base_ref!r}")

    fork_sha = _resolve_commit_oid(primary, raw, label="base_ref")
    branch_name = _normalize_branch_name(raw)
    if branch_name == "HEAD":
        sym = _run_git(primary, ["symbolic-ref", "--quiet", "--short", "HEAD"])
        if sym.returncode == 0 and sym.stdout.strip():
            branch_name = sym.stdout.strip()
    return (branch_name, fork_sha)


def _get_max_race_slots(primary: Path) -> int:
    try:
        cfg = cns_config.load_config(primary)
    except Exception:
        cfg = {}
    if isinstance(cfg, dict):
        raw_plural = cfg.get("worktrees")
        if isinstance(raw_plural, dict) and raw_plural.get("max_race_slots") is not None:
            raw_val = raw_plural["max_race_slots"]
            if not isinstance(raw_val, bool):
                try:
                    parsed = int(raw_val)
                    if 1 <= parsed <= 64:
                        return parsed
                except (TypeError, ValueError):
                    pass
    return DEFAULT_MAX_RACE_SLOTS


def _race_dirs(primary: Path) -> list[Path]:
    """Return candidate race manifest dirs (canonical ``.cns-local`` first, then legacy)."""
    dirs: list[Path] = []
    for state_name in (".cns-local", ".eos-local"):
        state_dir = primary / state_name
        if state_dir.is_symlink():
            raise WorktreeRaceError(f"Refusing symlinked state directory: {state_dir}")
        rdir = state_dir / RACE_MANIFEST_DIRNAME
        if rdir.is_symlink():
            raise WorktreeRaceError(f"Refusing symlinked race manifest directory: {rdir}")
        dirs.append(rdir)
    return dirs


def _primary_race_manifest_path(primary: Path, race_id: str) -> Path:
    safe_id = _validate_race_id(race_id)
    local_dir = cns_worktree._resolve_safe_worktree_local_dir(primary)
    race_dir = local_dir / RACE_MANIFEST_DIRNAME
    if race_dir.is_symlink():
        raise WorktreeRaceError(f"Refusing symlinked race manifest directory: {race_dir}")
    path = race_dir / f"{safe_id}.json"
    if path.is_symlink():
        raise WorktreeRaceError(f"Refusing symlinked race manifest: {path}")
    resolved_local = local_dir.resolve()
    resolved_path = path.resolve()
    if not resolved_path.is_relative_to(resolved_local):
        raise WorktreeRaceError(f"Race manifest escapes {local_dir.name}: {path}")
    return path


def _find_existing_race_manifest_path(primary: Path, race_id: str) -> Path | None:
    safe_id = _validate_race_id(race_id)
    for rdir in _race_dirs(primary):
        cand = rdir / f"{safe_id}.json"
        if cand.is_symlink():
            raise WorktreeRaceError(f"Refusing symlinked race manifest: {cand}")
        if cand.is_file():
            resolved_root = primary.resolve()
            if not cand.resolve().is_relative_to(resolved_root):
                raise WorktreeRaceError(f"Race manifest escapes repository root: {cand}")
            return cand
    return None


def _resolve_worktree_race_viewer(
    viewer: cns_storage.ViewerContext | None = None,
    *,
    is_local_race_manifest: bool = True,
) -> cns_storage.ViewerContext:
    """Resolve caller viewer or bounded local race-manifest viewer (never custom scopes)."""
    if viewer is not None:
        return viewer
    if is_local_race_manifest:
        # Race manifests live in owner-only .cns-local/worktree_races/ (0600, local_private).
        # Never grant repo_private or custom mount:/tenant:/stream: clearance by default.
        return cns_storage.ViewerContext.create(
            viewer_id="worktree_race_local",
            visible=frozenset({cns_storage.SCOPE_LOCAL_PRIVATE}),
        )
    return cns_storage.ViewerContext.public_only(viewer_id="worktree_race")


def _spi_read_json(
    path: Path,
    *,
    repo_root: Path,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    resolved_path = path.resolve()
    resolved_root = repo_root.resolve()
    rel_parts: tuple[str, ...] = ()
    try:
        rel_parts = resolved_path.relative_to(resolved_root).parts
    except ValueError:
        rel_parts = ()
    is_local_manifest = (
        len(rel_parts) >= 3
        and rel_parts[0] in (".cns-local", ".eos-local")
        and rel_parts[1] == RACE_MANIFEST_DIRNAME
    )
    eff_viewer = _resolve_worktree_race_viewer(
        viewer,
        is_local_race_manifest=is_local_manifest,
    )
    reg = cns_storage.StoreRegistry.for_repo(resolved_root)
    ref = reg.to_ref(resolved_path, repo_root=resolved_root, for_write=False)
    provider = reg.get_provider(ref.mount)
    readable = cns_storage.unwrap_readable(provider.read(ref, viewer=eff_viewer))
    raw = (
        readable.content.decode("utf-8", errors="strict")
        if isinstance(readable.content, bytes)
        else str(readable.content)
    )
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise WorktreeRaceError(f"Race manifest must be a JSON object: {path}")
    raw_scope = data.get("scope_id")
    if raw_scope is not None and str(raw_scope).strip():
        declared_scope = str(raw_scope).strip()
        if not cns_storage.is_valid_scope_id(declared_scope) or not eff_viewer.can_see(declared_scope):
            raise cns_storage.ArtifactLockedError(
                f"Race manifest {path.name} is locked (scope={declared_scope!r})",
                ref=ref,
                scope_id=(
                    declared_scope
                    if cns_storage.is_valid_scope_id(declared_scope)
                    else cns_storage.SCOPE_LOCAL_PRIVATE
                ),
                reason="insufficient_viewer_clearance",
            )
    return data


def _spi_write_manifest(path: Path, manifest: dict[str, Any], *, repo_root: Path) -> Path:
    if path.is_symlink():
        raise WorktreeRaceError(f"Refusing symlinked race manifest target: {path}")
    reg = cns_storage.StoreRegistry.for_repo(repo_root)
    ref = reg.to_ref(path.resolve(), repo_root=repo_root.resolve(), for_write=True)
    provider = reg.get_provider(ref.mount)
    serialized = json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
    provider.write_cas(
        ref,
        serialized,
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
        mode=0o600,
    )
    with contextlib.suppress(OSError):
        os.chmod(path, 0o600)
    return path


def load_worktree_race(
    repo_root: Path | str,
    race_id: str,
    *,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Load a race manifest by ``race_id`` (fail closed if missing, locked, or corrupt)."""
    primary = cns_worktree.resolve_primary_repo_root(repo_root)
    path = _find_existing_race_manifest_path(primary, race_id)
    if path is None:
        raise WorktreeRaceError(f"Worktree race manifest not found: {race_id!r}")
    data = _spi_read_json(path, repo_root=primary, viewer=viewer)
    if str(data.get("race_id") or "") != _validate_race_id(race_id):
        raise WorktreeRaceError(f"Race manifest ID mismatch in {path}")
    if not isinstance(data.get("slots"), list):
        raise WorktreeRaceError(f"Race manifest missing slots list: {path}")
    return data


def list_worktree_races(
    repo_root: Path | str,
    *,
    viewer: cns_storage.ViewerContext | None = None,
) -> list[dict[str, Any]]:
    """List race manifests for ``repo_root`` sorted newest-first (read-only, viewer-scoped)."""
    primary = cns_worktree.resolve_primary_repo_root(repo_root)
    seen_ids: set[str] = set()
    races: list[dict[str, Any]] = []
    for rdir in _race_dirs(primary):
        if not rdir.is_dir():
            continue
        for entry in sorted(rdir.iterdir()):
            if entry.is_symlink() or not entry.is_file() or entry.suffix != ".json":
                continue
            try:
                data = _spi_read_json(entry, repo_root=primary, viewer=viewer)
            except (cns_storage.ArtifactLockedError, cns_storage.ArtifactRedactedError):
                continue
            except Exception:
                continue
            rid = str(data.get("race_id") or "").strip()
            if not rid or rid in seen_ids or not isinstance(data.get("slots"), list):
                continue
            seen_ids.add(rid)
            races.append(data)
    races.sort(key=lambda r: (str(r.get("created_at") or ""), str(r.get("race_id") or "")), reverse=True)
    return races


def active_race_backup_labels(
    repo_root: Path | str,
    *,
    viewer: cns_storage.ViewerContext | None = None,
) -> list[str]:
    """Return active race identifiers and slot tokens for backup-ref prune protection."""
    tokens: list[str] = []
    for race in list_worktree_races(repo_root, viewer=viewer):
        if str(race.get("status") or "").lower() != "active":
            continue
        rid = str(race.get("race_id") or "").strip()
        if rid:
            tokens.append(rid)
            tokens.append(f"race-{rid}")
        for slot in race.get("slots") or []:
            if not isinstance(slot, dict):
                continue
            if str(slot.get("status") or "").lower() in ("archived", "removed"):
                continue
            wt = str(slot.get("worktree_path") or "").strip()
            if wt:
                tokens.append(Path(wt).name)
            br = str(slot.get("branch") or "").strip()
            if br:
                tokens.append(br)
                if "/" in br:
                    tokens.append(br.rsplit("/", 1)[-1])
    return tokens


def _build_slot_labels(slots: int, labels: Sequence[str] | str | None) -> list[str]:
    if labels is None:
        return [f"s{i}" for i in range(1, slots + 1)]
    if isinstance(labels, str):
        raw_list = [part.strip() for part in labels.split(",") if part.strip()]
    else:
        raw_list = [str(part).strip() for part in labels if str(part).strip()]
    if len(raw_list) > slots:
        raise WorktreeRaceError(
            f"Received {len(raw_list)} labels for {slots} race slot(s); expected at most {slots}"
        )
    out: list[str] = []
    used: set[str] = set()
    for idx in range(1, slots + 1):
        cand = _sanitize_label(raw_list[idx - 1], fallback=f"s{idx}") if idx <= len(raw_list) else f"s{idx}"
        if cand in used:
            cand = f"{cand}-{idx}"
        used.add(cand)
        out.append(cand)
    return out


def start_worktree_race(
    repo_root: Path | str,
    card_id: str,
    slots: int,
    *,
    epic: str | None = None,
    labels: Sequence[str] | str | None = None,
    base_ref: str | None = None,
    cow_seed: bool = False,
    read_only_verifier: bool = False,
    worktree_root: Path | str | None = None,
) -> dict[str, Any]:
    """Start a best-of-N worktree race forked strictly from an immutable ``fork_sha``."""
    primary = cns_worktree.resolve_primary_repo_root(repo_root)
    if cns_worktree.resolve_git_common_dir(primary) is None:
        raise WorktreeRaceError(f"Repository is not a Git repository: {primary}")

    safe_card = cns_worktree._validate_safe_id_token(card_id, "card_id")
    safe_epic: str | None = None
    if epic is not None and str(epic).strip():
        safe_epic = cns_worktree._validate_safe_id_token(str(epic).strip(), "epic")

    if isinstance(slots, bool) or not isinstance(slots, int):
        raise WorktreeRaceError(f"slots must be an integer (got {slots!r})")
    max_slots = _get_max_race_slots(primary)
    if slots < 1 or slots > max_slots:
        raise WorktreeRaceError(
            f"slots must be in [1, {max_slots}] (got {slots}; configure worktrees.max_race_slots to raise)"
        )

    slot_labels = _build_slot_labels(slots, labels)
    base_branch, fork_sha = _resolve_base_ref(primary, base_ref)
    card_slug = _sanitize_label(safe_card, fallback="card")
    race_id = _validate_race_id(f"{card_slug}-{_utc_compact_ts()}-{secrets.token_hex(2)}")

    cns_worktree._ensure_git_info_exclude(primary, RACE_EXCLUDE_PATTERN)
    manifest_path = _primary_race_manifest_path(primary, race_id)
    created_at = _utc_iso()
    wt_cfg = cns_worktree.get_worktree_settings(primary)

    slot_records: list[dict[str, Any]] = []
    spawn_error: str | None = None
    for idx, label in enumerate(slot_labels, start=1):
        slot_token = f"{idx}-{label}"
        try:
            sp = cns_worktree.spawn_worktree(
                primary,
                race_id,
                slot_token,
                epoch=1,
                base_ref=fork_sha,
                worktree_root=worktree_root if worktree_root is not None else wt_cfg.get("root"),
                branch_prefix=RACE_BRANCH_PREFIX,
                card_uid=(f"{safe_epic}/{safe_card}" if safe_epic else safe_card),
                parent_branch=base_branch,
                clone_mode=("cow" if cow_seed else str(wt_cfg.get("clone_mode") or "standard")),
                seed_from=list(wt_cfg.get("seed_from") or []),
                allow_cow_fallback=bool(wt_cfg.get("allow_cow_fallback", True)),
                allocate_ports=True,
                read_only=bool(read_only_verifier),
            )
        except Exception as exc:
            spawn_error = f"slot {idx} ({label}) failed to spawn: {exc}"
            slot_records.append(
                {
                    "slot": idx,
                    "label": label,
                    "branch": f"{RACE_BRANCH_PREFIX}/{race_id}/{slot_token}",
                    "worktree_path": None,
                    "port_base": None,
                    "port_span": None,
                    "port_end": None,
                    "status": "failed",
                    "landed_sha": None,
                    "archived_at": None,
                    "read_only": bool(read_only_verifier),
                    "error": str(exc),
                }
            )
            break
        slot_records.append(
            {
                "slot": idx,
                "label": label,
                "branch": sp["branch"],
                "worktree_path": sp["worktree"],
                "port_base": sp.get("port_base"),
                "port_span": sp.get("port_span"),
                "port_end": sp.get("port_end"),
                "status": "running",
                "landed_sha": None,
                "archived_at": None,
                "read_only": bool(sp.get("read_only", False)),
            }
        )

    manifest: dict[str, Any] = {
        "version": WORKTREE_RACE_MANIFEST_VERSION,
        "race_id": race_id,
        "repo_root": str(primary),
        "epic": safe_epic,
        "card_id": safe_card,
        "base_ref": base_branch,
        "fork_sha": fork_sha,
        "created_at": created_at,
        "status": "aborted" if spawn_error else "active",
        "cow_seed": bool(cow_seed),
        "read_only_verifier": bool(read_only_verifier),
        "slots": slot_records,
    }
    if spawn_error:
        manifest["error"] = spawn_error

    with cns_worktree.worktree_lineage_lock(primary):
        _spi_write_manifest(manifest_path, manifest, repo_root=primary)

    if spawn_error:
        raise WorktreeRaceError(f"Failed to start race {race_id}: {spawn_error}")

    out = dict(manifest)
    out["manifest_path"] = str(manifest_path)
    return out


def _is_ancestor(primary: Path, ancestor_sha: str, descendant_sha: str) -> bool:
    if not ancestor_sha or not descendant_sha or ancestor_sha == descendant_sha:
        return False
    proc = _run_git(primary, ["merge-base", "--is-ancestor", ancestor_sha, descendant_sha])
    return proc.returncode == 0


def _receipt_matches_race_card(row: dict[str, Any], race: dict[str, Any]) -> bool:
    race_card = str(race.get("card_id") or "").strip()
    race_epic = str(race.get("epic") or "").strip()
    row_card = str(row.get("card_id") or "").strip()
    row_epic = str(row.get("epic") or "").strip()
    row_uid = str(row.get("card_uid") or "").strip()
    if not row_card and not row_uid:
        # Commit-bound receipt without card metadata still matches by exact SHA.
        return True
    if row_card and race_card and row_card != race_card:
        return False
    if row_epic and race_epic and row_epic != race_epic:
        return False
    if row_uid and "/" in row_uid and race_card:
        uid_epic, uid_card = row_uid.split("/", 1)
        if uid_card != race_card:
            return False
        if race_epic and uid_epic != race_epic:
            return False
    return True


def _load_receipts_ordered(primary: Path) -> list[dict[str, Any]]:
    _present, rows_by_sha, err = cns_proof._load_verify_receipts_mirror_safe(primary)
    if err or not rows_by_sha:
        return []
    ordered = list(rows_by_sha.values())
    ordered.sort(
        key=lambda r: (
            str(r.get("finished_utc") or r.get("started_utc") or ""),
            str(r.get("receipt_sha256") or ""),
        )
    )
    return ordered


def _evaluate_slot_verify_state(
    primary: Path,
    race: dict[str, Any],
    *,
    head_sha: str | None,
    dirty_count: int,
    receipts: Sequence[dict[str, Any]],
) -> tuple[str, dict[str, Any] | None]:
    """Bind verification receipt state strictly to ``head_sha`` + clean tree."""
    if not head_sha or not _HEX_OID_RE.fullmatch(head_sha.lower()):
        return ("not_run", None)
    norm_head = head_sha.lower()
    fork_sha = str(race.get("fork_sha") or "").lower()

    exact_matches: list[dict[str, Any]] = []
    older_matches: list[dict[str, Any]] = []
    for row in receipts:
        if not isinstance(row, dict):
            continue
        if not _receipt_matches_race_card(row, race):
            continue
        row_head = str(row.get("git_head") or "").strip().lower()
        if not _HEX_OID_RE.fullmatch(row_head):
            continue
        if row_head == norm_head:
            exact_matches.append(row)
        elif row_head != fork_sha and _is_ancestor(primary, row_head, norm_head):
            older_matches.append(row)

    if exact_matches:
        latest = exact_matches[-1]
        status_raw = str(latest.get("status") or "").strip().upper()
        exit_code = latest.get("exit_code")
        sha_ok = bool(_SHA256_HEX_RE.fullmatch(str(latest.get("receipt_sha256") or "").strip()))
        summary = {
            "receipt_sha256": latest.get("receipt_sha256"),
            "git_head": latest.get("git_head"),
            "status": status_raw,
            "exit_code": exit_code,
            "finished_utc": latest.get("finished_utc"),
        }
        if status_raw == "PASS" and exit_code == 0 and sha_ok:
            if dirty_count > 0:
                summary["stale_reason"] = "dirty_worktree"
                return ("stale", summary)
            return ("verified", summary)
        return ("failed", summary)

    if older_matches:
        latest_old = older_matches[-1]
        return (
            "stale",
            {
                "receipt_sha256": latest_old.get("receipt_sha256"),
                "git_head": latest_old.get("git_head"),
                "status": str(latest_old.get("status") or "").strip().upper(),
                "exit_code": latest_old.get("exit_code"),
                "finished_utc": latest_old.get("finished_utc"),
                "stale_reason": "head_advanced_since_receipt",
            },
        )

    return ("not_run", None)


def _diff_numstat_from_fork(
    primary: Path,
    fork_sha: str,
    head_sha: str | None,
) -> tuple[list[str], int, int]:
    if not head_sha or fork_sha == head_sha:
        return ([], 0, 0)
    proc = _run_git(primary, ["diff", "--no-ext-diff", "--no-textconv", "--numstat", "-z", fork_sha, head_sha])
    if proc.returncode != 0:
        return ([], 0, 0)
    changed: list[str] = []
    insertions = 0
    deletions = 0
    parts = proc.stdout.split("\x00")
    idx = 0
    while idx < len(parts):
        entry = parts[idx]
        idx += 1
        if not entry:
            continue
        fields = entry.split("\t", 2)
        if len(fields) < 3:
            continue
        ins_s, del_s, raw_path = fields[0], fields[1], fields[2]
        if raw_path == "" and idx + 1 < len(parts):
            # Rename record under -z: "<ins>\t<del>\t\0<old>\0<new>\0"
            old_p = parts[idx]
            new_p = parts[idx + 1]
            idx += 2
            changed.append(old_p)
            changed.append(new_p)
        else:
            changed.append(raw_path)
        if ins_s.isdigit():
            insertions += int(ins_s)
        if del_s.isdigit():
            deletions += int(del_s)
    return (sorted({p for p in changed if p}), insertions, deletions)


def _inspect_slot_head_and_dirty(primary: Path, slot: dict[str, Any]) -> tuple[str | None, int, str | None, bool]:
    """Return ``(head_sha, dirty_count, active_git_op, worktree_exists)`` for a slot."""
    wt_raw = str(slot.get("worktree_path") or "").strip()
    wt_path = Path(wt_raw) if wt_raw else None
    exists = bool(wt_path is not None and wt_path.is_dir())
    head_sha: str | None = None
    dirty_count = 0
    active_op: str | None = None
    if exists and wt_path is not None:
        h_proc = _run_git(wt_path, ["rev-parse", "--verify", "--quiet", "HEAD^{commit}"])
        if h_proc.returncode == 0 and _HEX_OID_RE.fullmatch(h_proc.stdout.strip().lower()):
            head_sha = h_proc.stdout.strip().lower()
        dirty_count, _ = cns_worktree._inspect_porcelain_status(wt_path, is_primary=False)
        active_op = cns_worktree.detect_active_git_op(wt_path)
    else:
        br = str(slot.get("branch") or "").strip()
        if br:
            b_proc = _run_git(primary, ["rev-parse", "--verify", "--quiet", f"refs/heads/{br}^{{commit}}"])
            if b_proc.returncode == 0 and _HEX_OID_RE.fullmatch(b_proc.stdout.strip().lower()):
                head_sha = b_proc.stdout.strip().lower()
    return (head_sha, dirty_count, active_op, exists)


def _resolve_slot_entry(race: dict[str, Any], selector: int | str) -> dict[str, Any]:
    raw = str(selector).strip()
    for slot in race.get("slots") or []:
        if not isinstance(slot, dict):
            continue
        if raw.isdigit() and int(slot.get("slot") or 0) == int(raw):
            return slot
        if str(slot.get("label") or "").strip().lower() == raw.lower():
            return slot
    raise WorktreeRaceError(f"Slot {selector!r} not found in race {race.get('race_id')!r}")


def compare_worktree_race(
    repo_root: Path | str,
    race_id: str,
    *,
    diff_slots: tuple[int | str, int | str] | None = None,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Read-only comparison of all race slots anchored strictly to ``fork_sha``."""
    primary = cns_worktree.resolve_primary_repo_root(repo_root)
    race = load_worktree_race(primary, race_id, viewer=viewer)
    fork_sha = str(race["fork_sha"]).lower()
    receipts = _load_receipts_ordered(primary)

    base_branch = _normalize_branch_name(str(race.get("base_ref") or "HEAD"))
    current_base_sha: str | None = None
    b_proc = _run_git(primary, ["rev-parse", "--verify", "--quiet", f"refs/heads/{base_branch}^{{commit}}"])
    if b_proc.returncode == 0 and _HEX_OID_RE.fullmatch(b_proc.stdout.strip().lower()):
        current_base_sha = b_proc.stdout.strip().lower()

    evaluated: list[dict[str, Any]] = []
    for slot in race.get("slots") or []:
        if not isinstance(slot, dict):
            continue
        head_sha, dirty_count, active_op, wt_exists = _inspect_slot_head_and_dirty(primary, slot)
        commits_ahead = 0
        if head_sha and head_sha != fork_sha:
            cnt_proc = _run_git(primary, ["rev-list", "--count", f"{fork_sha}..{head_sha}"])
            if cnt_proc.returncode == 0:
                try:
                    commits_ahead = max(0, int(cnt_proc.stdout.strip() or "0"))
                except ValueError:
                    commits_ahead = 0
        changed_files, insertions, deletions = _diff_numstat_from_fork(primary, fork_sha, head_sha)
        verify_state, receipt_summary = _evaluate_slot_verify_state(
            primary,
            race,
            head_sha=head_sha,
            dirty_count=dirty_count,
            receipts=receipts,
        )
        evaluated.append(
            {
                "slot": int(slot.get("slot") or 0),
                "label": slot.get("label"),
                "branch": slot.get("branch"),
                "worktree_path": slot.get("worktree_path"),
                "worktree_exists": wt_exists,
                "port_base": slot.get("port_base"),
                "port_span": slot.get("port_span"),
                "port_end": slot.get("port_end"),
                "read_only": bool(slot.get("read_only", False)),
                "status": slot.get("status"),
                "head_sha": head_sha,
                "commits_ahead": commits_ahead,
                "files_changed": len(changed_files),
                "changed_files": changed_files,
                "insertions": insertions,
                "deletions": deletions,
                "dirty_count": dirty_count,
                "active_git_op": active_op,
                "verify_state": verify_state,
                "verify_receipt": receipt_summary,
            }
        )

    evaluated.sort(
        key=lambda row: (
            -VERIFY_STATE_RANK.get(str(row["verify_state"]), -1),
            0 if int(row["commits_ahead"]) > 0 else 1,
            0 if (int(row["dirty_count"]) == 0 and row["active_git_op"] is None) else 1,
            int(row["slot"]),
        )
    )
    for rank_idx, row in enumerate(evaluated, start=1):
        row["rank"] = rank_idx

    by_slot = sorted(evaluated, key=lambda r: int(r["slot"]))
    pairwise_overlap: list[dict[str, Any]] = []
    for i in range(len(by_slot)):
        set_a = set(by_slot[i]["changed_files"])
        if not set_a:
            continue
        for j in range(i + 1, len(by_slot)):
            shared = sorted(set_a & set(by_slot[j]["changed_files"]))
            if shared:
                pairwise_overlap.append(
                    {
                        "slot_a": by_slot[i]["slot"],
                        "label_a": by_slot[i]["label"],
                        "slot_b": by_slot[j]["slot"],
                        "label_b": by_slot[j]["label"],
                        "overlap_count": len(shared),
                        "overlap_files": shared,
                    }
                )

    result: dict[str, Any] = {
        "race_id": race["race_id"],
        "card_id": race.get("card_id"),
        "epic": race.get("epic"),
        "status": race.get("status"),
        "base_ref": base_branch,
        "fork_sha": fork_sha,
        "current_base_sha": current_base_sha,
        "base_drifted": bool(current_base_sha is not None and current_base_sha != fork_sha),
        "ranking_order": ["verify_state", "has_commits", "is_clean", "slot_asc"],
        "slots": evaluated,
        "pairwise_overlap": pairwise_overlap,
        "total_overlapping_pairs": len(pairwise_overlap),
    }

    if diff_slots is not None:
        sel_a, sel_b = diff_slots
        entry_a = _resolve_slot_entry(race, sel_a)
        entry_b = _resolve_slot_entry(race, sel_b)
        row_a = next(r for r in evaluated if r["slot"] == int(entry_a["slot"]))
        row_b = next(r for r in evaluated if r["slot"] == int(entry_b["slot"]))
        sha_a = row_a.get("head_sha")
        sha_b = row_b.get("head_sha")
        if not sha_a or not sha_b:
            raise WorktreeRaceError("Cannot diff slot without a valid commit SHA")
        d_proc = _run_git(
            primary,
            ["diff", "--no-ext-diff", "--no-textconv", "--no-color", sha_a, sha_b],
        )
        if d_proc.returncode != 0:
            detail = (d_proc.stderr or d_proc.stdout or "git diff failed").strip()
            raise WorktreeRaceError(f"Failed to diff slots {sel_a} and {sel_b}: {detail}")
        result["diff"] = {
            "slot_a": row_a["slot"],
            "label_a": row_a["label"],
            "sha_a": sha_a,
            "slot_b": row_b["slot"],
            "label_b": row_b["label"],
            "sha_b": sha_b,
            "unified_diff": d_proc.stdout,
        }

    return result


def _find_checked_out_worktree_for_branch(primary: Path, branch_name: str) -> dict[str, Any] | None:
    clean = _normalize_branch_name(branch_name)
    for wt in cns_worktree.discover_worktrees(primary):
        wt_br = _normalize_branch_name(str(wt.get("branch") or ""))
        if wt_br and wt_br == clean and wt.get("exists") and not wt.get("bare"):
            return wt
    return None


def _archive_slot_worktrees(
    primary: Path,
    race: dict[str, Any],
    *,
    exclude_slot: int | None = None,
) -> list[dict[str, Any]]:
    archived: list[dict[str, Any]] = []
    race_id = str(race["race_id"])
    for slot in race.get("slots") or []:
        if not isinstance(slot, dict):
            continue
        slot_num = int(slot.get("slot") or 0)
        if exclude_slot is not None and slot_num == exclude_slot:
            continue
        wt_raw = str(slot.get("worktree_path") or "").strip()
        if not wt_raw:
            continue
        wt_path = Path(wt_raw)
        if not wt_path.exists():
            slot["status"] = "archived"
            slot["archived_at"] = slot.get("archived_at") or _utc_iso()
            archived.append(
                {
                    "slot": slot_num,
                    "label": slot.get("label"),
                    "branch": slot.get("branch"),
                    "worktree_path": wt_raw,
                    "removed": False,
                    "already_missing": True,
                    "backup_ref": None,
                    "branch_preserved": True,
                }
            )
            continue
        res = cns_worktree.discard_worktree(
            primary,
            wt_path,
            label=f"race-{race_id}-s{slot_num}-{slot.get('label') or 'slot'}",
            create_snapshot=True,
            confirm=True,
        )
        if res.get("removed"):
            slot["status"] = "archived"
            slot["archived_at"] = _utc_iso()
            if res.get("backup_ref"):
                slot["backup_ref"] = res["backup_ref"]
        archived.append(
            {
                "slot": slot_num,
                "label": slot.get("label"),
                "branch": slot.get("branch"),
                "worktree_path": wt_raw,
                "removed": bool(res.get("removed")),
                "backup_ref": res.get("backup_ref"),
                "decision": res.get("decision"),
                "branch_preserved": True,
                "error": res.get("error"),
            }
        )
    return archived


def _list_conflicted_paths(wt_path: Path) -> list[str]:
    proc = _run_git(wt_path, ["diff", "--name-only", "--diff-filter=U"])
    if proc.returncode != 0:
        return []
    return sorted({line.strip() for line in proc.stdout.splitlines() if line.strip()})


def land_worktree_race(
    repo_root: Path | str,
    race_id: str,
    winner_slot: int | str,
    expected_sha: str,
    *,
    expected_base: str | None = None,
    allow_base_advance: bool = False,
    allow_unverified: bool = False,
    allow_checked_out_merge: bool = False,
    archive_losers: bool = False,
    request_delete_loser_branches: bool = False,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Validate land gate and atomically land winner commit via ``--no-ff`` + CAS ``update-ref``."""
    primary = cns_worktree.resolve_primary_repo_root(repo_root)
    race = load_worktree_race(primary, race_id, viewer=viewer)
    if str(race.get("status") or "") != "active":
        return {
            "ok": False,
            "decision": "deny_race_not_active",
            "race_id": race["race_id"],
            "status": race.get("status"),
            "delete_loser_branches": False,
            "error": f"Race {race['race_id']} is not active (status={race.get('status')})",
        }

    winner = _resolve_slot_entry(race, winner_slot)
    winner_num = int(winner.get("slot") or 0)
    winner_head, winner_dirty, winner_active_op, _wt_exists = _inspect_slot_head_and_dirty(primary, winner)
    winner_clean = bool(winner_dirty == 0 and winner_active_op is None)

    head_matches = False
    resolved_expected: str | None = None
    try:
        resolved_expected = _resolve_commit_oid(primary, expected_sha, label="expected_sha")
        head_matches = bool(winner_head is not None and winner_head == resolved_expected)
    except WorktreeRaceError:
        head_matches = False

    base_branch = _normalize_branch_name(str(race.get("base_ref") or ""))
    if not base_branch or base_branch == "HEAD":
        return {
            "ok": False,
            "decision": "deny_detached_base_ref",
            "race_id": race["race_id"],
            "delete_loser_branches": False,
            "error": f"Cannot land onto non-branch base_ref {race.get('base_ref')!r}",
        }
    full_base_ref = f"refs/heads/{base_branch}"
    current_base_sha = _resolve_commit_oid(primary, full_base_ref, label="base_ref")

    fork_sha = str(race["fork_sha"]).lower()
    if expected_base is not None and str(expected_base).strip():
        try:
            ref_expected_base = _resolve_commit_oid(primary, expected_base, label="expected_base")
            base_matches = current_base_sha == ref_expected_base
        except WorktreeRaceError:
            base_matches = False
    else:
        base_matches = current_base_sha == fork_sha

    receipts = _load_receipts_ordered(primary)
    verify_state, receipt_summary = _evaluate_slot_verify_state(
        primary,
        race,
        head_sha=winner_head,
        dirty_count=winner_dirty,
        receipts=receipts,
    )
    winner_verified = verify_state == "verified"

    checked_out_wt = _find_checked_out_worktree_for_branch(primary, base_branch)
    target_checked_out = checked_out_wt is not None
    target_clean_and_allowed = False
    if target_checked_out and checked_out_wt is not None:
        t_dirty = int(checked_out_wt.get("dirty_files") or 0)
        t_op = checked_out_wt.get("active_git_op")
        target_clean_and_allowed = bool(t_dirty == 0 and t_op is None and allow_checked_out_merge)

    gate = evaluate_worktree_race_land_gate(
        winner_is_clean=winner_clean,
        head_matches_expected=head_matches,
        base_matches_expected=base_matches,
        allow_base_advance=bool(allow_base_advance),
        winner_verified=winner_verified,
        allow_unverified=bool(allow_unverified),
        target_checked_out=target_checked_out,
        target_clean_and_allowed=target_clean_and_allowed,
        request_delete_loser_branches=bool(request_delete_loser_branches),
    )
    if not gate["allow"]:
        return {
            "ok": False,
            "decision": gate["decision"],
            "race_id": race["race_id"],
            "winner_slot": winner_num,
            "winner_label": winner.get("label"),
            "expected_sha": resolved_expected or str(expected_sha),
            "head_sha": winner_head,
            "base_ref": base_branch,
            "fork_sha": fork_sha,
            "current_base_sha": current_base_sha,
            "verify_state": verify_state,
            "winner_dirty": winner_dirty,
            "target_checked_out": target_checked_out,
            "delete_loser_branches": False,
        }

    assert winner_head is not None and resolved_expected is not None
    merge_msg = f"Merge race {race['race_id']} winner slot {winner_num} ({winner.get('label')})"
    merge_sha: str

    if not target_checked_out:
        with tempfile.TemporaryDirectory(prefix="cns-race-merge-") as tmp_parent:
            tmp_wt = Path(tmp_parent) / "merge"
            add_proc = _run_git(primary, ["worktree", "add", "--detach", str(tmp_wt), current_base_sha])
            if add_proc.returncode != 0:
                detail = (add_proc.stderr or add_proc.stdout or "git worktree add --detach failed").strip()
                raise WorktreeRaceError(f"Failed to create temporary detached merge worktree: {detail}")
            try:
                m_proc = _run_git(tmp_wt, ["merge", "--no-ff", "-m", merge_msg, winner_head])
                if m_proc.returncode != 0:
                    conflicted = _list_conflicted_paths(tmp_wt)
                    _run_git(tmp_wt, ["merge", "--abort"])
                    return {
                        "ok": False,
                        "decision": "merge_conflict",
                        "race_id": race["race_id"],
                        "winner_slot": winner_num,
                        "base_ref": base_branch,
                        "current_base_sha": current_base_sha,
                        "conflicted_paths": conflicted,
                        "stderr": (m_proc.stderr or m_proc.stdout or "").strip(),
                        "delete_loser_branches": False,
                    }
                sha_proc = _run_git(tmp_wt, ["rev-parse", "--verify", "HEAD^{commit}"])
                merge_sha = sha_proc.stdout.strip().lower()
                if sha_proc.returncode != 0 or not _HEX_OID_RE.fullmatch(merge_sha):
                    raise WorktreeRaceError("Failed to read merge commit SHA from detached worktree")
                upd_proc = _run_git(
                    primary,
                    ["update-ref", "-m", f"SwarmCNS race {race['race_id']} land", full_base_ref, merge_sha, current_base_sha],
                )
                if upd_proc.returncode != 0:
                    return {
                        "ok": False,
                        "decision": "cas_base_drift",
                        "race_id": race["race_id"],
                        "winner_slot": winner_num,
                        "base_ref": base_branch,
                        "expected_base_sha": current_base_sha,
                        "merge_sha": merge_sha,
                        "stderr": (upd_proc.stderr or upd_proc.stdout or "").strip(),
                        "delete_loser_branches": False,
                    }
            finally:
                _run_git(primary, ["worktree", "remove", str(tmp_wt)])
    else:
        assert checked_out_wt is not None
        target_wt = Path(str(checked_out_wt["path"]))
        m_proc = _run_git(target_wt, ["merge", "--no-ff", "-m", merge_msg, winner_head])
        if m_proc.returncode != 0:
            conflicted = _list_conflicted_paths(target_wt)
            _run_git(target_wt, ["merge", "--abort"])
            return {
                "ok": False,
                "decision": "merge_conflict",
                "race_id": race["race_id"],
                "winner_slot": winner_num,
                "base_ref": base_branch,
                "current_base_sha": current_base_sha,
                "conflicted_paths": conflicted,
                "stderr": (m_proc.stderr or m_proc.stdout or "").strip(),
                "delete_loser_branches": False,
            }
        sha_proc = _run_git(target_wt, ["rev-parse", "--verify", "HEAD^{commit}"])
        merge_sha = sha_proc.stdout.strip().lower()
        if sha_proc.returncode != 0 or not _HEX_OID_RE.fullmatch(merge_sha):
            raise WorktreeRaceError("Failed to read merge commit SHA from checked-out target")

    loser_branches = [
        str(s.get("branch"))
        for s in (race.get("slots") or [])
        if isinstance(s, dict) and int(s.get("slot") or 0) != winner_num and s.get("branch")
    ]
    archived_losers: list[dict[str, Any]] = []
    if archive_losers:
        archived_losers = _archive_slot_worktrees(primary, race, exclude_slot=winner_num)
    else:
        for s in race.get("slots") or []:
            if isinstance(s, dict) and int(s.get("slot") or 0) != winner_num:
                s["status"] = "skipped"

    winner["status"] = "landed"
    winner["landed_sha"] = merge_sha
    race["status"] = "landed"
    race["landed_slot"] = winner_num
    race["landed_sha"] = merge_sha
    race["landed_at"] = _utc_iso()
    race["landed_base_ref"] = base_branch
    race["landed_prev_base"] = current_base_sha
    race["land_decision"] = gate["decision"]

    manifest_path = _primary_race_manifest_path(primary, race["race_id"])
    with cns_worktree.worktree_lineage_lock(primary):
        _spi_write_manifest(manifest_path, race, repo_root=primary)

    return {
        "ok": True,
        "decision": gate["decision"],
        "race_id": race["race_id"],
        "winner_slot": winner_num,
        "winner_label": winner.get("label"),
        "winner_head_sha": winner_head,
        "merge_sha": merge_sha,
        "base_ref": base_branch,
        "prev_base_sha": current_base_sha,
        "verify_state": verify_state,
        "verify_receipt": receipt_summary,
        "archived_losers": archived_losers,
        "preserved_loser_branches": loser_branches,
        "delete_loser_branches": False,
        "manifest_path": str(manifest_path),
    }


def abort_worktree_race(
    repo_root: Path | str,
    race_id: str,
    *,
    archive_worktrees: bool = False,
    viewer: cns_storage.ViewerContext | None = None,
) -> dict[str, Any]:
    """Abort an active race, optionally snapshotting & removing worktrees (branches preserved)."""
    primary = cns_worktree.resolve_primary_repo_root(repo_root)
    race = load_worktree_race(primary, race_id, viewer=viewer)
    if str(race.get("status") or "") == "landed":
        raise WorktreeRaceError(f"Cannot abort already-landed race {race['race_id']}")

    archived: list[dict[str, Any]] = []
    if archive_worktrees:
        archived = _archive_slot_worktrees(primary, race, exclude_slot=None)

    preserved_branches = [
        str(s.get("branch"))
        for s in (race.get("slots") or [])
        if isinstance(s, dict) and s.get("branch")
    ]
    race["status"] = "aborted"
    race["aborted_at"] = _utc_iso()

    manifest_path = _primary_race_manifest_path(primary, race["race_id"])
    with cns_worktree.worktree_lineage_lock(primary):
        _spi_write_manifest(manifest_path, race, repo_root=primary)

    return {
        "ok": True,
        "race_id": race["race_id"],
        "status": "aborted",
        "archived_worktrees": archived,
        "preserved_branches": preserved_branches,
        "delete_loser_branches": False,
        "manifest_path": str(manifest_path),
    }
