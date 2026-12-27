# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Tests for S5-01 Wave 3 (v2.12.0): Tier-2 Multi-Pod Execution Engine."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import types

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = REPO_ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_board  # noqa: E402
import cns_board_relay  # noqa: E402
import cns_config  # noqa: E402
import cns_merge_train  # noqa: E402
import cns_multipod  # noqa: E402
import cns_orchestrator  # noqa: E402
import cns_remote_lease_provider  # noqa: E402
import cns_remote_transport  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_leases  # noqa: E402


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


def _init_repo(tmp_path: Path, name: str = "repo") -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@swarmcns.local")
    _git(repo, "config", "user.name", "Test")
    (repo / "base.txt").write_text("line1\nline2\n", encoding="utf-8")
    _git(repo, "add", "base.txt")
    _git(repo, "commit", "-m", "initial")
    return repo


def _make_branch(repo: Path, name: str, files: dict[str, str], base: str = "main") -> str:
    _git(repo, "checkout", "-b", name, base)
    for rel, content in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        _git(repo, "add", rel)
    _git(repo, "commit", "-m", f"commit {name}")
    sha = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "main")
    return sha


def _receipt_for(tag: str) -> str:
    return "sha256:" + hashlib.sha256(tag.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# 1. Bare-Repo Mirror Manager (reftable detection, sync, indexes, health)
# ---------------------------------------------------------------------------


def test_mirror_init_sync_indexes_and_health(tmp_path: Path) -> None:
    src = _init_repo(tmp_path, "src")
    mirror = tmp_path / "mirror.git"

    res = cns_multipod.init_pod_mirror(mirror, src, prefer_reftable=True)
    assert res["ok"] is True
    assert res["ref_format"] in ("reftable", "files")
    if res["ref_format"] == "files":
        assert "2.45" in res["upgrade_hint"]
    assert res["indexes"]["commit_graph_ok"] is True
    assert res["indexes"]["midx_ok"] is True

    health = cns_multipod.check_mirror_health(mirror)
    assert health["exists"] is True
    assert health["commit_graph_ok"] is True
    assert health["midx_ok"] is True
    assert health["healthy"] is True

    # Sync pod branch into isolated refs/cns/pods/<pod_id>/heads/*
    pod_a = tmp_path / "pod_a"
    _git(tmp_path, "clone", str(src), str(pod_a))
    _git(pod_a, "config", "user.email", "pod@swarmcns.local")
    _git(pod_a, "config", "user.name", "PodA")
    _make_branch(pod_a, "feat-pod-a", {"pod_a.txt": "hello from pod A\n"})

    sync_res = cns_multipod.sync_pod_mirror(pod_a, mirror, pod_id="pod-alpha")
    assert sync_res["ok"] is True
    assert "refs/cns/pods/pod-alpha/heads/feat-pod-a" in sync_res["synced_refs"]
    assert sync_res["synced_refs_count"] >= 2

    # Re-run maintain_mirror_indexes explicitly.
    idx2 = cns_multipod.maintain_mirror_indexes(mirror)
    assert idx2["ok"] is True
    assert idx2["commit_graph_ok"] is True
    assert idx2["midx_ok"] is True


# ---------------------------------------------------------------------------
# 2. Pod Fleet Registry, PRIV-06 Viewer Filtering & Operator Control
# ---------------------------------------------------------------------------


def test_fleet_disabled_by_default_then_enabled_with_priv06_and_controls(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    empty = cns_multipod.list_fleet_pods(repo)
    assert empty["ok"] is True
    assert empty["enabled"] is False
    assert empty["summary"]["total_pods"] == 0

    # Register 10 public pods + 1 local_private pod
    for i in range(10):
        hb = cns_multipod.register_pod_heartbeat(
            repo,
            pod_id=f"pod-{i:02d}",
            domain="core" if i < 5 else "math",
            active_agents=100,
            max_agents_hint=200,
            cortex_sync_lag_s=float(i) * 0.5,
            mirror_health={"healthy": i != 9, "ref_format": "files"},
            status="healthy" if i != 9 else "degraded",
            scope_id="public",
        )
        assert hb["ok"] is True

    cns_multipod.register_pod_heartbeat(
        repo,
        pod_id="pod-secret",
        domain="private_dom",
        active_agents=42,
        cortex_sync_lag_s=9.9,
        scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
    )

    pub_viewer = cns_storage.ViewerContext(
        viewer_id="pub_user",
        visible=frozenset({cns_storage.SCOPE_PUBLIC}),
    )
    pub_list = cns_multipod.list_fleet_pods(repo, viewer=pub_viewer)
    assert pub_list["enabled"] is True
    assert pub_list["summary"]["total_pods"] == 10
    assert pub_list["summary"]["total_agents"] == 1000
    assert pub_list["summary"]["unhealthy_mirrors"] == 1
    assert pub_list["summary"]["max_cortex_lag_s"] == 4.5
    assert all(p["pod_id"] != "pod-secret" for p in pub_list["pods"])

    admin_list = cns_multipod.list_fleet_pods(repo)
    assert admin_list["summary"]["total_pods"] == 11
    assert admin_list["summary"]["total_agents"] == 1042

    # PRIV-06: public viewer cannot control local_private pod
    with pytest.raises(PermissionError):
        cns_multipod.control_fleet_pods(
            repo,
            scope="pod",
            action="pause",
            target_id="pod-secret",
            actor="pub_user",
            viewer=pub_viewer,
        )

    # Validation errors on bad inputs
    with pytest.raises(ValueError):
        cns_multipod.control_fleet_pods(repo, scope="cluster", action="pause", actor="op")
    with pytest.raises(ValueError):
        cns_multipod.control_fleet_pods(repo, scope="global", action="bogus", actor="op")
    with pytest.raises(ValueError):
        cns_multipod.control_fleet_pods(repo, scope="domain", action="throttle", target_id="core", actor="op", throttle_factor=1.5)
    with pytest.raises(PermissionError):
        cns_multipod.control_fleet_pods(repo, scope="global", action="kill_switch_trigger", actor="op", confirm_token="")

    # Valid domain pause, pod throttle, resume, and kill switch cycle
    p_res = cns_multipod.control_fleet_pods(
        repo, scope="domain", action="pause", target_id="math", actor="owner", reason="maintenance"
    )
    assert p_res["ok"] is True

    t_res = cns_multipod.control_fleet_pods(
        repo,
        scope="pod",
        action="throttle",
        target_id="pod-00",
        actor="owner",
        throttle_factor=0.5,
        reason="cpu cap",
    )
    assert t_res["ok"] is True

    view_mid = cns_multipod.list_fleet_pods(repo, viewer=pub_viewer)
    by_id = {p["pod_id"]: p for p in view_mid["pods"]}
    assert by_id["pod-00"]["effective_state"] == "throttled"
    assert by_id["pod-00"]["throttle_factor"] == 0.5
    assert by_id["pod-06"]["effective_state"] == "paused"
    assert view_mid["summary"]["paused_scopes"] == 1

    r_res = cns_multipod.control_fleet_pods(repo, scope="domain", action="resume", target_id="math", actor="owner")
    assert r_res["ok"] is True

    k_on = cns_multipod.control_fleet_pods(
        repo,
        scope="global",
        action="kill_switch_trigger",
        actor="owner",
        confirm_token="CONFIRM_KILL",
        reason_code="incident",
    )
    assert k_on["kill_switch_active"] is True
    assert cns_multipod.list_fleet_pods(repo, viewer=pub_viewer)["pods"][0]["effective_state"] == "killed"

    k_off = cns_multipod.control_fleet_pods(
        repo, scope="global", action="kill_switch_clear", actor="owner", reason_code="all_clear"
    )
    assert k_off["kill_switch_active"] is False
    assert len(cns_multipod.list_fleet_pods(repo)["control"]["audit_trail"]) >= 5


# ---------------------------------------------------------------------------
# 3. Tiered Merge Train (Squad -> Area -> main) & _resolve_entry_scope P3 Fix
# ---------------------------------------------------------------------------


def test_tiered_merge_train_clean_and_bisected_conflict(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    _make_branch(repo, "sq/good-1", {"g1.txt": "ok1\n"})
    _make_branch(repo, "sq/conflict-a", {"shared.txt": "A\n"})
    _make_branch(repo, "sq/conflict-b", {"shared.txt": "B\n"})
    _make_branch(repo, "sq/good-2", {"g2.txt": "ok2\n"})

    res = cns_multipod.run_tiered_merge_train(
        repo,
        squad_branches=[
            {"branch": "sq/good-1", "verify_receipt_sha": _receipt_for("g1")},
            {"branch": "sq/conflict-a", "verify_receipt_sha": _receipt_for("ca")},
            {"branch": "sq/conflict-b", "verify_receipt_sha": _receipt_for("cb")},
            {"branch": "sq/good-2", "verify_receipt_sha": _receipt_for("g2")},
        ],
        area_branch="refs/cns/train/area/core",
        main_ref="refs/heads/main",
        allow_unverified=False,
    )
    assert res["ok"] is True
    assert res["status"] == "partial"
    assert res["area_receipt_sha"].startswith("sha256:")
    bounced_names = {b["branch"] for b in res["bounced"]}
    assert "sq/conflict-b" in bounced_names
    main_files = _git(repo, "ls-tree", "--name-only", "refs/heads/main").splitlines()
    assert "g1.txt" in main_files
    assert "g2.txt" in main_files
    assert "shared.txt" in main_files


def test_resolve_entry_scope_takes_stricter_of_epic_and_card(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    ep_dir = repo / "specs" / "EPIC_900_PRV" / "_cns"
    work_dir = ep_dir / "work"
    work_dir.mkdir(parents=True)
    # Epic declares visibility: repo_private
    (ep_dir / "EPIC.md").write_text(
        "---\nid: EPIC_900_PRV\nvisibility: repo_private\n---\n# Epic\n",
        encoding="utf-8",
    )
    # Card inside it declares local_private: true
    (work_dir / "C-1.md").write_text(
        "---\nid: C-1\nlocal_private: true\n---\n# Secret card\n",
        encoding="utf-8",
    )
    # Sibling card inherits epic scope (repo_private)
    (work_dir / "C-2.md").write_text(
        "---\nid: C-2\n---\n# Normal card\n",
        encoding="utf-8",
    )
    # Card with isolated tenant scope
    (work_dir / "C-3.md").write_text(
        "---\nid: C-3\nscope_id: tenant:acme\n---\n# Tenant card\n",
        encoding="utf-8",
    )

    assert cns_merge_train._resolve_entry_scope(repo, {"epic": "EPIC_900_PRV", "card_id": "C-1"}) == cns_storage.SCOPE_LOCAL_PRIVATE
    assert cns_merge_train._resolve_entry_scope(repo, {"epic": "EPIC_900_PRV", "card_id": "C-2"}) == cns_storage.SCOPE_REPO_PRIVATE
    # Caller passing weaker scope_id must not downgrade local_private card.
    assert (
        cns_merge_train._resolve_entry_scope(
            repo, {"epic": "EPIC_900_PRV", "card_id": "C-1", "scope_id": "repo_private"}
        )
        == cns_storage.SCOPE_LOCAL_PRIVATE
    )
    assert cns_merge_train._resolve_entry_scope(repo, {"epic": "EPIC_900_PRV", "card_id": "C-3"}) == "tenant:acme"


def test_promote_branch_to_tier_helper(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    _make_branch(repo, "area/ready", {"ready.txt": "yes\n"})
    res = cns_merge_train.promote_branch_to_tier(
        repo,
        "area/ready",
        tier="area",
        target_ref="refs/heads/main",
        verify_receipt_sha=_receipt_for("area-ready"),
    )
    assert res["ok"] is True
    assert res["status"] == "landed"
    assert "ready.txt" in _git(repo, "ls-tree", "--name-only", "refs/heads/main").splitlines()


# ---------------------------------------------------------------------------
# 4. Opt-in 5-Tier Topology Planner & Simulator (1,000 -> 10,368+ agents)
# ---------------------------------------------------------------------------


def test_plan_and_simulate_multipod_topology_no_caps() -> None:
    plan_10k = cns_multipod.plan_multipod_topology(10_368, fan_in=6, pod_target_agents=150, max_escalation_depth=4)
    assert plan_10k["ok"] is True
    assert plan_10k["capped"] is False
    assert plan_10k["escalation_depth"] == 4
    assert plan_10k["tier_count"] == 5
    assert plan_10k["nominal_capacity_at_requested_depth"] == 10_368
    assert plan_10k["exceeds_nominal_depth_capacity"] is False
    assert plan_10k["pod_count"] >= 69

    # Above 10,368 still works with zero artificial cap.
    plan_25k = cns_multipod.plan_multipod_topology(25_000, fan_in=6, pod_target_agents=150, max_escalation_depth=4)
    assert plan_25k["capped"] is False
    assert plan_25k["escalation_depth"] >= 5
    assert plan_25k["exceeds_nominal_depth_capacity"] is True

    sim_1k = cns_multipod.simulate_multipod_topology(pod_count=10, agents_per_pod=100)
    assert sim_1k["ok"] is True
    assert sim_1k["total_agents"] == 1_000
    assert sim_1k["loose_ref_lock_storms"] == 0
    assert sim_1k["cross_pod_lock_conflicts"] == 0
    assert sim_1k["all_budgets_bounded"] is True

    sim_10k = cns_multipod.simulate_multipod_topology(pod_count=50, agents_per_pod=200)
    assert sim_10k["ok"] is True
    assert sim_10k["total_agents"] == 10_000
    assert sim_10k["loose_ref_lock_storms"] == 0
    assert sim_10k["all_budgets_bounded"] is True


# ---------------------------------------------------------------------------
# 5. GitRefLeaseProvider, HttpLeaseProvider & load_lease_provider
# ---------------------------------------------------------------------------


def test_git_ref_lease_provider_full_lifecycle(tmp_path: Path) -> None:
    src = _init_repo(tmp_path, "src")
    mirror = tmp_path / "mirror.git"
    cns_multipod.init_pod_mirror(mirror, src, prefer_reftable=False)

    prov = cns_remote_lease_provider.GitRefLeaseProvider(mirror, repo_root=src)
    assert isinstance(prov, cns_storage_leases.LeaseProviderSPI)
    assert prov.capabilities().supports_fencing_tokens is True

    res = cns_storage.ObjRef("git", "default", "EPIC_066_HSC/S5-01")
    rec1 = prov.acquire(res, holder="agent-a", ttl_s=300, expected_epoch=1)
    assert rec1.fencing_token == 1
    assert rec1.status == "active"

    # Active conflict
    with pytest.raises(cns_storage_leases.LeaseConflictError):
        prov.acquire(res, holder="agent-b", ttl_s=300)

    # Fence checks
    assert prov.fence_check(res, holder="agent-a", fencing_token=1, claim_epoch=1).allowed is True
    assert prov.fence_check(res, holder="agent-b", fencing_token=1).allowed is False
    assert prov.fence_check(res, holder="agent-a", fencing_token=99).allowed is False

    # Renew
    renewed = prov.renew(res, holder="agent-a", fencing_token=1, ttl_s=600)
    assert renewed.fencing_token == 1
    assert renewed.expires_at_epoch >= rec1.expires_at_epoch

    # Release & takeover increments fencing_token monotonically
    rel = prov.release(res, holder="agent-a", fencing_token=1)
    assert rel.status == "released"
    rec2 = prov.acquire(res, holder="agent-b", ttl_s=300, expected_epoch=2)
    assert rec2.fencing_token == 2

    # Non-human revoke rejected
    with pytest.raises(cns_storage_leases.LeasePermissionError):
        prov.revoke(res, actor="agent-a", actor_kind="agent", reason="steal")

    # Human revoke bumps token and blocks old holder
    rev = prov.revoke(res, actor="owner", actor_kind="human", reason="operator reset")
    assert rev.status == "revoked"
    assert rev.fencing_token == 3
    assert prov.fence_check(res, holder="agent-b", fencing_token=2).allowed is False

    # Mutex context manager works cleanly
    with prov.acquire_mutex("default", "board", key="fleet-test") as handle:
        assert handle.lock_kind == "ttl_lease"


def test_http_lease_provider_ssrf_and_injectable_transport(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    res = cns_storage.ObjRef("git", "default", "EPIC_066/C-1")

    # Fail-closed SSRF checks
    with pytest.raises(cns_storage_leases.LeasePermissionError):
        cns_remote_lease_provider.HttpLeaseProvider("https://leases.example.com", repo_root=repo)
    with pytest.raises(cns_remote_transport.RemoteTransportSSRFError):
        cns_remote_lease_provider.HttpLeaseProvider(
            "http://leases.example.com",
            allowed_hosts=["leases.example.com"],
            transport=lambda *a: (200, {}),
        )
    with pytest.raises(cns_remote_transport.RemoteTransportSSRFError):
        cns_remote_lease_provider.HttpLeaseProvider(
            "https://127.0.0.1:8443",
            allowed_hosts=["127.0.0.1"],
            transport=lambda *a: (200, {}),
        )
    with pytest.raises(cns_remote_transport.RemoteTransportSSRFError):
        cns_remote_lease_provider.HttpLeaseProvider(
            "https://evil.example.com",
            allowed_hosts=["leases.example.com"],
            transport=lambda *a: (200, {}),
        )

    store: dict[str, dict] = {}

    def fake_transport(method: str, url: str, payload: dict | None, _headers: dict[str, str]):
        if method == "POST" and url.endswith("/v1/leases/acquire"):
            uri = payload["resource_uri"]
            cur = store.get(uri)
            if cur and cur["status"] == "active":
                return 409, {"error": "held", "code": "deny_active_lease_held"}
            tok = (cur["fencing_token"] + 1) if cur else 1
            rec = {
                "holder": payload["holder"],
                "fencing_token": tok,
                "status": "active",
                "ttl_s": payload["ttl_s"],
                "acquired_at_epoch": 100.0,
                "renewed_at_epoch": 100.0,
                "expires_at_epoch": 9_999_999_999.0,
                "lease_id": "id-1",
            }
            store[uri] = rec
            return 200, {"lease": rec}
        if method == "GET" and "/v1/leases/inspect" in url:
            rec = store.get(res.uri)
            return (200, {"lease": rec}) if rec else (404, {"exists": False})
        if method == "POST" and url.endswith("/v1/leases/release"):
            rec = store[payload["resource_uri"]]
            rec["status"] = "released"
            return 200, {"lease": rec}
        return 404, {"error": "not found"}

    http_prov = cns_remote_lease_provider.HttpLeaseProvider(
        "https://leases.example.com",
        repo_root=repo,
        allowed_hosts=["leases.example.com"],
        transport=fake_transport,
    )
    assert isinstance(http_prov, cns_storage_leases.LeaseProviderSPI)
    rec = http_prov.acquire(res, holder="worker-1", ttl_s=300)
    assert rec.fencing_token == 1
    assert http_prov.fence_check(res, holder="worker-1", fencing_token=1).allowed is True
    with pytest.raises(cns_storage_leases.LeaseConflictError):
        http_prov.acquire(res, holder="worker-2", ttl_s=300)
    assert http_prov.release(res, holder="worker-1", fencing_token=1).status == "released"


def test_load_lease_provider_policy_allowlist(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    assert isinstance(
        cns_remote_lease_provider.load_lease_provider(repo, {"leases": {"provider": "git_plain"}}),
        cns_storage_leases.GitPlainLeaseProvider,
    )
    mirror = tmp_path / "m.git"
    cns_multipod.init_pod_mirror(mirror, repo, prefer_reftable=False)
    assert isinstance(
        cns_remote_lease_provider.load_lease_provider(
            repo, {"leases": {"provider": "git_ref", "mirror_path": str(mirror)}}
        ),
        cns_remote_lease_provider.GitRefLeaseProvider,
    )

    spec = "fake_custom_lease_mod:DummyLeaseProvider"
    with pytest.raises(cns_storage_leases.LeasePermissionError):
        cns_remote_lease_provider.load_lease_provider(repo, {"leases": {"provider": spec}})

    # Register fake module in sys.modules and allowlist in .cns-local/policy.json
    mod = types.ModuleType("fake_custom_lease_mod")

    class DummyLeaseProvider(cns_storage_leases.GitPlainLeaseProvider):
        def __init__(self, repo_root, config=None):
            super().__init__(repo_root)

    mod.DummyLeaseProvider = DummyLeaseProvider  # type: ignore[attr-defined]
    sys.modules["fake_custom_lease_mod"] = mod
    try:
        policy_dir = repo / ".cns-local"
        policy_dir.mkdir(parents=True, exist_ok=True)
        (policy_dir / "policy.json").write_text(
            json.dumps({"allowed_lease_providers": [spec]}),
            encoding="utf-8",
        )
        loaded = cns_remote_lease_provider.load_lease_provider(repo, {"leases": {"provider": spec}})
        assert isinstance(loaded, DummyLeaseProvider)
    finally:
        sys.modules.pop("fake_custom_lease_mod", None)


# ---------------------------------------------------------------------------
# 6. GitRefBoardTransport & HttpBoardRelayTransport (PRIV-06 + Quota)
# ---------------------------------------------------------------------------


def test_git_ref_board_transport_priv06_and_quota(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    tx = cns_board_relay.GitRefBoardTransport(
        repo,
        config={"pod_id": "pod-01", "max_unacked_critical_per_agent": 2},
    )
    assert isinstance(tx, cns_board.BoardTransportSPI)

    tx.on_presence_updated({"session_key": "s1", "agent": "w1", "pod_id": "pod-01", "scope_id": "public"})
    tx.on_presence_updated({"session_key": "s_priv", "agent": "secret", "pod_id": "pod-01", "scope_id": "local_private"})

    # Public + private messages
    tx.on_channel_message_posted(
        "squad-1",
        {"id": "m1", "from": "w1", "kind": "directive", "priority": "critical", "body": "crit 1", "scope_id": "public"},
    )
    tx.on_channel_message_posted(
        "squad-1",
        {"id": "m2", "from": "w1", "kind": "directive", "priority": "critical", "body": "crit 2", "scope_id": "public"},
    )
    # Third unacked critical from same non-leader spills to overflow (NOT dropped)
    tx.on_channel_message_posted(
        "squad-1",
        {"id": "m3", "from": "w1", "kind": "directive", "priority": "critical", "body": "crit 3", "scope_id": "public"},
    )
    # local_private and repo_private messages MUST NOT be written to public Git refs
    tx.on_channel_message_posted(
        "squad-1",
        {"id": "m_priv", "from": "w1", "kind": "note", "body": "TOP SECRET", "scope_id": "local_private"},
    )
    tx.on_channel_message_posted(
        "squad-1",
        {"id": "m_rpriv", "from": "w1", "kind": "note", "body": "INTERNAL", "visibility": "repo_private"},
    )

    presence, messages = tx.pull_remote()
    assert "s1" in presence
    assert "s_priv" not in presence
    ids = {m["id"] for m in messages}
    assert {"m1", "m2"} == ids
    assert "m_priv" not in ids
    assert "m_rpriv" not in ids

    overflow = tx.pull_channel_overflow("squad-1")
    assert [m["id"] for m in overflow] == ["m3"]
    assert overflow[0]["overflow_reason"] == "priority_quota_exceeded"

    since = tx.pull_channel_remote("squad-1", since_seq=1)
    assert len(since) == 1
    assert since[0]["id"] == "m2"


def test_http_board_relay_transport_ssrf_priv06_and_quota(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)

    with pytest.raises(cns_board.BoardPolicyError):
        cns_board_relay.HttpBoardRelayTransport(repo, config={"base_url": "https://relay.example.com"})
    with pytest.raises(cns_remote_transport.RemoteTransportSSRFError):
        cns_board_relay.HttpBoardRelayTransport(
            repo,
            config={"base_url": "http://relay.example.com", "allowed_hosts": ["relay.example.com"]},
            transport=lambda *a: (200, {}),
        )

    sent: list[dict] = []

    def fake_transport(method: str, url: str, payload: dict | None, _headers: dict[str, str]):
        if method == "POST":
            sent.append({"url": url, "payload": payload})
            return 200, {"ok": True}
        if url.endswith("/v1/board/pull"):
            return 200, {
                "presence": {
                    "pub": {"agent": "a1", "scope_id": "public"},
                    "priv": {"agent": "secret", "scope_id": "local_private"},
                },
                "messages": [
                    {"id": "h1", "from": "owner", "sender_type": "human_owner", "priority": "critical", "seq": 1},
                    {"id": "h2", "from": "owner", "sender_type": "human_owner", "priority": "critical", "seq": 2},
                    {"id": "a1", "from": "bot", "priority": "critical", "seq": 3},
                    {"id": "a2", "from": "bot", "priority": "critical", "seq": 4},
                    {"id": "p1", "from": "bot", "scope_id": "local_private", "seq": 5},
                ],
            }
        return 200, {
            "messages": [
                {"id": "c1", "from": "bot", "seq": 1},
                {"id": "c2", "from": "bot", "seq": 2},
            ]
        }

    relay = cns_board_relay.HttpBoardRelayTransport(
        repo,
        config={
            "base_url": "https://relay.example.com",
            "allowed_hosts": ["relay.example.com"],
            "max_unacked_critical_per_agent": 1,
        },
        transport=fake_transport,
    )
    assert isinstance(relay, cns_board.BoardTransportSPI)

    # Private message is blocked from outbound POST
    relay.on_channel_message_posted("g", {"id": "secret-1", "scope_id": "local_private"})
    assert len(sent) == 0

    # Non-leader quota overflow marked (never silently dropped)
    relay.on_channel_message_posted("g", {"id": "b1", "from": "bot", "priority": "critical"})
    relay.on_channel_message_posted("g", {"id": "b2", "from": "bot", "priority": "critical"})
    assert sent[0]["payload"]["overflow"] is False
    assert sent[1]["payload"]["overflow"] is True

    # Pull preserves human_owner criticals unconditionally, filters local_private, spills bot overflow
    presence, msgs = relay.pull_remote()
    assert set(presence.keys()) == {"pub"}
    msg_ids = {m["id"] for m in msgs}
    assert {"h1", "h2", "a1"} == msg_ids
    assert any(m["id"] == "a2" for m in relay.last_overflow)

    ch_msgs = relay.pull_channel_remote("global", since_seq=1)
    assert [m["id"] for m in ch_msgs] == ["c2"]


# ---------------------------------------------------------------------------
# 7. Round-1 Adversarial Polish Regression Tests (#11 + #12)
# ---------------------------------------------------------------------------


def test_fleet_control_schema_booleans_kill_switch_clear_and_paused_scopes(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    cns_multipod.register_pod_heartbeat(
        repo,
        pod_id="pod-a",
        domain="core",
        active_agents=12,
        max_agents_hint=50,
        mirror_health={"healthy": True, "ref_format": "reftable"},
    )
    cns_multipod.register_pod_heartbeat(
        repo,
        pod_id="pod-b",
        domain="math",
        active_agents=8,
        max_agents_hint=50,
    )

    # Pause global, then clear kill switch -> persisted global.state clears to "active"
    p_glob = cns_multipod.control_fleet_pods(repo, scope="global", action="pause", actor="owner")
    assert p_glob["control"]["global"]["state"] == "paused"
    assert p_glob["control"]["global"]["paused"] is True
    assert p_glob["control"]["global"]["kill_switch"] is False
    assert p_glob["control"]["global"]["throttled"] is False

    listed_paused = cns_multipod.list_fleet_pods(repo)
    assert listed_paused["control"]["global"]["paused"] is True
    assert listed_paused["control"]["global"]["kill_switch"] is False
    assert listed_paused["summary"]["paused_scopes"] == 1

    cleared = cns_multipod.control_fleet_pods(repo, scope="global", action="kill_switch_clear", actor="owner")
    assert cleared["state"]["paused"] is False
    assert cleared["control"]["global"]["state"] == "active"
    assert cleared["control"]["global"]["paused"] is False
    assert cleared["control"]["global"]["kill_switch"] is False

    # Trigger global kill switch -> booleans match kill_switch_active
    ks = cns_multipod.control_fleet_pods(
        repo,
        scope="global",
        action="kill_switch_trigger",
        actor="owner",
        confirm_token="YES_KILL",
    )
    assert ks["control"]["global"]["kill_switch"] is True
    assert ks["control"]["global"]["paused"] is True
    assert ks["control"]["global"]["state"] == "killed"
    listed_ks = cns_multipod.list_fleet_pods(repo)
    assert listed_ks["control"]["global"]["kill_switch"] is True
    assert listed_ks["control"]["global"]["paused"] is True
    assert listed_ks["summary"]["paused_scopes"] == 1

    cns_multipod.control_fleet_pods(repo, scope="global", action="kill_switch_clear", actor="owner")

    # Domain kill + pod pause BOTH count in paused_scopes and expose normalized booleans
    d_kill = cns_multipod.control_fleet_pods(
        repo,
        scope="domain",
        target_id="math",
        action="kill_switch_trigger",
        actor="owner",
        confirm_token="MATH_KILL",
    )
    assert d_kill["control"]["domains"]["math"]["kill_switch"] is True
    assert d_kill["control"]["domains"]["math"]["paused"] is True
    p_pause = cns_multipod.control_fleet_pods(
        repo,
        scope="pod",
        target_id="pod-a",
        action="pause",
        actor="owner",
    )
    assert p_pause["control"]["pods"]["pod-a"]["paused"] is True
    assert p_pause["control"]["pods"]["pod-a"]["kill_switch"] is False

    listed_both = cns_multipod.list_fleet_pods(repo)
    assert listed_both["summary"]["paused_scopes"] == 2
    assert listed_both["control"]["domains"]["math"]["state"] == "killed"
    assert listed_both["control"]["domains"]["math"]["paused"] is True
    assert listed_both["control"]["pods"]["pod-a"]["state"] == "paused"
    assert listed_both["control"]["pods"]["pod-a"]["paused"] is True


def test_fleet_control_priv06_filters_response_and_guards_domain_and_unregistered_pod(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    pub_viewer = cns_storage.ViewerContext(
        viewer_id="pub_op",
        visible=frozenset({cns_storage.SCOPE_PUBLIC}),
    )

    cns_multipod.register_pod_heartbeat(repo, pod_id="pub-1", domain="shared", active_agents=5, scope_id="public")
    cns_multipod.register_pod_heartbeat(
        repo, pod_id="priv-1", domain="shared", active_agents=7, scope_id=cns_storage.SCOPE_LOCAL_PRIVATE
    )
    cns_multipod.register_pod_heartbeat(
        repo, pod_id="priv-2", domain="secret_dom", active_agents=3, scope_id=cns_storage.SCOPE_LOCAL_PRIVATE
    )

    # Admin pauses private pod & unregistered private pod control entry
    cns_multipod.control_fleet_pods(repo, scope="pod", target_id="priv-1", action="pause", actor="owner")
    # Seed an unregistered private pod entry in control.json
    ctrl_path = cns_multipod._control_path(repo)
    ctrl_doc = json.loads(cns_board._spi_read_text(repo, ctrl_path))
    ctrl_doc["pods"]["unreg-secret"] = {
        "state": "paused",
        "scope_id": cns_storage.SCOPE_LOCAL_PRIVATE,
        "reason": "classified",
    }
    ctrl_doc["domains"]["unreg-secret-dom"] = {
        "state": "paused",
        "scope_id": cns_storage.SCOPE_LOCAL_PRIVATE,
        "reason": "classified-dom",
    }
    cns_board._spi_write_json(repo, ctrl_path, ctrl_doc, scope_id=cns_storage.SCOPE_LOCAL_PRIVATE, indent=2)

    # Narrowed viewer controlling a public pod gets filtered control map & audit_trail
    pub_res = cns_multipod.control_fleet_pods(
        repo, scope="pod", target_id="pub-1", action="throttle", throttle_factor=0.5, actor="pub_op", viewer=pub_viewer
    )
    assert "priv-1" not in pub_res["control"]["pods"]
    assert "unreg-secret" not in pub_res["control"]["pods"]
    assert "unreg-secret-dom" not in pub_res["control"]["domains"]
    assert "pub-1" in pub_res["control"]["pods"]
    assert all(e.get("target_id") not in ("priv-1", "unreg-secret") for e in pub_res["control"]["audit_trail"])

    # Narrowed viewer cannot overwrite unregistered private pod control entry
    with pytest.raises(PermissionError):
        cns_multipod.control_fleet_pods(
            repo, scope="pod", target_id="unreg-secret", action="resume", actor="pub_op", viewer=pub_viewer
        )

    # Narrowed viewer cannot control a mixed domain containing any private pod
    with pytest.raises(PermissionError):
        cns_multipod.control_fleet_pods(
            repo, scope="domain", target_id="shared", action="pause", actor="pub_op", viewer=pub_viewer
        )

    # Narrowed viewer cannot control a private unregistered domain entry
    with pytest.raises(PermissionError):
        cns_multipod.control_fleet_pods(
            repo, scope="domain", target_id="unreg-secret-dom", action="resume", actor="pub_op", viewer=pub_viewer
        )


def test_register_pod_heartbeat_preserves_existing_telemetry_and_dual_epoch(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    first = cns_multipod.register_pod_heartbeat(
        repo,
        pod_id="pod-t",
        domain="core",
        active_agents=77,
        max_agents_hint=300,
        cortex_sync_lag_s=1.2,
        mirror_health={"healthy": True, "ref_format": "reftable"},
    )["pod"]
    assert first["heartbeat_epoch"] == first["last_heartbeat_epoch"]
    assert first["active_agents"] == 77
    assert first["max_agents_hint"] == 300
    assert first["mirror_health"] == {"healthy": True, "ref_format": "reftable"}

    # Second heartbeat omits optional telemetry -> preserves prior values instead of clobbering
    second = cns_multipod.register_pod_heartbeat(
        repo,
        pod_id="pod-t",
        domain="core",
        cortex_sync_lag_s=2.5,
    )["pod"]
    assert second["active_agents"] == 77
    assert second["max_agents_hint"] == 300
    assert second["mirror_health"] == {"healthy": True, "ref_format": "reftable"}
    assert second["cortex_sync_lag_s"] == 2.5
    assert second["heartbeat_epoch"] == second["last_heartbeat_epoch"]

    # Brand-new pod with omitted telemetry gets defaults (0 / 200 / None)
    fresh = cns_multipod.register_pod_heartbeat(repo, pod_id="pod-new", domain="core")["pod"]
    assert fresh["active_agents"] == 0
    assert fresh["max_agents_hint"] == 200
    assert fresh["mirror_health"] is None
    assert fresh["heartbeat_epoch"] == fresh["last_heartbeat_epoch"]


def test_federated_refs_config_and_opt_in_depth4_orchestrator_policy(tmp_path: Path) -> None:
    cfg = {"storage": {"mode": "federated_refs"}}
    assert "federated_refs" in cns_config.VALID_STORAGE_MODES
    assert cns_config.validate_storage_config(cfg) == []
    assert cns_config.load_storage_config(cfg)["mode"] == "federated_refs"
    assert cns_config.load_reclaim_config(cfg)["auto_reclaim_enabled"] is True
    assert cns_config.load_leases_config(cfg)["auto_reclaim_enabled"] is True

    repo = _init_repo(tmp_path)
    # Without Master/Parent explicit max_escalation_depth, opt-in depth=4 is NOT clamped to 3
    pol4, _meta4 = cns_orchestrator._effective_policy_impl(
        repo,
        project_cfg={"orchestrator": {"enabled": True, "max_escalation_depth": 4}},
        master_policy={},
        parent_policy={},
    )
    assert pol4["max_escalation_depth"] == 4
    assert not any(c["field"] == "max_escalation_depth" for c in pol4["clamped_overrides"])

    # With explicit Master max_escalation_depth=3, depth=4 IS strictly clamped to 3
    pol_clamped, _meta_c = cns_orchestrator._effective_policy_impl(
        repo,
        project_cfg={"orchestrator": {"enabled": True, "max_escalation_depth": 4}},
        master_policy={"max_escalation_depth": 3},
        parent_policy={},
    )
    assert pol_clamped["max_escalation_depth"] == 3
    assert any(c["field"] == "max_escalation_depth" for c in pol_clamped["clamped_overrides"])


def test_board_relay_dedup_cas_exhaustion_overflow_cap_and_quota_reset(tmp_path: Path, monkeypatch) -> None:
    repo = _init_repo(tmp_path)

    # 1. HttpBoardRelayTransport double-dispatch dedup across on_message_posted & on_channel_message_posted
    posts: list[dict] = []

    def fake_http(method: str, url: str, payload: dict | None, _headers: dict[str, str]):
        if method == "POST":
            posts.append(payload)
            return 200, {"ok": True}
        return 200, {"messages": []}

    http_tx = cns_board_relay.HttpBoardRelayTransport(
        repo,
        config={
            "base_url": "https://relay.example.com",
            "allowed_hosts": ["relay.example.com"],
            "max_unacked_critical_per_agent": 2,
        },
        transport=fake_http,
    )
    entry = {"id": "dup-1", "from": "bot", "channel": "global", "priority": "critical", "body": "alert"}
    http_tx.on_message_posted(entry)
    http_tx.on_channel_message_posted("sharded-ch", entry)
    assert len(posts) == 1
    assert http_tx._sent_per_sender_critical["bot"] == 1

    # Second distinct critical hits quota=2, third overflows; reset restores quota
    http_tx.on_channel_message_posted("g", {"id": "c2", "from": "bot", "priority": "critical"})
    http_tx.on_channel_message_posted("g", {"id": "c3", "from": "bot", "priority": "critical"})
    assert posts[-1]["overflow"] is True
    http_tx.reset_sender_critical_quota("bot")
    http_tx.on_channel_message_posted("g", {"id": "c4", "from": "bot", "priority": "critical"})
    assert posts[-1]["overflow"] is False

    # Cap last_overflow at MAX_OVERFLOW_HISTORY (500)
    http_tx._record_overflow([{"id": f"ov-{i}"} for i in range(650)])
    assert len(http_tx.last_overflow) == cns_board_relay.MAX_OVERFLOW_HISTORY
    assert http_tx.last_overflow[0]["id"] == "ov-150"
    assert http_tx.last_overflow[-1]["id"] == "ov-649"

    # 2. GitRefBoardTransport dedup across on_message_posted & on_channel_message_posted
    git_tx = cns_board_relay.GitRefBoardTransport(repo, config={"pod_id": "pod-d"})
    g_entry = {"id": "gdup-1", "from": "bot", "channel": "global", "body": "once"}
    git_tx.on_message_posted(g_entry)
    git_tx.on_channel_message_posted("sharded-ch", g_entry)
    _pres, pulled = git_tx.pull_remote()
    assert [m["id"] for m in pulled] == ["gdup-1"]
    assert len(git_tx.pull_channel_remote("sharded-ch")) == 0

    # 3. GitRefBoardTransport raises RuntimeError on CAS retry exhaustion
    monkeypatch.setattr(git_tx, "_write_ref_cas", lambda *a, **kw: (False, "simulated conflict"))
    git_tx._cas_retries = 2
    with pytest.raises(RuntimeError, match="CAS retry budget exhausted"):
        git_tx.on_presence_updated({"session_key": "s-fail", "agent": "w", "scope_id": "public"})
    with pytest.raises(RuntimeError, match="CAS retry budget exhausted"):
        git_tx.on_channel_message_posted("ch-fail", {"id": "m-fail", "from": "w", "scope_id": "public"})


def test_lease_provider_corrupt_blob_skew_grace_and_server_now_fence(tmp_path: Path, monkeypatch) -> None:
    src = _init_repo(tmp_path, "src")
    mirror = tmp_path / "mirror.git"
    cns_multipod.init_pod_mirror(mirror, src, prefer_reftable=False)
    prov = cns_remote_lease_provider.GitRefLeaseProvider(mirror, repo_root=src, clock_skew_grace_s=60)
    res = cns_storage.ObjRef("git", "default", "EPIC_066/CORRUPT")

    # 1. Corrupt existing lease blob fails closed (never resets fencing_token to 1)
    ref_name = cns_remote_lease_provider._lease_ref_for(res)
    blob_oid = subprocess.run(
        ["git", "hash-object", "-w", "--stdin"],
        cwd=mirror,
        input=b"{not valid json",
        capture_output=True,
        check=True,
    ).stdout.decode().strip()
    tree_oid = subprocess.run(
        ["git", "mktree"],
        cwd=mirror,
        input=f"100644 blob {blob_oid}\t{cns_remote_lease_provider.LEASE_BLOB_NAME}\n".encode(),
        capture_output=True,
        check=True,
    ).stdout.decode().strip()
    commit_oid = subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit-tree", tree_oid],
        cwd=mirror,
        input=b"corrupt\n",
        capture_output=True,
        check=True,
    ).stdout.decode().strip()
    _git(mirror, "update-ref", ref_name, commit_oid)

    with pytest.raises(cns_storage_leases.LeaseError, match="Corrupt JSON lease blob"):
        prov.acquire(res, holder="agent-x", ttl_s=120)

    # 2. 60s clock_skew_grace_s blocks premature takeover after TTL expiry
    res2 = cns_storage.ObjRef("git", "default", "EPIC_066/SKEW")
    now_t = [10_000.0]
    monkeypatch.setattr(cns_remote_lease_provider.time, "time", lambda: now_t[0])
    rec = prov.acquire(res2, holder="pod-a", ttl_s=60)
    assert rec.expires_at_epoch == 10_060.0
    # 30s past expiry is still within 60s grace -> blocked
    now_t[0] = 10_090.0
    with pytest.raises(cns_storage_leases.LeaseConflictError):
        prov.acquire(res2, holder="pod-b", ttl_s=60)
    # 61s past expiry -> takeover allowed, fencing_token increments
    now_t[0] = 10_121.0
    rec2 = prov.acquire(res2, holder="pod-b", ttl_s=60)
    assert rec2.fencing_token == 2

    # 3. HttpLeaseProvider.fence_check prefers server_now_epoch over client wall clock
    monkeypatch.setattr(cns_remote_lease_provider.time, "time", lambda: 100.0)

    def fake_server_clock(method: str, url: str, payload: dict | None, _headers: dict[str, str]):
        if method == "POST" and url.endswith("/v1/leases/fence"):
            return 404, {"error": "not implemented"}
        if method == "GET" and "/v1/leases/inspect" in url:
            return 200, {
                "server_now_epoch": 500.0,
                "lease": {
                    "holder": "pod-b",
                    "fencing_token": 2,
                    "status": "active",
                    "ttl_s": 60,
                    "acquired_at_epoch": 300.0,
                    "renewed_at_epoch": 300.0,
                    "expires_at_epoch": 400.0,
                    "lease_id": "id-skew",
                },
            }
        return 404, {}

    http_prov = cns_remote_lease_provider.HttpLeaseProvider(
        "https://leases.example.com",
        repo_root=src,
        allowed_hosts=["leases.example.com"],
        transport=fake_server_clock,
    )
    verdict = http_prov.fence_check(res2, holder="pod-b", fencing_token=2)
    assert verdict.allowed is False


def test_merge_train_backing_scope_and_refresh_on_re_promote(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    _make_branch(repo, "feat/refresh", {"r.txt": "v1\n"})
    r1_sha = _receipt_for("r1")
    enq1 = cns_merge_train.enqueue_branch(
        repo,
        "feat/refresh",
        tier="squad",
        verify_receipt_sha=r1_sha,
        scope_id="public",
        owns_paths=["a.py"],
    )
    assert enq1["status"] == "enqueued"
    oid_v1 = enq1["entry"]["commit_oid"]

    # Advance branch and re-enqueue with new receipt, owns_paths, and stricter scope
    _git(repo, "checkout", "feat/refresh")
    (repo / "r.txt").write_text("v2\n", encoding="utf-8")
    _git(repo, "add", "r.txt")
    _git(repo, "commit", "-m", "v2")
    oid_v2 = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "main")
    assert oid_v2 != oid_v1

    r2_sha = _receipt_for("r2")
    enq2 = cns_merge_train.enqueue_branch(
        repo,
        "feat/refresh",
        tier="squad",
        verify_receipt_sha=r2_sha,
        scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
        owns_paths=["a.py", "b.py"],
    )
    assert enq2["status"] == "refreshed"
    assert enq2["entry"]["commit_oid"] == oid_v2
    assert enq2["entry"]["verify_receipt_sha"] == r2_sha
    assert enq2["entry"]["owns_paths"] == ["a.py", "b.py"]
    assert enq2["entry"]["scope_id"] == cns_storage.SCOPE_LOCAL_PRIVATE

    # Verify via merge train status filtering that pub viewer cannot see the private queued entry
    pub_viewer = cns_storage.ViewerContext(
        viewer_id="pub",
        visible=frozenset({cns_storage.SCOPE_PUBLIC}),
    )
    assert cns_merge_train.get_merge_train_status(repo, tier="squad", viewer=pub_viewer)["queue_length"] == 0
    assert cns_merge_train.get_merge_train_status(repo, tier="squad")["queue_length"] == 1
    # Verify underlying SPI backing scope is local_private via _save_state_unlocked spy
    recorded_scopes: list[str] = []
    orig_write = cns_board._spi_write_json

    def spy_write(root, path, data, *, scope_id=cns_storage.SCOPE_PUBLIC, indent=2):
        recorded_scopes.append(scope_id)
        return orig_write(root, path, data, scope_id=scope_id, indent=indent)

    cns_board._spi_write_json = spy_write
    try:
        st = cns_merge_train._load_state_unlocked(repo, "squad")
        cns_merge_train._save_state_unlocked(repo, "squad", st)
    finally:
        cns_board._spi_write_json = orig_write
    assert recorded_scopes == [cns_storage.SCOPE_LOCAL_PRIVATE]
