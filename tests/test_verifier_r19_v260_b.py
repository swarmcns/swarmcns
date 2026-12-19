"""Regression tests for Verifier Round-19 finding P1-R19-2 (mount-only epics in streams.py & knowledge.py)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
for _p in (str(FW), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_site  # noqa: E402
import cns_storage  # noqa: E402
import epic as epic_mod  # noqa: E402
import knowledge  # noqa: E402
import streams  # noqa: E402
from test_verifier_r9_v260_a import _init_git_repo, _invoke_site, _write_card, _write_epic  # noqa: E402


def _viewer(scopes: list[str]) -> cns_storage.ViewerContext:
    return cns_storage.ViewerContext(viewer_id="test", visible=frozenset(scopes))


def _write_sidecar(repo: Path, dotdir: str, mapping: dict[str, str]) -> Path:
    sc_dir = repo / dotdir
    sc_dir.mkdir(parents=True, exist_ok=True)
    sc_path = sc_dir / "storage_scopes_default.json"
    sc_path.write_text(json.dumps({"version": 1, "scopes": mapping}, indent=2), encoding="utf-8")
    os.chmod(sc_path, 0o600)
    return sc_path


def _write_claims(ep_dir: Path, claims: list[dict[str, Any]]) -> None:
    aud_dir = ep_dir / "_cns" / "audit"
    aud_dir.mkdir(parents=True, exist_ok=True)
    (aud_dir / "claims.yaml").write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "updated": "2026-12-19",
                "claims": claims,
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )


def _stale_claim(cid: str, title: str, *, owner: str) -> dict[str, Any]:
    return {
        "id": cid,
        "title": title,
        "summary": f"{title} summary",
        "reuse": "do not reuse",
        "remaining": "refresh hash",
        "aliases": [],
        "owners": [owner],
        "papers": [],
        "depends_on": [],
        "verdict": "open",
        "resolution": "unanswered",
        "refs": [{"path": "missing.md", "heading": "Missing", "sha256": "0" * 64}],
    }


def _write_decisions(ep_dir: Path, dec_id: str, title: str, *, extra_lines: str = "") -> None:
    dec_path = ep_dir / "_cns" / "DECISIONS.md"
    dec_path.parent.mkdir(parents=True, exist_ok=True)
    dec_path.write_text(
        f"# Decisions — {ep_dir.name}\n\n"
        f"## {dec_id} — {title}\n\n"
        f"- **Date/Time (ET):** 2026-12-19 10:00 AM ET\n"
        f"- **By:** reviewer\n"
        f"- **Decision:** {title} payload\n"
        f"{extra_lines}",
        encoding="utf-8",
    )


def _make_mount_only_repo(tmp_path: Path, *, with_absent_epic_md: bool = False) -> Path:
    """Create a repo with default epics_dir ``specs`` and mount-only ``EPIC_006_MNT`` (no frontmatter scope_id)."""
    repo = tmp_path / "r19_b_repo"
    repo.mkdir(parents=True, exist_ok=True)
    _init_git_repo(repo)
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    mounts: dict[str, Any] = {
        "vault": {
            "backend": "git_plain",
            "root": "specs/EPIC_006_MNT",
            "default_scope": "mount:vault",
        }
    }
    streams_cfg: list[dict[str, Any]] = [
        {"id": "specs-epics", "kind": "epics_dir", "path": "specs", "visibility": "public"},
    ]
    if with_absent_epic_md:
        mounts["vault_abs"] = {
            "backend": "git_plain",
            "root": "specs/EPIC_007_ABS",
            "default_scope": "mount:vault",
        }
        streams_cfg.append(
            {"id": "abs-list", "kind": "epics_list", "paths": ["specs/EPIC_007_ABS"], "visibility": "public"}
        )
    cfg: dict[str, Any] = {
        "schema_version": 1,
        "privacy": {
            "repo_posture": "private_team",
            "enforce_local_private_isolation": True,
        },
        "streams": streams_cfg,
        "storage": {
            "default_backend": "git_plain",
            "mounts": mounts,
        },
    }
    (repo / "cns" / "cns_repo_config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")

    pub_ep = repo / "specs" / "EPIC_001_PUB"
    _write_epic(pub_ep, "EPIC_001_PUB", extra_meta={"visibility": "public"})
    _write_card(
        pub_ep,
        "S1-PUB",
        "Public Stale Card",
        status="done",
        body="PUB_OK_TOKEN",
        extra_meta={"visibility": "public", "evidence": ["missing_pub.txt"]},
    )
    _write_claims(pub_ep, [_stale_claim("CLM-PUB", "Public Claim", owner="S1-PUB")])
    _write_decisions(pub_ep, "D-20261219-01", "Public Decision")

    # Mount-only epic: intentionally NO scope_id / visibility / private in EPIC.md, card, claim, decision, or spec!
    mnt_ep = repo / "specs" / "EPIC_006_MNT"
    _write_epic(mnt_ep, "EPIC_006_MNT")
    _write_card(
        mnt_ep,
        "S2-MNT-CARD",
        "Vault Stale Card",
        status="done",
        body="VAULT_CARD_SECRET_771",
        extra_meta={"evidence": ["missing_vault.txt"]},
    )
    _write_claims(
        mnt_ep,
        [_stale_claim("CLM-VAULT-ONLY", "Vault Only Secret Claim", owner="S1-MNT")],
    )
    _write_decisions(mnt_ep, "D-20261219-51", "Vault Only Decision")
    spec_path = mnt_ep / "006_000_MNT_SPEC.md"
    spec_path.write_text("# Vault Spec\n\nVAULT_SPEC_SECRET_771\n", encoding="utf-8")

    if with_absent_epic_md:
        abs_ep = repo / "specs" / "EPIC_007_ABS"
        (abs_ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
        _write_card(
            abs_ep,
            "S1-ABS",
            "Absent EpicMd Card",
            status="done",
            body="ABS_VAULT_SECRET_882",
            extra_meta={"evidence": ["missing_abs.txt"]},
        )
        _write_claims(abs_ep, [_stale_claim("CLM-ABS-ONLY", "Absent EpicMd Claim", owner="S1-ABS")])
        _write_decisions(abs_ep, "D-20261219-61", "Absent EpicMd Decision")

    return repo


def _snap_json(repo: Path, scopes_header: str) -> dict[str, Any]:
    v_all = cns_storage.ViewerContext.create(
        viewer_id="all-vaults",
        visible=frozenset({"public", "repo_private", "local_private", "mount:vault", "mount:vault_b"}),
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
    try:
        status, _hdrs, raw = _invoke_site(
            srv,
            "GET",
            "/api/snapshot.json",
            headers={"X-CNS-Scopes": scopes_header},
        )
    finally:
        srv.server_close()
    assert status == 200, f"expected 200, got {status}: {raw[:300]!r}"
    return json.loads(raw.decode("utf-8"))


def test_p1_r19_2_scan_repo_stale_evidence_mount_only_epic(tmp_path: Path) -> None:
    """scan_repo_stale_evidence hides mount-only EPIC_006_MNT claims/cards from public_only, exclude_private, and local_private-only viewers."""
    repo = _make_mount_only_repo(tmp_path, with_absent_epic_md=True)

    # 1. ViewerContext.public_only() MUST NOT see CLM-VAULT-ONLY, S2-MNT-CARD, or EPIC_007_ABS items.
    stale_pub = streams.scan_repo_stale_evidence(
        repo,
        viewer=cns_storage.ViewerContext.public_only(),
        epic_mod=epic_mod,
    )
    uids_pub = {e["uid"] for e in stale_pub}
    assert "EPIC_001_PUB/claim/CLM-PUB" in uids_pub
    assert "EPIC_001_PUB/S1-PUB" in uids_pub
    assert "EPIC_006_MNT/claim/CLM-VAULT-ONLY" not in uids_pub
    assert "EPIC_006_MNT/S2-MNT-CARD" not in uids_pub
    assert "EPIC_007_ABS/claim/CLM-ABS-ONLY" not in uids_pub
    assert "EPIC_007_ABS/S1-ABS" not in uids_pub
    assert "Vault Only Secret Claim" not in json.dumps(stale_pub)
    assert "S1-MNT" not in json.dumps(stale_pub)

    # 2. exclude_private=True MUST exclude mount-only claims/cards.
    stale_excl = streams.scan_repo_stale_evidence(repo, exclude_private=True, epic_mod=epic_mod)
    uids_excl = {e["uid"] for e in stale_excl}
    assert "EPIC_001_PUB/claim/CLM-PUB" in uids_excl
    assert "EPIC_006_MNT/claim/CLM-VAULT-ONLY" not in uids_excl
    assert "EPIC_006_MNT/S2-MNT-CARD" not in uids_excl
    assert "EPIC_007_ABS/claim/CLM-ABS-ONLY" not in uids_excl
    assert "EPIC_007_ABS/S1-ABS" not in uids_excl

    # 3. public,repo_private,local_private (without mount:vault) MUST NOT see mount:vault items.
    stale_lp = streams.scan_repo_stale_evidence(
        repo,
        exclude_private=False,
        viewer=_viewer(["public", "repo_private", "local_private"]),
        epic_mod=epic_mod,
    )
    uids_lp = {e["uid"] for e in stale_lp}
    assert "EPIC_001_PUB/claim/CLM-PUB" in uids_lp
    assert "EPIC_006_MNT/claim/CLM-VAULT-ONLY" not in uids_lp
    assert "EPIC_006_MNT/S2-MNT-CARD" not in uids_lp
    assert "EPIC_007_ABS/claim/CLM-ABS-ONLY" not in uids_lp

    # 4. Authorized public,mount:vault sees them stamped scope_id="mount:vault", private=True.
    stale_mnt = streams.scan_repo_stale_evidence(
        repo,
        exclude_private=False,
        viewer=_viewer(["public", "mount:vault"]),
        epic_mod=epic_mod,
    )
    by_uid = {e["uid"]: e for e in stale_mnt}
    assert by_uid["EPIC_001_PUB/claim/CLM-PUB"]["scope_id"] == "public"
    assert by_uid["EPIC_001_PUB/claim/CLM-PUB"]["private"] is False
    for uid in (
        "EPIC_006_MNT/claim/CLM-VAULT-ONLY",
        "EPIC_006_MNT/S2-MNT-CARD",
        "EPIC_007_ABS/claim/CLM-ABS-ONLY",
        "EPIC_007_ABS/S1-ABS",
    ):
        assert uid in by_uid, f"missing expected authorized entry {uid}"
        assert by_uid[uid]["scope_id"] == "mount:vault"
        assert by_uid[uid]["private"] is True


def test_p1_r19_2_snapshot_mount_only_epic_and_absent_epic_md(tmp_path: Path) -> None:
    """GET /api/snapshot.json labels mount-only EPIC_006_MNT (and absent EPIC.md EPIC_007_ABS) items/KG nodes as mount:vault, private=True."""
    repo = _make_mount_only_repo(tmp_path, with_absent_epic_md=True)

    # Unauthorized viewers: public and public,repo_private,local_private.
    for hdr in ("public", "public,repo_private,local_private"):
        snap = _snap_json(repo, hdr)
        assert any(e["id"] == "EPIC_001_PUB" for e in snap["epics"])
        for ep_id in ("EPIC_006_MNT", "EPIC_007_ABS"):
            assert not any(e["id"] == ep_id for e in snap["epics"])
            assert not any(it["uid"].startswith(f"{ep_id}/") for it in snap["items"])
            assert not any(d["uid"].startswith(f"{ep_id}/") for d in snap["decisions"])
            assert not any(se["uid"].startswith(f"{ep_id}/") for se in snap["audit"]["stale_evidence"])
            assert not any(
                n["id"] == f"epic/{ep_id}"
                or n["id"].startswith(f"claim/{ep_id}/")
                or n["id"].startswith(f"decision/{ep_id}/")
                or n["id"].startswith(f"spec/{ep_id}/")
                or n["id"].startswith(f"card/{ep_id}/")
                for n in snap["knowledge"]["nodes"]
            )

    # Authorized viewer: public,mount:vault sees them all labeled mount:vault, private=True.
    snap_mnt = _snap_json(repo, "public,mount:vault")
    ep_by_id = {e["id"]: e for e in snap_mnt["epics"]}
    assert ep_by_id["EPIC_001_PUB"]["scope_id"] == "public"
    assert ep_by_id["EPIC_001_PUB"]["private"] is False
    for ep_id in ("EPIC_006_MNT", "EPIC_007_ABS"):
        assert ep_by_id[ep_id]["scope_id"] == "mount:vault"
        assert ep_by_id[ep_id]["private"] is True

    kg_by_id = {n["id"]: n for n in snap_mnt["knowledge"]["nodes"]}
    for node_id in (
        "epic/EPIC_006_MNT",
        "claim/EPIC_006_MNT/CLM-VAULT-ONLY",
        "decision/EPIC_006_MNT/D-20261219-51",
        "spec/EPIC_006_MNT/006_000_MNT_SPEC",
        "card/EPIC_006_MNT/S2-MNT-CARD",
        "epic/EPIC_007_ABS",
        "claim/EPIC_007_ABS/CLM-ABS-ONLY",
        "decision/EPIC_007_ABS/D-20261219-61",
        "card/EPIC_007_ABS/S1-ABS",
    ):
        assert node_id in kg_by_id, f"missing KG node {node_id}"
        assert kg_by_id[node_id]["scope_id"] == "mount:vault", f"{node_id} wrong scope: {kg_by_id[node_id]}"
        assert kg_by_id[node_id]["private"] is True

    decs_by_uid = {d["uid"]: d for d in snap_mnt["decisions"]}
    assert decs_by_uid["EPIC_006_MNT/D-20261219-51"]["scope_id"] == "mount:vault"
    assert decs_by_uid["EPIC_006_MNT/D-20261219-51"]["private"] is True
    assert decs_by_uid["EPIC_007_ABS/D-20261219-61"]["scope_id"] == "mount:vault"
    assert decs_by_uid["EPIC_007_ABS/D-20261219-61"]["private"] is True

    items_by_uid = {it["uid"]: it for it in snap_mnt["items"]}
    assert items_by_uid["EPIC_006_MNT/S2-MNT-CARD"]["scope_id"] == "mount:vault"
    assert items_by_uid["EPIC_006_MNT/S2-MNT-CARD"]["private"] is True
    assert items_by_uid["EPIC_007_ABS/S1-ABS"]["scope_id"] == "mount:vault"
    assert items_by_uid["EPIC_007_ABS/S1-ABS"]["private"] is True

    stale_by_uid = {se["uid"]: se for se in snap_mnt["audit"]["stale_evidence"]}
    assert stale_by_uid["EPIC_006_MNT/claim/CLM-VAULT-ONLY"]["scope_id"] == "mount:vault"
    assert stale_by_uid["EPIC_006_MNT/claim/CLM-VAULT-ONLY"]["private"] is True

    # Dual-floor meet: mount:vault + sidecar mount:vault_b => local_private (hidden from public,mount:vault,mount:vault_b).
    _write_sidecar(repo, ".cns-local", {"specs/EPIC_006_MNT": "mount:vault_b"})
    snap_both = _snap_json(repo, "public,mount:vault,mount:vault_b")
    assert not any(e["id"] == "EPIC_006_MNT" for e in snap_both["epics"])
    assert not any(se["uid"].startswith("EPIC_006_MNT/") for se in snap_both["audit"]["stale_evidence"])
    stale_both = streams.scan_repo_stale_evidence(
        repo,
        viewer=_viewer(["public", "mount:vault", "mount:vault_b"]),
        epic_mod=epic_mod,
    )
    assert not any(se["uid"].startswith("EPIC_006_MNT/") for se in stale_both)


def test_p1_r19_2_knowledge_coverage_mount_only_and_epic_md_sidecar(tmp_path: Path) -> None:
    """knowledge.compute_provenance_coverage scopes mount-only EPIC_006_MNT and <ep_rel>/EPIC.md sidecar entries."""
    repo = _make_mount_only_repo(tmp_path, with_absent_epic_md=False)

    def _tail_uids(report: dict[str, Any]) -> set[str]:
        return {str(row.get("uid") or "") for row in (report.get("unlinked_tail") or [])}

    # Unlinked items from EPIC_006_MNT MUST be excluded for public_only, exclude_private, and local_private-only.
    cov_pub = knowledge.compute_provenance_coverage(
        repo,
        viewer=cns_storage.ViewerContext.public_only(),
        limit=50,
    )
    assert not any(u.startswith("EPIC_006_MNT/") for u in _tail_uids(cov_pub))
    assert "EPIC_006_MNT" not in json.dumps(cov_pub)

    cov_excl = knowledge.compute_provenance_coverage(repo, exclude_private=True, limit=50)
    assert not any(u.startswith("EPIC_006_MNT/") for u in _tail_uids(cov_excl))
    assert "EPIC_006_MNT" not in json.dumps(cov_excl)

    cov_lp = knowledge.compute_provenance_coverage(
        repo,
        viewer=_viewer(["public", "repo_private", "local_private"]),
        limit=50,
    )
    assert not any(u.startswith("EPIC_006_MNT/") for u in _tail_uids(cov_lp))
    assert "EPIC_006_MNT" not in json.dumps(cov_lp)

    # Authorized public,mount:vault sees EPIC_006_MNT claims/decisions in coverage.
    cov_mnt = knowledge.compute_provenance_coverage(
        repo,
        viewer=_viewer(["public", "mount:vault"]),
        limit=50,
    )
    assert any(u.startswith("EPIC_006_MNT/") for u in _tail_uids(cov_mnt))

    # Snapshot knowledge.coverage mirrors viewer filtering cleanly.
    snap_pub = _snap_json(repo, "public")
    assert "EPIC_006_MNT" not in json.dumps(snap_pub["knowledge"]["coverage"])
    snap_mnt = _snap_json(repo, "public,mount:vault")
    assert "EPIC_006_MNT" in json.dumps(snap_mnt["knowledge"]["coverage"])

    # Sidecar <ep_rel>/EPIC.md narrows EPIC_001_PUB to mount:vault in compute_provenance_coverage.
    _write_sidecar(repo, ".cns-local", {"specs/EPIC_001_PUB/EPIC.md": "mount:vault"})
    cov_sc_pub = knowledge.compute_provenance_coverage(
        repo,
        viewer=cns_storage.ViewerContext.public_only(),
        limit=50,
    )
    assert "EPIC_001_PUB" not in json.dumps(cov_sc_pub)
    cov_sc_lp = knowledge.compute_provenance_coverage(
        repo,
        viewer=_viewer(["public", "repo_private", "local_private"]),
        limit=50,
    )
    assert "EPIC_001_PUB" not in json.dumps(cov_sc_lp)
    cov_sc_mnt = knowledge.compute_provenance_coverage(
        repo,
        viewer=_viewer(["public", "mount:vault"]),
        limit=50,
    )
    assert "EPIC_001_PUB" in json.dumps(cov_sc_mnt)


def test_p1_r19_2_invalid_mount_config_fails_closed(tmp_path: Path) -> None:
    """Invalid storage.mounts config fails closed across scan_repo_stale_evidence, snapshot, and coverage."""
    repo = _make_mount_only_repo(tmp_path, with_absent_epic_md=False)
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    cfg["storage"]["mounts"]["vault"]["default_scope"] = "not a valid scope!!"
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")

    assert streams.scan_repo_stale_evidence(
        repo,
        viewer=_viewer(["public", "mount:vault"]),
        epic_mod=epic_mod,
    ) == []
    snap = _snap_json(repo, "public,mount:vault")
    assert snap["epics"] == []
    assert snap["items"] == []
    cov = knowledge.compute_provenance_coverage(
        repo,
        viewer=_viewer(["public", "mount:vault"]),
        limit=50,
    )
    assert cov.get("unlinked_tail") == []
