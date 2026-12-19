"""Regression tests for Round-37 finding P1-R37-3 (cns_site + cns_reflex)."""

from __future__ import annotations

import io
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_privacy  # noqa: E402
import cns_reflex  # noqa: E402
import cns_site  # noqa: E402
import cns_storage as cs  # noqa: E402
import cns_storage_git  # noqa: E402

_CONFLICT = cns_storage_git._SCOPE_CONFLICT


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _invoke_get(srv, target: str) -> tuple[int, str]:
    buf = io.BytesIO()

    class _FakeSocket:
        def makefile(self, mode: str, *args, **kwargs):
            if "r" in mode:
                return io.BytesIO(
                    f"GET {target} HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n".encode("ascii")
                )
            return buf

        def sendall(self, data: bytes) -> None:
            buf.write(data)

        def close(self) -> None:
            pass

    srv.RequestHandlerClass(_FakeSocket(), ("127.0.0.1", 50000), srv)
    raw = buf.getvalue().decode("utf-8", errors="replace")
    head, _, body = raw.partition("\r\n\r\n")
    status = int(head.splitlines()[0].split()[1])
    return status, body


def _v_vault() -> cs.ViewerContext:
    return cs.ViewerContext(viewer_id="vault", visible=frozenset({"public", "mount:vault"}))


def _v_alpha() -> cs.ViewerContext:
    return cs.ViewerContext(viewer_id="alpha", visible=frozenset({"public", "mount:alpha"}))


def _v_beta() -> cs.ViewerContext:
    return cs.ViewerContext(viewer_id="beta", visible=frozenset({"public", "mount:beta"}))


def _v_super() -> cs.ViewerContext:
    return cs.ViewerContext(
        viewer_id="super",
        visible=frozenset(
            {"public", "repo_private", "local_private", "mount:vault", "mount:alpha", "mount:beta"}
        ),
    )


def _event_card_ids(res: dict) -> set[str]:
    out: set[str] = set()
    for bucket in ("events", "wake_recommendations", "suppressed_events", "local_noops"):
        for ev in res.get(bucket) or []:
            if isinstance(ev, dict) and ev.get("card_id"):
                out.add(str(ev["card_id"]))
    return out


