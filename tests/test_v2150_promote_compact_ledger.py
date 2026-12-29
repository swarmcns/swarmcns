"""Tests for S1-04: promote --allow-active --compact-source and promoted_ledger.jsonl provenance."""

from __future__ import annotations

import hashlib
import json
import os
import site
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_backlog  # noqa: E402
import cns_card_lifecycle  # noqa: E402
import cns_config  # noqa: E402
import cns_doctor  # noqa: E402
import cns_privacy  # noqa: E402
import cns_storage  # noqa: E402
import epic as epic_mod  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    fake_home = tmp_path / "home"
    fake_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(fake_home / ".cns"))
    monkeypatch.delenv("CNS_TRUSTED_RUNTIME", raising=False)
    monkeypatch.setattr(cns_config, "_CONFIG", None)
    epic_mod.clear_path_caches()
    return fake_home


def _subproc_env() -> dict[str, str]:
    env = dict(os.environ)
    pp_parts = [str(FRAMEWORK)]
    try:
        usp = site.getusersitepackages()
        if usp:
            pp_parts.append(usp)
    except Exception:
        pass
    if env.get("PYTHONPATH"):
        pp_parts.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(pp_parts)
    return env


def _run_cli(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(FRAMEWORK / "epic.py"), *args],
        cwd=str(repo),
        env=_subproc_env(),
        capture_output=True,
        text=True,
        check=False,
    )


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )


def _make_repo(tmp_path: Path, name: str = "repo") -> tuple[Path, epic_mod.Epic, epic_mod.Epic, epic_mod.Epic]:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / ".gitignore").write_text(
        "\n".join(cns_doctor.REQUIRED_GITIGNORE_ENTRIES) + "\n",
        encoding="utf-8",
    )

    ep_a_dir = repo / "specs" / "EPIC_010_SRC"
    ep_b_dir = repo / "specs" / "EPIC_020_MID"
    ep_c_dir = repo / "specs" / "EPIC_030_DST"
    epic_mod.init_epic(ep_a_dir, "EPIC_010_SRC", "Source Stream", scope="Source epic")
    epic_mod.init_epic(ep_b_dir, "EPIC_020_MID", "Middle Stream", scope="Middle epic")
    epic_mod.init_epic(ep_c_dir, "EPIC_030_DST", "Destination Stream", scope="Destination epic")

    ep_a = epic_mod.load_epic(ep_a_dir)
    ep_b = epic_mod.load_epic(ep_b_dir)
    ep_c = epic_mod.load_epic(ep_c_dir)
    for ep in (ep_a, ep_b, ep_c):
        epic_mod.render_epic(ep)
    return repo, ep_a, ep_b, ep_c


def _make_card(
    ep: epic_mod.Epic,
    card_id: str,
    title: str,
    *,
    status: str = "todo",
    agent: str | None = None,
    stage: str = "S1",
    scope: str = "Verify active and compacted promotion.",
    acceptance: str = "All provenance checks pass.",
) -> Path:
    path = epic_mod.new_card(
        ep,
        card_id,
        title,
        stage,
        scope=scope,
        status="todo",
        acceptance=acceptance,
    )
    if status != "todo" or agent is not None:
        epic_mod.set_status(
            ep,
            card_id,
            status,
            f"test setup ({status})",
            agent=agent,
        )
    epic_mod.render_epic(ep)
    return path


def _work_card_ids(ep: epic_mod.Epic) -> list[str]:
    return sorted(p.stem for p in ep.work.glob("*.md") if p.is_file())


# ---------------------------------------------------------------------------
# 1. Default fail-closed rejection vs --allow-active
# ---------------------------------------------------------------------------


def test_default_rejects_in_progress_and_blocked_and_claimed(tmp_path: Path) -> None:
    repo, ep_a, ep_b, _ep_c = _make_repo(tmp_path)
    _make_card(ep_a, "S1-01", "Active unclaimed", status="in_progress")
    _make_card(ep_a, "S1-02", "Active claimed", status="in_progress", agent="worker-a")
    _make_card(ep_a, "S1-03", "Blocked item", status="blocked")

    with pytest.raises(epic_mod.CnsError, match="in_progress"):
        cns_backlog.promote_card(
            repo,
            src_card_id="S1-01",
            from_epic="EPIC_010_SRC",
            to_epic="EPIC_020_MID",
        )
    with pytest.raises(epic_mod.CnsError, match="in_progress"):
        cns_backlog.promote_card(
            repo,
            src_card_id="S1-02",
            from_epic="EPIC_010_SRC",
            to_epic="EPIC_020_MID",
        )
    with pytest.raises(epic_mod.CnsError, match="blocked"):
        cns_backlog.promote_card(
            repo,
            src_card_id="S1-03",
            from_epic="EPIC_010_SRC",
            to_epic="EPIC_020_MID",
        )

    proc = _run_cli(repo, "promote", "S1-03", "--from-epic", "EPIC_010_SRC", "--to-epic", "EPIC_020_MID")
    assert proc.returncode != 0
    assert "blocked" in (proc.stderr + proc.stdout)
    assert _work_card_ids(ep_b) == []


