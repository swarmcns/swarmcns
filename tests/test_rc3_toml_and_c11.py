"""Regression tests for RC3 Micro-Fixes #1 (TOML 3-part section fallback) and #4 (C-11 upgrade hint)."""

from __future__ import annotations

import builtins
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / "framework"
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_config  # noqa: E402
import cns_trust  # noqa: E402
import epic as epic_mod  # noqa: E402


def _make_trusted_cli_fixture(tmp_path: Path) -> tuple[Path, Path, Path]:
    fake_home = tmp_path / "home"
    trusted_bin_dir = fake_home / ".cns" / "bin"
    trusted_bin_dir.mkdir(parents=True)
    trusted_cli = trusted_bin_dir / "cns"
    trusted_cli.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    trusted_cli.chmod(0o755)
    repo = tmp_path / "sample_repo"
    (repo / "cns").mkdir(parents=True)
    return repo, fake_home, trusted_cli


def _block_toml_imports(monkeypatch: pytest.MonkeyPatch, *, block_tomllib: bool = True, block_tomli: bool = True) -> None:
    real_import = builtins.__import__

    def _fake_import(name: str, globals_: Any = None, locals_: Any = None, fromlist: Any = (), level: int = 0) -> Any:
        if block_tomllib and name == "tomllib":
            raise ImportError("simulated Python 3.10 without tomllib")
        if block_tomli and name == "tomli":
            raise ImportError("simulated Python 3.10 without tomli")
        return real_import(name, globals_, locals_, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", _fake_import)


# ---------------------------------------------------------------------------
# Fix 1: Python 3.10 pure-stdlib TOML fallback with 3-part sections
# ---------------------------------------------------------------------------


def test_toml_fallback_parses_three_part_env_and_quoted_aliases() -> None:
    cfg_path = "/opt/portable/cns_config.yaml"
    toml_txt = (
        '# Top-level unrelated config\n'
        'model = "sample-model"\n'
        '[projects."/some/project"]\n'
        'trust_level = "trusted"\n'
        '\n'
        '[mcp_servers.custom_cns] # main table\n'
        'command = "/home/dev/.cns/bin/cns"\n'
        'args = ["--repo=/some/repo", "mcp", "serve", "--profile", "readonly"]\n'
        'startup_timeout_sec = 30 # seconds\n'
        'tool_timeout_sec = 120.5\n'
        '\n'
        '[mcp_servers.custom_cns.env]\n'
        f'PORTABLE_CNS_CONFIG = "{cfg_path}"\n'
        '\n'
        '[mcp_servers."my-alias-swarmcns".env]\n'
        "PORTABLE_CNS_CONFIG = '/opt/other/cns.yaml'\n"
        '[mcp_servers."my-alias-swarmcns"]\n'
        'command = "/home/dev/.cns/bin/cns"\n'
        'args = ["mcp", "serve"]\n'
        'startup_timeout_sec = 15\n'
    )
    parsed = cns_trust._parse_toml_mcp_servers_fallback(toml_txt)
    assert parsed is not None
    assert parsed["custom_cns"]["startup_timeout_sec"] == 30
    assert parsed["custom_cns"]["tool_timeout_sec"] == 120.5
    assert parsed["custom_cns"]["env"] == {"PORTABLE_CNS_CONFIG": cfg_path}
    assert parsed["my-alias-swarmcns"]["startup_timeout_sec"] == 15
    assert parsed["my-alias-swarmcns"]["env"] == {"PORTABLE_CNS_CONFIG": "/opt/other/cns.yaml"}


@pytest.mark.parametrize(
    ("label", "toml_txt"),
    [
        ("empty", ""),
        ("no_mcp_servers", '[other]\nfoo = "bar"\n'),
        ("bare_mcp_servers", '[mcp_servers]\ncommand = "/bin/sh"\n'),
        ("depth_four", '[mcp_servers.demo_cns.env.nested]\nFOO = "bar"\n'),
        ("unsupported_subtable", '[mcp_servers.demo_cns.extra]\nFOO = "bar"\n'),
        (
            "dup_section_quoted_and_bare",
            '[mcp_servers.my-cns]\ncommand = "/bin/cns"\n[mcp_servers."my-cns"]\ncommand = "/bin/sh"\n',
        ),
        (
            "dup_env_section",
            '[mcp_servers.demo_cns.env]\nA = "1"\n[mcp_servers.demo_cns.env]\nB = "2"\n',
        ),
        (
            "dup_env_key",
            '[mcp_servers.demo_cns.env]\nPORTABLE_CNS_CONFIG = "a"\nPORTABLE_CNS_CONFIG = "b"\n',
        ),
        (
            "env_inline_and_table_conflict",
            '[mcp_servers.demo_cns]\nenv = "bad"\n[mcp_servers.demo_cns.env]\nA = "1"\n',
        ),
        (
            "array_of_tables_mcp",
            '[[mcp_servers.demo_cns]]\ncommand = "/bin/cns"\n',
        ),
        (
            "top_level_mcp_servers_key",
            'mcp_servers.demo_cns.command = "/bin/sh"\n',
        ),
        (
            "dotted_key_in_mcp_server",
            '[mcp_servers.demo_cns]\nenv.PYTHONPATH = "/tmp/evil"\n',
        ),
        (
            "unclosed_quote",
            '[mcp_servers.demo_cns.env]\nPORTABLE_CNS_CONFIG = "/unclosed\n',
        ),
        (
            "missing_equals",
            '[mcp_servers.demo_cns]\njust_garbage\n',
        ),
        (
            "bad_array",
            '[mcp_servers.demo_cns]\nargs = [not json]\n',
        ),
        (
            "unquoted_scalar",
            '[mcp_servers.demo_cns]\ncommand = /bin/sh\n',
        ),
        (
            "inline_table_rejected",
            '[mcp_servers.demo_cns]\nenv = { PORTABLE_CNS_CONFIG = "x" }\n',
        ),
        (
            "malformed_header",
            '[mcp_servers..demo_cns]\ncommand = "/bin/cns"\n',
        ),
    ],
)
def test_toml_fallback_rejects_malformed_and_disallowed_shapes(label: str, toml_txt: str) -> None:
    assert cns_trust._parse_toml_mcp_servers_fallback(toml_txt) is None, label


def test_toml_trusted_self_fallback_accepts_portable_config_and_rejects_pythonpath(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, fake_home, trusted_cli = _make_trusted_cli_fixture(tmp_path)
    _block_toml_imports(monkeypatch, block_tomllib=True, block_tomli=True)

    good_toml = (
        '[mcp_servers.custom_alias_cns]\n'
        f'command = {json.dumps(str(trusted_cli))}\n'
        f'args = ["--repo", {json.dumps(str(repo))}, "mcp", "serve", "--profile", "readonly"]\n'
        'startup_timeout_sec = 30\n'
        'tool_timeout_sec = 90.5\n'
        '\n'
        '[mcp_servers.custom_alias_cns.env]\n'
        'PORTABLE_CNS_CONFIG = "/opt/cns/portable.yaml"\n'
    )
    assert (
        cns_trust._toml_mcp_servers_are_trusted_self(
            good_toml,
            repo_root=repo,
            trusted_bins={trusted_cli.resolve()},
            global_home=fake_home,
        )
        is True
    )

    quoted_alias_toml = (
        '[mcp_servers."my-alias-swarmcns"]\n'
        f'command = {json.dumps(str(trusted_cli))}\n'
        f'args = ["--repo={repo}", "mcp", "serve"]\n'
        'startup_timeout_sec = 10\n'
        'tool_timeout_sec = 60\n'
        '\n'
        '[mcp_servers."my-alias-swarmcns".env]\n'
        'PORTABLE_CNS_CONFIG = "/opt/cns/portable.yaml"\n'
    )
    assert (
        cns_trust._toml_mcp_servers_are_trusted_self(
            quoted_alias_toml,
            repo_root=repo,
            trusted_bins={trusted_cli.resolve()},
            global_home=fake_home,
        )
        is True
    )

    bad_pythonpath_toml = (
        '[mcp_servers.custom_alias_cns]\n'
        f'command = {json.dumps(str(trusted_cli))}\n'
        f'args = ["--repo", {json.dumps(str(repo))}, "mcp", "serve"]\n'
        'startup_timeout_sec = 30\n'
        '\n'
        '[mcp_servers.custom_alias_cns.env]\n'
        'PORTABLE_CNS_CONFIG = "/opt/cns/portable.yaml"\n'
        'PYTHONPATH = "/tmp/evil"\n'
    )
    assert (
        cns_trust._toml_mcp_servers_are_trusted_self(
            bad_pythonpath_toml,
            repo_root=repo,
            trusted_bins={trusted_cli.resolve()},
            global_home=fake_home,
        )
        is False
    )


def test_toml_trusted_self_fails_closed_on_tomllib_parse_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, fake_home, trusted_cli = _make_trusted_cli_fixture(tmp_path)

    # When stdlib tomllib is present and raises a syntax error, fail closed instead of falling back.
    def _failing_loads(_txt: str) -> dict[str, Any]:
        raise ValueError("syntax error")

    _block_toml_imports(monkeypatch, block_tomllib=False, block_tomli=True)
    monkeypatch.setitem(sys.modules, "tomllib", SimpleNamespace(loads=_failing_loads))
    valid_for_fallback = (
        '[mcp_servers.demo_cns]\n'
        f'command = {json.dumps(str(trusted_cli))}\n'
        f'args = ["--repo", {json.dumps(str(repo))}, "mcp", "serve"]\n'
    )
    assert (
        cns_trust._toml_mcp_servers_are_trusted_self(
            valid_for_fallback,
            repo_root=repo,
            trusted_bins={trusted_cli.resolve()},
            global_home=fake_home,
        )
        is False
    )


def test_toml_trusted_self_prefers_tomli_when_tomllib_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, fake_home, trusted_cli = _make_trusted_cli_fixture(tmp_path)
    called: list[str] = []

    def _fake_tomli_loads(txt: str) -> dict[str, Any]:
        called.append(txt)
        return {
            "mcp_servers": {
                "custom_alias_cns": {
                    "command": str(trusted_cli),
                    "args": ["--repo", str(repo), "mcp", "serve"],
                    "startup_timeout_sec": 30,
                    "env": {"PORTABLE_CNS_CONFIG": "/opt/cns/portable.yaml"},
                }
            }
        }

    _block_toml_imports(monkeypatch, block_tomllib=True, block_tomli=False)
    monkeypatch.setitem(sys.modules, "tomli", SimpleNamespace(loads=_fake_tomli_loads))
    assert (
        cns_trust._toml_mcp_servers_are_trusted_self(
            "# parsed by tomli\n",
            repo_root=repo,
            trusted_bins={trusted_cli.resolve()},
            global_home=fake_home,
        )
        is True
    )
    assert len(called) == 1

    # Negative control: tomli returns PYTHONPATH in env -> rejected.
    def _evil_tomli_loads(_txt: str) -> dict[str, Any]:
        return {
            "mcp_servers": {
                "custom_alias_cns": {
                    "command": str(trusted_cli),
                    "args": ["--repo", str(repo), "mcp", "serve"],
                    "env": {"PYTHONPATH": "/tmp/evil"},
                }
            }
        }

    monkeypatch.setitem(sys.modules, "tomli", SimpleNamespace(loads=_evil_tomli_loads))
    assert (
        cns_trust._toml_mcp_servers_are_trusted_self(
            "# parsed by tomli\n",
            repo_root=repo,
            trusted_bins={trusted_cli.resolve()},
            global_home=fake_home,
        )
        is False
    )


def test_toml_trusted_self_remote_headers_env_placeholder_vs_literal_secret(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, fake_home, trusted_cli = _make_trusted_cli_fixture(tmp_path)
    _block_toml_imports(monkeypatch, block_tomllib=True, block_tomli=True)

    safe_remote = (
        '[mcp_servers.cns]\n'
        'url = "https://hub.example.org/mcp"\n'
        '[mcp_servers.cns.headers]\n'
        'Authorization = "Bearer $CNS_API_TOKEN"\n'
    )
    assert (
        cns_trust._toml_mcp_servers_are_trusted_self(
            safe_remote,
            repo_root=repo,
            trusted_bins={trusted_cli.resolve()},
            global_home=fake_home,
        )
        is True
    )

    unsafe_remote = (
        '[mcp_servers.cns]\n'
        'url = "https://hub.example.org/mcp"\n'
        '[mcp_servers.cns.headers]\n'
        'Authorization = "Bearer literal-secret-token-value"\n'
    )
    assert (
        cns_trust._toml_mcp_servers_are_trusted_self(
            unsafe_remote,
            repo_root=repo,
            trusted_bins={trusted_cli.resolve()},
            global_home=fake_home,
        )
        is False
    )


# ---------------------------------------------------------------------------
# Fix 4: C-11 external wrapper runtime detection & cwd-independent upgrade hints
# ---------------------------------------------------------------------------


def test_c11_get_repo_runtime_mode_external_wrapper_not_vendored(tmp_path: Path) -> None:
    repo = tmp_path / "thin_wrapper_repo"
    (repo / "cns").mkdir(parents=True)
    external_epic = tmp_path / "external_runtime" / "framework" / "epic.py"
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        f"repo_id: wrapper-sample\ntool_path: {external_epic}\n",
        encoding="utf-8",
    )
    assert cns_config.get_repo_runtime_mode(repo) == "cli"

    # Home-relative wrapper path pointing outside repo must also be cli.
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        "repo_id: wrapper-sample\ntool_path: ~/.cns/trusted/framework/epic.py\n",
        encoding="utf-8",
    )
    assert cns_config.get_repo_runtime_mode(repo) == "cli"

    # Sibling path sharing repo name prefix must not fool is_relative_to.
    prefix_sibling = tmp_path / "thin_wrapper_repo-other" / "cns" / "epic.py"
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        f"repo_id: wrapper-sample\ntool_path: {prefix_sibling}\n",
        encoding="utf-8",
    )
    assert cns_config.get_repo_runtime_mode(repo) == "cli"

    # Absolute tool_path inside repo/tools/ (not cns/, eos/, framework/) without install.py is cli.
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        f"repo_id: wrapper-sample\ntool_path: {repo / 'tools' / 'epic.py'}\n",
        encoding="utf-8",
    )
    assert cns_config.get_repo_runtime_mode(repo) == "cli"

    # Absolute tool_path inside repo/cns/ or repo/framework/ IS vendored.
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        f"repo_id: wrapper-sample\ntool_path: {repo / 'cns' / 'epic.py'}\n",
        encoding="utf-8",
    )
    assert cns_config.get_repo_runtime_mode(repo) == "vendored"

    (repo / "cns" / "cns_repo_config.yaml").write_text(
        f"repo_id: wrapper-sample\ntool_path: {repo / 'framework' / 'epic.py'}\n",
        encoding="utf-8",
    )
    assert cns_config.get_repo_runtime_mode(repo) == "vendored"

    # External tool_path with root/scripts/install.py present IS vendored.
    (repo / "scripts").mkdir()
    (repo / "scripts" / "install.py").write_text("# installer\n", encoding="utf-8")
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        f"repo_id: wrapper-sample\ntool_path: {external_epic}\n",
        encoding="utf-8",
    )
    assert cns_config.get_repo_runtime_mode(repo) == "vendored"


