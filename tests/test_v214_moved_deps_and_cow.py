"""Regression & integration tests for SwarmCNS v2.14.0 S1-04:

1. Auto-computed ``moved_follow`` inside ``ready_cards()`` (respecting explicit ``follow={}`` & ``PRIV-06``).
2. Qualified ``<EPIC>/<CARD>`` cross-epic dependencies in ``dep_done()`` / ``ready_cards()`` / ``validate()``.
3. Lineage-aware ``cns_proof.parse_verify_receipt`` preserving immutable SHA-256 bytes.
4. ``autopilot.py`` ``PathRadixTrie`` overlap checks (paths + ``symbol:*`` / ``subgoal:*`` namespaces).
5. Single-shot recursive directory CoW cloning & symlink/secret-scrubbed warm caches in ``cns_worktree.py``.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
AUTOPILOT_DIR = ROOT / "modules" / "autopilot"
for _p in (str(FRAMEWORK), str(AUTOPILOT_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import autopilot  # noqa: E402
import cns_board  # noqa: E402
import cns_proof  # noqa: E402
import cns_worktree  # noqa: E402
import epic as epic_mod  # noqa: E402


def _make_two_public_epics(tmp_path: Path) -> tuple[epic_mod.Epic, epic_mod.Epic]:
    subprocess.run(["git", "-C", str(tmp_path), "init", "-b", "main"], check=True, capture_output=True)
    (tmp_path / ".gitignore").write_text("internal/\n.cns-local/\n.eos-local/\n", encoding="utf-8")
    base = tmp_path / "specs" / "INCOMPLETE" / "IN-PROCESS"
    src_root = base / "EPIC_900_SRC"
    tgt_root = base / "EPIC_901_TGT"
    epic_mod.init_epic(src_root, "EPIC_900_SRC", "Source Epic", light=True)
    epic_mod.init_epic(tgt_root, "EPIC_901_TGT", "Target Epic", light=True)
    return epic_mod.load_epic(src_root), epic_mod.load_epic(tgt_root)


def _write_verify_receipt(
    epic_obj: epic_mod.Epic,
    card_id: str,
    *,
    status: str = "PASS",
    exit_code: int = 0,
    filename: str | None = None,
) -> tuple[Path, str, str]:
    ev_dir = epic_obj.meta_dir / "evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)
    fname = filename or f"verify-{card_id}.log"
    path = ev_dir / fname
    content = (
        "EOS Verification Receipt\n"
        "Receipt Schema: v2\n"
        f"Card: {card_id}\n"
        f"Epic: {epic_obj.name}\n"
        "Agent: test-worker\n"
        "Claim Epoch: 1\n"
        "Git HEAD: " + ("a" * 40) + "\n"
        "Owned Files SHA-256: sha256:" + ("0" * 64) + "\n"
        "Command: pytest -q\n"
        'Command Argv JSON: ["pytest", "-q"]\n'
        f"Status: {status}\n"
        f"Exit Code: {exit_code}\n"
        "Duration (s): 0.42\n"
        "Finished: 2026-12-27T12:00:00Z\n"
        "\n--- STDOUT ---\n"
        "1 passed\n"
    )
    path.write_text(content, encoding="utf-8")
    digest = epic_mod.hash_evidence_target(path)
    rel_ref = f"evidence/{fname}"
    return path, rel_ref, digest


def _set_card_meta(epic_obj: epic_mod.Epic, card_id: str, **updates: object) -> None:
    card_path = epic_obj.work / f"{card_id}.md"
    raw = card_path.read_text(encoding="utf-8")
    assert raw.startswith("---\n")
    fm, body = raw[4:].split("\n---\n", 1)
    lines = fm.splitlines()
    for k, v in updates.items():
        val_str = "null" if v is None else (json.dumps(v) if isinstance(v, (bool, list, dict)) else str(v))
        replaced = False
        for idx, line in enumerate(lines):
            if line.startswith(f"{k}:"):
                lines[idx] = f"{k}: {val_str}"
                replaced = True
                break
        if not replaced:
            lines.append(f"{k}: {val_str}")
    card_path.write_text("---\n" + "\n".join(lines) + "\n---\n" + body, encoding="utf-8")


# ---------------------------------------------------------------------------
# 1. Auto-computed moved_follow inside ready_cards()
# ---------------------------------------------------------------------------


def test_ready_cards_auto_computes_moved_follow_and_respects_explicit_empty(tmp_path: Path) -> None:
    src, tgt = _make_two_public_epics(tmp_path)
    epic_mod.new_card(tgt, "S2-04", "Target task", "S2")
    epic_mod.new_card(src, "S1-01", "Moved stub", "S1")
    epic_mod.new_card(src, "S1-02", "Depends on moved", "S1", depends_on=["S1-01"])
    epic_mod.set_status(src, "S1-01", "moved", "to target", moved_to="EPIC_901_TGT/S2-04")

    cards, _ = epic_mod.load_cards(src)
    # Target is still todo -> S1-02 waits
    assert [c.id for c in epic_mod.ready_cards(cards)] == []

    # Target finishes -> ready_cards() auto-computes moved_follow when follow is None
    epic_mod.set_status(tgt, "S2-04", "done", "completed")
    cards, _ = epic_mod.load_cards(src)
    assert [c.id for c in epic_mod.ready_cards(cards)] == ["S1-02"]

    # Explicit follow={} MUST be honored (does NOT auto-compute moved_follow)
    assert [c.id for c in epic_mod.ready_cards(cards, follow={})] == []


def test_moved_follow_enforces_priv06_isolation(tmp_path: Path) -> None:
    src, _tgt = _make_two_public_epics(tmp_path)
    priv_root = tmp_path / "internal" / "founder-private" / "EPIC_902_PRV"
    epic_mod.init_epic(priv_root, "EPIC_902_PRV", "Private Epic", light=True)
    priv = epic_mod.load_epic(priv_root)
    epic_mod.new_card(priv, "S1-01", "Secret task", "S1")
    epic_mod.set_status(priv, "S1-01", "done", "secret done")

    epic_mod.new_card(src, "S1-01", "Moved stub to private", "S1")
    epic_mod.new_card(src, "S1-02", "Public waiter", "S1", depends_on=["S1-01"])
    epic_mod.set_status(src, "S1-01", "moved", "to private", moved_to="EPIC_902_PRV/S1-01")

    cards, _ = epic_mod.load_cards(src)
    # Public caller (viewer=None) MUST NOT leak private completion status
    assert epic_mod.moved_follow(src, cards) == {"S1-01": None}
    assert [c.id for c in epic_mod.ready_cards(cards)] == []

    public_viewer = SimpleNamespace(can_see=lambda scope: scope == "public")
    assert epic_mod.moved_follow(src, cards, viewer=public_viewer) == {"S1-01": None}
    assert [c.id for c in epic_mod.ready_cards(cards, viewer=public_viewer)] == []

    # Cleared owner viewer sees private scope
    owner_viewer = SimpleNamespace(can_see=lambda _scope: True)
    assert epic_mod.moved_follow(src, cards, viewer=owner_viewer) == {"S1-01": "done"}
    assert [c.id for c in epic_mod.ready_cards(cards, viewer=owner_viewer)] == ["S1-02"]

    # Reverse direction: private epic depending on public moved target IS allowed (public -> local_private)
    epic_mod.new_card(priv, "S2-01", "Public-linked moved", "S2")
    epic_mod.new_card(priv, "S2-02", "Private waiter", "S2", depends_on=["S2-01"])
    epic_mod.new_card(src, "S3-01", "Public prerequisite", "S3")
    epic_mod.set_status(src, "S3-01", "done", "public done")
    epic_mod.set_status(priv, "S2-01", "moved", "to public", moved_to="EPIC_900_SRC/S3-01")
    priv_cards, _ = epic_mod.load_cards(priv)
    assert [c.id for c in epic_mod.ready_cards(priv_cards)] == ["S2-02"]


# ---------------------------------------------------------------------------
# 2. Qualified <EPIC>/<CARD> cross-epic references in dep_done()
# ---------------------------------------------------------------------------


def test_qualified_cross_epic_dep_done_and_ready_and_validate(tmp_path: Path) -> None:
    src, tgt = _make_two_public_epics(tmp_path)
    epic_mod.new_card(tgt, "S2-04", "Upstream deliverable", "S2")
    epic_mod.new_card(src, "S1-01", "Downstream consumer", "S1", depends_on=["EPIC_901_TGT/S2-04"])
    epic_mod.new_card(src, "S1-02", "Self-qualified", "S1", depends_on=["EPIC_900_SRC/S1-01"])

    cards, _ = epic_mod.load_cards(src)
    assert epic_mod.dep_done(cards, "EPIC_901_TGT/S2-04", repo_root=tmp_path) is False
    assert [c.id for c in epic_mod.ready_cards(cards, repo_root=tmp_path)] == []
    assert epic_mod.validate(src).ok is True

    # Finish target card -> qualified dep resolves to done automatically
    epic_mod.set_status(tgt, "S2-04", "done", "shipped")
    assert epic_mod.dep_done(cards, "EPIC_901_TGT/S2-04", repo_root=tmp_path) is True
    assert [c.id for c in epic_mod.ready_cards(cards, repo_root=tmp_path)] == ["S1-01"]

    # Finish S1-01 -> self-qualified dep EPIC_900_SRC/S1-01 resolves locally
    epic_mod.set_status(src, "S1-01", "done", "done")
    cards, _ = epic_mod.load_cards(src)
    assert epic_mod.dep_done(cards, "EPIC_900_SRC/S1-01", repo_root=tmp_path) is True
    assert [c.id for c in epic_mod.ready_cards(cards, repo_root=tmp_path)] == ["S1-02"]

    # Missing/malformed qualified refs fail closed
    assert epic_mod.dep_done(cards, "EPIC_901_TGT/S9-99", repo_root=tmp_path) is False
    assert epic_mod.dep_done(cards, "EPIC_777_MIS/S1-01", repo_root=tmp_path) is False
    assert epic_mod.dep_done(cards, "../etc/passwd", repo_root=tmp_path) is False
    assert epic_mod.dep_done(cards, "a/b/c", repo_root=tmp_path) is False


def test_qualified_cross_epic_dep_priv06_and_moved_chain(tmp_path: Path) -> None:
    src, tgt = _make_two_public_epics(tmp_path)
    base = tmp_path / "specs" / "INCOMPLETE" / "IN-PROCESS"
    third_root = base / "EPIC_903_THD"
    epic_mod.init_epic(third_root, "EPIC_903_THD", "Third Epic", light=True)
    third = epic_mod.load_epic(third_root)

    epic_mod.new_card(tgt, "S1-05", "Moved hop", "S1")
    epic_mod.new_card(third, "S3-01", "Final done", "S3")
    epic_mod.set_status(third, "S3-01", "done", "complete")
    epic_mod.set_status(tgt, "S1-05", "moved", "to third", moved_to="EPIC_903_THD/S3-01")

    # Qualified dep follows moved chain across epics
    epic_mod.new_card(src, "S1-01", "Chained waiter", "S1", depends_on=["EPIC_901_TGT/S1-05"])
    cards, _ = epic_mod.load_cards(src)
    assert epic_mod.dep_done(cards, "EPIC_901_TGT/S1-05", repo_root=tmp_path) is True
    assert [c.id for c in epic_mod.ready_cards(cards, repo_root=tmp_path)] == ["S1-01"]

    # Private epic under internal/founder-private/ AND private card in public epic are NOT leaked
    priv_card_epic_root = tmp_path / "internal" / "founder-private" / "EPIC_904_PRV"
    epic_mod.init_epic(priv_card_epic_root, "EPIC_904_PRV", "Private", light=True)
    prv = epic_mod.load_epic(priv_card_epic_root)
    epic_mod.new_card(prv, "S1-01", "Hidden", "S1")
    epic_mod.set_status(prv, "S1-01", "done", "hidden done")

    epic_mod.new_card(tgt, "S7-01", "Local private card", "S7")
    _set_card_meta(tgt, "S7-01", visibility="local_private")
    epic_mod.set_status(tgt, "S7-01", "done", "hidden card done")

    epic_mod.new_card(src, "S2-01", "Blocked by priv", "S2", depends_on=["EPIC_904_PRV/S1-01"])
    epic_mod.new_card(src, "S2-02", "Blocked by priv card", "S2", depends_on=["EPIC_901_TGT/S7-01"])
    cards, _ = epic_mod.load_cards(src)
    assert epic_mod.dep_done(cards, "EPIC_904_PRV/S1-01", repo_root=tmp_path) is False
    assert epic_mod.dep_done(cards, "EPIC_901_TGT/S7-01", repo_root=tmp_path) is False
    public_viewer = SimpleNamespace(can_see=lambda scope: scope == "public")
    assert epic_mod.dep_done(cards, "EPIC_904_PRV/S1-01", repo_root=tmp_path, viewer=public_viewer) is False
    assert epic_mod.dep_done(cards, "EPIC_901_TGT/S7-01", repo_root=tmp_path, viewer=public_viewer) is False
    assert [c.id for c in epic_mod.ready_cards(cards, repo_root=tmp_path, viewer=public_viewer)] == ["S1-01"]


# ---------------------------------------------------------------------------
# 3. Lineage-aware cns_proof.parse_verify_receipt (immutable SHA-256)
# ---------------------------------------------------------------------------


def test_parse_verify_receipt_accepts_reciprocal_promoted_from_without_mutating_bytes(
    tmp_path: Path,
) -> None:
    src, dst = _make_two_public_epics(tmp_path)
    epic_mod.new_card(src, "S1-02", "Origin card", "S1")
    epic_mod.new_card(dst, "S2-01", "Promoted card", "S2")

    orig_receipt, _orig_ref, orig_sha = _write_verify_receipt(src, "S1-02")
    raw_bytes_before = orig_receipt.read_bytes()

    # Copy unmodified receipt bytes into destination evidence/
    dst_ev = dst.meta_dir / "evidence"
    dst_ev.mkdir(parents=True, exist_ok=True)
    copied_receipt = dst_ev / orig_receipt.name
    copied_receipt.write_bytes(raw_bytes_before)

    # Without reciprocal link, parsing against dst MUST fail closed
    rec_unlinked = cns_proof.parse_verify_receipt(
        copied_receipt,
        f"evidence/{orig_receipt.name}",
        orig_sha,
        expected_card_id="S2-01",
        expected_epic_name="EPIC_901_TGT",
        repo_root=tmp_path,
        promoted_from="EPIC_900_SRC/S1-02",
    )
    assert rec_unlinked is not None
    assert rec_unlinked["lineage_verified"] is False
    assert rec_unlinked["epic_matches"] is False
    assert rec_unlinked["valid"] is False

    # Wire reciprocal promoted_from <-> status: moved / moved_to
    epic_mod.set_status(src, "S1-02", "moved", "split into dst", moved_to="EPIC_901_TGT/S2-01")
    _set_card_meta(dst, "S2-01", promoted_from="EPIC_900_SRC/S1-02")

    # Now parse_verify_receipt passes via verified origin lineage without touching receipt bytes
    rec_ok = cns_proof.parse_verify_receipt(
        copied_receipt,
        f"evidence/{orig_receipt.name}",
        orig_sha,
        expected_card_id="S2-01",
        expected_epic_name="EPIC_901_TGT",
        repo_root=tmp_path,
    )
    assert rec_ok is not None
    assert rec_ok["valid"] is True
    assert rec_ok["hash_matches"] is True
    assert rec_ok["epic_matches"] is True
    assert rec_ok["card_matches"] is True
    assert rec_ok["lineage_verified"] is True
    assert rec_ok["lineage_source"] == "promoted_from_reciprocal"
    assert rec_ok["origin_epic"] == "EPIC_900_SRC"
    assert rec_ok["origin_card"] == "S1-02"
    assert copied_receipt.read_bytes() == raw_bytes_before
    assert epic_mod.hash_evidence_target(copied_receipt) == orig_sha

    # Hash mismatch STILL fails closed even with valid lineage
    rec_bad_hash = cns_proof.parse_verify_receipt(
        copied_receipt,
        f"evidence/{orig_receipt.name}",
        "sha256:" + ("f" * 64),
        expected_card_id="S2-01",
        expected_epic_name="EPIC_901_TGT",
        repo_root=tmp_path,
    )
    assert rec_bad_hash is not None
    assert rec_bad_hash["hash_matches"] is False
    assert rec_bad_hash["valid"] is False


def test_parse_verify_receipt_split_lineage_manifest_and_priv06_denial(tmp_path: Path) -> None:
    src, dst = _make_two_public_epics(tmp_path)
    epic_mod.new_card(src, "S1-01", "Origin", "S1")
    epic_mod.new_card(dst, "S1-01", "Split copy", "S1")
    orig_receipt, _ref, orig_sha = _write_verify_receipt(src, "S1-01")
    dst_ev = dst.meta_dir / "evidence"
    dst_ev.mkdir(parents=True, exist_ok=True)
    copied = dst_ev / orig_receipt.name
    copied.write_bytes(orig_receipt.read_bytes())

    # Mismatched pinned SHA-256 in split_lineage_receipt.json MUST reject
    manifest = dst.meta_dir / "split_lineage_receipt.json"
    manifest.write_text(
        json.dumps(
            {
                "source_epic": "EPIC_900_SRC",
                "target_epic": "EPIC_901_TGT",
                "children": [
                    {
                        "source_card": "S1-01",
                        "target_card": "S1-01",
                        "receipt_sha256": "sha256:" + ("1" * 64),
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    rec_bad = cns_proof.parse_verify_receipt(
        copied,
        f"evidence/{orig_receipt.name}",
        orig_sha,
        expected_card_id="S1-01",
        expected_epic_name="EPIC_901_TGT",
        repo_root=tmp_path,
    )
    assert rec_bad is not None and rec_bad["valid"] is False

    # Matching pinned SHA-256 passes cleanly
    manifest.write_text(
        json.dumps(
            {
                "source_epic": "EPIC_900_SRC",
                "target_epic": "EPIC_901_TGT",
                "children": [
                    {
                        "source_card": "S1-01",
                        "target_card": "S1-01",
                        "receipt_sha256": orig_sha,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    rec_ok = cns_proof.parse_verify_receipt(
        copied,
        f"evidence/{orig_receipt.name}",
        orig_sha,
        expected_card_id="S1-01",
        expected_epic_name="EPIC_901_TGT",
        repo_root=tmp_path,
    )
    assert rec_ok is not None
    assert rec_ok["valid"] is True
    assert rec_ok["lineage_verified"] is True
    assert rec_ok["lineage_source"] == "split_lineage_receipt"

    # PRIV-06: public target card cannot launder a private origin epic's receipt
    priv_root = tmp_path / "internal" / "founder-private" / "EPIC_905_PRV"
    epic_mod.init_epic(priv_root, "EPIC_905_PRV", "Private", light=True)
    priv = epic_mod.load_epic(priv_root)
    epic_mod.new_card(priv, "S1-09", "Priv orig", "S1")
    priv_receipt, _pref, priv_sha = _write_verify_receipt(priv, "S1-09")
    priv_copied = dst_ev / priv_receipt.name
    priv_copied.write_bytes(priv_receipt.read_bytes())
    epic_mod.set_status(priv, "S1-09", "moved", "to pub", moved_to="EPIC_901_TGT/S2-09")
    epic_mod.new_card(dst, "S2-09", "Pub claim", "S2")
    _set_card_meta(dst, "S2-09", promoted_from="EPIC_905_PRV/S1-09")

    rec_priv = cns_proof.parse_verify_receipt(
        priv_copied,
        f"evidence/{priv_receipt.name}",
        priv_sha,
        expected_card_id="S2-09",
        expected_epic_name="EPIC_901_TGT",
        repo_root=tmp_path,
    )
    assert rec_priv is not None
    assert rec_priv["lineage_verified"] is False
    assert rec_priv["valid"] is False


# ---------------------------------------------------------------------------
# 4. Autopilot PathRadixTrie overlap checks (path + symbol:* / subgoal:*)
# ---------------------------------------------------------------------------


def test_autopilot_select_ready_uses_path_radix_trie_for_paths_and_symbols(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ep_root = tmp_path / "specs" / "INCOMPLETE" / "IN-PROCESS" / "EPIC_910_TRI"
    epic_mod.init_epic(ep_root, "EPIC_910_TRI", "Trie Epic", light=True)
    ep = epic_mod.load_epic(ep_root)

    epic_mod.new_card(ep, "S1-01", "Path A", "S1", owns_paths=["src/auth/login.py"])
    epic_mod.new_card(ep, "S1-02", "Overlaps Path A via dir", "S1", owns_paths=["src/auth"])
    epic_mod.new_card(ep, "S1-03", "Symbol A", "S1", owns_paths=["symbol:Mod.Auth.verify"])
    epic_mod.new_card(ep, "S1-04", "Overlaps Symbol A", "S1", owns_paths=["symbol:Mod.Auth.*"])
    epic_mod.new_card(ep, "S1-05", "Subgoal X", "S1", owns_paths=["subgoal:G1/L2"])
    epic_mod.new_card(ep, "S1-06", "Disjoint path + symbol", "S1", owns_paths=["path:Mod/Auth/verify", "subgoal:G2/L1"])
    epic_mod.new_card(ep, "S1-07", "Overlaps Subgoal X", "S1", owns_paths=["subgoal:G1/L2"])

    # Confirm legacy O(N*P) find_path_overlaps is NOT called during _select_ready_candidates
    def _forbid_linear_overlap(*_a: object, **_kw: object) -> list[tuple[str, str]]:
        raise AssertionError("Legacy cns_board.find_path_overlaps should not be called by _select_ready_candidates")

    monkeypatch.setattr(cns_board, "find_path_overlaps", _forbid_linear_overlap)

    picked = autopilot._select_ready_candidates(
        [ep],
        max_count=10,
        repo_root=tmp_path,
    )
    picked_ids = [c.id for _e, c, _p in picked]
    assert picked_ids == ["S1-01", "S1-03", "S1-05", "S1-06"]


# ---------------------------------------------------------------------------
# 5. Single-shot recursive directory CoW & symlink/secret-scrubbed warm cache
# ---------------------------------------------------------------------------


def test_seed_worktree_cow_single_shot_clean_and_scrubbed_warm_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True, capture_output=True)
    (repo / "README.md").write_text("# test\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)

    # 1. Clean 120-file nested cache -> EXACTLY 1 recursive cp subprocess!
    clean_cache = repo / "build_cache"
    for i in range(120):
        sub = clean_cache / f"mod_{i % 6}"
        sub.mkdir(parents=True, exist_ok=True)
        (sub / f"f_{i}.olean").write_text(f"payload-{i}\n", encoding="utf-8")

    wt1 = tmp_path / "wt1"
    wt1.mkdir()
    real_run = cns_worktree.subprocess.run
    cp_cmds: list[list[str]] = []

    def _spy_run(cmd, **kwargs):
        if isinstance(cmd, list) and cmd and cmd[0] == "cp":
            cp_cmds.append(list(cmd))
        return real_run(cmd, **kwargs)

    monkeypatch.setattr(cns_worktree.subprocess, "run", _spy_run)
    res_clean = cns_worktree.seed_worktree_cow(repo, wt1, ["build_cache"], clone_mode="cow")
    assert res_clean["ok"] is True
    assert res_clean["cow_files"] == 120
    assert res_clean["cow_dir_calls"] == 1
    assert len(cp_cmds) == 1
    if sys.platform == "darwin":
        assert cp_cmds[0][:3] == ["cp", "-cR", "--"]
    else:
        assert cp_cmds[0][:4] == ["cp", "-a", "--reflink=auto", "--"]
    assert (wt1 / "build_cache" / "mod_0" / "f_0.olean").read_text(encoding="utf-8") == "payload-0\n"

    # 2. Dirty directory containing secrets & symlink -> scrubbed ONCE into warm cache, then reused in 1 cp call!
    outside = tmp_path / "outside_secret.txt"
    outside.write_text("TOP_SECRET\n", encoding="utf-8")
    dirty = repo / "pkg_cache"
    (dirty / "lib").mkdir(parents=True)
    for i in range(25):
        (dirty / "lib" / f"m_{i}.js").write_text(f"export const v = {i};\n", encoding="utf-8")
    (dirty / "lib" / ".env").write_text("API_KEY=nope\n", encoding="utf-8")
    (dirty / "lib" / "tls.key").write_text("PRIVKEY\n", encoding="utf-8")
    (dirty / "lib" / "link.txt").symlink_to(outside)

    wc_dir = tmp_path / "custom_warm_cache"
    wt2 = tmp_path / "wt2"
    wt2.mkdir()
    res_d1 = cns_worktree.seed_worktree_cow(
        repo, wt2, ["pkg_cache"], clone_mode="cow", warm_cache_dir=wc_dir
    )
    assert res_d1["ok"] is True
    assert res_d1["warm_cache_builds"] == 1
    assert res_d1["warm_cache_hits"] == 0
    assert res_d1["cow_dir_calls"] == 1
    assert (wt2 / "pkg_cache" / "lib" / "m_0.js").is_file()
    assert not (wt2 / "pkg_cache" / "lib" / ".env").exists()
    assert not (wt2 / "pkg_cache" / "lib" / "tls.key").exists()
    assert not (wt2 / "pkg_cache" / "lib" / "link.txt").exists()
    assert "pkg_cache/lib/.env" in res_d1["blocked_secrets"]
    assert "pkg_cache/lib/tls.key" in res_d1["blocked_secrets"]

    # Second worktree hits warm cache -> EXACTLY 1 recursive cp call!
    cp_cmds.clear()
    wt3 = tmp_path / "wt3"
    wt3.mkdir()
    res_d2 = cns_worktree.seed_worktree_cow(
        repo, wt3, ["pkg_cache"], clone_mode="cow", warm_cache_dir=wc_dir
    )
    assert res_d2["ok"] is True
    assert res_d2["warm_cache_hits"] == 1
    assert res_d2["warm_cache_builds"] == 0
    assert res_d2["cow_dir_calls"] == 1
    assert len(cp_cmds) == 1
    assert (wt3 / "pkg_cache" / "lib" / "m_24.js").read_text(encoding="utf-8") == "export const v = 24;\n"
    assert not (wt3 / "pkg_cache" / "lib" / ".env").exists()

    # Mutating a source file invalidates warm cache digest -> rebuilds cleanly
    (dirty / "lib" / "m_0.js").write_text("export const v = 999;\n", encoding="utf-8")
    wt4 = tmp_path / "wt4"
    wt4.mkdir()
    res_d3 = cns_worktree.seed_worktree_cow(
        repo, wt4, ["pkg_cache"], clone_mode="cow", warm_cache_dir=wc_dir
    )
    assert res_d3["ok"] is True
    assert res_d3["warm_cache_builds"] == 1
    assert (wt4 / "pkg_cache" / "lib" / "m_0.js").read_text(encoding="utf-8") == "export const v = 999;\n"


def test_cow_copy_directory_linux_flags(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src_d = tmp_path / "src_d"
    src_d.mkdir()
    (src_d / "a.txt").write_text("hi\n", encoding="utf-8")
    seen: list[list[str]] = []

    def _fake_run(cmd, **kwargs):
        seen.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 1, "", "Operation not supported")

    monkeypatch.setattr(cns_worktree.sys, "platform", "linux")
    monkeypatch.setattr(cns_worktree.subprocess, "run", _fake_run)

    mode_nofb, ok_nofb = cns_worktree._cow_copy_directory(src_d, tmp_path / "dst1", allow_fallback=False)
    assert (mode_nofb, ok_nofb) == ("failed", False)
    assert seen[-1][:4] == ["cp", "-a", "--reflink=always", "--"]

    mode_fb, ok_fb = cns_worktree._cow_copy_directory(src_d, tmp_path / "dst2", allow_fallback=True)
    assert (mode_fb, ok_fb) == ("fallback", True)
    assert seen[-1][:4] == ["cp", "-a", "--reflink=auto", "--"]
    assert (tmp_path / "dst2" / "a.txt").read_text(encoding="utf-8") == "hi\n"