def test_allow_active_promotes_in_progress_with_agent_handoff(tmp_path: Path) -> None:
    repo, ep_a, ep_b, _ep_c = _make_repo(tmp_path)
    _make_card(ep_a, "S1-01", "Hand off active work", status="in_progress", agent="worker-old")

    res = cns_backlog.promote_card(
        repo,
        src_card_id="S1-01",
        from_epic="EPIC_010_SRC",
        to_epic="EPIC_020_MID",
        note="mid-flight reassignment",
        allow_active=True,
    )
    assert res["dry_run"] is False
    assert res["allow_active"] is True
    assert res["compact_source"] is False
    assert res["source_status"] == "in_progress"
    assert res["prior_agent"] == "worker-old"
    assert res["agent_cleared"] is True
    assert res["moved_to"] == "EPIC_020_MID/S1-01"

    src_after = epic_mod.parse_card(ep_a.work / "S1-01.md")
    assert src_after.status == "moved"
    assert src_after.opt("moved_to") == "EPIC_020_MID/S1-01"
    assert src_after.opt("agent") is None
    assert "prior agent=worker-old" in src_after.body
    assert "mid-flight reassignment" in src_after.body

    dest_after = epic_mod.parse_card(ep_b.work / "S1-01.md")
    assert dest_after.status == "todo"
    assert dest_after.opt("promoted_from") == "EPIC_010_SRC/S1-01"
    assert "was `in_progress`, prior agent `worker-old`" in dest_after.body

    rep_a = epic_mod.validate(ep_a, strict=True)
    rep_b = epic_mod.validate(ep_b, strict=True)
    assert rep_a.errors == []
    assert rep_b.errors == []


