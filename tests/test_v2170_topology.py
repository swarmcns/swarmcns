"""Comprehensive tests for declarative communication topologies (SwarmCNS v2.17.0, S1-02)."""

from __future__ import annotations

import ast
import concurrent.futures
import os
from pathlib import Path
import sys
import yaml
import pytest

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
if str(FW) not in sys.path:
    sys.path.insert(0, str(FW))

import cns_board  # noqa: E402
import cns_pods  # noqa: E402
import cns_topology  # noqa: E402


def _init_repo(tmp_path: Path, *, cfg: dict | None = None, topo_yaml: str | None = None) -> Path:
    cns_dir = tmp_path / "cns"
    cns_dir.mkdir(parents=True, exist_ok=True)
    if cfg is not None:
        (cns_dir / "cns_repo_config.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
    if topo_yaml is not None:
        (cns_dir / "topology.yaml").write_text(topo_yaml, encoding="utf-8")
    return tmp_path


# ---------------------------------------------------------------------------
# 1. Static hygiene: zero raw IO, zero direct network imports
# ---------------------------------------------------------------------------


def test_cns_topology_zero_raw_io_and_zero_network_imports() -> None:
    topo_path = FW / "cns_topology.py"
    src = topo_path.read_text(encoding="utf-8")
    tree = ast.parse(src, filename=str(topo_path))

    banned_net = {"urllib", "http", "socket", "ssl", "requests", "httpx", "aiohttp", "subprocess", "shutil", "io"}
    raw_methods = {"read_text", "write_text", "read_bytes", "write_bytes", "open", "unlink", "rmdir"}
    raw_os_funcs = {"open", "replace", "rename", "unlink", "remove"}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                assert top not in banned_net, f"Forbidden import {alias.name!r} in cns_topology.py"
        elif isinstance(node, ast.ImportFrom):
            top = (node.module or "").split(".")[0]
            assert top not in banned_net, f"Forbidden import from {node.module!r} in cns_topology.py"
        elif isinstance(node, ast.Call):
            fn = node.func
            if isinstance(fn, ast.Name):
                assert fn.id != "open", "Raw open() forbidden in cns_topology.py"
                assert not fn.id.startswith("atomic_write_"), f"Direct {fn.id} forbidden in cns_topology.py"
            elif isinstance(fn, ast.Attribute):
                assert fn.attr not in raw_methods, f"Raw IO method .{fn.attr}() forbidden in cns_topology.py"
                if isinstance(fn.value, ast.Name) and fn.value.id == "os":
                    assert fn.attr not in raw_os_funcs, f"Raw os.{fn.attr}() forbidden in cns_topology.py"


# ---------------------------------------------------------------------------
# 2. Presets, Chord Expander, /cns-panel Mapping & Strict Validation
# ---------------------------------------------------------------------------


def test_builtin_presets_and_chord_expander_edges() -> None:
    for preset in ("peer_to_peer_groups", "hierarchical", "debate", "relay"):
        spec = cns_topology.build_preset_topology(preset, num_groups=8, expander_degree=2)
        assert spec.preset == preset
        assert spec.schema_version == 1
        assert spec.roles

    p2p = cns_topology.build_preset_topology("peer_to_peer_groups", num_groups=8, expander_degree=2)
    edges = set(p2p.chord_edges)
    # Deterministic g_i -> g_{(i + 2^k) mod G} for k in {0, 1}
    for i in range(8):
        assert (f"g{i}", f"g{(i + 1) % 8}") in edges
        assert (f"g{i}", f"g{(i + 2) % 8}") in edges
        # O(1) out-degree bounded by expander_degree
        out_deg = sum(1 for s, _ in edges if s == f"g{i}")
        assert out_deg <= 2
    assert cns_topology.check_group_edge_allowed(p2p, "g0", "g0") is True
    assert cns_topology.check_group_edge_allowed(p2p, "g0", "g1") is True
    assert cns_topology.check_group_edge_allowed(p2p, "g0", "g2") is True
    assert cns_topology.check_group_edge_allowed(p2p, "g0", "g5") is False


def test_panel_format_topology_mapping() -> None:
    assert cns_topology.resolve_panel_topology_preset("formal_debate") == "debate"
    assert cns_topology.resolve_panel_topology_preset("roundtable") == "peer_to_peer_groups"
    assert cns_topology.resolve_panel_topology_preset("open_dialectic") == "hierarchical"
    assert cns_topology.resolve_panel_topology_preset("advisory_review") == "relay"

    panel_spec = cns_topology.build_panel_topology("formal_debate", epoch=3)
    assert panel_spec.preset == "debate"
    assert panel_spec.epoch == 3
    assert panel_spec.source == "panel:formal_debate"

    with pytest.raises(cns_topology.TopologyValidationError):
        cns_topology.resolve_panel_topology_preset("unknown_format")


def test_config_precedence_and_tier0_bypass(tmp_path: Path) -> None:
    # Unconfigured Tier-0 repo returns None
    _init_repo(tmp_path, cfg={"project": {"name": "solo"}})
    assert cns_topology.load_topology(tmp_path) is None

    # Inline topology block in cns_repo_config.yaml
    inline_cfg = {
        "topology": {
            "schema_version": 1,
            "preset": "relay",
            "epoch": 2,
        }
    }
    (tmp_path / "cns" / "cns_repo_config.yaml").write_text(yaml.safe_dump(inline_cfg), encoding="utf-8")
    loaded = cns_topology.load_topology(tmp_path)
    assert loaded is not None and loaded.preset == "relay" and loaded.epoch == 2

    # cns/topology.yaml overrides inline block
    (tmp_path / "cns" / "topology.yaml").write_text(
        yaml.safe_dump({"schema_version": 1, "preset": "debate", "epoch": 4}),
        encoding="utf-8",
    )
    loaded = cns_topology.load_topology(tmp_path)
    assert loaded is not None and loaded.preset == "debate" and loaded.epoch == 4

    # Explicit topology_file overrides cns/topology.yaml
    explicit = tmp_path / "custom_topo.yaml"
    explicit.write_text(
        yaml.safe_dump({"schema_version": 1, "preset": "hierarchical", "epoch": 7}),
        encoding="utf-8",
    )
    loaded = cns_topology.load_topology(tmp_path, topology_file=explicit)
    assert loaded is not None and loaded.preset == "hierarchical" and loaded.epoch == 7


def test_validation_rejects_bad_roles_budgets_cycles_exec_keys_and_symlinks(tmp_path: Path) -> None:
    # Unknown role in direct
    with pytest.raises(cns_topology.TopologyValidationError, match="unknown role"):
        cns_topology.validate_topology_dict({
            "schema_version": 1,
            "preset": "custom",
            "roles": {"a": {"direct": ["ghost"]}},
        })

    # Negative budget
    with pytest.raises(cns_topology.TopologyValidationError, match="non-negative"):
        cns_topology.validate_topology_dict({
            "schema_version": 1,
            "preset": "custom",
            "roles": {"a": {"max_sends": -1}},
        })

    # max_chars > MAX_MESSAGE_BYTES
    with pytest.raises(cns_topology.TopologyValidationError, match="<="):
        cns_topology.validate_topology_dict({
            "schema_version": 1,
            "preset": "custom",
            "roles": {"a": {"max_chars": 9999}},
        })

    # Hierarchical cycle
    with pytest.raises(cns_topology.TopologyValidationError, match="Cycle"):
        cns_topology.validate_topology_dict({
            "schema_version": 1,
            "preset": "hierarchical",
            "roles": {
                "director": {"direct": ["manager"]},
                "manager": {"direct": ["worker"]},
                "worker": {"direct": ["director"]},
            },
        })

    # additionalProperties: false
    with pytest.raises(cns_topology.TopologyValidationError, match="additionalProperties"):
        cns_topology.validate_topology_dict({
            "schema_version": 1,
            "preset": "debate",
            "unexpected_key": 123,
        })

    # Executable key rejected
    with pytest.raises(cns_topology.TopologyValidationError, match="executable"):
        cns_topology.validate_topology_dict({
            "schema_version": 1,
            "preset": "custom",
            "roles": {"a": {"post": ["status"]}},
            "channels": {"status": {"command": "echo nope"}},
        })

    # Executable suffix rejected
    _init_repo(tmp_path)
    bad_py = tmp_path / "topo.py"
    bad_py.write_text("schema_version: 1\n", encoding="utf-8")
    with pytest.raises(cns_topology.TopologyValidationError, match="Executable"):
        cns_topology.load_topology(tmp_path, topology_file=bad_py)

    # Symlink rejected
    real = tmp_path / "real.yaml"
    real.write_text(yaml.safe_dump({"schema_version": 1, "preset": "debate"}), encoding="utf-8")
    sym = tmp_path / "cns" / "topology.yaml"
    os.symlink(real, sym)
    with pytest.raises(cns_topology.TopologyValidationError, match="Symlink"):
        cns_topology.load_topology(tmp_path)
    sym.unlink()

    # Over-size (>64 KiB) rejected
    big = tmp_path / "big.yaml"
    big.write_text("schema_version: 1\npreset: debate\n# " + ("x" * 70000) + "\n", encoding="utf-8")
    with pytest.raises(cns_topology.TopologyValidationError, match="max size"):
        cns_topology.load_topology(tmp_path, topology_file=big)

    # Over-lines (>500 lines) rejected
    many = tmp_path / "many.yaml"
    many.write_text("schema_version: 1\npreset: debate\n" + ("# line\n" * 510), encoding="utf-8")
    with pytest.raises(cns_topology.TopologyValidationError, match="max lines"):
        cns_topology.load_topology(tmp_path, topology_file=many)


# ---------------------------------------------------------------------------
# 3. Pure Finite Gate (192 states) & Lean #118 Parity Check
# ---------------------------------------------------------------------------


def test_evaluate_topology_access_gate_192_states_and_lean_parity() -> None:
    seen = 0
    for k in ("post", "read", "model_call"):
        for h in (False, True):
            for s in (False, True):
                for e in (False, True):
                    for b in (False, True):
                        for m in (False, True):
                            for sc in (False, True):
                                dec = cns_topology.evaluate_topology_access_gate(k, h, s, e, b, m, sc)
                                seen += 1
                                if not sc:
                                    assert dec == "deny_scope_widening"
                                elif h:
                                    assert dec == "allow_owner_override"
                                elif not s:
                                    assert dec == "deny_spoofed_sender"
                                elif not e:
                                    assert dec == "deny_channel_disallowed"
                                elif not b:
                                    assert dec == "deny_budget_exhausted"
                                elif k == "model_call" and not m:
                                    assert dec == "deny_model_disallowed"
                                else:
                                    assert dec == "allow"
    assert seen == 192

    lean_path = ROOT / "formal" / "lean" / "CnsFormal" / "TopologyAccessGateMatrix.lean"
    lean_text = lean_path.read_text(encoding="utf-8")
    assert "sorry" not in lean_text
    assert "axiom" not in lean_text
    assert lean_text.count("  | TopologyActionKind.") == 192


# ---------------------------------------------------------------------------
# 4. Board Enforcement (S4 Identity, Edges, Budgets, Model, Scope, Override)
# ---------------------------------------------------------------------------


def test_board_tier0_unconfigured_bypass(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    posted = cns_board.post_message(tmp_path, from_agent="free-agent", message="hello world", to="@all")
    assert posted["from_agent"] == "free-agent"
    msgs = cns_board.read_messages(tmp_path, for_agent="free-agent")
    assert len(msgs) == 1
    assert "hello world" in msgs[0]["message"]


def test_board_topology_enforcement_and_denial_audit(tmp_path: Path) -> None:
    topo = {
        "schema_version": 1,
        "preset": "custom",
        "epoch": 5,
        "enforce_sender_binding": True,
        "channels": {
            "public_feed": {"max_scope": "public"},
            "internal_ops": {"max_scope": "local_private", "allowed_roles": ["lead", "worker"]},
            "restricted": {"max_scope": "local_private", "allowed_roles": ["lead"]},
        },
        "roles": {
            "lead": {
                "direct": ["worker"],
                "read": ["all", "public_feed", "internal_ops", "restricted"],
                "post": ["all", "public_feed", "internal_ops", "restricted"],
                "max_cost_tier": "frontier",
                "max_sends": 10,
                "max_chars": 2048,
                "max_read": 50,
                "max_read_chars": 16384,
            },
            "worker": {
                "direct": ["lead"],
                "read": ["internal_ops", "public_feed"],
                "post": ["internal_ops", "public_feed"],
                "max_cost_tier": "low",
                "max_sends": 2,
                "max_chars": 40,
                "max_read": 2,
                "max_read_chars": 50,
            },
        },
    }
    _init_repo(tmp_path, topo_yaml=yaml.safe_dump(topo))

    b_worker = cns_topology.register_sender_binding(tmp_path, agent_id="w1", role="worker")
    b_lead = cns_topology.register_sender_binding(tmp_path, agent_id="l1", role="lead")
    assert b_worker.topology_epoch == 5
    assert b_lead.topology_epoch == 5

    # Unbound sender denied (spoofed_sender)
    with pytest.raises(cns_board.BoardPolicyError, match="spoofed_sender"):
        cns_board.post_message(tmp_path, from_agent="ghost", role="lead", message="hi", channel="restricted")

    # Spoofed role mismatch denied (S4)
    with pytest.raises(cns_board.BoardPolicyError, match="spoofed_sender"):
        cns_board.post_message(tmp_path, from_agent="w1", role="lead", message="hi", channel="restricted")

    # Spoofed from_agent="owner" without verified human_owner sender_type denied!
    with pytest.raises(cns_board.BoardPolicyError, match="spoofed_sender"):
        cns_board.post_message(tmp_path, from_agent="owner", message="fake directive", channel="restricted")

    # Disallowed channel denied
    with pytest.raises(cns_board.BoardPolicyError, match="channel_disallowed"):
        cns_board.post_message(tmp_path, from_agent="w1", message="sneak", channel="restricted")

    # Scope widening denied (local_private -> public channel)
    with pytest.raises(cns_board.BoardPolicyError, match="scope_widening"):
        cns_board.post_message(
            tmp_path,
            from_agent="w1",
            message="secret leak",
            channel="public_feed",
            scope_id="local_private",
        )

    # Char limit exceeded denied
    with pytest.raises(cns_board.BoardPolicyError, match="char_limit_exceeded"):
        cns_board.post_message(tmp_path, from_agent="w1", message="A" * 80, channel="internal_ops")

    # Model tier escalation denied
    with pytest.raises(cns_board.BoardPolicyError, match="model_disallowed"):
        cns_board.post_message(
            tmp_path,
            from_agent="w1",
            message="hi",
            channel="internal_ops",
            cost_tier="frontier",
        )

    # Valid sends succeed up to max_sends=2
    m1 = cns_board.post_message(tmp_path, from_agent="w1", message="msg one ok", channel="internal_ops", cost_tier="low")
    m2 = cns_board.post_message(tmp_path, from_agent="w1", message="msg two ok", to="@l1", channel="internal_ops")
    assert m1["topology_role"] == "worker" and m2["topology_epoch"] == 5

    # 3rd send exhausted
    with pytest.raises(cns_board.BoardPolicyError, match="send_budget_exhausted"):
        cns_board.post_message(tmp_path, from_agent="w1", message="msg three", channel="internal_ops")

    # Verified human_owner override bypasses edge and send cap (still enforces PRIV-06 scope monotonicity!)
    override = cns_board.post_message(
        tmp_path,
        from_agent="owner",
        sender_type="human_owner",
        tool="dashboard",
        message="priority owner directive",
        channel="restricted",
    )
    assert override["owner_override"] is True

    # Owner still cannot widen local_private into public_feed
    with pytest.raises(cns_board.BoardPolicyError, match="scope_widening"):
        cns_board.post_message(
            tmp_path,
            from_agent="owner",
            sender_type="human_owner",
            tool="dashboard",
            message="must not leak",
            channel="public_feed",
            scope_id="local_private",
        )

    # Read enforcement: worker cannot read restricted
    with pytest.raises(cns_board.BoardPolicyError, match="channel_disallowed"):
        cns_board.read_messages(tmp_path, for_agent="w1", channel="restricted")

    # Read enforcement: worker cannot spoof lead role on read
    with pytest.raises(cns_board.BoardPolicyError, match="spoofed_sender"):
        cns_board.read_messages(tmp_path, for_agent="w1", role="lead", channel="restricted")

    # Audit log captures sanitized denial reasons (zero raw message bodies)
    audits = cns_topology.read_denial_audit(tmp_path, limit=50)
    reasons = {r["reason"] for r in audits}
    assert reasons >= {
        "spoofed_sender",
        "channel_disallowed",
        "scope_widening",
        "char_limit_exceeded",
        "model_disallowed",
        "send_budget_exhausted",
    }
    raw_audit_dump = str(audits)
    assert "secret leak" not in raw_audit_dump
    assert "fake directive" not in raw_audit_dump


def test_board_concurrent_send_budget_no_overshoot(tmp_path: Path) -> None:
    topo = {
        "schema_version": 1,
        "preset": "custom",
        "epoch": 1,
        "enforce_sender_binding": True,
        "roles": {
            "worker": {
                "direct": [],
                "read": ["status"],
                "post": ["status"],
                "max_sends": 2,
                "max_chars": 128,
            }
        },
    }
    _init_repo(tmp_path, topo_yaml=yaml.safe_dump(topo))
    cns_topology.register_sender_binding(tmp_path, agent_id="w-race", role="worker")

    def _try_post(i: int) -> bool:
        try:
            cns_board.post_message(tmp_path, from_agent="w-race", message=f"race {i}", channel="status")
            return True
        except cns_board.BoardPolicyError:
            return False

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(_try_post, range(8)))

    assert sum(1 for r in results if r) == 2
    assert sum(1 for r in results if not r) == 6


# ---------------------------------------------------------------------------
# 5. cns_pods.py PRIV-06 Scope Monotonicity Across Topology Edges
# ---------------------------------------------------------------------------


def test_pods_priv06_scope_monotonicity_across_topology_edges(tmp_path: Path) -> None:
    cfg = {
        "pods": {
            "pods": {
                "cloud-w1": {"trust_tier": "untrusted_cloud_worker", "allowed_scopes": ["public", "local_private"]},
                "local-core": {"trust_tier": "trusted", "allowed_scopes": ["public", "repo_private", "local_private"]},
            }
        },
        "topology": {
            "schema_version": 1,
            "preset": "custom",
            "channels": {
                "public_out": {"max_scope": "public"},
                "priv_bus": {"max_scope": "local_private"},
            },
            "roles": {
                "worker": {"read": ["public_out", "priv_bus"], "post": ["public_out", "priv_bus"]},
            },
        },
    }
    _init_repo(tmp_path, cfg=cfg)

    ok_priv, _ = cns_pods.check_pod_topology_scope_edge(cfg, src_scope="local_private", dst_pod="cloud-w1")
    assert ok_priv is False

    ok_pub, _ = cns_pods.check_pod_topology_scope_edge(cfg, src_scope="public", dst_pod="cloud-w1")
    assert ok_pub is True

    topo = cns_topology.load_topology(tmp_path, cfg_data=cfg)
    ok_ch, _ = cns_pods.check_pod_topology_scope_edge(
        cfg, src_scope="local_private", dst_pod="local-core", edge_channel="public_out", topology=topo
    )
    assert ok_ch is False

    msgs = [
        {"id": "1", "scope_id": "public", "channel": "public_out", "message": "pub"},
        {"id": "2", "scope_id": "local_private", "channel": "priv_bus", "message": "secret"},
        {"id": "3", "private": True, "channel": "priv_bus", "message": "secret2"},
        {"id": "4", "scope_id": "repo_private", "channel": "priv_bus", "message": "repo"},
    ]
    cloud_msgs = cns_pods.filter_messages_for_pod(tmp_path, cfg, "cloud-w1", msgs, topology=topo)
    assert [m["id"] for m in cloud_msgs] == ["1"]

    local_msgs = cns_pods.filter_messages_for_pod(tmp_path, cfg, "local-core", msgs, topology=topo)
    assert [m["id"] for m in local_msgs] == ["1", "2", "3", "4"]


def test_read_caps_stale_epoch_and_describe_status(tmp_path: Path) -> None:
    topo = {
        "schema_version": 1,
        "preset": "custom",
        "epoch": 3,
        "enforce_sender_binding": True,
        "channels": {
            "feed": {"max_scope": "public"},
        },
        "roles": {
            "writer": {
                "direct": ["reader"],
                "read": ["feed"],
                "post": ["feed"],
                "max_sends": 10,
                "max_chars": 100,
                "max_read": 5,
                "max_read_chars": 500,
            },
            "reader": {
                "direct": [],
                "read": ["feed"],
                "post": [],
                "max_sends": 0,
                "max_chars": 100,
                "max_read": 2,
                "max_read_chars": 35,
            },
        },
    }
    _init_repo(tmp_path, topo_yaml=yaml.safe_dump(topo))
    cns_topology.register_sender_binding(tmp_path, agent_id="wr", role="writer", topology_epoch=3)
    cns_topology.register_sender_binding(tmp_path, agent_id="rd", role="reader", topology_epoch=3)
    stale_binding = cns_topology.HostSenderBinding(agent_id="wr", role="writer", topology_epoch=2)

    # Stale epoch binding rejected
    with pytest.raises(cns_board.BoardPolicyError, match="spoofed_sender"):
        cns_board.post_message(
            tmp_path, from_agent="wr", message="stale", channel="feed", sender_binding=stale_binding
        )

    # Post 3 messages of 20 chars each -> reader max_read_chars=35 caps to 1 newest message
    cns_board.post_message(tmp_path, from_agent="wr", message="1" * 20, channel="feed")
    cns_board.post_message(tmp_path, from_agent="wr", message="2" * 20, channel="feed")
    cns_board.post_message(tmp_path, from_agent="wr", message="3" * 20, channel="feed")

    read_out = cns_board.read_messages(tmp_path, for_agent="rd", channel="feed", limit=10)
    assert len(read_out) == 1
    assert "3" * 20 in read_out[0]["message"]

    # describe_topology_status summarizes configuration + sanitized denials
    status = cns_topology.describe_topology_status(tmp_path)
    assert status["configured"] is True
    assert status["epoch"] == 3
    assert status["denial_count"] >= 1


# ---------------------------------------------------------------------------
# 6. Cross-Seam Remediation Regressions (v2.17.0 Plane 2 P0/P1)
# ---------------------------------------------------------------------------


def test_channel_delivery_and_unified_topology_read_enforcement(tmp_path: Path) -> None:
    """P0 #2: #channel posts reach authorized readers; all 4 board readers & MCP snapshot enforce topology."""
    import cns_mcp  # noqa: PLC0415

    topo = {
        "schema_version": 1,
        "preset": "hierarchical",
        "epoch": 2,
        "enforce_sender_binding": True,
    }
    _init_repo(tmp_path, topo_yaml=yaml.safe_dump(topo))
    cns_topology.register_sender_binding(tmp_path, agent_id="w1", role="worker")
    cns_topology.register_sender_binding(tmp_path, agent_id="d1", role="director")

    # 1. Worker posts to #reports; authorized director reads via #reports & unfiltered read
    cns_board.post_message(tmp_path, from_agent="w1", to="#reports", message="Worker report alpha")
    d_reports = cns_board.read_messages(tmp_path, for_agent="d1", channel="reports")
    assert len(d_reports) == 1 and "Worker report alpha" in d_reports[0]["message"]
    d_all = cns_board.read_messages(tmp_path, for_agent="d1")
    assert len(d_all) == 1 and "Worker report alpha" in d_all[0]["message"]

    # 2. Director posts confidential messages to @all and #review
    cns_board.post_message(tmp_path, from_agent="d1", to="@all", message="CONFIDENTIAL all-hands")
    cns_board.post_message(tmp_path, from_agent="d1", to="#review", message="CONFIDENTIAL review note")

    # Worker lacks 'all' and 'review' read ACLs across ALL 4 board readers
    assert cns_board.read_messages(tmp_path, for_agent="w1") == []
    meta_w1 = cns_board.read_messages_with_meta(tmp_path, for_agent="w1")
    assert meta_w1["messages"] == []
    assert cns_board.search_messages(tmp_path, "CONFIDENTIAL", for_agent="w1") == []
    w_code, w_payload = cns_board.watch_board(
        tmp_path,
        agent="w1",
        wake_on_message=True,
        timeout_seconds=0.05,
        poll_interval=0.02,
    )
    assert w_code == 0 and w_payload["messages"] == []

    # Unbound agent fails closed across read_messages_with_meta, search_messages, and watch_board
    for fn in (
        lambda: cns_board.read_messages_with_meta(tmp_path, for_agent="ghost"),
        lambda: cns_board.search_messages(tmp_path, "CONFIDENTIAL", for_agent="ghost"),
        lambda: cns_board.watch_board(tmp_path, agent="ghost", wake_on_message=True, timeout_seconds=0.05),
    ):
        with pytest.raises(cns_board.BoardPolicyError, match="spoofed_sender"):
            fn()

    # 3. MCP cns_board_snapshot with omitted for_agent defaults to server.caller_identity/agent (no leak!)
    srv_w1 = cns_mcp.EosMcpServer(tmp_path, profile="core", agent="w1")
    resp = srv_w1.handle_message({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "cns_board_snapshot", "arguments": {}},
    })
    assert not resp["result"].get("isError", False)
    snap_data = yaml.safe_load(resp["result"]["content"][0]["text"])
    assert snap_data["messages"] == []

    # MCP agent cannot bypass topology by spoofing for_agent="owner"
    resp_spoof = srv_w1.handle_message({
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {"name": "cns_board_snapshot", "arguments": {"for_agent": "owner"}},
    })
    assert resp_spoof["result"].get("isError", False) is True