def _make_site_sidecar_repo(base: Path) -> Path:
    repo = base / "site_repo"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "privacy:\n"
            "  repo_posture: public\n"
            "  force_private_tags:\n"
            "    - crm\n"
        ),
    )
    # 1. Epic scoped to mount:vault ONLY via sidecar (EPIC.md looks public).
    ep_vault = repo / "specs" / "EPIC_030_STI"
    _write(
        ep_vault / "_cns" / "EPIC.md",
        (
            "---\n"
            "id: EPIC_030_STI\n"
            "title: Sidecar Vault Epic\n"
            "status: active\n"
            "team: secret_sidecar_vault_team\n"
            "---\n"
            "# EPIC_030_STI\n"
        ),
    )
    _write(
        ep_vault / "_cns" / "work" / "V1-NORM.md",
        (
            "---\n"
            "id: V1-NORM\n"
            "title: Sidecar Vault Card\n"
            "status: todo\n"
            "priority: P1\n"
            "size: XS\n"
            "lane: backend\n"
            "team: secret_sidecar_vault_team\n"
            "---\n"
            "Body\n"
        ),
    )
    # 2. Public epic containing both a policy-only CRM card and a sidecar-vault CRM card.
    ep_pub = repo / "specs" / "EPIC_031_PUB"
    _write(
        ep_pub / "_cns" / "EPIC.md",
        (
            "---\n"
            "id: EPIC_031_PUB\n"
            "title: Public Epic\n"
            "status: active\n"
            "team: public_team\n"
            "---\n"
            "# EPIC_031_PUB\n"
        ),
    )
    _write(
        ep_pub / "_cns" / "work" / "P1-PUB-CRM.md",
        (
            "---\n"
            "id: P1-PUB-CRM\n"
            "title: Public Epic CRM Card\n"
            "status: todo\n"
            "priority: P1\n"
            "size: XS\n"
            "lane: backend\n"
            "team: secret_lp_crm_team\n"
            "tags: [crm]\n"
            "---\n"
            "Body\n"
        ),
    )
    _write(
        ep_pub / "_cns" / "work" / "P2-SIDECAR-CRM.md",
        (
            "---\n"
            "id: P2-SIDECAR-CRM\n"
            "title: Sidecar Vault CRM Card\n"
            "status: todo\n"
            "priority: P1\n"
            "size: XS\n"
            "lane: backend\n"
            "team: secret_card_sidecar_crm_team\n"
            "persona: secret_card_sidecar_persona\n"
            "tags: [crm]\n"
            "---\n"
            "Body\n"
        ),
    )
    # 3. Dual-sidecar conflicting epic (.cns-local=mount:alpha, .eos-local=mount:beta).
    ep_conf = repo / "specs" / "EPIC_032_CONF"
    _write(
        ep_conf / "_cns" / "EPIC.md",
        (
            "---\n"
            "id: EPIC_032_CONF\n"
            "title: Dual Sidecar Conflict Epic\n"
            "status: active\n"
            "team: secret_conflict_team\n"
            "---\n"
            "# EPIC_032_CONF\n"
        ),
    )
    _write(
        ep_conf / "_cns" / "work" / "C1-CONF.md",
        (
            "---\n"
            "id: C1-CONF\n"
            "title: Conflict Card\n"
            "status: todo\n"
            "priority: P1\n"
            "size: XS\n"
            "lane: backend\n"
            "team: secret_conflict_card_team\n"
            "---\n"
            "Body\n"
        ),
    )
    _write(
        repo / ".cns-local" / "storage_scopes_default.json",
        json.dumps(
            {
                "specs/EPIC_030_STI": "mount:vault",
                "specs/EPIC_031_PUB/_cns/work/P2-SIDECAR-CRM.md": "mount:vault",
                "specs/EPIC_032_CONF": "mount:alpha",
            }
        ),
    )
    _write(
        repo / ".eos-local" / "storage_scopes_default.json",
        json.dumps({"specs/EPIC_032_CONF": "mount:beta"}),
    )
    return repo


