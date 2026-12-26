"""Regression tests for EPIC_063_HEB S1-02: fail-closed DOC-05 legacy pre-ledger polish + Housekeep guard."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
SCRIPTS = ROOT / "scripts"
for _p in (str(FRAMEWORK), str(SCRIPTS), str(ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_board  # noqa: E402
import cns_config  # noqa: E402
import cns_doctor  # noqa: E402
import cns_housekeep  # noqa: E402
import cns_mandates  # noqa: E402
import cns_proof  # noqa: E402
import epic as epic_mod  # noqa: E402
import install as install_mod  # noqa: E402


VALID_HASH_12 = "0123456789ab"
VALID_HASH_64 = "abcdef0123456789" * 4

VALID_ERR_PLAIN = (
    f"S1-01: verification receipt integrity failed: v2 verification receipt "
    f"specs/EPIC_001/evidence.md [sha256:{VALID_HASH_12}] was not recorded in verify_receipts.jsonl."
)
VALID_ERR_CNS = (
    f"S1-02: verification receipt integrity failed: v2 verification receipt "
    f"specs/EPIC_001/evidence.md [sha256:{VALID_HASH_64}] was not recorded in .cns-local/verify_receipts.jsonl."
)
VALID_ERR_EOS = (
    f"S1-03: verification receipt integrity failed: v2 verification receipt "
    f"specs/EPIC_001/evidence.md [sha256:{VALID_HASH_12}] was not recorded in .eos-local/verify_receipts.jsonl."
)


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    fake_home = tmp_path / "home"
    fake_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(fake_home / ".cns"))
    monkeypatch.delenv("CNS_MASTER_POLICY", raising=False)
    monkeypatch.delenv("CNS_MASTER_POLICY_PATH", raising=False)
    monkeypatch.delenv("CNS_TRUSTED_RUNTIME", raising=False)
    monkeypatch.delenv("CNS_DOCTOR_IN_TARGET_SUBPROC", raising=False)
    monkeypatch.setattr(cns_config, "_CONFIG", None)
    cns_mandates.clear_governance_cache()
    cns_board.clear_caches()
    epic_mod.clear_path_caches()
    return fake_home


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=True,
    )


def _init_repo(tmp_path: Path, name: str = "doc05_repo", *, extra_cfg: str = "") -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Dev Tester")
    _git(repo, "config", "user.email", "dev@example.com")
    _git(repo, "config", "commit.gpgsign", "false")
    install_mod.install(repo, with_starter=False)
    (repo / ".gitignore").write_text(
        "\n".join(cns_doctor.REQUIRED_GITIGNORE_ENTRIES) + "\n",
        encoding="utf-8",
    )
    if extra_cfg:
        cfg_path = repo / "cns" / "cns_repo_config.yaml"
        cfg_path.write_text(
            cfg_path.read_text(encoding="utf-8").rstrip() + "\n\n" + extra_cfg.strip() + "\n",
            encoding="utf-8",
        )
    return repo


def _write_stub_epic(
    repo: Path,
    epic_name: str,
    *,
    epic_md: str,
) -> SimpleNamespace:
    ep_root = repo / "specs" / epic_name
    meta_dir = ep_root / "_cns"
    meta_dir.mkdir(parents=True, exist_ok=True)
    (meta_dir / "EPIC.md").write_text(epic_md, encoding="utf-8")
    return SimpleNamespace(name=epic_name, root=ep_root, meta_dir=meta_dir, eos=meta_dir)


def _fake_epic_mod(
    epics: list[Any],
    reports: dict[str, Any],
    *,
    repo: Path,
    raise_for: dict[str, Exception] | None = None,
) -> SimpleNamespace:
    raises = raise_for or {}

    def _validate(ep: Any, strict: bool = True) -> Any:
        assert strict is True
        if ep.name in raises:
            raise raises[ep.name]
        return reports[ep.name]

    def _load_epic(ep_dir: Any, repo_root: Path | None = None) -> Any:
        p = Path(ep_dir)
        meta_dir = p / "_cns"
        return SimpleNamespace(name=p.name, root=p, meta_dir=meta_dir, eos=meta_dir)

    return SimpleNamespace(
        __file__=str((repo / "cns" / "epic.py").resolve()),
        _iter_repo_epics_for_board=lambda _root: list(epics),
        validate=_validate,
        split_front_matter=epic_mod.split_front_matter,
        load_epic=_load_epic,
    )


# ---------------------------------------------------------------------------
# 1. Strict regex predicate tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "msg",
    [
        VALID_ERR_PLAIN,
        VALID_ERR_CNS,
        VALID_ERR_EOS,
        f"TASK-42: verification receipt integrity failed: v2 verification receipt r.json [sha256:{'a' * 12}] was not recorded in verify_receipts.jsonl.",
    ],
)
def test_pre_ledger_regex_accepts_exact_missing_mirror_messages(msg: str) -> None:
    assert cns_doctor._PRE_LEDGER_MISSING_MIRROR_RE.fullmatch(msg) is not None


@pytest.mark.parametrize(
    "bad_msg",
    [
        "",
        VALID_ERR_PLAIN + " extra tamper note",
        VALID_ERR_PLAIN + "\n",
        "prefix\n" + VALID_ERR_PLAIN,
        f"S1-01: extra: verification receipt integrity failed: v2 verification receipt a.md [sha256:{VALID_HASH_12}] was not recorded in verify_receipts.jsonl.",
        f"S1-01: verification receipt integrity failed: v2 verification receipt a.md [sha256:{VALID_HASH_12}] mismatches verify_receipts.jsonl mirror.",
        f"S1-01: verification receipt integrity failed: v2 verification receipt a.md [sha256:{VALID_HASH_12}] was not recorded in evil/verify_receipts.jsonl.",
        f"S1-01: verification receipt integrity failed: v2 verification receipt a.md [sha256:{VALID_HASH_12.upper()}] was not recorded in verify_receipts.jsonl.",
        "S1-01: verification receipt integrity failed: v2 verification receipt a.md [sha256:0123456789a] was not recorded in verify_receipts.jsonl.",
        f"S1-01: verification receipt integrity failed: v2 verification receipt a.md [sha256:{'a' * 65}] was not recorded in verify_receipts.jsonl.",
        "S1-01: verification receipt integrity failed: v2 verification receipt a.md [md5:0123456789ab] was not recorded in verify_receipts.jsonl.",
        "S1-01: verification receipt integrity failed: v2 verification receipt a.md was not recorded in verify_receipts.jsonl.",
        f"S1-01: verification receipt integrity failed: v1 verification receipt a.md [sha256:{VALID_HASH_12}] was not recorded in verify_receipts.jsonl.",
        f"S1-01: verification receipt integrity failed: v2 verification receipt a.md\nb.md [sha256:{VALID_HASH_12}] was not recorded in verify_receipts.jsonl.",
        "S1-01: verification receipt integrity failed: SHA-256 mismatch on evidence file.",
        "S1-01: verification receipt integrity failed: missing evidence file(s): proof.txt",
        "S1-01: verification receipt integrity failed: owned_files_sha256 mismatch",
        "S1-01: verification receipt integrity failed: reads_paths_drifted",
        "S1-01: verification receipt integrity failed: receipt_mirror_error",
        "STATE.md auto section is stale; run checkpoint",
    ],
)
def test_pre_ledger_regex_rejects_tamper_drift_and_malformed_messages(bad_msg: str) -> None:
    assert cns_doctor._PRE_LEDGER_MISSING_MIRROR_RE.fullmatch(bad_msg) is None


# ---------------------------------------------------------------------------
# 2. _is_complete_epic_status fail-closed tests
# ---------------------------------------------------------------------------


def test_is_complete_epic_status_strict_and_fail_closed(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "status_repo")
    em = SimpleNamespace(
        split_front_matter=epic_mod.split_front_matter,
        load_epic=lambda p, repo_root=None: SimpleNamespace(
            name=Path(p).name, root=Path(p), meta_dir=Path(p) / "_cns", eos=Path(p) / "_cns"
        ),
    )

    ep_complete = _write_stub_epic(repo, "EPIC_001_OK", epic_md="---\nid: EPIC_001_OK\nstatus: complete\n---\n")
    ep_complete_cap = _write_stub_epic(repo, "EPIC_002_CAP", epic_md="---\nid: EPIC_002_CAP\nstatus: Complete\n---\n")
    ep_active = _write_stub_epic(repo, "EPIC_003_ACT", epic_md="---\nid: EPIC_003_ACT\nstatus: active\n---\n")
    ep_draft = _write_stub_epic(repo, "EPIC_004_DRF", epic_md="---\nid: EPIC_004_DRF\nstatus: draft\n---\n")
    ep_sup = _write_stub_epic(repo, "EPIC_005_SUP", epic_md="---\nid: EPIC_005_SUP\nstatus: superseded\n---\n")
    ep_bad_yaml = _write_stub_epic(repo, "EPIC_006_BAD", epic_md="---\nstatus: [unterminated\n---\n")
    ep_no_fm = _write_stub_epic(repo, "EPIC_007_NFM", epic_md="# Just a heading\n")
    ep_bool = _write_stub_epic(repo, "EPIC_008_BOL", epic_md="---\nstatus: true\n---\n")

    assert cns_doctor._is_complete_epic_status(ep_complete, repo_root=repo, em=em) is True
    assert cns_doctor._is_complete_epic_status(ep_complete_cap, repo_root=repo, em=em) is True
    assert cns_doctor._is_complete_epic_status(ep_active, repo_root=repo, em=em) is False
    assert cns_doctor._is_complete_epic_status(ep_draft, repo_root=repo, em=em) is False
    assert cns_doctor._is_complete_epic_status(ep_sup, repo_root=repo, em=em) is False
    assert cns_doctor._is_complete_epic_status(ep_bad_yaml, repo_root=repo, em=em) is False
    assert cns_doctor._is_complete_epic_status(ep_no_fm, repo_root=repo, em=em) is False
    assert cns_doctor._is_complete_epic_status(ep_bool, repo_root=repo, em=em) is False

    # Missing EPIC.md
    missing_meta = repo / "specs" / "EPIC_009_MIS" / "_cns"
    missing_meta.mkdir(parents=True)
    ep_missing = SimpleNamespace(name="EPIC_009_MIS", root=missing_meta.parent, meta_dir=missing_meta, eos=missing_meta)
    assert cns_doctor._is_complete_epic_status(ep_missing, repo_root=repo, em=em) is False

    # Path-only object resolved via em.load_epic
    assert cns_doctor._is_complete_epic_status(ep_complete.root, repo_root=repo, em=em) is True

    # Symlinked EPIC.md -> fail-closed
    sym_meta = repo / "specs" / "EPIC_010_SYM" / "_cns"
    sym_meta.mkdir(parents=True)
    os.symlink(ep_complete.meta_dir / "EPIC.md", sym_meta / "EPIC.md")
    ep_sym = SimpleNamespace(name="EPIC_010_SYM", root=sym_meta.parent, meta_dir=sym_meta, eos=sym_meta)
    assert cns_doctor._is_complete_epic_status(ep_sym, repo_root=repo, em=em) is False

    # Symlinked _cns directory -> fail-closed
    sym_ep_root = repo / "specs" / "EPIC_011_SYMD"
    sym_ep_root.mkdir(parents=True)
    os.symlink(ep_complete.meta_dir, sym_ep_root / "_cns")
    ep_symd = SimpleNamespace(name="EPIC_011_SYMD", root=sym_ep_root, meta_dir=sym_ep_root / "_cns", eos=sym_ep_root / "_cns")
    assert cns_doctor._is_complete_epic_status(ep_symd, repo_root=repo, em=em) is False


# ---------------------------------------------------------------------------
# 3. run_doctor DOC-05 classification tests
# ---------------------------------------------------------------------------


def test_doctor_doc05_downgrades_only_complete_pre_ledger_missing_mirror(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "doc05_only_legacy")
    ep_old = _write_stub_epic(repo, "EPIC_001_LEG", epic_md="---\nid: EPIC_001_LEG\nstatus: complete\n---\n")
    em = _fake_epic_mod(
        [ep_old],
        {"EPIC_001_LEG": SimpleNamespace(ok=False, errors=[VALID_ERR_PLAIN, VALID_ERR_CNS, VALID_ERR_EOS])},
        repo=repo,
    )

    rep = cns_doctor.run_doctor(repo, include_global=False, check_epics=True, epic_mod=em)
    es = rep["epic_summary"]
    assert es["epics_checked"] == 1
    assert es["epics_failing"] == 0
    assert es["failing"] == []
    assert len(es["pre_ledger_historical"]) == 1
    assert es["pre_ledger_historical"][0]["epic"] == "EPIC_001_LEG"
    assert es["pre_ledger_historical"][0]["error_count"] == 3

    doc05 = [f for f in rep["findings"] if f["code"] == "DOC-05"]
    assert len(doc05) == 1
    assert doc05[0]["severity"] == "info"
    assert "failing" not in (doc05[0].get("details") or {})
    assert len(doc05[0]["details"]["pre_ledger_historical"]) == 1
    assert not any(f["code"] == "DOC-05" and f["severity"] in ("warning", "error") for f in rep["findings"])


def test_doctor_doc05_keeps_all_tamper_drift_and_non_complete_epics_failing(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "doc05_mixed_fail_closed")

    ep_good_leg = _write_stub_epic(repo, "EPIC_001_LEG", epic_md="---\nid: EPIC_001_LEG\nstatus: complete\n---\n")
    ep_active = _write_stub_epic(repo, "EPIC_002_ACT", epic_md="---\nid: EPIC_002_ACT\nstatus: active\n---\n")
    ep_sup = _write_stub_epic(repo, "EPIC_003_SUP", epic_md="---\nid: EPIC_003_SUP\nstatus: superseded\n---\n")
    ep_stale = _write_stub_epic(repo, "EPIC_004_STL", epic_md="---\nid: EPIC_004_STL\nstatus: complete\n---\n")
    ep_tamper = _write_stub_epic(repo, "EPIC_005_TMP", epic_md="---\nid: EPIC_005_TMP\nstatus: complete\n---\n")
    ep_mirror = _write_stub_epic(repo, "EPIC_006_MIR", epic_md="---\nid: EPIC_006_MIR\nstatus: complete\n---\n")
    ep_missing_ev = _write_stub_epic(repo, "EPIC_007_MEV", epic_md="---\nid: EPIC_007_MEV\nstatus: complete\n---\n")
    ep_drift = _write_stub_epic(repo, "EPIC_008_DRF", epic_md="---\nid: EPIC_008_DRF\nstatus: complete\n---\n")
    ep_mir_err = _write_stub_epic(repo, "EPIC_009_MRE", epic_md="---\nid: EPIC_009_MRE\nstatus: complete\n---\n")
    ep_empty_err = _write_stub_epic(repo, "EPIC_010_EMP", epic_md="---\nid: EPIC_010_EMP\nstatus: complete\n---\n")
    ep_bad_yaml = _write_stub_epic(repo, "EPIC_011_YML", epic_md="---\nstatus: [broken\n---\n")
    ep_exc = _write_stub_epic(repo, "EPIC_012_EXC", epic_md="---\nid: EPIC_012_EXC\nstatus: complete\n---\n")

    epics = [
        ep_good_leg,
        ep_active,
        ep_sup,
        ep_stale,
        ep_tamper,
        ep_mirror,
        ep_missing_ev,
        ep_drift,
        ep_mir_err,
        ep_empty_err,
        ep_bad_yaml,
        ep_exc,
    ]
    reports = {
        "EPIC_001_LEG": SimpleNamespace(ok=False, errors=[VALID_ERR_PLAIN]),
        "EPIC_002_ACT": SimpleNamespace(ok=False, errors=[VALID_ERR_PLAIN]),
        "EPIC_003_SUP": SimpleNamespace(ok=False, errors=[VALID_ERR_PLAIN]),
        "EPIC_004_STL": SimpleNamespace(ok=False, errors=[VALID_ERR_PLAIN, "STATE.md auto section is stale"]),
        "EPIC_005_TMP": SimpleNamespace(
            ok=False,
            errors=[VALID_ERR_PLAIN, "S1-02: verification receipt integrity failed: SHA-256 mismatch"],
        ),
        "EPIC_006_MIR": SimpleNamespace(
            ok=False,
            errors=[f"S1-02: verification receipt integrity failed: v2 verification receipt x.md [sha256:{VALID_HASH_12}] mismatches verify_receipts.jsonl mirror."],
        ),
        "EPIC_007_MEV": SimpleNamespace(
            ok=False,
            errors=[VALID_ERR_PLAIN, "S1-02: verification receipt integrity failed: missing evidence file(s)"],
        ),
        "EPIC_008_DRF": SimpleNamespace(
            ok=False,
            errors=[VALID_ERR_PLAIN, "S1-02: verification receipt integrity failed: reads_paths_drifted"],
        ),
        "EPIC_009_MRE": SimpleNamespace(
            ok=False,
            errors=["S1-02: verification receipt integrity failed: receipt_mirror_error"],
        ),
        "EPIC_010_EMP": SimpleNamespace(ok=False, errors=[]),
        "EPIC_011_YML": SimpleNamespace(ok=False, errors=[VALID_ERR_PLAIN]),
    }
    em = _fake_epic_mod(epics, reports, repo=repo, raise_for={"EPIC_012_EXC": RuntimeError("boom")})

    rep = cns_doctor.run_doctor(repo, include_global=False, check_epics=True, epic_mod=em)
    es = rep["epic_summary"]
    assert es["epics_checked"] == 12
    assert es["epics_failing"] == 11
    assert [x["epic"] for x in es["pre_ledger_historical"]] == ["EPIC_001_LEG"]
    failing_names = {x["epic"] for x in es["failing"]}
    assert failing_names == {
        "EPIC_002_ACT",
        "EPIC_003_SUP",
        "EPIC_004_STL",
        "EPIC_005_TMP",
        "EPIC_006_MIR",
        "EPIC_007_MEV",
        "EPIC_008_DRF",
        "EPIC_009_MRE",
        "EPIC_010_EMP",
        "EPIC_011_YML",
        "EPIC_012_EXC",
    }

    doc05 = [f for f in rep["findings"] if f["code"] == "DOC-05"]
    by_sev = {f["severity"]: f for f in doc05}
    assert set(by_sev.keys()) == {"warning", "info"}
    assert "EPIC_001_LEG" not in {x["epic"] for x in by_sev["warning"]["details"]["failing"]}
    assert [x["epic"] for x in by_sev["info"]["details"]["pre_ledger_historical"]] == ["EPIC_001_LEG"]


# ---------------------------------------------------------------------------
# 4. Cross-repo subprocess JSON propagation
# ---------------------------------------------------------------------------


def test_doctor_doc05_propagates_pre_ledger_historical_from_target_subprocess(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _init_repo(tmp_path, "subproc_repo")
    # Pass a dummy epic_mod whose __file__ differs from target repo's cns/epic.py
    foreign_em = SimpleNamespace(__file__=str(FRAMEWORK / "epic.py"))

    payload = {
        "epic_summary": {
            "epics_checked": 4,
            "epics_failing": 0,
            "failing": [],
            "pre_ledger_historical": [
                {"epic": "EPIC_001_OLD", "error_count": 2, "sample": [VALID_ERR_PLAIN]},
                "malformed-entry-dropped",
            ],
        }
    }
    orig_run = subprocess.run

    def _mock_run(cmd: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(cmd, list) and "doctor" in cmd and "--json" in cmd:
            return SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")
        return orig_run(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", _mock_run)

    rep = cns_doctor.run_doctor(repo, include_global=False, check_epics=True, epic_mod=foreign_em)
    es = rep["epic_summary"]
    assert es["epics_checked"] == 4
    assert es["epics_failing"] == 0
    assert [x["epic"] for x in es["pre_ledger_historical"]] == ["EPIC_001_OLD"]
    doc05 = [f for f in rep["findings"] if f["code"] == "DOC-05"]
    assert len(doc05) == 1
    assert doc05[0]["severity"] == "info"
    assert not any(f["code"] == "DOC-05" and f["severity"] in ("warning", "error") for f in rep["findings"])


def test_doctor_doc05_handles_older_target_subprocess_without_pre_ledger_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _init_repo(tmp_path, "subproc_old_repo")
    foreign_em = SimpleNamespace(__file__=str(FRAMEWORK / "epic.py"))

    payload = {
        "epic_summary": {
            "epics_checked": 2,
            "epics_failing": 0,
            "failing": [],
        }
    }
    orig_run = subprocess.run

    def _mock_run(cmd: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(cmd, list) and "doctor" in cmd and "--json" in cmd:
            return SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")
        return orig_run(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", _mock_run)

    rep = cns_doctor.run_doctor(repo, include_global=False, check_epics=True, epic_mod=foreign_em)
    assert rep["epic_summary"]["pre_ledger_historical"] == []
    assert not any(f["code"] == "DOC-05" for f in rep["findings"])


# ---------------------------------------------------------------------------
# 5. Cross-seam guard in cns_housekeep.py
# ---------------------------------------------------------------------------


def test_housekeep_skips_info_doc05_and_still_cards_warning_doc05(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hk_yaml = """
housekeeping:
  enabled: true
  mode: auto_do_and_card
  cooldown_seconds: 0
  tier1_auto_do:
    close_shipped: false
    prune_stale_board: false
    warm_indexes: false
  tier2_auto_card:
    stale_receipts: false
    forgotten_cards: false
    dirty_worktrees: false
    invalid_epics: true
