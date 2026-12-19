"""Regression tests for Verifier Round-19 finding P1-R19-1 (cns_recall.py, cns_recall_shards.py)."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
for _p in (str(FW), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_recall  # noqa: E402
import cns_recall_shards  # noqa: E402
import cns_storage  # noqa: E402
from test_verifier_r12_v260_b import _make_r12_b_repo  # noqa: E402


def _recall_body_blob(payload: dict[str, Any]) -> str:
    return json.dumps({k: v for k, v in payload.items() if k != "query"})


def _write_sidecar(repo: Path, dotdir: str, mapping: dict[str, str]) -> Path:
    sc_dir = repo / dotdir
    sc_dir.mkdir(parents=True, exist_ok=True)
    sc_path = sc_dir / "storage_scopes_default.json"
    sc_path.write_text(json.dumps({"version": 1, "scopes": mapping}), encoding="utf-8")
    return sc_path


def test_p1_r19_1_decisions_strip_narrower_sections_no_vault_to_lp_leak(tmp_path: Path) -> None:
    """Mounted DECISIONS.md MUST stay at mount:vault with narrower ## D-* sections stripped."""
    repo = _make_r12_b_repo(tmp_path)
    mnt_ep = repo / "specs" / "EPIC_006_MNT"
    tok_vault = "VAULT_ONLY_DEC_SECRET_991"
    tok_priv = "PRIVATE_DEC_SECRET_992"
    tok_vb = "VAULT_B_DEC_SECRET_993"
    tok_flag = "FLAG_PRIV_DEC_SECRET_994"
    tok_malformed = "MALFORMED_PRIV_DEC_SECRET_995"

    dec_path = mnt_ep / "_cns" / "DECISIONS.md"
    dec_path.parent.mkdir(parents=True, exist_ok=True)
    dec_path.write_text(
        "# Decisions\n\n"
        f"## D-20261219-01 — Vault Only Decision\n"
        f"- **Date/Time (ET):** 2026-12-19 10:00 AM ET\n"
        f"- **Status:** accepted\n"
        f"- **Decision:** Keep {tok_vault} strictly in mount:vault.\n\n"
        f"## D-20261219-02 — Private Override\n"
        f"- **Date/Time (ET):** 2026-12-19 10:01 AM ET\n"
        f"- **Status:** accepted\n"
        f"- **Visibility:** private\n"
        f"- **Decision:** Guard {tok_priv} inside local_private only.\n\n"
        f"## D-20261219-03 — Cross Mount Override\n"
        f"- **Date/Time (ET):** 2026-12-19 10:02 AM ET\n"
        f"- **Status:** accepted\n"
        f"- **Scope ID:** `mount:vault_b`\n"
        f"- **Decision:** Guard {tok_vb} via meet to local_private.\n\n"
        f"## D-20261219-04 — Private Flag Override\n"
        f"- **Date/Time (ET):** 2026-12-19 10:03 AM ET\n"
        f"- **Status:** accepted\n"
        f"- **Private:** true\n"
        f"- **Decision:** Guard {tok_flag} via private flag.\n\n"
        f"## D-BAD-MALFORMED\n"
        f"- **Visibility:** private\n"
        f"- **Decision:** Guard {tok_malformed} even on malformed heading.\n",
        encoding="utf-8",
    )

    v_all = cns_storage.ViewerContext.create(
        visible={"public", "repo_private", "local_private", "mount:vault"}
    )
    v_lp_only = cns_storage.ViewerContext.create(
        visible={"public", "repo_private", "local_private"}
    )
    v_mnt = cns_storage.ViewerContext.create(visible={"public", "mount:vault"})

    # Trigger full index + shard sync with broad clearance.
    cns_recall.query_recall(repo, tok_vault, viewer=v_all, exclude_private=False, refresh=True)

    # local_private-only viewer (NO mount:vault) MUST NEVER see VAULT_ONLY_DEC_SECRET_991.
    lp_vault_res = cns_recall.query_recall(
        repo, tok_vault, viewer=v_lp_only, exclude_private=False, refresh=False
    )
    assert tok_vault not in _recall_body_blob(lp_vault_res)
    assert lp_vault_res["anchors"] == []

    # mount:vault viewer MUST see D-20261219-01 (both mounted blob and decision row)
    # and MUST NOT see any of the narrower sections.
    mnt_vault_res = cns_recall.query_recall(
        repo, tok_vault, viewer=v_mnt, exclude_private=False, refresh=False
    )
    assert tok_vault in _recall_body_blob(mnt_vault_res)
    mnt_ids = {a["doc_id"] for a in mnt_vault_res["anchors"]}
    assert any(d.startswith("ref:cns://git_plain/vault/") and d.endswith("/DECISIONS.md") for d in mnt_ids)
    assert "decision:EPIC_006_MNT/D-20261219-01" in mnt_ids

    for tok_secret in (tok_priv, tok_vb, tok_flag, tok_malformed):
        mnt_leak = cns_recall.query_recall(
            repo, tok_secret, viewer=v_mnt, exclude_private=False, refresh=False
        )
        assert tok_secret not in _recall_body_blob(mnt_leak)
        assert mnt_leak["anchors"] == []

    # Per-decision rows for narrower sections remain indexed individually in local_private
    # (never via the raw vault DECISIONS.md ref blob).
    for tok_lp, dec_id in (
        (tok_priv, "decision:EPIC_006_MNT/D-20261219-02"),
        (tok_vb, "decision:EPIC_006_MNT/D-20261219-03"),
    ):
        lp_ok = cns_recall.query_recall(
            repo, tok_lp, viewer=v_lp_only, exclude_private=False, refresh=False
        )
        assert tok_lp in _recall_body_blob(lp_ok)
        lp_ids = {a["doc_id"] for a in lp_ok["anchors"]}
        assert dec_id in lp_ids
        assert not any(d.startswith("ref:cns://git_plain/vault/") for d in lp_ids)