def test_priv06_private_epic_scope_inference_and_pod_filtering(tmp_path: Path) -> None:
    """P0 #3: post_message infers local_private on private epics/paths; filter_messages_for_pod blocks leaks."""
    cfg = {
        "privacy": {"repo_posture": "public"},
        "pods": {
            "pods": {
                "pod-ext": {"role": "cloud_worker", "untrusted": True, "allowed_scopes": ["public"]},
                "pod-local": {"trust_tier": "trusted", "allowed_scopes": ["public", "repo_private", "local_private"]},
            }
        },
        "topology": {
            "schema_version": 1,
            "preset": "custom",
            "enforce_sender_binding": True,
            "channels": {
                "public_out": {"max_scope": "public"},
                "priv_bus": {"max_scope": "local_private"},
            },
            "roles": {
                "worker": {"read": ["all", "public_out", "priv_bus"], "post": ["all", "public_out", "priv_bus"]},
            },
        },
    }
    _init_repo(tmp_path, cfg=cfg)
    priv_epic = tmp_path / "internal" / "private" / "EPIC_099_SEC"
    (priv_epic / "_cns").mkdir(parents=True, exist_ok=True)
    (priv_epic / "_cns" / "EPIC.md").write_text("---\nid: EPIC_099_SEC\nvisibility: private\n---\n", encoding="utf-8")
    (priv_epic / "secret.md").write_text("top secret\n", encoding="utf-8")

    cns_topology.register_sender_binding(tmp_path, agent_id="w1", role="worker")

    # Posting private-epic/private-path onto max_scope: public channel is blocked as scope_widening!
    with pytest.raises(cns_board.BoardPolicyError, match="scope_widening"):
        cns_board.post_message(
            tmp_path,
            from_agent="w1",
            to="#public_out",
            epic="EPIC_099_SEC",
            paths=["internal/private/EPIC_099_SEC/secret.md"],
            message="must not widen",
        )

    # Posting onto local_private channel stamps scope_id="local_private"
    entry = cns_board.post_message(
        tmp_path,
        from_agent="w1",
        to="#priv_bus",
        epic="EPIC_099_SEC",
        paths=["internal/private/EPIC_099_SEC/secret.md"],
        message="private update",
    )
    assert entry.get("scope_id") == "local_private"

    # Untrusted pod-ext filters out BOTH stamped entries AND legacy un-stamped private-epic entries
    legacy_unstamped = {
        "id": "MSG-legacy-1",
        "epic": "EPIC_099_SEC",
        "paths": ["internal/private/EPIC_099_SEC/secret.md"],
        "message": "legacy secret without scope_id",
    }
    pub_entry = {"id": "MSG-pub-1", "scope_id": "public", "channel": "public_out", "message": "public hello"}
    filtered_ext = cns_pods.filter_messages_for_pod(
        tmp_path, cfg, "pod-ext", [entry, legacy_unstamped, pub_entry]
    )
    assert [m["id"] for m in filtered_ext] == ["MSG-pub-1"]
    filtered_local = cns_pods.filter_messages_for_pod(
        tmp_path, cfg, "pod-local", [entry, legacy_unstamped, pub_entry]
    )
    assert len(filtered_local) == 3


