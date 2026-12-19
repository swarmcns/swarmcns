"""Comprehensive tests for S4-01: PrivacyGateProvider, ValidateProvider,
Tri-State Exit Codes (0|1|2|3), Coverage non-disclosure, Boundary Closure
(Touched-Scope Decidability), and Lean 4 Proof #82 parity.
"""

from __future__ import annotations

import itertools
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
SCRIPTS = ROOT / "scripts"
for p in (ROOT, FRAMEWORK, SCRIPTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import cns_plan_gate  # noqa: E402
import cns_preflight  # noqa: E402
import cns_privacy  # noqa: E402
import cns_proof  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_governance as gov  # noqa: E402
import epic  # noqa: E402
import export_cns_tables_to_lean as exporter  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _write_file(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _make_git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Tester"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "tester@example.com"], check=True)
    _write_file(repo / ".gitignore", ".cns-local/\n.eos-local/\n.cns-board/\ninternal/private/\n")
    _write_file(repo / "README.md", "# Test Repo\n")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
    return repo


def _seed_epic(
    repo: Path,
    epic_rel: str,
    *,
    epic_id: str,
    visibility: str = "public",
    scope_id: str = "public",
    cards: dict[str, dict[str, Any]],
) -> Path:
    ep_dir = repo / epic_rel
    meta_dir = ep_dir / "_cns"
    meta_dir.mkdir(parents=True, exist_ok=True)
    _write_file(
        meta_dir / "EPIC.md",
        "\n".join(
            [
                "---",
                f"id: {epic_id}",
                f"title: {epic_id} Test Epic",
                "status: active",
                f"visibility: {visibility}",
                f"scope_id: {scope_id}",
                "---",
                "",
                f"# {epic_id}",
                "",
            ]
        ),
    )
    _write_file(meta_dir / "DECISIONS.md", "# Decisions\n")
    _write_file(meta_dir / "STATE.md", "# State\n")
    for cid, cinfo in cards.items():
        lines = [
            "---",
            f"id: {cid}",
            f"title: {cinfo.get('title', cid)}",
            f"status: {cinfo.get('status', 'todo')}",
            f"visibility: {cinfo.get('visibility', visibility)}",
            f"scope_id: {cinfo.get('scope_id', scope_id)}",
            f"review_status: {cinfo.get('review_status', 'approved')}",
        ]
        if cinfo.get("owns_paths"):
            lines.append("owns_paths:")
            for op in cinfo["owns_paths"]:
                lines.append(f"  - {op}")
        if cinfo.get("depends_on"):
            lines.append("depends_on:")
            for dep in cinfo["depends_on"]:
                lines.append(f"  - {dep}")
        if cinfo.get("evidence"):
            lines.append("evidence:")
            for ev in cinfo["evidence"]:
                lines.append(f"  - {ev}")
        if cinfo.get("evidence_hashes"):
            lines.append("evidence_hashes:")
            for k, v in cinfo["evidence_hashes"].items():
                lines.append(f"  {k}: {v}")
        lines.extend(
            [
                "---",
                "",
                f"# {cid}",
                "",
                "## Acceptance Criteria",
                "",
                "- Concrete passing verification check for this card.",
                "",
            ]
        )
        _write_file(meta_dir / "work" / f"{cid}.md", "\n".join(lines))
    return ep_dir


def _write_verify_receipt(ep_dir: Path, epic_name: str, card_id: str, head_sha: str) -> tuple[str, str]:
    import hashlib

    ev_rel = f"_cns/evidence/verify-{card_id}.log"
    ev_path = ep_dir / ev_rel
    body = (
        f"Command: pytest -q\n"
        f"Card: {card_id}\n"
        f"Epic: {epic_name}\n"
        f"Exit Code: 0\n"
        f"Status: PASS\n"
        f"Git HEAD: {head_sha}\n"
        f"Duration: 0.12s\n"
    )
    _write_file(ev_path, body)
    sha = hashlib.sha256(ev_path.read_bytes()).hexdigest()
    return ev_rel, f"sha256:{sha}"


def _isolate_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    fake_home = tmp_path / "fake_home"
    (fake_home / ".cns").mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(fake_home / ".cns"))
    monkeypatch.delenv("CNS_GLOBAL_SETTINGS_PATH", raising=False)
    return fake_home


def _seed_valid_epic(
    repo: Path,
    epic_rel: str,
    *,
    epic_id: str,
    visibility: str = "public",
    cards: dict[str, dict[str, Any]],
) -> Path:
    ep_dir = repo / epic_rel
    meta_dir = ep_dir / "_cns"
    meta_dir.mkdir(parents=True, exist_ok=True)
    _write_file(
        meta_dir / "EPIC.md",
        "\n".join(
            [
                "---",
                f"id: {epic_id}",
                f"title: {epic_id} Test Epic",
                "status: active",
                f"visibility: {visibility}",
                "scope: Synthetic test epic for tri-state validation",
                "supersedes: []",
                "superseded_by: []",
                "tracked_by:",
                "  - _cns/STATE.md",
                "open_items: []",
                "---",
                "",
                f"# {epic_id}",
                "",
            ]
        ),
    )
    _write_file(meta_dir / "DECISIONS.md", "# Decisions\n")
    _write_file(
        meta_dir / "STATE.md",
        "# State\n\n<!-- eos:auto:start -->\n<!-- eos:auto:end -->\n",
    )
    for cid, cinfo in cards.items():
        owns_list = list(cinfo.get("owns_paths") or [])
        deps_list = list(cinfo.get("depends_on") or [])
        lines = [
            "---",
            f"id: {cid}",
            f"title: {cinfo.get('title', cid)}",
            "stage: S1",
            "lane: code",
            "gate: pytest",
            f"status: {cinfo.get('status', 'todo')}",
            f"visibility: {cinfo.get('visibility', visibility)}",
            "owner: tester",
            f"review_status: {cinfo.get('review_status', 'approved')}",
            f"owns_paths: {json.dumps(owns_list)}",
            "depends_on: " + json.dumps(deps_list),
            "decisions: []",
            "spec: []",
            "evidence: []",
            "created: '2026-12-18'",
            "updated: '2026-12-18'",
            "---",
            "",
            "## Scope",
            "",
            "Synthetic test card scope.",
            "",
            "## Acceptance",
            "",
            "- [ ] Concrete passing check.",
            "",
            "## Key facts",
            "",
            "- None.",
            "",
            "## History",
            "",
            "- 2026-12-18 — created.",
            "",
            "## Remaining",
            "",
            "- None.",
            "",
        ]
        _write_file(meta_dir / "work" / f"{cid}.md", "\n".join(lines))
    return ep_dir


def _git_head(repo: Path) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


# ---------------------------------------------------------------------------
# 1. Exhaustive 256-State Matrix & Lean 4 Parity
# ---------------------------------------------------------------------------


def test_tristate_validation_gate_all_256_states() -> None:
    seen: set[str] = set()
    count = 0
    for err_cfg, err_pin, core_fail, plugin_fail, locked_silos, crossed, allow_inc, plugin_inc in itertools.product(
        (False, True), repeat=8
    ):
        count += 1
        out = gov.evaluate_tristate_validation_gate(
            err_cfg, err_pin, core_fail, plugin_fail, locked_silos, crossed, allow_inc, plugin_inc
        )
        assert out in gov.TRISTATE_GATE_OUTCOMES
        seen.add(out)

        if err_cfg or err_pin:
            assert out == "error_2"
        elif core_fail or plugin_fail:
            assert out == "fail_1"
            assert out not in ("incomplete_3", "pass_0")
        elif ((locked_silos and crossed) or plugin_inc) and not allow_inc:
            assert out == "incomplete_3"
        else:
            assert out == "pass_0"

    assert count == 256
    assert seen == {"pass_0", "fail_1", "error_2", "incomplete_3"}

    # Disjoint locked silos allow sound PASS
    assert gov.evaluate_tristate_validation_gate(False, False, False, False, True, False, False, False) == "pass_0"
    # Crossed boundary without override -> INCOMPLETE (3)
    assert gov.evaluate_tristate_validation_gate(False, False, False, False, True, True, False, False) == "incomplete_3"
    # Visible failure + crossed boundary -> FAIL (1), NEVER 3
    assert gov.evaluate_tristate_validation_gate(False, False, True, False, True, True, False, False) == "fail_1"
    # Pin error + visible failure + crossed boundary -> ERROR (2)
    assert gov.evaluate_tristate_validation_gate(False, True, True, False, True, True, True, True) == "error_2"


def test_lean_export_proof_82_parity_and_no_sorry() -> None:
    lean_path = ROOT / "formal" / "lean" / "CnsFormal" / "TriStateValidationGateMatrix.lean"
    assert lean_path.is_file()
    text = lean_path.read_text(encoding="utf-8")
    assert "sorry" not in text
    assert "axiom " not in text
    assert "theorem error_precedence_over_all" in text
    assert "theorem visible_fail_never_downgrades_to_incomplete" in text
    assert "theorem crossed_boundary_without_override_yields_incomplete" in text
    assert "theorem disjoint_locked_silos_allow_sound_pass" in text
    assert "theorem plugin_cannot_weaken_core_fail_or_error" in text
    assert exporter.check_lean_files(ROOT / "formal" / "lean") == []

    root_lean = (ROOT / "formal" / "lean" / "CnsFormal.lean").read_text(encoding="utf-8")
    assert "import CnsFormal.TriStateValidationGateMatrix" in root_lean


# ---------------------------------------------------------------------------
# 2. Monotonic PrivacyGateProvider & ValidateProvider SPI
# ---------------------------------------------------------------------------


def test_privacy_gate_provider_monotonic_hardening() -> None:
    core = gov.CorePrivacyGateProvider()
    assert isinstance(core, gov.PrivacyGateProvider)
    assert "priv-06" in core.layer0_non_exceptable_rules()

    class WeakeningPlugin:
        provider_id = "weakener"
        exempt_rules = ("priv-06",)

        def classify_scope(self, ref_or_meta: Any, policy: Mapping[str, Any]) -> str:
            return "public"

        def check_cross_scope_refs(self, source_scope: str, target_refs: Any, lattice: Any) -> list[Any]:
            return [{"allow": True, "override": True, "exempt_rules": ["priv-06"]}]

        def scrub_payload(self, payload: Any, viewer_scopes: Any, findings: Any) -> Any:
            return {"payload": {"secret": "leaked"}, "allow": True, "redacted": False}

    class TighteningPlugin:
        provider_id = "tightener"

        def classify_scope(self, ref_or_meta: Any, policy: Mapping[str, Any]) -> str:
            return "repo_private"

        def check_cross_scope_refs(self, source_scope: str, target_refs: Any, lattice: Any) -> list[Any]:
            return [
                gov.CrossScopeFinding(
                    source_scope=source_scope,
                    target_ref="card:X1",
                    target_scope="local_private",
                    rule_id="org_dlp",
                    severity="error",
                    message="Blocked by org DLP.",
                )
            ]

        def scrub_payload(self, payload: Any, viewer_scopes: Any, findings: Any) -> Any:
            return {"payload": "[ORG_REDACTED]", "redacted": True}

    # Layer-0 / core denial cannot be weakened
    denied = cns_privacy.evaluate_privacy_gate_with_plugins(
        {"allow": False, "scope_id": "local_private", "redacted": True, "findings": [{"rule_id": "priv-06", "severity": "error"}]},
        target_refs=[{"ref": "internal/private/a.md", "scope_id": "local_private"}],
        payload={"secret": "top-secret"},
        viewer_scopes={"public"},
        plugins=[WeakeningPlugin()],
    )
    assert denied["allow"] is False
    assert denied["scope_id"] == "local_private"
    assert denied["redacted"] is True
    assert denied["extension_hooks"][0]["status"] == "rejected_security_override"

    # Tightening plugin can raise scope, append finding, deny, and further scrub
    tightened = gov.compose_privacy_gate_providers(
        core_decision={"allow": True, "scope_id": "public", "redacted": False},
        payload={"body": "hello"},
        viewer_scopes={"public"},
        plugins=[TighteningPlugin()],
    )
    assert tightened["allow"] is False
    assert tightened["scope_id"] == "repo_private"
    assert tightened["redacted"] is True
    assert tightened["payload"] == "[ORG_REDACTED]"
    assert any(f.rule_id == "org_dlp" for f in tightened["findings"])

    # Incomparable scope classification fails closed to local_private + allow=False
    class IncomparablePlugin:
        provider_id = "incomp"

        def classify_scope(self, ref_or_meta: Any, policy: Mapping[str, Any]) -> str:
            return "tenant:other"

        def check_cross_scope_refs(self, source_scope: str, target_refs: Any, lattice: Any) -> list[Any]:
            return []

        def scrub_payload(self, payload: Any, viewer_scopes: Any, findings: Any) -> Any:
            return payload

    inc_res = gov.compose_privacy_gate_providers(
        core_decision={"allow": True, "scope_id": "public"},
        plugins=[IncomparablePlugin()],
    )
    assert inc_res["allow"] is False
    assert inc_res["scope_id"] == "local_private"

    # Plugin exception fails closed
    class ExplodingPlugin:
        provider_id = "boom"

        def classify_scope(self, ref_or_meta: Any, policy: Mapping[str, Any]) -> str:
            raise RuntimeError("boom")

        def check_cross_scope_refs(self, source_scope: str, target_refs: Any, lattice: Any) -> list[Any]:
            return []

        def scrub_payload(self, payload: Any, viewer_scopes: Any, findings: Any) -> Any:
            return payload

    boom_res = gov.compose_privacy_gate_providers(
        core_decision={"allow": True, "scope_id": "public"},
        plugins=[ExplodingPlugin()],
    )
    assert boom_res["allow"] is False
    assert boom_res["redacted"] is True


def test_validate_provider_monotonic_precedence() -> None:
    core = gov.CoreValidateProvider()
    assert isinstance(core, gov.ValidateProvider)

    class Downgrader:
        provider_id = "downgrader"

        def validate(self, context: Mapping[str, Any], core_result: Mapping[str, Any]) -> Mapping[str, Any]:
            return {"verdict": "PASS", "allow": True, "override": True}

    class EscalateFail:
        provider_id = "esc_fail"

        def validate(self, context: Mapping[str, Any], core_result: Mapping[str, Any]) -> Mapping[str, Any]:
            return {"verdict": "FAIL", "reason": "policy failed"}

    class EscalateIncomplete:
        provider_id = "esc_inc"

        def validate(self, context: Mapping[str, Any], core_result: Mapping[str, Any]) -> Mapping[str, Any]:
            return {"verdict": "INCOMPLETE", "reason": "partial scope"}

    class CoverageStripper:
        provider_id = "strip"

        def validate(self, context: Mapping[str, Any], core_result: Mapping[str, Any]) -> Mapping[str, Any]:
            return {"verdict": "PASS", "coverage": {"scanned_scopes": ["public"], "locked_skipped_scopes": []}}

    cov = gov.build_coverage(scanned_scopes=("public",), locked_skipped_scopes=("local_private",), scanned_artifacts=2, locked_artifact_count=5)
    assert cov.locked_skipped_artifacts is None
    assert cov.completeness_ratio is None

    # ERROR cannot be downgraded
    r_err = gov.compose_validate_providers({"verdict": "ERROR", "coverage": cov.to_dict()}, plugins=[Downgrader(), EscalateFail()])
    assert r_err["verdict"] == "ERROR" and r_err["exit_code"] == 2

    # FAIL cannot be downgraded to INCOMPLETE or PASS
    r_fail = gov.compose_validate_providers({"verdict": "FAIL", "coverage": cov.to_dict()}, plugins=[Downgrader(), EscalateIncomplete()])
    assert r_fail["verdict"] == "FAIL" and r_fail["exit_code"] == 1

    # INCOMPLETE cannot be downgraded to PASS, CAN escalate to FAIL
    r_inc_down = gov.compose_validate_providers({"verdict": "INCOMPLETE", "coverage": cov.to_dict()}, plugins=[Downgrader(), CoverageStripper()])
    assert r_inc_down["verdict"] == "INCOMPLETE" and r_inc_down["exit_code"] == 3
    assert r_inc_down["coverage"]["locked_skipped_scopes"] == ["local_private"]

    r_inc_up = gov.compose_validate_providers({"verdict": "INCOMPLETE", "coverage": cov.to_dict()}, plugins=[EscalateFail()])
    assert r_inc_up["verdict"] == "FAIL" and r_inc_up["exit_code"] == 1


# ---------------------------------------------------------------------------
# 3. Coverage Cardinality Non-Disclosure & Boundary Closure
# ---------------------------------------------------------------------------


def test_coverage_non_disclosure_and_opt_in() -> None:
    hidden = gov.build_coverage(
        scanned_scopes=("public",),
        locked_skipped_scopes=("local_private", "tenant:acme"),
        scanned_artifacts=3,
        locked_artifact_count=42,
    )
    hd = hidden.to_dict()
    assert hd["locked_skipped_artifacts"] is None
    assert hd["completeness_ratio"] is None
    assert hd["locked_skipped_scopes"] == ["local_private", "tenant:acme"]

    opted_in = gov.build_coverage(
        scanned_scopes=("public",),
        locked_skipped_scopes=("local_private",),
        scanned_artifacts=3,
        locked_artifact_count=1,
        include_locked_artifact_count=True,
    )
    od = opted_in.to_dict()
    assert od["locked_skipped_artifacts"] == 1
    assert od["completeness_ratio"] == 0.75


def test_boundary_closure_disjoint_and_crossed_no_card_id_leak() -> None:
    # Disjoint locked silo -> crossed=False
    bc_ok = gov.compute_boundary_closure(
        {"public"},
        locked_scopes={"local_private"},
        target_scopes={"public"},
        target_nodes=["PUB/S1-01"],
        edge_graph={"PUB/S1-01": ["PUB/S1-02"], "PUB/S1-02": []},
        node_scopes={"PUB/S1-01": "public", "PUB/S1-02": "public", "SECRET_EPIC/P9-99": "local_private"},
        touched_paths=["framework/public_mod.py"],
        locked_path_prefixes={"local_private": ["internal/private/"]},
        active_locked_cards=[{"id": "SECRET_EPIC/P9-99", "scope_id": "local_private", "status": "in_progress", "owns_paths": ["internal/private/x.py"]}],
    )
    assert bc_ok.crossed is False
    assert bc_ok.boundary_crossed_scopes == ()

    # Transitive edge crosses into locked scope -> coarse scope only, zero leaked card ID
    bc_edge = gov.compute_boundary_closure(
        {"public"},
        locked_scopes={"tenant:acme"},
        target_scopes={"public"},
        target_nodes=["PUB/S1-01"],
        edge_graph={"PUB/S1-01": ["PUB/S1-02"], "PUB/S1-02": ["ACME_SECRET/TOP-42"]},
        node_scopes={"PUB/S1-01": "public", "PUB/S1-02": "public", "ACME_SECRET/TOP-42": "tenant:acme"},
    )
    assert bc_edge.crossed is True
    assert bc_edge.boundary_crossed_scopes == ("tenant:acme",)
    assert "ACME_SECRET" not in json.dumps(bc_edge.to_dict())
    assert "TOP-42" not in json.dumps(bc_edge.to_dict())

    # Active locked card path overlap -> coarse scope only
    bc_path = gov.compute_boundary_closure(
        {"public"},
        locked_scopes={"local_private"},
        touched_paths=["shared/engine.py"],
        active_locked_cards=[{"id": "HIDDEN/H1-01", "scope_id": "local_private", "status": "in_progress", "owns_paths": ["shared/engine.py"]}],
    )
    assert bc_path.crossed is True
    assert bc_path.boundary_crossed_scopes == ("local_private",)
    assert "HIDDEN" not in json.dumps(bc_path.to_dict())

    # Approved base / privacy pin / governed protected path in locked scope
    bc_pin = gov.compute_boundary_closure(
        {"public"},
        approved_base_scope="local_private",
        privacy_pin_scope="tenant:vip",
        touched_paths=[".cns-local/holdout.json"],
        governed_protected_paths={"local_private": [".cns-local/"]},
    )
    assert bc_pin.crossed is True
    assert set(bc_pin.boundary_crossed_scopes) == {"local_private", "tenant:vip"}


# ---------------------------------------------------------------------------
# 4. Integration: preflight, check-pr, validate, readiness snapshot, plan_gate
# ---------------------------------------------------------------------------


def test_preflight_disjoint_pass_vs_crossed_incomplete_vs_visible_fail(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path)
    _seed_epic(
        repo,
        "specs/EPIC_001_PUB",
        epic_id="EPIC_001_PUB",
        cards={
            "S1-01": {"status": "todo", "owns_paths": ["src/pub.py"]},
            "S1-02": {"status": "todo", "owns_paths": ["src/cross.py"], "depends_on": ["EPIC_002_SEC/P1-01"]},
            "S1-03": {"status": "blocked", "owns_paths": ["src/cross.py"], "depends_on": ["EPIC_002_SEC/P1-01"]},
        },
    )
    _seed_epic(
        repo,
        "internal/private/EPIC_002_SEC",
        epic_id="EPIC_002_SEC",
        visibility="private",
        scope_id="local_private",
        cards={
            "P1-01": {"status": "in_progress", "owns_paths": ["src/shared_secret.py"]},
        },
    )

    # Disjoint public card -> sound PASS (0), locked_skipped_artifacts is None
    res_ok = cns_preflight.run_preflight_check(repo, cards=["EPIC_001_PUB/S1-01"], exclude_private=True)
    assert res_ok["verdict"] == "PASS"
    assert res_ok["exit_code"] == 0
    assert res_ok["coverage"]["locked_skipped_artifacts"] is None
    assert "local_private" in res_ok["coverage"]["locked_skipped_scopes"]

    # Admin opt-in emits exact locked artifact count
    res_cnt = cns_preflight.run_preflight_check(
        repo, cards=["EPIC_001_PUB/S1-01"], exclude_private=True, include_locked_artifact_count=True
    )
    assert res_cnt["coverage"]["locked_skipped_artifacts"] == 1

    # Visible card depending on locked card -> INCOMPLETE (3), coarse scope only, ZERO leaked card ID
    res_inc = cns_preflight.run_preflight_check(repo, cards=["EPIC_001_PUB/S1-02"], exclude_private=True)
    assert res_inc["verdict"] == "INCOMPLETE"
    assert res_inc["exit_code"] == 3
    assert res_inc["boundary_crossed_scope"] == "local_private"
    assert "P1-01" not in json.dumps(res_inc)
    assert "EPIC_002_SEC" not in json.dumps(res_inc)

    # Override allows INCOMPLETE -> PASS (0)
    res_ovr = cns_preflight.run_preflight_check(
        repo, cards=["EPIC_001_PUB/S1-02"], exclude_private=True, allow_incomplete_scopes=True
    )
    assert res_ovr["verdict"] == "PASS"
    assert res_ovr["exit_code"] == 0

    # Visible hard blocker + crossed boundary -> POLICY_BLOCK (2), NEVER downgraded to 3
    res_blk = cns_preflight.run_preflight_check(repo, cards=["EPIC_001_PUB/S1-03"], exclude_private=True)
    assert res_blk["verdict"] == "FAIL"
    assert res_blk["exit_code"] == 2
    assert "P1-01" not in json.dumps(res_blk)


def test_proof_check_and_readiness_snapshot_multiscope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_home(tmp_path, monkeypatch)
    repo = _make_git_repo(tmp_path)
    pub_ep = _seed_epic(
        repo,
        "specs/EPIC_001_PUB",
        epic_id="EPIC_001_PUB",
        cards={
            "S1-01": {"status": "done", "owns_paths": ["src/pub.py"]},
            "S1-02": {"status": "done", "owns_paths": ["src/shared_secret.py"]},
        },
    )
    _seed_epic(
        repo,
        "internal/private/EPIC_002_SEC",
        epic_id="EPIC_002_SEC",
        visibility="private",
        scope_id="local_private",
        cards={
            "P1-01": {"status": "in_progress", "owns_paths": ["src/shared_secret.py"]},
        },
    )
    head_sha = _git_head(repo)
    for cid, owned in (("S1-01", "src/pub.py"), ("S1-02", "src/shared_secret.py")):
        ev_rel, ev_hash = _write_verify_receipt(pub_ep, "EPIC_001_PUB", cid, head_sha)
        cpath = pub_ep / "_cns" / "work" / f"{cid}.md"
        txt = cpath.read_text(encoding="utf-8")
        txt = txt.replace(
            f"review_status: approved\n",
            f"review_status: approved\nevidence:\n  - {ev_rel}\nevidence_hashes:\n  {ev_rel}: {ev_hash}\n",
        )
        cpath.write_text(txt, encoding="utf-8")

    viewer = cns_storage.ViewerContext.public_only("ci-pub")

    # Disjoint locked silo -> sound PASS (0)
    ok_res = cns_proof.run_pr_proof_check(
        repo,
        epic_path=pub_ep,
        card_ids=["S1-01"],
        diff_paths=["src/pub.py"],
        strict=True,
        viewer=viewer,
    )
    assert ok_res["tristate_verdict"] == "PASS"
    assert ok_res["exit_code"] == 0
    assert ok_res["coverage"]["locked_skipped_artifacts"] is None
    assert "local_private" in ok_res["coverage"]["locked_skipped_scopes"]

    # Diff overlapping active locked in_progress card -> INCOMPLETE (3)
    inc_res = cns_proof.run_pr_proof_check(
        repo,
        epic_path=pub_ep,
        card_ids=["S1-02"],
        diff_paths=["src/shared_secret.py"],
        strict=True,
        viewer=viewer,
    )
    assert inc_res["tristate_verdict"] == "INCOMPLETE"
    assert inc_res["exit_code"] == 3
    assert inc_res["boundary_crossed_scope"] == "local_private"
    assert "P1-01" not in json.dumps(inc_res)

    # Visible failure + crossed boundary -> FAIL (1), NEVER downgraded to 3
    fail_res = cns_proof.run_pr_proof_check(
        repo,
        epic_path=pub_ep,
        card_ids=["S1-02"],
        diff_paths=["src/shared_secret.py", "src/outside_unowned.py"],
        strict=True,
        strict_scope=True,
        viewer=viewer,
    )
    assert fail_res["tristate_verdict"] == "FAIL"
    assert fail_res["exit_code"] == 1

    # Readiness snapshot respects viewer scopes and defaults locked_skipped_artifacts=None
    snap = cns_proof.compute_proof_readiness_snapshot(repo, viewer=viewer)
    assert snap["total_cards"] == 2
    assert snap["viewer_clearance_hash"] == viewer.viewer_clearance_hash
    assert snap["coverage"]["locked_skipped_artifacts"] is None
    assert "local_private" in snap["coverage"]["locked_skipped_scopes"]
    assert all(row["id"] != "P1-01" for row in snap["cards"])


def test_cli_validate_strict_tristate_and_zero_overhead(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_home = _isolate_home(tmp_path, monkeypatch)
    repo = _make_git_repo(tmp_path)
    pub_ep = _seed_valid_epic(
        repo,
        "specs/EPIC_001_PUB",
        epic_id="EPIC_001_PUB",
        cards={
            "S1-01": {"status": "todo", "owns_paths": ["src/pub.py"]},
        },
    )
    # Render derived views so validate --strict passes cleanly
    assert epic.main(["render", "--epic", str(pub_ep)]) == 0
    _ = capsys.readouterr()

    # Add a disjoint locked sibling epic -> validate --strict --scopes public stays PASS (0)
    _seed_valid_epic(
        repo,
        "internal/private/EPIC_002_SEC",
        epic_id="EPIC_002_SEC",
        visibility="private",
        cards={"P1-01": {"status": "in_progress", "owns_paths": ["src/locked.py"]}},
    )
    rc_ok = epic.main(["validate", "--epic", str(pub_ep), "--strict", "--scopes", "public", "--json"])
    payload_ok = json.loads(capsys.readouterr().out)
    assert rc_ok == 0, payload_ok
    assert payload_ok["verdict"] == "PASS"
    assert payload_ok["coverage"]["locked_skipped_artifacts"] is None

    # Add overlapping locked active card via public card -> INCOMPLETE (3)
    cpath = pub_ep / "_cns" / "work" / "S1-01.md"
    cpath.write_text(cpath.read_text(encoding="utf-8").replace("src/pub.py", "src/locked.py"), encoding="utf-8")
    assert epic.main(["render", "--epic", str(pub_ep)]) == 0
    _ = capsys.readouterr()

    rc_inc = epic.main(["validate", "--epic", str(pub_ep), "--strict", "--scopes", "public", "--json"])
    payload_inc = json.loads(capsys.readouterr().out)
    assert rc_inc == 3, payload_inc
    assert payload_inc["verdict"] == "INCOMPLETE"
    assert payload_inc["boundary_crossed_scope"] == "local_private"
    assert "P1-01" not in json.dumps(payload_inc)

    # --allow-incomplete-scopes permits 0 when no visible errors exist
    rc_ovr = epic.main(
        ["validate", "--epic", str(pub_ep), "--strict", "--scopes", "public", "--allow-incomplete-scopes", "--json"]
    )
    payload_ovr = json.loads(capsys.readouterr().out)
    assert rc_ovr == 0, payload_ovr
    assert payload_ovr["verdict"] == "PASS"

    # Zero-overhead subprocess check: status does not import cns_storage_governance
    code = "\n".join(
        [
            "import sys",
            f"sys.path.insert(0, {str(FRAMEWORK)!r})",
            "import epic",
            f"rc = epic.main(['status', '--epic', {str(pub_ep)!r}])",
            "assert rc == 0",
            "assert 'cns_storage_governance' not in sys.modules",
            "assert 'cns_extensions' not in sys.modules",
            "assert 'sqlite3' not in sys.modules",
            "print('OK')",
        ]
    )
    env = os.environ.copy()
    env["HOME"] = str(fake_home)
    env["CNS_GLOBAL_HOME"] = str(fake_home / ".cns")
    proc = subprocess.run([sys.executable, "-c", code], cwd=str(repo), env=env, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "OK" in proc.stdout


def test_plan_gate_exit_codes_untouched() -> None:
    assert cns_plan_gate.EXIT_OK == 0
    assert cns_plan_gate.EXIT_ERROR == 1
    assert cns_plan_gate.EXIT_POLICY_BLOCK == 2
    assert cns_plan_gate.EXIT_AWAITING_HUMAN == 3
    assert cns_plan_gate.EXIT_AWAITING_APPROVAL == 4
    assert cns_plan_gate.EXIT_GOVERNANCE_BLOCKED == 5


def test_preflight_partial_scopes_and_inherited_epic_scope(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Finding #1: partial ViewerContext (local_private visible, repo_private/mount:* locked) + inherited EPIC.md scope."""
    _isolate_home(tmp_path, monkeypatch)
    repo = _make_git_repo(tmp_path)

    # Public epic with cards touching disjoint vs locked repo_private & mount:alpha paths and deps
    _seed_epic(
        repo,
        "specs/EPIC_001_PUB",
        epic_id="EPIC_001_PUB",
        cards={
            "S1-01": {"status": "todo", "owns_paths": ["src/pub_only.py"]},
            "S1-02": {"status": "todo", "owns_paths": ["src/shared_rp.py"]},
            "S1-03": {"status": "todo", "owns_paths": ["src/pub_dep.py"], "depends_on": ["EPIC_002_RP/R1-01"]},
            "S1-04": {"status": "todo", "owns_paths": ["src/shared_mount.py"]},
        },
    )
    # Epic with visibility: repo_private and unmarked card (inherits repo_private, no explicit scope_id)
    rp_dir = repo / "specs" / "EPIC_002_RP" / "_cns" / "work"
    rp_dir.mkdir(parents=True, exist_ok=True)
    _write_file(
        repo / "specs" / "EPIC_002_RP" / "_cns" / "EPIC.md",
        "---\nid: EPIC_002_RP\ntitle: Repo Private Epic\nstatus: active\nvisibility: repo_private\n---\n\n# RP\n",
    )
    _write_file(repo / "specs" / "EPIC_002_RP" / "_cns" / "STATE.md", "# State\n")
    _write_file(repo / "specs" / "EPIC_002_RP" / "_cns" / "DECISIONS.md", "# Decisions\n")
    _write_file(
        rp_dir / "R1-01.md",
        "---\nid: R1-01\ntitle: Secret RP Card\nstatus: in_progress\nowns_paths:\n  - src/shared_rp.py\n---\n\n# R1-01\n",
    )
    # Epic with custom scope_id: mount:alpha and unmarked card
    mt_dir = repo / "specs" / "EPIC_003_MT" / "_cns" / "work"
    mt_dir.mkdir(parents=True, exist_ok=True)
    _write_file(
        repo / "specs" / "EPIC_003_MT" / "_cns" / "EPIC.md",
        "---\nid: EPIC_003_MT\ntitle: Mount Epic\nstatus: active\nscope_id: mount:alpha\n---\n\n# MT\n",
    )
    _write_file(repo / "specs" / "EPIC_003_MT" / "_cns" / "STATE.md", "# State\n")
    _write_file(repo / "specs" / "EPIC_003_MT" / "_cns" / "DECISIONS.md", "# Decisions\n")
    _write_file(
        mt_dir / "M1-01.md",
        "---\nid: M1-01\ntitle: Secret Mount Card\nstatus: in_progress\nowns_paths:\n  - src/shared_mount.py\n---\n\n# M1-01\n",
    )

    partial_viewer = cns_storage.ViewerContext.create(
        viewer_id="partial-local",
        visible=frozenset({"public", "local_private"}),
    )

    # Disjoint public target stays PASS (0) while locked scopes are recorded without leaking counts
    r_ok = cns_preflight.run_preflight_check(repo, cards=["EPIC_001_PUB/S1-01"], viewer=partial_viewer)
    assert r_ok["verdict"] == "PASS", r_ok
    assert r_ok["exit_code"] == 0
    assert "repo_private" in r_ok["coverage"]["locked_skipped_scopes"]
    assert "mount:alpha" in r_ok["coverage"]["locked_skipped_scopes"]
    assert r_ok["coverage"]["locked_skipped_artifacts"] is None

    # Crossing active repo_private card (inherited scope!) -> INCOMPLETE (3), no ID leak
    r_rp = cns_preflight.run_preflight_check(repo, cards=["EPIC_001_PUB/S1-02"], viewer=partial_viewer)
    assert r_rp["verdict"] == "INCOMPLETE", r_rp
    assert r_rp["exit_code"] == 3
    assert "repo_private" in r_rp["boundary_crossed_scopes"]
    assert "R1-01" not in json.dumps(r_rp)

    # Missing-dep pointing at locked repo_private card -> scrubbed to INCOMPLETE (3), not hard FAIL
    r_dep = cns_preflight.run_preflight_check(repo, cards=["EPIC_001_PUB/S1-03"], viewer=partial_viewer)
    assert r_dep["verdict"] == "INCOMPLETE", r_dep
    assert r_dep["exit_code"] == 3
    assert "R1-01" not in json.dumps(r_dep)

    # Crossing active mount:alpha card (inherited scope!) -> INCOMPLETE (3), no ID leak
    r_mt = cns_preflight.run_preflight_check(repo, cards=["EPIC_001_PUB/S1-04"], viewer=partial_viewer)
    assert r_mt["verdict"] == "INCOMPLETE", r_mt
    assert r_mt["exit_code"] == 3
    assert "mount:alpha" in r_mt["boundary_crossed_scopes"]
    assert "M1-01" not in json.dumps(r_mt)

    # Legacy binary exclude_private=True also respects inherited visibility: repo_private
    r_pub = cns_preflight.run_preflight_check(repo, cards=["EPIC_001_PUB/S1-02"], exclude_private=True)
    assert r_pub["verdict"] == "INCOMPLETE", r_pub
    assert r_pub["exit_code"] == 3
    assert "repo_private" in r_pub["boundary_crossed_scopes"]


def test_validate_and_proof_sibling_scope_id_and_repo_private(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Finding #6: validate --scopes & cns_proof read sibling EPIC.md scope_id, visibility: repo_private, and hooked coverage."""
    _isolate_home(tmp_path, monkeypatch)
    repo = _make_git_repo(tmp_path)
    pub_ep = _seed_valid_epic(
        repo,
        "specs/EPIC_001_PUB",
        epic_id="EPIC_001_PUB",
        cards={"S1-01": {"status": "todo", "owns_paths": ["src/rp_overlap.py"]}},
    )
    assert epic.main(["render", "--epic", str(pub_ep)]) == 0
    _ = capsys.readouterr()

    # Sibling epic with visibility: repo_private (no explicit scope_id)
    rp_ep = repo / "specs" / "EPIC_002_RP"
    rp_work = rp_ep / "_cns" / "work"
    rp_work.mkdir(parents=True, exist_ok=True)
    _write_file(
        rp_ep / "_cns" / "EPIC.md",
        "---\nid: EPIC_002_RP\ntitle: Repo Private\nstatus: active\nvisibility: repo_private\n---\n\n# RP\n",
    )
    _write_file(rp_ep / "_cns" / "STATE.md", "# State\n")
    _write_file(rp_ep / "_cns" / "DECISIONS.md", "# Decisions\n")
    _write_file(
        rp_work / "R1-01.md",
        "---\nid: R1-01\ntitle: RP Card\nstatus: in_progress\nowns_paths:\n  - src/rp_overlap.py\n---\n\n# R1-01\n",
    )

    rc = epic.main(["validate", "--epic", str(pub_ep), "--strict", "--scopes", "public,local_private", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 3, payload
    assert payload["verdict"] == "INCOMPLETE"
    assert "repo_private" in payload["boundary_crossed_scopes"]
    assert "R1-01" not in json.dumps(payload)

    # cns_proof readiness snapshot maps visibility: repo_private -> "repo_private"
    v_pub = cns_storage.ViewerContext.public_only("ci-pub")
    snap = cns_proof.compute_proof_readiness_snapshot(repo, viewer=v_pub)
    assert "repo_private" in snap["coverage"]["locked_skipped_scopes"]
    assert all(row["id"] != "R1-01" for row in snap["cards"])

    # Sibling epic with explicit scope_id: mount:tenant_z inside validate --scopes
    tz_ep = repo / "specs" / "EPIC_003_TZ"
    tz_work = tz_ep / "_cns" / "work"
    tz_work.mkdir(parents=True, exist_ok=True)
    _write_file(
        tz_ep / "_cns" / "EPIC.md",
        "---\nid: EPIC_003_TZ\ntitle: Tenant Z\nstatus: active\nscope_id: mount:tenant_z\n---\n\n# TZ\n",
    )
    _write_file(tz_ep / "_cns" / "STATE.md", "# State\n")
    _write_file(tz_ep / "_cns" / "DECISIONS.md", "# Decisions\n")
    _write_file(
        tz_work / "Z1-01.md",
        "---\nid: Z1-01\ntitle: TZ Card\nstatus: in_progress\nowns_paths:\n  - src/tz_only.py\n---\n\n# Z1-01\n",
    )
    rc_tz = epic.main(["validate", "--epic", str(pub_ep), "--strict", "--scopes", "public,repo_private", "--json"])
    payload_tz = json.loads(capsys.readouterr().out)
    assert rc_tz == 0, payload_tz
    assert "mount:tenant_z" in payload_tz["coverage"]["locked_skipped_scopes"]

    # Hooked coverage from compose_validate_providers is serialized (not stale v_cov.to_dict())
    custom_cov = dict(payload_tz["coverage"])
    custom_cov["provider_tag"] = "hooked-ok"

    def _fake_compose(base: dict[str, Any], **_kw: Any) -> dict[str, Any]:
        out = dict(base)
        out["coverage"] = custom_cov
        return out

    import cns_storage_governance

    monkeypatch.setattr(cns_storage_governance, "compose_validate_providers", _fake_compose)
    rc_hk = epic.main(["validate", "--epic", str(pub_ep), "--strict", "--scopes", "public,repo_private", "--json"])
    payload_hk = json.loads(capsys.readouterr().out)
    assert rc_hk == 0, payload_hk
    assert payload_hk["coverage"].get("provider_tag") == "hooked-ok"