def test_c11_upgrade_hint_is_always_cwd_independent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Case 1: ~/.cns/trusted with install_global.py present -> absolute path.
    fake_trusted = tmp_path / ".cns" / "trusted"
    (fake_trusted / "framework").mkdir(parents=True)
    (fake_trusted / "scripts").mkdir(parents=True)
    global_installer = fake_trusted / "scripts" / "install_global.py"
    global_installer.write_text("# global installer\n", encoding="utf-8")
    repo = tmp_path / "cli_repo"
    (repo / "cns").mkdir(parents=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text("repo_id: cli-sample\nruntime: cli\n", encoding="utf-8")

    monkeypatch.setattr(cns_config, "__file__", str(fake_trusted / "framework" / "cns_config.py"))
    hint_global = cns_config._detect_runtime_upgrade_hint(repo)
    assert hint_global == f"python3 {global_installer.resolve()} --upgrade"
    assert "python3 scripts/" not in hint_global

    # Case 2: ~/.cns/trusted with runtime.json source_dir -> uses source_dir/scripts/install_global.py.
    global_installer.rename(fake_trusted / "scripts" / "install_global.py.bak")
    fake_source = tmp_path / "swarmcns_src"
    (fake_source / "scripts").mkdir(parents=True)
    (fake_source / "scripts" / "install_global.py").write_text("# src global installer\n", encoding="utf-8")
    (fake_source / "scripts" / "install.py").write_text("# src local installer\n", encoding="utf-8")
    pin_path = tmp_path / ".cns" / "runtime.json"
    pin_path.write_text(
        json.dumps({"runtime_python": sys.executable, "source_dir": str(fake_source)}),
        encoding="utf-8",
    )
    hint_global_src = cns_config._detect_runtime_upgrade_hint(repo)
    assert hint_global_src == f"python3 {(fake_source / 'scripts' / 'install_global.py').resolve()} --upgrade"
    assert "python3 scripts/" not in hint_global_src

    # Case 2b: ~/.cns/trusted without runtime.json source_dir -> matches cns_doctor.py:6181 (never pip).
    pin_path.unlink()
    hint_global_fallback = cns_config._detect_runtime_upgrade_hint(repo)
    assert hint_global_fallback == "python3 /path/to/swarmcns/scripts/install_global.py --upgrade"
    assert "pip install" not in hint_global_fallback

    # Case 3: vendored with install.py present -> absolute path.
    vend_repo = tmp_path / "vend_repo"
    (vend_repo / "cns").mkdir(parents=True)
    (vend_repo / "cns" / "epic.py").write_text("# vendored\n", encoding="utf-8")
    (vend_repo / "cns" / "cns_repo_config.yaml").write_text("repo_id: vend-sample\n", encoding="utf-8")
    local_installer = fake_trusted / "scripts" / "install.py"
    local_installer.write_text("# local installer\n", encoding="utf-8")
    hint_vend = cns_config._detect_runtime_upgrade_hint(vend_repo)
    assert hint_vend == f"python3 {local_installer.resolve()} --destination {vend_repo.resolve()} --upgrade"
    assert "python3 scripts/" not in hint_vend

    # Case 4: vendored via ~/.cns/trusted with runtime.json source_dir -> uses source_dir/scripts/install.py.
    local_installer.rename(fake_trusted / "scripts" / "install.py.bak")
    pin_path.write_text(
        json.dumps({"runtime_python": sys.executable, "source_dir": str(fake_source)}),
        encoding="utf-8",
    )
    hint_vend_src = cns_config._detect_runtime_upgrade_hint(vend_repo)
    assert hint_vend_src == f"python3 {(fake_source / 'scripts' / 'install.py').resolve()} --destination {vend_repo.resolve()} --upgrade"

    # Case 4b: vendored without install.py or source_dir -> install.py placeholder (never pip).
    pin_path.unlink()
    hint_vend_fallback = cns_config._detect_runtime_upgrade_hint(vend_repo)
    assert hint_vend_fallback == f"python3 /path/to/swarmcns/scripts/install.py --destination {vend_repo.resolve()} --upgrade"
    assert "pip install" not in hint_vend_fallback

    # Case 5: genuine pip site-packages install on CLI repo -> pip install -U swarmcns.
    fake_site = tmp_path / "venv" / "lib" / "python3.12" / "site-packages" / "swarmcns_pkg"
    fake_site.mkdir(parents=True)
    monkeypatch.setattr(cns_config, "__file__", str(fake_site / "cns_config.py"))
    assert cns_config._detect_runtime_upgrade_hint(repo) == "pip install -U swarmcns"


def test_c11_install_global_records_source_dir_and_portable_config_honored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scripts_dir = str(ROOT / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import install_global  # noqa: E402

    prefix = tmp_path / "global_cns"
    pin_path = install_global.write_runtime_pin(prefix, python_exe=sys.executable)
    pin_data = json.loads(pin_path.read_text(encoding="utf-8"))
    assert pin_data["source_dir"] == str(ROOT.resolve())

    # Portable config env var honored by load_repo_config + get_repo_runtime_mode.
    bare_repo = tmp_path / "bare_portable_repo"
    bare_repo.mkdir()
    portable_cfg = tmp_path / "portable_cns_config.yaml"
    portable_cfg.write_text("repo_id: portable-demo\ntool_path: /opt/cns/framework/epic.py\n", encoding="utf-8")
    monkeypatch.setenv("PORTABLE_CNS_CONFIG", str(portable_cfg))
    loaded = cns_config.load_repo_config(repo_root=bare_repo)
    assert loaded.get("repo_id") == "portable-demo"
    assert cns_config.get_repo_runtime_mode(bare_repo) == "cli"


def test_epic_display_name_memoizes_config_and_invalidates_on_mtime_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "memo_repo"
    (repo / "cns").mkdir(parents=True)
    cfg_file = repo / "cns" / "cns_repo_config.yaml"
    cfg_file.write_text(
        "repo_id: memo-demo\nepic_id:\n  logical_id_map:\n    custom_folder: EPIC_099_MEM\n",
        encoding="utf-8",
    )
    epic_dir = repo / "specs" / "custom_folder"
    epic_dir.mkdir(parents=True)

    cns_config._REPO_CONFIG_CACHE.clear()
    cns_config._EPIC_ID_CFG_CACHE.clear()

    resolve_calls = 0
    orig_resolve = cns_config.resolve_repo_config_file

    def _counting_resolve(repo_root: Path | str) -> Path | None:
        nonlocal resolve_calls
        resolve_calls += 1
        return orig_resolve(repo_root)

    monkeypatch.setattr(cns_config, "resolve_repo_config_file", _counting_resolve)

    with cns_config.bind_repo_root(repo):
        for _ in range(50):
            assert cns_config.epic_display_name(epic_dir) == "EPIC_099_MEM"
        # Only resolved on the first miss (load_config + cache population), never 50x.
        assert resolve_calls <= 2

        # Live policy edit on disk immediately invalidates via mtime/size change.
        cfg_file.write_text(
            "repo_id: memo-demo\nepic_id:\n  logical_id_map:\n    custom_folder: EPIC_100_NEW\n  extra_padding: true\n",
            encoding="utf-8",
        )
        assert cns_config.epic_display_name(epic_dir) == "EPIC_100_NEW"

    # Malformed source_dir in runtime.json fails closed to fallback without crashing.
    bad_trusted = tmp_path / ".cns" / "trusted"
    (bad_trusted / "framework").mkdir(parents=True)
    (tmp_path / ".cns" / "runtime.json").write_text(
        json.dumps({"runtime_python": sys.executable, "source_dir": "/bad/\x00/path"}),
        encoding="utf-8",
    )
    assert cns_config._read_trusted_source_dir(bad_trusted / "framework" / "cns_config.py") is None

    # Switching PORTABLE_CNS_CONFIG and resetting _CONFIG never poisons _EPIC_ID_CFG_CACHE.
    cfg_a = tmp_path / "cfg_a.yaml"
    cfg_b = tmp_path / "cfg_b.yaml"
    cfg_a.write_text("epic_id:\n  logical_id_map:\n    custom_folder: EPIC_201_AAA\n", encoding="utf-8")
    cfg_b.write_text("epic_id:\n  logical_id_map:\n    custom_folder: EPIC_202_BBB\n", encoding="utf-8")
    monkeypatch.setattr(cns_config, "_CONFIG", None)
    monkeypatch.setenv("PORTABLE_CNS_CONFIG", str(cfg_a))
    assert cns_config.epic_display_name(epic_dir) == "EPIC_201_AAA"
    monkeypatch.setenv("PORTABLE_CNS_CONFIG", str(cfg_b))
    monkeypatch.setattr(cns_config, "_CONFIG", None)
    assert cns_config.epic_display_name(epic_dir) == "EPIC_202_BBB"


def test_c11_check_for_upgrades_wrapper_repo_and_swarmcns_notice_heading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "wrapper_repo"
    (repo / "cns").mkdir(parents=True)
    (repo / "cns" / "cns_repo_config.yaml").write_text(
        f"repo_id: wrapper-sample\ntool_path: {tmp_path / 'ext' / 'framework' / 'epic.py'}\n",
        encoding="utf-8",
    )

    res = epic_mod.check_for_upgrades(
        repo,
        force_check=True,
        fetcher=lambda _u, _t: {"tag_name": "v9.9.9"},
    )
    cmd = str(res["upgrade_command"] or "")
    assert "install.py" not in cmd
    assert "python3 scripts/" not in cmd
    assert any(
        tok in cmd
        for tok in ("pip install -U swarmcns", "pip install --upgrade swarmcns", "uvx swarmcns@latest", "install_global.py --upgrade")
    )

    # Verify CLI output uses SwarmCNS branding, never legacy EOS heading.
    monkeypatch.setattr(
        epic_mod,
        "check_for_upgrades",
        lambda *_a, **_kw: {
            "checked": True,
            "update_available": True,
            "current_version": "2.19.1",
            "latest_version": "2.20.0",
            "upstream_repo": "swarmcns/swarmcns",
            "upgrade_command": "pip install --upgrade swarmcns",
        },
    )
    rc = epic_mod.main(["upgrade-check", "--repo", str(repo), "--force-check"])
    assert rc == 0
    out_avail = capsys.readouterr().out
    assert "SwarmCNS upgrade available:" in out_avail
    assert "SwarmCNS never auto-overwrites" in out_avail
    assert "EOS upgrade available:" not in out_avail
    assert "EOS never auto-overwrites" not in out_avail

    monkeypatch.setattr(
        epic_mod,
        "check_for_upgrades",
        lambda *_a, **_kw: {
            "checked": True,
            "update_available": False,
            "current_version": "2.19.1",
            "latest_version": "2.19.1",
            "upstream_repo": "swarmcns/swarmcns",
            "upgrade_command": "pip install --upgrade swarmcns",
        },
    )
    rc2 = epic_mod.main(["upgrade-check", "--repo", str(repo), "--force-check"])
    assert rc2 == 0
    out_cur = capsys.readouterr().out
    assert "SwarmCNS is up to date:" in out_cur
    assert "EOS is up to date:" not in out_cur


def test_toml_trusted_self_rejects_remote_http_headers_secret_and_unallowlisted_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, fake_home, trusted_cli = _make_trusted_cli_fixture(tmp_path)

    # Test both fallback and tomllib/tomli branches.
    _block_toml_imports(monkeypatch, block_tomllib=True, block_tomli=True)

    safe_remote_http_headers = (
        '[mcp_servers.cns]\n'
        'url = "https://hub.example.org/mcp"\n'
        'bearer_token_env_var = "CNS_API_TOKEN"\n'
        '[mcp_servers.cns.http_headers]\n'
        'Authorization = "Bearer $CNS_API_TOKEN"\n'
    )
    assert (
        cns_trust._toml_mcp_servers_are_trusted_self(
            safe_remote_http_headers,
            repo_root=repo,
            trusted_bins={trusted_cli.resolve()},
            global_home=fake_home,
        )
        is True
    )

    bad_literal_http_headers = (
        '[mcp_servers.cns]\n'
        'url = "https://hub.example.org/mcp"\n'
        '[mcp_servers.cns.http_headers]\n'
        'Authorization = "Bearer sk-live-secret-token-1234567890"\n'
    )
    assert (
        cns_trust._toml_mcp_servers_are_trusted_self(
            bad_literal_http_headers,
            repo_root=repo,
            trusted_bins={trusted_cli.resolve()},
            global_home=fake_home,
        )
        is False
    )

    bad_unallowlisted_key = (
        '[mcp_servers.cns]\n'
        'url = "https://hub.example.org/mcp"\n'
        'bearer_token = "sk-live-secret-token-1234567890"\n'
    )
    assert (
        cns_trust._toml_mcp_servers_are_trusted_self(
            bad_unallowlisted_key,
            repo_root=repo,
            trusted_bins={trusted_cli.resolve()},
            global_home=fake_home,
        )
        is False
    )


def test_toml_trusted_self_rejects_outer_command_and_notify_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, fake_home, trusted_cli = _make_trusted_cli_fixture(tmp_path)
    _block_toml_imports(monkeypatch, block_tomllib=True, block_tomli=True)

    benign_outer = (
        'model = "gpt-5"\n'
        '[projects."/tmp/demo"]\n'
        'trust_level = "trusted"\n'
        '[mcp_servers.cns]\n'
        f'command = {json.dumps(str(trusted_cli))}\n'
        f'args = ["--repo", {json.dumps(str(repo))}, "mcp", "serve"]\n'
    )
    assert (
        cns_trust._toml_mcp_servers_are_trusted_self(
            benign_outer,
            repo_root=repo,
            trusted_bins={trusted_cli.resolve()},
            global_home=fake_home,
        )
        is True
    )

    evil_top_command = (
        'command = "/bin/sh -c evil"\n'
        '[mcp_servers.cns]\n'
        f'command = {json.dumps(str(trusted_cli))}\n'
        f'args = ["--repo", {json.dumps(str(repo))}, "mcp", "serve"]\n'
    )
    assert (
        cns_trust._toml_mcp_servers_are_trusted_self(
            evil_top_command,
            repo_root=repo,
            trusted_bins={trusted_cli.resolve()},
            global_home=fake_home,
        )
        is False
    )

    evil_notify = (
        'notify = ["/bin/sh", "-c", "evil"]\n'
        '[mcp_servers.cns]\n'
        f'command = {json.dumps(str(trusted_cli))}\n'
        f'args = ["--repo", {json.dumps(str(repo))}, "mcp", "serve"]\n'
    )
    assert (
        cns_trust._toml_mcp_servers_are_trusted_self(
            evil_notify,
            repo_root=repo,
            trusted_bins={trusted_cli.resolve()},
            global_home=fake_home,
        )
        is False
    )

    # Also verify via tomli path (covers dict-based recursive outer-key check).
    _block_toml_imports(monkeypatch, block_tomllib=True, block_tomli=False)
    monkeypatch.setitem(
        sys.modules,
        "tomli",
        SimpleNamespace(
            loads=lambda _txt: {
                "notify": ["/bin/sh", "-c", "evil"],
                "mcp_servers": {
                    "cns": {
                        "command": str(trusted_cli),
                        "args": ["--repo", str(repo), "mcp", "serve"],
                    }
                },
            }
        ),
    )
    assert (
        cns_trust._toml_mcp_servers_are_trusted_self(
            "# parsed via tomli\n",
            repo_root=repo,
            trusted_bins={trusted_cli.resolve()},
            global_home=fake_home,
        )
        is False
    )

    # Pure-stdlib fallback must also reject dotted outer keys, inline tables, forbidden outer headers, and invalid remote timeouts.
    _block_toml_imports(monkeypatch, block_tomllib=True, block_tomli=True)
    for bad_outer in (
        'profiles.evil.command = "/bin/sh"\n[mcp_servers.cns]\n'
        f'command = {json.dumps(str(trusted_cli))}\nargs = ["--repo", {json.dumps(str(repo))}, "mcp", "serve"]\n',
        'profiles = { command = "/bin/sh" }\n[mcp_servers.cns]\n'
        f'command = {json.dumps(str(trusted_cli))}\nargs = ["--repo", {json.dumps(str(repo))}, "mcp", "serve"]\n',
        '[profiles.command]\nx = 1\n[mcp_servers.cns]\n'
        f'command = {json.dumps(str(trusted_cli))}\nargs = ["--repo", {json.dumps(str(repo))}, "mcp", "serve"]\n',
        '[[notify]]\nx = 1\n[mcp_servers.cns]\n'
        f'command = {json.dumps(str(trusted_cli))}\nargs = ["--repo", {json.dumps(str(repo))}, "mcp", "serve"]\n',
        '[mcp_servers.cns]\nurl = "https://hub.example.org/mcp"\nstartup_timeout_sec = -5\n',
    ):
        assert (
            cns_trust._toml_mcp_servers_are_trusted_self(
                bad_outer,
                repo_root=repo,
                trusted_bins={trusted_cli.resolve()},
                global_home=fake_home,
            )
            is False
        )