def test_p1_r19_1_decisions_second_sync_no_self_eviction_and_update_strips(tmp_path: Path) -> None:
    """Calling sync_mounts_to_recall_shards twice in a row MUST keep evicted == 0 and preserve hits."""
    repo = _make_r12_b_repo(tmp_path)
    mnt_ep = repo / "specs" / "EPIC_006_MNT"
    tok_keep = "SYNC2_KEEP_TOKEN_771"
    tok_priv = "SYNC2_PRIV_TOKEN_772"
    dec_path = mnt_ep / "_cns" / "DECISIONS.md"
    dec_path.parent.mkdir(parents=True, exist_ok=True)
    dec_path.write_text(
        "# Decisions\n\n"
        f"## D-20261219-01 — Kept Vault Decision\n"
        f"- **Date/Time (ET):** 2026-12-19 10:00 AM ET\n"
        f"- **Status:** accepted\n"
        f"- **Decision:** Preserve {tok_keep} across repeated syncs.\n\n"
        f"## D-20261219-02 — Stripped Private Decision\n"
        f"- **Date/Time (ET):** 2026-12-19 10:01 AM ET\n"
        f"- **Status:** accepted\n"
        f"- **Visibility:** private\n"
        f"- **Decision:** Omit {tok_priv} from mount:vault shard.\n",
        encoding="utf-8",
    )
    (mnt_ep / "006_NOTE.md").write_text(f"# Vault Note\n\n{tok_keep}\n", encoding="utf-8")

    reg = cns_storage.StoreRegistry.for_repo(repo)
    sub_reg = cns_storage.StoreRegistry(repo_root=repo)
    mreg = reg.get_mount("vault")
    sub_reg.register_mount(
        "vault",
        mreg.provider,
        root_path=mreg.root_path,
        default_scope=mreg.default_scope,
    )
    shard_provider = cns_recall.open_recall_shard_provider(repo)
    v_all = cns_storage.ViewerContext.create(
        visible={"public", "repo_private", "local_private", "mount:vault"}
    )
    try:
        s1 = cns_recall.sync_mounts_to_recall_shards(sub_reg, shard_provider, viewer=v_all)
        assert s1["total_evicted"] == 0
        q1 = cns_recall.query_recall_sharded(
            repo, tok_keep, viewer=v_all, exclude_private=False, provider=shard_provider
        )
        hits_1 = len(q1["results"])
        assert hits_1 >= 2
        assert all(h["scope_id"] == "mount:vault" for h in q1["results"])
        q1_priv = cns_recall.query_recall_sharded(
            repo, tok_priv, viewer=v_all, exclude_private=False, provider=shard_provider
        )
        assert q1_priv["results"] == []

        # Second sync MUST keep evicted == 0 and preserve identical hit count.
        s2 = cns_recall.sync_mounts_to_recall_shards(sub_reg, shard_provider, viewer=v_all)
        assert s2["total_evicted"] == 0
        q2 = cns_recall.query_recall_sharded(
            repo, tok_keep, viewer=v_all, exclude_private=False, provider=shard_provider
        )
        assert len(q2["results"]) == hits_1

        # Reclassifying D-20261219-01 to Visibility: private MUST strip it on next sync.
        dec_path.write_text(
            "# Decisions\n\n"
            f"## D-20261219-01 — Now Private Decision\n"
            f"- **Date/Time (ET):** 2026-12-19 10:00 AM ET\n"
            f"- **Status:** accepted\n"
            f"- **Visibility:** private\n"
            f"- **Decision:** Preserve {tok_keep} across repeated syncs.\n",
            encoding="utf-8",
        )
        s3 = cns_recall.sync_mounts_to_recall_shards(sub_reg, shard_provider, viewer=v_all)
        assert s3["total_updated"] >= 1
        q3 = cns_recall.query_recall_sharded(
            repo, tok_keep, viewer=v_all, exclude_private=False, provider=shard_provider
        )
        doc_ids_3 = {h["doc_id"] for h in q3["results"]}
        assert not any(d.endswith("/DECISIONS.md") for d in doc_ids_3)
        assert any(d.endswith("/006_NOTE.md") for d in doc_ids_3)
    finally:
        shard_provider.close_all()


