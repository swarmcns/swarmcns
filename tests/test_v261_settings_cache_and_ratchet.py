"""Tests for SwarmCNS v2.6.1 stat-keyed streams settings cache and front-door jargon ratchet."""

from __future__ import annotations

import concurrent.futures
import os
import sys
import time
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
SCRIPTS = ROOT / "scripts"

if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import check_cns_invariants as invariants  # noqa: E402
import cns_board  # noqa: E402
import cns_config  # noqa: E402
import cns_site  # noqa: E402
import epic as epic_mod  # noqa: E402
import streams  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    fake_home = tmp_path / "isolated_home"
    fake_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(fake_home / ".cns"))
    monkeypatch.setattr(cns_config, "_CONFIG", None)
    cns_board.clear_caches()
    epic_mod.clear_path_caches()
    streams.clear_caches()
    cns_site.clear_streams_settings_cache()
    yield fake_home
    cns_site.clear_streams_settings_cache()


def _make_repo_and_ctx(tmp_path: Path, *, exclude_private: bool = False) -> tuple[Path, Any]:
    repo = tmp_path / "repo"
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / ".cns-local").mkdir(parents=True, exist_ok=True)
    (repo / "specs" / "EPIC_001_APP" / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (repo / "specs" / "EPIC_001_APP" / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_001_APP\ntitle: App\nstatus: active\n---\n\n# App\n",
        encoding="utf-8",
    )
    shared_cfg = repo / "cns" / "cns_repo_config.yaml"
    shared_cfg.write_text(
        yaml.safe_dump(
            {
                "repo_id": "demo-repo",
                "streams": [
                    {
                        "id": "epics",
                        "title": "Epics",
                        "kind": "epics_dir",
                        "path": "specs",
                        "stream_kind": "delivery_epic",
                        "card_id_prefix": "APP",
                    }
                ],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    local_cfg = repo / ".cns-local" / "cns_local_streams.yaml"
    local_cfg.write_text(
        yaml.safe_dump(
            {
                "streams": [
                    {
                        "id": "founder-notes",
                        "title": "Founder Notes",
                        "kind": "epic_stream",
                        "path": ".cns-local/streams/founder-notes",
                        "private": True,
                        "custom": True,
                    }
                ]
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    ctx = cns_site._RepoContext(
        repo_id="demo-repo",
        raw_repo_id="demo-repo",
        repo_name="demo-repo",
        repo_root=repo,
        config_path=shared_cfg,
        extra_streams_path=None,
        exclude_private=exclude_private,
        requested_writable=True,
        forced_readonly=False,
        trust_status="trusted",
        trust_warnings=[],
        csrf_token="test-csrf",
        cache_ttl_seconds=60.0,
        epic_mod=epic_mod,
        is_multi_repo=False,
    )
    return repo, ctx


def _stream_ids(payload: dict[str, Any]) -> set[str]:
    return {str(s["id"]) for s in payload.get("streams") or [] if isinstance(s, dict) and s.get("id")}


def test_streams_settings_cache_hit_skips_recomputation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _repo, ctx = _make_repo_and_ctx(tmp_path)
    counts = {"snap": 0, "scfg": 0, "settings": 0, "lock": 0}

    orig_snap = ctx.get_snapshot
    orig_scfg = cns_config.load_streams_config
    orig_settings = cns_config.load_all_stream_settings
    orig_lock = cns_site._read_master_skeptic_lock_state

    def spy_snap(*args: Any, **kwargs: Any) -> dict[str, Any]:
        counts["snap"] += 1
        return orig_snap(*args, **kwargs)

    def spy_scfg(*args: Any, **kwargs: Any) -> dict[str, Any]:
        counts["scfg"] += 1
        return orig_scfg(*args, **kwargs)

    def spy_settings(*args: Any, **kwargs: Any) -> dict[str, Any]:
        counts["settings"] += 1
        return orig_settings(*args, **kwargs)

    def spy_lock(*args: Any, **kwargs: Any) -> dict[str, Any]:
        counts["lock"] += 1
        return orig_lock(*args, **kwargs)

    monkeypatch.setattr(ctx, "get_snapshot", spy_snap)
    monkeypatch.setattr(cns_config, "load_streams_config", spy_scfg)
    monkeypatch.setattr(cns_config, "load_all_stream_settings", spy_settings)
    monkeypatch.setattr(cns_site, "_read_master_skeptic_lock_state", spy_lock)

    first = cns_site._collect_streams_settings_payload(ctx)
    assert first["ok"] is True
    assert counts["snap"] == 1
    assert counts["scfg"] >= 1
    assert counts["settings"] == 1
    assert counts["lock"] == 1

    before_second = dict(counts)
    second = cns_site._collect_streams_settings_payload(ctx)
    assert second == first
    assert counts == before_second


def test_streams_settings_cache_mutation_isolation(tmp_path: Path) -> None:
    _repo, ctx = _make_repo_and_ctx(tmp_path)

    first = cns_site._collect_streams_settings_payload(ctx)
    orig_count = len(first["streams"])
    # Mutate miss return value deeply
    first["ok"] = False
    first["streams"][0]["title"] = "MUTATED"
    first["streams"].append({"id": "injected"})

    second = cns_site._collect_streams_settings_payload(ctx)
    assert second["ok"] is True
    assert len(second["streams"]) == orig_count
    assert second["streams"][0]["title"] != "MUTATED"
    assert "injected" not in _stream_ids(second)

    # Mutate hit return value deeply
    second["streams"][0]["color"] = "#000000"
    second["streams"].clear()

    third = cns_site._collect_streams_settings_payload(ctx)
    assert len(third["streams"]) == orig_count
    assert third["streams"][0]["color"] != "#000000"


def test_streams_settings_cache_viewer_isolation(tmp_path: Path) -> None:
    _repo, ctx = _make_repo_and_ctx(tmp_path, exclude_private=False)
    public_viewer = streams._resolve_viewer_context(
        requested_scopes={"public"},
        is_static_export=True,
    )
    local_viewer = ctx.viewer

    # Warm local viewer first, then query public viewer
    local_payload = cns_site._collect_streams_settings_payload(ctx, viewer=local_viewer)
    assert "founder-notes" in _stream_ids(local_payload)
    assert local_payload["exclude_private"] is False

    pub_payload = cns_site._collect_streams_settings_payload(ctx, viewer=public_viewer)
    assert "founder-notes" not in _stream_ids(pub_payload)
    assert "epics" in _stream_ids(pub_payload)
    assert pub_payload["exclude_private"] is True

    # Reverse order from cold cache: public first, then local
    cns_site.clear_streams_settings_cache()
    pub_cold = cns_site._collect_streams_settings_payload(ctx, viewer=public_viewer)
    assert "founder-notes" not in _stream_ids(pub_cold)
    local_cold = cns_site._collect_streams_settings_payload(ctx, viewer=local_viewer)
    assert "founder-notes" in _stream_ids(local_cold)


def test_streams_settings_cache_invalidation_on_config_edit_and_save(tmp_path: Path) -> None:
    repo, ctx = _make_repo_and_ctx(tmp_path)
    shared_cfg = repo / "cns" / "cns_repo_config.yaml"
    local_cfg = repo / ".cns-local" / "cns_local_streams.yaml"

    initial = cns_site._collect_streams_settings_payload(ctx)
    epics_rec = next(s for s in initial["streams"] if s["id"] == "epics")
    assert epics_rec["card_id_prefix"] == "APP"

    # 1. Direct shared config edit invalidates via config_lstat_sig
    doc = yaml.safe_load(shared_cfg.read_text(encoding="utf-8"))
    doc["streams"][0]["card_id_prefix"] = "CORE"
    shared_cfg.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    st = os.stat(shared_cfg)
    os.utime(shared_cfg, ns=(st.st_atime_ns, st.st_mtime_ns + 10_000_000))

    after_shared_edit = cns_site._collect_streams_settings_payload(ctx)
    assert next(s for s in after_shared_edit["streams"] if s["id"] == "epics")["card_id_prefix"] == "CORE"

    # 2. Direct local streams config edit invalidates via local_streams_lstat_sig
    ldoc = yaml.safe_load(local_cfg.read_text(encoding="utf-8"))
    ldoc["streams"].append(
        {
            "id": "scratch-priv",
            "title": "Scratch Private",
            "kind": "epic_stream",
            "path": ".cns-local/streams/scratch-priv",
            "private": True,
            "custom": True,
        }
    )
    local_cfg.write_text(yaml.safe_dump(ldoc, sort_keys=False), encoding="utf-8")
    lst = os.stat(local_cfg)
    os.utime(local_cfg, ns=(lst.st_atime_ns, lst.st_mtime_ns + 10_000_000))

    after_local_edit = cns_site._collect_streams_settings_payload(ctx)
    assert "scratch-priv" in _stream_ids(after_local_edit)

    # 3. Master policy file creation invalidates via master_policy_lstat_sig
    mp_path = cns_config.master_policy_path()
    mp_path.parent.mkdir(parents=True, exist_ok=True)
    mp_path.write_text(
        yaml.safe_dump(
            {
                "skeptic": {
                    "auto_on_done": True,
                    "scope": "all",
                    "lock_even_for_human": True,
                }
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    after_mp = cns_site._collect_streams_settings_payload(ctx)
    assert after_mp["global_auto_on_done"] is True
    assert after_mp["skeptic_scope"] == "all"

    # 4. _save_streams_settings_request invalidates and returns updated settings
    status, resp = cns_site._save_streams_settings_request(
        ctx,
        {"stream_id": "epics", "updates": {"card_id_prefix": "ZAP", "auto_dispatch": False}},
    )
    assert status == 200
    assert resp["ok"] is True
    resp_epics = next(s for s in resp["streams_settings"]["streams"] if s["id"] == "epics")
    assert resp_epics["card_id_prefix"] == "ZAP"
    assert resp_epics["auto_dispatch"] is False

    refetched = cns_site._collect_streams_settings_payload(ctx)
    ref_epics = next(s for s in refetched["streams"] if s["id"] == "epics")
    assert ref_epics["card_id_prefix"] == "ZAP"
    assert ref_epics["auto_dispatch"] is False


def test_streams_settings_cache_ttl_and_clear_helpers(tmp_path: Path) -> None:
    _repo, ctx = _make_repo_and_ctx(tmp_path)
    ctx.cache_ttl_seconds = 0.05

    cns_site._collect_streams_settings_payload(ctx)
    assert len(cns_site._STREAMS_SETTINGS_CACHE) == 1

    # Manual invalidate_cache clears repo entries immediately
    ctx.invalidate_cache()
    assert len(cns_site._STREAMS_SETTINGS_CACHE) == 0

    # Rebuild and wait past TTL: cache sig becomes None, entry replaced
    cns_site._collect_streams_settings_payload(ctx)
    old_keys = set(cns_site._STREAMS_SETTINGS_CACHE.keys())
    time.sleep(0.08)
    cns_site._collect_streams_settings_payload(ctx)
    new_keys = set(cns_site._STREAMS_SETTINGS_CACHE.keys())
    assert new_keys != old_keys

    # Global clear wipes everything
    cns_site.clear_streams_settings_cache()
    assert len(cns_site._STREAMS_SETTINGS_CACHE) == 0


def test_streams_settings_cache_concurrent_access(tmp_path: Path) -> None:
    _repo, ctx = _make_repo_and_ctx(tmp_path)
    pub_viewer = streams._resolve_viewer_context(requested_scopes={"public"}, is_static_export=True)

    def _call(use_pub: bool) -> bool:
        p = cns_site._collect_streams_settings_payload(ctx, viewer=pub_viewer if use_pub else ctx.viewer)
        has_priv = "founder-notes" in _stream_ids(p)
        p["streams"].append({"id": "mutated"})
        return has_priv

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(_call, [i % 2 == 0 for i in range(18)]))

    for i, has_priv in enumerate(results):
        expected_priv = i % 2 != 0
        assert has_priv is expected_priv


def test_frontdoor_hygiene_clean_and_exemptions(tmp_path: Path) -> None:
    (tmp_path / "docs" / "i18n").mkdir(parents=True)
    (tmp_path / "README.md").write_text(
        "\n".join(
            [
                "# SwarmCNS",
                "Try the starter example EPIC_001_APP or EPIC_000_CNS or EPIC_001_DEM.",
                "Also allowed: EPIC_001_LAB and EPIC_001_LEN and EPIC_000_EOS.",
                "Inline code `Wave-2` and ``Bucket 3 ` 19-Module Parity`` are skipped.",
                "```bash",
                "# Wave-2 Bucket-3 19-Module Parity EPIC_055_SUB IDE-12",
                "cns wave status",
                "```",
                "~~~text",
                "Wave 1 inside tilde fence is skipped too.",
                "~~~",
            ]
        ),
        encoding="utf-8",
    )
    (tmp_path / "QUICKSTART.md").write_text(
        "# Quickstart\nRun `EPIC_001_APP` with clean prose about waves and buckets.\n",
        encoding="utf-8",
    )
    (tmp_path / "docs" / "i18n" / "README.es.md").write_text(
        "# SwarmCNS\nEjemplo limpio con EPIC_001_APP.\n",
        encoding="utf-8",
    )
    (tmp_path / "docs" / "i18n" / "QUICKSTART.es.md").write_text(
        "# Inicio rapido\nEjemplo limpio.\n",
        encoding="utf-8",
    )

    errors: list[str] = []
    invariants.check_frontdoor_external_hygiene(errors, repo_root=tmp_path)
    assert errors == []


@pytest.mark.parametrize(
    ("bad_token", "expected_label"),
    [
        ("Wave-2", "internal wave label"),
        ("Wave 1", "internal wave label"),
        ("wave 3", "internal wave label"),
        ("Bucket 3", "internal bucket label"),
        ("Bucket-3", "internal bucket label"),
        ("19-Module Parity", "internal module parity label"),
        ("5-module parity", "internal module parity label"),
        ("EPIC_055_SUB", "internal epic ID"),
        ("IDE-12", "internal idea ID"),
    ],
)
def test_frontdoor_hygiene_rejects_internal_jargon(
    tmp_path: Path,
    bad_token: str,
    expected_label: str,
) -> None:
    (tmp_path / "README.md").write_text(
        f"# SwarmCNS\n\nLeaked term: {bad_token} in public prose.\n",
        encoding="utf-8",
    )
    errors: list[str] = []
    invariants.check_frontdoor_external_hygiene(errors, repo_root=tmp_path)
    assert len(errors) == 1
    assert expected_label in errors[0]
    assert bad_token in errors[0]
    assert "README.md:3" in errors[0]


def test_frontdoor_hygiene_scans_i18n_and_resumes_after_fence(tmp_path: Path) -> None:
    (tmp_path / "docs" / "i18n").mkdir(parents=True)
    (tmp_path / "README.md").write_text(
        "\n".join(
            [
                "````markdown",
                "```",
                "Wave-2 nested inside 4-backtick fence stays ignored",
                "```",
                "````",
                "After fence closes, Wave-2 is caught.",
            ]
        ),
        encoding="utf-8",
    )
    (tmp_path / "docs" / "i18n" / "README.de.md").write_text(
        "# SwarmCNS\nHier leckt Bucket-3 in der Uebersetzung.\n",
        encoding="utf-8",
    )
    (tmp_path / "docs" / "i18n" / "QUICKSTART.fr.md").write_text(
        "# Demarrage\nFuite EPIC_055_SUB et IDE-42.\n",
        encoding="utf-8",
    )

    errors: list[str] = []
    invariants.check_frontdoor_external_hygiene(errors, repo_root=tmp_path)
    assert len(errors) == 4
    joined = "\n".join(errors)
    assert "README.md:6" in joined
    assert "docs/i18n/README.de.md:2" in joined
    assert "docs/i18n/QUICKSTART.fr.md:2" in joined
    assert "EPIC_055_SUB" in joined
    assert "IDE-42" in joined


def test_frontdoor_hygiene_commonmark_61_unmatched_backtick_does_not_swallow_prose(
    tmp_path: Path,
) -> None:
    (tmp_path / "README.md").write_text(
        "\n".join(
            [
                "# SwarmCNS",
                "Unmatched ` before Wave-2 and ``code`` stays caught.",
                "Unmatched `` before Bucket-3 and `code` stays caught.",
                "Safe ``Bucket 3 ` 19-Module Parity`` span stays skipped.",
                "Safe ``Wave-2 ``` inside double-backtick span`` stays skipped.",
                "Single ` then ``code`` then Wave-2 trailing.",
            ]
        ),
        encoding="utf-8",
    )
    errors: list[str] = []
    invariants.check_frontdoor_external_hygiene(errors, repo_root=tmp_path)
    joined = "\n".join(errors)
    assert len(errors) == 3
    assert "README.md:2" in joined
    assert "Wave-2" in joined
    assert "README.md:3" in joined
    assert "Bucket-3" in joined
    assert "README.md:6" in joined
    assert "README.md:4" not in joined
    assert "README.md:5" not in joined


def test_frontdoor_hygiene_commonmark_45_backtick_info_string_not_fence(
    tmp_path: Path,
) -> None:
    (tmp_path / "README.md").write_text(
        "\n".join(
            [
                "# SwarmCNS",
                "```cmd``` Wave-2",
                "Line after inline triple-backtick still catches Bucket-3.",
                "```bash `nope` Wave-2",
                "Line after bad info string still catches IDE-99.",
                "```bash",
                "Wave-2 inside real fence stays ignored.",
                "```",
            ]
        ),
        encoding="utf-8",
    )
    errors: list[str] = []
    invariants.check_frontdoor_external_hygiene(errors, repo_root=tmp_path)
    joined = "\n".join(errors)
    assert len(errors) == 4
    assert "README.md:2" in joined
    assert "README.md:3" in joined
    assert "README.md:4" in joined
    assert "README.md:5" in joined
    assert "README.md:7" not in joined
