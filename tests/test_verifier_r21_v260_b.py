"""Regression tests for Verifier Round-21 finding P1-R21-2 (streams.py & knowledge.py)."""
from __future__ import annotations

import json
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
from test_verifier_r9_v260_a import _invoke_site  # noqa: E402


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


def test_p1_r21_2_multiline_and_backtick_decision_metadata_isolated(tmp_path: Path) -> None:
    """Multiline Tags/Is Private/Scope ID/Visibility, backticks, and trailing prose on Stream/Dept classify cleanly."""
    repo = _make_mount_only_repo(tmp_path, with_absent_epic_md=False)

    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    priv = cfg.setdefault("privacy", {})
    priv["force_private_tags"] = ["secret-tag"]
    priv["force_private_streams"] = ["local-stream"]
    priv["private_departments"] = ["finance"]
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")

    pub_dec = repo / "specs" / "EPIC_001_PUB" / "_cns" / "DECISIONS.md"
    pub_dec.write_text(
        pub_dec.read_text(encoding="utf-8")
        + "\n## D-20261219-31 — Multiline Bullet Tags Decision\n\n"
        "- **Date/Time (ET):** 2026-12-19 10:11 AM ET\n"
        "- **By:** reviewer\n"
        "- **Tags:**\n"
        "  - secret-tag\n"
        "  - second-tag\n\n"
        "Trailing prose after tags must not break matching.\n"
        "- **Decision:** DEC_ML_TAGS_SECRET_31\n"
        "\n## D-20261219-32 — Backtick Tag Decision\n\n"
        "- **Date/Time (ET):** 2026-12-19 10:12 AM ET\n"
        "- **By:** reviewer\n"
        "- **Tags:** `secret-tag`\n"
        "- **Decision:** DEC_BT_TAGS_SECRET_32\n"
        "\n## D-20261219-33 — Multiline Is Private Decision\n\n"
        "- **Date/Time (ET):** 2026-12-19 10:13 AM ET\n"
        "- **By:** reviewer\n"
        "- **Is Private:**\n"
        "  true\n"
        "- **Decision:** DEC_ML_IS_PRIV_SECRET_33\n"
        "\n## D-20261219-34 — Stream With Trailing Prose Decision\n\n"
        "- **Date/Time (ET):** 2026-12-19 10:14 AM ET\n"
        "- **By:** reviewer\n"
        "- **Stream:** local-stream\n\n"
        "Trailing rationale prose must not pollute Stream value.\n"
        "\n## D-20261219-35 — Department With Trailing Prose Decision\n\n"
        "- **Date/Time (ET):** 2026-12-19 10:15 AM ET\n"
        "- **By:** reviewer\n"
        "- **Department:** finance\n\n"
        "Trailing rationale prose must not pollute Department value.\n"
        "\n## D-20261219-36 — Multiline Scope ID Mount Decision\n\n"
        "- **Date/Time (ET):** 2026-12-19 10:16 AM ET\n"
        "- **By:** reviewer\n"
        "- **Scope ID:**\n"
        "  mount:vault\n\n"
        "Trailing rationale prose after mount scope.\n"
        "\n## D-20261219-37 — Backtick Scope ID Mount Decision\n\n"
        "- **Date/Time (ET):** 2026-12-19 10:17 AM ET\n"
        "- **By:** reviewer\n"
        "- **Scope ID:** `mount:vault`\n"
        "- **Decision:** DEC_BT_SCOPE_MNT_37\n"
        "\n## D-20261219-38 — Multiline Backtick Visibility Decision\n\n"
        "- **Date/Time (ET):** 2026-12-19 10:18 AM ET\n"
        "- **By:** reviewer\n"
        "- **Visibility:**\n"
        "  **`local_private`**\n\n"
        "Trailing rationale prose after visibility.\n"
        "\n## D-20261219-39 — Public Control With Secret Mention In Prose\n\n"
        "- **Date/Time (ET):** 2026-12-19 10:19 AM ET\n"
        "- **By:** reviewer\n"
        "- **Tags:** public-tag\n\n"
        "Note mentioning secret-tag only in prose must NOT hide DEC_PUB_CTRL_39.\n",
        encoding="utf-8",
    )

    lp_ids = ("D-20261219-31", "D-20261219-32", "D-20261219-33", "D-20261219-34", "D-20261219-35", "D-20261219-38")
    mnt_ids = ("D-20261219-36", "D-20261219-37")
    all_secret_tokens = (
        *lp_ids,
        *mnt_ids,
        "DEC_ML_TAGS_SECRET_31",
        "DEC_BT_TAGS_SECRET_32",
        "DEC_ML_IS_PRIV_SECRET_33",
        "DEC_BT_SCOPE_MNT_37",
    )

    # 1. streams.collect_repo_snapshot & GET /api/snapshot.json
    snap_pub = streams.collect_repo_snapshot(
        repo,
        viewer=cns_storage.ViewerContext.public_only(),
        epic_mod=epic_mod,
    )
    dump_pub = json.dumps(snap_pub)
    assert "D-20261219-01" in dump_pub
    assert "D-20261219-39" in dump_pub
    for tok in all_secret_tokens:
        assert tok not in dump_pub, tok

    snap_http_pub = _snap_json(repo, "public")
    dump_http_pub = json.dumps(snap_http_pub)
    assert "D-20261219-39" in dump_http_pub
    for tok in all_secret_tokens:
        assert tok not in dump_http_pub, tok

    snap_excl = streams.collect_repo_snapshot(repo, exclude_private=True, epic_mod=epic_mod)
    dump_excl = json.dumps(snap_excl)
    assert "D-20261219-39" in dump_excl
    for tok in all_secret_tokens:
        assert tok not in dump_excl, tok

    # local_private sees D-31..D-35, D-38, but NOT mount:vault D-36/D-37.
    dump_snap_lp = json.dumps(_snap_json(repo, "public,repo_private,local_private"))
    for did in lp_ids:
        assert did in dump_snap_lp, did
    for did in mnt_ids:
        assert did not in dump_snap_lp, did

    # mount:vault sees D-36/D-37, but NOT local_private D-31..D-35, D-38.
    dump_snap_mnt = json.dumps(_snap_json(repo, "public,mount:vault"))
    for did in mnt_ids:
        assert did in dump_snap_mnt, did
    for did in lp_ids:
        assert did not in dump_snap_mnt, did

    # 2. knowledge.compute_provenance_coverage
    for kw in (
        {"viewer": cns_storage.ViewerContext.public_only()},
        {"exclude_private": True},
    ):
        cov_pub = knowledge.compute_provenance_coverage(repo, **kw)
        dump_cov_pub = json.dumps(cov_pub)
        assert "D-20261219-01" in dump_cov_pub
        assert "D-20261219-39" in dump_cov_pub
        for tok in all_secret_tokens:
            assert tok not in dump_cov_pub, (kw, tok)

    dump_cov_lp = json.dumps(
        knowledge.compute_provenance_coverage(
            repo,
            viewer=_viewer(["public", "repo_private", "local_private"]),
        )
    )
    for did in lp_ids:
        assert did in dump_cov_lp, did
    for did in mnt_ids:
        assert did not in dump_cov_lp, did

    dump_cov_mnt = json.dumps(
        knowledge.compute_provenance_coverage(
            repo,
            viewer=_viewer(["public", "mount:vault"]),
        )
    )
    for did in mnt_ids:
        assert did in dump_cov_mnt, did
    for did in lp_ids:
        assert did not in dump_cov_mnt, did


