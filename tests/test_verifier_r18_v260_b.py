"""Regression tests for Verifier Round-18 finding P1-R18-2 (cns_storage_git EPIC.md sidecar/symlink + streams.py _ingest_epic & scan_repo_stale_evidence)."""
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
import cns_storage_git  # noqa: E402
import epic as epic_mod  # noqa: E402
import streams  # noqa: E402
from test_verifier_r12_v260_b import _make_r12_b_repo  # noqa: E402
from test_verifier_r9_v260_a import _invoke_site, _write_card, _write_epic  # noqa: E402


def _write_sidecar(repo: Path, dotdir: str, mapping: dict[str, str]) -> Path:
    sc_dir = repo / dotdir
    sc_dir.mkdir(parents=True, exist_ok=True)
    sc_path = sc_dir / "storage_scopes_default.json"
    sc_path.write_text(json.dumps({"version": 1, "scopes": mapping}, indent=2), encoding="utf-8")
    os.chmod(sc_path, 0o600)
    return sc_path


def _viewer(scopes: list[str]) -> cns_storage.ViewerContext:
    return cns_storage.ViewerContext(viewer_id="test", visible=frozenset(scopes))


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


def _write_decisions(ep_dir: Path, dec_id: str, title: str) -> None:
    dec_path = ep_dir / "_cns" / "DECISIONS.md"
    dec_path.parent.mkdir(parents=True, exist_ok=True)
    dec_path.write_text(
        f"# Decisions — {ep_dir.name}\n\n"
        f"## {dec_id} — {title}\n\n"
        f"- **Date/Time (ET):** 2026-12-19 10:00 AM ET\n"
        f"- **By:** reviewer\n"
        f"- **Decision:** {title} payload\n",
        encoding="utf-8",
    )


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


def test_p1_r18_2_symlinked_epic_md_fails_closed(tmp_path: Path) -> None:
    """_read_epic_fm_scope_cached MUST return (True, local_private) when EPIC.md is a symlink."""
    repo = _make_r12_b_repo(tmp_path, with_second_pub=True)
    pb2_ep = repo / "specs" / "EPIC_004_PB2"
    outside = tmp_path / "outside_epic.md"
    outside.write_text("---\nid: EPIC_004_PB2\nvisibility: public\n---\n# Outside\n", encoding="utf-8")
    epic_md = pb2_ep / "_cns" / "EPIC.md"
    epic_md.unlink()
    epic_md.symlink_to(outside)

    store = cns_storage_git.GitPlainStore(repo)
    found, sc = store._read_epic_fm_scope_cached("specs/EPIC_004_PB2/_cns/EPIC.md")
    assert (found, sc) == (True, cns_storage.SCOPE_LOCAL_PRIVATE)
    assert store._infer_parent_epic_scope("specs/EPIC_004_PB2/_cns/work/S1-PUB2.md") == cns_storage.SCOPE_LOCAL_PRIVATE


