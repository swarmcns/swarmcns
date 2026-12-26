# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Tests for SwarmCNS Hub ratchets, TLA+ model registration, <cns-progress-map>
micro-bar mode, Handbook #51, LICENSING.md Edge sync, and Assistant Knowledge parity.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = REPO_ROOT / "framework"
SCRIPTS_DIR = REPO_ROOT / "scripts"
for _p in (str(FRAMEWORK_DIR), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import check_cns_invariants as invariants  # noqa: E402
import cns_control  # noqa: E402
import run_tlc  # noqa: E402


def test_check_v2100_hub_invariants_passes_on_repo() -> None:
    errors: list[str] = []
    invariants.check_v2100_hub_invariants(errors, repo_root=REPO_ROOT)
    assert errors == [], f"Unexpected Hub invariant errors: {errors}"
    assert "framework/cns_hub_client.py" in invariants._V190_SANCTIONED_NETWORK_FILES


def test_check_v2100_hub_invariants_detects_regressions(tmp_path: Path) -> None:
    # Seed minimal synthetic repo violating every ratchet class
    (tmp_path / "framework").mkdir(parents=True)
    (tmp_path / "scripts").mkdir(parents=True)
    (tmp_path / "actions" / "cns-hub-report").mkdir(parents=True)
    (tmp_path / "examples" / "ci").mkdir(parents=True)
    (tmp_path / "formal" / "lean" / "CnsFormal").mkdir(parents=True)

    (tmp_path / "framework" / "cns_hub.py").write_text("import urllib.request\n", encoding="utf-8")
    (tmp_path / "framework" / "cns_hub_client.py").write_text(
        "import urllib.request\nurllib.request.urlopen('https://example.com')\n",
        encoding="utf-8",
    )
    (tmp_path / "framework" / "cns_trust.py").write_text(
        "PRESERVED_UNHASHED_EOS_FILES = frozenset({'cns_repo_config.yaml'})\n"
        "CORE_REQUIRED_EOS_FILES = ('cns_config.py',)\n",
        encoding="utf-8",
    )
    (tmp_path / "scripts" / "install.py").write_text(
        "REQUIRED_PACKAGED_RUNTIME_ASSETS = ('epic.py',)\n",
        encoding="utf-8",
    )
    (tmp_path / "framework" / "cns_mcp.py").write_text(
        "HUMAN_ONLY_ESCAPE_TOOLS = frozenset({'cns_trust_approve'})\n",
        encoding="utf-8",
    )
    (tmp_path / "framework" / "cns_extensions.py").write_text(
        "_FALLBACK_HUMAN_ONLY_ESCAPE_TOOLS = frozenset({'cns_trust_approve'})\n",
        encoding="utf-8",
    )
    (tmp_path / "actions" / "cns-hub-report" / "LICENSE").write_text("MIT License\n", encoding="utf-8")
    (tmp_path / "actions" / "cns-hub-report" / "report.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "actions" / "cns-hub-report" / "action.yml").write_text(
        "runs:\n  steps:\n    - uses: actions/checkout@v4\n",
        encoding="utf-8",
    )
    (tmp_path / "examples" / "ci" / "cns-hub-report.yml").write_text(
        "on:\n  pull_request_target:\njobs:\n  eval:\n    timeout-minutes: 30\n"
        "    steps:\n      - uses: actions/checkout@v4\n",
        encoding="utf-8",
    )
    (tmp_path / "formal" / "lean" / "CnsFormal.lean").write_text(
        "import CnsFormal.OnlyOne\n",
        encoding="utf-8",
    )
    (tmp_path / "scripts" / "export_cns_tables_to_lean.py").write_text("# empty\n", encoding="utf-8")

    errors: list[str] = []
    invariants.check_v2100_hub_invariants(errors, repo_root=tmp_path)
    joined = "\n".join(errors)

    assert "zero-network violation" in joined
    assert "bare urllib.request.urlopen()" in joined
    assert "_PinnedSSRFHTTPSHandler" in joined
    assert "missing 'hub.yaml'" in joined
    assert "CORE_REQUIRED_EOS_FILES missing" in joined
    assert "REQUIRED_PACKAGED_RUNTIME_ASSETS missing" in joined
    assert "cns_mcp.py::HUMAN_ONLY_ESCAPE_TOOLS missing" in joined
    assert "cns_extensions.py::_FALLBACK_HUMAN_ONLY_ESCAPE_TOOLS missing" in joined
    assert "must be Apache-2.0" in joined
    assert "must pin 'sha'" in joined
    assert "pull_request_target" in joined
    assert "unpinned action" in joined
    assert "timeout-minutes=30 exceeds ceiling 10" in joined
    assert "retention-days: 1" in joined
    assert "persist-credentials: false" in joined
    assert "Lean count violation" in joined


def test_cns_hub_cred_ledger_tla_registered_and_valid() -> None:
    assert "CnsHubCredLedger" in run_tlc.KNOWN_TLA_MODULES
    tla_path = REPO_ROOT / "formal" / "tla" / "CnsHubCredLedger.tla"
    fixed_cfg = REPO_ROOT / "formal" / "tla" / "CnsHubCredLedger_Fixed.cfg"
    buggy_cfg = REPO_ROOT / "formal" / "tla" / "CnsHubCredLedger_Buggy.cfg"

    assert tla_path.is_file()
    assert fixed_cfg.is_file()
    assert buggy_cfg.is_file()

    tla_txt = tla_path.read_text(encoding="utf-8")
    assert "Models: framework/cns_hub.py" in tla_txt
    for inv in (
        "InvNoDuplicateOidcJti",
        "InvNoDuplicateCred",
        "InvMonotonicRevocation",
        "InvRankedBucketSum",
        "InvCommunityBucketSum",
        "InvNoGraduateWithOpenChallenge",
    ):
        assert inv in tla_txt
        assert inv in fixed_cfg.read_text(encoding="utf-8")
        assert inv in buggy_cfg.read_text(encoding="utf-8")

    # Discovery finds both configs with expected pass/fail verdicts
    cfgs = [c for c in run_tlc.discover_configs() if c["module"] == "CnsHubCredLedger"]
    by_name = {Path(c["config"]).name: c["expected"] for c in cfgs}
    assert by_name == {
        "CnsHubCredLedger_Buggy.cfg": "fail",
        "CnsHubCredLedger_Fixed.cfg": "pass",
    }

    # Verify --module filter on --list
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "run_tlc.py"), "--list", "--module", "CnsHubCredLedger"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    assert "CnsHubCredLedger_Fixed.cfg" in proc.stdout
    assert "CnsHubCredLedger_Buggy.cfg" in proc.stdout
    assert "CnsClaimReorder" not in proc.stdout


