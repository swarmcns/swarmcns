"""Zero-overhead CLI gate, persistence/lock AST ratchets, and Lean 4 matrix parity tests (S1-04)."""

from __future__ import annotations

import itertools
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
SCRIPTS = ROOT / "scripts"
LEAN_DIR = ROOT / "formal" / "lean"

for p in (ROOT, FRAMEWORK, SCRIPTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import check_cns_invariants as inv  # noqa: E402
import cns_extensions  # noqa: E402
import cns_storage  # noqa: E402
import export_cns_tables_to_lean as exporter  # noqa: E402


def _make_temp_demo_repo(tmp_path: Path) -> tuple[Path, Path]:
    """Create an isolated git repo with a copy of examples/EPIC_001_DEM so tracked fixtures stay clean."""
    repo = tmp_path / "demo_repo"
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Tester"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "tester@example.com"], check=True)
    (repo / ".gitignore").write_text(".cns-local/\n.cns-board/\n.eos-local/\n.eos-board/\n", encoding="utf-8")
    ep_dir = repo / "examples" / "EPIC_001_DEM"
    shutil.copytree(ROOT / "examples" / "EPIC_001_DEM", ep_dir)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "seed demo epic"], check=True)
    return repo, ep_dir


def _make_synthetic_repo(tmp_path: Path, files: dict[str, str]) -> Path:
    repo = tmp_path / "synth_repo"
    repo.mkdir(parents=True, exist_ok=True)
    for rel, body in files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
    return repo


# ---------------------------------------------------------------------------
# 1. Zero-Overhead Subprocess CLI Gate (status, ready, claim)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("subcmd", ["status", "ready", "claim"])
def test_subprocess_cli_zero_sqlite_zero_mcp_zero_entry_points(tmp_path: Path, subcmd: str) -> None:
    repo, ep_dir = _make_temp_demo_repo(tmp_path)
    fake_home = tmp_path / "isolated_home"
    fake_home.mkdir(parents=True, exist_ok=True)

    if subcmd == "claim":
        argv = ["claim", "S1-01", "--epic", str(ep_dir), "--agent", "worker-zero"]
    else:
        argv = [subcmd, "--epic", str(ep_dir)]

    code = "\n".join(
        [
            "import importlib.metadata as im",
            "import sys",
            "calls = 0",
            "orig_ep = im.entry_points",
            "def counted_ep(*a, **kw):",
            "    global calls",
            "    calls += 1",
            "    return orig_ep(*a, **kw)",
            "im.entry_points = counted_ep",
            f"sys.path.insert(0, {str(FRAMEWORK)!r})",
            "import epic",
            f"rc = epic.main({argv!r})",
            "assert rc == 0, f'unexpected exit code {rc}'",
            "assert 'sqlite3' not in sys.modules, 'sqlite3 leaked into sys.modules'",
            "assert 'cns_mcp' not in sys.modules, 'cns_mcp leaked into sys.modules'",
            "assert 'cns_extensions' not in sys.modules, 'cns_extensions leaked into sys.modules'",
            "assert calls == 0, f'importlib.metadata.entry_points() called {calls} times'",
            "print('ZERO_OVERHEAD_OK')",
        ]
    )
    env = os.environ.copy()
    env["HOME"] = str(fake_home)
    env["CNS_GLOBAL_HOME"] = str(fake_home / ".cns")
    env.pop("CNS_GLOBAL_SETTINGS_PATH", None)

    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(repo),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "ZERO_OVERHEAD_OK" in proc.stdout


# ---------------------------------------------------------------------------
# 2. Persistence-Sink, SQLite, Startup Import & Cache-Keying AST Ratchets
# ---------------------------------------------------------------------------


def test_storage_spi_persistence_ratchet_passes_on_real_repo() -> None:
    errors: list[str] = []
    inv.check_storage_spi_persistence_ratchet(errors, repo_root=ROOT)
    assert errors == []


