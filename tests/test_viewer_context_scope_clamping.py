# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Fail-closed ViewerContext scope-clamping tests (EPIC_068_VER/BUG-01).

Covers all 5 hardened modules:
  1. framework/cns_hub.py (load_and_validate_hub_manifest)
  2. framework/cns_cloud_brief.py (build_cloud_brief)
  3. framework/cns_cloud.py (init_cloud_adapters, get_cloud_status, verify_cloud_config)
  4. framework/cns_worktree_race.py (load/list/active_labels/compare/land/abort)
  5. framework/cns_merge_train.py (enqueue/status/control/promote)

Proves local_private, repo_private, mount:<id>, and tenant:<id> scopes fail
closed with zero content leakage, plus an AST ratchet guaranteeing zero
hardcoded ViewerContext.local_cli() calls in those 5 modules.
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_cloud  # noqa: E402
import cns_cloud_brief  # noqa: E402
import cns_hub  # noqa: E402
import cns_merge_train  # noqa: E402
import cns_storage  # noqa: E402
import cns_worktree_race  # noqa: E402

HARDENED_MODULES: tuple[str, ...] = (
    "cns_hub.py",
    "cns_cloud_brief.py",
    "cns_cloud.py",
    "cns_worktree_race.py",
    "cns_merge_train.py",
)

NON_PUBLIC_SCOPES: tuple[str, ...] = (
    "local_private",
    "repo_private",
    "mount:vault",
    "tenant:acme",
)


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"git {' '.join(args)} failed in {cwd}: {proc.stderr or proc.stdout}"
        )
    return proc


def _init_git_repo(repo: Path) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test Operator")
    _git(repo, "config", "user.email", "test@example.invalid")
    (repo / ".gitignore").write_text(".cns-local/\n.cns-board/\n", encoding="utf-8")
    (repo / "README.md").write_text("# Scope clamping fixture\n", encoding="utf-8")
    _git(repo, "add", ".gitignore", "README.md")
    _git(repo, "commit", "-m", "init")
    return _git(repo, "rev-parse", "HEAD").stdout.strip().lower()


def _make_branch(repo: Path, branch: str, files: dict[str, str]) -> str:
    _git(repo, "checkout", "-b", branch, "main")
    for rel, content in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        _git(repo, "add", rel)
    _git(repo, "commit", "-m", f"commit on {branch}")
    sha = _git(repo, "rev-parse", "HEAD").stdout.strip().lower()
    _git(repo, "checkout", "main")
    return sha


def _write_scope_sidecar(repo: Path, entries: dict[str, str]) -> None:
    sidecar = repo / ".cns-local" / "storage_scopes_default.json"
    sidecar.parent.mkdir(parents=True, exist_ok=True)
    sidecar.write_text(json.dumps(entries, indent=2), encoding="utf-8")


def _write_hub_manifest(path: Path, *, repo_slug: str = "org/public-repo") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"schema_version: 1\n"
        f"repo: {repo_slug}\n"
        f"status: active\n",
        encoding="utf-8",
    )


def _write_card(
    repo: Path,
    epic_id: str,
    card_id: str,
    *,
    scope_id: str | None = None,
    visibility: str | None = None,
    title: str = "Test task",
    body_scope: str = "Public scoped work.",
) -> Path:
    ep_dir = repo / "specs" / epic_id / "_cns"
    work_dir = ep_dir / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    epic_md = ep_dir / "EPIC.md"
    if not epic_md.exists():
        epic_md.write_text(
            f"---\nid: {epic_id}\nstatus: active\n---\n\n# {epic_id}\n",
            encoding="utf-8",
        )
    extra = ""
    if scope_id is not None:
        extra += f"scope_id: {scope_id}\n"
    if visibility is not None:
        extra += f"visibility: {visibility}\n"
    card_md = work_dir / f"{card_id}.md"
    card_md.write_text(
        f"---\n"
        f"id: {card_id}\n"
        f'title: "{title}"\n'
        f"status: todo\n"
        f'owns_paths: ["src/mod.py"]\n'
        f"{extra}"
        f"---\n\n"
        f"# {card_id}\n\n"
        f"## Scope\n\n{body_scope}\n\n"
        f"## Acceptance\n\nTests pass.\n",
        encoding="utf-8",
    )
    return card_md


