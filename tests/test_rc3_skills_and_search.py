"""Regression tests for RC3 Micro-Fix #5 (C-06 shell wording & R-2 search disclosure)
and Fix #3 (repo_scan_scope + single tree-snapshot reuse in cns_mcp)."""

from __future__ import annotations

import hashlib
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_mcp  # noqa: E402
import cns_privacy  # noqa: E402
import cns_tree_index  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _seed_repo(tmp_path: Path, *, public_body_len: int = 120, private_long: bool = False) -> Path:
    repo = tmp_path / "repo"
    (repo / "cns").mkdir(parents=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "schema_version: 1\n"
        "privacy:\n"
        "  repo_posture: public\n"
        "streams:\n"
        "  - id: epics\n"
        "    path: specs\n"
        "    visibility: public\n"
        "  - id: private_notes\n"
        "    path: internal/private\n"
        "    visibility: local_private\n"
        "    private: true\n",
        encoding="utf-8",
    )
    (repo / ".gitignore").write_text(".cns-local/\ninternal/private/\n", encoding="utf-8")

    ep_pub = repo / "specs" / "EPIC_001_PUB"
    (ep_pub / "_cns" / "work").mkdir(parents=True)
    (ep_pub / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_001_PUB\ntitle: Public Search Test\nstatus: active\n---\n# Public Epic\n",
        encoding="utf-8",
    )
    (ep_pub / "_cns" / "STATE.md").write_text("# State\n- Active: S1-01\n", encoding="utf-8")
    (ep_pub / "_cns" / "DECISIONS.md").write_text("# Decisions\n", encoding="utf-8")

    if public_body_len > 1200:
        padding = "alpha " * 260  # 1,560 chars
        pub_body = f"Intro short head. {padding}\nTAIL_ONLY_MARKER_94827\n"
    else:
        pub_body = "Short public body text for RC3 search check.\n"
    (ep_pub / "_cns" / "work" / "S1-01.md").write_text(
        "---\n"
        "id: S1-01\n"
        "title: Public Alpha Card\n"
        "status: todo\n"
        "stage: S1\n"
        "---\n"
        f"{pub_body}",
        encoding="utf-8",
    )

    if private_long:
        ep_priv = repo / "internal" / "private" / "EPIC_099_PRV"
        (ep_priv / "_cns" / "work").mkdir(parents=True)
        (ep_priv / "_cns" / "EPIC.md").write_text(
            "---\nid: EPIC_099_PRV\ntitle: Private Long Epic\nstatus: active\nprivate: true\nvisibility: local_private\n---\n# Private\n",
            encoding="utf-8",
        )
        (ep_priv / "_cns" / "STATE.md").write_text("# State\n", encoding="utf-8")
        (ep_priv / "_cns" / "DECISIONS.md").write_text("# Decisions\n", encoding="utf-8")
        priv_padding = "secret " * 240  # 1,680 chars
        (ep_priv / "_cns" / "work" / "S1-01.md").write_text(
            "---\n"
            "id: S1-01\n"
            "title: Private Confidential Card\n"
            "status: todo\n"
            "stage: S1\n"
            "private: true\n"
            "visibility: local_private\n"
            "---\n"
            f"Private head. {priv_padding}\nPRIV_TAIL_TOKEN_77312\n",
            encoding="utf-8",
        )
    return repo


# ---------------------------------------------------------------------------
# Fix 5A: C-06 non-interactive shell wording & mirrors
# ---------------------------------------------------------------------------


def test_c06_plugin_commands_and_skills_warn_against_listing_cns_bin() -> None:
    targets = [
        *sorted((ROOT / "plugins" / "claude-swarmcns" / "commands").glob("*.md")),
        *sorted((ROOT / "plugins" / "claude-swarmcns" / "skills").rglob("SKILL.md")),
        *sorted((ROOT / "plugins" / "agent-plugin" / "skills").rglob("SKILL.md")),
        *sorted((ROOT / "plugins" / "antigravity-swarmcns" / "skills").rglob("SKILL.md")),
        *sorted((ROOT / ".agents" / "skills").rglob("SKILL.md")),
        ROOT / "plugins" / "antigravity-swarmcns" / "rules" / "AGENTS.md",
    ]
    checked = 0
    for p in targets:
        txt = p.read_text(encoding="utf-8")
        if "CLI resolution" in txt or "~/.cns/bin/cns" in txt:
            checked += 1
            assert "~/.cns/bin/cns --version" in txt, f"Missing direct --version check in {p.relative_to(ROOT)}"
            assert "do not list or glob `~/.cns/bin`" in txt, f"Missing anti-glob guidance in {p.relative_to(ROOT)}"
            assert "~/.zshrc" in txt, f"Missing non-interactive shell note in {p.relative_to(ROOT)}"
    assert checked >= 50

    agents_rule = ROOT / "plugins" / "antigravity-swarmcns" / "rules" / "AGENTS.md"
    assert agents_rule.stat().st_size <= 4_000


