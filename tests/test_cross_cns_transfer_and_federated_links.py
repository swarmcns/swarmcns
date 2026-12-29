"""Comprehensive tests for EPIC 004 Core SPI: cross-CNS URIs, privacy lattice, Hebbian pruning, MCP scope/extension fixes."""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path
from typing import Any

import pytest

_FW = str((Path(__file__).resolve().parent.parent / "framework").resolve())
if _FW not in sys.path:
    sys.path.insert(0, _FW)

import cns_config
import cns_cross_repo
import cns_mcp
import cns_privacy
import cns_recall
import cns_storage
import cns_storage_relocate
import cns_v19_gates
import epic


def _make_minimal_repo(tmp_path: Path, name: str = "repo", *, posture: str = "private_team") -> Path:
    root = tmp_path / name
    root.mkdir(parents=True, exist_ok=True)
    (root / "cns").mkdir(parents=True, exist_ok=True)
    (root / "cns" / "cns_repo_config.yaml").write_text(
        f"repo_id: {name}\nprivacy:\n  repo_posture: {posture}\n",
        encoding="utf-8",
    )
    return root


def test_cross_cns_uri_parsers_and_rejections() -> None:
    sha = "a" * 64
    u_repo = cns_cross_repo.parse_cross_repo_uri(
        f"cns+repo://novabase/git_plain/default/EPIC_001_NOT/NOT-01.md?ep=2&sha256={sha}"
    )
    assert u_repo["scheme"] == "cns+repo"
    assert u_repo["slug"] == "novabase"
    assert u_repo["backend"] == "git_plain"
    assert u_repo["epoch_pin"] == 2
    assert u_repo["sha256_pin"] == sha

    # Enclave backend must NEVER masquerade as cns+repo://
    with pytest.raises(cns_cross_repo.CrossRepoError, match="git_enclave"):
        cns_cross_repo.parse_cross_repo_uri("cns+repo://novabase/git_enclave/mind/obj1")

    # Enclave URI parses strictly
    u_enc = cns_cross_repo.parse_enclave_uri(
        f"cns+enc://novabase/mind/notes/p1.md?ep=3&sha256={sha}&kind=card"
    )
    assert u_enc["scheme"] == "cns+enc"
    assert u_enc["enclave_handle"] == "mind"
    assert u_enc["epoch_pin"] == 3
    assert u_enc["target_kind"] == "card"

    # Reject traversal, credentials, whitespace, fragments, invalid sha
    for bad in (
        "cns+enc://novabase/mind/../etc/passwd",
        "cns+enc://user@novabase/mind/obj1",
        "cns+enc://novabase/mind/obj1?sha256=nothex",
        "cns+enc://novabase/mind/obj1#frag",
        "cns+repo://novabase/git_plain/default/a b",
    ):
        with pytest.raises(cns_cross_repo.CrossRepoError):
            cns_cross_repo.parse_any_cross_cns_ref(bad)


def test_priv06_blocks_enclave_uris_in_tracked_plaintext(tmp_path: Path) -> None:
    root = _make_minimal_repo(tmp_path, "pubrepo", posture="public")
    card_path = root / "specs" / "EPIC_001_PUB" / "_cns" / "work" / "S1-01.md"
    card_path.parent.mkdir(parents=True, exist_ok=True)
    for bad_ref in (
        "cns+enc://novabase/mind/notes/secret.md",
        "enclave://mind/notes/secret.md",
        "cns://git_enclave/mind/notes/secret.md",
        ".cns-enclaves/mind/ep-0001/o/abc.cnse",
    ):
        hits = cns_privacy.check_priv06_references(
            root,
            card_path=card_path,
            meta={"depends_on_repo": [bad_ref]},
            body="",
        )
        assert hits, f"Expected PRIV-06 hit for {bad_ref}"


def test_card_schema_includes_transfer_relation_keys() -> None:
    for key in ("depends_on_repo", "moved_from", "inherited_from"):
        assert key in cns_config.CARD_RELATION_METADATA_KEYS
        assert key in epic.KNOWN_CARD_FIELDS


