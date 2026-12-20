"""Regression tests for Verifier Round-20 finding P1-R20-2 (board mount scope & decision privacy)."""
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

import cns_board  # noqa: E402
import cns_site  # noqa: E402
import cns_storage  # noqa: E402
import epic as epic_mod  # noqa: E402
import knowledge  # noqa: E402
import streams  # noqa: E402
from test_verifier_r19_v260_b import (  # noqa: E402
    _make_mount_only_repo,
    _snap_json,
    _viewer,
    _write_sidecar,
)
from test_verifier_r9_v260_a import _invoke_site, _write_card  # noqa: E402


def _http_get_json(repo: Path, path_and_qs: str, scopes_header: str) -> tuple[int, dict[str, Any]]:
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
            path_and_qs,
            headers={"X-CNS-Scopes": scopes_header},
        )
    finally:
        srv.server_close()
    return status, json.loads(raw.decode("utf-8"))


def test_p1_r20_2_mount_and_absent_epic_board_messages_isolated(tmp_path: Path) -> None:
    """Mount-only EPIC_006_MNT and absent-EPIC.md EPIC_007_ABS board messages are hidden outside mount:vault."""
    repo = _make_mount_only_repo(tmp_path, with_absent_epic_md=True)

    # Post live board messages on public, mount-only, and absent-EPIC.md epics.
    cns_board.post_message(
        repo,
        from_agent="pub-worker",
        message="PUBLIC_BOARD_MSG_111",
        epic="EPIC_001_PUB",
        card="S1-PUB",
        allow_offline=True,
    )
    cns_board.post_message(
        repo,
        from_agent="vault-worker",
        message="VAULT_BOARD_SECRET_991",
        epic="EPIC_006_MNT",
        card="S2-MNT-CARD",
        allow_offline=True,
    )
    cns_board.post_message(
        repo,
        from_agent="abs-worker",
        message="ABS_BOARD_SECRET_883",
        epic="EPIC_007_ABS",
        card="S1-ABS",
        allow_offline=True,
    )

    # 1. collect_private_board_scope classifies mount-only & absent-EPIC.md epics/cards accurately.
    for scopes in (["public"], ["public", "repo_private", "local_private"]):
        sc = streams.collect_private_board_scope(repo, viewer=_viewer(scopes))
        assert "EPIC_006_MNT" in sc["priv_epic_names"], scopes
        assert "EPIC_007_ABS" in sc["priv_epic_names"], scopes
        assert "EPIC_006_MNT/S2-MNT-CARD" in sc["priv_card_uids"], scopes
        assert "EPIC_007_ABS/S1-ABS" in sc["priv_card_uids"], scopes
        assert "EPIC_001_PUB" not in sc["priv_epic_names"], scopes

    sc_mnt = streams.collect_private_board_scope(repo, viewer=_viewer(["public", "mount:vault"]))
    assert "EPIC_006_MNT" not in sc_mnt["priv_epic_names"]
    assert "EPIC_007_ABS" not in sc_mnt["priv_epic_names"]
    assert "EPIC_001_PUB" not in sc_mnt["priv_epic_names"]

    # 2. GET /api/snapshot.json hides mount-only and absent-EPIC.md board messages from public and local_private.
    for hdr in ("public", "public,repo_private,local_private"):
        snap = _snap_json(repo, hdr)
        dump = json.dumps(snap)
        assert "PUBLIC_BOARD_MSG_111" in dump, hdr
        assert "VAULT_BOARD_SECRET_991" not in dump, hdr
        assert "ABS_BOARD_SECRET_883" not in dump, hdr

    snap_mnt = _snap_json(repo, "public,mount:vault")
    dump_mnt = json.dumps(snap_mnt)
    assert "PUBLIC_BOARD_MSG_111" in dump_mnt
    assert "VAULT_BOARD_SECRET_991" in dump_mnt
    assert "ABS_BOARD_SECRET_883" in dump_mnt

    # 3. GET /api/board/search hides mount-only & absent-EPIC.md board messages from public and local_private.
    for hdr in ("public", "public,repo_private,local_private"):
        st, body = _http_get_json(repo, "/api/board/search?q=BOARD", hdr)
        assert st == 200
        hit_dump = json.dumps(body)
        assert "PUBLIC_BOARD_MSG_111" in hit_dump, hdr
        assert "VAULT_BOARD_SECRET_991" not in hit_dump, hdr
        assert "ABS_BOARD_SECRET_883" not in hit_dump, hdr

    st_mnt, body_mnt = _http_get_json(repo, "/api/board/search?q=BOARD", "public,mount:vault")
    assert st_mnt == 200
    hit_dump_mnt = json.dumps(body_mnt)
    assert "PUBLIC_BOARD_MSG_111" in hit_dump_mnt
    assert "VAULT_BOARD_SECRET_991" in hit_dump_mnt
    assert "ABS_BOARD_SECRET_883" in hit_dump_mnt

    # 4. Archive the board and verify GET /api/board/archive listing and read respect mount scope.
    arc_res = cns_board.archive_board(repo, reason="Archive scope test", archived_by="tester", force=True)
    arc_id = str((arc_res.get("archive") or {}).get("archive_id") or arc_res.get("archive_id") or "")
    assert arc_id

    for hdr in ("public", "public,repo_private,local_private"):
        st_list, list_body = _http_get_json(repo, "/api/board/archive", hdr)
        assert st_list == 200
        assert "VAULT_BOARD_SECRET_991" not in json.dumps(list_body), hdr
        assert "ABS_BOARD_SECRET_883" not in json.dumps(list_body), hdr
        st_read, read_body = _http_get_json(repo, f"/api/board/archive?id={arc_id}", hdr)
        assert st_read in (200, 403)
        read_dump = json.dumps(read_body)
        assert "VAULT_BOARD_SECRET_991" not in read_dump, hdr
        assert "ABS_BOARD_SECRET_883" not in read_dump, hdr

    st_read_mnt, read_body_mnt = _http_get_json(repo, f"/api/board/archive?id={arc_id}", "public,mount:vault")
    assert st_read_mnt == 200
    read_dump_mnt = json.dumps(read_body_mnt)
    assert "PUBLIC_BOARD_MSG_111" in read_dump_mnt
    assert "VAULT_BOARD_SECRET_991" in read_dump_mnt
    assert "ABS_BOARD_SECRET_883" in read_dump_mnt


