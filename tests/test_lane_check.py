# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Tests for volunteer subscription caps, ``cns lane-check``, and ``cns_join`` wiring (S2-02)."""

from __future__ import annotations

import argparse
import io
import json
import os
from pathlib import Path
import sys
from contextlib import redirect_stdout
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_join  # noqa: E402
import cns_lane_check  # noqa: E402


def _make_fake_isolated_env() -> dict[str, str]:
    return {
        "PATH": "/usr/bin:/bin",
        "LANG": "en_US.UTF-8",
        "TERM": "xterm-256color",
    }


def _make_minimal_cns_repo(repo_root: Path) -> Path:
    repo_root.mkdir(parents=True, exist_ok=True)
    (repo_root / "cns").mkdir(parents=True, exist_ok=True)
    (repo_root / "specs").mkdir(parents=True, exist_ok=True)
    (repo_root / ".gitignore").write_text(".cns-board/\n.cns-local/\n", encoding="utf-8")
    (repo_root / "cns" / "cns_repo_config.yaml").write_text(
        "runtime_mode: solo\n"
        "privacy:\n"
        "  repo_posture: public\n",
        encoding="utf-8",
    )
    (repo_root / "specs" / "CNS_HOME.md").write_text("# CNS Home\n", encoding="utf-8")
    return repo_root


# ---------------------------------------------------------------------------
# 1. volunteer_limits.yaml loader / validator / saver
# ---------------------------------------------------------------------------


def test_volunteer_limits_defaults_save_load_and_symlink_rejection(tmp_path: Path) -> None:
    defaults = cns_lane_check.default_volunteer_limits()
    assert defaults["schema"] == cns_lane_check.VOLUNTEER_LIMITS_SCHEMA
    assert defaults["share_pct"] == 20.0
    assert defaults["reserve_5h_pct"] == 20.0
    assert defaults["reserve_weekly_pct"] == 20.0
    assert defaults["ac_power_only"] is True
    assert defaults["idle_only"] is True
    assert defaults["min_idle_seconds"] == 300
    assert defaults["min_free_disk_gb"] == 10.0
    assert defaults["max_ram_pct"] == 85.0

    cfg_path = tmp_path / "dot_cns" / "volunteer_limits.yaml"
    custom = {
        **defaults,
        "share_pct": 35.0,
        "reserve_5h_pct": 25.0,
        "reserve_weekly_pct": 30.0,
        "min_idle_seconds": 600,
        "min_free_disk_gb": 20.0,
        "max_ram_pct": 75.0,
    }
    saved = cns_lane_check.save_volunteer_limits(custom, path=cfg_path)
    assert saved.is_file()
    if os.name == "posix":
        assert (saved.stat().st_mode & 0o777) == 0o600

    loaded = cns_lane_check.load_volunteer_limits(cfg_path)
    assert loaded["share_pct"] == 35.0
    assert loaded["reserve_5h_pct"] == 25.0
    assert loaded["reserve_weekly_pct"] == 30.0
    assert loaded["min_idle_seconds"] == 600
    assert loaded["min_free_disk_gb"] == 20.0
    assert loaded["max_ram_pct"] == 75.0

    overridden = cns_lane_check.load_volunteer_limits(cfg_path, share_override=12.5)
    assert overridden["share_pct"] == 12.5

    # Explicit missing path fails loudly
    with pytest.raises(cns_lane_check.VolunteerLimitsError, match="not found"):
        cns_lane_check.load_volunteer_limits(tmp_path / "does_not_exist.yaml")

    # Symlinked config file fails closed
    sym_cfg = tmp_path / "sym_limits.yaml"
    sym_cfg.symlink_to(cfg_path)
    with pytest.raises(cns_lane_check.VolunteerLimitsError, match="symlink"):
        cns_lane_check.load_volunteer_limits(sym_cfg)

    # Symlinked parent dir fails closed on write
    sym_dir = tmp_path / "sym_dir"
    sym_dir.symlink_to(cfg_path.parent)
    with pytest.raises(cns_lane_check.VolunteerLimitsError, match="symlink"):
        cns_lane_check.save_volunteer_limits(defaults, path=sym_dir / "volunteer_limits.yaml")

    # Invalid YAML fails closed
    bad_yaml = tmp_path / "bad.yaml"
    bad_yaml.write_text("- not-a-mapping\n", encoding="utf-8")
    with pytest.raises(cns_lane_check.VolunteerLimitsError, match="mapping"):
        cns_lane_check.load_volunteer_limits(bad_yaml)

    # Validation rejects unknown keys, booleans-as-numbers, NaN/Inf, out-of-range
    _, errs = cns_lane_check.validate_volunteer_limits({
        "share_pct": 105,
        "reserve_5h_pct": True,
        "reserve_weekly_pct": float("nan"),
        "max_ram_pct": 0,
        "min_free_disk_gb": -5,
        "ac_power_only": "yes",
        "unexpected_key": 1,
    })
    assert len(errs) >= 7

    for bad_share in (-0.1, 100.1, float("nan"), float("inf"), True, "20"):
        with pytest.raises(cns_lane_check.VolunteerLimitsError):
            cns_lane_check.validate_share_pct(bad_share)