def test_is_foreign_card_private_detects_cns_local_and_enclaves(tmp_path: Path) -> None:
    root = _make_minimal_repo(tmp_path, "foreign")
    ep_dir = root / ".cns-local" / "streams" / "EPIC_001_PRV"
    card_p = ep_dir / "_cns" / "work" / "PRV-01.md"
    card_p.parent.mkdir(parents=True, exist_ok=True)
    card_p.write_text("---\nid: PRV-01\n---\n", encoding="utf-8")
    assert cns_cross_repo._is_foreign_card_private(root, ep_dir, card_p, {}) is True

    enc_ep = root / ".cns-enclaves" / "mind"
    enc_p = enc_ep / "ep-0001" / "o" / "x.cnse"
    enc_p.parent.mkdir(parents=True, exist_ok=True)
    enc_p.write_text("ct", encoding="utf-8")
    assert cns_cross_repo._is_foreign_card_private(root, enc_ep, enc_p, {}) is True


def test_resolve_cross_mount_no_existence_oracle_for_unauthorized_viewer(tmp_path: Path) -> None:
    root = _make_minimal_repo(tmp_path, "oracle")
    unauth_viewer = cns_storage.ViewerContext.public_only()

    class _FakeEnclaveProvider:
        def read(self, ref: Any, *, viewer: Any = None) -> Any:
            if ref.logical_key == "missing.md":
                raise cns_storage.ArtifactNotFoundError(ref.uri)
            return cns_storage.Locked(ref=ref, scope_id="mount:mind", reason="locked")

    class _FakeRegistry:
        def provider_for(self, ref: Any) -> Any:
            return _FakeEnclaveProvider()

    r_missing = cns_cross_repo.resolve_cross_mount_dependency(
        "cns://git_enclave/mind/missing.md",
        local_repo_root=root,
        store_registry=_FakeRegistry(),
        viewer=unauth_viewer,
    )
    r_locked = cns_cross_repo.resolve_cross_mount_dependency(
        "cns://git_enclave/mind/exists.md",
        local_repo_root=root,
        store_registry=_FakeRegistry(),
        viewer=unauth_viewer,
    )
    assert r_missing["reason"] == "opaque_unavailable"
    assert r_locked["reason"] == "opaque_unavailable"
    assert r_missing["opaque"] is True and r_locked["opaque"] is True
    assert r_missing["reachable"] is False and r_locked["reachable"] is False


def test_detect_cross_repo_cycles_handles_cns_uris_and_viewer(tmp_path: Path) -> None:
    root = _make_minimal_repo(tmp_path, "cyc")
    work = root / "specs" / "EPIC_001_CYC" / "_cns" / "work"
    work.mkdir(parents=True, exist_ok=True)
    (work / "S1-01.md").write_text(
        "---\nid: S1-01\ntitle: test\nstage: S1\nstatus: todo\n"
        "depends_on_repo:\n"
        "  - cns://git_plain/default/EPIC_001_CYC/S1-02.md\n"
        "  - cns+repo://peer/git_plain/default/EPIC_002_EXT/S1-01.md\n"
        "---\n",
        encoding="utf-8",
    )
    res = cns_cross_repo.detect_cross_repo_cycles(
        "cyc",
        root,
        registry={"cyc": root},
        verify_trust=False,
        viewer=cns_storage.ViewerContext.public_only(),
    )
    assert res["errors"] == []
    assert res["cycles"] == []