def test_p1_r18_2_gitplainstore_epic_md_sidecar_floors_and_write_cas_preservation(tmp_path: Path) -> None:
    """GitPlainStore enforces <ep_rel>, <ep_rel>/EPIC.md, sibling _eos/EPIC.md, and dual-dotdir meets on EPIC.md itself, and write_cas preserves its own override."""
    repo = _make_r12_b_repo(tmp_path, with_second_pub=True)
    epic_rel = "specs/EPIC_004_PB2/_cns/EPIC.md"
    epic_ref = cns_storage.ObjRef(backend="git_plain", mount="default", logical_key=epic_rel)
    pb2_eos_md = repo / "specs" / "EPIC_004_PB2" / "_eos" / "EPIC.md"
    pb2_eos_md.parent.mkdir(parents=True, exist_ok=True)
    pb2_eos_md.write_text("---\nid: EPIC_004_PB2\nvisibility: public\n---\n# PB2 EOS\n", encoding="utf-8")
    eos_ref = cns_storage.ObjRef(backend="git_plain", mount="default", logical_key="specs/EPIC_004_PB2/_eos/EPIC.md")

    # 1. Bare <ep_rel> sidecar locks both _cns/EPIC.md and _eos/EPIC.md.
    _write_sidecar(repo, ".cns-local", {"specs/EPIC_004_PB2": "mount:vault"})
    store = cns_storage_git.GitPlainStore(repo)
    assert isinstance(store.read(epic_ref, viewer=_viewer(["public"])), cns_storage.Locked)
    assert isinstance(store.read(eos_ref, viewer=_viewer(["public"])), cns_storage.Locked)
    r_ok = store.read(epic_ref, viewer=_viewer(["public", "mount:vault"]))
    assert isinstance(r_ok, cns_storage.Readable)
    assert r_ok.scope_id == "mount:vault"

    # 2. <ep_rel>/EPIC.md sidecar locks _cns/EPIC.md.
    _write_sidecar(repo, ".cns-local", {"specs/EPIC_004_PB2/EPIC.md": "mount:vault"})
    assert isinstance(store.read(epic_ref, viewer=_viewer(["public"])), cns_storage.Locked)
    r_ep_bare = store.read(epic_ref, viewer=_viewer(["public", "mount:vault"]))
    assert isinstance(r_ep_bare, cns_storage.Readable)
    assert r_ep_bare.scope_id == "mount:vault"

    # 3. Dual-dotdir epic conflict: .cns-local _cns/EPIC.md -> mount:vault + .eos-local <ep_rel> -> mount:vault_b => fail-closed Locked for all viewers (Round 34).
    _write_sidecar(repo, ".cns-local", {epic_rel: "mount:vault"})
    _write_sidecar(repo, ".eos-local", {"specs/EPIC_004_PB2": "mount:vault_b"})
    assert isinstance(store.read(epic_ref, viewer=_viewer(["public", "mount:vault", "mount:vault_b"])), cns_storage.Locked)
    r_lp = store.read(epic_ref, viewer=_viewer(["public", "local_private"]))
    assert isinstance(r_lp, cns_storage.Locked)
    assert r_lp.reason == "scope_conflict"

    # 4. write_cas on EPIC.md MUST NOT pop its own sidecar override.
    (repo / ".eos-local" / "storage_scopes_default.json").unlink()
    _write_sidecar(repo, ".cns-local", {epic_rel: "mount:vault"})
    orig_bytes = (repo / epic_rel).read_bytes()
    store.write_cas(
        epic_ref,
        orig_bytes + b"\n<!-- update -->\n",
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="mount:vault",
    )
    persisted = json.loads((repo / ".cns-local" / "storage_scopes_default.json").read_text(encoding="utf-8"))
    assert persisted["scopes"].get(epic_rel) == "mount:vault"
    assert isinstance(store.read(epic_ref, viewer=_viewer(["public"])), cns_storage.Locked)

    # Also verify preservation when a distinct parent/sibling floor exists alongside self override.
    _write_sidecar(
        repo,
        ".eos-local",
        {"specs/EPIC_004_PB2": "mount:vault_b"},
    )
    store.write_cas(
        epic_ref,
        orig_bytes + b"\n<!-- update2 -->\n",
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id="mount:vault",
    )
    persisted2 = json.loads((repo / ".cns-local" / "storage_scopes_default.json").read_text(encoding="utf-8"))
    assert persisted2["scopes"].get(epic_rel) == "mount:vault"
    assert isinstance(
        store.read(epic_ref, viewer=_viewer(["public", "mount:vault", "mount:vault_b"])),
        cns_storage.Locked,
    )


