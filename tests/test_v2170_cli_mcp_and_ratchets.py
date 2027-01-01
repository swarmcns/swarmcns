"""Tests for SwarmCNS v2.17.0 S2-01: CLI subcommands, scoped MCP tools, Lean export, and AST ratchets."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK = ROOT / "framework"
SCRIPTS = ROOT / "scripts"
for _p in (str(ROOT), str(FRAMEWORK), str(SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import check_cns_invariants  # noqa: E402
import cns_extensions  # noqa: E402
import cns_mcp  # noqa: E402
import cns_trust  # noqa: E402
import export_cns_tables_to_lean  # noqa: E402
import install as install_mod  # noqa: E402


def _init_repo(tmp_path: Path, name: str = "s201_repo") -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
    install_mod.install(repo)
    return repo


def _run_cli(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(FRAMEWORK / "epic.py"), *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        timeout=30,
    )


def _call_mcp(server: cns_mcp.EosMcpServer, tool: str, arguments: dict[str, Any] | None = None) -> tuple[bool, dict[str, Any]]:
    resp = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments or {}},
        }
    )
    res = resp.get("result") or {}
    text = (res.get("content") or [{}])[0].get("text") or "{}"
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        payload = {"raw": text}
    return bool(res.get("isError", False)), payload


# ---------------------------------------------------------------------------
# 1. Packaging, Extensions & Trust Registration
# ---------------------------------------------------------------------------


def test_extensions_trust_and_installer_register_v217_assets() -> None:
    assert "topology" in cns_extensions.RESERVED_CLI_COMMANDS
    assert "micro-swarm" in cns_extensions.RESERVED_CLI_COMMANDS

    for mod in ("cns_topology.py", "cns_replica_router.py", "cns_micro_swarm.py"):
        assert mod in cns_trust.CORE_REQUIRED_EOS_FILES
        assert mod in install_mod.REQUIRED_PACKAGED_RUNTIME_ASSETS


# ---------------------------------------------------------------------------
# 2. CLI Subcommands (--json + clean non-zero exits on validation failures)
# ---------------------------------------------------------------------------


def test_cli_topology_check_plan_status_and_failures(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "topo_cli")

    # Tier-0 unconfigured repo returns ok=True, configured=False
    proc = _run_cli(repo, "topology", "check", "--repo", str(repo), "--json")
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["ok"] is True
    assert data["configured"] is False

    # status unconfigured
    st_proc = _run_cli(repo, "topology", "status", "--repo", str(repo), "--json")
    assert st_proc.returncode == 0, st_proc.stderr
    st_data = json.loads(st_proc.stdout)
    assert st_data["configured"] is False

    # plan built-in preset
    pl_proc = _run_cli(repo, "topology", "plan", "--preset", "peer_to_peer_groups", "--num-groups", "4", "--repo", str(repo), "--json")
    assert pl_proc.returncode == 0, pl_proc.stderr
    pl_data = json.loads(pl_proc.stdout)
    assert pl_data["ok"] is True
    assert pl_data["preset"] == "peer_to_peer_groups"
    assert len(pl_data["chord_edges"]) > 0

    # invalid preset returns clean non-zero exit
    bad_pl = _run_cli(repo, "topology", "plan", "--preset", "nonexistent_preset", "--repo", str(repo), "--json")
    assert bad_pl.returncode != 0
    assert json.loads(bad_pl.stdout)["ok"] is False

    # missing explicit file returns clean non-zero exit
    missing_proc = _run_cli(repo, "topology", "check", "--topology-file", "cns/does_not_exist.yaml", "--repo", str(repo), "--json")
    assert missing_proc.returncode != 0
    assert json.loads(missing_proc.stdout)["ok"] is False

    # valid YAML passes check
    valid_yaml = repo / "cns" / "topology.yaml"
    valid_yaml.write_text("schema_version: 1\npreset: debate\nmax_rounds: 4\n", encoding="utf-8")
    ok_proc = _run_cli(repo, "topology", "check", "--repo", str(repo), "--json")
    assert ok_proc.returncode == 0, ok_proc.stderr
    assert json.loads(ok_proc.stdout)["preset"] == "debate"

    # invalid executable key fails loudly
    bad_yaml = repo / "cns" / "bad_topo.yaml"
    bad_yaml.write_text("schema_version: 1\npreset: debate\nhook: echo bad\n", encoding="utf-8")
    bad_chk = _run_cli(repo, "topology", "check", "--topology-file", "cns/bad_topo.yaml", "--repo", str(repo), "--json")
    assert bad_chk.returncode != 0
    assert json.loads(bad_chk.stdout)["ok"] is False


def test_cli_micro_swarm_dry_run_status_and_validation_failure(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "msw_cli")

    # Default run is $0 dry-run
    run_proc = _run_cli(
        repo,
        "micro-swarm",
        "run",
        "--primitive",
        "triage",
        "--prompt",
        "Classify issue 1",
        "--prompt",
        "Classify issue 2",
        "--repo",
        str(repo),
        "--json",
    )
    assert run_proc.returncode == 0, run_proc.stderr
    run_data = json.loads(run_proc.stdout)
    assert run_data["ok"] is True
    assert run_data["mode"] == "dry_run"
    assert run_data["network_calls"] == 0
    assert run_data["item_count"] == 2

    # $0 dry-run does not pollute runs.jsonl or flip Tier-0 configured=True
    st_proc = _run_cli(repo, "micro-swarm", "status", "--repo", str(repo), "--json")
    assert st_proc.returncode == 0, st_proc.stderr
    st_data = json.loads(st_proc.stdout)
    assert st_data["ok"] is True
    assert st_data["total_runs"] == 0
    assert st_data["configured"] is False

    # invalid primitive returns clean non-zero exit
    bad_proc = _run_cli(
        repo,
        "micro-swarm",
        "run",
        "--primitive",
        "bogus_prim",
        "--prompt",
        "hi",
        "--repo",
        str(repo),
        "--json",
    )
    assert bad_proc.returncode != 0
    assert json.loads(bad_proc.stdout)["ok"] is False

    # missing items file returns non-zero exit
    miss_proc = _run_cli(
        repo,
        "micro-swarm",
        "run",
        "--primitive",
        "screen",
        "--items-file",
        str(tmp_path / "missing_items.json"),
        "--repo",
        str(repo),
        "--json",
    )
    assert miss_proc.returncode != 0
    assert json.loads(miss_proc.stdout)["ok"] is False


def test_cli_models_pool_status_check_and_failure_exit(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "pool_cli")

    # Empty pool passes
    st_proc = _run_cli(repo, "models", "pool", "status", "--repo", str(repo), "--json")
    assert st_proc.returncode == 0, st_proc.stderr
    st_data = json.loads(st_proc.stdout)
    assert st_data["ok"] is True
    assert st_data["replica_count"] == 0

    chk_proc = _run_cli(repo, "models", "pool", "check", "--repo", str(repo), "--json")
    assert chk_proc.returncode == 0, chk_proc.stderr
    assert json.loads(chk_proc.stdout)["ok"] is True

    # Write 0o600 .cns-local/models.json with one valid loopback + one unpinned LAN replica
    local_dir = repo / ".cns-local"
    local_dir.mkdir(parents=True, exist_ok=True)
    models_json = local_dir / "models.json"
    models_json.write_text(
        json.dumps(
            {
                "replica_pool": {
                    "replicas": [
                        {"replica_id": "loop-1", "provider": "vllm", "model": "qwen", "base_url": "http://127.0.0.1:8000/v1"},
                        {"replica_id": "lan-bad", "provider": "vllm", "model": "qwen", "base_url": "http://192.168.1.50:8000/v1"},
                    ]
                }
            }
        ),
        encoding="utf-8",
    )
    os.chmod(models_json, stat.S_IRUSR | stat.S_IWUSR)

    chk_fail = _run_cli(repo, "models", "pool", "check", "--repo", str(repo), "--json")
    assert chk_fail.returncode == 1
    fail_data = json.loads(chk_fail.stdout)
    assert fail_data["ok"] is False
    by_id = {c["replica_id"]: c for c in fail_data["checks"]}
    assert by_id["loop-1"]["ok"] is True
    assert by_id["lan-bad"]["ok"] is False
    assert by_id["lan-bad"]["lan_pin_authorized"] is False

    # Verify cns replica still exists independently (no command collision)
    rep_help = _run_cli(repo, "replica", "--help")
    assert rep_help.returncode == 0


def test_cli_panel_topology_wiring(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "panel_topo")

    ok_proc = _run_cli(
        repo,
        "panel",
        "plan",
        "--topic",
        "Should we adopt prefix affinity?",
        "--topology",
        "debate",
        "--repo",
        str(repo),
        "--json",
    )
    assert ok_proc.returncode == 0, ok_proc.stderr
    data = json.loads(ok_proc.stdout)
    assert data["topology_preset"] == "debate"
    assert data["topology"]["preset"] == "debate"

    bad_proc = _run_cli(
        repo,
        "panel",
        "plan",
        "--topic",
        "Bad topo",
        "--topology",
        "cns/missing_panel_topo.yaml",
        "--repo",
        str(repo),
        "--json",
    )
    assert bad_proc.returncode != 0
    assert json.loads(bad_proc.stdout)["ok"] is False


# ---------------------------------------------------------------------------
# 3. MCP Profile Isolation & Tool Matrix (core=20, primitives=7, cloud_worker=14, inbox_only=2 frozen)
# ---------------------------------------------------------------------------


def test_mcp_profile_counts_and_full_only_micro_swarm_run(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "mcp_v217")

    assert len(cns_mcp.CORE_PROFILE_TOOLS) == 20
    assert len(cns_mcp.PRIMITIVES_PROFILE_TOOLS) == 7
    assert len(cns_mcp.CLOUD_WORKER_PROFILE_TOOLS) == 14
    assert len(cns_mcp.TOOL_REGISTRY) == 97

    expected_counts = {
        "readonly": 52,
        "owner_readonly": 52,
        "inbox_only": 2,
        "primitives": 7,
        "cloud_worker": 14,
        "core": 20,
        "cos": 94,
        "full": 97,
    }
    for prof, want_count in expected_counts.items():
        srv = cns_mcp.EosMcpServer(repo, profile=prof)
        listed = srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
        names = {t["name"] for t in listed}
        assert len(listed) == want_count, f"profile {prof}: expected {want_count}, got {len(listed)}"

        if prof in ("readonly", "owner_readonly", "cos", "full"):
            assert "cns_topology_status" in names
            assert "cns_micro_swarm_status" in names
        else:
            assert "cns_topology_status" not in names
            assert "cns_micro_swarm_status" not in names

        if prof == "full":
            assert "cns_micro_swarm_run" in names
        else:
            assert "cns_micro_swarm_run" not in names
            is_err, err_payload = _call_mcp(
                srv,
                "cns_micro_swarm_run",
                {"primitive": "triage", "items": [{"prompt": "hello"}]},
            )
            assert is_err is True
            assert err_payload.get("allowed_profiles") == ["full"]

    # full profile dry-run default when opt_in omitted/false
    full_srv = cns_mcp.EosMcpServer(repo, profile="full")
    is_err, ro_topo = _call_mcp(full_srv, "cns_topology_status", {})
    assert is_err is False
    assert ro_topo["read_only"] is True

    is_err, ro_msw = _call_mcp(full_srv, "cns_micro_swarm_status", {})
    assert is_err is False
    assert ro_msw["read_only"] is True

    is_err, run_dry = _call_mcp(
        full_srv,
        "cns_micro_swarm_run",
        {"primitive": "triage", "items": [{"prompt": "item A"}], "opt_in": False},
    )
    assert is_err is False
    assert run_dry["mode"] == "dry_run"
    assert run_dry["network_calls"] == 0

    spec = cns_mcp.TOOL_REGISTRY["cns_micro_swarm_run"]
    assert spec.effect_class == "spend"
    assert spec.tier == "execution_claim"


# ---------------------------------------------------------------------------
# 4. Lean 4 Live Export under python3 -O
# ---------------------------------------------------------------------------


def test_lean_export_covers_117_to_119_and_passes_under_optimize() -> None:
    generated = export_cns_tables_to_lean.generate_lean_files()
    assert len(generated) == 131
    for rel in (
        "CnsFormal/MicroSwarmDispatchGateMatrix.lean",
        "CnsFormal/TopologyAccessGateMatrix.lean",
        "CnsFormal/ReplicaAffinityRouteGateMatrix.lean",
    ):
        assert rel in generated

    proc = subprocess.run(
        [sys.executable, "-O", str(SCRIPTS / "export_cns_tables_to_lean.py"), "--check"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout


# ---------------------------------------------------------------------------
# 5. CI AST Ratchet Positive & Negative Tests
# ---------------------------------------------------------------------------


def test_v217_ratchet_positive_on_live_repo() -> None:
    errs: list[str] = []
    check_cns_invariants.check_v217_micro_swarm_and_topology_ratchets(errs)
    assert errs == [], f"Unexpected ratchet errors: {errs}"


def test_v217_ratchet_negative_catches_drift(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = tmp_path / "fake_repo"
    (fake / "framework").mkdir(parents=True)
    (fake / "scripts").mkdir(parents=True)
    (fake / "cns").mkdir(parents=True)

    # Plant forbidden network import in cns_micro_swarm.py
    (fake / "framework" / "cns_topology.py").write_text("X = 1\n", encoding="utf-8")
    (fake / "framework" / "cns_replica_router.py").write_text(
        "FORBIDDEN_UNTRUSTED_LAN_PIN_KEYS = frozenset({'lan_pin'})\n", encoding="utf-8"
    )
    (fake / "framework" / "cns_micro_swarm.py").write_text("import socket\n", encoding="utf-8")
    # Expand CORE_PROFILE_TOOLS illegally
    (fake / "framework" / "cns_mcp.py").write_text(
        "CORE_PROFILE_TOOLS = frozenset({'cns_micro_swarm_run'})\n"
        "PRIMITIVES_PROFILE_TOOLS = frozenset({'a'})\n"
        "CLOUD_WORKER_PROFILE_TOOLS = frozenset({'a'})\n",
        encoding="utf-8",
    )
    (fake / "framework" / "cns_extensions.py").write_text(
        "RESERVED_CLI_COMMANDS = frozenset({'init'})\n", encoding="utf-8"
    )
    (fake / "framework" / "cns_trust.py").write_text(
        "CORE_REQUIRED_EOS_FILES = ('epic.py',)\n", encoding="utf-8"
    )
    (fake / "scripts" / "install.py").write_text(
        "REQUIRED_PACKAGED_RUNTIME_ASSETS = ('epic.py',)\n", encoding="utf-8"
    )
    (fake / "scripts" / "export_cns_tables_to_lean.py").write_text("# empty\n", encoding="utf-8")
    (fake / "cns" / "cns_repo_config.yaml").write_text(
        "allow_private_lan_replicas: true\n", encoding="utf-8"
    )

    monkeypatch.setattr(
        check_cns_invariants,
        "_V190_SANCTIONED_NETWORK_FILES",
        check_cns_invariants._V190_SANCTIONED_NETWORK_FILES | {"framework/cns_topology.py"},
    )
    errs: list[str] = []
    check_cns_invariants.check_v217_micro_swarm_and_topology_ratchets(errs, repo_root=fake)
    joined = "\n".join(errs)
    assert "cns_topology.py must NOT be in _V190_SANCTIONED_NETWORK_FILES" in joined
    assert "cns_micro_swarm.py imports 'socket'" in joined
    assert "CORE_PROFILE_TOOLS must remain frozen at 20" in joined
    assert "exclude v2.17.0 tools ['cns_micro_swarm_run']" in joined
    assert "inbox_only (inbox_intake tier) must remain frozen at 2" in joined
    assert "RESERVED_CLI_COMMANDS missing ['topology', 'micro-swarm']" in joined
    assert "CORE_REQUIRED_EOS_FILES missing" in joined
    assert "REQUIRED_PACKAGED_RUNTIME_ASSETS missing" in joined
    assert "reject_untrusted_lan_pin_fields" in joined
    assert "allow_private_lan_replicas" in joined
    assert "export_cns_tables_to_lean.py missing" in joined


# ---------------------------------------------------------------------------
# 6. Cross-Seam Remediation Regressions (CLI bind/board/panel/sim-lab, MCP ActionPolicy & AST Ratchet)
# ---------------------------------------------------------------------------


def test_cli_topology_bind_board_channel_panel_auto_and_simlab_suite(tmp_path: Path) -> None:
    """P1 #4: cns topology bind, cns board post/read/search --channel/--scope, panel --topology auto, sim-lab micro_swarm."""
    repo = _init_repo(tmp_path, "cli_bind_panel")
    (repo / "cns" / "topology.yaml").write_text(
        "schema_version: 1\npreset: hierarchical\nepoch: 2\nenforce_sender_binding: true\n",
        encoding="utf-8",
    )

    # 1. cns topology bind CLI registers host sender bindings
    b_w1 = _run_cli(repo, "topology", "bind", "--agent", "w1", "--role", "worker", "--repo", str(repo), "--json")
    assert b_w1.returncode == 0, b_w1.stderr + b_w1.stdout
    assert json.loads(b_w1.stdout)["binding"]["role"] == "worker"

    b_d1 = _run_cli(repo, "topology", "bind", "--agent", "d1", "--role", "director", "--repo", str(repo), "--json")
    assert b_d1.returncode == 0, b_d1.stderr + b_d1.stdout
    assert json.loads(b_d1.stdout)["binding"]["topology_epoch"] == 2

    # 2. cns board post --channel reports --scope public works end-to-end
    p_res = _run_cli(
        repo,
        "board",
        "post",
        "--from",
        "w1",
        "--to",
        "#reports",
        "--channel",
        "reports",
        "--scope",
        "public",
        "--message",
        "CLI bound report",
        "--repo",
        str(repo),
        "--json",
    )
    assert p_res.returncode == 0, p_res.stderr + p_res.stdout
    posted = json.loads(p_res.stdout)
    assert posted["channel"] == "reports"
    assert posted["scope_id"] == "public"

    # Authorized director reads via cns board read --for d1 --channel reports
    r_d1 = _run_cli(
        repo,
        "board",
        "read",
        "--for",
        "d1",
        "--channel",
        "reports",
        "--repo",
        str(repo),
        "--json",
    )
    assert r_d1.returncode == 0, r_d1.stderr + r_d1.stdout
    assert len(json.loads(r_d1.stdout)["messages"]) == 1

    # Unauthorized worker denied on cns board read --for w1 --channel reports
    r_w1 = _run_cli(
        repo,
        "board",
        "read",
        "--for",
        "w1",
        "--channel",
        "reports",
        "--repo",
        str(repo),
        "--json",
    )
    assert r_w1.returncode != 0

    # 3. MCP cns_board_post accepts role, channel, scope_id (works with enforce_sender_binding: false too)
    (repo / "cns" / "topology.yaml").write_text(
        "schema_version: 1\npreset: hierarchical\nepoch: 3\nenforce_sender_binding: false\n",
        encoding="utf-8",
    )
    srv = cns_mcp.EosMcpServer(repo, profile="core", agent="mcp-worker")
    is_err, post_out = _call_mcp(
        srv,
        "cns_board_post",
        {
            "message": "MCP role+channel post",
            "to": "#reports",
            "role": "worker",
            "channel": "reports",
            "scope_id": "public",
        },
    )
    assert is_err is False, post_out
    assert post_out["message"]["channel"] == "reports"
    assert post_out["message"]["scope_id"] == "public"

    # 4. cns panel --topology auto and --topology <panel_format> wire build_panel_topology
    pan_auto = _run_cli(
        repo,
        "panel",
        "plan",
        "--topic",
        "Auto panel topology",
        "--format",
        "formal_debate",
        "--topology",
        "auto",
        "--repo",
        str(repo),
        "--json",
    )
    assert pan_auto.returncode == 0, pan_auto.stderr
    pan_auto_data = json.loads(pan_auto.stdout)
    assert pan_auto_data["topology_preset"] == "debate"
    assert pan_auto_data["topology"]["source"] == "panel:formal_debate"

    pan_fmt = _run_cli(
        repo,
        "panel",
        "plan",
        "--topic",
        "Format panel topology",
        "--topology",
        "roundtable",
        "--repo",
        str(repo),
        "--json",
    )
    assert pan_fmt.returncode == 0, pan_fmt.stderr
    pan_fmt_data = json.loads(pan_fmt.stdout)
    assert pan_fmt_data["topology_preset"] == "peer_to_peer_groups"
    assert pan_fmt_data["topology"]["source"] == "panel:roundtable"

    # 5. sim-lab --suite choices include "micro_swarm"
    import epic as epic_mod  # noqa: PLC0415

    parser = epic_mod.build_parser(_argv=["sim-lab", "--suite", "micro_swarm"])
    parsed = parser.parse_args(["sim-lab", "--suite", "micro_swarm"])
    assert parsed.suite == "micro_swarm"


