"""Tests for S1-04: Apache-2.0 Herdr plugin, install_plugin --target herdr, and PRIV-06 herdr-dagr export."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
SCRIPTS = ROOT / "scripts"
HERDR_PLUGIN = ROOT / "plugins" / "herdr-swarmcns"
INSTALLER_SCRIPT = SCRIPTS / "install_plugin.py"

for _p in (str(FRAMEWORK), str(SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_dagr_export  # noqa: E402
from cns_version import CNS_VERSION  # noqa: E402
import install_plugin  # noqa: E402


def _load_toml(path: Path) -> dict:
    raw = path.read_text(encoding="utf-8")
    try:
        import tomllib

        return tomllib.loads(raw)
    except ImportError:
        import re

        data: dict = {}
        actions: list[dict] = []
        current_action: dict | None = None
        for line in raw.splitlines():
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            if s == "[[actions]]":
                current_action = {}
                actions.append(current_action)
                continue
            m = re.match(r'^([a-zA-Z0-9_]+)\s*=\s*(.+)$', s)
            if not m:
                continue
            k, v = m.group(1), m.group(2).strip()
            parsed = json.loads(v) if v.startswith(('"', "[")) else v
            if current_action is not None:
                current_action[k] = parsed
            else:
                data[k] = parsed
        data["actions"] = actions
        return data


def _init_git_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test User"], check=True)


def _write_epic(
    root: Path,
    epic_id: str,
    *,
    title: str = "Sample Epic",
    extra_fm: str = "",
    meta_dir_name: str = "_cns",
) -> Path:
    ep_dir = root / "specs" / epic_id
    meta = ep_dir / meta_dir_name
    (meta / "work").mkdir(parents=True, exist_ok=True)
    (meta / "EPIC.md").write_text(
        f"---\nid: {epic_id}\ntitle: \"{title}\"\nstatus: active\n{extra_fm}---\n\n# {epic_id}\n",
        encoding="utf-8",
    )
    return ep_dir


def _write_card(
    ep_dir: Path,
    card_id: str,
    *,
    title: str = "Card",
    status: str = "todo",
    stage: str = "S1",
    gate: str | None = None,
    depends_on: list[str] | None = None,
    agent: str | None = None,
    extra_fm: str = "",
    meta_dir_name: str = "_cns",
) -> Path:
    deps_yaml = json.dumps(depends_on or [])
    gate_line = f'gate: "{gate}"\n' if gate else "gate: null\n"
    agent_line = f'agent: "{agent}"\n' if agent else "agent: null\n"
    card_path = ep_dir / meta_dir_name / "work" / f"{card_id}.md"
    card_path.write_text(
        (
            f"---\nid: {card_id}\ntitle: \"{title}\"\nstage: {stage}\n{gate_line}"
            f"status: {status}\n{agent_line}depends_on: {deps_yaml}\n{extra_fm}---\n\n"
            f"# {card_id} — {title}\n"
        ),
        encoding="utf-8",
    )
    return card_path


def _write_receipt(repo: Path, ep_dir: Path, epic_id: str, card_id: str, *, status: str = "PASS", exit_code: int = 0) -> tuple[str, str]:
    rel_ref = f"evidence/verify_{card_id}.md"
    rec_path = ep_dir / rel_ref
    rec_path.parent.mkdir(parents=True, exist_ok=True)
    rec_bytes = f"# Verify receipt {epic_id}/{card_id}\nstatus: {status}\nexit_code: {exit_code}\n".encode("utf-8")
    rec_path.write_bytes(rec_bytes)
    sha = f"sha256:{hashlib.sha256(rec_bytes).hexdigest()}"
    local_dir = repo / ".cns-local"
    local_dir.mkdir(parents=True, exist_ok=True)
    row = {
        "epic": epic_id,
        "card_id": card_id,
        "card_uid": f"{epic_id}:{card_id}",
        "receipt_sha256": sha,
        "receipt_path": f"specs/{epic_id}/{rel_ref}",
        "status": status,
        "exit_code": exit_code,
        "verifier": "verifier-test",
    }
    with (local_dir / "verify_receipts.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")
    return rel_ref, sha


# ---------------------------------------------------------------------------
# 1. Herdr Plugin Manifest, License & POSIX Scripts
# ---------------------------------------------------------------------------


def test_herdr_plugin_license_and_manifest() -> None:
    assert (HERDR_PLUGIN / "LICENSE").read_bytes() == (ROOT / "plugins" / "LICENSE").read_bytes()
    assert "Apache License" in (HERDR_PLUGIN / "LICENSE").read_text(encoding="utf-8")

    readme = (HERDR_PLUGIN / "README.md").read_text(encoding="utf-8")
    assert "SwarmCNS for Herdr" in readme
    assert "Apache-2.0" in readme

    manifest = _load_toml(HERDR_PLUGIN / "herdr-plugin.toml")
    assert manifest["id"] == "swarmcns.cns"
    assert manifest["version"] == CNS_VERSION
    assert manifest["min_herdr_version"] == "0.7.4"
    assert manifest["license"] == "Apache-2.0"
    assert manifest["platforms"] == ["macos", "linux"]

    actions = manifest.get("actions") or []
    assert len(actions) == 5
    seen_ids: set[str] = set()
    for action in actions:
        aid = action["id"]
        assert "." not in aid
        assert aid not in seen_ids
        seen_ids.add(aid)
        assert action["title"].startswith("SwarmCNS:")
        assert set(action["contexts"]).issubset({"global", "workspace", "pane"})
        cmd = action["command"]
        assert isinstance(cmd, list) and len(cmd) >= 2
        script_path = HERDR_PLUGIN / cmd[1]
        assert script_path.is_file(), f"Missing script entrypoint: {script_path}"


def test_herdr_plugin_scripts_syntax_exec_and_no_unstable_apis() -> None:
    scripts_dir = HERDR_PLUGIN / "scripts"
    expected = {
        "common.sh",
        "cns-top.sh",
        "cns-status.sh",
        "cns-race-compare.sh",
        "cns-board-tail.sh",
        "cns-dashboard.sh",
    }
    found = {p.name for p in scripts_dir.glob("*.sh")}
    assert expected.issubset(found)

    for name in sorted(expected):
        p = scripts_dir / name
        mode = p.stat().st_mode
        assert bool(mode & stat.S_IXUSR), f"Script must be executable: {p}"
        subprocess.run(["bash", "-n", str(p)], check=True)
        subprocess.run(["sh", "-n", str(p)], check=True)
        text = p.read_text(encoding="utf-8")
        for forbidden in ("agent start", "agent prompt", "herdr agent"):
            assert forbidden not in text, f"Forbidden unstable Herdr API '{forbidden}' in {p}"


def test_herdr_plugin_scripts_dispatch_and_missing_cli_error(tmp_path: Path) -> None:
    fake_bin = tmp_path / "fake-cns"
    fake_bin.write_text("#!/usr/bin/env sh\nprintf 'CALLED:%s\\n' \"$*\"\n", encoding="utf-8")
    fake_bin.chmod(0o755)

    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()

    env = dict(os.environ)
    env["CNS_BIN"] = str(fake_bin)
    env["CNS_REPO_ROOT"] = str(repo_dir)

    cases = [
        ("cns-top.sh", ["--once"], "CALLED:top --once"),
        ("cns-status.sh", [], "CALLED:status"),
        ("cns-race-compare.sh", ["race-123"], "CALLED:worktree compare race-123"),
        ("cns-race-compare.sh", [], "CALLED:worktree list"),
        ("cns-board-tail.sh", ["--limit", "5"], "CALLED:board tail --limit 5"),
        ("cns-dashboard.sh", ["--no-open"], "CALLED:site serve --no-open"),
    ]
    for script_name, args, expected_out in cases:
        proc = subprocess.run(
            ["sh", str(HERDR_PLUGIN / "scripts" / script_name), *args],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        assert expected_out in proc.stdout

    # Missing CLI fails loudly with exit 127 and install hint.
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    missing_env = {
        "PATH": str(empty_bin),
        "HOME": str(tmp_path / "no-home"),
        "CNS_REPO_ROOT": str(repo_dir),
    }
    proc = subprocess.run(
        ["/bin/sh", str(HERDR_PLUGIN / "scripts" / "cns-status.sh")],
        env=missing_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 127
    assert "install_global.py" in proc.stderr


# ---------------------------------------------------------------------------
# 2. scripts/install_plugin.py --target herdr + --check parity
# ---------------------------------------------------------------------------


def test_install_plugin_herdr_lifecycle_and_check_parity(tmp_path: Path) -> None:
    assert len(install_plugin.VALID_TARGETS) == 10
    assert "herdr" in install_plugin.COMPANION_TARGETS
    assert "herdr" in install_plugin.CLI_TARGETS

    prefix = tmp_path / "herdr-config"
    cns_home = tmp_path / "cns-home"

    # Dry-run writes nothing.
    dry = subprocess.run(
        [sys.executable, str(INSTALLER_SCRIPT), "--target", "herdr", "--prefix", str(prefix), "--cns-home", str(cns_home), "--dry-run", "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    dry_data = json.loads(dry.stdout)
    assert dry_data["ok"] is True and dry_data["status"] == "dry_run"
    assert not prefix.exists()

    # Fresh install writes plugin bundle with executable scripts.
    inst = subprocess.run(
        [sys.executable, str(INSTALLER_SCRIPT), "--target", "herdr", "--prefix", str(prefix), "--cns-home", str(cns_home), "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    inst_data = json.loads(inst.stdout)
    assert inst_data["ok"] is True and inst_data["status"] == "installed"
    install_dir = Path(inst_data["install_dir"])
    assert install_dir == prefix / "plugins" / "swarmcns.cns"
    for sh_file in (install_dir / "scripts").glob("*.sh"):
        assert bool(sh_file.stat().st_mode & stat.S_IXUSR)

    # Second install without --upgrade refuses.
    dup = subprocess.run(
        [sys.executable, str(INSTALLER_SCRIPT), "--target", "herdr", "--prefix", str(prefix), "--cns-home", str(cns_home), "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert dup.returncode == 1
    assert json.loads(dup.stdout)["status"] == "already_installed"

    # --check passes immediately after install.
    chk_ok = subprocess.run(
        [sys.executable, str(INSTALLER_SCRIPT), "--target", "herdr", "--prefix", str(prefix), "--cns-home", str(cns_home), "--check", "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    chk_ok_data = json.loads(chk_ok.stdout)
    assert chk_ok_data["ok"] is True and chk_ok_data["status"] == "ok"

    # Content drift detected.
    target_readme = install_dir / "README.md"
    target_readme.write_text("drifted\n", encoding="utf-8")
    chk_drift = subprocess.run(
        [sys.executable, str(INSTALLER_SCRIPT), "--target", "herdr", "--prefix", str(prefix), "--cns-home", str(cns_home), "--check", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert chk_drift.returncode == 1
    drift_data = json.loads(chk_drift.stdout)
    assert drift_data["status"] == "drift"
    assert str(target_readme) in drift_data["drifted"]

    # Mode mismatch (missing +x) detected.
    target_script = install_dir / "scripts" / "cns-top.sh"
    target_script.chmod(0o644)
    chk_mode = subprocess.run(
        [sys.executable, str(INSTALLER_SCRIPT), "--target", "herdr", "--prefix", str(prefix), "--cns-home", str(cns_home), "--check", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert chk_mode.returncode == 1
    assert str(target_script) in json.loads(chk_mode.stdout)["mode_mismatch"]

    # --upgrade restores parity.
    upg = subprocess.run(
        [sys.executable, str(INSTALLER_SCRIPT), "--target", "herdr", "--prefix", str(prefix), "--cns-home", str(cns_home), "--upgrade", "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(upg.stdout)["status"] == "upgraded"
    chk_restored = subprocess.run(
        [sys.executable, str(INSTALLER_SCRIPT), "--target", "herdr", "--prefix", str(prefix), "--cns-home", str(cns_home), "--check", "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(chk_restored.stdout)["ok"] is True


def test_detect_and_check_all_includes_herdr(tmp_path: Path) -> None:
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    assert install_plugin.detect_installed_plugins(home_dir=fake_home) == []

    herdr_prefix = fake_home / ".config" / "herdr"
    res = install_plugin.install_plugin("herdr", prefix=herdr_prefix, cns_home=tmp_path / "cns")
    assert res["ok"] is True
    detected = install_plugin.detect_installed_plugins(home_dir=fake_home)
    assert any(item["target"] == "herdr" and item["version"] == CNS_VERSION for item in detected)

    chk_all = subprocess.run(
        [sys.executable, str(INSTALLER_SCRIPT), "--target", "all", "--home-dir", str(fake_home), "--check", "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    summary = json.loads(chk_all.stdout)
    assert summary["ok"] is True and "herdr" in summary["targets"]


# ---------------------------------------------------------------------------
# 3. framework/cns_dagr_export.py (schema, evidence tiers, PRIV-06)
# ---------------------------------------------------------------------------


def test_dagr_export_example_epic_schema() -> None:
    demo = ROOT / "examples" / "EPIC_001_DEM"
    payload = cns_dagr_export.export_herdr_dagr(demo)
    assert payload["dagr"] == 3
    assert payload["schema"] == "herdr-dagr/v3"
    assert payload["privacy"]["priv06_enforced"] is True
    assert payload["privacy"]["include_private"] is False

    projects = {p["id"]: p for p in payload["projects"]}
    assert "EPIC_001_DEM" in projects

    tasks = {t["id"]: t for t in payload["tasks"]}
    assert "EPIC_001_DEM:S1-01" in tasks
    assert "EPIC_001_DEM:S2-01" in tasks
    assert tasks["EPIC_001_DEM:S2-01"]["depends_on"] == ["EPIC_001_DEM:S1-01"]
    assert tasks["EPIC_001_DEM:S2-01"]["deps"] == ["EPIC_001_DEM:S1-01"]
    assert tasks["EPIC_001_DEM:S1-01"]["evidence_tier"] == "asserted"
    assert tasks["EPIC_001_DEM:S1-01"]["state"] == "queued"


def test_dagr_export_evidence_tiers_and_gate_join(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    ep_dir = _write_epic(repo, "EPIC_100_EVD", title="Evidence Test")

    ref_ok, sha_ok = _write_receipt(repo, ep_dir, "EPIC_100_EVD", "S1-01", status="PASS", exit_code=0)
    _write_card(
        ep_dir,
        "S1-01",
        title="Verified",
        status="done",
        gate="G1",
        extra_fm=f"evidence_hashes:\n  {ref_ok}: {sha_ok}\n",
    )

    # Tampered receipt file on disk -> MUST NOT earn 'verified'.
    ref_bad, sha_bad = _write_receipt(repo, ep_dir, "EPIC_100_EVD", "S1-02", status="PASS", exit_code=0)
    (ep_dir / ref_bad).write_text("tampered!\n", encoding="utf-8")
    _write_card(
        ep_dir,
        "S1-02",
        title="Tampered",
        status="done",
        gate="G1",
        extra_fm=f"evidence_hashes:\n  {ref_bad}: {sha_bad}\n",
    )

    # FAIL receipt -> MUST NOT earn 'verified'.
    ref_fail, sha_fail = _write_receipt(repo, ep_dir, "EPIC_100_EVD", "S1-03", status="FAIL", exit_code=1)
    _write_card(
        ep_dir,
        "S1-03",
        title="Failed receipt",
        status="done",
        extra_fm=f"evidence_hashes:\n  {ref_fail}: {sha_fail}\n",
    )

    _write_card(ep_dir, "S1-04", title="Done no receipt", status="done")
    _write_card(ep_dir, "S1-05", title="Active card", status="in_progress", agent="w-1")
    _write_card(ep_dir, "S1-06", title="Blocked card", status="blocked")

    payload = cns_dagr_export.export_herdr_dagr(repo)
    tasks = {t["id"]: t for t in payload["tasks"]}

    assert tasks["EPIC_100_EVD:S1-01"]["evidence_tier"] == "verified"
    assert tasks["EPIC_100_EVD:S1-01"]["state"] == "done"

    assert tasks["EPIC_100_EVD:S1-02"]["evidence_tier"] == "reported"
    assert tasks["EPIC_100_EVD:S1-02"]["state"] == "settled_unverified"

    assert tasks["EPIC_100_EVD:S1-03"]["evidence_tier"] == "reported"
    assert tasks["EPIC_100_EVD:S1-04"]["evidence_tier"] == "reported"

    assert tasks["EPIC_100_EVD:S1-05"]["evidence_tier"] == "heuristic"
    assert tasks["EPIC_100_EVD:S1-05"]["state"] == "working"
    assert tasks["EPIC_100_EVD:S1-05"]["owner"] == "w-1"

    assert tasks["EPIC_100_EVD:S1-06"]["evidence_tier"] == "asserted"
    assert tasks["EPIC_100_EVD:S1-06"]["state"] == "queued"

    # Gate join node aggregates S1-01 (verified) + S1-02 (reported) -> weakest tier 'reported'.
    gate_node = tasks["EPIC_100_EVD:gate:G1"]
    assert gate_node["kind"] == "gate"
    assert gate_node["deps"] == ["EPIC_100_EVD:S1-01", "EPIC_100_EVD:S1-02"]
    assert gate_node["evidence_tier"] == "reported"
    assert gate_node["state"] == "settled_unverified"


def test_dagr_export_priv06_fail_closed_and_git_refusal(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git_repo(repo)
    (repo / ".gitignore").write_text("ignored-exports/\n", encoding="utf-8")

    pub_ep = _write_epic(repo, "EPIC_200_PUB", title="Public Roadmap")
    _write_card(pub_ep, "S1-01", title="Public Task", status="todo", depends_on=["S1-02"])
    _write_card(pub_ep, "S1-02", title="SECRET_CARD_MARKER", status="todo", extra_fm="local_private: true\n")
    (pub_ep / "_cns" / "work" / "S1-BAD.md").write_text("---\nid: S1-BAD\nbroken: [yaml\n", encoding="utf-8")

    priv_ep = _write_epic(repo, "EPIC_900_PRV", title="SECRET_EPIC_MARKER", extra_fm="visibility: private\n")
    _write_card(priv_ep, "S1-01", title="SECRET_PRIVATE_TASK", status="done")

    tracked_out = repo / "tracked-export.json"
    tracked_out.write_text("{}\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", ".gitignore", "tracked-export.json"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)

    # Default export excludes private epic, private card, malformed card, and dangling dep edge.
    pub_payload = cns_dagr_export.export_herdr_dagr(repo)
    pub_blob = json.dumps(pub_payload)
    assert "EPIC_200_PUB" in pub_blob
    assert "SECRET_EPIC_MARKER" not in pub_blob
    assert "SECRET_PRIVATE_TASK" not in pub_blob
    assert "SECRET_CARD_MARKER" not in pub_blob
    assert "EPIC_900_PRV" not in pub_blob
    assert "S1-BAD" not in pub_blob
    assert pub_payload["privacy"]["excluded_private_epics"] == 1
    assert pub_payload["privacy"]["excluded_private_cards"] == 2
    s1_01 = next(t for t in pub_payload["tasks"] if t["id"] == "EPIC_200_PUB:S1-01")
    assert s1_01["depends_on"] == []

    # Explicit request for a private epic fails closed without include_private.
    with pytest.raises(cns_dagr_export.DagrExportPrivacyError):
        cns_dagr_export.export_herdr_dagr(repo, epic="EPIC_900_PRV", include_private=False)

    # include_private=True REFUSES tracked path.
    with pytest.raises(cns_dagr_export.DagrExportPrivacyError):
        cns_dagr_export.export_herdr_dagr(repo, include_private=True, out_path=tracked_out)

    # include_private=True REFUSES staged path.
    staged_out = repo / "staged-export.json"
    staged_out.write_text("{}\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "staged-export.json"], check=True)
    with pytest.raises(cns_dagr_export.DagrExportPrivacyError):
        cns_dagr_export.export_herdr_dagr(repo, include_private=True, out_path=staged_out)

    # include_private=True REFUSES non-gitignored path inside Git repo.
    unignored_out = repo / "unignored-export.json"
    with pytest.raises(cns_dagr_export.DagrExportPrivacyError):
        cns_dagr_export.export_herdr_dagr(repo, include_private=True, out_path=unignored_out)
    assert not unignored_out.exists()

    # include_private=True ALLOWS gitignored path inside Git repo.
    ignored_out = repo / "ignored-exports" / "run.json"
    priv_payload = cns_dagr_export.export_herdr_dagr(repo, include_private=True, out_path=ignored_out)
    assert ignored_out.is_file()
    assert json.loads(ignored_out.read_text(encoding="utf-8")) == priv_payload
    assert "EPIC_900_PRV" in json.dumps(priv_payload)

    # include_private=True ALLOWS path outside Git repo.
    ext_out = tmp_path / "external-run.json"
    ext_payload = cns_dagr_export.export_herdr_dagr(repo, include_private=True, out_path=ext_out)
    assert ext_out.is_file()
    assert json.loads(ext_out.read_text(encoding="utf-8")) == ext_payload

    # Symlinked destination is always refused.
    link_out = tmp_path / "link-run.json"
    link_out.symlink_to(ext_out)
    with pytest.raises(cns_dagr_export.DagrExportPrivacyError):
        cns_dagr_export.export_herdr_dagr(repo, out_path=link_out)


def test_herdr_integration_guide_linked() -> None:
    guide = ROOT / "examples" / "integrations" / "herdr-with-swarmcns.md"
    index = ROOT / "examples" / "integrations" / "README.md"
    assert guide.is_file()
    assert "herdr-with-swarmcns.md" in index.read_text(encoding="utf-8")