def test_p1_r20_2_bare_epic_sidecar_and_epics_dir_absent_epic(tmp_path: Path) -> None:
    """Bare <ep_rel>/EPIC.md sidecar entries and epics_dir-only absent-EPIC.md epics fail closed."""
    repo = _make_mount_only_repo(tmp_path, with_absent_epic_md=False)

    # Absent-EPIC.md epic discovered ONLY via epics_dir (not epics_list), covered by a mount root.
    abs_dir = repo / "specs" / "EPIC_007_DIRABS"
    _write_card(abs_dir, "S1-DIRABS", "Dir Absent Card", status="todo", body="DIRABS_SECRET_441")
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    cfg["storage"]["mounts"]["vault_dirabs"] = {
        "backend": "git_plain",
        "root": "specs/EPIC_007_DIRABS",
        "default_scope": "mount:vault",
    }
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")

    # Bare <ep_rel>/EPIC.md sidecar for both an existing epic and a non-materialized epic name.
    bare_ep = repo / "specs" / "EPIC_009_BARE"
    _write_card(bare_ep, "S1-BARE", "Bare Sidecar Card", status="todo", body="BARE_SIDE_SECRET_551")
    _write_sidecar(
        repo,
        ".cns-local",
        {
            "specs/EPIC_009_BARE/EPIC.md": "mount:vault",
            "specs/EPIC_010_PHANTOM/EPIC.md": "mount:vault",
        },
    )

    cns_board.post_message(
        repo,
        from_agent="dirabs-agent",
        message="DIRABS_MSG_441",
        epic="EPIC_007_DIRABS",
        card="S1-DIRABS",
        allow_offline=True,
    )
    cns_board.post_message(
        repo,
        from_agent="bare-agent",
        message="BARE_MSG_551",
        epic="EPIC_009_BARE",
        card="S1-BARE",
        allow_offline=True,
    )
    cns_board.post_message(
        repo,
        from_agent="phantom-agent",
        message="PHANTOM_MSG_661",
        epic="EPIC_010_PHANTOM",
        card="S1-PHANTOM",
        allow_offline=True,
    )

    for hdr in ("public", "public,repo_private,local_private"):
        st, body = _http_get_json(repo, "/api/board/search?q=MSG", hdr)
        assert st == 200
        dump = json.dumps(body)
        assert "DIRABS_MSG_441" not in dump, hdr
        assert "BARE_MSG_551" not in dump, hdr
        assert "PHANTOM_MSG_661" not in dump, hdr

    st_mnt, body_mnt = _http_get_json(repo, "/api/board/search?q=MSG", "public,mount:vault")
    assert st_mnt == 200
    dump_mnt = json.dumps(body_mnt)
    assert "DIRABS_MSG_441" in dump_mnt
    assert "BARE_MSG_551" in dump_mnt
    assert "PHANTOM_MSG_661" in dump_mnt


