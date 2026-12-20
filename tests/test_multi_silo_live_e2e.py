"""Comprehensive real multi-silo live end-to-end verification (zero mocks).

Proves 4 distinct real storage silos inside ONE SwarmCNS repository interact
cleanly and isolate strictly across 6 distinct viewers and ALL 4 user-facing
surfaces:

  Silo 1: ``public`` (``git_plain``, default mount)
  Silo 2: ``local_private`` (``git_plain``, ``internal/private/`` + ``tags: [crm]``)
  Silo 3: ``mount:finance`` (``companion_git``, separate companion git repo)
  Silo 4: ``mount:legal`` (``sqlite_local``, real on-disk WAL SQLite DBs)
  Trap:   ``F3-CONFLICT`` inside ``mount:finance`` with ``local_private: true``
          (MUST stay invisible to ALL 6 viewers including ``v_super``)

Surfaces verified:
  A. Real ``StoreRegistry`` & Storage SPI parity (including disk persistence
     and 0 ``git`` subprocesses on ``sqlite_local``) + scoped board events
     + multi-mount recall shard sync/query
  B. Real CLI subprocesses (``framework/epic.py``): ``status``, ``ready``,
     ``board read``, ``recall``, ``housekeep --mode report``, ``digest``,
     ``doctor --no-global``
  C. Real Dashboard HTTP endpoints (``cns_site.create_live_server``):
     ``/api/state``, ``/api/snapshot.json``, ``/api/doc``, ``/api/board``,
     ``/api/autopilot/status``
  D. Real MCP Server JSON-RPC tools (``CnsMcpServer.handle_message``):
     ``cns_overview``, ``cns_ready``, ``cns_card_read``, ``cns_recall_related``,
     ``cns_housekeep_plan``, ``cns_strategy_digest``, ``cns_reflex_status``
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import site
import subprocess
import sys
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
for _p in (ROOT, FRAMEWORK):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import cns_board  # noqa: E402
import cns_mcp  # noqa: E402
import cns_recall  # noqa: E402
import cns_site  # noqa: E402
import cns_storage as cs  # noqa: E402
import cns_storage_companion_git  # noqa: E402
import cns_storage_git  # noqa: E402
import cns_storage_sqlite  # noqa: E402
import epic as epic_mod  # noqa: E402

# ---------------------------------------------------------------------------
# Canary tokens — unique per silo/artifact for leak & visibility assertions
# ---------------------------------------------------------------------------

TOK_PUB_CARD = "PUBLIC_ROADMAP_TOK_1001"
TOK_PUB_DEC = "PUBLIC_DEC_TOK_1002"
TOK_PUB_CLAIM = "PUBLIC_CLAIM_TOK_1003"
TOK_PUB_BOARD = "PUBLIC_BOARD_TOK_1004"

TOK_LP_FOUNDER = "FOUNDER_PRIVATE_TOK_2001"
TOK_LP_CRM = "PUBLIC_CRM_LP_TOK_2002"
TOK_LP_DEC = "FOUNDER_DEC_TOK_2003"

TOK_FIN_BUDGET = "FINANCE_EBITDA_TOK_3001"
TOK_FIN_CRM = "FINANCE_CRM_TOK_3002"
TOK_FIN_DEC = "FINANCE_DEC_TOK_3003"

TOK_LEG_NDA = "LEGAL_NDA_TOK_4001"
TOK_LEG_DEC = "LEGAL_DEC_TOK_4002"
TOK_LEG_MEMO = "LEGAL_MEMO_TOK_4003"

TOK_CONFLICT = "CONFLICT_TRAP_TOK_9999"

ALL_SILO_TOKENS: dict[str, tuple[str, ...]] = {
    "public": (TOK_PUB_CARD, TOK_PUB_DEC, TOK_PUB_CLAIM, TOK_PUB_BOARD),
    "local_private": (TOK_LP_FOUNDER, TOK_LP_CRM, TOK_LP_DEC),
    "finance": (TOK_FIN_BUDGET, TOK_FIN_CRM, TOK_FIN_DEC),
    "legal": (TOK_LEG_NDA, TOK_LEG_DEC, TOK_LEG_MEMO),
    "conflict": (TOK_CONFLICT,),
}

# Expected visible token groups per viewer (conflict trap is NEVER visible).
VIEWER_SPECS: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "v_public": (
        frozenset({"public"}),
        frozenset({"public"}),
    ),
    "v_cli": (
        frozenset({"public", "repo_private", "local_private"}),
        frozenset({"public", "local_private"}),
    ),
    "v_finance": (
        frozenset({"public", "mount:finance"}),
        frozenset({"public", "finance"}),
    ),
    "v_legal": (
        frozenset({"public", "mount:legal"}),
        frozenset({"public", "legal"}),
    ),
    "v_fin_and_leg": (
        frozenset({"public", "mount:finance", "mount:legal"}),
        frozenset({"public", "finance", "legal"}),
    ),
    "v_super": (
        frozenset({"public", "repo_private", "local_private", "mount:finance", "mount:legal"}),
        frozenset({"public", "local_private", "finance", "legal"}),
    ),
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_viewer(name: str) -> cs.ViewerContext:
    scopes, _ = VIEWER_SPECS[name]
    return cs.ViewerContext.create(viewer_id=name, visible=scopes)


def _expected_groups(name: str) -> frozenset[str]:
    return VIEWER_SPECS[name][1]


def _forbidden_tokens(viewer_name: str) -> list[str]:
    allowed_groups = _expected_groups(viewer_name)
    out: list[str] = []
    for grp, toks in ALL_SILO_TOKENS.items():
        if grp not in allowed_groups:
            out.extend(toks)
    return out


def _git(cwd: Path, *args: str) -> None:
    env = {
        k: v
        for k, v in os.environ.items()
        if k
        not in (
            "GIT_DIR",
            "GIT_WORK_TREE",
            "GIT_INDEX_FILE",
            "GIT_OBJECT_DIRECTORY",
            "GIT_ALTERNATE_OBJECT_DIRECTORIES",
            "GIT_COMMON_DIR",
        )
    }
    subprocess.run(
        ["git", "-C", str(cwd), *args],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )


def _init_git_repo(path: Path, *, title: str) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.name", "Multi Silo Tester")
    _git(path, "config", "user.email", "multisilo@example.com")
    _git(path, "config", "commit.gpgsign", "false")
    (path / "README.md").write_text(f"# {title}\n", encoding="utf-8")
    (path / ".gitignore").write_text(
        ".cns-local/\n.cns-board/\n.cns-site/\n.cns-chat/\n**/.cns.lock\n"
        "cns/cns_local_streams.yaml\n.eos-local/\n.eos-board/\ninternal/private/\n",
        encoding="utf-8",
    )
    _git(path, "add", "README.md", ".gitignore")
    _git(path, "commit", "-m", "initial commit")
    return path


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _epic_md(epic_id: str, title: str, *, extra_fm: dict[str, Any] | None = None) -> str:
    fm: dict[str, Any] = {
        "id": epic_id,
        "title": title,
        "status": "active",
        "scope": f"Multi-silo verification scope for {epic_id}.",
        "supersedes": [],
        "superseded_by": [],
        "tracked_by": ["_cns/STATE.md"],
        "open_items": [],
        "created": "2026-12-19",
    }
    if extra_fm:
        fm.update(extra_fm)
    return "---\n" + yaml.safe_dump(fm, sort_keys=False) + f"---\n\n# {epic_id} — {title}\n"


def _card_md(
    card_id: str,
    title: str,
    body_token: str,
    *,
    status: str = "todo",
    tags: list[str] | None = None,
    visibility: str | None = None,
    scope_id: str | None = None,
    local_private: bool | None = None,
    extra_fm: dict[str, Any] | None = None,
) -> str:
    fm: dict[str, Any] = {
        "id": card_id,
        "title": title,
        "stage": "S1",
        "lane": "core",
        "gate": None,
        "status": status,
        "priority": 1,
        "review_status": "reviewed",
        "created_by": "multisilo-seed",
        "owner": None,
        "depends_on": [],
        "decisions": [],
        "spec": [],
        "evidence": [],
        "created": "2026-12-19",
        "updated": "2026-12-19",
    }
    if tags is not None:
        fm["tags"] = tags
    if visibility is not None:
        fm["visibility"] = visibility
    if scope_id is not None:
        fm["scope_id"] = scope_id
    if local_private is not None:
        fm["local_private"] = local_private
    if extra_fm:
        fm.update(extra_fm)
    return (
        "---\n"
        + yaml.safe_dump(fm, sort_keys=False)
        + "---\n\n"
        + f"# {card_id} — {title}\n\n"
        + "## Scope\n\n"
        + f"Multi-silo verification item {body_token}.\n\n"
        + "## Acceptance\n\n"
        + f"Verified token {body_token} stays strictly within its assigned silo.\n\n"
        + "## Key facts\n\n"
        + f"- Synthetic canary token: {body_token}\n\n"
        + "## History\n\n"
        + "- 2026-12-19: Seeded by multi-silo live E2E fixture.\n\n"
        + "## Remaining\n\n"
        + "- Verify cross-silo isolation.\n"
    )


def _decisions_md(dec_id: str, title: str, token: str) -> str:
    return (
        f"# Decisions\n\n"
        f"## {dec_id} — {title}\n\n"
        f"- **Status:** accepted\n"
        f"- **Date/Time (ET):** 2026-12-19 10:00 ET\n"
        f"- **By:** multisilo-seed\n"
        f"- **Decision:** Accept policy {token}\n"
        f"- **Verbatim:** \"Approved for multi-silo verification ({token}).\"\n"
        f"- **Rationale:** Decision payload containing {token}.\n"
        f"- **Supersedes:** none\n"
        f"- **Source:** multi-silo-e2e\n"
    )


def _forbid_git_subprocesses(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    calls: list[Any] = []
    orig_run = subprocess.run
    orig_popen = subprocess.Popen

    def _is_git(cmd: Any) -> bool:
        if isinstance(cmd, (list, tuple)) and cmd:
            return Path(str(cmd[0])).name == "git"
        if isinstance(cmd, str):
            stripped = cmd.strip()
            return stripped == "git" or stripped.startswith("git ")
        return False

    def _guard_run(cmd: Any, *args: Any, **kwargs: Any) -> Any:
        if _is_git(cmd):
            calls.append(("run", cmd))
            raise AssertionError(f"Unexpected git subprocess.run on sqlite_local: {cmd!r}")
        return orig_run(cmd, *args, **kwargs)

    def _guard_popen(cmd: Any, *args: Any, **kwargs: Any) -> Any:
        if _is_git(cmd):
            calls.append(("Popen", cmd))
            raise AssertionError(f"Unexpected git subprocess.Popen on sqlite_local: {cmd!r}")
        return orig_popen(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", _guard_run)
    monkeypatch.setattr(subprocess, "Popen", _guard_popen)
    return calls


def _invoke_get(srv: Any, target: str) -> tuple[int, str]:
    buf = io.BytesIO()

    class _FakeSocket:
        def makefile(self, mode: str, *args: Any, **kwargs: Any) -> Any:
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


def _mcp_call(server: cns_mcp.CnsMcpServer, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    if not server.initialized:
        server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": cns_mcp.DEFAULT_PROTOCOL_VERSION, "capabilities": {}},
            }
        )
    resp = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments},
        }
    )
    assert resp is not None
    return resp


def _isolated_env(tmp_path: Path) -> dict[str, str]:
    fake_home = tmp_path / "isolated_home"
    fake_home.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    user_site = site.getusersitepackages()
    if user_site:
        existing_pp = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = f"{user_site}{os.pathsep}{existing_pp}" if existing_pp else user_site
    env["HOME"] = str(fake_home)
    env["CNS_GLOBAL_HOME"] = str(fake_home / ".cns")
    env.pop("CNS_GLOBAL_SETTINGS_PATH", None)
    env.pop("CNS_AGENT", None)
    env.pop("EOS_AGENT", None)
    return env


def _run_cli(repo: Path, env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(FRAMEWORK / "epic.py"), *args],
        cwd=str(repo),
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def _assert_no_forbidden(text: str, viewer_name: str, *, context: str) -> None:
    leaked = [tok for tok in _forbidden_tokens(viewer_name) if tok in text]
    assert leaked == [], f"[{context}] viewer={viewer_name} LEAKED forbidden tokens: {leaked}"


# ---------------------------------------------------------------------------
# Shared fixture: ONE real SwarmCNS repository with 4 distinct real silos
# ---------------------------------------------------------------------------


@pytest.fixture()
def multi_silo_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    cns_storage_git.clear_git_plain_store_cache()

    fake_home = tmp_path / "isolated_home"
    fake_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(fake_home / ".cns"))
    monkeypatch.delenv("CNS_GLOBAL_SETTINGS_PATH", raising=False)

    repo = _init_git_repo(tmp_path / "multi_silo_repo", title="Multi-Silo Primary Repo")
    finance_repo = _init_git_repo(tmp_path / "finance_companion_repo", title="Finance Companion Repo")
    legal_db_dir = repo / ".cns-local" / "legal_silo"

    repo_cfg = {
        "schema_version": 1,
        "repo_id": "multi-silo-e2e",
        "privacy": {
            "repo_posture": "public",
            "force_private_tags": ["crm"],
        },
        "storage": {
            "mounts": {
                "finance": {
                    "backend": "companion_git",
                    "path": str(finance_repo.resolve()),
                    "default_scope": "mount:finance",
                },
                "legal": {
                    "backend": "sqlite_local",
                    "db_dir": ".cns-local/legal_silo",
                    "default_scope": "mount:legal",
                },
            }
        },
        "streams": [
            {
                "id": "public_roadmap",
                "kind": "epics_dir",
                "path": "specs",
                "visibility": "public",
            },
        ],
    }
    _write(repo / "cns" / "cns_repo_config.yaml", yaml.safe_dump(repo_cfg, sort_keys=False))

    # --- Silo 1: public (git_plain, default mount) ---
    pub_ep = repo / "specs" / "EPIC_001_PUB"
    _write(
        pub_ep / "_cns" / "EPIC.md",
        _epic_md(
            "EPIC_001_PUB",
            "Public Roadmap",
            extra_fm={
                "visibility": "public",
                "scope": "Public roadmap milestones for multi-silo verification.",
                "supersedes": [],
            },
        ),
    )
    _write(
        pub_ep / "_cns" / "STATE.md",
        "# State — EPIC_001_PUB\n\nActive public milestone tracking.\n",
    )
    _write(
        pub_ep / "_cns" / "work" / "P1-ROADMAP.md",
        _card_md("P1-ROADMAP", "Public Roadmap Milestone", TOK_PUB_CARD, visibility="public"),
    )
    _write(
        pub_ep / "_cns" / "DECISIONS.md",
        _decisions_md("D-20261219-101", "Public Release Cadence", TOK_PUB_DEC),
    )
    _write(
        pub_ep / "_cns" / "claims.yaml",
        yaml.safe_dump(
            {
                "claims": [
                    {
                        "id": "CLM-PUB-101",
                        "statement": f"Public SLA guarantee {TOK_PUB_CLAIM}",
                        "status": "supported",
                    }
                ]
            },
            sort_keys=False,
        ),
    )

    # --- Silo 2: local_private (git_plain, internal/private/ + tags:[crm]) ---
    prv_ep = repo / "internal" / "private" / "EPIC_002_PRV"
    _write(
        prv_ep / "_cns" / "EPIC.md",
        _epic_md("EPIC_002_PRV", "Founder Private Notes", extra_fm={"visibility": "local_private"}),
    )
    _write(
        prv_ep / "_cns" / "work" / "PR1-FOUNDER.md",
        _card_md("PR1-FOUNDER", "Founder Private Strategy", TOK_LP_FOUNDER, visibility="local_private"),
    )
    _write(
        prv_ep / "_cns" / "DECISIONS.md",
        _decisions_md("D-20261219-201", "Founder Private Decision", TOK_LP_DEC),
    )
    # Public-path card forced local_private by privacy.force_private_tags: [crm]
    _write(
        pub_ep / "_cns" / "work" / "P2-CRM.md",
        _card_md("P2-CRM", "Public Path CRM Contact", TOK_LP_CRM, tags=["crm"]),
    )

    iso_env = _isolated_env(tmp_path)
    render_proc = _run_cli(repo, iso_env, "render", "--epic", "specs/EPIC_001_PUB")
    assert render_proc.returncode == 0, f"render failed: {render_proc.stdout}\n{render_proc.stderr}"

    # Leave P2-CRM.md untracked on disk at the public path so PRIV-04 / doctor stays clean
    # while every surface still tests force_private_tags narrowing on a non-private path.
    _git(
        repo,
        "add",
        "cns/cns_repo_config.yaml",
        "specs/EPIC_001_PUB",
        ":!specs/EPIC_001_PUB/_cns/work/P2-CRM.md",
    )
    _git(repo, "commit", "-m", "seed public silo")

    # Board messages / events for Silo 1 (public) and Silo 2 (local_private)
    cns_board.post_message(
        repo,
        from_agent="pub-agent",
        to="@all",
        message=f"Public status update {TOK_PUB_BOARD}",
        kind="note",
        allow_offline=True,
    )
    cns_board.emit_card_event(
        repo,
        event="card_freed",
        epic="EPIC_001_PUB",
        card_id="P1-ROADMAP",
        status="todo",
        private=False,
    )
    cns_board.emit_card_event(
        repo,
        event="card_freed",
        epic="EPIC_002_PRV",
        card_id="PR1-FOUNDER",
        status="todo",
        private=True,
        scope_id=cs.SCOPE_LOCAL_PRIVATE,
    )

    # --- Silo 3: mount:finance (companion_git isolated mount) ---
    fin_ep = finance_repo / "specs" / "EPIC_003_FIN"
    _write(
        fin_ep / "_cns" / "EPIC.md",
        _epic_md("EPIC_003_FIN", "Finance Quarterly Model", extra_fm={"scope_id": "mount:finance"}),
    )
    _write(
        fin_ep / "_cns" / "work" / "F1-BUDGET.md",
        _card_md("F1-BUDGET", "Finance EBITDA Forecast", TOK_FIN_BUDGET, scope_id="mount:finance"),
    )
    # tags:[crm] inside mount:finance MUST stay mount:finance (deferred force_private_tags)
    _write(
        fin_ep / "_cns" / "work" / "F2-CRM.md",
        _card_md("F2-CRM", "Finance Partner CRM", TOK_FIN_CRM, tags=["crm"], scope_id="mount:finance"),
    )
    _write(
        fin_ep / "_cns" / "DECISIONS.md",
        _decisions_md("D-20261219-301", "Finance Reserve Policy", TOK_FIN_DEC),
    )
    # Cross-silo conflict trap: local_private: true inside mount:finance -> _SCOPE_CONFLICT
    _write(
        fin_ep / "_cns" / "work" / "F3-CONFLICT.md",
        _card_md(
            "F3-CONFLICT",
            "Cross Silo Conflict Trap",
            TOK_CONFLICT,
            local_private=True,
        ),
    )
    _git(finance_repo, "add", "specs/EPIC_003_FIN")
    _git(finance_repo, "commit", "-m", "seed finance companion silo")

    # Build real StoreRegistry from repo config (loads default + finance + legal)
    registry = cs.StoreRegistry.for_repo(repo)
    assert registry.list_mounts() == ("default", "finance", "legal")

    # Emit finance scoped board event into the companion_git finance mount
    cns_board.emit_card_event(
        repo,
        event="card_freed",
        epic="EPIC_003_FIN",
        card_id="F1-BUDGET",
        status="todo",
        private=True,
        scope_id="mount:finance",
        registry=registry,
        mount_id="finance",
    )

    # --- Silo 4: mount:legal (sqlite_local isolated mount) ---
    legal_store = registry.get_provider("legal")
    assert isinstance(legal_store, cns_storage_sqlite.SqliteLocalStore)
    legal_refs = {
        "epic": cs.ObjRef("sqlite_local", "legal", "specs/EPIC_004_LEG/_cns/EPIC.md"),
        "card": cs.ObjRef("sqlite_local", "legal", "specs/EPIC_004_LEG/_cns/work/L1-NDA.md"),
        "decisions": cs.ObjRef("sqlite_local", "legal", "specs/EPIC_004_LEG/_cns/DECISIONS.md"),
        "memo": cs.ObjRef("sqlite_local", "legal", "specs/EPIC_004_LEG/artifacts/legal_memo.md"),
    }
    legal_store.write_cas(
        legal_refs["epic"],
        _epic_md("EPIC_004_LEG", "Legal NDA Vault", extra_fm={"scope_id": "mount:legal"}),
        expected_version=cs.CREATE_IF_ABSENT,
        scope_id="mount:legal",
    )
    legal_store.write_cas(
        legal_refs["card"],
        _card_md("L1-NDA", "Legal Mutual NDA Review", TOK_LEG_NDA, scope_id="mount:legal"),
        expected_version=cs.CREATE_IF_ABSENT,
        scope_id="mount:legal",
    )
    legal_store.write_cas(
        legal_refs["decisions"],
        _decisions_md("D-20261219-401", "Legal Governing Law", TOK_LEG_DEC),
        expected_version=cs.CREATE_IF_ABSENT,
        scope_id="mount:legal",
    )
    legal_store.write_cas(
        legal_refs["memo"],
        f"# Legal Memo\n\nPrivileged counsel analysis containing {TOK_LEG_MEMO}.\n",
        expected_version=cs.CREATE_IF_ABSENT,
        scope_id="mount:legal",
    )
    # Exercise legal leases DB so all 3 WAL SQLite DBs exist on disk
    legal_leases = legal_store.lease_provider()
    lease_rec = legal_leases.acquire(
        legal_refs["card"],
        holder="legal-seed-agent",
        ttl_s=60,
        scope_id="mount:legal",
    )
    legal_leases.release(
        legal_refs["card"],
        holder="legal-seed-agent",
        fencing_token=lease_rec.fencing_token,
    )
    legal_store.append_board_message(
        "MSG-LEG-401",
        {"text": f"Legal board note {TOK_LEG_MEMO}", "epic": "EPIC_004_LEG"},
        scope_id="mount:legal",
    )
    cns_board.emit_card_event(
        repo,
        event="card_freed",
        epic="EPIC_004_LEG",
        card_id="L1-NDA",
        status="todo",
        private=True,
        scope_id="mount:legal",
        registry=registry,
        mount_id="legal",
    )

    return {
        "tmp_path": tmp_path,
        "repo": repo,
        "finance_repo": finance_repo,
        "legal_db_dir": legal_db_dir,
        "registry": registry,
        "legal_refs": legal_refs,
        "env": iso_env,
    }


# ---------------------------------------------------------------------------
# Surface A: Real StoreRegistry & Storage SPI Parity across all 4 silos
# ---------------------------------------------------------------------------


def test_surface_a_store_registry_isolation_persistence_and_zero_git_on_sqlite(
    multi_silo_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo: Path = multi_silo_env["repo"]
    legal_db_dir: Path = multi_silo_env["legal_db_dir"]
    legal_refs: dict[str, cs.ObjRef] = multi_silo_env["legal_refs"]

    # Real on-disk WAL SQLite files exist
    assert (legal_db_dir / "state.sqlite").is_file()
    assert (legal_db_dir / "leases.sqlite").is_file()
    assert (legal_db_dir / "board.sqlite").is_file()

    # Re-open a FRESH StoreRegistry from cns/cns_repo_config.yaml (proves disk persistence)
    cns_storage_git.clear_git_plain_store_cache()
    reg = cs.StoreRegistry.for_repo(repo)
    assert reg.list_mounts() == ("default", "finance", "legal")

    gp = reg.get_provider("default")
    fin = reg.get_provider("finance")
    leg = reg.get_provider("legal")
    assert isinstance(gp, cns_storage_git.GitPlainStore)
    assert isinstance(fin, cns_storage_companion_git.CompanionGitStore)
    assert isinstance(leg, cns_storage_sqlite.SqliteLocalStore)
    assert reg.to_local_path(legal_refs["card"]) is None

    # Artifact matrix: (logical_label, group, provider, ref, expected_token)
    checks: list[tuple[str, str, Any, cs.ObjRef, str]] = [
        ("pub_card", "public", gp, cs.ObjRef("git_plain", "default", "specs/EPIC_001_PUB/_cns/work/P1-ROADMAP.md"), TOK_PUB_CARD),
        ("pub_dec", "public", gp, cs.ObjRef("git_plain", "default", "specs/EPIC_001_PUB/_cns/DECISIONS.md"), TOK_PUB_DEC),
        ("pub_claim", "public", gp, cs.ObjRef("git_plain", "default", "specs/EPIC_001_PUB/_cns/claims.yaml"), TOK_PUB_CLAIM),
        ("lp_founder", "local_private", gp, cs.ObjRef("git_plain", "default", "internal/private/EPIC_002_PRV/_cns/work/PR1-FOUNDER.md"), TOK_LP_FOUNDER),
        ("lp_crm", "local_private", gp, cs.ObjRef("git_plain", "default", "specs/EPIC_001_PUB/_cns/work/P2-CRM.md"), TOK_LP_CRM),
        ("lp_dec", "local_private", gp, cs.ObjRef("git_plain", "default", "internal/private/EPIC_002_PRV/_cns/DECISIONS.md"), TOK_LP_DEC),
        ("fin_budget", "finance", fin, cs.ObjRef("companion_git", "finance", "specs/EPIC_003_FIN/_cns/work/F1-BUDGET.md"), TOK_FIN_BUDGET),
        ("fin_crm", "finance", fin, cs.ObjRef("companion_git", "finance", "specs/EPIC_003_FIN/_cns/work/F2-CRM.md"), TOK_FIN_CRM),
        ("fin_dec", "finance", fin, cs.ObjRef("companion_git", "finance", "specs/EPIC_003_FIN/_cns/DECISIONS.md"), TOK_FIN_DEC),
        ("fin_conflict", "conflict", fin, cs.ObjRef("companion_git", "finance", "specs/EPIC_003_FIN/_cns/work/F3-CONFLICT.md"), TOK_CONFLICT),
        ("leg_nda", "legal", leg, legal_refs["card"], TOK_LEG_NDA),
        ("leg_dec", "legal", leg, legal_refs["decisions"], TOK_LEG_DEC),
        ("leg_memo", "legal", leg, legal_refs["memo"], TOK_LEG_MEMO),
    ]

    failures: list[str] = []
    for viewer_name in VIEWER_SPECS:
        viewer = _make_viewer(viewer_name)
        allowed = _expected_groups(viewer_name)
        for label, group, provider, ref, tok in checks:
            res = provider.read(ref, viewer=viewer)
            if group in allowed:
                if not isinstance(res, cs.Readable) or tok not in res.as_text():
                    failures.append(f"{viewer_name} expected Readable({tok}) for {label}, got {type(res).__name__} ({getattr(res, 'reason', '')})")
            else:
                if isinstance(res, cs.Readable):
                    failures.append(f"{viewer_name} LEAKED {label} ({tok}) via {provider.__class__.__name__}")
                elif not isinstance(res, (cs.Locked, cs.Redacted)):
                    failures.append(f"{viewer_name} unexpected result type for {label}: {type(res).__name__}")

    # Scoped board event isolation across all 6 viewers
    for viewer_name in VIEWER_SPECS:
        viewer = _make_viewer(viewer_name)
        allowed = _expected_groups(viewer_name)
        ev_rows = cns_board._read_scoped_board_events(repo, viewer=viewer, registry=reg)
        epics_seen = {str(e.get("epic") or "") for e in ev_rows}
        if "local_private" in allowed:
            if "EPIC_002_PRV" not in epics_seen:
                failures.append(f"{viewer_name} missing local_private scoped board event EPIC_002_PRV (saw {epics_seen})")
        elif "EPIC_002_PRV" in epics_seen:
            failures.append(f"{viewer_name} LEAKED local_private scoped board event EPIC_002_PRV")
        if "finance" in allowed:
            if "EPIC_003_FIN" not in epics_seen:
                failures.append(f"{viewer_name} missing finance scoped board event EPIC_003_FIN (saw {epics_seen})")
        elif "EPIC_003_FIN" in epics_seen:
            failures.append(f"{viewer_name} LEAKED finance scoped board event EPIC_003_FIN")
        if "legal" in allowed:
            if "EPIC_004_LEG" not in epics_seen:
                failures.append(f"{viewer_name} missing legal scoped board event EPIC_004_LEG (saw {epics_seen})")
        elif "EPIC_004_LEG" in epics_seen:
            failures.append(f"{viewer_name} LEAKED legal scoped board event EPIC_004_LEG")

    # SQLite board_messages isolation across all 6 viewers
    for viewer_name in VIEWER_SPECS:
        viewer = _make_viewer(viewer_name)
        allowed = _expected_groups(viewer_name)
        bmsgs = leg.read_board_messages(viewer=viewer)
        bblob = json.dumps(bmsgs, default=str)
        if "legal" in allowed:
            if TOK_LEG_MEMO not in bblob:
                failures.append(f"{viewer_name} missing legal board.sqlite message {TOK_LEG_MEMO}")
        elif TOK_LEG_MEMO in bblob:
            failures.append(f"{viewer_name} LEAKED legal board.sqlite message {TOK_LEG_MEMO}")

    # Zero git subprocesses spawned when reading/writing inside sqlite_local
    git_calls = _forbid_git_subprocesses(monkeypatch)
    v_legal = _make_viewer("v_legal")
    assert TOK_LEG_NDA in cs.unwrap_readable(leg.read(legal_refs["card"], viewer=v_legal)).as_text()
    assert TOK_LEG_MEMO in cs.unwrap_readable(leg.read(legal_refs["memo"], viewer=v_legal)).as_text()
    scratch_ref = cs.ObjRef("sqlite_local", "legal", "specs/EPIC_004_LEG/artifacts/check_nogit.md")
    leg.write_cas(
        scratch_ref,
        "Zero git write verification",
        expected_version=cs.CREATE_IF_ABSENT,
        scope_id="mount:legal",
    )
    assert "Zero git write verification" in cs.unwrap_readable(leg.read(scratch_ref, viewer=v_legal)).as_text()
    assert len(leg.list_refs("specs/EPIC_004_LEG", viewer=v_legal, recursive=True)) >= 4
    assert git_calls == [], f"Unexpected git subprocesses on sqlite_local: {git_calls}"

    assert failures == [], "Surface A isolation failures:\n" + "\n".join(failures)


def test_surface_a2_multi_mount_recall_shards_isolation(multi_silo_env: dict[str, Any]) -> None:
    repo: Path = multi_silo_env["repo"]
    reg: cs.StoreRegistry = multi_silo_env["registry"]
    shards_mod = cns_recall._load_recall_shards_module()
    shard_dir = repo / ".cns-local" / "multi_silo_recall_shards"
    provider = shards_mod.SqliteRecallShardProvider(repo, shard_dir=shard_dir)

    # Sync all 3 mounts as v_super so every allowed scope gets indexed into its own shard.
    v_super = _make_viewer("v_super")
    sync_report = cns_recall.sync_mounts_to_recall_shards(
        reg,
        provider,
        viewer=v_super,
        prefixes_by_mount={
            "default": "specs",
            "finance": "specs",
            "legal": "specs",
        },
    )
    assert set(sync_report["mounts_synced"]) == {"default", "finance", "legal"}

    # Query every token across all 6 viewers and verify BOTH positive hits
    # (exact expected scope_id + rel_path) and zero cross-silo bleed
    # (conflict trap invisible to ALL 6 viewers).
    positive_checks = (
        ("public", TOK_PUB_CARD, "P1-ROADMAP.md", "public"),
        ("local_private", TOK_LP_CRM, "P2-CRM.md", "local_private"),
        ("finance", TOK_FIN_BUDGET, "F1-BUDGET.md", "mount:finance"),
        ("finance", TOK_FIN_CRM, "F2-CRM.md", "mount:finance"),
        ("legal", TOK_LEG_NDA, "L1-NDA.md", "mount:legal"),
    )
    failures: list[str] = []
    for viewer_name in VIEWER_SPECS:
        viewer = _make_viewer(viewer_name)
        allowed = _expected_groups(viewer_name)
        for grp, toks in ALL_SILO_TOKENS.items():
            for tok in toks:
                qres = shards_mod.query_visible_shards(provider, viewer, tok, top_k=10)
                hits = qres.get("results") or []
                hit_blob = json.dumps(hits, default=str)
                if grp == "conflict" and (hits or tok in hit_blob):
                    failures.append(f"recall_shards {viewer_name} LEAKED conflict trap {tok}")
                elif grp not in allowed and (hits or tok in hit_blob):
                    failures.append(f"recall_shards {viewer_name} LEAKED {grp} token {tok}: {[(h.get('rel_path'), h.get('scope_id')) for h in hits]}")
        for grp, tok, rel_suffix, expected_scope in positive_checks:
            if grp in allowed:
                qres = shards_mod.query_visible_shards(provider, viewer, tok, top_k=10)
                hits = qres.get("results") or []
                matched = [h for h in hits if str(h.get("rel_path") or "").endswith(rel_suffix)]
                if not matched:
                    failures.append(
                        f"recall_shards {viewer_name} MISSING expected {grp} doc {rel_suffix} "
                        f"(expected scope={expected_scope}, got hits={[(h.get('rel_path'), h.get('scope_id')) for h in hits]})"
                    )
                elif matched[0].get("scope_id") != expected_scope:
                    failures.append(
                        f"recall_shards {viewer_name} WRONG scope for {rel_suffix}: "
                        f"expected {expected_scope!r}, got {matched[0].get('scope_id')!r}"
                    )
    assert failures == [], "Surface A2 recall shard failures:\n" + "\n".join(failures)


# ---------------------------------------------------------------------------
# Surface B: Real CLI Subprocesses (framework/epic.py)
# ---------------------------------------------------------------------------


def test_surface_b_cli_subprocesses_isolation(multi_silo_env: dict[str, Any]) -> None:
    repo: Path = multi_silo_env["repo"]
    env: dict[str, str] = multi_silo_env["env"]

    failures: list[str] = []

    def _check_cmd(label: str, viewer_name: str, args: tuple[str, ...], *, expect_present: tuple[str, ...] = ()) -> None:
        proc = _run_cli(repo, env, *args)
        combined = proc.stdout + "\n" + proc.stderr
        if proc.returncode != 0:
            failures.append(f"CLI {label} ({viewer_name}) rc={proc.returncode}: {combined[:1500]}")
            return
        leaked = [t for t in _forbidden_tokens(viewer_name) if t in combined]
        if leaked:
            failures.append(f"CLI {label} ({viewer_name}) LEAKED: {leaked}")
        missing = [t for t in expect_present if t not in combined]
        if missing:
            failures.append(f"CLI {label} ({viewer_name}) MISSING expected tokens: {missing}")

    # status (local CLI & public epic) — status --json reports epic_id/charter_status/counts
    _check_cmd("status_pub", "v_cli", ("status", "--epic", "EPIC_001_PUB", "--json"), expect_present=("EPIC_001_PUB",))
    # ready
    _check_cmd("ready", "v_cli", ("ready", "--epic", "EPIC_001_PUB", "--json"), expect_present=("P1-ROADMAP",))
    # board read
    _check_cmd("board_read", "v_cli", ("board", "read", "--json"), expect_present=(TOK_PUB_BOARD,))
    # recall — public-only viewer via --exclude-private AND --scopes public
    _check_cmd("recall_pub", "v_public", ("recall", "TOK", "--exclude-private", "--scopes", "public", "--json"))
    _check_cmd("recall_cli", "v_cli", ("recall", "TOK", "--scopes", "public,repo_private,local_private", "--json"))
    _check_cmd("recall_fin", "v_finance", ("recall", "TOK", "--scopes", "public,mount:finance", "--json"))
    _check_cmd("recall_leg", "v_legal", ("recall", "TOK", "--scopes", "public,mount:legal", "--json"))
    _check_cmd("recall_super", "v_super", ("recall", "TOK", "--scopes", "public,repo_private,local_private,mount:finance,mount:legal", "--json"))
    # housekeep --mode report
    _check_cmd("housekeep_report", "v_cli", ("housekeep", "--mode", "report", "--json"))
    # digest (defaults to excluded per PRIV-06; --include-private opts in)
    _check_cmd("digest_pub", "v_public", ("digest", "--json"))
    _check_cmd("digest_cli", "v_cli", ("digest", "--include-private", "--json"))
    # doctor --no-global: first confirm the intentionally misplaced P2-CRM.md card on the
    # public path triggers ONLY DOC-11 / PRIV-02 (0 schema errors, 0 warnings, 0 leaks),
    # then relocate it to internal/private and re-render to confirm doctor exits 0 cleanly.
    doc_flagged = _run_cli(repo, env, "doctor", "--no-global", "--json")
    doc_flagged_out = doc_flagged.stdout + "\n" + doc_flagged.stderr
    leaked_doc = [t for t in _forbidden_tokens("v_super") if t in doc_flagged_out]
    if leaked_doc:
        failures.append(f"CLI doctor_flagged (v_super) LEAKED: {leaked_doc}")
    if doc_flagged.returncode != 1:
        failures.append(f"CLI doctor_flagged expected rc=1 (PRIV-02 on P2-CRM.md), got {doc_flagged.returncode}: {doc_flagged_out[:800]}")
    else:
        doc_payload = json.loads(doc_flagged.stdout)
        doc_findings = [
            f for f in (doc_payload.get("findings") or [])
            if f.get("severity") in ("error", "warning")
        ]
        if doc_payload.get("epic_summary", {}).get("epics_failing") != 0:
            failures.append(f"CLI doctor_flagged epic schema errors: {doc_payload.get('epic_summary')}")
        if (
            len(doc_findings) != 1
            or doc_findings[0].get("code") != "DOC-11"
            or (doc_findings[0].get("details") or {}).get("code") != "PRIV-02"
            or doc_findings[0].get("path") != "specs/EPIC_001_PUB/_cns/work/P2-CRM.md"
        ):
            failures.append(f"CLI doctor_flagged unexpected findings: {doc_findings}")

    p2_src = repo / "specs" / "EPIC_001_PUB" / "_cns" / "work" / "P2-CRM.md"
    p2_dst = repo / "internal" / "private" / "EPIC_002_PRV" / "_cns" / "work" / "P2-CRM.md"
    p2_dst.parent.mkdir(parents=True, exist_ok=True)
    p2_src.rename(p2_dst)
    re_render = _run_cli(repo, env, "render", "--epic", "specs/EPIC_001_PUB")
    if re_render.returncode != 0:
        failures.append(f"CLI render after relocating P2-CRM.md rc={re_render.returncode}: {re_render.stderr}")
    _check_cmd("doctor", "v_super", ("doctor", "--no-global", "--json"))

    assert failures == [], "Surface B CLI failures:\n" + "\n".join(failures)


# ---------------------------------------------------------------------------
# Surface C: Real Dashboard HTTP Endpoints (cns_site.create_live_server)
# ---------------------------------------------------------------------------


def test_surface_c_dashboard_http_endpoints_isolation(multi_silo_env: dict[str, Any]) -> None:
    repo: Path = multi_silo_env["repo"]
    failures: list[str] = []

    doc_targets: list[tuple[str, str, str, str]] = [
        ("pub_card", "public", "specs/EPIC_001_PUB/_cns/work/P1-ROADMAP.md", TOK_PUB_CARD),
        ("pub_dec", "public", "specs/EPIC_001_PUB/_cns/DECISIONS.md", TOK_PUB_DEC),
        ("lp_founder", "local_private", "internal/private/EPIC_002_PRV/_cns/work/PR1-FOUNDER.md", TOK_LP_FOUNDER),
        ("lp_crm", "local_private", "specs/EPIC_001_PUB/_cns/work/P2-CRM.md", TOK_LP_CRM),
        ("fin_budget", "finance", "specs/EPIC_003_FIN/_cns/work/F1-BUDGET.md", TOK_FIN_BUDGET),
        ("fin_conflict", "conflict", "specs/EPIC_003_FIN/_cns/work/F3-CONFLICT.md", TOK_CONFLICT),
        ("leg_nda", "legal", "specs/EPIC_004_LEG/_cns/work/L1-NDA.md", TOK_LEG_NDA),
    ]

    for viewer_name in VIEWER_SPECS:
        viewer = _make_viewer(viewer_name)
        allowed = _expected_groups(viewer_name)
        srv = cns_site.create_live_server(repo, port=0, viewer=viewer)
        try:
            for endpoint in ("/api/state", "/api/snapshot.json", "/api/board", "/api/autopilot/status"):
                st, body = _invoke_get(srv, endpoint)
                if st != 200:
                    failures.append(f"HTTP {endpoint} ({viewer_name}) status={st}: {body[:200]}")
                    continue
                leaked = [t for t in _forbidden_tokens(viewer_name) if t in body]
                if leaked:
                    failures.append(f"HTTP {endpoint} ({viewer_name}) LEAKED: {leaked}")
                if endpoint in ("/api/state", "/api/snapshot.json") and "P1-ROADMAP" not in body:
                    failures.append(f"HTTP {endpoint} ({viewer_name}) MISSING public card P1-ROADMAP")
                if endpoint == "/api/board" and TOK_PUB_BOARD not in body:
                    failures.append(f"HTTP {endpoint} ({viewer_name}) MISSING public board msg {TOK_PUB_BOARD}")

            for label, grp, rel_path, tok in doc_targets:
                st, body = _invoke_get(srv, f"/api/doc?path={rel_path}")
                if grp in allowed and grp in ("public", "local_private"):
                    if st != 200 or tok not in body:
                        failures.append(f"HTTP /api/doc {label} ({viewer_name}) expected 200+{tok}, got {st}")
                elif grp not in allowed:
                    if st == 200 and tok in body:
                        failures.append(f"HTTP /api/doc {label} ({viewer_name}) LEAKED {tok}")
                    elif st == 200:
                        failures.append(f"HTTP /api/doc {label} ({viewer_name}) returned unexpected 200 for forbidden doc")
        finally:
            srv.server_close()

    assert failures == [], "Surface C Dashboard HTTP failures:\n" + "\n".join(failures)


# ---------------------------------------------------------------------------
# Surface D: Real MCP Server Tools (CnsMcpServer JSON-RPC dispatcher)
# ---------------------------------------------------------------------------


def test_surface_d_mcp_server_tools_isolation(multi_silo_env: dict[str, Any]) -> None:
    repo: Path = multi_silo_env["repo"]
    failures: list[str] = []

    tools_and_args: list[tuple[str, dict[str, Any]]] = [
        ("cns_overview", {}),
        ("cns_ready", {}),
        ("cns_recall_related", {"query": "TOK"}),
        ("cns_housekeep_plan", {"mode": "report"}),
        ("cns_strategy_digest", {"days": 7, "exclude_private": False}),
        ("cns_reflex_status", {"include_events": True}),
    ]

    card_reads: list[tuple[str, str, str, str, str]] = [
        ("pub_card", "public", "EPIC_001_PUB", "P1-ROADMAP", TOK_PUB_CARD),
        ("lp_crm", "local_private", "EPIC_001_PUB", "P2-CRM", TOK_LP_CRM),
        ("lp_founder", "local_private", "EPIC_002_PRV", "PR1-FOUNDER", TOK_LP_FOUNDER),
        ("fin_budget", "finance", "EPIC_003_FIN", "F1-BUDGET", TOK_FIN_BUDGET),
        ("fin_conflict", "conflict", "EPIC_003_FIN", "F3-CONFLICT", TOK_CONFLICT),
        ("leg_nda", "legal", "EPIC_004_LEG", "L1-NDA", TOK_LEG_NDA),
    ]

    for viewer_name in VIEWER_SPECS:
        viewer = _make_viewer(viewer_name)
        allowed = _expected_groups(viewer_name)
        server = cns_mcp.CnsMcpServer(repo, profile="full", viewer=viewer)

        for tool, args in tools_and_args:
            resp = _mcp_call(server, tool, args)
            serialized = json.dumps(resp, ensure_ascii=False)
            if "error" in resp:
                failures.append(f"MCP {tool} ({viewer_name}) JSON-RPC error: {resp['error']}")
                continue
            leaked = [t for t in _forbidden_tokens(viewer_name) if t in serialized]
            if leaked:
                failures.append(f"MCP {tool} ({viewer_name}) LEAKED: {leaked}")
            result = resp.get("result") or {}
            if result.get("isError"):
                failures.append(f"MCP {tool} ({viewer_name}) tool error: {serialized[:300]}")
            elif tool in ("cns_overview", "cns_ready") and "P1-ROADMAP" not in serialized and tool == "cns_ready":
                failures.append(f"MCP {tool} ({viewer_name}) MISSING public card P1-ROADMAP")

        for label, grp, epic_id, card_id, tok in card_reads:
            resp = _mcp_call(server, "cns_card_read", {"epic": epic_id, "card_id": card_id})
            serialized = json.dumps(resp, ensure_ascii=False)
            result = resp.get("result") or {}
            is_err = bool("error" in resp or result.get("isError"))
            if grp in allowed and grp in ("public", "local_private"):
                if is_err or tok not in serialized:
                    failures.append(f"MCP cns_card_read {label} ({viewer_name}) expected {tok}, got is_err={is_err}: {serialized[:250]}")
            elif grp not in allowed:
                if tok in serialized:
                    failures.append(f"MCP cns_card_read {label} ({viewer_name}) LEAKED {tok}")
                elif not is_err:
                    failures.append(f"MCP cns_card_read {label} ({viewer_name}) succeeded unexpectedly for forbidden card")

    assert failures == [], "Surface D MCP failures:\n" + "\n".join(failures)


def test_same_card_isolated_and_local_private_frontmatter_conflict_blocked_all_viewers(
    multi_silo_env: dict[str, Any],
) -> None:
    """Same-card isolated scope + local_private/private conflict MUST lock out ALL 6 viewers."""
    repo: Path = multi_silo_env["repo"]
    ep_pub = repo / "specs" / "EPIC_001_PUB" / "_cns" / "work"
    cases = (
        ("SC1-CONF", "SAME_CARD_CONFLICT_TOK_8801", {"scope_id": "mount:finance", "local_private": True}),
        ("SC2-CONF", "SAME_CARD_CONFLICT_TOK_8802", {"scope_id": "mount:finance", "extra_fm": {"private": True}}),
        ("SC3-CONF", "SAME_CARD_CONFLICT_TOK_8803", {"visibility": "mount:finance", "local_private": True}),
    )
    rel_keys: list[tuple[str, str]] = []
    for card_id, tok, kw in cases:
        _write(ep_pub / f"{card_id}.md", _card_md(card_id, f"Same-card conflict {card_id}", tok, **kw))
        rel_keys.append((f"specs/EPIC_001_PUB/_cns/work/{card_id}.md", tok))

    cns_storage_git.clear_git_plain_store_cache()
    reg = cs.StoreRegistry.for_repo(repo)
    gp = reg.get_provider("default")
    shards_mod = cns_recall._load_recall_shards_module()
    shard_provider = shards_mod.SqliteRecallShardProvider(
        repo, shard_dir=repo / ".cns-local" / "same_card_conflict_shards"
    )
    cns_recall.sync_mounts_to_recall_shards(
        reg,
        shard_provider,
        viewer=_make_viewer("v_super"),
        prefixes_by_mount={"default": "specs", "finance": "specs", "legal": "specs"},
    )
    cns_recall.build_or_refresh_recall_index(repo, force=True)

    for viewer_name in VIEWER_SPECS:
        viewer = _make_viewer(viewer_name)
        listed = {e.ref.logical_key for e in gp.list_refs("specs/EPIC_001_PUB/_cns/work", viewer=viewer, recursive=True)}
        for rel_k, tok in rel_keys:
            ref = cs.ObjRef("git_plain", "default", rel_k)
            rd = gp.read(ref, viewer=viewer)
            assert isinstance(rd, cs.Locked), f"{viewer_name} read {rel_k} returned {type(rd).__name__}"
            assert rd.reason == "scope_conflict", f"{viewer_name} read {rel_k} reason={rd.reason!r}"
            st = gp.stat(ref, viewer=viewer)
            assert isinstance(st, cs.Locked), f"{viewer_name} stat {rel_k} returned {type(st).__name__}"
            assert st.reason == "scope_conflict", f"{viewer_name} stat {rel_k} reason={st.reason!r}"
            assert rel_k not in listed, f"{viewer_name} list_refs exposed conflict card {rel_k}"

            q_sh = shards_mod.query_visible_shards(shard_provider, viewer, tok, top_k=10)
            assert not (q_sh.get("results") or []), f"{viewer_name} recall_shards LEAKED {tok}"

            q_rec = cns_recall.query_recall(repo, tok, viewer=viewer, exclude_private=False, refresh=False)
            assert q_rec["meta"]["total_hits"] == 0, f"{viewer_name} query_recall LEAKED {tok}"
            rec_blob = json.dumps({k: v for k, v in q_rec.items() if k != "query"})
            assert tok not in rec_blob, f"{viewer_name} query_recall payload LEAKED {tok}"
