"""Core Hub Wave 1 Storage SPI integration tests (S2-04, EPIC_055_SUB).

Verifies ``epic.py``, ``streams.py``, ``cns_card_lifecycle.py``, and
``cns_doctor.py`` across ``git_plain``, ``companion_git``, and ``sqlite_local``
with strict fail-closed 3-state ``ReadResult`` handling (zero ``""`` coercion)
and zero-overhead default ``git_plain`` behavior.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_card_lifecycle  # noqa: E402
import cns_doctor  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_companion_git  # noqa: E402
import cns_storage_git  # noqa: E402
import cns_storage_sqlite  # noqa: E402
import epic  # noqa: E402
import streams  # noqa: E402


CARD_TEMPLATE = """---
id: {cid}
title: "{title}"
stage: S1
lane: null
gate: G1
status: todo
owner: null
depends_on: []
decisions: []
spec: []
evidence: []
created: "2026-12-18"
updated: "2026-12-18"
---

# {cid} — {title}

## Scope

Test card scope for {cid}.

## Acceptance

Acceptance criteria for {cid}.

## History

- 2026-12-18 12:00 ET — created (todo).
"""

PRIVATE_CARD_TEMPLATE = """---
id: {cid}
title: "{title}"
stage: S1
lane: null
gate: G1
status: todo
visibility: private
owner: null
depends_on: []
decisions: []
spec: []
evidence: []
created: "2026-12-18"
updated: "2026-12-18"
---

# {cid} — {title}

## Scope

Private card scope for {cid}.

## History

- 2026-12-18 12:00 ET — created (todo).
"""

DECISIONS_TEMPLATE = """# Decisions

## D-20261218-01 — Adopt multi-backend SPI