def test_persistence_ratchet_rejects_raw_io_in_new_module(tmp_path: Path) -> None:
    repo = _make_synthetic_repo(
        tmp_path,
        {
            "framework/new_feature.py": (
                "from pathlib import Path\n"
                "def load_it(p: Path) -> str:\n"
                "    return p.read_text(encoding='utf-8')\n"
            ),
        },
    )
    errors: list[str] = []
    inv.check_storage_spi_persistence_ratchet(errors, repo_root=repo)
    assert any("raw-IO ratchet violation" in err and "framework/new_feature.py" in err for err in errors)


def test_persistence_ratchet_rejects_debt_increase_in_legacy_module(tmp_path: Path) -> None:
    # framework/cns_ambient.py currently has raw ceiling = 1 and atomic ceiling = 1
    repo = _make_synthetic_repo(
        tmp_path,
        {
            "framework/cns_ambient.py": (
                "from pathlib import Path\n"
                "def f(p: Path) -> None:\n"
                "    _ = p.read_text()\n"
                "    _ = p.write_text('more')\n"
            ),
        },
    )
    errors: list[str] = []
    inv.check_storage_spi_persistence_ratchet(errors, repo_root=repo)
    assert any("raw-IO ratchet violation" in err and "framework/cns_ambient.py" in err for err in errors)


def test_persistence_ratchet_rejects_atomic_bypass_and_allows_exempt_primitives(tmp_path: Path) -> None:
    repo = _make_synthetic_repo(
        tmp_path,
        {
            "framework/new_writer.py": (
                "from _atomic import atomic_write_text\n"
                "def save(p):\n"
                "    atomic_write_text(p, 'hello')\n"
            ),
            "framework/cns_storage_git.py": (
                "from pathlib import Path\n"
                "from _atomic import atomic_write_text\n"
                "def read_write(p: Path) -> str:\n"
                "    atomic_write_text(p, 'ok')\n"
                "    return p.read_text()\n"
            ),
            "framework/cns_storage_companion_git.py": (
                "from pathlib import Path\n"
                "def read_it(p: Path) -> str:\n"
                "    return p.read_text()\n"
            ),
        },
    )
    errors: list[str] = []
    inv.check_storage_spi_persistence_ratchet(errors, repo_root=repo)
    assert len(errors) == 1
    assert "_atomic bypass ratchet violation" in errors[0]
    assert "framework/new_writer.py" in errors[0]


def test_persistence_ratchet_sqlite_connect_and_startup_import_bans(tmp_path: Path) -> None:
    bad_repo = _make_synthetic_repo(
        tmp_path / "bad",
        {
            "framework/cns_board.py": (
                "import sqlite3\n"
                "def f():\n"
                "    return sqlite3.connect(':memory:')\n"
            ),
            "framework/epic.py": "import sqlite3\n",
            "framework/cns_housekeep.py": "from sqlite3 import connect\n",
            "framework/cns_storage.py": (
                "try:\n"
                "    import sqlite3\n"
                "except ImportError:\n"
                "    sqlite3 = None\n"
            ),
        },
    )
    errors: list[str] = []
    inv.check_storage_spi_persistence_ratchet(errors, repo_root=bad_repo)
    assert any("sqlite3.connect ratchet violation" in e and "framework/cns_board.py" in e for e in errors)
    assert any("startup import violation" in e and "framework/epic.py" in e for e in errors)
    assert any("startup import violation" in e and "framework/cns_housekeep.py" in e for e in errors)
    assert any("startup import violation" in e and "framework/cns_storage.py" in e for e in errors)

    good_repo = _make_synthetic_repo(
        tmp_path / "good",
        {
            "framework/cns_storage_sqlite.py": (
                "import sqlite3\n"
                "def open_db(path):\n"
                "    return sqlite3.connect(path)\n"
            ),
            "framework/cns_housekeep.py": (
                "def read_recall(path):\n"
                "    import sqlite3\n"
                "    return sqlite3.connect(path)\n"
            ),
            "framework/cns_finops_parsers.py": (
                "def parse_db(path):\n"
                "    import sqlite3\n"
                "    return sqlite3.connect(path)\n"
            ),
        },
    )
    good_errors: list[str] = []
    inv.check_storage_spi_persistence_ratchet(good_errors, repo_root=good_repo)
    assert good_errors == []


