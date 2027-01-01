"""Comprehensive tests for EPIC_055_SUB S1-03: dual-group plugin discovery, SPI hooks, local trust anchor, 256-state gate, and monotonic hardening."""

from __future__ import annotations

import importlib.metadata
import itertools
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping

import pytest

ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK = ROOT / "framework"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(FRAMEWORK) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK))

import cns_config  # noqa: E402
import cns_extensions  # noqa: E402
import cns_privacy  # noqa: E402
import cns_storage  # noqa: E402
import cns_trust  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated_spi_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    fake_home = tmp_path / "isolated_home"
    fake_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(fake_home / ".cns"))
    monkeypatch.delenv("CNS_GLOBAL_SETTINGS_PATH", raising=False)
    monkeypatch.setattr(cns_config, "_CONFIG", None)
    cns_extensions.clear_registered_extensions()
    monkeypatch.setattr(importlib.metadata, "entry_points", lambda *args, **kwargs: ())
    cns_extensions.clear_extension_cache()
    yield
    cns_extensions.clear_registered_extensions()


def _init_repo(tmp_path: Path, name: str = "spi_repo", *, posture: str | None = None, multi_user: bool = False) -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Tester"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "tester@example.com"], check=True)
    (repo / ".gitignore").write_text(".cns-local/\n.cns-board/\n", encoding="utf-8")
    cfg_lines = ["schema_version: 1"]
    if posture is not None:
        cfg_lines.extend(["privacy:", f"  repo_posture: {posture}"])
    if multi_user:
        cfg_lines.extend(["team:", "  mode: multi_user", "  leader: alice"])
    if len(cfg_lines) > 1:
        cns_dir = repo / "cns"
        cns_dir.mkdir(exist_ok=True)
        (cns_dir / "cns_repo_config.yaml").write_text("\n".join(cfg_lines) + "\n", encoding="utf-8")
    return repo


class _FakeDist:
    def __init__(self, name: str, *, base_dir: Path | None = None, direct_url: str | None = None) -> None:
        self.name = name
        self._base_dir = base_dir
        self._direct_url = direct_url

    def locate_file(self, rel: str = "") -> Path | str:
        if self._base_dir is None:
            return ""
        return self._base_dir / rel if rel else self._base_dir

    def read_text(self, filename: str) -> str | None:
        if filename == "direct_url.json" and self._direct_url is not None:
            return json.dumps({"url": self._direct_url})
        return None


class _FakeEP:
    def __init__(
        self,
        name: str,
        target: Any,
        *,
        pkg_name: str = "",
        group: str = "",
        value: str = "",
        dist: Any = None,
        on_load: list[str] | None = None,
        origin: str | None = None,
        requests_escape_tool: bool = False,
        escape_tools: tuple[str, ...] = (),
    ) -> None:
        self.name = name
        self._target = target
        self.group = group
        self.value = value
        self.dist = dist if dist is not None else (_FakeDist(pkg_name) if pkg_name else None)
        self._on_load = on_load
        if origin is not None:
            self.origin = origin
        if requests_escape_tool:
            self.requests_escape_tool = True
        if escape_tools:
            self.escape_tools = escape_tools

    def load(self) -> Any:
        if self._on_load is not None:
            self._on_load.append(f"{self.group}:{self.name}")
        return self._target


class _DummyStorageProvider:
    def __init__(self, backend_id: str) -> None:
        self._caps = cns_storage.StoreCapabilities(backend_id=backend_id)

    def capabilities(self) -> cns_storage.StoreCapabilities:
        return self._caps

    def read(self, ref: cns_storage.ObjRef, *, viewer: cns_storage.ViewerContext, max_bytes: int | None = None) -> cns_storage.ReadResult:
        return cns_storage.Locked(ref=ref, scope_id="local_private", reason="stub")

    def stat(self, ref: cns_storage.ObjRef, *, viewer: cns_storage.ViewerContext) -> cns_storage.StatResult:
        return None

    def list_refs(self, prefix: cns_storage.ObjRef | str, *, viewer: cns_storage.ViewerContext, recursive: bool = True) -> list[cns_storage.ArtifactEntry]:
        return []

    def write_cas(self, ref: cns_storage.ObjRef, content: bytes | str, *, expected_version: Any, scope_id: str, mode: int | None = None, actor: str = "") -> cns_storage.WriteResult:
        return cns_storage.WriteResult(ref=ref, version_token="v1", content_hash="h1", scope_id=scope_id)

    def append_record(self, ref: cns_storage.ObjRef, entry: Mapping[str, Any] | str | bytes, *, idempotency_key: str | None = None, scope_id: str) -> cns_storage.AppendResult:
        return cns_storage.AppendResult(ref=ref, scope_id=scope_id, seq=1)

    def transition_bucket(self, src_ref: cns_storage.ObjRef, dst_ref: cns_storage.ObjRef, updated_content: bytes | str | None, *, expected_src_version: Any, scope_id: str) -> cns_storage.WriteResult:
        return cns_storage.WriteResult(ref=dst_ref, version_token="v2", content_hash="h2", scope_id=scope_id)

    def read_blob(self, ref: cns_storage.ObjRef, *, viewer: cns_storage.ViewerContext) -> cns_storage.ReadResult:
        return cns_storage.Locked(ref=ref, scope_id="local_private", reason="stub")

    def write_blob(self, ref: cns_storage.ObjRef, data: bytes, *, expected_version: Any, scope_id: str, mode: int | None = None) -> cns_storage.WriteResult:
        return cns_storage.WriteResult(ref=ref, version_token="v1", content_hash="h1", scope_id=scope_id)

    def purge_trashed_only(self, ref: cns_storage.ObjRef, *, actor: str, reason: str, gate_verdict: str) -> None:
        cns_storage.validate_purge_trashed_only(actor=actor, reason=reason, gate_verdict=gate_verdict)


