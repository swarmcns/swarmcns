# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Regression tests for v2.14.0 S1-02 PRIV-06 & Storage Projection Seam Hardening.

Covers:
  1. ``allow_plaintext_disk_index: false`` forwarded into ``cns_scale._open_tier1_store``,
     ``cns_scale.rebuild_index``, ``cns_scale.index_card_transition``, and
     ``cns_cortex._open_sqlite_store`` (``:memory:`` or strictly
     ``DEFAULT_ALLOWED_NON_CONTENT_METADATA_FIELDS`` — zero forbidden content metadata
     like ``title``, ``owns_paths``, or raw event/fact bodies written to disk).
  2. Per-scope Cortex ``next_seq`` partitioning (backward compatible with legacy
     ``cortex/meta.json`` ``next_seq`` for ``public``; zero jump/leak from
     ``local_private`` / ``repo_private`` volume).
  3. ``cns_pods.bootstrap_pods`` stamping ``scope_id=scope_hint`` on pod heartbeats
     and ``cns_pods.doctor_pods`` suppressing hidden-scope split warnings and
     1-bit ``healthy`` leaks for uncleared ``ViewerContext`` callers.
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any

FRAMEWORK = Path(__file__).resolve().parent.parent / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_cortex  # noqa: E402
import cns_multipod  # noqa: E402
import cns_pods  # noqa: E402
import cns_privacy  # noqa: E402
import cns_scale  # noqa: E402
import cns_storage  # noqa: E402


def _init_git_repo(repo: Path, *, config_yaml: str = "") -> Path:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo), "init", "-q", "-b", "main"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test User"], check=True)
    cfg_dir = repo / "cns"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    if config_yaml:
        (cfg_dir / "cns_repo_config.yaml").write_text(config_yaml, encoding="utf-8")
    elif not (cfg_dir / "cns_repo_config.yaml").exists():
        (cfg_dir / "cns_repo_config.yaml").write_text(
            "repo_id: test_privacy_seams\nstorage:\n  mode: git_plain\n",
            encoding="utf-8",
        )
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
    return repo


def _write_epic(
    repo_root: Path,
    epic_id: str,
    *,
    scope_id: str = "public",
    cards: dict[str, str] | None = None,
    events: dict[str, list[dict[str, Any]]] | None = None,
) -> Path:
    ep_dir = repo_root / "specs" / epic_id / "_cns"
    work_dir = ep_dir / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    (ep_dir / "EPIC.md").write_text(
        f"---\nid: {epic_id}\ntitle: {epic_id}\nscope_id: {scope_id}\nstatus: active\n---\n",
        encoding="utf-8",
    )
    for cid, body in (cards or {}).items():
        (work_dir / f"{cid}.md").write_text(body, encoding="utf-8")
    for cid, evs in (events or {}).items():
        ev_path = ep_dir / "events" / "cards" / cns_scale.card_event_bucket(cid) / f"{cid}.jsonl"
        ev_path.parent.mkdir(parents=True, exist_ok=True)
        lines = [json.dumps(e, sort_keys=True) for e in evs]
        ev_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return repo_root / "specs" / epic_id


def _write_privacy_pin(repo: Path, *, repo_posture: str = "public") -> None:
    cns_dir = repo / "cns"
    cns_dir.mkdir(parents=True, exist_ok=True)
    (cns_dir / "privacy.yaml").write_text(
        f"repo_posture: {repo_posture}\n",
        encoding="utf-8",
    )
    pin_dir = repo / ".cns-local"
    pin_dir.mkdir(parents=True, exist_ok=True)
    # Pin posture cleanly via cns_privacy API if available.
    if hasattr(cns_privacy, "pin_privacy_policy"):
        cns_privacy.pin_privacy_policy(repo)
    elif hasattr(cns_privacy, "write_privacy_pin"):
        cns_privacy.write_privacy_pin(repo)


def _sqlite_files_under(root: Path) -> list[Path]:
    return sorted(
        p for p in root.rglob("*") if p.is_file() and (p.suffix in (".sqlite", ".sqlite3", ".db") or ".sqlite-" in p.name)
    )