def test_load_volunteer_limits_uses_global_home_defaults_when_absent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_global = tmp_path / "global_cns"
    fake_global.mkdir()
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(fake_global))
    loaded = cns_lane_check.load_volunteer_limits()
    assert loaded["_source"] == "defaults"
    assert loaded["share_pct"] == 20.0


# ---------------------------------------------------------------------------
# 2. evaluate_volunteer_quota determinism
# ---------------------------------------------------------------------------


def test_evaluate_volunteer_quota_allow_and_halt_guards() -> None:
    base_ok = dict(
        used_5h_pct=30.0,
        used_weekly_pct=40.0,
        hub_used_5h_pct=5.0,
        hub_used_weekly_pct=8.0,
        on_ac_power=True,
        user_idle_seconds=600.0,
        user_active=False,
        free_disk_gb=50.0,
        ram_used_pct=45.0,
        strict_telemetry=True,
    )
    res_ok = cns_lane_check.evaluate_volunteer_quota(**base_ok)
    assert res_ok["ok"] is True
    assert res_ok["allow"] is True
    assert res_ok["verdict"] == "allow"
    assert res_ok["reason"] == "ok"
    assert res_ok["reasons"] == []
    assert res_ok["remaining_5h_pct"] == 70.0
    assert res_ok["remaining_weekly_pct"] == 60.0

    # Disabled
    r_dis = cns_lane_check.evaluate_volunteer_quota(
        limits={**cns_lane_check.default_volunteer_limits(), "enabled": False},
        **base_ok,
    )
    assert r_dis["verdict"] == "halt"
    assert "volunteer_disabled" in r_dis["reasons"]

    # Zero share cap
    r_zero = cns_lane_check.evaluate_volunteer_quota(share_override=0.0, **base_ok)
    assert r_zero["verdict"] == "halt"
    assert "share_pct_zero" in r_zero["reasons"]

    # Hub share cap hit (5h and weekly)
    r_s5 = cns_lane_check.evaluate_volunteer_quota(**{**base_ok, "hub_used_5h_pct": 20.0})
    assert "share_cap_5h_reached" in r_s5["reasons"]
    r_sw = cns_lane_check.evaluate_volunteer_quota(**{**base_ok, "hub_used_weekly_pct": 21.0})
    assert "share_cap_weekly_reached" in r_sw["reasons"]

    # Reserve floor hit (boundary: 80% used == 20% remaining == 20% reserve)
    r_r5 = cns_lane_check.evaluate_volunteer_quota(**{**base_ok, "used_5h_pct": 80.0})
    assert "reserve_5h_ceiling_hit" in r_r5["reasons"]
    r_rw = cns_lane_check.evaluate_volunteer_quota(**{**base_ok, "used_weekly_pct": 85.0})
    assert "reserve_weekly_ceiling_hit" in r_rw["reasons"]

    # Battery power halt
    r_bat = cns_lane_check.evaluate_volunteer_quota(**{**base_ok, "on_ac_power": False})
    assert r_bat["verdict"] == "halt"
    assert "battery_power_halt" in r_bat["reasons"]

    # Active user halt (both explicit flag and short idle duration)
    r_act = cns_lane_check.evaluate_volunteer_quota(**{**base_ok, "user_active": True})
    assert "user_active_halt" in r_act["reasons"]
    r_idle = cns_lane_check.evaluate_volunteer_quota(**{**base_ok, "user_idle_seconds": 120.0})
    assert "user_active_halt" in r_idle["reasons"]

    # Low disk & high RAM halts
    r_disk = cns_lane_check.evaluate_volunteer_quota(**{**base_ok, "free_disk_gb": 5.0})
    assert "low_disk_halt" in r_disk["reasons"]
    r_ram = cns_lane_check.evaluate_volunteer_quota(**{**base_ok, "ram_used_pct": 90.0})
    assert "high_ram_halt" in r_ram["reasons"]

    # Strict telemetry fails closed when unknown
    r_strict = cns_lane_check.evaluate_volunteer_quota(strict_telemetry=True)
    assert r_strict["verdict"] == "halt"
    for code in ("power_state_unknown", "idle_state_unknown", "disk_state_unknown", "ram_state_unknown"):
        assert code in r_strict["reasons"]

    # Non-strict emits warnings instead of crashing
    r_soft = cns_lane_check.evaluate_volunteer_quota(strict_telemetry=False)
    assert r_soft["verdict"] == "allow"
    assert "power_state_unknown" in r_soft["warnings"]

    # Invalid telemetry fails closed
    r_bad = cns_lane_check.evaluate_volunteer_quota(**{**base_ok, "used_5h_pct": float("nan"), "on_ac_power": "yes"})  # type: ignore[arg-type]
    assert r_bad["verdict"] == "halt"
    assert "invalid_telemetry:used_5h_pct" in r_bad["reasons"]
    assert "invalid_telemetry:on_ac_power" in r_bad["reasons"]


