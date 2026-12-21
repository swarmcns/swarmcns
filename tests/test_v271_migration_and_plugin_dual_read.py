"""v2.7.1 acceptance tests: plugin dual-read, safe migration scope, legacy schema preflight, and equivalence."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import audit_state  # noqa: E402
import cns_config  # noqa: E402
import cns_doctor  # noqa: E402
import epic  # noqa: E402
import knowledge  # noqa: E402
import paper_trail  # noqa: E402
from epic_plugins import optional_audit, paper_changes  # noqa: E402


def _init_git_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(path), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(path), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(path), "config", "user.email", "test@example.com"], check=True)
    return path


def _make_legacy_epic(
    epic_dir: Path,
    *,
    epic_id: str = "EPIC_001_ABC",
    status: str = "active",
    with_decision: bool = True,
) -> Path:
    eos = epic_dir / "_eos"
    (eos / "work").mkdir(parents=True, exist_ok=True)
    (eos / "EPIC.md").write_text(
        f"---\nid: {epic_id}\ntitle: Test Epic\nstatus: {status}\nscope: test\n---\n# {epic_id}\n",
        encoding="utf-8",
    )
    (eos / "STATE.md").write_text("# State\n", encoding="utf-8")
    dec_body = "# Decisions\n\n## D-20261221-01 — Keep dual-read compatibility\n- status: active\n" if with_decision else "# Decisions\n"
    (eos / "DECISIONS.md").write_text(dec_body, encoding="utf-8")
    (eos / "work" / "S1-01.md").write_text(
        "---\nid: S1-01\ntitle: Sample card\nstatus: todo\n---\n# S1-01\n",
        encoding="utf-8",
    )
    return epic_dir


def _write_legacy_sequential_revisions(pc_dir: Path, count: int = 3, *, corrupt_second: bool = False) -> str:
    pc_dir.mkdir(parents=True, exist_ok=True)
    previous = "absent"
    for n in range(1, count + 1):
        prev_val = "0" * 64 if (corrupt_second and n == 2) else previous
        payload = {
            "previous": prev_val,
            "reason": f"rev {n}",
            "actor": "tester",
            "ledger": {
                "papers": [{"paper": "P01", "card": "S1-01"}],
                "actions": [],
            },
        }
        raw = (json.dumps(payload, sort_keys=True, indent=2) + "\n").encode("utf-8")
        (pc_dir / f"revision-{n:06d}.json").write_bytes(raw)
        previous = hashlib.sha256(raw).hexdigest()
    return previous


def test_v271_minimal_repro_paper_changes_installed_survives_migrate_apply(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Exact minimal repro: HEAD.json discovery marker remains discovered after cns migrate --apply."""
    repo = _init_git_repo(tmp_path / "repro_repo")
    ep_dir = _make_legacy_epic(repo / "specs" / "EPIC_001_ABC")
    pc_dir = ep_dir / "_eos" / "paper_changes"
    pc_dir.mkdir(parents=True, exist_ok=True)
    (pc_dir / "HEAD.json").write_text(json.dumps({"revision": 0, "sha256": ""}) + "\n", encoding="utf-8")

    ep_before = epic.load_epic(ep_dir, repo_root=repo)
    assert paper_changes.installed(ep_before) is True

    capsys.readouterr()
    rc = epic.main(["migrate", "--repo", str(repo), "--apply", "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True
    assert (ep_dir / "_cns" / "paper_changes" / "HEAD.json").is_file()
    assert not (ep_dir / "_eos").exists()

    ep_after = epic.load_epic(ep_dir, repo_root=repo)
    assert paper_changes.installed(ep_after) is True
    assert paper_trail.directory(ep_after) == (ep_dir / "_cns" / "paper_changes").resolve()
    assert out["equivalence"]["checked"] is True
    assert out["equivalence"]["passed"] is True
    assert out["equivalence"]["before"]["specs/EPIC_001_ABC"]["plugins"]["paper_changes"] is True
    assert out["equivalence"]["after"]["specs/EPIC_001_ABC"]["plugins"]["paper_changes"] is True


def test_v271_sibling_plugins_and_helpers_dual_read_after_migration(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """optional_audit, audit_state, knowledge, and paper_trail_legacy all work after _eos -> _cns."""
    repo = _init_git_repo(tmp_path / "siblings_repo")
    ep_dir = _make_legacy_epic(repo / "specs" / "EPIC_001_SIB")
    aud_dir = ep_dir / "_eos" / "audit"
    aud_dir.mkdir(parents=True, exist_ok=True)
    (aud_dir / "claims.yaml").write_text(
        "schema_version: 1\nupdated: '2026-12-21'\nclaims: []\n",
        encoding="utf-8",
    )

    ep_before = epic.load_epic(ep_dir, repo_root=repo)
    assert optional_audit.installed(ep_before) is True

    capsys.readouterr()
    rc = epic.main(["migrate", "--repo", str(repo), "--apply", "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True
    assert out["equivalence"]["passed"] is True

    ep_after = epic.load_epic(ep_dir, repo_root=repo)
    assert optional_audit.installed(ep_after) is True
    assert cns_config.resolve_epic_subdir(ep_dir, "audit") == ep_dir / "_cns" / "audit"

    cards, _ = epic.load_cards(ep_after)
    rendered = audit_state.render_files(ep_after, cards)
    assert rendered
    assert (ep_dir / "_cns" / "generated" / "AUDIT_STATE.md").is_file()
    assert not (ep_dir / "_eos").exists(), "render_files must not recreate _eos/generated/"

    overlay = audit_state.lookup(ep_after, cards, "")
    txt = audit_state.text_lookup(overlay, meta_name=audit_state._meta_dir_name(ep_after))
    assert "_cns/generated/AUDIT_STATE.md" in txt
    assert "_eos/generated/AUDIT_STATE.md" not in txt

    # knowledge.py load() reads migrated _cns/work/*.md cards
    kcfg = repo / "knowledge.yaml"
    kcfg.write_text(
        f"repositories:\n  - id: demo\n    root: {repo}\n    epic: specs/EPIC_001_SIB\n",
        encoding="utf-8",
    )
    graph = knowledge.load(kcfg)
    assert "demo/card/S1-01" in graph["records"]

    # integrations/legacy_lifecycle/paper_trail_legacy.py reads migrated _cns/paper_changes
    legacy_mod_path = REPO_ROOT / "integrations" / "legacy_lifecycle" / "paper_trail_legacy.py"
    spec = importlib.util.spec_from_file_location("paper_trail_legacy_v271", legacy_mod_path)
    assert spec is not None and spec.loader is not None
    legacy_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(legacy_mod)
    expected_sha = _write_legacy_sequential_revisions(ep_dir / "_cns" / "paper_changes", count=2)
    assert legacy_mod.directory(ep_dir) == (ep_dir / "_cns" / "paper_changes").resolve()
    data, head_sha = legacy_mod.load(ep_dir)
    assert head_sha == expected_sha
    assert data["papers"][0]["paper"] == "P01"


def test_v271_migrate_skips_archived_snapshots_and_unanchored_eos_dirs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Historical archive/snapshot/evidence dirs and _eos/ dirs without EPIC.md are never mutated."""
    repo = _init_git_repo(tmp_path / "archive_safety_repo")
    active_ep = _make_legacy_epic(repo / "specs" / "EPIC_001_ACT", epic_id="EPIC_001_ACT")

    # 1. specs/archive/snapshot/_eos/ (no EPIC.md + protected archive/snapshot path)
    arch_snap = repo / "specs" / "archive" / "snapshot" / "_eos"
    (arch_snap / "work").mkdir(parents=True)
    (arch_snap / "work" / "OLD-01.md").write_text("---\nid: OLD-01\n---\n", encoding="utf-8")

    # 2. specs/EPIC_001_ACT/evidence/snap/_eos/ (even WITH an EPIC.md inside evidence/)
    ev_snap = _make_legacy_epic(active_ep / "evidence" / "snap", epic_id="EPIC_SNAP_EV")

    # 3. specs/unanchored/_eos/ (outside archive/evidence, but lacks EPIC.md)
    unanchored = repo / "specs" / "unanchored" / "_eos"
    (unanchored / "work").mkdir(parents=True)
    (unanchored / "work" / "X1.md").write_text("---\nid: X1\n---\n", encoding="utf-8")

    capsys.readouterr()
    rc = epic.main(["migrate", "--repo", str(repo), "--apply", "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True

    # Active epic migrated cleanly
    assert (active_ep / "_cns" / "EPIC.md").is_file()
    assert not (active_ep / "_eos").exists()

    # Protected & unanchored directories remain untouched
    assert (arch_snap / "work" / "OLD-01.md").is_file()
    assert not (repo / "specs" / "archive" / "snapshot" / "_cns").exists()
    assert (ev_snap / "_eos" / "EPIC.md").is_file()
    assert not (ev_snap / "_cns").exists()
    assert (unanchored / "work" / "X1.md").is_file()
    assert not (repo / "specs" / "unanchored" / "_cns").exists()

    skipped_map = {s["path"]: s["reason"] for s in out["skipped"]}
    assert skipped_map.get("specs/archive/snapshot/_eos") == "excluded_historical_path"
    assert skipped_map.get("specs/EPIC_001_ACT/evidence/snap/_eos") == "excluded_historical_path"
    assert skipped_map.get("specs/unanchored/_eos") == "no_epic_md"


def test_v271_migrate_scope_controls_epic_exclude_active_only_include_archived(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Explicit --epic, --exclude, --active-only, and --include-archived scope controls."""
    repo = _init_git_repo(tmp_path / "scope_repo")
    ep_a = _make_legacy_epic(repo / "specs" / "EPIC_001_AAA", epic_id="EPIC_001_AAA", status="active")
    ep_b = _make_legacy_epic(repo / "specs" / "EPIC_002_BBB", epic_id="EPIC_002_BBB", status="active")
    ep_done = _make_legacy_epic(repo / "specs" / "EPIC_003_DON", epic_id="EPIC_003_DON", status="complete")
    ep_arch = _make_legacy_epic(repo / "specs" / "EPIC_004_ARC", epic_id="EPIC_004_ARC", status="archived")
    (repo / ".eos-local").mkdir()
    (repo / ".eos-local" / "note.txt").write_text("keep\n", encoding="utf-8")

    # 1. --epic with absolute path migrates ONLY EPIC_001_AAA (leaves repo-level .eos-local & other epics alone)
    capsys.readouterr()
    rc = epic.main(["migrate", "--repo", str(repo), "--epic", str(ep_a), "--apply", "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True
    assert (ep_a / "_cns" / "EPIC.md").is_file()
    assert (ep_b / "_eos" / "EPIC.md").is_file()
    assert (repo / ".eos-local" / "note.txt").is_file()

    # 2. --active-only + --exclude skips complete, archived, and excluded epic
    capsys.readouterr()
    rc2 = epic.main([
        "migrate", "--repo", str(repo), "--active-only", "--exclude", "specs/EPIC_002_BBB", "--dry-run", "--json"
    ])
    assert rc2 == 0
    out2 = json.loads(capsys.readouterr().out)
    skipped2 = {s["path"]: s["reason"] for s in out2["skipped"]}
    assert skipped2.get("specs/EPIC_002_BBB/_eos") == "excluded_by_user"
    assert skipped2.get("specs/EPIC_003_DON/_eos") == "inactive_epic_status"
    assert skipped2.get("specs/EPIC_004_ARC/_eos") == "inactive_epic_status"

    # 3. Default run skips status=archived unless --include-archived is passed
    capsys.readouterr()
    rc3 = epic.main(["migrate", "--repo", str(repo), "--apply", "--json"])
    assert rc3 == 0
    out3 = json.loads(capsys.readouterr().out)
    assert (ep_b / "_cns" / "EPIC.md").is_file()
    assert (ep_done / "_cns" / "EPIC.md").is_file()
    assert (ep_arch / "_eos" / "EPIC.md").is_file()
    assert any(s["path"] == "specs/EPIC_004_ARC/_eos" and s["reason"] == "archived_epic_status" for s in out3["skipped"])

    capsys.readouterr()
    rc4 = epic.main(["migrate", "--repo", str(repo), "--include-archived", "--apply", "--json"])
    assert rc4 == 0
    assert (ep_arch / "_cns" / "EPIC.md").is_file()


def test_v271_legacy_sequential_paper_lifecycle_schema_preflight_and_doctor_doc20(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Legacy sequential revision chains are detected by doctor/preflight, block --apply until opted in, and preserve hashes."""
    repo = _init_git_repo(tmp_path / "legacy_schema_repo")
    ep_dir = _make_legacy_epic(repo / "specs" / "EPIC_001_LEG", epic_id="EPIC_001_LEG")
    expected_head = _write_legacy_sequential_revisions(ep_dir / "_eos" / "paper_changes", count=3)

    schema = paper_trail.detect_paper_lifecycle_schema(ep_dir)
    assert schema["schema_kind"] == "legacy_sequential_revisions"
    assert schema["revision_count"] == 3
    assert schema["chain_valid"] is True
    assert schema["head_sha256"] == expected_head
    assert "HEAD.json" in schema["missing_fields"]
    assert "repository" in schema["missing_fields"]

    # Doctor DOC-20 surfaces compatibility guidance as info (does not fail strict dual-read repos)
    doc_rep = cns_doctor.run_doctor(repo, include_global=False, check_epics=False, epic_mod=epic)
    schema_findings = [
        f for f in doc_rep["findings"]
        if f["code"] == "DOC-20" and f.get("category") == "legacy_paper_lifecycle_schema"
    ]
    assert len(schema_findings) == 1
    assert schema_findings[0]["severity"] == "info"
    assert schema_findings[0]["auto_fixable"] is False
    assert "dual-read" in schema_findings[0]["recommendation"].lower()

    # Plain --apply fails closed before mutating anything
    capsys.readouterr()
    rc_block = epic.main(["migrate", "--repo", str(repo), "--apply", "--json"])
    assert rc_block == 1
    blk_out = json.loads(capsys.readouterr().out)
    assert blk_out["ok"] is False
    assert blk_out["preflight_blocked"] is True
    assert blk_out["applied"] is False
    assert (ep_dir / "_eos" / "paper_changes" / "revision-000003.json").is_file()
    assert not (ep_dir / "_cns").exists()

    # Explicit --allow-legacy-plugins succeeds and preserves all revisions + head_sha256 + equivalence
    capsys.readouterr()
    rc_ok = epic.main(["migrate", "--repo", str(repo), "--apply", "--allow-legacy-plugins", "--json"])
    assert rc_ok == 0
    ok_out = json.loads(capsys.readouterr().out)
    assert ok_out["ok"] is True
    assert ok_out["equivalence"]["checked"] is True
    assert ok_out["equivalence"]["passed"] is True
    after_schema = paper_trail.detect_paper_lifecycle_schema(ep_dir)
    assert after_schema["revision_count"] == 3
    assert after_schema["chain_valid"] is True
    assert after_schema["head_sha256"] == expected_head

    # Corrupt chain is ALWAYS blocked (even with --allow-legacy-plugins) and flagged warning in DOC-20
    repo_bad = _init_git_repo(tmp_path / "corrupt_schema_repo")
    ep_bad = _make_legacy_epic(repo_bad / "specs" / "EPIC_001_BAD", epic_id="EPIC_001_BAD")
    _write_legacy_sequential_revisions(ep_bad / "_eos" / "paper_changes", count=3, corrupt_second=True)

    bad_schema = paper_trail.detect_paper_lifecycle_schema(ep_bad)
    assert bad_schema["schema_kind"] == "unknown_or_corrupt"
    assert bad_schema["chain_valid"] is False

    bad_doc = cns_doctor.run_doctor(repo_bad, include_global=False, check_epics=False, epic_mod=epic)
    bad_findings = [
        f for f in bad_doc["findings"]
        if f["code"] == "DOC-20" and f.get("category") == "legacy_paper_lifecycle_schema"
    ]
    assert len(bad_findings) == 1
    assert bad_findings[0]["severity"] == "warning"

    capsys.readouterr()
    rc_bad = epic.main(["migrate", "--repo", str(repo_bad), "--apply", "--allow-legacy-plugins", "--json"])
    assert rc_bad == 1
    assert (ep_bad / "_eos").is_dir()
    assert not (ep_bad / "_cns").exists()


def test_v271_migrate_functional_equivalence_detects_regressions() -> None:
    """_compare_epic_equivalence fails loudly on plugin discovery loss, card drop, or validation regression."""
    before = {
        "cards_count": 2,
        "card_ids": ["S1-01", "S1-02"],
        "decisions_count": 1,
        "decision_ids": ["D-20261221-01"],
        "plugins": {"paper_changes": True, "optional_audit": True},
        "paper_lifecycle": {
            "schema_kind": "v1_current",
            "revision_count": 5,
            "chain_valid": True,
            "head_sha256": "a" * 64,
        },
        "validate_errors_count": 0,
    }
    assert epic._compare_epic_equivalence("specs/EPIC_001_ABC", before, dict(before)) == []

    regressed = {
        **before,
        "cards_count": 1,
        "card_ids": ["S1-01"],
        "plugins": {"paper_changes": False, "optional_audit": True},
        "validate_errors_count": 1,
    }
    diffs = epic._compare_epic_equivalence("specs/EPIC_001_ABC", before, regressed)
    fields = {d["field"] for d in diffs}
    assert "cards_count" in fields
    assert "card_ids" in fields
    assert "plugins.paper_changes" in fields
    assert "validate_errors_count" in fields


def test_v271_plugin_dual_read_ast_ratchet_positive_and_negative(tmp_path: Path) -> None:
    """AST ratchet passes on live repo, catches hardcoded _eos/ in plugins, and ignores docstrings."""
    inv_path = REPO_ROOT / "scripts" / "check_cns_invariants.py"
    spec = importlib.util.spec_from_file_location("check_cns_invariants_v271", inv_path)
    assert spec is not None and spec.loader is not None
    inv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(inv)

    live_errors: list[str] = []
    inv.check_v271_plugin_dual_read_ratchet(live_errors)
    assert live_errors == []

    # Synthetic repo: docstring mentioning _eos/ passes, executable string literal fails
    syn = tmp_path / "syn_repo"
    plug_dir = syn / "framework" / "epic_plugins"
    plug_dir.mkdir(parents=True)
    (plug_dir / "clean_doc.py").write_text(
        '"""Supports legacy _eos/ via shared helper."""\n'
        "def installed(epic):\n"
        '    """Read _cns/ or legacy _eos/ cleanly."""\n'
        "    return True\n",
        encoding="utf-8",
    )
    ok_errs: list[str] = []
    inv.check_v271_plugin_dual_read_ratchet(ok_errs, repo_root=syn)
    assert ok_errs == []

    (plug_dir / "bad_plugin.py").write_text(
        "def installed(epic):\n"
        "    return (epic.root / '_eos/paper_changes').exists()\n",
        encoding="utf-8",
    )
    (plug_dir / "bad_split.py").write_text(
        "def installed(epic):\n"
        "    return (epic.root / '_eos' / 'paper_changes').exists()\n",
        encoding="utf-8",
    )
    bad_errs: list[str] = []
    inv.check_v271_plugin_dual_read_ratchet(bad_errs, repo_root=syn)
    assert len(bad_errs) == 2
    assert any("bad_plugin.py" in e for e in bad_errs)
    assert any("bad_split.py" in e for e in bad_errs)


def test_v271_migrate_rebases_private_eos_local_epics_and_local_streams(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """P1 regression: epics inside .eos-local/ migrate cleanly to .cns-local/.../_cns with equivalence PASS."""
    repo = _init_git_repo(tmp_path / "eos_local_epic_repo")
    inbox_ep = _make_legacy_epic(repo / ".eos-local" / "streams" / "inbox", epic_id="INBOX_001")
    pc_dir = inbox_ep / "_eos" / "paper_changes"
    pc_dir.mkdir(parents=True, exist_ok=True)
    (pc_dir / "HEAD.json").write_text(json.dumps({"revision": 0, "sha256": ""}) + "\n", encoding="utf-8")
    (repo / ".eos-local" / "eos_local_streams.yaml").write_text(
        "streams:\n  inbox:\n    path: .eos-local/streams/inbox\n",
        encoding="utf-8",
    )

    capsys.readouterr()
    rc = epic.main(["migrate", "--repo", str(repo), "--apply", "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True
    assert not (repo / ".eos-local").exists()
    assert (repo / ".cns-local" / "streams" / "inbox" / "_cns" / "EPIC.md").is_file()
    assert (repo / ".cns-local" / "streams" / "inbox" / "_cns" / "paper_changes" / "HEAD.json").is_file()
    assert not (repo / ".cns-local" / "streams" / "inbox" / "_eos").exists()
    ls_txt = (repo / ".cns-local" / "cns_local_streams.yaml").read_text(encoding="utf-8")
    assert ".cns-local/streams/inbox" in ls_txt
    assert ".eos-local/" not in ls_txt
    assert out["equivalence"]["checked"] is True
    assert out["equivalence"]["passed"] is True


def test_v271_detect_schema_rejects_corrupt_or_truncated_head_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """P2 regression: corrupt or truncated HEAD.json with 0 revisions is classified unknown_or_corrupt and blocks --apply."""
    for name, body in (
        ("corrupt_json", "{not-valid-json"),
        ("truncated_history", json.dumps({"revision": 3, "sha256": "a" * 64})),
    ):
        repo = _init_git_repo(tmp_path / f"head_{name}")
        ep_dir = _make_legacy_epic(repo / "specs" / "EPIC_001_HDR", epic_id="EPIC_001_HDR")
        pc_dir = ep_dir / "_eos" / "paper_changes"
        pc_dir.mkdir(parents=True, exist_ok=True)
        (pc_dir / "HEAD.json").write_text(body, encoding="utf-8")

        info = paper_trail.detect_paper_lifecycle_schema(ep_dir)
        assert info["schema_kind"] == "unknown_or_corrupt", (name, info)
        assert info["chain_valid"] is False

        capsys.readouterr()
        rc = epic.main(["migrate", "--repo", str(repo), "--apply", "--allow-legacy-plugins", "--json"])
        assert rc == 1
        assert (ep_dir / "_eos").is_dir()
        assert not (ep_dir / "_cns").exists()


def test_v271_equivalence_catches_snapshot_exceptions_substituted_errors_and_doctor_surfaces_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P2 regression: _compare_epic_equivalence catches snapshot errors & substituted errors, and DOC-20 surfaces failure."""
    before = {
        "cards_count": 1,
        "card_ids": ["S1-01"],
        "decisions_count": 0,
        "decision_ids": [],
        "plugins": {"paper_changes": False, "optional_audit": False},
        "paper_lifecycle": {"schema_kind": "none", "revision_count": 0, "chain_valid": True, "head_sha256": None},
        "validate_errors_count": 1,
        "validate_errors": ["_eos/PLAN.md missing"],
    }
    after_exc = {**before, "validate_errors_count": 0, "validate_errors": [], "validate_error_exception": "boom"}
    diffs_exc = epic._compare_epic_equivalence("specs/EPIC_001_A", before, after_exc)
    assert any(d["field"] == "validate_error_exception" for d in diffs_exc)

    after_sub = {**before, "validate_errors_count": 1, "validate_errors": ["new post-migration error"]}
    diffs_sub = epic._compare_epic_equivalence("specs/EPIC_001_A", before, after_sub)
    assert any(d["field"] == "validate_errors_new" for d in diffs_sub)

    # Doctor --fix-legacy-paths surfaces equivalence failure as warning DOC-20 finding
    repo = _init_git_repo(tmp_path / "doc_eq_fail")

    class _FakeEpic:
        @staticmethod
        def run_repo_migration(root_arg, *, dry_run=True):
            if not dry_run:
                return {
                    "ok": False,
                    "actions": [{"kind": "epic_dir", "source": "specs/E/_eos", "target": "specs/E/_cns", "status": "applied"}],
                    "equivalence": {"checked": True, "passed": False, "diffs": [{"epic": "specs/E", "field": "plugins.paper_changes"}]},
                }
            return {"ok": True, "actions": [], "conflicts": [], "legacy_schemas": []}

    rep = cns_doctor.run_doctor(repo, include_global=False, check_epics=False, fix_legacy_paths=True, epic_mod=_FakeEpic)
    eq_findings = [f for f in rep["findings"] if f["code"] == "DOC-20" and f.get("category") == "migration_equivalence_failed"]
    assert len(eq_findings) == 1
    assert eq_findings[0]["severity"] == "warning"


def test_v271_migrate_discovers_epics_dir_top_level_and_rejects_unmatched_or_escaping_epic(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """P2 regression: epics/ and top-level EPIC_* are discovered; unmatched or escaping --epic fails closed."""
    repo = _init_git_repo(tmp_path / "roots_repo")
    ep_epics = _make_legacy_epic(repo / "epics" / "EPIC_001_EP", epic_id="EPIC_001_EP")
    ep_top = _make_legacy_epic(repo / "EPIC_002_TOP", epic_id="EPIC_002_TOP")
    outside = _init_git_repo(tmp_path / "outside_repo")

    # Escaping absolute --epic path raises PathContainmentError
    with pytest.raises(epic.PathContainmentError):
        epic.run_repo_migration(repo, dry_run=True, epics=[str(outside)])

    # Unmatched --epic selector fails with ok=False, already_migrated=False, exit 1
    capsys.readouterr()
    rc_miss = epic.main(["migrate", "--repo", str(repo), "--epic", "EPIC_999_TYPO", "--dry-run", "--json"])
    assert rc_miss == 1
    miss_out = json.loads(capsys.readouterr().out)
    assert miss_out["ok"] is False
    assert miss_out["already_migrated"] is False
    assert miss_out["unmatched_epics"] == ["EPIC_999_TYPO"]

    # Both epics/EPIC_001_EP and top-level EPIC_002_TOP migrate cleanly
    capsys.readouterr()
    rc_ok = epic.main(["migrate", "--repo", str(repo), "--apply", "--json"])
    assert rc_ok == 0
    ok_out = json.loads(capsys.readouterr().out)
    assert ok_out["ok"] is True
    assert (ep_epics / "_cns" / "EPIC.md").is_file()
    assert (ep_top / "_cns" / "EPIC.md").is_file()

