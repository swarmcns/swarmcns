"""Regression tests for SwarmCNS v2.6.3 S1-02 polish:
1. Self-referential verify receipt ``owns_paths`` exclusion (FO-20261220-020).
2. Immediate external ``orchestrator.parent_repo`` invalidation in ``_STREAMS_SETTINGS_CACHE`` (FO-20261220-013).
3. CLI ``--billing-mode``, HTTP ``?billing_mode=`` ETag isolation + 400 validation, and ``POST /api/settings`` wiring.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_proof  # noqa: E402
import cns_site  # noqa: E402
import cns_storage  # noqa: E402
import epic  # noqa: E402


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")


def _write_card(
    ep_dir: Path,
    card_id: str,
    *,
    status: str = "in_progress",
    owns_paths: list[str] | None = None,
    meta_dir_name: str = "_cns",
) -> Path:
    work = ep_dir / meta_dir_name / "work"
    work.mkdir(parents=True, exist_ok=True)
    owns_yaml = json.dumps(owns_paths or [])
    card_path = work / f"{card_id}.md"
    card_path.write_text(
        f"""---
id: {card_id}
title: "Card {card_id}"
kind: task
severity: P1
stage: S1
status: {status}
agent: worker-a
owns_paths: {owns_yaml}
depends_on: []
evidence: []
created: "2026-12-20"
created_by: owner
updated: "2026-12-20"
---

# {card_id} — Card {card_id}

## Scope

Test card for self-referential verify receipt checks.

## Acceptance

- [x] Passes deterministic verification.

## History

- 2026-12-20 12:00 ET — created ({status}).
""",
        encoding="utf-8",
    )
    return card_path


def _make_epic_repo(tmp_path: Path, *, with_git: bool = True) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    if with_git:
        _init_git_repo(repo)
    else:
        repo.mkdir(parents=True, exist_ok=True)
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "privacy:\n  repo_posture: private_team\nstreams:\n  - id: epics\n    path: specs\n    visibility: public\n",
        encoding="utf-8",
    )
    ep_dir = repo / "specs" / "EPIC_057_P26"
    (ep_dir / "_cns").mkdir(parents=True, exist_ok=True)
    (ep_dir / "_cns" / "EPIC.md").write_text(
        """---
id: EPIC_057_P26
title: "Test Epic"
status: active
---