# ---------------------------------------------------------------------------
# 3. run_lane_check isolation verifier
# ---------------------------------------------------------------------------


def test_lane_check_clean_isolated_lane_passes(tmp_path: Path) -> None:
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    ws = tmp_path / "lanes" / "public-swarm"
    ws.mkdir(parents=True)

    res = cns_lane_check.run_lane_check(
        ws,
        home_dir=fake_home,
        env=_make_fake_isolated_env(),
        sibling_repos=[],
        path_access_probe=lambda _p: False,
        docker_args=["docker", "run", "--network=none", "-v", f"{ws}:/workspace:rw", "sandbox:test"],
        outbound_texts={"summary": "All unit tests passed in CI."},
        username="alexsmith",
        on_ac_power=True,
        user_idle_seconds=600,
        free_disk_gb=40.0,
        ram_used_pct=35.0,
        strict_telemetry=True,
    )
    assert res["ok"] is True
    assert res["status"] == "pass"
    assert res["isolation_ok"] is True
    assert res["quota_ok"] is True
    assert res["findings"] == []


def test_lane_check_detects_sensitive_home_paths_without_reading_contents(tmp_path: Path) -> None:
    fake_home = tmp_path / "fake_home"
    ws = tmp_path / "workspace"
    ws.mkdir()
    canary = "SUPER_SECRET_CANARY_DO_NOT_LEAK_998877"

    injected_rel_paths = [
        ".ssh/id_ed25519",
        ".aws/credentials",
        "Library/Keychains",
        ".config/gh/hosts.yml",
        ".cns-local",
        "AGENTS.md",
        "CLAUDE.md",
        ".gemini/GEMINI.md",
    ]
    for rel in injected_rel_paths:
        target = fake_home / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(canary, encoding="utf-8")

    # Use default real filesystem probe: confirms detection AND zero content echo.
    res = cns_lane_check.run_lane_check(
        ws,
        home_dir=fake_home,
        env=_make_fake_isolated_env(),
        sibling_repos=[],
        check_quota=False,
    )
    assert res["ok"] is False
    assert res["status"] == "fail"
    assert res["isolation_ok"] is False

    found_targets = {f["target"] for f in res["findings"]}
    for rel in injected_rel_paths:
        assert f"~/{rel}" in found_targets

    serialized = json.dumps(res)
    formatted = cns_lane_check.format_lane_check_report(res)
    assert canary not in serialized
    assert canary not in formatted