def test_orchestration_snapshot_and_api_state_clamp_sidecar_and_conflict(tmp_path: Path) -> None:
    repo = _make_site_sidecar_repo(tmp_path)
    cases = [
        ("public_only", cs.ViewerContext.public_only(), False, False, False),
        ("local_cli", cs.ViewerContext.local_cli(), False, True, False),
        ("vault", _v_vault(), True, False, True),
        ("alpha", _v_alpha(), False, False, False),
        ("beta", _v_beta(), False, False, False),
        ("super", _v_super(), True, True, True),
    ]
    for label, viewer, exp_vault_ep, exp_lp_crm, exp_sidecar_crm in cases:
        # Direct helper check
        orch_direct = cns_site._collect_orchestration_snapshot(repo, viewer=viewer)
        raw_direct = json.dumps(orch_direct)
        teams_direct = {t["name"]: t for t in orch_direct["teams"]}

        # Live GET /api/state check
        srv = cns_site.create_live_server(repo, port=0, viewer=viewer)
        try:
            st, body = _invoke_get(srv, "/api/state")
        finally:
            srv.server_close()
        assert st == 200, (label, st, body[:300])
        payload = json.loads(body)
        orch_api = payload["orchestration"]
        raw_api = json.dumps(orch_api)
        teams_api = {t["name"]: t for t in orch_api["teams"]}

        for src, raw, teams in (("direct", raw_direct, teams_direct), ("api_state", raw_api, teams_api)):
            # Dual-sidecar conflict MUST stay hidden from ALL viewers (including super).
            assert "secret_conflict_team" not in raw, (label, src, raw)
            assert "secret_conflict_card_team" not in raw, (label, src, raw)
            assert "EPIC_032_CONF" not in raw, (label, src, raw)

            # Sidecar-vault epic team visible ONLY to viewers with mount:vault.
            if exp_vault_ep:
                assert "secret_sidecar_vault_team" in teams, (label, src, teams)
                assert "EPIC_030_STI" in teams["secret_sidecar_vault_team"]["epics"], (label, src, teams)
            else:
                assert "secret_sidecar_vault_team" not in raw, (label, src, raw)
                assert "EPIC_030_STI" not in raw, (label, src, raw)

            # Card-level sidecar mount:vault + tags:[crm] stays mount:vault (NOT downgraded to local_private).
            if exp_sidecar_crm:
                assert "secret_card_sidecar_crm_team" in teams, (label, src, teams)
                assert "EPIC_031_PUB/P2-SIDECAR-CRM" in teams["secret_card_sidecar_crm_team"]["cards"], (
                    label,
                    src,
                    teams,
                )
            else:
                assert "secret_card_sidecar_crm_team" not in raw, (label, src, raw)
                assert "secret_card_sidecar_persona" not in raw, (label, src, raw)
                assert "P2-SIDECAR-CRM" not in raw, (label, src, raw)

            # Policy-only CRM card inside public epic narrows to local_private.
            if exp_lp_crm:
                assert "secret_lp_crm_team" in teams, (label, src, teams)
                assert "EPIC_031_PUB/P1-PUB-CRM" in teams["secret_lp_crm_team"]["cards"], (label, src, teams)
            else:
                assert "secret_lp_crm_team" not in raw, (label, src, raw)
                assert "P1-PUB-CRM" not in raw, (label, src, raw)

            # Public team always visible.
            assert "public_team" in teams, (label, src, teams)


def test_orchestration_snapshot_fails_closed_on_symlinked_epic_md_and_corrupt_sidecar(tmp_path: Path) -> None:
    repo = tmp_path / "sym_repo"
    target = tmp_path / "outside_epic.md"
    _write(
        target,
        "---\nid: EPIC_040_SYM\ntitle: Outside\nstatus: active\nteam: leaked_symlink_team\n---\n",
    )
    ep_dir = repo / "specs" / "EPIC_040_SYM"
    (ep_dir / "_cns").mkdir(parents=True, exist_ok=True)
    os.symlink(str(target), str(ep_dir / "_cns" / "EPIC.md"))
    orch = cns_site._collect_orchestration_snapshot(repo, viewer=_v_super())
    assert "leaked_symlink_team" not in json.dumps(orch)
    assert "EPIC_040_SYM" not in json.dumps(orch)

    # Corrupt sidecar JSON fails closed for non-local_private viewers.
    repo2 = tmp_path / "corrupt_repo"
    ep2 = repo2 / "specs" / "EPIC_041_PUB"
    _write(
        ep2 / "_cns" / "EPIC.md",
        "---\nid: EPIC_041_PUB\ntitle: Pub\nstatus: active\nteam: hidden_on_corrupt_team\n---\n",
    )
    _write(repo2 / ".cns-local" / "storage_scopes_default.json", "{not valid json")
    for viewer in (cs.ViewerContext.public_only(), _v_vault()):
        orch2 = cns_site._collect_orchestration_snapshot(repo2, viewer=viewer)
        assert "hidden_on_corrupt_team" not in json.dumps(orch2)
    orch2_cli = cns_site._collect_orchestration_snapshot(repo2, viewer=cs.ViewerContext.local_cli())
    assert "hidden_on_corrupt_team" in json.dumps(orch2_cli)


