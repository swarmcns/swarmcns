"""Causal Decision Rollback Saga Facade for SwarmCNS.

Pure Python 3.10+ stdlib + sibling core SwarmCNS modules only. Provides a clean
standalone import surface (``cns_rollback``) decoupling rollback saga
execution, planning, gate evaluation, and saga inspection from ``epic.py``.

Routes saga persistence, snapshot rollback, and revision inspection through
``ArtifactStoreProvider``, ``SnapshotProvider``, ``ChangeSetProvider``, and
``ViewerContext`` with zero raw filesystem IO and zero ``git`` subprocess calls
on non-Git mounts (such as ``sqlite_local``).
"""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

try:
    import cns_config
    import cns_mandates
    import cns_v19_gates
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_config, cns_mandates, cns_v19_gates


def _storage_spi() -> Any:
    """Lazy-load pure-stdlib ``cns_storage`` (+ default ``git_plain`` factory)."""
    try:
        import cns_storage as _cs
        import cns_storage_git as _csg  # noqa: F401
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_storage as _cs  # type: ignore[no-redef]
        from . import cns_storage_git as _csg  # type: ignore[no-redef,F401]
    return _cs


def _leases_spi() -> Any:
    """Lazy-load pure-stdlib ``cns_storage_leases``."""
    try:
        import cns_storage_leases as _csl
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_storage_leases as _csl  # type: ignore[no-redef]
    return _csl


def _is_git_mount(store: Any | None, repo_root: Path | str | None = None) -> bool:
    """Return True when ``store`` supports Git history + POSIX paths."""
    if store is None:
        if repo_root is None:
            return True
        store = _storage_spi().StoreRegistry.for_repo(Path(repo_root).expanduser().resolve()).get_provider()
    caps = store.capabilities()
    return bool(caps.supports_git_history and caps.posix_path_backed)


def _is_posix_store(store: Any | None, repo_root: Path | str | None = None) -> bool:
    if store is None:
        if repo_root is None:
            return True
        store = _storage_spi().StoreRegistry.for_repo(Path(repo_root).expanduser().resolve()).get_provider()
    return bool(store.capabilities().posix_path_backed)


def _resolve_store_and_ref(
    path_or_ref: Path | str | Any,
    *,
    repo_root: Path,
    store: Any = None,
    for_write: bool = False,
) -> tuple[Any, Any]:
    cs = _storage_spi()
    if isinstance(path_or_ref, cs.ObjRef):
        if store is not None:
            return store, path_or_ref
        reg = cs.StoreRegistry.for_repo(repo_root)
        return reg.provider_for(path_or_ref), path_or_ref

    raw_str = str(path_or_ref)
    if "://" in raw_str:
        parsed = cs.ObjRef.from_uri(raw_str)
        if store is not None:
            return store, parsed
        reg = cs.StoreRegistry.for_repo(repo_root)
        return reg.provider_for(parsed), parsed

    p = Path(path_or_ref)
    if store is not None:
        caps = store.capabilities()
        mount_id = str(getattr(store, "mount_id", None) or cs.DEFAULT_MOUNT)
        backend_id = caps.backend_id
        store_root = getattr(store, "mount_root", None) or getattr(store, "repo_root", None) or repo_root
        if p.is_absolute():
            try:
                rel_posix = p.resolve().relative_to(Path(store_root).expanduser().resolve()).as_posix()
            except ValueError:
                rel_posix = p.as_posix().lstrip("/")
        else:
            rel_posix = p.as_posix().lstrip("/")
        return store, cs.ObjRef(backend=backend_id, mount=mount_id, logical_key=rel_posix)

    reg = cs.StoreRegistry.for_repo(repo_root)
    ref = reg.to_ref(p, repo_root=repo_root, for_write=for_write)
    return reg.get_provider(ref.mount), ref


