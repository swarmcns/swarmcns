"""Regression tests for Round-34 finding P1-R34-1 (isolated stream scope floors)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
TESTS_DIR = ROOT / "tests"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

import cns_autopilot_kernel  # noqa: E402
import cns_backlog  # noqa: E402
import cns_blueprints  # noqa: E402
import cns_privacy  # noqa: E402
import cns_recall  # noqa: E402
import cns_replay  # noqa: E402
import cns_site  # noqa: E402
import cns_storage as cs  # noqa: E402
import cns_storage_git  # noqa: E402
import epic  # noqa: E402


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _make_iso_repo(
    base: Path,
    *,
    stream_extra_yaml: str = "",
    stream_visibility: str = "mount:vault",
    epic_extra_fm: str = "",
    include_notes_stream: bool = True,
    notes_extra_fm: str = "",
    card_token: str = "CARD_VAULT_TOK_R34A",
    spec_token: str = "SPEC_VAULT_TOK_R34A",
    ledger_token: str = "LEDGER_VAULT_TOK_R34A",
) -> tuple[Path, Path, Path, Path, Path]:
    repo = base / "repo"
    notes_block = ""
    if include_notes_stream:
        notes_block = (
            "  - id: vault_notes\n"
            "    kind: markdown_dir\n"
            "    path: notes/vault\n"
            f"    visibility: {stream_visibility}\n"
            f"{stream_extra_yaml}"
        )
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "privacy:\n"
            "  repo_posture: public\n"
            "streams:\n"
            "  - id: vault_stream\n"
            "    path: specs/EPIC_030_STI\n"
            f"    visibility: {stream_visibility}\n"
            f"{stream_extra_yaml}"
            f"{notes_block}"
        ),
    )
    ep_dir = repo / "specs" / "EPIC_030_STI"
    _write(
        ep_dir / "_cns" / "EPIC.md",
        (
            "---\n"
            "id: EPIC_030_STI\n"
            "title: Secret Vault Epic\n"
            "status: active\n"
            f"{epic_extra_fm}"
            "---\n"
            "# EPIC_030_STI\n"
        ),
    )
    card_path = _write(
        ep_dir / "_cns" / "work" / "S1-STI.md",
        (
            "---\n"
            "id: S1-STI\n"
            "title: S1-STI Vault Card\n"
            "status: ready\n"
            "priority: P1\n"
            "size: XS\n"
            "lane: backend\n"
            "---\n"
            f"# S1-STI\n\n{card_token}\n\n"
            "## Acceptance criteria\n"
            "- [ ] Keep isolated stream floor intact.\n"
        ),
    )
    spec_path = _write(
        ep_dir / "030_000_STI_MASTER.md",
        (
            "---\n"
            "title: Vault Master Spec\n"
            "status: active\n"
            f"{epic_extra_fm}"
            "---\n"
            f"# Vault Master Spec\n\n{spec_token}\n"
        ),
    )
    ledger_path = _write(
        repo / "notes" / "vault" / "LEDGER.md",
        (
            "---\n"
            "title: Vault Notes Ledger\n"
            f"{notes_extra_fm}"
            "---\n"
            f"# Vault Ledger\n\n{ledger_token}\n"
        ),
    )
    return repo, ep_dir, card_path, spec_path, ledger_path


def _collect_recall_hits(result: dict) -> list[tuple[str | None, str | None]]:
    return [
        (h.get("doc_id"), h.get("scope_id"))
        for grp in (result.get("groups") or {}).values()
        for h in grp
    ]


def test_r34_1_part1_recall_isolated_epic_spec_and_markdown_dir(tmp_path: Path) -> None:
    """Part 1: cns_recall enforces isolated stream floors on epics, specs, and markdown_dir ledgers."""
    repo, _ep_dir, _card_p, _spec_p, _ledger_p = _make_iso_repo(
        tmp_path,
        epic_extra_fm="visibility: public\n",
        notes_extra_fm="visibility: public\n",
    )
    v_pub = cs.ViewerContext.public_only()
    v_cli = cs.ViewerContext.local_cli()
    v_vault = cs.ViewerContext(viewer_id="vault", visible=frozenset({"public", "mount:vault"}))

    # 1. list_epics_index hides isolated epic from public_only and local_cli, serves to mount:vault
    ep_pub = cns_recall.list_epics_index(repo, viewer=v_pub, refresh=True)
    ep_cli = cns_recall.list_epics_index(repo, viewer=v_cli, refresh=False)
    ep_vault = cns_recall.list_epics_index(repo, viewer=v_vault, refresh=False)
    assert ep_pub["epics"] == []
    assert ep_cli["epics"] == []
    assert [
        (e["epic_dir"], e["scope_id"], e["title"]) for e in ep_vault["epics"]
    ] == [("specs/EPIC_030_STI", "mount:vault", "Secret Vault Epic")]

    # Even if epic_index row is poisoned as 'public', live resolver still hides it on refresh=False
    import sqlite3

    idx_db = repo / ".cns-local" / "recall.sqlite"
    if not idx_db.is_file():
        idx_db = next((repo / ".cns-local").glob("*.sqlite"))
    con = sqlite3.connect(str(idx_db))
    con.execute("UPDATE epic_index SET scope_id='public', is_private=0 WHERE epic_dir='specs/EPIC_030_STI'")
    con.commit()
    con.close()
    assert cns_recall.list_epics_index(repo, viewer=v_pub, refresh=False)["epics"] == []
    assert cns_recall.list_epics_index(repo, viewer=v_cli, refresh=False)["epics"] == []

    # 2. Epic spec hides from public_only and local_cli, serves as mount:vault
    spec_pub = cns_recall.query_recall(repo, "SPEC_VAULT_TOK_R34A", viewer=v_pub, refresh=True)
    spec_cli = cns_recall.query_recall(repo, "SPEC_VAULT_TOK_R34A", viewer=v_cli, refresh=False)
    spec_vault = cns_recall.query_recall(repo, "SPEC_VAULT_TOK_R34A", viewer=v_vault, refresh=False)
    assert _collect_recall_hits(spec_pub) == []
    assert _collect_recall_hits(spec_cli) == []
    assert ("spec:specs/EPIC_030_STI/030_000_STI_MASTER.md", "mount:vault") in _collect_recall_hits(spec_vault)

    # 3. markdown_dir ledger hides from public_only and local_cli, serves as mount:vault
    led_pub = cns_recall.query_recall(repo, "LEDGER_VAULT_TOK_R34A", viewer=v_pub, refresh=False)
    led_cli = cns_recall.query_recall(repo, "LEDGER_VAULT_TOK_R34A", viewer=v_cli, refresh=False)
    led_vault = cns_recall.query_recall(repo, "LEDGER_VAULT_TOK_R34A", viewer=v_vault, refresh=False)
    assert _collect_recall_hits(led_pub) == []
    assert _collect_recall_hits(led_cli) == []
    assert ("ledger:notes/vault/LEDGER.md", "mount:vault") in _collect_recall_hits(led_vault)

    # 4. _SidecarNarrowingStoreWrapper narrows stream keys directly
    inner = cns_storage_git.GitPlainStore(repo_root=repo)
    wrapper = cns_recall._SidecarNarrowingStoreWrapper(
        inner,
        repo_root=repo,
        mount_root_path=repo,
        scope_map={},
        sidecar_ok=True,
    )
    ref_led = cs.ObjRef(backend="git_plain", mount="default", logical_key="notes/vault/LEDGER.md")
    assert isinstance(wrapper.read(ref_led, viewer=v_cli), cs.Locked)
    rd_v = wrapper.read(ref_led, viewer=v_vault)
    assert isinstance(rd_v, cs.Readable) and rd_v.scope_id == "mount:vault"


@pytest.mark.parametrize(
    "extra_yaml",
    [
        "    scope_id: mount:other\n",
        "    private: true\n",
    ],
)
def test_r34_1_part1_recall_conflicting_stream_never_leaks(tmp_path: Path, extra_yaml: str) -> None:
    """Part 1: conflicting isolated streams never leak to public_only, local_cli, or either isolated viewer."""
    repo, _ep_dir, _card_p, _spec_p, _ledger_p = _make_iso_repo(
        tmp_path,
        stream_extra_yaml=extra_yaml,
        card_token="CONFLICT_STREAM_TOK_R34A",
        spec_token="CONFLICT_SPEC_TOK_R34A",
        ledger_token="CONFLICT_LEDGER_TOK_R34A",
    )
    v_pub = cs.ViewerContext.public_only()
    v_cli = cs.ViewerContext.local_cli()
    v_vault = cs.ViewerContext(viewer_id="vault", visible=frozenset({"public", "mount:vault"}))
    v_other = cs.ViewerContext(viewer_id="other", visible=frozenset({"public", "mount:other"}))

    for tok in ("CONFLICT_STREAM_TOK_R34A", "CONFLICT_SPEC_TOK_R34A", "CONFLICT_LEDGER_TOK_R34A"):
        for v in (v_pub, v_cli, v_vault, v_other):
            res = cns_recall.query_recall(repo, tok, viewer=v, exclude_private=True, refresh=True)
            assert _collect_recall_hits(res) == [], (tok, v.viewer_id, res)
            res_inc = cns_recall.query_recall(repo, tok, viewer=v, exclude_private=False, refresh=False)
            assert _collect_recall_hits(res_inc) == [], (tok, v.viewer_id, res_inc)

    for v in (v_pub, v_cli, v_vault, v_other):
        assert cns_recall.list_epics_index(repo, viewer=v, refresh=False)["epics"] == []

    # _SidecarNarrowingStoreWrapper blocks conflicting stream even for local_cli
    inner = cns_storage_git.GitPlainStore(repo_root=repo)
    wrapper = cns_recall._SidecarNarrowingStoreWrapper(
        inner,
        repo_root=repo,
        mount_root_path=repo,
        scope_map={},
        sidecar_ok=True,
    )
    ref_card = cs.ObjRef(
        backend="git_plain", mount="default", logical_key="specs/EPIC_030_STI/_cns/work/S1-STI.md"
    )
    assert isinstance(wrapper.read(ref_card, viewer=v_cli), cs.Locked)
    assert isinstance(wrapper.read(ref_card, viewer=v_vault), cs.Locked)
    assert isinstance(wrapper.read(ref_card, viewer=v_other), cs.Locked)


def test_r34_1_part2_cns_site_isolated_stream_and_no_epic_widening(tmp_path: Path) -> None:
    """Part 2: cns_site._is_path_in_private_scope and _resolve_epic_stream_scope preserve mount:vault."""
    repo, ep_dir, _card_p, spec_p, ledger_p = _make_iso_repo(
        tmp_path,
        epic_extra_fm="visibility: public\n",
        notes_extra_fm="visibility: public\n",
    )
    v_pub = cs.ViewerContext.public_only()
    v_cli = cs.ViewerContext.local_cli()
    v_vault = cs.ViewerContext(viewer_id="vault", visible=frozenset({"public", "mount:vault"}))

    assert cns_site._resolve_epic_stream_scope(repo, ep_dir, {"visibility": "public"}) == (
        False,
        "mount:vault",
    )

    # Test real _is_path_in_private_scope inside create_live_server closure via in-memory socket
    import io

    def _invoke_get(srv, target: str) -> tuple[int, str]:
        buf = io.BytesIO()

        class _FakeSocket:
            def makefile(self, mode: str, *_a, **_kw):
                if "r" in mode:
                    raw = f"GET {target} HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
                    return io.BytesIO(raw.encode("utf-8"))
                return buf

            def sendall(self, data: bytes) -> None:
                buf.write(data)

            def close(self) -> None:
                pass

        srv.RequestHandlerClass(_FakeSocket(), ("127.0.0.1", 12345), srv)
        head_bytes, _, body = buf.getvalue().partition(b"\r\n\r\n")
        status = int(head_bytes.decode("latin1").split("\r\n")[0].split()[1])
        return status, body.decode("utf-8", errors="replace")

    for label, eff_viewer, expect_visible in (
        ("public_only", v_pub, False),
        ("local_cli", v_cli, False),
        ("vault", v_vault, True),
    ):
        srv = cns_site.create_live_server(repo, port=0, viewer=eff_viewer)
        try:
            for rel, tok in (
                ("specs/EPIC_030_STI/030_000_STI_MASTER.md", "SPEC_VAULT_TOK_R34A"),
                ("notes/vault/LEDGER.md", "LEDGER_VAULT_TOK_R34A"),
            ):
                status, body = _invoke_get(srv, f"/api/doc?path={rel}")
                if expect_visible:
                    assert status == 200 and tok in body, (label, rel, status, body)
                else:
                    assert status in (403, 404) and tok not in body, (label, rel, status, body)
        finally:
            srv.server_close()

    import inspect

    site_src = inspect.getsource(cns_site.create_live_server)
    assert "st_scope = _effective_stream_entry_scope(st_entry)" in site_src
    assert "doc_eff_scope = _site_storage_git._clamp_boundary_scope(doc_eff_scope, st_scope)" in site_src
    assert cns_site._effective_stream_entry_scope({"visibility": "mount:vault"}) == "mount:vault"
    assert cns_site._effective_stream_entry_scope(
        {"visibility": "mount:vault", "scope_id": "mount:other"}
    ) == cns_storage_git._SCOPE_CONFLICT
    assert cns_site._effective_stream_entry_scope(
        {"visibility": "mount:vault", "private": True}
    ) == cns_storage_git._SCOPE_CONFLICT
    assert cns_site._clamp_meta_explicit_scope(
        {"visibility": "mount:vault", "scope_id": "mount:vault"}
    ) == "mount:vault"
    assert cns_site._clamp_meta_explicit_scope(
        {"visibility": "mount:alpha", "scope_id": "mount:beta"}
    ) == cns_storage_git._SCOPE_CONFLICT

    # Conflicting stream fails closed to _SCOPE_CONFLICT in _resolve_epic_stream_scope
    repo_c, ep_c, _, _, _ = _make_iso_repo(
        tmp_path / "conflict",
        stream_extra_yaml="    scope_id: mount:other\n",
    )
    assert cns_site._resolve_epic_stream_scope(repo_c, ep_c, {"visibility": "public"}) == (
        True,
        cns_storage_git._SCOPE_CONFLICT,
    )


def test_r34_1_part3_epic_and_blueprints_stream_floor_and_store_write(tmp_path: Path) -> None:
    """Part 3: epic._stream_entry_scope_floor & _default_scope_for_store_write preserve isolated scopes."""
    csg = cns_storage_git
    assert epic._stream_entry_scope_floor(
        {"visibility": "mount:vault", "_normalized_visibility": "mount:vault", "private": False},
        cs_mod=cs,
        csg_mod=csg,
    ) == "mount:vault"
    assert epic._stream_entry_scope_floor(
        {"visibility": "tenant:org:team", "private": False},
        cs_mod=cs,
        csg_mod=csg,
    ) == "tenant:org:team"
    assert epic._stream_entry_scope_floor(
        {"visibility": "mount:vault", "scope_id": "mount:other", "private": False},
        cs_mod=cs,
        csg_mod=csg,
    ) == csg._SCOPE_CONFLICT
    assert epic._stream_entry_scope_floor(
        {"visibility": "mount:vault", "private": True},
        cs_mod=cs,
        csg_mod=csg,
    ) == csg._SCOPE_CONFLICT

    repo, _ep_dir, _card_p, _spec_p, _ledger_p = _make_iso_repo(
        tmp_path,
        epic_extra_fm="visibility: public\n",
    )
    assert epic._default_scope_for_store_write("notes/vault/NEW.md", repo_root=repo) == "mount:vault"
    assert epic._default_scope_for_store_write("specs/EPIC_030_STI/_cns/EPIC.md", repo_root=repo) == "mount:vault"

    repo_c, _, _, _, _ = _make_iso_repo(
        tmp_path / "conflict",
        stream_extra_yaml="    scope_id: mount:other\n",
    )
    with pytest.raises(cs.ScopeViolationError):
        epic._default_scope_for_store_write("notes/vault/NEW.md", repo_root=repo_c)
    with pytest.raises(cs.ScopeViolationError):
        epic._default_scope_for_store_write("specs/EPIC_030_STI/_cns/EPIC.md", repo_root=repo_c)

    # Verify non-POSIX stream loader in epic.py and cns_blueprints.py checks _is_isolated_visibility
    import inspect

    epic_src = inspect.getsource(epic._infer_epic_and_stream_scope_floor)
    bp_src = inspect.getsource(cns_blueprints._derive_epic_effective_scope)
    assert "_is_isolated_visibility" in epic_src
    assert "_is_isolated_visibility" in bp_src


def test_r34_1_part4_backlog_replay_and_autopilot_kernel_no_epic_widening(tmp_path: Path) -> None:
    """Part 4: EPIC.md visibility: public never widens an isolated mount:vault stream."""
    repo, ep_dir, _card_p, _spec_p, _ledger_p = _make_iso_repo(
        tmp_path,
        epic_extra_fm="visibility: public\n",
    )
    ep_obj = epic.Epic(ep_dir)

    # 1. cns_backlog._resolve_epic_effective_scope preserves mount:vault
    assert cns_backlog._resolve_epic_effective_scope(
        ep_obj,
        {"visibility": "public"},
        repo_root=repo,
    ) == (False, "mount:vault")

    # cns_backlog audit excludes isolated stream from public_only & local_cli even with visibility: public
    v_pub = cs.ViewerContext.public_only()
    v_cli = cs.ViewerContext.local_cli()
    v_vault = cs.ViewerContext(viewer_id="vault", visible=frozenset({"public", "mount:vault"}))
    aud_pub = cns_backlog.audit_backlog_reconciliation(repo, viewer=v_pub)
    aud_cli = cns_backlog.audit_backlog_reconciliation(repo, viewer=v_cli)
    aud_vault = cns_backlog.audit_backlog_reconciliation(repo, viewer=v_vault)
    assert "EPIC_030_STI" not in json.dumps(aud_pub)
    assert "EPIC_030_STI" not in json.dumps(aud_cli)
    assert isinstance(aud_vault, dict)

    # Non-specs isolated stream directory is skipped by _discover_epics_and_streams_for_audit when exclude_private=True
    ext_ep = repo / "vault_epics" / "EPIC_031_VLT"
    _write(
        ext_ep / "_cns" / "EPIC.md",
        "---\nid: EPIC_031_VLT\ntitle: External Vault Epic\nstatus: active\nvisibility: public\n---\n",
    )
    (ext_ep / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    ext_streams = [
        {"id": "ext_vault", "path": "vault_epics", "visibility": "mount:vault", "_normalized_visibility": "mount:vault", "private": False}
    ]
    eps_ext_pub = cns_backlog._discover_epics_and_streams_for_audit(
        repo,
        epic,
        configured_streams=ext_streams,
        exclude_private=True,
    )
    assert all(e.root.resolve() != ext_ep.resolve() for e in eps_ext_pub)
    eps_ext_inc = cns_backlog._discover_epics_and_streams_for_audit(
        repo,
        epic,
        configured_streams=ext_streams,
        exclude_private=False,
        skip_repo_private=False,
    )
    assert any(e.root.resolve() == ext_ep.resolve() for e in eps_ext_inc)

    # 2. cns_replay excludes isolated stream from public export bundle even with visibility: public
    bundle = cns_replay.compile_replay_bundle(
        repo,
        viewer=v_pub,
    )
    assert "EPIC_030_STI" not in json.dumps(bundle)
    assert "CARD_VAULT_TOK_R34A" not in json.dumps(bundle)

    # 3. cns_autopilot_kernel hides isolated stream epic from public_only & local_cli even with visibility: public
    ep_meta = {"visibility": "public"}
    cfg_streams = cns_privacy._load_all_configured_streams(repo)
    owning_st = cns_privacy._resolve_stream_for_epic(ep_dir, repo, cfg_streams)
    assert owning_st is not None and owning_st["_normalized_visibility"] == "mount:vault"
    import inspect

    ak_src = inspect.getsource(cns_autopilot_kernel)
    assert "st_is_iso = cns_privacy._is_isolated_visibility(st_vis)" in ak_src
    assert not v_pub.can_see("mount:vault")
    assert not v_cli.can_see("mount:vault")
    assert v_vault.can_see("mount:vault")