- **Date/Time (ET):** 2026-12-18 12:00 ET
- **By:** owner
- **Decision:** Route Wave 1 core hubs through ArtifactStoreProvider.
- **Verbatim:** Route Wave 1 core hubs through ArtifactStoreProvider.
- **Rationale:** Zero-overhead parity across git_plain, companion_git, and sqlite_local.
"""


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Tester"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "tester@example.com"], check=True)
    (repo / ".gitignore").write_text(
        ".cns-local/\n.cns-board/\n.cns-site/\n.cns-chat/\n"
        ".eos-local/\n.eos-board/\n.eos-site/\n.eos-chat/\n"
        "internal/private/\n",
        encoding="utf-8",
    )


def _seed_git_epic(repo: Path, epic_id: str = "EPIC_001_TST", *, private: bool = False) -> Path:
    ep_root = repo / "specs" / epic_id
    work_dir = ep_root / "_cns" / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    vis = "private" if private else "public"
    (ep_root / "_cns" / "EPIC.md").write_text(
        f"---\nid: {epic_id}\ntitle: \"Test Epic\"\nvisibility: {vis}\nstatus: active\n---\n\n# {epic_id}\n",
        encoding="utf-8",
    )
    (ep_root / "_cns" / "DECISIONS.md").write_text(DECISIONS_TEMPLATE, encoding="utf-8")
    (ep_root / "_cns" / "STATE.md").write_text(
        "# State\n\nLast checkpoint: **2026-12-18 12:00 ET**\n", encoding="utf-8"
    )
    card_tpl = PRIVATE_CARD_TEMPLATE if private else CARD_TEMPLATE
    (work_dir / "S1-01.md").write_text(card_tpl.format(cid="S1-01", title="First card"), encoding="utf-8")
    (work_dir / "S1-02.md").write_text(card_tpl.format(cid="S1-02", title="Second card"), encoding="utf-8")
    (ep_root / "001_000_TST_MASTER.md").write_text("# Master Spec\n\nDetails for master spec.\n", encoding="utf-8")
    return ep_root


class _RedactingStoreProxy:
    """Minimal ArtifactStoreProvider wrapper returning ``Redacted`` for targeted logical keys."""

    def __init__(self, inner: Any, redacted_keys: dict[str, dict[str, Any]]) -> None:
        self._inner = inner
        self._redacted_keys = redacted_keys

    def capabilities(self) -> Any:
        return self._inner.capabilities()

    @property
    def mount_id(self) -> str:
        return str(getattr(self._inner, "mount_id", "default"))

    @property
    def repo_root(self) -> Path | None:
        return getattr(self._inner, "repo_root", None)

    @property
    def mount_root(self) -> Path | None:
        return getattr(self._inner, "mount_root", None)

    def read(self, ref: cns_storage.ObjRef, *, viewer: cns_storage.ViewerContext, max_bytes: int | None = None) -> Any:
        if ref.logical_key in self._redacted_keys:
            return cns_storage.Redacted(
                ref=ref,
                scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
                summary_meta=self._redacted_keys[ref.logical_key],
                reason="redacted_for_viewer",
            )
        return self._inner.read(ref, viewer=viewer, max_bytes=max_bytes)

    def list_refs(self, prefix: Any, *, viewer: cns_storage.ViewerContext, recursive: bool = True) -> list[Any]:
        return self._inner.list_refs(prefix, viewer=viewer, recursive=recursive)

    def transition_bucket(self, *args: Any, **kwargs: Any) -> Any:
        return self._inner.transition_bucket(*args, **kwargs)


# ---------------------------------------------------------------------------
# 1. epic.py — Card dataclass, multi-backend reads, fail-closed 3-state reads
# ---------------------------------------------------------------------------


def test_card_dataclass_supports_objref_and_read_state() -> None:
    ref = cns_storage.ObjRef.local("specs/EPIC_001/_cns/work/S1-09.md", backend="sqlite_local", mount="m1")
    card = epic.Card(path=None, meta={}, body="", error="artifact locked", ref=ref, read_state="locked")
    assert card.path is None
    assert card.ref == ref
    assert card.read_state == "locked"
    assert card.id == "S1-09"


@pytest.mark.parametrize("backend", ["git_plain", "companion_git", "sqlite_local"])
def test_epic_reads_across_all_three_backends(tmp_path: Path, backend: str) -> None:
    local_viewer = cns_storage.ViewerContext.local_cli()
    public_viewer = cns_storage.ViewerContext.public_only()

    if backend == "git_plain":
        repo = tmp_path / "primary_gp"
        _init_git_repo(repo)
        ep_root = _seed_git_epic(repo)
        ep_obj = epic.Epic(ep_root)
        store = cns_storage_git.get_git_plain_store(repo)
        priv_card_path = ep_root / "_cns" / "work" / "S1-03.md"
        priv_card_path.write_text(PRIVATE_CARD_TEMPLATE.format(cid="S1-03", title="Secret card"), encoding="utf-8")
        priv_ref = cns_storage.ObjRef.local("specs/EPIC_001_TST/_cns/work/S1-03.md")
        dec_ref = cns_storage.ObjRef.local("specs/EPIC_001_TST/_cns/DECISIONS.md")
    elif backend == "companion_git":
        primary = tmp_path / "primary_cg"
        companion = tmp_path / "companion_cg"
        _init_git_repo(primary)
        _init_git_repo(companion)
        ep_root = _seed_git_epic(companion)
        ep_obj = epic.Epic(ep_root)
        store = cns_storage_companion_git.CompanionGitStore(
            companion,
            mount_id="comp1",
            primary_repo_root=primary,
            default_scope=cns_storage.SCOPE_REPO_PRIVATE,
        )
        priv_card_path = ep_root / "_cns" / "work" / "S1-03.md"
        priv_card_path.write_text(PRIVATE_CARD_TEMPLATE.format(cid="S1-03", title="Secret card"), encoding="utf-8")
        priv_ref = cns_storage.ObjRef(
            backend="companion_git",
            mount="comp1",
            logical_key="specs/EPIC_001_TST/_cns/work/S1-03.md",
        )
        dec_ref = cns_storage.ObjRef(
            backend="companion_git",
            mount="comp1",
            logical_key="specs/EPIC_001_TST/_cns/DECISIONS.md",
        )
    else:
        store = cns_storage_sqlite.SqliteLocalStore(
            mount_id="sq1",
            in_memory=True,
            default_scope=cns_storage.SCOPE_REPO_PRIVATE,
        )
        ep_obj = epic.Epic(Path("specs/EPIC_001_TST"))
        for cid, title, scope, tpl in (
            ("S1-01", "First card", cns_storage.SCOPE_REPO_PRIVATE, CARD_TEMPLATE),
            ("S1-02", "Second card", cns_storage.SCOPE_REPO_PRIVATE, CARD_TEMPLATE),
            ("S1-03", "Secret card", cns_storage.SCOPE_LOCAL_PRIVATE, PRIVATE_CARD_TEMPLATE),
        ):
            r = cns_storage.ObjRef(
                backend="sqlite_local",
                mount="sq1",
                logical_key=f"specs/EPIC_001_TST/_cns/work/{cid}.md",
            )
            store.write_cas(
                r,
                tpl.format(cid=cid, title=title),
                expected_version=cns_storage.CREATE_IF_ABSENT,
                scope_id=scope,
            )
        dec_ref = cns_storage.ObjRef(
            backend="sqlite_local",
            mount="sq1",
            logical_key="specs/EPIC_001_TST/_cns/DECISIONS.md",
        )
        store.write_cas(
            dec_ref,
            DECISIONS_TEMPLATE,
            expected_version=cns_storage.CREATE_IF_ABSENT,
            scope_id=cns_storage.SCOPE_REPO_PRIVATE,
        )
        priv_ref = cns_storage.ObjRef(
            backend="sqlite_local",
            mount="sq1",
            logical_key="specs/EPIC_001_TST/_cns/work/S1-03.md",
        )

    # Full clearance sees all 3 cards + decisions.
    cards, errs = epic.load_cards(ep_obj, store=store, viewer=local_viewer)
    assert errs == []
    assert list(cards.keys()) == ["S1-01", "S1-02", "S1-03"]
    assert all(c.read_state == "readable" for c in cards.values())
    assert all(isinstance(c.ref, cns_storage.ObjRef) for c in cards.values())
    if backend == "sqlite_local":
        assert all(c.path is None for c in cards.values())
    else:
        assert all(c.path is not None and c.path.is_file() for c in cards.values())

    decisions, dec_errs = epic.load_decisions(ep_obj, store=store, viewer=local_viewer, ref=dec_ref)
    assert dec_errs == []
    assert [d.id for d in decisions] == ["D-20261218-01"]

    # Locked card read NEVER coerces to "" and NEVER yields fake YAML front-matter error.
    locked_card = epic.parse_card_from_store(priv_ref, store=store, viewer=public_viewer)
    assert locked_card.read_state == "locked"
    assert locked_card.error is not None
    assert "locked" in locked_card.error.lower()
    assert "no YAML front matter" not in locked_card.error

    # Locked DECISIONS.md fails closed instead of silently dropping decisions.
    with pytest.raises(cns_storage.ArtifactLockedError):
        epic.load_decisions(ep_obj, store=store, viewer=public_viewer, ref=dec_ref)

    # Redacted card read preserves summary_meta and avoids fake YAML error.
    redacting = _RedactingStoreProxy(
        store,
        {priv_ref.logical_key: {"id": "S1-03", "status": "todo", "stage": "S1"}},
    )
    redacted_card = epic.parse_card_from_store(priv_ref, store=redacting, viewer=local_viewer)
    assert redacted_card.read_state == "redacted"
    assert redacted_card.meta == {"id": "S1-03", "status": "todo", "stage": "S1"}
    assert redacted_card.error is not None
    assert "redacted" in redacted_card.error.lower()
    assert "no YAML front matter" not in redacted_card.error


def test_epic_write_helpers_and_no_stray_sidecar(tmp_path: Path) -> None:
    repo = tmp_path / "write_repo"
    _init_git_repo(repo)
    ep_root = _seed_git_epic(repo)
    ep_obj = epic.Epic(ep_root)
    cpath = ep_root / "_cns" / "work" / "S1-01.md"

    assert epic.write_if_changed(cpath, cpath.read_text(encoding="utf-8")) is False
    assert epic._update_card_meta_in_epic(ep_obj, "S1-01", status="blocked", note="waiting on review") is True
    updated = epic.parse_card(cpath)
    assert updated.status == "blocked"
    assert "waiting on review" in updated.body

    rev = epic._append_reversal_decision_md(
        ep_obj,
        reversal_id="D-20261218-02",
        decision_id="D-20261218-01",
        saga_id="saga-1",
        reason="Rollback test",
        actor="human",
    )
    assert rev["appended"] is True
    decs, errs = epic.load_decisions(ep_obj)
    assert errs == []
    assert [d.id for d in decs] == ["D-20261218-01", "D-20261218-02"]

    # Normal default repo_private writes never create a stray storage_scopes sidecar.
    assert not (repo / ".cns-local" / "storage_scopes_default.json").exists()


# ---------------------------------------------------------------------------
# 2. streams.py — _safe_read_text, _load_cards_cached, _load_decisions_cached, _build_spec_doc_cached
# ---------------------------------------------------------------------------


def test_streams_wave1_multi_backend_and_fail_closed(tmp_path: Path) -> None:
    repo = tmp_path / "streams_gp"
    _init_git_repo(repo)
    ep_root = _seed_git_epic(repo)
    ep_obj = epic.Epic(ep_root)
    priv_path = ep_root / "_cns" / "work" / "S1-03.md"
    priv_path.write_text(PRIVATE_CARD_TEMPLATE.format(cid="S1-03", title="Private stream card"), encoding="utf-8")

    local_viewer = cns_storage.ViewerContext.local_cli()
    public_viewer = cns_storage.ViewerContext.public_only()

    # Truncation works smoothly without failing GitPlainStore max_bytes cap.
    spec_path = ep_root / "001_000_TST_MASTER.md"
    txt, trunc = streams._safe_read_text(spec_path, max_bytes=12, repo_root=repo, viewer=local_viewer)
    assert trunc is True
    assert txt.startswith("# Master Spe")
    assert "Truncated" in txt

    # Locked read raises fail-closed ArtifactLockedError (never ""!).
    with pytest.raises(cns_storage.ArtifactLockedError):
        streams._safe_read_text(priv_path, repo_root=repo, viewer=public_viewer)

    # _load_cards_cached isolates local_cli vs public_only viewers.
    cards_full, errs_full, extras_full = streams._load_cards_cached(ep_obj, epic, viewer=local_viewer)
    assert errs_full == []
    assert "S1-03" in cards_full
    assert "S1-03" in extras_full

    cards_pub, errs_pub, extras_pub = streams._load_cards_cached(ep_obj, epic, viewer=public_viewer)
    assert errs_pub == []
    assert cards_pub["S1-03"].read_state == "locked"
    assert "S1-03" not in extras_pub

    # _load_decisions_cached fails closed for uncleared viewer.
    with pytest.raises(cns_storage.ArtifactLockedError):
        streams._load_decisions_cached(ep_obj, epic, viewer=public_viewer)

    # sqlite_local (in-memory) full read path across all 3 cached stream helpers.
    sq_store = cns_storage_sqlite.SqliteLocalStore(mount_id="strq", in_memory=True)
    sq_ep = epic.Epic(Path("specs/EPIC_001_TST"))
    card_ref = cns_storage.ObjRef(
        backend="sqlite_local",
        mount="strq",
        logical_key="specs/EPIC_001_TST/_cns/work/S1-01.md",
    )
    dec_ref = cns_storage.ObjRef(
        backend="sqlite_local",
        mount="strq",
        logical_key="specs/EPIC_001_TST/_cns/DECISIONS.md",
    )
    spec_ref = cns_storage.ObjRef(
        backend="sqlite_local",
        mount="strq",
        logical_key="specs/EPIC_001_TST/001_000_TST_MASTER.md",
    )
    sq_store.write_cas(
        card_ref,
        CARD_TEMPLATE.format(cid="S1-01", title="SQLite card"),
        expected_version=cns_storage.CREATE_IF_ABSENT,
        scope_id=cns_storage.SCOPE_REPO_PRIVATE,
    )
    sq_store.write_cas(
        dec_ref,
        DECISIONS_TEMPLATE,
        expected_version=cns_storage.CREATE_IF_ABSENT,
        scope_id=cns_storage.SCOPE_REPO_PRIVATE,
    )
    sq_store.write_cas(
        spec_ref,
        "# SQLite Spec\n\nBody text.\n",
        expected_version=cns_storage.CREATE_IF_ABSENT,
        scope_id=cns_storage.SCOPE_REPO_PRIVATE,
    )

    sq_cards, sq_errs, sq_extras = streams._load_cards_cached(sq_ep, epic, store=sq_store, viewer=local_viewer)
    assert sq_errs == []
    assert list(sq_cards.keys()) == ["S1-01"]
    assert "SQLite card" in sq_extras["S1-01"][2]

    sq_decs, sq_dec_errs = streams._load_decisions_cached(sq_ep, epic, store=sq_store, viewer=local_viewer)
    assert sq_dec_errs == []
    assert [d.id for d in sq_decs] == ["D-20261218-01"]

    sq_doc = streams._build_spec_doc_cached(spec_ref, repo, store=sq_store, viewer=local_viewer)
    assert sq_doc["title"] == "SQLite Spec"
    assert "Body text." in sq_doc["markdown"]

    # Redacted read raises ArtifactRedactedError (never ""!).
    red_store = _RedactingStoreProxy(sq_store, {spec_ref.logical_key: {"id": "master"}})
    with pytest.raises(cns_storage.ArtifactRedactedError):
        streams._safe_read_text(spec_ref, store=red_store, viewer=local_viewer)


# ---------------------------------------------------------------------------
# 3. cns_card_lifecycle.py — transition_bucket & fail-closed lifecycle reads
# ---------------------------------------------------------------------------


def test_lifecycle_round_trip_git_plain_and_private_mode(tmp_path: Path) -> None:
    repo = tmp_path / "lc_gp"
    _init_git_repo(repo)
    ep_root = _seed_git_epic(repo, private=False)

    arch = cns_card_lifecycle.archive_card(repo, ep_root, "S1-02", actor="human", reason="done later")
    assert arch["ok"] is True
    assert not (ep_root / "_cns" / "work" / "S1-02.md").exists()
    assert (ep_root / "_cns" / "archive" / "S1-02.md").is_file()

    unarch = cns_card_lifecycle.unarchive_card(repo, ep_root, "S1-02", actor="human", reason="reopen")
    assert unarch["ok"] is True
    assert (ep_root / "_cns" / "work" / "S1-02.md").is_file()

    trashed = cns_card_lifecycle.trash_card(repo, ep_root, "S1-02", actor="human", reason="duplicate")
    assert trashed["ok"] is True
    assert (ep_root / "_cns" / "trash" / "S1-02.md").is_file()

    restored = cns_card_lifecycle.restore_card(repo, ep_root, "S1-02", actor="human", reason="undo")
    assert restored["ok"] is True
    assert (ep_root / "_cns" / "work" / "S1-02.md").is_file()

    cns_card_lifecycle.trash_card(repo, ep_root, "S1-02", actor="human", reason="final")
    purged = cns_card_lifecycle.purge_trashed_cards(repo, ep_root, ["S1-02"], actor="human", confirm_purge=True)
    assert purged["count"] == 1
    assert not (ep_root / "_cns" / "trash" / "S1-02.md").exists()

    # Private epic keeps 0o600 permissions after transition_bucket.
    (repo / ".gitignore").write_text(
        (repo / ".gitignore").read_text(encoding="utf-8") + "specs/EPIC_002_PRV/\n",
        encoding="utf-8",
    )
    priv_ep = _seed_git_epic(repo, epic_id="EPIC_002_PRV", private=True)
    cns_card_lifecycle.archive_card(repo, priv_ep, "S1-02", actor="human", reason="hold")
    archived_priv = priv_ep / "_cns" / "archive" / "S1-02.md"
    assert archived_priv.is_file()
    if os.name != "nt":
        assert stat.S_IMODE(archived_priv.stat().st_mode) == 0o600


@pytest.mark.parametrize("backend", ["companion_git", "sqlite_local"])
def test_lifecycle_transition_card_bucket_non_default_backends(tmp_path: Path, backend: str) -> None:
    local_viewer = cns_storage.ViewerContext.local_cli()
    public_viewer = cns_storage.ViewerContext.public_only()
    if backend == "companion_git":
        primary = tmp_path / "lc_primary"
        comp = tmp_path / "lc_comp"
        _init_git_repo(primary)
        _init_git_repo(comp)
        _seed_git_epic(comp)
        store = cns_storage_companion_git.CompanionGitStore(comp, mount_id="lccomp", primary_repo_root=primary)
        src_ref = cns_storage.ObjRef(backend="companion_git", mount="lccomp", logical_key="specs/EPIC_001_TST/_cns/work/S1-02.md")
        dst_ref = cns_storage.ObjRef(backend="companion_git", mount="lccomp", logical_key="specs/EPIC_001_TST/_cns/archive/S1-02.md")
    else:
        store = cns_storage_sqlite.SqliteLocalStore(mount_id="lcsq", in_memory=True)
        src_ref = cns_storage.ObjRef(backend="sqlite_local", mount="lcsq", logical_key="specs/EPIC_001_TST/_cns/work/S1-02.md")
        dst_ref = cns_storage.ObjRef(backend="sqlite_local", mount="lcsq", logical_key="specs/EPIC_001_TST/_cns/archive/S1-02.md")
        store.write_cas(
            src_ref,
            CARD_TEMPLATE.format(cid="S1-02", title="SQLite lifecycle card"),
            expected_version=cns_storage.CREATE_IF_ABSENT,
            scope_id=cns_storage.SCOPE_REPO_PRIVATE,
        )

    # Uncleared viewer fails closed instead of rewriting "".
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_card_lifecycle.transition_card_bucket(
            src_ref,
            dst_ref,
            store=store,
            viewer=public_viewer,
            epic_mod=epic,
            updates={"archived": True},
            history_entry="- 2026-12-18 12:30 ET — archived by human.",
        )

    # Cleared viewer transitions atomically and preserves history.
    wr = cns_card_lifecycle.transition_card_bucket(
        src_ref,
        dst_ref,
        store=store,
        viewer=local_viewer,
        epic_mod=epic,
        updates={"archived": True},
        history_entry="- 2026-12-18 12:30 ET — archived by human.",
    )
    assert wr.ref == dst_ref
    moved = epic.parse_card_from_store(dst_ref, store=store, viewer=local_viewer)
    assert moved.read_state == "readable"
    assert moved.meta.get("archived") is True
    assert "archived by human" in moved.body


# ---------------------------------------------------------------------------
# 4. cns_doctor.py — configured mount ttl_leases DOC-18 dispatch & zero overhead
# ---------------------------------------------------------------------------


def test_doctor_auto_discovers_sqlite_mount_ttl_leases_and_never_steals(tmp_path: Path) -> None:
    repo = tmp_path / "doc_repo"
    _init_git_repo(repo)
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        json.dumps(
            {
                "storage": {
                    "mounts": {
                        "sqmount": {
                            "backend": "sqlite_local",
                            "db_dir": ".cns-local/mounts/sqmount",
                            "default_scope": "repo_private",
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    sq_store = cns_storage_sqlite.SqliteLocalStore(
        mount_id="sqmount",
        repo_root=repo,
        db_dir=repo / ".cns-local" / "mounts" / "sqmount",
    )
    res_ref = cns_storage.ObjRef(
        backend="sqlite_local",
        mount="sqmount",
        logical_key="specs/EPIC_001_TST/_cns/work/S1-01.md",
    )
    lease = sq_store.lease_provider().acquire(res_ref, holder="worker-a", ttl_s=300)

    findings, _applied, summary = cns_doctor._scan_workspace_friction_doc18(
        repo,
        fix_stale_locks=True,
        epic_mod=epic,
    )
    assert summary["ttl_leases_found"] == 1
    assert summary["ttl_leases_refused"] == 1
    ttl_findings = [f for f in findings if f["category"] == "active_ttl_lease"]
    assert len(ttl_findings) == 1
    assert ttl_findings[0]["details"]["dispatch_decision"] == "refuse_active_ttl_lease_requires_human_revoke"
    # Active TTL lease MUST remain intact after doctor --fix-stale-locks.
    still_active = sq_store.lease_provider().inspect(res_ref)
    assert still_active is not None
    assert still_active.status == "active"
    assert still_active.fencing_token == lease.fencing_token


def test_doctor_zero_sqlite_overhead_when_no_storage_mounts(tmp_path: Path) -> None:
    repo = tmp_path / "doc_plain"
    _init_git_repo(repo)
    _seed_git_epic(repo)

    code = "\n".join(
        [
            "import sys",
            f"sys.path.insert(0, {str(FRAMEWORK)!r})",
            "import cns_doctor",
            f"from pathlib import Path",
            f"findings, _applied, summary = cns_doctor._scan_workspace_friction_doc18(Path({str(repo)!r}), fix_stale_locks=False)",
            "assert summary['ttl_leases_found'] == 0",
            "assert 'sqlite3' not in sys.modules, 'sqlite3 leaked into doctor on default git_plain'",
            "print('DOC_ZERO_OVERHEAD_OK')",
        ]
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "DOC_ZERO_OVERHEAD_OK" in proc.stdout