def test_prune_hebbian_edges_prunes_own_crdt_and_flags_peer_residuals(tmp_path: Path) -> None:
    root = _make_minimal_repo(tmp_path, "heb", posture="private_team")
    pub_dir = root / ".cns-hebbian" / "public"
    pub_dir.mkdir(parents=True, exist_ok=True)
    own_id = cns_recall._resolve_hebbian_device_id(root, actor_id="alice")
    (pub_dir / f"{own_id}.jsonl").write_text(
        json.dumps({"src": "EPIC_001_A/S1-01", "dst": "EPIC_001_A/S1-02", "rel": "depends_on", "hits": 3}) + "\n"
        + json.dumps({"src": "EPIC_002_B/S1-01", "dst": "EPIC_002_B/S1-02", "rel": "depends_on", "hits": 2}) + "\n",
        encoding="utf-8",
    )
    (pub_dir / "peer-bob.jsonl").write_text(
        json.dumps({"src": "EPIC_001_A/S1-01", "dst": "EPIC_002_B/S1-01", "rel": "related", "hits": 1}) + "\n",
        encoding="utf-8",
    )
    res = cns_recall.prune_hebbian_edges(root, card_ids=["EPIC_001_A/S1-01"], epic_ids=["EPIC_001_A"], actor_id="alice")
    assert res["ok"] is True
    assert res["crdt_pruned_own"] == 1
    assert res["peer_residual_files"] == [".cns-hebbian/public/peer-bob.jsonl"]
    # Own file keeps unrelated edge; peer file untouched
    own_lines = (pub_dir / f"{own_id}.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(own_lines) == 1
    assert "EPIC_002_B" in own_lines[0]
    assert "EPIC_001_A" in (pub_dir / "peer-bob.jsonl").read_text(encoding="utf-8")


def test_federated_link_and_transfer_downgrade_gates_exhaustive_fuzz() -> None:
    # Exhaustive checks on all 1,024 + 384 states plus seeded property checks
    rng = random.Random(20261229)
    for fk in cns_v19_gates.FEDERATED_LINK_FLOW_KINDS:
        for st in cns_v19_gates.FEDERATED_LINK_TIERS:
            for dt in cns_v19_gates.FEDERATED_LINK_TIERS:
                for rok in (False, True):
                    for vauth in (False, True):
                        for sh in (False, True):
                            for ov in (False, True):
                                for t1t2 in (False, True):
                                    d = cns_v19_gates.evaluate_cross_cns_federated_link_gate(
                                        fk, st, dt, rok, vauth, sh, ov, t1t2
                                    )
                                    assert d in cns_v19_gates.CROSS_CNS_FEDERATED_LINK_DECISIONS
                                    if not vauth:
                                        assert d == "opaque_unavailable"
                                    elif sh:
                                        assert d == "deny_shredded_target"
                                    if fk == "citation" and st in ("plain_public", "plain_private") and dt in ("enclave_t1", "enclave_t2") and vauth and not sh:
                                        assert d == "deny_tier_pointer_inversion"
                                    if fk == "citation" and st == "enclave_t1" and dt == "enclave_t2" and vauth and not sh and not t1t2:
                                        assert d == "deny_history_retention_mismatch"

    for _ in range(128):
        d = cns_v19_gates.evaluate_transfer_posture_downgrade_gate(
            dst_tier_lt_src=rng.choice((False, True)),
            dst_is_public=rng.choice((False, True)),
            posture_downgrade=rng.choice((False, True)),
            allow_downgrade=rng.choice((False, True)),
            shred_source=True,
            link_mode="tombstone",
            active_claims=False,
            human_apply=True,
        )
        assert d == "deny_shred_with_tombstone"


def test_mcp_scope_clearance_decision_and_extension_rejection_logging(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _make_minimal_repo(tmp_path, "mcprepo", posture="private_team")
    exc = cns_privacy.PrivacyPolicyError("blocked", decision="deny_mcp_scope_clearance")
    hint = cns_mcp._remediation_hint(exc)
    assert hint is not None
    assert "allowed_scopes" in hint
    assert "gitignored" not in hint

    srv = cns_mcp.CnsMcpServer(root, profile="cos", is_http=True)
    scoped = srv._with_repo_root(root)
    assert scoped.is_http is True

    # Transient extension rejection must log and must NOT poison _ext_cache_gen permanently
    logs: list[str] = []
    monkeypatch.setattr(srv, "_log", logs.append)
    import cns_extensions

    monkeypatch.setattr(cns_extensions, "has_installed_extensions", lambda: True)
    calls = {"n": 0}

    def _fake_collect(*_a: Any, **_kw: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        calls["n"] += 1
        if calls["n"] == 1:
            return [], [{"name": "enclaves", "status": "deny_trust_pin", "reason": "transient_hook_mismatch"}]
        return [{"name": "enclave_status", "tier": "read", "description": "ok", "handler": lambda _a: {"ok": True}}], []

    monkeypatch.setattr(cns_extensions, "collect_extension_mcp_tools", _fake_collect)
    reg1 = srv._effective_tool_registry()
    assert "enclave_status" not in reg1
    assert any("transient_hook_mismatch" in line for line in logs)
    assert srv._ext_cache_gen == -1  # Not permanently poisoned!

    reg2 = srv._effective_tool_registry()
    assert "enclave_status" in reg2
    assert calls["n"] == 2

    # Multi-extension transient rejection must ALSO avoid poisoning _ext_cache_gen even if another ext succeeded
    calls["n"] = 0
    srv._ext_cache_gen = -1

    def _fake_collect_partial(*_a: Any, **_kw: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        calls["n"] += 1
        if calls["n"] == 1:
            return (
                [{"name": "other_tool", "tier": "read", "description": "ok", "handler": lambda _a: {"ok": True}}],
                [{"name": "enclaves", "status": "deny_trust_pin", "reason": "partial_transient"}],
            )
        return (
            [
                {"name": "other_tool", "tier": "read", "description": "ok", "handler": lambda _a: {"ok": True}},
                {"name": "enclave_status", "tier": "read", "description": "ok", "handler": lambda _a: {"ok": True}},
            ],
            [],
        )

    monkeypatch.setattr(cns_extensions, "collect_extension_mcp_tools", _fake_collect_partial)
    reg_p1 = srv._effective_tool_registry()
    assert "other_tool" in reg_p1 and "enclave_status" not in reg_p1
    assert srv._ext_cache_gen == -1
    reg_p2 = srv._effective_tool_registry()
    assert "enclave_status" in reg_p2

    # _scrub_cns_uris scrubs cns+enc://, cns+repo://, and enclave:// as well as cns://
    scrubbed = cns_mcp._scrub_cns_uris(
        "err cns+enc://nb/mind/a.md and cns+repo://nb/git_plain/default/x and enclave://vault/k"
    )
    assert "cns+enc://" not in scrubbed
    assert "cns+repo://" not in scrubbed
    assert "enclave://" not in scrubbed


def test_gate2_regressions_moved_to_hebbian_sqlite_priv06_body_and_public_transfer(tmp_path: Path) -> None:
    # 1. Public -> Public non-downgrade transfer is allowed without --allow-downgrade
    assert (
        cns_v19_gates.evaluate_transfer_posture_downgrade_gate(
            dst_tier_lt_src=False,
            dst_is_public=True,
            posture_downgrade=False,
            allow_downgrade=False,
            shred_source=False,
            link_mode="tombstone",
            active_claims=False,
            human_apply=True,
        )
        == "allow_transfer"
    )
    # Private -> Public downgrade STILL requires override
    assert (
        cns_v19_gates.evaluate_transfer_posture_downgrade_gate(
            dst_tier_lt_src=False,
            dst_is_public=True,
            posture_downgrade=True,
            allow_downgrade=False,
            shred_source=False,
            link_mode="tombstone",
            active_claims=False,
            human_apply=True,
        )
        == "deny_downgrade_public_requires_override"
    )

    # 2. PRIV-06 body prose & inline code scan catches concrete enclave URIs (without false-flagging bare scheme)
    pub_repo = _make_minimal_repo(tmp_path, "pub_priv06", posture="public")
    hits = cns_privacy.check_priv06_references(
        pub_repo,
        body="See `cns+enc://novabase/mind/notes/secret.md` or cns://git_enclave/vault/abc",
    )
    assert any("enclave" in str(h).lower() for h in hits), hits
    clean_hits = cns_privacy.check_priv06_references(
        pub_repo,
        body="Documentation mentions the `cns+enc://` scheme in general.",
    )
    assert clean_hits == []

    # 3. _is_forbidden_crdt_identifier catches cns+enc://, enclave://, cns://git_enclave/
    assert cns_recall._is_forbidden_crdt_identifier("cns+enc://nb/mind/x")
    assert cns_recall._is_forbidden_crdt_identifier("ref:cns://git_enclave/vault/obj1")
    assert cns_recall._is_forbidden_crdt_identifier("enclave://people/contact1")

    # 4. prune_hebbian_edges works against live recall_index.sqlite with card:<EPIC>/<ID> and exposure tables
    hrepo = _make_minimal_repo(tmp_path, "hrepo", posture="private_team")
    db_path = cns_recall.recall_index_path(hrepo)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = cns_recall._open_recall_db(hrepo, create=True)
    assert conn is not None
    cns_recall._ensure_hebbian_tables(conn)
    conn.execute(
        "INSERT INTO edge_reinforcement_private(src_id, dst_id, rel, hits, weight_boost, last_traversed_epoch) VALUES (?, ?, ?, ?, ?, ?)",
        ("card:EPIC_001_A/S1-01", "card:EPIC_002_B/S1-01", "depends_on", 2.0, 0.2, 1.0),
    )
    conn.execute(
        "INSERT INTO edge_reinforcement_private(src_id, dst_id, rel, hits, weight_boost, last_traversed_epoch) VALUES (?, ?, ?, ?, ?, ?)",
        ("card:EPIC_002_B/S1-01", "card:EPIC_002_B/S1-02", "depends_on", 2.0, 0.2, 1.0),
    )
    conn.execute(
        "INSERT INTO recall_recent_exposures_private(target_doc_id, src_id, dst_id, rel, exposed_epoch) VALUES (?, ?, ?, ?, ?)",
        ("card:EPIC_001_A/S1-01", "card:EPIC_001_A/S1-01", "card:EPIC_002_B/S1-01", "depends_on", 1.0),
    )
    conn.commit()
    conn.close()

    res = cns_recall.prune_hebbian_edges(hrepo, epic_ids=["EPIC_001_A"], card_ids=["S1-01"])
    assert res["db_pruned_private"] == 1
    conn2 = cns_recall._open_recall_db(hrepo, create=False)
    assert conn2 is not None
    rem_edges = conn2.execute("SELECT src_id, dst_id FROM edge_reinforcement_private").fetchall()
    rem_exps = conn2.execute("SELECT target_doc_id FROM recall_recent_exposures_private").fetchall()
    conn2.close()
    assert len(rem_edges) == 1 and rem_edges[0]["src_id"] == "card:EPIC_002_B/S1-01"
    assert len(rem_exps) == 0

    # 5. resolve_cross_mount_dependency non-oracle before provider_for()
    viewer_pub = cns_storage.ViewerContext.public_only()
    r_missing = cns_cross_repo.resolve_cross_mount_dependency(
        "cns://git_enclave/nonexistent_enclave/obj1",
        local_repo_root=hrepo,
        viewer=viewer_pub,
    )
    assert r_missing["reason"] == "opaque_unavailable"
    assert "error" not in r_missing

    # 6. Cross-repo moved_to resolves without TypeError and validates cleanly
    ep_dir = hrepo / "specs" / "EPIC_001_A"
    (ep_dir / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (ep_dir / "_cns" / "EPIC.md").write_text("---\nid: EPIC_001_A\ntitle: A\nstatus: active\n---\n", encoding="utf-8")
    (ep_dir / "_cns" / "DECISIONS.md").write_text(
        "# Decisions\n\n## D-20261229-01 — Inherited\n"
        "- **Date/time (ET):** 2026-12-29 11:00 ET\n"
        "- **Decision:** Inherited rule\n"
        "- **Inherited from:** novabase:EPIC_001_NOT/D-20261229-01\n",
        encoding="utf-8",
    )
    (ep_dir / "_cns" / "STATE.md").write_text("# State\n", encoding="utf-8")
    card_path = ep_dir / "_cns" / "work" / "S1-01.md"
    card_path.write_text(
        "---\nid: S1-01\ntitle: Moved\nstage: S1\nstatus: moved\nmoved_to: otherrepo:EPIC_009_X/S1-01\n"
        'created: "2026-12-29"\nupdated: "2026-12-29"\n---\n# S1-01\n',
        encoding="utf-8",
    )
    ep_obj = epic.Epic(ep_dir)
    ep_obj.repo_root = hrepo
    mt = epic.resolve_moved_to(ep_obj, "otherrepo:EPIC_009_X/S1-01", "S1-01")
    assert mt.errors == []
    decs, dec_errs = epic.load_decisions(ep_obj)
    assert dec_errs == []
    assert epic.validate_decisions(ep_obj, decs, "HEAD") == []

    # Enclave URI in inherited_from is rejected
    bad_dec_md = (
        "# Decisions\n\n## D-20261229-02 — Bad\n"
        "- **Date/time (ET):** 2026-12-29 11:00 ET\n"
        "- **Decision:** Bad\n"
        "- **Inherited from:** cns+enc://nb/mind/D-20261229-01\n"
    )
    bad_decs, _ = epic.parse_decisions(bad_dec_md)
    bad_errs = epic.validate_decisions(ep_obj, bad_decs, "HEAD")
    assert any("PRIV-06" in e for e in bad_errs), bad_errs

    # 7. Round-2 regressions: epic.validate() with depends_on_repo, triggers relocated_opaque, and public viewer
    import cns_triggers

    dep_card = ep_dir / "_cns" / "work" / "S1-02.md"
    dep_card.write_text(
        "---\nid: S1-02\ntitle: Cross Dep\nstage: S1\nstatus: todo\n"
        "depends_on_repo: [otherrepo:EPIC_009_X/S1-01]\n"
        'created: "2026-12-29"\nupdated: "2026-12-29"\n---\n# S1-02\n',
        encoding="utf-8",
    )
    val_rep = epic.validate(ep_obj)
    assert not any("NameError" in e for e in val_rep.errors)

    op_ep = hrepo / "specs" / "EPIC_002_OPQ"
    (op_ep / "_cns").mkdir(parents=True, exist_ok=True)
    (op_ep / "_cns" / ".relocating_to.json").write_text(
        json.dumps({"state": "relocated_opaque", "read_only": True}),
        encoding="utf-8",
    )
    assert cns_triggers._is_relocated_tombstone_dir(op_ep) is True
