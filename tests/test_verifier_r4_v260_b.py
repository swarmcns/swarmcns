"""Regression tests for Cold @verifier Round-4 findings P2-R4-1 (items 2-5 + sweep) and P2-R4-2."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_config
import cns_control
import cns_cross_repo
import cns_mandates
import cns_methodologies
import cns_orchestrator
import cns_rules_lint
import cns_sandbox
import cns_skills
import cns_storage
import cns_top
import cns_webhooks


_GLOBAL_ENV_KEYS = (
    "CNS_GLOBAL_HOME",
    "EOS_GLOBAL_HOME",
    "CNS_HOME",
    "EOS_HOME",
    "CNS_MASTER_POLICY_PATH",
    "EOS_MASTER_POLICY_PATH",
    "CNS_ANTIGRAVITY_BRAIN_DIR",
    "EOS_ANTIGRAVITY_BRAIN_DIR",
    "CNS_CLAUDE_PROJECTS_DIR",
    "EOS_CLAUDE_PROJECTS_DIR",
    "CNS_CODEX_SESSIONS_DIR",
    "EOS_CODEX_SESSIONS_DIR",
)


def _clear_global_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in _GLOBAL_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def _install_blocked_prefixes(
    monkeypatch: pytest.MonkeyPatch,
    fake_home: Path,
    blocked_roots: tuple[Path, ...],
    *,
    fail_resolve: bool = True,
    fail_islink: bool = True,
    fail_open: bool = False,
) -> None:
    def _is_blocked(p: Path | str) -> bool:
        s = str(p)
        return any(s == str(b) or s.startswith(str(b) + os.sep) for b in blocked_roots)

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))

    orig_exists = Path.exists
    orig_is_symlink = Path.is_symlink
    orig_is_file = Path.is_file
    orig_is_dir = Path.is_dir
    orig_resolve = Path.resolve
    orig_read_text = Path.read_text
    orig_glob = Path.glob
    orig_rglob = Path.rglob
    orig_os_islink = os.path.islink
    orig_os_open = os.open

    def _exists(self: Path, *args, **kwargs):
        if _is_blocked(self):
            raise PermissionError(1, "Operation not permitted", str(self))
        return orig_exists(self, *args, **kwargs)

    def _is_symlink(self: Path, *args, **kwargs):
        if _is_blocked(self):
            raise PermissionError(1, "Operation not permitted", str(self))
        return orig_is_symlink(self, *args, **kwargs)

    def _is_file(self: Path, *args, **kwargs):
        if _is_blocked(self):
            raise PermissionError(1, "Operation not permitted", str(self))
        return orig_is_file(self, *args, **kwargs)

    def _is_dir(self: Path, *args, **kwargs):
        if _is_blocked(self):
            raise PermissionError(1, "Operation not permitted", str(self))
        return orig_is_dir(self, *args, **kwargs)

    def _resolve(self: Path, *args, **kwargs):
        if fail_resolve and _is_blocked(self):
            raise PermissionError(1, "Operation not permitted", str(self))
        return orig_resolve(self, *args, **kwargs)

    def _read_text(self: Path, *args, **kwargs):
        if _is_blocked(self):
            raise PermissionError(1, "Operation not permitted", str(self))
        return orig_read_text(self, *args, **kwargs)

    def _glob(self: Path, *args, **kwargs):
        if _is_blocked(self):
            raise PermissionError(1, "Operation not permitted", str(self))
        return orig_glob(self, *args, **kwargs)

    def _rglob(self: Path, *args, **kwargs):
        if _is_blocked(self):
            raise PermissionError(1, "Operation not permitted", str(self))
        return orig_rglob(self, *args, **kwargs)

    def _os_islink(path: object):
        if fail_islink and _is_blocked(str(path)):
            raise PermissionError(1, "Operation not permitted", str(path))
        return orig_os_islink(path)

    def _os_open(path, flags, *args, **kwargs):
        if fail_open and _is_blocked(str(path)):
            raise PermissionError(1, "Operation not permitted", str(path))
        return orig_os_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(Path, "exists", _exists)
    monkeypatch.setattr(Path, "is_symlink", _is_symlink)
    monkeypatch.setattr(Path, "is_file", _is_file)
    monkeypatch.setattr(Path, "is_dir", _is_dir)
    monkeypatch.setattr(Path, "resolve", _resolve)
    monkeypatch.setattr(Path, "read_text", _read_text)
    monkeypatch.setattr(Path, "glob", _glob)
    monkeypatch.setattr(Path, "rglob", _rglob)
    monkeypatch.setattr(os.path, "islink", _os_islink)
    if fail_open:
        monkeypatch.setattr(os, "open", _os_open)


def test_cns_top_discover_portfolio_repos_survives_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_global_env(monkeypatch)
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    _install_blocked_prefixes(monkeypatch, fake_home, (fake_home / ".cns", fake_home / ".eos"))

    found = cns_top.discover_portfolio_repos(primary_repo=repo)
    assert found == [repo.resolve()]

    found_explicit = cns_top.discover_portfolio_repos(primary_repo=repo, global_home=fake_home)
    assert found_explicit == [repo.resolve()]


def test_cns_skills_expand_and_audit_survive_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_global_env(monkeypatch)
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    _install_blocked_prefixes(
        monkeypatch,
        fake_home,
        (
            fake_home / ".claude",
            fake_home / ".codex",
            fake_home / ".agents",
            fake_home / ".gemini",
            fake_home / ".cursor",
        ),
    )

    assert cns_skills._expand_home_skill_dirs() == []
    bill = cns_skills.audit_skills_context_bill(repo, include_user_homes=True)
    assert isinstance(bill, dict)
    assert "skills" in bill


def test_cns_webhooks_global_permission_error_treated_as_absent_but_explicit_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_global_env(monkeypatch)
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    explicit_cfg = fake_home / ".cns" / "explicit_webhooks.yaml"
    _install_blocked_prefixes(monkeypatch, fake_home, (fake_home / ".cns", fake_home / ".eos"))

    cfg = cns_webhooks.load_webhooks_config(repo_root=repo)
    assert cfg["source"] == "none"
    assert cfg["enabled"] is False
    assert cfg["targets"] == []

    with pytest.raises((PermissionError, cns_webhooks.WebhookConfigError)):
        cns_webhooks.load_webhooks_config(repo_root=repo, config_path=explicit_cfg)


def test_cns_mandates_default_global_permission_error_treated_as_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_global_env(monkeypatch)
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    cns_mandates.clear_governance_cache()
    _install_blocked_prefixes(
        monkeypatch, fake_home, (fake_home / ".cns", fake_home / ".eos"), fail_open=True
    )

    gov = cns_mandates.load_effective_governance(repo)
    assert gov["fail_closed"] is False
    assert gov["errors"] == []


def test_cns_mandates_default_global_open_eperm_treated_as_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_global_env(monkeypatch)
    fake_home = tmp_path / "home"
    cns_dir = fake_home / ".cns"
    cns_dir.mkdir(parents=True)
    mp = cns_dir / "master_policy.yaml"
    mp.write_text("mode: standard\n", encoding="utf-8")
    repo = tmp_path / "repo"
    repo.mkdir()
    cns_mandates.clear_governance_cache()

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    orig_os_open = os.open

    def _deny_mp_open(path, flags, *args, **kwargs):
        if str(path) == str(mp):
            raise PermissionError(1, "Operation not permitted", str(path))
        return orig_os_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", _deny_mp_open)

    gov = cns_mandates.load_effective_governance(repo)
    assert gov["fail_closed"] is False
    assert gov["errors"] == []


def test_cns_mandates_explicit_master_policy_permission_error_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_global_env(monkeypatch)
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    explicit_mp = tmp_path / "blocked" / "master_policy.yaml"
    cns_mandates.clear_governance_cache()
    _install_blocked_prefixes(monkeypatch, fake_home, (tmp_path / "blocked",))

    with pytest.raises(PermissionError):
        cns_mandates.load_effective_governance(repo, master_policy_path=explicit_mp)


def test_sweep_modules_survive_home_dotdir_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_global_env(monkeypatch)
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    _install_blocked_prefixes(
        monkeypatch,
        fake_home,
        (
            fake_home / ".cns",
            fake_home / ".eos",
            fake_home / ".claude",
            fake_home / ".codex",
            fake_home / ".gemini",
            fake_home / ".cursor",
        ),
    )

    assert cns_methodologies._expand_skill_root_patterns(
        repo, skill_roots=["~/.claude/skills", "~/.agents/*/skills"], include_user_homes=True
    ) == []

    assert cns_control._resolve_transcript_file("antigravity", "abc12345") is None
    assert cns_control._resolve_transcript_file("claude", "abc12345") is None
    assert cns_control._resolve_transcript_file("codex", "abc12345") is None

    reg_default = cns_cross_repo.load_user_repo_registry()
    assert reg_default["ok"] is True
    assert reg_default["repos"] == {}

    reg_explicit = cns_cross_repo.load_user_repo_registry(global_home=fake_home)
    assert reg_explicit["ok"] is False
    assert reg_explicit["repos"] == {}

    eff_pol, meta = cns_orchestrator._effective_policy_impl(repo)
    assert isinstance(eff_pol, dict)
    assert isinstance(meta, dict)

    args = cns_sandbox.build_docker_run_args(repo)
    assert isinstance(args, list)
    assert "/opt/eos-trusted" not in " ".join(args)

    sb = cns_sandbox.sandbox_status(repo)
    assert sb["trusted_runtime_path"] is None

    skipped: list[str] = []
    assert cns_rules_lint._discover_global_rule_files(fake_home, skipped=skipped) == []


def test_cns_config_storage_mounts_git_plain_root_fallback_and_alias_rejection(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    sibling = tmp_path / "extra_mount"
    sibling.mkdir()

    # root fallback accepted on git_plain
    cfg_root = {
        "storage": {
            "mounts": {
                "alt": {"backend": "git_plain", "root": str(sibling)},
            }
        }
    }
    mounts = cns_config.load_storage_mounts_config(cfg_root, repo_root=repo)
    assert mounts["alt"]["backend"] == "git_plain"
    assert Path(mounts["alt"]["path"]).resolve() == sibling.resolve()

    # missing both path and root rejected
    cfg_missing = {
        "storage": {
            "mounts": {
                "alt": {"backend": "git_plain"},
            }
        }
    }
    with pytest.raises(cns_config.SwarmCNSConfigError, match="path.*root|required"):
        cns_config.load_storage_mounts_config(cfg_missing, repo_root=repo)

    # aliasing repo_root rejected via path or root (relative, dot, parent-bounce, absolute)
    for bad_spec in (
        {"backend": "git_plain", "path": "."},
        {"backend": "git_plain", "path": "./"},
        {"backend": "git_plain", "root": "."},
        {"backend": "git_plain", "path": f"../{repo.name}"},
        {"backend": "git_plain", "path": str(repo)},
        {"backend": "git_plain", "root": str(repo)},
    ):
        with pytest.raises(cns_config.SwarmCNSConfigError, match="repository root"):
            cns_config.load_storage_mounts_config(
                {"storage": {"mounts": {"alt": bad_spec}}},
                repo_root=repo,
            )

    # even without repo_root, bare "." / "./" is rejected
    for dot_val in (".", "./"):
        with pytest.raises(cns_config.SwarmCNSConfigError, match="repository root"):
            cns_config.load_storage_mounts_config(
                {"storage": {"mounts": {"alt": {"backend": "git_plain", "path": dot_val}}}},
                repo_root=None,
            )


def test_store_registry_git_plain_parity_and_no_default_alias_hijack(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    sibling = tmp_path / "alt_plain"
    sibling.mkdir()

    # root fallback works on StoreRegistry.for_repo and does not hijack default mount
    reg = cns_storage.StoreRegistry.for_repo(
        repo,
        config={
            "storage": {
                "mounts": {
                    "alt": {"backend": "git_plain", "root": str(sibling)},
                }
            }
        },
    )
    assert reg.has_mount("alt")
    assert reg.to_ref(repo / "README.md").mount == cns_storage.DEFAULT_MOUNT
    assert reg.to_ref(sibling / "NOTE.md").mount == "alt"

    # missing path and root raises StorageError
    with pytest.raises(cns_storage.StorageError, match="requires a non-empty 'path'"):
        cns_storage.StoreRegistry.for_repo(
            repo,
            config={"storage": {"mounts": {"alt": {"backend": "git_plain"}}}},
        )

    # path / root resolving to repo_root raises StorageError (cannot hijack default)
    for bad_spec in (
        {"backend": "git_plain", "path": "."},
        {"backend": "git_plain", "path": "./"},
        {"backend": "git_plain", "root": "."},
        {"backend": "git_plain", "path": f"../{repo.name}"},
        {"backend": "git_plain", "path": str(repo)},
        {"backend": "git_plain", "root": str(repo)},
    ):
        with pytest.raises(cns_storage.StorageError, match="cannot alias the default repository root"):
            cns_storage.StoreRegistry.for_repo(
                repo,
                config={"storage": {"mounts": {"alt": bad_spec}}},
            )


def test_git_plain_config_and_storage_zero_overhead_imports() -> None:
    code = (
        "import sys; sys.path.insert(0, 'framework'); "
        "import cns_config, cns_storage; "
        "from pathlib import Path; "
        "r = Path('.').resolve(); "
        "cns_config.load_storage_mounts_config({'storage': {'mounts': {'alt': {'backend': 'git_plain', 'root': str(r.parent / 'other_nonexistent_dir')}}}}, repo_root=r); "
        "assert 'sqlite3' not in sys.modules, 'sqlite3 imported'; "
        "assert 'importlib.metadata' not in sys.modules, 'importlib.metadata imported'"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout}"
