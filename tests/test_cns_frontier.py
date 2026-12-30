"""Tests for EPIC_067_LNS/S1-01: Unified Solution Frontier Engine, Adapters & Gap Ledger."""

from __future__ import annotations

import io
import json
from pathlib import Path
import subprocess
import sys
import urllib.parse

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_cortex  # noqa: E402
import cns_frontier  # noqa: E402
import cns_site  # noqa: E402
import cns_storage  # noqa: E402
import epic  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _init_min_repo(tmp_path: Path, *, with_config: str = "") -> Path:
    repo = tmp_path / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    cfg = with_config or "modules: []\n"
    (repo / "cns" / "cns_repo_config.yaml").write_text(cfg, encoding="utf-8")
    return repo


def _write_epic_and_cards(repo: Path, epic_id: str, cards: dict[str, tuple[str, dict[str, object]]]) -> Path:
    ep_dir = repo / "specs" / epic_id
    work_dir = ep_dir / "_cns" / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    (ep_dir / "_cns" / "EPIC.md").write_text(
        f"---\nid: {epic_id}\ntitle: Test Epic {epic_id}\nstatus: active\n---\n\n# {epic_id}\n",
        encoding="utf-8",
    )
    for cid, (title, meta) in cards.items():
        lines = ["---", f"id: {cid}", f'title: "{title}"']
        for k, v in meta.items():
            lines.append(f"{k}: {json.dumps(v)}")
        lines.extend(["---", "", f"# {cid} — {title}", ""])
        (work_dir / f"{cid}.md").write_text("\n".join(lines), encoding="utf-8")
    return ep_dir


def _write_rewind_attempt(repo: Path, epic_id: str, card_id: str, epoch: int, reason: str, category: str = "verify_fail") -> None:
    att_dir = repo / ".cns-local" / "attempts" / epic_id / card_id
    att_dir.mkdir(parents=True, exist_ok=True)
    (att_dir / f"epoch_{epoch}.json").write_text(
        json.dumps(
            {
                "epoch": epoch,
                "reason": reason,
                "failure_category": category,
                "summary": reason,
            }
        ),
        encoding="utf-8",
    )


def _mock_site_get(
    server: object,
    path_and_qs: str,
    *,
    if_none_match: str | None = None,
) -> tuple[int, dict[str, str], bytes]:
    """Invoke cns_site GET handler directly in-process without binding a loopback socket."""
    handler_cls = server.RequestHandlerClass  # type: ignore[attr-defined]
    primary_ctx = server.cns_repo_registry[next(iter(server.cns_repo_registry))]  # type: ignore[attr-defined]
    h = handler_cls.__new__(handler_cls)
    h.server = server
    h.path = path_and_qs
    h.request_version = "HTTP/1.1"
    h.command = "GET"
    hdrs: dict[str, str] = {}
    if if_none_match is not None:
        hdrs["If-None-Match"] = if_none_match
    h.headers = hdrs
    h.wfile = io.BytesIO()
    captured: dict[str, object] = {"status": 0, "headers": {}}

    def _send_response(code: int, message: str | None = None) -> None:
        captured["status"] = code

    def _send_header(k: str, v: str) -> None:
        captured["headers"][k.lower()] = v  # type: ignore[index]

    def _end_headers() -> None:
        return None

    h.send_response = _send_response
    h.send_header = _send_header
    h.end_headers = _end_headers
    parsed = urllib.parse.urlsplit(path_and_qs)
    qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
    force = qs.get("refresh", ["0"])[0] in ("1", "true", "yes")
    full_mode = qs.get("full", ["0"])[0] in ("1", "true", "yes")
    h._dispatch_repo_get(primary_ctx, parsed.path, qs, force=force, full_mode=full_mode, head_only=False)
    return int(captured["status"]), dict(captured["headers"]), h.wfile.getvalue()  # type: ignore[arg-type]