@pytest.mark.parametrize(
    ("list_scope", "read_scope"),
    [
        ("mount:vault", "local_private"),
        ("local_private", "mount:vault"),
    ],
)
def test_p1_r19_1_ingest_cross_bucket_redirect_never_self_evicts(
    tmp_path: Path,
    list_scope: str,
    read_scope: str,
) -> None:
    """When list_refs reports one scope and read redirects to another, sync #2 MUST NOT self-evict."""

    class _DesyncStore:
        mount_id = "desync"

        def __init__(self) -> None:
            self._ref = cns_storage.ObjRef(
                backend="fake",
                mount="desync",
                logical_key="note.md",
            )
            self._body = b"# Redirected\n\nDESYNC_REDIRECT_SENTINEL_881\n"
            self._hash = "h" * 64
            self._ver = "v1"

        def capabilities(self) -> cns_storage.StoreCapabilities:
            return cns_storage.StoreCapabilities(backend_id="fake", supports_cas=False)

        def list_refs(
            self,
            prefix: str = "",
            *,
            viewer: cns_storage.ViewerContext,
            recursive: bool = True,
        ) -> list[cns_storage.ArtifactEntry]:
            return [
                cns_storage.ArtifactEntry(
                    ref=self._ref,
                    scope_id=list_scope,
                    content_hash=self._hash,
                    version_token=self._ver,
                    size_bytes=len(self._body),
                    bucket="active",
                    is_binary=False,
                )
            ]

        def read(
            self,
            ref: cns_storage.ObjRef,
            *,
            viewer: cns_storage.ViewerContext,
        ) -> cns_storage.Readable:
            return cns_storage.Readable(
                ref=ref,
                content=self._body,
                meta=cns_storage.ArtifactMeta(ref=ref, size_bytes=len(self._body), scope_id=read_scope),
                version_token=self._ver,
                content_hash=self._hash,
                scope_id=read_scope,
            )

    fake_repo = tmp_path / "fake_repo"
    fake_repo.mkdir(parents=True, exist_ok=True)
    provider = cns_recall_shards.SqliteRecallShardProvider(
        fake_repo,
        unlocked_scopes=("public", "repo_private", "local_private", "mount:vault"),
    )
    viewer = cns_storage.ViewerContext.create(
        visible={"public", "repo_private", "local_private", "mount:vault"}
    )
    store = _DesyncStore()
    try:
        r1 = cns_recall_shards.ingest_store_into_shards(store, provider, viewer=viewer)
        assert r1["ingested"] == 1
        assert r1["evicted"] == 0
        h1 = cns_recall_shards.query_visible_shards(provider, viewer, "DESYNC_REDIRECT_SENTINEL_881")
        assert len(h1["results"]) == 1
        assert h1["results"][0]["scope_id"] == read_scope

        r2 = cns_recall_shards.ingest_store_into_shards(store, provider, viewer=viewer)
        assert r2["evicted"] == 0
        assert r2["skipped_unchanged"] == 1
        h2 = cns_recall_shards.query_visible_shards(provider, viewer, "DESYNC_REDIRECT_SENTINEL_881")
        assert len(h2["results"]) == 1
        assert h2["results"][0]["scope_id"] == read_scope
    finally:
        provider.close_all()


