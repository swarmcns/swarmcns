"""Cross-seam integration & regression tests for SwarmCNS v2.10.1 Hardening Patch (EPIC_066_HSC / BUG-01)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_board  # noqa: E402
import cns_config  # noqa: E402
import cns_hub  # noqa: E402
import cns_site  # noqa: E402
import streams as cns_streams  # noqa: E402


def _init_git_repo(repo: Path) -> Path:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    (repo / "README.md").write_text("# test\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)
    return repo


def test_cns_site_uses_streaming_record_filter_on_real_cns_board_read_archive(tmp_path: Path) -> None:
    """End-to-end seam: cns_site._read_archive_private_filtered invokes cns_board.read_archive(record_filter=...)."""
    repo = _init_git_repo(tmp_path / "site_board_seam")
    bdir = cns_board.board_dir(repo)
    bdir.mkdir(parents=True, exist_ok=True)

    chunk = []
    for i in range(40):
        is_priv = (i % 2 == 1)
        chunk.append(
            {
                "id": f"MSG-20261226-0000{i:02d}-aabbcc",
                "ts": f"2026-12-26T00:00:{i:02d}Z",
                "from_agent": "worker-1",
                "to": "@all",
                "kind": "note",
                "priority": "normal",
                "epic": "EPIC_999_PRV" if is_priv else "EPIC_001_PUB",
                "message": f"msg-{i}",
            }
        )
    meta = cns_board._write_archive_chunk_unlocked(
        bdir, chunk, reason="seam-test", archived_by="test", epic="EPIC_001_PUB"
    )
    scope = {
        "priv_epic_names": {"EPIC_999_PRV"},
        "priv_card_uids": set(),
        "priv_card_ids": set(),
        "priv_rel_paths": set(),
        "token_re": None,
    }

    keep_fn = lambda m: not cns_streams.is_board_record_private(m, scope)
    page0 = cns_site._read_archive_private_filtered(
        repo, meta["id"], limit=5, offset=0, keep_fn=keep_fn
    )
    assert page0["total"] == 20
    assert page0["limit"] == 5
    assert page0["offset"] == 0
    assert page0["has_more"] is True
    assert [m["message"] for m in page0["messages"]] == ["msg-30", "msg-32", "msg-34", "msg-36", "msg-38"]

    page3 = cns_site._read_archive_private_filtered(
        repo, meta["id"], limit=5, offset=15, keep_fn=keep_fn
    )
    assert page3["total"] == 20
    assert page3["has_more"] is False
    assert [m["message"] for m in page3["messages"]] == ["msg-0", "msg-2", "msg-4", "msg-6", "msg-8"]


def test_cns_config_worktree_allocate_ports_loader_and_validators() -> None:
    """worktree.allocate_ports and worktrees.allocate_ports load and validate cleanly."""
    assert cns_config.load_worktree_config({})["allocate_ports"] is False
    assert cns_config.load_worktree_config({"worktree": {"allocate_ports": True}})["allocate_ports"] is True
    assert (
        cns_config.load_worktree_config(
            {"worktree": {"allocate_ports": True}, "worktrees": {"allocate_ports": False}}
        )["allocate_ports"]
        is False
    )

    assert cns_config.validate_worktree_config({"worktree": {"allocate_ports": True}}) == []
    assert cns_config.validate_worktrees_config({"worktrees": {"allocate_ports": False}}) == []

    bad_wt = cns_config.validate_worktree_config({"worktree": {"allocate_ports": "yes"}})
    assert any("worktree.allocate_ports must be a boolean" in e for e in bad_wt)
    bad_wts = cns_config.validate_worktrees_config({"worktrees": {"allocate_ports": 1}})
    assert any("worktrees.allocate_ports must be a boolean" in e for e in bad_wts)


def test_cli_board_post_offline_fallback_prints_epic_target(tmp_path: Path) -> None:
    """CLI non-JSON output prints [offline-fallback -> epic:<EPIC_ID>] instead of @all."""
    repo = _init_git_repo(tmp_path / "cli_offline_epic")
    proc = subprocess.run(
        [
            sys.executable,
            str(FRAMEWORK_DIR / "epic.py"),
            "board",
            "post",
            "--repo",
            str(repo),
            "--from",
            "program-lead",
            "--to-epic",
            "EPIC_066_HSC",
            "--allow-offline",
            "--message",
            "Wave 1 offline routing check",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "[offline-fallback -> epic:EPIC_066_HSC]" in proc.stdout
    assert "-> @all" not in proc.stdout


def test_cns_hub_priv06_hits_uses_epic_index_without_false_positives(tmp_path: Path) -> None:
    """cns_hub._find_priv06_hits matches private epic & card IDs via _Priv06EpicRefIndex cleanly."""
    repo = _init_git_repo(tmp_path / "hub_priv_idx")
    priv_work = repo / ".cns-local" / "streams" / "crm" / "EPIC_777_SEC" / "_cns" / "work"
    priv_work.mkdir(parents=True, exist_ok=True)
    (repo / ".cns-local" / "streams" / "crm" / "EPIC_777_SEC" / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_777_SEC\ntitle: Private\nstatus: active\nvisibility: local_private\n---\n",
        encoding="utf-8",
    )
    (priv_work / "CRM-77.md").write_text("---\nid: CRM-77\n---\n", encoding="utf-8")
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "privacy:\n  repo_posture: public\nstreams:\n  - id: crm\n    kind: crm\n    path: .cns-local/streams/crm\n    visibility: local_private\n",
        encoding="utf-8",
    )
    hits = cns_hub._find_priv06_hits("References EPIC_777_SEC and CRM-77 directly", repo_root=repo)
    assert any(h.startswith("private_epic:") for h in hits), hits
    assert any(h.startswith("private_card:") for h in hits), hits
    clean_hits = cns_hub._find_priv06_hits("References EPIC_001_PUB safely", repo_root=repo)
    assert clean_hits == []


def test_tier0_zero_sqlite3_import_across_bug01_modules() -> None:
    """Importing all Wave 1 hardened core modules on git_plain imports zero sqlite3."""
    code = (
        "import sys; sys.path.insert(0, "
        + json.dumps(str(FRAMEWORK_DIR))
        + "); "
        "import cns_board, cns_ambient, cns_worktree, cns_privacy; "
        "assert 'sqlite3' not in sys.modules, 'sqlite3 imported on Tier-0 git_plain!'"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
