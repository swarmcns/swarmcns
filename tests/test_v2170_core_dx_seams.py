"""Tests for SwarmCNS v2.17.0 Core DX seams (S1-08 & S1-09).

Covers:
1. scripts/install.py --upgrade:
   - Distinguishes unassigned personal/ops in_progress cards (agent: null, no claimed_session_id)
     from genuinely active agent-claimed code cards (agent set or claimed_session_id set).
   - Unassigned personal/ops cards do NOT cause false-alarm active-agent upgrade refusals and
     are reported in res['unassigned_in_progress'] + non-blocking CLI note.
   - Standing ledger stages (PAP/CRM/IDE/WCH/NOT) remain silently ignored.
   - Active agent-claimed or session-claimed non-ledger cards still block --upgrade unless force=True.
2. framework/cns_followon.py harvester noise filtering:
   - Filters 'None new', 'None new — ...', 'None remaining', 'No new follow-ons — ...',
     'Zero new items', and already-tracked FO-YYYYMMDD-NNN summary bullets (markdown and fenced).
   - Preserves real new follow-ons including 'Pre-existing bug: ...' and new tasks that merely
     reference an FO- ID as context rather than summarizing an already-tracked item.
3. tests/test_v2161_mcp_perf_and_batch.py CI timing helper:
   - Strict local budgets when CI is unset/false/0; scaled CI budgets when CI is true/1/yes.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_followon  # noqa: E402
import epic as epic_mod  # noqa: E402


def _load_install_module():
    spec = importlib.util.spec_from_file_location("cns_install_v2170", REPO_ROOT / "scripts" / "install.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_v2161_perf_module():
    spec = importlib.util.spec_from_file_location(
        "test_v2161_perf_helper",
        REPO_ROOT / "tests" / "test_v2161_mcp_perf_and_batch.py",
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _init_repo(tmp_path: Path, name: str = "dx_repo") -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True, capture_output=True)
    (repo / ".gitignore").write_text(".cns-board/\n.cns-local/\ninternal/private/\n", encoding="utf-8")
    return repo


# ---------------------------------------------------------------------------
# 1. scripts/install.py --upgrade in_progress triage
# ---------------------------------------------------------------------------


def test_install_upgrade_allows_unassigned_personal_ops_in_progress_cards(tmp_path: Path) -> None:
    installer = _load_install_module()
    dest = _init_repo(tmp_path, "ops_upgrade_repo")
    installer.install(dest)

    # Code epic with unassigned ops/personal/general in_progress cards
    code_ep_dir = dest / "specs" / "EPIC_001_APP"
    epic_mod.init_epic(code_ep_dir, "EPIC_001_APP", "App Epic")
    code_ep = epic_mod.load_epic(code_ep_dir, repo_root=dest)
    epic_mod.new_card(code_ep, "INB-01", "Unassigned inbox triage", "INB", status="in_progress", scope="Triage")
    # Simulate a custom module/standing OPS-01 card file on disk (no agent claim)
    (code_ep_dir / "_cns" / "work" / "OPS-01.md").write_text(
        "---\nid: OPS-01\ntitle: \"Standing ops tracker\"\nstage: OPS\nstatus: in_progress\nagent: null\n---\n\n# OPS-01\n",
        encoding="utf-8",
    )
    epic_mod.new_card(code_ep, "S1-01", "Personal check-in", "S1", status="in_progress", tags=["personal"], scope="Personal")
    epic_mod.new_card(code_ep, "S1-02", "Unclaimed Kanban note", "S1", status="in_progress", scope="Kanban")

    # Ops/CRM named epic with unassigned card
    ops_ep_dir = dest / "specs" / "EPIC_003_CRM"
    epic_mod.init_epic(ops_ep_dir, "EPIC_003_CRM", "CRM Epic")
    ops_ep = epic_mod.load_epic(ops_ep_dir, repo_root=dest)
    epic_mod.new_card(ops_ep, "S1-01", "Partner outreach", "S1", status="in_progress", scope="Outreach")

    # Private internal/private epic with unassigned card
    priv_ep_dir = dest / "internal" / "private" / "EPIC_099_PER"
    epic_mod.init_epic(priv_ep_dir, "EPIC_099_PER", "Private Personal Epic")
    priv_ep = epic_mod.load_epic(priv_ep_dir, repo_root=dest)
    epic_mod.new_card(priv_ep, "S1-01", "Private todo", "S1", status="in_progress", scope="Private")

    # Standing ledger card with agent set is still skipped silently
    epic_mod.new_card(code_ep, "CRM-01", "Standing CRM row", "CRM", status="in_progress", scope="CRM")
    crm_path = code_ep_dir / "_cns" / "work" / "CRM-01.md"
    crm_path.write_text(
        crm_path.read_text(encoding="utf-8").replace("agent: null\n", "agent: bot-crm\n"),
        encoding="utf-8",
    )

    active, unassigned = installer._classify_in_progress_cards(dest)
    assert active == []
    assert installer._find_active_in_progress_cards(dest) == []

    by_id = {(ep, cid): kind for ep, cid, kind in unassigned}
    assert by_id[("EPIC_001_APP", "INB-01")] == "personal/ops"
    assert by_id[("EPIC_001_APP", "OPS-01")] == "personal/ops"
    assert by_id[("EPIC_001_APP", "S1-01")] == "personal/ops"
    assert by_id[("EPIC_001_APP", "S1-02")] == "unassigned"
    assert by_id[("EPIC_003_CRM", "S1-01")] == "personal/ops"
    assert by_id[("EPIC_099_PER", "S1-01")] == "personal/ops"
    assert ("EPIC_001_APP", "CRM-01") not in by_id

    # Upgrade MUST succeed without force=True and report unassigned cards separately
    res = installer.upgrade(dest)
    assert res["target"] == (dest / "cns").resolve()
    assert len(res["unassigned_in_progress"]) == 6

    # CLI --upgrade also succeeds and prints a clear non-blocking note
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "install.py"), "--destination", str(dest), "--upgrade", "--no-ingest"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "unassigned in_progress card(s) skipped (no active agent claim)" in proc.stdout
    assert "EPIC_001_APP/OPS-01 [personal/ops]" in proc.stdout


def test_install_upgrade_still_blocks_agent_or_session_claimed_cards(tmp_path: Path) -> None:
    installer = _load_install_module()
    dest = _init_repo(tmp_path, "claimed_upgrade_repo")
    installer.install(dest)

    ep_dir = dest / "specs" / "EPIC_001_COD"
    epic_mod.init_epic(ep_dir, "EPIC_001_COD", "Code Epic")
    ep = epic_mod.load_epic(ep_dir, repo_root=dest)
    (ep_dir / "_cns" / "work" / "OPS-01.md").write_text(
        "---\nid: OPS-01\ntitle: \"Unassigned ops\"\nstage: OPS\nstatus: in_progress\nagent: null\n---\n\n# OPS-01\n",
        encoding="utf-8",
    )
    epic_mod.new_card(ep, "S1-01", "Claimed by agent", "S1", scope="Work")
    epic_mod.claim_card(ep, "S1-01", agent="w-dx-and-ci")

    # Also add a card with agent: null but claimed_session_id set
    epic_mod.new_card(ep, "S1-02", "Session-claimed card", "S1", status="in_progress", scope="Work")
    s102 = ep_dir / "_cns" / "work" / "S1-02.md"
    s102.write_text(
        s102.read_text(encoding="utf-8") + "\n",
        encoding="utf-8",
    )
    txt = s102.read_text(encoding="utf-8").replace(
        "status: in_progress\n",
        'status: in_progress\nclaimed_session_id: "sess-998877665544"\n',
        1,
    )
    s102.write_text(txt, encoding="utf-8")

    active, unassigned = installer._classify_in_progress_cards(dest)
    active_ids = {cid for _, cid, _ in active}
    assert active_ids == {"S1-01", "S1-02"}
    assert unassigned == [("EPIC_001_COD", "OPS-01", "personal/ops")]

    with pytest.raises(ValueError) as exc_info:
        installer.upgrade(dest)
    err_msg = str(exc_info.value)
    assert "S1-01" in err_msg
    assert "w-dx-and-ci" in err_msg
    assert "S1-02" in err_msg
    assert "session:sess-9988776" in err_msg
    assert "OPS-01" not in err_msg

    # force=True still overrides
    res = installer.upgrade(dest, force=True)
    assert res["target"] == (dest / "cns").resolve()


# ---------------------------------------------------------------------------
# 2. framework/cns_followon.py harvester dedup / noise filtering
# ---------------------------------------------------------------------------


def test_followon_harvester_skips_none_new_and_fo_summary_bullets() -> None:
    sample = """