def test_persistence_ratchet_unkeyed_cache_detection(tmp_path: Path) -> None:
    # Adding a 6th unkeyed cache to streams.py or 2nd to cns_site.py fails; viewer-keyed passes.
    bad_repo = _make_synthetic_repo(
        tmp_path / "bad_cache",
        {
            "framework/streams.py": (
                "_TEXT_CACHE = {}\n"
                "_SPEC_CACHE = {}\n"
                "_CARD_CACHE = {}\n"
                "_DECISIONS_CACHE = {}\n"
                "_EPIC_INGEST_CACHE = {}\n"
                "_EXTRA_UNKEYED_CACHE = {}\n"
                "def f(p, root, max_bytes):\n"
                "    _TEXT_CACHE[(str(p), max_bytes)] = 1\n"
                "    _SPEC_CACHE[str(p)] = 1\n"
                "    _CARD_CACHE[str(p)] = 1\n"
                "    _DECISIONS_CACHE[str(p)] = 1\n"
                "    _EPIC_INGEST_CACHE[(str(root),)] = 1\n"
                "    _EXTRA_UNKEYED_CACHE[str(p)] = 1\n"
            ),
            "framework/cns_site.py": (
                "class Ctx:\n"
                "    def __init__(self):\n"
                "        self.cache = {'lite': {}, 'full': {}}\n"
                "        self.extra_cache = {'lite': {}, 'full': {}}\n"
            ),
        },
    )
    errors: list[str] = []
    inv.check_storage_spi_persistence_ratchet(errors, repo_root=bad_repo)
    assert any("unkeyed-cache ratchet violation" in e and "framework/streams.py" in e for e in errors)
    assert any("unkeyed-cache ratchet violation" in e and "framework/cns_site.py" in e for e in errors)

    good_repo = _make_synthetic_repo(
        tmp_path / "good_cache",
        {
            "framework/streams.py": (
                "_TEXT_CACHE = {}\n"
                "def read_it(p, viewer_clearance_hash, mount_id):\n"
                "    key = (mount_id, viewer_clearance_hash, str(p))\n"
                "    return _TEXT_CACHE.get(key)\n"
            ),
            "framework/cns_site.py": (
                "class Ctx:\n"
                "    def __init__(self):\n"
                "        self.cache = {}\n"
                "    def get_entry(self, mode_key, viewer_clearance_hash):\n"
                "        return self.cache.get((mode_key, viewer_clearance_hash))\n"
            ),
        },
    )
    good_errors: list[str] = []
    inv.check_storage_spi_persistence_ratchet(good_errors, repo_root=good_repo)
    assert good_errors == []


# ---------------------------------------------------------------------------
# 3. Upgraded Lock-Ordering AST Ratchet
# ---------------------------------------------------------------------------


def test_persistence_ratchet_detects_io_open_and_aliased_os_shutil(tmp_path: Path) -> None:
    bad_repo = _make_synthetic_repo(
        tmp_path,
        {
            "framework/io_open_mod.py": (
                "import io\n"
                "def f(p):\n"
                "    return io.open(p, 'r')\n"
            ),
            "framework/from_io_open_mod.py": (
                "from io import open as io_open\n"
                "def f(p):\n"
                "    return io_open(p, 'r')\n"
            ),
            "framework/from_os_unlink_mod.py": (
                "from os import unlink\n"
                "def f(p):\n"
                "    unlink(p)\n"
            ),
            "framework/alias_os_mod.py": (
                "import os as _os\n"
                "def f(a, b):\n"
                "    _os.replace(a, b)\n"
            ),
            "framework/alias_shutil_mod.py": (
                "import shutil as sh\n"
                "def f(a, b):\n"
                "    sh.move(a, b)\n"
            ),
        },
    )
    errors: list[str] = []
    inv.check_storage_spi_persistence_ratchet(errors, repo_root=bad_repo)
    for mod in (
        "framework/io_open_mod.py",
        "framework/from_io_open_mod.py",
        "framework/from_os_unlink_mod.py",
        "framework/alias_os_mod.py",
        "framework/alias_shutil_mod.py",
    ):
        assert any("raw-IO ratchet violation" in e and mod in e for e in errors), (
            f"Expected raw-IO violation for {mod}, got {errors}"
        )