class _FakeProvider:
    def __init__(self, *, allow_plaintext_disk_index: bool = True, locked: bool = False) -> None:
        self._caps = cns_storage.StoreCapabilities(
            backend_id="fake_ext",
            posix_path_backed=False,
            allow_plaintext_disk_index=allow_plaintext_disk_index,
        )
        self.locked = locked

    def capabilities(self) -> cns_storage.StoreCapabilities:
        return self._caps

    def read(self, ref, *, viewer, max_bytes=None):
        raise NotImplementedError

    def stat(self, ref, *, viewer):
        raise NotImplementedError

    def list_refs(self, prefix, *, viewer, recursive=True):
        return []

    def write_cas(self, ref, content, *, expected_version, scope_id, mode=None, actor=""):
        raise NotImplementedError

    def append_record(self, ref, entry, *, idempotency_key=None, scope_id):
        raise NotImplementedError

    def transition_bucket(self, src_ref, dst_ref, updated_content, *, expected_src_version, scope_id):
        raise NotImplementedError

    def read_blob(self, ref, *, viewer):
        raise NotImplementedError

    def write_blob(self, ref, data, *, expected_version, scope_id, mode=None):
        raise NotImplementedError

    def purge_trashed_only(self, ref, *, actor, reason, gate_verdict):
        raise NotImplementedError


class _FakeLeanHook:
    def site_snapshot(self, repo_root: Path, *, exclude_private: bool = False) -> dict[str, object]:
        cards = [
            {
                "epic": "EPIC_010_LEN",
                "id": "LN-01",
                "status": "done",
                "owns_paths": ["Proofs/Base.lean"],
                "axioms_checked": True,
                "scope_id": "public",
            },
            {
                "epic": "EPIC_010_LEN",
                "id": "LN-02",
                "status": "in_progress",
                "owns_paths": ["Proofs/Main.lean"],
                "axioms_checked": False,
                "scope_id": "public",
            },
        ]
        nodes = [
            {"id": "Base.helper", "name": "helper", "kind": "lemma", "file": "Proofs/Base.lean", "has_sorry": False, "load_bearing": True, "is_goal": False},
            {"id": "Main.target", "name": "target", "kind": "theorem", "file": "Proofs/Main.lean", "has_sorry": True, "load_bearing": True, "is_goal": True},
        ]
        if not exclude_private:
            cards.append(
                {
                    "epic": "EPIC_010_LEN",
                    "id": "LN-PRIV",
                    "status": "in_progress",
                    "owns_paths": ["Proofs/Secret.lean"],
                    "axioms_checked": False,
                    "scope_id": "local_private",
                }
            )
            nodes.append(
                {"id": "Secret.hidden", "name": "hidden", "kind": "lemma", "file": "Proofs/Secret.lean", "has_sorry": True, "load_bearing": False, "is_goal": False}
            )
        return {
            "cards": cards,
            "sorry_burndown": [
                {"file": "Proofs/Base.lean", "module": "Base"},
                {"file": "Proofs/Main.lean", "module": "Main"},
                {"file": "Proofs/Secret.lean", "module": "Secret"},
            ],
            "load_bearing_graph": {
                "nodes": nodes,
                "edges": [{"from": "Main.target", "to": "Base.helper"}],
            },
        }


class _FakeExperimentsHook:
    def site_snapshot(self, repo_root: Path, *, exclude_private: bool = False) -> dict[str, object]:
        lb = [
            {
                "epic": "EPIC_020_EXP",
                "id": "EXP-01",
                "title": "Baseline loss run",
                "wave": 0,
                "oracle_type": "mechanical",
                "metric_name": "val_loss",
                "metric_direction": "min",
                "baseline_value": 1.0,
                "candidate_value": 0.92,
                "delta": -0.08,
                "keep_decision": "keep",
                "status": "done",
                "control_arm": "board",
                "scope_id": "public",
            },
            {
                "epic": "EPIC_020_EXP",
                "id": "EXP-02",
                "title": "Noisy mutation discarded",
                "wave": 1,
                "oracle_type": "mechanical",
                "metric_name": "val_loss",
                "metric_direction": "min",
                "baseline_value": 0.92,
                "candidate_value": 1.15,
                "delta": 0.23,
                "keep_decision": "discard",
                "status": "done",
                "parent_exp": "EXP-01",
                "control_arm": "no_board",
                "scope_id": "public",
            },
        ]
        if not exclude_private:
            lb.append(
                {
                    "epic": "EPIC_020_EXP",
                    "id": "EXP-PRIV",
                    "title": "Private secret run",
                    "wave": 1,
                    "keep_decision": "discard",
                    "scope_id": "local_private",
                }
            )
        return {
            "leaderboard": lb,
            "recent_ledger": [
                {"epic": "EPIC_020_EXP", "card_id": "EXP-02", "keep_decision": "discard", "model": "model-a", "error": "diverged", "control_arm": "no_board"},
                {"epic": "EPIC_020_EXP", "card_id": "EXP-02", "keep_decision": "fail", "model": "model-b", "error": "OOM", "control_arm": "no_board"},
            ],
        }