def _raw_db_bytes(db_dir: Path) -> bytes:
    buf = bytearray()
    if not db_dir.is_dir():
        return b""
    for p in sorted(db_dir.iterdir()):
        if p.is_file() and (p.name.endswith(".sqlite") or ".sqlite-" in p.name):
            buf.extend(p.read_bytes())
    return bytes(buf)


# ---------------------------------------------------------------------------
# 1. allow_plaintext_disk_index: false enforcement in cns_scale & cns_cortex
# ---------------------------------------------------------------------------


def test_open_tier1_store_honors_allow_plaintext_disk_index(tmp_path: Path) -> None:
    cns_storage.clear_lazy_storage_config_cache()
    repo_nodisk = _init_git_repo(
        tmp_path / "nodisk",
        config_yaml=(
            "repo_id: nodisk_repo\n"
            "storage:\n"
            "  mode: git_indexed\n"
            "  allow_plaintext_disk_index: false\n"
        ),
    )
    store = cns_scale._open_tier1_store(repo_nodisk)
    try:
        assert store.in_memory is True
        assert store.capabilities().allow_plaintext_disk_index is False
        assert _sqlite_files_under(repo_nodisk) == []
    finally:
        store.close()

    # Positive control: default allows disk index.
    repo_disk = _init_git_repo(
        tmp_path / "disk",
        config_yaml="repo_id: disk_repo\nstorage:\n  mode: git_indexed\n",
    )
    store_ok = cns_scale._open_tier1_store(repo_disk)
    try:
        assert store_ok.in_memory is False
        assert store_ok.capabilities().allow_plaintext_disk_index is True
        assert (repo_disk / ".cns-local" / "tier1" / "state.sqlite").is_file()
    finally:
        store_ok.close()


def test_rebuild_index_and_transition_top_level_nodisk_zero_disk_files(tmp_path: Path) -> None:
    cns_storage.clear_lazy_storage_config_cache()
    repo = _init_git_repo(
        tmp_path / "top_nodisk",
        config_yaml=(
            "repo_id: top_nodisk\n"
            "storage:\n"
            "  mode: git_indexed\n"
            "  allow_plaintext_disk_index: false\n"
        ),
    )
    ep_dir = _write_epic(
        repo,
        "EPIC_001_SECRET",
        scope_id="local_private",
        cards={
            "S1-01": (
                "---\n"
                "id: S1-01\n"
                "status: in_progress\n"
                "owner: worker-1\n"
                "title: SECRET_TITLE_SENTINEL_111\n"
                "notes: SECRET_NOTES_SENTINEL_222\n"
                "owns_paths: [\"secret/key_path_333.py\"]\n"
                "---\n"
            ),
        },
        events={
            "S1-01": [
                {
                    "card_id": "S1-01",
                    "event": "transition",
                    "scope_id": "local_private",
                    "reason": "SECRET_EVENT_BODY_444",
                    "ts": "2026-12-27T00:00:00Z",
                }
            ]
        },
    )

    res = cns_scale.rebuild_index(repo)
    assert res["ok"] is True
    assert res["in_memory"] is True
    assert res["db_dir"] == ":memory:"
    assert res["leases_indexed"] == 0
    assert _sqlite_files_under(repo) == []

    status = cns_scale.scale_status(repo)
    assert status["tier1_db_dir"] == ":memory:"
    assert _sqlite_files_under(repo) == []

    tr = cns_scale.index_card_transition(
        repo,
        ep_dir,
        epic_id="EPIC_001_SECRET",
        card_id="S1-01",
        scope_id="local_private",
        status="in_progress",
        owner="worker-1",
        owns_paths=["secret/key_path_333.py"],
        meta={"title": "SECRET_TITLE_SENTINEL_111", "summary": "SECRET_SUMMARY_555"},
        event_payload={"reason": "SECRET_EVENT_BODY_444"},
    )
    assert tr is not None and tr["indexed"] is True
    assert _sqlite_files_under(repo) == []