def test_lock_ordering_passes_on_real_repo() -> None:
    errors: list[str] = []
    inv.check_lock_ordering(errors, repo_root=ROOT)
    assert errors == []


def test_lock_ordering_rejects_dynamic_scope_and_nested_epic_lock(tmp_path: Path) -> None:
    repo = _make_synthetic_repo(
        tmp_path,
        {
            "framework/bad_locks.py": (
                "def dyn_pos(leases, m, dyn):\n"
                "    with leases.acquire_mutex(m, dyn):\n"
                "        pass\n"
                "def dyn_kw(leases, m, dyn):\n"
                "    with leases.acquire_mutex(m, scope=dyn):\n"
                "        pass\n"
                "def bad_lit(leases, m):\n"
                "    with leases.acquire_mutex(m, 'unknown_scope'):\n"
                "        pass\n"
                "def nested_epic(ep1, ep2):\n"
                "    with epic_lock(ep1):\n"
                "        with epic_lock(ep2):\n"
                "            pass\n"
                "def nested_mutex_epic(ep1, leases):\n"
                "    with epic_lock(ep1):\n"
                "        with leases.acquire_mutex('m2', scope='epic'):\n"
                "            pass\n"
                "def nested_cross(leases):\n"
                "    with leases.acquire_mutex('m1', 'epic'):\n"
                "        with leases.acquire_mutex('m1', 'board'):\n"
                "            pass\n"
            ),
        },
    )
    errors: list[str] = []
    inv.check_lock_ordering(errors, repo_root=repo)
    assert any("non-literal/dynamic scope forbidden" in e and ":2" in e for e in errors)
    assert any("non-literal/dynamic scope forbidden" in e and ":5" in e for e in errors)
    assert any("unrecognized scope literal 'unknown_scope'" in e and ":8" in e for e in errors)
    assert any("Nested same-kind lock (epic_lock -> epic_lock)" in e and ":12" in e for e in errors)
    assert any("Nested same-kind lock (epic_lock -> epic_lock)" in e and ":16" in e for e in errors)
    assert any("Nested cross-lock (epic_lock -> board_lock)" in e and ":20" in e for e in errors)


def test_lock_ordering_allows_valid_repo_claim_to_epic_and_board_mutex(tmp_path: Path) -> None:
    repo = _make_synthetic_repo(
        tmp_path,
        {
            "framework/good_locks.py": (
                "def valid_claim(root, ep):\n"
                "    with _repo_claim_lock(root):\n"
                "        with epic_lock(ep):\n"
                "            pass\n"
                "def valid_mutex_claim(leases, m):\n"
                "    with leases.acquire_mutex(m, 'repo_claim'):\n"
                "        with leases.acquire_mutex(m, scope='epic'):\n"
                "            pass\n"
                "def valid_board(leases, m):\n"
                "    with leases.acquire_mutex(m, 'board'):\n"
                "        pass\n"
            ),
        },
    )
    errors: list[str] = []
    inv.check_lock_ordering(errors, repo_root=repo)
    assert errors == []