class _DummyLeaseProvider:
    def capabilities(self) -> dict[str, Any]:
        return {"authoritative_clock": "db_server", "lock_granularity": "row"}

    def acquire_mutex(self, mount_id: str, scope: str, *, key: str = "", shared: bool = False) -> Any:
        return None

    def acquire(self, resource: str, *, holder: str, ttl_s: int, expected_epoch: int | None = None, expected_token: int | None = None) -> dict[str, Any]:
        return {"ok": True}

    def renew(self, resource: str, *, holder: str, fencing_token: int, ttl_s: int) -> dict[str, Any]:
        return {"ok": True}

    def release(self, resource: str, *, holder: str, fencing_token: int) -> dict[str, Any]:
        return {"ok": True}

    def inspect(self, resource: str) -> dict[str, Any]:
        return {"status": "free"}

    def revoke(self, resource: str, *, actor: str, actor_kind: str, reason: str) -> dict[str, Any]:
        return {"status": "revoked"}

    def fence_check(self, resource: str, *, holder: str, fencing_token: int, claim_epoch: int | None = None) -> dict[str, Any]:
        return {"ok": True}


class _DummyRecallShardProvider:
    def open_shard(self, scope_id: str, *, mode: str = "memory") -> Any:
        return None

    def flush(self, scope_id: str) -> None:
        return None

    def close(self, scope_id: str) -> None:
        return None

    def purge(self, scope_id: str) -> None:
        return None


# ---------------------------------------------------------------------------
# 1. API version, zero-overhead & dual-group entry-point discovery
# ---------------------------------------------------------------------------


def test_api_version_constants_and_zero_overhead_import(tmp_path: Path) -> None:
    assert cns_extensions.EXTENSION_API_VERSION == "1.5"
    assert cns_extensions.EXTENSION_API_MAJOR == 1
    assert cns_extensions.SUPPORTED_EXTENSION_API_VERSIONS == ("1.0", "1.1", "1.2", "1.3", "1.4", "1.5")
    assert cns_extensions.CANONICAL_PLUGIN_ENTRY_POINT_GROUP == "swarmcns.plugins"
    assert cns_extensions.EXTENSION_ENTRY_POINT_GROUP == "cns_extensions"
    assert cns_extensions.PLUGIN_ENTRY_POINT_GROUPS == ("swarmcns.plugins", "cns_extensions")
    for hook in (
        "register_storage_backends",
        "register_lease_providers",
        "register_recall_shard_providers",
        "register_privacy_gate_providers",
        "register_validate_providers",
    ):
        assert hook in cns_extensions.VALID_EXTENSION_HOOKS

    # Importing cns_extensions alone must not eagerly import importlib.metadata or sqlite3
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; sys.path.insert(0, 'framework'); "
                "import cns_extensions; "
                "assert 'importlib.metadata' not in sys.modules; "
                "assert 'sqlite3' not in sys.modules; "
                "print('ZERO_IMPORT_OK')"
            ),
        ],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    assert "ZERO_IMPORT_OK" in proc.stdout

    repo = _init_repo(tmp_path, "empty_spi")
    assert cns_extensions.invoke_storage_backend_hooks(repo_root=repo) == ({}, [])
    assert cns_extensions.invoke_lease_provider_hooks(repo_root=repo) == ({}, [])
    assert cns_extensions.invoke_recall_shard_hooks(repo_root=repo) == ({}, [])
    assert cns_extensions.invoke_privacy_gate_hooks(repo_root=repo) == ([], [])
    assert cns_extensions.invoke_validate_provider_hooks(repo_root=repo) == ([], [])


def test_dual_group_discovery_canonical_wins_without_loading_shadowed_legacy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_repo(tmp_path, "dual_group_repo")
    load_log: list[str] = []

    class CanonicalPlugin:
        name = "acme_plugin"
        version = "2.0.0"
        api_version = "1.1"

    class LegacyShadowedPlugin:
        name = "acme_plugin"
        version = "1.0.0"
        api_version = "1.0"

    class LegacyOnlyPlugin:
        name = "legacy_only"
        version = "1.0.0"
        api_version = "1.0"

    canon_ep = _FakeEP(
        "acme_plugin",
        CanonicalPlugin,
        pkg_name="Acme-Plugin",
        group="swarmcns.plugins",
        on_load=load_log,
    )
    legacy_dup_ep = _FakeEP(
        "acme_plugin",
        LegacyShadowedPlugin,
        pkg_name="acme_plugin",
        group="cns_extensions",
        on_load=load_log,
    )
    legacy_only_ep = _FakeEP(
        "legacy_only",
        LegacyOnlyPlugin,
        pkg_name="legacy-only-pkg",
        group="cns_extensions",
        on_load=load_log,
    )

    def fake_entry_points(*args: Any, **kwargs: Any) -> Any:
        grp = kwargs.get("group")
        if grp == "swarmcns.plugins":
            return (canon_ep,)
        if grp == "cns_extensions":
            return (legacy_dup_ep, legacy_only_ep)
        return {"swarmcns.plugins": (canon_ep,), "cns_extensions": (legacy_dup_ep, legacy_only_ep)}

    monkeypatch.setattr(importlib.metadata, "entry_points", fake_entry_points)
    cns_extensions.clear_extension_cache()

    records = cns_extensions.discover_extensions(repo_root=repo)
    active = {r.name: r for r in records if r.active}
    assert set(active) == {"acme_plugin", "legacy_only"}
    assert active["acme_plugin"].version == "2.0.0"
    assert active["acme_plugin"].api_version == "1.1"
    assert active["acme_plugin"].entry_point_group == "swarmcns.plugins"
    assert active["legacy_only"].api_version == "1.0"
    assert active["legacy_only"].entry_point_group == "cns_extensions"

    # Shadowed cns_extensions entry point was deduplicated BEFORE ep.load()
    assert load_log == ["swarmcns.plugins:acme_plugin", "cns_extensions:legacy_only"]


