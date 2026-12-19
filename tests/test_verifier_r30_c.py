"""Regression tests for Round-30 finding P1-R30-3:
non-Git SwarmCNS workspace root resolution under ``$HOME/.git``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_board  # noqa: E402
import cns_mandates  # noqa: E402
import cns_mcp  # noqa: E402
import cns_rewind  # noqa: E402
import cns_storage  # noqa: E402
import epic  # noqa: E402


def _make_home_with_dotfiles_git(tmp_path: Path, *, git_as_file: bool = False) -> Path:
    fake_home = tmp_path / "fake_home"
    fake_home.mkdir(parents=True, exist_ok=True)
    if git_as_file:
        (fake_home / ".git").write_text("gitdir: /nonexistent/dotfiles.git\n", encoding="utf-8")
    else:
        (fake_home / ".git").mkdir(exist_ok=True)
    return fake_home


def _make_cns_only_workspace(
    parent: Path,
    name: str = "cns_only_ws",
    *,
    force_private_tags: list[str] | None = None,
    with_cns_home: bool = True,
    with_repo_config: bool = True,
) -> Path:
    ws = parent / name
    ws.mkdir(parents=True, exist_ok=True)
    if with_cns_home:
        (ws / "specs").mkdir(parents=True, exist_ok=True)
        (ws / "specs" / "CNS_HOME.md").write_text("# CNS Home\n", encoding="utf-8")
    if with_repo_config:
        (ws / "cns").mkdir(parents=True, exist_ok=True)
        lines = [f"repo_id: {name}"]
        if force_private_tags:
            lines.append("privacy:")
            lines.append("  force_private_tags:")
            for tag in force_private_tags:
                lines.append(f"    - {tag}")
        (ws / "cns" / "cns_repo_config.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return ws


def _add_card(
    ep: epic.Epic,
    card_id: str,
    *,
    owns_paths: list[str],
    tags: list[str] | None = None,
) -> Path:
    epic.new_card(
        ep,
        card_id,
        title=f"Card {card_id}",
        stage="S1",
        scope="Test scope.",
        acceptance="Tests pass.",
    )
    cpath = ep.work / f"{card_id}.md"
    txt = cpath.read_text(encoding="utf-8")
    owns_yaml = "[" + ", ".join(owns_paths) + "]"
    txt = txt.replace("owns_paths: []", f"owns_paths: {owns_yaml}")
    if tags:
        tags_yaml = "[" + ", ".join(tags) + "]"
        if "tags: []" in txt:
            txt = txt.replace("tags: []", f"tags: {tags_yaml}")
        else:
            txt = txt.replace("---\n", f"---\ntags: {tags_yaml}\n", 1)
    cpath.write_text(txt, encoding="utf-8")
    return cpath


@pytest.mark.parametrize("git_as_file", [False, True])
def test_non_git_cns_workspace_under_home_git_resolves_to_workspace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    git_as_file: bool,
) -> None:
    fake_home = _make_home_with_dotfiles_git(tmp_path, git_as_file=git_as_file)
    monkeypatch.setenv("HOME", str(fake_home))
    cns_board.clear_caches()

    cns_ws = _make_cns_only_workspace(fake_home / "projects")
    ep_dir = cns_ws / "specs" / "EPIC_001_CNS"
    epic.init_epic(ep_dir, epic_id="EPIC_001_CNS", title="Non-Git CNS Epic")
    ep = epic.Epic(ep_dir)

    resolved_ws = cns_ws.resolve()
    assert epic.find_repo_root(cns_ws) == cns_ws
    assert epic.find_repo_root(ep_dir) == cns_ws
    assert ep.repo_root == cns_ws
    assert cns_board.resolve_primary_repo_root(cns_ws) == resolved_ws
    assert cns_board.resolve_primary_repo_root(ep_dir) == resolved_ws
    assert cns_mandates._resolve_primary_root(cns_ws) == resolved_ws
    assert cns_mandates._resolve_primary_root(ep_dir) == resolved_ws
    assert cns_rewind._resolve_primary_root(cns_ws) == resolved_ws
    assert cns_rewind._resolve_primary_root(ep_dir) == resolved_ws

    # CLI root resolution from cwd=cns_ws must resolve to cns_ws, not fake_home.
    monkeypatch.chdir(cns_ws)
    assert epic._resolve_cli_repo_root(None) == resolved_ws

    # Uninitialized $HOME/.git is skipped for plain subdirs lacking workspace markers.
    scratch = fake_home / "projects" / "scratch"
    scratch.mkdir(parents=True)
    assert epic.find_repo_root(scratch) is None
    assert cns_board.resolve_primary_repo_root(scratch) == scratch.resolve()
    assert cns_mandates._resolve_primary_root(scratch) == scratch.resolve()
    assert cns_rewind._resolve_primary_root(scratch) == scratch.resolve()


@pytest.mark.parametrize(
    "marker_parts",
    [
        ("specs", "CNS_HOME.md"),
        ("specs", "EOS_HOME.md"),
        ("cns", "cns_repo_config.yaml"),
        ("eos", "cns_repo_config.yaml"),
        ("eos", "eos_repo_config.yaml"),
        ("framework", "cns_repo_config.yaml"),
    ],
)
def test_all_explicit_non_git_workspace_markers_stop_before_outer_git(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    marker_parts: tuple[str, ...],
) -> None:
    fake_home = _make_home_with_dotfiles_git(tmp_path)
    monkeypatch.setenv("HOME", str(fake_home))
    cns_board.clear_caches()

    outer = tmp_path / "outer_git"
    (outer / ".git").mkdir(parents=True)
    nested_ws = outer / "nested_cns_ws"
    marker = nested_ws.joinpath(*marker_parts)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("# marker\n", encoding="utf-8")
    sub = nested_ws / "sub" / "deep"
    sub.mkdir(parents=True)

    assert epic.find_repo_root(nested_ws) == nested_ws
    assert epic.find_repo_root(sub) == nested_ws
    assert cns_board.resolve_primary_repo_root(nested_ws) == nested_ws.resolve()
    assert cns_board.resolve_primary_repo_root(sub) == nested_ws.resolve()
    assert cns_mandates._resolve_primary_root(nested_ws) == nested_ws.resolve()
    assert cns_mandates._resolve_primary_root(sub) == nested_ws.resolve()
    assert cns_rewind._resolve_primary_root(nested_ws) == nested_ws.resolve()
    assert cns_rewind._resolve_primary_root(sub) == nested_ws.resolve()


def test_explicit_home_cns_repo_and_pass2_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_home = _make_home_with_dotfiles_git(tmp_path)
    (fake_home / ".cns-local").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(fake_home))
    cns_board.clear_caches()

    # Pass 2 skips uninitialized $HOME/.cns-local.
    plain = fake_home / "notes"
    plain.mkdir()
    assert epic.find_repo_root(plain) is None

    # Standalone workspace with only .cns-local resolves via Pass 2 (not to $HOME).
    standalone = fake_home / "standalone_ws"
    (standalone / ".cns-local").mkdir(parents=True)
    assert epic.find_repo_root(standalone) == standalone

    # Explicitly initialized $HOME with specs/CNS_HOME.md is recognized by all resolvers.
    (fake_home / "specs").mkdir()
    (fake_home / "specs" / "CNS_HOME.md").write_text("# Home CNS\n", encoding="utf-8")
    cns_board.clear_caches()
    assert epic.find_repo_root(fake_home) == fake_home
    assert epic.find_repo_root(plain) == fake_home
    assert cns_board.resolve_primary_repo_root(plain) == fake_home.resolve()
    assert cns_mandates._resolve_primary_root(plain) == fake_home.resolve()
    assert cns_rewind._resolve_primary_root(plain) == fake_home.resolve()


def test_board_cache_separates_home_changes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_home = _make_home_with_dotfiles_git(tmp_path)
    plain = fake_home / "projects" / "plain_dir"
    plain.mkdir(parents=True)

    # First resolve under a different HOME: plain climbs to fake_home/.git.
    other_home = tmp_path / "other_home"
    other_home.mkdir()
    monkeypatch.setenv("HOME", str(other_home))
    cns_board.clear_caches()
    assert cns_board.resolve_primary_repo_root(plain) == fake_home.resolve()

    # Switching HOME to fake_home without manually calling clear_caches() must skip fake_home/.git.
    monkeypatch.setenv("HOME", str(fake_home))
    assert cns_board.resolve_primary_repo_root(plain) == plain.resolve()


def test_claim_card_honors_force_private_tags_and_mcp_claim_writes_inside_cns_ws(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_home = _make_home_with_dotfiles_git(tmp_path)
    monkeypatch.setenv("HOME", str(fake_home))
    cns_board.clear_caches()

    cns_ws = _make_cns_only_workspace(
        fake_home / "projects",
        force_private_tags=["custom_secret_tag"],
    )
    ep_dir = cns_ws / "specs" / "EPIC_001_PRV"
    epic.init_epic(ep_dir, epic_id="EPIC_001_PRV", title="Privacy Repro Epic")
    ep = epic.Epic(ep_dir)

    _add_card(ep, "S1-99", owns_paths=["src/secret.py"], tags=["custom_secret_tag"])
    _add_card(ep, "S1-02", owns_paths=["src/secret.py"])

    # Claim S1-99 first as a privileged holder.
    epic.claim_card(
        ep,
        "S1-99",
        agent="secret-holder",
        owns_paths=["src/secret.py"],
        allow_overlap=True,
    )

    # Claim S1-02 as public_only: cns_ws force_private_tags must redact S1-99 details.
    overlaps: list[dict] = []
    warnings: list[str] = []
    epic.claim_card(
        ep,
        "S1-02",
        agent="public-worker",
        owns_paths=["src/secret.py"],
        allow_overlap=True,
        warnings_out=warnings,
        overlaps_out=overlaps,
        viewer=cns_storage.ViewerContext.public_only(),
    )
    assert overlaps == [], overlaps
    assert any("redacted for privacy/scope" in w for w in warnings), warnings
    serialized = json.dumps({"overlaps": overlaps, "warnings": warnings})
    assert "S1-99" not in serialized, serialized
    assert "secret-holder" not in serialized, serialized
    assert "src/secret.py" not in serialized, serialized

    # Claim via MCP cns_claim on a fresh card: .cns-local / .cns-board must land in cns_ws, not fake_home.
    _add_card(ep, "S1-03", owns_paths=["src/app.py"])
    server = cns_mcp.CnsMcpServer(cns_ws, profile="full", agent="mcp-worker")
    assert server.repo_root == cns_ws.resolve()
    resp = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "cns_claim",
                "arguments": {
                    "epic": "EPIC_001_PRV",
                    "card_id": "S1-03",
                    "agent": "mcp-worker",
                    "owns_paths": ["src/app.py"],
                },
            },
        }
    )
    assert resp is not None and "result" in resp, resp
    assert resp["result"].get("isError") is False, resp["result"]

    # State files belong inside cns_ws, never fake_home.
    assert (cns_ws / ".cns-local").is_dir() or (cns_ws / ".eos-local").is_dir()
    assert (cns_ws / ".cns-board").is_dir() or (cns_ws / ".eos-board").is_dir()
    assert (cns_ws / ".cns-local" / ".claim.lock").exists()
    assert (cns_ws / ".cns-board" / ".board.lock").exists()
    assert (cns_ws / ".cns-board" / "presence.json").exists()
    assert not (fake_home / ".cns-local").exists()
    assert not (fake_home / ".eos-local").exists()
    assert not (fake_home / ".cns-board").exists()
    assert not (fake_home / ".eos-board").exists()
