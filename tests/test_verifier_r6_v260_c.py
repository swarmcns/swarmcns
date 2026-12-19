"""Round-6 verifier regression tests for P1-R6-2.

Covers:
  1. load_capability_profile("basic", repo_root=repo) succeeds on
     storage.default_backend: sqlite_local with POSIX cns/cns_repo_config.yaml,
     while keeping .cns-local/ and global ~/.cns profiles isolated at
     local_private scope.
  2. cns_init.xray_repo(repo) on sqlite_local matches git_plain for
     package.json project_name, pyproject.toml, ROADMAP.md roadmap_items,
     rule marker state, and optional scan_todos=True.
  3. validate_related_repos_config, load_related_repos_catalog,
     get_reflex_status (max_reflex_hops=2 from cns/cns_repo_config.yaml),
     _load_dependency_policy_from_repo_config, and epic.py watch_paths all
     honor canonical cns/cns_repo_config.yaml (with priority over legacy
     eos/cns_repo_config.yaml) on both git_plain and sqlite_local.
  4. POSIX .cns-local/*.yaml reads under sqlite_local fail closed for
     ViewerContext.public_only() (GitPlainStore rooted at repo_root, never
     path.parent).
  5. Zero-overhead git_plain startup invariant (no sqlite3, cns_mcp,
     cns_extensions, or importlib.metadata.entry_points() on git_plain).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_autopilot_kernel as kernel  # noqa: E402
import cns_cross_repo  # noqa: E402
import cns_deps  # noqa: E402
import cns_init  # noqa: E402
import cns_reflex  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_sqlite  # noqa: E402
import cns_worktree  # noqa: E402
import epic  # noqa: E402


def _init_git_repo(repo: Path) -> Path:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo), "init", "-q", "-b", "main"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test User"], check=True)
    return repo


def _commit_all(repo: Path, message: str = "seed") -> None:
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", message], check=True)


def _write_yaml(path: Path, data: dict[str, Any], *, mode: int | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    if mode is not None and os.name != "nt":
        os.chmod(path, mode)
    return path


def _make_repo_with_config(
    repo: Path,
    *,
    backend: str,
    extra_cfg: dict[str, Any] | None = None,
    legacy_cfg: dict[str, Any] | None = None,
) -> Path:
    _init_git_repo(repo)
    cfg: dict[str, Any] = {
        "repo_id": f"r6c_{backend}",
        "privacy": {"repo_posture": "public"},
        "storage": {"default_backend": backend},
    }
    if extra_cfg:
        cfg.update(extra_cfg)
    _write_yaml(repo / "cns" / "cns_repo_config.yaml", cfg)
    if legacy_cfg is not None:
        _write_yaml(repo / "eos" / "cns_repo_config.yaml", legacy_cfg)
    return repo


# ---------------------------------------------------------------------------
# 1. cns_autopilot_kernel: load_capability_profile on sqlite_local
# ---------------------------------------------------------------------------


def test_load_capability_profile_sqlite_local_with_posix_repo_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = tmp_path / "home"
    (fake_home / ".cns").mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        os.chmod(fake_home / ".cns", 0o700)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(fake_home / ".cns"))
    monkeypatch.delenv("CNS_MASTER_POLICY_PATH", raising=False)
    monkeypatch.delenv("EOS_MASTER_POLICY_PATH", raising=False)

    repo = _make_repo_with_config(
        tmp_path / "repo_ap_sqlite",
        backend="sqlite_local",
        extra_cfg={"autopilot": {"max_workers": 2}},
    )
    prof = kernel.load_capability_profile("basic", repo_root=repo)
    assert prof.valid is True
    assert prof.name == "basic"
    assert prof.max_workers <= 2

    # Local repo profile in .cns-local/autopilot_profiles/ also loads on sqlite_local
    local_prof_dir = repo / ".cns-local" / "autopilot_profiles"
    local_prof_dir.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        os.chmod(repo / ".cns-local", 0o700)
        os.chmod(local_prof_dir, 0o700)
    _write_yaml(
        local_prof_dir / "custom_local.yaml",
        {"enabled": True, "max_workers": 4, "allow": ["read_cards"]},
        mode=0o600,
    )
    custom = kernel.load_capability_profile("custom_local", repo_root=repo)
    assert custom.source == "repo_local"
    assert custom.max_workers == 2  # clamped by cns/cns_repo_config.yaml

    # Global ~/.cns profile also loads safely and enforces SCOPE_LOCAL_PRIVATE when read via helper
    global_prof_dir = fake_home / ".cns" / "autopilot_profiles"
    global_prof_dir.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        os.chmod(global_prof_dir, 0o700)
    global_prof = _write_yaml(
        global_prof_dir / "custom_global.yaml",
        {"enabled": True, "max_workers": 3, "allow": ["read_cards"]},
        mode=0o600,
    )
    with pytest.raises(cns_storage.ArtifactLockedError):
        kernel._spi_read_posix_text(
            global_prof,
            repo_root=fake_home / ".cns",
            store=cns_storage_sqlite.SqliteLocalStore(
                mount_id="default",
                repo_root=repo,
                in_memory=True,
                default_scope=cns_storage.SCOPE_LOCAL_PRIVATE,
            ),
            viewer=cns_storage.ViewerContext.public_only(),
            default_scope=cns_storage.SCOPE_LOCAL_PRIVATE,
        )
    loaded_global = kernel.load_capability_profile("custom_global", repo_root=repo)
    assert loaded_global.source == "global"
    assert loaded_global.max_workers == 2

    # Verify _spi_read_posix_text rooted at repo_root keeps .cns-local/ locked for public_only viewer
    sq = cns_storage_sqlite.SqliteLocalStore(
        mount_id="default",
        repo_root=repo,
        in_memory=True,
        default_scope=cns_storage.SCOPE_LOCAL_PRIVATE,
    )
    with pytest.raises(cns_storage.ArtifactLockedError):
        kernel._spi_read_posix_text(
            local_prof_dir / "custom_local.yaml",
            repo_root=repo,
            store=sq,
            viewer=cns_storage.ViewerContext.public_only(),
        )


def test_results_ledger_decision_epic_hint_sqlite_local(tmp_path: Path) -> None:
    repo = _make_repo_with_config(tmp_path / "repo_dl_sqlite", backend="sqlite_local")
    local_dir = repo / ".cns-local"
    local_dir.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        os.chmod(local_dir, 0o700)
    dl = local_dir / "decision_ledger.json"
    dl.write_text(json.dumps({"decisions": {"DEC-1": {"epic": "EPIC_001_TST"}}}), encoding="utf-8")
    if os.name != "nt":
        os.chmod(dl, 0o600)

    ledger = kernel.ResultsLedger(repo)
    assert ledger._decision_epic_hint("DEC-1") == "EPIC_001_TST"

    # Under public_only viewer, .cns-local/decision_ledger.json must fail closed (no hint leaked)
    locked_ledger = kernel.ResultsLedger(repo, viewer=cns_storage.ViewerContext.public_only())
    assert locked_ledger._decision_epic_hint("DEC-1") == ""


# ---------------------------------------------------------------------------
# 2. cns_init: xray_repo parity across git_plain and sqlite_local
# ---------------------------------------------------------------------------


def test_xray_repo_parity_git_plain_vs_sqlite_local(tmp_path: Path) -> None:
    results: dict[str, dict[str, Any]] = {}
    for backend in ("git_plain", "sqlite_local"):
        repo = _make_repo_with_config(tmp_path / f"repo_xray_{backend}", backend=backend)
        (repo / "package.json").write_text(
            json.dumps({"name": "demo-parity-app", "version": "1.0.0"}),
            encoding="utf-8",
        )
        (repo / "ROADMAP.md").write_text(
            "# Roadmap\n- [ ] Ship parity fix\n- [x] Done item\n",
            encoding="utf-8",
        )
        (repo / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")
        (repo / "src").mkdir(parents=True, exist_ok=True)
        (repo / "src" / "app.py").write_text("# TODO: verify sqlite xray parity\n", encoding="utf-8")
        _commit_all(repo)

        results[backend] = cns_init.xray_repo(repo, scan_todos=True)

    gp = results["git_plain"]
    sq = results["sqlite_local"]
    assert gp["project_name"] == "demo-parity-app"
    assert sq["project_name"] == gp["project_name"]
    assert len(gp["roadmap_items"]) == 1
    assert sq["roadmap_items"] == gp["roadmap_items"]
    assert sq["docs_found"] == gp["docs_found"]
    assert sq["manifests"] == gp["manifests"]
    assert sq["stacks"] == gp["stacks"]
    assert sq["marker_states"] == gp["marker_states"]
    assert len(gp["todos"]) == 1
    assert sq["todos"] == gp["todos"]


# ---------------------------------------------------------------------------
# 3. Canonical cns/cns_repo_config.yaml across cross_repo, reflex, deps, epic
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("backend", ["git_plain", "sqlite_local"])
def test_cross_repo_honors_canonical_cns_repo_config(tmp_path: Path, backend: str) -> None:
    repo = _make_repo_with_config(
        tmp_path / f"repo_xrepo_{backend}",
        backend=backend,
        extra_cfg={
            "related_repos": [
                {
                    "slug": "secret-partner",
                    "local_path": "/abs/secret/path",
                    "visibility": "public",
                },
                {
                    "slug": "public-lib",
                    "repo": "example/public-lib",
                    "visibility": "public",
                },
            ]
        },
        legacy_cfg={
            "related_repos": [
                {
                    "slug": "legacy-only",
                    "repo": "example/legacy-only",
                    "visibility": "public",
                }
            ]
        },
    )

    findings = cns_cross_repo.validate_related_repos_config(repo)
    assert any(f.get("privacy") and f.get("source") == "cns/cns_repo_config.yaml" for f in findings), findings

    catalog = cns_cross_repo.load_related_repos_catalog(repo, include_local=False, verify_trust=False)
    assert "cns/cns_repo_config.yaml" in catalog["sources"]
    slugs = {e["slug"] for e in catalog["entries"]}
    assert "public-lib" in slugs
    assert "legacy-only" not in slugs


def test_cross_repo_local_private_yaml_locked_for_public_viewer_on_sqlite(tmp_path: Path) -> None:
    repo = _make_repo_with_config(tmp_path / "repo_xrepo_priv", backend="sqlite_local")
    local_yaml = _write_yaml(
        repo / ".cns-local" / "related_repos.yaml",
        {"related_repos": [{"slug": "founder-secret", "repo": "priv/secret"}]},
        mode=0o600,
    )
    loaded, err = cns_cross_repo._read_yaml_mapping_or_list_readonly(
        local_yaml,
        repo_root=repo,
        viewer=cns_storage.ViewerContext.public_only(),
    )
    assert loaded is None
    assert err is not None and "locked" in err.lower()


@pytest.mark.parametrize("backend", ["git_plain", "sqlite_local"])
def test_reflex_status_honors_canonical_cns_repo_config(
    tmp_path: Path, backend: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = tmp_path / f"home_rx_{backend}"
    (fake_home / ".cns").mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(fake_home / ".cns"))
    monkeypatch.delenv("CNS_MASTER_POLICY_PATH", raising=False)
    monkeypatch.delenv("EOS_MASTER_POLICY_PATH", raising=False)

    repo = _make_repo_with_config(
        tmp_path / f"repo_rx_{backend}",
        backend=backend,
        extra_cfg={"reflex": {"max_reflex_hops": 2}},
        legacy_cfg={"reflex": {"max_reflex_hops": 5}},
    )
    status = cns_reflex.get_reflex_status(repo)
    assert status["config"]["max_reflex_hops"] == 2

    # Verify _safe_load_yaml_dict keeps .cns-local/ locked for public_only viewer on sqlite_local
    if backend == "sqlite_local":
        local_rx = _write_yaml(
            repo / ".cns-local" / "reflex.yaml",
            {"max_reflex_hops": 1},
            mode=0o600,
        )
        with pytest.raises(cns_storage.ArtifactLockedError):
            cns_reflex._safe_load_yaml_dict(
                local_rx,
                label=".cns-local/reflex.yaml",
                repo_root=repo,
                viewer=cns_storage.ViewerContext.public_only(),
            )


@pytest.mark.parametrize("backend", ["git_plain", "sqlite_local"])
def test_deps_policy_honors_canonical_cns_repo_config(tmp_path: Path, backend: str) -> None:
    repo = _make_repo_with_config(
        tmp_path / f"repo_deps_{backend}",
        backend=backend,
        extra_cfg={"dependency_policy": {"block_deprecated": True}},
        legacy_cfg={"dependency_policy": {"block_deprecated": False}},
    )
    pol = cns_deps._load_dependency_policy_from_repo_config(repo)
    assert pol.get("block_deprecated") is True


def test_epic_validate_watch_paths_includes_canonical_cns_repo_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_repo_with_config(
        tmp_path / "repo_epic_watch",
        backend="git_plain",
        extra_cfg={"security": {"require_signed_commits": True}},
    )
    ep_dir = repo / "examples" / "EPIC_001_DEM"
    shutil.copytree(REPO_ROOT / "examples" / "EPIC_001_DEM", ep_dir)
    _commit_all(repo, "seed demo and cns repo config")

    captured_watch_paths: list[str] = []

    def _fake_commits_touching_paths(_primary: Path, paths: list[str], *, rev_range: str = "HEAD") -> list[str]:
        captured_watch_paths.extend(paths)
        return []

    monkeypatch.setattr(cns_worktree, "commits_touching_paths", _fake_commits_touching_paths)
    loaded_ep = epic.Epic(ep_dir)
    epic.validate(loaded_ep, strict=True)
    assert "cns/cns_repo_config.yaml" in captured_watch_paths


# ---------------------------------------------------------------------------
# 4. Zero-overhead git_plain startup invariant
# ---------------------------------------------------------------------------


def test_git_plain_startup_zero_sqlite_zero_entry_points(tmp_path: Path) -> None:
    repo = _make_repo_with_config(tmp_path / "repo_zero_ov", backend="git_plain")
    ep_dir = repo / "examples" / "EPIC_001_DEM"
    shutil.copytree(REPO_ROOT / "examples" / "EPIC_001_DEM", ep_dir)
    _commit_all(repo, "seed")
    fake_home = tmp_path / "zero_home"
    fake_home.mkdir(parents=True, exist_ok=True)

    code = "\n".join(
        [
            "import importlib.metadata as im",
            "import sys",
            "calls = 0",
            "orig_ep = im.entry_points",
            "def counted_ep(*a, **kw):",
            "    global calls",
            "    calls += 1",
            "    return orig_ep(*a, **kw)",
            "im.entry_points = counted_ep",
            f"sys.path.insert(0, {str(FRAMEWORK_DIR)!r})",
            "import epic",
            f"rc = epic.main(['status', '--epic', {str(ep_dir)!r}])",
            "assert rc == 0, f'unexpected exit code {rc}'",
            "assert 'sqlite3' not in sys.modules, 'sqlite3 leaked into sys.modules'",
            "assert 'cns_mcp' not in sys.modules, 'cns_mcp leaked into sys.modules'",
            "assert 'cns_extensions' not in sys.modules, 'cns_extensions leaked into sys.modules'",
            "assert calls == 0, f'importlib.metadata.entry_points() called {calls} times'",
            "print('ZERO_OVERHEAD_OK')",
        ]
    )
    env = os.environ.copy()
    env["HOME"] = str(fake_home)
    env["CNS_GLOBAL_HOME"] = str(fake_home / ".cns")
    env.pop("CNS_GLOBAL_SETTINGS_PATH", None)
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(repo),
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "ZERO_OVERHEAD_OK" in proc.stdout