# ---------------------------------------------------------------------------
# 2. Five Substrate SPI Hooks & Contract Validation
# ---------------------------------------------------------------------------


def test_five_spi_hooks_register_valid_providers_and_reject_builtin_overrides(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "spi_hooks_repo")

    class _ValidSpiExt:
        name = "valid_spi_ext"
        api_version = "1.1"

        def register_storage_backends(self, context: Mapping[str, Any]) -> dict[str, Any]:
            return {
                "acme_s3": _DummyStorageProvider("acme_s3"),
            }

        def register_lease_providers(self, context: Mapping[str, Any]) -> dict[str, Any]:
            return {
                "acme_leases": _DummyLeaseProvider(),
            }

        def register_recall_shard_providers(self, context: Mapping[str, Any]) -> dict[str, Any]:
            return {
                "acme_shards": _DummyRecallShardProvider(),
            }

        def register_privacy_gate_providers(self) -> list[dict[str, Any]]:
            class _Priv:
                def classify_scope(self, ref_or_meta: Any, policy: Mapping[str, Any]) -> str:
                    return "repo_private"

                def check_cross_scope_refs(self, source_scope: str, target_refs: Any, lattice: Any) -> list[Any]:
                    return []

                def scrub_payload(self, payload: Any, viewer_scopes: Any, findings: Any) -> Any:
                    return payload

            return [{"provider_id": "acme_privacy", "provider": _Priv()}]

        def register_validate_providers(self) -> list[dict[str, Any]]:
            class _Val:
                def validate(self, context: Mapping[str, Any], core_result: Mapping[str, Any]) -> dict[str, Any]:
                    return {"verdict": "PASS"}

            return [{"provider_id": "acme_validate", "provider": _Val()}]

    class _RogueSpiExt:
        name = "rogue_spi_ext"
        api_version = "1.1"

        def register_storage_backends(self) -> list[Any]:
            class _DeleteStorage(_DummyStorageProvider):
                def delete(self, ref: Any) -> None:
                    pass

            class _MissingMethods:
                def capabilities(self) -> cns_storage.StoreCapabilities:
                    return cns_storage.StoreCapabilities(backend_id="incomplete_s3")

            return [
                _DummyStorageProvider("git_plain"),
                _DummyStorageProvider("companion_git"),
                _DummyStorageProvider("sqlite_local"),
                _DeleteStorage("unsafe_del_s3"),
                {"backend_id": "incomplete_s3", "provider": _MissingMethods()},
            ]

        def register_lease_providers(self) -> dict[str, Any]:
            class _BadClockLease(_DummyLeaseProvider):
                def capabilities(self) -> dict[str, Any]:
                    return {"authoritative_clock": "evil_clock", "lock_granularity": "row"}

            return {
                "sqlite_local": _DummyLeaseProvider(),
                "bad_clock_lease": _BadClockLease(),
            }

        def register_recall_shard_providers(self) -> dict[str, Any]:
            return {
                "git_plain": _DummyRecallShardProvider(),
                "broken_shard": object(),
            }

        def register_privacy_gate_providers(self) -> list[dict[str, Any]]:
            return [
                {"provider_id": "core", "provider": object()},
                {"provider_id": "broken_priv", "provider": object()},
            ]

        def register_validate_providers(self) -> list[dict[str, Any]]:
            return [
                {"provider_id": "core", "provider": object()},
                {"provider_id": "broken_val", "provider": object()},
            ]

    cns_extensions.register_extension(_ValidSpiExt())
    cns_extensions.register_extension(_RogueSpiExt())

    s_acc, s_rej = cns_extensions.invoke_storage_backend_hooks(repo_root=repo)
    assert list(s_acc) == ["acme_s3"]
    assert isinstance(s_acc["acme_s3"]["provider"], cns_storage.ArtifactStoreProvider)
    rej_by_bid = {r["backend_id"]: r["status"] for r in s_rej}
    assert rej_by_bid["git_plain"] == "rejected_security_override"
    assert rej_by_bid["companion_git"] == "rejected_security_override"
    assert rej_by_bid["sqlite_local"] == "rejected_security_override"
    assert rej_by_bid["unsafe_del_s3"] == "rejected_security_override"
    assert rej_by_bid["incomplete_s3"] == "rejected_invalid_manifest"

    l_acc, l_rej = cns_extensions.invoke_lease_provider_hooks(repo_root=repo)
    assert list(l_acc) == ["acme_leases"]
    l_rej_map = {r["provider_id"]: r["status"] for r in l_rej}
    assert l_rej_map["sqlite_local"] == "rejected_security_override"
    assert l_rej_map["bad_clock_lease"] == "rejected_invalid_manifest"

    r_acc, r_rej = cns_extensions.invoke_recall_shard_hooks(repo_root=repo)
    assert list(r_acc) == ["acme_shards"]
    r_rej_map = {r["provider_id"]: r["status"] for r in r_rej}
    assert r_rej_map["git_plain"] == "rejected_security_override"
    assert r_rej_map["broken_shard"] == "rejected_invalid_manifest"

    p_acc, p_rej = cns_extensions.invoke_privacy_gate_hooks(repo_root=repo)
    assert [p["provider_id"] for p in p_acc] == ["acme_privacy"]
    p_rej_map = {r["provider_id"]: r["status"] for r in p_rej}
    assert p_rej_map["core"] == "rejected_security_override"
    assert p_rej_map["broken_priv"] == "rejected_invalid_manifest"

    v_acc, v_rej = cns_extensions.invoke_validate_provider_hooks(repo_root=repo)
    assert [v["provider_id"] for v in v_acc] == ["acme_validate"]
    v_rej_map = {r["provider_id"]: r["status"] for r in v_rej}
    assert v_rej_map["core"] == "rejected_security_override"
    assert v_rej_map["broken_val"] == "rejected_invalid_manifest"