## Follow-on tasks (explicit + implied)

- None new
- None new.
- None new — all items already tracked
- None new beyond FO-20261230-001
- **Implied:** None remaining
- No new follow-ons — see ledger
- Zero new follow-ons
- 0 new items to file
- `FO-20261230-001`: Backticked already-tracked summary
- **FO-20261230-001 / FO-20261230-002:** Already logged in ledger
- Already tracked: FO-20261230-001 (CI flake)
- Already-tracked FO-20261230-002 remains queued
- Previously filed FO-20261230-003 awaiting review
- Existing open follow-ons: FO-20261230-001, FO-20261230-002
- Still open: FO-20261230-004 (P2)
- Carried forward FO-20261230-005
- See FO-20261230-006 for full context
- Ref: FO-20261230-007
- Summary of already-tracked items: FO-20261230-001, FO-20261230-002
- Tracked via FO-20261230-008
- Pre-existing FO-20261230-009 stays open
- Item covered elsewhere (FO-20261230-010, P2)
- Item covered elsewhere (`FO-20261230-011`)
- **Explicit:** Add retry backoff for webhook delivery
- **Pre-existing bug:** Fix null dereference in parser
- Add regression test for edge case uncovered by FO-20261230-012

```cns-followons
[
  {"kind": "implied", "severity": "P2", "title": "None new"},
  {"kind": "implied", "severity": "P2", "title": "Already tracked: FO-20261230-001"},
  {"kind": "bug", "severity": "P1", "title": "Fix timeout leak in worker pool"}
]
```
"""
    extracted = cns_followon.extract_followons_from_text(sample)
    titles = [it["title"] for it in extracted]
    assert titles == [
        "Fix timeout leak in worker pool",
        "Add retry backoff for webhook delivery",
        "Fix null dereference in parser",
        "Add regression test for edge case uncovered by FO-20261230-012",
    ]
    by_title = {it["title"]: it for it in extracted}
    assert by_title["Fix null dereference in parser"]["kind"] == "bug"
    assert by_title["Add retry backoff for webhook delivery"]["kind"] == "explicit"


def test_extract_followons_from_stdout_filters_noise_and_keeps_real_items() -> None:
    stdout_payload = (
        "build ok\n"
        "```cns-followons\n"
        "[\n"
        '  {"kind": "implied", "title": "None new — nothing to add"},\n'
        '  {"kind": "implied", "title": "`FO-20261230-002`: summary only"},\n'
        '  {"kind": "explicit", "severity": "P1", "title": "Wire metrics endpoint"}\n'
        "]\n"
        "```\n"
    )
    items = cns_followon.extract_followons_from_stdout(stdout_payload)
    assert [it["title"] for it in items] == ["Wire metrics endpoint"]


def test_harvest_followons_from_text_ignores_noise_only_response(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "harvest_noise_repo")
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text("schema_version: 1\n", encoding="utf-8")

    noise_only = (
        "## Follow-on tasks (explicit + implied)\n"
        "- None new — FO-20261230-001 remains open\n"
        "- Existing open follow-ons: FO-20261230-001, FO-20261230-002\n"
        "- `FO-20261230-003`: Already tracked\n"
    )
    res = cns_followon.harvest_followons_from_text(repo, noise_only, source_session="s-noise")
    assert res["ok"] is True
    assert res["added"] == 0
    assert cns_followon.list_followons(repo) == []


# ---------------------------------------------------------------------------
# 3. CI/darwin-aware timing helper in test_v2161_mcp_perf_and_batch.py
# ---------------------------------------------------------------------------


def test_v2161_perf_budget_helper_strict_local_and_scaled_ci(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load_v2161_perf_module()

    monkeypatch.delenv("CI", raising=False)
    assert mod._is_ci_runner() is False
    assert mod._perf_budget_ms(50.0, ci_ms=150.0) == 50.0
    assert mod._perf_budget_ms(2000.0, ci_ms=5000.0) == 2000.0

    for falsey in ("", "0", "false", "FALSE"):
        monkeypatch.setenv("CI", falsey)
        assert mod._is_ci_runner() is False
        assert mod._perf_budget_ms(50.0, ci_ms=150.0) == 50.0

    for truthy in ("1", "true", "TRUE", "yes"):
        monkeypatch.setenv("CI", truthy)
        assert mod._is_ci_runner() is True
        assert mod._perf_budget_ms(50.0, ci_ms=150.0) == 150.0
        assert mod._perf_budget_ms(2000.0, ci_ms=5000.0) == 5000.0


def test_install_upgrade_allows_unassigned_personal_ops_card_even_with_ide_session_stamp(
    tmp_path: Path,
) -> None:
    """Personal/ops cards with agent: null must not block --upgrade even if IDE stamped claimed_session_id."""
    install_mod = _load_install_module()
    repo = _init_repo(tmp_path, "ops_ide_stamp_repo")
    install_mod.install(repo)
    ep_dir = repo / "specs" / "EPIC_001_OPS"
    epic_mod.init_epic(ep_dir, "EPIC_001_OPS", "Operations Stream")
    ep = epic_mod.load_epic(ep_dir, repo_root=repo)
    epic_mod.new_card(ep, "S1-01", "Unassigned ops item", "S1", tags=["ops"])
    card_path = ep_dir / "_cns" / "work" / "S1-01.md"
    txt = card_path.read_text(encoding="utf-8")
    txt = txt.replace("status: todo", "status: in_progress\nclaimed_session_id: ide-session-12345678")
    card_path.write_text(txt, encoding="utf-8")

    active, unassigned = install_mod._classify_in_progress_cards(repo)
    assert active == []
    assert unassigned == [("EPIC_001_OPS", "S1-01", "personal/ops")]
    res = install_mod.upgrade(repo)
    assert res["unassigned_in_progress"] == [("EPIC_001_OPS", "S1-01", "personal/ops")]


def test_install_ops_classification_anchored_segments_and_sre(tmp_path: Path) -> None:
    """P1 #8: Anchored segment matching avoids misclassifying PERF/MODELS/COMPUTE while including _SRE."""
    install_mod = _load_install_module()
    repo = _init_repo(tmp_path, "anchored_ops_repo")
    install_mod.install(repo)

    for folder_name in ("EPIC_010_PERF", "EPIC_012_MODELS", "EPIC_015_COMPUTE", "EPIC_008_SRE"):
        ep_dir = repo / "specs" / folder_name
        work_dir = ep_dir / "_cns" / "work"
        work_dir.mkdir(parents=True, exist_ok=True)
        (ep_dir / "_cns" / "EPIC.md").write_text(f"---\nid: {folder_name}\ntitle: Epic {folder_name}\n---\n", encoding="utf-8")
        (work_dir / "S1-01.md").write_text(
            "---\n"
            "id: S1-01\n"
            f"title: Card in {folder_name}\n"
            "stage: S1\n"
            "status: in_progress\n"
            "agent: null\n"
            "claimed_session_id: sess-live-12345\n"
            "---\n",
            encoding="utf-8",
        )

    active, unassigned = install_mod._classify_in_progress_cards(repo)
    active_epics = {ep for ep, _cid, _who in active}
    unassigned_epics = {ep for ep, _cid, _lbl in unassigned}
    assert active_epics == {"EPIC_010_PERF", "EPIC_012_MODELS", "EPIC_015_COMPUTE"}
    assert unassigned_epics == {"EPIC_008_SRE"}


def test_followon_harvester_preserves_new_items_citing_fo_id_mid_sentence() -> None:
    """P2 #9: Tightened _FO_SUMMARY_BULLET_RE preserves legitimate new items citing an FO- ID mid-sentence."""
    sample = """
## Follow-on tasks (explicit + implied)

- See why RetryWorker leaked sockets after FO-20261230-001 landed and add socket close test
- Open follow-on PR to fix race uncovered during FO-20261230-001 verification
- Tracked metric counter resets to 0 when FO-20261230-001 retry path triggers
- Existing cache entries crash decoder after FO-20261230-001 schema bump
- See FO-20261230-006 for full context
- Ref: FO-20261230-007
- Tracked via FO-20261230-008
- Existing open follow-ons: FO-20261230-001, FO-20261230-002
"""
    extracted = cns_followon.extract_followons_from_text(sample)
    titles = [it["title"] for it in extracted]
    assert titles == [
        "See why RetryWorker leaked sockets after FO-20261230-001 landed and add socket close test",
        "Open follow-on PR to fix race uncovered during FO-20261230-001 verification",
        "Tracked metric counter resets to 0 when FO-20261230-001 retry path triggers",
        "Existing cache entries crash decoder after FO-20261230-001 schema bump",
    ]
