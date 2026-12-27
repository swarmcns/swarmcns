"""Tests for Opt-In Observational Memory Consolidation (EPIC_069_A2A S2-02).

Covers:
  1. Tier-0 default OFF config (`recall.consolidate: false`) and `require_enabled=True` skip.
  2. Scanning aged (> `after_days`) archived `.cns-board/archive/` threads, closed epics,
     and `cns rewind` Negative Memory entries (both `.cns-local/attempts/` JSON and card
     `## Prior Attempt Summary (Do Not Repeat)` sections), while ignoring recent entries.
  3. Deterministic `$0` extractive mode preserving `[source_id]` citations + opt-in
     `triage_model` summarizer hook (including fail-loud when callback missing and
     guaranteed citation preservation).
  4. Decay scoring & non-destructive archival pruning of duplicates (`merged_source_ids`)
     and low-utility aged observations, while NEVER modifying or deleting `DECISIONS.md`,
     verification receipts (`verify-*.log`), source archives, attempt JSONs, or Git history.
  5. Strict multi-scope `ScopeId` (`ScopeLattice`) isolation across `public`, `repo_private`,
     `local_private`, and custom `mount:*` scopes — zero cross-scope deduplication,
     summarization prompt bleed, digest mixing, or shard contamination.
  6. `dry_run=True` determinism with zero disk/shard/opaque writes.
  7. Mandatory `allow_plaintext_disk_index=False` enforcement: zero `.sqlite` or `.json`
     files written to disk, routing strictly through `OpaqueShardStore` (or non-POSIX
     `ArtifactStoreProvider` via `StoreBackedOpaqueShardStore`), and fail-closed
     `RecallSecurityError` when no opaque store is supplied.
  8. `format_consolidation_text()` human CLI formatting.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_recall  # noqa: E402
import cns_recall_shards as shards  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_git  # noqa: E402


BASE_NOW = datetime(2026, 12, 27, 18, 0, 0, tzinfo=timezone.utc).timestamp()


def _iso_days_ago(days: float) -> str:
    ts = BASE_NOW - days * 86400.0
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_file(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _seed_board_archive(
    repo: Path,
    archive_id: str,
    messages: list[dict[str, Any]],
    *,
    created_at: str,
) -> Path:
    adir = repo / ".cns-board" / "archive"
    adir.mkdir(parents=True, exist_ok=True)
    rel_file = f"archive/{archive_id}.jsonl"
    arc_path = repo / ".cns-board" / rel_file
    arc_path.write_text(
        "\n".join(json.dumps(m) for m in messages) + "\n",
        encoding="utf-8",
    )
    idx_path = adir / "index.json"
    if idx_path.exists():
        idx = json.loads(idx_path.read_text(encoding="utf-8"))
    else:
        idx = {"archives": []}
    idx["archives"].append(
        {
            "id": archive_id,
            "file": rel_file,
            "created_at": created_at,
            "count": len(messages),
        }
    )
    idx_path.write_text(json.dumps(idx, indent=2), encoding="utf-8")
    return arc_path


def _seed_closed_epic(
    repo: Path,
    epic_id: str,
    *,
    title: str,
    status: str = "complete",
    updated_days_ago: float = 30.0,
    scope_id: str | None = None,
    visibility: str | None = None,
    body: str = "Completed verification milestones and shipped cleanly.",
    decisions_text: str | None = "# Decisions\n\n- DEC-2026-01: Immutable standing decision.\n",
    receipt_text: str | None = "Status: PASS\nVerified commit abc123\n",
) -> dict[str, Path]:
    ep_meta = repo / "specs" / epic_id / "_cns"
    lines = [
        "---",
        f"id: {epic_id}",
        f'title: "{title}"',
        f"status: {status}",
        f'updated: "{_iso_days_ago(updated_days_ago)[:10]}"',
    ]
    if scope_id is not None:
        lines.append(f"scope_id: {scope_id}")
    if visibility is not None:
        lines.append(f"visibility: {visibility}")
    lines.extend(["---", "", f"# {title}", "", body, ""])
    out: dict[str, Path] = {
        "epic_md": _write_file(ep_meta / "EPIC.md", "\n".join(lines)),
    }
    if decisions_text is not None:
        out["decisions"] = _write_file(ep_meta / "DECISIONS.md", decisions_text)
    if receipt_text is not None:
        out["receipt"] = _write_file(ep_meta / "evidence" / "verify-S1-01.log", receipt_text)
    return out


def _seed_rewind_attempt(
    repo: Path,
    epic_id: str,
    card_id: str,
    epoch: int,
    *,
    reason: str,
    days_ago: float = 20.0,
    category: str = "verify_fail",
    scope_id: str | None = None,
) -> Path:
    rec: dict[str, Any] = {
        "epic_id": epic_id,
        "card_id": card_id,
        "claim_epoch": epoch,
        "failure_category": category,
        "reason": reason,
        "archived_at": _iso_days_ago(days_ago),
    }
    if scope_id is not None:
        rec["scope_id"] = scope_id
    path = repo / ".cns-local" / "attempts" / epic_id / card_id / f"epoch_{epoch}.json"
    return _write_file(path, json.dumps(rec, indent=2))


class _FakeOpaqueNonPosixStore:
    """Minimal non-POSIX ArtifactStoreProvider with allow_plaintext_disk_index=False."""

    def __init__(self, mount_id: str = "vault", backend_id: str = "opaque_mem") -> None:
        self.mount_id = mount_id
        self._caps = cns_storage.StoreCapabilities(
            backend_id=backend_id,
            posix_path_backed=False,
            supports_cas=True,
            supports_append_log=False,
            supports_blobs=True,
            supports_worktrees=False,
            supports_git_history=False,
            supports_locking=False,
            allow_plaintext_disk_index=False,
        )
        self._blobs: dict[str, tuple[bytes, str]] = {}

    def capabilities(self) -> cns_storage.StoreCapabilities:
        return self._caps

    def read(self, ref: cns_storage.ObjRef, *, viewer: cns_storage.ViewerContext, max_bytes: int | None = None):
        return self.read_blob(ref, viewer=viewer)

    def stat(self, ref: cns_storage.ObjRef, *, viewer: cns_storage.ViewerContext):
        item = self._blobs.get(ref.logical_key)
        if item is None:
            return None
        raw, sc = item
        if not viewer.can_see(sc):
            return cns_storage.Locked(ref=ref, scope_id=sc, reason="scope_denied")
        return cns_storage.ArtifactMeta(
            ref=ref,
            scope_id=sc,
            size_bytes=len(raw),
            version_token="v1",
            content_hash=hashlib.sha256(raw).hexdigest(),
        )

    def list_refs(self, prefix: Any, *, viewer: cns_storage.ViewerContext, recursive: bool = True):
        pfx = prefix.logical_key if isinstance(prefix, cns_storage.ObjRef) else str(prefix).strip("/")
        out = []
        for key, (raw, sc) in sorted(self._blobs.items()):
            if pfx and not (key == pfx or key.startswith(pfx + "/")):
                continue
            if not viewer.can_see(sc):
                continue
            ref = cns_storage.ObjRef(backend=self._caps.backend_id, mount=self.mount_id, logical_key=key)
            out.append(
                cns_storage.ArtifactEntry(
                    ref=ref,
                    scope_id=sc,
                    version_token="v1",
                    content_hash=hashlib.sha256(raw).hexdigest(),
                    size_bytes=len(raw),
                )
            )
        return out

    def write_cas(self, ref: cns_storage.ObjRef, content: bytes | str, *, expected_version: Any, scope_id: str, mode: int | None = None, actor: str = ""):
        raw = content if isinstance(content, bytes) else content.encode("utf-8")
        return self.write_blob(ref, raw, expected_version=expected_version, scope_id=scope_id, mode=mode)

    def append_record(self, ref: cns_storage.ObjRef, entry: Any, *, idempotency_key: str | None = None, scope_id: str):
        raise cns_storage.UnsupportedCapabilityError("append_record not supported")

    def transition_bucket(self, src_ref: cns_storage.ObjRef, dst_ref: cns_storage.ObjRef, updated_content: Any, *, expected_src_version: Any, scope_id: str):
        raise cns_storage.UnsupportedCapabilityError("transition_bucket not supported")

    def read_blob(self, ref: cns_storage.ObjRef, *, viewer: cns_storage.ViewerContext):
        item = self._blobs.get(ref.logical_key)
        if item is None:
            raise cns_storage.ArtifactNotFoundError(ref.uri)
        raw, sc = item
        if not viewer.can_see(sc):
            return cns_storage.Locked(ref=ref, scope_id=sc, reason="scope_denied")
        sha = hashlib.sha256(raw).hexdigest()
        meta = cns_storage.ArtifactMeta(ref=ref, scope_id=sc, size_bytes=len(raw), version_token=sha, content_hash=sha)
        return cns_storage.Readable(ref=ref, content=raw, meta=meta, version_token=sha, content_hash=sha, scope_id=sc)

    def write_blob(self, ref: cns_storage.ObjRef, data: bytes, *, expected_version: Any, scope_id: str, mode: int | None = None):
        sc = cns_storage.validate_scope_id(scope_id)
        raw = bytes(data)
        self._blobs[ref.logical_key] = (raw, sc)
        sha = hashlib.sha256(raw).hexdigest()
        return cns_storage.WriteResult(ref=ref, version_token=sha, content_hash=sha, scope_id=sc, size_bytes=len(raw), created=True)

    def purge_trashed_only(self, ref: cns_storage.ObjRef, *, actor: str, reason: str, gate_verdict: str) -> None:
        raise cns_storage.UnsupportedCapabilityError("purge not supported")


def test_default_off_tier0_and_require_enabled_skip(tmp_path: Path) -> None:
    cfg = cns_recall.load_consolidation_config(tmp_path)
    assert cfg["enabled"] is False
    assert cfg["after_days"] == 14.0
    assert cfg["mode"] == "extractive"
    assert cns_recall.is_consolidation_enabled(tmp_path) is False

    res = cns_recall.consolidate_observational_memory(
        tmp_path,
        require_enabled=True,
        now_epoch=BASE_NOW,
    )
    assert res["ok"] is True
    assert res["skipped"] is True
    assert res["reason"] == "recall.consolidate_disabled"
    assert not (tmp_path / ".cns-local" / "observational_memory").exists()
    assert not (tmp_path / ".cns-local" / "recall_shards").exists()

    # Enabling via cns_repo_config.yaml turns it on cleanly.
    _write_file(
        tmp_path / "cns" / "cns_repo_config.yaml",
        "recall:\n  consolidate: true\n  consolidate_after_days: 21\n",
    )
    cfg_on = cns_recall.load_consolidation_config(tmp_path)
    assert cfg_on["enabled"] is True
    assert cfg_on["after_days"] == 21.0
    assert cns_recall.is_consolidation_enabled(tmp_path) is True


def test_consolidate_sources_decay_dedup_and_immutability(tmp_path: Path) -> None:
    ep_files = _seed_closed_epic(
        tmp_path,
        "EPIC_010_OLD",
        title="Legacy Shard Migration",
        updated_days_ago=30.0,
        scope_id="public",
        body="Migrated index tables and verified DEC-2026-01 invariants.",
    )
    # Recent closed epic (< 14 days) must NOT be swept.
    _seed_closed_epic(
        tmp_path,
        "EPIC_011_NEW",
        title="Brand New Epic",
        updated_days_ago=3.0,
        scope_id="public",
    )
    # Aged board archive with duplicate high-utility escalation + low-utility noise + recent msg.
    arc_path = _seed_board_archive(
        tmp_path,
        "board-001",
        [
            {
                "id": "m1",
                "ts": _iso_days_ago(25.0),
                "kind": "escalation",
                "scope_id": "public",
                "message": "Resolved deadlock on shard flush for EPIC_010_OLD before release gate.",
            },
            {
                "id": "m2",
                "ts": _iso_days_ago(26.0),
                "kind": "escalation",
                "scope_id": "public",
                "message": "Resolved deadlock on shard flush for EPIC_010_OLD before release gate!",
            },
            {
                "id": "m3",
                "ts": _iso_days_ago(200.0),
                "kind": "note",
                "scope_id": "public",
                "message": "ok",
            },
            {
                "id": "m4",
                "ts": _iso_days_ago(2.0),
                "kind": "escalation",
                "scope_id": "public",
                "message": "Very recent thread must remain untouched.",
            },
        ],
        created_at=_iso_days_ago(25.0),
    )
    # Aged rewind attempt JSON (default local_private) + card Negative Memory section (public).
    attempt_path = _seed_rewind_attempt(
        tmp_path,
        "EPIC_010_OLD",
        "S1-01",
        1,
        reason="Avoid skipping O_NOFOLLOW when opening shard sidecars.",
        days_ago=22.0,
    )
    card_nm_path = _write_file(
        tmp_path / "specs" / "EPIC_010_OLD" / "_cns" / "work" / "S1-02.md",
        "\n".join([
            "---",
            "id: S1-02",
            "title: Public Card",
            "scope_id: public",
            f'updated: "{_iso_days_ago(20.0)[:10]}"',
            "---",
            "",
            "## Prior Attempt Summary (Do Not Repeat)",
            "",
            "- Epoch 2 (verify_fail): Never bypass DEC-2026-01 lock ordering.",
            "",
        ]),
    )

    decisions_before = _sha256(ep_files["decisions"])
    receipt_before = _sha256(ep_files["receipt"])
    archive_before = _sha256(arc_path)
    attempt_before = _sha256(attempt_path)
    card_before = _sha256(card_nm_path)

    res = cns_recall.consolidate_observational_memory(
        tmp_path,
        after_days=14.0,
        now_epoch=BASE_NOW,
        mode="extractive",
    )
    assert res["ok"] is True
    assert res["dry_run"] is False
    assert res["non_destructive"] is True
    assert res["scopes_processed"] == ["local_private", "public"]

    pub = res["per_scope"]["public"]
    assert pub["scanned_count"] == 5  # EPIC_010_OLD + m1 + m2 + m3 + S1-02 NM
    assert pub["duplicate_pruned_count"] == 1
    assert pub["low_utility_pruned_count"] == 1
    assert pub["retained_count"] == 3
    assert "EPIC_011_NEW" not in pub["digest_markdown"]
    assert "m4" not in pub["digest_markdown"]
    assert "[epic:EPIC_010_OLD]" in pub["digest_markdown"]
    assert "[board:board-001:m1]" in pub["digest_markdown"]
    assert "also: board:board-001:m2" in pub["digest_markdown"]  # preserved as merged alias
    assert "board:board-001:m2" in pub["source_ids"]
    assert "[negative_memory:EPIC_010_OLD:S1-02:1]" in pub["digest_markdown"]

    priv = res["per_scope"]["local_private"]
    assert priv["scanned_count"] == 1
    assert "[rewind:EPIC_010_OLD:S1-01:epoch_1]" in priv["digest_markdown"]
    # Zero cross-scope leakage between public and local_private digests.
    assert "O_NOFOLLOW" not in pub["digest_markdown"]
    assert "EPIC_010_OLD:S1-02" not in priv["digest_markdown"]

    # Source files, DECISIONS.md, and verification receipts MUST be byte-for-byte untouched.
    assert _sha256(ep_files["decisions"]) == decisions_before
    assert _sha256(ep_files["receipt"]) == receipt_before
    assert _sha256(arc_path) == archive_before
    assert _sha256(attempt_path) == attempt_before
    assert _sha256(card_nm_path) == card_before

    # Verify shards actually persisted isolated digests & non-destructive pruning records.
    prov = cns_recall.open_recall_shard_provider(tmp_path)
    try:
        pub_digests = prov.list_episodic_digests("public")
        assert len(pub_digests) == 1
        assert pub_digests[0]["scope_id"] == "public"
        assert "O_NOFOLLOW" not in pub_digests[0]["body"]
        pub_state = prov.get_consolidation_state("public")
        assert pub_state["pruned_count"] == 2
        assert all(p["archived"] is True for p in pub_state["pruned_observations"])

        priv_digests = prov.list_episodic_digests("local_private")
        assert len(priv_digests) == 1
        assert priv_digests[0]["scope_id"] == "local_private"
        assert "O_NOFOLLOW" in priv_digests[0]["body"]
    finally:
        prov.close_all()

    formatted = cns_recall.format_consolidation_text(res)
    assert "Observational Memory Consolidation" in formatted
    assert "scope=public" in formatted
    assert "scope=local_private" in formatted


def test_dry_run_deterministic_zero_writes(tmp_path: Path) -> None:
    _seed_closed_epic(
        tmp_path,
        "EPIC_020_DRY",
        title="Dry Run Test",
        updated_days_ago=30.0,
        scope_id="public",
    )
    r1 = cns_recall.consolidate_observational_memory(
        tmp_path,
        scope_id="public",
        after_days=14.0,
        dry_run=True,
        now_epoch=BASE_NOW,
    )
    r2 = cns_recall.consolidate_observational_memory(
        tmp_path,
        scope_id="public",
        after_days=14.0,
        dry_run=True,
        now_epoch=BASE_NOW,
    )
    assert r1 == r2
    assert r1["dry_run"] is True
    assert r1["per_scope"]["public"]["persisted_in_shard"] is False
    assert r1["per_scope"]["public"]["persisted_artifact_uri"] is None
    assert not (tmp_path / ".cns-local" / "recall_shards").exists()
    assert not (tmp_path / ".cns-local" / "observational_memory").exists()


def test_strict_multi_scope_isolation_and_private_alias(tmp_path: Path) -> None:
    shared_text = "Shared escalation message checking duplicate isolation across scopes."
    _seed_board_archive(
        tmp_path,
        "board-002",
        [
            {"id": "pub1", "ts": _iso_days_ago(30.0), "kind": "escalation", "scope_id": "public", "message": shared_text},
            {"id": "rp1", "ts": _iso_days_ago(30.0), "kind": "escalation", "scope_id": "repo_private", "message": f"REPO_PRIV_SECRET {shared_text}"},
            {"id": "lp1", "ts": _iso_days_ago(30.0), "kind": "escalation", "message": f"LOCAL_PRIV_SECRET {shared_text}"},  # unlabeled -> fails closed to local_private
            {"id": "ma1", "ts": _iso_days_ago(30.0), "kind": "escalation", "scope_id": "mount:client_a", "message": f"CLIENT_A_SECRET {shared_text}"},
            {"id": "mb1", "ts": _iso_days_ago(30.0), "kind": "escalation", "scope_id": "mount:client_b", "message": f"CLIENT_B_SECRET {shared_text}"},
        ],
        created_at=_iso_days_ago(30.0),
    )

    # Summarizer callback must receive strictly one scope per invocation.
    seen_calls: list[tuple[str, list[str]]] = []

    def _hook(items: Any, sc: str) -> str:
        seen_calls.append((sc, [str(i["source_id"]) for i in items]))
        return f"# Custom Digest ({sc})\nSummary for {len(items)} items.\n"

    viewer = cns_storage.ViewerContext.create(
        "operator",
        visible={"public", "repo_private", "local_private", "mount:client_a", "mount:client_b"},
    )
    res = cns_recall.consolidate_observational_memory(
        tmp_path,
        viewer=viewer,
        after_days=14.0,
        mode="triage_model",
        summarizer=_hook,
        now_epoch=BASE_NOW,
    )
    assert res["scopes_processed"] == [
        "local_private",
        "mount:client_a",
        "mount:client_b",
        "public",
        "repo_private",
    ]
    assert seen_calls == [
        ("local_private", ["board:board-002:lp1"]),
        ("mount:client_a", ["board:board-002:ma1"]),
        ("mount:client_b", ["board:board-002:mb1"]),
        ("public", ["board:board-002:pub1"]),
        ("repo_private", ["board:board-002:rp1"]),
    ]
    # Citations automatically appended when summarizer omits them.
    for sc, sids in seen_calls:
        md = res["per_scope"][sc]["digest_markdown"]
        for sid in sids:
            assert f"[{sid}]" in md
    assert "CLIENT_B_SECRET" not in res["per_scope"]["mount:client_a"]["digest_markdown"]
    assert "LOCAL_PRIV_SECRET" not in res["per_scope"]["public"]["digest_markdown"]
    assert "REPO_PRIV_SECRET" not in res["per_scope"]["public"]["digest_markdown"]

    # Public viewer with scope_id="private" MUST NOT widen clearance.
    pub_res = cns_recall.consolidate_observational_memory(
        tmp_path,
        viewer=cns_storage.ViewerContext.public_only(),
        scope_id="private",
        dry_run=True,
        now_epoch=BASE_NOW,
    )
    assert pub_res["scopes_processed"] == []
    assert pub_res["total_scanned"] == 0

    # Local viewer with scope_id="private" selects strictly repo_private + local_private.
    priv_res = cns_recall.consolidate_observational_memory(
        tmp_path,
        scope_id="private",
        dry_run=True,
        now_epoch=BASE_NOW,
    )
    assert priv_res["scopes_processed"] == ["local_private", "repo_private"]


def test_triage_model_requires_summarizer_callback(tmp_path: Path) -> None:
    with pytest.raises(cns_recall.RecallError, match="summarizer callback"):
        cns_recall.consolidate_observational_memory(
            tmp_path,
            scope_id="public",
            mode="triage_model",
            dry_run=True,
            now_epoch=BASE_NOW,
        )


def test_allow_plaintext_disk_index_false_enforced_with_opaque_store_and_fail_closed(
    tmp_path: Path,
) -> None:
    _seed_board_archive(
        tmp_path,
        "board-003",
        [
            {
                "id": "v1",
                "ts": _iso_days_ago(30.0),
                "kind": "escalation",
                "scope_id": "mount:vault",
                "message": "CONFIDENTIAL_VAULT_TOKEN_98765 rotated safely.",
            },
        ],
        created_at=_iso_days_ago(30.0),
    )

    vault_store = _FakeOpaqueNonPosixStore(mount_id="vault")
    reg = cns_storage.StoreRegistry(repo_root=tmp_path)
    reg.register_mount(
        "default",
        cns_storage_git.get_git_plain_store(tmp_path),
        root_path=tmp_path,
        default_scope="public",
    )
    reg.register_mount(
        "vault",
        vault_store,
        default_scope="mount:vault",
    )
    viewer = cns_storage.ViewerContext.create("vault-op", visible={"public", "mount:vault"})

    # 1. Fail closed when no OpaqueShardStore or non-POSIX ArtifactStoreProvider is supplied.
    with pytest.raises(cns_recall.RecallSecurityError, match="OpaqueShardStore"):
        cns_recall.consolidate_observational_memory(
            tmp_path,
            viewer=viewer,
            scope_id="mount:vault",
            registry=reg,
            now_epoch=BASE_NOW,
        )
    assert not (tmp_path / ".cns-local" / "recall_shards").exists()
    assert not (tmp_path / ".cns-local" / "observational_memory").exists()

    # 2. Succeed cleanly via explicit InMemoryOpaqueShardStore with ZERO plaintext disk writes.
    mem_opaque = shards.InMemoryOpaqueShardStore()
    res_opaque = cns_recall.consolidate_observational_memory(
        tmp_path,
        viewer=viewer,
        scope_id="mount:vault",
        registry=reg,
        opaque_store=mem_opaque,
        now_epoch=BASE_NOW,
    )
    assert res_opaque["allow_plaintext_disk_index"] is False
    assert res_opaque["persistence_mode"] == "opaque"
    assert mem_opaque.list_stored_scopes() == ["mount:vault"]
    assert not (tmp_path / ".cns-local" / "recall_shards").exists()
    assert not (tmp_path / ".cns-local" / "observational_memory").exists()

    # Reload strictly from opaque store to verify round-trip digest fidelity.
    reloaded = shards.SqliteRecallShardProvider(
        tmp_path,
        opaque_store=mem_opaque,
        allow_plaintext_disk_index=False,
        default_mode="opaque",
    )
    try:
        digests = reloaded.list_episodic_digests("mount:vault")
        assert len(digests) == 1
        assert "CONFIDENTIAL_VAULT_TOKEN_98765" in digests[0]["body"]
    finally:
        reloaded.close_all()

    # 3. Succeed cleanly via non-POSIX ArtifactStoreProvider (StoreBackedOpaqueShardStore).
    res_store = cns_recall.consolidate_observational_memory(
        tmp_path,
        viewer=viewer,
        scope_id="mount:vault",
        registry=reg,
        artifact_store=vault_store,
        now_epoch=BASE_NOW,
    )
    assert res_store["allow_plaintext_disk_index"] is False
    assert res_store["persistence_mode"] == "opaque_artifact_store"
    assert not (tmp_path / ".cns-local" / "recall_shards").exists()
    assert not (tmp_path / ".cns-local" / "observational_memory").exists()
    assert len(vault_store._blobs) >= 2  # .shard + .scope.json
    assert all(sc == "mount:vault" for _raw, sc in vault_store._blobs.values())

    # 4. Reject a disk-mode provider passed when allow_plaintext_disk_index=False.
    disk_prov = shards.SqliteRecallShardProvider(tmp_path, allow_plaintext_disk_index=True, default_mode="disk")
    try:
        with pytest.raises(cns_recall.RecallSecurityError, match="Refusing plaintext disk"):
            cns_recall.consolidate_observational_memory(
                tmp_path,
                viewer=viewer,
                scope_id="mount:vault",
                registry=reg,
                provider=disk_prov,
                now_epoch=BASE_NOW,
            )
    finally:
        disk_prov.close_all()
    assert not (tmp_path / ".cns-local" / "recall_shards").exists()

    # 5. dry_run=True still succeeds strictly in-memory with zero writes.
    dry = cns_recall.consolidate_observational_memory(
        tmp_path,
        viewer=viewer,
        scope_id="mount:vault",
        registry=reg,
        dry_run=True,
        now_epoch=BASE_NOW,
    )
    assert dry["allow_plaintext_disk_index"] is False
    assert dry["persistence_mode"] == "dry_run"
    assert not (tmp_path / ".cns-local" / "recall_shards").exists()
