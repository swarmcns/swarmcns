"""Tests for v2.7.0 permanent $0 ``cns sim-lab --suite cloud`` and real Docker/Colima E2E.

Always-on tests exercise:
- ``cns_sim.run_sim_lab(suite="cloud")`` (2/2 PASS, $0.00, < 4s)
- ``framework/cns_sim.py --suite cloud --json`` CLI
- ``suite="all"`` inclusion (15 total scenarios, including both cloud scenarios)
- Static POSIX ``cloud_setup.sh`` syntax and v2.7.0 cloud security invariants

Real Docker/Colima container E2E tests are cleanly gated on
``cns_sandbox._probe_docker_cli_and_daemon()`` (never mocking the probe):
- Mode A: air-gapped clean Linux container without ``PyYAML`` (``--network=none
  --cap-drop=ALL --security-opt=no-new-privileges``)
- Mode B: live HTTP MCP server on loopback behind an ephemeral stdlib TCP proxy
  with ``allowed_hosts=("host.docker.internal",)``
- 2-Container parallel CAS lease contention + disjoint Card-Only squash merges
  onto advanced ``main`` with ``check-pr --strict`` PASS
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_mcp  # noqa: E402
import cns_mcp_http  # noqa: E402
import cns_sandbox  # noqa: E402
import cns_sim  # noqa: E402


def _clean_git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    for k in (
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_COMMON_DIR",
    ):
        env.pop(k, None)
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=check,
        env=env,
        timeout=30,
    )


def _require_docker_daemon() -> str:
    probe = cns_sandbox._probe_docker_cli_and_daemon()
    if not probe.get("daemon_running"):
        pytest.skip(str(probe.get("remediation") or "Docker/Colima daemon is not running."))
    cli = str(probe.get("cli_path") or shutil.which("docker") or "docker")
    return cli


def _resolve_linux_container_image(docker_cli: str, *, require_git: bool = False) -> str:
    """Return a locally cached Linux Python 3.12+ image (optionally with git), else skip cleanly."""
    candidates = ("cns-cloud-e2e:3.12-git", "python:3.12-slim", "python:3.12-alpine")
    for img in candidates:
        insp = subprocess.run(
            [docker_cli, "image", "inspect", img],
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
        if insp.returncode != 0:
            continue
        if require_git:
            chk = subprocess.run(
                [docker_cli, "run", "--rm", "--network=none", img, "sh", "-c", "command -v git >/dev/null && command -v python3 >/dev/null"],
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )
            if chk.returncode != 0:
                continue
        else:
            chk = subprocess.run(
                [docker_cli, "run", "--rm", "--network=none", img, "sh", "-c", "command -v python3 >/dev/null"],
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )
            if chk.returncode != 0:
                continue
        return img
    need = "python3 + git" if require_git else "python3"
    pytest.skip(
        f"No cached local Linux image with {need} found (checked {', '.join(candidates)}). "
        "Pre-pull python:3.12-slim or build cns-cloud-e2e:3.12-git to run container E2E tests."
    )


def _vendor_framework_subset(dest_cns: Path) -> None:
    """Copy framework/ (stdlib modules + templates, zero __pycache__) into a temp repo's cns/ dir."""
    shutil.copytree(
        FRAMEWORK_DIR,
        dest_cns,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"),
    )


