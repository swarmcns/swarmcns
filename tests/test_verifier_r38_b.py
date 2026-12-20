"""Round 38 verifier regression tests for framework/knowledge.py (P1-R38-1)."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_storage  # noqa: E402
import cns_storage_git  # noqa: E402
import knowledge  # noqa: E402

CONFLICT = cns_storage_git._SCOPE_CONFLICT


def _viewer(*scopes: str) -> cns_storage.ViewerContext:
    return cns_storage.ViewerContext(viewer_id="r38_test", visible=frozenset(scopes))


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _make_epic(
    repo: Path,
    rel: str,
    *,
    name: str,
    front_matter: str = "",
    decisions: str = "",
    card_text: str | None = None,
    card_id: str = "C1-TEST",
    claims_yaml: str | None = None,
) -> Path:
    ep = repo / rel
    meta = ep / "_cns"
    meta.mkdir(parents=True, exist_ok=True)
    fm = front_matter.strip()
    if fm:
        _write(meta / "EPIC.md", f"---\n{fm}\n---\n\n# {name}\n")
    else:
        _write(meta / "EPIC.md", f"# {name}\n")
    if decisions:
        _write(meta / "DECISIONS.md", decisions)
    if card_text is not None:
        _write(meta / "work" / f"{card_id}.md", card_text)
    if claims_yaml is not None:
        _write(meta / "audit" / "claims.yaml", claims_yaml)
    return ep


def test_decision_scope_and_policy_helpers_preserve_conflict() -> None:
    assert knowledge._derive_coverage_scope(
        explicit_scope="mount:other", parent_scope="mount:vault"
    ) == CONFLICT
    assert knowledge._derive_coverage_scope(
        explicit_scope="mount:vault", is_local_private=True
    ) == CONFLICT
    assert knowledge._derive_coverage_scope(
        explicit_scope="mount:vault", visibility="mount:other"
    ) == CONFLICT
    assert knowledge._derive_coverage_scope(
        explicit_scope="mount:vault", visibility="unknown_tier"
    ) == CONFLICT
    assert knowledge._derive_coverage_scope(
        visibility="private", parent_scope="mount:vault"
    ) == CONFLICT
    assert knowledge._derive_coverage_scope(
        explicit_scope=CONFLICT, parent_scope="public"
    ) == CONFLICT
    assert knowledge._derive_coverage_scope(
        visibility=CONFLICT, parent_scope="public"
    ) == CONFLICT
    assert knowledge._derive_coverage_scope(
        explicit_scope="public", parent_scope=CONFLICT
    ) == CONFLICT
    assert knowledge._derive_coverage_scope(
        explicit_scope="public", visibility="public", parent_scope="mount:vault"
    ) == "mount:vault"
    assert knowledge._derive_coverage_scope(
        visibility="unknown_tier", parent_scope="public"
    ) == "local_private"

    assert knowledge._more_restrictive_decision_scope("mount:vault", "mount:other") == CONFLICT
    assert knowledge._more_restrictive_decision_scope("mount:vault", "local_private") == CONFLICT
    assert knowledge._more_restrictive_decision_scope("mount:vault", "public") == "mount:vault"
    assert knowledge._more_restrictive_decision_scope(CONFLICT, "public") == CONFLICT

    assert knowledge._more_restrictive_decision_visibility("mount:vault", "mount:other") == CONFLICT
    assert knowledge._more_restrictive_decision_visibility("mount:vault", "private") == CONFLICT
    assert knowledge._more_restrictive_decision_visibility("mount:vault", "mystery_vis") == CONFLICT
    assert knowledge._more_restrictive_decision_visibility("mount:vault", "public") == "mount:vault"
    assert knowledge._more_restrictive_decision_visibility(CONFLICT, "public") == CONFLICT

    assert knowledge._sidecar_scope_lookup(
        {"specs/EP/_cns/work/C1.md": "mount:vault", "specs/EP/_eos/work/C1.md": "mount:other"},
        "specs/EP/_cns/work/C1.md",
    ) == CONFLICT
    assert knowledge._sidecar_scope_lookup(
        {"specs/EP/_cns/work/C1.md": "mount:vault"},
        "specs/EP/../secret.md",
    ) == CONFLICT

    ep_ns = SimpleNamespace(root=Path("/tmp/nonexistent/specs/EP"), meta_dir=None)
    assert knowledge._narrow_epic_scope_with_sidecar(
        Path("/tmp/nonexistent"),
        ep_ns,
        "specs/EP",
        "mount:vault",
        {"specs/EP": "mount:other"},
    ) == CONFLICT
    assert knowledge._narrow_epic_scope_with_sidecar(
        Path("/tmp/nonexistent"),
        ep_ns,
        "specs/EP",
        CONFLICT,
        {"specs/EP": "public"},
    ) == CONFLICT


def test_decisions_cards_claims_mount_vault_conflicts_and_crm_deferral(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        "privacy:\n  force_private_tags:\n    - crm\n",
    )

    _make_epic(
        repo,
        "specs/EPIC_001_PUB",
        name="Public Control Epic",
        decisions=(
            "## D-20261219-000 — Public Decision\n\n"
            "- **Status:** active\n"
            "- **Decision:** DEC_PUB_OK_000\n\n"
            "## D-20261219-009 — Public CRM Decision\n\n"
            "- **Status:** active\n"
            "- **Tags:** crm\n"
            "- **Decision:** DEC_PUB_CRM_009\n"
        ),
    )

    _make_epic(
        repo,
        "specs/EPIC_002_MNT",
        name="Vault Mount Epic",
        front_matter="scope_id: mount:vault\nvisibility: mount:vault",
        decisions=(
            "## D-20261219-001 — Vault CRM Decision\n\n"
            "- **Status:** active\n"
            "- **Tags:** crm\n"
            "- **Decision:** DEC_VAULT_CRM_001\n\n"
            "## D-20261219-002 — Cross-Mount Conflict Decision\n\n"
            "- **Status:** active\n"
            "- **Scope_id:** mount:other\n"
            "- **Decision:** DEC_VAULT_OTHER_002\n\n"
            "## D-20261219-003 — Vault Is Private Conflict Decision\n\n"
            "- **Status:** active\n"
            "- **Is Private:** true\n"
            "- **Decision:** DEC_VAULT_IS_PRIV_003\n\n"
            "## D-20261219-004 — Vault Dual Scope Conflict Decision\n\n"
            "- **Status:** active\n"
            "- **Scope_id:** mount:vault\n"
            "- **Scope_id:** mount:other\n"
            "- **Decision:** DEC_VAULT_DUAL_004\n"
        ),
        card_id="C1-CRM",
        card_text=(
            "---\n"
            "id: C1-CRM\n"
            "title: Vault CRM Card\n"
            "status: todo\n"
            "kind: claim\n"
            "tags: [crm]\n"
            "---\n\n"
            "Vault CRM body.\n"
        ),
        claims_yaml=(
            "version: 1\n"
            "claims:\n"
            "  - id: CLM-CRM\n"
            "    title: Vault CRM Claim\n"
            "    verdict: verified\n"
            "    tags: [crm]\n"
            "  - id: CLM-OTHER\n"
            "    title: Cross Mount Claim\n"
            "    verdict: verified\n"
            "    scope_id: mount:other\n"
            "  - id: CLM-PRIV\n"
            "    title: Is Private Claim\n"
            "    verdict: verified\n"
            "    is_private: true\n"
        ),
    )

    # Extra conflicting cards inside the mount:vault epic.
    _write(
        repo / "specs" / "EPIC_002_MNT" / "_cns" / "work" / "C2-OTHER.md",
        "---\nid: C2-OTHER\ntitle: Other Mount Card\nstatus: todo\nkind: claim\nscope_id: mount:other\n---\n",
    )
    _write(
        repo / "specs" / "EPIC_002_MNT" / "_cns" / "work" / "C3-ISPRIV.md",
        "---\nid: C3-ISPRIV\ntitle: Private Card\nstatus: todo\nkind: claim\nis_private: true\n---\n",
    )

    v_pub = cns_storage.ViewerContext.public_only()
    v_cli = cns_storage.ViewerContext.local_cli()
    v_vault = _viewer("public", "mount:vault")
    v_super_vault = _viewer("public", "repo_private", "local_private", "mount:vault")
    v_all = _viewer("public", "repo_private", "local_private", "mount:vault", "mount:other")

    dump_pub = json.dumps(knowledge.compute_provenance_coverage(repo, viewer=v_pub, limit=50))
    dump_cli = json.dumps(knowledge.compute_provenance_coverage(repo, viewer=v_cli, limit=50))
    dump_vault = json.dumps(knowledge.compute_provenance_coverage(repo, viewer=v_vault, limit=50))
    dump_super = json.dumps(knowledge.compute_provenance_coverage(repo, viewer=v_super_vault, limit=50))
    dump_all = json.dumps(knowledge.compute_provenance_coverage(repo, viewer=v_all, limit=50))

    # Public decision visible to all.
    for d in (dump_pub, dump_cli, dump_vault, dump_super, dump_all):
        assert "D-20261219-000" in d

    # Public-epic CRM decision stays local_private (deferred policy applies on public scope).
    assert "D-20261219-009" not in dump_pub
    assert "D-20261219-009" not in dump_vault
    assert "D-20261219-009" in dump_cli
    assert "D-20261219-009" in dump_super

    # Live repro 2: CRM decision, card, and claim inside mount:vault ARE visible to v_vault, hidden from public/local_cli.
    for tok in ("D-20261219-001", "C1-CRM", "CLM-CRM"):
        assert tok in dump_vault, tok
        assert tok in dump_super, tok
        assert tok not in dump_pub, tok
        assert tok not in dump_cli, tok

    # Live repro 1: cross-mount and is_private conflicts inside mount:vault are hidden from ALL viewers.
    for tok in (
        "D-20261219-002",
        "D-20261219-003",
        "D-20261219-004",
        "C2-OTHER",
        "C3-ISPRIV",
        "CLM-OTHER",
        "CLM-PRIV",
    ):
        for label, d in (
            ("pub", dump_pub),
            ("cli", dump_cli),
            ("vault", dump_vault),
            ("super_vault", dump_super),
            ("all", dump_all),
        ):
            assert tok not in d, (label, tok)


def test_sidecar_normalization_duplicates_and_traversal_fail_closed(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _make_epic(
        repo,
        "specs/EPIC_010_TRL",
        name="Trailing Slash Vault Epic",
        decisions="## D-20261219-010 — Trailing Decision\n\n- **Status:** active\n- **Decision:** TRL_010\n",
    )
    _make_epic(
        repo,
        "specs/EPIC_011_CON",
        name="Duplicate Key Conflict Epic",
        decisions="## D-20261219-011 — Conflict Decision\n\n- **Status:** active\n- **Decision:** CON_011\n",
    )
    _make_epic(
        repo,
        "specs/EPIC_012_OK",
        name="Public OK Epic",
        decisions="## D-20261219-012 — Public Decision\n\n- **Status:** active\n- **Decision:** OK_012\n",
    )

    _write(
        repo / ".cns-local" / "storage_scopes_default.json",
        json.dumps(
            {
                "specs\\EPIC_010_TRL\\": "mount:vault",
                "specs/EPIC_011_CON/": "mount:vault",
                "specs/EPIC_011_CON": "mount:other",
            }
        ),
    )

    v_pub = cns_storage.ViewerContext.public_only()
    v_vault = _viewer("public", "mount:vault")
    v_all = _viewer("public", "repo_private", "local_private", "mount:vault", "mount:other")

    dump_pub = json.dumps(knowledge.compute_provenance_coverage(repo, viewer=v_pub, limit=50))
    dump_vault = json.dumps(knowledge.compute_provenance_coverage(repo, viewer=v_vault, limit=50))
    dump_all = json.dumps(knowledge.compute_provenance_coverage(repo, viewer=v_all, limit=50))

    assert "D-20261219-012" in dump_pub
    assert "D-20261219-010" not in dump_pub
    assert "D-20261219-010" in dump_vault
    assert "D-20261219-011" not in dump_pub
    assert "D-20261219-011" not in dump_vault
    assert "D-20261219-011" not in dump_all

    # Traversal key must fail closed across the whole repo.
    _write(
        repo / ".cns-local" / "storage_scopes_default.json",
        json.dumps({"specs/../evil": "public"}),
    )
    cov_trav = knowledge.compute_provenance_coverage(repo, viewer=v_all, limit=50)
    dump_trav = json.dumps(cov_trav)
    assert "D-20261219-012" not in dump_trav
    assert "D-20261219-010" not in dump_trav

    # Empty-after-strip key must also fail closed.
    _write(
        repo / ".cns-local" / "storage_scopes_default.json",
        json.dumps({"///": "public"}),
    )
    cov_empty = knowledge.compute_provenance_coverage(repo, viewer=v_all, limit=50)
    assert "D-20261219-012" not in json.dumps(cov_empty)


def test_narrow_epic_scope_with_mounts_skips_local_private_prefixes(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    mount_roots = [(repo, "mount:vault")]

    for rel in (
        ".cns-local/private/EPIC_LP",
        ".eos-local/private/EPIC_LP",
        ".cns-board/EPIC_LP",
        ".eos-board/EPIC_LP",
        ".cns-chat/EPIC_LP",
        ".eos-chat/EPIC_LP",
        "internal/private/EPIC_LP",
        "internal/founder-private/EPIC_LP",
    ):
        ep_dir = repo / rel
        ep_dir.mkdir(parents=True, exist_ok=True)
        assert (
            knowledge._narrow_epic_scope_with_mounts(
                ep_dir.resolve(), "local_private", mount_roots, repo_root=repo
            )
            == "local_private"
        ), rel

    # Non-local-private tracked epic still narrows to root mount:vault (and conflicts against local_private).
    pub_ep = repo / "specs" / "EPIC_PUB"
    pub_ep.mkdir(parents=True, exist_ok=True)
    assert (
        knowledge._narrow_epic_scope_with_mounts(
            pub_ep.resolve(), "public", mount_roots, repo_root=repo
        )
        == "mount:vault"
    )
    assert (
        knowledge._narrow_epic_scope_with_mounts(
            pub_ep.resolve(), "local_private", mount_roots, repo_root=repo
        )
        == CONFLICT
    )
    # Overlapping non-root mount conflict preserves _SCOPE_CONFLICT.
    assert (
        knowledge._narrow_epic_scope_with_mounts(
            pub_ep.resolve(),
            "public",
            [(repo / "specs", "mount:vault"), (pub_ep, "mount:other")],
            repo_root=repo,
        )
        == CONFLICT
    )
