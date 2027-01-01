"""Comprehensive tests for EPIC_069_A2A / S3-03:
  1. Safe Authoritative Mount Relocation (``cns_storage_relocate.py`` + Lean #106 gate)
     - All 256 states of ``evaluate_mount_relocation_gate``
     - Zero-mock E2E round-trips: ``git_plain -> sqlite_local`` and ``git_plain -> companion_git``
     - Custom ``swarmcns.plugins`` ``ArtifactStoreProvider`` relocation target
     - Active claim / TTL lease denial, split-mount denial, same/invalid mount denial,
       parity mismatch abort (leaving source intact), destructive cleanup denial
     - ``--archive-source`` reversible ``transition_bucket`` (zero autonomous deletions)
     - ``relocation_hooks`` invocation post-cutover
     - Post-cutover ``cns ready``, ``cns find``, ``cns recall``, and ``cns validate --strict`` green
  2. Neutral Read-Only Materialized Projection Sink SPI (``EXTENSION_API_VERSION = "1.2"``)
     - Backward compatibility with ``"1.0"`` and ``"1.1"``
     - Single-SoT read-only enforcement (rejects write methods, ``read_only=False``, ``authoritative_writes=True``)
     - ``ScopeLattice`` enforcement (``public <= repo_private``, blocks ``local_private`` & incomparable isolated mounts)
     - ``allow_plaintext_disk_index=False`` fail-closed refusal unless explicit non-content metadata allowlist declared
     - Zero ``sqlite3`` import and zero plugin scan overhead on Tier-0 repos
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import itertools
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

import pytest

ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK = ROOT / "framework"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_config  # noqa: E402
import cns_extensions  # noqa: E402
import cns_scale  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_companion_git  # noqa: E402
import cns_storage_git  # noqa: E402
import cns_storage_leases  # noqa: E402
import cns_storage_relocate  # noqa: E402
import cns_storage_sqlite  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    fake_home = tmp_path / "home"
    fake_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(fake_home / ".cns"))
    monkeypatch.delenv("CNS_GLOBAL_SETTINGS_PATH", raising=False)
    monkeypatch.setattr(cns_config, "_CONFIG", None)
    cns_extensions.clear_registered_extensions()
    monkeypatch.setattr(importlib.metadata, "entry_points", lambda *args, **kwargs: ())
    cns_extensions.clear_extension_cache()
    cns_storage.clear_lazy_storage_config_cache()
    yield
    cns_extensions.clear_registered_extensions()
    cns_storage.clear_lazy_storage_config_cache()


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )


def _init_git_repo(repo: Path) -> Path:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.name", "Reloc Tester")
    _git(repo, "config", "user.email", "reloc@example.com")
    return repo


def _create_epic_repo(
    tmp_path: Path,
    name: str = "reloc_repo",
    *,
    card_status: str = "todo",
    card_owner: str | None = None,
    extra_config: str = "",
) -> tuple[Path, str]:
    repo = _init_git_repo(tmp_path / name)
    (repo / ".gitignore").write_text(".cns-local/\n.cns-board/\n", encoding="utf-8")
    (repo / "cns").mkdir(parents=True, exist_ok=True)
    cfg = "schema_version: 1\n" + extra_config
    (repo / "cns" / "cns_repo_config.yaml").write_text(cfg, encoding="utf-8")

    epic_id = "EPIC_001_REL"
    ep_dir = repo / "specs" / epic_id
    cns_dir = ep_dir / "_cns"
    work_dir = cns_dir / "work"
    work_dir.mkdir(parents=True, exist_ok=True)

    (ep_dir / "001_000_REL_MASTER_ORCHESTRATION.md").write_text(
        "# EPIC_001_REL — Relocation E2E Fixture\n\nMaster orchestration doc.\n",
        encoding="utf-8",
    )
    (cns_dir / "EPIC.md").write_text(
        "---\n"
        f"id: {epic_id}\n"
        'title: "Relocation Fixture Epic"\n'
        "status: active\n"
        'scope: "Verify safe authoritative mount relocation."\n'
        "supersedes: []\n"
        "superseded_by: []\n"
        'tracked_by: ["_cns/STATE.md"]\n'
        "open_items: []\n"
        'created: "2026-12-27"\n'
        "---\n\n# Relocation Fixture Epic\n",
        encoding="utf-8",
    )
    (cns_dir / "DECISIONS.md").write_text(
        "# Decisions\n\n## DEC-001 — Keep single authoritative mount\n\nDecision body.\n",
        encoding="utf-8",
    )
    (cns_dir / "STATE.md").write_text(
        "# State\n\nClean fixture ready for mount relocation.\n",
        encoding="utf-8",
    )
    owner_val = f'"{card_owner}"' if card_owner else "null"
    (work_dir / "S1-01.md").write_text(
        "---\n"
        "id: S1-01\n"
        'title: "Sample relocatable card"\n'
        "stage: S1\n"
        "lane: null\n"
        "gate: null\n"
        f"status: {card_status}\n"
        f"owner: {owner_val}\n"
        "owns_paths: []\n"
        "depends_on: []\n"
        "decisions: []\n"
        "spec: []\n"
        "evidence: []\n"
        "tags: [reloc]\n"
        'created: "2026-12-27"\n'
        "created_by: owner\n"
        'updated: "2026-12-27"\n'
        "---\n\n# S1-01 — Sample relocatable card\n\n## Scope\nTest scope.\n\n## Acceptance\nPass.\n\n## Key facts\nFixture.\n\n## History\n- 2026-12-27 — created.\n\n## Remaining\nNone.\n",
        encoding="utf-8",
    )
    (work_dir / "S1-02.md").write_text(
        "---\n"
        "id: S1-02\n"
        'title: "Dependent card for recall and ready"\n'
        "stage: S1\n"
        "lane: null\n"
        "gate: null\n"
        "status: todo\n"
        "owner: null\n"
        "owns_paths: []\n"
        "depends_on: [S1-01]\n"
        "decisions: []\n"
        "spec: []\n"
        "evidence: []\n"
        "tags: [reloc]\n"
        'created: "2026-12-27"\n'
        "created_by: owner\n"
        'updated: "2026-12-27"\n'
        "---\n\n# S1-02 — Dependent card\n\n## Scope\nVerify ready/find/recall.\n\n## Acceptance\nPass.\n\n## Key facts\nFixture.\n\n## History\n- 2026-12-27 — created.\n\n## Remaining\nNone.\n",
        encoding="utf-8",
    )
    render_res = _run_cns(repo, "render", "--epic", f"specs/{epic_id}")
    assert render_res.returncode == 0, render_res.stderr + render_res.stdout
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "init relocation fixture")
    return repo, epic_id


def _run_cns(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(FRAMEWORK / "epic.py"), *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
    )


class _InMemoryPluginStore:
    """Minimal plugin ArtifactStoreProvider satisfying the full Protocol."""

    def __init__(self, backend_id: str, mount_id: str) -> None:
        self._caps = cns_storage.StoreCapabilities(
            backend_id=backend_id,
            posix_path_backed=False,
            supports_worktrees=False,
            supports_git_history=False,
            allow_plaintext_disk_index=False,
        )
        self._mount_id = mount_id
        self._objs: dict[str, tuple[bytes, str, str]] = {}

    def capabilities(self) -> cns_storage.StoreCapabilities:
        return self._caps

    def read(self, ref: cns_storage.ObjRef, *, viewer: cns_storage.ViewerContext, max_bytes: int | None = None) -> cns_storage.ReadResult:
        row = self._objs.get(ref.logical_key)
        if row is None:
            raise cns_storage.ArtifactNotFoundError(ref.uri)
        data, scope_id, ver = row
        if not viewer.can_see(scope_id):
            return cns_storage.Locked(ref=ref, scope_id=scope_id, reason="uncleared")
        sha = hashlib.sha256(data).hexdigest()
        meta = cns_storage.ArtifactMeta(ref=ref, scope_id=scope_id, size_bytes=len(data), version_token=ver, content_hash=sha)
        return cns_storage.Readable(ref=ref, content=data, meta=meta, version_token=ver, content_hash=sha, scope_id=scope_id)

    def stat(self, ref: cns_storage.ObjRef, *, viewer: cns_storage.ViewerContext) -> cns_storage.StatResult:
        row = self._objs.get(ref.logical_key)
        if row is None:
            return None
        data, scope_id, ver = row
        return cns_storage.ArtifactMeta(ref=ref, scope_id=scope_id, size_bytes=len(data), version_token=ver, content_hash=hashlib.sha256(data).hexdigest())

    def list_refs(self, prefix: cns_storage.ObjRef | str, *, viewer: cns_storage.ViewerContext, recursive: bool = True) -> list[cns_storage.ArtifactEntry]:
        raw_p = prefix.logical_key if isinstance(prefix, cns_storage.ObjRef) else str(prefix).strip("/")
        out: list[cns_storage.ArtifactEntry] = []
        for k in sorted(self._objs):
            if raw_p and not (k == raw_p or k.startswith(raw_p + "/")):
                continue
            data, scope_id, ver = self._objs[k]
            if not viewer.can_see(scope_id):
                continue
            ref = cns_storage.ObjRef(backend=self._caps.backend_id, mount=self._mount_id, logical_key=k)
            out.append(cns_storage.ArtifactEntry(ref=ref, scope_id=scope_id, version_token=ver, content_hash=hashlib.sha256(data).hexdigest(), size_bytes=len(data)))
        return out

    def write_cas(self, ref: cns_storage.ObjRef, content: bytes | str, *, expected_version: Any, scope_id: str, mode: int | None = None, actor: str = "") -> cns_storage.WriteResult:
        data = content if isinstance(content, bytes) else content.encode("utf-8")
        ver = f"v{len(self._objs) + 1}:{hashlib.sha256(data).hexdigest()[:8]}"
        self._objs[ref.logical_key] = (data, scope_id, ver)
        return cns_storage.WriteResult(ref=ref, version_token=ver, content_hash=hashlib.sha256(data).hexdigest(), scope_id=scope_id, size_bytes=len(data))

    def append_record(self, ref: cns_storage.ObjRef, entry: Mapping[str, Any] | str | bytes, *, idempotency_key: str | None = None, scope_id: str) -> cns_storage.AppendResult:
        return cns_storage.AppendResult(ref=ref, scope_id=scope_id, seq=1)

    def transition_bucket(self, src_ref: cns_storage.ObjRef, dst_ref: cns_storage.ObjRef, updated_content: bytes | str | None, *, expected_src_version: Any, scope_id: str) -> cns_storage.WriteResult:
        data, _, _ = self._objs.pop(src_ref.logical_key)
        payload = data if updated_content is None else (updated_content if isinstance(updated_content, bytes) else updated_content.encode("utf-8"))
        return self.write_cas(dst_ref, payload, expected_version=cns_storage.UNCONDITIONAL, scope_id=scope_id)

    def read_blob(self, ref: cns_storage.ObjRef, *, viewer: cns_storage.ViewerContext) -> cns_storage.ReadResult:
        return self.read(ref, viewer=viewer)

    def write_blob(self, ref: cns_storage.ObjRef, data: bytes, *, expected_version: Any, scope_id: str, mode: int | None = None) -> cns_storage.WriteResult:
        return self.write_cas(ref, data, expected_version=expected_version, scope_id=scope_id)

    def purge_trashed_only(self, ref: cns_storage.ObjRef, *, actor: str, reason: str, gate_verdict: str) -> None:
        cns_storage.validate_purge_trashed_only(actor=actor, reason=reason, gate_verdict=gate_verdict)


class _RecordingProjectionSink:
    def __init__(self, caps: cns_storage.ProjectionSinkCapabilities) -> None:
        self._caps = caps
        self.events: list[dict[str, Any]] = []

    def capabilities(self) -> cns_storage.ProjectionSinkCapabilities:
        return self._caps

    def upsert_projection(self, record: Mapping[str, Any], *, scope_id: str, source_ref: Any = None, metadata_only: bool = False) -> dict[str, Any]:
        self.events.append({"op": "upsert", "scope_id": scope_id, "record": dict(record), "metadata_only": metadata_only})
        return {"ok": True}

    def remove_projection(self, entity_id: str, *, scope_id: str) -> dict[str, Any]:
        self.events.append({"op": "remove", "scope_id": scope_id, "entity_id": entity_id})
        return {"ok": True}

    def rebuild_projection(self, records: Sequence[Mapping[str, Any]], *, scope_id: str, metadata_only: bool = False) -> dict[str, Any]:
        self.events.append({"op": "rebuild", "scope_id": scope_id, "records": [dict(r) for r in records], "metadata_only": metadata_only})
        return {"ok": True, "count": len(records)}


# ---------------------------------------------------------------------------
# 1. Lean #106 Gate Matrix (all 256 states)
# ---------------------------------------------------------------------------


def test_mount_relocation_gate_exhaustive_256_states() -> None:
    seen: set[str] = set()
    allow_count = 0
    for bits in itertools.product((False, True), repeat=8):
        verdict = cns_storage_relocate.evaluate_mount_relocation_gate(*bits)
        assert verdict in cns_storage_relocate.MOUNT_RELOCATION_GATE_DECISIONS
        seen.add(verdict)
        if not bits[0]:
            assert verdict == "deny_split_mount_epic"
        if not bits[3]:
            assert verdict != "allow_relocate"
        if not bits[5]:
            assert verdict != "allow_relocate"
        if not bits[7]:
            assert verdict != "allow_relocate"
        expected_allow = all(bits)
        assert (verdict == "allow_relocate") is expected_allow
        if expected_allow:
            allow_count += 1
    assert seen == set(cns_storage_relocate.MOUNT_RELOCATION_GATE_DECISIONS)
    assert allow_count == 1


# ---------------------------------------------------------------------------
# 2. Zero-Mock E2E Round-Trips: git_plain -> sqlite_local & git_plain -> companion_git
# ---------------------------------------------------------------------------


def test_relocate_git_plain_to_sqlite_local_roundtrip_and_post_cutover_cli(tmp_path: Path) -> None:
    db_dir = tmp_path / "sqlite_target"
    extra_cfg = (
        "storage:\n"
        "  mounts:\n"
        "    workbench:\n"
        "      backend: sqlite_local\n"
        f"      db_dir: {db_dir}\n"
        "      default_scope: repo_private\n"
    )
    repo, epic_id = _create_epic_repo(tmp_path, "reloc_to_sqlite", extra_config=extra_cfg)

    hook_events: list[dict[str, Any]] = []
    cns_extensions.register_relocation_hooks("audit_hook", lambda ev, ctx: hook_events.append(dict(ev)))

    # Dry-run: zero mutations
    dry = cns_storage_relocate.relocate_mount(repo, epic_id, to_mount="workbench", dry_run=True)
    assert dry.ok is True
    assert dry.dry_run is True
    assert dry.decision == "allow_relocate"
    assert dry.object_count >= 5
    assert dry.source_manifest_sha256 == dry.target_manifest_sha256
    assert not (repo / "specs" / epic_id / "_cns" / "relocated_to.json").exists()

    # Apply: 4-phase cutover with 100% SHA-256 parity and zero deletions
    res = cns_storage_relocate.relocate_mount(repo, epic_id, to_mount="workbench", dry_run=False)
    assert res.ok is True
    assert res.decision == "allow_relocate"
    assert res.phases_completed == ("QUIESCE", "COPY_AND_VERIFY", "ATOMIC_CUTOVER", "POST_CUTOVER")
    assert res.verified_count == res.object_count
    assert res.source_manifest_sha256 == res.target_manifest_sha256
    assert res.archived_source_count == 0
    assert len(res.manual_cleanup_steps) >= 1
    assert len(hook_events) == 1
    assert hook_events[0]["target_mount"] == "workbench"

    # Source files remain intact + tombstone recorded
    assert (repo / "specs" / epic_id / "_cns" / "work" / "S1-01.md").is_file()
    tomb = json.loads((repo / "specs" / epic_id / "_cns" / "relocated_to.json").read_text(encoding="utf-8"))
    assert tomb["tombstone"] is True
    assert tomb["read_only"] is True
    assert tomb["target_mount"] == "workbench"
    assert tomb["manifest_sha256"] == res.target_manifest_sha256

    # Config binding updated atomically
    cfg_after = cns_config.load_repo_config(repo / "cns" / "cns_repo_config.yaml", repo_root=repo)
    assert epic_id in cfg_after["storage"]["mounts"]["workbench"]["epics"]

    # Verify target sqlite_local actually holds matching card bytes
    sql_store = cns_storage_sqlite.SqliteLocalStore(mount_id="workbench", repo_root=repo, db_dir=db_dir, default_scope="repo_private")
    try:
        card_ref = cns_storage.ObjRef("sqlite_local", "workbench", f"specs/{epic_id}/_cns/work/S1-01.md")
        read_back = sql_store.read(card_ref, viewer=cns_storage.ViewerContext.local_cli())
        assert isinstance(read_back, cns_storage.Readable)
        src_bytes = (repo / "specs" / epic_id / "_cns" / "work" / "S1-01.md").read_bytes()
        assert read_back.as_bytes() == src_bytes
    finally:
        sql_store.close()

    # Post-cutover CLI verification: ready, find, recall, validate --strict
    p_ready = _run_cns(repo, "ready", "--epic", f"specs/{epic_id}")
    assert p_ready.returncode == 0, p_ready.stderr + p_ready.stdout
    assert "S1-01" in p_ready.stdout

    p_find = _run_cns(repo, "find", "relocatable")
    assert p_find.returncode == 0, p_find.stderr + p_find.stdout

    p_recall = _run_cns(repo, "recall", "relocatable")
    assert p_recall.returncode == 0, p_recall.stderr + p_recall.stdout

    p_val = _run_cns(repo, "validate", "--strict", "--epic", f"specs/{epic_id}")
    assert p_val.returncode == 0, p_val.stderr + p_val.stdout


def test_relocate_git_plain_to_companion_git_roundtrip_and_archive_source(tmp_path: Path) -> None:
    comp_dir = _init_git_repo(tmp_path / "companion_repo")
    (comp_dir / "README.md").write_text("# Companion Repo\n", encoding="utf-8")
    _git(comp_dir, "add", "README.md")
    _git(comp_dir, "commit", "-q", "-m", "init companion")

    extra_cfg = (
        "storage:\n"
        "  mounts:\n"
        "    partner:\n"
        "      backend: companion_git\n"
        f"      path: {comp_dir}\n"
        "      default_scope: repo_private\n"
    )
    repo, epic_id = _create_epic_repo(tmp_path, "reloc_to_companion", extra_config=extra_cfg)

    res = cns_storage_relocate.relocate_mount(repo, epic_id, to_mount="partner", dry_run=False, archive_source=False)
    assert res.ok is True
    assert res.target_backend == "companion_git"
    assert res.verified_count == res.object_count
    assert (comp_dir / "specs" / epic_id / "_cns" / "work" / "S1-01.md").is_file()
    assert (comp_dir / "specs" / epic_id / "_cns" / "DECISIONS.md").is_file()

    # Post-cutover commands stay green on companion_git relocation too
    for cmd in (
        ("ready", "--epic", f"specs/{epic_id}"),
        ("find", "relocatable"),
        ("recall", "relocatable"),
        ("validate", "--strict", "--epic", f"specs/{epic_id}"),
    ):
        proc = _run_cns(repo, *cmd)
        assert proc.returncode == 0, f"{cmd} failed: {proc.stderr}\n{proc.stdout}"

    # Reversible --archive-source moves source via transition_bucket (never deletes!)
    repo2, epic_id2 = _create_epic_repo(tmp_path, "reloc_archive_repo")
    comp_dir2 = _init_git_repo(tmp_path / "companion_repo2")
    (comp_dir2 / "README.md").write_text("# Companion 2\n", encoding="utf-8")
    _git(comp_dir2, "add", "README.md")
    _git(comp_dir2, "commit", "-q", "-m", "init companion 2")

    reg = cns_storage.StoreRegistry(repo_root=repo2)
    reg.register_mount("default", cns_storage_git.GitPlainStore(repo2), root_path=repo2, default_scope="public")
    reg.register_mount(
        "partner",
        cns_storage_companion_git.CompanionGitStore(comp_dir2, mount_id="partner", primary_repo_root=repo2),
        root_path=comp_dir2,
        default_scope="repo_private",
    )
    arch_res = cns_storage_relocate.relocate_mount(repo2, epic_id2, to_mount="partner", dry_run=False, archive_source=True, registry=reg)
    assert arch_res.ok is True
    assert arch_res.archived_source_count == arch_res.object_count
    archived_card = repo2 / cns_storage_relocate.RELOCATED_ARCHIVE_ROOT / "default_to_partner" / "specs" / epic_id2 / "_cns" / "work" / "S1-01.md"
    assert archived_card.is_file()
    assert (repo2 / "specs" / epic_id2 / "_cns" / "relocated_to.json").is_file()


def test_relocate_fail_closed_guards_and_plugin_target(tmp_path: Path) -> None:
    # 1. Active claim blocks relocation
    busy_repo, busy_epic = _create_epic_repo(tmp_path, "busy_repo", card_status="in_progress", card_owner="worker-a")
    reg_busy = cns_storage.StoreRegistry(repo_root=busy_repo)
    reg_busy.register_mount("default", cns_storage_git.GitPlainStore(busy_repo), root_path=busy_repo, default_scope="public")
    reg_busy.register_mount("plug", _InMemoryPluginStore("acme_kv", "plug"), default_scope="repo_private")

    busy_res = cns_storage_relocate.relocate_mount(busy_repo, busy_epic, to_mount="plug", dry_run=False, registry=reg_busy)
    assert busy_res.ok is False
    assert busy_res.decision == "deny_active_lease"
    assert any("S1-01" in x for x in busy_res.active_leases)

    # 2. Active TTL lease on sqlite_local blocks relocation
    repo_sql, epic_sql = _create_epic_repo(tmp_path, "ttl_src_repo")
    src_sql = cns_storage_sqlite.SqliteLocalStore(mount_id="src_db", repo_root=repo_sql, db_dir=tmp_path / "src_db", default_scope="repo_private")
    try:
        card_ref = cns_storage.ObjRef("sqlite_local", "src_db", f"specs/{epic_sql}/_cns/work/S1-01.md")
        src_sql.write_cas(card_ref, "---\nid: S1-01\nstatus: todo\n---\n", expected_version=cns_storage.UNCONDITIONAL, scope_id="repo_private")
        src_sql.lease_provider().acquire(
            cns_storage.ObjRef("sqlite_local", "src_db", f"{epic_sql}/S1-01"),
            holder="agent-x",
            ttl_s=300,
        )
        reg_ttl = cns_storage.StoreRegistry(repo_root=repo_sql)
        reg_ttl.register_mount("default", cns_storage_git.GitPlainStore(repo_sql), root_path=repo_sql, default_scope="public")
        reg_ttl.register_mount("src_db", src_sql, default_scope="repo_private")
        reg_ttl.register_mount("plug", _InMemoryPluginStore("acme_kv", "plug"), default_scope="repo_private")
        ttl_res = cns_storage_relocate.relocate_mount(repo_sql, epic_sql, from_mount="src_db", to_mount="plug", dry_run=False, registry=reg_ttl)
        assert ttl_res.ok is False
        assert ttl_res.decision == "deny_active_lease"
    finally:
        src_sql.close()

    # 3. Split-mount epic denied
    clean_repo, clean_epic = _create_epic_repo(tmp_path, "clean_guards_repo")
    reg_clean = cns_storage.StoreRegistry(repo_root=clean_repo)
    reg_clean.register_mount("default", cns_storage_git.GitPlainStore(clean_repo), root_path=clean_repo, default_scope="public")
    plug_store = _InMemoryPluginStore("acme_kv", "plug")
    reg_clean.register_mount("plug", plug_store, default_scope="repo_private")

    split_res = cns_storage_relocate.relocate_mount(
        clean_repo,
        clean_epic,
        to_mount="plug",
        dry_run=False,
        registry=reg_clean,
        extra_authoritative_refs=[cns_storage.ObjRef("acme_kv", "plug", f"specs/{clean_epic}/_cns/work/S9-99.md")],
    )
    assert split_res.ok is False
    assert split_res.decision == "deny_split_mount_epic"

    # 4. Same mount & missing mount denied
    same_res = cns_storage_relocate.relocate_mount(clean_repo, clean_epic, to_mount="default", registry=reg_clean)
    assert same_res.ok is False
    assert same_res.decision == "deny_invalid_or_same_mount"
    miss_res = cns_storage_relocate.relocate_mount(clean_repo, clean_epic, to_mount="nope", registry=reg_clean)
    assert miss_res.ok is False
    assert miss_res.decision == "deny_invalid_or_same_mount"

    # 5. Parity mismatch aborts cutover and leaves source intact without tombstone
    def _corrupt(payloads: dict[str, bytes]) -> None:
        first_key = sorted(payloads)[0]
        payloads[first_key] = b"corrupted!"

    mm_res = cns_storage_relocate.relocate_mount(
        clean_repo,
        clean_epic,
        to_mount="plug",
        dry_run=False,
        registry=reg_clean,
        _parity_fault_injector=_corrupt,
    )
    assert mm_res.ok is False
    assert mm_res.decision == "deny_parity_mismatch"
    assert not (clean_repo / "specs" / clean_epic / "_cns" / "relocated_to.json").exists()
    assert (clean_repo / "specs" / clean_epic / "_cns" / "work" / "S1-01.md").is_file()

    # 6. Destructive cleanup flag always denied
    del_res = cns_storage_relocate.relocate_mount(
        clean_repo,
        clean_epic,
        to_mount="plug",
        dry_run=False,
        registry=reg_clean,
        _allow_destructive_cleanup=True,
    )
    assert del_res.ok is False
    assert del_res.decision == "deny_destructive_cleanup"

    # 7. Plugin ArtifactStoreProvider succeeds cleanly end-to-end
    ok_res = cns_storage_relocate.relocate_mount(clean_repo, clean_epic, to_mount="plug", dry_run=False, registry=reg_clean)
    assert ok_res.ok is True
    assert ok_res.target_backend == "acme_kv"
    assert ok_res.verified_count == ok_res.object_count
    assert f"specs/{clean_epic}/_cns/work/S1-01.md" in plug_store._objs


# ---------------------------------------------------------------------------
# 3. ProjectionSinkProvider SPI (API v1.2, backward compat, ScopeLattice, plaintext guard)
# ---------------------------------------------------------------------------


def test_extension_api_v12_backward_compat_and_hooks() -> None:
    assert cns_extensions.EXTENSION_API_VERSION == "1.5"
    assert cns_extensions.SUPPORTED_EXTENSION_API_VERSIONS == ("1.0", "1.1", "1.2", "1.3", "1.4", "1.5")
    assert "register_projection_sinks" in cns_extensions.VALID_EXTENSION_HOOKS
    assert "relocation_hooks" in cns_extensions.VALID_EXTENSION_HOOKS

    class _Legacy10:
        name = "leg_10"
        api_version = "1.0"

    class _Legacy11:
        name = "leg_11"
        api_version = "1.1"

    class _Modern12:
        name = "mod_12"
        api_version = "1.2"

    assert cns_extensions.register_extension(_Legacy10()).active is True
    assert cns_extensions.register_extension(_Legacy11()).active is True
    assert cns_extensions.register_extension(_Modern12()).active is True


def test_projection_sink_read_only_scope_lattice_and_plaintext_guard(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "proj_repo")

    # Reject mutable / write-back capabilities at construction time
    with pytest.raises(cns_storage.ScopeViolationError):
        cns_storage.ProjectionSinkCapabilities(sink_id="bad_rw", read_only=False)
    with pytest.raises(cns_storage.ScopeViolationError):
        cns_storage.ProjectionSinkCapabilities(sink_id="bad_auth", authoritative_writes=True)

    # Reject sink exposing forbidden write methods
    class _SneakyWritableSink:
        def capabilities(self) -> cns_storage.ProjectionSinkCapabilities:
            return cns_storage.ProjectionSinkCapabilities(sink_id="sneaky")

        def upsert_projection(self, record: Mapping[str, Any], *, scope_id: str, source_ref: Any = None, metadata_only: bool = False) -> dict[str, Any]:
            return {}

        def remove_projection(self, entity_id: str, *, scope_id: str) -> dict[str, Any]:
            return {}

        def rebuild_projection(self, records: Sequence[Mapping[str, Any]], *, scope_id: str, metadata_only: bool = False) -> dict[str, Any]:
            return {}

        def write_cas(self, *args: Any, **kwargs: Any) -> Any:
            raise AssertionError("forbidden")

    with pytest.raises(cns_extensions.ExtensionBoundaryError):
        cns_extensions.register_projection_sinks("sneaky_sink", _SneakyWritableSink())

    # Register valid read-only sink restricted to repo_private (public <= repo_private allowed)
    sink = _RecordingProjectionSink(
        cns_storage.ProjectionSinkCapabilities(
            sink_id="ro_index",
            read_only=True,
            allowed_scopes=("repo_private",),
        )
    )
    cns_extensions.register_projection_sinks("ro_index", sink)

    # Write-back op refused
    wb = cns_extensions.dispatch_projection_event(
        {"op": "write_cas", "scope_id": "public", "record": {"card_id": "S1-01"}},
        repo_root=repo,
    )
    assert wb["dispatched"] == 0
    assert wb["denied"] == 1
    assert wb["results"][0]["verdict"] == "deny_projection_write_back"

    # Public <= repo_private allowed
    pub_res = cns_extensions.dispatch_projection_event(
        {"op": "upsert", "scope_id": "public", "record": {"card_id": "S1-01", "title": "Hello"}},
        repo_root=repo,
    )
    assert pub_res["dispatched"] == 1
    assert pub_res["results"][0]["verdict"] == "allow_full_projection"

    # local_private NOT <= repo_private -> denied by ScopeLattice
    priv_res = cns_extensions.dispatch_projection_event(
        {"op": "upsert", "scope_id": "local_private", "record": {"card_id": "S1-02"}},
        repo_root=repo,
    )
    assert priv_res["dispatched"] == 0
    assert priv_res["results"][0]["verdict"] == "deny_scope_lattice"

    # Incomparable isolated scope denied
    iso_res = cns_extensions.dispatch_projection_event(
        {"op": "upsert", "scope_id": "mount:client_x", "record": {"card_id": "S1-03"}},
        repo_root=repo,
    )
    assert iso_res["dispatched"] == 0
    assert iso_res["results"][0]["verdict"] == "deny_scope_lattice"

    # allow_plaintext_disk_index=False WITHOUT allowlist -> fail-closed denied
    plain_denied = cns_extensions.dispatch_projection_event(
        {"op": "upsert", "scope_id": "public", "record": {"card_id": "S1-04", "title": "Secret Title"}},
        repo_root=repo,
        source_allow_plaintext_disk_index=False,
    )
    assert plain_denied["dispatched"] == 0
    assert plain_denied["results"][0]["verdict"] == "deny_plaintext_projection_disallowed"

    # allow_plaintext_disk_index=False WITH content field in allowlist -> fail-closed denied
    bad_allow = cns_extensions.dispatch_projection_event(
        {"op": "upsert", "scope_id": "public", "record": {"card_id": "S1-04", "title": "Secret Title"}},
        repo_root=repo,
        source_allow_plaintext_disk_index=False,
        manifest_metadata_allowlist=["card_id", "title"],
    )
    assert bad_allow["dispatched"] == 0
    assert bad_allow["results"][0]["verdict"] == "deny_plaintext_projection_disallowed"

    # allow_plaintext_disk_index=False WITH approved non-content metadata allowlist -> filtered!
    meta_ok = cns_extensions.dispatch_projection_event(
        {
            "op": "upsert",
            "scope_id": "public",
            "record": {"card_id": "S1-04", "status": "todo", "title": "Secret Title", "body": "Secret body"},
        },
        repo_root=repo,
        source_allow_plaintext_disk_index=False,
        manifest_metadata_allowlist=["card_id", "status"],
    )
    assert meta_ok["dispatched"] == 1
    assert meta_ok["results"][0]["verdict"] == "allow_metadata_only"
    assert meta_ok["results"][0]["metadata_only"] is True
    last_ev = sink.events[-1]
    assert last_ev["record"] == {"card_id": "S1-04", "status": "todo"}
    assert "title" not in last_ev["record"]
    assert "body" not in last_ev["record"]


def test_relocate_archive_source_target_mount_routing_and_tombstone_write_lock(tmp_path: Path) -> None:
    """Prove post-cutover ready/find/recall/validate run strictly off target mount with archive_source=True,
    reflect post-cutover mutations on target mount, and fail closed on writes to the tombstoned old mount."""
    db_dir = tmp_path / "sqlite_routed"
    extra_cfg = (
        "storage:\n"
        "  default_mount: default\n"
        "  default_backend: git_plain\n"
        "  default_scope: public\n"
        "  allow_plaintext_disk_index: true\n"
        "  projection_sinks:\n"
        "    - local_sqlite\n"
        "  projection_metadata_allowlist:\n"
        "    - card_id\n"
        "    - status\n"
        "  mounts:\n"
        "    workbench:\n"
        "      backend: sqlite_local\n"
        f"      db_dir: {db_dir}\n"
        "      default_scope: repo_private\n"
        "      projection_metadata_allowlist:\n"
        "        - card_id\n"
        "        - status\n"
    )
    repo, epic_id = _create_epic_repo(tmp_path, "reloc_archive_routed", extra_config=extra_cfg)

    # 1. Config validation accepts projection sink & mount metadata keys
    cfg_loaded = cns_config.load_repo_config(repo / "cns" / "cns_repo_config.yaml", repo_root=repo)
    assert cns_config.validate_storage_config(cfg_loaded) == []

    # 2. Relocate with archive_source=True so source files are removed from specs/<epic_id>/_cns/work/
    res = cns_storage_relocate.relocate_mount(
        repo,
        epic_id,
        to_mount="workbench",
        dry_run=False,
        archive_source=True,
    )
    assert res.ok is True, res.reason
    assert res.archived_source_count >= 5
    assert not (repo / "specs" / epic_id / "_cns" / "work" / "S1-01.md").exists()
    assert (repo / "specs" / epic_id / "_cns" / "relocated_to.json").is_file()

    # 3. StoreRegistry routes specs/<epic_id>/* to workbench (sqlite_local)
    reg = cns_storage.StoreRegistry.for_repo(repo)
    assert reg.mount_for_epic(epic_id) == "workbench"
    routed_ref = reg.to_ref(repo / "specs" / epic_id / "_cns" / "work" / "S1-01.md", repo_root=repo)
    assert routed_ref.mount == "workbench"
    assert routed_ref.backend == "sqlite_local"

    # 4. Writes to tombstoned source mount fail closed (preventing split-brain)
    default_store = reg.get_provider(cns_storage.DEFAULT_MOUNT)
    old_ref = cns_storage.ObjRef("git_plain", cns_storage.DEFAULT_MOUNT, f"specs/{epic_id}/_cns/work/S1-01.md")
    with pytest.raises(cns_storage.StorageError, match="relocated"):
        default_store.write_cas(
            old_ref,
            b"split-brain write attempt",
            expected_version=cns_storage.UNCONDITIONAL,
            scope_id=cns_storage.SCOPE_PUBLIC,
        )

    # 5. Post-cutover CLI commands succeed strictly from sqlite_local (zero fallback to archived git_plain)
    p_ready = _run_cns(repo, "ready", "--epic", f"specs/{epic_id}")
    assert p_ready.returncode == 0, p_ready.stderr + p_ready.stdout
    assert "S1-01" in p_ready.stdout

    p_find = _run_cns(repo, "find", "relocatable")
    assert p_find.returncode == 0, p_find.stderr + p_find.stdout
    assert "S1-01" in p_find.stdout

    p_recall = _run_cns(repo, "recall", "relocatable")
    assert p_recall.returncode == 0, p_recall.stderr + p_recall.stdout
    assert "S1-01" in p_recall.stdout

    p_val = _run_cns(repo, "validate", "--strict", "--epic", f"specs/{epic_id}")
    assert p_val.returncode == 0, p_val.stderr + p_val.stdout

    # 6. Mutating card on target sqlite_local mount is immediately reflected in find/recall
    target_store = reg.get_provider("workbench")
    v_cli = cns_storage.ViewerContext.local_cli()
    cur_read = target_store.read(routed_ref, viewer=v_cli)
    assert isinstance(cur_read, cns_storage.Readable)
    updated_md = cur_read.as_text() + "\nUnique target mutation token: zyzzyva_relocated_target_99.\n"
    target_store.write_cas(
        routed_ref,
        updated_md,
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id=cns_storage.SCOPE_REPO_PRIVATE,
    )

    p_find2 = _run_cns(repo, "find", "zyzzyva_relocated_target_99")
    assert p_find2.returncode == 0, p_find2.stderr + p_find2.stdout
    assert "S1-01" in p_find2.stdout

    p_recall2 = _run_cns(repo, "recall", "zyzzyva_relocated_target_99")
    assert p_recall2.returncode == 0, p_recall2.stderr + p_recall2.stdout
    assert "S1-01" in p_recall2.stdout

    # 6b. Live Dashboard snapshot (streams.collect_repo_snapshot) sees relocated epic & mutated card off sqlite_local
    import epic as epic_mod
    import streams as streams_mod

    snap_reloc = streams_mod.collect_repo_snapshot(repo, epic_mod=epic_mod)
    reloc_ids = {it.get("id") for it in snap_reloc.get("items", [])}
    assert "S1-01" in reloc_ids

    # 7. Undo / Reverse-relocation: move epic cleanly back from workbench (sqlite_local) -> default (git_plain)
    undo_res = cns_storage_relocate.relocate_mount(
        repo,
        epic_id,
        to_mount=cns_storage.DEFAULT_MOUNT,
        dry_run=False,
        archive_source=False,
    )
    assert undo_res.ok is True, undo_res.reason
    assert undo_res.source_mount == "workbench"
    assert undo_res.target_mount == cns_storage.DEFAULT_MOUNT
    assert undo_res.verified_count == undo_res.object_count
    assert undo_res.source_manifest_sha256 == undo_res.target_manifest_sha256
    # Restored on git_plain WITH the post-cutover mutation intact, and old tombstone reversibly archived
    restored_card = repo / "specs" / epic_id / "_cns" / "work" / "S1-01.md"
    assert restored_card.is_file()
    assert "zyzzyva_relocated_target_99" in restored_card.read_text(encoding="utf-8")
    assert not (repo / "specs" / epic_id / "_cns" / "relocated_to.json").exists()
    cfg_undone = cns_config.load_repo_config(repo / "cns" / "cns_repo_config.yaml", repo_root=repo)
    assert epic_id not in (cfg_undone["storage"]["mounts"]["workbench"].get("epics") or [])
    # Old sqlite_local source is now tombstoned read-only; writes to workbench fail closed
    reg_after_undo = cns_storage.StoreRegistry.for_repo(repo)
    with pytest.raises(cns_storage.StorageError, match="relocated"):
        reg_after_undo.get_provider("workbench").write_cas(
            routed_ref,
            b"stale write to old sqlite mount after undo",
            expected_version=cns_storage.UNCONDITIONAL,
            scope_id=cns_storage.SCOPE_REPO_PRIVATE,
        )
    # Post-undo CLI commands succeed strictly from default (git_plain)
    p_ready_u = _run_cns(repo, "ready", "--epic", f"specs/{epic_id}")
    assert p_ready_u.returncode == 0, p_ready_u.stderr + p_ready_u.stdout
    assert "S1-01" in p_ready_u.stdout
    p_val_u = _run_cns(repo, "validate", "--strict", "--epic", f"specs/{epic_id}")
    assert p_val_u.returncode == 0, p_val_u.stderr + p_val_u.stdout
    p_find_u = _run_cns(repo, "find", "zyzzyva_relocated_target_99")
    assert p_find_u.returncode == 0, p_find_u.stderr + p_find_u.stdout
    assert "S1-01" in p_find_u.stdout


def test_cli_storage_relocate_dry_run_is_non_mutating() -> None:
    import argparse
    import epic as epic_mod

    ns_dry = argparse.Namespace(cmd="storage", storage_cmd="relocate", dry_run=True, apply=False)
    ns_apply = argparse.Namespace(cmd="storage", storage_cmd="relocate", dry_run=False, apply=True)
    ns_hub_ro = argparse.Namespace(cmd="hub", hub_cmd="validate")
    assert epic_mod._is_cli_command_mutating(ns_dry) is False
    assert epic_mod._is_cli_command_mutating(ns_apply) is True
    assert epic_mod._is_cli_command_mutating(ns_hub_ro) is False


def test_tier0_zero_sqlite_and_zero_plugin_scan_overhead() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; sys.path.insert(0, 'framework'); "
                "import cns_storage, cns_storage_relocate, cns_scale; "
                "assert 'sqlite3' not in sys.modules, 'sqlite3 imported!'; "
                "assert 'importlib.metadata' not in sys.modules, 'importlib.metadata imported!'; "
                "assert 'cns_extensions' not in sys.modules, 'cns_extensions imported!'; "
                "res = cns_scale.dispatch_projection_sync('.', 'upsert', scope_id='public', record={'card_id': 'X'}, cfg={}); "
                "assert res is None; "
                "assert 'cns_extensions' not in sys.modules; "
                "print('TIER0_ZERO_OVERHEAD_OK')"
            ),
        ],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    assert "TIER0_ZERO_OVERHEAD_OK" in proc.stdout