class _FakeTheoryHook:
    def site_snapshot(self, repo_root: Path, *, exclude_private: bool = False) -> dict[str, object]:
        nodes = [
            {"key": "claim/EPIC_030_THY/C-01", "kind": "claim", "epic": "EPIC_030_THY", "id": "C-01", "title": "Base claim", "status": "done", "verdict": "established", "verified_receipt": True, "state": "live", "flags": {}, "scope_id": "public"},
            {"key": "claim/EPIC_030_THY/C-02", "kind": "claim", "epic": "EPIC_030_THY", "id": "C-02", "title": "Refuted claim", "status": "done", "verdict": "refuted", "state": "refuted", "flags": {}, "scope_id": "public"},
            {"key": "decision/EPIC_030_THY/D-20261227-01", "kind": "decision", "epic": "EPIC_030_THY", "id": "D-20261227-01", "title": "Contested design", "status": "open", "verdict": None, "state": "contested", "flags": {}, "scope_id": "public"},
        ]
        if not exclude_private:
            nodes.append(
                {"key": "claim/EPIC_030_THY/C-PRIV", "kind": "claim", "epic": "EPIC_030_THY", "id": "C-PRIV", "title": "Hidden claim", "status": "open", "state": "live", "flags": {}, "scope_id": "local_private"}
            )
        return {
            "nodes": nodes,
            "edges": [
                {"from": "claim/EPIC_030_THY/C-01", "rel": "refutes", "to": "claim/EPIC_030_THY/C-02"},
                {"from": "claim/EPIC_030_THY/C-01", "rel": "supports", "to": "decision/EPIC_030_THY/D-20261227-01"},
            ],
        }


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_zero_tier0_sqlite_overhead() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            f"import sys; sys.path.insert(0, {str(FRAMEWORK_DIR)!r}); import cns_frontier; assert 'sqlite3' not in sys.modules, 'sqlite3 imported!'",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.returncode == 0


def test_epistemic_lattice_monotonicity() -> None:
    assert cns_frontier.strongest_epistemic_mark("claim", "agreement") == "agreement"
    assert cns_frontier.strongest_epistemic_mark("agreement", "roundtrip") == "roundtrip"
    assert cns_frontier.strongest_epistemic_mark("roundtrip", "kernel") == "kernel"
    assert cns_frontier.strongest_epistemic_mark("kernel", "claim") == "kernel"
    assert cns_frontier.strongest_epistemic_mark("invalid", "roundtrip") == "roundtrip"


