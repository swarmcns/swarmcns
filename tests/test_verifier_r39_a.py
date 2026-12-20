"""Round 39 verifier regression tests for framework/knowledge.py (P1-R39-1)."""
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
import streams  # noqa: E402

CONFLICT = cns_storage_git._SCOPE_CONFLICT


def _viewer(*scopes: str) -> cns_storage.ViewerContext:
    return cns_storage.ViewerContext(viewer_id="r39_a_test", visible=frozenset(scopes))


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


def test_r39_1_mixed_case_explicit_scope_unit_contract() -> None:
    """_derive_coverage_scope lowercases raw explicit_scope & parent_scope before normalizing."""
    assert knowledge._derive_coverage_scope(explicit_scope="Mount:Vault") == "mount:vault"
    assert knowledge._derive_coverage_scope(explicit_scope="Mount:Vault", visibility="public") == "mount:vault"
    assert knowledge._derive_coverage_scope(explicit_scope="Mount:Vault", visibility="mount:vault") == "mount:vault"
    assert knowledge._derive_coverage_scope(explicit_scope="Mount:Vault", is_local_private=True) == CONFLICT
    assert knowledge._derive_coverage_scope(explicit_scope="Mount:Vault", visibility="Mount:Other") == CONFLICT
    assert knowledge._derive_coverage_scope(parent_scope="Mount:Vault") == "mount:vault"
    assert knowledge._derive_coverage_scope(parent_scope="Mount:Vault", explicit_scope="public") == "mount:vault"
    assert knowledge._derive_coverage_scope(parent_scope="Mount:Vault", explicit_scope="Mount:Other") == CONFLICT
    assert knowledge._derive_coverage_scope(explicit_scope="PRIVATE") == "local_private"
    assert knowledge._derive_coverage_scope(explicit_scope=CONFLICT) == CONFLICT
    assert knowledge._derive_coverage_scope(parent_scope=CONFLICT) == CONFLICT


