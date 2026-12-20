"""Regression tests for Round-40 finding P2-R40-2 (cns_site mixed-case scope_id & _meta_flag_truthy)."""

from __future__ import annotations

import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_site  # noqa: E402
import cns_storage as cs  # noqa: E402
import cns_storage_git  # noqa: E402

_CONFLICT = cns_storage_git._SCOPE_CONFLICT


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _invoke_get(srv, target: str) -> tuple[int, str]:
    buf = io.BytesIO()

    class _FakeSocket:
        def makefile(self, mode: str, *args, **kwargs):
            if "r" in mode:
                return io.BytesIO(
                    f"GET {target} HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n".encode("ascii")
                )
            return buf

        def sendall(self, data: bytes) -> None:
            buf.write(data)

        def close(self) -> None:
            pass

    srv.RequestHandlerClass(_FakeSocket(), ("127.0.0.1", 50000), srv)
    raw = buf.getvalue().decode("utf-8", errors="replace")
    head, _, body = raw.partition("\r\n\r\n")
    status = int(head.splitlines()[0].split()[1])
    return status, body


def _v_rp() -> cs.ViewerContext:
    return cs.ViewerContext(viewer_id="rp", visible=frozenset({"public", "repo_private"}))


def _v_vault() -> cs.ViewerContext:
    return cs.ViewerContext(
        viewer_id="vault",
        visible=frozenset({"public", "repo_private", "mount:vault"}),
    )


def _v_super_vault() -> cs.ViewerContext:
    return cs.ViewerContext(
        viewer_id="super_vault",
        visible=frozenset(
            {"public", "repo_private", "local_private", "mount:vault", "mount:alpha", "mount:beta"}
        ),
    )


def _make_doc_repo(base: Path) -> Path:
    repo = base / "r40_d_doc_repo"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        "privacy:\n  repo_posture: public\n",
    )
    ep = repo / "specs" / "EPIC_033_PUB"
    _write(
        ep / "_cns" / "EPIC.md",
        "---\nid: EPIC_033_PUB\ntitle: Public Epic\nstatus: active\n---\n# EPIC_033_PUB\n",
    )
    _write(
        ep / "UPPER_PUB.md",
        "---\ntitle: Uppercase Public\nscope_id: PUBLIC\n---\nUPPER_PUB_BODY\n",
    )
    _write(
        ep / "MIXED_RP.md",
        "---\ntitle: Mixed Repo Private\nscope_id: Repo_Private\n---\nMIXED_RP_BODY\n",
    )
    _write(
        ep / "PRIV_STR_FALSE.md",
        (
            "---\n"
            "title: String False Private\n"
            "scope_id: public\n"
            'private: "false"\n'
            'is_private: "false"\n'
            'local_private: "false"\n'
            "---\n"
            "PRIV_STR_FALSE_BODY\n"
        ),
    )
    _write(
        ep / "LP_TRUE.md",
        "---\ntitle: Local Private True\nscope_id: public\nlocal_private: true\n---\nLP_TRUE_BODY\n",
    )
    _write(
        ep / "VAULT_LP_CONFLICT.md",
        "---\ntitle: Vault Plus Local Private\nscope_id: mount:vault\nlocal_private: true\n---\nVAULT_LP_SECRET\n",
    )
    _write(
        ep / "MIXED_VAULT.markdown",
        "---\ntitle: Mixed Case Vault\nscope_id: Mount:Vault\n---\nMIXED_VAULT_BODY\n",
    )
    _write(
        ep / "CONFLICT_SENTINEL.md",
        f"---\ntitle: Conflict Sentinel\nscope_id: {_CONFLICT}\n---\nCONFLICT_SENTINEL_SECRET\n",
    )
    return repo


def test_is_private_visibility_card_file_case_and_flags(tmp_path: Path) -> None:
    repo = _make_doc_repo(tmp_path)
    ep = repo / "specs" / "EPIC_033_PUB"
    fn = cns_site._is_private_visibility_card_file

    assert fn(ep / "UPPER_PUB.md", include_repo_private=False) is False
    assert fn(ep / "UPPER_PUB.md", include_repo_private=True) is False
    assert fn(ep / "MIXED_RP.md", include_repo_private=False) is False
    assert fn(ep / "MIXED_RP.md", include_repo_private=True) is True
    assert fn(ep / "PRIV_STR_FALSE.md", include_repo_private=False) is False
    assert fn(ep / "LP_TRUE.md", include_repo_private=False) is True
    assert fn(ep / "LP_TRUE.md", include_repo_private=True) is True
    assert fn(ep / "VAULT_LP_CONFLICT.md", include_repo_private=False) is True
    assert fn(ep / "MIXED_VAULT.markdown", include_repo_private=False) is True
    assert fn(ep / "CONFLICT_SENTINEL.md", include_repo_private=False) is True