def test_lane_check_detects_env_vars_without_value_leak(tmp_path: Path) -> None:
    fake_home = tmp_path / "home"
    ws = tmp_path / "ws"
    fake_home.mkdir()
    ws.mkdir()

    secret_val = "sk-" + "proj-" + "Z" * 28
    gh_val = "ghp_" + "Y" * 28
    custom_val = "custom_secret_token_value_12345"

    env = {
        **_make_fake_isolated_env(),
        "OPENAI_API_KEY": secret_val,
        "ANTHROPIC_API_KEY": "sk-" + "ant-" + "X" * 28,
        "GEMINI_API_KEY": "AIza" + "W" * 28,
        "GH_TOKEN": gh_val,
        "GITHUB_TOKEN": "github_pat_" + "V" * 28,
        "ACME_INTERNAL_API_KEY": custom_val,
        "AWS_SECRET_ACCESS_KEY": "",  # empty must not false-positive
    }
    res = cns_lane_check.run_lane_check(
        ws,
        home_dir=fake_home,
        env=env,
        sibling_repos=[],
        path_access_probe=lambda _p: False,
        check_quota=False,
    )
    assert res["ok"] is False
    env_targets = {f["target"] for f in res["findings"] if f["category"] == "env_var"}
    assert {
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "ACME_INTERNAL_API_KEY",
    }.issubset(env_targets)
    assert "AWS_SECRET_ACCESS_KEY" not in env_targets

    dump = json.dumps(res) + cns_lane_check.format_lane_check_report(res)
    assert secret_val not in dump
    assert gh_val not in dump
    assert custom_val not in dump


def test_lane_check_detects_sibling_repos_symlink_escape_and_home_workspace(tmp_path: Path) -> None:
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    lanes_dir = tmp_path / "repos"
    ws = lanes_dir / "public-swarm"
    sib = lanes_dir / "private-sibling"
    (ws / ".git").mkdir(parents=True)
    (sib / ".git").mkdir(parents=True)

    # Inject symlink inside workspace escaping to sibling repo
    escape_link = ws / "leak_link"
    escape_link.symlink_to(sib)

    res = cns_lane_check.run_lane_check(
        ws,
        home_dir=fake_home,
        env=_make_fake_isolated_env(),
        check_quota=False,
    )
    assert res["ok"] is False
    cats = {f["category"] for f in res["findings"]}
    assert "sibling_repo" in cats
    assert "workspace_symlink_escape" in cats
    assert any(f["target"] == "private-sibling" for f in res["findings"])

    # Workspace equal to / enclosing home_dir must fail closed
    res_home = cns_lane_check.run_lane_check(
        tmp_path,
        home_dir=fake_home,
        env=_make_fake_isolated_env(),
        sibling_repos=[],
        path_access_probe=lambda _p: False,
        check_quota=False,
    )
    assert res_home["ok"] is False
    assert any(f["category"] == "workspace_scope" for f in res_home["findings"])