def test_four_source_adapters_plus_cortex_and_mode(tmp_path: Path) -> None:
    repo = _init_min_repo(tmp_path)

    # Custom append-only stream (4th adapter)
    cns_frontier.emit_frontier_event(
        repo,
        lens_id="custom-sim",
        node_id="sim:step-1",
        state="solved",
        domain="custom",
        epistemic_mark="roundtrip",
        title="Sim step 1",
        outcome="pass",
        model="gemini-neon",
        control_arm="board",
        scope_id="public",
    )

    # Shared Cortex enrichment: DEAD_END + active race:2
    cns_cortex.publish_fact(
        repo,
        fact_type="DEAD_END",
        target_key="Main.target",
        payload={"summary": "simp loop diverged"},
        scope_id="public",
        author="model-a",
    )
    cns_cortex.claim_semantic_race(
        repo,
        "symbol:Main.target",
        k=2,
        approach="approach:induction",
        holder="agent-1",
        scope_id="public",
    )

    hooks = {
        "lean": _FakeLeanHook(),
        "experiments": _FakeExperimentsHook(),
        "theory": _FakeTheoryHook(),
    }
    pub_viewer = cns_storage.ViewerContext.public_only()
    fr = cns_frontier.build_frontier(repo, viewer=pub_viewer, extra_module_hooks=hooks)

    assert fr["frontier_mode"] == "problem_solving"
    assert fr["auto_show_mission_tab"] is True
    lens_ids = {l["lens_id"] for l in fr["lenses"]}
    assert {"lean-proof", "experiments-search", "reasoning-dialectic", "custom-sim"} <= lens_ids

    # Check Lean lens
    lean = cns_frontier.build_lens(repo, "lean-proof", viewer=pub_viewer, extra_module_hooks=hooks)
    by_id = {n["node_id"]: n for n in lean["nodes"]}
    assert by_id["lean:Base.helper"]["state"] == "solved"
    assert by_id["lean:Base.helper"]["epistemic_mark"] == "kernel"
    assert by_id["lean:Main.target"]["depth"] >= 1
    assert "Secret.hidden" not in str(lean)

    # Check Experiments lens & attempt honesty
    exp = cns_frontier.build_lens(repo, "experiments-search", viewer=pub_viewer, extra_module_hooks=hooks)
    e_by_id = {n["node_id"]: n for n in exp["nodes"]}
    assert e_by_id["exp:EPIC_020_EXP/EXP-01"]["state"] == "solved"
    assert e_by_id["exp:EPIC_020_EXP/EXP-01"]["epistemic_mark"] == "kernel"
    # EXP-02 had 1 card discard + 1 ledger discard + 1 ledger fail = 3 failed across 2 models -> promoted to stuck!
    assert e_by_id["exp:EPIC_020_EXP/EXP-02"]["state"] == "stuck"
    assert e_by_id["exp:EPIC_020_EXP/EXP-02"]["attempts"]["discarded"] == 2
    assert e_by_id["exp:EPIC_020_EXP/EXP-02"]["attempts"]["failed"] == 3
    assert any(g["node_id"] == "exp:EPIC_020_EXP/EXP-02" for g in exp["gap_ledger"])
    assert "board" in fr["control_arms"]
    assert "no_board" in fr["control_arms"]
    assert "EXP-PRIV" not in str(exp)

    # Check Theory & Dialectic lens
    thy = cns_frontier.build_lens(repo, "reasoning-dialectic", viewer=pub_viewer, extra_module_hooks=hooks)
    t_by_id = {n["node_id"]: n for n in thy["nodes"]}
    assert t_by_id["theory:claim/EPIC_030_THY/C-01"]["state"] == "solved"
    assert t_by_id["theory:claim/EPIC_030_THY/C-01"]["epistemic_mark"] == "kernel"
    assert t_by_id["theory:claim/EPIC_030_THY/C-02"]["state"] == "backtracked"
    assert t_by_id["theory:decision/EPIC_030_THY/D-20261227-01"]["domain"] == "dialectic"
    assert t_by_id["theory:decision/EPIC_030_THY/D-20261227-01"]["state"] == "testing"
    assert "C-PRIV" not in str(thy)

    # Check Custom stream lens
    sim = cns_frontier.build_lens(repo, "custom-sim", viewer=pub_viewer)
    assert sim["nodes"][0]["epistemic_mark"] == "roundtrip"
    assert sim["nodes"][0]["control_arm"] == "board"


def test_gap_ledger_threshold_and_distinct_models(tmp_path: Path) -> None:
    repo = _init_min_repo(tmp_path, with_config="frontier:\n  gap_threshold: 3\n  gap_min_models: 2\n")
    # 3 failures from a SINGLE model -> should NOT promote yet (waiting for 2nd model)
    for i in range(3):
        cns_frontier.emit_frontier_event(
            repo,
            lens_id="gap-test",
            node_id="node:single-model",
            state="testing",
            outcome="fail",
            model="model-a",
            error_signature=f"err-{i}",
            scope_id="public",
        )
    # 3 failures across TWO distinct models -> MUST promote to stuck + Gap Ledger
    for i, mdl in enumerate(("model-a", "model-b", "model-a")):
        cns_frontier.emit_frontier_event(
            repo,
            lens_id="gap-test",
            node_id="node:two-models",
            state="testing",
            outcome="fail",
            model=mdl,
            error_signature=f"stuck-{i}",
            negative_memory=f"tried tactic {i}",
            scope_id="public",
        )

    fr = cns_frontier.build_frontier(repo, viewer=cns_storage.ViewerContext.public_only())
    gap_ids = [g["node_id"] for g in fr["gap_ledger"]]
    assert "node:two-models" in gap_ids
    assert "node:single-model" not in gap_ids
    gap_entry = fr["gap_ledger"][0]
    assert gap_entry["failed_attempts"] == 3
    assert gap_entry["distinct_models"] == 2
    assert gap_entry["error_signature"] == "stuck-2"
    assert gap_entry["promotable_to_card"] is True