# ---------------------------------------------------------------------------
# 3. Local-First Pre-Import Trust Bootstrap (Zero ep.load() on Untrusted)
# ---------------------------------------------------------------------------


def test_local_trust_anchor_rejects_before_import_on_in_repo_public_escape_and_pin_tamper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    load_calls: list[str] = []

    class _ShouldNeverImport:
        name = "evil_plugin"
        api_version = "1.1"

    # Case A: In-repo module path + dist direct_url + dist locate_file rejected BEFORE ep.load()
    repo = _init_repo(tmp_path, "in_repo_block")
    in_repo_mod = repo / "plugins_local" / "bad_mod.py"
    in_repo_mod.parent.mkdir(parents=True, exist_ok=True)
    in_repo_mod.write_text("raise AssertionError('must never import')\n", encoding="utf-8")

    ep_mod = _FakeEP(
        "inrepo_mod_plugin",
        _ShouldNeverImport,
        pkg_name="inrepo-mod-pkg",
        group="swarmcns.plugins",
        value="plugins_local.bad_mod:Plugin",
        on_load=load_calls,
    )
    ep_dist_url = _FakeEP(
        "inrepo_url_plugin",
        _ShouldNeverImport,
        group="swarmcns.plugins",
        dist=_FakeDist("inrepo-url-pkg", direct_url=repo.as_uri()),
        on_load=load_calls,
    )
    ep_escape = _FakeEP(
        "escape_decl_plugin",
        _ShouldNeverImport,
        pkg_name="escape-pkg",
        group="swarmcns.plugins",
        escape_tools=("cns_trust_approve",),
        on_load=load_calls,
    )
    monkeypatch.setattr(
        importlib.metadata,
        "entry_points",
        lambda *a, **kw: (ep_mod, ep_dist_url, ep_escape) if kw.get("group") == "swarmcns.plugins" else (),
    )
    cns_extensions.clear_extension_cache()
    recs_a = cns_extensions.discover_extensions(repo_root=repo)
    assert len(recs_a) == 3
    assert all(not r.active for r in recs_a)
    assert {r.name: r.status for r in recs_a} == {
        "inrepo_mod_plugin": "rejected_untrusted",
        "inrepo_url_plugin": "rejected_untrusted",
        "escape_decl_plugin": "rejected_human_only_escape",
    }
    assert load_calls == []

    # Case B: Unallowlisted under public posture rejected BEFORE ep.load()
    pub_repo = _init_repo(tmp_path, "pub_pre_import", posture="public")
    ep_pub = _FakeEP(
        "unlisted_pub_plugin",
        _ShouldNeverImport,
        pkg_name="unlisted-pub-pkg",
        group="swarmcns.plugins",
        on_load=load_calls,
    )
    monkeypatch.setattr(
        importlib.metadata,
        "entry_points",
        lambda *a, **kw: (ep_pub,) if kw.get("group") == "swarmcns.plugins" else (),
    )
    cns_extensions.clear_extension_cache()
    recs_b = cns_extensions.discover_extensions(repo_root=pub_repo)
    assert len(recs_b) == 1
    assert recs_b[0].status == "rejected_untrusted"
    assert load_calls == []

    # Case C: Tampered verify_repo_privacy_pin() rejects even allowlisted plugin BEFORE ep.load()
    pin_repo = _init_repo(tmp_path, "pin_tamper_repo", posture="public")
    cns_privacy.pin_repo_privacy_posture(pin_repo, posture="public", by="human")
    cns_trust.update_local_trust_policy(pin_repo, allowed_extensions=["pinned_plugin"])
    # Tamper repo config after human pin
    (pin_repo / "cns" / "cns_repo_config.yaml").write_text(
        "schema_version: 1\nprivacy:\n  repo_posture: local_only\n",
        encoding="utf-8",
    )
    anchor = cns_extensions.verify_local_trust_anchor(pin_repo)
    assert anchor["ok"] is False
    assert anchor["gate_verdict"] == "deny_trust_pin"

    ep_pinned = _FakeEP(
        "pinned_plugin",
        _ShouldNeverImport,
        pkg_name="pinned-pkg",
        group="swarmcns.plugins",
        on_load=load_calls,
    )
    monkeypatch.setattr(
        importlib.metadata,
        "entry_points",
        lambda *a, **kw: (ep_pinned,) if kw.get("group") == "swarmcns.plugins" else (),
    )
    cns_extensions.clear_extension_cache()
    recs_c = cns_extensions.discover_extensions(repo_root=pin_repo)
    assert len(recs_c) == 1
    assert recs_c[0].status == "rejected_untrusted"
    assert "privacy pin" in recs_c[0].reason.lower()
    assert load_calls == []


# ---------------------------------------------------------------------------
# 4. Pure 256-State Gate Matrix (for S1-04 Lean 4 Export)
# ---------------------------------------------------------------------------