# ---------------------------------------------------------------------------
# 0. AST ratchet: zero hardcoded ViewerContext.local_cli() calls
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("filename", HARDENED_MODULES)
def test_no_hardcoded_viewer_context_local_cli_calls(filename: str) -> None:
    path = FRAMEWORK_DIR / filename
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    offenders: list[int] = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "local_cli"
        ):
            offenders.append(node.lineno)
    assert offenders == [], f"{filename} still calls local_cli() at lines {offenders}"


# ---------------------------------------------------------------------------
# 1. cns_hub.py — unconditional static_export clamping
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("scope_id", NON_PUBLIC_SCOPES)
def test_hub_manifest_clamps_to_static_export_and_blocks_non_public_scopes(
    tmp_path: Path, scope_id: str
) -> None:
    hub_yaml = tmp_path / "cns" / "hub.yaml"
    _write_hub_manifest(hub_yaml)
    _write_scope_sidecar(tmp_path, {"cns/hub.yaml": scope_id})

    # Even if a caller passes a viewer cleared for ALL scopes including this custom scope,
    # cns_hub MUST clamp unconditionally to static-export public only and fail closed.
    broad_viewer = cns_storage.ViewerContext.create(
        viewer_id="caller_with_all_scopes",
        visible=frozenset({"public", "repo_private", "local_private", scope_id}),
    )
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_hub.load_and_validate_hub_manifest(tmp_path, viewer=broad_viewer)

    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_hub.load_and_validate_hub_manifest(tmp_path)


def test_hub_manifest_blocks_local_private_path_and_non_public_caller_viewer(
    tmp_path: Path,
) -> None:
    # Public manifest succeeds under default static-export viewer.
    pub_yaml = tmp_path / "cns" / "hub.yaml"
    _write_hub_manifest(pub_yaml)
    # Non-public-only caller viewer restricts to empty intersection and fails closed.
    tenant_only = cns_storage.ViewerContext.create(
        viewer_id="tenant_only",
        visible=frozenset({"tenant:acme"}),
    )
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_hub.load_and_validate_hub_manifest(tmp_path, viewer=tenant_only)

    # Manifest placed inside .cns-local/ fails closed even with local_cli() viewer.
    secret_yaml = tmp_path / ".cns-local" / "hub.yaml"
    _write_hub_manifest(secret_yaml)
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_hub.load_and_validate_hub_manifest(
            tmp_path,
            path=secret_yaml,
            viewer=cns_storage.ViewerContext.local_cli(),
        )


def test_hub_manifest_allows_public_manifest_with_static_export_viewer(tmp_path: Path) -> None:
    hub_yaml = tmp_path / "cns" / "hub.yaml"
    _write_hub_manifest(hub_yaml)
    res = cns_hub.load_and_validate_hub_manifest(
        tmp_path,
        viewer=cns_storage.ViewerContext.local_cli(),
    )
    assert isinstance(res, dict)
    assert res["manifest"] is not None
    assert res["manifest"]["repo"] == "org/public-repo"