def test_allow_active_promotes_blocked_card_via_cli(tmp_path: Path) -> None:
    repo, ep_a, ep_b, _ep_c = _make_repo(tmp_path)
    _make_card(ep_a, "S1-01", "Blocked task", status="blocked")

    proc = _run_cli(
        repo,
        "promote",
        "S1-01",
        "--from-epic",
        "EPIC_010_SRC",
        "--to-epic",
        "EPIC_020_MID",
        "--allow-active",
        "--note",
        "unblock elsewhere",
        "--json",
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    data = json.loads(proc.stdout)
    assert data["allow_active"] is True
    assert data["source_status"] == "blocked"
    assert data["dest_uid"] == "EPIC_020_MID/S1-01"

    assert epic_mod.validate(ep_a, strict=True).errors == []
    assert epic_mod.validate(ep_b, strict=True).errors == []


def test_allow_active_still_rejects_closed_statuses(tmp_path: Path) -> None:
    repo, ep_a, _ep_b, _ep_c = _make_repo(tmp_path)
    _make_card(ep_a, "S1-01", "Done item", status="done")
    _make_card(ep_a, "S1-02", "Dropped item", status="dropped")

    for cid, expected in (("S1-01", "done"), ("S1-02", "dropped")):
        with pytest.raises(epic_mod.CnsError, match=expected):
            cns_backlog.promote_card(
                repo,
                src_card_id=cid,
                from_epic="EPIC_010_SRC",
                to_epic="EPIC_020_MID",
                allow_active=True,
            )


# ---------------------------------------------------------------------------
# 2. --compact-source append-only JSONL ledger + archive (zero deletions)
# ---------------------------------------------------------------------------


def test_compact_source_appends_jsonl_ledger_and_archives_zero_deletions(tmp_path: Path) -> None:
    repo, ep_a, ep_b, _ep_c = _make_repo(tmp_path)
    p1 = _make_card(ep_a, "S1-01", "First compacted card", status="todo")
    p2 = _make_card(ep_a, "S1-02", "Second active compacted card", status="in_progress", agent="w-2")
    sha1 = hashlib.sha256(p1.read_bytes()).hexdigest()
    sha2 = hashlib.sha256(p2.read_bytes()).hexdigest()
    assert _work_card_ids(ep_a) == ["S1-01", "S1-02"]

    # Dry run must leave filesystem completely untouched.
    dry = cns_backlog.promote_card(
        repo,
        src_card_id="S1-01",
        from_epic="EPIC_010_SRC",
        to_epic="EPIC_020_MID",
        compact_source=True,
        note="dry preview",
        dry_run=True,
    )
    assert dry["dry_run"] is True
    assert dry["compacted"] is True
    assert dry["source_sha256"] == sha1
    assert not cns_backlog.promoted_ledger_path(ep_a).exists()
    assert (ep_a.work / "S1-01.md").is_file()
    assert not (ep_a.eos / "archive" / "S1-01.md").exists()

    # Promote first card (todo + compact_source).
    res1 = cns_backlog.promote_card(
        repo,
        src_card_id="S1-01",
        from_epic="EPIC_010_SRC",
        to_epic="EPIC_020_MID",
        compact_source=True,
        note="compact first",
    )
    assert res1["compacted"] is True
    assert res1["source_sha256"] == sha1
    assert not (ep_a.work / "S1-01.md").exists()
    assert (ep_a.eos / "archive" / "S1-01.md").is_file()
    assert _work_card_ids(ep_a) == ["S1-02"]

    # Promote second card (in_progress + allow_active + compact_source).
    res2 = cns_backlog.promote_card(
        repo,
        src_card_id="S1-02",
        from_epic="EPIC_010_SRC",
        to_epic="EPIC_020_MID",
        allow_active=True,
        compact_source=True,
        note="compact second",
    )
    assert res2["compacted"] is True
    assert res2["agent_cleared"] is True
    assert _work_card_ids(ep_a) == []
    assert (ep_a.eos / "archive" / "S1-02.md").is_file()

    # Inspect append-only JSONL ledger contents.
    ledger_path = cns_backlog.promoted_ledger_path(ep_a)
    assert ledger_path.is_file()
    raw_lines = [ln for ln in ledger_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(raw_lines) == 2
    rec1, rec2 = (json.loads(ln) for ln in raw_lines)

    for rec, exp_id, exp_dest, exp_status, exp_sha, exp_title, exp_note in (
        (rec1, "S1-01", "S1-01", "todo", sha1, "First compacted card", "compact first"),
        (rec2, "S1-02", "S1-02", "in_progress", sha2, "Second active compacted card", "compact second"),
    ):
        assert rec["source_epic"] == "EPIC_010_SRC"
        assert rec["source_id"] == exp_id
        assert rec["dest_epic"] == "EPIC_020_MID"
        assert rec["dest_id"] == exp_dest
        assert rec["source_status"] == exp_status
        assert rec["source_sha256"] == exp_sha
        assert rec["title"] == exp_title
        assert rec["note"] == exp_note
        assert isinstance(rec["promoted_at"], str) and rec["promoted_at"].endswith("Z")

    # Archived stubs preserve status: moved, moved_to, cleared agent, and archive metadata.
    arch2 = epic_mod.parse_card(ep_a.eos / "archive" / "S1-02.md")
    assert arch2.status == "moved"
    assert arch2.opt("moved_to") == "EPIC_020_MID/S1-02"
    assert arch2.opt("agent") is None
    assert arch2.meta.get("archived") is True
    assert arch2.opt("archived_by") == "promote"

    # Both epics pass validate --strict cleanly.
    assert epic_mod.validate(ep_a, strict=True).errors == []
    assert epic_mod.validate(ep_b, strict=True).errors == []

    # Backlog audit sees zero hard errors across compacted provenance.
    audit = cns_backlog.audit_backlog_reconciliation(repo, strict=True)
    assert audit["hard_errors"] == []


def test_compact_source_cli_flags(tmp_path: Path) -> None:
    repo, ep_a, ep_b, _ep_c = _make_repo(tmp_path)
    _make_card(ep_a, "S1-01", "CLI compacted active", status="in_progress", agent="w-cli")

    proc = _run_cli(
        repo,
        "promote",
        "S1-01",
        "--from-epic",
        "EPIC_010_SRC",
        "--to-epic",
        "EPIC_020_MID",
        "--allow-active",
        "--compact-source",
        "--note",
        "via cli",
        "--json",
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    payload = json.loads(proc.stdout)
    assert payload["allow_active"] is True
    assert payload["compact_source"] is True
    assert payload["compacted"] is True
    assert payload["ledger_path"] is not None
    assert payload["archived_path"] is not None
    assert _work_card_ids(ep_a) == []
    assert (ep_a.eos / "archive" / "S1-01.md").is_file()
    assert epic_mod.validate(ep_a, strict=True).errors == []
    assert epic_mod.validate(ep_b, strict=True).errors == []


def test_compact_source_rejects_archive_collision(tmp_path: Path) -> None:
    repo, ep_a, ep_b, _ep_c = _make_repo(tmp_path)
    _make_card(ep_a, "S1-01", "Collision test", status="todo")
    arch_dir = ep_a.eos / "archive"
    arch_dir.mkdir(parents=True, exist_ok=True)
    (arch_dir / "S1-01.md").write_text("existing archive file\n", encoding="utf-8")

    with pytest.raises(epic_mod.CnsError, match="archive destination already exists"):
        cns_backlog.promote_card(
            repo,
            src_card_id="S1-01",
            from_epic="EPIC_010_SRC",
            to_epic="EPIC_020_MID",
            compact_source=True,
        )
    assert (ep_a.work / "S1-01.md").is_file()
    assert _work_card_ids(ep_b) == []
    assert not cns_backlog.promoted_ledger_path(ep_a).exists()


# ---------------------------------------------------------------------------
# 3. Multi-hop resolve_moved_to & validation error detection
# ---------------------------------------------------------------------------


def test_multi_hop_resolve_moved_to_through_jsonl_ledgers(tmp_path: Path) -> None:
    repo, ep_a, ep_b, ep_c = _make_repo(tmp_path)
    _make_card(ep_a, "S1-01", "Multi-hop card", status="todo")

    # Hop 1: A -> B (keep A stub in work so A validates its moved_to chain).
    cns_backlog.promote_card(
        repo,
        src_card_id="S1-01",
        from_epic="EPIC_010_SRC",
        to_epic="EPIC_020_MID",
    )
    # Hop 2: B -> C (compact B stub into promoted_ledger.jsonl + archive).
    cns_backlog.promote_card(
        repo,
        src_card_id="S1-01",
        from_epic="EPIC_020_MID",
        to_epic="EPIC_030_DST",
        compact_source=True,
    )
    assert not (ep_b.work / "S1-01.md").exists()
    assert (ep_b.eos / "archive" / "S1-01.md").is_file()

    # Mark final destination done.
    epic_mod.set_status(ep_c, "S1-01", "done", "completed at final hop")
    epic_mod.render_epic(ep_c)

    resolved = epic_mod.resolve_moved_to(ep_a, "EPIC_020_MID/S1-01", "S1-01")
    assert resolved.status == "done"
    assert resolved.errors == []
    assert resolved.warnings == []

    for ep in (ep_a, ep_b, ep_c):
        assert epic_mod.validate(ep, strict=True).errors == []


def test_validate_catches_malformed_and_mismatched_promoted_ledger(tmp_path: Path) -> None:
    repo, ep_a, ep_b, _ep_c = _make_repo(tmp_path)
    _make_card(ep_a, "S1-01", "Valid compacted", status="todo")
    cns_backlog.promote_card(
        repo,
        src_card_id="S1-01",
        from_epic="EPIC_010_SRC",
        to_epic="EPIC_020_MID",
        compact_source=True,
    )

    ledger_path = cns_backlog.promoted_ledger_path(ep_a)
    ledger_path.write_text(
        ledger_path.read_text(encoding="utf-8") + "{not valid json\n",
        encoding="utf-8",
    )
    rep_bad_json = epic_mod.validate(ep_a, strict=True)
    assert any("malformed JSONL" in err for err in rep_bad_json.errors)

    # Replace ledger with mismatched destination ID.
    bad_rec = {
        "source_epic": "EPIC_010_SRC",
        "source_id": "S1-01",
        "dest_epic": "EPIC_020_MID",
        "dest_id": "S1-99",
        "promoted_at": "2026-12-29T00:00:00Z",
        "source_status": "todo",
        "source_sha256": "abc123",
        "title": "Valid compacted",
        "note": "",
    }
    ledger_path.write_text(json.dumps(bad_rec) + "\n", encoding="utf-8")
    rep_mismatch = epic_mod.validate(ep_b, strict=True)
    assert any("disagrees with compacted ledger record" in err for err in rep_mismatch.errors)


# ---------------------------------------------------------------------------
# 4. PRIV-06 redaction & ViewerContext gating
# ---------------------------------------------------------------------------


def test_compact_source_priv06_split_redacts_public_ledger_and_honors_viewer(tmp_path: Path) -> None:
    repo = tmp_path / "priv_repo"
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / ".gitignore").write_text(
        "\n".join(cns_doctor.REQUIRED_GITIGNORE_ENTRIES) + "\n",
        encoding="utf-8",
    )

    pub_dir = repo / "specs" / "EPIC_010_PUB"
    priv_dir = repo / ".cns-local" / "private" / "specs" / "EPIC_090_PRV"
    epic_mod.init_epic(pub_dir, "EPIC_010_PUB", "Public Epic", scope="Public work")
    epic_mod.init_epic(priv_dir, "EPIC_090_PRV", "Private Epic", scope="Confidential work")
    pub_ep = epic_mod.load_epic(pub_dir)
    priv_ep = epic_mod.load_epic(priv_dir)
    _make_card(pub_ep, "S1-01", "Public card escalating private", status="todo")

    res = cns_backlog.promote_card(
        repo,
        src_card_id="S1-01",
        from_epic="EPIC_010_PUB",
        to_epic=str(priv_dir),
        compact_source=True,
    )
    assert res["has_private_companion"] is True
    assert res["compacted"] is True

    # Public ledger must NOT leak private epic/card identifiers.
    ledger_text = cns_backlog.promoted_ledger_path(pub_ep).read_text(encoding="utf-8")
    assert "EPIC_090_PRV" not in ledger_text
    rec = json.loads(ledger_text.strip())
    assert rec["dest_epic"] is None
    assert rec["dest_id"] is None
    assert rec["has_private_companion"] is True
    assert rec["moved_to_token"] == cns_privacy.private_ref_token("EPIC_090_PRV/S1-01")

    # Public-only viewer must not resolve the private companion target.
    pub_viewer = cns_storage.ViewerContext.create(
        viewer_id="public-bot",
        visible=frozenset({cns_storage.SCOPE_PUBLIC}),
    )
    redacted_res = epic_mod.resolve_moved_to(
        pub_ep,
        rec["moved_to_token"],
        "S1-01",
        viewer=pub_viewer,
        repo_root=repo,
    )
    assert redacted_res.status is None

    assert epic_mod.validate(pub_ep, strict=True).errors == []
    assert epic_mod.validate(priv_ep, strict=True).errors == []


# ---------------------------------------------------------------------------
# 5. cns_card_lifecycle backlink integrity with compacted ledger
# ---------------------------------------------------------------------------


def test_card_lifecycle_backlinks_recognize_compacted_ledger(tmp_path: Path) -> None:
    repo, ep_a, ep_b, ep_c = _make_repo(tmp_path)
    _make_card(ep_a, "S1-01", "Chain root", status="todo")

    # Hop 1: A -> B (keep A stub in work).
    cns_backlog.promote_card(
        repo,
        src_card_id="S1-01",
        from_epic="EPIC_010_SRC",
        to_epic="EPIC_020_MID",
    )
    # Hop 2: B -> C (compact B into promoted_ledger.jsonl + archive).
    cns_backlog.promote_card(
        repo,
        src_card_id="S1-01",
        from_epic="EPIC_020_MID",
        to_epic="EPIC_030_DST",
        compact_source=True,
    )

    card_a = epic_mod.parse_card(ep_a.work / "S1-01.md")
    card_c = epic_mod.parse_card(ep_c.work / "S1-01.md")

    info_a = cns_card_lifecycle.check_card_reference_integrity(
        repo,
        ep_a,
        card_a,
        epic_mod=epic_mod,
        src_bucket="work",
    )
    assert info_a["ok"] is False
    assert info_a["moved_to_backlink"] is not None
    assert info_a["moved_to_backlink"]["compacted_ledger"] is True
    assert info_a["moved_to_backlink"]["next_target"] == "EPIC_030_DST/S1-01"
    assert any("promoted_ledger.jsonl" in msg for msg in info_a["conflicts"])

    info_c = cns_card_lifecycle.check_card_reference_integrity(
        repo,
        ep_c,
        card_c,
        epic_mod=epic_mod,
        src_bucket="work",
    )
    assert info_c["ok"] is False
    assert info_c["promoted_from_link"] is not None
    assert info_c["promoted_from_link"]["compacted_ledger"] is True
    assert any("promoted_ledger.jsonl" in msg for msg in info_c["conflicts"])

    # Restore warnings should not falsely claim missing work/ card when compacted ledger exists.
    assert cns_card_lifecycle._check_restore_warnings(repo, ep_a, card_a, epic_mod=epic_mod) == []
    assert cns_card_lifecycle._check_restore_warnings(repo, ep_c, card_c, epic_mod=epic_mod) == []