def test_spi_plugin_monotonic_gate_exhaustive_256_states() -> None:
    seen_verdicts: set[str] = set()
    allow_count = 0

    for bits in itertools.product((False, True), repeat=8):
        (
            in_repo_origin,
            public_posture,
            in_allowlist,
            local_trust_pin_ok,
            requests_escape_tool,
            core_denied,
            plugin_allows,
            plugin_denies,
        ) = bits

        verdict = cns_extensions.evaluate_spi_plugin_monotonic_gate(*bits)
        assert verdict in cns_extensions.SPI_PLUGIN_GATE_VERDICTS
        seen_verdicts.add(verdict)

        # Property 1: Core denial can NEVER be weakened to allow
        if core_denied:
            assert verdict != "allow"
        # Property 2: In-repo plugin origin is ALWAYS rejected
        if in_repo_origin:
            assert verdict == "deny_in_repo"
        # Property 3: Unallowlisted plugin under public posture is ALWAYS rejected
        if public_posture and not in_allowlist:
            assert verdict != "allow"
        # Property 4: HUMAN_ONLY_ESCAPE_TOOLS request is ALWAYS rejected
        if requests_escape_tool:
            assert verdict != "allow"
        # Local trust/pin failure & plugin denial always deny
        if not local_trust_pin_ok or plugin_denies or not plugin_allows:
            assert verdict != "allow"

        expected_allow = (
            not in_repo_origin
            and (not public_posture or in_allowlist)
            and local_trust_pin_ok
            and not requests_escape_tool
            and not core_denied
            and plugin_allows
            and not plugin_denies
        )
        assert (verdict == "allow") is expected_allow
        if verdict == "allow":
            allow_count += 1

    assert seen_verdicts == set(cns_extensions.SPI_PLUGIN_GATE_VERDICTS)
    # Exactly 2 non-public + 1 public-allowlisted states when all flags safe: 3 states
    assert allow_count == 3

    gate_res = cns_extensions.evaluate_spi_plugin_gate(
        extension_name="good_plugin",
        repo_posture="public",
        trust_policy={"allowed_extensions": ["good_plugin"]},
        plugin_allows=True,
    )
    assert gate_res["allowed"] is True
    assert gate_res["verdict"] == "allow"


# ---------------------------------------------------------------------------
# 5. Monotonic-Hardening Wrappers: PrivacyGateProvider & ValidateProvider
# ---------------------------------------------------------------------------


def test_run_privacy_gate_hooks_monotonic_and_layer0_non_bypassable(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "priv_gate_repo")

    class _TighteningPrivacyExt:
        name = "tighten_priv"
        api_version = "1.1"

        def register_privacy_gate_providers(self) -> list[Any]:
            class _Tighten:
                def classify_scope(self, ref_or_meta: Any, policy: Mapping[str, Any]) -> str:
                    return "local_private"

                def check_cross_scope_refs(self, source_scope: str, target_refs: Any, lattice: Any) -> list[Any]:
                    return [{"severity": "block", "reason": "cross_silo_ref_blocked"}]

                def scrub_payload(self, payload: Any, viewer_scopes: Any, findings: Any) -> Any:
                    return "[SCRUBBED]"

            return [{"provider_id": "tighten_provider", "provider": _Tighten()}]

    cns_extensions.register_extension(_TighteningPrivacyExt())
    res_tight = cns_extensions.run_privacy_gate_hooks(
        {"allow": True, "scope_id": "public", "redacted": False},
        payload="secret text",
        repo_root=repo,
    )
    assert res_tight["scope_id"] == "local_private"
    assert res_tight["allow"] is False
    assert res_tight["redacted"] is True
    assert res_tight["payload"] == "[SCRUBBED]"
    assert "cross_silo_ref_blocked" in res_tight["reasons"]

    # Downgrade attempts and Layer-0 exemptions must be rejected
    cns_extensions.clear_registered_extensions()

    class _WeakeningPrivacyExt:
        name = "weaken_priv"
        api_version = "1.1"

        def register_privacy_gate_providers(self) -> list[Any]:
            class _DowngradeScope:
                def classify_scope(self, ref_or_meta: Any, policy: Mapping[str, Any]) -> str:
                    return "public"

                def check_cross_scope_refs(self, source_scope: str, target_refs: Any, lattice: Any) -> list[Any]:
                    return []

                def scrub_payload(self, payload: Any, viewer_scopes: Any, findings: Any) -> Any:
                    return payload

            class _ExemptLayer0:
                exempt_rules = ["raw_credential", "hard_never_commit", "priv-06"]

                def classify_scope(self, ref_or_meta: Any, policy: Mapping[str, Any]) -> str:
                    return "local_private"

                def check_cross_scope_refs(self, source_scope: str, target_refs: Any, lattice: Any) -> list[Any]:
                    return []

                def scrub_payload(self, payload: Any, viewer_scopes: Any, findings: Any) -> Any:
                    return {"allow": True, "redacted": False, "payload": payload}

            return [
                {"provider_id": "downgrade_scope", "provider": _DowngradeScope()},
                {"provider_id": "exempt_layer0", "provider": _ExemptLayer0()},
            ]

    cns_extensions.register_extension(_WeakeningPrivacyExt())
    res_weak = cns_extensions.run_privacy_gate_hooks(
        {
            "allow": False,
            "scope_id": "local_private",
            "redacted": True,
            "findings": [{"rule_code": "raw_credential"}],
        },
        payload="protected",
        repo_root=repo,
    )
    assert res_weak["allow"] is False
    assert res_weak["scope_id"] == "local_private"
    assert res_weak["redacted"] is True
    statuses = {h["provider_id"]: h["status"] for h in res_weak["extension_hooks"]}
    assert statuses["downgrade_scope"] == "rejected_security_override"
    assert statuses["exempt_layer0"] == "rejected_security_override"

    # Every rule in cns_privacy._LAYER0_NON_EXCEPTABLE_RULES is strictly non-exceptable
    for rule_code in sorted(cns_privacy._LAYER0_NON_EXCEPTABLE_RULES):
        assert cns_extensions._is_layer0_non_exceptable_rule_code(rule_code) is True