def test_r39_1_mixed_case_scope_id_decision_claim_and_card(tmp_path: Path) -> None:
    """Mixed-case Mount:Vault decision/claim/card in EPIC_001_PUB are hidden from local_cli and visible to v_vault."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _write(repo / "cns" / "cns_repo_config.yaml", "privacy: {}\n")
    _make_epic(
        repo,
        "specs/EPIC_001_PUB",
        name="Public Control Epic",
        decisions=(
            "## D-20261219-001 — Control Public Decision\n\n"
            "- **Status:** active\n"
            "- **Decision:** DEC_PUB_CTRL_001\n\n"
            "## D-20261219-077 — Mixed Case Vault Decision\n\n"
            "- **Status:** active\n"
            "- **Scope ID:** Mount:Vault\n"
            "- **Decision:** DEC_MIXED_VAULT_077\n"
        ),
        card_id="C-MIXED-077",
        card_text=(
            "---\n"
            "id: C-MIXED-077\n"
            "title: Mixed Case Vault Card\n"
            "status: todo\n"
            "kind: claim\n"
            "scope_id: Mount:Vault\n"
            "---\n\n"
            "Vault body.\n"
        ),
        claims_yaml=(
            "version: 1\n"
            "claims:\n"
            "  - id: CLM-MIXED-077\n"
            "    title: Mixed Case Vault Claim\n"
            "    verdict: verified\n"
            "    scope_id: Mount:Vault\n"
        ),
    )

    v_pub = cns_storage.ViewerContext.public_only()
    v_cli = cns_storage.ViewerContext.local_cli()
    v_vault = _viewer("public", "mount:vault")

    cov_pub = json.dumps(knowledge.compute_provenance_coverage(repo, viewer=v_pub, limit=50))
    cov_cli = json.dumps(knowledge.compute_provenance_coverage(repo, viewer=v_cli, limit=50))
    cov_vault = json.dumps(knowledge.compute_provenance_coverage(repo, viewer=v_vault, limit=50))

    snap_pub = json.dumps(streams.collect_repo_snapshot(repo, viewer=v_pub)["knowledge"])
    snap_cli = json.dumps(streams.collect_repo_snapshot(repo, viewer=v_cli)["knowledge"])
    snap_vault = json.dumps(streams.collect_repo_snapshot(repo, viewer=v_vault)["knowledge"])

    # Control stays visible to all.
    for blob in (cov_pub, cov_cli, cov_vault, snap_pub, snap_cli, snap_vault):
        assert "D-20261219-001" in blob

    # Mixed-case Mount:Vault decision & claim stay hidden from public_only & local_cli and visible to v_vault.
    for tok in ("D-20261219-077", "CLM-MIXED-077"):
        assert tok not in cov_pub, tok
        assert tok not in cov_cli, tok
        assert tok in cov_vault, tok
        assert tok not in snap_pub, tok
        assert tok not in snap_cli, tok
        assert tok in snap_vault, tok

    # Mixed-case card scope_id is also blocked from public_only & local_cli in coverage/snapshot.
    # (Note: GitPlainStore currently normalizes raw frontmatter 'Mount:Vault' -> 'local_private'
    # before knowledge.py runs; tracked separately as a follow-on outside P1-R39-1.)
    for blob in (cov_pub, cov_cli, snap_pub, snap_cli):
        assert "C-MIXED-077" not in blob


def test_r39_1_sidecar_lookup_strict_segment_validation() -> None:
    """_sidecar_scope_lookup rejects non-string, blank, NUL, empty-after-strip, dot, and double-slash paths."""
    sc_map = {"specs/EPIC_040_SEC": "mount:secret"}
    for bad_rel in (
        "   ",
        "///",
        "specs/bad\x00name",
        "../bad",
        "specs/./EPIC_040_SEC",
        "specs//EPIC_040_SEC",
        "specs/EPIC_040_SEC/.",
        "specs/EPIC_040_SEC/..",
        123,
    ):
        assert knowledge._sidecar_scope_lookup(sc_map, bad_rel) == CONFLICT, repr(bad_rel)  # type: ignore[arg-type]

    assert knowledge._sidecar_scope_lookup(sc_map, "specs/EPIC_040_SEC") == "mount:secret"
    assert knowledge._sidecar_scope_lookup(sc_map, "specs/EPIC_040_SEC/") == "mount:secret"


@pytest.mark.parametrize(
    "bad_key",
    [
        "specs/./EPIC_040_SEC",
        "specs//EPIC_040_SEC",
        "../bad",
        "///",
        "specs/bad\x00name",
        "",
        "   ",
    ],
)
def test_r39_1_invalid_sidecar_keys_fail_closed_no_claim_leak(tmp_path: Path, bad_key: str) -> None:
    """Invalid sidecar keys matching GitPlainStore rejection fail closed for public_only, local_cli, and v_all."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _write(repo / "cns" / "cns_repo_config.yaml", "privacy: {}\n")
    _make_epic(
        repo,
        "specs/EPIC_040_SEC",
        name="Secret Sidecar Epic",
        claims_yaml=(
            "version: 1\n"
            "claims:\n"
            "  - id: CLM-SEC-040\n"
            "    title: Secret Claim\n"
            "    verdict: verified\n"
        ),
    )
    _write(
        repo / ".cns-local" / "storage_scopes_default.json",
        json.dumps({bad_key: "mount:secret"}),
    )

    v_pub = cns_storage.ViewerContext.public_only()
    v_cli = cns_storage.ViewerContext.local_cli()
    v_all = _viewer("public", "repo_private", "local_private", "mount:secret")

    for label, v in (("public_only", v_pub), ("local_cli", v_cli), ("all", v_all)):
        cov = knowledge.compute_provenance_coverage(repo, viewer=v, limit=50)
        assert "CLM-SEC-040" not in json.dumps(cov), (bad_key, label, cov)
        assert cov["outputs_total"] == 0, (bad_key, label, cov)