def _spi_read_text(
    path_or_ref: Path | str | Any,
    *,
    repo_root: Path,
    store: Any = None,
    viewer: Any = None,
    max_bytes: int | None = None,
) -> str:
    """Read artifact text fail-closed via ``ArtifactStoreProvider`` + ``unwrap_readable``."""
    cs = _storage_spi()
    eff_viewer = viewer if viewer is not None else cs.ViewerContext.local_cli()
    provider, ref = _resolve_store_and_ref(
        path_or_ref, repo_root=repo_root, store=store, for_write=False
    )
    res = provider.read(ref, viewer=eff_viewer, max_bytes=max_bytes)
    return cs.unwrap_readable(res).as_text()


def _spi_write_json(
    path_or_ref: Path | str | Any,
    payload: Any,
    *,
    repo_root: Path,
    store: Any = None,
    scope_id: str | None = None,
    expected_version: Any = None,
    mode: int | None = 0o600,
) -> Any:
    cs = _storage_spi()
    provider, ref = _resolve_store_and_ref(
        path_or_ref, repo_root=repo_root, store=store, for_write=True
    )
    eff_scope = scope_id if scope_id is not None else cs.SCOPE_LOCAL_PRIVATE
    eff_ver = cs.UNCONDITIONAL if expected_version is None else expected_version
    serialized = json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    return provider.write_cas(
        ref,
        serialized,
        expected_version=eff_ver,
        scope_id=eff_scope,
        mode=mode,
    )


def evaluate_decision_rollback_gate(
    actor_is_human: bool,
    preview_sha_matched: bool,
    epoch_matched: bool,
    no_unrecorded_human_commits: bool,
    non_destructive_if_merged_main: bool,
    diamond_preserved: bool,
) -> str:
    """Delegate to the 64-state Causal Decision Rollback finite gate."""
    return cns_v19_gates.evaluate_decision_rollback_gate(
        actor_is_human=actor_is_human,
        preview_sha_matched=preview_sha_matched,
        epoch_matched=epoch_matched,
        no_unrecorded_human_commits=no_unrecorded_human_commits,
        non_destructive_if_merged_main=non_destructive_if_merged_main,
        diamond_preserved=diamond_preserved,
    )


