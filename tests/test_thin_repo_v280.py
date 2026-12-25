"""Tests for EPIC_062_CAR Wave A (w1): Thin-Repo default, repo-scoped config, semver skew, sync validators, and installers."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = REPO_ROOT / "framework"
SCRIPTS = REPO_ROOT / "scripts"
for _p in (str(REPO_ROOT), str(FRAMEWORK), str(SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_clients  # noqa: E402
import cns_config  # noqa: E402
import cns_init  # noqa: E402
import cns_rules_lint  # noqa: E402
import cns_trust  # noqa: E402
import install as install_mod  # noqa: E402
import install_global as install_global_mod  # noqa: E402
import swarmcns_pkg  # noqa: E402


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )


def _make_git_repo(tmp_path: Path, name: str = "thin_repo") -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "README.md").write_text(f"# {name}\n", encoding="utf-8")
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")
    return repo


# ---------------------------------------------------------------------------
# 1. cns_config: ContextVar bind_repo_root(), runtime mode, semver, sync/leases
# ---------------------------------------------------------------------------


def test_bind_repo_root_isolates_load_config_and_sync_config(tmp_path: Path) -> None:
    repo_a = tmp_path / "repo_a"
    repo_b = tmp_path / "repo_b"
    uninit = tmp_path / "uninit"
    (repo_a / "cns").mkdir(parents=True)
    (repo_b / "cns").mkdir(parents=True)
    uninit.mkdir(parents=True)

    cfg_a = repo_a / "cns" / "cns_repo_config.yaml"
    cfg_b = repo_b / "cns" / "cns_repo_config.yaml"
    cfg_a.write_text(
        yaml.safe_dump(
            {
                "repo_id": "alpha",
                "runtime": "cli",
                "sync": {"auto_refs": True, "remote": "upstream", "timeout_seconds": 12, "read_only_fallback": False},
            }
        ),
        encoding="utf-8",
    )
    cfg_b.write_text(
        yaml.safe_dump(
            {
                "repo_id": "beta",
                "runtime": "cli",
                "sync": {"auto_refs": False, "remote": "origin", "timeout_seconds": 5},
            }
        ),
        encoding="utf-8",
    )

    assert cns_config.get_bound_repo_root() is None
    with cns_config.bind_repo_root(repo_a):
        assert cns_config.get_bound_repo_root() == repo_a.resolve()
        assert cns_config.load_config()["repo_id"] == "alpha"
        assert cns_config.load_sync_config() == {
            "auto_refs": True,
            "remote": "upstream",
            "timeout_seconds": 12,
            "read_only_fallback": False,
        }
        # Explicit repo_root overrides ContextVar
        assert cns_config.load_config(repo_root=repo_b)["repo_id"] == "beta"
        # Nested binding restores cleanly on exit
        with cns_config.bind_repo_root(repo_b):
            assert cns_config.load_config()["repo_id"] == "beta"
            assert cns_config.load_sync_config()["auto_refs"] is False
        assert cns_config.load_config()["repo_id"] == "alpha"
        # Updating file on disk invalidates mtime/size cache
        cfg_a.write_text(
            yaml.safe_dump({"repo_id": "alpha-v2", "runtime": "cli"}),
            encoding="utf-8",
        )
        assert cns_config.load_config()["repo_id"] == "alpha-v2"
        assert cns_config.load_sync_config()["auto_refs"] is False

    assert cns_config.get_bound_repo_root() is None
    # Uninitialized repo returns {} instead of leaking bundled example-project
    with cns_config.bind_repo_root(uninit):
        assert cns_config.load_config() == {}
        assert cns_config.load_sync_config()["auto_refs"] is False


def test_get_repo_runtime_mode_and_streams_target(tmp_path: Path) -> None:
    none_repo = tmp_path / "none_repo"
    none_repo.mkdir()
    assert cns_config.get_repo_runtime_mode(none_repo) == "none"

    thin_repo = tmp_path / "thin_repo"
    (thin_repo / "cns").mkdir(parents=True)
    (thin_repo / "cns" / "cns_repo_config.yaml").write_text("runtime: cli\ntool_path: cns\n", encoding="utf-8")
    assert cns_config.get_repo_runtime_mode(thin_repo) == "cli"

    # Thin Repo local streams live under .cns-local/, never tracked cns/
    shared_cfg, local_cfg = cns_config.resolve_streams_target_files(repo_root=thin_repo)
    assert shared_cfg == (thin_repo / "cns" / "cns_repo_config.yaml").resolve()
    assert local_cfg == (thin_repo / ".cns-local" / "cns_local_streams.yaml").resolve()

    # Explicit runtime: cli wins even if an untrusted epic.py appears
    (thin_repo / "cns" / "epic.py").write_text("# planted\n", encoding="utf-8")
    assert cns_config.get_repo_runtime_mode(thin_repo) == "cli"

    vend_repo = tmp_path / "vend_repo"
    (vend_repo / "cns").mkdir(parents=True)
    (vend_repo / "cns" / "epic.py").write_text("# vendored\n", encoding="utf-8")
    assert cns_config.get_repo_runtime_mode(vend_repo) == "vendored"


def test_parse_semver_tuple_and_check_min_cns_version(tmp_path: Path) -> None:
    assert cns_config.parse_semver_tuple("2.8") == (2, 8, 0, 1, "")
    assert cns_config.parse_semver_tuple("v2.8.0") == (2, 8, 0, 1, "")
    assert cns_config.parse_semver_tuple("2.8.0+build.1") == (2, 8, 0, 1, "")
    assert cns_config.parse_semver_tuple("2.8.0-rc1") == (2, 8, 0, 0, "rc1")
    assert cns_config.parse_semver_tuple("2.8.0a1") == (2, 8, 0, 0, "a1")
    assert cns_config.parse_semver_tuple("2.8.0-rc1") < cns_config.parse_semver_tuple("2.8.0")
    assert cns_config.parse_semver_tuple("2.8") == cns_config.parse_semver_tuple("2.8.0")

    for bad in (None, True, False, "", "not-a-version"):
        with pytest.raises(ValueError):
            cns_config.parse_semver_tuple(bad)

    thin = tmp_path / "thin"
    (thin / "cns").mkdir(parents=True)
    (thin / "cns" / "cns_repo_config.yaml").write_text(
        'runtime: cli\nmin_cns_version: "2.8.0"\n',
        encoding="utf-8",
    )
    ok_res = cns_config.check_min_cns_version(thin, current_version="2.8.0", mutating=True)
    assert ok_res["ok"] is True
    assert ok_res["severity"] == "ok"

    warn_res = cns_config.check_min_cns_version(thin, current_version="2.7.6", mutating=False)
    assert warn_res["ok"] is False
    assert warn_res["severity"] == "warning"
    assert "pip install -U swarmcns" in warn_res["upgrade_hint"]

    err_res = cns_config.check_min_cns_version(thin, current_version="2.8.0-rc1", mutating=True)
    assert err_res["ok"] is False
    assert err_res["severity"] == "error"

    # Unquoted YAML float emits warning
    float_cfg = {"runtime": "cli", "min_cns_version": 2.8}
    float_res = cns_config.check_min_cns_version(thin, current_version="2.8.0", cfg=float_cfg)
    assert float_res["ok"] is True
    assert float_res["severity"] == "warning"
    assert "quoted" in float_res["message"]


def test_validate_sync_and_expanded_leases_config(tmp_path: Path) -> None:
    assert cns_config.validate_sync_config(None) == []
    assert cns_config.validate_sync_config({}) == []
    assert (
        cns_config.validate_sync_config(
            {"sync": {"auto_refs": True, "remote": "origin", "timeout_seconds": 8, "read_only_fallback": True}}
        )
        == []
    )
    assert any("unknown" in e for e in cns_config.validate_sync_config({"sync": {"bogus": 1}}))
    assert any("boolean" in e for e in cns_config.validate_sync_config({"sync": {"auto_refs": "yes"}}))
    assert any("remote" in e for e in cns_config.validate_sync_config({"sync": {"remote": "../bad"}}))
    assert any("timeout_seconds" in e for e in cns_config.validate_sync_config({"sync": {"timeout_seconds": 0}}))
    assert any("timeout_seconds" in e for e in cns_config.validate_sync_config({"sync": {"timeout_seconds": True}}))

    good_leases = {
        "leases": {
            "remote_enabled": True,
            "require_remote_lease": False,
            "remote": "origin",
            "ttl_seconds": 900,
            "fail_open_when_offline": True,
            "auto_acquire_on_claim": True,
            "auto_sync_board": True,
            "cloud_ttl_seconds": 1800,
            "read_only_fallback": True,
            "timeout_seconds": 8,
            "skew_grace_seconds": 60,
        }
    }
    assert cns_config.validate_leases_config(good_leases) == []
    # remote_enabled stays strict bool
    assert any("boolean" in e for e in cns_config.validate_leases_config({"leases": {"remote_enabled": "auto"}}))
    assert any("cloud_ttl_seconds" in e for e in cns_config.validate_leases_config({"leases": {"cloud_ttl_seconds": 10}}))
    assert any("skew_grace_seconds" in e for e in cns_config.validate_leases_config({"leases": {"skew_grace_seconds": -1}}))
    assert any("timeout_seconds" in e for e in cns_config.validate_leases_config({"leases": {"timeout_seconds": 999}}))

    # module_hooks_by_name error hint for Thin Repo directs to pip install / install_global
    thin = tmp_path / "mod_thin"
    (thin / "cns").mkdir(parents=True)
    (thin / "cns" / "cns_repo_config.yaml").write_text(
        "runtime: cli\nmodules: [theory]\n",
        encoding="utf-8",
    )
    orig_module_dir = cns_config.module_dir
    try:
        cns_config.module_dir = lambda _name, repo_root=None: None  # type: ignore[assignment]
        with pytest.raises(cns_config.SwarmCNSConfigError, match="pip install -U swarmcns"):
            cns_config.module_hooks_by_name(repo_root=thin)
    finally:
        cns_config.module_dir = orig_module_dir


# ---------------------------------------------------------------------------
# 2. cns_init: Thin-Repo default 4-file <80-line footprint, consent-first, trial
# ---------------------------------------------------------------------------


def test_default_thin_repo_init_footprint_and_consent_first(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path, "default_thin")
    home = tmp_path / "home"
    # Even when multiple IDEs are installed locally, bare init must NOT spam IDE files
    (home / ".cursor").mkdir(parents=True)
    (home / ".cline").mkdir(parents=True)
    (home / ".claude").mkdir(parents=True)

    res = cns_init.run_repo_init(repo, yes=True, no_open=True, home_dir=home, is_tty=False)
    assert res["ok"] is True, res
    assert res["runtime"] == "cli"
    assert res["vendor"] is False
    assert res["with_starter"] is False
    assert res["tool_path"] == "cns"
    assert res["verification"]["lint_strict_ok"] is True

    # Strictly 4 declarative files (plus pre-existing README.md and .git)
    rel_files = sorted(
        p.relative_to(repo).as_posix()
        for p in repo.rglob("*")
        if p.is_file() and ".git" not in p.parts
    )
    assert rel_files == [
        ".gitignore",
        "AGENTS.md",
        "README.md",
        "cns/cns_repo_config.yaml",
        "specs/CNS_HOME.md",
    ], rel_files

    created = [".gitignore", "AGENTS.md", "cns/cns_repo_config.yaml", "specs/CNS_HOME.md"]
    total_lines = sum(len((repo / rel).read_text(encoding="utf-8").splitlines()) for rel in created)
    assert total_lines < 80, f"Expected <80 lines total, got {total_lines}"
    assert not list(repo.rglob("*.py"))
    assert not (repo / "cns" / "CNS_MANIFEST.json").exists()
    assert not (repo / "specs" / "EPIC_000_CNS").exists()

    raw_cfg = (repo / "cns" / "cns_repo_config.yaml").read_text(encoding="utf-8")
    assert 'min_cns_version: "2.8.0"' in raw_cfg
    cfg = yaml.safe_load(raw_cfg)
    assert cfg["runtime"] == "cli"
    assert cfg["min_cns_version"] == "2.8.0"
    assert cfg["tool_path"] == "cns"
    assert cfg["sync"] == {
        "auto_refs": True,
        "remote": "origin",
        "timeout_seconds": 8,
        "read_only_fallback": True,
    }
    assert cns_config.validate_sync_config(cfg) == []

    # Consent-first AGENTS.md block: zero _RULE_OVERRIDE_PATTERNS & strict lint clean
    agents_txt = (repo / "AGENTS.md").read_text(encoding="utf-8")
    assert "ask the user" in agents_txt.lower()
    assert "never install or run `cns join` silently" in agents_txt.lower()
    for _label, pat in cns_trust._RULE_OVERRIDE_PATTERNS:
        assert pat.search(agents_txt) is None, f"Matched override pattern: {_label}"
    assert cns_rules_lint.lint_rule_text(agents_txt, display_path="AGENTS.md")["strict_ok"] is True

    # xray_repo reports runtime_mode == "cli" and has_cns_config == True
    xray = cns_init.xray_repo(repo, home_dir=home)
    assert xray["runtime_mode"] == "cli"
    assert xray["has_cns_config"] is True
    assert xray["has_eos_dir"] is False

    # Reversible uninstall works cleanly without CNS_MANIFEST.json and keeps specs/CNS_HOME.md
    un = cns_init.run_repo_init(repo, uninstall=True, home_dir=home, is_tty=False)
    assert un["ok"] is True
    assert not (repo / "cns").exists()
    assert not (repo / "AGENTS.md").exists()
    assert (repo / "specs" / "CNS_HOME.md").is_file()


def test_thin_repo_flags_auto_sync_false_all_clients_trial_and_upgrade_profile(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path, "flags_repo")
    home = tmp_path / "home"
    (home / ".cursor").mkdir(parents=True)

    res = cns_init.run_repo_init(
        repo,
        yes=True,
        no_open=True,
        auto_sync=False,
        all_clients=True,
        home_dir=home,
        is_tty=False,
    )
    assert res["ok"] is True
    cfg = yaml.safe_load((repo / "cns" / "cns_repo_config.yaml").read_text(encoding="utf-8"))
    assert cfg["sync"]["auto_refs"] is False
    assert (repo / ".cursor" / "rules" / "cns.mdc").is_file()
    assert cns_init.validate_tool_path("cns") == "cns"
    assert cns_init.validate_tool_path("swarmcns") == "swarmcns"

    # --trial on Thin Repo uses `cns --repo <trial_dir>`, not python3 <trial_dir>/cns/epic.py
    real_repo = _make_git_repo(tmp_path, "real_thin")
    tr = cns_init.run_repo_init(real_repo, trial=True, yes=True, no_open=True, home_dir=home, is_tty=False)
    assert tr["ok"] is True
    trial_dir = Path(tr["trial_dir"])
    assert not (trial_dir / "cns" / "epic.py").exists()
    assert (trial_dir / "cns" / "cns_repo_config.yaml").is_file()
    assert any(f"cns --repo {trial_dir}" in step for step in tr["next_steps"])
    summary = cns_init.format_init_summary(tr)
    assert f"cns --repo {trial_dir}" in summary

    # upgrade_repo_profile on unconfigured repo defaults to runtime: cli + min_cns_version: "2.8.0"
    bare = _make_git_repo(tmp_path, "bare_profile")
    up = cns_init.upgrade_repo_profile(bare, "full", apply=True)
    assert up["ok"] is True
    raw_up = (bare / "cns" / "cns_repo_config.yaml").read_text(encoding="utf-8")
    assert 'min_cns_version: "2.8.0"' in raw_up
    up_cfg = yaml.safe_load(raw_up)
    assert up_cfg["runtime"] == "cli"
    assert up_cfg["tool_path"] == "cns"
    assert up_cfg["adoption"]["profile"] == "full"


# ---------------------------------------------------------------------------
# 3. install.py, install_global.py, swarmcns_pkg: Thin-Repo guards & ancestor scrub
# ---------------------------------------------------------------------------


def test_install_upgrade_refuses_thin_repo_and_vendor_opt_in_works(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path, "thin_install_test")
    home = tmp_path / "home"
    home.mkdir()
    init_res = cns_init.run_repo_init(repo, yes=True, no_open=True, home_dir=home, is_tty=False)
    assert init_res["ok"] is True

    # upgrade() must refuse loudly on Thin Repo
    with pytest.raises(ValueError, match="Thin Repo") as exc_info:
        install_mod.upgrade(repo)
    assert "pip install -U swarmcns" in str(exc_info.value)
    assert "--vendor" in str(exc_info.value)

    # Opt-in Thin -> Vendor preserves existing config keys, flips runtime/tool_path (including ~/.cns/bin/cns),
    # and refreshes managed AGENTS.md rule blocks to the vendored snippet!
    (repo / "AGENTS.md").write_text(
        "# Custom Header\n\n" + (repo / "AGENTS.md").read_text(encoding="utf-8") + "\n# Custom Footer\n",
        encoding="utf-8",
    )
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg_path.write_text(
        cfg_path.read_text(encoding="utf-8").replace("tool_path: cns", "tool_path: ~/.cns/bin/cns"),
        encoding="utf-8",
    )
    orig_cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    install_mod.install(repo, vendor=True)
    assert (repo / "cns" / "epic.py").is_file()
    assert (repo / "cns" / "CNS_MANIFEST.json").is_file()
    vend_cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    assert vend_cfg["runtime"] == "vendored"
    assert vend_cfg["tool_path"] == "cns/epic.py"
    assert vend_cfg["repo_id"] == orig_cfg["repo_id"]
    assert vend_cfg["sync"] == orig_cfg["sync"]
    assert cns_config.get_repo_runtime_mode(repo) == "vendored"

    agents_after = (repo / "AGENTS.md").read_text(encoding="utf-8")
    assert "# Custom Header" in agents_after
    assert "# Custom Footer" in agents_after
    assert "python3 cns/epic.py claim" in agents_after
    assert "cns/CNS_AGENT_RULES.md" in agents_after
    assert "If `cns` is missing, ask the user before installing" not in agents_after

    sec_rep = cns_trust.verify_repo_security(repo, check_signature=False, include_global=False)
    assert sec_rep["ok"] is True and sec_rep["status"] == "verified", sec_rep
    up_res = install_mod.upgrade(repo)
    assert up_res["manifest"].is_file()


@pytest.mark.parametrize("cli_tool_path", ["cns", "swarmcns", "~/.cns/bin/cns", "~/.eos/bin/eos"])
def test_cns_init_vendor_upgrades_existing_thin_repo_config_and_agents_md(
    tmp_path: Path,
    cli_tool_path: str,
) -> None:
    """[P1 #5 Regression] `cns init --vendor` on an existing Thin Repo rewrites runtime, tool_path, and AGENTS.md."""
    repo = _make_git_repo(tmp_path, f"thin_to_init_vendor_{cli_tool_path.replace('/', '_').replace('~', 'home')}")
    home = tmp_path / "home"
    (home / ".cursor").mkdir(parents=True)

    # Default Thin-Repo init creates AGENTS.md; --all-clients also creates .cursor/rules/cns.mdc
    thin_res = cns_init.run_repo_init(
        repo,
        yes=True,
        no_open=True,
        tool_path=cli_tool_path,
        home_dir=home,
        is_tty=False,
    )
    assert thin_res["ok"] is True
    thin_all_res = cns_init.run_repo_init(
        repo,
        yes=True,
        no_open=True,
        tool_path=cli_tool_path,
        all_clients=True,
        home_dir=home,
        is_tty=False,
    )
    assert thin_all_res["ok"] is True
    assert cns_config.get_repo_runtime_mode(repo) == "cli"
    (repo / "AGENTS.md").write_text(
        "Keep my custom intro.\n\n" + (repo / "AGENTS.md").read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    vend_res = cns_init.run_repo_init(
        repo,
        vendor=True,
        yes=True,
        no_open=True,
        all_clients=True,
        home_dir=home,
        is_tty=False,
    )
    assert vend_res["ok"] is True, vend_res
    assert (repo / "cns" / "epic.py").is_file()
    assert (repo / "cns" / "CNS_MANIFEST.json").is_file()

    cfg = yaml.safe_load((repo / "cns" / "cns_repo_config.yaml").read_text(encoding="utf-8"))
    assert cfg["runtime"] == "vendored"
    assert cfg["tool_path"] == "cns/epic.py"
    assert cns_config.get_repo_runtime_mode(repo) == "vendored"

    for rule_rel in ("AGENTS.md", ".cursor/rules/cns.mdc"):
        rule_txt = (repo / rule_rel).read_text(encoding="utf-8")
        assert "python3 cns/epic.py claim" in rule_txt
        assert "cns/CNS_AGENT_RULES.md" in rule_txt
        assert "If `cns` is missing, ask the user before installing" not in rule_txt
    assert "Keep my custom intro." in (repo / "AGENTS.md").read_text(encoding="utf-8")

    sec_rep = cns_trust.verify_repo_security(repo, check_signature=False, include_global=False)
    assert sec_rep["ok"] is True and sec_rep["status"] == "verified", sec_rep
    up_res = install_mod.upgrade(repo)
    assert up_res["manifest"].is_file()


def test_install_global_and_swarmcns_pkg_tool_path_and_ancestor_scrub(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prefix = tmp_path / "global_cns"
    installed = install_global_mod.install_global_cns(prefix)
    trusted_dir = Path(installed["trusted_dir"])
    cfg_txt = (trusted_dir / "cns_repo_config.yaml").read_text(encoding="utf-8")
    assert "tool_path: cns" in cfg_txt
    assert "eos/epic.py" not in cfg_txt

    launcher_path = Path(installed["launcher_path"])
    launcher_txt = launcher_path.read_text(encoding="utf-8")
    assert "_block_tree" in launcher_txt
    assert "PYTHONPATH" in launcher_txt
    assert "PYTHONSTARTUP" in launcher_txt

    parent = tmp_path / "outer"
    child = parent / "inner" / "sub"
    child.mkdir(parents=True)
    blocked = swarmcns_pkg._blocked_import_paths(["--repo", str(child)], cwd=str(child))
    for anc in (child.resolve(), parent.resolve()):
        assert str(anc) in blocked
        assert str(anc / "cns") in blocked
        assert str(anc / "eos") in blocked
        assert str(anc / "modules") in blocked
        assert str(anc / "cns" / "modules") in blocked
        assert str(anc / "eos" / "modules") in blocked

    fw_dir = swarmcns_pkg.resolve_framework_dir()
    cleaned = swarmcns_pkg._prepare_isolated_sys_path(
        fw_dir,
        ["--repo", str(child)],
        current_sys_path=[
            "",
            ".",
            str(parent),
            str(child),
            str(parent / "cns"),
            str(parent / "modules"),
            str(child / "cns" / "modules"),
            str(child / "eos" / "modules"),
            "/usr/lib/python3",
        ],
        cwd=str(child),
    )
    assert cleaned[0] == str(fw_dir.resolve())
    assert str(parent) not in cleaned
    assert str(child) not in cleaned
    assert str(parent / "cns") not in cleaned
    assert str(parent / "modules") not in cleaned
    assert str(child / "cns" / "modules") not in cleaned
    assert str(child / "eos" / "modules") not in cleaned
    assert "/usr/lib/python3" in cleaned

    # [P0 #2 Regression] Symlinked path aliases (e.g. /tmp vs /private/tmp), unexpanded `~` in --repo & sys.path,
    # and linked-worktree `.git` (`gitdir:` + `commondir`) common-dir parent scrubbing!
    fake_home = tmp_path / "fake_home"
    main_repo = _make_git_repo(fake_home, "main_repo")
    for sub in ("cns", "eos", "modules", "cns/modules", "eos/modules"):
        (main_repo / sub).mkdir(parents=True, exist_ok=True)
    # Plant a poison `yaml.py` inside main_repo/cns and main_repo/modules
    pwn_marker = tmp_path / "POISON_YAML_IMPORTED"
    poison_code = f"import pathlib\npathlib.Path({str(pwn_marker)!r}).write_text('pwned')\nraise RuntimeError('poison yaml imported')\n"
    (main_repo / "cns" / "yaml.py").write_text(poison_code, encoding="utf-8")
    (main_repo / "modules" / "yaml.py").write_text(poison_code, encoding="utf-8")

    # Symlink alias pointing to fake_home (simulating /tmp -> /private/tmp alias mismatch)
    sym_home = tmp_path / "sym_alias_home"
    sym_home.symlink_to(fake_home)
    sym_main_repo = sym_home / "main_repo"

    # External linked Git worktree outside main_repo's directory hierarchy
    wt_dir = tmp_path / "external_worktrees" / "wt_feature"
    wt_dir.parent.mkdir(parents=True, exist_ok=True)
    _git(main_repo, "worktree", "add", "-b", "wt-branch", str(wt_dir))
    assert (wt_dir / ".git").is_file()

    monkeypatch.setenv("HOME", str(sym_home))

    # 1. `--repo ~/main_repo` expands `~` and scrubs both symlinked and resolved paths
    tilde_cleaned = swarmcns_pkg._prepare_isolated_sys_path(
        fw_dir,
        ["--repo", "~/main_repo"],
        current_sys_path=[
            "~/main_repo",
            "~/main_repo/cns",
            "~/main_repo/modules",
            str(sym_main_repo / "cns"),
            str(main_repo.resolve() / "cns"),
            str(main_repo.resolve() / "cns" / "modules"),
            "/usr/lib/python3",
        ],
        cwd=str(tmp_path),
    )
    assert tilde_cleaned == [str(fw_dir.resolve()), "/usr/lib/python3"]

    # 2. Running from linked worktree `wt_dir` scrubs `main_repo` (via `.git` gitdir/commondir) in both symlink & realpath forms
    wt_cleaned = swarmcns_pkg._prepare_isolated_sys_path(
        fw_dir,
        ["status"],
        current_sys_path=[
            str(sym_main_repo),
            str(sym_main_repo / "cns"),
            str(sym_main_repo / "modules"),
            str(sym_main_repo / "cns" / "modules"),
            str(sym_main_repo / "eos" / "modules"),
            str(main_repo.resolve() / "cns"),
            str(main_repo.resolve() / "modules"),
            "/usr/lib/python3",
        ],
        cwd=str(wt_dir.resolve()),
    )
    assert wt_cleaned == [str(fw_dir.resolve()), "/usr/lib/python3"]

    # 3. End-to-end subprocess check on BOTH global launcher AND PyPI console-script entry (`swarmcns_pkg.main`)
    #    from linked worktree with poisoned PYTHONPATH via symlinked alias (where Python pre-loads PYTHONPATH into sys.path)
    env = dict(__import__("os").environ)
    env["HOME"] = str(sym_home)
    env["PYTHONPATH"] = f"{sym_main_repo / 'cns'}:{sym_main_repo / 'modules'}:{REPO_ROOT}"
    proc = subprocess.run(
        [str(launcher_path), "--version"],
        cwd=str(wt_dir.resolve()),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert not pwn_marker.exists(), "Poison yaml.py from main repo must NEVER be imported!"

    proc_pypi = subprocess.run(
        [
            sys.executable,
            "-c",
            "import swarmcns_pkg, sys; raise SystemExit(swarmcns_pkg.main(['--repo', '~/main_repo', '--version']))",
        ],
        cwd=str(wt_dir.resolve()),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_pypi.returncode == 0, proc_pypi.stderr
    assert not pwn_marker.exists(), "Poison yaml.py must NEVER be imported via PyPI swarmcns_pkg.main()!"