def _make_reflex_policy_repo(base: Path) -> Path:
    repo = base / "reflex_repo"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "privacy:\n"
            "  repo_posture: public\n"
            "  force_private_tags:\n"
            "    - crm\n"
            "streams:\n"
            "  - id: vault_stream\n"
            "    path: specs/EPIC_051_VSTREAM\n"
            "    visibility: mount:vault\n"
            "  - id: priv_stream\n"
            "    path: specs/EPIC_052_PSTREAM\n"
            "    visibility: private\n"
        ),
    )
    # 1. Public epic with policy-only CRM card, explicit is_private card, isolated mount:vault CRM card,
    #    sidecar mount:vault CRM card, and public control card.
    ep_pub = repo / "specs" / "EPIC_050_PUB"
    _write(
        ep_pub / "_cns" / "EPIC.md",
        "---\nid: EPIC_050_PUB\ntitle: Public Reflex Epic\nstatus: active\n---\n",
    )
    _write(
        ep_pub / "_cns" / "work" / "P1-CRM.md",
        (
            "---\n"
            "id: P1-CRM\n"
            "title: TOP_SECRET_CRM_DEAL_TITLE\n"
            "status: todo\n"
            "verify_status: failed\n"
            "tags: [crm]\n"
            "---\n"
        ),
    )
    _write(
        ep_pub / "_cns" / "work" / "P2-ISPRIV.md",
        (
            "---\n"
            "id: P2-ISPRIV\n"
            "title: TOP_SECRET_IS_PRIVATE_TITLE\n"
            "status: todo\n"
            "verify_status: failed\n"
            "is_private: true\n"
            "---\n"
        ),
    )
    _write(
        ep_pub / "_cns" / "work" / "P3-VAULT-CRM.md",
        (
            "---\n"
            "id: P3-VAULT-CRM\n"
            "title: VAULT_CRM_VISIBLE_TO_VAULT\n"
            "status: todo\n"
            "verify_status: failed\n"
            "visibility: mount:vault\n"
            "tags: [crm]\n"
            "---\n"
        ),
    )
    _write(
        ep_pub / "_cns" / "work" / "P4-SC-VAULT-CRM.md",
        (
            "---\n"
            "id: P4-SC-VAULT-CRM\n"
            "title: SIDECAR_VAULT_CRM_TITLE\n"
            "status: todo\n"
            "verify_status: failed\n"
            "tags: [crm]\n"
            "---\n"
        ),
    )
    _write(
        ep_pub / "_cns" / "work" / "P5-NORM.md",
        (
            "---\n"
            "id: P5-NORM\n"
            "title: PUBLIC_CONTROL_TITLE\n"
            "status: todo\n"
            "verify_status: failed\n"
            "---\n"
        ),
    )
    # 2. Stream-scoped mount:vault epic with CRM card.
    ep_vs = repo / "specs" / "EPIC_051_VSTREAM"
    _write(
        ep_vs / "_cns" / "EPIC.md",
        "---\nid: EPIC_051_VSTREAM\ntitle: Vault Stream Epic\nstatus: active\n---\n",
    )
    _write(
        ep_vs / "_cns" / "work" / "VS1-CRM.md",
        (
            "---\n"
            "id: VS1-CRM\n"
            "title: STREAM_VAULT_CRM_TITLE\n"
            "status: todo\n"
            "verify_status: failed\n"
            "tags: [crm]\n"
            "---\n"
        ),
    )
    # 3. Private stream epic with isolated mount:vault card -> _SCOPE_CONFLICT.
    ep_ps = repo / "specs" / "EPIC_052_PSTREAM"
    _write(
        ep_ps / "_cns" / "EPIC.md",
        "---\nid: EPIC_052_PSTREAM\ntitle: Private Stream Epic\nstatus: active\n---\n",
    )
    _write(
        ep_ps / "_cns" / "work" / "PS1-CONF.md",
        (
            "---\n"
            "id: PS1-CONF\n"
            "title: CONFLICT_STREAM_VAULT_TITLE\n"
            "status: todo\n"
            "verify_status: failed\n"
            "visibility: mount:vault\n"
            "---\n"
        ),
    )
    # 4. Isolated epic via EPIC.md visibility: mount:vault with CRM card.
    ep_iso = repo / "specs" / "EPIC_053_ISO"
    _write(
        ep_iso / "_cns" / "EPIC.md",
        "---\nid: EPIC_053_ISO\ntitle: Iso Vault Epic\nstatus: active\nvisibility: mount:vault\n---\n",
    )
    _write(
        ep_iso / "_cns" / "work" / "ISO1-CRM.md",
        (
            "---\n"
            "id: ISO1-CRM\n"
            "title: ISO_EP_VAULT_CRM_TITLE\n"
            "status: todo\n"
            "verify_status: failed\n"
            "tags: [crm]\n"
            "---\n"
        ),
    )
    # 5. Dual-sidecar conflict epic.
    ep_dc = repo / "specs" / "EPIC_054_DC"
    _write(
        ep_dc / "_cns" / "EPIC.md",
        "---\nid: EPIC_054_DC\ntitle: Dual Conflict Epic\nstatus: active\n---\n",
    )
    _write(
        ep_dc / "_cns" / "work" / "DC1-CONF.md",
        (
            "---\n"
            "id: DC1-CONF\n"
            "title: DUAL_SIDECAR_CONFLICT_TITLE\n"
            "status: todo\n"
            "verify_status: failed\n"
            "---\n"
        ),
    )
    _write(
        repo / ".cns-local" / "storage_scopes_default.json",
        json.dumps(
            {
                "specs/EPIC_050_PUB/_cns/work/P4-SC-VAULT-CRM.md": "mount:vault",
                "specs/EPIC_054_DC": "mount:alpha",
            }
        ),
    )
    _write(
        repo / ".eos-local" / "storage_scopes_default.json",
        json.dumps({"specs/EPIC_054_DC": "mount:beta"}),
    )
    return repo