def plan_decision_rollback(
    repo_root: Path | str,
    decision_id: str,
    *,
    cards_by_id: Mapping[str, Any] | None = None,
    merged_commits: Mapping[str, Sequence[str]] | None = None,
    human_commits_by_card: Mapping[str, Sequence[str]] | None = None,
    kept_decisions: Sequence[str] = (),
    external_effects: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Build a causal rollback blast-radius plan via ``cns_mandates``."""
    return cns_mandates.plan_decision_rollback(
        repo_root,
        decision_id,
        cards_by_id=cards_by_id,
        merged_commits=merged_commits,
        human_commits_by_card=human_commits_by_card,
        kept_decisions=kept_decisions,
        external_effects=external_effects,
    )


def _execute_non_git_decision_rollback(
    root: Path,
    decision_id: str,
    *,
    store: Any,
    viewer: Any = None,
    snapshots: Any = None,
    changesets: Any = None,
    leases: Any = None,
    dry_run: bool = False,
    reason: str = "",
    confirm_sha: str = "",
    narrow_rule: bool = False,
    resume: bool = False,
    actor: str = "human",
    kept_decisions: tuple[str, ...] | list[str] = (),
    saga_id: str | None = None,
    card_uid: str | None = None,
    claim_epoch: int | None = None,
    target_revision: str | None = None,
    human_commits_by_card: Mapping[str, Sequence[str]] | None = None,
    external_effects: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Execute snapshot/revision rollback on non-Git mounts with zero ``git`` subprocess calls."""
    if narrow_rule:
        raise NotImplementedError(
            "narrow_rule is not yet supported for non-Git decision rollback mounts"
        )
    if resume:
        raise NotImplementedError(
            "resume is not yet supported for non-Git decision rollback mounts"
        )
    cs = _storage_spi()
    csl = _leases_spi()
    eff_viewer = viewer if viewer is not None else cs.ViewerContext.local_cli()
    caps = store.capabilities()
    mount_id = str(getattr(store, "mount_id", None) or cs.DEFAULT_MOUNT)

    eff_snapshots = snapshots or csl.StoreBackedSnapshotProvider(
        store, mount_id=mount_id, viewer=eff_viewer, scope_id=cs.SCOPE_LOCAL_PRIVATE
    )
    eff_changesets = changesets or csl.StoreBackedChangeSetProvider(
        store, mount_id=mount_id, viewer=eff_viewer, scope_id=cs.SCOPE_LOCAL_PRIVATE
    )

    clean_dec = str(decision_id or "").strip()
    clean_saga = str(saga_id or "").strip() or f"saga-{clean_dec}-{uuid.uuid4().hex[:8]}"
    human_guard_clear = not bool(
        human_commits_by_card and any(bool(v) for v in human_commits_by_card.values())
    )
    ext_reversible = all(bool(ef.get("reversible", True)) for ef in external_effects)

    snap = None
    if card_uid:
        snap = eff_snapshots.resolve_snapshot(str(card_uid), claim_epoch=claim_epoch)

    decision_known = bool(clean_dec) and (
        snap is not None
        or (target_revision is not None and eff_changesets.is_available())
        or bool(clean_dec.startswith("DEC-") or clean_dec.startswith("D-"))
    )

    dec_ref = cs.ObjRef(backend=caps.backend_id, mount=mount_id, logical_key="DECISIONS.md")
    try:
        dec_text = _spi_read_text(dec_ref, repo_root=root, store=store, viewer=eff_viewer)
        if clean_dec and clean_dec in dec_text:
            decision_known = True
    except (cs.ArtifactNotFoundError, FileNotFoundError):
        pass

    preview_payload = {
        "decision_id": clean_dec,
        "backend": caps.backend_id,
        "mount": mount_id,
        "card_uid": card_uid,
        "claim_epoch": claim_epoch,
        "target_revision": target_revision,
        "kept_decisions": sorted(str(d) for d in kept_decisions),
        "snapshot_id": snap.snapshot_id if snap is not None else None,
    }
    preview_sha = hashlib.sha256(
        json.dumps(preview_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:16]

    confirm_clean = str(confirm_sha or "").strip().lower()
    confirm_hex_valid = (
        8 <= len(confirm_clean) <= 64
        and all(ch in "0123456789abcdef" for ch in confirm_clean)
    )
    sha_matches = dry_run or bool(confirm_hex_valid and preview_sha.startswith(confirm_clean))
    actor_norm = str(actor or "").strip().lower()
    actor_is_human = actor_norm in ("human", "owner", "human_owner")

    if not decision_known:
        gate_verdict = "deny_unknown_decision"
    else:
        gate_verdict = cns_v19_gates.evaluate_decision_rollback_gate(
            actor_is_human=actor_is_human,
            preview_sha_matched=sha_matches,
            epoch_matched=True,
            no_unrecorded_human_commits=human_guard_clear,
            non_destructive_if_merged_main=ext_reversible,
            diamond_preserved=True,
        )

    if dry_run:
        return {
            "ok": gate_verdict.startswith("allow"),
            "dry_run": True,
            "decision_id": clean_dec,
            "saga_id": clean_saga,
            "preview_sha": preview_sha,
            "gate_verdict": gate_verdict,
            "backend": caps.backend_id,
            "mount": mount_id,
            "non_git_mount": True,
            "git_subprocesses": 0,
            "snapshot_id": snap.snapshot_id if snap is not None else None,
            "target_revision": target_revision,
            "kept_decisions": list(kept_decisions),
            "steps": [],
        }

    if not gate_verdict.startswith("allow"):
        return {
            "ok": False,
            "dry_run": False,
            "decision_id": clean_dec,
            "saga_id": clean_saga,
            "preview_sha": preview_sha,
            "gate_verdict": gate_verdict,
            "backend": caps.backend_id,
            "mount": mount_id,
            "non_git_mount": True,
            "git_subprocesses": 0,
            "error": f"Rollback denied by gate: {gate_verdict}",
            "steps": [],
        }

    eff_leases = leases
    if eff_leases is None and callable(getattr(store, "lease_provider", None)):
        eff_leases = store.lease_provider()

    def _apply_rollback() -> dict[str, Any]:
        steps: list[dict[str, Any]] = []
        restored_snap: dict[str, Any] | None = None
        if snap is not None:
            restored_snap = eff_snapshots.restore_snapshot(
                snap,
                gate_decision="allow_rewind_archived",
                preserve_negative_memory=True,
                negative_memory_entry={
                    "decision_id": clean_dec,
                    "reason": reason,
                    "actor": actor,
                },
            )
            steps.append({
                "step": "restore_snapshot",
                "ok": bool(restored_snap.get("ok")),
                "snapshot_id": snap.snapshot_id,
                "negative_memory_ref": restored_snap.get("negative_memory_ref"),
            })
            if not restored_snap.get("ok"):
                return {
                    "ok": False,
                    "dry_run": False,
                    "decision_id": clean_dec,
                    "saga_id": clean_saga,
                    "preview_sha": preview_sha,
                    "gate_verdict": restored_snap.get("decision", "deny_snapshot_restore_failed"),
                    "backend": caps.backend_id,
                    "mount": mount_id,
                    "non_git_mount": True,
                    "git_subprocesses": 0,
                    "restored_snapshot": restored_snap,
                    "error": restored_snap.get("error", "Snapshot restore failed"),
                    "steps": steps,
                }

        restored_rev: str | None = None
        if target_revision is not None and eff_changesets.is_available():
            resolved_rev = eff_changesets.resolve_base_revision(str(target_revision))
            changed = eff_changesets.changed_refs(resolved_rev, "HEAD")
            restored_files: list[str] = []
            for ch_ref in changed:
                if isinstance(ch_ref, cs.ObjRef):
                    blob = eff_changesets.read_blob(resolved_rev, ch_ref)
                    if blob is not None:
                        orig_scope: str | None = None
                        orig_mode: int | None = None
                        try:
                            existing_st = store.stat(ch_ref, viewer=eff_viewer)
                            if existing_st is not None and getattr(existing_st, "exists", True):
                                st_scope = getattr(existing_st, "scope_id", None)
                                if st_scope:
                                    orig_scope = str(st_scope)
                                st_mode = getattr(existing_st, "mode", None)
                                if isinstance(st_mode, int):
                                    orig_mode = st_mode
                        except (cs.ArtifactNotFoundError, FileNotFoundError):
                            pass
                        if orig_scope is None:
                            orig_scope = str(
                                getattr(store, "default_scope", None)
                                or cs.SCOPE_LOCAL_PRIVATE
                            )
                        if orig_mode is None and orig_scope == cs.SCOPE_LOCAL_PRIVATE:
                            orig_mode = 0o600
                        store.write_cas(
                            ch_ref,
                            blob,
                            expected_version=cs.UNCONDITIONAL,
                            scope_id=orig_scope,
                            mode=orig_mode,
                        )
                        restored_files.append(ch_ref.uri)
            restored_rev = resolved_rev
            steps.append({
                "step": "restore_revision",
                "ok": True,
                "target_revision": resolved_rev,
                "restored_refs": restored_files,
            })

        saga_record = {
            "saga_id": clean_saga,
            "decision_id": clean_dec,
            "status": "completed",
            "actor": actor,
            "reason": reason,
            "preview_sha": preview_sha,
            "gate_verdict": gate_verdict,
            "backend": caps.backend_id,
            "mount": mount_id,
            "non_git_mount": True,
            "git_subprocesses": 0,
            "kept_decisions": list(kept_decisions),
            "snapshot_id": snap.snapshot_id if snap is not None else None,
            "restored_revision": restored_rev,
            "steps": steps,
            "updated_at_epoch": time.time(),
        }
        saga_ref = cs.ObjRef(
            backend=caps.backend_id,
            mount=mount_id,
            logical_key=f".cns-local/rollback_sagas/{clean_saga}.json",
        )
        _spi_write_json(
            saga_ref,
            saga_record,
            repo_root=root,
            store=store,
            scope_id=cs.SCOPE_LOCAL_PRIVATE,
            mode=0o600,
        )
        return {
            "ok": True,
            "dry_run": False,
            "decision_id": clean_dec,
            "saga_id": clean_saga,
            "preview_sha": preview_sha,
            "gate_verdict": gate_verdict,
            "backend": caps.backend_id,
            "mount": mount_id,
            "non_git_mount": True,
            "git_subprocesses": 0,
            "restored_snapshot": restored_snap,
            "restored_revision": restored_rev,
            "saga_ref": saga_ref.uri,
            "steps": steps,
        }

    if eff_leases is not None:
        with eff_leases.acquire_mutex(mount_id, "guard", key=f"rollback:{clean_dec}"):
            return _apply_rollback()
    return _apply_rollback()


def execute_decision_rollback(
    repo_root: Path | str,
    decision_id: str,
    *,
    dry_run: bool = False,
    reason: str = "",
    confirm_sha: str = "",
    narrow_rule: bool = False,
    resume: bool = False,
    actor: str = "human",
    kept_decisions: tuple[str, ...] | list[str] = (),
    saga_id: str | None = None,
    transport_fn: Callable[..., dict[str, Any]] | None = None,
    store: Any = None,
    viewer: Any = None,
    snapshots: Any = None,
    changesets: Any = None,
    leases: Any = None,
    card_uid: str | None = None,
    claim_epoch: int | None = None,
    target_revision: str | None = None,
    human_commits_by_card: Mapping[str, Sequence[str]] | None = None,
    external_effects: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Execute the 6-step idempotent Causal Decision Rollback Saga (or Step 0 ``--dry-run`` preview)."""
    root = Path(repo_root).expanduser().resolve()
    eff_store = store if store is not None else _storage_spi().StoreRegistry.for_repo(root).get_provider()
    if not _is_git_mount(eff_store):
        return _execute_non_git_decision_rollback(
            root,
            decision_id,
            store=eff_store,
            viewer=viewer,
            snapshots=snapshots,
            changesets=changesets,
            leases=leases,
            dry_run=dry_run,
            reason=reason,
            confirm_sha=confirm_sha,
            narrow_rule=narrow_rule,
            resume=resume,
            actor=actor,
            kept_decisions=kept_decisions,
            saga_id=saga_id,
            card_uid=card_uid,
            claim_epoch=claim_epoch,
            target_revision=target_revision,
            human_commits_by_card=human_commits_by_card,
            external_effects=external_effects,
        )
    try:
        import epic as _epic_mod
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import epic as _epic_mod
    return _epic_mod.execute_decision_rollback(
        repo_root,
        decision_id,
        dry_run=dry_run,
        reason=reason,
        confirm_sha=confirm_sha,
        narrow_rule=narrow_rule,
        resume=resume,
        actor=actor,
        kept_decisions=kept_decisions,
        saga_id=saga_id,
        transport_fn=transport_fn,
    )


def _read_saga_json_nofollow(
    path: Path | Any,
    sagas_root: Path | None = None,
    *,
    repo_root: Path | None = None,
    store: Any = None,
    viewer: Any = None,
) -> dict[str, Any] | None:
    cs = _storage_spi()
    is_obj_ref = isinstance(path, cs.ObjRef)
    if not is_obj_ref and _is_posix_store(store):
        p = Path(path)
        if p.is_symlink() or not p.exists():
            return None
        if sagas_root is not None:
            try:
                resolved = p.resolve()
                if not resolved.is_relative_to(sagas_root):
                    return None
            except OSError:
                return None
    eff_root = repo_root if repo_root is not None else (
        sagas_root.parent.parent if sagas_root is not None else Path.cwd()
    )
    try:
        raw_text = _spi_read_text(
            path,
            repo_root=eff_root,
            store=store,
            viewer=viewer,
            max_bytes=2 * 1024 * 1024,
        )
    except (cs.ArtifactNotFoundError, FileNotFoundError):
        return None
    except (cs.ArtifactLockedError, cs.ArtifactRedactedError):
        raise
    except (cs.PathEscapeError, cs.StorageError, OSError):
        return None
    data = json.loads(raw_text)
    return data if isinstance(data, dict) else None


def load_rollback_saga(
    repo_root: Path | str,
    saga_id: str,
    *,
    store: Any = None,
    viewer: Any = None,
) -> dict[str, Any] | None:
    """Load an existing rollback saga record from ``.cns-local/rollback_sagas/`` (or legacy ``.eos-local/...``)."""
    clean_id = str(saga_id or "").strip()
    if not clean_id or "/" in clean_id or "\\" in clean_id or ".." in clean_id:
        return None
    root = Path(repo_root).expanduser().resolve()
    eff_store = store if store is not None else _storage_spi().StoreRegistry.for_repo(root).get_provider()
    if not _is_posix_store(eff_store):
        cs = _storage_spi()
        caps = eff_store.capabilities()
        mount_id = str(getattr(eff_store, "mount_id", None) or cs.DEFAULT_MOUNT)
        ref = cs.ObjRef(
            backend=caps.backend_id,
            mount=mount_id,
            logical_key=f".cns-local/rollback_sagas/{clean_id}.json",
        )
        return _read_saga_json_nofollow(ref, repo_root=root, store=eff_store, viewer=viewer)
    sagas_dir = cns_config.resolve_repo_state_dir(root, ".cns-local", ".eos-local") / "rollback_sagas"
    if sagas_dir.is_symlink() or not sagas_dir.is_dir():
        return None
    return _read_saga_json_nofollow(
        sagas_dir / f"{clean_id}.json",
        sagas_dir.resolve(),
        repo_root=root,
        store=store,
        viewer=viewer,
    )


def list_rollback_sagas(
    repo_root: Path | str,
    *,
    store: Any = None,
    viewer: Any = None,
) -> list[dict[str, Any]]:
    """List rollback saga records in ``.cns-local/rollback_sagas/`` (or legacy ``.eos-local/...``)."""
    cs = _storage_spi()
    eff_viewer = viewer if viewer is not None else cs.ViewerContext.local_cli()
    root = Path(repo_root).expanduser().resolve()
    eff_store = store if store is not None else cs.StoreRegistry.for_repo(root).get_provider()
    if not _is_posix_store(eff_store):
        entries = eff_store.list_refs(".cns-local/rollback_sagas", viewer=eff_viewer, recursive=False)
        out: list[dict[str, Any]] = []
        for entry in sorted(entries, key=lambda e: e.ref.logical_key):
            if not entry.ref.logical_key.endswith(".json"):
                continue
            rec = _read_saga_json_nofollow(entry.ref, repo_root=root, store=eff_store, viewer=eff_viewer)
            if rec is not None:
                out.append(rec)
        return out
    sagas_dir = cns_config.resolve_repo_state_dir(root, ".cns-local", ".eos-local") / "rollback_sagas"
    if sagas_dir.is_symlink() or not sagas_dir.is_dir():
        return []
    resolved_dir = sagas_dir.resolve()
    out = []
    for entry in sorted(sagas_dir.glob("*.json")):
        rec = _read_saga_json_nofollow(entry, resolved_dir, repo_root=root, store=store, viewer=eff_viewer)
        if rec is not None:
            out.append(rec)
    return out


__all__ = [
    "evaluate_decision_rollback_gate",
    "execute_decision_rollback",
    "list_rollback_sagas",
    "load_rollback_saga",
    "plan_decision_rollback",
]
