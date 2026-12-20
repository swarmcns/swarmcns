"""Regression tests for Round-40 verifier fix P2-R40-1 (framework/cns_reflex.py).

Covers:
1. Sub-mount resolution in ``_spi_read_posix_text``:
   - With ``storage.mounts.cfg_mnt: {backend: git_plain, path: cns, default_scope: mount:vault}``
     and ``reflex.intel_sender_allowlist: [submount-vip@secret.corp]`` in
     ``cns/cns_repo_config.yaml``:
     * ``ViewerContext.public_only()`` and ``ViewerContext.local_cli()`` get
       ``intel_sender_allowlist == []`` (and no vault rule / ``auto_route_allowlisted_intel``)
       while numeric bounds stay enforced.
     * ``v_vault`` sees ``['submount-vip@secret.corp']`` and the vault rule.
     * ``evaluate_reflexes`` and ``reflex_tick(dry_run=True)`` succeed for all viewers.
   - Sub-mount resolution also applies when a sub-mount isolates ``.cns-local``.
2. ``_narrow_scope_monotonic`` case folding & ``_SCOPE_CONFLICT`` preservation:
   - Mixed-case ``Mount:Vault`` resolves to ``'mount:vault'`` on both base and extra.
   - ``_SCOPE_CONFLICT`` is preserved verbatim on base, extra, and empty extra.
   - Conflicting ``Mount:Vault`` + ``local_private`` or ``mount:other`` clamps to
     ``_SCOPE_CONFLICT``.
3. Mixed-case ``Mount:Vault`` on streams, epics, cards, and board messages:
   - ``v_vault`` sees ``Mount:Vault`` ``card_hops`` / ``dedup_history`` and events;
     ``public_only`` and ``local_cli`` are blocked.
4. ``local_private: true`` (bool and string) parity across epics, cards, and messages:
   - ``mount:vault`` / ``Mount:Vault`` + ``local_private: true`` clamps to
     ``_SCOPE_CONFLICT`` in ``_card_rel_and_effective_scope``,
     ``_compute_epic_effective_scope``, ``get_reflex_status``, and ``evaluate_reflexes``,
     blocking ``public_only``, ``local_cli``, ``v_vault``, and ``v_super_vault``.
   - Standalone ``local_private: true`` on a public epic resolves to ``local_private``.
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

import cns_board  # noqa: E402
import cns_reflex  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_git  # noqa: E402

_CONFLICT = cns_storage_git._SCOPE_CONFLICT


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


def _write_reflex_state(repo: Path, payload: dict) -> None:
    _write(repo / ".cns-local" / "reflex_state.json", json.dumps(payload, indent=2) + "\n")


def test_p2_r40_1_submount_cns_repo_config_allowlist_isolated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cns_storage_git.clear_git_plain_store_cache()
    _isolate_home(tmp_path, monkeypatch, "p2_r40_1_submount")

    repo = tmp_path / "repo_submount"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "repo_id: submount-test\n"
            "storage:\n"
            "  mounts:\n"
            "    cfg_mnt:\n"
            "      backend: git_plain\n"
            "      path: cns\n"
            "      default_scope: mount:vault\n"
            "reflex:\n"
            "  max_reflex_hops: 2\n"
            "  auto_route_allowlisted_intel: true\n"
            "  intel_sender_allowlist:\n"
            "    - submount-vip@secret.corp\n"
            "  rules:\n"
            "    - id: submount_vault_rule\n"
            "      event_type: submount_ping\n"
            "      classification: local_noop\n"
            "      description: Vault sub-mount rule\n"
        ),
    )

    v_pub = cns_storage.ViewerContext.public_only()
    v_cli = cns_storage.ViewerContext.local_cli()
    v_vault = _make_viewer("v_vault", {"public", "repo_private", "mount:vault"})

    for v in (v_pub, v_cli):
        st = cns_reflex.get_reflex_status(repo, viewer=v)
        assert st["ok"] is True
        assert st["config"]["intel_sender_allowlist"] == []
        assert st["config"]["auto_route_allowlisted_intel"] is False
        assert st["config"]["max_reflex_hops"] == 2
        assert "submount_vault_rule" not in _rule_ids(st)
        assert "submount-vip@secret.corp" not in json.dumps(st)
        ev = cns_reflex.evaluate_reflexes(repo, viewer=v)
        assert ev["ok"] is True
        assert ev["max_reflex_hops"] == 2
        assert cns_reflex.reflex_tick(repo, dry_run=True, viewer=v)["ok"] is True

    st_vault = cns_reflex.get_reflex_status(repo, viewer=v_vault)
    assert st_vault["ok"] is True
    assert st_vault["config"]["intel_sender_allowlist"] == ["submount-vip@secret.corp"]
    assert st_vault["config"]["auto_route_allowlisted_intel"] is True
    assert st_vault["config"]["max_reflex_hops"] == 2
    assert "submount_vault_rule" in _rule_ids(st_vault)
    assert cns_reflex.evaluate_reflexes(repo, viewer=v_vault)["ok"] is True
    assert cns_reflex.reflex_tick(repo, dry_run=True, viewer=v_vault)["ok"] is True


def test_p2_r40_1_submount_local_reflex_yaml_isolated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cns_storage_git.clear_git_plain_store_cache()
    _isolate_home(tmp_path, monkeypatch, "p2_r40_1_local_submount")

    repo = tmp_path / "repo_local_submount"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "repo_id: local-submount\n"
            "storage:\n"
            "  mounts:\n"
            "    local_vault:\n"
            "      backend: git_plain\n"
            "      path: .cns-local\n"
            "      default_scope: mount:vault\n"
        ),
    )
    _write(
        repo / ".cns-local" / "reflex.yaml",
        (
            "reflex:\n"
            "  intel_sender_allowlist:\n"
            "    - local-submount-vip@secret.corp\n"
        ),
    )

    v_pub = cns_storage.ViewerContext.public_only()
    v_cli = cns_storage.ViewerContext.local_cli()
    v_vault = _make_viewer("v_vault", {"public", "repo_private", "mount:vault"})

    for v in (v_pub, v_cli):
        st = cns_reflex.get_reflex_status(repo, viewer=v)
        assert st["ok"] is True
        assert st["config"]["intel_sender_allowlist"] == []
        assert "local-submount-vip@secret.corp" not in json.dumps(st)

    st_vault = cns_reflex.get_reflex_status(repo, viewer=v_vault)
    assert st_vault["ok"] is True
    assert st_vault["config"]["intel_sender_allowlist"] == ["local-submount-vip@secret.corp"]


def test_p2_r40_1_narrow_scope_monotonic_case_and_conflict() -> None:
    assert cns_reflex._narrow_scope_monotonic("public", "Mount:Vault") == "mount:vault"
    assert cns_reflex._narrow_scope_monotonic("Mount:Vault", "") == "mount:vault"
    assert cns_reflex._narrow_scope_monotonic("Mount:Vault", None) == "mount:vault"
    assert cns_reflex._narrow_scope_monotonic("Mount:Vault", "public") == "mount:vault"
    assert cns_reflex._narrow_scope_monotonic("Mount:Vault", "repo_private") == "mount:vault"
    assert cns_reflex._narrow_scope_monotonic("Mount:Vault", "mount:vault") == "mount:vault"
    assert cns_reflex._narrow_scope_monotonic("Mount:Vault", "local_private") == _CONFLICT
    assert cns_reflex._narrow_scope_monotonic("local_private", "Mount:Vault") == _CONFLICT
    assert cns_reflex._narrow_scope_monotonic("Mount:Vault", "mount:other") == _CONFLICT
    assert cns_reflex._narrow_scope_monotonic(_CONFLICT, "public") == _CONFLICT
    assert cns_reflex._narrow_scope_monotonic("public", _CONFLICT) == _CONFLICT
    assert cns_reflex._narrow_scope_monotonic(_CONFLICT, "") == _CONFLICT
    assert cns_reflex._narrow_scope_monotonic("PUBLIC", "Repo_Private") == "repo_private"


def test_p2_r40_1_mixed_case_mount_vault_and_local_private_parity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cns_storage_git.clear_git_plain_store_cache()
    _isolate_home(tmp_path, monkeypatch, "p2_r40_1_mixed_case")

    repo = tmp_path / "repo_mixed"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "repo_id: mixed-case-test\n"
            "streams:\n"
            "  - id: s_vault\n"
            "    kind: epics_dir\n"
            "    path: specs/VAULT_STREAM\n"
            "    scope_id: Mount:Vault\n"
        ),
    )

    # 1. Stream-level Mount:Vault epic & card.
    _write(
        repo / "specs" / "VAULT_STREAM" / "EPIC_010_ST" / "_cns" / "EPIC.md",
        "---\nid: EPIC_010_ST\ntitle: Stream Vault Epic\n---\n",
    )
    _write(
        repo / "specs" / "VAULT_STREAM" / "EPIC_010_ST" / "_cns" / "work" / "C-ST.md",
        "---\nid: C-ST\nstatus: open\n---\n",
    )

    # 2. Epic-level Mount:Vault epic & card + epic with mount:vault + local_private: true (conflict).
    _write(
        repo / "specs" / "EPIC_020_EM" / "_cns" / "EPIC.md",
        "---\nid: EPIC_020_EM\ntitle: Mixed Vault Epic\nscope_id: Mount:Vault\n---\n",
    )
    _write(
        repo / "specs" / "EPIC_020_EM" / "_cns" / "work" / "C-EM.md",
        "---\nid: C-EM\nstatus: open\n---\n",
    )
    _write(
        repo / "specs" / "EPIC_021_EC" / "_cns" / "EPIC.md",
        "---\nid: EPIC_021_EC\ntitle: Conflict Epic\nscope_id: mount:vault\nlocal_private: true\n---\n",
    )
    _write(
        repo / "specs" / "EPIC_021_EC" / "_cns" / "work" / "C-EC.md",
        "---\nid: C-EC\nstatus: open\n---\n",
    )

    # 3. Public epic with mixed-case Mount:Vault card, mount:vault+local_private card,
    #    Mount:Vault+local_private:"true" card, and standalone local_private card.
    _write(
        repo / "specs" / "EPIC_030_PUB" / "_cns" / "EPIC.md",
        "---\nid: EPIC_030_PUB\ntitle: Public Epic\n---\n",
    )
    _write(
        repo / "specs" / "EPIC_030_PUB" / "_cns" / "work" / "C-PUB.md",
        "---\nid: C-PUB\nstatus: open\n---\n",
    )
    _write(
        repo / "specs" / "EPIC_030_PUB" / "_cns" / "work" / "C-MV.md",
        "---\nid: C-MV\nstatus: open\nscope_id: Mount:Vault\n---\n",
    )
    _write(
        repo / "specs" / "EPIC_030_PUB" / "_cns" / "work" / "C-LP-CONFLICT.md",
        "---\nid: C-LP-CONFLICT\nstatus: open\nscope_id: mount:vault\nlocal_private: true\n---\n",
    )
    _write(
        repo / "specs" / "EPIC_030_PUB" / "_cns" / "work" / "C-LP-STR.md",
        "---\nid: C-LP-STR\nstatus: open\nscope_id: Mount:Vault\nlocal_private: 'true'\n---\n",
    )
    _write(
        repo / "specs" / "EPIC_030_PUB" / "_cns" / "work" / "C-LP-ONLY.md",
        "---\nid: C-LP-ONLY\nstatus: open\nlocal_private: true\n---\n",
    )

    # Direct helper checks.
    ok_ep_mv, sc_ep_mv = cns_reflex._compute_epic_effective_scope(
        repo,
        repo / "specs" / "EPIC_020_EM",
        (repo / "specs" / "EPIC_020_EM").resolve(),
        None,
        is_priv_ep=False,
        eff_viewer=_make_viewer("v_vault", {"public", "repo_private", "mount:vault"}),
        mount_scope_roots=[],
    )
    assert ok_ep_mv and sc_ep_mv == "mount:vault"

    v_super_direct = _make_viewer("v_super_direct", {"public", "repo_private", "local_private", "mount:vault"})
    ok_ep_ec, sc_ep_ec = cns_reflex._compute_epic_effective_scope(
        repo,
        repo / "specs" / "EPIC_021_EC",
        (repo / "specs" / "EPIC_021_EC").resolve(),
        None,
        is_priv_ep=False,
        eff_viewer=v_super_direct,
        mount_scope_roots=[],
    )
    assert ok_ep_ec and sc_ep_ec == _CONFLICT

    ok_c_mv, _, sc_c_mv = cns_reflex._card_rel_and_effective_scope(
        repo,
        {
            "_card_path": repo / "specs" / "EPIC_030_PUB" / "_cns" / "work" / "C-MV.md",
            "scope_id": "Mount:Vault",
        },
        "public",
        {},
    )
    assert ok_c_mv and sc_c_mv == "mount:vault"

    ok_c_lp_conf, _, sc_c_lp_conf = cns_reflex._card_rel_and_effective_scope(
        repo,
        {
            "_card_path": repo / "specs" / "EPIC_030_PUB" / "_cns" / "work" / "C-LP-CONFLICT.md",
            "scope_id": "mount:vault",
            "local_private": True,
        },
        "public",
        {},
    )
    assert ok_c_lp_conf and sc_c_lp_conf == _CONFLICT

    ok_c_lp_str, _, sc_c_lp_str = cns_reflex._card_rel_and_effective_scope(
        repo,
        {
            "_card_path": repo / "specs" / "EPIC_030_PUB" / "_cns" / "work" / "C-LP-STR.md",
            "scope_id": "Mount:Vault",
            "local_private": "true",
        },
        "public",
        {},
    )
    assert ok_c_lp_str and sc_c_lp_str == _CONFLICT

    ok_c_lp_only, _, sc_c_lp_only = cns_reflex._card_rel_and_effective_scope(
        repo,
        {
            "_card_path": repo / "specs" / "EPIC_030_PUB" / "_cns" / "work" / "C-LP-ONLY.md",
            "local_private": True,
        },
        "public",
        {},
    )
    assert ok_c_lp_only and sc_c_lp_only == "local_private"

    # Seed reflex_state.json with card_hops and dedup_history for every card.
    all_uids = [
        "EPIC_010_ST/C-ST",
        "EPIC_020_EM/C-EM",
        "EPIC_021_EC/C-EC",
        "EPIC_030_PUB/C-PUB",
        "EPIC_030_PUB/C-MV",
        "EPIC_030_PUB/C-LP-CONFLICT",
        "EPIC_030_PUB/C-LP-STR",
        "EPIC_030_PUB/C-LP-ONLY",
    ]
    _write_reflex_state(
        repo,
        {
            "version": 1,
            "card_hops": {uid: 1 for uid in all_uids},
            "hop_counts": {f"wake_on:{uid}": 1 for uid in all_uids},
            "last_fired_at": {},
            "dedup_history": [
                {
                    "fingerprint": f"fp-{uid}",
                    "dedup_key": f"k-{uid}",
                    "event_type": "card_status_changed",
                    "target_key": f"wake_on:{uid}",
                    "card_uid": uid,
                    "epic_id": uid.split("/")[0],
                    "card_id": uid.split("/")[1],
                    "classification": "local_noop",
                    "ts": 1700000000.0,
                }
                for uid in all_uids
            ],
            "wake_timestamps": [],
        },
    )

    # Seed board messages: one mixed-case Mount:Vault, one conflict (mount:vault + local_private).
    bdir = cns_board.board_dir(repo)
    msg_path = cns_board._messages_path(bdir)
    _write(
        msg_path,
        "\n".join(
            [
                json.dumps(
                    {
                        "id": "msg-mv",
                        "from_agent": "tester",
                        "message": "mixed vault notice",
                        "scope_id": "Mount:Vault",
                        "channel": "default",
                        "ts": 1700000001.0,
                    }
                ),
                json.dumps(
                    {
                        "id": "msg-lp-conflict",
                        "from_agent": "tester",
                        "message": "conflict notice",
                        "scope_id": "Mount:Vault",
                        "local_private": True,
                        "channel": "default",
                        "ts": 1700000002.0,
                    }
                ),
            ]
        )
        + "\n",
    )

    # Add board message targets into dedup_history too.
    state_obj = json.loads((repo / ".cns-local" / "reflex_state.json").read_text(encoding="utf-8"))
    state_obj["dedup_history"].extend(
        [
            {
                "fingerprint": "fp-msg-mv",
                "dedup_key": "k-msg-mv",
                "event_type": "board_message",
                "target_key": "board:msg-mv",
                "classification": "local_noop",
                "ts": 1700000003.0,
            },
            {
                "fingerprint": "fp-msg-conflict",
                "dedup_key": "k-msg-conflict",
                "event_type": "board_message",
                "target_key": "board:msg-lp-conflict",
                "classification": "local_noop",
                "ts": 1700000004.0,
            },
            {
                "fingerprint": "fp-ent-mv",
                "dedup_key": "k-ent-mv",
                "event_type": "custom_event",
                "target_key": "custom:mv",
                "scope_id": "Mount:Vault",
                "classification": "local_noop",
                "ts": 1700000005.0,
            },
            {
                "fingerprint": "fp-ent-conflict",
                "dedup_key": "k-ent-conflict",
                "event_type": "custom_event",
                "target_key": "custom:conflict",
                "scope_id": "Mount:Vault",
                "local_private": True,
                "classification": "local_noop",
                "ts": 1700000006.0,
            },
        ]
    )
    _write_reflex_state(repo, state_obj)

    v_pub = cns_storage.ViewerContext.public_only()
    v_cli = cns_storage.ViewerContext.local_cli()
    v_vault = _make_viewer("v_vault", {"public", "repo_private", "mount:vault"})
    v_super = _make_viewer("v_super", {"public", "repo_private", "local_private", "mount:vault"})

    # public_only: only C-PUB visible; all Mount:Vault, local_private, and conflict items hidden.
    st_pub = cns_reflex.get_reflex_status(repo, viewer=v_pub)
    pub_hops = set(st_pub["card_hops"].keys())
    pub_dedup = {e.get("dedup_key") for e in st_pub["recent_events"]}
    assert pub_hops == {"card:EPIC_030_PUB/C-PUB"}
    assert pub_dedup == {"k-EPIC_030_PUB/C-PUB"}
    assert "k-msg-mv" not in pub_dedup
    assert "k-msg-conflict" not in pub_dedup
    assert "k-ent-mv" not in pub_dedup
    assert "k-ent-conflict" not in pub_dedup

    # local_cli: C-PUB and C-LP-ONLY only; Mount:Vault and conflicts hidden.
    st_cli = cns_reflex.get_reflex_status(repo, viewer=v_cli)
    cli_hops = set(st_cli["card_hops"].keys())
    cli_dedup = {e.get("dedup_key") for e in st_cli["recent_events"]}
    assert cli_hops == {"card:EPIC_030_PUB/C-PUB", "card:EPIC_030_PUB/C-LP-ONLY"}
    assert "k-msg-mv" not in cli_dedup
    assert "k-msg-conflict" not in cli_dedup
    assert "k-ent-mv" not in cli_dedup
    assert "k-ent-conflict" not in cli_dedup

    # v_vault: sees C-PUB and all Mount:Vault items (C-ST, C-EM, C-MV, msg-mv);
    #          NEVER sees C-LP-ONLY, C-EC, C-LP-CONFLICT, C-LP-STR, or msg-lp-conflict.
    st_vault = cns_reflex.get_reflex_status(repo, viewer=v_vault)
    vault_hops = set(st_vault["card_hops"].keys())
    vault_dedup = {e.get("dedup_key") for e in st_vault["recent_events"]}
    assert vault_hops == {
        "card:EPIC_030_PUB/C-PUB",
        "card:EPIC_010_ST/C-ST",
        "card:EPIC_020_EM/C-EM",
        "card:EPIC_030_PUB/C-MV",
    }
    assert "k-EPIC_010_ST/C-ST" in vault_dedup
    assert "k-EPIC_020_EM/C-EM" in vault_dedup
    assert "k-EPIC_030_PUB/C-MV" in vault_dedup
    assert "k-msg-mv" in vault_dedup
    assert "k-ent-mv" in vault_dedup
    assert "k-EPIC_021_EC/C-EC" not in vault_dedup
    assert "k-EPIC_030_PUB/C-LP-CONFLICT" not in vault_dedup
    assert "k-EPIC_030_PUB/C-LP-STR" not in vault_dedup
    assert "k-EPIC_030_PUB/C-LP-ONLY" not in vault_dedup
    assert "k-msg-conflict" not in vault_dedup
    assert "k-ent-conflict" not in vault_dedup

    # v_super: sees C-PUB, C-LP-ONLY, and Mount:Vault items; NEVER sees any _SCOPE_CONFLICT item.
    st_super = cns_reflex.get_reflex_status(repo, viewer=v_super)
    super_hops = set(st_super["card_hops"].keys())
    super_dedup = {e.get("dedup_key") for e in st_super["recent_events"]}
    assert super_hops == {
        "card:EPIC_030_PUB/C-PUB",
        "card:EPIC_030_PUB/C-LP-ONLY",
        "card:EPIC_010_ST/C-ST",
        "card:EPIC_020_EM/C-EM",
        "card:EPIC_030_PUB/C-MV",
    }
    assert "k-msg-mv" in super_dedup
    assert "k-ent-mv" in super_dedup
    assert "k-EPIC_021_EC/C-EC" not in super_dedup
    assert "k-EPIC_030_PUB/C-LP-CONFLICT" not in super_dedup
    assert "k-EPIC_030_PUB/C-LP-STR" not in super_dedup
    assert "k-msg-conflict" not in super_dedup
    assert "k-ent-conflict" not in super_dedup

    # evaluate_reflexes: v_vault sees mixed-case Mount:Vault msg, nobody sees conflict msg.
    ev_pub = cns_reflex.evaluate_reflexes(repo, viewer=v_pub)
    ev_cli = cns_reflex.evaluate_reflexes(repo, viewer=v_cli)
    ev_vault = cns_reflex.evaluate_reflexes(repo, viewer=v_vault)
    ev_super = cns_reflex.evaluate_reflexes(repo, viewer=v_super)
    for ev in (ev_pub, ev_cli, ev_vault, ev_super):
        assert ev["ok"] is True
    assert "mixed vault notice" not in json.dumps(ev_pub)
    assert "mixed vault notice" not in json.dumps(ev_cli)
    assert "conflict notice" not in json.dumps(ev_pub)
    assert "conflict notice" not in json.dumps(ev_cli)
    assert "conflict notice" not in json.dumps(ev_vault)
    assert "conflict notice" not in json.dumps(ev_super)