def test_p1_r18_2_snapshot_epic_sidecar_dual_dotdir_and_mount_labeling(tmp_path: Path) -> None:
    """GET /api/snapshot.json enforces <ep_rel>, dual-dotdir meets, card sidecars, and corrupt sidecar fail-closed."""
    repo = _make_r12_b_repo(tmp_path, with_second_pub=True)
    pb2_ep = repo / "specs" / "EPIC_004_PB2"
    pub_ep = repo / "specs" / "EPIC_001_PUB"
    _write_card(
        pb2_ep,
        "S1-PUB2",
        "PB2 Secret Card",
        status="done",
        body="PB2_CARD_SECRET_TOKEN",
        extra_meta={"visibility": "public", "evidence": ["missing_pb2.txt"]},
    )
    _write_claims(pb2_ep, [_stale_claim("CLM-PB2", "PB2 Stale Claim", owner="S1-PUB2")])
    _write_decisions(pb2_ep, "D-20261219-41", "PB2 Decision")
    _write_card(
        pub_ep,
        "S2-CARD-MNT",
        "Card Narrowed Vault",
        status="todo",
        body="CARD_NARROWED_VAULT_TOKEN",
        extra_meta={"visibility": "public"},
    )

    # Warm snapshot cache BEFORE sidecar narrowing to verify cache invalidation.
    warm_pub = _snap_json(repo, "public")
    assert any(e["id"] == "EPIC_004_PB2" for e in warm_pub["epics"])

    # 1. Bare <ep_rel> sidecar -> mount:vault + card-level sidecar -> mount:vault.
    _write_sidecar(
        repo,
        ".cns-local",
        {
            "specs/EPIC_004_PB2": "mount:vault",
            "specs/EPIC_001_PUB/_cns/work/S2-CARD-MNT.md": "mount:vault",
        },
    )

    snap_pub = _snap_json(repo, "public")
    assert not any(e["id"] == "EPIC_004_PB2" for e in snap_pub["epics"])
    assert not any(it["uid"].startswith("EPIC_004_PB2/") for it in snap_pub["items"])
    assert not any(d["uid"].startswith("EPIC_004_PB2/") for d in snap_pub["decisions"])
    assert not any(n["id"].startswith("claim/EPIC_004_PB2/") for n in snap_pub["knowledge"]["nodes"])
    assert not any(se["uid"].startswith("EPIC_004_PB2/") for se in snap_pub["audit"]["stale_evidence"])
    assert not any(it["uid"] == "EPIC_001_PUB/S2-CARD-MNT" for it in snap_pub["items"])

    # Authorized X-CNS-Scopes: public,mount:vault sees them stamped scope_id="mount:vault", private=True.
    snap_mnt = _snap_json(repo, "public,mount:vault")
    pb2_epics = [e for e in snap_mnt["epics"] if e["id"] == "EPIC_004_PB2"]
    assert len(pb2_epics) == 1
    assert pb2_epics[0]["scope_id"] == "mount:vault"
    assert pb2_epics[0]["private"] is True

    pb2_claims = [n for n in snap_mnt["knowledge"]["nodes"] if n["id"] == "claim/EPIC_004_PB2/CLM-PB2"]
    assert len(pb2_claims) == 1
    assert pb2_claims[0]["scope_id"] == "mount:vault"
    assert pb2_claims[0]["private"] is True

    pb2_decs = [d for d in snap_mnt["decisions"] if d["uid"] == "EPIC_004_PB2/D-20261219-41"]
    assert len(pb2_decs) == 1
    assert pb2_decs[0]["scope_id"] == "mount:vault"
    assert pb2_decs[0]["private"] is True

    pb2_cards = [it for it in snap_mnt["items"] if it["uid"] == "EPIC_004_PB2/S1-PUB2"]
    assert len(pb2_cards) == 1
    assert pb2_cards[0]["scope_id"] == "mount:vault"
    assert pb2_cards[0]["private"] is True

    pub_mnt_cards = [it for it in snap_mnt["items"] if it["uid"] == "EPIC_001_PUB/S2-CARD-MNT"]
    assert len(pub_mnt_cards) == 1
    assert pub_mnt_cards[0]["scope_id"] == "mount:vault"
    assert pub_mnt_cards[0]["private"] is True

    # 2. Dual-dotdir epic meet: .cns-local _cns/EPIC.md -> mount:vault + .eos-local <ep_rel> -> mount:vault_b => local_private.
    _write_sidecar(repo, ".cns-local", {"specs/EPIC_004_PB2/_cns/EPIC.md": "mount:vault"})
    _write_sidecar(repo, ".eos-local", {"specs/EPIC_004_PB2": "mount:vault_b"})
    snap_both = _snap_json(repo, "public,mount:vault,mount:vault_b")
    assert not any(e["id"] == "EPIC_004_PB2" for e in snap_both["epics"])
    assert not any(it["uid"].startswith("EPIC_004_PB2/") for it in snap_both["items"])
    assert not any(d["uid"].startswith("EPIC_004_PB2/") for d in snap_both["decisions"])
    assert not any(n["id"].startswith("claim/EPIC_004_PB2/") for n in snap_both["knowledge"]["nodes"])
    assert not any(se["uid"].startswith("EPIC_004_PB2/") for se in snap_both["audit"]["stale_evidence"])

    # 3. Corrupt sidecar fails closed on snapshot.
    corrupt_sc = repo / ".cns-local" / "storage_scopes_default.json"
    corrupt_sc.write_text("{bad json", encoding="utf-8")
    snap_corrupt = _snap_json(repo, "public,mount:vault,mount:vault_b")
    assert snap_corrupt["epics"] == []
    assert snap_corrupt["items"] == []


