"""Regression tests for S2-03 Remediation Slice 3:
CLI, Streams, Proof, Preflight, Privacy & Doctor fixes.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
for p in (ROOT, FRAMEWORK):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import cns_doctor  # noqa: E402
import cns_extensions  # noqa: E402
import cns_preflight  # noqa: E402
import cns_privacy  # noqa: E402
import cns_proof  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_governance as gov  # noqa: E402
import epic  # noqa: E402
import streams  # noqa: E402


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _make_git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Tester"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "tester@example.com"], check=True)
    _write(repo / ".gitignore", ".cns-local/\n.eos-local/\n.cns-board/\ninternal/private/\n")
    _write(repo / "README.md", "# Test Repo\n")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
    return repo


def _valid_epic_md(epic_id: str, *, visibility: str = "public", scope_id: str = "public") -> str:
    return "\n".join(
        [
            "---",
            f"id: {epic_id}",
            f"title: {epic_id} Test",
            "status: active",
            "scope: Test scope",
            "supersedes: []",
            "superseded_by: []",
            "tracked_by:",
            "  - _cns/STATE.md",
            "open_items: []",
            f"visibility: {visibility}",
            f"scope_id: {scope_id}",
            "---",
            "",
            f"# {epic_id}",
            "",
        ]
    )


def _valid_card_md(
    cid: str,
    *,
    title: str = "Public Card",
    status: str = "todo",
    scope_id: str = "public",
    depends_on: list[str] | None = None,
) -> str:
    deps_yaml = "[]" if not depends_on else "\n" + "\n".join(f"  - {d}" for d in depends_on)
    return "\n".join(
        [
            "---",
            f"id: {cid}",
            f"title: {title}",
            "stage: S1",
            "lane: core",
            "gate: null",
            f"status: {status}",
            "owner: null",
            "agent: null",
            f"depends_on: {deps_yaml}",
            "decisions: []",
            "spec: []",
            "created: '2026-12-18'",
            "updated: '2026-12-18'",
            "started: null",
            "evidence: []",
            f"scope_id: {scope_id}",
            "---",
            "",
            "## Scope",
            "Pub",
            "",
            "## Acceptance",
            "- ok",
            "",
            "## Key facts",
            "- fact",
            "",
            "## History",
            "- 2026-12-18 created",
            "",
            "## Remaining",
            "- none",
            "",
        ]
    )


def _seed_epic(
    repo: Path,
    epic_rel: str,
    *,
    epic_id: str,
    visibility: str = "public",
    scope_id: str = "public",
    cards: dict[str, str],
) -> Path:
    ep_dir = repo / epic_rel
    meta_dir = ep_dir / "_cns"
    work_dir = meta_dir / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    _write(meta_dir / "EPIC.md", _valid_epic_md(epic_id, visibility=visibility, scope_id=scope_id))
    _write(meta_dir / "DECISIONS.md", "# Decisions\n")
    _write(meta_dir / "STATE.md", "# State\n")
    for cid, body in cards.items():
        _write(work_dir / f"{cid}.md", body)
    return ep_dir


# ---------------------------------------------------------------------------
# 1. framework/streams.py
# ---------------------------------------------------------------------------


def test_streams_resolve_viewer_context_fails_closed_on_empty_string() -> None:
    for bad in ("", "   ", ","):
        with pytest.raises(cns_storage.ScopeViolationError):
            streams._resolve_viewer_context(requested_scopes=bad)


def test_streams_resolve_viewer_context_solo_cli_isolated_scopes(tmp_path: Path) -> None:
    # Solo local CLI keeps explicit mount:* scope instead of deadlocking to empty set
    v_mount = streams._resolve_viewer_context(
        viewer=None,
        exclude_private=False,
        multi_user=False,
        requested_scopes="public,mount:vault",
    )
    assert v_mount.visible == frozenset({"public", "mount:vault"})

    # exclude_private=True NEVER widens to local_private or mount:vault
    v_excl = streams._resolve_viewer_context(
        viewer=None,
        exclude_private=True,
        multi_user=False,
        requested_scopes="local_private,mount:vault",
    )
    assert v_excl.visible == frozenset()

    # Existing viewer NEVER widens to mount:vault
    v_pub = cns_storage.ViewerContext.public_only("caller")
    v_narrow = streams._resolve_viewer_context(
        viewer=v_pub,
        requested_scopes="public,mount:vault",
    )
    assert v_narrow.visible == frozenset({"public"})

    # Configured storage.mounts default_scope is included on solo local CLI
    repo = _make_git_repo(tmp_path)
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        "\n".join(
            [
                "storage:",
                "  mounts:",
                "    vault:",
                "      backend: git_plain",
                "      root: .cns-local/mounts/vault",
                "      default_scope: mount:vault",
                "",
            ]
        ),
    )
    v_cfg = streams._resolve_viewer_context(
        viewer=None,
        exclude_private=False,
        multi_user=False,
        repo_root=repo,
    )
    assert "mount:vault" in v_cfg.visible

    # build_snapshot / collect_repo_snapshot passes config=repo_full_cfg to StoreRegistry.for_repo
    seen_configs: list[Any] = []
    orig_for_repo = cns_storage.StoreRegistry.for_repo.__func__  # type: ignore[attr-defined]

    def _spy_for_repo(cls: Any, repo_root: Any, *, config: Any = None, **kwargs: Any) -> Any:
        seen_configs.append(config)
        return orig_for_repo(cls, repo_root, config=config, **kwargs)

    with patch.object(cns_storage.StoreRegistry, "for_repo", classmethod(_spy_for_repo)):
        streams.collect_repo_snapshot(repo)
    assert any(isinstance(c, dict) and "storage" in c for c in seen_configs)


# ---------------------------------------------------------------------------
# 2. framework/epic.py
# ---------------------------------------------------------------------------


def test_epic_validate_card_schema_handles_locked_and_non_posix() -> None:
    locked_card = epic.Card(
        path=Path("/repo/specs/EPIC_001/_cns/work/M1-01.md"),
        meta={},
        body="",
        error="artifact locked (scope=mount:alpha): restricted",
        read_state="locked",
    )
    assert epic.validate_card_schema(locked_card) == []

    redacted_card = epic.Card(
        path=None,
        meta={"id": "R1-01"},
        body="",
        error="artifact redacted (scope=mount:alpha): restricted",
        read_state="redacted",
    )
    assert epic.validate_card_schema(redacted_card) == []

    # Non-POSIX card with path=None does not raise AttributeError
    non_posix_card = epic.Card(
        path=None,
        meta={
            "id": "S1-01",
            "title": "Non-POSIX card",
            "stage": "S1",
            "status": "todo",
            "owner": None,
            "agent": None,
            "depends_on": [],
            "blocks": [],
            "decisions": [],
            "specs": [],
            "created": "2026-12-18",
            "updated": "2026-12-18",
            "started": None,
            "evidence": [],
        },
        body="## Scope\nok\n",
        read_state="readable",
    )
    errs = epic.validate_card_schema(non_posix_card)
    assert isinstance(errs, list)


def test_epic_validate_scopes_filters_disjoint_private_errors_and_bare_dep(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    repo = _make_git_repo(tmp_path)

    pub_ep = _seed_epic(
        repo,
        "specs/EPIC_001_PUB",
        epic_id="EPIC_001_PUB",
        cards={
            "S1-01": _valid_card_md("S1-01", title="Public Card"),
            # Disjoint local_private card with intentionally broken schema!
            "P1-01": (
                "---\nid: P1-01\ntitle: ''\nvisibility: local_private\nscope_id: local_private\n---\n"
                "BROKEN PRIVATE CARD\n"
            ),
        },
    )
    rc = epic.main(["validate", "--epic", str(pub_ep), "--scopes", "public", "--json"])
    out = capsys.readouterr().out
    data = json.loads(out)
    assert rc == 0, f"unexpected errors: {data.get('errors')}"
    assert data["verdict"] == "PASS"
    assert "P1-01" not in out
    assert "local_private" in data["coverage"]["locked_skipped_scopes"]

    # Now add a public card that depends_on bare 'P1-01' -> INCOMPLETE (3), zero P1-01 leak
    _write(
        pub_ep / "_cns" / "work" / "S1-02.md",
        _valid_card_md("S1-02", title="Dependent Card", depends_on=["P1-01"]),
    )
    rc_inc = epic.main(["validate", "--epic", str(pub_ep), "--scopes", "public", "--json"])
    out_inc = capsys.readouterr().out
    data_inc = json.loads(out_inc)
    assert rc_inc == 3
    assert data_inc["verdict"] == "INCOMPLETE"
    assert "P1-01" not in out_inc


def test_epic_validate_rejects_invalid_storage_mounts_config(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path)
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        "storage:\n  mounts:\n    bad: not-a-mapping\n",
    )
    ep_dir = _seed_epic(repo, "specs/EPIC_001_SM", epic_id="EPIC_001_SM", cards={})
    ep = epic.load_epic(ep_dir, repo_root=repo)
    rep = epic.validate(ep)
    assert not rep.ok
    assert any("storage.mounts" in e for e in rep.errors)


def test_epic_main_translates_storage_and_wave2_errors_cleanly(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_git_repo(tmp_path)

    # Empty --scopes fails closed with exit 2 (ScopeViolationError) and no traceback
    rc_pf = epic.main(["preflight", "--repo", str(repo), "--scopes", ""])
    err_pf = capsys.readouterr().err
    assert rc_pf == 2
    assert "ERROR:" in err_pf
    assert "Traceback" not in err_pf

    # --exclude-private --scopes local_private intersects cleanly (never widens)
    ep_priv = _seed_epic(
        repo,
        "internal/private/EPIC_009_PRIV",
        epic_id="EPIC_009_PRIV",
        visibility="private",
        scope_id="local_private",
        cards={
            "P1-01": (
                "---\nid: P1-01\ntitle: Private\nstatus: todo\nvisibility: local_private\n"
                "scope_id: local_private\nowns_paths:\n  - secret.py\n---\n"
            ),
        },
    )
    rc_int = epic.main(
        ["preflight", "--repo", str(repo), "--exclude-private", "--scopes", "local_private", "--json"]
    )
    out_int = capsys.readouterr().out
    assert rc_int in (0, 2, 3)
    assert "P1-01" not in out_int
    assert "secret.py" not in out_int

    # Direct ScopeViolationError & ArtifactLockedError translation in main()
    with patch.object(epic, "load_epic", side_effect=cns_storage.ScopeViolationError("scope denied")):
        rc_sv = epic.main(["validate", "--epic", str(ep_priv)])
        assert rc_sv == 2
        assert "scope denied" in capsys.readouterr().err

    with patch.object(
        epic,
        "load_epic",
        side_effect=cns_storage.ArtifactLockedError("locked", ref=None, scope_id="local_private", reason="locked"),
    ):
        rc_lk = epic.main(["validate", "--epic", str(ep_priv)])
        assert rc_lk == 1
        assert "locked" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# 3. framework/cns_proof.py
# ---------------------------------------------------------------------------


def test_cns_proof_viewer_scoping_incomplete_verdict_and_sandbox_pin_perm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    repo = _make_git_repo(tmp_path)

    pub_ep = _seed_epic(
        repo,
        "specs/EPIC_001_PUB",
        epic_id="EPIC_001_PUB",
        cards={
            "S1-01": (
                "---\nid: S1-01\ntitle: Pub Card\nstatus: done\nreview_status: approved\n"
                "owns_paths:\n  - src/shared.py\nscope_id: public\n---\n"
            ),
        },
    )
    priv_ep = _seed_epic(
        repo,
        "internal/private/EPIC_002_PRIV",
        epic_id="EPIC_002_PRIV",
        visibility="private",
        scope_id="local_private",
        cards={
            "P1-01": (
                "---\nid: P1-01\ntitle: Secret Title\nstatus: in_progress\n"
                "visibility: local_private\nscope_id: local_private\n"
                "owns_paths:\n  - src/shared.py\n---\n"
            ),
        },
    )

    pub_viewer = cns_storage.ViewerContext.public_only("proof-pub")
    linked, missing = cns_proof._resolve_linked_cards(
        repo,
        epic,
        epic_path=priv_ep,
        explicit_card_ids=["P1-01"],
        pr_meta=None,
        auto_discover=False,
        diff_paths=[],
        base_ref=None,
        head_ref="HEAD",
        viewer=pub_viewer,
    )
    assert linked == []
    assert "P1-01" in missing

    # Add a valid verify receipt so S1-01 passes visible checks (testing 3 vs 1)
    import hashlib

    head_sha = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
    ev_rel = "_cns/evidence/verify-S1-01.log"
    ev_path = pub_ep / ev_rel
    ev_payload = (
        f"Command: pytest -q\n"
        f"Card: S1-01\n"
        f"Epic: EPIC_001_PUB\n"
        f"Exit Code: 0\n"
        f"Status: PASS\n"
        f"Git HEAD: {head_sha}\n"
        f"Duration: 0.12s\n"
    )
    _write(ev_path, ev_payload)
    ev_sha = f"sha256:{hashlib.sha256(ev_path.read_bytes()).hexdigest()}"
    _write(
        pub_ep / "_cns" / "work" / "S1-01.md",
        (
            "---\nid: S1-01\ntitle: Pub Card\nstatus: done\nreview_status: approved\n"
            f"evidence:\n  - {ev_rel}\nevidence_hashes:\n  {ev_rel}: {ev_sha}\n"
            "owns_paths:\n  - src/shared.py\nscope_id: public\n---\n"
        ),
    )

    # Sandbox PermissionError on verify_repo_privacy_pin does not fail when strict_pinning=False
    with patch.object(cns_privacy, "verify_repo_privacy_pin", side_effect=PermissionError("sandbox blocked")):
        res = cns_proof.run_pr_proof_check(
            repo,
            epic_path=pub_ep,
            card_ids=["S1-01"],
            diff_paths=["src/shared.py"],
            strict=False,
            viewer=pub_viewer,
        )
    assert res["tristate_verdict"] == "INCOMPLETE", f"got: {res['tristate_verdict']} / {res.get('overall_status')}"
    assert res["exit_code"] == 3
    assert res["verdict"] == "incomplete"
    assert res["overall_status"] == "incomplete_boundary_crossed"
    assert "P1-01" not in json.dumps(res)

    # When strict_pinning=True, PermissionError fails closed to ERROR (2)
    _write(repo / "cns" / "cns_repo_config.yaml", "privacy:\n  strict_pinning: true\n")
    with patch.object(cns_privacy, "verify_repo_privacy_pin", side_effect=PermissionError("sandbox blocked")):
        res_strict = cns_proof.run_pr_proof_check(
            repo,
            epic_path=pub_ep,
            card_ids=["S1-01"],
            diff_paths=["src/shared.py"],
            strict=False,
            viewer=pub_viewer,
        )
    assert res_strict["tristate_verdict"] == "ERROR"
    assert res_strict["verdict"] == "error"
    assert res_strict["exit_code"] == 2

    # Locked mount:* card is recorded in locked_skipped_scopes during Boundary Closure
    _write(
        pub_ep / "_cns" / "work" / "M1-01.md",
        "---\nid: M1-01\ntitle: Mount Card\nstatus: todo\nscope_id: mount:alpha\n---\n",
    )
    _write(repo / "cns" / "cns_repo_config.yaml", "")
    res_mount = cns_proof.run_pr_proof_check(
        repo,
        epic_path=pub_ep,
        card_ids=["S1-01"],
        diff_paths=["src/pub.py"],
        strict=False,
        viewer=pub_viewer,
    )
    assert "mount:alpha" in res_mount["coverage"]["locked_skipped_scopes"]

    # Plugin downgrade syncs out["verdict"] and out["overall_status"]
    with patch.object(
        gov,
        "compose_validate_providers",
        return_value={
            "verdict": gov.VERDICT_FAIL,
            "exit_code": 1,
            "allow": False,
            "errors": ["plugin fail"],
            "warnings": [],
            "findings": [],
            "reasons": [],
            "extension_hooks": [],
        },
    ):
        res_plug = cns_proof.run_pr_proof_check(
            repo,
            epic_path=pub_ep,
            card_ids=["S1-01"],
            diff_paths=["src/pub.py"],
            strict=False,
            viewer=pub_viewer,
        )
    assert res_plug["tristate_verdict"] == "FAIL"
    assert res_plug["verdict"] == "fail"
    assert res_plug["overall_status"] == "fail_plugin_blocker"
    assert res_plug["exit_code"] == 1


# ---------------------------------------------------------------------------
# 4. framework/cns_preflight.py & framework/cns_privacy.py plugin hooks
# ---------------------------------------------------------------------------


class _DenyValidateExt:
    extension_id = "test.deny_validate"
    name = "test_deny_validate"

    def validate_provider(self, core_result: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        return {
            "verdict": gov.VERDICT_FAIL,
            "allow": False,
            "errors": ["plugin blocked preflight"],
        }


def test_preflight_default_zero_entry_points_and_plugin_hook_wiring(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path)
    _seed_epic(
        repo,
        "specs/EPIC_001_PF",
        epic_id="EPIC_001_PF",
        cards={
            "S1-01": (
                "---\nid: S1-01\ntitle: Clean\nstatus: todo\nowns_paths:\n  - a.py\n---\n"
                "## Acceptance\n- pass\n"
            ),
        },
    )

    with patch("importlib.metadata.entry_points", side_effect=AssertionError("entry_points must not be scanned")):
        ok_res = cns_preflight.run_preflight_check(repo, cards=["S1-01"])
    assert ok_res["allow"] is True

    cns_extensions.register_extension(_DenyValidateExt(), name="test_deny_validate")
    try:
        with patch.object(
            gov,
            "compose_validate_providers",
            return_value={
                "verdict": gov.VERDICT_FAIL,
                "exit_code": 2,
                "allow": False,
                "errors": ["plugin blocked preflight"],
                "warnings": [],
                "findings": [],
                "reasons": [],
                "extension_hooks": [{"provider_id": "test_deny_validate", "status": "ok"}],
            },
        ) as spy_val:
            blk_res = cns_preflight.run_preflight_check(repo, cards=["S1-01"])
            assert spy_val.called
            assert blk_res["allow"] is False
            assert blk_res["verdict"] == "FAIL"
            assert blk_res["exit_code"] == 2
    finally:
        cns_extensions.clear_registered_extensions()


def test_privacy_default_zero_entry_points_and_plugin_hook_wiring(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path)
    ep_dir = _seed_epic(repo, "specs/EPIC_001_PRV", epic_id="EPIC_001_PRV", cards={})

    with patch("importlib.metadata.entry_points", side_effect=AssertionError("entry_points must not be scanned")):
        dec = cns_privacy.enforce_card_write_privacy(repo, epic_root=ep_dir, card_id="S1-01")
        chk = cns_privacy.check_privacy(repo)
    assert dec["decision"] == "allow_tracked"
    assert chk["ok"] is True

    class _DummyExt:
        pass

    cns_extensions.register_extension(_DummyExt(), name="test_priv_ext")
    try:
        with patch.object(
            cns_privacy,
            "evaluate_privacy_gate_with_plugins",
            return_value={
                "allow": False,
                "scope_id": "local_private",
                "reasons": ["custom privacy deny"],
                "findings": [],
                "extension_hooks": [{"provider_id": "test_priv_ext", "status": "ok"}],
            },
        ):
            with pytest.raises(cns_privacy.PrivacyPolicyError, match="custom privacy deny"):
                cns_privacy.enforce_card_write_privacy(repo, epic_root=ep_dir, card_id="S1-02")
            chk_blocked = cns_privacy.check_privacy(repo)
            assert chk_blocked["ok"] is False
    finally:
        cns_extensions.clear_registered_extensions()


# ---------------------------------------------------------------------------
# 5. framework/cns_doctor.py
# ---------------------------------------------------------------------------


def test_doctor_reports_invalid_storage_mounts_and_sqlite_permissions(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path)
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        "storage:\n  mounts:\n    broken: not-a-mapping\n",
    )
    mount_db = _write(repo / ".cns-local" / "mounts" / "m1" / "store.sqlite", "sqlite")
    shard_db = _write(repo / ".cns-local" / "recall_shards" / "shard_a.sqlite", "sqlite")
    shard_wal = _write(repo / ".cns-local" / "recall_shards" / "shard_a.sqlite-wal", "wal")
    for p in (mount_db, shard_db, shard_wal):
        os.chmod(p, 0o644)

    res = cns_doctor.run_doctor(repo, fix=False)
    cats = {f.get("category") for f in res.get("findings") or ()}
    paths = {f.get("path") for f in res.get("findings") or ()}
    assert "storage_mounts_config_error" in cats
    assert ".cns-local/mounts/m1/store.sqlite" in paths
    assert ".cns-local/recall_shards/shard_a.sqlite" in paths
    assert ".cns-local/recall_shards/shard_a.sqlite-wal" in paths

    # --fix tightens sqlite mount/shard modes to 0o600
    cns_doctor.run_doctor(repo, fix=True)
    for p in (mount_db, shard_db, shard_wal):
        assert stat.S_IMODE(os.lstat(p).st_mode) == 0o600
