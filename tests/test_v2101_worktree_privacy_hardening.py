"""Regression and hardening tests for SwarmCNS v2.10.1 (EPIC_066_HSC / BUG-01).

Covers:
1. Lazy/opt-in worktree localhost port allocation (lifting the 6,143-slot ceiling,
   config precedence, explicit port args, --allocate-ports CLI flag, None lineage/discover).
2. Best-of-N worktree race keeping disjoint port allocation via allocate_ports=True.
3. O(tokens) frozenset replacement in cns_privacy.py for exact private card IDs and
   private epic IDs (exact boundary equivalence, redaction, INB-* triage inbox exemption,
   carrier ref scanning, caller API compatibility, scale sanity).
4. Tier-0 invariant: zero sqlite3 imports in modified modules.
"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_privacy  # noqa: E402
import cns_worktree  # noqa: E402
import cns_worktree_race  # noqa: E402


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if check and proc.returncode != 0:
        raise AssertionError(
            f"git {' '.join(args)} failed in {cwd} (rc={proc.returncode}): {proc.stderr or proc.stdout}"
        )
    return proc


def _run_cli(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(FRAMEWORK)
    return subprocess.run(
        [sys.executable, str(FRAMEWORK / "epic.py"), *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def _init_repo(repo_dir: Path, *, with_epic: bool = False) -> Path:
    repo_dir.mkdir(parents=True, exist_ok=True)
    _git(repo_dir, "init", "-b", "main")
    _git(repo_dir, "config", "user.email", "cns-test@example.com")
    _git(repo_dir, "config", "user.name", "CNS Test")
    (repo_dir / ".gitignore").write_text(".cns-local/\n.cns-board/\n", encoding="utf-8")
    (repo_dir / "README.md").write_text("# v2.10.1 Hardening Repo\n", encoding="utf-8")
    files = [".gitignore", "README.md"]
    if with_epic:
        ep = repo_dir / "specs" / "EPIC_001_TST" / "_cns"
        (ep / "work").mkdir(parents=True, exist_ok=True)
        (ep / "EPIC.md").write_text("---\nid: EPIC_001_TST\ntitle: Test Epic\n---\n", encoding="utf-8")
        (ep / "work" / "S1-01.md").write_text(
            "---\nid: S1-01\ntitle: Test Card\nstatus: todo\n---\n",
            encoding="utf-8",
        )
        files.extend(["specs/EPIC_001_TST/_cns/EPIC.md", "specs/EPIC_001_TST/_cns/work/S1-01.md"])
    _git(repo_dir, "add", *files)
    _git(repo_dir, "commit", "-m", "initial commit")
    return repo_dir


def _write_repo_cfg(repo: Path, yaml_text: str) -> Path:
    cns_dir = repo / "cns"
    cns_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = cns_dir / "cns_repo_config.yaml"
    cfg_path.write_text(yaml_text, encoding="utf-8")
    return cfg_path


def test_zero_sqlite3_imports_in_hardened_modules() -> None:
    for mod_name in ("cns_worktree.py", "cns_worktree_race.py", "cns_privacy.py"):
        src = (FRAMEWORK / mod_name).read_text(encoding="utf-8")
        tree = ast.parse(src, str(FRAMEWORK / mod_name))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".", 1)[0] != "sqlite3", mod_name
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".", 1)[0] != "sqlite3", mod_name


def test_spawn_worktree_lazy_ports_default_and_ceiling_lifted(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "lazy-repo")

    # Fill the entire [4100, 65535] range in lineage to prove default spawn bypasses the 6,143-slot cap.
    full_worktrees: dict[str, dict[str, object]] = {}
    slot = 0
    port = 4100
    while port <= 65535:
        span = min(10, 65535 - port + 1)
        key = str(tmp_path / f"occupied-{slot}")
        full_worktrees[key] = {
            "worktree": key,
            "port_base": port,
            "port_span": span,
            "port_end": port + span - 1,
        }
        port += span
        slot += 1
    lineage_file = cns_worktree.worktree_lineage_path(repo)
    lineage_file.parent.mkdir(parents=True, exist_ok=True)
    lineage_file.write_text(json.dumps({"version": 1, "worktrees": full_worktrees}), encoding="utf-8")

    # Default spawn skips port allocation cleanly even when all 6,143+ slots are exhausted.
    sp = cns_worktree.spawn_worktree(repo, "EPIC_066_HSC", "BUG-01", epoch=1, base_ref="main")
    assert sp["port_base"] is None
    assert sp["port_span"] is None
    assert sp["port_end"] is None
    assert sp["CNS_WORKTREE_PORT_BASE"] is None
    assert sp["CNS_WORKTREE_PORT_SPAN"] is None
    assert sp["CNS_WORKTREE_PORT_END"] is None
    assert sp["env_file"] is None
    wt = Path(sp["worktree"])
    assert not (wt / cns_worktree.WORKTREE_ENV_FILENAME).exists()

    # Lineage and discover_worktrees cleanly preserve/surface None ports.
    lineage = cns_worktree.load_worktree_lineage(repo)["worktrees"]
    rec = lineage[str(Path(os.path.realpath(wt)))]
    assert rec["port_base"] is None
    assert rec["port_span"] is None
    assert rec["port_end"] is None
    discovered = {w["path"]: w for w in cns_worktree.discover_worktrees(repo)}
    disc = discovered[str(Path(os.path.realpath(wt)))]
    assert disc["port_base"] is None
    assert disc["port_span"] is None
    assert disc["port_end"] is None

    # Opt-in allocation still fails closed when ports are exhausted.
    with pytest.raises(cns_worktree.WorktreeError, match="No available non-overlapping port range"):
        cns_worktree.spawn_worktree(
            repo, "EPIC_066_HSC", "BUG-02", epoch=1, base_ref="main", allocate_ports=True
        )
    assert not (tmp_path / "lazy-repo-wt-EPIC_066_HSC-BUG-02-e1").exists()


def test_spawn_worktree_allocate_ports_precedence_and_explicit_args(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "prec-repo")

    # worktrees.allocate_ports: true enables allocation when allocate_ports is None.
    _write_repo_cfg(repo, "worktrees:\n  allocate_ports: true\n")
    sp_cfg = cns_worktree.spawn_worktree(repo, "EPIC_066_HSC", "CFG-1", base_ref="main")
    assert (sp_cfg["port_base"], sp_cfg["port_span"], sp_cfg["port_end"]) == (4100, 10, 4109)
    assert (Path(sp_cfg["worktree"]) / cns_worktree.WORKTREE_ENV_FILENAME).is_file()

    # Explicit allocate_ports=False overrides config allocate_ports: true.
    sp_off = cns_worktree.spawn_worktree(
        repo, "EPIC_066_HSC", "CFG-2", base_ref="main", allocate_ports=False
    )
    assert sp_off["port_base"] is None
    assert sp_off["env_file"] is None
    assert not (Path(sp_off["worktree"]) / cns_worktree.WORKTREE_ENV_FILENAME).exists()

    # worktrees.allocate_ports: false takes precedence over worktree.allocate_ports: true.
    _write_repo_cfg(repo, "worktree:\n  allocate_ports: true\nworktrees:\n  allocate_ports: false\n")
    sp_p_off = cns_worktree.spawn_worktree(repo, "EPIC_066_HSC", "CFG-3", base_ref="main")
    assert sp_p_off["port_base"] is None

    # Explicit port_start/port_span/slot_index enables allocation even when allocate_ports=False.
    sp_ps = cns_worktree.spawn_worktree(
        repo, "EPIC_066_HSC", "CFG-4", base_ref="main", allocate_ports=False, port_start=4600, port_span=5
    )
    assert (sp_ps["port_base"], sp_ps["port_span"], sp_ps["port_end"]) == (4600, 5, 4604)

    sp_si = cns_worktree.spawn_worktree(
        repo, "EPIC_066_HSC", "CFG-5", base_ref="main", slot_index=1
    )
    assert (sp_si["port_base"], sp_si["port_span"], sp_si["port_end"]) == (4110, 10, 4119)

    # Explicit allocate_ports=True overrides config allocate_ports: false.
    sp_on = cns_worktree.spawn_worktree(
        repo, "EPIC_066_HSC", "CFG-6", base_ref="main", allocate_ports=True
    )
    assert (sp_on["port_base"], sp_on["port_span"], sp_on["port_end"]) == (4120, 10, 4129)

    # Non-boolean allocate_ports fails closed.
    with pytest.raises(cns_worktree.WorktreeError, match="boolean"):
        cns_worktree.spawn_worktree(
            repo, "EPIC_066_HSC", "CFG-BAD", base_ref="main", allocate_ports="yes"  # type: ignore[arg-type]
        )


def test_cli_spawn_allocate_ports_flag_and_race_keeps_disjoint_ports(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "cli-repo", with_epic=True)

    # Default CLI spawn: no ports allocated, plain text omits ports=None-None.
    p_def = _run_cli(repo, "worktree", "spawn", "S1-01", "--epic", "EPIC_001_TST", "--repo", str(repo))
    assert p_def.returncode == 0, p_def.stderr + p_def.stdout
    assert "ports=" not in p_def.stdout
    wt_def = Path(p_def.stdout.split()[1])
    assert not (wt_def / cns_worktree.WORKTREE_ENV_FILENAME).exists()

    # CLI spawn --allocate-ports allocates disjoint port range.
    p_on = _run_cli(
        repo,
        "worktree",
        "spawn",
        "S1-01",
        "--epic",
        "EPIC_001_TST",
        "--epoch",
        "2",
        "--allocate-ports",
        "--repo",
        str(repo),
        "--json",
    )
    assert p_on.returncode == 0, p_on.stderr + p_on.stdout
    data_on = json.loads(p_on.stdout)
    assert (data_on["port_base"], data_on["port_span"], data_on["port_end"]) == (4100, 10, 4109)
    assert (Path(data_on["worktree"]) / cns_worktree.WORKTREE_ENV_FILENAME).is_file()

    # Config worktrees.allocate_ports: true is respected when CLI flag is omitted.
    _write_repo_cfg(repo, "worktrees:\n  allocate_ports: true\n")
    p_cfg = _run_cli(
        repo,
        "worktree",
        "spawn",
        "S1-01",
        "--epic",
        "EPIC_001_TST",
        "--epoch",
        "3",
        "--repo",
        str(repo),
        "--json",
    )
    assert p_cfg.returncode == 0, p_cfg.stderr + p_cfg.stdout
    data_cfg = json.loads(p_cfg.stdout)
    assert (data_cfg["port_base"], data_cfg["port_span"], data_cfg["port_end"]) == (4110, 10, 4119)

    # Race slots keep disjoint port allocation even when worktrees.allocate_ports is false.
    _write_repo_cfg(repo, "worktrees:\n  allocate_ports: false\n")
    race = cns_worktree_race.start_worktree_race(repo, "S1-01", 2, epic="EPIC_001_TST", labels=["a", "b"])
    ranges = sorted((sl["port_base"], sl["port_end"]) for sl in race["slots"])
    assert all(pb is not None and pe is not None for pb, pe in ranges)
    assert ranges[0][1] < ranges[1][0]


def test_priv06_token_set_matcher_matches_legacy_regex_boundaries() -> None:
    ids = ["CRM-02", "CRM-02-sub", "S1-01", "A_1-B2", "S1-01.a"]
    legacy_sorted = sorted(ids, key=lambda s: (-len(s), s))
    legacy_re = re.compile(
        r"(?<![A-Za-z0-9_-])(?:"
        + "|".join(re.escape(cid) for cid in legacy_sorted)
        + r")(?![A-Za-z0-9_]|-[A-Za-z0-9])"
    )
    matcher = cns_privacy._Priv06TokenSetMatcher(ids)

    samples = [
        "",
        "CRM-02",
        "see CRM-02.",
        "CRM-02-",
        "CRM-02--note",
        "CRM-02-_bar",
        "CRM-02-foo",
        "CRM-02-sub",
        "CRM-02-sub-extra",
        "CRM-02_bar",
        "foo-CRM-02",
        "foo_CRM-02",
        "a-_CRM-02",
        " -CRM-02",
        "XCRM-02",
        "CRM-020",
        "refs/cns/CRM-02/S1-01,CRM-02-sub",
        "S1-01.a and S1-01 and S1-01.b",
        "prefix A_1-B2 suffix A_1-B2-x y-A_1-B2",
    ]
    for sample in samples:
        expected_all = [(m.group(0), m.start(), m.end()) for m in legacy_re.finditer(sample)]
        actual_all = [(m.group(0), m.start(), m.end()) for m in matcher.finditer(sample)]
        assert actual_all == expected_all, f"Mismatch on {sample!r}: {actual_all} != {expected_all}"

        exp_one = legacy_re.search(sample)
        act_one = matcher.search(sample)
        if exp_one is None:
            assert act_one is None, f"Unexpected match on {sample!r}: {act_one}"
        else:
            assert act_one is not None
            assert (act_one.group(0), act_one.start(), act_one.end(), act_one.span()) == (
                exp_one.group(0),
                exp_one.start(),
                exp_one.end(),
                exp_one.span(),
            )


def test_priv06_epic_ref_index_matches_legacy_boundaries() -> None:
    epic_ids = ["EPIC_001_CRM", "EPIC_001_CRM_V2", "EPIC_002_FIN"]
    idx = cns_privacy._Priv06EpicRefIndex(epic_ids)

    ref_samples = [
        "refs/cns/leases/EPIC_001_CRM/S1-01",
        "refs/cns/leases/EPIC_001_CRM_V2/S1-01",
        "refs/cns/leases/foo_EPIC_001_CRM_bar/S1-01",
        "refs/cns/leases/xEPIC_001_CRM/S1-01",
        "refs/cns/leases/EPIC_001_CRM2/S1-01",
        "refs/cns/leases/EPIC_002_FIN-card",
        "refs/cns/leases/public/S1-01",
    ]
    for ref in ref_samples:
        expected = [
            ep_id
            for ep_id in sorted(epic_ids)
            if re.search(rf"(?:^|/|-|_){re.escape(ep_id)}(?:$|/|-|_)", ref)
        ]
        assert idx.match_ref_ids(ref) == expected, f"Mismatch on ref {ref!r}"

    text_samples = [
        "depends on EPIC_001_CRM and EPIC_001_CRM_V2",
        "xEPIC_001_CRM EPIC_001_CRM_bar EPIC_002_FIN.",
        "clean public text",
    ]
    for text in text_samples:
        expected_words = {}
        for ep_id in sorted(epic_ids):
            m = re.search(rf"\b{re.escape(ep_id)}\b", text)
            if m:
                expected_words[ep_id] = m.start()
        assert idx.match_word_positions(text) == expected_words, f"Mismatch on text {text!r}"


def test_priv06_redaction_inbox_exemption_and_carrier_ref_scan(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "priv-repo")
    # Public epic
    pub_work = repo / "specs" / "EPIC_001_PUB" / "_cns" / "work"
    pub_work.mkdir(parents=True, exist_ok=True)
    (repo / "specs" / "EPIC_001_PUB" / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_001_PUB\nvisibility: public\n---\n",
        encoding="utf-8",
    )
    # Private CRM epic (local_private under .cns-local/streams/crm)
    priv_work = repo / ".cns-local" / "streams" / "crm" / "EPIC_010_CRM" / "_cns" / "work"
    priv_work.mkdir(parents=True, exist_ok=True)
    (repo / ".cns-local" / "streams" / "crm" / "EPIC_010_CRM" / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_010_CRM\nvisibility: local_private\n---\n",
        encoding="utf-8",
    )
    (priv_work / "CRM-42.md").write_text("---\nid: CRM-42\n---\n", encoding="utf-8")

    # Triage inbox stream with INB-07 (exempt) and CRM-99 (still private!)
    inbox_work = repo / ".cns-local" / "streams" / "inbox" / "_cns" / "work"
    inbox_work.mkdir(parents=True, exist_ok=True)
    (repo / ".cns-local" / "streams" / "inbox" / "_cns" / "EPIC.md").write_text(
        "---\nid: INBOX\nkind: triage_inbox\nvisibility: local_private\n---\n",
        encoding="utf-8",
    )
    (inbox_work / "INB-07.md").write_text("---\nid: INB-07\n---\n", encoding="utf-8")
    (inbox_work / "CRM-99.md").write_text("---\nid: CRM-99\n---\n", encoding="utf-8")

    _write_repo_cfg(
        repo,
        "privacy:\n  repo_posture: public\nstreams:\n"
        "  - id: crm\n    path: .cns-local/streams/crm\n    visibility: local_private\n"
        "  - id: inbox\n    path: .cns-local/streams/inbox\n    visibility: local_private\n",
    )

    # INB-07 backlink is exempt on public cards.
    clean_card = pub_work / "S1-01.md"
    clean_card.write_text("---\nid: S1-01\npromoted_from: INB-07\n---\nPublic card.\n", encoding="utf-8")
    assert cns_privacy.check_priv06_references(repo, card_path=clean_card) == []

    # Non-INB card CRM-99 and CRM-42 / EPIC_010_CRM are blocked; redaction hides raw IDs.
    leak_card = pub_work / "S1-02.md"
    leak_card.write_text(
        "---\nid: S1-02\n---\nReferences EPIC_010_CRM, CRM-42, and CRM-99.\n",
        encoding="utf-8",
    )
    raw_findings = cns_privacy.check_priv06_references(repo, card_path=leak_card, redact_findings=False)
    assert len(raw_findings) == 1
    assert "EPIC_010_CRM" in raw_findings[0]["reason"]
    assert "CRM-42" in raw_findings[0]["reason"]
    assert "CRM-99" in raw_findings[0]["reason"]

    red_findings = cns_privacy.check_priv06_references(repo, card_path=leak_card, redact_findings=True)
    assert len(red_findings) == 1
    assert "EPIC_010_CRM" not in red_findings[0]["reason"]
    assert "CRM-42" not in red_findings[0]["reason"]
    assert "CRM-99" not in red_findings[0]["reason"]
    assert "private-ref:" in red_findings[0]["reason"]

    # Carrier ref name scan detects leaked private epic ID and card ID via O(tokens) index.
    policy = cns_privacy.load_privacy_policy(repo)
    streams = cns_privacy._load_all_configured_streams(repo)
    ref_raw = cns_privacy._scan_carrier_ref_name_findings(
        "refs/cns/leases/EPIC_010_CRM/CRM-42",
        "pushed local_ref",
        root=repo,
        policy=policy,
        configured_streams=streams,
        redact_findings=False,
    )
    assert any(f["code"] == "PRIV-06" and "EPIC_010_CRM" in f["reason"] and "CRM-42" in f["reason"] for f in ref_raw)

    ref_red = cns_privacy._scan_carrier_ref_name_findings(
        "refs/cns/leases/EPIC_010_CRM/CRM-42",
        "pushed local_ref",
        root=repo,
        policy=policy,
        configured_streams=streams,
        redact_findings=True,
    )
    assert any(
        f["code"] == "PRIV-06"
        and "EPIC_010_CRM" not in f["reason"]
        and "CRM-42" not in f["reason"]
        and "private-ref:" in f["reason"]
        for f in ref_red
    )


def test_priv06_token_set_scales_cleanly_at_5000_ids() -> None:
    many_ids = [f"PRIV-{i:05d}" for i in range(5000)]
    many_epics = [f"EPIC_{i:03d}_PRV" for i in range(500)]
    t0 = time.monotonic()
    id_matcher = cns_privacy._Priv06TokenSetMatcher(many_ids)
    ep_index = cns_privacy._Priv06EpicRefIndex(many_epics)
    blob = " ".join([f"PUB-{i:05d}" for i in range(200)]) + " refs/cns/leases/EPIC_499_PRV/PRIV-04999"
    hit_id = id_matcher.search(blob)
    hit_ep = ep_index.match_ref_ids(blob)
    elapsed = time.monotonic() - t0
    assert hit_id is not None and hit_id.group(0) == "PRIV-04999"
    assert hit_ep == ["EPIC_499_PRV"]
    assert elapsed < 1.0, f"Token-set PRIV-06 scan took unexpectedly long: {elapsed:.3f}s"


def test_priv06_epic_index_cache_key_includes_private_ids_and_policy(tmp_path: Path) -> None:
    """#12-5: repo_scan_scope caches _get_priv06_epic_index by private_epic_ids and _priv06_epic_scope by policy/streams."""
    repo = _init_repo(tmp_path / "priv_cache_key")
    priv_ep = repo / "custom_priv" / "EPIC_999_REP" / "_cns"
    (priv_ep / "work").mkdir(parents=True, exist_ok=True)
    (priv_ep / "EPIC.md").write_text(
        "---\nid: EPIC_999_REP\ntitle: Private\nstatus: active\n---\n",
        encoding="utf-8",
    )
    _write_repo_cfg(
        repo,
        "privacy:\n  repo_posture: public\nstreams:\n"
        "  - id: crm\n    path: custom_priv\n    visibility: local_private\n",
    )
    policy = cns_privacy.load_privacy_policy(repo)
    stream_cfg = cns_privacy._load_all_configured_streams(repo)
    with cns_privacy.repo_scan_scope():
        empty_epics, *_ = cns_privacy._priv06_epic_scope(repo, [], policy)
        assert empty_epics == set()
        assert cns_privacy._get_priv06_epic_index(repo, set()).match_word_positions("see EPIC_999_REP here") == {}

        # Calling with a non-empty set must NOT reuse the cached empty index.
        idx_nonempty = cns_privacy._get_priv06_epic_index(repo, {"EPIC_999_REP"})
        assert "EPIC_999_REP" in idx_nonempty.match_word_positions("see EPIC_999_REP here")

        # Calling _priv06_epic_scope with a different stream list length or policy must NOT reuse the empty scope.
        with_stream_epics, *_ = cns_privacy._priv06_epic_scope(repo, stream_cfg, policy)
        assert "EPIC_999_REP" in with_stream_epics

        alt_policy = dict(policy, repo_posture="private_may_publish", private_storage_root=".cns-local/alt")
        alt_policy_epics, *_ = cns_privacy._priv06_epic_scope(repo, stream_cfg, alt_policy)
        assert "EPIC_999_REP" in alt_policy_epics

        cache = cns_privacy._scan_cache()
        assert cache is not None
        scope_keys = [k for k in cache if isinstance(k, tuple) and k[0] == "priv06_epic_scope"]
        idx_keys = [k for k in cache if isinstance(k, tuple) and k[0] == "priv06_epic_index"]
        assert len(scope_keys) >= 3, scope_keys
        assert len(idx_keys) >= 2, idx_keys