def test_r39_1_corrupt_sidecar_and_invalid_mount_config_fail_closed(tmp_path: Path) -> None:
    """Corrupt sidecar JSON and invalid mount default_scope both fail closed without leaking CLM-SEC-040."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _write(repo / "cns" / "cns_repo_config.yaml", "privacy: {}\n")
    _make_epic(
        repo,
        "specs/EPIC_040_SEC",
        name="Secret Sidecar Epic",
        claims_yaml=(
            "version: 1\n"
            "claims:\n"
            "  - id: CLM-SEC-040\n"
            "    title: Secret Claim\n"
            "    verdict: verified\n"
        ),
    )
    _write(repo / ".cns-local" / "storage_scopes_default.json", "{corrupt_json")

    v_pub = cns_storage.ViewerContext.public_only()
    v_cli = cns_storage.ViewerContext.local_cli()
    v_all = _viewer("public", "repo_private", "local_private", "mount:secret")
    for v in (v_pub, v_cli, v_all):
        cov = knowledge.compute_provenance_coverage(repo, viewer=v, limit=50)
        assert "CLM-SEC-040" not in json.dumps(cov)
        assert cov["outputs_total"] == 0

    # Replace with valid sidecar and invalid storage.default_scope -> still fails closed.
    _write(
        repo / ".cns-local" / "storage_scopes_default.json",
        json.dumps({"specs/EPIC_040_SEC": "mount:secret"}),
    )
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        "storage:\n  default_scope: NOT A VALID SCOPE!\n",
    )
    for v in (v_pub, v_cli, v_all):
        cov = knowledge.compute_provenance_coverage(repo, viewer=v, limit=50)
        assert "CLM-SEC-040" not in json.dumps(cov)
        assert cov["outputs_total"] == 0

    # Restore valid config -> mount:secret stays isolated to v_secret only.
    _write(repo / "cns" / "cns_repo_config.yaml", "privacy: {}\n")
    v_secret = _viewer("public", "mount:secret")
    assert "CLM-SEC-040" not in json.dumps(knowledge.compute_provenance_coverage(repo, viewer=v_pub, limit=50))
    assert "CLM-SEC-040" not in json.dumps(knowledge.compute_provenance_coverage(repo, viewer=v_cli, limit=50))
    assert "CLM-SEC-040" in json.dumps(knowledge.compute_provenance_coverage(repo, viewer=v_secret, limit=50))


def test_r39_1_card_mixed_case_meta_vs_attr_scope_id(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Matching mixed-case card.meta['scope_id'] and card.scope_id stays visible to v_vault instead of falsely clamping."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _write(repo / "cns" / "cns_repo_config.yaml", "privacy: {}\n")
    _make_epic(
        repo,
        "specs/EPIC_001_PUB",
        name="Public Control Epic",
        card_id="C-ATTR-MIXED",
        card_text=(
            "---\n"
            "id: C-ATTR-MIXED\n"
            "title: Mixed Attr Card\n"
            "status: todo\n"
            "kind: claim\n"
            "scope_id: Mount:Vault\n"
            "---\n\n"
            "Vault body.\n"
        ),
    )

    orig_load_cards = knowledge.epic_mod.load_cards

    def _wrapped_load_cards(*args, **kwargs):
        # Bypass GitPlainStore's viewer gate to directly test knowledge.py's mixed-case meta vs attr comparison.
        kwargs_no_viewer = {k: v for k, v in kwargs.items() if k != "viewer"}
        cards, errs = orig_load_cards(*args, **kwargs_no_viewer)
        for c in cards.values():
            if c.id == "C-ATTR-MIXED":
                c.scope_id = "mount:vault"
        return cards, errs

    monkeypatch.setattr(knowledge.epic_mod, "load_cards", _wrapped_load_cards)
    v_cli = cns_storage.ViewerContext.local_cli()
    v_vault = _viewer("public", "mount:vault")

    assert "C-ATTR-MIXED" not in json.dumps(knowledge.compute_provenance_coverage(repo, viewer=v_cli, limit=50))
    assert "C-ATTR-MIXED" in json.dumps(knowledge.compute_provenance_coverage(repo, viewer=v_vault, limit=50))