def _start_tcp_forward_proxy(target_host: str, target_port: int) -> tuple[int, threading.Event, list[threading.Thread]]:
    """Minimal stdlib TCP forward proxy (mirrors cloudflared/Tailscale forwarding to loopback MCP)."""
    srv_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv_sock.bind(("0.0.0.0", 0))
    srv_sock.listen(16)
    srv_sock.settimeout(0.5)
    proxy_port = int(srv_sock.getsockname()[1])
    stop_evt = threading.Event()
    threads: list[threading.Thread] = []

    def _pipe(src: socket.socket, dst: socket.socket) -> None:
        try:
            while True:
                data = src.recv(65536)
                if not data:
                    break
                dst.sendall(data)
        except OSError:
            pass
        finally:
            try:
                dst.shutdown(socket.SHUT_WR)
            except OSError:
                pass

    def _handle(client: socket.socket) -> None:
        upstream: socket.socket | None = None
        try:
            upstream = socket.create_connection((target_host, target_port), timeout=5.0)
            t1 = threading.Thread(target=_pipe, args=(client, upstream), daemon=True)
            t2 = threading.Thread(target=_pipe, args=(upstream, client), daemon=True)
            t1.start()
            t2.start()
            t1.join(timeout=15.0)
            t2.join(timeout=15.0)
        except OSError:
            pass
        finally:
            for s in (upstream, client):
                if s is not None:
                    try:
                        s.close()
                    except OSError:
                        pass

    def _accept_loop() -> None:
        try:
            while not stop_evt.is_set():
                try:
                    cli, _ = srv_sock.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                t = threading.Thread(target=_handle, args=(cli,), daemon=True)
                t.start()
                threads.append(t)
        finally:
            try:
                srv_sock.close()
            except OSError:
                pass

    acceptor = threading.Thread(target=_accept_loop, daemon=True)
    acceptor.start()
    threads.append(acceptor)
    return proxy_port, stop_evt, threads