# ---------------------------------------------------------------------------
# 2. cns_cloud_brief.py — policy-bounded public static-export clamping
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("scope_id", NON_PUBLIC_SCOPES)
def test_cloud_brief_fails_closed_for_non_public_and_custom_scopes_via_sidecar(
    tmp_path: Path, scope_id: str
) -> None:
    sentinel = f"TOP_SECRET_{scope_id.replace(':', '_').upper()}"
    card_md = _write_card(
        tmp_path,
        "EPIC_200_CLD",
        "C1-01",
        body_scope=f"Contains confidential marker {sentinel}.",
    )
    rel_key = card_md.relative_to(tmp_path).as_posix()
    _write_scope_sidecar(tmp_path, {rel_key: scope_id})

    broad_viewer = cns_storage.ViewerContext.create(
        viewer_id="broad",
        visible=frozenset({"public", "repo_private", "local_private", scope_id}),
    )
    with pytest.raises(cns_cloud_brief.CloudBriefPrivacyError) as exc_default:
        cns_cloud_brief.build_cloud_brief(tmp_path, "C1-01", epic="EPIC_200_CLD")
    assert sentinel not in str(exc_default.value)

    with pytest.raises(cns_cloud_brief.CloudBriefPrivacyError) as exc_broad:
        cns_cloud_brief.build_cloud_brief(
            tmp_path,
            "C1-01",
            epic="EPIC_200_CLD",
            viewer=broad_viewer,
        )
    assert sentinel not in str(exc_broad.value)


@pytest.mark.parametrize("scope_id", NON_PUBLIC_SCOPES)
def test_cloud_brief_fails_closed_for_non_public_frontmatter_scope_id(
    tmp_path: Path, scope_id: str
) -> None:
    sentinel = f"FM_SECRET_{scope_id.replace(':', '_').upper()}"
    _write_card(
        tmp_path,
        "EPIC_201_FM",
        "C2-01",
        scope_id=scope_id,
        body_scope=f"Contains {sentinel}.",
    )
    broad_viewer = cns_storage.ViewerContext.create(
        viewer_id="broad",
        visible=frozenset({"public", "repo_private", "local_private", scope_id}),
    )
    with pytest.raises(cns_cloud_brief.CloudBriefPrivacyError) as exc_info:
        cns_cloud_brief.build_cloud_brief(
            tmp_path,
            "C2-01",
            epic="EPIC_201_FM",
            viewer=broad_viewer,
        )
    assert sentinel not in str(exc_info.value)


def test_cloud_brief_valid_public_card_and_non_public_only_viewer_denied(
    tmp_path: Path,
) -> None:
    _write_card(tmp_path, "EPIC_202_PUB", "C3-01", body_scope="Pure public refactor.")
    ok = cns_cloud_brief.build_cloud_brief(tmp_path, "C3-01", epic="EPIC_202_PUB")
    assert ok["ok"] is True
    assert "Pure public refactor." in ok["prompt"]

    # Viewer lacking public scope fails closed even on a public card.
    vault_only = cns_storage.ViewerContext.create(
        viewer_id="vault_only",
        visible=frozenset({"mount:vault"}),
    )
    with pytest.raises(cns_cloud_brief.CloudBriefPrivacyError):
        cns_cloud_brief.build_cloud_brief(
            tmp_path,
            "C3-01",
            epic="EPIC_202_PUB",
            viewer=vault_only,
        )


# ---------------------------------------------------------------------------
# 3. cns_cloud.py — static-export clamping across init/status/verify
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("scope_id", NON_PUBLIC_SCOPES)
def test_cns_cloud_fails_closed_for_non_public_adapter_files(
    tmp_path: Path, scope_id: str
) -> None:
    agents_md = tmp_path / "AGENTS.md"
    agents_md.write_text("# Private instructions\nSECRET_MARKER\n", encoding="utf-8")
    _write_scope_sidecar(tmp_path, {"AGENTS.md": scope_id})

    broad_viewer = cns_storage.ViewerContext.create(
        viewer_id="broad",
        visible=frozenset({"public", "repo_private", "local_private", scope_id}),
    )

    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_cloud.get_cloud_status(tmp_path)
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_cloud.get_cloud_status(tmp_path, viewer=broad_viewer)
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_cloud.init_cloud_adapters(tmp_path, providers="codex", dry_run=True, viewer=broad_viewer)

    # Also verify verify_cloud_config blocks non-public adapter scripts.
    env_file = tmp_path / ".cursor" / "environment.json"
    env_file.parent.mkdir(parents=True, exist_ok=True)
    env_file.write_text('{"install":"sh ./.cns-cloud/cloud_setup.sh"}\n', encoding="utf-8")
    _write_scope_sidecar(
        tmp_path,
        {"AGENTS.md": scope_id, ".cursor/environment.json": scope_id},
    )
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_cloud.verify_cloud_config(tmp_path, viewer=broad_viewer)


