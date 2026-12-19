"""Regression tests for Cold @verifier Round-3 finding P2-R3-1 (global home PermissionError)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_autopilot_kernel
import cns_chat_store
import cns_config
import cns_email_cos
import cns_factory
import cns_finops
import cns_llm_router
import cns_privacy
import cns_reflex
import cns_trust
import epic


_GLOBAL_ENV_KEYS = (
    "CNS_GLOBAL_HOME",
    "EOS_GLOBAL_HOME",
    "CNS_HOME",
    "EOS_HOME",
    "CNS_GLOBAL_SETTINGS_PATH",
    "EOS_GLOBAL_SETTINGS_PATH",
    "CNS_MASTER_POLICY_PATH",
    "EOS_MASTER_POLICY_PATH",
)


def _clear_global_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in _GLOBAL_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def _install_global_home_permission_error(
    monkeypatch: pytest.MonkeyPatch,
    fake_home: Path,
    *,
    fail_resolve: bool = False,
    fail_islink: bool = False,
) -> None:
    blocked_roots = (fake_home / ".cns", fake_home / ".eos")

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
    orig_os_islink = os.path.islink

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

    def _os_islink(path: object):
        if fail_islink and _is_blocked(str(path)):
            raise PermissionError(1, "Operation not permitted", str(path))
        return orig_os_islink(path)

    monkeypatch.setattr(Path, "exists", _exists)
    monkeypatch.setattr(Path, "is_symlink", _is_symlink)
    monkeypatch.setattr(Path, "is_file", _is_file)
    monkeypatch.setattr(Path, "is_dir", _is_dir)
    if fail_resolve:
        monkeypatch.setattr(Path, "resolve", _resolve)
    monkeypatch.setattr(Path, "read_text", _read_text)
    if fail_islink:
        monkeypatch.setattr(os.path, "islink", _os_islink)


def _seed_minimal_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "privacy:\n  repo_posture: public\n",
        encoding="utf-8",
    )
    return repo


@pytest.mark.parametrize("fail_resolve", [False, True])
def test_p2_r3_1_global_path_helpers_survive_permission_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    fail_resolve: bool,
) -> None:
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    _clear_global_env(monkeypatch)
    _install_global_home_permission_error(
        monkeypatch,
        fake_home,
        fail_resolve=fail_resolve,
        fail_islink=True,
    )

    expected_cns = fake_home / ".cns"
    if not fail_resolve:
        expected_cns_res = expected_cns.resolve()
    else:
        expected_cns_res = expected_cns

    assert cns_trust.global_eos_home() == expected_cns
    assert cns_trust.trusted_manifest_default_path() == expected_cns / "trusted" / "OFFICIAL_MANIFEST.json"

    assert cns_config.global_home_dir() == expected_cns_res
    assert cns_config.global_home_dir(for_write=True) == expected_cns_res
    assert cns_config.resolve_global_file("settings.json") == expected_cns_res / "settings.json"
    assert cns_config.resolve_global_file("local_policy.json") == expected_cns_res / "local_policy.json"
    assert cns_config._raw_master_policy_path() == expected_cns / "master_policy.yaml"

    assert cns_factory._raw_master_policy_path() == expected_cns / "master_policy.yaml"
    assert cns_factory._resolve_master_policy_safe(None) == {}

    assert cns_privacy._global_eos_dir() == expected_cns_res

    assert cns_autopilot_kernel._raw_global_eos_dir() == expected_cns
    assert cns_autopilot_kernel._ensure_safe_global_eos_dir(create=False) == expected_cns
    assert cns_autopilot_kernel._effective_master_policy_dict() == {}

    assert cns_chat_store._global_settings_path() == expected_cns_res / "settings.json"
    assert cns_finops.global_pricing_path() == expected_cns / "pricing.json"
    assert cns_llm_router._global_settings_path() == expected_cns_res / "settings.json"
    assert cns_reflex._raw_master_policy_path() == expected_cns / "master_policy.yaml"
    assert cns_reflex._load_master_policy_for_reflex() == {}


def test_p2_r3_1_optional_global_reads_and_doctor_survive_permission_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    repo = _seed_minimal_repo(tmp_path)
    _clear_global_env(monkeypatch)
    _install_global_home_permission_error(
        monkeypatch,
        fake_home,
        fail_resolve=True,
        fail_islink=True,
    )

    rc = epic.main(["doctor", "--repo", str(repo)])
    out = capsys.readouterr()
    assert rc in (0, 1), f"unexpected exit {rc}: {out.out}\n{out.err}"
    assert "PermissionError" not in out.err

    policy = cns_config.load_local_policy(repo)
    assert policy["allowed_transports"] == []
    assert policy["allowed_plugins"] == []
    assert cns_config.load_master_policy() == {}
    assert cns_config._read_optional_json_dict(fake_home / ".cns" / "settings.json") == {}

    chat_cfg = cns_chat_store.load_settings(repo)
    assert isinstance(chat_cfg, dict) and chat_cfg.get("provider")

    pricing = cns_finops.load_pricing_table(repo)
    assert isinstance(pricing, dict) and pricing.get("source") == "default_fallback"

    models_cfg = cns_llm_router.load_effective_models_config(repo)
    assert isinstance(models_cfg, dict) and models_cfg.get("active_preset") == "local_only"

    repo_prof, global_prof = cns_autopilot_kernel.profile_search_dirs(repo)
    assert repo_prof is not None
    assert global_prof == fake_home / ".cns" / "autopilot_profiles"

    plist = cns_email_cos.render_launchd_plist(repo, "dashboard")
    assert "plist" in plist


def test_p2_r3_1_normal_dual_read_fallback_to_legacy_eos_preserved(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    fake_home = tmp_path / "home"
    eos_dir = fake_home / ".eos"
    eos_dir.mkdir(parents=True)
    for name in ("settings.json", "pricing.json", "master_policy.yaml"):
        (eos_dir / name).write_text("{}\n", encoding="utf-8")

    _clear_global_env(monkeypatch)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))

    assert cns_trust.global_eos_home() == eos_dir
    assert cns_config.global_home_dir() == eos_dir.resolve()
    assert cns_config.resolve_global_file("settings.json") == (eos_dir / "settings.json").resolve()
    assert cns_config._raw_master_policy_path() == eos_dir / "master_policy.yaml"
    assert cns_factory._raw_master_policy_path() == eos_dir / "master_policy.yaml"
    assert cns_privacy._global_eos_dir() == eos_dir.resolve()
    assert cns_autopilot_kernel._raw_global_eos_dir() == eos_dir
    assert cns_chat_store._global_settings_path() == (eos_dir / "settings.json").resolve()
    assert cns_finops.global_pricing_path() == eos_dir / "pricing.json"
    assert cns_llm_router._global_settings_path() == (eos_dir / "settings.json").resolve()
    assert cns_reflex._raw_master_policy_path() == eos_dir / "master_policy.yaml"


def test_p2_r3_1_explicit_non_global_paths_still_raise_permission_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    blocked_file = tmp_path / "repo_local_policy.json"
    orig_is_file = Path.is_file

    def _deny_target(self: Path, *args, **kwargs):
        if self == blocked_file:
            raise PermissionError(1, "Operation not permitted", str(self))
        return orig_is_file(self, *args, **kwargs)

    monkeypatch.setattr(Path, "is_file", _deny_target)

    with pytest.raises(PermissionError):
        cns_config._read_policy_json(blocked_file)
    with pytest.raises(PermissionError):
        cns_config.load_master_policy(path=blocked_file)
    with pytest.raises(PermissionError):
        cns_finops._read_pricing_file(blocked_file)