def test_mcp_micro_swarm_action_policy_dry_run_and_item_scope_join(tmp_path: Path) -> None:
    """Plane 1 P1 #2 (MCP side): opt_in=False skips spend ActionPolicy; opt_in=True joins item scopes (default public)."""
    repo = _init_repo(tmp_path, "mcp_ap_msw")
    (repo / "cns" / "action_policy.yaml").write_text(
        "schema_version: 1\n"
        "default_effect: deny\n"
        "rules:\n"
        "  - id: forbid_private_msw\n"
        "    effect: forbid\n"
        "    tools: [cns_micro_swarm_run]\n"
        "    effect_classes: [spend]\n"
        "    scopes: [local_private]\n"
        "  - id: permit_public_msw\n"
        "    effect: permit\n"
        "    tools: [cns_micro_swarm_run]\n"
        "    effect_classes: [spend]\n"
        "    scopes: [public]\n",
        encoding="utf-8",
    )
    srv = cns_mcp.EosMcpServer(repo, profile="full", agent="lead")

    # 1. $0 dry-run (opt_in=False / omitted) MUST NOT block even when local_private is forbidden by spend policy
    is_err, dry_res = _call_mcp(
        srv,
        "cns_micro_swarm_run",
        {
            "primitive": "triage",
            "opt_in": False,
            "scope_id": "local_private",
            "items": [{"prompt": "dry run item", "scope_id": "local_private"}],
        },
    )
    assert is_err is False, dry_res
    assert dry_res["mode"] == "dry_run"
    assert dry_res["network_calls"] == 0

    # 2. Item-level scope_id smuggling (top-level public, item local_private) MUST be caught and denied by ActionPolicy
    is_err_smug, smug_res = _call_mcp(
        srv,
        "cns_micro_swarm_run",
        {
            "primitive": "triage",
            "opt_in": True,
            "scope_id": "public",
            "items": [{"prompt": "secret", "scope_id": "local_private"}],
        },
    )
    assert is_err_smug is True
    assert smug_res.get("error_type") == "ActionPolicyDeniedError"
    assert smug_res.get("scope_id") == "local_private"
    assert smug_res.get("gate_decision") == "deny_forbid"

    # 3. Omitting top-level scope_id on opt_in=True defaults to "public" (NOT "repo_private") so public permit rule passes
    _is_err_pub, pub_res = _call_mcp(
        srv,
        "cns_micro_swarm_run",
        {
            "primitive": "triage",
            "opt_in": True,
            "items": [{"prompt": "public item"}],
        },
    )
    # Passes ActionPolicy (not ActionPolicyDeniedError; proceeds into run_micro_swarm gate)
    assert pub_res.get("error_type") != "ActionPolicyDeniedError", pub_res