def test_delivery_fallback_mode_and_rewind_gap_ledger(tmp_path: Path) -> None:
    repo = _init_min_repo(tmp_path)
    _write_epic_and_cards(
        repo,
        "EPIC_099_DEL",
        {
            "D-01": ("Done with receipt", {"status": "done", "verify_receipt_sha": "a" * 64}),
            "D-02": ("Done peer reviewed", {"status": "done", "skeptic_by": "verifier"}),
            "D-03": ("Done bare", {"status": "done"}),
            "D-04": ("Active work", {"status": "in_progress"}),
            "D-05": ("Ready todo", {"status": "todo", "depends_on": ["D-01"]}),
            "D-06": ("Blocked todo", {"status": "todo", "depends_on": ["D-04"]}),
            "D-07": ("Awaiting owner", {"status": "todo", "awaiting_owner": True}),
            "D-08": ("Rewound once", {"status": "in_progress"}),
            "D-09": ("Stuck after 3 rewinds", {"status": "in_progress"}),
            "D-PRIV": ("Secret card", {"status": "todo", "scope_id": "local_private"}),
        },
    )
    _write_rewind_attempt(repo, "EPIC_099_DEL", "D-08", 1, "unit test failed", "manual_rewind")
    for ep in (1, 2, 3):
        _write_rewind_attempt(repo, "EPIC_099_DEL", "D-09", ep, f"crash-{ep}", "verify_fail")

    pub_viewer = cns_storage.ViewerContext.public_only()
    fr = cns_frontier.build_frontier(repo, viewer=pub_viewer)
    assert fr["frontier_mode"] == "delivery"
    assert fr["auto_show_mission_tab"] is False
    assert [l["lens_id"] for l in fr["lenses"]] == ["delivery"]

    lens = cns_frontier.build_lens(repo, "delivery", viewer=pub_viewer)
    by_id = {n["node_id"]: n for n in lens["nodes"]}
    assert by_id["delivery:EPIC_099_DEL/D-01"]["state"] == "solved"
    assert by_id["delivery:EPIC_099_DEL/D-01"]["epistemic_mark"] == "kernel"
    assert by_id["delivery:EPIC_099_DEL/D-02"]["state"] == "solved"
    assert by_id["delivery:EPIC_099_DEL/D-02"]["epistemic_mark"] == "agreement"
    assert by_id["delivery:EPIC_099_DEL/D-03"]["state"] == "solved"
    assert by_id["delivery:EPIC_099_DEL/D-03"]["epistemic_mark"] == "claim"
    assert by_id["delivery:EPIC_099_DEL/D-04"]["state"] == "testing"
    assert by_id["delivery:EPIC_099_DEL/D-05"]["state"] == "ready"
    assert by_id["delivery:EPIC_099_DEL/D-06"]["state"] == "blocked"
    assert by_id["delivery:EPIC_099_DEL/D-07"]["state"] == "blocked"
    assert by_id["delivery:EPIC_099_DEL/D-08"]["state"] == "backtracked"
    assert by_id["delivery:EPIC_099_DEL/D-09"]["state"] == "stuck"
    assert "D-PRIV" not in by_id
    assert "delivery:EPIC_099_DEL/D-PRIV" not in by_id
    assert any(g["node_id"] == "delivery:EPIC_099_DEL/D-09" for g in fr["gap_ledger"])
    # Public viewer total is strictly 9 (D-PRIV excluded from counts and sparkline).
    assert fr["counts"]["total"] == 9
    assert sum(b["total"] for b in fr["sparkline"]) == 9