def test_cns_cloud_allows_public_repo_adapters(tmp_path: Path) -> None:
    res = cns_cloud.init_cloud_adapters(tmp_path, providers="codex", dry_run=True)
    assert res["ok"] is True
    st = cns_cloud.get_cloud_status(tmp_path)
    assert st["ok"] is True
    vf = cns_cloud.verify_cloud_config(tmp_path)
    assert vf["ok"] is True


# ---------------------------------------------------------------------------
# 4. cns_worktree_race.py — caller-bounded viewer & manifest scope checks
# ---------------------------------------------------------------------------


def test_worktree_race_blocks_narrowed_and_custom_scoped_viewers(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    wt_root = tmp_path / "wts"
    fork_sha = _init_git_repo(repo)
    race = cns_worktree_race.start_worktree_race(
        repo,
        "S1-01",
        1,
        epic="EPIC_068_VER",
        labels="a",
        base_ref="main",
        worktree_root=wt_root,
    )
    rid = race["race_id"]

    # Non-local viewers fail closed on local_private race manifests.
    restricted_viewers = [
        cns_storage.ViewerContext.public_only(),
        cns_storage.ViewerContext.for_static_export(),
        cns_storage.ViewerContext.create("rp_only", visible=frozenset({"public", "repo_private"})),
        cns_storage.ViewerContext.create("mount_only", visible=frozenset({"public", "mount:vault"})),
        cns_storage.ViewerContext.create("tenant_only", visible=frozenset({"public", "tenant:acme"})),
    ]
    for v in restricted_viewers:
        with pytest.raises(cns_storage.ArtifactLockedError):
            cns_worktree_race.load_worktree_race(repo, rid, viewer=v)
        with pytest.raises(cns_storage.ArtifactLockedError):
            cns_worktree_race.compare_worktree_race(repo, rid, viewer=v)
        with pytest.raises(cns_storage.ArtifactLockedError):
            cns_worktree_race.land_worktree_race(repo, rid, 1, fork_sha, viewer=v)
        with pytest.raises(cns_storage.ArtifactLockedError):
            cns_worktree_race.abort_worktree_race(repo, rid, viewer=v)
        assert cns_worktree_race.list_worktree_races(repo, viewer=v) == []
        assert cns_worktree_race.active_race_backup_labels(repo, viewer=v) == []

    # Default local caller succeeds for standard local_private manifest without custom scope.
    assert cns_worktree_race.load_worktree_race(repo, rid)["race_id"] == rid
    assert len(cns_worktree_race.list_worktree_races(repo)) == 1

    # Inject a custom scope_id (repo_private, mount:vault, tenant:acme) into manifest JSON:
    # default viewer=None AND local_cli() MUST fail closed with zero leakage.
    mpath = Path(race["manifest_path"])
    for scoped_val in ("repo_private", "mount:vault", "tenant:acme"):
        doc = json.loads(mpath.read_text(encoding="utf-8"))
        doc["scope_id"] = scoped_val
        mpath.write_text(json.dumps(doc), encoding="utf-8")

        with pytest.raises(cns_storage.ArtifactLockedError):
            cns_worktree_race.load_worktree_race(repo, rid)
        assert cns_worktree_race.list_worktree_races(repo) == []

        if scoped_val in ("mount:vault", "tenant:acme"):
            with pytest.raises(cns_storage.ArtifactLockedError):
                cns_worktree_race.load_worktree_race(
                    repo, rid, viewer=cns_storage.ViewerContext.local_cli()
                )
            assert (
                cns_worktree_race.list_worktree_races(
                    repo, viewer=cns_storage.ViewerContext.local_cli()
                )
                == []
            )
            # Explicitly cleared viewer succeeds.
            cleared = cns_storage.ViewerContext.create(
                "cleared",
                visible=frozenset({"local_private", scoped_val}),
            )
            assert cns_worktree_race.load_worktree_race(repo, rid, viewer=cleared)["race_id"] == rid


# ---------------------------------------------------------------------------
# 5. cns_merge_train.py — scope-probing without local_cli() & fail-closed checks
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("scope_id", NON_PUBLIC_SCOPES)
def test_merge_train_fails_closed_for_non_public_and_custom_scoped_cards(
    tmp_path: Path, scope_id: str
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    tag = scope_id.replace(":", "-")
    card_id = f"C-{tag}"
    epic_id = f"EPIC_{tag.upper()}"
    card_md = _write_card(repo, epic_id, card_id, scope_id=scope_id)
    rel_key = card_md.relative_to(repo).as_posix()
    _write_scope_sidecar(repo, {rel_key: scope_id})

    branch = f"br-{tag}"
    _make_branch(repo, branch, {f"{tag}.txt": f"secret {scope_id}\n"})

    pub_viewer = cns_storage.ViewerContext.public_only()

    # Narrowed viewer cannot enqueue a branch whose card resolves to non-public scope.
    with pytest.raises(PermissionError):
        cns_merge_train.enqueue_branch(
            repo,
            branch,
            epic=epic_id,
            card_id=card_id,
            viewer=pub_viewer,
        )

    # Enqueue with cleared viewer (or default scope probe without local_cli).
    enq = cns_merge_train.enqueue_branch(repo, branch, epic=epic_id, card_id=card_id)
    assert enq["entry"]["scope_id"] == scope_id

    # Public viewer NEVER sees or controls any non-public or custom-scoped entry.
    st_pub = cns_merge_train.get_merge_train_status(repo, viewer=pub_viewer)
    assert branch not in [q["branch"] for q in st_pub["queue"]]
    with pytest.raises(PermissionError):
        cns_merge_train.control_merge_train(
            repo,
            action="skip_branch",
            expected_epoch=st_pub["epoch"],
            actor="pub",
            branch=branch,
            viewer=pub_viewer,
        )

    # Custom mount:/tenant: scopes also fail closed for viewer=None and ViewerContext.local_cli().
    if scope_id.startswith(("mount:", "tenant:")):
        st_default = cns_merge_train.get_merge_train_status(repo)
        assert branch not in [q["branch"] for q in st_default["queue"]]
        st_cli = cns_merge_train.get_merge_train_status(
            repo, viewer=cns_storage.ViewerContext.local_cli()
        )
        assert branch not in [q["branch"] for q in st_cli["queue"]]
        with pytest.raises(PermissionError):
            cns_merge_train.control_merge_train(
                repo,
                action="skip_branch",
                expected_epoch=st_cli["epoch"],
                actor="cli",
                branch=branch,
                viewer=cns_storage.ViewerContext.local_cli(),
            )
        # Other isolated tenant/mount viewer cannot see or control it either.
        other_scope = "tenant:other" if scope_id.startswith("tenant:") else "mount:other"
        other_viewer = cns_storage.ViewerContext.create(
            "other", visible=frozenset({"public", other_scope})
        )
        st_other = cns_merge_train.get_merge_train_status(repo, viewer=other_viewer)
        assert branch not in [q["branch"] for q in st_other["queue"]]
        with pytest.raises(PermissionError):
            cns_merge_train.control_merge_train(
                repo,
                action="skip_branch",
                expected_epoch=st_other["epoch"],
                actor="other",
                branch=branch,
                viewer=other_viewer,
            )

        # Explicitly cleared viewer sees and can control it.
        cleared = cns_storage.ViewerContext.create("cleared", visible=frozenset({scope_id}))
        st_ok = cns_merge_train.get_merge_train_status(repo, viewer=cleared)
        assert branch in [q["branch"] for q in st_ok["queue"]]
        ctrl = cns_merge_train.control_merge_train(
            repo,
            action="skip_branch",
            expected_epoch=st_ok["epoch"],
            actor="cleared",
            branch=branch,
            viewer=cleared,
        )
        assert ctrl["ok"] is True