def test_lean_exporter_docstring_honest_counts_and_undefined_global_ratchet(tmp_path: Path) -> None:
    """P2 #10: Exact Lean parity counts in exporter docstring + permanent AST undefined-global ratchet."""
    doc = export_cns_tables_to_lean.__doc__ or ""
    assert "118/119" in doc
    assert "78/119" in doc
    assert "41/119" in doc
    assert "1/119" in doc
    assert "by rfl" in doc

    # Positive check on live repo: 0 undefined globals across all 6 target modules
    live_errs: list[str] = []
    check_cns_invariants.check_v217_undefined_globals_ratchet(live_errs)
    assert live_errs == [], f"Unexpected undefined globals: {live_errs}"

    # Negative check: catches stray undefined variable like topo_stamp, ignores future annotations
    fake = tmp_path / "undef_repo"
    (fake / "framework").mkdir(parents=True)
    (fake / "framework" / "cns_board.py").write_text(
        "from __future__ import annotations\n"
        "from typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n"
        "    from foo import TypeOnlyHint\n"
        "def ok_fn(x: TypeOnlyHint) -> int:\n"
        "    return 1\n"
        "def broken_fn(entry: dict) -> None:\n"
        "    if topo_stamp:\n"
        "        entry.update(topo_stamp)\n",
        encoding="utf-8",
    )
    neg_errs: list[str] = []
    check_cns_invariants.check_v217_undefined_globals_ratchet(
        neg_errs,
        repo_root=fake,
        target_rel_paths=("framework/cns_board.py",),
    )
    assert len(neg_errs) == 1
    assert "topo_stamp" in neg_errs[0]
    assert "TypeOnlyHint" not in neg_errs[0]

    # Negative check for Cns*.tla docs-vs-disk parity ratchet
    fake_tla = tmp_path / "tla_doc_repo"
    (fake_tla / "formal" / "tla").mkdir(parents=True)
    (fake_tla / "formal" / "tla" / "CnsValidModel.tla").write_text("---- MODULE CnsValidModel ----\n====\n", encoding="utf-8")
    (fake_tla / "docs").mkdir(parents=True)
    (fake_tla / "docs" / "GUIDE.md").write_text("See CnsValidModel.tla and CnsGhostModel.tla.\n", encoding="utf-8")
    tla_errs: list[str] = []
    check_cns_invariants.check_v1100_release_doc_and_formal_guards(tla_errs, repo_root=fake_tla)
    assert any("CnsGhostModel.tla" in e for e in tla_errs), f"Expected CnsGhostModel.tla error, got: {tla_errs}"
    assert not any("CnsValidModel.tla" in e for e in tla_errs)