def test_p1_r20_2_dangling_symlink_and_invalid_mount_fail_closed(tmp_path: Path) -> None:
    """Dangling-symlink EPIC.md and invalid storage.mounts fail closed across board scope and HTTP API."""
    repo = _make_mount_only_repo(tmp_path, with_absent_epic_md=False)

    dang_ep = repo / "specs" / "EPIC_008_DANGLING"
    (dang_ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    os.symlink("/nonexistent/dangling_epic.md", dang_ep / "_cns" / "EPIC.md")
    _write_card(dang_ep, "S1-DANG", "Dangling Card", status="todo", body="DANG_SECRET_777")
    cns_board.post_message(
        repo,
        from_agent="dang-agent",
        message="DANGLING_BOARD_SECRET_777",
        epic="EPIC_008_DANGLING",
        card="S1-DANG",
        allow_offline=True,
    )

    for scopes in (["public"], ["public", "repo_private", "local_private"], ["public", "mount:vault"]):
        sc = streams.collect_private_board_scope(repo, viewer=_viewer(scopes))
        assert "EPIC_008_DANGLING" in sc["priv_epic_names"], scopes
        assert "EPIC_008_DANGLING/S1-DANG" in sc["priv_card_uids"], scopes
    for hdr in ("public", "public,repo_private,local_private", "public,mount:vault"):
        st, body = _http_get_json(repo, "/api/board/search?q=DANGLING", hdr)
        assert st == 200
        assert "DANGLING_BOARD_SECRET_777" not in json.dumps(body), hdr

    # Invalid storage.mounts config must fail closed even for unregistered epic messages and local_private viewers.
    cns_board.post_message(
        repo,
        from_agent="unreg-agent",
        message="UNREG_FAIL_CLOSED_999",
        epic="EPIC_999_UNREG",
        card="S1-UNREG",
        allow_offline=True,
    )
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    cfg["storage"]["mounts"]["broken"] = {
        "backend": "git_plain",
        "root": "specs/EPIC_001_PUB",
        "default_scope": "NOT VALID SCOPE!!!",
    }
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")

    sc_bad = streams.collect_private_board_scope(repo, viewer=_viewer(["public", "repo_private", "local_private"]))
    assert sc_bad["fail_closed"] is True
    assert "EPIC_001_PUB" in sc_bad["priv_epic_names"]
    assert streams.filter_board_records_for_private(
        repo,
        [{"epic": "EPIC_999_UNREG", "message": "UNREG_FAIL_CLOSED_999"}],
        viewer=_viewer(["public", "repo_private", "local_private"]),
    ) == []
    st_bad, body_bad = _http_get_json(repo, "/api/board/search?q=UNREG", "public,repo_private,local_private")
    assert st_bad == 200
    assert "UNREG_FAIL_CLOSED_999" not in json.dumps(body_bad)


def test_p1_r20_2_decision_private_and_is_private_fields(tmp_path: Path) -> None:
    """Decisions with Private: true or Is Private: true are local_private in knowledge.py and streams.py."""
    repo = _make_mount_only_repo(tmp_path, with_absent_epic_md=False)

    pub_dec = repo / "specs" / "EPIC_001_PUB" / "_cns" / "DECISIONS.md"
    pub_dec.write_text(
        pub_dec.read_text(encoding="utf-8")
        + "\n## D-20261219-99 — Pub Epic Private Flag Decision\n\n"
        "- **Date/Time (ET):** 2026-12-19 10:05 AM ET\n"
        "- **By:** reviewer\n"
        "- **Private:** true\n"
        "- **Decision:** DEC_PUB_PRIV_SECRET_99\n"
        "\n## D-20261219-98 — Pub Epic Is Private Flag Decision\n\n"
        "- **Date/Time (ET):** 2026-12-19 10:06 AM ET\n"
        "- **By:** reviewer\n"
        "- **Is Private:** true\n"
        "- **Decision:** DEC_PUB_IS_PRIV_SECRET_98\n"
        "\n## D-20261219-97 — Pub Epic Bold Yes Is_Private Decision\n\n"
        "- **Date/Time (ET):** 2026-12-19 10:07 AM ET\n"
        "- **By:** reviewer\n"
        "- **is_private:** **yes**\n"
        "- **Decision:** DEC_PUB_BOLD_YES_SECRET_97\n",
        encoding="utf-8",
    )

    mnt_dec = repo / "specs" / "EPIC_006_MNT" / "_cns" / "DECISIONS.md"
    mnt_dec.write_text(
        mnt_dec.read_text(encoding="utf-8")
        + "\n## D-20261219-96 — Mount Epic Is Private Decision\n\n"
        "- **Date/Time (ET):** 2026-12-19 10:08 AM ET\n"
        "- **By:** reviewer\n"
        "- **Is Private:** true\n"
        "- **Decision:** DEC_MNT_IS_PRIV_SECRET_96\n",
        encoding="utf-8",
    )

    secrets = (
        "D-20261219-99",
        "DEC_PUB_PRIV_SECRET_99",
        "D-20261219-98",
        "DEC_PUB_IS_PRIV_SECRET_98",
        "D-20261219-97",
        "DEC_PUB_BOLD_YES_SECRET_97",
        "D-20261219-96",
        "DEC_MNT_IS_PRIV_SECRET_96",
    )

    # 1. knowledge.compute_provenance_coverage: hidden from public, mount:vault, repo_private, exclude_private=True.
    for kw in (
        {"viewer": cns_storage.ViewerContext.public_only()},
        {"viewer": _viewer(["public", "mount:vault"])},
        {"viewer": _viewer(["public", "repo_private"])},
        {"exclude_private": True},
    ):
        cov = knowledge.compute_provenance_coverage(repo, **kw)
        dump = json.dumps(cov)
        assert "D-20261219-01" in dump, kw
        for tok in secrets:
            assert tok not in dump, (kw, tok)

    cov_lp = knowledge.compute_provenance_coverage(
        repo,
        viewer=_viewer(["public", "repo_private", "local_private"]),
    )
    dump_lp = json.dumps(cov_lp)
    for tok in ("D-20261219-99", "D-20261219-98", "D-20261219-97"):
        assert tok in dump_lp
    assert "D-20261219-96" not in dump_lp

    cov_all = knowledge.compute_provenance_coverage(
        repo,
        viewer=_viewer(["public", "repo_private", "local_private", "mount:vault"]),
    )
    dump_all = json.dumps(cov_all)
    for tok in ("D-20261219-99", "D-20261219-98", "D-20261219-97"):
        assert tok in dump_all
    assert "D-20261219-96" not in dump_all

    # 2. GET /api/snapshot.json & streams.collect_repo_snapshot(exclude_private=True).
    for hdr in ("public", "public,mount:vault", "public,repo_private"):
        snap = _snap_json(repo, hdr)
        dump = json.dumps(snap)
        assert "D-20261219-01" in dump, hdr
        for tok in secrets:
            assert tok not in dump, (hdr, tok)

    snap_excl = streams.collect_repo_snapshot(repo, exclude_private=True, epic_mod=epic_mod)
    dump_excl = json.dumps(snap_excl)
    assert "D-20261219-01" in dump_excl
    for tok in secrets:
        assert tok not in dump_excl, tok

    snap_lp = _snap_json(repo, "public,repo_private,local_private")
    dump_snap_lp = json.dumps(snap_lp)
    for tok in ("DEC_PUB_PRIV_SECRET_99", "DEC_PUB_IS_PRIV_SECRET_98", "DEC_PUB_BOLD_YES_SECRET_97"):
        assert tok in dump_snap_lp
    assert "DEC_MNT_IS_PRIV_SECRET_96" not in dump_snap_lp

    snap_all = _snap_json(repo, "public,repo_private,local_private,mount:vault")
    dump_snap_all = json.dumps(snap_all)
    for tok in ("DEC_PUB_PRIV_SECRET_99", "DEC_PUB_IS_PRIV_SECRET_98", "DEC_PUB_BOLD_YES_SECRET_97"):
        assert tok in dump_snap_all
    assert "DEC_MNT_IS_PRIV_SECRET_96" not in dump_snap_all
