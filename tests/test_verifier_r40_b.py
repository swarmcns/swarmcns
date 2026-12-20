"""Round 40 verifier regression tests for P1-R40-2 (knowledge.py & streams.py)."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_storage  # noqa: E402
import cns_storage_git  # noqa: E402
import epic as epic_mod  # noqa: E402
import knowledge  # noqa: E402
import streams  # noqa: E402

CONFLICT = cns_storage_git._SCOPE_CONFLICT


def _viewer(vid: str, *scopes: str) -> cns_storage.ViewerContext:
    return cns_storage.ViewerContext(viewer_id=vid, visible=frozenset(scopes))


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _make_repro_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _write(repo / "cns" / "cns_repo_config.yaml", "privacy: {}\n")
    ep = repo / "specs" / "EPIC_001_PUB"
    meta = ep / "_cns"
    _write(meta / "EPIC.md", "---\nid: EPIC_001_PUB\ntitle: Public Control Epic\n---\n\n# EPIC_001_PUB\n")
    _write(
        meta / "DECISIONS.md",
        "## D-20261219-001 — Control Public Decision\n\n"
        "- **Date:** 2026-12-19\n"
        "- **Status:** active\n"
        "- **Decision:** DEC_PUB_CTRL_001\n\n"
        "## D-20261219-088 — Local Private Vault Conflict Decision\n\n"
        "- **Date:** 2026-12-19\n"
        "- **Status:** active\n"
        "- **Scope ID:** mount:vault\n"
        "- **Local Private:** true\n"
        "- **Decision:** DEC_LP_VAULT_088\n\n"
        "## D-20261219-089 — Standalone Local Private Decision\n\n"
        "- **Date:** 2026-12-19\n"
        "- **Status:** active\n"
        "- **Local Private:** true\n"
        "- **Decision:** DEC_LP_ONLY_089\n\n"
        "## D-20261219-090 — Underscore Local Private Vault Conflict Decision\n\n"
        "- **Date:** 2026-12-19\n"
        "- **Status:** active\n"
        "- **Scope ID:** Mount:Vault\n"
        "- **Local_Private:** true\n"
        "- **Local Private:** false\n"
        "- **Decision:** DEC_LP_UNDERSCORE_090\n",
    )
    _write(
        meta / "work" / "C-PUB-CTRL.md",
        "---\n"
        "id: C-PUB-CTRL\n"
        "title: Public Control Card\n"
        "status: todo\n"
        "kind: claim\n"
        "---\n\n"
        "Public body.\n",
    )
    _write(
        meta / "work" / "C-LP-VAULT.md",
        "---\n"
        "id: C-LP-VAULT\n"
        "title: Local Private Vault Conflict Card\n"
        "status: todo\n"
        "kind: claim\n"
        "scope_id: mount:vault\n"
        "local_private: true\n"
        "---\n\n"
        "Conflict body.\n",
    )
    _write(
        meta / "work" / "C-LP-ONLY.md",
        "---\n"
        "id: C-LP-ONLY\n"
        "title: Standalone Local Private Card\n"
        "status: todo\n"
        "kind: claim\n"
        "local_private: true\n"
        "---\n\n"
        "Local private body.\n",
    )
    _write(
        meta / "audit" / "claims.yaml",
        "version: 1\n"
        "claims:\n"
        "  - id: CLM-PUB-CTRL\n"
        "    title: Public Control Claim\n"
        "    verdict: verified\n"
        "  - id: CLM-LP-VAULT\n"
        "    title: Local Private Vault Conflict Claim\n"
        "    verdict: verified\n"
        "    scope_id: mount:vault\n"
        "    local_private: true\n"
        "  - id: CLM-LP-ONLY\n"
        "    title: Standalone Local Private Claim\n"
        "    verdict: verified\n"
        "    local_private: true\n",
    )
    return repo


def test_r40_2_local_private_vault_conflict_hidden_everywhere(tmp_path: Path) -> None:
    """mount:vault + local_private: true clamps to _SCOPE_CONFLICT across knowledge and streams."""
    repo = _make_repro_repo(tmp_path)
    v_pub = cns_storage.ViewerContext.public_only()
    v_cli = cns_storage.ViewerContext.local_cli()
    v_vault = _viewer("v_vault", "public", "repo_private", "mount:vault")
    v_super_vault = _viewer("v_super_vault", "public", "repo_private", "local_private", "mount:vault")

    conflict_tokens = (
        "C-LP-VAULT",
        "CLM-LP-VAULT",
        "D-20261219-088",
        "DEC_LP_VAULT_088",
        "D-20261219-090",
        "DEC_LP_UNDERSCORE_090",
    )
    lp_only_tokens = ("C-LP-ONLY", "CLM-LP-ONLY", "D-20261219-089")
    pub_tokens = ("C-PUB-CTRL", "CLM-PUB-CTRL", "D-20261219-001")

    for name, viewer in (
        ("public_only", v_pub),
        ("local_cli", v_cli),
        ("v_vault", v_vault),
        ("v_super_vault", v_super_vault),
    ):
        cov = knowledge.compute_provenance_coverage(repo, viewer=viewer, limit=50)
        cov_json = json.dumps(cov)
        for tok in conflict_tokens:
            assert tok not in cov_json, f"{tok} leaked in knowledge coverage to {name}"
        for tok in pub_tokens:
            assert tok in cov_json, f"{tok} missing in knowledge coverage for {name}"

        snap = streams.collect_repo_snapshot(repo, viewer=viewer)
        for section in ("knowledge", "decisions", "chronology_static", "items"):
            sec_json = json.dumps(snap.get(section))
            for tok in conflict_tokens:
                assert tok not in sec_json, f"{tok} leaked in snapshot[{section}] to {name}"

        items_json = json.dumps(snap.get("items"))
        decs_json = json.dumps(snap.get("decisions"))
        kn_json = json.dumps(snap.get("knowledge"))
        assert "C-PUB-CTRL" in items_json, f"C-PUB-CTRL missing in snapshot[items] for {name}"
        assert "D-20261219-001" in decs_json, f"D-20261219-001 missing in snapshot[decisions] for {name}"
        assert "CLM-PUB-CTRL" in kn_json, f"CLM-PUB-CTRL missing in snapshot[knowledge] for {name}"

        if name in ("public_only", "v_vault"):
            for tok in lp_only_tokens:
                assert tok not in cov_json, f"{tok} leaked in knowledge coverage to {name}"
            for section in ("knowledge", "decisions", "chronology_static", "items"):
                sec_json = json.dumps(snap.get(section))
                for tok in lp_only_tokens:
                    assert tok not in sec_json, f"{tok} leaked in snapshot[{section}] to {name}"
        else:
            for tok in lp_only_tokens:
                assert tok in cov_json, f"{tok} missing in knowledge coverage for {name}"
            assert "C-LP-ONLY" in items_json, f"C-LP-ONLY missing in snapshot[items] for {name}"
            assert "D-20261219-089" in decs_json, f"D-20261219-089 missing in snapshot[decisions] for {name}"
            assert "CLM-LP-ONLY" in kn_json, f"CLM-LP-ONLY missing in snapshot[knowledge] for {name}"
            chron_json = json.dumps(snap.get("chronology_static"))
            assert "D-20261219-089" in chron_json, f"D-20261219-089 missing in chronology_static for {name}"


def test_r40_2_decision_meta_extracts_local_private_variants() -> None:
    """Both knowledge and streams _extract_decision_meta extract local_private monotonically."""
    dec_text = SimpleNamespace(
        text=(
            "## D-20261219-101 — Test\n\n"
            "- **Scope ID:** Mount:Vault\n"
            "- **Local Private:** true\n"
            "- **Local Private:** false\n"
        )
    )
    dec_fallback = SimpleNamespace(
        text="",
        fields={"Scope ID": "mount:vault", "Local Private": "true"},
        full={},
    )
    dec_multiline = SimpleNamespace(
        text=(
            "## D-20261219-102 — Multiline\n\n"
            "- **Local_Private:**\n"
            "  true\n"
        )
    )
    for mod in (knowledge, streams):
        m1 = mod._extract_decision_meta(dec_text)
        assert m1["local_private"] == "true"
        assert m1["scope_id"] == "Mount:Vault"

        m2 = mod._extract_decision_meta(dec_fallback)
        assert m2["local_private"] == "true"
        assert m2["scope_id"] == "mount:vault"

        m3 = mod._extract_decision_meta(dec_multiline)
        assert m3["local_private"] == "true"


def test_r40_2_epic_local_private_and_scope_normalization(tmp_path: Path) -> None:
    """Epic local_private flag, owning stream string flags, and scope lowercasing work consistently."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _write(repo / "cns" / "cns_repo_config.yaml", "privacy: {}\n")
    ep_lp_vault = repo / "specs" / "EPIC_002_CONFLICT"
    _write(
        ep_lp_vault / "_cns" / "EPIC.md",
        "---\nid: EPIC_002_CONFLICT\nscope_id: mount:vault\nlocal_private: true\n---\n\n# Conflict\n",
    )
    ep_lp_only = repo / "specs" / "EPIC_003_LP"
    _write(
        ep_lp_only / "_cns" / "EPIC.md",
        "---\nid: EPIC_003_LP\nlocal_private: true\n---\n\n# LP\n",
    )
    ep_pub = repo / "specs" / "EPIC_004_PUB"
    _write(
        ep_pub / "_cns" / "EPIC.md",
        "---\nid: EPIC_004_PUB\ntitle: Pub\n---\n\n# Pub\n",
    )

    ep_c = epic_mod.load_epic(ep_lp_vault, repo_root=repo)
    ep_l = epic_mod.load_epic(ep_lp_only, repo_root=repo)
    ep_p = epic_mod.load_epic(ep_pub, repo_root=repo)

    priv_c, sc_c = knowledge._epic_scope_for_coverage(
        repo, ep_c, policy={}, all_streams=[], priv_names=set(), priv_dirs=set(), priv_rels=[]
    )
    assert priv_c is True and sc_c == CONFLICT

    priv_l, sc_l = knowledge._epic_scope_for_coverage(
        repo, ep_l, policy={}, all_streams=[], priv_names=set(), priv_dirs=set(), priv_rels=[]
    )
    assert priv_l is True and sc_l == "local_private"

    # Owning stream with boolean private: False stays public (note: cns_privacy.is_epic_in_private_stream
    # still uses raw bool() on string "false", tracked separately as follow-on).
    stream_false = [{"id": "s_pub", "kind": "epics_dir", "path": "specs/EPIC_004_PUB", "private": False}]
    priv_p, sc_p = knowledge._epic_scope_for_coverage(
        repo, ep_p, policy={}, all_streams=stream_false, priv_names=set(), priv_dirs=set(), priv_rels=[]
    )
    assert priv_p is False and sc_p == "public"

    # Owning stream with private: "false" is NOT classified as local_private by knowledge.py itself
    # even though cns_privacy.is_epic_in_private_stream currently has raw bool() (follow-on).
    stream_lp_true = [{"id": "s_lp", "kind": "epics_dir", "path": "specs/EPIC_004_PUB", "local_private": "true"}]
    priv_slp, sc_slp = knowledge._epic_scope_for_coverage(
        repo, ep_p, policy={}, all_streams=stream_lp_true, priv_names=set(), priv_dirs=set(), priv_rels=[]
    )
    assert priv_slp is True and sc_slp == "local_private"

    # Owning stream with local_private: true + scope_id: mount:vault clamps to _SCOPE_CONFLICT.
    stream_lp_vault = [
        {"id": "s_cv", "kind": "epics_dir", "path": "specs/EPIC_004_PUB", "scope_id": "Mount:Vault", "local_private": True}
    ]
    priv_cv, sc_cv = knowledge._epic_scope_for_coverage(
        repo, ep_p, policy={}, all_streams=stream_lp_vault, priv_names=set(), priv_dirs=set(), priv_rels=[]
    )
    assert priv_cv is True and sc_cv == CONFLICT

    # _epic_is_private honors local_private on epic frontmatter.
    assert knowledge._epic_is_private(
        repo, ep_l, policy={}, all_streams=[], priv_names=set(), priv_dirs=set(), priv_rels=[]
    ) is True

    # Scope normalization helpers lowercase mixed-case tokens and preserve _SCOPE_CONFLICT.
    assert knowledge._norm_scope_preserving_conflict("Mount:Vault", cns_storage_git) == "mount:vault"
    assert knowledge._norm_scope_preserving_conflict(CONFLICT, cns_storage_git) == CONFLICT
    assert streams._derive_item_scope_id(explicit_scope="Mount:Vault") == "mount:vault"
    assert streams._derive_item_scope_id(explicit_scope=CONFLICT) == CONFLICT


def test_r40_2_spec_frontmatter_local_private_and_exclude_private(tmp_path: Path) -> None:
    """exclude_private=True and spec frontmatter local_private/is_private are honored in knowledge coverage."""
    repo = _make_repro_repo(tmp_path)
    cov_no_priv = json.dumps(knowledge.compute_provenance_coverage(repo, exclude_private=True, limit=50))
    for tok in ("C-LP-VAULT", "C-LP-ONLY", "CLM-LP-VAULT", "CLM-LP-ONLY", "D-20261219-088", "D-20261219-089", "D-20261219-090"):
        assert tok not in cov_no_priv
    assert "C-PUB-CTRL" in cov_no_priv
    assert "CLM-PUB-CTRL" in cov_no_priv
    assert "D-20261219-001" in cov_no_priv