"""
    repo = _init_repo(tmp_path, "hk_doc05_repo", extra_cfg=hk_yaml)
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init hk doc05 repo")

    # 1) info DOC-05 (even defensively carrying details.failing) must NOT create any Tier-2 candidate
    monkeypatch.setattr(
        cns_doctor,
        "run_doctor",
        lambda *_a, **_kw: {
            "findings": [
                {
                    "code": "DOC-05",
                    "category": "legacy_epics",
                    "severity": "info",
                    "details": {
                        "pre_ledger_historical": [{"epic": "EPIC_001_LEG", "error_count": 3, "sample": [VALID_ERR_PLAIN]}],
                        "failing": [{"epic": "EPIC_001_LEG", "error_count": 3, "sample": [VALID_ERR_PLAIN]}],
                    },
                }
            ]
        },
    )
    res_info = cns_housekeep.run_housekeep(repo, apply=False, trigger="manual")
    assert [c for c in res_info["tier2_cards"] if c.get("kind") == "invalid_epics"] == []

    # 2) warning DOC-05 with real failing epic MUST still create Tier-2 candidate
    monkeypatch.setattr(
        cns_doctor,
        "run_doctor",
        lambda *_a, **_kw: {
            "findings": [
                {
                    "code": "DOC-05",
                    "category": "legacy_epics",
                    "severity": "warning",
                    "details": {
                        "failing": [{"epic": "EPIC_002_ACT", "error_count": 1, "sample": ["STATE.md stale"]}],
                    },
                }
            ]
        },
    )
    res_warn = cns_housekeep.run_housekeep(repo, apply=False, trigger="manual")
    t2_inv = [c for c in res_warn["tier2_cards"] if c.get("kind") == "invalid_epics"]
    assert len(t2_inv) == 1
    assert t2_inv[0]["epic_id"] == "EPIC_002_ACT"


# ---------------------------------------------------------------------------
# 6. Real epic.py consumer-path end-to-end verification (no mocked validate)
# ---------------------------------------------------------------------------


def test_real_epic_pre_ledger_receipt_downgrades_when_complete_and_warns_when_active(
    tmp_path: Path,
) -> None:
    repo = _init_repo(tmp_path, "real_doc05_repo")
    ep_dir = repo / "specs" / "EPIC_001_RLG"
    epic_mod.init_epic(ep_dir, "EPIC_001_RLG", "Real Legacy Epic", light=False, scope="Test real DOC-05.")
    ep = epic_mod.load_epic(ep_dir)

    ev_dir = ep_dir / "evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)
    owned_rel = "specs/EPIC_001_RLG/proof.txt"
    owned_path = repo / owned_rel
    owned_path.write_text("verified output\n", encoding="utf-8")

    # Initial commit so HEAD SHA exists
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial real epic")
    head_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()

    card = epic_mod.new_card(
        ep,
        "S1-01",
        "Legacy verified task",
        stage="S1",
        depends_on=[],
        owns_paths=[owned_rel],
        acceptance=["passes check"],
    )
    ep_rel = ep_dir.relative_to(repo).as_posix()
    owned_sha256 = cns_proof.compute_owned_files_sha256(
        repo,
        [owned_rel],
        epic_rel_dir=ep_rel,
        card_id="S1-01",
    )

    # Create a valid v2 text-header receipt intentionally NOT recorded in verify_receipts.jsonl.
    rec_rel = "specs/EPIC_001_RLG/evidence/verify-S1-01.log"
    rec_path = repo / rec_rel
    rec_path.write_text(
        "\n".join(
            [
                "SwarmCNS Verification Receipt (v2.7.0)",
                "Receipt Schema: v2",
                "Card: S1-01",
                f"Epic: {ep.name}",
                "Agent: coder-1",
                f"Git HEAD: {head_sha}",
                f"Owned Files SHA-256: {owned_sha256}",
                "Command: pytest -q",
                "Status: PASS",
                "Exit Code: 0",
                "Finished (UTC): 2026-12-20T23:55:00Z",
                "Duration (s): 0.42",
                "Claim Epoch: 1",
                'Command Argv JSON: ["pytest", "-q"]',
                "Parsed Test Summary: 1 passed",
                "Holdout Gate: NONE",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    rec_sha = epic_mod.hash_evidence_target(rec_path)

    card_path = card
    fm_text, body, _ = epic_mod.split_front_matter(card_path.read_text(encoding="utf-8"))
    fm = cns_config.yaml_safe_load(fm_text)
    assert isinstance(fm, dict)
    fm["status"] = "done"
    fm["evidence"] = ["evidence/verify-S1-01.log"]
    fm["evidence_hashes"] = {"evidence/verify-S1-01.log": rec_sha}
    card_path.write_text(
        "---\n" + yaml.safe_dump(fm, sort_keys=False) + "---\n" + body,
        encoding="utf-8",
    )

    # Present append-only mirror ledger containing a later unrelated entry so
    # check_receipt_integrity checks the pre-ledger v2 receipt against the mirror.
    mirror_dir = repo / ".cns-local"
    mirror_dir.mkdir(parents=True, exist_ok=True)
    (mirror_dir / "verify_receipts.jsonl").write_text(
        json.dumps(
            {
                "sha256": f"sha256:{'f' * 64}",
                "card_id": "S9-99",
                "epic": "EPIC_999_NEW",
                "status": "PASS",
                "exit_code": 0,
            }
        )
        + "\n",
        encoding="utf-8",
    )

    epic_mod.run_checkpoint(ep)

    # Sanity check: real em.validate(ep, strict=True) reports ONLY the missing-mirror v2 receipt error
    val_rep = epic_mod.validate(ep, strict=True)
    assert not val_rep.ok
    assert val_rep.errors, "expected missing-mirror receipt error from real epic.validate"
    assert all(cns_doctor._PRE_LEDGER_MISSING_MIRROR_RE.fullmatch(e) for e in val_rep.errors), val_rep.errors

    # Active epic -> MUST remain a DOC-05 warning
    rep_active = cns_doctor.run_doctor(repo, include_global=False, check_epics=True, epic_mod=epic_mod)
    assert rep_active["epic_summary"]["epics_failing"] == 1
    assert rep_active["epic_summary"]["pre_ledger_historical"] == []
    assert any(f["code"] == "DOC-05" and f["severity"] == "warning" for f in rep_active["findings"])

    # Flip EPIC.md status to complete and re-checkpoint -> MUST downgrade to DOC-05 info
    epic_md_path = ep.meta_dir / "EPIC.md"
    epic_md_text = epic_md_path.read_text(encoding="utf-8")
    assert "status: active" in epic_md_text
    epic_md_path.write_text(epic_md_text.replace("status: active", "status: complete", 1), encoding="utf-8")
    epic_mod.run_checkpoint(ep)

    rep_complete = cns_doctor.run_doctor(repo, include_global=False, check_epics=True, epic_mod=epic_mod)
    assert rep_complete["epic_summary"]["epics_failing"] == 0, rep_complete["epic_summary"]
    assert [x["epic"] for x in rep_complete["epic_summary"]["pre_ledger_historical"]] == ["EPIC_001_RLG"]
    doc05_complete = [f for f in rep_complete["findings"] if f["code"] == "DOC-05"]
    assert len(doc05_complete) == 1
    assert doc05_complete[0]["severity"] == "info"
    assert not any(f["code"] == "DOC-05" and f["severity"] in ("warning", "error") for f in rep_complete["findings"])
