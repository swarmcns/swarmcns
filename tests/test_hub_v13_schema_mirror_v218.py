# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Tests for EPIC_076_MSA/S1-04: Hub v1.3 manifest schema mirror
(topology_preset, micro_swarm_rubric), strict validation, zero-Cred-effect
semantics, and cns join --hub preview/scaffolding guidance.
"""

from __future__ import annotations

import ast
import json
import math
import os
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = REPO_ROOT / "framework"
SCHEMA_PATH = REPO_ROOT / "docs" / "schemas" / "hub-protocol-v1.schema.json"
_ENV_HUB_SCHEMA = os.environ.get("CNS_HUB_SCHEMA_PATH", "").strip()
HUB_REF_SCHEMA_PATH = (
    Path(_ENV_HUB_SCHEMA)
    if _ENV_HUB_SCHEMA
    else Path(__file__).resolve().parents[2] / "swarmcns-hub" / "schemas" / "hub-protocol-v1.schema.json"
)

if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_hub  # noqa: E402
import cns_join  # noqa: E402


def _base_manifest(**overrides: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "schema_version": 1,
        "hub_opt_in": True,
        "slug": "acme/hub-v13-demo",
        "title": "Hub v1.3 Demo Swarm",
        "summary": "Public swarm validating topology_preset and micro_swarm_rubric.",
        "mode": "duel",
        "status": "active",
    }
    doc.update(overrides)
    return doc


def _init_public_repo(tmp_path: Path, *, name: str = "demo-repo", hub_yaml_extra: str = "") -> Path:
    repo = tmp_path / name
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "runtime: cli\nprivacy:\n  repo_posture: public\n",
        encoding="utf-8",
    )
    (repo / ".gitignore").write_text(".cns-board/\n.cns-local/\n", encoding="utf-8")
    (repo / "cns" / "hub.yaml").write_text(
        "\n".join(
            [
                "schema_version: 1",
                "hub_opt_in: true",
                "slug: acme/hub-v13-demo",
                "title: Hub v1.3 Demo Swarm",
                "summary: Public swarm validating Hub v1.3 optional fields.",
                "mode: duel",
                "status: active",
            ]
        )
        + "\n"
        + hub_yaml_extra,
        encoding="utf-8",
    )
    return repo


class _FakeHubClient:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload
        self.base_url = "https://hub.swarmcns.ai/api/v1"

    def get_swarm(self, slug: str) -> dict[str, Any]:
        assert slug == self._payload["slug"]
        return dict(self._payload)


# ---------------------------------------------------------------------------
# 1. Schema mirror & constant parity
# ---------------------------------------------------------------------------


def test_schema_mirrors_hub_v13_and_preserves_core_lens_and_allof() -> None:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    props = schema["properties"]

    # Existing Core properties preserved
    assert schema["additionalProperties"] is False
    assert "lens" in props
    assert props["lens"]["additionalProperties"] is False
    assert len(schema["allOf"]) == 2

    # Hub v1.3 properties present and match constants
    assert props["topology_preset"]["type"] == "string"
    assert props["topology_preset"]["enum"] == list(cns_hub.HUB_TOPOLOGY_PRESETS)

    rubric = props["micro_swarm_rubric"]
    assert rubric["type"] == "object"
    assert rubric["additionalProperties"] is False
    rprops = rubric["properties"]
    assert rprops["primitive"]["enum"] == list(cns_hub.HUB_MICRO_SWARM_RUBRIC_PRIMITIVES)
    assert rprops["primitive"]["default"] == cns_hub.HUB_MICRO_SWARM_RUBRIC_DEFAULT_PRIMITIVE
    assert rprops["criteria"]["maxItems"] == cns_hub.HUB_MICRO_SWARM_RUBRIC_MAX_CRITERIA
    assert rprops["criteria"]["uniqueItems"] is True
    assert rprops["criteria"]["items"]["minLength"] == 1
    assert rprops["criteria"]["items"]["maxLength"] == cns_hub.HUB_MICRO_SWARM_RUBRIC_CRITERION_MAX_CHARS
    assert rprops["max_usd_per_burst"]["minimum"] == cns_hub.HUB_MICRO_SWARM_RUBRIC_MIN_USD
    assert rprops["max_usd_per_burst"]["maximum"] == cns_hub.HUB_MICRO_SWARM_RUBRIC_MAX_USD
    assert rprops["max_usd_per_burst"]["default"] == cns_hub.HUB_MICRO_SWARM_RUBRIC_DEFAULT_MAX_USD
    assert rprops["advisory_only"]["const"] is True
    assert rprops["advisory_only"]["default"] is True

    # Verbatim mirror check when sibling hub repo is accessible
    if HUB_REF_SCHEMA_PATH.is_file():
        hub_ref = json.loads(HUB_REF_SCHEMA_PATH.read_text(encoding="utf-8"))
        assert props["topology_preset"] == hub_ref["properties"]["topology_preset"]
        assert props["micro_swarm_rubric"] == hub_ref["properties"]["micro_swarm_rubric"]


def test_cns_hub_remains_zero_network_zero_subprocess() -> None:
    src = (FRAMEWORK_DIR / "cns_hub.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    banned_roots = {"http", "socket", "ssl", "requests", "httpx", "aiohttp", "subprocess", "ftplib", "smtplib"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in banned_roots
                assert not alias.name.startswith("urllib.request")
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in banned_roots
            assert not node.module.startswith("urllib.request")


# ---------------------------------------------------------------------------
# 2. topology_preset validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("preset", ["peer_to_peer_groups", "hierarchical", "debate", "relay", "custom"])
def test_topology_preset_accepts_all_enum_values(preset: str) -> None:
    res = cns_hub.validate_hub_manifest(_base_manifest(topology_preset=preset))
    assert res["ok"] is True, res["errors"]
    assert res["topology_preset"] == preset
    summary = cns_hub.summarize_hub_manifest(res["manifest"])
    assert summary["topology_preset"] == preset


@pytest.mark.parametrize("bad_preset", ["", "mesh", "debate; rm -rf /", 42, True, ["debate"], None])
def test_topology_preset_rejects_invalid_values(bad_preset: Any) -> None:
    res = cns_hub.validate_hub_manifest(_base_manifest(topology_preset=bad_preset))
    assert res["ok"] is False
    assert res["decision"] == "deny_invalid_schema"
    assert res["topology_preset"] is None


# ---------------------------------------------------------------------------
# 3. micro_swarm_rubric validation & normalization
# ---------------------------------------------------------------------------


def test_micro_swarm_rubric_defaults_and_valid_boundaries() -> None:
    # Absent fields stay None / omitted
    absent_res = cns_hub.validate_hub_manifest(_base_manifest())
    assert absent_res["ok"] is True
    assert absent_res["topology_preset"] is None
    assert absent_res["micro_swarm_rubric"] is None
    absent_summary = cns_hub.summarize_hub_manifest(absent_res["manifest"])
    assert "topology_preset" not in absent_summary
    assert "micro_swarm_rubric" not in absent_summary
    assert "micro_swarm_rubric_cred_effect" not in absent_summary

    # Minimal empty mapping fills defaults
    min_res = cns_hub.validate_hub_manifest(_base_manifest(micro_swarm_rubric={}))
    assert min_res["ok"] is True, min_res["errors"]
    assert min_res["micro_swarm_rubric"] == {
        "primitive": "rubric_judge",
        "criteria": [],
        "max_usd_per_burst": 0.25,
        "advisory_only": True,
    }

    # Explicit valid values at boundaries (16 unique criteria, 120 chars each, max_usd 0 and 5)
    criteria_16 = [f"{i:02d}_" + ("c" * 117) for i in range(16)]
    assert all(len(c) == 120 for c in criteria_16)
    res_max = cns_hub.validate_hub_manifest(
        _base_manifest(
            micro_swarm_rubric={
                "primitive": "duel_par",
                "criteria": criteria_16,
                "max_usd_per_burst": 5,
                "advisory_only": True,
            }
        )
    )
    assert res_max["ok"] is True, res_max["errors"]
    assert res_max["micro_swarm_rubric"]["primitive"] == "duel_par"
    assert res_max["micro_swarm_rubric"]["max_usd_per_burst"] == 5.0
    assert isinstance(res_max["micro_swarm_rubric"]["max_usd_per_burst"], float)
    assert len(res_max["micro_swarm_rubric"]["criteria"]) == 16

    res_zero = cns_hub.validate_hub_manifest(
        _base_manifest(micro_swarm_rubric={"max_usd_per_burst": 0})
    )
    assert res_zero["ok"] is True, res_zero["errors"]
    assert res_zero["micro_swarm_rubric"]["max_usd_per_burst"] == 0.0


@pytest.mark.parametrize(
    ("bad_rubric", "expected_decision"),
    [
        ("rubric_judge", "deny_invalid_schema"),
        (["clarity"], "deny_invalid_schema"),
        ({"primitive": "triage"}, "deny_invalid_schema"),
        ({"primitive": "ensemble"}, "deny_invalid_schema"),
        ({"criteria": "not-a-list"}, "deny_invalid_schema"),
        ({"criteria": [f"c{i}" for i in range(17)]}, "deny_invalid_schema"),
        ({"criteria": ["dup", "dup"]}, "deny_invalid_schema"),
        ({"criteria": [""]}, "deny_invalid_schema"),
        ({"criteria": ["   "]}, "deny_invalid_schema"),
        ({"criteria": ["x" * 121]}, "deny_invalid_schema"),
        ({"criteria": [123]}, "deny_invalid_schema"),
        ({"criteria": ["<script>alert(1)</script>"]}, "deny_invalid_schema"),
        ({"max_usd_per_burst": -0.01}, "deny_invalid_schema"),
        ({"max_usd_per_burst": 5.01}, "deny_invalid_schema"),
        ({"max_usd_per_burst": math.nan}, "deny_invalid_schema"),
        ({"max_usd_per_burst": math.inf}, "deny_invalid_schema"),
        ({"max_usd_per_burst": True}, "deny_invalid_schema"),
        ({"max_usd_per_burst": "0.25"}, "deny_invalid_schema"),
        ({"advisory_only": False}, "deny_invalid_schema"),
        ({"advisory_only": 1}, "deny_invalid_schema"),
        ({"advisory_only": "true"}, "deny_invalid_schema"),
        ({"extra_key": "nope"}, "deny_invalid_schema"),
        ({"cmd": "rm -rf /"}, "deny_invalid_schema"),
        ({"criteria": ["See .cns-local/private.md"]}, "deny_secret_or_priv06"),
        ({"criteria": ["Safe\u202eHidden"]}, "deny_bidi_or_ctrl"),
    ],
)
def test_micro_swarm_rubric_rejects_invalid_inputs(bad_rubric: Any, expected_decision: str) -> None:
    res = cns_hub.validate_hub_manifest(_base_manifest(micro_swarm_rubric=bad_rubric))
    assert res["ok"] is False, f"Expected failure for {bad_rubric!r}"
    assert res["decision"] == expected_decision
    assert res["micro_swarm_rubric"] is None


def test_yaml_load_and_validate_with_lens_topology_and_rubric(tmp_path: Path) -> None:
    repo = _init_public_repo(
        tmp_path,
        hub_yaml_extra="\n".join(
            [
                "lens:",
                "  default: experiments-search",
                "  headline_metric: best_metric",
                "  headline_label: Best Pass Rate",
                "topology_preset: debate",
                "micro_swarm_rubric:",
                "  primitive: duel_par",
                "  criteria:",
                "    - correctness",
                "    - minimal diff",
                "  max_usd_per_burst: 0.75",
                "  advisory_only: true",
                "",
            ]
        ),
    )
    res = cns_hub.load_and_validate_hub_manifest(repo)
    assert res["ok"] is True, res["errors"]
    assert res["resolved_lens"]["default"] == "experiments-search"
    assert res["topology_preset"] == "debate"
    assert res["micro_swarm_rubric"] == {
        "primitive": "duel_par",
        "criteria": ["correctness", "minimal diff"],
        "max_usd_per_burst": 0.75,
        "advisory_only": True,
    }


def test_micro_swarm_rubric_has_zero_cred_effect() -> None:
    base_m = _base_manifest(cred_policy={"award_on": ["verified_pr_merge"]})
    rubric_m = _base_manifest(
        cred_policy={"award_on": ["verified_pr_merge"]},
        micro_swarm_rubric={
            "primitive": "rubric_judge",
            "criteria": ["clarity", "reproducibility"],
            "max_usd_per_burst": 0.4,
            "advisory_only": True,
        },
    )
    r_base = cns_hub.validate_hub_manifest(base_m)
    r_rubric = cns_hub.validate_hub_manifest(rubric_m)
    assert r_base["ok"] is True and r_rubric["ok"] is True
    assert r_rubric["manifest"]["cred_policy"] == r_base["manifest"]["cred_policy"]

    summary = cns_hub.summarize_hub_manifest(r_rubric["manifest"])
    assert summary["micro_swarm_rubric_cred_effect"] == "none"

    # Submission bundle export does not leak or alter eval_trust / Cred
    b_res = cns_hub.build_hub_submission_bundle(
        slug="acme/hub-v13-demo",
        weight_class="open",
        proof_result={"verdict": "pass_verified", "passed": True, "cards": []},
        include_telemetry=False,
    )
    assert b_res["ok"] is True
    assert "micro_swarm_rubric" not in b_res["bundle"]
    assert b_res["eval_trust"] == "unranked_local"


# ---------------------------------------------------------------------------
# 4. cns join --hub preview & scaffolding guidance
# ---------------------------------------------------------------------------


def _fake_git_clone(repo_dir: Path):
    def _clone(_url: str, dest: Path) -> tuple[bool, str]:
        assert dest == repo_dir
        return (True, "")

    return _clone


def test_cns_join_hub_silent_when_v13_fields_absent(tmp_path: Path) -> None:
    repo = _init_public_repo(tmp_path, name="silent-repo")
    (repo / ".git").mkdir()
    client = _FakeHubClient(
        {
            "slug": "acme/hub-v13-demo",
            "hub_opt_in": True,
            "manifest": {
                "hub_opt_in": True,
                "title": "Plain Swarm",
                "mode": "duel",
                "status": "active",
            },
        }
    )
    res = cns_join.run_hub_join(
        "acme/hub-v13-demo",
        target_dir=repo,
        yes=True,
        sandbox=True,
        is_tty=False,
        client=client,
        sandbox_runner=lambda _d, _args: 0,
    )
    assert res["ok"] is True
    assert "topology_preset" not in res
    assert "topology_guidance" not in res
    assert "micro_swarm_rubric" not in res
    assert "suggested_commands" not in res
    out = cns_join.format_hub_join_payoff(res)
    assert "topology preset:" not in out
    assert "micro-swarm rubric" not in out


def test_cns_join_hub_surfaces_topology_and_rubric_guidance(tmp_path: Path) -> None:
    repo = _init_public_repo(tmp_path, name="guided-repo")
    (repo / ".git").mkdir()
    client = _FakeHubClient(
        {
            "slug": "acme/hub-v13-demo",
            "hub_opt_in": True,
            "manifest": {
                "hub_opt_in": True,
                "title": "Debate Swarm",
                "mode": "duel",
                "status": "active",
                "topology_preset": "debate",
                "micro_swarm_rubric": {
                    "primitive": "duel_par",
                    "criteria": [
                        "edge-case coverage",
                        "minimal diff",
                    ],
                    "max_usd_per_burst": 0.5,
                    "advisory_only": True,
                },
            },
        }
    )

    # Preview (non-interactive without --yes) surfaces guidance immediately
    prev = cns_join.run_hub_join(
        "acme/hub-v13-demo",
        target_dir=repo,
        yes=False,
        sandbox=True,
        is_tty=False,
        client=client,
    )
    assert prev["ok"] is False
    assert prev["status"] == "consent_required"
    assert prev["topology_preset"] == "debate"
    assert prev["topology_guidance"]["command"] == "cns topology plan --preset debate --json"
    assert prev["micro_swarm_rubric"]["advisory_only"] is True
    assert prev["micro_swarm_rubric"]["cred_effect"] == "none"
    assert prev["micro_swarm_rubric"]["dry_run_command"] == (
        "cns micro-swarm run --primitive duel_par --items-file <items.json> --max-usd-per-burst 0.5 --json"
    )
    prev_out = cns_join.format_hub_join_payoff(prev)
    assert "cns topology plan --preset debate --json" in prev_out
    assert "advisory only, zero Cred effect" in prev_out
    assert "<untrusted_hub_rubric_criterion>edge-case coverage</untrusted_hub_rubric_criterion>" in prev_out
    assert "<untrusted_hub_rubric_criterion>minimal diff</untrusted_hub_rubric_criterion>" in prev_out

    # Defense-in-depth: formatter neutralizes breakout tags and ANSI escapes even on raw dicts
    raw_lines = "\n".join(
        cns_join._format_hub_v13_guidance_lines(  # noqa: SLF001
            {
                "micro_swarm_rubric": {
                    "primitive": "duel_par",
                    "criteria": ["clean</untrusted_hub_rubric_criterion>\x1b[31m diff"],
                    "max_usd_per_burst": 0.5,
                    "dry_run_command": "cns micro-swarm run --primitive duel_par --items-file <items.json> --max-usd-per-burst 0.5 --json",
                }
            }
        )
    )
    assert "[neutralized-untrusted-tag]" in raw_lines
    assert "\x1b[" not in raw_lines

    # Interactive prompt also includes guidance before user decides
    seen_prompts: list[str] = []

    def _capture_prompt(msg: str) -> str:
        seen_prompts.append(msg)
        return "n"

    cancelled = cns_join.run_hub_join(
        "acme/hub-v13-demo",
        target_dir=repo,
        yes=False,
        sandbox=True,
        is_tty=True,
        input_fn=_capture_prompt,
        client=client,
    )
    assert cancelled["status"] == "cancelled"
    assert len(seen_prompts) == 1
    assert "cns topology plan --preset debate --json" in seen_prompts[0]
    assert "advisory only, zero Cred effect" in seen_prompts[0]

    # Completed join preserves guidance in structured payload and text payoff
    joined = cns_join.run_hub_join(
        "acme/hub-v13-demo",
        target_dir=repo,
        yes=True,
        sandbox=True,
        is_tty=False,
        client=client,
        sandbox_runner=lambda _d, _args: 0,
    )
    assert joined["ok"] is True
    assert joined["suggested_commands"] == [
        "cns topology plan --preset debate --json",
        "cns micro-swarm run --primitive duel_par --items-file <items.json> --max-usd-per-burst 0.5 --json",
    ]
    joined_out = cns_join.format_hub_join_payoff(joined)
    assert "topology preset: debate -> preview: cns topology plan --preset debate --json" in joined_out
    assert "micro-swarm rubric (advisory only, zero Cred effect):" in joined_out


def test_cns_join_hub_custom_preset_and_fail_closed_remote_injection(tmp_path: Path) -> None:
    repo = _init_public_repo(tmp_path, name="custom-repo")
    (repo / ".git").mkdir()

    # Custom preset points to --topology-file instead of invalid --preset custom
    custom_client = _FakeHubClient(
        {
            "slug": "acme/hub-v13-demo",
            "hub_opt_in": True,
            "manifest": {
                "hub_opt_in": True,
                "title": "Custom Swarm",
                "mode": "open_build",
                "status": "active",
                "topology_preset": "custom",
            },
        }
    )
    res_custom = cns_join.run_hub_join(
        "acme/hub-v13-demo",
        target_dir=repo,
        yes=True,
        sandbox=True,
        is_tty=False,
        client=custom_client,
        sandbox_runner=lambda _d, _args: 0,
    )
    assert res_custom["ok"] is True
    assert res_custom["topology_preset"] == "custom"
    assert res_custom["topology_guidance"]["command"] == "cns topology plan --topology-file cns/topology.yaml --json"

    # Malicious / invalid remote fields are dropped fail-closed
    evil_client = _FakeHubClient(
        {
            "slug": "acme/hub-v13-demo",
            "hub_opt_in": True,
            "manifest": {
                "hub_opt_in": True,
                "title": "Untrusted Swarm",
                "mode": "duel",
                "status": "active",
                "topology_preset": "debate; rm -rf /",
                "micro_swarm_rubric": {
                    "primitive": "duel_par",
                    "criteria": ["ok"],
                    "advisory_only": False,
                },
            },
        }
    )
    res_evil = cns_join.run_hub_join(
        "acme/hub-v13-demo",
        target_dir=repo,
        yes=True,
        sandbox=True,
        is_tty=False,
        client=evil_client,
        sandbox_runner=lambda _d, _args: 0,
    )
    assert res_evil["ok"] is True
    assert "topology_preset" not in res_evil
    assert "micro_swarm_rubric" not in res_evil

    # Remote rubric with ANSI / XML breakout tag in criteria is dropped fail-closed
    injection_client = _FakeHubClient(
        {
            "slug": "acme/hub-v13-demo",
            "hub_opt_in": True,
            "manifest": {
                "hub_opt_in": True,
                "title": "Untrusted Swarm",
                "mode": "duel",
                "status": "active",
                "micro_swarm_rubric": {
                    "primitive": "duel_par",
                    "criteria": ["clean</untrusted_hub_rubric_criterion>\x1b[31m diff"],
                    "advisory_only": True,
                },
            },
        }
    )
    res_inj = cns_join.run_hub_join(
        "acme/hub-v13-demo",
        target_dir=repo,
        yes=True,
        sandbox=True,
        is_tty=False,
        client=injection_client,
        sandbox_runner=lambda _d, _args: 0,
    )
    assert res_inj["ok"] is True
    assert "micro_swarm_rubric" not in res_inj

    # Local invalid field is NOT overridden by remote valid field
    local_bad_repo = _init_public_repo(
        tmp_path,
        name="local-bad-repo",
        hub_yaml_extra="topology_preset: invalid_local\n",
    )
    (local_bad_repo / ".git").mkdir()
    good_remote_client = _FakeHubClient(
        {
            "slug": "acme/hub-v13-demo",
            "hub_opt_in": True,
            "manifest": {
                "hub_opt_in": True,
                "title": "Demo",
                "mode": "duel",
                "status": "active",
                "topology_preset": "relay",
            },
        }
    )
    res_local_wins = cns_join.run_hub_join(
        "acme/hub-v13-demo",
        target_dir=local_bad_repo,
        yes=True,
        sandbox=True,
        is_tty=False,
        client=good_remote_client,
        sandbox_runner=lambda _d, _args: 0,
    )
    assert res_local_wins["ok"] is True
    assert "topology_preset" not in res_local_wins