def test_p1_r19_1_sidecar_wrapper_list_refs_matches_read_and_filters_invisible(tmp_path: Path) -> None:
    """_SidecarNarrowingStoreWrapper.list_refs MUST emit the same narrowed scope as read and omit locked entries."""
    repo = _make_r12_b_repo(tmp_path)
    reg = cns_storage.StoreRegistry.for_repo(repo)
    default_prov = reg.get_provider(cns_storage.DEFAULT_MOUNT)
    wrapper = cns_recall._SidecarNarrowingStoreWrapper(
        default_prov,
        repo_root=repo,
        mount_root_path=None,
        scope_map={"specs/EPIC_001_PUB/001_000_PUB_SPEC.md": "local_private"},
        sidecar_ok=True,
        scope_floor="public",
    )
    (repo / "specs" / "EPIC_001_PUB" / "001_000_PUB_SPEC.md").write_text("# Spec\n\nBody.\n", encoding="utf-8")

    v_pub = cns_storage.ViewerContext.public_only()
    pub_keys = {e.ref.logical_key for e in wrapper.list_refs("specs/EPIC_001_PUB", viewer=v_pub)}
    assert "specs/EPIC_001_PUB/001_000_PUB_SPEC.md" not in pub_keys

    v_lp = cns_storage.ViewerContext.create(visible={"public", "local_private"})
    lp_entries = {e.ref.logical_key: e for e in wrapper.list_refs("specs/EPIC_001_PUB", viewer=v_lp)}
    ent = lp_entries["specs/EPIC_001_PUB/001_000_PUB_SPEC.md"]
    rd = wrapper.read(ent.ref, viewer=v_lp)
    assert ent.scope_id == "local_private"
    assert rd.scope_id == "local_private"


def test_p1_r19_1_sidecar_scope_for_epic_includes_bare_epic_md(tmp_path: Path) -> None:
    """_sidecar_scope_for_epic MUST match <ep_rel>/EPIC.md and root EPIC.md."""
    smap = {
        "specs/EPIC_001_PUB/EPIC.md": "local_private",
        "EPIC.md": "repo_private",
    }
    assert cns_recall._sidecar_scope_for_epic("specs/EPIC_001_PUB", smap) == "local_private"
    assert cns_recall._sidecar_scope_for_epic("", smap) == "repo_private"

    repo = _make_r12_b_repo(tmp_path)
    pub_spec = repo / "specs" / "EPIC_001_PUB" / "001_000_PUB_SPEC.md"
    spec_sentinel = "BARE_EPIC_MD_SIDECAR_SECRET_996"
    pub_spec.write_text(f"# Public Spec\n\n{spec_sentinel}\n", encoding="utf-8")

    # Pre-build recall and card indexes before applying bare <ep_rel>/EPIC.md sidecar.
    cns_recall.build_or_refresh_recall_index(repo)
    assert spec_sentinel in _recall_body_blob(
        cns_recall.query_recall(repo, spec_sentinel, viewer=cns_storage.ViewerContext.public_only(), refresh=False)
    )
    ep_before = cns_recall.list_epics_index(repo, viewer=cns_storage.ViewerContext.public_only(), refresh=True)
    assert "EPIC_001_PUB" in {e["epic_id"] for e in ep_before["epics"]}

    _write_sidecar(repo, ".cns-local", {"specs/EPIC_001_PUB/EPIC.md": "local_private"})
    v_pub = cns_storage.ViewerContext.public_only()
    v_lp = cns_storage.ViewerContext.create(visible={"public", "local_private"})

    for refresh_flag in (False, True):
        pub_q = cns_recall.query_recall(repo, spec_sentinel, viewer=v_pub, refresh=refresh_flag)
        assert spec_sentinel not in _recall_body_blob(pub_q)
        assert pub_q["anchors"] == []

        ep_pub = cns_recall.list_epics_index(repo, viewer=v_pub, refresh=refresh_flag)
        assert "EPIC_001_PUB" not in {e["epic_id"] for e in ep_pub["epics"]}

        ep_lp = cns_recall.list_epics_index(repo, viewer=v_lp, exclude_private=False, refresh=refresh_flag)
        by_id = {e["epic_id"]: e for e in ep_lp["epics"]}
        assert "EPIC_001_PUB" in by_id
        assert by_id["EPIC_001_PUB"]["scope_id"] == "local_private"

    lp_q = cns_recall.query_recall(repo, spec_sentinel, viewer=v_lp, exclude_private=False, refresh=False)
    assert spec_sentinel in _recall_body_blob(lp_q)
    assert any(
        a["doc_id"] == "spec:specs/EPIC_001_PUB/001_000_PUB_SPEC.md" and a["scope_id"] == "local_private"
        for a in lp_q["anchors"]
    )
