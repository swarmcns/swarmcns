"""Tests for EPIC_080_RCP S1-03: privacy-partitioned local FTS5 cross-session finder."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
import time
from typing import Any

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_FW = _ROOT / "framework"
if str(_FW) not in sys.path:
    sys.path.insert(0, str(_FW))

import cns_recall  # noqa: E402
import cns_storage  # noqa: E402


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _make_epic(
    repo: Path,
    rel_dir: str,
    *,
    epic_id: str,
    title: str,
    visibility: str = "public",
    scope_id: str | None = None,
    private: bool = False,
    decisions_text: str = "",
    state_text: str = "",
    extra_body: str = "",
) -> Path:
    ep_dir = repo / rel_dir
    scope_line = f"scope_id: {scope_id}\n" if scope_id else ""
    priv_line = "private: true\n" if private else ""
    _write(
        ep_dir / "EPIC.md",
        f"---\n"
        f"id: {epic_id}\n"
        f"title: \"{title}\"\n"
        f"status: in_progress\n"
        f"visibility: {visibility}\n"
        f"{scope_line}"
        f"{priv_line}"
        f"updated: \"2026-12-30\"\n"
        f"---\n\n"
        f"# {title}\n\n"
        f"{extra_body}\n",
    )
    if decisions_text:
        _write(ep_dir / "_cns" / "DECISIONS.md", decisions_text)
    if state_text:
        _write(ep_dir / "_cns" / "STATE.md", state_text)
    return ep_dir


def _make_card(
    ep_dir: Path,
    card_id: str,
    *,
    title: str,
    status: str = "in_progress",
    agent: str = "worker-a",
    tool: str = "antigravity",
    session_id: str = "",
    owns_paths: list[str] | None = None,
    decisions: list[str] | None = None,
    visibility: str = "public",
    scope_id: str | None = None,
    private: bool = False,
    body: str = "",
    updated: str = "2026-12-30",
) -> Path:
    sid_line = f'claimed_session_id: "{session_id}"\nsession_id: "{session_id}"\n' if session_id else ""
    scope_line = f"scope_id: {scope_id}\n" if scope_id else ""
    priv_line = "private: true\n" if private else ""
    owns_json = json.dumps(owns_paths or [])
    dec_json = json.dumps(decisions or [])
    return _write(
        ep_dir / "_cns" / "work" / f"{card_id}.md",
        f"---\n"
        f"id: {card_id}\n"
        f"title: \"{title}\"\n"
        f"status: {status}\n"
        f"agent: {agent}\n"
        f"session_tool: {tool}\n"
        f"{sid_line}"
        f"visibility: {visibility}\n"
        f"{scope_line}"
        f"{priv_line}"
        f"owns_paths: {owns_json}\n"
        f"decisions: {dec_json}\n"
        f"updated: \"{updated}\"\n"
        f"---\n\n"
        f"{body}\n",
    )


def _seed_rich_repo(repo: Path) -> None:
    # 1. Public OAuth epic + claimed card session
    ep_oauth = _make_epic(
        repo,
        "specs/INCOMPLETE/IN-PROCESS/EPIC_010_OAU",
        epic_id="EPIC_010_OAU",
        title="OAuth Token Refresh Hardening",
        decisions_text="# Decisions\n- D-OAU-01: Adopted rotating refresh tokens with PKCE jitter backoff.\n",
        state_text="# State\nActive work on oauth_refresh.py timeout handling.\n",
    )
    _make_card(
        ep_oauth,
        "S1-01",
        title="Fix OAuth refresh timeout race",
        agent="worker-oauth",
        tool="claude-code",
        session_id="chat-oauth-101",
        owns_paths=["framework/oauth_refresh.py", "tests/test_oauth_refresh.py"],
        decisions=["D-OAU-01"],
        body="Resolved intermittent 401 refresh storm when concurrent tabs expire together.",
        updated="2026-12-30",
    )

    # 2. Public billing/rate-limit epic + presence + ambient merged session
    ep_rate = _make_epic(
        repo,
        "specs/INCOMPLETE/IN-PROCESS/EPIC_020_RTL",
        epic_id="EPIC_020_RTL",
        title="Adaptive Rate Limiter Sliding Window",
        decisions_text="# Decisions\n- D-RTL-02: Rejected fixed-window counters; adopted token bucket with Redis Lua.\n",
    )
    _make_card(
        ep_rate,
        "S1-02",
        title="Implement sliding window limiter",
        agent="worker-rate",
        tool="codex",
        session_id="chat-rate-202",
        owns_paths=["src/ratelimit/bucket.py"],
        decisions=["D-RTL-02"],
        body="Added burst cap telemetry and circuit breaker metrics.",
        updated="2026-12-29",
    )

    # 3. Private epic (local_private)
    ep_priv = _make_epic(
        repo,
        "specs/INCOMPLETE/IN-PROCESS/EPIC_099_PRV",
        epic_id="EPIC_099_PRV",
        title="Confidential Board Valuation Model",
        visibility="local_private",
        private=True,
        decisions_text="# Decisions\n- D-PRV-99: Acquisition target codeword zephyr_nebula_42 stays strictly confidential.\n",
    )
    _make_card(
        ep_priv,
        "S1-01",
        title="Sensitive term sheet projections",
        agent="founder-agent",
        tool="antigravity",
        session_id="chat-secret-999",
        owns_paths=["internal/private/valuation_model.xlsx"],
        visibility="local_private",
        private=True,
        body="Confidential merger pricing zephyr_nebula_42.",
        updated="2026-12-31",
    )

    # 4. Isolated mount-scoped session
    ep_mount = _make_epic(
        repo,
        "specs/INCOMPLETE/IN-PROCESS/EPIC_088_MNT",
        epic_id="EPIC_088_MNT",
        title="Vault Key Rotation Playbook",
        visibility="mount:vault",
        scope_id="mount:vault",
        extra_body="Unique mount token obsidian_vault_777.",
    )
    _make_card(
        ep_mount,
        "S1-01",
        title="Rotate HSM wrapping key",
        session_id="chat-mount-888",
        owns_paths=["vault/rotate.py"],
        visibility="mount:vault",
        scope_id="mount:vault",
        body="HSM rotation procedure obsidian_vault_777.",
    )

    # 5. Private card inside an otherwise public epic (must NOT leak into public epic row!)
    _make_card(
        ep_oauth,
        "S9-PRIV",
        title="Stealth partner SSO NDA details",
        agent="founder-agent",
        session_id="chat-nda-hidden",
        owns_paths=["internal/private/partner_nda.md"],
        visibility="local_private",
        private=True,
        body="Secret codeword cobalt_nda_leak_test inside public epic.",
    )

    # 6. presence.json
    _write(
        repo / ".cns-board" / "presence.json",
        json.dumps(
            {
                "sessions": {
                    "worker-rate@host": {
                        "session_id": "chat-rate-202",
                        "agent": "worker-rate",
                        "tool": "codex",
                        "epic": "EPIC_020_RTL",
                        "card": "S1-02",
                        "branch": "feat/sliding-window",
                        "note": "Tuning burst jitter and redis lua atomicity",
                        "owns_paths": ["src/ratelimit/redis_lua.py"],
                        "last_seen": "2026-12-31T15:00:00Z",
                    },
                    "worker-kanban@host": {
                        "session_id": "chat-kanban-303",
                        "agent": "worker-kanban",
                        "tool": "antigravity",
                        "epic": "EPIC_030_UI",
                        "note": "Fast Kanban skeleton hydration and ETag caching",
                        "owns_paths": ["framework/site_assets/app.js", "framework/cns_site.py"],
                        "last_seen": "2026-12-31T18:00:00Z",
                    },
                    "leak-attempt@host": {
                        "session_id": "chat-pub-mentioning-priv",
                        "agent": "worker-x",
                        "note": "Discussed EPIC_099_PRV rollout path",
                        "owns_paths": ["framework/public_note.py", "internal/private/draft.md"],
                        "last_seen": "2026-12-31T17:00:00Z",
                    },
                }
            }
        ),
    )

    # 7. ambient.json (merges with chat-rate-202 and adds a standalone session)
    _write(
        repo / ".cns-board" / "ambient.json",
        json.dumps(
            {
                "sessions": {
                    "chat-rate-202": {
                        "session_id": "chat-rate-202",
                        "agent": "worker-rate",
                        "tool": "codex",
                        "intent": "Benchmarking token bucket p99 latency under load",
                        "paths": ["src/ratelimit/bench.py"],
                        "last_seen": "2026-12-31T16:30:00Z",
                        "last_seen_ts": 1767198600.0,
                    },
                    "chat-search-404": {
                        "session_id": "chat-search-404",
                        "agent": "worker-search",
                        "tool": "cursor",
                        "intent": "Migrating Postgres trigram index to FTS5",
                        "paths": ["db/migrations/042_fts5.sql"],
                        "last_seen": "2026-12-31T14:00:00Z",
                        "last_seen_ts": 1767189600.0,
                    },
                },
                "leases": {
                    "chat-rate-202": {
                        "session_id": "chat-rate-202",
                        "paths": ["src/ratelimit/lease_guard.py"],
                    }
                },
            }
        ),
    )

    # 8. messages.jsonl (public thread + secret-bearing message + private epic handoff)
    msgs = [
        {
            "id": "M-1",
            "thread_id": "oauth-debug-thread",
            "from": "verifier-neon",
            "to_epic": "EPIC_010_OAU",
            "subject": "OAuth PKCE verifier mismatch solved",
            "body": "Verified redirect URI encoding fix; remember not to commit api_key=" + "sk-" + "testSecret" + "Key1234567890abcdef",
            "paths": ["framework/oauth_callback.py"],
            "ts": "2026-12-31T12:00:00Z",
        },
        {
            "id": "M-2",
            "session_id": "chat-kanban-303",
            "from": "worker-kanban",
            "to_epic": "EPIC_030_UI",
            "subject": "Kanban ETag verified",
            "body": "304 responses confirmed with Bearer supersecret_jwt_token_value_123456",
            "ts": "2026-12-31T18:10:00Z",
        },
        {
            "id": "M-3",
            "thread_id": "priv-handoff",
            "from": "founder-agent",
            "to_epic": "EPIC_099_PRV",
            "subject": "Private valuation update",
            "body": "Updated zephyr_nebula_42 board deck model.",
            "ts": "2026-12-31T19:00:00Z",
        },
    ]
    _write(
        repo / ".cns-board" / "messages.jsonl",
        "\n".join(json.dumps(m) for m in msgs) + "\n",
    )

    # 9. Optional .cns-local/ session metadata (always local_private)
    _write(
        repo / ".cns-local" / "sessions" / "founder_notes.json",
        json.dumps(
            {
                "session_id": "local-founder-555",
                "title": "Off-record Compensation Review",
                "agent": "chief-of-staff",
                "tool": "antigravity",
                "summary": "Discussed bonus pool allocation quantum_emerald_88 and password=UltraSecretPassword!99",
                "paths": [".cns-local/sessions/founder_notes.json"],
                "updated_at": "2026-12-31T19:30:00Z",
            }
        ),
    )


def test_session_fts_tables_created_and_0600_perms(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _seed_rich_repo(repo)

    res = cns_recall.find_sessions(repo, "oauth", rebuild=True)
    assert res["mode"] == "fts5"
    assert res["total_matches"] >= 1

    db_path = cns_recall.recall_index_path(repo)
    assert db_path.is_file()
    if os.name == "posix":
        mode = stat.S_IMODE(db_path.stat().st_mode)
        assert mode == 0o600

    # Schema version invariance: recall v2 and card_index v4 are untouched
    assert cns_recall.SCHEMA_VERSION == 2
    assert cns_recall.CARD_INDEX_SCHEMA_VERSION == "4"
    assert cns_recall.SESSION_INDEX_SCHEMA_VERSION == "1"

    conn = sqlite3.connect(str(db_path))
    try:
        objs = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert {"session_records", "session_fts_public", "session_fts_private", "session_index_meta"}.issubset(objs)
        cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(session_records)").fetchall()}
        for expected in (
            "session_id", "title", "agent", "tool", "epic_id", "workstream",
            "scope_id", "visibility", "updated_at", "updated_epoch",
            "touched_paths_json", "summary_snippet", "source",
        ):
            assert expected in cols
    finally:
        conn.close()


def test_multi_session_disambiguation_topic_path_epic_decision(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _seed_rich_repo(repo)

    # Natural-language question: "which chat did I fix OAuth timeout in?"
    r_oauth = cns_recall.find_sessions(repo, "which chat did I fix OAuth timeout in?")
    assert r_oauth["matches"]
    top_ids = [m["session_id"] for m in r_oauth["matches"][:3]]
    assert "chat-oauth-101" in top_ids
    assert "chat-rate-202" not in top_ids
    assert "chat-search-404" not in top_ids

    # File path lookup
    r_path = cns_recall.find_sessions(repo, "042_fts5.sql")
    assert r_path["matches"][0]["session_id"] == "chat-search-404"
    assert "db/migrations/042_fts5.sql" in r_path["matches"][0]["touched_paths"]

    # Epic ID lookup
    r_epic = cns_recall.find_sessions(repo, "EPIC_020_RTL")
    epic_sids = {m["session_id"] for m in r_epic["matches"]}
    assert "epic:EPIC_020_RTL" in epic_sids
    assert "chat-rate-202" in epic_sids

    # Decision lookup (rejected/adopted rationale)
    r_dec = cns_recall.find_sessions(repo, "PKCE jitter backoff")
    assert r_dec["matches"]
    assert any(m["epic_id"] == "EPIC_010_OAU" for m in r_dec["matches"])

    # Merged session retains combined paths & sources from card + presence + ambient
    merged = next(m for m in r_epic["matches"] if m["session_id"] == "chat-rate-202")
    assert "src/ratelimit/bucket.py" in merged["touched_paths"]
    assert "src/ratelimit/redis_lua.py" in merged["touched_paths"]
    assert "src/ratelimit/bench.py" in merged["touched_paths"]
    assert "src/ratelimit/lease_guard.py" in merged["touched_paths"]
    for src in ("card", "presence", "ambient"):
        assert src in merged["source"]

    # Board thread lookup
    r_board = cns_recall.find_sessions(repo, "kanban ETag 304")
    assert r_board["matches"]
    assert r_board["matches"][0]["session_id"] == "chat-kanban-303"


def test_strict_priv06_and_viewer_context_isolation(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _seed_rich_repo(repo)
    cns_recall.find_sessions(repo, "oauth", rebuild=True)

    # Full owner viewer sees public + local_private (still NOT mount:vault!)
    owner = cns_storage.ViewerContext.create(
        "owner",
        visible={cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE, cns_storage.SCOPE_LOCAL_PRIVATE},
    )
    r_owner_priv = cns_recall.find_sessions(repo, "zephyr_nebula_42", viewer=owner)
    assert r_owner_priv["matches"]
    assert any(m["epic_id"] == "EPIC_099_PRV" for m in r_owner_priv["matches"])

    r_owner_local = cns_recall.find_sessions(repo, "quantum_emerald_88", viewer=owner)
    assert r_owner_local["matches"]
    assert r_owner_local["matches"][0]["session_id"] == "local-founder-555"

    # Owner without mount:vault clearance MUST NOT see mount:vault session
    r_owner_mount = cns_recall.find_sessions(repo, "obsidian_vault_777", viewer=owner)
    assert r_owner_mount["matches"] == []

    # Viewer WITH mount:vault + local_private CAN see mount:vault
    vault_viewer = cns_storage.ViewerContext.create(
        "vault-admin",
        visible={cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_LOCAL_PRIVATE, "mount:vault"},
    )
    r_vault = cns_recall.find_sessions(repo, "obsidian_vault_777", viewer=vault_viewer)
    assert r_vault["matches"]
    assert any(m["scope_id"] == "mount:vault" for m in r_vault["matches"])

    # exclude_private=True MUST return zero private rows and smaller visible count (zero oracle)
    r_pub_all = cns_recall.find_sessions(repo, "", exclude_private=True, limit=50)
    r_full_all = cns_recall.find_sessions(repo, "", viewer=owner, limit=50)
    assert r_pub_all["indexed_sessions"] < r_full_all["indexed_sessions"]
    for tok in ("zephyr_nebula_42", "quantum_emerald_88", "obsidian_vault_777", "cobalt_nda_leak_test", "EPIC_099_PRV"):
        r_leak = cns_recall.find_sessions(repo, tok, exclude_private=True)
        assert r_leak["matches"] == [], f"leaked private token {tok!r}"

    # Verify DB partition directly: NONE of the private tokens/paths appear in session_fts_public
    conn = sqlite3.connect(str(cns_recall.recall_index_path(repo)))
    try:
        pub_dump = " ".join(
            f"{r[0]} {r[1]} {r[2]} {r[3]}"
            for r in conn.execute("SELECT session_id, title, body, tokens_meta FROM session_fts_public").fetchall()
        )
        for forbidden in (
            "zephyr_nebula_42",
            "quantum_emerald_88",
            "obsidian_vault_777",
            "cobalt_nda_leak_test",
            "internal/private/",
            ".cns-local/",
            "EPIC_099_PRV",
            "chat-pub-mentioning-priv",
        ):
            assert forbidden not in pub_dump, f"private content {forbidden!r} leaked into session_fts_public"

        # Verify session_fts_private is NEVER queried when exclude_private=True or viewer is public-only
        for label, kw in (
            ("exclude_private", {"exclude_private": True}),
            ("public_only_viewer", {"viewer": cns_storage.ViewerContext.create("guest", visible={cns_storage.SCOPE_PUBLIC})}),
        ):
            seen_sql: list[str] = []
            orig_connect = sqlite3.connect

            def _traced_connect(*args: Any, **kwargs: Any) -> sqlite3.Connection:
                c = orig_connect(*args, **kwargs)
                c.set_trace_callback(seen_sql.append)
                return c

            mp = pytest.MonkeyPatch()
            mp.setattr(sqlite3, "connect", _traced_connect)
            try:
                res_traced = cns_recall.find_sessions(repo, "oauth", **kw)
            finally:
                mp.undo()
            assert res_traced["matches"], f"{label} should still match public oauth session"
            assert not any("session_fts_private" in s for s in seen_sql), (
                f"{label} queried session_fts_private: {seen_sql}"
            )

        # Viewer with repo_private (no local_private) CAN query repo_private, never local_private/mount:vault
        team_viewer = cns_storage.ViewerContext.create(
            "team",
            visible={cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE},
        )
        assert cns_recall.find_sessions(repo, "zephyr_nebula_42", viewer=team_viewer)["matches"] == []
        assert cns_recall.find_sessions(repo, "obsidian_vault_777", viewer=team_viewer)["matches"] == []
    finally:
        conn.close()


def test_secret_scrubbing_across_all_partitions(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _seed_rich_repo(repo)
    cns_recall.find_sessions(repo, "oauth", rebuild=True)

    conn = sqlite3.connect(str(cns_recall.recall_index_path(repo)))
    try:
        all_rows = []
        for tbl in ("session_fts_public", "session_fts_private"):
            all_rows.extend(conn.execute(f"SELECT title, body, tokens_meta FROM {tbl}").fetchall())
        all_rows.extend(
            conn.execute("SELECT title, summary_snippet, touched_paths_json FROM session_records").fetchall()
        )
        blob = "\n".join(str(x) for row in all_rows for x in row)
        for raw_secret in (
            "sk-" + "testSecret" + "Key1234567890abcdef",
            "supersecret_" + "jwt_token_value_123456",
            "UltraSecret" + "Password!99",
        ):
            assert raw_secret not in blob
        assert "[REDACTED_SECRET]" in blob
    finally:
        conn.close()


def test_index_sessions_include_private_false_and_like_fallback(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _seed_rich_repo(repo)

    # Direct index_sessions_for_recall(..., include_private=False) leaves session_fts_private empty
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    try:
        stats = cns_recall.index_sessions_for_recall(repo, conn, include_private=False)
        assert stats["public_sessions"] >= 3
        assert stats["private_sessions"] == 0
        assert conn.execute("SELECT COUNT(*) FROM session_fts_private").fetchone()[0] == 0

        # LIKE fallback path works cleanly without FTS5
        stats_like = cns_recall.index_sessions_for_recall(repo, conn, include_private=True, force_like=True)
        assert stats_like["mode"] == "like"
        owner = cns_storage.ViewerContext.create(
            "owner",
            visible={cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_LOCAL_PRIVATE},
        )
        matches, _total = cns_recall._query_session_tables(
            conn,
            query="PKCE jitter",
            limit=5,
            eff_viewer=owner,
            allow_private_fts=True,
            fts_mode="like",
        )
        assert matches
        assert any(m["epic_id"] == "EPIC_010_OAU" for m in matches)
    finally:
        conn.close()


def test_build_or_refresh_recall_index_populates_sessions(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _seed_rich_repo(repo)
    summary = cns_recall.build_or_refresh_recall_index(repo)
    assert summary["schema_version"] == 2

    conn = sqlite3.connect(str(cns_recall.recall_index_path(repo)))
    try:
        pub_n = conn.execute("SELECT COUNT(*) FROM session_fts_public").fetchone()[0]
        priv_n = conn.execute("SELECT COUNT(*) FROM session_fts_private").fetchone()[0]
        assert pub_n >= 3
        assert priv_n >= 3
    finally:
        conn.close()


def test_warm_query_latency_under_50ms(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _seed_rich_repo(repo)
    # Cold build first
    cns_recall.find_sessions(repo, "oauth", rebuild=True)

    # Warm queries should hit mode=ro FTS5 well below 50ms
    timings: list[float] = []
    for _ in range(5):
        t0 = time.perf_counter()
        res = cns_recall.find_sessions(repo, "oauth timeout PKCE")
        timings.append((time.perf_counter() - t0) * 1000.0)
        assert res["matches"]
    assert min(timings) < 50.0, f"expected <50ms warm FTS5 lookup, got timings={timings}"


def test_cli_helpers_format_register_and_cmd(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = tmp_path / "repo"
    _seed_rich_repo(repo)

    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd")
    cns_recall.register_find_session_subparser(sub)

    args = parser.parse_args(["find-session", "oauth timeout", "--repo", str(repo), "--limit", "5"])
    rc = cns_recall.cmd_find_session(args)
    assert rc == 0
    out = capsys.readouterr().out
    assert "cns find-session:" in out
    assert "chat-oauth-101" in out

    args_json = parser.parse_args(["find-session", "zephyr_nebula_42", "--repo", str(repo), "--exclude-private", "--json"])
    rc2 = cns_recall.cmd_find_session(args_json)
    assert rc2 == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["matches"] == []
    assert payload["exclude_private"] is True


def test_p0_cns_epic_md_private_discovery_and_case_insensitive_ids(tmp_path: Path) -> None:
    repo = tmp_path / "repo_p0"
    _write(
        repo / ".cns-local" / "cns_local_streams.yaml",
        "streams:\n"
        "  - id: corp_private\n"
        "    path: internal/streams/secret_ops\n"
        "    visibility: local_private\n",
    )
    # 1. Privacy declared ONLY in _cns/EPIC.md (no root EPIC.md)
    _write(
        repo / "specs" / "EPIC_077_HID" / "_cns" / "EPIC.md",
        "---\nid: EPIC_077_HID\ntitle: Hidden CNS Meta Epic\nvisibility: local_private\n---\n"
        "Secret codeword amethyst_hidden_77.\n",
    )
    # 2. Non-EPIC_\d+ directory names under internal/private, .cns-local/private, and streams.yaml
    _write(
        repo / "internal" / "private" / "acme-deal" / "_cns" / "EPIC.md",
        "---\nid: ACME_DEAL_X\ntitle: ACME Private Deal\n---\nSecret codeword emerald_deal_88.\n",
    )
    _write(
        repo / ".cns-local" / "private" / "founder-plan" / "_cns" / "EPIC.md",
        "---\nid: FOUNDER_PLAN_Y\ntitle: Founder Plan\n---\nSecret codeword topaz_plan_99.\n",
    )
    _write(
        repo / "internal" / "streams" / "secret_ops" / "ops-track" / "_cns" / "EPIC.md",
        "---\nid: OPS_STREAM_Z\ntitle: Private Stream Ops\n---\nSecret codeword ruby_ops_11.\n",
    )
    # 3. Public presence message referencing hidden epic ID with mixed/lowercase casing
    _write(
        repo / ".cns-board" / "presence.json",
        json.dumps(
            {
                "sessions": {
                    "s-leak": {
                        "session_id": "s-leak-case",
                        "epic": "epic_077_hid",
                        "note": "Discussed acme_deal_x timeline",
                        "last_seen": "2026-12-31T18:00:00Z",
                    }
                }
            }
        ),
    )

    cns_recall.find_sessions(repo, "", rebuild=True)
    pub = cns_recall.find_sessions(repo, "", exclude_private=True, limit=50)
    assert pub["ok"] is True
    assert pub["matches"] == []
    for tok in ("amethyst_hidden_77", "emerald_deal_88", "topaz_plan_99", "ruby_ops_11", "s-leak-case"):
        assert cns_recall.find_sessions(repo, tok, exclude_private=True)["matches"] == []

    owner = cns_storage.ViewerContext.create(
        "owner",
        visible={cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_LOCAL_PRIVATE},
    )
    for tok in ("amethyst_hidden_77", "emerald_deal_88", "topaz_plan_99", "ruby_ops_11"):
        assert cns_recall.find_sessions(repo, tok, viewer=owner)["matches"], f"owner missing {tok}"


def test_p1_repo_private_and_custom_mount_idf_isolation(tmp_path: Path) -> None:
    repo = tmp_path / "repo_scopes"
    _make_epic(
        repo,
        "specs/EPIC_001_PUB",
        epic_id="EPIC_001_PUB",
        title="Public Docs",
        extra_body="Shared keyword phoenix.",
    )
    _make_epic(
        repo,
        "specs/EPIC_002_TEAM",
        epic_id="EPIC_002_TEAM",
        title="Internal Team Runbook",
        visibility="repo_private",
        scope_id="repo_private",
        extra_body="Shared keyword phoenix team_only_marker.",
    )
    _make_epic(
        repo,
        "specs/EPIC_003_VAULT",
        epic_id="EPIC_003_VAULT",
        title="Vault Scope Alpha",
        visibility="mount:vault",
        scope_id="mount:vault",
        extra_body="Shared keyword phoenix rare_vault_tok.",
    )
    for i in range(6):
        _make_epic(
            repo,
            f"specs/EPIC_04{i}_OTH",
            epic_id=f"EPIC_04{i}_OTH",
            title=f"Other Mount Doc {i}",
            visibility="mount:other",
            scope_id="mount:other",
            extra_body="Shared keyword phoenix rare_vault_tok other_secret_tok.",
        )

    cns_recall.find_sessions(repo, "", rebuild=True)

    # repo_private-only viewer (no local_private) sees public + repo_private, never mount:*
    team = cns_storage.ViewerContext.create("team", visible={cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE})
    res_team = cns_recall.find_sessions(repo, "team_only_marker", viewer=team)
    assert res_team["ok"] is True
    assert any(m["epic_id"] == "EPIC_002_TEAM" for m in res_team["matches"])
    assert cns_recall.find_sessions(repo, "rare_vault_tok", viewer=team)["matches"] == []

    # mount:vault viewer scores identically regardless of mount:other docs (no BM25 IDF leak)
    vault_v = cns_storage.ViewerContext.create("v", visible={"mount:vault"})
    res_v1 = cns_recall.find_sessions(repo, "rare_vault_tok", viewer=vault_v)
    assert len(res_v1["matches"]) == 1
    score_1 = res_v1["matches"][0]["score"]
    assert res_v1["matches"][0]["scope_id"] == "mount:vault"

    # Add 20 more mount:other docs containing rare_vault_tok -> mount:vault score MUST NOT change
    for i in range(20):
        _make_epic(
            repo,
            f"specs/EPIC_06{i:02d}_OTH",
            epic_id=f"EPIC_06{i:02d}_OTH",
            title=f"Extra Other {i}",
            visibility="mount:other",
            scope_id="mount:other",
            extra_body="rare_vault_tok other_only_spam",
        )
    cns_recall.find_sessions(repo, "", rebuild=True)
    res_v2 = cns_recall.find_sessions(repo, "rare_vault_tok", viewer=vault_v)
    assert len(res_v2["matches"]) == 1
    assert res_v2["matches"][0]["score"] == score_1


def test_p2_dict_decision_ledger_readonly_epic_filter_scopes_limit_and_provider_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo_p2"
    _seed_rich_repo(repo)
    # dict-shaped decision_ledger.json (must be indexed!)
    _write(
        repo / ".cns-local" / "decision_ledger.json",
        json.dumps(
            {
                "decisions": {
                    "DEC-DICT-1": {
                        "id": "DEC-DICT-1",
                        "title": "Approved zircon_ledger_dict_marker rollout",
                    }
                }
            }
        ),
    )

    # readonly=True on a repo WITHOUT .cns-local/recall_index.sqlite must NOT create it
    db_path = cns_recall.recall_index_path(repo)
    assert not db_path.exists()
    ro_res = cns_recall.find_sessions(repo, "zircon_ledger_dict_marker", readonly=True)
    assert ro_res["ok"] is True
    assert ro_res["readonly"] is True
    assert ro_res["matches"]
    assert not db_path.exists()

    # Provider caching: StoreRegistry.for_repo called at most ONCE per index_sessions_for_recall()
    calls: list[str] = []
    orig_for_repo = cns_storage.StoreRegistry.for_repo

    @classmethod  # type: ignore[misc]
    def _counting_for_repo(cls: Any, r: Any, *a: Any, **kw: Any) -> Any:
        calls.append(str(r))
        return orig_for_repo.__func__(cls, r, *a, **kw)

    monkeypatch.setattr(cns_storage.StoreRegistry, "for_repo", _counting_for_repo)
    mem = sqlite3.connect(":memory:")
    mem.row_factory = sqlite3.Row
    try:
        cns_recall.index_sessions_for_recall(repo, mem, include_private=True)
    finally:
        mem.close()
    assert len(calls) == 1, f"expected StoreRegistry.for_repo called once, got {len(calls)}"
    monkeypatch.undo()

    # epic_filter scopes matches & count strictly to one epic
    ef_res = cns_recall.find_sessions(repo, "", epic_filter="EPIC_020_RTL")
    assert ef_res["ok"] is True
    assert ef_res["matches"]
    assert all(m["epic_id"] == "EPIC_020_RTL" for m in ef_res["matches"])

    # CLI --scopes and --limit <= 0 rejection
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd")
    cns_recall.register_find_session_subparser(sub)

    bad_args = parser.parse_args(["find-session", "oauth", "--repo", str(repo), "--limit", "0"])
    assert cns_recall.cmd_find_session(bad_args) == 1
    bad_err = capsys.readouterr().err.lower()
    assert "positive" in bad_err or "limit" in bad_err

    sc_args = parser.parse_args(["find-session", "obsidian_vault_777", "--repo", str(repo), "--scopes", "mount:vault", "--json"])
    assert cns_recall.cmd_find_session(sc_args) == 0
    sc_out = json.loads(capsys.readouterr().out)
    assert sc_out["ok"] is True
    assert sc_out["matches"] and all(m["scope_id"] == "mount:vault" for m in sc_out["matches"])