def test_locked_and_uncleared_custom_scopes_zero_count_leakage(tmp_path: Path) -> None:
    repo = _init_min_repo(tmp_path)
    # 1 public node
    cns_frontier.emit_frontier_event(
        repo,
        lens_id="silo-lens",
        node_id="pub:1",
        state="solved",
        outcome="pass",
        scope_id="public",
    )
    # 3 failing nodes in uncleared custom scope tenant:secret (would trigger Gap Ledger if leaked!)
    for i in range(3):
        cns_frontier.emit_frontier_event(
            repo,
            lens_id="silo-lens",
            node_id="secret:gap",
            state="testing",
            outcome="fail",
            error_signature=f"SECRET_ERR_{i}",
            scope_id="tenant:secret",
        )
    # 3 failing nodes in locked mount scope tenant:locked
    for i in range(3):
        cns_frontier.emit_frontier_event(
            repo,
            lens_id="silo-lens",
            node_id="locked:gap",
            state="testing",
            outcome="fail",
            error_signature=f"LOCKED_ERR_{i}",
            scope_id="tenant:locked",
        )

    reg = cns_storage.StoreRegistry()
    reg.register_mount("default", _FakeProvider(allow_plaintext_disk_index=True), default_scope="public")
    reg.register_mount(
        "vault",
        _FakeProvider(allow_plaintext_disk_index=False, locked=True),
        default_scope="tenant:locked",
    )

    pub_viewer = cns_storage.ViewerContext.public_only()
    fr_pub = cns_frontier.build_frontier(repo, viewer=pub_viewer, registry=reg)
    # Zero leakage of tenant:secret or tenant:locked in counts, sparkline, gap_ledger, or body
    assert fr_pub["counts"]["total"] == 1
    assert fr_pub["counts"]["stuck"] == 0
    assert fr_pub["gap_ledger"] == []
    assert sum(b["total"] for b in fr_pub["sparkline"]) == 1
    assert "SECRET_ERR" not in json.dumps(fr_pub)
    assert "LOCKED_ERR" not in json.dumps(fr_pub)
    assert "hidden_count" not in fr_pub
    assert "locked_count" not in fr_pub

    # Public viewer cannot see vault mount -> allow_plaintext_disk_index=False does not apply to public viewer
    assert cns_frontier.viewer_has_no_disk_index_mount(repo, viewer=pub_viewer, registry=reg) is False

    # Viewer cleared for tenant:locked includes vault mount -> MUST detect no-disk-index mount!
    cleared_viewer = cns_storage.ViewerContext(
        viewer_id="admin",
        visible=frozenset({"public", "tenant:locked"}),
    )
    assert cns_frontier.viewer_has_no_disk_index_mount(repo, viewer=cleared_viewer, registry=reg) is True

    # Even cleared viewer cannot read nodes from a locked mount!
    fr_cleared = cns_frontier.build_frontier(repo, viewer=cleared_viewer, registry=reg)
    assert fr_cleared["counts"]["total"] == 1
    assert "LOCKED_ERR" not in json.dumps(fr_cleared)

    # Viewer cleared for tenant:secret (unlocked) DOES see tenant:secret gap entry!
    secret_viewer = cns_storage.ViewerContext(
        viewer_id="tenant-admin",
        visible=frozenset({"public", "tenant:secret"}),
    )
    fr_secret = cns_frontier.build_frontier(repo, viewer=secret_viewer, registry=reg)
    assert fr_secret["counts"]["total"] == 2
    assert len(fr_secret["gap_ledger"]) == 1
    assert fr_secret["gap_ledger"][0]["node_id"] == "secret:gap"