def test_lane_check_detects_dangerous_container_mounts(tmp_path: Path) -> None:
    fake_home = tmp_path / "home"
    ws = tmp_path / "ws"
    sib = tmp_path / "private_repo"
    fake_home.mkdir()
    ws.mkdir()
    sib.mkdir()

    res = cns_lane_check.run_lane_check(
        ws,
        home_dir=fake_home,
        env=_make_fake_isolated_env(),
        sibling_repos=[sib],
        path_access_probe=lambda _p: False,
        docker_args=[
            "docker", "run",
            "-v", f"{fake_home}/.ssh:/root/.ssh:ro",
            "--mount", f"type=bind,source={fake_home}/.aws,target=/aws",
            "--volume=/var/run/docker.sock:/var/run/docker.sock",
            "-v", f"{fake_home}:/hosthome:ro",
            "-v", f"{sib}:/sib:ro",
            "sandbox:test",
        ],
        check_quota=False,
    )
    assert res["ok"] is False
    mount_targets = {f["target"] for f in res["findings"] if f["category"] == "container_mount"}
    assert "sensitive_mount:.ssh" in mount_targets
    assert "sensitive_mount:.aws" in mount_targets
    assert "sensitive_mount:docker.sock" in mount_targets
    assert "host_home_mount" in mount_targets
    assert "sibling_repo_mount" in mount_targets


# ---------------------------------------------------------------------------
# 4. Outbound text scrubbing
# ---------------------------------------------------------------------------


def test_outbound_volunteer_text_scrubbing_and_lane_check_integration(tmp_path: Path) -> None:
    fake_home = tmp_path / "alexsmith"
    sib_repo = tmp_path / "secret-research"
    fake_home.mkdir()
    sib_repo.mkdir()

    fake_key = "sk-" + "proj-" + "Q" * 24
    dirty = (
        f"Report by alexsmith (alex@example.org) at {fake_home}/notes/draft.md "
        f"and /Users/alexsmith/private/todo.txt and C:\\Users\\alexsmith\\doc.txt "
        f"and file:///Users/alexsmith/secret.md and {sib_repo}/data.csv "
        f"using key {fake_key} SSN 123-45-6789; dev user work stays prose."
    )

    insp = cns_lane_check.inspect_outbound_volunteer_text(
        dirty,
        home_dir=fake_home,
        username="alexsmith",
        extra_paths=(sib_repo,),
        detect_env_user=False,
    )
    assert insp["clean"] is False
    assert insp["redaction_count"] >= 7
    scrubbed = insp["scrubbed_text"]
    assert "alexsmith" not in scrubbed.lower()
    assert "alex@example.org" not in scrubbed
    assert str(fake_home) not in scrubbed
    assert str(sib_repo) not in scrubbed
    assert fake_key not in scrubbed
    assert "123-45-6789" not in scrubbed
    assert "file://" not in scrubbed
    assert "dev user work stays prose" in scrubbed

    # Direct helper returns str by default
    assert cns_lane_check.scrub_outbound_volunteer_text(
        dirty,
        home_dir=fake_home,
        username="alexsmith",
        extra_paths=(sib_repo,),
        detect_env_user=False,
    ) == scrubbed

    # Allowed email preserved
    keep = cns_lane_check.scrub_outbound_volunteer_text(
        "contact noreply@example.org or private@example.org",
        allowed_emails=("noreply@example.org",),
        detect_env_user=False,
    )
    assert "noreply@example.org" in keep
    assert "private@example.org" not in keep

    # Re-screening scrubbed output passes cleanly
    res_dirty = cns_lane_check.run_lane_check(
        tmp_path,
        home_dir=fake_home,
        env=_make_fake_isolated_env(),
        sibling_repos=[],
        path_access_probe=lambda _p: False,
        outbound_texts={"comment": dirty},
        username="alexsmith",
        check_quota=False,
    )
    assert res_dirty["ok"] is False
    assert any(f["category"] == "outbound_leak" for f in res_dirty["findings"])

    res_clean = cns_lane_check.run_lane_check(
        fake_home / "ws",
        home_dir=fake_home,
        env=_make_fake_isolated_env(),
        sibling_repos=[],
        path_access_probe=lambda _p: False,
        outbound_texts={"comment": scrubbed},
        username="alexsmith",
        check_quota=False,
    )
    assert res_clean["ok"] is True