def test_cns_widget_micro_mode_zero_innerhtml_and_i18n_parity() -> None:
    widget_path = FRAMEWORK_DIR / "site_assets" / "cns-widget.js"
    src = widget_path.read_text(encoding="utf-8")

    assert "innerHTML" not in src
    assert "outerHTML" not in src
    assert "document.write" not in src
    assert '"micro"' in src
    assert "eos-micro-shell" in src
    assert "_renderMicro" in src
    assert '"compact"' in src
    # All 14 locales define the `micro` key
    micro_entries = re.findall(r'^\s+micro:\s*"[^"]+"', src, flags=re.MULTILINE)
    assert len(micro_entries) == 14, f"Expected 14 localized 'micro' entries, got {len(micro_entries)}"


def test_handbook_51_licensing_and_assistant_knowledge_parity() -> None:
    hb_path = REPO_ROOT / "docs" / "handbooks" / "SWARMCNS_HUB_AND_DUELS_HANDBOOK.md"
    hb_index = REPO_ROOT / "docs" / "handbooks" / "README.md"
    lic_path = REPO_ROOT / "docs" / "LICENSING.md"
    arch_path = REPO_ROOT / "docs" / "ARCHITECTURE.md"
    map_path = REPO_ROOT / "docs" / "PLATFORM_ARCHITECTURE_MAP.md"
    know_path = FRAMEWORK_DIR / "CNS_ASSISTANT_KNOWLEDGE.md"

    assert hb_path.is_file()
    hb_txt = hb_path.read_text(encoding="utf-8")
    # 5-part structure & external-reader cleanliness (zero internal epic/card/wave IDs)
    for sec in (
        "## 1. Executive Summary",
        "## 2. Real-World Use Cases",
        "## 3. Concrete High-Level Worked Example",
        "## 4. Step-by-Step Setup & Implementation Guide",
        "## 5. Full Technical Specification & Reference Details",
        "## Related Documentation",
    ):
        assert sec in hb_txt
    assert not re.search(r"\bEPIC_\d{3}", hb_txt)
    assert not re.search(r"\bS[1-4]-0[1-9]\b", hb_txt)
    assert not re.search(r"\bWave\s+[0-9]+\b", hb_txt, flags=re.IGNORECASE)

    index_txt = hb_index.read_text(encoding="utf-8")
    assert "All 51 Handbooks by Domain" in index_txt
    assert "SWARMCNS_HUB_AND_DUELS_HANDBOOK.md" in index_txt

    lic_txt = lic_path.read_text(encoding="utf-8")
    assert "actions/cns-hub-report/" in lic_txt
    assert "Apache-2.0" in lic_txt

    for doc_p in (arch_path, map_path, know_path):
        txt = doc_p.read_text(encoding="utf-8")
        assert "framework/cns_hub.py" in txt, f"Missing framework/cns_hub.py in {doc_p}"
        assert "framework/cns_hub_client.py" in txt, f"Missing framework/cns_hub_client.py in {doc_p}"

    # Verify $0 Chat Assistant returns grounded Hub & `cns hub` coverage
    reply = cns_control._local_grounded_chat(
        {"meta": {}, "epics": [], "cards": [], "items": [], "decisions": [], "owner_inbox": [], "audit": {}, "board": {}},
        "How do I use cns hub and Swarm Duels?",
        writable=False,
    )
    assert reply["provider"] == "local"
    assert "cns_hub.py" in reply["reply"]
    assert "cns_hub_client.py" in reply["reply"]
    assert "cns hub" in reply["reply"]
    assert "SWARMCNS_HUB_AND_DUELS_HANDBOOK.md" in reply["reply"]