def test_http_api_frontier_and_lens_etag_isolation_and_no_store(tmp_path: Path) -> None:
    repo = _init_min_repo(tmp_path)
    cns_frontier.emit_frontier_event(
        repo,
        lens_id="custom-api",
        node_id="api:pub",
        state="solved",
        outcome="pass",
        scope_id="public",
    )
    cns_frontier.emit_frontier_event(
        repo,
        lens_id="custom-api",
        node_id="api:priv",
        state="testing",
        outcome="fail",
        error_signature="PRIVATE_API_MARKER",
        scope_id="local_private",
    )

    server = cns_site.create_live_server(
        repo,
        port=0,
        writable=False,
        cache_ttl_seconds=60.0,
        epic_mod=epic,
    )
    try:
        # 1. Public viewer GET /api/frontier
        st_pub, h_pub, b_pub = _mock_site_get(server, "/api/frontier?scopes=public")
        assert st_pub == 200
        d_pub = json.loads(b_pub)
        assert d_pub["counts"]["total"] == 1
        assert "PRIVATE_API_MARKER" not in b_pub.decode("utf-8")
        etag_pub = h_pub["etag"]
        assert h_pub["cache-control"] == "no-cache"

        # 2. Local viewer GET /api/frontier gets DIFFERENT ETag and sees private node
        st_all, h_all, b_all = _mock_site_get(server, "/api/frontier?scopes=public,local_private")
        assert st_all == 200
        d_all = json.loads(b_all)
        assert d_all["counts"]["total"] == 2
        etag_all = h_all["etag"]
        assert etag_all != etag_pub

        # 3. Cross-viewer ETag replay MUST NOT return 304
        st_cross, _, _ = _mock_site_get(server, "/api/frontier?scopes=public,local_private", if_none_match=etag_pub)
        assert st_cross == 200
        st_star, _, _ = _mock_site_get(server, "/api/frontier?scopes=public", if_none_match="*")
        assert st_star == 200

        # 4. Same-viewer matching ETag returns 304
        st_304, h_304, _ = _mock_site_get(server, "/api/frontier?scopes=public", if_none_match=etag_pub)
        assert st_304 == 304
        assert h_304["etag"] == etag_pub

        # 5. GET /api/lens/<id> ETag isolation + validation + 404
        st_l_pub, h_l_pub, b_l_pub = _mock_site_get(server, "/api/lens/custom-api?scopes=public")
        assert st_l_pub == 200
        assert len(json.loads(b_l_pub)["nodes"]) == 1
        st_l_cross, _, _ = _mock_site_get(
            server,
            "/api/lens/custom-api?scopes=public,local_private",
            if_none_match=h_l_pub["etag"],
        )
        assert st_l_cross == 200
        st_l_bad, _, _ = _mock_site_get(server, "/api/lens/..%2Fsecret")
        assert st_l_bad == 400
        st_l_404, _, _ = _mock_site_get(server, "/api/lens/nonexistent-lens")
        assert st_l_404 == 404
    finally:
        server.server_close()

    # 6. Mount with allow_plaintext_disk_index=False -> Cache-Control: no-store on /api/frontier and /api/lens/*
    repo_ns = _init_min_repo(
        tmp_path / "ns",
        with_config=(
            "modules: []\n"
            "storage:\n"
            "  mounts:\n"
            "    secret_idx:\n"
            "      backend: sqlite_local\n"
            "      in_memory: true\n"
            "      default_scope: repo_private\n"
            "      allow_plaintext_disk_index: false\n"
        ),
    )
    cns_frontier.emit_frontier_event(
        repo_ns,
        lens_id="ns-lens",
        node_id="ns:1",
        state="solved",
        scope_id="public",
    )
    server_ns = cns_site.create_live_server(
        repo_ns,
        port=0,
        writable=False,
        cache_ttl_seconds=60.0,
        epic_mod=epic,
    )
    try:
        st_f, h_f, _ = _mock_site_get(server_ns, "/api/frontier?scopes=public,repo_private")
        assert st_f == 200
        assert h_f["cache-control"] == "no-store"

        st_l, h_l, _ = _mock_site_get(server_ns, "/api/lens/ns-lens?scopes=public,repo_private")
        assert st_l == 200
        assert h_l["cache-control"] == "no-store"

        # 304 also carries Cache-Control: no-store
        st_l304, h_l304, _ = _mock_site_get(
            server_ns,
            "/api/lens/ns-lens?scopes=public,repo_private",
            if_none_match=h_l["etag"],
        )
        assert st_l304 == 304
        assert h_l304["cache-control"] == "no-store"
    finally:
        server_ns.server_close()


