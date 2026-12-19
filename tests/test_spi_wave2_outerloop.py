"""Wave-2 S2-01 Part B Storage SPI parity tests: autopilot kernel, init, and publish_audit.

Proves ``framework/cns_autopilot_kernel.py``, ``framework/cns_init.py``, and
``framework/cns_publish_audit.py`` operate cleanly across ``git_plain``,
``companion_git``, and ``sqlite_local`` with:
  - Fail-closed 3-state reads (``Readable | Redacted | Locked``; never coerced to ``""``)
  - ``0o600`` private permissions on POSIX backends
  - Explicit ``non_git_mount`` Plane-2 capability reporting and zero ``git`` subprocess calls on ``sqlite_local``
  - Per-epic lock isolation (disjoint parallel, same-epic blocked, clean release)
  - Zero ``sqlite3`` import overhead on routine ``git_plain`` imports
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
SCRIPTS = ROOT / "scripts"
for _p in (ROOT, FRAMEWORK, SCRIPTS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import cns_autopilot_kernel as kernel  # noqa: E402
import cns_clients  # noqa: E402
import cns_init  # noqa: E402
import cns_publish_audit  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_companion_git  # noqa: E402
import cns_storage_git  # noqa: E402
import cns_storage_sqlite  # noqa: E402


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )


def _make_git_repo(tmp_path: Path, name: str) -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "tester@users.noreply.github.com")
    _git(repo, "config", "commit.gpgsign", "false")
    (repo / "README.md").write_text("# Sample Repo\n\nPublic docs.\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "initial commit")
    return repo


def _make_backend(tmp_path: Path, backend: str) -> tuple[Path, Any, str]:
    if backend == "git_plain":
        root = _make_git_repo(tmp_path, "git_plain_repo")
        store = cns_storage_git.GitPlainStore(root, mount_id="default")
        return root, store, "default"
    if backend == "companion_git":
        primary = _make_git_repo(tmp_path, "primary_repo")
        comp_root = tmp_path / "companion_mount"
        comp_root.mkdir(parents=True, exist_ok=True)
        _git(comp_root, "init", "-b", "main")
        _git(comp_root, "config", "user.name", "Test User")
        _git(comp_root, "config", "user.email", "tester@users.noreply.github.com")
        _git(comp_root, "config", "commit.gpgsign", "false")
        (comp_root / "README.md").write_text("# Companion Repo\n", encoding="utf-8")
        _git(comp_root, "add", "README.md")
        _git(comp_root, "commit", "-m", "init companion")
        store = cns_storage_companion_git.CompanionGitStore(
            comp_root,
            mount_id="comp_m1",
            primary_repo_root=primary,
            default_scope=cns_storage.SCOPE_REPO_PRIVATE,
        )
        return comp_root, store, "comp_m1"
    if backend == "sqlite_local":
        root = tmp_path / "sqlite_virtual_root"
        root.mkdir(parents=True, exist_ok=True)
        store = cns_storage_sqlite.SqliteLocalStore(
            mount_id="sql_m1",
            repo_root=root,
            in_memory=True,
            default_scope=cns_storage.SCOPE_REPO_PRIVATE,
        )
        return root, store, "sql_m1"
    raise ValueError(f"Unknown backend: {backend}")


class _RedactingStoreProxy:
    """Minimal ArtifactStoreProvider wrapper returning Redacted for a target logical key."""

    def __init__(self, inner: Any, redacted_key: str) -> None:
        self._inner = inner
        self._redacted_key = redacted_key
        self.mount_id = getattr(inner, "mount_id", "default")

    def capabilities(self) -> Any:
        return self._inner.capabilities()

    def read(self, ref: Any, *, viewer: Any, max_bytes: int | None = None) -> Any:
        if ref.logical_key == self._redacted_key:
            return cns_storage.Redacted(
                ref=ref,
                scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
                summary_meta={"kind": "synthetic"},
                reason="redacted_by_policy",
            )
        return self._inner.read(ref, viewer=viewer, max_bytes=max_bytes)

    def read_blob(self, ref: Any, *, viewer: Any) -> Any:
        return self.read(ref, viewer=viewer)

    def list_refs(self, prefix: Any, *, viewer: Any, recursive: bool = True) -> Any:
        return self._inner.list_refs(prefix, viewer=viewer, recursive=recursive)

    def write_cas(self, *args: Any, **kwargs: Any) -> Any:
        return self._inner.write_cas(*args, **kwargs)

    def append_record(self, *args: Any, **kwargs: Any) -> Any:
        return self._inner.append_record(*args, **kwargs)

    def write_blob(self, *args: Any, **kwargs: Any) -> Any:
        return self._inner.write_blob(*args, **kwargs)

    def lease_provider(self) -> Any:
        return self._inner.lease_provider()


# ---------------------------------------------------------------------------
# 1. Autopilot Kernel Parity
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("backend", ["git_plain", "companion_git", "sqlite_local"])
def test_autopilot_results_ledger_and_json_state_parity(tmp_path: Path, backend: str) -> None:
    root, store, mount_id = _make_backend(tmp_path, backend)
    is_posix = bool(store.capabilities().posix_path_backed)
    lp = store.lease_provider() if hasattr(store, "lease_provider") else None

    ledger = kernel.ResultsLedger(root, max_entries=3, store=store, lease_provider=lp)
    e1 = ledger.record_outcome("win", epic_id="EPIC_010_TST", card_id="S1-01", summary="ok 1")
    e2 = ledger.record_outcome("loss", epic_id="EPIC_010_TST", card_id="S1-02", summary="err 2")
    e3 = ledger.record_outcome("win", epic_id="EPIC_010_TST", card_id="S1-03", summary="ok 3")
    e4 = ledger.record_outcome("win", epic_id="EPIC_010_TST", card_id="S1-04", summary="ok 4")
    assert [e1["seq"], e2["seq"], e3["seq"], e4["seq"]] == [1, 2, 3, 4]

    loaded = ledger.load()
    assert len(loaded["entries"]) == 3
    assert [e["seq"] for e in loaded["entries"]] == [2, 3, 4]
    assert loaded["total_wins"] == 3
    assert loaded["total_losses"] == 1

    tomb = ledger.tombstone_cards(["S1-02"], "D-20261218-01", epic_id="EPIC_010_TST", reason="rollback")
    assert tomb["tombstoned_count"] == 1

    if is_posix and os.name != "nt":
        assert stat.S_IMODE(ledger.path.stat().st_mode) == 0o600
    elif not is_posix:
        assert not (root / ".cns-local" / "results_ledger.json").exists()
        assert not (root / ".eos-local" / "results_ledger.json").exists()

    # Journal / reservation / budget JSON round-trip with 0o600 on POSIX
    payload = {"reserved_usd": 1.25, "budget_cap_usd": 5.0, "kill_switch": False}
    written = kernel._write_eos_local_json_0600(root, "budget_state.json", payload, store=store)
    roundtrip = kernel._read_eos_local_json(root, "budget_state.json", {}, store=store)
    assert roundtrip == payload
    if is_posix and os.name != "nt":
        assert stat.S_IMODE(written.stat().st_mode) == 0o600

    # Per-epic lock isolation: disjoint epics parallel, same epic blocked, clean release
    ok1, h1, _p1 = kernel.acquire_epic_autopilot_lock(
        root, epic_id="EPIC_010_AAA", store=store, lease_provider=lp, mount_id=mount_id
    )
    ok2, h2, _p2 = kernel.acquire_epic_autopilot_lock(
        root, epic_id="EPIC_020_BBB", store=store, lease_provider=lp, mount_id=mount_id
    )
    ok_dup, h_dup, _ = kernel.acquire_epic_autopilot_lock(
        root, epic_id="EPIC_010_AAA", store=store, lease_provider=lp, mount_id=mount_id
    )
    assert ok1 is True
    assert ok2 is True
    assert ok_dup is False
    assert h_dup is None
    kernel.release_epic_autopilot_lock(h1)
    kernel.release_epic_autopilot_lock(h2)

    ok_reacquire, h3, _ = kernel.acquire_epic_autopilot_lock(
        root, epic_id="EPIC_010_AAA", store=store, lease_provider=lp, mount_id=mount_id
    )
    assert ok_reacquire is True
    kernel.release_epic_autopilot_lock(h3)


def test_autopilot_kernel_fail_closed_locked_and_redacted(tmp_path: Path) -> None:
    root, store, mount_id = _make_backend(tmp_path, "sqlite_local")
    lp = store.lease_provider()
    pub_viewer = cns_storage.ViewerContext.public_only()

    ledger = kernel.ResultsLedger(root, store=store, lease_provider=lp)
    ledger.record_outcome("win", epic_id="EPIC_010_TST", card_id="S1-01", summary="private win")

    # Locked viewer must raise ArtifactLockedError rather than returning empty default
    locked_ledger = kernel.ResultsLedger(root, store=store, viewer=pub_viewer, lease_provider=lp)
    with pytest.raises(cns_storage.ArtifactLockedError):
        locked_ledger.load()

    with pytest.raises(cns_storage.ArtifactLockedError):
        kernel._read_eos_local_json(root, "results_ledger.json", {}, store=store, viewer=pub_viewer)

    # Redacted proxy must raise ArtifactRedactedError rather than coercing to ""
    red_store = _RedactingStoreProxy(store, ".cns-local/results_ledger.json")
    with pytest.raises(cns_storage.ArtifactRedactedError):
        kernel._read_eos_local_json(
            root, "results_ledger.json", {}, store=red_store, viewer=cns_storage.ViewerContext.local_cli()
        )

    # Status log unlocked must fail closed on Locked artifacts AND filter append_log by scope
    status_ref = cns_storage.ObjRef(
        backend="sqlite_local",
        mount=mount_id,
        logical_key=f".cns-local/{kernel.AUTOPILOT_STATUS_LOG_FILENAME}",
    )
    store.write_cas(
        status_ref,
        json.dumps({"seq": 1, "status": "ok"}) + "\n",
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
    )
    with pytest.raises(cns_storage.ArtifactLockedError):
        kernel._read_status_log_unlocked(root, store=store, viewer=pub_viewer)
    assert len(kernel._read_status_log_unlocked(root, store=store, viewer=cns_storage.ViewerContext.local_cli())) == 1

    # Also verify append_record + read_append_log scope isolation
    append_ref = cns_storage.ObjRef(
        backend="sqlite_local",
        mount=mount_id,
        logical_key=".cns-local/autopilot_append_only.jsonl",
    )
    store.append_record(append_ref, {"seq": 1, "status": "priv"}, scope_id=cns_storage.SCOPE_LOCAL_PRIVATE)
    assert store.read_append_log(append_ref, viewer=pub_viewer) == []
    assert len(store.read_append_log(append_ref, viewer=cns_storage.ViewerContext.local_cli())) == 1


# ---------------------------------------------------------------------------
# 2. Init & Profile Upgrade Parity
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("backend", ["git_plain", "companion_git", "sqlite_local"])
def test_init_hints_and_profile_upgrade_parity(tmp_path: Path, backend: str) -> None:
    root, store, mount_id = _make_backend(tmp_path, backend)
    is_posix = bool(store.capabilities().posix_path_backed)
    cfg_rel = "cns/cns_repo_config.yaml"
    cfg_yaml = "repo_id: sample\nadoption:\n  profile: light\nskeptic:\n  require_different_model_family: false\n"

    if is_posix:
        cfg_file = root / cfg_rel
        cfg_file.parent.mkdir(parents=True, exist_ok=True)
        cfg_file.write_text(cfg_yaml, encoding="utf-8")
    else:
        cfg_ref = cns_storage.ObjRef(backend="sqlite_local", mount=mount_id, logical_key=cfg_rel)
        store.write_cas(cfg_ref, cfg_yaml, expected_version=cns_storage.UNCONDITIONAL, scope_id=cns_storage.SCOPE_PUBLIC)

    # Hints round-trip
    saved_loc = cns_init._save_hints_state(
        root,
        {"schema_version": 1, "global_last_shown_epoch": 123.0, "hints": {"cross_model_qa": {"dismissed": True}}},
        store=store,
    )
    loaded_hints = cns_init.load_hints_state(root, store=store)
    assert loaded_hints["hints"]["cross_model_qa"]["dismissed"] is True
    if is_posix and os.name != "nt":
        assert stat.S_IMODE(Path(str(saved_loc)).stat().st_mode) == 0o600

    # Profile upgrade dry-run & apply with backup
    preview = cns_init.upgrade_repo_profile(root, "full", apply=False, store=store)
    assert preview["ok"] is True
    assert preview["applied"] is False
    assert preview["before_profile"] == "light"
    assert preview["target_profile"] == "full"

    applied = cns_init.upgrade_repo_profile(root, "full", apply=True, store=store)
    assert applied["ok"] is True
    assert applied["applied"] is True
    assert applied["cards_deleted"] == 0
    assert applied["backup_path"] is not None
    if is_posix and os.name != "nt":
        assert stat.S_IMODE(Path(applied["backup_path"]).stat().st_mode) == 0o600
    else:
        assert str(applied["backup_path"]).startswith(f"cns://sqlite_local/{mount_id}/.cns-local/profile_backup_")

    # Verify xray_repo runs cleanly with store (and skips git on sqlite_local)
    xray = cns_init.xray_repo(root, store=store)
    assert xray["repo_root"] == str(root.resolve())
    if not is_posix:
        assert xray["is_git"] is False


def test_init_roundtrip_and_reversible_uninstall(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path, "init_roundtrip")
    home = tmp_path / "home"
    home.mkdir(parents=True)
    orig_agents = "# My Rules\n\nKeep tests green.\n"
    (repo / "AGENTS.md").write_text(orig_agents, encoding="utf-8")

    res = cns_init.run_repo_init(repo, yes=True, profile="light", home_dir=home, is_tty=False, no_open=True)
    assert res["ok"] is True
    assert (repo / "cns" / "cns_repo_config.yaml").is_file()
    assert (repo / "specs" / "CNS_HOME.md").is_file()
    assert cns_clients.CNS_MARKER_START in (repo / "AGENTS.md").read_text(encoding="utf-8")

    # --uninstall restores AGENTS.md byte-for-byte, removes cns/, preserves specs/
    un = cns_init.run_repo_init(repo, uninstall=True, home_dir=home, is_tty=False)
    assert un["ok"] is True
    assert (repo / "AGENTS.md").read_text(encoding="utf-8") == orig_agents
    assert not (repo / "cns").exists()
    assert (repo / "specs" / "CNS_HOME.md").is_file()


def test_init_fail_closed_on_locked_hints(tmp_path: Path) -> None:
    root, store, _mount_id = _make_backend(tmp_path, "sqlite_local")
    cns_init._save_hints_state(
        root,
        {"schema_version": 1, "global_last_shown_epoch": 1.0, "hints": {}},
        store=store,
    )
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_init.load_hints_state(root, store=store, viewer=cns_storage.ViewerContext.public_only())


# ---------------------------------------------------------------------------
# 3. Publish Audit Parity & Zero-Git-Subprocess on sqlite_local
# ---------------------------------------------------------------------------


def test_publish_audit_sqlite_local_non_git_mount_and_zero_git_subprocesses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, store, mount_id = _make_backend(tmp_path, "sqlite_local")
    fake_secret = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    store.write_cas(
        cns_storage.ObjRef(backend="sqlite_local", mount=mount_id, logical_key="README.md"),
        "# Clean Public Doc\n\nNo secrets here.\n",
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id=cns_storage.SCOPE_PUBLIC,
    )
    store.write_cas(
        cns_storage.ObjRef(backend="sqlite_local", mount=mount_id, logical_key="app/config.py"),
        f'TOKEN = "{fake_secret}"\n',
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id=cns_storage.SCOPE_PUBLIC,
    )
    store.write_cas(
        cns_storage.ObjRef(backend="sqlite_local", mount=mount_id, logical_key="internal_note.md"),
        "---\nvisibility: local_private\n---\nSensitive internal note.\n",
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
    )

    git_calls: list[list[str]] = []
    orig_run = subprocess.run

    def _spy_run(cmd: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(cmd, (list, tuple)) and cmd and str(cmd[0]) == "git":
            git_calls.append([str(c) for c in cmd])
        return orig_run(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", _spy_run)

    report = cns_publish_audit.run_publish_audit(root, store=store, viewer=cns_storage.ViewerContext.local_cli())
    assert git_calls == [], f"Unexpected git subprocess call(s) on sqlite_local: {git_calls}"
    assert report["is_git_repo"] is False
    assert report["capability_status"] == "non_git_mount"
    assert report["planes"]["plane2_git_history"]["capability_status"] == "non_git_mount"
    assert report["planes"]["plane3_git_metadata"]["capability_status"] == "non_git_mount"

    p2_codes = {item["code"] for item in report["findings"]["P2"]}
    assert "PLANE2_NON_GIT_MOUNT" in p2_codes

    p0_codes = {item["code"] for item in report["findings"]["P0"]}
    assert "RAW_SECRET_TRACKED" in p0_codes
    assert "LOCAL_PRIVATE_CARD_TRACKED" in p0_codes
    assert str(report["report_path"]).startswith(f"cns://sqlite_local/{mount_id}/.cns-local/publish_audit_")

    summary = cns_publish_audit.format_publish_audit_report(report)
    assert "non_git_mount" in summary

    # Fail-closed Locked check: _read_text_bounded raises directly (never coerces to "")
    locked_ref = cns_storage.ObjRef(backend="sqlite_local", mount=mount_id, logical_key="internal_note.md")
    with pytest.raises(cns_storage.ArtifactLockedError):
        cns_publish_audit._read_text_bounded(
            locked_ref,
            1024 * 1024,
            repo_root=root,
            store=store,
            viewer=cns_storage.ViewerContext.public_only(),
        )

    red_store = _RedactingStoreProxy(store, "internal_note.md")
    with pytest.raises(cns_storage.ArtifactRedactedError):
        cns_publish_audit._read_text_bounded(
            locked_ref,
            1024 * 1024,
            repo_root=root,
            store=red_store,
            viewer=cns_storage.ViewerContext.local_cli(),
        )


@pytest.mark.parametrize("backend", ["git_plain", "companion_git"])
def test_publish_audit_posix_backends(tmp_path: Path, backend: str) -> None:
    root, store, _mount_id = _make_backend(tmp_path, backend)
    report = cns_publish_audit.run_publish_audit(root, store=store, viewer=cns_storage.ViewerContext.local_cli())
    assert report["is_git_repo"] is True
    assert report["counts"]["P0"] == 0
    rp = Path(str(report["report_path"]))
    assert rp.is_file()
    if os.name != "nt":
        assert stat.S_IMODE(rp.stat().st_mode) == 0o600


# ---------------------------------------------------------------------------
# 4. Zero-Overhead Startup Import Check
# ---------------------------------------------------------------------------


def test_outerloop_modules_zero_sqlite_import_overhead() -> None:
    code = (
        "import sys; sys.path.insert(0, 'framework'); "
        "import cns_autopilot_kernel, cns_init, cns_publish_audit; "
        "assert 'sqlite3' not in sys.modules, f'sqlite3 imported: {[k for k in sys.modules if \"sqlite\" in k]}'"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