def test_publish_audit_uses_priv06_epic_index_for_commit_msgs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#11-8: cns_publish_audit commit-message scan uses _get_priv06_epic_index.match_word_positions."""
    import cns_publish_audit

    repo = _init_repo(tmp_path / "pub_audit_idx")
    priv_ep = repo / "custom_priv" / "EPIC_888_REP" / "_cns"
    (priv_ep / "work").mkdir(parents=True, exist_ok=True)
    (priv_ep / "EPIC.md").write_text(
        "---\nid: EPIC_888_REP\ntitle: Private\nstatus: active\nvisibility: local_private\n---\n",
        encoding="utf-8",
    )
    _write_repo_cfg(
        repo,
        "privacy:\n  repo_posture: public\nstreams:\n"
        "  - id: priv\n    path: custom_priv\n    visibility: local_private\n",
    )
    (repo / "note.txt").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "add", "note.txt"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "chore: touch EPIC_888_REP docs"], cwd=repo, check=True)

    calls: list[frozenset[str]] = []
    orig_get_idx = cns_privacy._get_priv06_epic_index

    def _spy_get_idx(root: Path, private_epic_ids: set[str]) -> object:
        calls.append(frozenset(private_epic_ids))
        return orig_get_idx(root, private_epic_ids)

    monkeypatch.setattr(cns_privacy, "_get_priv06_epic_index", _spy_get_idx)

    policy = cns_privacy.load_privacy_policy(repo)
    stream_cfg = cns_privacy._load_all_configured_streams(repo)
    collector = cns_publish_audit._FindingCollector()
    with cns_privacy.repo_scan_scope():
        # Prime empty cache before running audit to prove #12-5 + #11-8 compose safely.
        cns_privacy._priv06_epic_scope(repo, [], policy)
        cns_publish_audit._scan_plane3_git_metadata(
            repo,
            is_git=True,
            policy=policy,
            configured_streams=stream_cfg,
            collector=collector,
        )

    assert any("EPIC_888_REP" in s for s in calls), calls
    p1_findings = collector.findings.get("P1") or []
    assert any(
        f["code"] == "COMMIT_MSG_PRIVATE_REF" and "EPIC_888_REP" in f.get("details", {}).get("matches", [])
        for f in p1_findings
    ), collector.findings