def test_http_api_frontier_and_lens_etag_stable_across_1s_clock_boundary_no_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Crossing a 1s UTC generated_at boundary under Cache-Control: no-store must still return 304."""
    repo_ns = _init_min_repo(
        tmp_path / "ns_clock",
        with_config=(
            "modules: []\n"
            "storage:\n"
            "  mounts:\n"
            "    secret_idx:\n"
            "      backend: sqlite_local\n"
            "      in_memory: true\n"
            "      default_scope: repo_private\n"
            "      allow_plaintext_disk_index: false\n"
        ),
    )
    cns_frontier.emit_frontier_event(
        repo_ns,
        lens_id="clock-lens",
        node_id="clk:1",
        state="solved",
        scope_id="public",
    )
    tick = {"sec": 10}

    def _advancing_utc_iso() -> str:
        tick["sec"] += 1
        return f"2026-12-30T23:59:{tick['sec']:02d}Z"

    monkeypatch.setattr(cns_frontier, "_utc_now_iso", _advancing_utc_iso)
    server_ns = cns_site.create_live_server(
        repo_ns,
        port=0,
        writable=False,
        cache_ttl_seconds=60.0,
        epic_mod=epic,
    )
    try:
        # /api/frontier crosses 1s boundary (23:59:11Z -> 23:59:12Z) with no-store
        st_f1, h_f1, b_f1 = _mock_site_get(server_ns, "/api/frontier?scopes=public,repo_private")
        assert st_f1 == 200
        assert h_f1["cache-control"] == "no-store"
        st_f2, h_f2, _ = _mock_site_get(
            server_ns,
            "/api/frontier?scopes=public,repo_private",
            if_none_match=h_f1["etag"],
        )
        assert st_f2 == 304
        assert h_f2["etag"] == h_f1["etag"]
        assert h_f2["cache-control"] == "no-store"

        # /api/lens/<id> crosses 1s boundary with no-store
        st_l1, h_l1, b_l1 = _mock_site_get(server_ns, "/api/lens/clock-lens?scopes=public,repo_private")
        assert st_l1 == 200
        assert h_l1["cache-control"] == "no-store"
        st_l2, h_l2, _ = _mock_site_get(
            server_ns,
            "/api/lens/clock-lens?scopes=public,repo_private",
            if_none_match=h_l1["etag"],
        )
        assert st_l2 == 304
        assert h_l2["etag"] == h_l1["etag"]
        assert h_l2["cache-control"] == "no-store"

        # Semantic change still changes ETag and returns 200 even under no-store
        cns_frontier.emit_frontier_event(
            repo_ns,
            lens_id="clock-lens",
            node_id="clk:2",
            state="stuck",
            scope_id="public",
        )
        st_l3, h_l3, b_l3 = _mock_site_get(
            server_ns,
            "/api/lens/clock-lens?scopes=public,repo_private",
            if_none_match=h_l1["etag"],
        )
        assert st_l3 == 200
        assert h_l3["etag"] != h_l1["etag"]
        assert json.loads(b_l3)["generated_at"] != json.loads(b_l1)["generated_at"]
        assert json.loads(b_f1)["generated_at"] == "2026-12-30T23:59:11Z"
    finally:
        server_ns.server_close()


def test_cli_frontier_emit_and_status(tmp_path: Path) -> None:
    repo = _init_min_repo(tmp_path)
    em_proc = subprocess.run(
        [
            sys.executable,
            str(FRAMEWORK_DIR / "epic.py"),
            "frontier",
            "emit",
            "--repo",
            str(repo),
            "--lens",
            "cli-lens",
            "--node",
            "cli:n1",
            "--state",
            "solved",
            "--mark",
            "roundtrip",
            "--outcome",
            "pass",
            "--control-arm",
            "board",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(em_proc.stdout)["ok"] is True

    st_proc = subprocess.run(
        [
            sys.executable,
            str(FRAMEWORK_DIR / "epic.py"),
            "frontier",
            "status",
            "--repo",
            str(repo),
            "--lens",
            "cli-lens",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    st_data = json.loads(st_proc.stdout)
    assert st_data["frontier_mode"] == "problem_solving"
    assert st_data["auto_show_mission_tab"] is True
    assert st_data["counts"]["solved"] == 1
    assert st_data["epistemic_counts"]["roundtrip"] == 1
    assert "board" in st_data["control_arms"]