def test_reflex_evaluate_and_status_enforce_policy_tags_isolated_vis_and_streams(tmp_path: Path) -> None:
    repo = _make_reflex_policy_repo(tmp_path)

    # Seed reflex_state.json card_hops to verify get_reflex_status redaction as well.
    _write(
        repo / ".cns-local" / "reflex_state.json",
        json.dumps(
            {
                "version": 1,
                "dedup_history": [],
                "card_hops": {
                    "EPIC_050_PUB/P1-CRM": 2,
                    "EPIC_050_PUB/P2-ISPRIV": 2,
                    "EPIC_050_PUB/P3-VAULT-CRM": 2,
                    "EPIC_050_PUB/P4-SC-VAULT-CRM": 2,
                    "EPIC_050_PUB/P5-NORM": 2,
                    "EPIC_051_VSTREAM/VS1-CRM": 2,
                    "EPIC_052_PSTREAM/PS1-CONF": 2,
                    "EPIC_053_ISO/ISO1-CRM": 2,
                    "EPIC_054_DC/DC1-CONF": 2,
                },
            }
        ),
    )

    pub_res = cns_reflex.evaluate_reflexes(repo, viewer=cs.ViewerContext.public_only())
    cli_res = cns_reflex.evaluate_reflexes(repo, viewer=cs.ViewerContext.local_cli())
    vault_res = cns_reflex.evaluate_reflexes(repo, viewer=_v_vault())
    super_res = cns_reflex.evaluate_reflexes(repo, viewer=_v_super())

    pub_ids = _event_card_ids(pub_res)
    cli_ids = _event_card_ids(cli_res)
    vault_ids = _event_card_ids(vault_res)
    super_ids = _event_card_ids(super_res)

    # Exact visibility sets: conflicts (PS1-CONF, DC1-CONF) visible to NO viewer.
    assert pub_ids == {"P5-NORM"}, pub_ids
    assert cli_ids == {"P1-CRM", "P2-ISPRIV", "P5-NORM"}, cli_ids
    assert vault_ids == {"P3-VAULT-CRM", "P4-SC-VAULT-CRM", "P5-NORM", "VS1-CRM", "ISO1-CRM"}, vault_ids
    assert super_ids == {
        "P1-CRM",
        "P2-ISPRIV",
        "P3-VAULT-CRM",
        "P4-SC-VAULT-CRM",
        "P5-NORM",
        "VS1-CRM",
        "ISO1-CRM",
    }, super_ids

    # Ensure zero secret title leakage to unauthorized viewers.
    pub_raw = json.dumps(pub_res)
    assert "TOP_SECRET_CRM_DEAL_TITLE" not in pub_raw
    assert "TOP_SECRET_IS_PRIVATE_TITLE" not in pub_raw
    assert "VAULT_CRM_VISIBLE_TO_VAULT" not in pub_raw
    assert "SIDECAR_VAULT_CRM_TITLE" not in pub_raw
    assert "STREAM_VAULT_CRM_TITLE" not in pub_raw
    assert "ISO_EP_VAULT_CRM_TITLE" not in pub_raw
    assert "CONFLICT_STREAM_VAULT_TITLE" not in pub_raw
    assert "DUAL_SIDECAR_CONFLICT_TITLE" not in pub_raw

    vault_raw = json.dumps(vault_res)
    assert "TOP_SECRET_CRM_DEAL_TITLE" not in vault_raw
    assert "TOP_SECRET_IS_PRIVATE_TITLE" not in vault_raw
    assert "CONFLICT_STREAM_VAULT_TITLE" not in vault_raw
    assert "DUAL_SIDECAR_CONFLICT_TITLE" not in vault_raw

    # get_reflex_status card_hops parity across all viewers.
    pub_hops = set(cns_reflex.get_reflex_status(repo, viewer=cs.ViewerContext.public_only()).get("card_hops") or {})
    cli_hops = set(cns_reflex.get_reflex_status(repo, viewer=cs.ViewerContext.local_cli()).get("card_hops") or {})
    vault_hops = set(cns_reflex.get_reflex_status(repo, viewer=_v_vault()).get("card_hops") or {})
    super_hops = set(cns_reflex.get_reflex_status(repo, viewer=_v_super()).get("card_hops") or {})

    assert pub_hops == {"card:EPIC_050_PUB/P5-NORM"}, pub_hops
    assert cli_hops == {
        "card:EPIC_050_PUB/P1-CRM",
        "card:EPIC_050_PUB/P2-ISPRIV",
        "card:EPIC_050_PUB/P5-NORM",
    }, cli_hops
    assert vault_hops == {
        "card:EPIC_050_PUB/P3-VAULT-CRM",
        "card:EPIC_050_PUB/P4-SC-VAULT-CRM",
        "card:EPIC_050_PUB/P5-NORM",
        "card:EPIC_051_VSTREAM/VS1-CRM",
        "card:EPIC_053_ISO/ISO1-CRM",
    }, vault_hops
    assert super_hops == {
        "card:EPIC_050_PUB/P1-CRM",
        "card:EPIC_050_PUB/P2-ISPRIV",
        "card:EPIC_050_PUB/P3-VAULT-CRM",
        "card:EPIC_050_PUB/P4-SC-VAULT-CRM",
        "card:EPIC_050_PUB/P5-NORM",
        "card:EPIC_051_VSTREAM/VS1-CRM",
        "card:EPIC_053_ISO/ISO1-CRM",
    }, super_hops