def test_rebuild_index_per_mount_nodisk_strips_forbidden_metadata_on_disk(tmp_path: Path) -> None:
    cns_storage.clear_lazy_storage_config_cache()
    priv_mount = tmp_path / "priv_mount"
    priv_mount.mkdir(parents=True, exist_ok=True)
    repo = _init_git_repo(
        tmp_path / "mixed_mounts",
        config_yaml=(
            "repo_id: mixed_mounts\n"
            "storage:\n"
            "  mode: git_indexed\n"
            "  mounts:\n"
            "    priv_nodisk:\n"
            "      backend: git_plain\n"
            f"      path: {priv_mount.as_posix()}\n"
            "      default_scope: local_private\n"
            "      allow_plaintext_disk_index: false\n"
            "      epics: [EPIC_PRIV]\n"
        ),
    )
    _write_epic(
        repo,
        "EPIC_PUB",
        scope_id="public",
        cards={
            "P1-01": (
                "---\n"
                "id: P1-01\n"
                "status: in_progress\n"
                "owner: pub-worker\n"
                "title: PUBLIC_TITLE_VISIBLE\n"
                "owns_paths: [\"src/public.py\"]\n"
                "---\n"
            )
        },
    )
    priv_ep_dir = _write_epic(
        priv_mount,
        "EPIC_PRIV",
        scope_id="local_private",
        cards={
            "X1-01": (
                "---\n"
                "id: X1-01\n"
                "status: in_progress\n"
                "owner: priv-worker\n"
                "title: FORBIDDEN_PRIV_TITLE_AAA\n"
                "notes: FORBIDDEN_PRIV_NOTES_BBB\n"
                "owns_paths: [\"private/forbidden_path_CCC.py\"]\n"
                "priority: P1\n"
                "stage: S1\n"
                "---\n"
            )
        },
        events={
            "X1-01": [
                {
                    "card_id": "X1-01",
                    "event": "transition",
                    "scope_id": "local_private",
                    "body": "FORBIDDEN_EVENT_BODY_DDD",
                    "summary": "FORBIDDEN_EVENT_SUMMARY_EEE",
                    "status": "in_progress",
                    "ts": "2026-12-27T00:00:00Z",
                }
            ]
        },
    )

    res = cns_scale.rebuild_index(repo)
    assert res["ok"] is True
    assert res["cards_indexed"] == 2
    # Only EPIC_PUB's path lease should be indexed; EPIC_PRIV's owns_paths must be excluded.
    assert res["leases_indexed"] == 1

    store = cns_scale._open_tier1_store(repo)
    try:
        rows = {r["card_uid"]: r for r in store.list_card_index()}
        pub_row = rows["EPIC_PUB/P1-01"]
        priv_row = rows["EPIC_PRIV/X1-01"]

        # Positive control: normal mount keeps title and owns_paths.
        assert pub_row["meta"].get("title") == "PUBLIC_TITLE_VISIBLE"
        assert pub_row["owns_paths"] == ["src/public.py"]

        # Negative enforcement: allow_plaintext_disk_index=false mount strips forbidden fields.
        assert priv_row["owns_paths"] == []
        assert set(priv_row["meta"].keys()).issubset(cns_storage.DEFAULT_ALLOWED_NON_CONTENT_METADATA_FIELDS)
        assert "title" not in priv_row["meta"]
        assert "notes" not in priv_row["meta"]
        assert "owns_paths" not in priv_row["meta"]

        ev_rows = store.list_card_events_index(epic_id="EPIC_PRIV", card_id="X1-01")
        assert len(ev_rows) == 1
        assert set(ev_rows[0]["payload"].keys()).issubset(cns_storage.DEFAULT_ALLOWED_NON_CONTENT_METADATA_FIELDS)
        assert "body" not in ev_rows[0]["payload"]
        assert "summary" not in ev_rows[0]["payload"]
    finally:
        store.close()

    # Transition on the restricted mount must also strip forbidden metadata.
    cns_scale.index_card_transition(
        repo,
        priv_ep_dir,
        epic_id="EPIC_PRIV",
        card_id="X1-01",
        scope_id="local_private",
        status="in_progress",
        owner="priv-worker",
        owns_paths=["private/forbidden_transition_FFF.py"],
        meta={"title": "FORBIDDEN_TRANSITION_TITLE_GGG", "status": "in_progress"},
        event_payload={"reason": "FORBIDDEN_TRANSITION_REASON_HHH"},
    )

    raw_bytes = _raw_db_bytes(repo / ".cns-local" / "tier1")
    for sentinel in (
        b"FORBIDDEN_PRIV_TITLE_AAA",
        b"FORBIDDEN_PRIV_NOTES_BBB",
        b"FORBIDDEN_PATH_CCC",
        b"forbidden_path_CCC.py",
        b"FORBIDDEN_EVENT_BODY_DDD",
        b"FORBIDDEN_EVENT_SUMMARY_EEE",
        b"forbidden_transition_FFF.py",
        b"FORBIDDEN_TRANSITION_TITLE_GGG",
        b"FORBIDDEN_TRANSITION_REASON_HHH",
    ):
        assert sentinel not in raw_bytes, f"Forbidden content sentinel leaked to disk SQLite: {sentinel!r}"
    assert b"PUBLIC_TITLE_VISIBLE" in raw_bytes