# Test Epic
""",
        encoding="utf-8",
    )
    (ep_dir / "README.md").write_text("# Epic README v1\n", encoding="utf-8")
    (ep_dir / "evidence").mkdir(parents=True, exist_ok=True)
    (ep_dir / "evidence" / "verify-S1-05.log").write_text("old receipt\n", encoding="utf-8")
    (ep_dir / "evidence" / "special.txt").write_text("special v1\n", encoding="utf-8")
    _write_card(ep_dir, "S1-01", status="done", owns_paths=["specs/EPIC_057_P26/README.md"])
    _write_card(ep_dir, "S1-05", status="in_progress", owns_paths=["specs/EPIC_057_P26"])
    _write_card(ep_dir, "S1-05", status="in_progress", owns_paths=["specs/EPIC_057_P26"], meta_dir_name="_eos")
    if with_git:
        _git(repo, "add", ".")
        _git(repo, "commit", "-m", "init epic repo")
    return repo, ep_dir


def _http_req(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: dict | None = None,
) -> tuple[int, dict[str, str], bytes]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req_hdrs = dict(headers or {})
    if body is not None:
        req_hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=req_hdrs, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=15) as resp:
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, {k.lower(): v for k, v in err.headers.items()}, err.read()


def _make_ctx(
    repo: Path,
    *,
    cache_ttl_seconds: float = 300.0,
    writable: bool = False,
) -> cns_site._RepoContext:
    return cns_site._RepoContext(
        repo_id="test-repo",
        raw_repo_id="test-repo",
        repo_name="test-repo",
        repo_root=repo.resolve(),
        config_path=None,
        extra_streams_path=None,
        exclude_private=False,
        requested_writable=writable,
        forced_readonly=False,
        trust_status="trusted",
        trust_warnings=[],
        csrf_token="test-csrf-token",
        cache_ttl_seconds=cache_ttl_seconds,
        epic_mod=epic,
        is_multi_repo=False,
        viewer=None,
    )


# ---------------------------------------------------------------------------
# 1. Self-referential verify receipt owns_paths exclusion (FO-20261220-020)
# ---------------------------------------------------------------------------


def test_compute_owned_files_sha256_excludes_evidence_and_own_card_only(tmp_path: Path) -> None:
    repo, ep_dir = _make_epic_repo(tmp_path, with_git=True)
    owns = ["specs/EPIC_057_P26"]

    sha_base_live = cns_proof.compute_owned_files_sha256(
        repo, owns, epic_rel_dir="specs/EPIC_057_P26", card_id="S1-05"
    )
    sha_base_head = cns_proof.compute_owned_files_sha256(
        repo, owns, git_rev="HEAD", epic_rel_dir="specs/EPIC_057_P26", card_id="S1-05"
    )
    assert sha_base_live is not None and sha_base_live.startswith("sha256:")
    assert sha_base_live == sha_base_head

    # Mutate self-referential paths: evidence/*, _cns/work/S1-05.md, _eos/work/S1-05.md
    (ep_dir / "evidence" / "verify-S1-05.log").write_text("new receipt content\n", encoding="utf-8")
    (ep_dir / "evidence" / "extra-post.log").write_text("extra receipt\n", encoding="utf-8")
    cns_card = ep_dir / "_cns" / "work" / "S1-05.md"
    cns_card.write_text(cns_card.read_text(encoding="utf-8").replace("in_progress", "done"), encoding="utf-8")
    eos_card = ep_dir / "_eos" / "work" / "S1-05.md"
    eos_card.write_text(eos_card.read_text(encoding="utf-8").replace("in_progress", "done"), encoding="utf-8")

    sha_after_self_live = cns_proof.compute_owned_files_sha256(
        repo, owns, epic_rel_dir="specs/EPIC_057_P26", card_id="S1-05"
    )
    assert sha_after_self_live == sha_base_live

    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "update self-referential receipt and card")
    sha_after_self_head = cns_proof.compute_owned_files_sha256(
        repo, owns, git_rev="HEAD", epic_rel_dir="specs/EPIC_057_P26", card_id="S1-05"
    )
    assert sha_after_self_head == sha_base_head

    # Editing any sibling file in the owned directory MUST change the digest!
    (ep_dir / "README.md").write_text("# Epic README v2\n", encoding="utf-8")
    sha_after_readme = cns_proof.compute_owned_files_sha256(
        repo, owns, epic_rel_dir="specs/EPIC_057_P26", card_id="S1-05"
    )
    assert sha_after_readme != sha_base_live

    (ep_dir / "README.md").write_text("# Epic README v1\n", encoding="utf-8")
    s101 = ep_dir / "_cns" / "work" / "S1-01.md"
    s101.write_text(s101.read_text(encoding="utf-8") + "\nExtra note.\n", encoding="utf-8")
    sha_after_other_card = cns_proof.compute_owned_files_sha256(
        repo, owns, epic_rel_dir="specs/EPIC_057_P26", card_id="S1-05"
    )
    assert sha_after_other_card != sha_base_live


def test_compute_owned_files_sha256_explicit_file_still_hashed(tmp_path: Path) -> None:
    repo, ep_dir = _make_epic_repo(tmp_path, with_git=True)
    owns = [
        "specs/EPIC_057_P26",
        "specs/EPIC_057_P26/evidence/special.txt",
        "specs/EPIC_057_P26/_cns/work/S1-05.md",
    ]
    sha1 = cns_proof.compute_owned_files_sha256(
        repo, owns, epic_rel_dir="specs/EPIC_057_P26", card_id="S1-05"
    )
    # Changing non-explicit evidence receipt stays excluded
    (ep_dir / "evidence" / "verify-S1-05.log").write_text("changed again\n", encoding="utf-8")
    sha2 = cns_proof.compute_owned_files_sha256(
        repo, owns, epic_rel_dir="specs/EPIC_057_P26", card_id="S1-05"
    )
    assert sha2 == sha1

    # Changing explicitly listed evidence file MUST change hash
    (ep_dir / "evidence" / "special.txt").write_text("special v2\n", encoding="utf-8")
    sha3 = cns_proof.compute_owned_files_sha256(
        repo, owns, epic_rel_dir="specs/EPIC_057_P26", card_id="S1-05"
    )
    assert sha3 != sha1

    # Restore special.txt, change explicitly listed own card -> MUST change hash
    (ep_dir / "evidence" / "special.txt").write_text("special v1\n", encoding="utf-8")
    cns_card = ep_dir / "_cns" / "work" / "S1-05.md"
    cns_card.write_text(cns_card.read_text(encoding="utf-8") + "\nEdited.\n", encoding="utf-8")
    sha4 = cns_proof.compute_owned_files_sha256(
        repo, owns, epic_rel_dir="specs/EPIC_057_P26", card_id="S1-05"
    )
    assert sha4 != sha1


def test_compute_owned_files_sha256_excludes_traversal_safety_and_non_git(tmp_path: Path) -> None:
    repo_git, _ep_git = _make_epic_repo(tmp_path / "g", with_git=True)
    repo_nogit, _ep_nogit = _make_epic_repo(tmp_path / "ng", with_git=False)
    owns = ["specs/EPIC_057_P26"]

    sha_git = cns_proof.compute_owned_files_sha256(
        repo_git, owns, epic_rel_dir="specs/EPIC_057_P26", card_id="S1-05"
    )
    sha_nogit = cns_proof.compute_owned_files_sha256(
        repo_nogit, owns, epic_rel_dir="specs/EPIC_057_P26", card_id="S1-05"
    )
    assert sha_git == sha_nogit

    # Traversal/absolute/wildcard excludes and unsafe card_id are ignored cleanly
    assert cns_proof.card_self_referential_excludes("../escape", "S1-05") == ()
    assert cns_proof.card_self_referential_excludes("/abs/epic", "S1-05") == ()
    assert cns_proof.card_self_referential_excludes(".", "S1-05") == ()
    assert cns_proof.card_self_referential_excludes("specs/*", "S1-05") == ()
    assert cns_proof.card_self_referential_excludes("specs/**", "S1-05") == ()
    assert cns_proof.card_self_referential_excludes("specs/EPIC_057_P26", "../S1-01") == (
        "specs/EPIC_057_P26/evidence",
        "specs/EPIC_057_P26/_cns/.cns.lock",
        "specs/EPIC_057_P26/_cns/.eos.lock",
        "specs/EPIC_057_P26/_eos/.cns.lock",
        "specs/EPIC_057_P26/_eos/.eos.lock",
    )
    sha_with_bad_excl = cns_proof.compute_owned_files_sha256(
        repo_git,
        owns,
        exclude_paths=["../evil", "/etc/passwd", ".", "*", "**", "specs/*", "specs/**", "specs/EPIC_057_P26/**"],
        epic_rel_dir="specs/EPIC_057_P26",
        card_id="S1-05",
    )
    assert sha_with_bad_excl == sha_git

    # Excluding the whole owned directory yields sha256:empty
    assert (
        cns_proof.compute_owned_files_sha256(
            repo_git,
            owns,
            exclude_paths=["specs/EPIC_057_P26"],
        )
        == "sha256:empty"
    )


def test_end_to_end_verify_release_and_integrity_on_epic_dir_owner(tmp_path: Path) -> None:
    repo, ep_dir = _make_epic_repo(tmp_path, with_git=True)
    ep_obj = epic.load_epic(ep_dir)

    res1 = epic.run_card_verification(
        ep_obj,
        "S1-05",
        [sys.executable, "-c", "print('ok1')"],
        agent="worker-a",
    )
    assert res1["exit_code"] == 0
    sha1 = res1["owned_files_sha256"]

    # Re-verify overwrites evidence/verify-S1-05.log -> SHA must remain identical!
    res2 = epic.run_card_verification(
        ep_obj,
        "S1-05",
        [sys.executable, "-c", "print('ok2')"],
        agent="worker-a",
    )
    assert res2["exit_code"] == 0
    assert res2["owned_files_sha256"] == sha1

    # Release with real Skeptic QA enabled (auto_on_done=True, skip_skeptic=False)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "schema_version: 1\n"
        "orchestrator:\n"
        "  skeptic:\n"
        "    auto_on_done: true\n"
        "    require_different_agent: true\n"
        "    require_different_model_family: false\n"
        "    require_evidence_files: true\n",
        encoding="utf-8",
    )
    epic.release_card(
        ep_obj,
        "S1-05",
        status="done",
        agent="worker-a",
        note="Verified and released with active Skeptic QA.",
        skeptic_by="verifier-r1",
        skip_skeptic=False,
        skip_cross_model=True,
    )
    card_path = ep_dir / "_cns" / "work" / "S1-05.md"
    # Autopilot fresh verify-receipt check must match receipt owned_files_sha256 before commit
    from modules.autopilot import autopilot as _ap_mod

    card_pre_commit = epic.parse_card(card_path)
    _raw_epoch = card_pre_commit.opt("claim_epoch")
    ap_check = _ap_mod._check_existing_fresh_verify_receipt(
        repo,
        repo,
        ep_obj,
        card_pre_commit,
        int(_raw_epoch) if _raw_epoch is not None else 0,
    )
    assert ap_check["fresh"] is True, ap_check

    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "verify and release S1-05")

    card_after = epic.parse_card(card_path)
    integrity = cns_proof.check_receipt_integrity(
        repo,
        ep_obj,
        card_after,
        strict=True,
        require_hashes=True,
        require_head_match=True,
        check_live_owned_sha=True,
        epic_mod=epic,
    )
    assert integrity["ok"] is True, integrity
    assert integrity["head_drifted"] is False

    drift_res = epic.check_receipt_head_drift(ep_obj, card_after, repo_root=repo)
    assert drift_res["drifted"] is False

    # Mutating a sibling file in the owned directory MUST fail integrity & head drift!
    (ep_dir / "README.md").write_text("# Epic README drifted\n", encoding="utf-8")
    _git(repo, "add", "specs/EPIC_057_P26/README.md")
    _git(repo, "commit", "-m", "drift sibling file")

    integrity_bad = cns_proof.check_receipt_integrity(
        repo,
        ep_obj,
        card_after,
        strict=True,
        require_hashes=True,
        require_head_match=True,
        check_live_owned_sha=True,
        epic_mod=epic,
    )
    assert integrity_bad["head_drifted"] is True
    drift_bad = epic.check_receipt_head_drift(ep_obj, card_after, repo_root=repo)
    assert drift_bad["drifted"] is True
    assert "specs/EPIC_057_P26/README.md" in drift_bad["drifted_files"]


def test_linked_worktree_autopilot_verify_release_and_fresh_check_on_epic_dir_owner(
    tmp_path: Path,
) -> None:
    """Linked git worktree verify -> Skeptic QA release -> fresh receipt check all share self-exclusion."""
    repo, ep_dir = _make_epic_repo(tmp_path / "primary", with_git=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "schema_version: 1\n"
        "orchestrator:\n"
        "  skeptic:\n"
        "    auto_on_done: true\n"
        "    require_different_agent: true\n"
        "    require_different_model_family: false\n"
        "    require_evidence_files: true\n",
        encoding="utf-8",
    )
    _git(repo, "add", "cns/cns_repo_config.yaml")
    _git(repo, "commit", "-m", "enable skeptic qa")

    wt_path = tmp_path / "wt_s105"
    _git(repo, "worktree", "add", "-b", "wt-s105", str(wt_path), "HEAD")
    try:
        ep_obj = epic.load_epic(ep_dir)
        from modules.autopilot import autopilot as _ap_mod

        card_before = epic.parse_card(ep_dir / "_cns" / "work" / "S1-05.md")
        ver_res = _ap_mod._run_local_verify_in_worktree(
            repo,
            wt_path,
            ep_obj,
            card_before,
            [sys.executable, "-c", "print('wt-ok')"],
            agent_name="worker-a",
        )
        assert ver_res["ok"] is True, ver_res

        epic.release_card(
            ep_obj,
            "S1-05",
            status="done",
            agent="worker-a",
            note="Verified from linked worktree with active Skeptic QA.",
            skeptic_by="verifier-r2",
            skip_skeptic=False,
            skip_cross_model=True,
        )

        card_after_release = epic.parse_card(ep_dir / "_cns" / "work" / "S1-05.md")
        _raw_ep = card_after_release.opt("claim_epoch")
        fresh_check = _ap_mod._check_existing_fresh_verify_receipt(
            repo,
            wt_path,
            ep_obj,
            card_after_release,
            int(_raw_ep) if _raw_ep is not None else 0,
        )
        assert fresh_check["fresh"] is True, fresh_check
    finally:
        subprocess.run(
            ["git", "worktree", "remove", "--force", str(wt_path)],
            cwd=str(repo),
            capture_output=True,
            text=True,
        )


# ---------------------------------------------------------------------------
# 2. Immediate orchestrator.parent_repo cache invalidation (FO-20261220-013)
# ---------------------------------------------------------------------------


def test_streams_settings_cache_invalidates_immediately_on_parent_repo_edit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parent = tmp_path / "parent_repo"
    (parent / "cns").mkdir(parents=True)
    parent_cfg = parent / "cns" / "cns_repo_config.yaml"
    parent_cfg.write_text(
        "orchestrator:\n  enabled: true\n  skeptic:\n    auto_on_done: false\n",
        encoding="utf-8",
    )

    child = tmp_path / "child_repo"
    (child / ".git").mkdir(parents=True)
    (child / "cns").mkdir(parents=True)
    (child / "cns" / "cns_repo_config.yaml").write_text(
        f"""orchestrator:
  enabled: true
  escalation_target: parent_orchestrator
  parent_repo: "{parent}"