def test_parallel_register_sender_binding_cas_no_lost_updates(tmp_path: Path) -> None:
    """P1 #4: Concurrent register_sender_binding calls must never lose updates."""
    _init_repo(tmp_path, topo_yaml=yaml.safe_dump({"schema_version": 1, "preset": "peer_to_peer_groups", "num_groups": 4}))

    def _bind(idx: int) -> None:
        cns_topology.register_sender_binding(
            tmp_path, agent_id=f"worker-{idx}", role="member", group_id=f"g{idx % 4}"
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(_bind, range(12)))

    loaded = cns_topology.load_sender_bindings(tmp_path)
    assert set(loaded.keys()) == {f"worker-{i}" for i in range(12)}


def test_owner_read_override_and_active_peer_summary_non_polluting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P1 #5: Verified local owner override works on read_messages; active_peer_summary avoids denial spam."""
    _init_repo(tmp_path, topo_yaml=yaml.safe_dump({"schema_version": 1, "preset": "hierarchical", "epoch": 1}))
    cns_board.post_message(
        tmp_path,
        from_agent="owner",
        sender_type="human_owner",
        tool="dashboard",
        kind="directive",
        priority="high",
        message="Hold deploy until QA completes",
    )

    # Local owner read succeeds without error and logs 0 denials
    monkeypatch.delenv("CNS_MCP_CLIENT", raising=False)
    monkeypatch.delenv("CNS_AGENT_ID", raising=False)
    monkeypatch.delenv("CNS_ACTOR_KIND", raising=False)
    owner_msgs = cns_board.read_messages(tmp_path, for_agent="owner")
    assert len(owner_msgs) == 1 and "Hold deploy" in owner_msgs[0]["message"]
    assert cns_topology.read_denial_audit(tmp_path, limit=20) == []

    # Narrowing env marker (CNS_MCP_CLIENT=1) blocks owner override
    monkeypatch.setenv("CNS_MCP_CLIENT", "1")
    with pytest.raises(cns_board.BoardPolicyError, match="spoofed_sender"):
        cns_board.read_messages(tmp_path, for_agent="owner")
    monkeypatch.delenv("CNS_MCP_CLIENT", raising=False)

    # active_peer_summary for unbound agent on cns claim does NOT pollute denial log and keeps priority directives
    before_denials = len(cns_topology.read_denial_audit(tmp_path, limit=50))
    summary = cns_board.active_peer_summary(tmp_path, for_agent="unbound-worker")
    after_denials = len(cns_topology.read_denial_audit(tmp_path, limit=50))
    assert after_denials == before_denials
    assert len(summary["priority_directives"]) == 1
    assert summary["should_surface"] is True