def test_p1_r18_2_scan_repo_stale_evidence_card_filters_and_mount_unlock(tmp_path: Path) -> None:
    """scan_repo_stale_evidence filters S9-PRIV, sidecar-narrowed S8-SC, and unlocks authorized mount:vault cards."""
    repo = _make_r12_b_repo(tmp_path, with_second_pub=True)
    pub_ep = repo / "specs" / "EPIC_001_PUB"
    pb2_ep = repo / "specs" / "EPIC_004_PB2"

    _write_card(
        pub_ep,
        "S9-PRIV",
        "Private Stale Card",
        status="done",
        body="PRIV_STALE_SECRET",
        extra_meta={"visibility": "private", "private": True, "evidence": ["missing_priv.txt"]},
    )
    _write_card(
        pub_ep,
        "S8-SC",
        "Sidecar Narrowed LP Stale Card",
        status="done",
        body="SC_LP_STALE_SECRET",
        extra_meta={"visibility": "public", "evidence": ["missing_sc.txt"]},
    )
    _write_card(
        pub_ep,
        "S7-MNT",
        "Sidecar Narrowed Vault Stale Card",
        status="done",
        body="SC_MNT_STALE_SECRET",
        extra_meta={"visibility": "public", "evidence": ["missing_mnt.txt"]},
    )
    _write_card(
        pb2_ep,
        "S1-PUB2",
        "Epic Sidecar Vault Stale Card",
        status="done",
        body="EP_MNT_STALE_SECRET",
        extra_meta={"visibility": "public", "evidence": ["missing_pb2.txt"]},
    )
    _write_card(
        pub_ep,
        "S6-PUB",
        "Public Stale Card",
        status="done",
        body="PUB_STALE_OK",
        extra_meta={"visibility": "public", "evidence": ["missing_pub.txt"]},
    )
    _write_sidecar(
        repo,
        ".cns-local",
        {
            "specs/EPIC_001_PUB/_cns/work/S8-SC.md": "local_private",
            "specs/EPIC_001_PUB/_cns/work/S7-MNT.md": "mount:vault",
            "specs/EPIC_004_PB2": "mount:vault",
        },
    )

    # public_only hides S9-PRIV, S8-SC, S7-MNT, and EPIC_004_PB2/S1-PUB2.
    stale_pub = streams.scan_repo_stale_evidence(
        repo,
        viewer=cns_storage.ViewerContext.public_only(),
        epic_mod=epic_mod,
    )
    uids_pub = {e["uid"] for e in stale_pub if e.get("kind") == "card"}
    assert "EPIC_001_PUB/S6-PUB" in uids_pub
    assert "EPIC_001_PUB/S9-PRIV" not in uids_pub
    assert "EPIC_001_PUB/S8-SC" not in uids_pub
    assert "EPIC_001_PUB/S7-MNT" not in uids_pub
    assert "EPIC_004_PB2/S1-PUB2" not in uids_pub

    # exclude_private=True hides S9-PRIV, S8-SC, S7-MNT, and EPIC_004_PB2/S1-PUB2.
    stale_excl = streams.scan_repo_stale_evidence(repo, exclude_private=True, epic_mod=epic_mod)
    uids_excl = {e["uid"] for e in stale_excl if e.get("kind") == "card"}
    assert "EPIC_001_PUB/S6-PUB" in uids_excl
    assert "EPIC_001_PUB/S9-PRIV" not in uids_excl
    assert "EPIC_001_PUB/S8-SC" not in uids_excl
    assert "EPIC_001_PUB/S7-MNT" not in uids_excl
    assert "EPIC_004_PB2/S1-PUB2" not in uids_excl

    # Authorized mount:vault viewer unlocks S7-MNT and EPIC_004_PB2/S1-PUB2, still hides S9-PRIV and S8-SC.
    stale_mnt = streams.scan_repo_stale_evidence(
        repo,
        exclude_private=False,
        viewer=_viewer(["public", "mount:vault"]),
        epic_mod=epic_mod,
    )
    by_uid_mnt = {e["uid"]: e for e in stale_mnt if e.get("kind") == "card"}
    assert "EPIC_001_PUB/S6-PUB" in by_uid_mnt
    assert "EPIC_001_PUB/S7-MNT" in by_uid_mnt
    assert by_uid_mnt["EPIC_001_PUB/S7-MNT"]["scope_id"] == "mount:vault"
    assert by_uid_mnt["EPIC_001_PUB/S7-MNT"]["private"] is True
    assert "EPIC_004_PB2/S1-PUB2" in by_uid_mnt
    assert by_uid_mnt["EPIC_004_PB2/S1-PUB2"]["scope_id"] == "mount:vault"
    assert by_uid_mnt["EPIC_004_PB2/S1-PUB2"]["private"] is True
    assert "EPIC_001_PUB/S9-PRIV" not in by_uid_mnt
    assert "EPIC_001_PUB/S8-SC" not in by_uid_mnt

    # local_private viewer sees S9-PRIV and S8-SC, NOT mount:vault cards.
    stale_lp = streams.scan_repo_stale_evidence(
        repo,
        exclude_private=False,
        viewer=_viewer(["public", "repo_private", "local_private"]),
        epic_mod=epic_mod,
    )
    uids_lp = {e["uid"] for e in stale_lp if e.get("kind") == "card"}
    assert "EPIC_001_PUB/S9-PRIV" in uids_lp
    assert "EPIC_001_PUB/S8-SC" in uids_lp
    assert "EPIC_001_PUB/S7-MNT" not in uids_lp
    assert "EPIC_004_PB2/S1-PUB2" not in uids_lp

    # Corrupt sidecar fails closed returning [].
    (repo / ".cns-local" / "storage_scopes_default.json").write_text("{corrupt", encoding="utf-8")
    assert streams.scan_repo_stale_evidence(repo, viewer=_viewer(["public", "mount:vault"]), epic_mod=epic_mod) == []
