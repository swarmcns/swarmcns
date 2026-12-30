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