def test_reflex_root_default_scope_keeps_crm_in_vault_and_local_private_exempt(tmp_path: Path) -> None:
    repo = tmp_path / "root_def_repo"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        (
            "privacy:\n"
            "  repo_posture: public\n"
            "  force_private_tags:\n"
            "    - crm\n"
            "storage:\n"
            "  default_scope: mount:vault\n"
        ),
    )
    ep_pub = repo / "specs" / "EPIC_060_ROOT"
    _write(
        ep_pub / "_cns" / "EPIC.md",
        "---\nid: EPIC_060_ROOT\ntitle: Root Vault Epic\nstatus: active\n---\n",
    )
    _write(
        ep_pub / "_cns" / "work" / "R1-CRM.md",
        (
            "---\n"
            "id: R1-CRM\n"
            "title: ROOT_VAULT_CRM_TITLE\n"
            "status: todo\n"
            "verify_status: failed\n"
            "tags: [crm]\n"
            "---\n"
        ),
    )
    # Local private prefix MUST NOT be overridden by root storage.default_scope.
    ep_lp = repo / "internal" / "private" / "EPIC_061_LP"
    _write(
        ep_lp / "_cns" / "EPIC.md",
        "---\nid: EPIC_061_LP\ntitle: Local Private Epic\nstatus: active\nprivate: true\n---\n",
    )
    _write(
        ep_lp / "_cns" / "work" / "LP1.md",
        (
            "---\n"
            "id: LP1\n"
            "title: LOCAL_PRIVATE_TITLE\n"
            "status: todo\n"
            "verify_status: failed\n"
            "---\n"
        ),
    )

    policy = cns_privacy.load_privacy_policy(repo)
    cfg_streams = cns_privacy._load_all_configured_streams(repo)
    now_ts = time.time()

    def _collect_ids(viewer: cs.ViewerContext) -> set[str]:
        evs, _ = cns_reflex._collect_repo_events(
            repo,
            epic_dir=None,
            exclude_private=False,
            budget_band="green",
            stale_claim_seconds=3600,
            now_ts=now_ts,
            policy=policy,
            configured_streams=cfg_streams,
            viewer=viewer,
        )
        return {str(ev.get("card_id") or "") for ev in evs if ev.get("card_id")}

    pub_ids = _collect_ids(cs.ViewerContext.public_only())
    cli_ids = _collect_ids(cs.ViewerContext.local_cli())
    vault_ids = _collect_ids(_v_vault())
    super_ids = _collect_ids(_v_super())

    assert pub_ids == set(), pub_ids
    assert vault_ids == {"R1-CRM"}, vault_ids
    assert cli_ids == {"LP1"}, cli_ids
    assert super_ids == {"R1-CRM", "LP1"}, super_ids