def test_lock_ordering_async_with_and_enter_context_bypass(tmp_path: Path) -> None:
    repo = _make_synthetic_repo(
        tmp_path,
        {
            "framework/bad_async_and_ec.py": (
                "import contextlib\n"
                "async def bad_async_nested(ep1, ep2):\n"
                "    async with epic_lock(ep1):\n"
                "        async with epic_lock(ep2):\n"
                "            pass\n"
                "async def bad_async_mixed(ep1, leases):\n"
                "    async with epic_lock(ep1):\n"
                "        with leases.acquire_mutex('m', scope='epic'):\n"
                "            pass\n"
                "def bad_ec_epic(ep):\n"
                "    with contextlib.ExitStack() as stack:\n"
                "        stack.enter_context(epic_lock(ep))\n"
                "def bad_ec_mutex_pos(leases):\n"
                "    with contextlib.ExitStack() as stack:\n"
                "        stack.enter_context(leases.acquire_mutex('m', 'epic'))\n"
                "def bad_ec_mutex_kw(leases):\n"
                "    with contextlib.ExitStack() as stack:\n"
                "        stack.enter_context(leases.acquire_mutex('m', scope='epic'))\n"
            ),
            "framework/good_multi_mount.py": (
                "import contextlib\n"
                "def acquire_multi_mount_mutexes(epics, leases):\n"
                "    with contextlib.ExitStack() as stack:\n"
                "        for ep in epics:\n"
                "            stack.enter_context(epic_lock(ep))\n"
                "        stack.enter_context(leases.acquire_mutex('m', scope='epic'))\n"
            ),
        },
    )
    errors: list[str] = []
    inv.check_lock_ordering(errors, repo_root=repo)
    assert any("Nested same-kind lock (epic_lock -> epic_lock)" in e and "bad_async_and_ec.py:4" in e for e in errors)
    assert any("Nested same-kind lock (epic_lock -> epic_lock)" in e and "bad_async_and_ec.py:8" in e for e in errors)
    assert any("enter_context(epic_lock(...))" in e and "bad_async_and_ec.py:12" in e for e in errors)
    assert any("enter_context(acquire_mutex(...))" in e and "bad_async_and_ec.py:15" in e for e in errors)
    assert any("enter_context(acquire_mutex(...))" in e and "bad_async_and_ec.py:18" in e for e in errors)
    assert not any("good_multi_mount.py" in e for e in errors)


