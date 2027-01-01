"""Regression tests for EPIC_083_FIX S1-03-01 CLI seams (C-11, N-4, N-5)."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_doctor  # noqa: E402
import cns_extensions  # noqa: E402
import cns_mcp  # noqa: E402
import epic as epic_mod  # noqa: E402


# ---------------------------------------------------------------------------
# C-11: check_for_upgrades() detects runtime: cli and never returns `cns update`
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("runtime_value", ["cli", "thin"])
def test_c11_check_for_upgrades_cli_runtime_returns_real_upgrade_cmd(
    tmp_path: Path, runtime_value: str
) -> None:
    repo = tmp_path / f"thin_{runtime_value}_repo"
    (repo / "cns").mkdir(parents=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        f"repo_id: thin-sample\nruntime: {runtime_value}\n",
        encoding="utf-8",
    )

    res = epic_mod.check_for_upgrades(
        repo,
        force_check=True,
        fetcher=lambda _u, _t: {
            "tag_name": "v9.9.9",
            "html_url": "https://github.com/swarmcns/swarmcns/releases/tag/v9.9.9",
        },
    )

    cmd = str(res["upgrade_command"] or "")
    assert res["update_available"] is True
    assert cmd
    assert "scripts/install.py" not in cmd
    assert "cns update" not in cmd
    assert any(
        tok in cmd
        for tok in ("pip install -U swarmcns", "uvx swarmcns@latest", "install_global.py --upgrade")
    )


def test_c11_check_for_upgrades_vendored_runtime_keeps_installer_cmd(tmp_path: Path) -> None:
    repo = tmp_path / "vendored_repo"
    (repo / "cns").mkdir(parents=True)
    (repo / "cns" / "epic.py").write_text("# vendored\n", encoding="utf-8")
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "repo_id: vendored-sample\n",
        encoding="utf-8",
    )

    res = epic_mod.check_for_upgrades(
        repo,
        force_check=True,
        fetcher=lambda _u, _t: {"tag_name": "v9.9.9"},
    )
    cmd = str(res["upgrade_command"] or "")
    assert "install.py" in cmd
    assert "--upgrade" in cmd
    assert str(repo.resolve()) in cmd


# ---------------------------------------------------------------------------
# N-4: `cns --repo X init-epic` resolves --epic / --id against --repo X
# ---------------------------------------------------------------------------


def test_n4_init_epic_honors_top_level_repo_flag_from_other_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target_repo = tmp_path / "target_repo"
    (target_repo / "cns").mkdir(parents=True)
    (target_repo / "cns" / "cns_repo_config.yaml").write_text(
        "repo_id: target-sample\nruntime: cli\n",
        encoding="utf-8",
    )
    other_dir = tmp_path / "other_dir"
    other_dir.mkdir()
    monkeypatch.chdir(other_dir)

    rc_rel = epic_mod.main(
        [
            "--repo",
            str(target_repo),
            "init-epic",
            "--epic",
            "specs/EPIC_001_TST",
            "--title",
            "Test",
        ]
    )
    assert rc_rel == 0
    assert (target_repo / "specs" / "EPIC_001_TST" / "_cns" / "EPIC.md").is_file()
    assert list(other_dir.iterdir()) == []

    rc_id = epic_mod.main(
        [
            "--repo",
            str(target_repo),
            "init-epic",
            "--id",
            "EPIC_002_TST",
            "--title",
            "Test Two",
        ]
    )
    assert rc_id == 0
    assert (target_repo / "specs" / "EPIC_002_TST" / "_cns" / "EPIC.md").is_file()
    assert list(other_dir.iterdir()) == []

    abs_epic = tmp_path / "external_abs" / "EPIC_003_TST"
    rc_abs = epic_mod.main(
        [
            "--repo",
            str(target_repo),
            "init-epic",
            "--epic",
            str(abs_epic),
            "--title",
            "Absolute Path Test",
        ]
    )
    assert rc_abs == 0
    assert (abs_epic / "_cns" / "EPIC.md").is_file()
    assert not (target_repo / "external_abs").exists()
    assert list(other_dir.iterdir()) == []


# ---------------------------------------------------------------------------
# N-5: `cns doctor` matches `cns_overview` on refused extension MCP tools
# ---------------------------------------------------------------------------


def _call_overview(repo: Path) -> dict[str, Any]:
    srv = cns_mcp.CnsMcpServer(repo, profile="core", agent="tester")
    srv._effective_tool_registry()
    return cns_mcp._tool_overview(srv, {})


def test_n5_doctor_matches_overview_for_refused_extension_mcp_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "ext_repo"
    (repo / "cns").mkdir(parents=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "repo_id: ext-sample\nruntime: cli\n",
        encoding="utf-8",
    )

    bad_ext = SimpleNamespace(
        name="bad-tool-ext",
        version="0.1.0",
        api_version=cns_extensions.EXTENSION_API_VERSION,
        register_mcp_tools=lambda proxy: proxy.register_tool(
            {
                "name": "ext_forbidden_write",
                "tier": "write",
                "description": "Invalid write tier tool",
                "handler": lambda _args: {"ok": True},
            }
        ),
    )

    rec = cns_extensions.ExtensionRecord(
        name="bad-tool-ext",
        version="0.1.0",
        api_version=cns_extensions.EXTENSION_API_VERSION,
        source="entrypoint",
        status="trusted",
        reason="",
        hooks=("register_mcp_tools",),
        package_name="bad-tool-ext",
        entry_point_group=cns_extensions.CANONICAL_PLUGIN_ENTRY_POINT_GROUP,
        extension=bad_ext,
    )

    monkeypatch.setattr(cns_extensions, "has_installed_extensions", lambda: True)
    monkeypatch.setattr(cns_extensions, "discover_extensions", lambda **_kw: [rec])

    doc = cns_doctor.run_doctor(repo, include_global=False, check_epics=False)
    ov = _call_overview(repo)

    assert ov["addons_refused"] == 1
    assert doc["addons_refused"] == ov["addons_refused"]
    assert len(doc["addons_refused_reasons"]) == 1
    assert doc["addons_refused_reasons"][0]["name"] == "bad-tool-ext"
    assert doc["addons_refused_reasons"][0]["status"] == ov["addons_refused_reasons"][0]["status"]
    assert "addons_refused=1" in cns_doctor.format_doctor_report(doc)


def test_n5_doctor_zero_refused_for_valid_extension_tool_and_no_double_count_inactive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "ext_valid_repo"
    (repo / "cns").mkdir(parents=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "repo_id: ext-valid-sample\nruntime: cli\n",
        encoding="utf-8",
    )

    good_ext = SimpleNamespace(
        name="good-tool-ext",
        version="0.1.0",
        api_version=cns_extensions.EXTENSION_API_VERSION,
        register_mcp_tools=lambda proxy: proxy.register_tool(
            {
                "name": "ext_safe_read",
                "tier": "read",
                "description": "Valid read-only extension tool",
                "handler": lambda _args: {"ok": True},
            }
        ),
    )
    good_rec = cns_extensions.ExtensionRecord(
        name="good-tool-ext",
        version="0.1.0",
        api_version=cns_extensions.EXTENSION_API_VERSION,
        source="entrypoint",
        status="trusted",
        reason="",
        hooks=("register_mcp_tools",),
        package_name="good-tool-ext",
        entry_point_group=cns_extensions.CANONICAL_PLUGIN_ENTRY_POINT_GROUP,
        extension=good_ext,
    )

    monkeypatch.setattr(cns_extensions, "has_installed_extensions", lambda: True)
    monkeypatch.setattr(cns_extensions, "discover_extensions", lambda **_kw: [good_rec])

    doc_good = cns_doctor.run_doctor(repo, include_global=False, check_epics=False)
    ov_good = _call_overview(repo)
    assert doc_good["addons_refused"] == 0
    assert ov_good["addons_refused"] == 0

    inactive_rec = cns_extensions.ExtensionRecord(
        name="untrusted-ext",
        version="0.1.0",
        api_version=cns_extensions.EXTENSION_API_VERSION,
        source="entrypoint",
        status="rejected_untrusted",
        reason="Repository security verification reported critical findings",
        hooks=(),
        package_name="untrusted-ext",
        entry_point_group=cns_extensions.CANONICAL_PLUGIN_ENTRY_POINT_GROUP,
        extension=None,
    )
    monkeypatch.setattr(cns_extensions, "discover_extensions", lambda **_kw: [inactive_rec])

    doc_inactive = cns_doctor.run_doctor(repo, include_global=False, check_epics=False)
    ov_inactive = _call_overview(repo)
    assert doc_inactive["addons_refused"] == 1
    assert ov_inactive["addons_refused"] == 1
