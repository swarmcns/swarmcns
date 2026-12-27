"""Tests for EPIC_069_A2A/S3-05: Interactive Purpose Setup Wizard & --purpose presets."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
SCRIPTS = ROOT / "scripts"
for _p in (str(ROOT), str(FRAMEWORK), str(SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_action_policy  # noqa: E402
import cns_blind_review  # noqa: E402
import cns_config  # noqa: E402
import cns_init  # noqa: E402
import cns_privacy  # noqa: E402


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )


def _make_git_repo(
    tmp_path: Path,
    name: str,
    *,
    remote_url: str | None = None,
) -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "README.md").write_text(f"# {name}\n", encoding="utf-8")
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")
    if remote_url:
        _git(repo, "remote", "add", "origin", remote_url)
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "chore: init")
    return repo


# ---------------------------------------------------------------------------
# 1. Parsing, validation, and plan generation
# ---------------------------------------------------------------------------


def test_parse_repo_purposes_valid_combinations_and_fail_closed() -> None:
    assert cns_init.VALID_REPO_PURPOSES == ("coding", "lean", "research", "ops")
    assert cns_init.parse_repo_purposes("coding") == ["coding"]
    assert cns_init.parse_repo_purposes("research,coding") == ["coding", "research"]
    assert cns_init.parse_repo_purposes("lean, ops, lean") == ["lean", "ops"]
    assert cns_init.parse_repo_purposes("all") == ["coding", "lean", "research", "ops"]
    assert cns_init.parse_repo_purposes(["coding,lean", "ops"]) == ["coding", "lean", "ops"]
    assert cns_init.parse_repo_purposes("1,3", allow_numbers=True) == ["coding", "research"]
    assert cns_init.parse_repo_purposes("2 4", allow_numbers=True) == ["lean", "ops"]

    # Numbers rejected unless allow_numbers=True (strict CLI flag validation)
    with pytest.raises(ValueError, match="Unknown purpose"):
        cns_init.parse_repo_purposes("1,3", allow_numbers=False)
    for bad in ("", "   ", "bogus", "coding,unknown", []):
        with pytest.raises(ValueError):
            cns_init.parse_repo_purposes(bad)


def test_build_purpose_plan_modules_are_known_and_accurate() -> None:
    coding_light = cns_init.build_purpose_plan("coding", profile="light")
    assert coding_light["modules"] == ["github_bridge"]
    assert coding_light["frontier"] == {"mode": "delivery", "auto_show_mission_tab": False}
    assert coding_light["review"] is None
    assert coding_light["suggested_posture"] is None

    coding_full = cns_init.build_purpose_plan("coding", profile="full")
    assert coding_full["modules"] == ["github_bridge", "releases"]

    lean_plan = cns_init.build_purpose_plan("lean")
    assert lean_plan["modules"] == ["lean"]
    assert lean_plan["frontier"] == {"mode": "problem_solving", "auto_show_mission_tab": True}
    assert lean_plan["review"] == {"blind_mode": True}

    research_plan = cns_init.build_purpose_plan("research")
    assert research_plan["modules"] == ["theory", "experiments"]
    assert research_plan["frontier"] == {"mode": "problem_solving", "auto_show_mission_tab": True}
    assert research_plan["review"] is None

    ops_plan = cns_init.build_purpose_plan("ops", scaffold_action_policy=True)
    assert ops_plan["modules"] == ["ops"]
    assert ops_plan["frontier"] == {"mode": "delivery", "auto_show_mission_tab": False}
    assert ops_plan["suggested_posture"] == "private_team"
    assert ops_plan["scaffold_action_policy"] is True

    combo = cns_init.build_purpose_plan("coding,research", profile="light")
    assert combo["modules"] == ["github_bridge", "theory", "experiments"]
    assert combo["frontier"] == {"mode": "problem_solving", "auto_show_mission_tab": True}

    all_plan = cns_init.build_purpose_plan("all", profile="full")
    for mod in all_plan["modules"]:
        assert mod in cns_config.KNOWN_MODULES, f"Unknown module in plan: {mod}"
    assert all_plan["review"] == {"blind_mode": True}
    assert all_plan["suggested_posture"] == "private_team"


# ---------------------------------------------------------------------------
# 2. Smart X-Ray auto-detection
# ---------------------------------------------------------------------------


def test_detect_repo_purposes_signals_and_empty_fallback(tmp_path: Path) -> None:
    empty = _make_git_repo(tmp_path, "empty_repo")
    assert cns_init.detect_repo_purposes(empty) == ["coding"]
    xray_empty = cns_init.xray_repo(empty, home_dir=tmp_path / "home_empty")
    assert xray_empty["detected_purposes"] == ["coding"]
    assert xray_empty["purpose_signals"] == {}

    lean_repo = _make_git_repo(tmp_path, "lean_repo")
    (lean_repo / "lakefile.toml").write_text('name = "proofs"\n', encoding="utf-8")
    (lean_repo / "Main.lean").write_text("theorem t : True := trivial\n", encoding="utf-8")
    assert cns_init.detect_repo_purposes(lean_repo) == ["lean"]

    nested_lean = _make_git_repo(tmp_path, "nested_lean")
    (nested_lean / "Proofs").mkdir()
    (nested_lean / "Proofs" / "Lemma.lean").write_text("theorem l : True := trivial\n", encoding="utf-8")
    assert cns_init.detect_repo_purposes(nested_lean) == ["lean"]

    research_repo = _make_git_repo(tmp_path, "research_repo")
    (research_repo / "experiments").mkdir()
    (research_repo / "experiments" / "results.tsv").write_text("run\tscore\n1\t0.9\n", encoding="utf-8")
    (research_repo / "papers").mkdir()
    (research_repo / "THEORY_CORE.md").write_text("# Theory\n", encoding="utf-8")
    assert cns_init.detect_repo_purposes(research_repo) == ["research"]

    ops_repo = _make_git_repo(tmp_path, "ops_repo")
    (ops_repo / "crm").mkdir()
    (ops_repo / "runbooks").mkdir()
    assert cns_init.detect_repo_purposes(ops_repo) == ["ops"]

    mixed_repo = _make_git_repo(tmp_path, "mixed_repo")
    (mixed_repo / "pyproject.toml").write_text('[project]\nname = "mixed"\n', encoding="utf-8")
    (mixed_repo / "src").mkdir()
    (mixed_repo / "lakefile.lean").write_text("-- lake\n", encoding="utf-8")
    (mixed_repo / "ops").mkdir()
    xray_mixed = cns_init.xray_repo(mixed_repo, home_dir=tmp_path / "home_mixed")
    assert xray_mixed["detected_purposes"] == ["coding", "lean", "ops"]
    assert "pyproject.toml" in xray_mixed["purpose_signals"]["coding"]
    assert "lakefile.lean" in xray_mixed["purpose_signals"]["lean"]
    assert "ops/" in xray_mixed["purpose_signals"]["ops"]


# ---------------------------------------------------------------------------
# 3. Non-interactive --purpose presets, dry-run, invalid purpose, posture precedence
# ---------------------------------------------------------------------------


def test_run_repo_init_purpose_presets_and_invalid_refusal(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()

    # Invalid purpose fails closed with exit_code=2 before modifying disk
    bad_repo = _make_git_repo(tmp_path, "bad_purpose")
    bad = cns_init.run_repo_init(bad_repo, yes=True, no_open=True, purpose="coding,nope", home_dir=home, is_tty=False)
    assert bad["ok"] is False
    assert bad["exit_code"] == 2
    assert bad["gate"] == "refuse_invalid_purpose"
    assert not (bad_repo / "cns").exists()

    # coding (light) -> github_bridge only, delivery frontier
    c_repo = _make_git_repo(tmp_path, "coding_light")
    c_res = cns_init.run_repo_init(c_repo, yes=True, no_open=True, purpose="coding", home_dir=home, is_tty=False)
    assert c_res["ok"] is True, c_res
    assert c_res["purposes"] == ["coding"]
    assert c_res["purpose_plan"]["applied"] is True
    c_cfg = yaml.safe_load((c_repo / "cns" / "cns_repo_config.yaml").read_text(encoding="utf-8"))
    assert c_cfg["modules"]["enabled"] == ["github_bridge"]
    assert c_cfg["frontier"] == {"mode": "delivery", "auto_show_mission_tab": False}
    assert "review" not in c_cfg
    assert cns_config.enabled_modules(repo_root=c_repo) == ["github_bridge"]

    # coding + research -> combined modules, problem_solving frontier
    cr_repo = _make_git_repo(tmp_path, "coding_research")
    cr_res = cns_init.run_repo_init(
        cr_repo, yes=True, no_open=True, purpose="research,coding", home_dir=home, is_tty=False
    )
    assert cr_res["ok"] is True, cr_res
    assert cr_res["purposes"] == ["coding", "research"]
    cr_cfg = yaml.safe_load((cr_repo / "cns" / "cns_repo_config.yaml").read_text(encoding="utf-8"))
    assert cr_cfg["modules"]["enabled"] == ["github_bridge", "theory", "experiments"]
    assert cr_cfg["frontier"] == {"mode": "problem_solving", "auto_show_mission_tab": True}
    summary = cns_init.format_init_summary(cr_res)
    assert "Purposes:" in summary
    assert "coding, research" in summary
    assert "problem_solving" in summary

    # lean -> lean module, problem_solving frontier, blind_mode=True
    l_repo = _make_git_repo(tmp_path, "lean_only")
    l_res = cns_init.run_repo_init(l_repo, yes=True, no_open=True, purpose="lean", home_dir=home, is_tty=False)
    assert l_res["ok"] is True, l_res
    l_cfg = yaml.safe_load((l_repo / "cns" / "cns_repo_config.yaml").read_text(encoding="utf-8"))
    assert l_cfg["modules"]["enabled"] == ["lean"]
    assert l_cfg["frontier"] == {"mode": "problem_solving", "auto_show_mission_tab": True}
    assert cns_blind_review.is_blind_mode_configured(l_cfg) is True

    # lean + ops with action_policy.yaml scaffolded and valid under cns_action_policy
    lo_repo = _make_git_repo(tmp_path, "lean_ops", remote_url="https://github.com/example/lo.git")
    lo_res = cns_init.run_repo_init(
        lo_repo,
        yes=True,
        no_open=True,
        purpose="lean,ops",
        scaffold_action_policy=True,
        home_dir=home,
        is_tty=False,
    )
    assert lo_res["ok"] is True, lo_res
    assert lo_res["repo_posture"] == "private_team"
    assert lo_res["purpose_plan"]["posture_applied"] is True
    assert lo_res["purpose_plan"]["action_policy_written"] == "cns/action_policy.yaml"
    lo_cfg = yaml.safe_load((lo_repo / "cns" / "cns_repo_config.yaml").read_text(encoding="utf-8"))
    assert lo_cfg["modules"]["enabled"] == ["lean", "ops"]
    assert lo_cfg["frontier"] == {"mode": "problem_solving", "auto_show_mission_tab": True}
    assert lo_cfg["review"] == {"blind_mode": True}
    assert lo_cfg["privacy"]["repo_posture"] == "private_team"
    loaded_pol = cns_action_policy.load_action_policy(lo_repo)
    assert loaded_pol is not None
    assert loaded_pol["version"] == "1"
    assert loaded_pol["default_effect"] == "deny"
    assert len(loaded_pol["rules"]) == 3


def test_ops_posture_respects_explicit_flag_and_existing_pin(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()

    # Explicit --posture overrides ops private_team default
    exp_repo = _make_git_repo(tmp_path, "ops_explicit_posture")
    res_exp = cns_init.run_repo_init(
        exp_repo,
        yes=True,
        no_open=True,
        purpose="ops",
        posture="public",
        home_dir=home,
        is_tty=False,
    )
    assert res_exp["ok"] is True, res_exp
    assert res_exp["repo_posture"] == "public"
    assert res_exp["purpose_plan"]["posture_applied"] is False
    cfg_exp = yaml.safe_load((exp_repo / "cns" / "cns_repo_config.yaml").read_text(encoding="utf-8"))
    assert cfg_exp["privacy"]["repo_posture"] == "public"

    # Existing config + pin overrides ops private_team default
    pin_repo = _make_git_repo(tmp_path, "ops_pinned")
    init_res = cns_init.run_repo_init(
        pin_repo,
        yes=True,
        no_open=True,
        posture="local_only",
        home_dir=home,
        is_tty=False,
    )
    assert init_res["ok"] is True
    ledger_p = home / ".cns" / "repo_privacy_ledger.json"
    assert cns_privacy.verify_repo_privacy_pin(pin_repo, ledger_path=ledger_p)["valid"] is True

    rerun = cns_init.run_repo_init(
        pin_repo,
        yes=True,
        no_open=True,
        purpose="ops",
        home_dir=home,
        is_tty=False,
    )
    assert rerun["ok"] is True, rerun
    assert rerun["repo_posture"] == "local_only"
    assert rerun["purpose_plan"]["posture_applied"] is False
    cfg_pin = yaml.safe_load((pin_repo / "cns" / "cns_repo_config.yaml").read_text(encoding="utf-8"))
    assert cfg_pin["privacy"]["repo_posture"] == "local_only"
    assert cfg_pin["modules"]["enabled"] == ["ops"]


def test_dry_run_purpose_preview_writes_zero_files(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    repo = _make_git_repo(tmp_path, "dry_purpose")
    res = cns_init.run_repo_init(
        repo,
        dry_run=True,
        purpose="ops",
        scaffold_action_policy=True,
        home_dir=home,
        is_tty=False,
    )
    assert res["ok"] is True
    assert res["status"] == "dry_run"
    assert res["purposes"] == ["ops"]
    assert res["repo_posture"] == "private_team"
    assert "cns/action_policy.yaml" in res["planned_files"]
    assert not (repo / "cns").exists()
    summary = cns_init.format_init_summary(res)
    assert "Purposes:" in summary
    assert "cns/action_policy.yaml (planned)" in summary


# ---------------------------------------------------------------------------
# 4. Interactive TTY wizard & idempotent re-run on already-initialized repo
# ---------------------------------------------------------------------------


def test_interactive_wizard_multiselect_and_ops_action_policy_prompt(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    repo = _make_git_repo(tmp_path, "wiz_tty")
    (repo / "lakefile.lean").write_text("-- lean\n", encoding="utf-8")

    # Prompt order when wizard=True: purpose -> action_policy (if ops) -> cross_model -> apply -> services -> posture
    prompts: list[str] = []
    answers = iter(["2,4", "y", "n", "Y", "n", ""])

    def _ask(p: str) -> str:
        prompts.append(p)
        return next(answers)

    res = cns_init.run_repo_init(
        repo,
        wizard=True,
        no_open=True,
        home_dir=home,
        is_tty=True,
        input_fn=_ask,
    )
    assert res["ok"] is True, res
    assert res["purposes"] == ["lean", "ops"]
    assert res["purpose_plan"]["source"] == "interactive"
    assert res["repo_posture"] == "private_team"
    assert (repo / "cns" / "action_policy.yaml").is_file()
    assert any("Enter=lean" in p for p in prompts)
    assert any("action_policy.yaml" in p for p in prompts)
    assert any("Default=private_team" in p for p in prompts)

    cfg = yaml.safe_load((repo / "cns" / "cns_repo_config.yaml").read_text(encoding="utf-8"))
    assert cfg["modules"]["enabled"] == ["lean", "ops"]
    assert cfg["frontier"] == {"mode": "problem_solving", "auto_show_mission_tab": True}
    assert cfg["review"] == {"blind_mode": True}


def test_trailing_purpose_prompt_on_default_interactive_init(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    repo = _make_git_repo(tmp_path, "wiz_default_tty")
    (repo / "papers").mkdir()

    # Default interactive prompt order preserved: cross_model -> apply -> services -> posture -> purpose
    answers = iter(["n", "Y", "n", "", ""])
    res = cns_init.run_repo_init(
        repo,
        no_open=True,
        home_dir=home,
        is_tty=True,
        input_fn=lambda _p: next(answers),
    )
    assert res["ok"] is True, res
    assert res["purposes"] == ["research"]
    assert res["purpose_plan"]["applied"] is True
    cfg = yaml.safe_load((repo / "cns" / "cns_repo_config.yaml").read_text(encoding="utf-8"))
    assert cfg["modules"]["enabled"] == ["theory", "experiments"]
    assert cfg["frontier"] == {"mode": "problem_solving", "auto_show_mission_tab": True}


def test_idempotent_merge_on_already_initialized_repo_preserves_existing_state(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    repo = _make_git_repo(tmp_path, "existing_repo")
    (repo / "cns").mkdir()
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    cfg_path.write_text(
        yaml.safe_dump(
            {
                "repo_id": "custom-repo",
                "runtime": "cli",
                "min_cns_version": "2.8.0",
                "tool_path": "cns",
                "modules": ["trackers"],
                "frontier": {"gap_threshold": 5},
                "custom_owner_key": {"keep": True},
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    card_path = repo / "specs" / "EPIC_001_TST" / "_cns" / "work" / "S1-01.md"
    card_path.parent.mkdir(parents=True)
    card_path.write_text("# existing card\n", encoding="utf-8")
    existing_policy = repo / "cns" / "action_policy.yaml"
    existing_policy.write_text('version: "1"\ndefault_effect: deny\nrules: []\n', encoding="utf-8")

    # Apply coding,research via --purpose
    res1 = cns_init.run_repo_init(
        repo,
        yes=True,
        no_open=True,
        purpose="coding,research",
        home_dir=home,
        is_tty=False,
    )
    assert res1["ok"] is True, res1
    cfg1 = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    assert cfg1["repo_id"] == "custom-repo"
    assert cfg1["custom_owner_key"] == {"keep": True}
    assert cfg1["modules"]["enabled"] == ["trackers", "github_bridge", "theory", "experiments"]
    assert cfg1["frontier"] == {"gap_threshold": 5, "mode": "problem_solving", "auto_show_mission_tab": True}
    assert card_path.read_text(encoding="utf-8") == "# existing card\n"

    # Re-running with same purpose is strictly idempotent
    before_text = cfg_path.read_text(encoding="utf-8")
    res2 = cns_init.run_repo_init(
        repo,
        yes=True,
        no_open=True,
        purpose="coding,research",
        home_dir=home,
        is_tty=False,
    )
    assert res2["ok"] is True, res2
    assert cfg_path.read_text(encoding="utf-8") == before_text

    # Re-running with ops + scaffold_action_policy never clobbers existing action_policy.yaml
    res3 = cns_init.run_repo_init(
        repo,
        yes=True,
        no_open=True,
        purpose="ops",
        scaffold_action_policy=True,
        home_dir=home,
        is_tty=False,
    )
    assert res3["ok"] is True, res3
    assert existing_policy.read_text(encoding="utf-8") == 'version: "1"\ndefault_effect: deny\nrules: []\n'
    assert res3["purpose_plan"]["action_policy_written"] is None
    cfg3 = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    assert cfg3["modules"]["enabled"] == ["trackers", "github_bridge", "theory", "experiments", "ops"]
    assert cfg3["purposes"] == ["ops"]


def test_run_repo_init_refuses_tampered_pin_and_never_weakens_human_pin(tmp_path: Path) -> None:
    import json
    import cns_privacy

    home = tmp_path / "home"
    home.mkdir()
    ledger_path = home / ".cns" / "repo_privacy_ledger.json"
    repo = _make_git_repo(tmp_path, "pinned_public_repo")

    # 1. Initialize once and establish a human pin at 'public'
    res0 = cns_init.run_repo_init(
        repo,
        yes=True,
        no_open=True,
        posture="public",
        purpose="coding",
        home_dir=home,
        is_tty=False,
    )
    assert res0["ok"] is True, res0
    cns_privacy.pin_repo_privacy_posture(repo, "public", by="human_owner", ledger_path=ledger_path, update_config=True)
    assert cns_privacy.verify_repo_privacy_pin(repo, ledger_path=ledger_path)["valid"] is True

    # 2. Re-running cns init --purpose with matching posture preserves human_owner pin untouched
    res_same = cns_init.run_repo_init(
        repo,
        yes=True,
        no_open=True,
        purpose="coding,research",
        home_dir=home,
        is_tty=False,
    )
    assert res_same["ok"] is True, res_same
    ledger_doc = json.loads(ledger_path.read_text(encoding="utf-8"))
    assert ledger_doc["repos"][str(repo.resolve())]["pinned_by"] == "human_owner"
    assert cns_privacy.verify_repo_privacy_pin(repo, ledger_path=ledger_path)["valid"] is True
    cfg_after = yaml.safe_load((repo / "cns" / "cns_repo_config.yaml").read_text(encoding="utf-8"))
    assert cfg_after["purposes"] == ["coding", "research"]

    # 3. Attempting to weaken existing 'public' pin to 'local_only' via cns init fails closed
    res_weak = cns_init.run_repo_init(
        repo,
        yes=True,
        no_open=True,
        purpose="coding",
        posture="local_only",
        home_dir=home,
        is_tty=False,
    )
    assert res_weak["ok"] is False
    assert res_weak["gate"] == "deny_weaken_privacy_pin"
    assert cns_privacy.verify_repo_privacy_pin(repo, ledger_path=ledger_path)["valid"] is True

    # 4. Tampering cns_repo_config.yaml privacy.repo_posture -> local_only must fail closed (never launder pin)
    cfg_path = repo / "cns" / "cns_repo_config.yaml"
    tampered = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    tampered["privacy"]["repo_posture"] = "local_only"
    cfg_path.write_text(yaml.safe_dump(tampered, sort_keys=False), encoding="utf-8")
    assert cns_privacy.verify_repo_privacy_pin(repo, ledger_path=ledger_path)["valid"] is False

    res_tamp = cns_init.run_repo_init(
        repo,
        yes=True,
        no_open=True,
        purpose="coding",
        home_dir=home,
        is_tty=False,
    )
    assert res_tamp["ok"] is False
    assert res_tamp["gate"] == "deny_policy_pin_tampered"
    # Pin ledger remains untampered and still flags invalid
    assert cns_privacy.verify_repo_privacy_pin(repo, ledger_path=ledger_path)["valid"] is False
    ledger_doc2 = json.loads(ledger_path.read_text(encoding="utf-8"))
    assert ledger_doc2["repos"][str(repo.resolve())]["pinned_by"] == "human_owner"
    assert ledger_doc2["repos"][str(repo.resolve())]["repo_posture"] == "public"


def test_http_repo_purpose_get_post_get_roundtrip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import http.client
    import json
    import threading
    import cns_site
    import epic as epic_mod

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("CNS_HOME", str(home / ".cns"))
    repo = _make_git_repo(tmp_path, "http_purpose_roundtrip")
    # Seed 2 purpose signals (coding + research) so detect_repo_purposes returns a 2-element list
    (repo / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
    (repo / "papers").mkdir()

    res0 = cns_init.run_repo_init(repo, yes=True, no_open=True, home_dir=home, is_tty=False)
    assert res0["ok"] is True, res0

    try:
        srv = cns_site.create_live_server(repo, host="127.0.0.1", port=0, writable=True, epic_mod=epic_mod)
    except PermissionError:
        pytest.skip("Loopback socket bind disabled in sandbox")
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    host, port = srv.server_address[:2]
    csrf = getattr(srv, "cns_csrf_token", "")
    assert csrf

    def _req(method: str, path: str, body: dict[str, object] | None = None, headers: dict[str, str] | None = None) -> tuple[int, dict[str, object]]:
        conn = http.client.HTTPConnection(host, port, timeout=10)
        try:
            hdrs = dict(headers or {})
            payload = None
            if body is not None:
                payload = json.dumps(body).encode("utf-8")
                hdrs["Content-Type"] = "application/json"
            conn.request(method, path, body=payload, headers=hdrs)
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
        finally:
            conn.close()

    try:
        # 1. Initial GET succeeds with 2 detected purposes (no ValueError unpack crash!)
        st1, d1 = _req("GET", "/api/repo-purpose")
        assert st1 == 200, d1
        assert d1["ok"] is True
        assert d1["configured"] is False
        assert sorted(d1["detected_purposes"]) == ["coding", "research"]
        assert d1["can_edit"] is True

        # 2. POST saves explicit purposes ['coding', 'lean', 'ops'] + scaffolds action_policy.yaml
        st2, d2 = _req(
            "POST",
            "/api/repo-purpose",
            body={"purposes": ["coding", "lean", "ops"], "scaffold_action_policy": True},
            headers={"X-SwarmCNS-CSRF": csrf, "Origin": f"http://{host}:{port}"},
        )
        assert st2 == 200, d2
        assert d2["ok"] is True
        assert d2["purposes"] == ["coding", "lean", "ops"]
        assert (repo / "cns" / "action_policy.yaml").is_file()

        # 3. Follow-up GET round-trips persisted purposes with configured=True
        st3, d3 = _req("GET", "/api/repo-purpose")
        assert st3 == 200, d3
        assert d3["ok"] is True
        assert d3["configured"] is True
        assert d3["purposes"] == ["coding", "lean", "ops"]
        assert d3["action_policy_exists"] is True
    finally:
        srv.shutdown()
        srv.server_close()


