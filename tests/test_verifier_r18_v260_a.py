"""Regression tests for Verifier Round-18 finding P1-R18-1 (framework/cns_recall.py)."""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
for _p in (str(FW), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_recall  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_git  # noqa: E402
from test_verifier_r9_v260_a import _init_git_repo, _write_card, _write_epic  # noqa: E402
from test_verifier_r12_v260_b import _make_r12_b_repo  # noqa: E402


def _recall_body_blob(payload: dict[str, Any]) -> str:
    return json.dumps({k: v for k, v in payload.items() if k != "query"})


def _write_sidecar(repo: Path, dotdir: str, mapping: dict[str, str]) -> Path:
    sc_dir = repo / dotdir
    sc_dir.mkdir(parents=True, exist_ok=True)
    sc_path = sc_dir / "storage_scopes_default.json"
    sc_path.write_text(json.dumps({"version": 1, "scopes": mapping}), encoding="utf-8")
    return sc_path


def _write_decision(
    ep_dir: Path,
    dec_id: str,
    title: str,
    body: str,
    *,
    extra_fields: list[str] | None = None,
    frontmatter: str = "",
) -> Path:
    dec_path = ep_dir / "_cns" / "DECISIONS.md"
    dec_path.parent.mkdir(parents=True, exist_ok=True)
    fields = "\n".join(f"- **{line}**" for line in (extra_fields or []))
    if fields:
        fields = fields + "\n"
    content = (
        f"{frontmatter}# Decisions\n\n"
        f"## {dec_id} — {title}\n"
        f"- **Date/Time (ET):** 2026-12-19 10:00 AM ET\n"
        f"- **Status:** accepted\n"
        f"{fields}"
        f"- **Decision:** {body}\n"
    )
    dec_path.write_text(content, encoding="utf-8")
    return dec_path


def _read_doc_row(repo: Path, doc_id: str) -> tuple[str, int] | None:
    db_path = repo / ".eos-local" / "recall_index.sqlite"
    if not db_path.exists():
        db_path = repo / ".cns-local" / "recall_index.sqlite"
    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute(
            "SELECT scope_id, is_private FROM docs WHERE doc_id = ?",
            (doc_id,),
        ).fetchone()
        return (str(row[0]), int(row[1])) if row is not None else None
    finally:
        conn.close()


def test_p1_r18_1_decisions_in_mount_vault_never_indexed_as_public(tmp_path: Path) -> None:
    """Decisions in EPIC_006_MNT/_cns/DECISIONS.md MUST be indexed as mount:vault, never public."""
    repo = _make_r12_b_repo(tmp_path)
    mnt_ep = repo / "specs" / "EPIC_006_MNT"
    sentinel = "DEC_VAULT_SECRET_TOKEN_R18"
    _write_decision(mnt_ep, "D-20261219-01", "Vault Decision", f"Keep {sentinel} strictly inside vault.")

    pub_res = cns_recall.query_recall(
        repo,
        sentinel,
        viewer=cns_storage.ViewerContext.public_only(),
        refresh=True,
    )
    assert sentinel not in _recall_body_blob(pub_res)
    assert pub_res["anchors"] == []

    lp_res = cns_recall.query_recall(
        repo,
        sentinel,
        viewer=cns_storage.ViewerContext.create(visible={"public", "repo_private", "local_private"}),
        exclude_private=False,
        refresh=False,
    )
    assert sentinel not in _recall_body_blob(lp_res)

    row = _read_doc_row(repo, "decision:EPIC_006_MNT/D-20261219-01")
    assert row == ("mount:vault", 1)

    vault_res = cns_recall.query_recall(
        repo,
        sentinel,
        viewer=cns_storage.ViewerContext.create(visible={"public", "mount:vault"}),
        exclude_private=False,
        refresh=False,
    )
    assert sentinel in _recall_body_blob(vault_res)
    assert any(a["doc_id"] == "decision:EPIC_006_MNT/D-20261219-01" and a["scope_id"] == "mount:vault" for a in vault_res["anchors"])


def test_p1_r18_1_decisions_unlock_fallback_clamps_locked_scope_and_fields(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unlocking a locked DECISIONS.md via _extract_locked_local_scope_for_indexer MUST clamp _dec_locked_sc and decision fields."""
    repo = _make_r12_b_repo(tmp_path)
    pub_ep = repo / "specs" / "EPIC_001_PUB"
    sentinel_fm = "DEC_LOCKED_FM_VAULT_R18"
    _write_decision(
        pub_ep,
        "D-20261219-02",
        "Frontmatter Locked Decision",
        f"Guard {sentinel_fm} via file frontmatter.",
        frontmatter="---\nscope_id: mount:vault\n---\n\n",
    )
    # Also test a decision in EPIC_006_MNT whose field narrows to mount:vault_b (meet -> local_private)
    # and a decision explicitly marked visibility: private inside mount:vault (meet -> local_private).
    mnt_ep = repo / "specs" / "EPIC_006_MNT"
    sentinel_b = "DEC_FIELD_VAULT_B_R18"
    sentinel_p = "DEC_FIELD_PRIVATE_R18"
    dec_path = mnt_ep / "_cns" / "DECISIONS.md"
    dec_path.write_text(
        "# Decisions\n\n"
        f"## D-20261219-03 — Cross Mount Field\n"
        f"- **Date/Time (ET):** 2026-12-19 10:01 AM ET\n"
        f"- **Status:** accepted\n"
        f"- **Scope ID:** `mount:vault_b`\n"
        f"- **Decision:** {sentinel_b}\n\n"
        f"## D-20261219-04 — Explicit Private Field\n"
        f"- **Date/Time (ET):** 2026-12-19 10:02 AM ET\n"
        f"- **Status:** accepted\n"
        f"- **Visibility:** private\n"
        f"- **Decision:** {sentinel_p}\n",
        encoding="utf-8",
    )

    # Simulate ArtifactLockedError on the initial read to ensure the unlock fallback path
    # preserves _dec_locked_sc and never indexes under "public".
    orig_loader = cns_recall.streams_mod._load_decisions_cached
    calls: dict[str, int] = {}

    def _force_first_lock(ep: Any, epic_mod: Any, viewer: Any = None) -> Any:
        key = ep.name
        calls[key] = calls.get(key, 0) + 1
        if key == "EPIC_001_PUB" and calls[key] == 1:
            raise cns_storage.ArtifactLockedError("simulated lock", ref="dummy", scope_id="mount:vault")
        return orig_loader(ep, epic_mod, viewer=viewer)

    monkeypatch.setattr(cns_recall.streams_mod, "_load_decisions_cached", _force_first_lock)

    pub_res = cns_recall.query_recall(
        repo,
        sentinel_fm,
        viewer=cns_storage.ViewerContext.public_only(),
        refresh=True,
    )
    assert sentinel_fm not in _recall_body_blob(pub_res)
    assert _read_doc_row(repo, "decision:EPIC_001_PUB/D-20261219-02") == ("mount:vault", 1)
    # Round-30+ fail-closed: incomparable decision overrides inside mount:vault
    # conflict (_SCOPE_CONFLICT) and are omitted instead of routed to local_private.
    assert _read_doc_row(repo, "decision:EPIC_006_MNT/D-20261219-03") is None
    assert _read_doc_row(repo, "decision:EPIC_006_MNT/D-20261219-04") is None

    vault_res = cns_recall.query_recall(
        repo,
        sentinel_fm,
        viewer=cns_storage.ViewerContext.create(visible={"public", "mount:vault"}),
        exclude_private=False,
        refresh=False,
    )
    assert sentinel_fm in _recall_body_blob(vault_res)

    for tok in (sentinel_b, sentinel_p):
        vault_leak = cns_recall.query_recall(
            repo,
            tok,
            viewer=cns_storage.ViewerContext.create(visible={"public", "mount:vault"}),
            exclude_private=False,
            refresh=False,
        )
        assert tok not in _recall_body_blob(vault_leak)
        lp_ok = cns_recall.query_recall(
            repo,
            tok,
            viewer=cns_storage.ViewerContext.create(visible={"public", "local_private"}),
            exclude_private=False,
            refresh=False,
        )
        assert tok not in _recall_body_blob(lp_ok)
        assert lp_ok["anchors"] == []


def test_p1_r18_1_epic_frontmatter_and_mount_floor_on_specs_and_epic_index(tmp_path: Path) -> None:
    """Epic-root specs and list_epics_index MUST enforce EPIC.md frontmatter and mount default_scope."""
    repo = _make_r12_b_repo(tmp_path)
    mnt_ep = repo / "specs" / "EPIC_006_MNT"
    # Card without frontmatter scope_id inside EPIC_006_MNT must inherit mount:vault (not collapse to local_private).
    _write_card(
        mnt_ep,
        "S2-NOCLOSE",
        "NoFrontmatterMountCard",
        status="todo",
        body="MNT_CARD_INHERIT_SENTINEL",
    )
    spec_sentinel = "MNT_MASTER_SPEC_SENTINEL_R18"
    (mnt_ep / "006_000_MNT_MASTER_ORCHESTRATION.md").write_text(
        f"# EPIC_006_MNT Master\n\nSecret architecture {spec_sentinel}.\n",
        encoding="utf-8",
    )

    # Also test an epic with NO mount config — scope comes ONLY from EPIC.md frontmatter.
    fm_only_ep = repo / "specs" / "EPIC_007_FMO"
    _write_epic(fm_only_ep, "EPIC_007_FMO", extra_meta={"scope_id": "mount:vault"})
    fm_sentinel = "FMO_MASTER_SPEC_SENTINEL_R18"
    (fm_only_ep / "007_000_FMO_MASTER.md").write_text(
        f"# EPIC_007_FMO Master\n\nFrontmatter-only secret {fm_sentinel}.\n",
        encoding="utf-8",
    )

    for tok in (spec_sentinel, fm_sentinel):
        pub_res = cns_recall.query_recall(
            repo,
            tok,
            viewer=cns_storage.ViewerContext.public_only(),
            refresh=True,
        )
        assert tok not in _recall_body_blob(pub_res)
        assert pub_res["anchors"] == []

        vault_res = cns_recall.query_recall(
            repo,
            tok,
            viewer=cns_storage.ViewerContext.create(visible={"public", "mount:vault"}),
            exclude_private=False,
            refresh=False,
        )
        assert tok in _recall_body_blob(vault_res)
        assert all(a["scope_id"] == "mount:vault" and a["is_private"] is True for a in vault_res["anchors"])

    ep_pub = cns_recall.list_epics_index(repo, viewer=cns_storage.ViewerContext.public_only(), refresh=True)
    pub_ids = {e["epic_id"] for e in ep_pub["epics"]}
    assert "EPIC_006_MNT" not in pub_ids
    assert "EPIC_007_FMO" not in pub_ids
    assert "EPIC_001_PUB" in pub_ids

    ep_vault = cns_recall.list_epics_index(
        repo,
        viewer=cns_storage.ViewerContext.create(visible={"public", "mount:vault"}),
        exclude_private=False,
        refresh=True,
    )
    by_id = {e["epic_id"]: e for e in ep_vault["epics"]}
    assert "EPIC_006_MNT" in by_id
    assert by_id["EPIC_006_MNT"]["scope_id"] == "mount:vault"
    assert by_id["EPIC_006_MNT"]["total"] >= 2  # S1-MNT (pending) + S2-NOCLOSE (todo) preserved at mount:vault
    assert by_id["EPIC_006_MNT"]["open"] >= 1  # S2-NOCLOSE (todo)
    assert "EPIC_007_FMO" in by_id
    assert by_id["EPIC_007_FMO"]["scope_id"] == "mount:vault"

    # Incremental refresh (no EPIC.md change) MUST keep S2-NOCLOSE at mount:vault (not local_private).
    _write_card(
        mnt_ep,
        "S2-NOCLOSE",
        "NoFrontmatterMountCard",
        status="in_progress",
        body="MNT_CARD_INHERIT_SENTINEL updated",
    )
    ep_vault2 = cns_recall.list_epics_index(
        repo,
        viewer=cns_storage.ViewerContext.create(visible={"public", "mount:vault"}),
        exclude_private=False,
        refresh=True,
    )
    by_id2 = {e["epic_id"]: e for e in ep_vault2["epics"]}
    assert by_id2["EPIC_006_MNT"]["total"] >= 2
    assert by_id2["EPIC_006_MNT"]["open"] >= 1


def test_p1_r18_1_mount_only_epic_without_frontmatter_and_symlink_epic_md_fail_closed(tmp_path: Path) -> None:
    """Mount default_scope without EPIC.md frontmatter MUST stay isolated; symlinked EPIC.md MUST fail closed to local_private."""
    repo = _make_r12_b_repo(tmp_path)
    mnt_ep = repo / "specs" / "EPIC_006_MNT"
    # Strip frontmatter scope_id from EPIC.md — scope comes ONLY from mount default_scope: mount:vault.
    _write_epic(mnt_ep, "EPIC_006_MNT")
    spec_sentinel = "MNT_ONLY_MOUNT_FLOOR_R18"
    (mnt_ep / "006_000_MNT_MASTER_ORCHESTRATION.md").write_text(
        f"# Mount Floor Only\n\n{spec_sentinel}\n",
        encoding="utf-8",
    )

    pub_res = cns_recall.query_recall(
        repo,
        spec_sentinel,
        viewer=cns_storage.ViewerContext.public_only(),
        refresh=True,
    )
    assert spec_sentinel not in _recall_body_blob(pub_res)
    ep_pub = cns_recall.list_epics_index(repo, viewer=cns_storage.ViewerContext.public_only(), refresh=True)
    assert "EPIC_006_MNT" not in {e["epic_id"] for e in ep_pub["epics"]}

    vault_res = cns_recall.query_recall(
        repo,
        spec_sentinel,
        viewer=cns_storage.ViewerContext.create(visible={"public", "mount:vault"}),
        exclude_private=False,
        refresh=False,
    )
    assert spec_sentinel in _recall_body_blob(vault_res)

    # Replace EPIC.md in a public-path epic with a symlink -> MUST fail closed to local_private.
    sym_ep = repo / "specs" / "EPIC_008_SYM"
    (sym_ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    ext_target = tmp_path / "external_epic.md"
    ext_target.write_text("---\nid: EPIC_008_SYM\nvisibility: public\n---\n# Sym\n", encoding="utf-8")
    os.symlink(str(ext_target), str(sym_ep / "_cns" / "EPIC.md"))
    sym_sentinel = "SYM_EPIC_SPEC_SECRET_R18"
    (sym_ep / "008_000_SYM_MASTER.md").write_text(
        f"# Sym Master\n\n{sym_sentinel}\n",
        encoding="utf-8",
    )

    pub_sym = cns_recall.query_recall(
        repo,
        sym_sentinel,
        viewer=cns_storage.ViewerContext.public_only(),
        refresh=True,
    )
    assert sym_sentinel not in _recall_body_blob(pub_sym)
    assert _read_doc_row(repo, "spec:specs/EPIC_008_SYM/008_000_SYM_MASTER.md") == ("local_private", 1)

    ep_pub_sym = cns_recall.list_epics_index(repo, viewer=cns_storage.ViewerContext.public_only(), refresh=True)
    assert "EPIC_008_SYM" not in {e["epic_id"] for e in ep_pub_sym["epics"]}
    ep_lp_sym = cns_recall.list_epics_index(
        repo,
        viewer=cns_storage.ViewerContext.create(visible={"public", "local_private"}),
        exclude_private=False,
        refresh=False,
    )
    assert "EPIC_008_SYM" in {e["epic_id"] for e in ep_lp_sym["epics"]}
    assert {e["epic_id"]: e["scope_id"] for e in ep_lp_sym["epics"]}["EPIC_008_SYM"] == "local_private"


def test_p1_r18_1_sidecar_scope_for_rel_ancestor_walk_unit() -> None:
    """_sidecar_scope_for_rel MUST walk ancestor prefixes for epic-root docs and clamp cross-mount meets."""
    smap = {
        "specs/EPIC_006_MNT/_cns/EPIC.md": "mount:vault_b",
        "specs/EPIC_004_PB2": "mount:vault",
        "specs/EPIC_005_DUAL/_cns/EPIC.md": "mount:vault",
        "specs/EPIC_005_DUAL/_eos/EPIC.md": "mount:vault_b",
        "_cns/EPIC.md": "repo_private",
    }
    assert (
        cns_recall._sidecar_scope_for_rel("specs/EPIC_006_MNT/006_000_MNT_MASTER_ORCHESTRATION.md", smap)
        == "mount:vault_b"
    )
    assert (
        cns_recall._sidecar_scope_for_rel("specs/EPIC_004_PB2/004_000_PB2_MASTER_ORCHESTRATION.md", smap)
        == "mount:vault"
    )
    assert (
        cns_recall._sidecar_scope_for_rel("specs/EPIC_005_DUAL/005_000_DUAL_MASTER.md", smap)
        == cns_recall._SCOPE_CONFLICT
    )
    assert cns_recall._sidecar_scope_for_rel("_cns/work/S1.md", smap) == "repo_private"
    # Sibling public epic MUST NOT inherit root _cns/EPIC.md or other epics' sidecars.
    assert cns_recall._sidecar_scope_for_rel("specs/EPIC_001_PUB/001_000_PUB_MASTER.md", smap) is None


@pytest.mark.parametrize(
    "narrow_key",
    [
        "specs/EPIC_004_PB2/_cns/EPIC.md",
        "specs/EPIC_004_PB2/_eos/EPIC.md",
        "specs/EPIC_004_PB2",
    ],
)
def test_p1_r18_1_epic_root_spec_sidecar_narrowing_refresh_true_and_false(
    tmp_path: Path,
    narrow_key: str,
) -> None:
    """Epic-root spec .md files inherit epic-level sidecar narrowing on BOTH refresh=True and refresh=False."""
    repo = _make_r12_b_repo(tmp_path, with_second_pub=True)
    pb2_ep = repo / "specs" / "EPIC_004_PB2"
    pb2_sentinel = "PB2_ROOT_SPEC_SIDECAR_R18"
    (pb2_ep / "004_000_PB2_MASTER_ORCHESTRATION.md").write_text(
        f"# PB2 Master\n\n{pb2_sentinel}\n",
        encoding="utf-8",
    )

    mnt_ep = repo / "specs" / "EPIC_006_MNT"
    mnt_sentinel = "MNT_ROOT_SPEC_MEET_R18"
    (mnt_ep / "006_000_MNT_MASTER_ORCHESTRATION.md").write_text(
        f"# MNT Master\n\n{mnt_sentinel}\n",
        encoding="utf-8",
    )

    # Pre-build index BEFORE sidecar narrowing.
    cns_recall.build_or_refresh_recall_index(repo)
    assert pb2_sentinel in _recall_body_blob(
        cns_recall.query_recall(repo, pb2_sentinel, viewer=cns_storage.ViewerContext.public_only(), refresh=False)
    )

    # Narrow EPIC_004_PB2 -> mount:vault and EPIC_006_MNT -> mount:vault_b (meet -> local_private).
    _write_sidecar(
        repo,
        ".cns-local",
        {
            narrow_key: "mount:vault",
            "specs/EPIC_006_MNT/_cns/EPIC.md": "mount:vault_b",
        },
    )

    for refresh_flag in (False, True):
        # PB2 hidden from public & local_private-only, visible to mount:vault.
        pb2_pub = cns_recall.query_recall(
            repo, pb2_sentinel, viewer=cns_storage.ViewerContext.public_only(), refresh=refresh_flag
        )
        assert pb2_sentinel not in _recall_body_blob(pb2_pub)
        pb2_lp = cns_recall.query_recall(
            repo,
            pb2_sentinel,
            viewer=cns_storage.ViewerContext.create(visible={"public", "repo_private", "local_private"}),
            exclude_private=False,
            refresh=refresh_flag,
        )
        assert pb2_sentinel not in _recall_body_blob(pb2_lp)
        pb2_v = cns_recall.query_recall(
            repo,
            pb2_sentinel,
            viewer=cns_storage.ViewerContext.create(visible={"public", "mount:vault"}),
            exclude_private=False,
            refresh=refresh_flag,
        )
        assert pb2_sentinel in _recall_body_blob(pb2_v)
        assert all(a["scope_id"] == "mount:vault" and a["is_private"] is True for a in pb2_v["anchors"])

        # MNT meet (mount:vault + mount:vault_b -> local_private) hidden from BOTH mount:vault and mount:vault_b!
        for vis in ({"public"}, {"public", "mount:vault"}, {"public", "mount:vault_b"}):
            mnt_leak = cns_recall.query_recall(
                repo,
                mnt_sentinel,
                viewer=cns_storage.ViewerContext.create(visible=vis),
                exclude_private=False,
                refresh=refresh_flag,
            )
            assert mnt_sentinel not in _recall_body_blob(mnt_leak)
        if refresh_flag:
            mnt_lp = cns_recall.query_recall(
                repo,
                mnt_sentinel,
                viewer=cns_storage.ViewerContext.create(visible={"public", "local_private"}),
                exclude_private=False,
                refresh=True,
            )
            assert mnt_sentinel not in _recall_body_blob(mnt_lp)
            assert mnt_lp["anchors"] == []