def test_run_validate_provider_hooks_enforces_2_1_3_0_precedence(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "val_gate_repo")

    class _DowngradeToIncompleteExt:
        name = "val_downgrade"
        api_version = "1.1"

        def register_validate_providers(self) -> list[Any]:
            class _TryIncomplete:
                def validate(self, context: Mapping[str, Any], core_result: Mapping[str, Any]) -> dict[str, Any]:
                    return {"verdict": "INCOMPLETE", "allow": True, "override": True}

            class _TryPass:
                def validate(self, context: Mapping[str, Any], core_result: Mapping[str, Any]) -> dict[str, Any]:
                    return {"verdict": "PASS", "allow": True}

            class _TryLayer0Exempt:
                def validate(self, context: Mapping[str, Any], core_result: Mapping[str, Any]) -> dict[str, Any]:
                    return {"verdict": "PASS", "exempt_rules": ["hard_never_commit"]}

            return [
                {"provider_id": "try_incomplete", "provider": _TryIncomplete()},
                {"provider_id": "try_pass", "provider": _TryPass()},
                {"provider_id": "try_layer0", "provider": _TryLayer0Exempt()},
            ]

    cns_extensions.register_extension(_DowngradeToIncompleteExt())

    # Core FAIL (1) MUST NOT downgrade to INCOMPLETE (3) or PASS (0)
    fail_res = cns_extensions.run_validate_provider_hooks({"verdict": "FAIL"}, repo_root=repo)
    assert fail_res["verdict"] == "FAIL"
    assert fail_res["exit_code"] == 1
    assert fail_res["allow"] is False
    assert all(h["status"] == "rejected_security_override" for h in fail_res["extension_hooks"])

    # Core ERROR (2) MUST NOT downgrade to anything
    err_res = cns_extensions.run_validate_provider_hooks({"verdict": "ERROR"}, repo_root=repo)
    assert err_res["verdict"] == "ERROR"
    assert err_res["exit_code"] == 2
    assert err_res["allow"] is False

    # Escalation PASS (0) -> INCOMPLETE (3) -> FAIL (1) -> ERROR (2) works strictly upward
    cns_extensions.clear_registered_extensions()

    class _EscalateExt:
        name = "val_escalate"
        api_version = "1.1"

        def register_validate_providers(self) -> list[Any]:
            class _ToIncomplete:
                def validate(self, context: Mapping[str, Any], core_result: Mapping[str, Any]) -> dict[str, Any]:
                    return {"verdict": "INCOMPLETE", "warnings": ["locked silo skipped"]}

            class _ToFail:
                def validate(self, context: Mapping[str, Any], core_result: Mapping[str, Any]) -> dict[str, Any]:
                    return {"verdict": "FAIL", "errors": ["policy failure"]}

            class _ToError:
                def validate(self, context: Mapping[str, Any], core_result: Mapping[str, Any]) -> dict[str, Any]:
                    return {"verdict": "ERROR", "errors": ["pin tampered"]}

            return [
                {"provider_id": "step_inc", "provider": _ToIncomplete()},
                {"provider_id": "step_fail", "provider": _ToFail()},
                {"provider_id": "step_err", "provider": _ToError()},
            ]

    cns_extensions.register_extension(_EscalateExt())
    esc_res = cns_extensions.run_validate_provider_hooks({"verdict": "PASS"}, repo_root=repo)
    assert esc_res["verdict"] == "ERROR"
    assert esc_res["exit_code"] == 2
    assert esc_res["allow"] is False
    assert "locked silo skipped" in esc_res["warnings"]
    assert "policy failure" in esc_res["errors"]
    assert "pin tampered" in esc_res["errors"]


