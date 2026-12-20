"""Regression tests for Verifier Round-43 findings P1-R43-1 (2-tuple compat) and P1-R43-2."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "framework"
for _p in (str(FW), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cns_privacy  # noqa: E402
import cns_storage  # noqa: E402
import cns_storage_git  # noqa: E402


def _make_zero_config_repo(tmp_path: Path, name: str = "zrepo") -> Path:
    repo = tmp_path / name
    (repo / "specs" / "EPIC_001_Z" / "_cns" / "work").mkdir(parents=True, exist_ok=True)
    (repo / "specs" / "EPIC_001_Z" / "_cns" / "EPIC.md").write_text(
        "---\nid: EPIC_001_Z\ntitle: Zero Config\nvisibility: public\ntags: [demo]\n---\n# Zero\n",
        encoding="utf-8",
    )
    return repo


# ---------------------------------------------------------------------------
# P1-R43-1: _read_epic_fm_scope_cached 2-tuple compatibility
# ---------------------------------------------------------------------------


def test_p1_r43_1_read_epic_fm_scope_cached_returns_two_tuple(tmp_path: Path) -> None:
    repo = _make_zero_config_repo(tmp_path)
    store = cns_storage_git.GitPlainStore(repo)

    res_existing = store._read_epic_fm_scope_cached("specs/EPIC_001_Z/_cns/EPIC.md")
    assert isinstance(res_existing, tuple) and len(res_existing) == 2
    assert res_existing == (True, cns_storage.SCOPE_PUBLIC)

    res_with_tags = store._read_epic_fm_scope_and_tags_cached("specs/EPIC_001_Z/_cns/EPIC.md")
    assert res_with_tags == (True, cns_storage.SCOPE_PUBLIC, ("demo",))

    res_missing = store._read_epic_fm_scope_cached("specs/MISSING/_cns/EPIC.md")
    assert res_missing == (False, None)

    outside = tmp_path / "outside.md"
    outside.write_text("---\nvisibility: public\n---\n", encoding="utf-8")
    ep_md = repo / "specs" / "EPIC_001_Z" / "_cns" / "EPIC.md"
    ep_md.unlink()
    ep_md.symlink_to(outside)

    res_sym = store._read_epic_fm_scope_cached("specs/EPIC_001_Z/_cns/EPIC.md")
    assert res_sym == (True, cns_storage.SCOPE_LOCAL_PRIVATE)


# ---------------------------------------------------------------------------
# P1-R43-2a: Symmetric front-matter conflict & YAML truthy private flags
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "fm",
    [
        # Live repro 1: core local_private + isolated visibility: mount:finance
        b"---\nscope_id: local_private\nvisibility: mount:finance\n---\n",
        # Live repro 2: public + isolated visibility: mount:finance + local_private: true
        b"---\nscope_id: public\nvisibility: mount:finance\nlocal_private: true\n---\n",
        # Truthy YAML scalars matching cns_privacy._is_truthy_private_flag
        b"---\nscope_id: public\nvisibility: mount:finance\nlocal_private: yes\n---\n",
        b"---\nscope_id: public\nvisibility: mount:finance\nis_private: 1\n---\n",
        b"---\nscope_id: repo_private\nvisibility: mount:finance\nprivate: 'YES'\n---\n",
        b"---\nscope_id: repo_private\nvisibility: mount:finance\nprivate: \"1\"\n---\n",
        b"---\nscope_id: public\nvisibility: mount:finance\nvisibility: private\n---\n",
        b"---\nscope_id: local_private\nvisibility: mount:alpha\nvisibility: mount:beta\n---\n",
        b"---\nscope_id: public\nvisibility: mount:alpha\nvisibility: mount:beta\n---\n",
        b"---\nvisibility: mount:finance\nlocal_private: yes\n---\n",
        b"---\nscope_id: mount:finance\nprivate: 1\n---\n",
    ],
)
def test_p1_r43_2_symmetric_frontmatter_scope_conflicts(fm: bytes) -> None:
    assert cns_storage_git._infer_front_matter_scope("a.md", fm) == cns_storage_git._SCOPE_CONFLICT


@pytest.mark.parametrize(
    ("fm", "expected"),
    [
        (b"---\nscope_id: public\nvisibility: mount:finance\n---\n", "mount:finance"),
        (b"---\nscope_id: repo_private\nvisibility: mount:finance\n---\n", "mount:finance"),
        (b"---\nscope_id: public\nvisibility: mount:finance\nlocal_private: false\n---\n", "mount:finance"),
        (b"---\nscope_id: mount:vault\nvisibility: mount:vault\n---\n", "mount:vault"),
        # Preserve R26 compat for isolated explicit scope_id + conflicting vis_isolated_scope
        (b"---\nscope_id: mount:vault\nvisibility: mount:vault\nvisibility: mount:other\n---\n", cns_storage.SCOPE_LOCAL_PRIVATE),
        (b"---\nlocal_private: yes\n---\n", cns_storage.SCOPE_LOCAL_PRIVATE),
        (b"---\nprivate: 1\n---\n", cns_storage.SCOPE_LOCAL_PRIVATE),
        (b"---\nis_private: '1'\n---\n", cns_storage.SCOPE_LOCAL_PRIVATE),
        (b"---\nprivate: no\n---\n", None),
        (b"---\nprivate: 0\n---\n", None),
        (b"---\nprivate: false\n---\n", None),
    ],
)
def test_p1_r43_2_non_conflicting_and_truthy_frontmatter_cases(fm: bytes, expected: str | None) -> None:
    assert cns_storage_git._infer_front_matter_scope("a.md", fm) == expected


def test_p1_r43_2_git_plain_store_locks_conflict_cards_for_all_viewers(tmp_path: Path) -> None:
    repo = _make_zero_config_repo(tmp_path)
    work = repo / "specs" / "EPIC_001_Z" / "_cns" / "work"
    (work / "C1.md").write_text("---\nscope_id: local_private\nvisibility: mount:finance\n---\nSECRET1\n", encoding="utf-8")
    (work / "C2.md").write_text("---\nscope_id: public\nvisibility: mount:finance\nlocal_private: true\n---\nSECRET2\n", encoding="utf-8")

    store = cns_storage_git.GitPlainStore(repo)
    v_fin = cns_storage.ViewerContext.create(visible={"public", "mount:finance"})
    v_cli = cns_storage.ViewerContext.local_cli()
    v_all = cns_storage.ViewerContext.create(visible={"public", "repo_private", "local_private", "mount:finance"})

    for name in ("C1.md", "C2.md"):
        ref = cns_storage.ObjRef(backend="git_plain", mount="default", logical_key=f"specs/EPIC_001_Z/_cns/work/{name}")
        for viewer in (v_fin, v_cli, v_all):
            res = store.read(ref, viewer=viewer)
            assert isinstance(res, cns_storage.Locked), f"{name} leaked to {viewer}"
            assert res.reason == "scope_conflict"


# ---------------------------------------------------------------------------
# P1-R43-2b: Zero-config built-in force_private_tags & global master_policy
# ---------------------------------------------------------------------------


def test_p1_r43_2_builtin_tag_mirrors_match_cns_privacy() -> None:
    assert cns_storage_git._BUILTIN_FORCE_PRIVATE_TAGS == cns_privacy.DEFAULT_FORCE_PRIVATE_TAGS
    assert frozenset(cns_storage_git._BUILTIN_LOCAL_PRIVATE_ONLY_CATEGORIES) == cns_privacy._LOCAL_PRIVATE_ONLY_CATEGORIES


def test_p1_r43_2_zero_config_builtin_force_private_tags_locked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_home = tmp_path / "empty_home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.delenv("CNS_GLOBAL_HOME", raising=False)
    monkeypatch.delenv("EOS_GLOBAL_HOME", raising=False)

    repo = _make_zero_config_repo(tmp_path, "zrepo_tags")
    crm_rel = "specs/EPIC_001_Z/_cns/work/P2-CRM.md"
    clean_rel = "specs/EPIC_001_Z/_cns/work/P2-CLEAN.md"
    (repo / crm_rel).write_text(
        "---\nid: P2-CRM\ntitle: CRM Note\nvisibility: public\ntags: [crm, personal-phi]\n---\nSENSITIVE\n",
        encoding="utf-8",
    )
    (repo / clean_rel).write_text(
        "---\nid: P2-CLEAN\ntitle: Clean Note\nvisibility: public\ntags: [docs]\n---\nPUBLIC_OK\n",
        encoding="utf-8",
    )

    is_priv = cns_privacy.card_has_local_private_policy(
        {"id": "P2-CRM", "visibility": "public", "tags": ["crm", "personal-phi"]},
        repo,
    )
    assert is_priv is True

    store = cns_storage_git.GitPlainStore(repo)
    crm_ref = cns_storage.ObjRef(backend="git_plain", mount="default", logical_key=crm_rel)
    clean_ref = cns_storage.ObjRef(backend="git_plain", mount="default", logical_key=clean_rel)

    res_pub = store.read(crm_ref, viewer=cns_storage.ViewerContext.public_only())
    assert isinstance(res_pub, cns_storage.Locked)
    assert res_pub.scope_id == cns_storage.SCOPE_LOCAL_PRIVATE

    res_rp = store.read(crm_ref, viewer=cns_storage.ViewerContext.create(visible={"public", "repo_private"}))
    assert isinstance(res_rp, cns_storage.Locked)
    assert res_rp.scope_id == cns_storage.SCOPE_LOCAL_PRIVATE

    res_cli = store.read(crm_ref, viewer=cns_storage.ViewerContext.local_cli())
    assert isinstance(res_cli, cns_storage.Readable)
    assert res_cli.scope_id == cns_storage.SCOPE_LOCAL_PRIVATE

    res_clean = store.read(clean_ref, viewer=cns_storage.ViewerContext.public_only())
    assert isinstance(res_clean, cns_storage.Readable)
    assert res_clean.scope_id == cns_storage.SCOPE_PUBLIC


def test_p1_r43_2_zero_config_zero_privacy_yaml_import_overhead(tmp_path: Path) -> None:
    fake_home = tmp_path / "empty_home"
    fake_home.mkdir()
    repo = _make_zero_config_repo(tmp_path, "zrepo_overhead")
    crm_rel = "specs/EPIC_001_Z/_cns/work/P2-CRM.md"
    (repo / crm_rel).write_text(
        "---\nid: P2-CRM\ntags: [crm, personal-phi]\n---\nSENSITIVE\n",
        encoding="utf-8",
    )
    code = "\n".join(
        [
            "import sys",
            f"sys.path.insert(0, {str(FW)!r})",
            "import cns_storage, cns_storage_git",
            f"store = cns_storage_git.GitPlainStore({str(repo)!r})",
            f"ref = cns_storage.ObjRef(backend='git_plain', mount='default', logical_key={crm_rel!r})",
            "res = store.read(ref, viewer=cns_storage.ViewerContext.public_only())",
            "assert isinstance(res, cns_storage.Locked) and res.scope_id == 'local_private', res",
            "assert 'cns_privacy' not in sys.modules, 'cns_privacy imported on zero-config repo'",
            "assert 'yaml' not in sys.modules, 'yaml imported on zero-config repo'",
            "assert 'sqlite3' not in sys.modules, 'sqlite3 imported on zero-config repo'",
            "print('ZERO_POLICY_IMPORT_OK')",
        ]
    )
    env = os.environ.copy()
    env["HOME"] = str(fake_home)
    env["CNS_GLOBAL_HOME"] = str(fake_home / ".cns")
    env.pop("EOS_GLOBAL_HOME", None)
    proc = subprocess.run([sys.executable, "-c", code], cwd=str(repo), env=env, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "ZERO_POLICY_IMPORT_OK" in proc.stdout


@pytest.mark.parametrize("dotdir", [".cns", ".eos"])
def test_p1_r43_2_zero_config_honors_global_master_policy_with_stat_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dotdir: str
) -> None:
    fake_home = tmp_path / f"home_{dotdir.strip('.')}"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.delenv("CNS_GLOBAL_HOME", raising=False)
    monkeypatch.delenv("EOS_GLOBAL_HOME", raising=False)

    repo = _make_zero_config_repo(tmp_path, f"zrepo_mp_{dotdir.strip('.')}")
    rel = "specs/EPIC_001_Z/_cns/work/P2-CUSTOM.md"
    (repo / rel).write_text(
        "---\nid: P2-CUSTOM\nvisibility: public\ntags: [board-secret]\n---\nTOP_SECRET\n",
        encoding="utf-8",
    )
    store = cns_storage_git.GitPlainStore(repo)
    ref = cns_storage.ObjRef(backend="git_plain", mount="default", logical_key=rel)

    # Initially no global master_policy.yaml: custom tag is readable as public.
    r0 = store.read(ref, viewer=cns_storage.ViewerContext.public_only())
    assert isinstance(r0, cns_storage.Readable) and r0.scope_id == cns_storage.SCOPE_PUBLIC

    # Create global master_policy.yaml adding board-secret to force_private_tags.
    mp_dir = fake_home / dotdir
    mp_dir.mkdir()
    mp_path = mp_dir / "master_policy.yaml"
    mp_path.write_text(
        yaml.safe_dump({"privacy": {"force_private_tags": ["board-secret"]}}, sort_keys=False),
        encoding="utf-8",
    )
    r1 = store.read(ref, viewer=cns_storage.ViewerContext.public_only())
    assert isinstance(r1, cns_storage.Locked) and r1.scope_id == cns_storage.SCOPE_LOCAL_PRIVATE

    # Remove global master_policy.yaml: cache invalidates back to built-in floors.
    mp_path.unlink()
    r2 = store.read(ref, viewer=cns_storage.ViewerContext.public_only())
    assert isinstance(r2, cns_storage.Readable) and r2.scope_id == cns_storage.SCOPE_PUBLIC