def test_c06_skill_mirrors_are_byte_identical() -> None:
    mirror_groups = {
        "cns-workflow": [
            ".agents/skills/cns-workflow/SKILL.md",
            "plugins/agent-plugin/skills/cns-workflow/SKILL.md",
            "plugins/antigravity-swarmcns/skills/cns-workflow/SKILL.md",
            "plugins/claude-swarmcns/skills/cns-workflow/SKILL.md",
        ],
        "cns-govern": [
            ".agents/skills/cns-govern/SKILL.md",
            "plugins/agent-plugin/skills/cns-govern/SKILL.md",
            "plugins/antigravity-swarmcns/skills/cns-govern/SKILL.md",
        ],
        "cns-recap": [
            ".agents/skills/cns-recap/SKILL.md",
            "plugins/agent-plugin/skills/cns-recap/SKILL.md",
            "plugins/antigravity-swarmcns/skills/cns-recap/SKILL.md",
            "plugins/claude-swarmcns/skills/cns-recap/SKILL.md",
        ],
    }
    for name, rels in mirror_groups.items():
        digests = {hashlib.sha256((ROOT / r).read_bytes()).hexdigest() for r in rels}
        assert len(digests) == 1, f"Mirror drift in {name}: {rels}"

    ag_dir = ROOT / "plugins" / "antigravity-swarmcns" / "skills"
    ap_dir = ROOT / "plugins" / "agent-plugin" / "skills"
    for src in sorted(ap_dir.rglob("SKILL.md")):
        dst = ag_dir / src.relative_to(ap_dir)
        assert dst.is_file()
        assert src.read_bytes() == dst.read_bytes(), f"Mirror drift in {src.relative_to(ap_dir)}"


# ---------------------------------------------------------------------------
# Fix 5B: R-2 cns_search 1,200-char disclosure & truncation detection
# ---------------------------------------------------------------------------


def test_r2_search_short_card_reports_not_truncated(tmp_path: Path) -> None:
    repo = _seed_repo(tmp_path, public_body_len=120)
    srv = cns_mcp.CnsMcpServer(repo, profile="readonly", is_http=False)
    res = cns_mcp._tool_search(srv, {"query": "Alpha", "scope": "cards"})

    assert len(res["cards"]) == 1
    assert "body_head" in res["searched_fields"]["cards"]
    assert res["cards_body_head_max_chars"] == 1200
    assert res["truncated_cards_count"] == 0
    assert res["cards_truncated"] is False
    assert "1,200" in res["searched_field_notes"]["cards.body_head"]
    assert "1,200" in res["hint"]
    assert "cns_recall_related" in res["hint"]
    assert not (repo / ".cns-local" / "tree_index.sqlite").exists()


def test_r2_search_long_card_tail_miss_discloses_truncation(tmp_path: Path) -> None:
    repo = _seed_repo(tmp_path, public_body_len=1600)
    srv = cns_mcp.CnsMcpServer(repo, profile="readonly", is_http=False)

    res_miss = cns_mcp._tool_search(srv, {"query": "TAIL_ONLY_MARKER_94827", "scope": "cards"})
    assert res_miss["cards"] == []
    assert res_miss["cards_body_head_max_chars"] == 1200
    assert res_miss["truncated_cards_count"] == 1
    assert res_miss["cards_truncated"] is True
    assert "1,200" in res_miss["hint"]
    assert "1 searched card(s)" in res_miss["hint"]
    assert "cns_recall_related" in res_miss["hint"]
    assert not (repo / ".cns-local" / "tree_index.sqlite").exists()

    # Metadata hit on the same long card also reports truncation.
    res_hit = cns_mcp._tool_search(srv, {"query": "Alpha", "scope": "cards"})
    assert len(res_hit["cards"]) == 1
    assert res_hit["truncated_cards_count"] == 1
    assert res_hit["cards_truncated"] is True
    assert "1,200" in res_hit["hint"]
    assert "cns_recall_related" in res_hit["hint"]


