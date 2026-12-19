"""Regression tests for Verifier Round-17 findings P1-R17-1 part 3 (cns_reflex card sidecars) and P1-R17-2 (streams.py claims/decisions privacy)."""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
MOD_AP = ROOT / "modules" / "autopilot"
for _p in (str(FW), str(MOD_AP), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_board  # noqa: E402
import cns_config  # noqa: E402
import cns_privacy  # noqa: E402
import cns_reflex  # noqa: E402
import cns_site  # noqa: E402
import cns_storage  # noqa: E402
import epic as epic_mod  # noqa: E402
import streams  # noqa: E402
from test_verifier_r12_v260_b import _make_r12_b_repo  # noqa: E402
from test_verifier_r9_v260_a import _invoke_site, _write_card, _write_epic  # noqa: E402


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.chmod(path, 0o600)


def _merge_sidecar(repo: Path, dir_name: str, entries: dict[str, str]) -> Path:
    sc_path = repo / dir_name / "storage_scopes_default.json"
    existing: dict[str, str] = {}
    if sc_path.is_file():
        raw = json.loads(sc_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            scopes = raw.get("scopes") if isinstance(raw.get("scopes"), dict) else raw
            existing = {str(k): str(v) for k, v in scopes.items()}
    existing.update(entries)
    _write_json(sc_path, {"version": 1, "scopes": existing})
    return sc_path


def _write_reflex_config(repo: Path, rules: list[dict[str, Any]]) -> None:
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    cfg["reflex"] = {"enabled": True, "rules": rules}
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")


def _write_claims(ep_dir: Path, claims: list[dict[str, Any]]) -> None:
    aud_dir = ep_dir / "_cns" / "audit"
    aud_dir.mkdir(parents=True, exist_ok=True)
    (aud_dir / "claims.yaml").write_text(
        yaml.safe_dump(
            {"schema_version": 1, "updated": "2026-12-19", "claims": claims},
            sort_keys=False,
        ),
        encoding="utf-8",
    )


def _write_decisions(ep_dir: Path, content: str) -> None:
    dec_path = ep_dir / "_cns" / "DECISIONS.md"
    dec_path.parent.mkdir(parents=True, exist_ok=True)
    dec_path.write_text(content, encoding="utf-8")


def _viewer(scopes: list[str]) -> cns_storage.ViewerContext:
    return cns_storage.ViewerContext(viewer_id="test", visible=frozenset(scopes))


def _stale_claim(cid: str, title: str, summary: str, *, owner: str, depends_on: list[str] | None = None, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    """Create a schema-valid claim with a missing/invalid ref so binding_status == NEEDS_REVIEW."""
    row: dict[str, Any] = {
        "id": cid,
        "title": title,
        "summary": summary,
        "reuse": "do not reuse",
        "remaining": "refresh hash",
        "aliases": [],
        "owners": [owner],
        "papers": [],
        "depends_on": list(depends_on or []),
        "verdict": "open",
        "resolution": "unanswered",
        "refs": [{"path": "missing.md", "heading": "Missing", "sha256": "0" * 64}],
    }
    if extra:
        row.update(extra)
    return row


def test_p1_r17_1_part3_reflex_card_sidecar_dual_isolated_and_exclude_private(tmp_path: Path) -> None:
    """P1-R17-1 part 3: card-level sidecars narrow monotonically in _collect_repo_events and _collect_repo_cards_index."""
    repo = _make_r12_b_repo(tmp_path, with_second_pub=True)
    pub_ep = repo / "specs" / "EPIC_001_PUB"
    pub2_ep = repo / "specs" / "EPIC_004_PB2"

    # Public epic card narrowed to mount:vault via sidecar ONLY (no frontmatter scope_id/private).
    _write_card(
        pub_ep,
        "S2-SC",
        "SidecarVaultOnPublicEpic",
        status="todo",
        body="PUB_CARD_SIDECAR_VAULT",
        extra_meta={"visibility": "public"},
    )
    # Public epic card with no sidecar to verify sibling public cards stay visible.
    _write_card(
        pub_ep,
        "S9-OPEN",
        "OpenSiblingCard",
        status="todo",
        body="PUB_OPEN_SIBLING",
        extra_meta={"visibility": "public"},
    )
    # Epic with sidecar mount:vault + card with sidecar mount:vault_b -> monotonic meet = local_private.
    _write_card(
        pub2_ep,
        "S1-PUB2",
        "DualIsolatedMeetLP",
        status="todo",
        body="DUAL_ISO_CARD_SECRET",
        extra_meta={"visibility": "public"},
    )
    _write_reflex_config(
        repo,
        [
            {
                "id": "r-ready",
                "event": "card_ready_unclaimed",
                "classification": "wake",
                "action": "wake_agent",
                "enabled": True,
            },
            {
                "id": "r-board",
                "event": "board_addressed_message",
                "classification": "wake",
                "action": "wake_agent",
                "enabled": True,
            },
        ],
    )
    _merge_sidecar(
        repo,
        ".cns-local",
        {
            "specs/EPIC_001_PUB/_cns/work/S2-SC.md": "mount:vault",
            "specs/EPIC_004_PB2/_cns/EPIC.md": "mount:vault",
            "specs/EPIC_004_PB2/_cns/work/S1-PUB2.md": "mount:vault_b",
        },
    )

    cns_board.post_message(
        repo,
        from_agent="peer",
        message="@worker handle EPIC_004_PB2/S1-PUB2",
        epic="EPIC_004_PB2",
        card="S1-PUB2",
        kind="directive",
        to="@worker",
    )

    both_mounts = _viewer(["public", "mount:vault", "mount:vault_b"])
    mnt_viewer = _viewer(["public", "mount:vault"])
    pub_viewer = _viewer(["public"])
    lp_viewer = _viewer(["public", "local_private"])
    policy = cns_privacy.load_privacy_policy(repo)
    configured_streams = list((cns_config.load_repo_config(repo_root=repo) or {}).get("streams") or [])

    def _collect_cards(*, exclude_private: bool, viewer: cns_storage.ViewerContext):
        return cns_reflex._collect_repo_cards_index(
            repo,
            epic_dir=None,
            exclude_private=exclude_private,
            policy=policy,
            configured_streams=configured_streams,
            viewer=viewer,
        )

    def _collect_events(*, exclude_private: bool, viewer: cns_storage.ViewerContext):
        return cns_reflex._collect_repo_events(
            repo,
            epic_dir=None,
            exclude_private=exclude_private,
            budget_band="normal",
            stale_claim_seconds=1800,
            now_ts=time.time(),
            policy=policy,
            configured_streams=configured_streams,
            viewer=viewer,
        )

    # (a) Dual isolated meet (mount:vault + mount:vault_b -> local_private) hidden from both_mounts.
    ev_both = cns_reflex.evaluate_reflexes(repo, dry_run=True, exclude_private=False, viewer=both_mounts)
    tick_both = cns_reflex.reflex_tick(repo, dry_run=True, exclude_private=False, viewer=both_mounts)
    for res in (ev_both, tick_both):
        blob = json.dumps(res)
        assert "EPIC_004_PB2" not in blob
        assert "S1-PUB2" not in blob
        assert "S9-OPEN" in blob

    _, cards_by_id_both, _ = _collect_cards(exclude_private=False, viewer=both_mounts)
    assert "EPIC_004_PB2/S1-PUB2" not in cards_by_id_both
    assert "S1-PUB2" not in cards_by_id_both
    assert "EPIC_001_PUB/S9-OPEN" in cards_by_id_both

    # (a2) local_private viewer without mount:vault must NOT see EPIC_004_PB2/S1-PUB2 or EPIC_001_PUB/S2-SC.
    ev_lp_only = cns_reflex.evaluate_reflexes(repo, dry_run=True, exclude_private=False, viewer=lp_viewer)
    assert "S1-PUB2" not in json.dumps(ev_lp_only)
    assert "S2-SC" not in json.dumps(ev_lp_only)

    # (b) EPIC_001_PUB/S2-SC (card sidecar mount:vault) is filtered when exclude_private=True even for mount:vault viewer.
    ev_mnt_excl = cns_reflex.evaluate_reflexes(repo, dry_run=True, exclude_private=True, viewer=mnt_viewer)
    assert "S2-SC" not in json.dumps(ev_mnt_excl)
    assert "S9-OPEN" in json.dumps(ev_mnt_excl)

    tick_mnt_excl = cns_reflex.reflex_tick(repo, dry_run=True, exclude_private=True, viewer=mnt_viewer)
    assert "S2-SC" not in json.dumps(tick_mnt_excl)
    assert "S9-OPEN" in json.dumps(tick_mnt_excl)

    _, cards_by_id_excl, priv_ids_excl = _collect_cards(exclude_private=True, viewer=mnt_viewer)
    assert "EPIC_001_PUB/S2-SC" not in cards_by_id_excl
    assert "EPIC_001_PUB/S2-SC" in priv_ids_excl
    assert "EPIC_001_PUB/S9-OPEN" in cards_by_id_excl

    # Public viewer never sees S2-SC either.
    ev_pub = cns_reflex.evaluate_reflexes(repo, dry_run=True, exclude_private=False, viewer=pub_viewer)
    assert "S2-SC" not in json.dumps(ev_pub)
    assert "S9-OPEN" in json.dumps(ev_pub)

    # Authorized mount:vault viewer with exclude_private=False sees S2-SC with private=True and scope_id="mount:vault"
    # in BOTH emitted events AND persisted dedup_history rows.
    scanned_mnt, _ = _collect_events(exclude_private=False, viewer=mnt_viewer)
    s2_events = [e for e in scanned_mnt if e.get("epic_id") == "EPIC_001_PUB" and e.get("card_id") == "S2-SC"]
    assert s2_events, "Expected authorized mount:vault viewer to see S2-SC event"
    for ev in s2_events:
        assert ev["private"] is True
        assert ev["scope_id"] == "mount:vault"

    s9_events = [e for e in scanned_mnt if e.get("epic_id") == "EPIC_001_PUB" and e.get("card_id") == "S9-OPEN"]
    assert s9_events
    assert s9_events[0]["private"] is False
    assert "scope_id" not in s9_events[0]

    _, cards_by_id_mnt, priv_ids_mnt = _collect_cards(exclude_private=False, viewer=mnt_viewer)
    assert cards_by_id_mnt["EPIC_001_PUB/S2-SC"]["private"] is True
    assert cards_by_id_mnt["EPIC_001_PUB/S2-SC"]["scope_id"] == "mount:vault"
    assert "EPIC_001_PUB/S2-SC" in priv_ids_mnt

    cns_reflex.evaluate_reflexes(repo, dry_run=False, exclude_private=False, viewer=mnt_viewer)
    st = json.loads((repo / ".cns-local" / "reflex_state.json").read_text(encoding="utf-8"))
    s2_hist = [r for r in (st.get("dedup_history") or []) if r.get("epic_id") == "EPIC_001_PUB" and r.get("card_id") == "S2-SC"]
    assert s2_hist, "Expected persisted dedup_history row for EPIC_001_PUB/S2-SC"
    assert all(r.get("private") is True and r.get("scope_id") == "mount:vault" for r in s2_hist)

    # (c) Symlinked card file fails closed in _collect_repo_events and _collect_repo_cards_index.
    ext_card = tmp_path / "outside_card.md"
    ext_card.write_text("---\nid: S8-SYM\ntitle: SymlinkEscapeCard\nstatus: todo\n---\n\nBODY\n", encoding="utf-8")
    sym_card = pub_ep / "_cns" / "work" / "S8-SYM.md"
    sym_card.symlink_to(ext_card)
    scanned_sym, _ = _collect_events(exclude_private=False, viewer=mnt_viewer)
    assert "S8-SYM" not in json.dumps(scanned_sym)
    _, cards_by_id_sym, _ = _collect_cards(exclude_private=False, viewer=mnt_viewer)
    assert "EPIC_001_PUB/S8-SYM" not in cards_by_id_sym

    # (d) Corrupt sidecar fails closed in _collect_repo_cards_index and evaluate_reflexes.
    (repo / ".cns-local" / "storage_scopes_default.json").write_text("{corrupt", encoding="utf-8")
    cards_corrupt, cards_by_id_corrupt, _ = _collect_cards(exclude_private=False, viewer=mnt_viewer)
    assert cards_corrupt == []
    assert cards_by_id_corrupt == {}


def test_p1_r17_2_snapshot_claims_and_decisions_privacy_and_stale_evidence(tmp_path: Path) -> None:
    """P1-R17-2: claims.yaml and DECISIONS.md enforce per-item scope/privacy in snapshot.json and scan_repo_stale_evidence."""
    repo = _make_r12_b_repo(tmp_path, with_second_pub=True)
    pub_ep = repo / "specs" / "EPIC_001_PUB"
    pub2_ep = repo / "specs" / "EPIC_004_PB2"
    team_ep = repo / "specs" / "team" / "EPIC_002_STR"

    _write_epic(pub_ep, "EPIC_001_PUB", extra_meta={"visibility": "public"})
    _write_card(pub_ep, "S1-PUB", "PublicCard", status="done", body="PUB_BODY")
    _write_decisions(
        pub_ep,
        (
            "## D-20261219-01 — Public decision\n"
            "- **Status:** active\n"
            "- **Decision:** PUB_DEC_OK\n\n"
            "## D-20261219-02 — Private decision on public epic\n"
            "- **Status:** active\n"
            "- **Visibility:** private\n"
            "- **Decision:** PUB_DEC_SECRET_LP\n"
        ),
    )
    _write_claims(
        pub_ep,
        [
            _stale_claim("CLM-PUB", "PublicClaim", "PUB_CLM_OK", owner="S1-PUB"),
            _stale_claim(
                "CLM-PUB-LP",
                "PublicEpicPrivateClaimTitle",
                "PUB_CLM_SECRET_LP",
                owner="S1-PUB",
                depends_on=["CLM-PUB"],
                extra={"visibility": "private"},
            ),
            _stale_claim(
                "CLM-PUB-RP",
                "PublicEpicRepoPrivClaimTitle",
                "PUB_CLM_RP",
                owner="S1-PUB",
                extra={"visibility": "repo_private"},
            ),
        ],
    )

    _write_epic(pub2_ep, "EPIC_004_PB2", extra_meta={"visibility": "public"})
    _write_card(pub2_ep, "S1-PUB2", "VaultCard", status="done", body="VAULT_BODY")
    _write_decisions(
        pub2_ep,
        (
            "## D-20261219-11 — Vault inherited decision\n"
            "- **Status:** active\n"
            "- **Decision:** MNT_DEC_OK\n\n"
            "## D-20261219-12 — Vault explicit private decision\n"
            "- **Status:** active\n"
            "- **Visibility:** private\n"
            "- **Decision:** MNT_DEC_SECRET_LP\n"
        ),
    )
    _write_claims(
        pub2_ep,
        [
            _stale_claim("CLM-MNT", "VaultClaim", "MNT_CLM_OK", owner="S1-PUB2"),
            _stale_claim(
                "CLM-MNT-LP",
                "VaultEpicPrivateClaimTitle",
                "MNT_CLM_SECRET_LP",
                owner="S1-PUB2",
                extra={"visibility": "private"},
            ),
        ],
    )
    _merge_sidecar(repo, ".cns-local", {"specs/EPIC_004_PB2/_cns/EPIC.md": "mount:vault"})

    _write_epic(team_ep, "EPIC_002_STR", extra_meta={"visibility": "repo_private"})
    _write_card(
        team_ep,
        "S1-STR",
        "TeamRepoPrivCard",
        status="done",
        body="TEAM_BODY",
        extra_meta={"visibility": "repo_private"},
    )
    _write_decisions(
        team_ep,
        (
            "## D-20261219-21 — Team inherited decision\n"
            "- **Status:** active\n"
            "- **Decision:** RP_DEC_OK\n\n"
            "## D-20261219-22 — Team explicit private decision\n"
            "- **Status:** active\n"
            "- **Visibility:** private\n"
            "- **Decision:** RP_DEC_SECRET_LP\n"
        ),
    )
    _write_claims(
        team_ep,
        [
            _stale_claim("CLM-STR", "TeamClaim", "RP_CLM_OK", owner="S1-STR"),
            _stale_claim(
                "CLM-STR-LP",
                "TeamEpicPrivateClaimTitle",
                "RP_CLM_SECRET_LP",
                owner="S1-STR",
                extra={"visibility": "private"},
            ),
        ],
    )

    v_all = cns_storage.ViewerContext.create(
        viewer_id="all-vault",
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault"}),
    )
    srv = cns_site.create_live_server(
        repo,
        host="127.0.0.1",
        port=0,
        exclude_private=False,
        writable=False,
        epic_mod=epic_mod,
        viewer=v_all,
    )

    def _snap(scopes_hdr: str) -> dict[str, Any]:
        st, _, body = _invoke_site(srv, "GET", "/api/snapshot.json", headers={"X-CNS-Scopes": scopes_hdr})
        assert st == 200
        return json.loads(body.decode("utf-8"))

    def _claim_ids(snap: dict[str, Any]) -> tuple[set[str], set[str], set[str]]:
        kg = snap.get("knowledge") or {}
        nodes = {str(n.get("id")) for n in (kg.get("nodes") or []) if isinstance(n, dict) and n.get("kind") == "claim"}
        edges_blob = json.dumps(kg.get("edges") or [])
        stale = {
            str(e.get("uid"))
            for e in ((snap.get("audit") or {}).get("stale_evidence") or [])
            if isinstance(e, dict) and e.get("kind") == "claim"
        }
        return nodes, stale, {edges_blob}

    def _dec_ids(snap: dict[str, Any]) -> tuple[set[str], set[str]]:
        decs = {str(d.get("uid")) for d in (snap.get("decisions") or []) if isinstance(d, dict)}
        kg = snap.get("knowledge") or {}
        nodes = {str(n.get("id")) for n in (kg.get("nodes") or []) if isinstance(n, dict) and n.get("kind") == "decision"}
        return decs, nodes

    # 1. X-CNS-Scopes: public
    snap_pub = _snap("public")
    cn_pub, st_pub, edge_pub_set = _claim_ids(snap_pub)
    edge_pub = next(iter(edge_pub_set))
    assert "claim/EPIC_001_PUB/CLM-PUB" in cn_pub
    assert "EPIC_001_PUB/claim/CLM-PUB" in st_pub
    for bad in ("CLM-PUB-LP", "CLM-PUB-RP", "CLM-MNT", "CLM-MNT-LP", "CLM-STR", "CLM-STR-LP"):
        assert bad not in json.dumps(sorted(cn_pub))
        assert bad not in json.dumps(sorted(st_pub))
        assert bad not in edge_pub
    assert "PUB_CLM_SECRET_LP" not in json.dumps(snap_pub)
    assert "PUB_CLM_RP" not in json.dumps(snap_pub)
    decs_pub, dnodes_pub = _dec_ids(snap_pub)
    assert "EPIC_001_PUB/D-20261219-01" in decs_pub
    assert "decision/EPIC_001_PUB/D-20261219-01" in dnodes_pub
    for bad_dec in ("D-20261219-02", "D-20261219-11", "D-20261219-12", "D-20261219-21", "D-20261219-22"):
        assert bad_dec not in json.dumps(sorted(decs_pub))
        assert bad_dec not in json.dumps(sorted(dnodes_pub))
    assert "PUB_DEC_SECRET_LP" not in json.dumps(snap_pub)

    # 2. X-CNS-Scopes: public,mount:vault
    snap_mnt = _snap("public,mount:vault")
    cn_mnt, st_mnt, edge_mnt_set = _claim_ids(snap_mnt)
    edge_mnt = next(iter(edge_mnt_set))
    assert "claim/EPIC_001_PUB/CLM-PUB" in cn_mnt
    assert "claim/EPIC_004_PB2/CLM-MNT" in cn_mnt
    assert "EPIC_004_PB2/claim/CLM-MNT" in st_mnt
    for bad in ("CLM-PUB-LP", "CLM-PUB-RP", "CLM-MNT-LP", "CLM-STR", "CLM-STR-LP"):
        assert bad not in json.dumps(sorted(cn_mnt))
        assert bad not in json.dumps(sorted(st_mnt))
        assert bad not in edge_mnt
    assert "MNT_CLM_SECRET_LP" not in json.dumps(snap_mnt)
    assert "PUB_CLM_SECRET_LP" not in json.dumps(snap_mnt)
    decs_mnt, dnodes_mnt = _dec_ids(snap_mnt)
    assert "EPIC_004_PB2/D-20261219-11" in decs_mnt
    assert "decision/EPIC_004_PB2/D-20261219-11" in dnodes_mnt
    for bad_dec in ("D-20261219-02", "D-20261219-12", "D-20261219-21", "D-20261219-22"):
        assert bad_dec not in json.dumps(sorted(decs_mnt))
        assert bad_dec not in json.dumps(sorted(dnodes_mnt))
    assert "MNT_DEC_SECRET_LP" not in json.dumps(snap_mnt)

    # 3. X-CNS-Scopes: public,repo_private
    snap_rp = _snap("public,repo_private")
    cn_rp, st_rp, edge_rp_set = _claim_ids(snap_rp)
    edge_rp = next(iter(edge_rp_set))
    assert "claim/EPIC_001_PUB/CLM-PUB" in cn_rp
    assert "claim/EPIC_001_PUB/CLM-PUB-RP" in cn_rp
    assert "claim/EPIC_002_STR/CLM-STR" in cn_rp
    assert "EPIC_002_STR/claim/CLM-STR" in st_rp
    for bad in ("CLM-PUB-LP", "CLM-MNT", "CLM-MNT-LP", "CLM-STR-LP"):
        assert bad not in json.dumps(sorted(cn_rp))
        assert bad not in json.dumps(sorted(st_rp))
        assert bad not in edge_rp
    assert "RP_CLM_SECRET_LP" not in json.dumps(snap_rp)
    assert "PUB_CLM_SECRET_LP" not in json.dumps(snap_rp)
    decs_rp, dnodes_rp = _dec_ids(snap_rp)
    assert "EPIC_002_STR/D-20261219-21" in decs_rp
    assert "decision/EPIC_002_STR/D-20261219-21" in dnodes_rp
    for bad_dec in ("D-20261219-02", "D-20261219-11", "D-20261219-12", "D-20261219-22"):
        assert bad_dec not in json.dumps(sorted(decs_rp))
        assert bad_dec not in json.dumps(sorted(dnodes_rp))
    assert "RP_DEC_SECRET_LP" not in json.dumps(snap_rp)

    # 4. X-CNS-Scopes: public,repo_private,local_private
    snap_lp = _snap("public,repo_private,local_private")
    cn_lp, st_lp, _ = _claim_ids(snap_lp)
    assert "claim/EPIC_001_PUB/CLM-PUB" in cn_lp
    assert "claim/EPIC_001_PUB/CLM-PUB-LP" in cn_lp
    assert "claim/EPIC_001_PUB/CLM-PUB-RP" in cn_lp
    assert "claim/EPIC_002_STR/CLM-STR" in cn_lp
    assert "claim/EPIC_002_STR/CLM-STR-LP" in cn_lp
    assert "EPIC_001_PUB/claim/CLM-PUB-LP" in st_lp
    assert "EPIC_002_STR/claim/CLM-STR-LP" in st_lp
    assert "claim/EPIC_004_PB2/CLM-MNT" not in cn_lp
    assert "claim/EPIC_004_PB2/CLM-MNT-LP" not in cn_lp
    decs_lp, dnodes_lp = _dec_ids(snap_lp)
    assert "EPIC_001_PUB/D-20261219-02" in decs_lp
    assert "decision/EPIC_001_PUB/D-20261219-02" in dnodes_lp
    assert "EPIC_002_STR/D-20261219-22" in decs_lp
    assert "decision/EPIC_002_STR/D-20261219-22" in dnodes_lp
    assert "EPIC_004_PB2/D-20261219-11" not in decs_lp

    # 5. scan_repo_stale_evidence enforces claim privacy for exclude_private=True and scoped viewers.
    stale_excl = streams.scan_repo_stale_evidence(repo, exclude_private=True, epic_mod=epic_mod)
    uids_excl = {e["uid"] for e in stale_excl if e.get("kind") == "claim"}
    assert uids_excl == {"EPIC_001_PUB/claim/CLM-PUB"}

    stale_mnt = streams.scan_repo_stale_evidence(
        repo,
        exclude_private=False,
        viewer=_viewer(["public", "mount:vault"]),
        epic_mod=epic_mod,
    )
    uids_mnt = {e["uid"] for e in stale_mnt if e.get("kind") == "claim"}
    assert uids_mnt == {"EPIC_001_PUB/claim/CLM-PUB", "EPIC_004_PB2/claim/CLM-MNT"}

    stale_rp = streams.scan_repo_stale_evidence(
        repo,
        exclude_private=False,
        viewer=_viewer(["public", "repo_private"]),
        epic_mod=epic_mod,
    )
    uids_rp = {e["uid"] for e in stale_rp if e.get("kind") == "claim"}
    assert uids_rp == {
        "EPIC_001_PUB/claim/CLM-PUB",
        "EPIC_001_PUB/claim/CLM-PUB-RP",
        "EPIC_002_STR/claim/CLM-STR",
    }

    stale_lp = streams.scan_repo_stale_evidence(
        repo,
        exclude_private=False,
        viewer=_viewer(["public", "repo_private", "local_private"]),
        epic_mod=epic_mod,
    )
    uids_lp = {e["uid"] for e in stale_lp if e.get("kind") == "claim"}
    assert uids_lp == {
        "EPIC_001_PUB/claim/CLM-PUB",
        "EPIC_001_PUB/claim/CLM-PUB-LP",
        "EPIC_001_PUB/claim/CLM-PUB-RP",
        "EPIC_002_STR/claim/CLM-STR",
        "EPIC_002_STR/claim/CLM-STR-LP",
    }