def test_p1_r21_2_state_only_mount_epic_and_bare_dir_sidecar_board_isolated(tmp_path: Path) -> None:
    """STATE.md-only mount epics and bare <ep_rel> sidecar keys isolate board messages outside mount:vault."""
    repo = _make_mount_only_repo(tmp_path, with_absent_epic_md=False)

    # STATE.md-only epic under a mount:vault root (no EPIC.md, no work/).
    state_ep = repo / "specs" / "EPIC_009_UNL"
    (state_ep / "_cns").mkdir(parents=True, exist_ok=True)
    (state_ep / "_cns" / "STATE.md").write_text("# State\nSTATE_ONLY_SECRET_901\n", encoding="utf-8")

    # DECISIONS.md-only epic under a mount:vault root.
    dec_ep = repo / "specs" / "EPIC_009_DEC"
    (dec_ep / "_cns").mkdir(parents=True, exist_ok=True)
    (dec_ep / "_cns" / "DECISIONS.md").write_text("# Decisions\nDEC_ONLY_SECRET_902\n", encoding="utf-8")

    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    cfg["storage"]["mounts"]["vault_state"] = {
        "backend": "git_plain",
        "root": "specs/EPIC_009_UNL",
        "default_scope": "mount:vault",
    }
    cfg["storage"]["mounts"]["vault_dec"] = {
        "backend": "git_plain",
        "root": "specs/EPIC_009_DEC",
        "default_scope": "mount:vault",
    }
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")

    # Bare epic directory sidecar key (no EPIC.md suffix) + trailing slash variant.
    _write_sidecar(
        repo,
        ".cns-local",
        {
            "specs/EPIC_010_DIRSC": "mount:vault",
            "specs/EPIC_011_SLASH/": "mount:vault",
        },
    )

    cns_board.post_message(
        repo,
        from_agent="pub-agent",
        message="PUB_BOARD_OK_100",
        epic="EPIC_001_PUB",
        card="S1-PUB",
        allow_offline=True,
    )
    cns_board.post_message(
        repo,
        from_agent="state-agent",
        message="STATE_UNL_BOARD_SECRET_901",
        epic="EPIC_009_UNL",
        allow_offline=True,
    )
    cns_board.post_message(
        repo,
        from_agent="dec-agent",
        message="DEC_ONLY_BOARD_SECRET_902",
        epic="EPIC_009_DEC",
        allow_offline=True,
    )
    cns_board.post_message(
        repo,
        from_agent="dirsc-agent",
        message="DIRSC_BOARD_SECRET_903",
        epic="EPIC_010_DIRSC",
        allow_offline=True,
    )
    cns_board.post_message(
        repo,
        from_agent="slash-agent",
        message="SLASH_BOARD_SECRET_904",
        epic="EPIC_011_SLASH",
        allow_offline=True,
    )

    for scopes in (["public"], ["public", "repo_private", "local_private"]):
        sc = streams.collect_private_board_scope(repo, viewer=_viewer(scopes))
        assert "EPIC_009_UNL" in sc["priv_epic_names"], scopes
        assert "EPIC_009_DEC" in sc["priv_epic_names"], scopes
        assert "EPIC_010_DIRSC" in sc["priv_epic_names"], scopes
        assert "EPIC_011_SLASH" in sc["priv_epic_names"], scopes
        assert "specs/EPIC_010_DIRSC" in sc["priv_rel_paths"], scopes
        assert "specs/EPIC_011_SLASH" in sc["priv_rel_paths"], scopes
        assert "EPIC_001_PUB" not in sc["priv_epic_names"], scopes

    secrets = (
        "STATE_UNL_BOARD_SECRET_901",
        "DEC_ONLY_BOARD_SECRET_902",
        "DIRSC_BOARD_SECRET_903",
        "SLASH_BOARD_SECRET_904",
    )
    for hdr in ("public", "public,repo_private,local_private"):
        snap = _snap_json(repo, hdr)
        dump = json.dumps(snap)
        assert "PUB_BOARD_OK_100" in dump, hdr
        for tok in secrets:
            assert tok not in dump, (hdr, tok)
        st, body = _http_get_json(repo, "/api/board/search?q=SECRET", hdr)
        assert st == 200
        hit_dump = json.dumps(body)
        for tok in secrets:
            assert tok not in hit_dump, (hdr, tok)

    snap_mnt = _snap_json(repo, "public,mount:vault")
    dump_mnt = json.dumps(snap_mnt)
    assert "PUB_BOARD_OK_100" in dump_mnt
    for tok in secrets:
        assert tok in dump_mnt, tok