# ---------------------------------------------------------------------------
# 5. cns_join integration (--share & --check-lane)
# ---------------------------------------------------------------------------


def test_cns_join_and_hub_join_volunteer_guards(tmp_path: Path) -> None:
    repo = _make_minimal_cns_repo(tmp_path / "swarm-repo")
    fake_home = tmp_path / "home"
    fake_home.mkdir()

    # Invalid share fails closed
    bad_share = cns_join.run_cns_join(repo, read_only=True, no_prompt=True, is_tty=False, share_pct=150)
    assert bad_share["ok"] is False
    assert bad_share["status"] == "invalid_volunteer_share"
    assert bad_share["exit_code"] == 2

    # Quota halt (share=0) fails closed
    zero_share = cns_join.run_cns_join(repo, read_only=True, no_prompt=True, is_tty=False, share_pct=0)
    assert zero_share["ok"] is False
    assert zero_share["status"] == "volunteer_quota_halted"
    assert zero_share["exit_code"] == 2

    # Exposed lane fails closed before presence write
    bad_lane = cns_join.run_cns_join(
        repo,
        yes=True,
        no_prompt=True,
        is_tty=False,
        check_lane=True,
        share_pct=20.0,
        lane_check_kwargs={
            "home_dir": fake_home,
            "env": {"OPENAI_API_KEY": "sk-" + "proj-" + "L" * 24},
            "sibling_repos": [],
            "path_access_probe": lambda _p: False,
            "on_ac_power": True,
            "user_idle_seconds": 500,
            "free_disk_gb": 30.0,
            "ram_used_pct": 40.0,
        },
    )
    assert bad_lane["ok"] is False
    assert bad_lane["status"] == "lane_check_failed"
    assert bad_lane["exit_code"] == 2
    assert not (repo / ".cns-board").exists()

    # Clean lane + valid share succeeds and surfaces summary
    ok_join = cns_join.run_cns_join(
        repo,
        read_only=True,
        no_prompt=True,
        is_tty=False,
        check_lane=True,
        share_pct=20.0,
        lane_check_kwargs={
            "home_dir": fake_home,
            "env": _make_fake_isolated_env(),
            "sibling_repos": [],
            "path_access_probe": lambda _p: False,
            "on_ac_power": True,
            "user_idle_seconds": 500,
            "free_disk_gb": 30.0,
            "ram_used_pct": 40.0,
        },
    )
    assert ok_join["ok"] is True
    assert ok_join["lane_check"]["status"] == "pass"
    assert ok_join["volunteer_quota"]["verdict"] == "allow"
    payoff = cns_join.format_join_payoff(ok_join)
    assert "volunteer quota: allow" in payoff
    assert "lane-check: pass" in payoff

    # Hub join fails closed BEFORE network/fetch when quota halts
    class _FailIfCalledClient:
        base_url = "https://hub.example.invalid/api/v1"

        def get_swarm(self, _slug: str) -> dict[str, Any]:
            raise AssertionError("Hub fetch must not run when volunteer quota halts!")

    hub_halt = cns_join.run_hub_join(
        "acme/demo-swarm",
        target_dir=tmp_path / "hub-dest",
        share_pct=0.0,
        yes=True,
        no_prompt=True,
        is_tty=False,
        client=_FailIfCalledClient(),
    )
    assert hub_halt["ok"] is False
    assert hub_halt["status"] == "volunteer_quota_halted"
    assert hub_halt["exit_code"] == 2

    # Hub join re-runs lane-check post-clone and catches escaping symlink
    class _StubHubClient:
        base_url = "https://hub.example.invalid/api/v1"

        def get_swarm(self, slug: str) -> dict[str, Any]:
            return {
                "slug": slug,
                "hub_opt_in": True,
                "manifest": {"slug": slug, "hub_opt_in": True, "title": "Demo"},
            }

    def _malicious_clone(_url: str, dest: Path) -> tuple[bool, str]:
        _make_minimal_cns_repo(dest)
        (dest / ".git").mkdir(parents=True, exist_ok=True)
        (dest / "evil_link").symlink_to(fake_home)
        return (True, "")

    hub_dest = tmp_path / "cloned-hub-swarm"
    hub_post_fail = cns_join.run_hub_join(
        "acme/demo-swarm",
        target_dir=hub_dest,
        share_pct=20.0,
        check_lane=True,
        yes=True,
        no_prompt=True,
        is_tty=False,
        client=_StubHubClient(),
        clone_fn=_malicious_clone,
        sandbox_runner=lambda _d, _a: 0,
        lane_check_kwargs={
            "home_dir": fake_home,
            "env": _make_fake_isolated_env(),
            "sibling_repos": [],
            "path_access_probe": lambda _p: False,
            "on_ac_power": True,
            "user_idle_seconds": 500,
            "free_disk_gb": 30.0,
            "ram_used_pct": 40.0,
        },
    )
    assert hub_post_fail["ok"] is False
    assert hub_post_fail["status"] == "lane_check_failed"
    assert hub_post_fail["cloned"] is True
    assert any(f["category"] == "workspace_symlink_escape" for f in hub_post_fail["lane_check"]["findings"])