def test_cortex_open_sqlite_store_and_mirror_honor_allow_plaintext_disk_index(tmp_path: Path) -> None:
    cns_storage.clear_lazy_storage_config_cache()
    # Case A: allow_plaintext_disk_index: false -> :memory:, zero SQLite files on disk.
    repo_nodisk = _init_git_repo(
        tmp_path / "cortex_nodisk",
        config_yaml=(
            "repo_id: cortex_nodisk\n"
            "storage:\n"
            "  mode: git_indexed\n"
            "  allow_plaintext_disk_index: false\n"
        ),
    )
    store = cns_cortex._open_sqlite_store(repo_nodisk)
    assert store is not None
    try:
        assert store.in_memory is True
        assert store.capabilities().allow_plaintext_disk_index is False
    finally:
        store.close()

    pub_res = cns_cortex.publish_fact(
        repo_nodisk,
        fact_type="PROVED",
        target_key="symbol:SECRET_CORTEX_TARGET_999",
        payload={"summary": "SECRET_CORTEX_BODY_888", "title": "SECRET_CORTEX_TITLE_777"},
        scope_id="local_private",
        use_sqlite=True,
        post_board_message=False,
    )
    assert pub_res["ok"] is True
    assert _sqlite_files_under(repo_nodisk) == []

    # Case B: even if an older board.sqlite already exists on disk, toggling
    # allow_plaintext_disk_index: false prevents writing new plaintext facts into it.
    repo_toggle = _init_git_repo(
        tmp_path / "cortex_toggle",
        config_yaml="repo_id: cortex_toggle\nstorage:\n  mode: git_indexed\n",
    )
    # Seed on-disk DB first while allowed (also positive control for append_cortex_fact mirroring).
    cns_cortex.publish_fact(
        repo_toggle,
        fact_type="PROVED",
        target_key="symbol:ALLOWED_PUBLIC_FACT",
        payload={"summary": "ALLOWED_PUBLIC_SUMMARY"},
        scope_id="public",
        use_sqlite=True,
        post_board_message=False,
    )
    db_dir = repo_toggle / ".cns-local" / "tier1"
    assert (db_dir / "board.sqlite").is_file()
    allowed_bytes = _raw_db_bytes(db_dir)
    assert b"ALLOWED_PUBLIC_SUMMARY" in allowed_bytes

    # Toggle allow_plaintext_disk_index: false.
    (repo_toggle / "cns" / "cns_repo_config.yaml").write_text(
        "repo_id: cortex_toggle\nstorage:\n  mode: git_indexed\n  allow_plaintext_disk_index: false\n",
        encoding="utf-8",
    )
    cns_storage.clear_lazy_storage_config_cache()
    cns_cortex.publish_fact(
        repo_toggle,
        fact_type="PROVED",
        target_key="symbol:POST_TOGGLE_SECRET_SYM",
        payload={"summary": "POST_TOGGLE_SECRET_BODY"},
        scope_id="local_private",
        use_sqlite=True,
        post_board_message=False,
    )
    after_bytes = _raw_db_bytes(db_dir)
    assert b"POST_TOGGLE_SECRET_SYM" not in after_bytes
    assert b"POST_TOGGLE_SECRET_BODY" not in after_bytes


# ---------------------------------------------------------------------------
# 2. Per-scope Cortex next_seq partitioning (zero count side-channel)
# ---------------------------------------------------------------------------