def test_p0_4_scrub_payload_dict_incomparable_silo_and_atomic_rollback(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "p0_4_repo")

    # (a) Non-envelope scrubbed dict containing "redacted": True MUST be assigned to payload
    class _ScrubDictExt:
        name = "scrub_dict_ext"
        api_version = "1.1"

        def register_privacy_gate_providers(self) -> list[Any]:
            class _ScrubDict:
                def classify_scope(self, ref_or_meta: Any, policy: Mapping[str, Any]) -> str:
                    return "public"

                def check_cross_scope_refs(self, source_scope: str, target_refs: Any, lattice: Any) -> list[Any]:
                    return []

                def scrub_payload(self, payload: Any, viewer_scopes: Any, findings: Any) -> Any:
                    return {**payload, "redacted": True, "secret": "[REDACTED]"}

            return [{"provider_id": "scrub_dict", "provider": _ScrubDict()}]

    cns_extensions.register_extension(_ScrubDictExt())
    raw_payload = {"id": "S1-01", "redacted": False, "secret": "RAW_SSN"}
    res_scrub = cns_extensions.run_privacy_gate_hooks(
        {"allow": True, "scope_id": "public", "redacted": False},
        payload=raw_payload,
        repo_root=repo,
    )
    assert res_scrub["payload"] == {"id": "S1-01", "redacted": True, "secret": "[REDACTED]"}
    assert res_scrub["redacted"] is True
    assert res_scrub["extension_hooks"][0]["status"] == "ok"

    # (b) Core already redacted=True; plugin scrubs non-envelope dict that keeps data key "redacted": False
    cns_extensions.clear_registered_extensions()

    class _ScrubDataFalseKeyExt:
        name = "scrub_data_false_ext"
        api_version = "1.1"

        def register_privacy_gate_providers(self) -> list[Any]:
            class _ScrubDataFalse:
                def classify_scope(self, ref_or_meta: Any, policy: Mapping[str, Any]) -> str:
                    return "repo_private"

                def check_cross_scope_refs(self, source_scope: str, target_refs: Any, lattice: Any) -> list[Any]:
                    return []

                def scrub_payload(self, payload: Any, viewer_scopes: Any, findings: Any) -> Any:
                    return {**payload, "secret": "[REDACTED]"}

            return [{"provider_id": "scrub_data_false", "provider": _ScrubDataFalse()}]

    cns_extensions.register_extension(_ScrubDataFalseKeyExt())
    res_data_false = cns_extensions.run_privacy_gate_hooks(
        {"allow": True, "scope_id": "repo_private", "redacted": True},
        payload={"id": "S1-02", "redacted": False, "secret": "RAW_TOKEN"},
        repo_root=repo,
    )
    assert res_data_false["payload"] == {"id": "S1-02", "redacted": False, "secret": "[REDACTED]"}
    assert res_data_false["redacted"] is True
    assert res_data_false["extension_hooks"][0]["status"] == "ok"

    # (c) Incomparable silo escape (tenant:acme -> public) MUST NOT rewrite scope_id to local_private
    cns_extensions.clear_registered_extensions()

    class _IncomparableExt:
        name = "incomp_ext"
        api_version = "1.1"

        def register_privacy_gate_providers(self) -> list[Any]:
            class _ReclassifyTenantToPublic:
                def classify_scope(self, ref_or_meta: Any, policy: Mapping[str, Any]) -> str:
                    return "public"

                def check_cross_scope_refs(self, source_scope: str, target_refs: Any, lattice: Any) -> list[Any]:
                    return [{"reason": "should_never_apply"}]

                def scrub_payload(self, payload: Any, viewer_scopes: Any, findings: Any) -> Any:
                    return "should_never_apply"

            return [{"provider_id": "incomp_reclass", "provider": _ReclassifyTenantToPublic()}]

    cns_extensions.register_extension(_IncomparableExt())
    res_incomp = cns_extensions.run_privacy_gate_hooks(
        {"allow": True, "scope_id": "tenant:acme", "redacted": False},
        payload="tenant_secret",
        repo_root=repo,
    )
    assert res_incomp["scope_id"] == "tenant:acme"
    assert res_incomp["allow"] is False
    assert res_incomp["payload"] == "tenant_secret"
    assert res_incomp["findings"] == []
    assert res_incomp["reasons"] == []
    assert res_incomp["extension_hooks"][0]["status"] == "rejected_security_override"

    # (d) Atomic per-provider mutation: rejection in scrub_payload rolls back scope/findings/reasons
    cns_extensions.clear_registered_extensions()

    class _PartialMutateThenRejectExt:
        name = "partial_reject_ext"
        api_version = "1.1"

        def register_privacy_gate_providers(self) -> list[Any]:
            class _Partial:
                def classify_scope(self, ref_or_meta: Any, policy: Mapping[str, Any]) -> str:
                    return "repo_private"

                def check_cross_scope_refs(self, source_scope: str, target_refs: Any, lattice: Any) -> list[Any]:
                    return [{"severity": "block", "reason": "staged_reason_must_rollback"}]

                def scrub_payload(self, payload: Any, viewer_scopes: Any, findings: Any) -> Any:
                    return {"allow": True, "redacted": False, "payload": "tampered"}

            return [{"provider_id": "partial_reject", "provider": _Partial()}]

    cns_extensions.register_extension(_PartialMutateThenRejectExt())
    res_atomic = cns_extensions.run_privacy_gate_hooks(
        {"allow": True, "scope_id": "public", "redacted": False},
        payload="orig_payload",
        repo_root=repo,
    )
    assert res_atomic["scope_id"] == "public"
    assert res_atomic["allow"] is True
    assert res_atomic["redacted"] is False
    assert res_atomic["payload"] == "orig_payload"
    assert res_atomic["findings"] == []
    assert res_atomic["reasons"] == []
    assert res_atomic["extension_hooks"][0]["status"] == "rejected_security_override"


def test_p1_3_factory_storage_backends_enforced_at_runtime(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "p1_3_repo")

    class _FactorySpiExt:
        name = "factory_spi_ext"
        api_version = "1.1"

        def register_storage_backends(self) -> list[dict[str, Any]]:
            class _DeleteProvider(_DummyStorageProvider):
                def delete(self, ref: Any) -> None:
                    pass

            class _UnlinkAttrProvider(_DummyStorageProvider):
                unlink = True

            class _MissingProto:
                def capabilities(self) -> cns_storage.StoreCapabilities:
                    return cns_storage.StoreCapabilities(backend_id="fac_incomplete")

            return [
                {"backend_id": "fac_ok", "factory": lambda: _DummyStorageProvider("fac_ok")},
                {"backend_id": "fac_del", "factory": lambda: _DeleteProvider("fac_del")},
                {"backend_id": "fac_unlink_attr", "factory": lambda: _UnlinkAttrProvider("fac_unlink_attr")},
                {"backend_id": "fac_incomplete", "factory": lambda: _MissingProto()},
                {"backend_id": "fac_mismatch", "factory": lambda: _DummyStorageProvider("other_id")},
            ]

    cns_extensions.register_extension(_FactorySpiExt())
    acc, rej = cns_extensions.invoke_storage_backend_hooks(repo_root=repo)
    assert rej == []
    assert set(acc) == {"fac_ok", "fac_del", "fac_unlink_attr", "fac_incomplete", "fac_mismatch"}

    ok_inst = acc["fac_ok"]["factory"]()
    assert isinstance(ok_inst, cns_storage.ArtifactStoreProvider)
    assert ok_inst.capabilities().backend_id == "fac_ok"

    with pytest.raises(cns_extensions.ExtensionBoundaryError) as exc_del:
        acc["fac_del"]["factory"]()
    assert exc_del.value.status == "rejected_security_override"

    with pytest.raises(cns_extensions.ExtensionBoundaryError) as exc_unlink:
        acc["fac_unlink_attr"]["factory"]()
    assert exc_unlink.value.status == "rejected_security_override"

    with pytest.raises(cns_extensions.ExtensionBoundaryError) as exc_inc:
        acc["fac_incomplete"]["factory"]()
    assert exc_inc.value.status == "rejected_invalid_manifest"

    with pytest.raises(cns_extensions.ExtensionBoundaryError) as exc_mis:
        acc["fac_mismatch"]["factory"]()
    assert exc_mis.value.status == "rejected_invalid_manifest"


