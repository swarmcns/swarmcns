"""Regression tests for Round-36 findings P1-R36-2 and P2-R36-1."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_board  # noqa: E402
import cns_init  # noqa: E402
import cns_plan_gate  # noqa: E402
import cns_privacy  # noqa: E402
import cns_remote_transport  # noqa: E402
import cns_replay  # noqa: E402
import cns_site  # noqa: E402
import cns_storage_git  # noqa: E402
import cns_webhooks  # noqa: E402
import epic  # noqa: E402
import streams  # noqa: E402


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"git {' '.join(args)} failed: {proc.stderr or proc.stdout}"
    return proc.stdout.strip()


def _write(path: Path, text: str, *, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if mode is not None and os.name != "nt":
        path.chmod(mode)


def _create_epic(
    ep_dir: Path,
    ep_id: str,
    title: str,
    *,
    extra_ep_fm: dict | None = None,
    cards: list[tuple[str, str, dict | None]] | None = None,
) -> Path:
    fm = {"id": ep_id, "title": title, "status": "active"}
    if extra_ep_fm:
        fm.update(extra_ep_fm)
    _write(ep_dir / "_cns" / "EPIC.md", f"---\n{yaml.safe_dump(fm, sort_keys=False)}---\n\n# {title}\n")
    (ep_dir / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (ep_dir / "_cns" / "evidence").mkdir(parents=True, exist_ok=True)
    for cid, ctitle, extra_cfm in cards or []:
        cfm = {
            "id": cid,
            "epic": ep_id,
            "title": ctitle,
            "status": "ready",
            "stage": "BUILD",
            "priority": "P1",
            "type": "task",
            "owner": "dev-a",
            "summary": ctitle,
            "acceptance_criteria": [f"{cid} verified."],
            "depends_on": [],
            "updated": "2026-12-19 12:00 PM ET",
        }
        if extra_cfm:
            cfm.update(extra_cfm)
        _write(ep_dir / "_cns" / "work" / f"{cid}.md", f"---\n{yaml.safe_dump(cfm, sort_keys=False)}---\n\n## History\n")
    return ep_dir


def _init_git_repo_with_artifacts(
    repo: Path,
    *,
    origin_url: str = "https://github.com/acme/sample-repo.git",
    author_email: str = "dev@example.com",
) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "remote", "add", "origin", origin_url)
    _write(repo / "README.md", f"# {repo.name}\n")
    _write(repo / ".cns-local" / "webhooks.yaml", "endpoints: []\n", mode=0o600)
    _write(repo / ".cns-local" / "remote.yaml", "remotes: []\n", mode=0o600)
    _create_epic(
        repo / "specs" / "EPIC_001_TST",
        "EPIC_001_TST",
        "Test Epic",
        cards=[("S1-01", "Verify target", None)],
    )
    _git(repo, "add", "-f", "README.md", ".cns-local/webhooks.yaml", ".cns-local/remote.yaml", "specs/EPIC_001_TST")
    _git(
        repo,
        "-c",
        "user.name=Test Author",
        "-c",
        f"user.email={author_email}",
        "commit",
        "-m",
        "init",
    )
    return _git(repo, "rev-parse", "HEAD")


# ---------------------------------------------------------------------------
# P1-R36-2: Replay storage.default_scope / mount_scope_roots & force_private_tags
# ---------------------------------------------------------------------------


def test_r36_2_replay_folds_storage_default_scope_and_mounts_and_preserves_local_private_prefixes(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo_vault"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        yaml.safe_dump(
            {
                "repo_id": "vault-repo",
                "privacy": {"repo_posture": "private_team"},
                "storage": {
                    "default_scope": "mount:vault",
                    "mounts": {
                        "secret_sub": {
                            "path": "specs/EPIC_031_MNT",
                            "default_scope": "mount:secret_sub",
                        }
                    },
                },
            },
            sort_keys=False,
        ),
    )
    ep_vault = _create_epic(
        repo / "specs" / "EPIC_030_STI",
        "EPIC_030_STI",
        "Secret Vault Epic",
        cards=[("S1-01", "Vault Card", None)],
    )
    ep_mnt = _create_epic(
        repo / "specs" / "EPIC_031_MNT",
        "EPIC_031_MNT",
        "Mounted Subtree Epic",
        cards=[("M1-01", "Mount Card", None)],
    )
    ep_inbox = _create_epic(
        repo / ".cns-local" / "streams" / "inbox",
        "EPIC_000_INB",
        "Local Inbox",
        cards=[("INB-01", "Inbox Item", None)],
    )
    ep_int = _create_epic(
        repo / "internal" / "private" / "EPIC_099_INT",
        "EPIC_099_INT",
        "Internal Private Epic",
        cards=[("INT-01", "Internal Item", None)],
    )

    bundle = cns_replay.compile_replay_bundle(repo)
    assert bundle["epics"] == []
    assert bundle["cards"] == []
    serialized = json.dumps(bundle, sort_keys=True)
    for secret in ("Secret Vault Epic", "Mounted Subtree Epic", "Local Inbox", "Internal Private Epic"):
        assert secret not in serialized

    # Direct scope checks: root storage.default_scope applies to tracked epics, NOT _LOCAL_PRIVATE_PREFIXES.
    sc_ok, sidecar_map = cns_site._load_merged_sidecar_scope_map(repo.resolve())
    mnt_ok, mount_scope_roots = cns_site._load_mount_scope_roots(repo.resolve())
    policy = cns_privacy.load_privacy_policy(repo.resolve())

    def _eff_ep_scope(ep_dir: Path, ep_fm: dict) -> str:
        sc, _lp_exp, _lp_pol = cns_replay._resolve_epic_scope_for_replay(
            resolved_root=repo.resolve(),
            ep_dir=ep_dir,
            ep_fm=ep_fm,
            owning_stream=None,
            ep_stream_id="",
            ep_cat="",
            st_vis_norm="",
            st_is_lp=False,
            st_is_rp=False,
            st_is_iso=False,
            st_scope_raw="",
            ep_vis_raw=str(ep_fm.get("visibility") or "").strip().lower(),
            ep_vis_eff=str(ep_fm.get("visibility") or "").strip().lower(),
            policy=policy,
            sc_ok=sc_ok,
            sidecar_map=sidecar_map,
            mnt_ok=mnt_ok,
            mount_scope_roots=mount_scope_roots,
            streams_mod=streams,
            cns_site_mod=cns_site,
            cs_git_mod=cns_storage_git,
        )
        return sc

    assert _eff_ep_scope(ep_vault, {"id": "EPIC_030_STI"}) == "mount:vault"
    # Nested mount under root storage.default_scope: mount:vault clamps with mount:secret_sub -> _SCOPE_CONFLICT (fail closed).
    assert _eff_ep_scope(ep_mnt, {"id": "EPIC_031_MNT"}) == cns_storage_git._SCOPE_CONFLICT
    # Local-private prefixes skip root storage.default_scope and stay local_private (never _SCOPE_CONFLICT).
    assert _eff_ep_scope(ep_inbox, {"id": "EPIC_000_INB"}) == "local_private"
    assert _eff_ep_scope(ep_int, {"id": "EPIC_099_INT"}) == "local_private"


def test_r36_2_replay_defers_force_private_tags_after_isolated_mount_scope(tmp_path: Path) -> None:
    repo = tmp_path / "repo_crm"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        yaml.safe_dump(
            {
                "repo_id": "crm-vault-repo",
                "privacy": {
                    "repo_posture": "public",
                    "force_private_tags": ["crm"],
                },
            },
            sort_keys=False,
        ),
    )
    ep_vault = _create_epic(
        repo / "specs" / "EPIC_030_CRM",
        "EPIC_030_CRM",
        "Vault CRM Epic",
        extra_ep_fm={"scope_id": "mount:vault", "tags": ["crm"]},
        cards=[("S1-CRM", "CRM Vault Card", {"tags": ["crm"]})],
    )
    ep_pub = _create_epic(
        repo / "specs" / "EPIC_031_PUB",
        "EPIC_031_PUB",
        "Public Epic",
        cards=[("P1-CRM", "CRM Public Card", {"tags": ["crm"]})],
    )

    sc_ok, sidecar_map = cns_site._load_merged_sidecar_scope_map(repo.resolve())
    mnt_ok, mount_scope_roots = cns_site._load_mount_scope_roots(repo.resolve())
    policy = cns_privacy.load_privacy_policy(repo.resolve())

    # Epic with tags:[crm] + explicit scope_id: mount:vault stays mount:vault (not _SCOPE_CONFLICT).
    ep_scope, ep_lp_exp, ep_lp_pol = cns_replay._resolve_epic_scope_for_replay(
        resolved_root=repo.resolve(),
        ep_dir=ep_vault,
        ep_fm={"id": "EPIC_030_CRM", "scope_id": "mount:vault", "tags": ["crm"]},
        owning_stream=None,
        ep_stream_id="",
        ep_cat="",
        st_vis_norm="",
        st_is_lp=False,
        st_is_rp=False,
        st_is_iso=False,
        st_scope_raw="",
        ep_vis_raw="",
        ep_vis_eff="",
        policy=policy,
        sc_ok=sc_ok,
        sidecar_map=sidecar_map,
        mnt_ok=mnt_ok,
        mount_scope_roots=mount_scope_roots,
        streams_mod=streams,
        cns_site_mod=cns_site,
        cs_git_mod=cns_storage_git,
    )
    assert ep_scope == "mount:vault"
    assert ep_lp_exp is False
    assert ep_lp_pol is True

    # Card with tags:[crm] inside mount:vault epic stays mount:vault.
    c_vault_scope = cns_replay._resolve_card_scope_for_replay(
        resolved_root=repo.resolve(),
        ep_dir=ep_vault,
        cpath=ep_vault / "_cns" / "work" / "S1-CRM.md",
        card_meta={"id": "S1-CRM", "tags": ["crm"]},
        card_attr_scope=None,
        c_vis_raw="",
        c_stream="",
        c_cat="",
        ep_scope_id=ep_scope,
        ep_lp_explicit=ep_lp_exp,
        ep_lp_policy=ep_lp_pol,
        policy=policy,
        sc_ok=sc_ok,
        sidecar_map=sidecar_map,
        streams_mod=streams,
        cns_site_mod=cns_site,
        cs_git_mod=cns_storage_git,
    )
    assert c_vault_scope == "mount:vault"

    # Explicit visibility: private inside mount:vault still fails closed to _SCOPE_CONFLICT.
    c_conflict_scope = cns_replay._resolve_card_scope_for_replay(
        resolved_root=repo.resolve(),
        ep_dir=ep_vault,
        cpath=ep_vault / "_cns" / "work" / "S1-CRM.md",
        card_meta={"id": "S1-CRM", "tags": ["crm"], "visibility": "private"},
        card_attr_scope=None,
        c_vis_raw="private",
        c_stream="",
        c_cat="",
        ep_scope_id=ep_scope,
        ep_lp_explicit=ep_lp_exp,
        ep_lp_policy=ep_lp_pol,
        policy=policy,
        sc_ok=sc_ok,
        sidecar_map=sidecar_map,
        streams_mod=streams,
        cns_site_mod=cns_site,
        cs_git_mod=cns_storage_git,
    )
    assert c_conflict_scope == cns_storage_git._SCOPE_CONFLICT

    # Policy-only tags:[crm] on a public epic/card narrows to local_private.
    c_pub_crm_scope = cns_replay._resolve_card_scope_for_replay(
        resolved_root=repo.resolve(),
        ep_dir=ep_pub,
        cpath=ep_pub / "_cns" / "work" / "P1-CRM.md",
        card_meta={"id": "P1-CRM", "tags": ["crm"]},
        card_attr_scope=None,
        c_vis_raw="",
        c_stream="",
        c_cat="",
        ep_scope_id="public",
        ep_lp_explicit=False,
        ep_lp_policy=False,
        policy=policy,
        sc_ok=sc_ok,
        sidecar_map=sidecar_map,
        streams_mod=streams,
        cns_site_mod=cns_site,
        cs_git_mod=cns_storage_git,
    )
    assert c_pub_crm_scope == "local_private"


def test_r36_2_replay_excludes_locked_private_card_git_commits(tmp_path: Path) -> None:
    repo = tmp_path / "repo_locked"
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _write(repo / "cns" / "cns_repo_config.yaml", "repo_id: locked-test\nprivacy:\n  repo_posture: public\n")
    _create_epic(
        repo / "specs" / "EPIC_001_PUB",
        "EPIC_001_PUB",
        "Public Epic",
        cards=[
            ("S1-01", "Public Card", None),
            ("S1-99", "Secret Private Card", {"visibility": "private"}),
        ],
    )
    _git(repo, "add", "-f", ".")
    _git(
        repo,
        "-c",
        "user.name=Dev",
        "-c",
        "user.email=dev@example.com",
        "commit",
        "-m",
        "chore(S1-99): PRIVATE_LOCKED_COMMIT_SENTINEL",
    )
    bundle = cns_replay.compile_replay_bundle(repo)
    assert "PRIVATE_LOCKED_COMMIT_SENTINEL" not in json.dumps(bundle, sort_keys=True)


# ---------------------------------------------------------------------------
# P2-R36-1: Remaining 5 git -C probes reject non-Git workspaces & $HOME/.git worktrees
# ---------------------------------------------------------------------------


def test_r36_1_five_probes_reject_non_git_workspace_and_home_worktree(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_home = tmp_path / "fake_home"
    home_sha = _init_git_repo_with_artifacts(
        fake_home,
        origin_url="https://github.com/secret-home/home-repo.git",
        author_email="home-secret@example.com",
    )
    wt_home = tmp_path / "wt_home"
    _git(fake_home, "worktree", "add", "--detach", str(wt_home), "HEAD")
    if os.name != "nt":
        (wt_home / ".cns-local" / "webhooks.yaml").chmod(0o600)
        (wt_home / ".cns-local" / "remote.yaml").chmod(0o600)

    cns_ws = fake_home / "projects" / "cns_only_ws"
    _write(cns_ws / "cns" / "cns_repo_config.yaml", "privacy:\n  repo_posture: public\n")
    _write(cns_ws / "specs" / "CNS_HOME.md", "# CNS Home\n")
    _write(cns_ws / "README.md", "# ws\n")
    _write(cns_ws / ".cns-local" / "webhooks.yaml", "endpoints: []\n", mode=0o600)
    _write(cns_ws / ".cns-local" / "remote.yaml", "remotes: []\n", mode=0o600)
    ws_ep_dir = _create_epic(
        cns_ws / "specs" / "EPIC_001_WS",
        "EPIC_001_WS",
        "WS Epic",
        cards=[("S1-01", "WS Card", None)],
    )

    monkeypatch.setenv("HOME", str(fake_home))
    cns_board.clear_caches()
    epic.clear_path_caches()

    git_calls: list[list[str]] = []
    orig_run = subprocess.run

    def _spy_run(cmd, *args, **kwargs):
        if isinstance(cmd, (list, tuple)) and cmd and str(cmd[0]) == "git":
            git_calls.append([str(x) for x in cmd])
        return orig_run(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", _spy_run)

    # 1. Non-Git workspace nested inside uninitialized $HOME/.git: zero git subprocesses and no leaked metadata.
    badge_ws = cns_init.build_verified_badge_snippet(cns_ws)
    assert "<owner>/<repo>" in badge_ws
    assert "secret-home/home-repo" not in badge_ws

    pg_ws = cns_plan_gate.compute_git_head_and_surface_hash(cns_ws)
    assert pg_ws["git_head"] == "NO_GIT_HEAD"

    assert cns_webhooks._find_git_root(cns_ws / ".cns-local") is None
    assert cns_webhooks._is_git_tracked(cns_ws / "README.md", repo_root=None) is False
    assert cns_webhooks._is_git_tracked(cns_ws / "README.md", repo_root=cns_ws) is False

    assert cns_remote_transport._is_git_tracked(cns_ws / "README.md", repo_root=None) is False
    assert cns_remote_transport._is_git_tracked(cns_ws / "README.md", repo_root=cns_ws) is False

    ver_ws = epic.run_card_verification(
        epic.Epic(ws_ep_dir),
        "S1-01",
        [sys.executable, "-c", "pass"],
        receipt_name="verify-r36-ws",
    )
    assert ver_ws["git_head"] == "unknown"
    assert epic._git_card_author(cns_ws, ws_ep_dir / "_cns" / "work" / "S1-01.md") == ""

    assert git_calls == [], f"Unexpected git subprocess calls on non-Git workspace: {git_calls}"

    # 2. Linked worktree of uninitialized $HOME/.git (has .git gitfile on disk): all 5 probes reject it.
    assert (wt_home / ".git").exists()
    badge_wt = cns_init.build_verified_badge_snippet(wt_home)
    assert "<owner>/<repo>" in badge_wt
    assert "secret-home/home-repo" not in badge_wt

    pg_wt = cns_plan_gate.compute_git_head_and_surface_hash(wt_home)
    assert pg_wt["git_head"] == "NO_GIT_HEAD"
    assert pg_wt["git_head"] != home_sha

    assert cns_webhooks._find_git_root(wt_home / ".cns-local") is None
    assert cns_webhooks._is_git_tracked(wt_home / "README.md", repo_root=None) is False
    assert cns_webhooks._is_git_tracked(wt_home / "README.md", repo_root=wt_home) is False

    assert cns_remote_transport._is_git_tracked(wt_home / "README.md", repo_root=None) is False
    assert cns_remote_transport._is_git_tracked(wt_home / "README.md", repo_root=wt_home) is False

    wt_ep_dir = wt_home / "specs" / "EPIC_001_TST"
    ver_wt = epic.run_card_verification(
        epic.Epic(wt_ep_dir),
        "S1-01",
        [sys.executable, "-c", "pass"],
        receipt_name="verify-r36-wt",
    )
    assert ver_wt["git_head"] == "unknown"
    assert ver_wt["git_head"] != home_sha
    assert epic._git_card_author(wt_home, wt_ep_dir / "_cns" / "work" / "S1-01.md") == ""


def test_r36_1_five_probes_preserve_git_detection_on_valid_repo_and_worktree(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_home = tmp_path / "fake_home"
    _init_git_repo_with_artifacts(
        fake_home,
        origin_url="https://github.com/secret-home/home-repo.git",
        author_email="home-secret@example.com",
    )
    monkeypatch.setenv("HOME", str(fake_home))
    cns_board.clear_caches()
    epic.clear_path_caches()

    repo = fake_home / "projects" / "real_repo"
    repo_sha = _init_git_repo_with_artifacts(
        repo,
        origin_url="https://github.com/real-org/real-repo.git",
        author_email="real-dev@example.com",
    )
    normal_wt = tmp_path / "real_repo_wt"
    _git(repo, "worktree", "add", "--detach", str(normal_wt), "HEAD")

    for target in (repo, normal_wt):
        badge = cns_init.build_verified_badge_snippet(target)
        assert "real-org/real-repo" in badge

        pg = cns_plan_gate.compute_git_head_and_surface_hash(target)
        assert pg["git_head"] == repo_sha

        assert cns_webhooks._find_git_root(target / ".cns-local") == target.resolve()
        assert cns_webhooks._is_git_tracked(target / "README.md", repo_root=None) is True
        assert cns_webhooks._is_git_tracked(target / "README.md", repo_root=target) is True

        assert cns_remote_transport._is_git_tracked(target / "README.md", repo_root=None) is True
        assert cns_remote_transport._is_git_tracked(target / "README.md", repo_root=target) is True

        ep_dir = target / "specs" / "EPIC_001_TST"
        ver = epic.run_card_verification(
            epic.Epic(ep_dir),
            "S1-01",
            [sys.executable, "-c", "pass"],
            receipt_name="verify-r36-ok",
        )
        assert ver["git_head"] == repo_sha
        assert epic._git_card_author(target, ep_dir / "_cns" / "work" / "S1-01.md") == "real-dev@example.com"
