"""Tests for ``scripts/install.py`` ``--ref``, ``--released``, safe archive extraction, and drift warnings."""

from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import install as install_mod  # noqa: E402


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )


def _make_source_repo(tmp_path: Path, *, version: str = "2.9.1", tag_release: bool = True) -> tuple[Path, str]:
    """Create a minimal self-contained SwarmCNS-shaped git checkout with ``scripts/install.py``."""
    src = tmp_path / "src_repo"
    (src / "scripts").mkdir(parents=True)
    (src / "framework" / "footers").mkdir(parents=True)
    (src / "instructions").mkdir(parents=True)
    (src / "modules" / "ops").mkdir(parents=True)

    shutil.copy2(SCRIPTS / "install.py", src / "scripts" / "install.py")
    (src / "framework" / "cns_version.py").write_text(
        f'CNS_VERSION = "{version}"\nEOS_VERSION = CNS_VERSION\n',
        encoding="utf-8",
    )
    (src / "framework" / "cns_config.py").write_text(
        'KNOWN_MODULES = ("ops",)\n',
        encoding="utf-8",
    )
    (src / "framework" / "cns_trust.py").write_text(
        'PRESERVED_UNHASHED_EOS_FILES = frozenset({"cns_repo_config.yaml", "cns_local_streams.yaml"})\n',
        encoding="utf-8",
    )
    (src / "framework" / "epic.py").write_text(
        'RELEASE_MARKER = "tagged-v2.9.1"\n'
        'import sys\n'
        'if __name__ == "__main__": sys.exit(0)\n',
        encoding="utf-8",
    )
    (src / "framework" / "cns_repo_config.yaml").write_text(
        "repo_id: template\ntool_path: framework/epic.py\nmodules: []\n",
        encoding="utf-8",
    )
    (src / "framework" / "footers" / "portable.md").write_text("Portable footer.\n", encoding="utf-8")
    (src / "instructions" / "CNS_AGENT_RULES.md").write_text("Rules v2.9.1.\n", encoding="utf-8")
    (src / "instructions" / "EPIC_DEVELOPMENT_DISCIPLINE.md").write_text("Discipline v2.9.1.\n", encoding="utf-8")
    (src / "instructions" / "AGENTS.example.md").write_text("Use framework/epic.py.\n", encoding="utf-8")
    (src / "modules" / "ops" / "hooks.py").write_text('MOD_MARKER = "ops-v2.9.1"\n', encoding="utf-8")
    (src / "modules" / "ops" / "OPS_RULES.md").write_text("Ops rules v2.9.1.\n", encoding="utf-8")

    _git(src, "init", "-b", "main")
    _git(src, "config", "user.name", "Install Ref Test")
    _git(src, "config", "user.email", "test@example.com")
    _git(src, "add", ".")
    _git(src, "commit", "-m", f"release v{version}")
    release_sha = _git(src, "rev-parse", "HEAD").stdout.strip()
    if tag_release:
        _git(src, "tag", "-a", f"v{version}", "-m", f"Release v{version}")
    return src, release_sha