def test_peer_to_peer_groups_fail_closed_chord_and_channel_scoping(tmp_path: Path) -> None:
    """P1 #6: Fail-closed group edge checks, block @<role> cross-group fanout, and scope #group/#bridge reads."""
    topo_dict = {
        "schema_version": 1,
        "preset": "peer_to_peer_groups",
        "num_groups": 8,
        "expander_degree": 1,
        "enforce_sender_binding": True,
    }
    _init_repo(tmp_path, topo_yaml=yaml.safe_dump(topo_dict))
    topo = cns_topology.load_topology(tmp_path)
    assert topo is not None

    # Direct check_group_edge_allowed fails closed when src_group or dst_group is None for non-coordinator
    assert cns_topology.check_group_edge_allowed(topo, "g0", None) is False
    assert cns_topology.check_group_edge_allowed(topo, None, "g4") is False
    assert cns_topology.check_group_edge_allowed(topo, None, "g4", src_role="coordinator") is True
    assert cns_topology.check_group_edge_allowed(topo, "g0", "g1") is True
    assert cns_topology.check_group_edge_allowed(topo, "g0", "g4") is False

    cns_topology.register_sender_binding(tmp_path, agent_id="m0", role="member", group_id="g0")
    cns_topology.register_sender_binding(tmp_path, agent_id="m1", role="member", group_id="g1")
    cns_topology.register_sender_binding(tmp_path, agent_id="m4", role="member", group_id="g4")
    cns_topology.register_sender_binding(tmp_path, agent_id="m_nogroup", role="member", group_id=None)
    cns_topology.register_sender_binding(tmp_path, agent_id="coord", role="coordinator", group_id=None)

    # Cross-group @member role fan-out denied
    with pytest.raises(cns_board.BoardPolicyError, match="channel_disallowed"):
        cns_board.post_message(tmp_path, from_agent="m0", to="@member", message="fanout bypass attempt")

    # Group-less member -> @m4 denied
    with pytest.raises(cns_board.BoardPolicyError, match="channel_disallowed"):
        cns_board.post_message(tmp_path, from_agent="m_nogroup", to="@m4", message="nogroup bypass")

    # #group post is visible ONLY to same group (g0), NOT g1 or g4
    cns_board.post_message(tmp_path, from_agent="m0", to="#group", message="g0 intra-group note")
    assert len(cns_board.read_messages(tmp_path, for_agent="m0", channel="group")) == 1
    assert cns_board.read_messages(tmp_path, for_agent="m1", channel="group") == []
    assert cns_board.read_messages(tmp_path, for_agent="m4", channel="group") == []

    # #bridge post from g0 is visible to chord neighbor g1, NOT non-neighbor g4
    cns_board.post_message(tmp_path, from_agent="m0", to="#bridge", message="g0 bridge pulse")
    assert len(cns_board.read_messages(tmp_path, for_agent="m1", channel="bridge")) == 1
    assert cns_board.read_messages(tmp_path, for_agent="m4", channel="bridge") == []
    # Coordinator sees bridge pulse across groups
    assert len(cns_board.read_messages(tmp_path, for_agent="coord", channel="bridge")) == 1