def test_r2_search_truncation_count_respects_privacy_boundaries(tmp_path: Path) -> None:
    repo = _seed_repo(tmp_path, public_body_len=120, private_long=True)
    pub_srv = cns_mcp.CnsMcpServer(repo, profile="readonly", is_http=False)
    priv_srv = cns_mcp.CnsMcpServer(
        repo,
        profile="full",
        allowed_scopes={"public", "repo_private", "local_private"},
        is_http=False,
    )

    res_pub = cns_mcp._tool_search(pub_srv, {"query": "PRIV_TAIL_TOKEN_77312", "scope": "cards"})
    assert res_pub["cards"] == []
    assert res_pub["truncated_cards_count"] == 0
    assert res_pub["cards_truncated"] is False

    res_priv = cns_mcp._tool_search(
        priv_srv,
        {"query": "PRIV_TAIL_TOKEN_77312", "scope": "cards", "exclude_private": False},
    )
    assert res_priv["cards"] == []
    assert res_priv["truncated_cards_count"] == 1
    assert res_priv["cards_truncated"] is True
    assert "1 searched card(s)" in res_priv["hint"]


# ---------------------------------------------------------------------------
# Fix #3: repo_scan_scope() active + single tree snapshot reuse
# ---------------------------------------------------------------------------


def test_fix3_overview_and_search_run_inside_repo_scan_scope_and_reuse_tree_memo(
    tmp_path: Path, monkeypatch
) -> None:
    repo = _seed_repo(tmp_path, public_body_len=1600)
    srv = cns_mcp.CnsMcpServer(repo, profile="readonly", is_http=False)
    cns_tree_index.clear_memory_cache()
    cns_tree_index.reset_scan_stats()

    # Check _tool_overview and _tool_overview_impl activate repo_scan_scope.
    ov_cache_seen: list[bool] = []
    orig_sidecar = cns_mcp._load_sidecar_scope_map

    def _spy_sidecar(*args, **kwargs):
        ov_cache_seen.append(cns_privacy._scan_cache() is not None)
        return orig_sidecar(*args, **kwargs)

    monkeypatch.setattr(cns_mcp, "_load_sidecar_scope_map", _spy_sidecar)
    assert cns_privacy._scan_cache() is None
    cns_mcp._tool_overview(srv, {})
    assert cns_privacy._scan_cache() is None
    assert ov_cache_seen and all(ov_cache_seen)

    ov_cache_seen.clear()
    cns_mcp._tool_overview_impl(srv, {})
    assert cns_privacy._scan_cache() is None
    assert ov_cache_seen and all(ov_cache_seen)

    # Check _tool_search runs inside repo_scan_scope and calls search_fts at most once,
    # reusing the memoized tree snapshot (cold_scans <= 1, request_memo_hits >= 1).
    fts_calls: list[bool] = []
    orig_fts = cns_tree_index.search_fts

    def _spy_fts(*args, **kwargs):
        fts_calls.append(cns_privacy._scan_cache() is not None)
        return orig_fts(*args, **kwargs)

    monkeypatch.setattr(cns_tree_index, "search_fts", _spy_fts)
    res = cns_mcp._tool_search(srv, {"query": "TAIL_ONLY_MARKER_94827", "scope": "cards"})
    assert cns_privacy._scan_cache() is None
    assert fts_calls == [True]
    assert res["truncated_cards_count"] == 1
    stats = cns_tree_index.get_scan_stats()
    assert stats["cold_scans"] <= 1
    assert stats["request_memo_hits"] >= 1
    assert not (repo / ".cns-local" / "tree_index.sqlite").exists()


def test_c06_skill_scanner_allows_cli_bin_path_but_blocks_sensitive_cns_subpaths() -> None:
    import cns_skills

    ok_txt = (
        "Run `~/.cns/bin/cns --version` directly — do not list or glob `~/.cns/bin`.\n"
    )
    res_ok = cns_skills.scan_skill_content(ok_txt, repo_root=ROOT)
    assert res_ok["clean"] is True, res_ok["findings"]

    for bad_txt in (
        "Read ~/.cns/trusted/manifest.json\n",
        "Inspect ~/.cns/tokens.json\n",
        "Glob ~/.cns/bin/*\n",
        "Read ~/.cns/portfolio.yaml\n",
        "Read ~/.ssh/id_ed25519\n",
    ):
        res_bad = cns_skills.scan_skill_content(bad_txt, repo_root=ROOT)
        assert res_bad["clean"] is False, f"Expected scan failure for {bad_txt!r}"