def test_cortex_next_seq_partitioned_per_scope_zero_public_jump(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "cortex_seq")
    meta_pub_path = cns_cortex._state_meta_path(repo, cns_storage.SCOPE_PUBLIC)

    f_pub_1 = cns_cortex.publish_fact(
        repo,
        fact_type="PROVED",
        target_key="symbol:shared_name",
        payload={"summary": "public 1"},
        scope_id="public",
        post_board_message=False,
    )["fact"]
    assert f_pub_1["seq"] == 1
    meta_pub_before = meta_pub_path.read_text(encoding="utf-8")

    priv_seqs: list[int] = []
    priv_fids: list[str] = []
    for i in range(5):
        f_priv = cns_cortex.publish_fact(
            repo,
            fact_type="PROVED",
            target_key="symbol:shared_name" if i == 0 else f"symbol:priv_{i}",
            payload={"summary": f"private {i}"},
            scope_id="local_private",
            post_board_message=False,
        )["fact"]
        priv_seqs.append(f_priv["seq"])
        priv_fids.append(f_priv["fact_id"])

    assert priv_seqs == [1, 2, 3, 4, 5]
    # Same (seq=1, fact_type, target_key) across scopes must NOT collide on fact_id.
    assert priv_fids[0] != f_pub_1["fact_id"]
    # public meta.json must be completely untouched by local_private writes.
    assert meta_pub_path.read_text(encoding="utf-8") == meta_pub_before
    priv_hash = cns_cortex._scope_hash("local_private")
    assert priv_hash not in meta_pub_before

    # repo_private also has its own independent counter.
    rp_seqs = [
        cns_cortex.publish_fact(
            repo,
            fact_type="NEEDED_LEMMA",
            target_key=f"subgoal:rp_{i}",
            payload={"summary": f"rp {i}"},
            scope_id="repo_private",
            post_board_message=False,
        )["fact"]["seq"]
        for i in range(3)
    ]
    assert rp_seqs == [1, 2, 3]

    # Public seq resumes cleanly at 2 with ZERO jump!
    f_pub_2 = cns_cortex.publish_fact(
        repo,
        fact_type="PROVED",
        target_key="symbol:pub_2",
        payload={"summary": "public 2"},
        scope_id="public",
        post_board_message=False,
    )["fact"]
    assert f_pub_2["seq"] == 2

    pub_listed = cns_cortex.list_cortex_facts(repo, viewer=cns_storage.ViewerContext.public_only())
    assert [f["seq"] for f in pub_listed["facts"]] == [2, 1]


def test_cortex_next_seq_legacy_meta_compat_and_log_seed(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "cortex_legacy")
    # Legacy meta.json with next_seq=42 for public default scope.
    meta_pub_path = cns_cortex._state_meta_path(repo, cns_storage.SCOPE_PUBLIC)
    meta_pub_path.parent.mkdir(parents=True, exist_ok=True)
    meta_pub_path.write_text('{"next_seq":42}\n', encoding="utf-8")

    # Pre-seed an existing local_private log without a scope meta.json.
    priv_log = cns_cortex._facts_path(repo, "local_private")
    priv_log.parent.mkdir(parents=True, exist_ok=True)
    priv_log.write_text(
        json.dumps(
            {
                "seq": 7,
                "fact_id": "CTX-000007-legacy",
                "fact_type": "PROVED",
                "target_key": "symbol:old_priv",
                "scope_id": "local_private",
                "payload": {},
            }
        )
        + "\n",
        encoding="utf-8",
    )

    f_pub = cns_cortex.publish_fact(
        repo,
        fact_type="PROVED",
        target_key="symbol:pub_legacy",
        payload={},
        scope_id="public",
        post_board_message=False,
    )["fact"]
    assert f_pub["seq"] == 42

    f_priv = cns_cortex.publish_fact(
        repo,
        fact_type="PROVED",
        target_key="symbol:priv_next",
        payload={},
        scope_id="local_private",
        post_board_message=False,
    )["fact"]
    assert f_priv["seq"] == 8

    # Legacy public meta.json only incremented for the public fact (42 -> 43).
    assert json.loads(meta_pub_path.read_text(encoding="utf-8"))["next_seq"] == 43