def test_load_topology_inline_config_fails_closed_on_symlink_truncation_and_bad_yaml(tmp_path: Path) -> None:
    """P1 #7: Inline cns_repo_config.yaml fails closed on symlink, parent symlink, >256 KiB truncation, or bad YAML."""
    # 1. Symlinked cns/cns_repo_config.yaml
    r1 = tmp_path / "sym_cfg"
    (r1 / "cns").mkdir(parents=True)
    real_cfg = tmp_path / "external_cfg.yaml"
    real_cfg.write_text("topology:\n  schema_version: 1\n  preset: debate\n", encoding="utf-8")
    os.symlink(real_cfg, r1 / "cns" / "cns_repo_config.yaml")
    with pytest.raises(cns_topology.TopologyValidationError, match="Symlink"):
        cns_topology.load_topology(r1)

    # 2. Symlinked parent directory (cns/ -> external dir)
    r2 = tmp_path / "sym_parent"
    r2.mkdir(parents=True)
    ext_dir = tmp_path / "ext_cns"
    ext_dir.mkdir(parents=True)
    (ext_dir / "cns_repo_config.yaml").write_text("topology:\n  schema_version: 1\n  preset: debate\n", encoding="utf-8")
    os.symlink(ext_dir, r2 / "cns")
    with pytest.raises(cns_topology.TopologyValidationError, match="Symlink"):
        cns_topology.load_topology(r2)

    # 3. Truncated (> 256 KiB) cns/cns_repo_config.yaml
    r3 = tmp_path / "trunc_cfg"
    (r3 / "cns").mkdir(parents=True)
    (r3 / "cns" / "cns_repo_config.yaml").write_text(
        "topology:\n  schema_version: 1\n  preset: debate\n# " + ("x" * (270 * 1024)) + "\n",
        encoding="utf-8",
    )
    with pytest.raises(cns_topology.TopologyValidationError, match="max size"):
        cns_topology.load_topology(r3)

    # 4. Malformed YAML when topology: is present
    r4 = tmp_path / "bad_yaml_cfg"
    (r4 / "cns").mkdir(parents=True)
    (r4 / "cns" / "cns_repo_config.yaml").write_text(
        "topology:\n  preset: [unclosed\n",
        encoding="utf-8",
    )
    with pytest.raises(cns_topology.TopologyValidationError, match="Malformed YAML"):
        cns_topology.load_topology(r4)
    # Also fails closed when invoked through cns_board.post_message
    with pytest.raises(cns_topology.TopologyValidationError, match="Malformed YAML"):
        cns_board.post_message(r4, from_agent="w1", message="hi")