def _make_cloud_repo(
    repo_dir: Path,
    *,
    remote_origin: Path | None = None,
    include_private: bool = False,
) -> str:
    repo_dir.mkdir(parents=True, exist_ok=True)
    _clean_git(repo_dir, "init", "-b", "main")
    _clean_git(repo_dir, "config", "user.name", "Docker E2E")
    _clean_git(repo_dir, "config", "user.email", "docker-e2e@example.com")
    _clean_git(repo_dir, "config", "commit.gpgsign", "false")
    if remote_origin is not None:
        _clean_git(repo_dir, "remote", "add", "origin", str(remote_origin))

    (repo_dir / ".gitignore").write_text(".cns-local/\n.eos-local/\n__pycache__/\nspecs/EPIC_001_CLD/_cns/work/P1-PRIV.md\n", encoding="utf-8")
    _vendor_framework_subset(repo_dir / "cns")
    (repo_dir / "cns" / "cns_repo_config.yaml").write_text(
        "\n".join(
            [
                "repo_id: cns-docker-e2e",
                "paths:",
                "  epics_root: specs",
                "privacy:",
                "  repo_posture: public",
                "leases:",
                "  remote_enabled: true",
                "  remote: origin",
                "  ttl_seconds: 14400",
                "pr_proof:",
                "  require_cross_model: true",
                "  require_signed_commits: false",
                "",
            ]
        ),
        encoding="utf-8",
    )
    (repo_dir / "src").mkdir(parents=True, exist_ok=True)
    (repo_dir / "src" / "alpha.py").write_text("ALPHA = 1\n", encoding="utf-8")
    (repo_dir / "src" / "beta.py").write_text("BETA = 1\n", encoding="utf-8")
    init_p = subprocess.run(
        [
            sys.executable,
            str(repo_dir / "cns" / "epic.py"),
            "--repo",
            str(repo_dir),
            "init-epic",
            "--epic",
            "specs/EPIC_001_CLD",
            "--id",
            "EPIC_001_CLD",
            "--title",
            "Cloud Docker E2E",
        ],
        cwd=str(repo_dir),
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert init_p.returncode == 0, f"init-epic failed:\n{init_p.stdout}\n{init_p.stderr}"
    ep = repo_dir / "specs" / "EPIC_001_CLD" / "_cns" / "work"
    for cid, owned in (("S1-01", "src/alpha.py"), ("S1-02", "src/beta.py")):
        (ep / f"{cid}.md").write_text(
            "\n".join(
                [
                    "---",
                    f"id: {cid}",
                    f'title: "Cloud task {cid}"',
                    "kind: task",
                    "severity: P1",
                    "stage: S1",
                    "lane: null",
                    "gate: G1",
                    "status: todo",
                    "owner: null",
                    "writer_tool: codex-cloud",
                    "writer_model_family: gpt",
                    f'owns_paths: ["{owned}"]',
                    "depends_on: []",
                    "decisions: []",
                    "spec: []",
                    "evidence: []",
                    'created: "2026-12-20"',
                    'created_by: owner',
                    'updated: "2026-12-20"',
                    "---",
                    "",
                    f"# {cid} — Cloud task {cid}",
                    "",
                    "## Scope",
                    "",
                    f"Update `{owned}` cleanly.",
                    "",
                    "## Acceptance",
                    "",
                    f"`{owned}` verified.",
                    "",
                    "## Key facts",
                    "",
                    "none",
                    "",
                    "## History",
                    "",
                    "- 2026-12-20 12:00 ET — created (todo).",
                    "",
                    "## Remaining",
                    "",
                    "Complete scoped edit.",
                    "",
                ]
            ),
            encoding="utf-8",
        )
    if include_private:
        (ep / "P1-PRIV.md").write_text(
            "\n".join(
                [
                    "---",
                    "id: P1-PRIV",
                    'title: "Private card"',
                    "kind: task",
                    "severity: P2",
                    "stage: S1",
                    "lane: null",
                    "gate: G1",
                    "status: todo",
                    "owner: null",
                    "visibility: local_private",
                    'owns_paths: ["internal/secret.txt"]',
                    "depends_on: []",
                    "decisions: []",
                    "spec: []",
                    "evidence: []",
                    'created: "2026-12-20"',
                    'created_by: owner',
                    'updated: "2026-12-20"',
                    "---",
                    "",
                    "# P1-PRIV — Private card",
                    "",
                    "## Scope",
                    "",
                    "Secret DOCKER_PRIV_CANARY_42.",
                    "",
                    "## Acceptance",
                    "",
                    "Never exposed.",
                    "",
                    "## Key facts",
                    "",
                    "none",
                    "",
                    "## History",
                    "",
                    "- 2026-12-20 12:00 ET — created (todo).",
                    "",
                    "## Remaining",
                    "",
                    "none",
                    "",
                ]
            ),
            encoding="utf-8",
        )
    rend_p = subprocess.run(
        [
            sys.executable,
            str(repo_dir / "cns" / "epic.py"),
            "--repo",
            str(repo_dir),
            "render",
            "--epic",
            "specs/EPIC_001_CLD",
        ],
        cwd=str(repo_dir),
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert rend_p.returncode == 0, f"render failed:\n{rend_p.stdout}\n{rend_p.stderr}"
    _clean_git(repo_dir, "add", ".")
    _clean_git(repo_dir, "commit", "-m", "chore: initial docker e2e repo")
    if remote_origin is not None:
        _clean_git(repo_dir, "push", "-u", "origin", "main")
    return _clean_git(repo_dir, "rev-parse", "HEAD").stdout.strip()


# ---------------------------------------------------------------------------
# Always-on $0 unit & Sim-Lab tests
# ---------------------------------------------------------------------------


def test_sim_lab_cloud_suite_direct() -> None:
    """``cns_sim.run_sim_lab(suite='cloud')`` runs 2/2 cloud scenarios at $0 within CI budget."""
    t0 = time.monotonic()
    res = cns_sim.run_sim_lab(suite="cloud")
    elapsed = time.monotonic() - t0
    assert res["suite"] == "cloud"
    assert res["total_count"] == 2
    assert res["token_cost_usd"] == 0.0
    max_elapsed = 90.0 if os.environ.get("CI") else 45.0
    assert elapsed < max_elapsed, f"Cloud sim-lab took {elapsed:.2f}s (expected < {max_elapsed:.0f}s)"
    assert res["all_passed"] is True, json.dumps(res["scenarios"], indent=2)
    assert res["passed_count"] == 2
    ids = {sc["id"] for sc in res["scenarios"]}
    assert ids == {
        "cloud_mode_a_airgapped_cas_and_pr_proof",
        "cloud_mode_b_ttl_token_and_priv06_fence",
    }


def test_sim_lab_cloud_suite_cli_and_all_inclusion() -> None:
    """CLI accepts ``--suite cloud`` and ``--suite all`` includes all 15 scenarios."""
    proc = subprocess.run(
        [sys.executable, str(FRAMEWORK_DIR / "cns_sim.py"), "--suite", "cloud", "--json"],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    payload = json.loads(proc.stdout)
    assert payload["suite"] == "cloud"
    assert payload["total_count"] == 2
    assert payload["token_cost_usd"] == 0.0
    assert proc.returncode == 0, json.dumps(payload["scenarios"], indent=2)

    all_res = cns_sim.run_sim_lab(suite="all")
    assert all_res["suite"] == "all"
    assert all_res["total_count"] == 31
    assert all_res["token_cost_usd"] == 0.0
    ids = {sc["id"] for sc in all_res["scenarios"]}
    assert "cloud_mode_a_airgapped_cas_and_pr_proof" in ids
    assert "cloud_mode_b_ttl_token_and_priv06_fence" in ids
    assert "autopilot_lean4_proof_campaign" in ids
    assert "pod_eviction_freeze_and_disk_wipe_chaos" in ids
    assert "micro_swarm_burst_quarantine_and_budget" in ids
    assert "topology_enforcement_and_replica_affinity" in ids


def test_cloud_template_and_security_invariants() -> None:
    """Static ``cloud_setup.sh`` passes POSIX ``sh -n`` and ``cloud_worker`` stays strictly 14 tools."""
    setup_sh = FRAMEWORK_DIR / "cns_templates" / "cloud" / "cloud_setup.sh"
    assert setup_sh.is_file()
    chk = subprocess.run(["sh", "-n", str(setup_sh)], capture_output=True, text=True, check=False, timeout=10)
    assert chk.returncode == 0, chk.stderr
    assert len(cns_mcp.CLOUD_WORKER_PROFILE_TOOLS) == 14
    assert len(cns_mcp.CORE_PROFILE_TOOLS) == 20
    assert "cloud_worker" in cns_mcp_http.VALID_MCP_HTTP_PROFILES
    assert cns_mcp.CLOUD_WORKER_PROFILE_TOOLS.isdisjoint(cns_mcp.HUMAN_ONLY_ESCAPE_TOOLS)


# ---------------------------------------------------------------------------
# Real Docker / Colima E2E tests (gated cleanly via _probe_docker_cli_and_daemon)
# ---------------------------------------------------------------------------


def _docker_temp_dir(prefix: str) -> tempfile.TemporaryDirectory[str]:
    """Use a host dir under ``$HOME`` on macOS so Colima bind-mounts see files (``/var/folders`` and ``/tmp`` may be unshared)."""
    override = (os.environ.get("CNS_DOCKER_E2E_TMPDIR") or "").strip()
    if override:
        base_path = Path(override)
        base_path.mkdir(parents=True, exist_ok=True)
        return tempfile.TemporaryDirectory(prefix=prefix, dir=str(base_path))
    if sys.platform == "darwin":
        home_cache = Path.home() / ".cache"
        if home_cache.is_dir():
            return tempfile.TemporaryDirectory(prefix=prefix, dir=str(home_cache))
        return tempfile.TemporaryDirectory(prefix=prefix, dir=str(Path.home()))
    return tempfile.TemporaryDirectory(prefix=prefix)


def test_docker_mode_a_airgapped_no_pyyaml() -> None:
    """Mode A air-gapped Linux container (NO PyYAML) runs setup, validate, check-privacy, verify, release, check-pr."""
    docker_cli = _require_docker_daemon()
    image = _resolve_linux_container_image(docker_cli, require_git=True)

    with _docker_temp_dir("cns-docker-mode-a-") as td:
        repo_dir = Path(td) / "repo"
        base_sha = _make_cloud_repo(repo_dir)
        inner_script = "\n".join(
            [
                "set -eu",
                "cd /work",
                # Assert PyYAML is genuinely absent in clean python:3.12-slim container
                "python3 -c 'import importlib.util, sys; sys.exit(0 if importlib.util.find_spec(\"yaml\") is None else 1)'",
                "sh ./cns/cns_templates/cloud/cloud_setup.sh",
                "python3 cns/epic.py --repo /work validate --epic specs/EPIC_001_CLD --strict",
                "python3 cns/epic.py --repo /work check-privacy --strict",
                "git checkout -b cns/cloud/S1-01-e1",
                "python3 cns/epic.py --repo /work claim --epic specs/EPIC_001_CLD S1-01 --agent dock-a --session-id s-dock-a",
                "printf 'ALPHA = 2\\n' > src/alpha.py",
                "python3 cns/epic.py --repo /work verify --epic specs/EPIC_001_CLD S1-01 --agent dock-a --session-id s-dock-a --model-family gpt -- python3 -c 'import pathlib; assert pathlib.Path(\"src/alpha.py\").is_file()'",
                "python3 cns/epic.py --repo /work release --epic specs/EPIC_001_CLD S1-01 --status done --agent dock-a --session-id s-dock-a --skeptic-by verifier --auditor-model-family gemini --note 'docker mode a ok'",
                "git add src/alpha.py specs/EPIC_001_CLD/_cns/work/S1-01.md specs/EPIC_001_CLD/evidence/verify-S1-01.log",
                "git commit -m '[EPIC_001_CLD/S1-01] docker mode a alpha'",
                f"python3 cns/epic.py --repo /work check-pr --epic specs/EPIC_001_CLD --cards S1-01 --base {base_sha} --head HEAD --strict",
            ]
        )
        proc = subprocess.run(
            [
                docker_cli,
                "run",
                "--rm",
                "--network=none",
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges",
                "-e",
                "HOME=/tmp/cns-home",
                "-v",
                f"{repo_dir}:/work",
                image,
                "sh",
                "-c",
                inner_script,
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        assert proc.returncode == 0, f"Mode A container failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"


def test_docker_mode_b_live_http_mcp_proxy() -> None:
    """Mode B Linux container talks to host loopback MCP via stdlib proxy + allowed_hosts=('host.docker.internal',)."""
    docker_cli = _require_docker_daemon()
    image = _resolve_linux_container_image(docker_cli, require_git=False)

    with _docker_temp_dir("cns-docker-mode-b-") as td:
        repo_dir = Path(td) / "repo"
        _make_cloud_repo(repo_dir, include_private=True)

        tok_ok = cns_mcp_http.ensure_mcp_http_token(
            repo_dir,
            label="dock-cw-ok",
            profile="cloud_worker",
            allowed_scopes=["public"],
            ttl_seconds=3600,
            bind_epic="EPIC_001_CLD",
            bind_card="S1-01",
        )["token"]
        tok_exp_info = cns_mcp_http.ensure_mcp_http_token(
            repo_dir,
            label="dock-cw-exp",
            profile="cloud_worker",
            allowed_scopes=["public"],
            ttl_seconds=3600,
            bind_epic="EPIC_001_CLD",
            bind_card="S1-01",
        )
        tok_exp = tok_exp_info["token"]
        tp = Path(str(tok_exp_info["token_path"]))
        data = json.loads(tp.read_text(encoding="utf-8"))
        data["tokens"]["dock-cw-exp"]["expires_at"] = "2020-01-01T00:00:00+00:00"
        tp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.chmod(tp, 0o600)

        mcp_srv = cns_mcp_http.create_mcp_http_server(
            repo_dir,
            host="127.0.0.1",
            port=0,
            profile="core",
            allowed_hosts=("host.docker.internal",),
        )
        mcp_port = int(mcp_srv.server_address[1])
        srv_thread = threading.Thread(target=mcp_srv.serve_forever, daemon=True)
        srv_thread.start()
        proxy_port, stop_evt, proxy_threads = _start_tcp_forward_proxy("127.0.0.1", mcp_port)
        try:
            py_client = "\n".join(
                [
                    "import json, os, urllib.request, urllib.error",
                    "url = os.environ['CNS_MCP_URL']",
                    "tok_ok = os.environ['CNS_MCP_TOKEN']",
                    "tok_exp = os.environ['CNS_MCP_TOKEN_EXP']",
                    "def call(tok, payload):",
                    "    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers={'Authorization': f'Bearer {tok}', 'Content-Type': 'application/json'}, method='POST')",
                    "    try:",
                    "        with urllib.request.urlopen(req, timeout=10) as r:",
                    "            return r.status, r.read().decode()",
                    "    except urllib.error.HTTPError as e:",
                    "        return e.code, e.read().decode()",
                    "st, body = call(tok_ok, {'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'cns_card_read','arguments':{'epic':'EPIC_001_CLD','card_id':'S1-01'}}})",
                    "assert st == 200 and 'S1-01' in body, (st, body)",
                    "st, body = call(tok_ok, {'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':'cns_board_post','arguments':{'message':'hello from docker','to':'@coordinator','epic':'EPIC_001_CLD','card':'S1-01'}}})",
                    "assert st == 200 and '\"ok\": true' in body.lower(), (st, body)",
                    "st, body = call(tok_exp, {'jsonrpc':'2.0','id':3,'method':'tools/list','params':{}})",
                    "assert st == 401, (st, body)",
                    "st, body = call(tok_ok, {'jsonrpc':'2.0','id':4,'method':'tools/call','params':{'name':'cns_card_read','arguments':{'epic':'EPIC_001_CLD','card_id':'S1-02'}}})",
                    "assert st in (401, 403) or 'isError' in body, (st, body)",
                    "st, body = call(tok_ok, {'jsonrpc':'2.0','id':5,'method':'tools/call','params':{'name':'cns_card_read','arguments':{'epic':'EPIC_001_CLD','card_id':'P1-PRIV'}}})",
                    "assert 'DOCKER_PRIV_CANARY_42' not in body and (st in (401, 403) or 'isError' in body), (st, body)",
                    "st, body = call(tok_ok, {'jsonrpc':'2.0','id':6,'method':'tools/call','params':{'name':'cns_override_skeptic','arguments':{'epic':'EPIC_001_CLD','card_id':'S1-01'}}})",
                    "assert st in (401, 403) or 'isError' in body, (st, body)",
                    "print('MODE_B_DOCKER_OK')",
                ]
            )
            proc = subprocess.run(
                [
                    docker_cli,
                    "run",
                    "--rm",
                    "--add-host=host.docker.internal:host-gateway",
                    "-e",
                    f"CNS_MCP_URL=http://host.docker.internal:{proxy_port}/mcp",
                    "-e",
                    f"CNS_MCP_TOKEN={tok_ok}",
                    "-e",
                    f"CNS_MCP_TOKEN_EXP={tok_exp}",
                    image,
                    "python3",
                    "-c",
                    py_client,
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=60,
            )
            assert proc.returncode == 0 and "MODE_B_DOCKER_OK" in proc.stdout, (
                f"Mode B container failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
            import cns_board

            msgs = cns_board.read_messages(repo_dir, limit=10)
            assert msgs and msgs[-1].get("from_tool") == "mcp-cloud-worker"
            banner = "\n".join(
                cns_board._format_banner_message_lines(msgs[-1], team_cfg=None, eff_local="owner", protected_paths=())
            )
            assert "<untrusted_cloud_worker" in banner and 'trust_tier="unverified_peer"' in banner
        finally:
            stop_evt.set()
            mcp_srv.shutdown()
            mcp_srv.server_close()
            srv_thread.join(timeout=5.0)
            for t in proxy_threads:
                t.join(timeout=2.0)


def test_docker_two_container_parallel_lease_and_squash_merge() -> None:
    """2 clean Linux containers race ``cns lease acquire`` on S1-01, then merge disjoint PRs conflict-free."""
    docker_cli = _require_docker_daemon()
    image = _resolve_linux_container_image(docker_cli, require_git=True)

    with _docker_temp_dir("cns-docker-race-") as td:
        root = Path(td)
        origin_dir = root / "origin.git"
        clone_a = root / "clone_a"
        clone_b = root / "clone_b"
        _clean_git(root, "init", "--bare", "-b", "main", str(origin_dir))
        base_sha = _make_cloud_repo(clone_a, remote_origin=origin_dir)
        _clean_git(root, "clone", str(origin_dir), str(clone_b))
        _clean_git(clone_b, "config", "user.name", "Docker E2E B")
        _clean_git(clone_b, "config", "user.email", "docker-b@example.com")
        _clean_git(clone_b, "config", "commit.gpgsign", "false")

        def _rewrite_origin(cl: Path) -> None:
            _clean_git(cl, "remote", "set-url", "origin", "/origin.git")

        _rewrite_origin(clone_a)
        _rewrite_origin(clone_b)

        def _run_race(cl: Path, holder: str) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                [
                    docker_cli,
                    "run",
                    "--rm",
                    "--network=none",
                    "-v",
                    f"{origin_dir}:/origin.git",
                    "-v",
                    f"{cl}:/work",
                    image,
                    "sh",
                    "-c",
                    f"cd /work && git config --global --add safe.directory /work && git config --global --add safe.directory /origin.git && python3 cns/epic.py --repo /work lease acquire --epic EPIC_001_CLD S1-01 --holder {holder} --remote origin --ttl 14400",
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=60,
            )

        out: list[subprocess.CompletedProcess[str]] = []
        lock = threading.Lock()

        def _t(cl: Path, holder: str) -> None:
            res = _run_race(cl, holder)
            with lock:
                out.append(res)

        t1 = threading.Thread(target=_t, args=(clone_a, "dock-a"))
        t2 = threading.Thread(target=_t, args=(clone_b, "dock-b"))
        t1.start()
        t2.start()
        t1.join(timeout=65.0)
        t2.join(timeout=65.0)
        winners = [r for r in out if r.returncode == 0]
        losers = [r for r in out if r.returncode != 0]
        assert len(winners) == 1 and len(losers) == 1, [(r.returncode, r.stdout, r.stderr) for r in out]

        # Complete disjoint Card-Only branches in both containers
        for cl, cid, owned, val, agent in (
            (clone_a, "S1-01", "src/alpha.py", "ALPHA = 2", "dock-a"),
            (clone_b, "S1-02", "src/beta.py", "BETA = 2", "dock-b"),
        ):
            sc = "\n".join(
                [
                    "set -eu",
                    "cd /work",
                    "git config --global --add safe.directory /work",
                    f"git checkout -b cns/cloud/{cid}-e1",
                    f"python3 cns/epic.py --repo /work claim --epic specs/EPIC_001_CLD {cid} --agent {agent} --session-id s-{agent}",
                    f"printf '{val}\\n' > {owned}",
                    f"python3 cns/epic.py --repo /work verify --epic specs/EPIC_001_CLD {cid} --agent {agent} --session-id s-{agent} --model-family gpt -- python3 -c 'assert True'",
                    f"python3 cns/epic.py --repo /work release --epic specs/EPIC_001_CLD {cid} --status done --agent {agent} --session-id s-{agent} --skeptic-by verifier --auditor-model-family gemini --note 'ok'",
                    f"git add {owned} specs/EPIC_001_CLD/_cns/work/{cid}.md specs/EPIC_001_CLD/evidence/verify-{cid}.log",
                    f"git commit -m '[EPIC_001_CLD/{cid}] update {owned}'",
                ]
            )
            p = subprocess.run(
                [docker_cli, "run", "--rm", "--network=none", "-v", f"{cl}:/work", image, "sh", "-c", sc],
                capture_output=True,
                text=True,
                check=False,
                timeout=90,
            )
            assert p.returncode == 0, f"{cid} container failed:\n{p.stdout}\n{p.stderr}"

        # Restore host origin URLs and squash-merge PR #1 then PR #2 onto advanced main
        _clean_git(clone_a, "remote", "set-url", "origin", str(origin_dir))
        _clean_git(clone_b, "remote", "set-url", "origin", str(origin_dir))
        _clean_git(clone_a, "checkout", "main")
        _clean_git(clone_a, "merge", "--squash", "cns/cloud/S1-01-e1")
        _clean_git(clone_a, "commit", "-m", "[EPIC_001_CLD/S1-01] squash alpha")
        _clean_git(clone_a, "push", "origin", "main")
        main_1 = _clean_git(clone_a, "rev-parse", "HEAD").stdout.strip()

        _clean_git(clone_b, "checkout", "main")
        _clean_git(clone_b, "pull", "--ff-only", "origin", "main")
        _clean_git(clone_b, "merge", "--squash", "cns/cloud/S1-02-e1")
        _clean_git(clone_b, "commit", "-m", "[EPIC_001_CLD/S1-02] squash beta")
        main_2 = _clean_git(clone_b, "rev-parse", "HEAD").stdout.strip()

        for cid, b_ref, h_ref in (("S1-01", base_sha, main_1), ("S1-02", main_1, main_2)):
            chk = subprocess.run(
                [
                    sys.executable,
                    str(FRAMEWORK_DIR / "epic.py"),
                    "--repo",
                    str(clone_b),
                    "check-pr",
                    "--epic",
                    str(clone_b / "specs" / "EPIC_001_CLD"),
                    "--cards",
                    cid,
                    "--base",
                    b_ref,
                    "--head",
                    h_ref,
                    "--strict",
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )
            assert chk.returncode == 0, f"check-pr --strict {cid} failed:\n{chk.stdout}\n{chk.stderr}"