def test_p1_r21_2_fail_closed_archive_and_all_viewers_on_invalid_mount_or_corrupt_sidecar(tmp_path: Path) -> None:
    """sanitize_archive_entry_for_private drops archives on fail_closed, and all readers fail closed including local_private."""
    repo = _make_mount_only_repo(tmp_path, with_absent_epic_md=False)

    # Unit check: fail_closed=True immediately returns None even for a seemingly public archive entry.
    arc_sample = {"archive_id": "arc-001", "epic": "EPIC_001_PUB", "epics": ["EPIC_001_PUB"], "count": 2, "preview": "hello"}
    assert streams.sanitize_archive_entry_for_private(repo, arc_sample, {"fail_closed": True}) is None

    cns_board.post_message(
        repo,
        from_agent="pub-agent",
        message="ARCHIVE_MSG_OK_500",
        epic="EPIC_001_PUB",
        card="S1-PUB",
        allow_offline=True,
    )
    arc_res = cns_board.archive_board(repo, reason="Fail-closed test archive", archived_by="tester", force=True)
    arc_id = str((arc_res.get("archive") or {}).get("archive_id") or arc_res.get("archive_id") or "")
    assert arc_id

    # Corrupt sidecar JSON -> fail closed across ALL viewers including local_private.
    sc_dir = repo / ".cns-local"
    sc_dir.mkdir(parents=True, exist_ok=True)
    sc_path = sc_dir / "storage_scopes_default.json"
    sc_path.write_text("{not valid json!!!", encoding="utf-8")

    for scopes in (["public"], ["public", "repo_private", "local_private"], ["public", "mount:vault"]):
        v = _viewer(scopes)
        sc = streams.collect_private_board_scope(repo, viewer=v)
        assert sc["fail_closed"] is True, scopes

        snap = streams.collect_repo_snapshot(repo, viewer=v, epic_mod=epic_mod)
        assert snap["epics"] == [], scopes
        assert snap["items"] == [], scopes
        assert snap["decisions"] == [], scopes
        assert snap["board"]["archives"] == [], scopes

        assert streams.scan_repo_stale_evidence(repo, viewer=v, epic_mod=epic_mod) == [], scopes

        cov = knowledge.compute_provenance_coverage(repo, viewer=v)
        assert cov["outputs_total"] == 0, scopes
        assert cov["by_kind"]["card"]["total"] == 0, scopes
        assert cov["by_kind"]["decision"]["total"] == 0, scopes

    st_arc, body_arc = _http_get_json(repo, "/api/board/archive", "public,repo_private,local_private")
    assert st_arc == 200
    assert arc_id not in json.dumps(body_arc)

    # Restore valid sidecar, then break storage.mounts -> also fail closed across ALL viewers including local_private.
    sc_path.write_text(json.dumps({"version": 1, "scopes": {}}), encoding="utf-8")
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    cfg["storage"]["mounts"]["bad_mount"] = {
        "backend": "git_plain",
        "root": "specs/EPIC_001_PUB",
        "default_scope": "bad scope!!",
    }
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")

    v_lp = _viewer(["public", "repo_private", "local_private"])
    assert streams.collect_private_board_scope(repo, viewer=v_lp)["fail_closed"] is True
    snap_bad = streams.collect_repo_snapshot(repo, viewer=v_lp, epic_mod=epic_mod)
    assert snap_bad["epics"] == []
    assert snap_bad["board"]["archives"] == []
    assert streams.scan_repo_stale_evidence(repo, viewer=v_lp, epic_mod=epic_mod) == []
    cov_bad = knowledge.compute_provenance_coverage(repo, viewer=v_lp)
    assert cov_bad["outputs_total"] == 0
    assert cov_bad["by_kind"]["card"]["total"] == 0
    assert cov_bad["by_kind"]["decision"]["total"] == 0