streams:
  - id: epics
    path: specs
    visibility: public
""",
        encoding="utf-8",
    )
    (child / "specs" / "EPIC_001_T" / "_cns").mkdir(parents=True)
    (child / "specs" / "EPIC_001_T" / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_001_T\ntitle: T\nstatus: active\n---\n",
        encoding="utf-8",
    )

    cns_site.clear_streams_settings_cache()
    ctx = _make_ctx(child, cache_ttl_seconds=300.0)

    read_calls = 0
    orig_load_ss = cns_site.cns_config.load_all_stream_settings

    def _counting_load_ss(*args, **kwargs):
        nonlocal read_calls
        read_calls += 1
        return orig_load_ss(*args, **kwargs)

    monkeypatch.setattr(cns_site.cns_config, "load_all_stream_settings", _counting_load_ss)

    p1 = cns_site._collect_streams_settings_payload(ctx)
    assert p1["ok"] is True
    assert p1["global_auto_on_done"] is False
    assert read_calls == 1

    # Second call with zero edits -> cache hit (no recompute, stat-only!)
    p2 = cns_site._collect_streams_settings_payload(ctx)
    assert p2["global_auto_on_done"] is False
    assert read_calls == 1

    # Edit external parent_repo config -> MUST invalidate immediately even with 300s TTL!
    time.sleep(0.02)
    parent_cfg.write_text(
        "orchestrator:\n  enabled: true\n  skeptic:\n    auto_on_done: true\n    require_different_model_family: true\n",
        encoding="utf-8",
    )
    p3 = cns_site._collect_streams_settings_payload(ctx)
    assert read_calls == 2
    assert p3["global_auto_on_done"] is True
    assert p3["upstream_locked"] is True


def test_streams_settings_parent_repo_symlink_and_cycle_safety(tmp_path: Path) -> None:
    repo_a = tmp_path / "repo_a"
    repo_b = tmp_path / "repo_b"
    secret = tmp_path / "outside_secret.yaml"
    secret.write_text("orchestrator:\n  parent_repo: /nonexistent\n", encoding="utf-8")

    (repo_a / ".git").mkdir(parents=True)
    (repo_a / "cns").mkdir(parents=True)
    (repo_b / ".git").mkdir(parents=True)
    (repo_b / "eos").mkdir(parents=True)

    # Cycle: A -> B -> A
    cfg_a = repo_a / "cns" / "cns_repo_config.yaml"
    cfg_a.write_text(
        f'orchestrator:\n  parent_repo: "{repo_b}"\n',
        encoding="utf-8",
    )
    cfg_b = repo_b / "eos" / "cns_repo_config.yaml"
    cfg_b.write_text(
        f'orchestrator:\n  parent_repo: "{repo_a}"\n',
        encoding="utf-8",
    )
    # Symlink at higher-priority path pointing outside repo_b
    (repo_b / "cns").mkdir(parents=True)
    sym_cfg = repo_b / "cns" / "cns_repo_config.yaml"
    os.symlink(secret, sym_cfg)

    cns_site.clear_streams_settings_cache()
    sigs = cns_site._parent_repo_configs_lstat_sig(repo_a, [cfg_a])
    assert any(isinstance(s, tuple) and s and s[0] == "unsafe_symlink" for s in sigs)
    assert any(isinstance(s, tuple) and s and s[0] == "parent_cycle" for s in sigs)


# ---------------------------------------------------------------------------
# 3. CLI & Dashboard HTTP wiring for billing_mode
# ---------------------------------------------------------------------------


def test_cli_usage_leaderboard_billing_mode_flag(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo, _ep_dir = _make_epic_repo(tmp_path, with_git=True)
    rc_sub = epic.main(["usage", "leaderboard", "--repo", str(repo), "--billing-mode", "subscription", "--json"])
    assert rc_sub == 0
    out_sub = json.loads(capsys.readouterr().out)
    assert out_sub["summary"]["billing_mode"] == "subscription"
    assert out_sub["summary"]["is_subscription_mode"] is True
    assert out_sub["summary"]["cost_basis"] == "api_equivalent_estimate"

    rc_api = epic.main(["usage", "leaderboard", "--repo", str(repo), "--billing-mode", "api", "--json"])
    assert rc_api == 0
    out_api = json.loads(capsys.readouterr().out)
    assert out_api["summary"]["billing_mode"] == "api"
    assert out_api["summary"]["is_subscription_mode"] is False
    assert out_api["summary"]["cost_basis"] == "api_billed_or_estimated"

    with pytest.raises(SystemExit) as exc_info:
        epic.main(["usage", "leaderboard", "--repo", str(repo), "--billing-mode", "invalid"])
    assert exc_info.value.code != 0


def test_http_finops_leaderboard_billing_mode_etag_isolation_and_settings(tmp_path: Path) -> None:
    repo, _ep_dir = _make_epic_repo(tmp_path, with_git=True)
    server = cns_site.create_live_server(
        repo,
        port=0,
        writable=True,
        cache_ttl_seconds=300.0,
        epic_mod=epic,
    )
    port = server.server_address[1]
    base_url = f"http://127.0.0.1:{port}"
    csrf_token = str(server.cns_csrf_token)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        # Invalid query param -> 400
        code_bad, _hdrs_bad, body_bad = _http_req(f"{base_url}/api/finops/leaderboard?billing_mode=bogus")
        assert code_bad == 400
        assert json.loads(body_bad)["error"] == "invalid_billing_mode"

        # Default site_snapshot / settings / HTML runtime cfg expose finops_billing_mode == "api"
        snap_default = cns_site.site_snapshot(repo, include_post_upgrade_notice=False)
        assert snap_default["meta"]["finops_billing_mode"] == "api"

        code_s1, _h_s1, body_s1 = _http_req(f"{base_url}/api/settings")
        assert code_s1 == 200
        s1 = json.loads(body_s1)
        assert s1["finops_billing_mode"] == "api"
        assert s1["finops"]["billing_mode"] == "api"

        html_doc = cns_site.render_site_html(snap_default, live_api_url=base_url, writable=True)
        assert '"finops_billing_mode": "api"' in html_doc

        # Distinct ETags and zero cache collision between ?billing_mode=api and ?billing_mode=subscription
        code_api, h_api, b_api = _http_req(f"{base_url}/api/finops/leaderboard?billing_mode=api")
        assert code_api == 200
        d_api = json.loads(b_api)
        assert d_api["billing_mode"] == "api"
        assert d_api["summary"]["is_subscription_mode"] is False
        etag_api = h_api["etag"]

        code_sub, h_sub, b_sub = _http_req(
            f"{base_url}/api/finops/leaderboard?billing_mode=subscription",
            headers={"If-None-Match": etag_api},
        )
        assert code_sub == 200
        d_sub = json.loads(b_sub)
        assert d_sub["billing_mode"] == "subscription"
        assert d_sub["summary"]["is_subscription_mode"] is True
        assert d_sub["summary"]["cost_basis"] == "api_equivalent_estimate"
        etag_sub = h_sub["etag"]
        assert etag_sub != etag_api

        # Matching ETag for subscription returns 304
        code_304, _h_304, _b_304 = _http_req(
            f"{base_url}/api/finops/leaderboard?billing_mode=subscription",
            headers={"If-None-Match": etag_sub},
        )
        assert code_304 == 304

        # POST /api/settings rejects invalid finops.billing_mode with 400
        code_pbad, _h_pbad, body_pbad = _http_req(
            f"{base_url}/api/settings",
            method="POST",
            headers={"X-SwarmCNS-CSRF": csrf_token},
            body={"scope": "repo", "finops": {"billing_mode": "invalid"}},
        )
        assert code_pbad == 400
        assert json.loads(body_pbad)["error"] == "invalid_finops_settings"

        # POST /api/settings updates finops.billing_mode -> invalidates cache -> leaderboard default switches
        code_pok, _h_pok, body_pok = _http_req(
            f"{base_url}/api/settings",
            method="POST",
            headers={"X-SwarmCNS-CSRF": csrf_token},
            body={"scope": "repo", "finops": {"billing_mode": "subscription"}},
        )
        assert code_pok == 200
        d_pok = json.loads(body_pok)
        assert d_pok["settings"]["finops_billing_mode"] == "subscription"
        assert d_pok["settings"]["finops"]["billing_mode"] == "subscription"

        code_s2, _h_s2, body_s2 = _http_req(f"{base_url}/api/settings")
        assert code_s2 == 200
        assert json.loads(body_s2)["finops_billing_mode"] == "subscription"

        snap_after = cns_site.site_snapshot(repo, include_post_upgrade_notice=False)
        assert snap_after["meta"]["finops_billing_mode"] == "subscription"

        code_def_after, _h_da, b_da = _http_req(f"{base_url}/api/finops/leaderboard")
        assert code_def_after == 200
        d_da = json.loads(b_da)
        assert d_da["billing_mode"] == "subscription"
        assert d_da["summary"]["is_subscription_mode"] is True
    finally:
        server.shutdown()
        server.server_close()