def test_reflex_card_scope_helper_handles_conflict_and_deferred_policy(tmp_path: Path) -> None:
    repo = tmp_path / "helper_repo"
    _write(
        repo / "cns" / "cns_repo_config.yaml",
        "privacy:\n  repo_posture: public\n  force_private_tags:\n    - crm\n",
    )
    policy = {"force_private_tags": ["crm"]}
    c_crm = repo / "specs" / "EPIC_070" / "_cns" / "work" / "C1.md"
    _write(c_crm, "---\nid: C1\n---\n")

    ok, _rel, sc_pub = cns_reflex._card_rel_and_effective_scope(
        repo,
        {"_card_path": c_crm, "tags": ["crm"]},
        "public",
        {},
        policy=policy,
    )
    assert ok and sc_pub == "local_private", (ok, sc_pub)

    ok, _rel, sc_vault = cns_reflex._card_rel_and_effective_scope(
        repo,
        {"_card_path": c_crm, "tags": ["crm"], "visibility": "mount:vault"},
        "public",
        {},
        policy=policy,
    )
    assert ok and sc_vault == "mount:vault", (ok, sc_vault)

    ok, _rel, sc_conf = cns_reflex._card_rel_and_effective_scope(
        repo,
        {"_card_path": c_crm, "visibility": "mount:vault", "is_private": True},
        "public",
        {},
        policy=policy,
    )
    assert ok and sc_conf == _CONFLICT, (ok, sc_conf)