def test_api_doc_mixed_case_scopes_and_local_private_flags(tmp_path: Path) -> None:
    repo = _make_doc_repo(tmp_path)
    viewers = [
        ("public_only", cs.ViewerContext.public_only()),
        ("v_rp", _v_rp()),
        ("v_vault", _v_vault()),
        ("local_cli", cs.ViewerContext.local_cli()),
        ("v_super_vault", _v_super_vault()),
    ]
    for label, viewer in viewers:
        srv = cns_site.create_live_server(repo, port=0, viewer=viewer)
        try:
            st_pub, body_pub = _invoke_get(srv, "/api/doc?path=specs/EPIC_033_PUB/UPPER_PUB.md")
            assert st_pub == 200, (label, st_pub, body_pub[:200])
            assert "UPPER_PUB_BODY" in body_pub

            st_rp, body_rp = _invoke_get(srv, "/api/doc?path=specs/EPIC_033_PUB/MIXED_RP.md")
            if label == "public_only":
                assert st_rp in (403, 404), (label, st_rp, body_rp[:200])
                assert "MIXED_RP_BODY" not in body_rp
            else:
                assert st_rp == 200, (label, st_rp, body_rp[:200])
                assert "MIXED_RP_BODY" in body_rp

            st_false, body_false = _invoke_get(srv, "/api/doc?path=specs/EPIC_033_PUB/PRIV_STR_FALSE.md")
            assert st_false == 200, (label, st_false, body_false[:200])
            assert "PRIV_STR_FALSE_BODY" in body_false

            st_lp, body_lp = _invoke_get(srv, "/api/doc?path=specs/EPIC_033_PUB/LP_TRUE.md")
            if label in ("local_cli", "v_super_vault"):
                assert st_lp == 200, (label, st_lp, body_lp[:200])
                assert "LP_TRUE_BODY" in body_lp
            else:
                assert st_lp in (403, 404), (label, st_lp, body_lp[:200])
                assert "LP_TRUE_BODY" not in body_lp

            st_conf, body_conf = _invoke_get(srv, "/api/doc?path=specs/EPIC_033_PUB/VAULT_LP_CONFLICT.md")
            assert st_conf in (403, 404), (label, st_conf, body_conf[:200])
            assert "VAULT_LP_SECRET" not in body_conf

            st_mv, body_mv = _invoke_get(srv, "/api/doc?path=specs/EPIC_033_PUB/MIXED_VAULT.markdown")
            if label in ("v_vault", "v_super_vault"):
                assert st_mv == 200, (label, st_mv, body_mv[:200])
                assert "MIXED_VAULT_BODY" in body_mv
            else:
                assert st_mv in (403, 404), (label, st_mv, body_mv[:200])
                assert "MIXED_VAULT_BODY" not in body_mv

            st_cs, body_cs = _invoke_get(srv, "/api/doc?path=specs/EPIC_033_PUB/CONFLICT_SENTINEL.md")
            assert st_cs in (403, 404), (label, st_cs, body_cs[:200])
            assert "CONFLICT_SENTINEL_SECRET" not in body_cs
        finally:
            srv.server_close()


def test_is_autopilot_record_private_case_conflict_and_local_private() -> None:
    fn = cns_site._is_autopilot_record_private
    pub_v = cs.ViewerContext.public_only()
    rp_v = _v_rp()
    vault_v = _v_vault()
    cli_v = cs.ViewerContext.local_cli()
    super_v = _v_super_vault()

    assert fn({"scope_id": "PUBLIC"}, set(), [], set(), set(), viewer=pub_v) is False
    assert fn({"scope_id": "Repo_Private"}, set(), [], set(), set(), viewer=pub_v) is True
    assert fn({"scope_id": "Repo_Private"}, set(), [], set(), set(), viewer=rp_v) is False
    assert fn({"scope_id": "Mount:Vault"}, set(), [], set(), set(), viewer=vault_v) is False
    assert fn({"scope_id": "Mount:Vault"}, set(), [], set(), set(), viewer=cli_v) is True
    assert fn({"scope_id": _CONFLICT}, set(), [], set(), set(), viewer=cli_v) is True
    assert fn({"scope_id": _CONFLICT}, set(), [], set(), set(), viewer=super_v) is True
    assert fn({"local_private": True}, set(), [], set(), set(), viewer=vault_v) is True
    assert fn({"local_private": True}, set(), [], set(), set(), viewer=cli_v) is False
    assert fn({"local_private": "false"}, set(), [], set(), set(), viewer=pub_v) is False


def test_stream_entry_string_false_private_does_not_block_public_doc(tmp_path: Path, monkeypatch) -> None:
    repo = tmp_path / "r40_d_stream_false"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "privacy:\n"
            "  repo_posture: public\n"
            "streams:\n"
            "  - id: pub_str_false\n"
            "    kind: epics_dir\n"
            "    path: specs/PUB_ST\n"
            "    scope_id: PUBLIC\n"
        ),
    )
    doc = _write(
        repo / "specs" / "PUB_ST" / "EPIC_010_OK" / "NOTE.md",
        "---\ntitle: OK Note\nscope_id: PUBLIC\n---\nSTREAM_PUBLIC_OK\n",
    )
    # Isolate cns_site.is_non_public_st from pre-existing cns_privacy.py:1015/3422/4348 bool(s.get("private")) bugs.
    orig_load_scfg = cns_site.cns_config.load_streams_config

    def _raw_load_scfg(*args, **kwargs):
        cfg = dict(orig_load_scfg(*args, **kwargs))
        cfg["streams"] = [
            {
                "id": "pub_str_false",
                "kind": "epics_dir",
                "path": "specs/PUB_ST",
                "scope_id": "PUBLIC",
                "private": "false",
                "is_private": "false",
                "local_private": "false",
            }
        ]
        return cfg

    monkeypatch.setattr(cns_site.cns_config, "load_streams_config", _raw_load_scfg)
    srv = cns_site.create_live_server(repo, port=0, viewer=cs.ViewerContext.public_only())
    try:
        st, body = _invoke_get(srv, "/api/doc?path=specs/PUB_ST/EPIC_010_OK/NOTE.md")
    finally:
        srv.server_close()
    assert doc.is_file()
    assert st == 200, (st, body[:200])
    assert "STREAM_PUBLIC_OK" in body
