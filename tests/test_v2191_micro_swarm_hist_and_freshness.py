"""Tests for EPIC_078_P29 S1-01 (micro-swarm historical average dry-run estimate)
and S1-02 (Screenshot Freshness Gate + non-blocking ship-check advisory).
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_micro_swarm  # noqa: E402
import cns_site  # noqa: E402
import cns_storage  # noqa: E402
import epic  # noqa: E402

from tests.test_v214_unhobble_linters import _init_clean_ship_repo  # noqa: E402
from tests.test_v2170_dashboard_and_i18n import _invoke_handler_in_memory  # noqa: E402


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _init_git_repo(repo: Path) -> Path:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    return repo


def _write_runs_jsonl(repo: Path, rows: list[dict]) -> Path:
    runs_path = repo / ".cns-local" / "micro_swarms" / "runs.jsonl"
    runs_path.parent.mkdir(parents=True, exist_ok=True)
    runs_path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return runs_path


# ---------------------------------------------------------------------------
# S1-01: Historical Average Output Second Estimate (Worst-Case Caps Preserved)
# ---------------------------------------------------------------------------


def test_estimate_includes_worst_case_and_empty_historical_when_no_runs(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "empty_repo")
    est = cns_micro_swarm.estimate_micro_swarm_cost(
        "triage",
        [{"agent_id": "a1", "prompt": "Check card 1"}, {"agent_id": "a2", "prompt": "Check card 2"}],
        caps={"max_output_tokens_per_call": 512},
        is_paid=True,
        cost_per_1k_input_usd=0.001,
        cost_per_1k_output_usd=0.002,
        repo_root=repo,
    )
    assert est["worst_case_estimate"] == {
        "output_tokens_per_item": 512,
        "estimated_input_tokens": est["estimated_input_tokens"],
        "estimated_output_tokens": est["estimated_output_tokens"],
        "estimated_total_tokens": est["estimated_total_tokens"],
        "estimated_cost_usd": est["estimated_cost_usd"],
    }
    assert est["estimated_output_tokens"] == 1024
    assert est["estimated_historical_output_tokens"] is None
    assert est["estimated_historical_cost_usd"] is None
    assert est["historical_sample_count"] == 0
    assert est["historical_estimate"] == {
        "available": False,
        "primitive": "triage",
        "sample_runs": 0,
        "sample_items": 0,
        "avg_output_tokens_per_item": None,
        "estimated_input_tokens": est["estimated_input_tokens"],
        "estimated_output_tokens": None,
        "estimated_total_tokens": None,
        "estimated_cost_usd": None,
    }


def test_estimate_explicit_historical_override_and_caps_always_enforce_worst_case() -> None:
    # Even when historical avg is tiny (10 tokens/item), within_caps enforces worst-case 1000 tokens/item.
    est = cns_micro_swarm.estimate_micro_swarm_cost(
        "triage",
        [{"agent_id": "a1", "prompt": "short"}, {"agent_id": "a2", "prompt": "short"}],
        caps={"max_output_tokens_per_call": 1000, "max_total_tokens": 500},
        is_paid=True,
        cost_per_1k_input_usd=0.01,
        cost_per_1k_output_usd=0.02,
        historical_avg_output_tokens_per_item=10.0,
    )
    assert est["within_caps"] is False
    assert est["estimated_output_tokens"] == 2000
    assert est["worst_case_estimate"]["output_tokens_per_item"] == 1000
    assert est["worst_case_estimate"]["estimated_output_tokens"] == 2000

    hist = est["historical_estimate"]
    assert hist["available"] is True
    assert hist["primitive"] == "triage"
    assert hist["sample_runs"] == 0
    assert hist["sample_items"] == 0
    assert hist["avg_output_tokens_per_item"] == 10.0
    assert hist["estimated_input_tokens"] == est["estimated_input_tokens"]
    assert hist["estimated_output_tokens"] == 20
    assert hist["estimated_total_tokens"] == est["estimated_input_tokens"] + 20
    expected_hist_usd = round((est["estimated_input_tokens"] / 1000.0) * 0.01 + (20 / 1000.0) * 0.02, 8)
    assert hist["estimated_cost_usd"] == expected_hist_usd
    assert hist["estimated_cost_usd"] < est["worst_case_estimate"]["estimated_cost_usd"]

    # Invalid overrides degrade cleanly to available=False without raising.
    for bad_val in (True, False, 0.0, -5.0, float("nan"), float("inf")):
        bad_est = cns_micro_swarm.estimate_micro_swarm_cost(
            "triage",
            [{"agent_id": "a1", "prompt": "short"}],
            historical_avg_output_tokens_per_item=bad_val,  # type: ignore[arg-type]
        )
        assert bad_est["historical_estimate"]["available"] is False
        assert bad_est["historical_estimate"]["avg_output_tokens_per_item"] is None


def test_weighted_historical_average_filters_and_reads_beyond_20_runs(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "hist_repo")
    rows: list[dict] = []
    # 25 matching execute runs (verifies no 20-run truncation):
    # - 24 runs with succeeded=2, truncated=0, total_output_tokens=200  -> 48 items, 4800 tok
    # - 1 run with succeeded=1, truncated=1, total_output_tokens=600   -> 2 items, 600 tok
    # Weighted avg = 5400 / 50 = 108.0 (unweighted would be ~106.0)
    for i in range(24):
        rows.append(
            {
                "burst_id": f"b-{i}",
                "mode": "execute",
                "primitive": "triage",
                "scope_id": "public",
                "succeeded": 2,
                "truncated": 0,
                "failed": 1,
                "total_output_tokens": 200,
            }
        )
    rows.append(
        {
            "burst_id": "b-big",
            "mode": "execute",
            "primitive": "triage",
            "scope_id": "public",
            "succeeded": 1,
            "truncated": 1,
            "failed": 0,
            "total_output_tokens": 600,
        }
    )
    # Non-matching rows that MUST be excluded:
    rows.extend(
        [
            {"burst_id": "dr", "mode": "dry_run", "primitive": "triage", "scope_id": "public", "succeeded": 5, "total_output_tokens": 9999},
            {"burst_id": "dn", "mode": "denied", "primitive": "triage", "scope_id": "public", "succeeded": 5, "total_output_tokens": 9999},
            {"burst_id": "other", "mode": "execute", "primitive": "screen", "scope_id": "public", "succeeded": 5, "total_output_tokens": 9999},
            {"burst_id": "zero-tok", "mode": "execute", "primitive": "triage", "scope_id": "public", "succeeded": 5, "total_output_tokens": 0},
            {"burst_id": "zero-items", "mode": "execute", "primitive": "triage", "scope_id": "public", "succeeded": 0, "truncated": 0, "failed": 5, "total_output_tokens": 500},
            {"burst_id": "bool-row", "mode": "execute", "primitive": "triage", "scope_id": "public", "succeeded": True, "total_output_tokens": 500},
        ]
    )
    _write_runs_jsonl(repo, rows)

    est = cns_micro_swarm.estimate_micro_swarm_cost(
        "triage",
        [{"agent_id": f"a{i}", "prompt": "item"} for i in range(10)],
        caps={"max_output_tokens_per_call": 500},
        is_paid=True,
        cost_per_1k_input_usd=0.001,
        cost_per_1k_output_usd=0.004,
        repo_root=repo,
        viewer=cns_storage.ViewerContext.local_cli(),
    )
    hist = est["historical_estimate"]
    assert hist["available"] is True
    assert hist["sample_runs"] == 25
    assert hist["sample_items"] == 50
    assert hist["avg_output_tokens_per_item"] == 108.0
    assert hist["estimated_output_tokens"] == 1080
    assert hist["estimated_total_tokens"] == est["estimated_input_tokens"] + 1080
    assert est["estimated_output_tokens"] == 5000
    assert est["worst_case_estimate"]["estimated_output_tokens"] == 5000
    assert est["estimated_historical_output_tokens"] == 1080
    assert est["estimated_historical_cost_usd"] == hist["estimated_cost_usd"]
    assert est["historical_sample_count"] == 25


def test_historical_estimate_zero_existence_oracle_and_scope_filtering(tmp_path: Path) -> None:
    empty_repo = _init_git_repo(tmp_path / "no_runs")
    pop_repo = _init_git_repo(tmp_path / "with_runs")
    _write_runs_jsonl(
        pop_repo,
        [
            {
                "burst_id": "pub-1",
                "mode": "execute",
                "primitive": "triage",
                "scope_id": "public",
                "succeeded": 4,
                "truncated": 0,
                "total_output_tokens": 400,
            },
            {
                "burst_id": "priv-1",
                "mode": "execute",
                "primitive": "triage",
                "scope_id": "local_private",
                "succeeded": 2,
                "truncated": 0,
                "total_output_tokens": 600,
            },
            {
                "burst_id": "enc-1",
                "mode": "execute",
                "primitive": "triage",
                "scope_id": "enclave_secret",
                "succeeded": 10,
                "truncated": 0,
                "total_output_tokens": 9000,
            },
        ],
    )
    items = [{"agent_id": "a1", "prompt": "classify"}]
    restricted = cns_storage.ViewerContext(viewer_id="restricted", visible=frozenset({"public"}))
    local_only = cns_storage.ViewerContext(viewer_id="local_only", visible=frozenset({"public", "local_private"}))

    # Zero existence oracle: restricted viewer gets byte-identical historical_estimate on empty vs populated repo.
    est_empty = cns_micro_swarm.estimate_micro_swarm_cost("triage", items, repo_root=empty_repo, viewer=restricted)
    est_pop = cns_micro_swarm.estimate_micro_swarm_cost("triage", items, repo_root=pop_repo, viewer=restricted)
    assert est_empty["historical_estimate"] == est_pop["historical_estimate"]
    assert est_pop["historical_estimate"]["available"] is False

    # Viewer with local_private sees pub-1 (400/4) + priv-1 (600/2) = 1000/6, NEVER enc-1.
    est_local = cns_micro_swarm.estimate_micro_swarm_cost("triage", items, repo_root=pop_repo, viewer=local_only)
    assert est_local["historical_estimate"]["available"] is True
    assert est_local["historical_estimate"]["sample_runs"] == 2
    assert est_local["historical_estimate"]["sample_items"] == 6
    assert est_local["historical_estimate"]["avg_output_tokens_per_item"] == round(1000.0 / 6.0, 2)

    # run_micro_swarm passes viewer through to estimate_micro_swarm_cost.
    msw_restricted = cns_micro_swarm.run_micro_swarm(
        pop_repo,
        primitive="triage",
        items=items,
        opt_in=False,
        viewer=restricted,
    )
    assert msw_restricted["estimate"]["historical_estimate"]["available"] is False

    msw_local = cns_micro_swarm.run_micro_swarm(
        pop_repo,
        primitive="triage",
        items=items,
        opt_in=False,
        viewer=local_only,
    )
    assert msw_local["estimate"]["historical_estimate"]["available"] is True
    assert msw_local["estimate"]["historical_estimate"]["sample_runs"] == 2
    assert msw_local["historical_sample_count"] == 2
    assert msw_local["estimated_historical_output_tokens"] == msw_local["estimate"]["historical_estimate"]["estimated_output_tokens"]
    assert msw_local["estimated_historical_cost_usd"] == msw_local["estimate"]["historical_estimate"]["estimated_cost_usd"]


def test_http_dry_run_endpoint_returns_history_and_enforces_viewer_scope(tmp_path: Path) -> None:
    repo, _ep = _init_clean_ship_repo(tmp_path)
    _write_runs_jsonl(
        repo,
        [
            {
                "burst_id": "http-1",
                "mode": "execute",
                "primitive": "triage",
                "scope_id": "public",
                "succeeded": 5,
                "truncated": 0,
                "total_output_tokens": 250,
            }
        ],
    )
    rw_srv = cns_site.create_live_server(repo, host="127.0.0.1", port=0, writable=True, epic_mod=epic)
    try:
        st_html, _, html_bytes = _invoke_handler_in_memory(rw_srv, "GET", "/")
        assert st_html == 200
        m_csrf = re.search(r'"csrf_token"\s*:\s*"([^"]+)"', html_bytes.decode("utf-8"))
        assert m_csrf is not None
        csrf_tok = m_csrf.group(1)
        body = json.dumps({"primitive": "triage", "item_count": 4, "is_paid": True, "cost_per_1k_input_usd": 0.001, "cost_per_1k_output_usd": 0.002}).encode("utf-8")

        st_ok, _, raw_ok = _invoke_handler_in_memory(
            rw_srv,
            "POST",
            "/api/micro-swarms/dry-run",
            headers={"X-SwarmCNS-CSRF": csrf_tok},
            body=body,
        )
        assert st_ok == 200
        payload = json.loads(raw_ok.decode("utf-8"))
        assert payload["ok"] is True
        hist = payload["estimate"]["historical_estimate"]
        assert hist["available"] is True
        assert hist["sample_runs"] == 1
        assert hist["sample_items"] == 5
        assert hist["avg_output_tokens_per_item"] == 50.0
        assert hist["estimated_output_tokens"] == 200

        # exclude_private=1 removes local_private clearance -> identical available=False shape.
        st_excl, _, raw_excl = _invoke_handler_in_memory(
            rw_srv,
            "POST",
            "/api/micro-swarms/dry-run?exclude_private=1",
            headers={"X-SwarmCNS-CSRF": csrf_tok},
            body=body,
        )
        assert st_excl == 200
        excl_payload = json.loads(raw_excl.decode("utf-8"))
        assert excl_payload["estimate"]["historical_estimate"]["available"] is False
        assert excl_payload["estimate"]["historical_estimate"]["sample_runs"] == 0
    finally:
        rw_srv.server_close()


def test_cli_micro_swarm_run_text_prints_historical_suffix(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _init_git_repo(tmp_path / "cli_repo")
    # Without history: no hist_avg_est_usd suffix.
    capsys.readouterr()
    rc_empty = epic.main(["micro-swarm", "run", "--repo", str(repo), "--primitive", "triage", "--prompt", "alpha"])
    out_empty = capsys.readouterr().out
    assert rc_empty == 0
    assert "est_usd=$" in out_empty
    assert "hist_avg_est_usd=" not in out_empty

    # With history: includes hist_avg_est_usd with avg out_tok/item and n= runs.
    _write_runs_jsonl(
        repo,
        [
            {
                "burst_id": "cli-1",
                "mode": "execute",
                "primitive": "triage",
                "scope_id": "public",
                "succeeded": 2,
                "truncated": 0,
                "total_output_tokens": 180,
            }
        ],
    )
    rc_hist = epic.main(["micro-swarm", "run", "--repo", str(repo), "--primitive", "triage", "--prompt", "alpha"])
    out_hist = capsys.readouterr().out
    assert rc_hist == 0
    assert "est_usd=$" in out_hist
    assert "hist_avg_est_usd=$" in out_hist
    assert "avg 90.0 out_tok/item, n=1 runs" in out_hist


def test_app_js_uses_historical_i18n_key_and_renders_via_node() -> None:
    app_js = (FRAMEWORK / "site_assets" / "app.js").read_text(encoding="utf-8")
    assert 't("micro_swarm.dry_run_result_with_history"' in app_js

    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node binary not installed")
    # Syntax check app.js cleanly.
    syntax = subprocess.run([node_bin, "--check", str(FRAMEWORK / "site_assets" / "app.js")], capture_output=True, text=True)
    assert syntax.returncode == 0, syntax.stderr

    # Verify en + ar templates interpolate all 6 placeholders cleanly with zero leftover braces.
    en_cat = json.loads((FRAMEWORK / "site_assets" / "i18n" / "en.json").read_text(encoding="utf-8"))
    ar_cat = json.loads((FRAMEWORK / "site_assets" / "i18n" / "ar.json").read_text(encoding="utf-8"))
    for cat in (en_cat, ar_cat):
        rendered = (
            cat["micro_swarm.dry_run_result_with_history"]
            .replace("{count}", "10")
            .replace("{tokens}", "5,000")
            .replace("{cost}", "$0.0100")
            .replace("{hist_tokens}", "1,200")
            .replace("{hist_cost}", "$0.0024")
            .replace("{runs}", "3")
        )
        assert "{" not in rendered and "}" not in rendered
        assert "5,000" in rendered and "1,200" in rendered and "3" in rendered


# ---------------------------------------------------------------------------
# S1-02: Screenshot Freshness Gate & Non-Blocking ship-check Advisory
# ---------------------------------------------------------------------------


def test_release_playbook_contains_screenshot_freshness_gate() -> None:
    playbook = (ROOT / "docs" / "RELEASE_PLAYBOOK.md").read_text(encoding="utf-8")
    assert "### Screenshot Freshness Gate (`docs/images/*.png`)" in playbook
    assert "examples/showcase-demo" in playbook
    assert "visual-artifacts-qa" in playbook
    assert "advisories[]" in playbook


def test_screenshot_freshness_advisory_helper_scenarios(tmp_path: Path) -> None:
    # 1. Consuming repo without framework/site_assets or docs/images -> None.
    plain = _init_git_repo(tmp_path / "plain")
    (plain / "README.md").write_text("hi\n", encoding="utf-8")
    _git(plain, "add", "README.md")
    _git(plain, "commit", "-m", "init")
    assert epic._check_screenshot_freshness_advisory(plain) is None

    # 2. Non-git directory with both dirs -> None (never crashes).
    nongit = tmp_path / "nongit"
    (nongit / "framework" / "site_assets").mkdir(parents=True)
    (nongit / "docs" / "images").mkdir(parents=True)
    assert epic._check_screenshot_freshness_advisory(nongit) is None

    # 3. Git repo with both dirs:
    repo = _init_git_repo(tmp_path / "ui_repo")
    (repo / "framework" / "site_assets").mkdir(parents=True)
    (repo / "docs" / "images").mkdir(parents=True)
    (repo / "framework" / "site_assets" / "app.js").write_text("// v1\n", encoding="utf-8")
    (repo / "docs" / "images" / "overview.png").write_bytes(b"PNG1")
    _git(repo, "add", "framework/site_assets/app.js", "docs/images/overview.png")
    _git(repo, "commit", "-m", "base")
    assert epic._check_screenshot_freshness_advisory(repo, base="main", head="HEAD") is None

    # Committed change to site_assets only -> advisory emitted.
    _git(repo, "checkout", "-b", "ui-change")
    (repo / "framework" / "site_assets" / "app.js").write_text("// v2\n", encoding="utf-8")
    _git(repo, "add", "framework/site_assets/app.js")
    _git(repo, "commit", "-m", "ui tweak")
    adv = epic._check_screenshot_freshness_advisory(repo, base="main", head="HEAD")
    assert adv is not None
    assert adv["id"] == "screenshot-freshness"
    assert adv["severity"] == "advisory"
    assert adv["blocking"] is False
    assert adv["site_assets_count"] == 1
    assert adv["docs_images_count"] == 0
    assert "framework/site_assets/app.js" in adv["site_assets_files"]

    # Adding docs/images update clears advisory.
    (repo / "docs" / "images" / "overview.png").write_bytes(b"PNG2")
    _git(repo, "add", "docs/images/overview.png")
    _git(repo, "commit", "-m", "refresh screenshot")
    assert epic._check_screenshot_freshness_advisory(repo, base="main", head="HEAD") is None

    # Uncommitted change to site_assets without image update triggers advisory on HEAD.
    (repo / "framework" / "site_assets" / "extra.css").write_text("body{}\n", encoding="utf-8")
    adv_wt = epic._check_screenshot_freshness_advisory(repo, base="HEAD", head="HEAD")
    assert adv_wt is not None
    assert adv_wt["blocking"] is False
    assert "framework/site_assets/extra.css" in adv_wt["site_assets_files"]

    # Untracked regenerated screenshot clears advisory.
    (repo / "docs" / "images" / "extra.png").write_bytes(b"PNG3")
    assert epic._check_screenshot_freshness_advisory(repo, base="HEAD", head="HEAD") is None


def test_ship_check_emits_non_blocking_advisory_and_keeps_7_gates(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, _ep = _init_clean_ship_repo(tmp_path)
    (repo / "framework" / "site_assets").mkdir(parents=True, exist_ok=True)
    (repo / "docs" / "images").mkdir(parents=True, exist_ok=True)
    (repo / "framework" / "site_assets" / "app.js").write_text("// v1\n", encoding="utf-8")
    (repo / "docs" / "images" / "dashboard-overview.png").write_bytes(b"PNG1")
    _git(repo, "add", "framework/site_assets/app.js", "docs/images/dashboard-overview.png")
    _git(repo, "commit", "-m", "seed ui assets and docs image")

    # Modify site_assets on a branch with a verified owning card so all 7 gates pass under --strict.
    _git(repo, "checkout", "-b", "feat/ui-change")
    epic.main([
        "new", "S1-03", "--stage", "S1", "--title", "Update dashboard layout",
        "--epic", str(_ep), "--owns-paths", "framework/site_assets/app.js",
        "--scope", "Update dashboard layout", "--acceptance", "Layout updated",
    ])
    epic.main([
        "claim", "S1-03", "--agent", "w1", "--epic", str(_ep), "--owns-paths", "framework/site_assets/app.js",
    ])
    (repo / "framework" / "site_assets" / "app.js").write_text("// v2 visible layout\n", encoding="utf-8")
    epic.main([
        "verify", "S1-03", "--epic", str(_ep), "--agent", "w1", "--",
        sys.executable, "-c", "assert True",
    ])
    epic.main([
        "release", "S1-03", "--agent", "w1", "--status", "done", "--skeptic-by", "auditor", "--note", "ok", "--epic", str(_ep),
    ])
    epic.main(["checkpoint", "--epic", str(_ep)])
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "update dashboard layout")

    # JSON mode: gate_count stays 7, advisory appears in top-level advisories[], ok=True, rc=0 under --strict.
    capsys.readouterr()
    rc_json = epic.main(["ship-check", "--repo", str(repo), "--base", "HEAD~1", "--head", "HEAD", "--strict", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert rc_json == 0, payload
    assert payload["ok"] is True
    assert payload["exit_code"] == 0
    assert payload["gate_count"] == 7
    assert len(payload["gates"]) == 7
    assert len(payload["advisories"]) == 1
    assert payload["advisories"][0]["id"] == "screenshot-freshness"
    assert payload["advisories"][0]["blocking"] is False

    # Text mode: prints [ADVISORY] screenshot-freshness and still exits 0.
    rc_txt = epic.main(["ship-check", "--repo", str(repo), "--base", "HEAD~1", "--head", "HEAD", "--strict"])
    txt_out = capsys.readouterr().out
    assert rc_txt == 0
    assert "[ADVISORY] screenshot-freshness" in txt_out