def test_lean_exporter_prints_repo_relative_paths(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(exporter, "check_lean_files", lambda _out_dir: [])
    rc = exporter.main(["--check", "--output-dir", str(LEAN_DIR)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "formal/lean" in out
    assert "/Users/" not in out
    assert "/home/" not in out
    assert str(ROOT) not in out

    monkeypatch.setattr(exporter, "write_lean_files", lambda out_dir: [out_dir / "CnsFormal" / "Demo.lean"])
    rc_w = exporter.main(["--write", "--output-dir", str(LEAN_DIR)])
    assert rc_w == 0
    out_w = capsys.readouterr().out
    assert "formal/lean/CnsFormal/Demo.lean" in out_w
    assert "/Users/" not in out_w
    assert "/home/" not in out_w
    assert str(ROOT) not in out_w


# ---------------------------------------------------------------------------
# 4. Lean 4 Matrices & Python Parity (SpiPluginMonotonicGateMatrix + MultiScopeVisibilityMatrix)
# ---------------------------------------------------------------------------


def test_lean_exporter_check_and_both_stage1_matrices_present() -> None:
    mismatches = exporter.check_lean_files(LEAN_DIR)
    assert mismatches == [], f"Lean export drift detected:\n" + "\n".join(mismatches)

    root_txt = (LEAN_DIR / "CnsFormal.lean").read_text(encoding="utf-8")
    for mod in ("SpiPluginMonotonicGateMatrix", "MultiScopeVisibilityMatrix"):
        assert re.search(rf"^import\s+CnsFormal\.{mod}\s*$", root_txt, flags=re.MULTILINE)
        lean_path = LEAN_DIR / "CnsFormal" / f"{mod}.lean"
        assert lean_path.is_file()
        txt = lean_path.read_text(encoding="utf-8")
        assert not re.search(r"\b(sorry|admit|axiom)\b", txt), f"Forbidden token in {lean_path.name}"


def test_spi_plugin_monotonic_gate_matrix_256_parity() -> None:
    lean_txt = (LEAN_DIR / "CnsFormal" / "SpiPluginMonotonicGateMatrix.lean").read_text(encoding="utf-8")
    for thm in (
        "table_matches_model",
        "core_denied_never_allows",
        "in_repo_origin_always_denies_in_repo",
        "unallowlisted_public_never_allows",
        "escape_tool_never_allows",
        "trust_pin_failed_never_allows",
        "plugin_denies_never_allows",
        "gate_exhaustive_coverage",
    ):
        assert re.search(rf"\btheorem\s+{re.escape(thm)}\b", lean_txt), f"Missing theorem {thm}"

    arms = re.findall(
        r"^\s*\|\s*(true|false),\s*(true|false),\s*(true|false),\s*(true|false),\s*"
        r"(true|false),\s*(true|false),\s*(true|false),\s*(true|false)\s*=>\s*SpiPluginGateDecision\.(\w+)\s*$",
        lean_txt,
        flags=re.MULTILINE,
    )
    assert len(arms) == 256
    parsed = {
        tuple(v == "true" for v in row[:8]): row[8]
        for row in arms
    }
    for state in itertools.product((False, True), repeat=8):
        expected = cns_extensions.evaluate_spi_plugin_monotonic_gate(*state)
        assert parsed[state] == expected
        assert expected in cns_extensions.SPI_PLUGIN_GATE_VERDICTS


def test_multi_scope_visibility_matrix_160_parity_and_invariants() -> None:
    lean_txt = (LEAN_DIR / "CnsFormal" / "MultiScopeVisibilityMatrix.lean").read_text(encoding="utf-8")
    for thm in (
        "table_matches_model",
        "invisible_scope_never_allows",
        "nonpublic_static_export_never_allows",
        "incomparable_hebbian_always_denies_bleed",
        "incomparable_hebbian_never_allows",
        "incomparable_cross_ref_always_denies_priv06",
        "incomparable_cross_ref_never_allows",
        "ungranted_incomparable_bm25_denies_bleed",
        "gate_exhaustive_coverage",
    ):
        assert re.search(rf"\btheorem\s+{re.escape(thm)}\b", lean_txt), f"Missing theorem {thm}"

    lean_to_tier = {
        "public_scope": "public",
        "repo_private": "repo_private",
        "local_private": "local_private",
        "isolated_mount": "isolated_mount",
    }
    lean_to_op = {
        "op_read": "read",
        "op_bm25": "bm25",
        "op_hebbian": "hebbian",
        "op_cross_ref": "cross_ref",
        "op_export": "export",
    }

    arms = re.findall(
        r"^\s*\|\s*ScopeTier\.(\w+),\s*(true|false),\s*TargetRelation\.(\w+),\s*"
        r"ScopeOp\.(\w+),\s*(true|false)\s*=>\s*MultiScopeVisibilityDecision\.(\w+)\s*$",
        lean_txt,
        flags=re.MULTILINE,
    )
    assert len(arms) == 160
    parsed = {
        (lean_to_tier[tier], cleared == "true", rel, lean_to_op[op], grant == "true"): dec
        for tier, cleared, rel, op, grant, dec in arms
    }
    assert len(parsed) == 160

    for tier in cns_storage.MULTI_SCOPE_VISIBILITY_TIERS:
        for cleared in (False, True):
            for rel in cns_storage.MULTI_SCOPE_VISIBILITY_RELATIONS:
                for op in cns_storage.MULTI_SCOPE_VISIBILITY_OPS:
                    for grant in (False, True):
                        expected = cns_storage.evaluate_multi_scope_visibility_gate(
                            tier, cleared, rel, op, grant
                        )
                        assert parsed[(tier, cleared, rel, op, grant)] == expected
                        assert expected in cns_storage.MULTI_SCOPE_VISIBILITY_VERDICTS
                        if not cleared:
                            assert expected != "allow"
                        if op == "export" and tier != "public":
                            assert expected == "deny_static_export_nonpublic"
                        if op == "hebbian" and rel == "incomparable_or_upward":
                            assert expected != "allow"
                            if cleared:
                                assert expected == "deny_cross_scope_incomparable"
                        if op == "cross_ref" and rel == "incomparable_or_upward":
                            assert expected != "allow"
                            if cleared:
                                assert expected == "deny_upward_priv06_ref"

    with pytest.raises(cns_storage.ScopeViolationError):
        cns_storage.evaluate_multi_scope_visibility_gate("bad_tier", True, "downward_or_eq", "read", False)
    with pytest.raises(cns_storage.ScopeViolationError):
        cns_storage.evaluate_multi_scope_visibility_gate("public", True, "bad_rel", "read", False)
    with pytest.raises(cns_storage.ScopeViolationError):
        cns_storage.evaluate_multi_scope_visibility_gate("public", True, "downward_or_eq", "bad_op", False)
