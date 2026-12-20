"""Regression tests for Round-39 verifier fix P2-R39-1 (framework/cns_reflex.py).

Covers:
1. Live repro 1 (email PII leak in ``get_reflex_status``):
   - With ``storage.default_scope: mount:vault`` and
     ``reflex.intel_sender_allowlist: [vault-vip@secret.corp]`` in
     ``cns/cns_repo_config.yaml`` and
     ``reflex.intel_sender_allowlist: [founder-only@local-private.corp]`` in
     ``.cns-local/reflex.yaml``:
     * ``ViewerContext.public_only()`` sees ``intel_sender_allowlist == []``
       (and no locked custom rules or ``auto_route_allowlisted_intel``) while
       numeric control-plane bounds (e.g. ``max_reflex_hops``) stay enforced.
     * ``v_vault`` sees ``['vault-vip@secret.corp']`` and vault rules, never
       ``founder-only@local-private.corp`` or founder rules.
     * ``ViewerContext.local_cli()`` sees ``['founder-only@local-private.corp']``
       and founder rules, never ``vault-vip@secret.corp`` or vault rules.
2. Live repro 2 (unhandled ``ArtifactLockedError`` on ``.cns-local/reflex.yaml``):
   - With ``{".cns-local/reflex.yaml": "mount:vault"}`` in
     ``.cns-local/storage_scopes_default.json``, ``evaluate_reflexes``,
     ``reflex_tick(dry_run=True)``, and ``get_reflex_status`` succeed cleanly
     for ``v_vault``, ``ViewerContext.public_only()``, and
     ``ViewerContext.local_cli()``.
   - ``v_vault`` merges the vault-scoped local config; ``public_only`` and
     ``local_cli`` skip it with zero leak.
3. Edge cases:
   - Legacy ``.eos-local/reflex.yaml`` respects viewer clearance without leak.
   - Malformed ``reflex`` section in locked ``cns/cns_repo_config.yaml`` emits
     no structural warning to restricted viewers.
   - Sidecar-locked ``cns/cns_repo_config.yaml`` strips PII/rules/auto-route
     for restricted viewers while enforcing numeric bounds.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FW_DIR = REPO_ROOT / "framework"
if str(FW_DIR) not in sys.path:
    sys.path.insert(0, str(FW_DIR))

import cns_reflex  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_git  # noqa: E402


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _make_viewer(name: str, scopes: set[str]) -> cns_storage.ViewerContext:
    return cns_storage.ViewerContext.create(name, visible=frozenset(scopes))


def _isolate_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    fake_home = tmp_path / f"home_{name}"
    (fake_home / ".cns").mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(fake_home / ".cns"))
    monkeypatch.delenv("CNS_MASTER_POLICY_PATH", raising=False)
    monkeypatch.delenv("EOS_MASTER_POLICY_PATH", raising=False)


def _rule_ids(status: dict) -> set[str]:
    return {str(r.get("id") or "") for r in (status.get("rules") or []) if isinstance(r, dict)}


def test_p2_r39_1_no_pii_or_rule_leak_from_locked_repo_or_local_reflex_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cns_storage_git.clear_git_plain_store_cache()
    _isolate_home(tmp_path, monkeypatch, "p2_r39_1_repro1")

    repo = tmp_path / "repo_pii"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "repo_id: pii-test\n"
            "storage:\n"
            "  default_scope: mount:vault\n"
            "reflex:\n"
            "  max_reflex_hops: 2\n"
            "  auto_route_allowlisted_intel: true\n"
            "  intel_sender_allowlist:\n"
            "    - vault-vip@secret.corp\n"
            "  rules:\n"
            "    - id: vault_custom_rule\n"
            "      event_type: vault_ping\n"
            "      classification: local_noop\n"
            "      description: Vault-only rule\n"
        ),
    )
    _write(
        repo / ".cns-local" / "reflex.yaml",
        (
            "reflex:\n"
            "  auto_route_allowlisted_intel: true\n"
            "  intel_sender_allowlist:\n"
            "    - founder-only@local-private.corp\n"
            "  rules:\n"
            "    - id: founder_custom_rule\n"
            "      event_type: founder_ping\n"
            "      classification: local_noop\n"
            "      description: Founder-only rule\n"
        ),
    )

    v_pub = cns_storage.ViewerContext.public_only()
    v_vault = _make_viewer("v_vault", {"public", "repo_private", "mount:vault"})
    v_cli = cns_storage.ViewerContext.local_cli()

    # public_only: zero email leak, zero custom rule leak, auto_route stays False, numeric bound enforced.
    st_pub = cns_reflex.get_reflex_status(repo, viewer=v_pub)
    assert st_pub["ok"] is True
    assert st_pub["config"]["intel_sender_allowlist"] == []
    assert st_pub["config"]["auto_route_allowlisted_intel"] is False
    assert st_pub["config"]["max_reflex_hops"] == 2
    assert "vault_custom_rule" not in _rule_ids(st_pub)
    assert "founder_custom_rule" not in _rule_ids(st_pub)
    pub_blob = json.dumps(st_pub)
    assert "vault-vip@secret.corp" not in pub_blob
    assert "founder-only@local-private.corp" not in pub_blob

    ev_pub = cns_reflex.evaluate_reflexes(repo, viewer=v_pub)
    assert ev_pub["ok"] is True
    assert ev_pub["max_reflex_hops"] == 2
    assert cns_reflex.reflex_tick(repo, dry_run=True, viewer=v_pub)["ok"] is True

    # v_vault: sees vault-vip@secret.corp and vault_custom_rule ONLY.
    st_vault = cns_reflex.get_reflex_status(repo, viewer=v_vault)
    assert st_vault["ok"] is True
    assert st_vault["config"]["intel_sender_allowlist"] == ["vault-vip@secret.corp"]
    assert st_vault["config"]["auto_route_allowlisted_intel"] is True
    assert st_vault["config"]["max_reflex_hops"] == 2
    assert "vault_custom_rule" in _rule_ids(st_vault)
    assert "founder_custom_rule" not in _rule_ids(st_vault)
    assert "founder-only@local-private.corp" not in json.dumps(st_vault)

    # local_cli: sees founder-only@local-private.corp and founder_custom_rule ONLY.
    st_cli = cns_reflex.get_reflex_status(repo, viewer=v_cli)
    assert st_cli["ok"] is True
    assert st_cli["config"]["intel_sender_allowlist"] == ["founder-only@local-private.corp"]
    assert st_cli["config"]["auto_route_allowlisted_intel"] is True
    assert st_cli["config"]["max_reflex_hops"] == 2
    assert "founder_custom_rule" in _rule_ids(st_cli)
    assert "vault_custom_rule" not in _rule_ids(st_cli)
    assert "vault-vip@secret.corp" not in json.dumps(st_cli)


def test_p2_r39_1_local_reflex_yaml_mount_sidecar_no_crash_and_scoped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cns_storage_git.clear_git_plain_store_cache()
    _isolate_home(tmp_path, monkeypatch, "p2_r39_1_repro2")

    repo = tmp_path / "repo_local_mount"
    _write(
        repo / ".cns-local" / "storage_scopes_default.json",
        json.dumps({"version": 1, "scopes": {".cns-local/reflex.yaml": "mount:vault"}}),
    )
    _write(
        repo / ".cns-local" / "reflex.yaml",
        (
            "reflex:\n"
            "  max_reflex_hops: 1\n"
            "  intel_sender_allowlist:\n"
            "    - vault-local@secret.corp\n"
            "  rules:\n"
            "    - id: vault_local_rule\n"
            "      event_type: vault_local_ping\n"
            "      classification: local_noop\n"
        ),
    )

    v_vault = _make_viewer("v_vault", {"public", "repo_private", "mount:vault"})
    v_pub = cns_storage.ViewerContext.public_only()
    v_cli = cns_storage.ViewerContext.local_cli()

    # v_vault has clearance and loads the vault-scoped local reflex.yaml.
    r_vault = cns_reflex.evaluate_reflexes(repo, viewer=v_vault)
    assert r_vault["ok"] is True
    assert r_vault["max_reflex_hops"] == 1
    assert cns_reflex.reflex_tick(repo, dry_run=True, viewer=v_vault)["ok"] is True
    st_vault = cns_reflex.get_reflex_status(repo, viewer=v_vault)
    assert st_vault["ok"] is True
    assert st_vault["config"]["intel_sender_allowlist"] == ["vault-local@secret.corp"]
    assert st_vault["config"]["max_reflex_hops"] == 1
    assert "vault_local_rule" in _rule_ids(st_vault)

    # public_only and local_cli do not crash and do not see the vault local config.
    for v in (v_pub, v_cli):
        r = cns_reflex.evaluate_reflexes(repo, viewer=v)
        assert r["ok"] is True
        assert r["max_reflex_hops"] == cns_reflex.DEFAULT_MAX_REFLEX_HOPS
        rt = cns_reflex.reflex_tick(repo, dry_run=True, viewer=v)
        assert rt["ok"] is True
        st = cns_reflex.get_reflex_status(repo, viewer=v)
        assert st["ok"] is True
        assert st["config"]["intel_sender_allowlist"] == []
        assert st["config"]["max_reflex_hops"] == cns_reflex.DEFAULT_MAX_REFLEX_HOPS
        assert "vault_local_rule" not in _rule_ids(st)
        assert "vault-local@secret.corp" not in json.dumps(st)


def test_p2_r39_1_legacy_eos_local_and_locked_malformed_shared_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cns_storage_git.clear_git_plain_store_cache()
    _isolate_home(tmp_path, monkeypatch, "p2_r39_1_edge")

    repo = tmp_path / "repo_edge"
    _write(
        repo / ".cns-local" / "storage_scopes_default.json",
        json.dumps({"version": 1, "scopes": {"cns/cns_repo_config.yaml": "mount:vault"}}),
    )
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        "repo_id: edge\nreflex: not_a_mapping\n",
    )
    _write(
        repo / ".eos-local" / "reflex.yaml",
        "intel_sender_allowlist:\n  - legacy-private@example.corp\n",
    )

    v_pub = cns_storage.ViewerContext.public_only()
    v_vault = _make_viewer("v_vault", {"public", "repo_private", "mount:vault"})
    v_cli = cns_storage.ViewerContext.local_cli()

    # Restricted viewer gets neither the structural warning from locked shared config
    # nor the email from .eos-local/reflex.yaml.
    st_pub = cns_reflex.get_reflex_status(repo, viewer=v_pub)
    assert st_pub["ok"] is True
    assert st_pub["config"]["intel_sender_allowlist"] == []
    assert not any("must be a mapping" in w for w in st_pub["config_warnings"])

    # v_vault CAN see the structural warning from cns_repo_config.yaml, NOT legacy-private email.
    st_vault = cns_reflex.get_reflex_status(repo, viewer=v_vault)
    assert st_vault["ok"] is True
    assert st_vault["config"]["intel_sender_allowlist"] == []
    assert any("must be a mapping" in w for w in st_vault["config_warnings"])

    # local_cli sees legacy-private email, NOT the structural warning from locked vault config.
    st_cli = cns_reflex.get_reflex_status(repo, viewer=v_cli)
    assert st_cli["ok"] is True
    assert st_cli["config"]["intel_sender_allowlist"] == ["legacy-private@example.corp"]
    assert not any("must be a mapping" in w for w in st_cli["config_warnings"])
