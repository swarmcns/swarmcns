"""Regression tests for Verifier Round-22 finding P1-R22-2 (streams.py & knowledge.py)."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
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


def test_p1_r22_2_bulleted_scalar_continuations_and_unindented_prose_guard(tmp_path: Path) -> None:
    """Bulleted indented scalars extract cleanly, and unindented prose/headings after empty fields stay ignored."""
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
        + "\n## D-20261219-40 — Bulleted Mount Scope Continuation\n\n"
        "- **Date/Time (ET):** 2026-12-19 11:40 AM ET\n"
        "- **By:** reviewer\n"
        "- **Scope ID:**\n"
        "  - mount:vault\n"
        "- **Decision:** DEC_BUL_SCOPE_MNT_40\n"
        "\n## D-20261219-41 — Bulleted Stream Continuation\n\n"
        "- **Date/Time (ET):** 2026-12-19 11:41 AM ET\n"
        "- **By:** reviewer\n"
        "- **Stream:**\n"
        "  - local-stream\n"
        "- **Decision:** DEC_BUL_STREAM_LP_41\n"
        "\n## D-20261219-44 — Bulleted Department Continuation\n\n"
        "- **Date/Time (ET):** 2026-12-19 11:41 AM ET\n"
        "- **By:** reviewer\n"
        "- **Department:**\n"
        "  - finance\n"
        "- **Decision:** DEC_BUL_DEPT_LP_44\n"
        "\n## D-20261219-45 — Bulleted Is Private Continuation\n\n"
        "- **Date/Time (ET):** 2026-12-19 11:41 AM ET\n"
        "- **By:** reviewer\n"
        "- **Is Private:**\n"
        "  - true\n"
        "- **Decision:** DEC_BUL_ISPRIV_LP_45\n"
        "\n## D-20261219-46 — Asterisk Bulleted Backtick Mount Scope\n\n"
        "- **Date/Time (ET):** 2026-12-19 11:41 AM ET\n"
        "- **By:** reviewer\n"
        "- **Scope ID:**\n"
        "  * `mount:vault`\n"
        "- **Decision:** DEC_AST_SCOPE_MNT_46\n"
        "\n## D-20261219-47 — Bulleted Visibility Continuation\n\n"
        "- **Date/Time (ET):** 2026-12-19 11:41 AM ET\n"
        "- **By:** reviewer\n"
        "- **Visibility:**\n"
        "  - local_private\n"
        "- **Decision:** DEC_BUL_VIS_LP_47\n"
        "\n## D-20261219-42 — Empty Tags Followed By Unindented Prose\n\n"
        "- **Date/Time (ET):** 2026-12-19 11:42 AM ET\n"
        "- **By:** reviewer\n"
        "- **Tags:**\n"
        "This prose mentions secret-tag without indentation and must NOT hide the decision.\n"
        "- **Decision:** DEC_PUB_EMPTY_TAGS_42\n"
        "\n## D-20261219-43 — Empty Scope ID Followed By Unindented Prose\n\n"
        "- **Date/Time (ET):** 2026-12-19 11:43 AM ET\n"
        "- **By:** reviewer\n"
        "- **Scope ID:**\n"
        "General public rationale mentioning mount:vault without indentation.\n"
        "- **Decision:** DEC_PUB_EMPTY_SCOPE_43\n"
        "\n## D-20261219-48 — Empty Scope ID Followed By Indented Heading\n\n"
        "- **Date/Time (ET):** 2026-12-19 11:44 AM ET\n"
        "- **By:** reviewer\n"
        "- **Scope ID:**\n"
        "  ### Notes\n"
        "- **Decision:** DEC_PUB_EMPTY_SCOPE_HEADING_48\n",
        encoding="utf-8",
    )

    mnt_ids = ("D-20261219-40", "D-20261219-46")
    lp_ids = ("D-20261219-41", "D-20261219-44", "D-20261219-45", "D-20261219-47")
    pub_ids = ("D-20261219-42", "D-20261219-43", "D-20261219-48")
    all_secret_tokens = (
        *mnt_ids,
        *lp_ids,
        "DEC_BUL_SCOPE_MNT_40",
        "DEC_BUL_STREAM_LP_41",
        "DEC_BUL_DEPT_LP_44",
        "DEC_BUL_ISPRIV_LP_45",
        "DEC_AST_SCOPE_MNT_46",
        "DEC_BUL_VIS_LP_47",
    )

    # 1. streams.collect_repo_snapshot & GET /api/snapshot.json
    dump_pub = json.dumps(
        streams.collect_repo_snapshot(
            repo,
            viewer=cns_storage.ViewerContext.public_only(),
            epic_mod=epic_mod,
        )
    )
    for pid in pub_ids:
        assert pid in dump_pub, pid
    for tok in all_secret_tokens:
        assert tok not in dump_pub, tok

    dump_http_pub = json.dumps(_snap_json(repo, "public"))
    for pid in pub_ids:
        assert pid in dump_http_pub, pid
    for tok in all_secret_tokens:
        assert tok not in dump_http_pub, tok

    dump_snap_lp = json.dumps(_snap_json(repo, "public,repo_private,local_private"))
    for pid in pub_ids:
        assert pid in dump_snap_lp, pid
    for lid in lp_ids:
        assert lid in dump_snap_lp, lid
    for mid in mnt_ids:
        assert mid not in dump_snap_lp, mid

    dump_snap_mnt = json.dumps(_snap_json(repo, "public,mount:vault"))
    for pid in pub_ids:
        assert pid in dump_snap_mnt, pid
    for mid in mnt_ids:
        assert mid in dump_snap_mnt, mid
    for lid in lp_ids:
        assert lid not in dump_snap_mnt, lid

    # 2. knowledge.compute_provenance_coverage
    dump_cov_pub = json.dumps(
        knowledge.compute_provenance_coverage(repo, viewer=cns_storage.ViewerContext.public_only())
    )
    for pid in pub_ids:
        assert pid in dump_cov_pub, pid
    for tok in all_secret_tokens:
        assert tok not in dump_cov_pub, tok

    dump_cov_lp = json.dumps(
        knowledge.compute_provenance_coverage(
            repo,
            viewer=_viewer(["public", "repo_private", "local_private"]),
        )
    )
    for pid in pub_ids:
        assert pid in dump_cov_lp, pid
    for lid in lp_ids:
        assert lid in dump_cov_lp, lid
    for mid in mnt_ids:
        assert mid not in dump_cov_lp, mid

    dump_cov_mnt = json.dumps(
        knowledge.compute_provenance_coverage(
            repo,
            viewer=_viewer(["public", "mount:vault"]),
        )
    )
    for pid in pub_ids:
        assert pid in dump_cov_mnt, pid
    for mid in mnt_ids:
        assert mid in dump_cov_mnt, mid
    for lid in lp_ids:
        assert lid not in dump_cov_mnt, lid


def test_p1_r22_2_duplicate_decision_fields_monotonic(tmp_path: Path) -> None:
    """Duplicate Stream/Department/Scope ID/Visibility lines combine monotonically regardless of order."""
    repo = _make_mount_only_repo(tmp_path, with_absent_epic_md=False)

    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    priv = cfg.setdefault("privacy", {})
    priv["force_private_streams"] = ["local-stream"]
    priv["private_departments"] = ["finance"]
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")

    pub_dec = repo / "specs" / "EPIC_001_PUB" / "_cns" / "DECISIONS.md"
    pub_dec.write_text(
        pub_dec.read_text(encoding="utf-8")
        + "\n## D-20261219-45 — Duplicate Stream Weak Then Strong\n\n"
        "- **Date/Time (ET):** 2026-12-19 11:45 AM ET\n"
        "- **By:** reviewer\n"
        "- **Stream:** public-stream\n"
        "- **Stream:**\n"
        "  - local-stream\n"
        "- **Decision:** DEC_DUP_STREAM_45\n"
        "\n## D-20261219-46 — Duplicate Department Weak Then Strong\n\n"
        "- **Date/Time (ET):** 2026-12-19 11:46 AM ET\n"
        "- **By:** reviewer\n"
        "- **Department:** engineering\n"
        "- **Department:** finance\n"
        "- **Decision:** DEC_DUP_DEPT_46\n"
        "\n## D-20261219-47 — Duplicate Scope ID Weak Then Mount\n\n"
        "- **Date/Time (ET):** 2026-12-19 11:47 AM ET\n"
        "- **By:** reviewer\n"
        "- **Scope ID:** public\n"
        "- **Scope ID:**\n"
        "  - mount:vault\n"
        "- **Decision:** DEC_DUP_SCOPE_47\n"
        "\n## D-20261219-48 — Duplicate Visibility Weak Then Strict\n\n"
        "- **Date/Time (ET):** 2026-12-19 11:48 AM ET\n"
        "- **By:** reviewer\n"
        "- **Visibility:** public\n"
        "- **Visibility:** local_private\n"
        "- **Decision:** DEC_DUP_VIS_48\n"
        "\n## D-20261219-49 — Duplicate Conflicting Mounts Clamp To Scope Conflict\n\n"
        "- **Date/Time (ET):** 2026-12-19 11:49 AM ET\n"
        "- **By:** reviewer\n"
        "- **Scope ID:** mount:vault\n"
        "- **Scope ID:** mount:vault_b\n"
        "- **Decision:** DEC_DUP_CONFLICT_49\n",
        encoding="utf-8",
    )

    lp_ids = ("D-20261219-45", "D-20261219-46", "D-20261219-48")
    mnt_ids = ("D-20261219-47",)
    conflict_ids = ("D-20261219-49",)

    # Unit check on fallback (dec.text == "") with bulleted scalar continuation.
    fake_dec = SimpleNamespace(text="", fields={"Scope ID": "  - mount:vault", "Stream": "  - local-stream"}, full={})
    for mod in (streams, knowledge):
        meta = mod._extract_decision_meta(fake_dec)
        assert meta["scope_id"] == "mount:vault"
        assert meta["stream"] == "local-stream"
        assert meta["streams"] == ["local-stream"]

    # Snapshot & coverage checks across viewers.
    dump_snap_pub = json.dumps(_snap_json(repo, "public"))
    dump_cov_pub = json.dumps(
        knowledge.compute_provenance_coverage(repo, viewer=cns_storage.ViewerContext.public_only())
    )
    for did in (*lp_ids, *mnt_ids, *conflict_ids):
        assert did not in dump_snap_pub, did
        assert did not in dump_cov_pub, did

    dump_snap_lp = json.dumps(_snap_json(repo, "public,repo_private,local_private"))
    dump_cov_lp = json.dumps(
        knowledge.compute_provenance_coverage(repo, viewer=_viewer(["public", "repo_private", "local_private"]))
    )
    for did in lp_ids:
        assert did in dump_snap_lp, did
        assert did in dump_cov_lp, did
    for did in (*mnt_ids, *conflict_ids):
        assert did not in dump_snap_lp, did
        assert did not in dump_cov_lp, did

    dump_snap_mnt = json.dumps(_snap_json(repo, "public,mount:vault"))
    dump_cov_mnt = json.dumps(
        knowledge.compute_provenance_coverage(repo, viewer=_viewer(["public", "mount:vault"]))
    )
    for did in mnt_ids:
        assert did in dump_snap_mnt, did
        assert did in dump_cov_mnt, did
    for did in (*lp_ids, *conflict_ids):
        assert did not in dump_snap_mnt, did
        assert did not in dump_cov_mnt, did

    dump_snap_all = json.dumps(_snap_json(repo, "public,repo_private,local_private,mount:vault,mount:vault_b"))
    dump_cov_all = json.dumps(
        knowledge.compute_provenance_coverage(
            repo,
            viewer=_viewer(["public", "repo_private", "local_private", "mount:vault", "mount:vault_b"]),
        )
    )
    for did in conflict_ids:
        assert did not in dump_snap_all, did
        assert did not in dump_cov_all, did


def test_p1_r22_2_nested_and_configured_stream_bare_dir_sidecars_board_isolated(tmp_path: Path) -> None:
    """Nested specs/ and configured-stream bare directory sidecars isolate board messages outside mount:vault."""
    repo = _make_mount_only_repo(tmp_path, with_absent_epic_md=False)

    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    cfg["streams"] = [
        {"id": "pub_specs", "kind": "epics_dir", "paths": ["specs"]},
        {"id": "vault_stream", "kind": "epics_dir", "paths": ["streams/vault"]},
        {"id": "vault_list", "kind": "epics_list", "paths": ["custom/LIST_VAULT_01"]},
        {"id": "vault_inbox", "kind": "triage_inbox", "path": "inbox_root"},
    ]
    cfg["storage"]["mounts"]["vault_extra"] = {
        "backend": "git_plain",
        "root": "mounted_streams",
        "default_scope": "mount:vault",
    }
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")

    _write_sidecar(
        repo,
        ".cns-local",
        {
            "specs/INCOMPLETE/IN-PROCESS/042_K7X_VAULT": "mount:vault",
            "streams/vault/VAULT_STREAM_01": "mount:vault",
            "streams/vault": "mount:vault",
            "custom/LIST_VAULT_01/": "mount:vault",
            "inbox_root/INBOX_VAULT_01": "mount:vault",
            "mounted_streams/MNT_DIR_01": "mount:vault",
        },
    )

    cns_board.post_message(
        repo,
        from_agent="pub-agent",
        message="PUB_BOARD_OK_220",
        epic="EPIC_001_PUB",
        card="S1-PUB",
        allow_offline=True,
    )
    cases = (
        ("042_K7X_VAULT", "specs/INCOMPLETE/IN-PROCESS/042_K7X_VAULT", "NESTED_SPEC_SECRET_221"),
        ("VAULT_STREAM_01", "streams/vault/VAULT_STREAM_01", "STREAM_DIR_SECRET_222"),
        ("LIST_VAULT_01", "custom/LIST_VAULT_01", "LIST_DIR_SECRET_223"),
        ("INBOX_VAULT_01", "inbox_root/INBOX_VAULT_01", "INBOX_DIR_SECRET_224"),
        ("MNT_DIR_01", "mounted_streams/MNT_DIR_01", "MNT_DIR_SECRET_225"),
    )
    for ep_tok, _rel, msg in cases:
        cns_board.post_message(
            repo,
            from_agent="vault-agent",
            message=msg,
            epic=ep_tok,
            allow_offline=True,
        )

    for scopes in (["public"], ["public", "repo_private", "local_private"]):
        sc = streams.collect_private_board_scope(repo, viewer=_viewer(scopes))
        assert "EPIC_001_PUB" not in sc["priv_epic_names"], scopes
        # Umbrella container dir name itself should not pollute priv_epic_names.
        assert "vault" not in sc["priv_epic_names"], scopes
        for ep_tok, rel_p, _msg in cases:
            assert ep_tok in sc["priv_epic_names"], (scopes, ep_tok)
            assert rel_p in sc["priv_rel_paths"], (scopes, rel_p)

    secrets = tuple(msg for _ep, _rel, msg in cases)
    for hdr in ("public", "public,repo_private,local_private"):
        dump = json.dumps(_snap_json(repo, hdr))
        assert "PUB_BOARD_OK_220" in dump, hdr
        for tok in secrets:
            assert tok not in dump, (hdr, tok)
        st, body = _http_get_json(repo, "/api/board/search?q=SECRET", hdr)
        assert st == 200
        hit_dump = json.dumps(body)
        for tok in secrets:
            assert tok not in hit_dump, (hdr, tok)

    dump_mnt = json.dumps(_snap_json(repo, "public,mount:vault"))
    assert "PUB_BOARD_OK_220" in dump_mnt
    for tok in secrets:
        assert tok in dump_mnt, tok