# ---------------------------------------------------------------------------
# 3. cns_pods heartbeat scope clamping & doctor_pods split warning suppression
# ---------------------------------------------------------------------------


def test_bootstrap_pods_stamps_scope_hint_on_heartbeats(tmp_path: Path) -> None:
    cns_storage.clear_lazy_storage_config_cache()
    repo = _init_git_repo(tmp_path / "pods_hb_scope")
    _write_privacy_pin(repo, repo_posture="public")
    _write_epic(
        repo,
        "EPIC_001_PUB",
        scope_id="public",
        cards={"A1-01": "---\nid: A1-01\nstatus: todo\ntitle: Pub\nowns_paths: [\"pub/a.py\"]\n---\n"},
    )
    _write_epic(
        repo,
        "EPIC_002_PRIV",
        scope_id="local_private",
        cards={"B1-01": "---\nid: B1-01\nstatus: todo\ntitle: Priv\nowns_paths: [\"priv/b.py\"]\n---\n"},
    )
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "add epics"], check=True)

    boot = cns_pods.bootstrap_pods(repo, target_agents=2500, pods=2, apply=True)
    assert boot["ok"] is True, boot
    assert len(boot["pods_created"]) == 2
    created_hints = {p["pod_id"]: p["scope_hint"] for p in boot["pods_created"]}
    assert "local_private" in created_hints.values()

    fleet_all = cns_multipod.list_fleet_pods(repo, viewer=cns_storage.ViewerContext.local_cli())
    hb_scopes = {p["pod_id"]: p["scope_id"] for p in fleet_all["pods"]}
    for pid, expected_scope in created_hints.items():
        assert hb_scopes[pid] == expected_scope, (pid, hb_scopes[pid], expected_scope)

    # Public viewer must NOT see pods stamped local_private.
    pub_fleet = cns_multipod.list_fleet_pods(repo, viewer=cns_storage.ViewerContext.public_only())
    pub_pod_ids = {p["pod_id"] for p in pub_fleet["pods"]}
    for pid, expected_scope in created_hints.items():
        if expected_scope == "local_private":
            assert pid not in pub_pod_ids
        elif expected_scope == "public":
            assert pid in pub_pod_ids