def _run_installer(src_repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["CNS_SKIP_UPGRADE_INGEST"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        [sys.executable, str(src_repo / "scripts" / "install.py"), *args],
        cwd=str(src_repo),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_ref_installs_exact_tagged_snapshot_when_head_and_tree_have_unreleased_changes(tmp_path: Path) -> None:
    src, release_sha = _make_source_repo(tmp_path, version="2.9.1")
    tagged_epic_sha = _sha256(src / "framework" / "epic.py")
    tagged_ops_sha = _sha256(src / "modules" / "ops" / "hooks.py")

    # Add an unreleased commit ahead of v2.9.1 while keeping CNS_VERSION == "2.9.1".
    (src / "framework" / "epic.py").write_text(
        'RELEASE_MARKER = "unreleased-ahead-commit"\nimport sys\nif __name__ == "__main__": sys.exit(0)\n',
        encoding="utf-8",
    )
    (src / "framework" / "unreleased_only.py").write_text("UNRELEASED = True\n", encoding="utf-8")
    _git(src, "add", "framework/epic.py", "framework/unreleased_only.py")
    _git(src, "commit", "-m", "unreleased work ahead of tag")

    # Also dirty the working tree under modules/.
    (src / "modules" / "ops" / "hooks.py").write_text('MOD_MARKER = "dirty-working-tree"\n', encoding="utf-8")

    dest = tmp_path / "consumer_ref"
    dest.mkdir()
    proc = _run_installer(src, "--destination", str(dest), "--ref", "v2.9.1", "--with-module", "ops")
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "WARNING:" not in proc.stderr
    assert release_sha[:12] in proc.stdout

    epic_installed = dest / "cns" / "epic.py"
    ops_installed = dest / "cns" / "modules" / "ops" / "hooks.py"
    assert epic_installed.is_file()
    assert _sha256(epic_installed) == tagged_epic_sha
    assert _sha256(ops_installed) == tagged_ops_sha
    assert not (dest / "cns" / "unreleased_only.py").exists()

    manifest = json.loads((dest / "cns" / "CNS_MANIFEST.json").read_text(encoding="utf-8"))
    assert manifest["cns_version"] == "2.9.1"
    assert manifest["file_sha256"]["epic.py"] == tagged_epic_sha
    assert manifest["file_sha256"]["modules/ops/hooks.py"] == tagged_ops_sha
    assert "unreleased_only.py" not in manifest["file_sha256"]


def test_released_resolves_tag_for_upgrade_and_suppresses_warning(tmp_path: Path) -> None:
    src, release_sha = _make_source_repo(tmp_path, version="2.9.1")
    tagged_epic_bytes = (src / "framework" / "epic.py").read_bytes()
    tagged_epic_sha = hashlib.sha256(tagged_epic_bytes).hexdigest()

    # Create an older consumer install first.
    dest = tmp_path / "consumer_upgrade"
    dest.mkdir()
    first = _run_installer(src, "--destination", str(dest), "--released")
    assert first.returncode == 0, first.stderr + first.stdout
    old_epic = dest / "cns" / "epic.py"
    old_epic.write_text('RELEASE_MARKER = "older-install"\n', encoding="utf-8")
    manifest_path = dest / "cns" / "CNS_MANIFEST.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["cns_version"] = "2.9.0"
    manifest["file_sha256"]["epic.py"] = _sha256(old_epic)
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    # Advance source repo past v2.9.1 without bumping CNS_VERSION.
    (src / "framework" / "epic.py").write_text('RELEASE_MARKER = "unreleased-main"\n', encoding="utf-8")
    (src / "framework" / "next_feature.py").write_text("NEXT = 1\n", encoding="utf-8")
    _git(src, "add", "framework/epic.py", "framework/next_feature.py")
    _git(src, "commit", "-m", "post-release commit")

    upgraded = _run_installer(src, "--destination", str(dest), "--upgrade", "--released", "--no-ingest")
    assert upgraded.returncode == 0, upgraded.stderr + upgraded.stdout
    assert "WARNING:" not in upgraded.stderr
    assert "refs/tags/v2.9.1" in upgraded.stdout
    assert release_sha[:12] in upgraded.stdout
    assert (dest / "cns" / "epic.py").read_bytes() == tagged_epic_bytes
    assert not (dest / "cns" / "next_feature.py").exists()

    updated_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert updated_manifest["cns_version"] == "2.9.1"
    assert updated_manifest["file_sha256"]["epic.py"] == tagged_epic_sha


def test_ref_uses_target_ref_cns_version_not_checkout_version(tmp_path: Path) -> None:
    src, _v1_sha = _make_source_repo(tmp_path, version="2.9.0")
    (src / "framework" / "cns_version.py").write_text(
        'CNS_VERSION = "2.9.1"\nEOS_VERSION = CNS_VERSION\n',
        encoding="utf-8",
    )
    _git(src, "add", "framework/cns_version.py")
    _git(src, "commit", "-m", "bump to 2.9.1")
    _git(src, "tag", "-a", "v2.9.1", "-m", "Release v2.9.1")

    dest = tmp_path / "consumer_old_tag"
    dest.mkdir()
    proc = _run_installer(src, "--destination", str(dest), "--ref", "v2.9.0")
    assert proc.returncode == 0, proc.stderr + proc.stdout
    manifest = json.loads((dest / "cns" / "CNS_MANIFEST.json").read_text(encoding="utf-8"))
    assert manifest["cns_version"] == "2.9.0"


def test_unknown_and_invalid_refs_fail_closed_without_partial_writes(tmp_path: Path) -> None:
    src, _release_sha = _make_source_repo(tmp_path, version="2.9.1")

    for bad_ref in ("v999.999.999", "--output=/tmp/evil", "", "  ", "v2.9.1:framework/epic.py"):
        dest = tmp_path / f"bad_{abs(hash(bad_ref))}"
        dest.mkdir(exist_ok=True)
        proc = _run_installer(src, "--destination", str(dest), "--ref", bad_ref)
        assert proc.returncode != 0, f"expected failure for ref={bad_ref!r}"
        assert list(dest.iterdir()) == [], f"unexpected partial writes for ref={bad_ref!r}"

    # Mutually exclusive flags fail closed.
    dest_both = tmp_path / "bad_both"
    dest_both.mkdir()
    both = _run_installer(src, "--destination", str(dest_both), "--ref", "v2.9.1", "--released")
    assert both.returncode != 0
    assert list(dest_both.iterdir()) == []

    # Branch named v2.9.2 must not spoof --released when tag refs/tags/v2.9.2 does not exist.
    src_no_tag, _sha = _make_source_repo(tmp_path / "notag", version="2.9.2", tag_release=False)
    _git(src_no_tag, "branch", "v2.9.2")
    dest_spoof = tmp_path / "bad_spoof"
    dest_spoof.mkdir()
    spoof = _run_installer(src_no_tag, "--destination", str(dest_spoof), "--released")
    assert spoof.returncode != 0
    assert "refs/tags/v2.9.2" in spoof.stderr
    assert list(dest_spoof.iterdir()) == []


def test_unreleased_warning_matrix_on_stderr(tmp_path: Path) -> None:
    src, _release_sha = _make_source_repo(tmp_path, version="2.9.1")

    # 1. Clean checkout strictly at tag v2.9.1 -> NO warning.
    d_clean = tmp_path / "d_clean"
    d_clean.mkdir()
    p_clean = _run_installer(src, "--destination", str(d_clean))
    assert p_clean.returncode == 0, p_clean.stderr
    assert "WARNING:" not in p_clean.stderr

    # 2. Same HEAD as tag, dirty file under modules/ -> WARNING fires (exit 0 preserved).
    (src / "modules" / "ops" / "OPS_RULES.md").write_text("Dirty ops rules.\n", encoding="utf-8")
    d_dirty = tmp_path / "d_dirty"
    d_dirty.mkdir()
    p_dirty = _run_installer(src, "--destination", str(d_dirty))
    assert p_dirty.returncode == 0, p_dirty.stderr
    assert "WARNING:" in p_dirty.stderr
    assert "DOC-04" in p_dirty.stderr
    assert "--released" in p_dirty.stderr
    assert "--ref v2.9.1" in p_dirty.stderr

    # Passing --released on the same dirty checkout suppresses the warning.
    d_dirty_rel = tmp_path / "d_dirty_rel"
    d_dirty_rel.mkdir()
    p_dirty_rel = _run_installer(src, "--destination", str(d_dirty_rel), "--released")
    assert p_dirty_rel.returncode == 0, p_dirty_rel.stderr
    assert "WARNING:" not in p_dirty_rel.stderr

    # 3. Clean checkout with HEAD ahead of v2.9.1 -> WARNING fires (exit 0 preserved).
    _git(src, "add", "modules/ops/OPS_RULES.md")
    _git(src, "commit", "-m", "unreleased commit")
    d_ahead = tmp_path / "d_ahead"
    d_ahead.mkdir()
    p_ahead = _run_installer(src, "--destination", str(d_ahead))
    assert p_ahead.returncode == 0, p_ahead.stderr
    assert "WARNING:" in p_ahead.stderr
    assert "DOC-04" in p_ahead.stderr
    assert "v2.9.1" in p_ahead.stderr
    assert "--released" in p_ahead.stderr


def test_safe_extract_tar_rejects_symlinks_hardlinks_and_traversal(tmp_path: Path) -> None:
    def _build_tar(path: Path, info: tarfile.TarInfo, data: bytes = b"") -> None:
        with tarfile.open(path, mode="w:") as tf:
            if info.isfile():
                tf.addfile(info, io.BytesIO(data))
            else:
                tf.addfile(info)

    sym_info = tarfile.TarInfo("framework/link.py")
    sym_info.type = tarfile.SYMTYPE
    sym_info.linkname = "/etc/passwd"
    sym_tar = tmp_path / "sym.tar"
    _build_tar(sym_tar, sym_info)
    with pytest.raises(ValueError, match="symlinks"):
        install_mod._safe_extract_tar(sym_tar, tmp_path / "out_sym")

    lnk_info = tarfile.TarInfo("framework/hard.py")
    lnk_info.type = tarfile.LNKTYPE
    lnk_info.linkname = "framework/epic.py"
    lnk_tar = tmp_path / "lnk.tar"
    _build_tar(lnk_tar, lnk_info)
    with pytest.raises(ValueError, match="hardlinks"):
        install_mod._safe_extract_tar(lnk_tar, tmp_path / "out_lnk")

    trav_info = tarfile.TarInfo("../escape.py")
    trav_info.size = 4
    trav_tar = tmp_path / "trav.tar"
    _build_tar(trav_tar, trav_info, b"nope")
    with pytest.raises(ValueError, match="traversal"):
        install_mod._safe_extract_tar(trav_tar, tmp_path / "out_trav")

    abs_info = tarfile.TarInfo("/etc/evil.py")
    abs_info.size = 4
    abs_tar = tmp_path / "abs.tar"
    _build_tar(abs_tar, abs_info, b"nope")
    with pytest.raises(ValueError, match="unsafe path"):
        install_mod._safe_extract_tar(abs_tar, tmp_path / "out_abs")

    bs_info = tarfile.TarInfo("framework\\..\\evil.py")
    bs_info.size = 4
    bs_tar = tmp_path / "bs.tar"
    _build_tar(bs_tar, bs_info, b"nope")
    with pytest.raises(ValueError, match="unsafe path"):
        install_mod._safe_extract_tar(bs_tar, tmp_path / "out_bs")


def test_real_checkout_ref_matches_v291_tag(tmp_path: Path) -> None:
    """Smoke-test ``--ref v2.9.1`` against the live repo checkout (immutable historical tag)."""
    dest = tmp_path / "live_ref_v291"
    dest.mkdir()
    proc = _run_installer(ROOT, "--destination", str(dest), "--ref", "v2.9.1", "--no-ingest")
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "WARNING:" not in proc.stderr
    assert (dest / "cns" / "epic.py").is_file()
    # cns_hub.py was added after v2.9.1 and must NOT appear in a --ref v2.9.1 install.
    assert not (dest / "cns" / "cns_hub.py").exists()
    manifest = json.loads((dest / "cns" / "CNS_MANIFEST.json").read_text(encoding="utf-8"))
    assert manifest["cns_version"] == "2.9.1"
