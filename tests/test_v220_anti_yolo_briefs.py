"""Comprehensive tests for EPIC_080_RCP S1-02: Anti-YOLO Decision Context Briefs,
Policy & Security Blast-Radius flags, custom 3rd-option reply path, CLI/PreInvocation
formatting, PRIV-06 preservation, and upgraded shipped-epic FO-* auto-flush.
"""

from __future__ import annotations

import argparse
import ast
import json
import subprocess
import sys
import types
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK = ROOT / "framework"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_attention  # noqa: E402
import cns_board  # noqa: E402
import cns_config  # noqa: E402
import cns_followon  # noqa: E402
import cns_storage  # noqa: E402
import epic as epic_mod  # noqa: E402


def _make_repo(tmp_path: Path, name: str = "anti_yolo_repo") -> tuple[Path, epic_mod.Epic]:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Tester"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "tester@example.com"], check=True)
    (repo / ".gitignore").write_text(".cns-local/\n.eos-local/\n.cns-board/\n.eos-board/\n", encoding="utf-8")
    cns_dir = repo / "cns"
    cns_dir.mkdir(exist_ok=True)
    (cns_dir / "cns_repo_config.yaml").write_text(
        "schema_version: 1\nprivacy:\n  repo_posture: private_team\n",
        encoding="utf-8",
    )
    ep_dir = repo / "specs" / "EPIC_001_ACT"
    epic_mod.init_epic(ep_dir, "EPIC_001_ACT", "Active Epic", light=True, scope="Active work")
    ep = epic_mod.load_epic(ep_dir)
    epic_mod.new_card(ep, "S1-01", "Active task", stage="S1", scope="Do S1-01")
    (repo / "README.md").write_text("# Test\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
    cns_board.clear_caches()
    epic_mod.clear_path_caches()
    return repo, ep


def _has_network_imports(py_path: Path) -> list[str]:
    tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
    banned = {"socket", "urllib", "http", "requests", "httpx", "aiohttp"}
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".", 1)[0] in banned:
                    found.append(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module.split(".", 1)[0] in banned:
                found.append(node.module)
    return found


# ---------------------------------------------------------------------------
# 1. Zero-network invariant & all 8 blast-radius classes + risk escalation
# ---------------------------------------------------------------------------


def test_blast_radius_flags_contract_and_zero_network() -> None:
    assert _has_network_imports(FRAMEWORK / "cns_attention.py") == []
    expected = {
        "secrets",
        "iam_auth",
        "prod_deploy",
        "destructive_delete",
        "public_visibility",
        "billing_spend",
        "external_comms",
        "schema_migration",
    }
    assert set(cns_attention.BLAST_RADIUS_FLAGS.keys()) == expected
    for fid, spec in cns_attention.BLAST_RADIUS_FLAGS.items():
        assert spec["id"] == fid
        assert spec["severity"] in ("critical", "high", "medium", "low")
        assert spec["label"]


@pytest.mark.parametrize(
    ("item", "expected_flag", "expected_risk"),
    [
        ({"title": "Rotate API key in .env.production"}, "secrets", "critical"),
        ({"title": "Run rm -rf on stale build directory and delete branch"}, "destructive_delete", "critical"),
        ({"title": "Trigger production deploy and update DNS records"}, "prod_deploy", "critical"),
        ({"title": "Flip repo visibility private -> public (PRIV-06 review)"}, "public_visibility", "critical"),
        ({"title": "Update RBAC permissions and OAuth scopes middleware"}, "iam_auth", "high"),
        ({"title": "Increase cloud spend cap and Stripe billing tier"}, "billing_spend", "high"),
        ({"title": "Apply Alembic schema migration with alter table backfill"}, "schema_migration", "high"),
        ({"title": "Send announcement email and open public PR"}, "external_comms", "medium"),
        # Snake-case action names
        ({"title": "Approve request", "kind": "delete_branch"}, "destructive_delete", "critical"),
        ({"title": "Approve request", "kind": "schema_migration"}, "schema_migration", "high"),
        ({"title": "Approve request", "kind": "send_email"}, "external_comms", "medium"),
        # Path-driven detection
        ({"title": "Update config", "paths": ["migrations/0042_add_index.sql"]}, "schema_migration", "high"),
        ({"title": "Adjust handler", "paths": ["services/auth/rbac.py"]}, "iam_auth", "high"),
        ({"title": "Patch deploy", "paths": ["deploy/prod/values.yaml"]}, "prod_deploy", "critical"),
        ({"title": "Check env", "paths": [".env.local"]}, "secrets", "critical"),
    ],
)
def test_classify_blast_radius_all_eight_classes(
    item: dict[str, Any], expected_flag: str, expected_risk: str
) -> None:
    flags, risk_level = cns_attention.classify_blast_radius(item)
    flag_ids = {f["id"] for f in flags}
    assert expected_flag in flag_ids
    assert risk_level == expected_risk
    for f in flags:
        assert set(f.keys()) == {"id", "severity", "label", "reason"}
        assert f["severity"] in ("critical", "high", "medium", "low")


def test_classify_blast_radius_low_risk_and_false_positive_resistance() -> None:
    flags, risk = cns_attention.classify_blast_radius(
        {"title": "Format platform keyboard hotkey enroll product helper", "scope": "refactor label"}
    )
    assert flags == []
    assert risk == "low"


def test_classify_blast_radius_ordering_dedup_and_secret_scrubbing(tmp_path: Path) -> None:
    repo, _ = _make_repo(tmp_path, "br_repo")
    env_file = repo / ".env.production"
    env_file.write_text("DUMMY=1\n", encoding="utf-8")
    fake_tok = "sk-" + "proj-" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6"
    flags, risk = cns_attention.classify_blast_radius(
        {
            "title": f"Send email after updating .env.production with {fake_tok} and RBAC permissions",
            "paths": [".env.production", "deploy/prod/k8s.yaml"],
        },
        repo_root=repo,
    )
    assert risk == "critical"
    ids = [f["id"] for f in flags]
    assert len(ids) == len(set(ids))
    # Critical flags ordered ahead of high and medium
    sev_order = [{"critical": 0, "high": 1, "medium": 2, "low": 3}[f["severity"]] for f in flags]
    assert sev_order == sorted(sev_order)
    # In-repo note added safely for existing contained file
    sec_flag = next(f for f in flags if f["id"] == "secrets")
    assert sec_flag["severity"] == "critical"
    # Raw token must never appear in any flag reason
    assert fake_tok not in json.dumps(flags)


# ---------------------------------------------------------------------------
# 2. build_anti_yolo_brief() contract
# ---------------------------------------------------------------------------


def test_build_anti_yolo_brief_structure_and_anti_yolo_recommendations() -> None:
    # Critical action approval: must NOT recommend Approve
    crit_brief = cns_attention.build_anti_yolo_brief(
        {
            "id": "APR-900",
            "category": "action_approvals",
            "epic": "EPIC_001_ACT",
            "card": "S1-01",
            "author": "worker-1",
            "title": "Run production deploy and rotate secrets",
        }
    )
    assert 1 <= len(crit_brief["context_lines"]) <= 2
    assert "EPIC_001_ACT" in crit_brief["context_lines"][0]
    assert "S1-01" in crit_brief["context_lines"][0]
    assert crit_brief["risk_level"] == "critical"
    assert {f["id"] for f in crit_brief["blast_radius_flags"]} >= {"prod_deploy", "secrets"}
    assert 2 <= len(crit_brief["options"]) <= 3
    rec_opts = [o for o in crit_brief["options"] if o["recommended"]]
    assert len(rec_opts) == 1
    assert rec_opts[0]["id"] == "deny"
    assert "deny" in crit_brief["recommendation"].lower()
    assert "--action custom" in crit_brief["custom_reply_prompt"]
    assert "APR-900" in crit_brief["custom_reply_prompt"]

    # Low-risk decision with custom options (<=2) auto-adds custom 3rd option
    custom_brief = cns_attention.build_anti_yolo_brief(
        {
            "id": "DEC-42",
            "category": "decisions",
            "title": "Pick cache TTL window",
            "options": [
                {"id": "opt_a", "label": "5 minutes", "summary": "Fresher reads"},
                {"id": "opt_b", "label": "30 minutes", "summary": "Lower load"},
            ],
            "recommendation": "Use 30 minutes for steady workloads",
        }
    )
    assert custom_brief["risk_level"] == "low"
    assert len(custom_brief["options"]) == 3
    assert custom_brief["options"][0]["recommended"] is True
    assert custom_brief["options"][2]["id"] == "custom"
    assert "30 minutes" in custom_brief["recommendation"]


# ---------------------------------------------------------------------------
# 3. collect_owner_attention(), formatting, PRIV-06 & custom 3rd-option reply
# ---------------------------------------------------------------------------


def test_collect_owner_attention_enriches_all_categories_and_preserves_priv06(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, ep = _make_repo(tmp_path, "att_all5")
    meta_dir = cns_config.resolve_epic_meta_dir(ep.root)

    # 1. owner_inbox
    epic_mod.append_owner_inbox(ep, message="Review email broadcast draft", kind="note", card_id="S1-01")

    # 2. direct_mentions
    cns_board.post_message(
        repo,
        from_agent="worker-1",
        to="@owner",
        kind="escalation",
        message="Need decision on RBAC permissions",
        epic="EPIC_001_ACT",
        needs_human=True,
    )

    # 3. public decision + private decision in decision_ledger.json
    (meta_dir / "DECISIONS.md").write_text(
        "# Decisions\n\n- **DEC-001**: Pending owner choice on Alembic schema migration.\n",
        encoding="utf-8",
    )
    local_dir = repo / ".cns-local"
    local_dir.mkdir(exist_ok=True)
    (local_dir / "decision_ledger.json").write_text(
        json.dumps(
            {
                "decisions": {
                    "DEC-PRIV-1": {
                        "id": "DEC-PRIV-1",
                        "status": "pending",
                        "title": "Secret pricing billing cap",
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    # 4. action_approvals
    fake_ap = types.SimpleNamespace(
        list_pending_approvals=lambda _r: [
            {
                "approval_id": "APR-55",
                "status": "pending",
                "summary": "Authorize production deploy",
                "action": "prod_deploy",
            }
        ]
    )
    monkeypatch.setitem(sys.modules, "cns_action_policy", fake_ap)

    # 5. awaiting_owner card with owns_paths touching .env
    card_path = meta_dir / "work" / "S1-01.md"
    card_txt = card_path.read_text(encoding="utf-8")
    card_txt = card_txt.replace(
        "status: todo",
        'status: wait-human\nowns_paths: [".env.staging"]',
    )
    card_path.write_text(card_txt, encoding="utf-8")

    summary = cns_attention.collect_owner_attention(repo)
    assert summary["counts"]["owner_inbox"] == 1
    assert summary["counts"]["direct_mentions"] == 1
    assert summary["counts"]["decisions"] == 2
    assert summary["counts"]["action_approvals"] == 1
    assert summary["counts"]["awaiting_owner"] == 1

    # Every item across all 5 categories carries `brief` and leaks zero internal `_brief_meta`
    for cat in cns_attention.ATTENTION_CATEGORIES:
        for item in summary["categories"][cat]:
            assert "_brief_meta" not in item
            brief = item["brief"]
            assert 1 <= len(brief["context_lines"]) <= 2
            assert brief["risk_level"] in ("critical", "high", "medium", "low")
            assert 2 <= len(brief["options"]) <= 3
            assert brief["recommendation"]
            assert brief["custom_reply_prompt"]

    # Card owns_paths `.env.staging` escalated awaiting_owner item to critical/secrets
    awaiting_item = summary["categories"]["awaiting_owner"][0]
    assert awaiting_item["brief"]["risk_level"] == "critical"
    assert any(f["id"] == "secrets" for f in awaiting_item["brief"]["blast_radius_flags"])

    # CLI & PreInvocation formatters surface blast-radius flags, context, rec & custom hint
    rendered = cns_attention.format_attention_text(summary)
    assert "[CRITICAL:" in rendered
    assert "Origin (" in rendered
    assert "Rec:" in rendered
    assert "--action custom --note" in rendered

    pre_lines = cns_attention.format_pre_invocation_attention_lines(repo, max_lines=6)
    assert pre_lines and "[SwarmCNS Attention]" in pre_lines[0]
    assert len(pre_lines) <= 6
    joined_pre = "\n".join(pre_lines)
    assert "[" in joined_pre and "Rec:" in joined_pre
    assert "--action custom" in joined_pre

    # Zero-item formatting stays crisp
    assert cns_attention.format_attention_text({"total_count": 0, "items": []}) == "SwarmCNS Owner Attention: 0 pending items."

    # PRIV-06 / ViewerContext strictly exclude private items and their brief text
    pub_excl = cns_attention.collect_owner_attention(repo, exclude_private=True)
    pub_viewer = cns_attention.collect_owner_attention(repo, viewer=cns_storage.ViewerContext.public_only())
    for view in (pub_excl, pub_viewer):
        assert view["counts"]["action_approvals"] == 0
        blob = json.dumps(view)
        assert "DEC-PRIV-1" not in blob
        assert "Secret pricing billing cap" not in blob
        assert "APR-55" not in blob


def test_resolve_custom_third_option_across_categories_and_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    repo, ep = _make_repo(tmp_path, "custom_reply_repo")
    meta_dir = cns_config.resolve_epic_meta_dir(ep.root)

    # Seed all categories
    epic_mod.append_owner_inbox(ep, message="Approve note", kind="note", card_id="S1-01")
    dm = cns_board.post_message(
        repo, from_agent="worker-1", to="@owner", kind="question", message="Which cache?", needs_human=True
    )
    (meta_dir / "DECISIONS.md").write_text(
        "# Decisions\n\n- **DEC-010**: Pending choice on API versioning.\n", encoding="utf-8"
    )
    fo = cns_followon.add_followon(
        repo, kind="decision", title="Choose queue retry policy", created_by="coord"
    )["followon"]
    card_path = meta_dir / "work" / "S1-01.md"
    card_path.write_text(card_path.read_text(encoding="utf-8").replace("status: todo", "status: wait-human"), encoding="utf-8")

    approve_called: list[str] = []
    fake_ap = types.SimpleNamespace(
        list_pending_approvals=lambda _r: [{"approval_id": "APR-1", "status": "pending", "summary": "Prod deploy"}],
        approve_action=lambda _r, aid, **kw: approve_called.append(aid) or {"ok": True},
    )
    monkeypatch.setitem(sys.modules, "cns_action_policy", fake_ap)

    # Empty custom note fails loudly
    empty_res = cns_attention.resolve_owner_attention_item(
        repo, "DEC-010", category="decisions", action="custom", note=""
    )
    assert empty_res["ok"] is False
    assert empty_res["error"] == "empty_custom_note"

    # Custom reply on action_approvals NEVER silently executes approve
    ap_res = cns_attention.resolve_owner_attention_item(
        repo, "APR-1", category="action_approvals", action="custom", note="Deploy staging first, not prod"
    )
    assert ap_res["ok"] is True
    assert ap_res["action"] == "custom_reply"
    assert ap_res["approval_executed"] is False
    assert approve_called == []

    # Custom reply on direct_mentions posts to board
    dm_res = cns_attention.resolve_owner_attention_item(
        repo, dm["id"], category="direct_mentions", action="custom", note="Use hybrid LRU+TTL cache"
    )
    assert dm_res["ok"] is True and dm_res["action"] == "custom_reply"
    assert any("Use hybrid LRU+TTL cache" in str(m.get("message") or "") for m in cns_board.read_messages(repo))

    # Custom reply on FO-* resolves followon ledger
    fo_res = cns_attention.resolve_owner_attention_item(
        repo, fo["id"], category="decisions", action="custom", note="Exponential backoff capped at 5m"
    )
    assert fo_res["ok"] is True and fo_res["action"] == "custom_reply" and fo_res["source"] == "followon_ledger"
    assert all(r["id"] != fo["id"] for r in cns_followon.list_followons(repo, status="open", kind="decision"))

    # Custom reply on awaiting_owner posts direction with card ID
    card_res = cns_attention.resolve_owner_attention_item(
        repo, "S1-01", category="awaiting_owner", action="custom", note="Proceed with read-only dry run"
    )
    assert card_res["ok"] is True and card_res["action"] == "custom_reply"
    assert any("Proceed with read-only dry run" in str(m.get("message") or "") for m in cns_board.read_messages(repo))

    # CLI parser accepts --action custom --note
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd")
    cns_attention.register_attention_subparser(sub)
    parsed = parser.parse_args(["attention", "--repo", str(repo), "--resolve", "DEC-010", "--action", "custom", "--note", "Keep v1 and add v2 header", "--json"])
    rc = cns_attention.cmd_attention(parsed)
    assert rc == 0
    cli_out = json.loads(capsys.readouterr().out)
    assert cli_out["ok"] is True and cli_out["action"] == "custom_reply"
    assert cli_out["note"] == "Keep v1 and add v2 header"


# ---------------------------------------------------------------------------
# 4. Upgraded flush_shipped_followon_decisions() (FO-20261230-002 shape)
# ---------------------------------------------------------------------------


def test_flush_shipped_followon_decisions_matches_unlinked_artifacts_and_safeguards_open(tmp_path: Path) -> None:
    repo, _ = _make_repo(tmp_path, "fo_artifact_flush")

    # Completed EPIC_075_HRD matching real repo metadata & done card owns_paths
    hrd_dir = repo / "specs" / "EPIC_075_HRD" / "_cns"
    (hrd_dir / "work").mkdir(parents=True)
    today_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    (hrd_dir / "EPIC.md").write_text(
        "---\n"
        "id: EPIC_075_HRD\n"
        'title: "Herdr v2 Native Mod, Layout, Link Handler & HC Protocol Bridge"\n'
        "status: complete\n"
        'scope: "Upgrade plugins/herdr-swarmcns into a substantive Apache-2.0 native Herdr v2 herdr-app mod, cockpit layout, link handler, OSC 7501/7577 + hc bridge, offline test suite, docs, and awesome-herdr PR draft"\n'
        f'created: "{today_iso}"\n'
        f'updated: "{today_iso}"\n'
        "---\n",
        encoding="utf-8",
    )
    (hrd_dir / "work" / "S1-01.md").write_text(
        "---\n"
        "id: S1-01\n"
        'title: "Native Herdr v2 mod"\n'
        "status: done\n"
        'owns_paths: ["plugins/herdr-swarmcns/mods", "plugins/herdr-swarmcns/layouts", "plugins/herdr-swarmcns/README.md"]\n'
        f'updated: "{today_iso}"\n'
        "---\n",
        encoding="utf-8",
    )

    # Active epic with unique path
    act_dir = repo / "specs" / "EPIC_080_RCP" / "_cns"
    (act_dir / "work").mkdir(parents=True)
    (act_dir / "EPIC.md").write_text(
        "---\n"
        "id: EPIC_080_RCP\n"
        'title: "Human Recap"\n'
        "status: active\n"
        'scope: "Deliver framework/cns_recap.py"\n'
        'created: "2026-12-31"\n'
        "---\n",
        encoding="utf-8",
    )

    # 1. FO-20261230-002-shaped unlinked decision (even fresh <48h!) -> MUST auto-flush citing EPIC_075_HRD
    f_shipped = cns_followon.add_followon(
        repo,
        kind="decision",
        title="Decide whether to invest in a native Herdr v2 `herdr-app` mod / `hc` integration for [plugins/herdr-swarmcns](file://[REDACTED]/swarmcns/plugins/herdr-swarmcns/README.md) or drop the `awesome-herdr` l",
        created_by="session-10d4eeab",
    )["followon"]

    # 2. Same path, genuinely open unrelated future feature (<2 domain tokens) -> MUST KEEP
    f_unrelated_same_path = cns_followon.add_followon(
        repo,
        kind="decision",
        title="Add Windows ConPTY support to plugins/herdr-swarmcns?",
        created_by="owner",
    )["followon"]

    # 3. Matching keywords, NO concrete repo-relative path -> MUST KEEP
    f_no_path = cns_followon.add_followon(
        repo,
        kind="decision",
        title="Should we promote native Herdr v2 herdr-app mod in our newsletter?",
        created_by="owner",
    )["followon"]

    # 4. Concrete path owned only by an ACTIVE epic -> MUST KEEP
    f_active_path = cns_followon.add_followon(
        repo,
        kind="decision",
        title="Should framework/cns_recap.py default to 18 lines?",
        created_by="owner",
    )["followon"]

    # 5. Explicitly linked to an active source_epic -> MUST KEEP even with matching path/tokens
    f_linked_active = cns_followon.add_followon(
        repo,
        kind="decision",
        title="Revisit native Herdr v2 herdr-app mod layout inside plugins/herdr-swarmcns",
        source_epic="EPIC_080_RCP",
        created_by="owner",
    )["followon"]

    # Dry run reports match without closing ledger
    dry = cns_attention.flush_shipped_followon_decisions(repo, dry_run=True)
    dry_map = {r["id"]: r for r in dry["flushed"]}
    assert f_shipped["id"] in dry_map
    assert "EPIC_075_HRD" in dry_map[f_shipped["id"]]["reason"]
    assert "plugins/herdr-swarmcns" in dry_map[f_shipped["id"]]["reason"]
    assert dry_map[f_shipped["id"]]["action"] == "would_resolve_done"
    assert f_unrelated_same_path["id"] not in dry_map
    assert f_no_path["id"] not in dry_map
    assert f_active_path["id"] not in dry_map
    assert f_linked_active["id"] not in dry_map
    assert any(r["id"] == f_shipped["id"] for r in cns_followon.list_followons(repo, status="open", kind="decision"))

    # Apply mode resolves only the genuinely shipped artifact decision
    applied = cns_attention.flush_shipped_followon_decisions(repo, dry_run=False)
    flushed_ids = {r["id"] for r in applied["flushed"]}
    assert flushed_ids == {f_shipped["id"]}
    remaining_ids = {r["id"] for r in cns_followon.list_followons(repo, status="open", kind="decision")}
    assert f_shipped["id"] not in remaining_ids
    assert {f_unrelated_same_path["id"], f_no_path["id"], f_active_path["id"], f_linked_active["id"]} <= remaining_ids


def test_p0_hold_defer_never_closes_or_marks_done(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, ep = _make_repo(tmp_path, "hold_defer_repo")
    meta_dir = cns_config.resolve_epic_meta_dir(ep.root)
    epic_mod.append_owner_inbox(ep, message="Check release plan", kind="note", card_id="S1-01")
    dm = cns_board.post_message(
        repo, from_agent="worker-1", to="@owner", kind="question", message="Need answer?", needs_human=True
    )
    (meta_dir / "DECISIONS.md").write_text("# Decisions\n\n- **DEC-HOLD-1**: Pending review.\n", encoding="utf-8")
    fo = cns_followon.add_followon(repo, kind="decision", title="Deferrable choice", created_by="coord")["followon"]
    card_path = meta_dir / "work" / "S1-01.md"
    card_path.write_text(card_path.read_text(encoding="utf-8").replace("status: todo", "status: wait-human"), encoding="utf-8")
    fake_ap = types.SimpleNamespace(
        list_pending_approvals=lambda _r: [{"approval_id": "APR-HOLD", "status": "pending", "summary": "Prod deploy"}],
    )
    monkeypatch.setitem(sys.modules, "cns_action_policy", fake_ap)

    snap = cns_attention.collect_owner_attention(repo)
    inbox_id = snap["categories"]["owner_inbox"][0]["id"]

    # FO-* defer sets ledger status to deferred (NEVER done!)
    r_fo = cns_attention.resolve_owner_attention_item(repo, fo["id"], category="decisions", action="defer")
    assert r_fo["ok"] is True and r_fo["action"] == "defer"
    deferred_rows = cns_followon.list_followons(repo, status="deferred", kind="decision")
    assert any(r["id"] == fo["id"] for r in deferred_rows)
    assert all(r["id"] != fo["id"] for r in cns_followon.list_followons(repo, status="done", kind="decision"))

    # Non-FO hold/defer is strictly non-closing (items remain visible!)
    for cat, iid, act in (
        ("owner_inbox", inbox_id, "hold"),
        ("direct_mentions", dm["id"], "defer"),
        ("decisions", "DEC-HOLD-1", "hold"),
        ("awaiting_owner", "S1-01", "hold"),
        ("action_approvals", "APR-HOLD", "defer"),
    ):
        res = cns_attention.resolve_owner_attention_item(repo, iid, category=cat, action=act)
        assert res["ok"] is True and res["source"] == "non_closing"
        if cat == "action_approvals":
            assert res["approval_executed"] is False

    after = cns_attention.collect_owner_attention(repo)
    assert after["counts"]["owner_inbox"] == 1
    assert after["counts"]["direct_mentions"] == 1
    assert after["counts"]["awaiting_owner"] == 1
    assert after["counts"]["action_approvals"] == 1
    assert any(i["id"] == "DEC-HOLD-1" for i in after["categories"]["decisions"])


def test_p1_not_found_all_categories_namespaced_acks_and_title_scrub(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, _ = _make_repo(tmp_path, "att_p1_repo")
    for cat in cns_attention.ATTENTION_CATEGORIES:
        res = cns_attention.resolve_owner_attention_item(repo, "NOPE-999", category=cat, action="ack")
        assert res["ok"] is False and res["error"] == "item_not_found"

    # Namespaced acks do not collide across categories; legacy bare IDs still work
    cns_attention._save_local_ack(repo, "SHARED-1", category="decisions", note="ack dec")
    acks = cns_attention._load_local_acks(repo)
    assert cns_attention._is_locally_acked(acks, "decisions", "SHARED-1") is True
    assert cns_attention._is_locally_acked(acks, "owner_inbox", "SHARED-1") is False
    cns_attention._save_local_ack(repo, "LEGACY-1", note="bare")
    acks2 = cns_attention._load_local_acks(repo)
    assert cns_attention._is_locally_acked(acks2, "owner_inbox", "LEGACY-1") is True

    # Secret in title is scrubbed by format_attention_text and max_lines is strictly sliced
    fake_tok = "sk-" + "proj-" + "Z9y8X7w6V5u4T3s2R1q0P9o8N7m6"
    cns_board.post_message(
        repo,
        from_agent="worker-1",
        to="@owner",
        kind="question",
        message=f"Leaked {fake_tok}?",
        needs_human=True,
    )
    snap = cns_attention.collect_owner_attention(repo)
    assert fake_tok not in cns_attention.format_attention_text(snap)
    assert len(cns_attention.format_pre_invocation_attention_lines(repo, max_lines=1)) == 1
    assert len(cns_attention.format_pre_invocation_attention_lines(repo, max_lines=2)) == 2


def test_p1_raw_abs_tilde_blast_radius_gate_and_scope_id(tmp_path: Path) -> None:
    repo, ep = _make_repo(tmp_path, "att_raw_paths")
    flags_ssh, risk_ssh = cns_attention.classify_blast_radius({"title": "Check key", "paths": ["~/.ssh/id_ed25519"]})
    assert risk_ssh == "critical" and any(f["id"] == "secrets" for f in flags_ssh)

    flags_mig, risk_mig = cns_attention.classify_blast_radius({"title": "Run step", "target": "/srv/app/migrations/001.sql"})
    assert risk_mig == "high" and any(f["id"] == "schema_migration" for f in flags_mig)

    flags_auth, risk_auth = cns_attention.classify_blast_radius({"title": "Patch file", "owns_paths": ["/opt/app/auth/rbac.py"]})
    assert risk_auth == "high" and any(f["id"] == "iam_auth" for f in flags_auth)

    epic_mod.append_owner_inbox(ep, message="Inbox note", kind="note", card_id="S1-01")
    meta_dir = cns_config.resolve_epic_meta_dir(ep.root)
    cpath = meta_dir / "work" / "S1-01.md"
    cpath.write_text(cpath.read_text(encoding="utf-8").replace("status: todo", "status: wait-human"), encoding="utf-8")
    snap = cns_attention.collect_owner_attention(repo)
    inbox_item = snap["categories"]["owner_inbox"][0]
    await_item = snap["categories"]["awaiting_owner"][0]
    assert inbox_item["scope_id"] == "public"
    assert await_item["scope_id"] == "public"
    assert "gate_decision" in inbox_item["brief"]
    assert inbox_item["brief"]["gate_decision"] in ("allow_recap", "allow_brief_with_guardrail")


def test_p1_flush_safeguards_date_prose_future_semver_and_resolve_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, _ = _make_repo(tmp_path, "fo_p1_safeguards")
    old_ep = repo / "specs" / "EPIC_050_OLD" / "_cns"
    (old_ep / "work").mkdir(parents=True)
    (old_ep / "EPIC.md").write_text(
        "---\nid: EPIC_050_OLD\ntitle: \"Old Widget\"\nstatus: complete\n"
        "scope: \"Delivered cli/mcp docs and src/widget_old.py\"\nupdated: \"2025-01-01\"\n---\n",
        encoding="utf-8",
    )
    f_newer = cns_followon.add_followon(
        repo,
        kind="decision",
        title="Rework src/widget_old.py widget parser",
        created_by="owner",
    )["followon"]
    f_prose = cns_followon.add_followon(
        repo,
        kind="decision",
        title="Design cli/mcp widget experience",
        created_by="owner",
    )["followon"]
    f_future = cns_followon.add_followon(
        repo,
        kind="decision",
        title="Should we drop legacy flag in v9.9.9 after v2.19.0 shipped?",
        created_by="owner",
    )["followon"]

    dry = cns_attention.flush_shipped_followon_decisions(repo, dry_run=True, current_version="2.19.1")
    flushed_ids = {r["id"] for r in dry["flushed"]}
    assert f_newer["id"] not in flushed_ids
    assert f_prose["id"] not in flushed_ids
    assert f_future["id"] not in flushed_ids

    # resolve_followon() raising MUST NOT append item to flushed
    f_ship = cns_followon.add_followon(
        repo,
        kind="decision",
        title="Ship EPIC_050_OLD follow-up",
        created_by="owner",
    )["followon"]

    def _boom(*_a: Any, **_kw: Any) -> Any:
        raise RuntimeError("ledger locked")

    monkeypatch.setattr(cns_followon, "resolve_followon", _boom)
    res_err = cns_attention.flush_shipped_followon_decisions(repo, dry_run=False, current_version="2.19.1")
    assert all(r["id"] != f_ship["id"] for r in res_err["flushed"])