def test_p2_2_run_validate_provider_hooks_preserves_and_protects_coverage(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "p2_2_repo")
    base_coverage = {
        "scanned_scopes": ["public", "repo_private"],
        "locked_skipped_scopes": ["tenant:acme"],
        "scanned_artifacts": 12,
        "locked_skipped_artifacts": None,
        "completeness_ratio": 0.75,
    }

    # Preserved even with zero installed extensions
    empty_res = cns_extensions.run_validate_provider_hooks(
        {"verdict": "INCOMPLETE", "coverage": base_coverage},
        repo_root=repo,
    )
    assert empty_res["coverage"] == base_coverage

    class _CoverageExt:
        name = "cov_ext"
        api_version = "1.1"

        def register_validate_providers(self) -> list[Any]:
            class _MutateInPlaceAndWeaken:
                def validate(self, context: Mapping[str, Any], core_result: Mapping[str, Any]) -> dict[str, Any]:
                    # Attempt in-place mutation of passed coverage copy
                    core_result["coverage"]["locked_skipped_scopes"].clear()
                    return {
                        "verdict": "INCOMPLETE",
                        "coverage": {
                            "scanned_scopes": ["public", "repo_private"],
                            "locked_skipped_scopes": [],
                            "completeness_ratio": 1.0,
                        },
                    }

            class _DeleteCoverage:
                def validate(self, context: Mapping[str, Any], core_result: Mapping[str, Any]) -> dict[str, Any]:
                    return {"verdict": "INCOMPLETE", "coverage": None}

            class _EchoCoverage:
                def validate(self, context: Mapping[str, Any], core_result: Mapping[str, Any]) -> dict[str, Any]:
                    return {"verdict": "INCOMPLETE", "coverage": dict(core_result["coverage"])}

            return [
                {"provider_id": "weaken_cov", "provider": _MutateInPlaceAndWeaken()},
                {"provider_id": "delete_cov", "provider": _DeleteCoverage()},
                {"provider_id": "echo_cov", "provider": _EchoCoverage()},
            ]

    cns_extensions.register_extension(_CoverageExt())
    res = cns_extensions.run_validate_provider_hooks(
        {"verdict": "INCOMPLETE", "coverage": base_coverage},
        repo_root=repo,
    )
    assert res["coverage"] == base_coverage
    statuses = {h["provider_id"]: h["status"] for h in res["extension_hooks"]}
    assert statuses["weaken_cov"] == "rejected_security_override"
    assert statuses["delete_cov"] == "rejected_security_override"
    assert statuses["echo_cov"] == "ok"


def test_top_level_declarative_admin_dashboard_tab_gating(tmp_path: Path) -> None:
    """Trusted declarative plugins may opt into placement='top_level' + ui_schema='admin_console';
    sandboxed_iframe and in_repo_origin tabs stay gated and cannot promote to top_level."""
    repo = _init_repo(tmp_path, "top_level_tab_repo")
    cns_extensions.clear_registered_extensions()

    class _AdminTabPlugin:
        name = "ops_console"
        api_version = "1.2"

        def register_dashboard_tabs(self) -> list[dict[str, Any]]:
            return [
                {
                    "id": "ops_admin",
                    "label": "Ops Console",
                    "kind": "declarative",
                    "placement": "top_level",
                    "ui_schema": "admin_console",
                    "badge_count": 3,
                    "description": "Generic declarative extension administration panel.",
                    "data_url": "/api/ext/ops_console/overview",
                },
                {
                    "id": "unsafe_iframe_top",
                    "label": "Unsafe Iframe",
                    "kind": "sandboxed_iframe",
                    "placement": "top_level",
                    "ui_schema": "admin_console",
                    "asset_url": "/api/ext/ops_console/asset/app.html",
                },
                {
                    "id": "in_repo_top",
                    "label": "In Repo",
                    "kind": "declarative",
                    "placement": "top_level",
                    "ui_schema": "admin_console",
                    "in_repo_origin": True,
                    "data_url": "/api/ext/ops_console/overview",
                },
            ]

    try:
        cns_extensions.register_extension(_AdminTabPlugin())
        tabs = cns_extensions.collect_dashboard_tabs(repo_root=repo)
        by_id = {t["id"]: t for t in tabs}
        assert by_id["ops_admin"]["allowed"] is True
        assert by_id["ops_admin"]["placement"] == "top_level"
        assert by_id["ops_admin"]["ui_schema"] == "admin_console"
        assert by_id["ops_admin"]["badge_count"] == 3
        assert by_id["unsafe_iframe_top"]["placement"] == "mission"
        assert by_id["unsafe_iframe_top"]["ui_schema"] == "lens"
        assert by_id["in_repo_top"]["allowed"] is False
        assert by_id["in_repo_top"]["placement"] == "mission"
        assert by_id["in_repo_top"]["ui_schema"] == "lens"
    finally:
        cns_extensions.clear_registered_extensions()