def test_doctor_pods_suppresses_hidden_scope_split_warnings(tmp_path: Path) -> None:
    cns_storage.clear_lazy_storage_config_cache()
    p1 = tmp_path / "pod1"
    p2 = tmp_path / "pod2"
    p1.mkdir(parents=True, exist_ok=True)
    p2.mkdir(parents=True, exist_ok=True)
    repo = _init_git_repo(
        tmp_path / "doctor_split",
        config_yaml=(
            "repo_id: doctor_split\n"
            "storage:\n"
            "  mode: federated_refs\n"
            "  mounts:\n"
            "    pod-1:\n"
            "      backend: git_plain\n"
            f"      path: {p1.as_posix()}\n"
            "      default_scope: public\n"
            "      epics: [EPIC_PUB_OK, EPIC_PRIV_SPLIT]\n"
            "    pod-2:\n"
            "      backend: git_plain\n"
            f"      path: {p2.as_posix()}\n"
            "      default_scope: local_private\n"
            "      epics: [EPIC_PRIV_SPLIT]\n"
        ),
    )
    _write_privacy_pin(repo, repo_posture="public")
    _write_epic(
        p1,
        "EPIC_PUB_OK",
        scope_id="public",
        cards={"P1-01": "---\nid: P1-01\nstatus: todo\ntitle: Pub OK\n---\n"},
    )
    _write_epic(
        p2,
        "EPIC_PRIV_SPLIT",
        scope_id="local_private",
        cards={"X1-01": "---\nid: X1-01\nstatus: todo\ntitle: Priv Split\n---\n"},
    )

    pub_viewer = cns_storage.ViewerContext.public_only()
    pub_doc = cns_pods.doctor_pods(repo, viewer=pub_viewer)
    assert pub_doc["ok"] is True
    assert pub_doc["healthy"] is True
    assert not any("split" in w.lower() for w in pub_doc["warnings"]), pub_doc["warnings"]
    assert "EPIC_PRIV_SPLIT" not in json.dumps(pub_doc)

    # Admin viewer cleared for local_private DOES see the split warning & unhealthy state.
    admin_doc = cns_pods.doctor_pods(repo, viewer=cns_storage.ViewerContext.local_cli())
    assert admin_doc["ok"] is True
    assert admin_doc["healthy"] is False
    assert any("EPIC_PRIV_SPLIT" in w for w in admin_doc["warnings"]), admin_doc["warnings"]

    # Positive control: split on a public epic IS reported to public_only viewer.
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "repo_id: doctor_split\n"
        "storage:\n"
        "  mode: federated_refs\n"
        "  mounts:\n"
        "    pod-1:\n"
        "      backend: git_plain\n"
        f"      path: {p1.as_posix()}\n"
        "      default_scope: public\n"
        "      epics: [EPIC_PUB_OK]\n"
        "    pod-2:\n"
        "      backend: git_plain\n"
        f"      path: {p2.as_posix()}\n"
        "      default_scope: public\n"
        "      epics: [EPIC_PUB_OK]\n",
        encoding="utf-8",
    )
    cns_storage.clear_lazy_storage_config_cache()
    pub_split_doc = cns_pods.doctor_pods(repo, viewer=pub_viewer)
    assert pub_split_doc["healthy"] is False
    assert any("EPIC_PUB_OK" in w for w in pub_split_doc["warnings"]), pub_split_doc["warnings"]

    # Custom tenant scope split must not leak even to local_cli without tenant clearance.
    p_tenant = tmp_path / "pod_tenant"
    p_tenant.mkdir(parents=True, exist_ok=True)
    _write_epic(
        p_tenant,
        "EPIC_TENANT_SPLIT",
        scope_id="tenant:secret",
        cards={"T1-01": "---\nid: T1-01\nstatus: todo\ntitle: Tenant Split\n---\n"},
    )
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "repo_id: doctor_split\n"
        "storage:\n"
        "  mode: federated_refs\n"
        "  mounts:\n"
        "    pod-1:\n"
        "      backend: git_plain\n"
        f"      path: {p1.as_posix()}\n"
        "      default_scope: tenant:secret\n"
        "      epics: [EPIC_TENANT_SPLIT]\n"
        "    pod-2:\n"
        "      backend: git_plain\n"
        f"      path: {p_tenant.as_posix()}\n"
        "      default_scope: tenant:secret\n"
        "      epics: [EPIC_TENANT_SPLIT]\n",
        encoding="utf-8",
    )
    cns_storage.clear_lazy_storage_config_cache()
    local_doc = cns_pods.doctor_pods(repo, viewer=cns_storage.ViewerContext.local_cli())
    assert local_doc["healthy"] is True
    assert not any("split" in w.lower() for w in local_doc["warnings"]), local_doc["warnings"]
    assert "EPIC_TENANT_SPLIT" not in json.dumps(local_doc)

    tenant_viewer = cns_storage.ViewerContext.create(
        "tenant-admin",
        visible=frozenset({"public", "repo_private", "local_private", "tenant:secret"}),
    )
    tenant_doc = cns_pods.doctor_pods(repo, viewer=tenant_viewer)
    assert tenant_doc["healthy"] is False
    assert any("EPIC_TENANT_SPLIT" in w for w in tenant_doc["warnings"]), tenant_doc["warnings"]


def _run_all() -> None:
    tests = [
        test_open_tier1_store_honors_allow_plaintext_disk_index,
        test_rebuild_index_and_transition_top_level_nodisk_zero_disk_files,
        test_rebuild_index_per_mount_nodisk_strips_forbidden_metadata_on_disk,
        test_cortex_open_sqlite_store_and_mirror_honor_allow_plaintext_disk_index,
        test_cortex_next_seq_partitioned_per_scope_zero_public_jump,
        test_cortex_next_seq_legacy_meta_compat_and_log_seed,
        test_bootstrap_pods_stamps_scope_hint_on_heartbeats,
        test_doctor_pods_suppresses_hidden_scope_split_warnings,
    ]
    for fn in tests:
        with tempfile.TemporaryDirectory() as td:
            fn(Path(td))
        print(f"PASS {fn.__name__}")
    print(f"ALL {len(tests)} TESTS PASSED")


if __name__ == "__main__":
    _run_all()