# ---------------------------------------------------------------------------
# 6. CLI subparser registration & execution
# ---------------------------------------------------------------------------


def test_register_cli_subparsers_and_cmd_lane_check(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    cns_lane_check.register_cli_subparsers(sub)

    ws = tmp_path / "ws"
    fake_home = tmp_path / "empty_home"
    ws.mkdir()
    fake_home.mkdir()

    # Clean env + no readable targets -> exit 0
    for key in list(os.environ.keys()):
        if key in cns_lane_check.SENSITIVE_ENV_VARS or key.endswith("_API_KEY"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(fake_home / ".cns"))

    args_ok = parser.parse_args([
        "lane-check",
        "--repo", str(ws),
        "--home-dir", str(fake_home),
        "--share", "20",
        "--used-5h-pct", "10",
        "--skip-quota",
        "--json",
    ])
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = args_ok._module_handler(args_ok, None)
    assert rc == 0
    payload = json.loads(buf.getvalue())
    assert payload["ok"] is True
    assert payload["schema"] == cns_lane_check.LANE_CHECK_SCHEMA

    # Scrub-text leak -> exit 2 with redacted scrubbed_text in output
    args_leak = parser.parse_args([
        "lane-check",
        "--repo", str(ws),
        "--home-dir", str(fake_home),
        "--scrub-text", f"see {fake_home}/secret.txt or alice@example.org",
        "--skip-quota",
        "--json",
    ])
    buf_leak = io.StringIO()
    with redirect_stdout(buf_leak):
        rc_leak = args_leak._module_handler(args_leak, None)
    assert rc_leak == 2
    leak_payload = json.loads(buf_leak.getvalue())
    assert leak_payload["ok"] is False
    assert "alice@example.org" not in leak_payload["scrubbed_text"]
    assert str(fake_home) not in leak_payload["scrubbed_text"]

    # Symlinked --scrub-file fails closed
    real_file = tmp_path / "note.txt"
    real_file.write_text("hello", encoding="utf-8")
    sym_file = tmp_path / "sym_note.txt"
    sym_file.symlink_to(real_file)
    args_sym = parser.parse_args([
        "lane-check",
        "--repo", str(ws),
        "--home-dir", str(fake_home),
        "--scrub-file", str(sym_file),
        "--skip-quota",
        "--json",
    ])
    buf_sym = io.StringIO()
    with redirect_stdout(buf_sym):
        rc_sym = args_sym._module_handler(args_sym, None)
    assert rc_sym == 2
    assert json.loads(buf_sym.getvalue())["ok"] is False
