#!/usr/bin/env python3
"""Install or safely upgrade a standalone EOS framework copy.

Fresh install (default) refuses to overwrite any existing file.
``--upgrade`` updates EOS framework code, templates, and site assets atomically
while strictly preserving project-owned config (``cns_repo_config.yaml``,
``cns_local_streams.yaml``, ``ENV_PREFIX``), custom footers, and ``AGENTS.md``.

Optional modules (``modules/``) are opt-in: ``--with-module <name>`` installs the
module's rules and tools into ``eos/modules/<name>/`` and enables it in
``eos/cns_repo_config.yaml`` (``modules: [<name>]``); a plain ``--upgrade``
refreshes modules already installed and enables none.
"""
from __future__ import annotations

import argparse
import ast
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
import re
from pathlib import Path
import stat
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
_FRAMEWORK_DIR = str(ROOT / "framework")
if _FRAMEWORK_DIR not in sys.path:
    sys.path.insert(0, _FRAMEWORK_DIR)
from cns_version import CNS_VERSION  # noqa: E402


def _ast_load_str_tuple(rel_path: str, var_name: str) -> tuple[str, ...]:
    """Pure-stdlib AST fallback for reading single-source tuples without PyYAML."""
    tree = ast.parse((ROOT / rel_path).read_text(encoding="utf-8"))
    for node in tree.body:
        val = None
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == var_name for t in node.targets):
            val = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == var_name:
            val = node.value
        if val is None:
            continue
        if isinstance(val, ast.Call) and isinstance(val.func, ast.Name) and val.func.id in ("frozenset", "set", "tuple", "list") and val.args:
            val = val.args[0]
        if isinstance(val, (ast.Tuple, ast.List, ast.Set)):
            return tuple(e.value for e in val.elts if isinstance(e, ast.Constant) and isinstance(e.value, str))
    raise RuntimeError(f"Could not extract {var_name} from {rel_path}")


try:
    from cns_config import KNOWN_MODULES  # noqa: E402
except ImportError:
    KNOWN_MODULES = _ast_load_str_tuple("framework/cns_config.py", "KNOWN_MODULES")

try:
    from cns_trust import PRESERVED_UNHASHED_EOS_FILES, is_legacy_v1_shipped_rel  # noqa: E402
except ImportError:
    PRESERVED_UNHASHED_EOS_FILES = frozenset(_ast_load_str_tuple("framework/cns_trust.py", "PRESERVED_UNHASHED_EOS_FILES"))
    is_legacy_v1_shipped_rel = None  # type: ignore[assignment]

MANIFEST_FILENAME = "CNS_MANIFEST.json"
DEFAULT_UPSTREAM_REPO = "swarmcns/swarmcns"
LEDGER_STAGES = frozenset({"PAP", "CRM", "IDE", "WCH", "NOT"})
_PERSONAL_OPS_STAGES = frozenset({"OPS", "CRM", "OUT", "PER", "INB", "RDM", "MKT", "COM", "MOD", "EDT", "HRZ", "SRE"})
_PERSONAL_OPS_TAGS = frozenset({
    "ops", "crm", "personal", "standing", "ledger", "inbox", "outreach",
    "editorial", "community", "horizon", "moderation", "private", "founder",
})
_SCAN_SKIP_DIRS = frozenset({
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".cns-site",
    ".cns-board",
    ".cns-chat",
    ".cns-local",
    ".eos-site",
    ".eos-board",
    ".eos-chat",
    ".eos-local",
    "examples",
    "cns",
    "eos",
})

# Optional modules: name -> folder under modules/ (installed to cns/modules/<name>/). Opt-in only.
# Derived directly from cns_config.KNOWN_MODULES so registry stays single-source-of-truth.
MODULES = {name: f"modules/{name}" for name in KNOWN_MODULES}
MODULE_POINTERS = {
    "theory": "Theory and reasoning work (hypotheses, open questions, notes, proofs, refutations, supersession and "
              "support/refutation chains) follows `cns/modules/theory/THEORY_RULES.md` (SwarmCNS optional module `theory`).",
    "lean": "Large-scale Lean 4 proof swarm work follows `cns/modules/lean/LEAN_RULES.md` (SwarmCNS optional module `lean`).",
    "experiments": "Benchmark & AutoResearch experiment ratchets follow `cns/modules/experiments/EXPERIMENTS_RULES.md` (SwarmCNS optional module `experiments`).",
    "releases": "Release engineering & incident postmortems follow `cns/modules/releases/RELEASES_RULES.md` (SwarmCNS optional module `releases`).",
    "ops": "Structured CRM & outreach operations follow `cns/modules/ops/OPS_RULES.md` (SwarmCNS optional module `ops`).",
    "github_bridge": "GitHub Issues & PR Bridge workflows follow `cns/modules/github_bridge/GITHUB_BRIDGE_RULES.md` (SwarmCNS optional module `github_bridge`).",
    "trackers": "Selective Working-Set Tracker & CRM Bridge workflows follow `cns/modules/trackers/TRACKERS_RULES.md` (SwarmCNS optional module `trackers`).",
    "autopilot": "Opt-in local Autopilot dispatch, declarative runners & <= 5s watchdog follow `cns/modules/autopilot/AUTOPILOT_RULES.md` (SwarmCNS optional module `autopilot`).",
}

PRESERVED_ON_UPGRADE = PRESERVED_UNHASHED_EOS_FILES

_IGNORED_SOURCE_NAMES = frozenset({
    ".DS_Store",
    "Thumbs.db",
    "desktop.ini",
})

REQUIRED_PACKAGED_RUNTIME_ASSETS: tuple[str, ...] = (
    "epic.py",
    "cns_security.py",
    "cns_trust.py",
    "cns_board.py",
    "cns_config.py",
    "cns_device.py",
    "cns_sandbox.py",
    "cns_privacy.py",
    "cns_secret_patterns.py",
    "cns_publish_audit.py",
    "cns_diff.py",
    "cns_backlog.py",
    "cns_proof.py",
    "cns_clients.py",
    "cns_init.py",
    "cns_join.py",
    "cns_replay.py",
    "cns_worktree.py",
    "cns_rewind.py",
    "cns_finops.py",
    "cns_finops_parsers.py",
    "cns_top.py",
    "cns_recall.py",
    "cns_triggers.py",
    "cns_bakeoff.py",
    "cns_sim.py",
    "cns_autopilot_kernel.py",
    "cns_reflex.py",
    "cns_acp.py",
    "cns_skills.py",
    "cns_intake.py",
    "cns_factory.py",
    "cns_remote_transport.py",
    "cns_remote_leases.py",
    "cns_plan_gate.py",
    "cns_digest.py",
    "cns_deps.py",
    "cns_hygiene.py",
    "cns_bulk.py",
    "cns_gc.py",
    "cns_housekeep.py",
    "cns_routing.py",
    "cns_extensions.py",
    "cns_ambient.py",
    "cns_openapi.py",
    "cns_preflight.py",
    "cns_upstream.py",
    "cns_storage.py",
    "cns_storage_companion_git.py",
    "cns_storage_git.py",
    "cns_storage_governance.py",
    "cns_storage_leases.py",
    "cns_storage_relocate.py",
    "cns_storage_sqlite.py",
    "cns_recall_shards.py",
    "cns_source_resolve.py",
    "cns_worktree_race.py",
    "cns_merge_audit.py",
    "cns_dagr_export.py",
    "cns_hub.py",
    "cns_hub_client.py",
    "cns_board_digest.py",
    "cns_board_relay.py",
    "cns_cortex.py",
    "cns_cortex_sync.py",
    "cns_frontier.py",
    "cns_blind_review.py",
    "cns_action_policy.py",
    "cns_cred_gateway.py",
    "cns_lane_check.py",
    "cns_a2a.py",
    "cns_models.py",
    "cns_hyperscale_gates.py",
    "cns_merge_train.py",
    "cns_multipod.py",
    "cns_pods.py",
    "cns_path_trie.py",
    "cns_remote_lease_provider.py",
    "cns_scale.py",
    "cns_scale_advisor.py",
    "cns_deploy.py",
    "cns_deploy_spi.py",
    "cns_recap.py",
    "cns_decisions.py",
    "cns_tree_index.py",
    "cns_sim_scale.py",
    "cns_v19_gates.py",
    "cns_cross_repo.py",
    "cns_mandates.py",
    "cns_control_loops.py",
    "cns_methodologies.py",
    "cns_human_wait.py",
    "cns_mcp_http.py",
    "cns_card_lifecycle.py",
    "cns_email_cos.py",
    "cns_guard.py",
    "cns_rollback.py",
    "cns_service.py",
    "cns_chain.py",
    "cns_cloud.py",
    "cns_cloud_brief.py",
    "cns_followon.py",
    "cns_review.py",
    "cns_webhooks.py",
    "cns_hooks.py",
    "cns_inbound_hooks.py",
    "cns_selforg.py",
    "cns_session.py",
    "cns_attention.py",
    "cns_nav_registry.py",
    "cns_control.py",
    "cns_chat_store.py",
    "cns_llm_router.py",
    "cns_mcp.py",
    "cns_version.py",
    "cns_site.py",
    "cns_blueprints.py",
    "cns_community.py",
    "cns_orchestrator.py",
    "cns_rules_lint.py",
    "cns_adaptive.py",
    "cns_epic_split.py",
    "cns_replica.py",
    "cns_topology.py",
    "cns_replica_router.py",
    "cns_micro_swarm.py",
    "cns_sentinel.py",
    "cns_showcase.py",
    "cns_doctor.py",
    "cns_yaml_fallback.py",
    "audit_state.py",
    "claim_store.py",
    "knowledge.py",
    "paper_trail.py",
    "streams.py",
    "_atomic.py",
    "site_assets/index.html",
    "site_assets/app.js",
    "site_assets/cns-lens-widget.js",
    "site_assets/lens_lean.js",
    "site_assets/lens_exp_dialectic.js",
    "site_assets/styles.css",
    "site_assets/replay.html",
    "site_assets/i18n/",
    "cns_templates/blueprints/",
    "cns_templates/cards/",
    "cns_templates/personas/",
    "cns_templates/teams/",
    "cns_templates/workflows/",
    "cns_templates/mandates/",
    "cns_templates/constitution/",
    "cns_templates/cloud/",
)


def _is_ignored_source_file(source: Path) -> bool:
    return (
        "__pycache__" in source.parts
        or source.is_symlink()
        or source.suffix in (".pyc", ".pyo")
        or source.name in _IGNORED_SOURCE_NAMES
        or source.name.startswith("._")
    )


def _atomic_copy_bytes(dest: Path, data: bytes) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_raw = tempfile.mkstemp(prefix=".eos-install.", suffix=".tmp", dir=str(dest.parent))
    tmp = Path(tmp_raw)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        os.replace(tmp, dest)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _resolve_modules(modules) -> list[str]:
    names = []
    for name in modules or ():
        if name not in MODULES:
            raise ValueError(f"Unknown module {name!r}; available: {', '.join(sorted(MODULES))}")
        if not (ROOT / "modules" / name / "hooks.py").is_file():
            raise ValueError(f"Module {name!r} is registered in KNOWN_MODULES but not present in {ROOT / 'modules' / name}")
        if name not in names:
            names.append(name)
    return names


def _module_files(name: str):
    src = ROOT / 'modules' / name
    if not src.is_dir():
        return
    for source in sorted(src.rglob('*')):
        if _is_ignored_source_file(source) or not source.is_file():
            continue
        yield source.relative_to(src), source.read_bytes()


def _sync_modules(target: Path, modules) -> list[str]:
    """Install requested modules and refresh modules already in ``target/modules``; return changed paths."""
    names = _resolve_modules(modules)
    for name in MODULES:
        if name not in names and (target / 'modules' / name).is_dir():
            names.append(name)
    changed = []
    for name in names:
        for rel, data in _module_files(name):
            dest = target / 'modules' / name / rel
            if dest.is_symlink():
                raise FileExistsError(f'Refusing to write module file through symlink {dest}.')
            if dest.exists() and dest.read_bytes() == data:
                continue
            _atomic_copy_bytes(dest, data)
            changed.append(f'modules/{name}/{rel.as_posix()}')
    return changed


def _import_yaml_safe():
    try:
        import yaml
        return yaml
    except ModuleNotFoundError:
        import cns_yaml_fallback as yaml  # type: ignore[no-redef]

        sys.modules.setdefault("yaml", yaml)
        return yaml


def enable_module_in_config(config: Path, name: str) -> bool:
    """Add ``name`` to the top-level ``modules:`` list of a repo config; True if the file changed.

    Only the ``modules`` line is added or rewritten; every other line is kept byte for byte.
    """
    yaml = _import_yaml_safe()
    text = config.read_text(encoding='utf-8')
    data = yaml.safe_load(text) or {}
    current = data.get('modules')
    if isinstance(current, dict):
        current = [k for k, v in current.items() if v]
    current = list(current or [])
    if name in current:
        return False
    lines = text.split('\n')
    idx = next((i for i, l in enumerate(lines) if re.match(r'^modules\s*:', l)), None)
    new_line = 'modules: [' + ', '.join(current + [name]) + ']'
    if idx is None:
        if lines and lines[-1] == '':
            lines.insert(len(lines) - 1, new_line)
        else:
            lines.append(new_line)
    else:
        end = idx + 1
        while end < len(lines) and re.match(r'^(\s+|-\s)', lines[end]):
            end += 1
        lines[idx:end] = [new_line]
    _atomic_copy_bytes(config, '\n'.join(lines).encode('utf-8'))
    return True


def install_starter_epic(destination):
    """Scaffold a lightweight 4-card onboarding epic (``specs/EPIC_000_CNS``) and ``specs/CNS_HOME.md``."""
    destination = Path(destination).expanduser().resolve()
    specs_dir = destination / 'specs'
    starter_dir = specs_dir / 'EPIC_000_CNS'
    if starter_dir.exists() or starter_dir.is_symlink():
        raise FileExistsError(f'Refusing to overwrite existing starter epic {starter_dir}.')

    framework_dir = str(ROOT / 'framework')
    if framework_dir not in sys.path:
        sys.path.insert(0, framework_dir)
    import epic as epic_mod

    specs_dir.mkdir(parents=True, exist_ok=True)
    epic_mod.init_epic(
        starter_dir,
        'EPIC_000_CNS',
        'SwarmCNS Setup & Onboarding',
        light=False,
        scope='Four lightweight setup cards to configure SwarmCNS, wire agent rules, launch the dashboard, and start your first epic.',
    )
    ep = epic_mod.load_epic(starter_dir)
    epic_mod.new_card(
        ep,
        'S1-01',
        'Configure cns/cns_repo_config.yaml',
        'S1',
        depends_on=[],
        decisions=[],
        spec=[],
        evidence=['cns/cns_repo_config.yaml'],
        scope='Set repo_id, approval_authority, push_policy, and optional streams (plus gitignored cns/cns_local_streams.yaml for private streams).',
        status='todo',
        tags=['cns', 'onboarding', 'setup'],
    )
    epic_mod.set_card_priority(ep, 'S1-01', 1, note='Start here')
    epic_mod.new_card(
        ep,
        'S1-02',
        'Wire cns/CNS_AGENT_RULES.md into project agent instructions',
        'S1',
        depends_on=['S1-01'],
        decisions=[],
        spec=[],
        evidence=['cns/CNS_AGENT_RULES.md', 'AGENTS.cns.example.md'],
        scope='Localize Section 1 placeholders into AGENTS.md, CLAUDE.md, or .cursor/rules/cns.mdc so agents rehydrate from SwarmCNS files instead of chat memory.',
        status='todo',
        tags=['cns', 'onboarding', 'rules'],
    )
    epic_mod.set_card_priority(ep, 'S1-02', 2, note='Second step')
    epic_mod.new_card(
        ep,
        'S2-01',
        'Launch the local SwarmCNS Dashboard & optional chat model settings',
        'S2',
        depends_on=['S1-02'],
        decisions=[],
        spec=[],
        evidence=['cns/epic.py'],
        scope='Run `python3 cns/epic.py site serve --writable --port 8765`, inspect Kanban/DAG/Knowledge Graph, and optionally pick a local (Ollama/LM Studio) or cloud (OpenRouter/OpenAI/Anthropic/Gemini) chat model in Settings.',
        status='todo',
        tags=['cns', 'onboarding', 'dashboard'],
    )
    epic_mod.new_card(
        ep,
        'S2-02',
        'Initialize your first project epic & close onboarding',
        'S2',
        depends_on=['S2-01'],
        decisions=[],
        spec=[],
        evidence=['specs/CNS_HOME.md'],
        scope='Create specs/EPIC_001_<XXX> via `cns/epic.py init`, link it in specs/CNS_HOME.md, and run `cns/epic.py checkpoint`.',
        status='todo',
        tags=['cns', 'onboarding'],
    )
    epic_mod.render_epic(ep)

    home_path = specs_dir / 'CNS_HOME.md'
    if not home_path.exists():
        home_path.write_text(
            '# SwarmCNS Home\n\n'
            'Short entrypoint for humans and AI agents. Rehydrate from here and the active epic\'s `_cns/STATE.md`.\n\n'
            '## Active Epic\n\n'
            '- **Epic:** `specs/EPIC_000_CNS` — SwarmCNS Setup & Onboarding\n'
            '- **Next authorized action:** Complete `S1-01` → `S2-02`, then create your first real project epic.\n'
            '- **Dashboard:** `python3 cns/epic.py site serve --writable --port 8765`\n'
            '- **Gitignore reminder:** Keep `.cns-site/`, `.cns-chat/`, `.cns-board/`, `.cns-local/`, and `cns/cns_local_streams.yaml` in `.gitignore`.\n',
            encoding='utf-8',
        )
    return starter_dir


def _is_excluded_from_manifest(rel_posix: str) -> bool:
    parts = Path(rel_posix).parts
    if "__pycache__" in parts:
        return True
    if rel_posix == MANIFEST_FILENAME or rel_posix in PRESERVED_ON_UPGRADE:
        return True
    if parts and parts[0] == "footers":
        return True
    return False


def _shipped_rel_paths(target: Path) -> list[str]:
    """Return sorted relative POSIX paths of shipped EOS files present in ``target``."""
    candidates: set[str] = set()
    for source in (ROOT / "framework").rglob("*"):
        if _is_ignored_source_file(source) or not source.is_file():
            continue
        rel_posix = source.relative_to(ROOT / "framework").as_posix()
        if not _is_excluded_from_manifest(rel_posix):
            candidates.add(rel_posix)
    for extra in ("CNS_AGENT_RULES.md", "EPIC_DEVELOPMENT_DISCIPLINE.md"):
        if not _is_excluded_from_manifest(extra):
            candidates.add(extra)
    for name in MODULES:
        if (target / "modules" / name).is_dir():
            for rel, _data in _module_files(name):
                rel_posix = f"modules/{name}/{rel.as_posix()}"
                if not _is_excluded_from_manifest(rel_posix):
                    candidates.add(rel_posix)
    out: list[str] = []
    for rel_posix in sorted(candidates):
        dest = target / rel_posix
        if dest.is_file() and not dest.is_symlink():
            out.append(rel_posix)
    return out


def _write_manifest(target: Path) -> Path:
    """Atomically write ``<target>/CNS_MANIFEST.json`` recording SHA-256 digests of shipped files."""
    file_sha256: dict[str, str] = {}
    for rel_posix in _shipped_rel_paths(target):
        data = (target / rel_posix).read_bytes()
        file_sha256[rel_posix] = hashlib.sha256(data).hexdigest()
    payload = {
        "schema_version": 1,
        "cns_version": CNS_VERSION,
        "installed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "upstream_repo": DEFAULT_UPSTREAM_REPO,
        "file_sha256": file_sha256,
    }
    manifest_path = target / MANIFEST_FILENAME
    _atomic_copy_bytes(manifest_path, (json.dumps(payload, indent=2) + "\n").encode("utf-8"))
    return manifest_path


def _detect_installed_version(target: Path) -> str:
    """Detect the currently installed SwarmCNS/EOS version in ``target`` before upgrading."""
    for manifest_name in (MANIFEST_FILENAME, "EOS_MANIFEST.json"):
        manifest_path = target / manifest_name
        if manifest_path.is_file():
            try:
                data = json.loads(manifest_path.read_text(encoding="utf-8"))
                ver = str(data.get("cns_version") or data.get("eos_version") or "").strip()
                if ver:
                    return ver
            except (OSError, json.JSONDecodeError):
                pass
    for ver_name in ("cns_version.py", "eos_version.py"):
        ver_py = target / ver_name
        if ver_py.is_file():
            try:
                m = re.search(
                    r'(?:CNS_VERSION|EOS_VERSION)\s*=\s*["\']([^"\']+)["\']',
                    ver_py.read_text(encoding="utf-8", errors="replace"),
                )
                if m:
                    return m.group(1).strip()
            except OSError:
                pass
    for kb_name in ("CNS_ASSISTANT_KNOWLEDGE.md", "EOS_ASSISTANT_KNOWLEDGE.md"):
        kb = target / kb_name
        if kb.is_file():
            try:
                m = re.search(
                    r"\*\*(?:SwarmCNS|EOS) Version:\*\*\s*`([^`]+)`",
                    kb.read_text(encoding="utf-8", errors="replace"),
                )
                if m:
                    return m.group(1).strip()
            except OSError:
                pass
    return "pre-manifest"


def _check_manifest_or_git_drift(
    destination: Path,
    target: Path,
    *,
    migrate_legacy: bool = False,
) -> dict:
    """Refuse upgrade if shipped files under ``target`` were locally customized.

    Distinguishes valid pre-manifest installs (``eos/epic.py`` + ``eos/cns_repo_config.yaml``
    with no ``CNS_MANIFEST.json``) from tampered manifest installs: clean multi-version
    pre-manifest upgrades (where subsequent commits bumped ``cns_version.py`` /
    ``CNS_ASSISTANT_KNOWLEDGE.md`` / ``CNS_AGENT_RULES.md`` with no uncommitted edits) and
    explicit ``--migrate-legacy`` migrate cleanly while still blocking uncommitted edits and
    active ``in_progress`` work cards.
    """
    manifest_path = target / MANIFEST_FILENAME
    if not manifest_path.exists() and (target / "EOS_MANIFEST.json").exists():
        manifest_path = target / "EOS_MANIFEST.json"
    if manifest_path.exists():
        if manifest_path.is_symlink():
            raise ValueError(f"Refusing --upgrade: {manifest_path} is a symlink.")
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(
                f"Cannot read {manifest_path}: {exc}. Pass --force to overwrite and regenerate {MANIFEST_FILENAME}."
            ) from exc
        file_sha256 = manifest.get("file_sha256") if isinstance(manifest, dict) else None
        if not isinstance(file_sha256, dict):
            raise ValueError(
                f"Invalid {manifest_path} (missing 'file_sha256' mapping). Pass --force to overwrite and regenerate."
            )
        drifted: list[str] = []
        for rel_posix, expected_sha in sorted(file_sha256.items()):
            if not isinstance(rel_posix, str) or _is_excluded_from_manifest(rel_posix):
                continue
            cand = target / rel_posix
            if cand.is_symlink() or not cand.is_file():
                drifted.append(f"{rel_posix} (missing)")
                continue
            actual_sha = hashlib.sha256(cand.read_bytes()).hexdigest()
            if actual_sha != expected_sha:
                drifted.append(rel_posix)
        if drifted:
            raise ValueError(
                f"Refusing --upgrade: locally customized EOS file(s) differ from {manifest_path.name}:\n"
                + "\n".join(f"  - {target.name}/{p}" for p in drifted)
                + "\nKeep fork customizations in separate modules, or pass --force to overwrite."
            )
        return {"legacy_pre_manifest": False}

    is_valid_legacy_install = (target / "epic.py").is_file() and (
        (target / "cns_repo_config.yaml").is_file() or (target / "eos_repo_config.yaml").is_file()
    )

    # Pre-v0.7 install without CNS_MANIFEST.json: check git history for local edits to shipped eos/*.py files.
    try:
        top = subprocess.run(
            ["git", "-C", str(destination), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return {"legacy_pre_manifest": is_valid_legacy_install}
    if top.returncode != 0 or not top.stdout.strip():
        return {"legacy_pre_manifest": is_valid_legacy_install}
    git_root = Path(top.stdout.strip()).resolve()
    try:
        cns_rel = target.resolve().relative_to(git_root).as_posix()
    except ValueError:
        return {"legacy_pre_manifest": is_valid_legacy_install}

    try:
        head_check = subprocess.run(
            ["git", "-C", str(git_root), "log", "-n", "1", "--format=%H", "--", cns_rel],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return {"legacy_pre_manifest": is_valid_legacy_install}
    if head_check.returncode != 0 or not head_check.stdout.strip():
        return {"legacy_pre_manifest": is_valid_legacy_install}

    log_proc = subprocess.run(
        ["git", "-C", str(git_root), "log", "-n", "25", "--format=COMMIT:%H", "--name-only", "--", cns_rel],
        capture_output=True,
        text=True,
        check=False,
    )
    commits_touching_py: list[str] = []
    commit_files_in_eos: dict[str, set[str]] = {}
    touched_py_files: set[str] = set()
    cur_commit: str | None = None
    cur_has_py = False
    prefix = cns_rel.rstrip("/") + "/"
    for line in log_proc.stdout.splitlines():
        if line.startswith("COMMIT:"):
            if cur_commit and cur_has_py:
                commits_touching_py.append(cur_commit)
            cur_commit = line[len("COMMIT:"):].strip()
            cur_has_py = False
            commit_files_in_eos.setdefault(cur_commit, set())
            continue
        path_str = line.strip()
        if not path_str or not path_str.startswith(prefix):
            continue
        rel_in_eos = path_str[len(prefix):]
        if cur_commit:
            commit_files_in_eos.setdefault(cur_commit, set()).add(rel_in_eos)
        if _is_excluded_from_manifest(rel_in_eos) or not rel_in_eos.endswith(".py"):
            continue
        cur_has_py = True
        touched_py_files.add(path_str)
    if cur_commit and cur_has_py:
        commits_touching_py.append(cur_commit)

    diff_proc = subprocess.run(
        ["git", "-C", str(git_root), "diff", "--name-only", "HEAD", "--", cns_rel],
        capture_output=True,
        text=True,
        check=False,
    )
    dirty_py: list[str] = []
    if diff_proc.returncode == 0:
        for line in diff_proc.stdout.splitlines():
            path_str = line.strip()
            if not path_str.startswith(prefix):
                continue
            rel_in_eos = path_str[len(prefix):]
            if not _is_excluded_from_manifest(rel_in_eos) and rel_in_eos.endswith(".py"):
                dirty_py.append(path_str)

    if dirty_py:
        raise ValueError(
            "Refusing --upgrade: CNS_MANIFEST.json is absent and working tree has uncommitted edits to shipped eos/*.py files:\n"
            + "\n".join(f"  - {p}" for p in sorted(set(dirty_py)))
            + "\nCommit or revert those edits, or pass --force to overwrite and seed CNS_MANIFEST.json."
        )

    if len(commits_touching_py) > 1:
        subsequent_commits = commits_touching_py[:-1]
        looks_like_clean_upgrades = is_valid_legacy_install and all(
            bool(
                commit_files_in_eos.get(sha, set())
                & {
                    "cns_version.py",
                    "CNS_ASSISTANT_KNOWLEDGE.md",
                    "CNS_AGENT_RULES.md",
                    "eos_version.py",
                    "EOS_ASSISTANT_KNOWLEDGE.md",
                    "EOS_AGENT_RULES.md",
                }
            )
            for sha in subsequent_commits
        )
        if not looks_like_clean_upgrades and not migrate_legacy:
            modified_list = sorted(touched_py_files)
            raise ValueError(
                "Refusing --upgrade: legacy pre-manifest EOS install (no CNS_MANIFEST.json) has multiple commits touching shipped eos/*.py files:\n"
                + "\n".join(f"  - {p}" for p in modified_list)
                + "\nIf these were prior EOS upgrades (not custom fork patches), pass --migrate-legacy to upgrade cleanly and seed CNS_MANIFEST.json (still protects active in_progress cards), or pass --force to overwrite local fork customizations."
            )
    return {"legacy_pre_manifest": is_valid_legacy_install}


def _parse_front_matter_meta(card_path: Path) -> dict:
    try:
        text = card_path.read_text(encoding="utf-8")
    except OSError:
        return {}
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return {}
    end_idx = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end_idx is None:
        return {}
    fm_lines = lines[1:end_idx]
    try:
        yaml = _import_yaml_safe()
        loaded = yaml.safe_load("\n".join(fm_lines))
        return loaded if isinstance(loaded, dict) else {}
    except Exception:
        pass
    out: dict = {}
    for raw in fm_lines:
        if not raw or raw[0].isspace() or raw.lstrip().startswith("#") or ":" not in raw:
            continue
        k, v = raw.split(":", 1)
        out[k.strip()] = v.strip().strip("'\"")
    return out


def _normalize_agent_claim(raw: object) -> str | None:
    """Return stripped agent/session identifier, or None when empty/null/unassigned."""
    if raw is None:
        return None
    s = str(raw).strip()
    if not s or s.lower() in ("null", "none", "~", "(unassigned)", "unassigned"):
        return None
    return s


def _is_personal_or_ops_card(card_path: Path, meta: dict, stage: str, epic_name: str, repo_root: Path) -> bool:
    """Return True when a card belongs to personal/ops/standing streams rather than active code epics."""
    if stage in _PERSONAL_OPS_STAGES:
        return True
    stream = str(meta.get("stream") or "").strip().lower()
    if stream in _PERSONAL_OPS_TAGS:
        return True
    raw_tags = meta.get("tags")
    if isinstance(raw_tags, (list, tuple, set)):
        norm_tags = {str(t).strip().lower() for t in raw_tags if t is not None}
    elif isinstance(raw_tags, str):
        norm_tags = {t.strip().lower() for t in raw_tags.strip("[]").split(",") if t.strip()}
    else:
        norm_tags = set()
    if norm_tags & _PERSONAL_OPS_TAGS:
        return True
    try:
        rel_posix = card_path.resolve().relative_to(repo_root.resolve()).as_posix()
    except ValueError:
        rel_posix = card_path.as_posix()
    if rel_posix.startswith(("internal/private/", ".cns-local/", ".eos-local/")):
        return True
    epic_upper = epic_name.upper()
    if re.search(r"_(?:OPS|CRM|PER|INB|OUT|COM|MOD|EDT|HRZ|SRE)(?:_|$)", epic_upper):
        return True
    return False


def _classify_in_progress_cards(
    destination: Path,
) -> tuple[list[tuple[str, str, str]], list[tuple[str, str, str]]]:
    """Classify non-ledger ``in_progress`` cards into ``(active_claimed, unassigned_ops)``.

    - ``active_claimed``: ``[(epic_name, card_id, agent_or_session), ...]`` — cards with an
      explicit ``agent`` or ``claimed_session_id`` claim that genuinely block ``--upgrade``.
    - ``unassigned_ops``: ``[(epic_name, card_id, kind_label), ...]`` — unassigned cards
      (``agent: null`` and no ``claimed_session_id``), labeled ``"personal/ops"`` or
      ``"unassigned"``, which do NOT trigger false-alarm active-agent upgrade refusals.
    """
    active_claimed: list[tuple[str, str, str]] = []
    unassigned_ops: list[tuple[str, str, str]] = []
    root = destination.resolve()
    for dirpath, dirnames, _ in os.walk(root, followlinks=False):
        cur = Path(dirpath)
        found_meta = False
        for meta_name in ("_cns", "_eos"):
            if (cur / meta_name / "EPIC.md").is_file() and (cur / meta_name / "work").is_dir():
                found_meta = True
                for card_path in sorted((cur / meta_name / "work").glob("*.md")):
                    meta = _parse_front_matter_meta(card_path)
                    if not meta:
                        continue
                    status = str(meta.get("status") or "").strip().lower()
                    if status != "in_progress":
                        continue
                    card_id = str(meta.get("id") or card_path.stem).strip()
                    stage = str(meta.get("stage") or "").strip().upper()
                    if not stage and "-" in card_id:
                        stage = card_id.split("-", 1)[0].upper()
                    if stage in LEDGER_STAGES:
                        continue
                    claimed_agent = _normalize_agent_claim(meta.get("agent"))
                    claimed_sess = _normalize_agent_claim(meta.get("claimed_session_id"))
                    is_ops = _is_personal_or_ops_card(card_path, meta, stage, cur.name, root)
                    if claimed_agent is not None:
                        active_claimed.append((cur.name, card_id, claimed_agent))
                    elif is_ops:
                        unassigned_ops.append((cur.name, card_id, "personal/ops"))
                    elif claimed_sess is not None:
                        active_claimed.append((cur.name, card_id, f"session:{claimed_sess[:12]}"))
                    else:
                        unassigned_ops.append((cur.name, card_id, "unassigned"))
                break
        if found_meta:
            dirnames[:] = [d for d in dirnames if d not in _SCAN_SKIP_DIRS and d not in ("_cns", "_eos")]
            continue
        dirnames[:] = [d for d in dirnames if d not in _SCAN_SKIP_DIRS]
    return active_claimed, unassigned_ops


def _find_active_in_progress_cards(destination: Path) -> list[tuple[str, str, str]]:
    """Return ``[(epic_name, card_id, agent), ...]`` for genuinely active agent-claimed ``in_progress`` cards."""
    active_claimed, _unassigned = _classify_in_progress_cards(destination)
    return active_claimed


def _ast_load_str_constant(rel_path: str, var_name: str) -> str:
    """Pure-stdlib AST fallback for reading a single-source string constant without PyYAML."""
    tree = ast.parse((ROOT / rel_path).read_text(encoding="utf-8"))
    for node in tree.body:
        val = None
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == var_name for t in node.targets):
            val = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == var_name:
            val = node.value
        if isinstance(val, ast.Constant) and isinstance(val.value, str):
            return val.value
    raise RuntimeError(f"Could not extract string constant {var_name} from {rel_path}")


def _claude_agents_shadow_warning(destination: Path) -> str | None:
    """Return a C-01 warning when ``destination`` has ``CLAUDE.md`` alongside ``AGENTS.md`` without ``@AGENTS.md``."""
    try:
        dest = destination.resolve()
        agents_path = dest / "AGENTS.md"
        if not agents_path.is_file() or agents_path.is_symlink():
            return None
        claude_path = None
        claude_label = "CLAUDE.md"
        for cand_path, cand_label in (
            (dest / "CLAUDE.md", "CLAUDE.md"),
            (dest / ".claude" / "CLAUDE.md", ".claude/CLAUDE.md"),
        ):
            if cand_path.is_file() and not cand_path.is_symlink():
                claude_path = cand_path
                claude_label = cand_label
                break
        if claude_path is None:
            return None
        text = claude_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    in_fence = False
    for raw in text.splitlines():
        s = raw.lstrip()
        if s.startswith("```") or s.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if re.search(r"(?:^|\s)@(?:\./)?AGENTS\.md\b", raw):
            return None
    return (
        f"WARNING: {claude_label} exists alongside AGENTS.md without '@AGENTS.md'. "
        "Claude Code shadows repository AGENTS.md when '@AGENTS.md' is missing; "
        f"add '@AGENTS.md' on line 1 of {claude_label} so shared rules load cleanly."
    )


def _refresh_vendored_rule_blocks(destination: Path, *, runtime_rel: str = "cns") -> list[str]:
    """Refresh valid managed ``<!-- cns:start..end -->`` blocks in ``destination`` to the vendored snippet."""
    import cns_clients  # noqa: PLC0415

    try:
        from cns_init import CNS_INIT_RULE_BLOCK_BODY_VENDORED as vendored_body  # noqa: PLC0415
    except ImportError:
        vendored_body = _ast_load_str_constant("framework/cns_init.py", "CNS_INIT_RULE_BLOCK_BODY_VENDORED")

    block_body = vendored_body.strip("\n")
    if runtime_rel == "eos":
        block_body = (
            block_body
            .replace("cns/epic.py", "eos/epic.py")
            .replace("cns/CNS_AGENT_RULES.md", "eos/CNS_AGENT_RULES.md")
        )

    rule_candidates = (
        "AGENTS.md",
        "CLAUDE.md",
        "GEMINI.md",
        ".cursor/rules/cns.mdc",
        ".cursor/rules/eos.mdc",
        ".clinerules",
        ".roo/rules/cns.md",
        ".roo/rules/eos.md",
        "opencode.md",
        ".windsurfrules",
        ".rules",
        ".goosehints",
    )
    dest_res = destination.resolve()
    refreshed: list[str] = []
    for rel in rule_candidates:
        if rel.startswith((".cns/rules/", ".eos/rules/")):
            continue
        cur = destination
        has_sym = False
        for part in Path(rel).parts:
            cur = cur / part
            if cur.is_symlink():
                has_sym = True
                break
        if has_sym or not cur.is_file():
            continue
        try:
            if not cur.resolve().is_relative_to(dest_res):
                continue
            raw = cur.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if cns_clients.inspect_marker_state(raw) != "valid":
            continue
        updated = cns_clients.apply_marker_rule(raw, block_body)
        if updated != raw:
            _atomic_copy_bytes(cur, updated.encode("utf-8"))
            refreshed.append(rel)
    return refreshed


def _is_thin_repo(destination: Path) -> bool:
    """Return True when ``destination`` has a declarative Thin-Repo config without vendored ``epic.py``."""
    has_vendored = (destination / "cns" / "epic.py").is_file() or (destination / "eos" / "epic.py").is_file()
    for rel in (
        ("cns", "cns_repo_config.yaml"),
        ("eos", "cns_repo_config.yaml"),
        ("eos", "eos_repo_config.yaml"),
    ):
        cand = destination.joinpath(*rel)
        if cand.is_file() and not cand.is_symlink():
            try:
                raw = cand.read_text(encoding="utf-8", errors="replace")
            except OSError:
                raw = ""
            if re.search(r"^\s*runtime\s*:\s*['\"]?(cli|thin)['\"]?\s*(?:#.*)?$", raw, re.MULTILINE | re.IGNORECASE):
                return True
            if re.search(r"^\s*runtime\s*:\s*['\"]?(vendored|vendor)['\"]?\s*(?:#.*)?$", raw, re.MULTILINE | re.IGNORECASE):
                return False
            if has_vendored:
                return False
            if rel[0] == "eos":
                return False
            if re.search(r"^\s*tool_path\s*:\s*['\"]?[^\n#]*epic\.py['\"]?\s*(?:#.*)?$", raw, re.MULTILINE | re.IGNORECASE):
                return False
            return True
    return False


def install(destination, *, with_starter: bool = False, modules=(), vendor: bool = False):
    modules = _resolve_modules(modules)
    destination = Path(destination).expanduser().resolve()
    target = destination / 'cns'
    guide = destination / 'AGENTS.cns.example.md'
    thin_to_vendor = bool(vendor and _is_thin_repo(destination) and not (target / 'epic.py').is_file() and not (destination / 'eos' / 'epic.py').is_file())
    if thin_to_vendor:
        if target.is_symlink():
            raise FileExistsError(f'Refusing to overwrite symlink {target}; inspect and merge deliberately.')
        if guide.is_symlink():
            raise FileExistsError(f'Refusing to overwrite symlink {guide}; inspect and merge deliberately.')
    else:
        for p in (target, guide):
            if p.exists() or p.is_symlink():
                raise FileExistsError(f'Refusing to overwrite {p}; inspect and merge deliberately.')
    if with_starter:
        starter_dir = destination / 'specs' / 'EPIC_000_CNS'
        if starter_dir.exists() or starter_dir.is_symlink():
            raise FileExistsError(f'Refusing to overwrite {starter_dir}; inspect before installing starter epic.')
    destination.mkdir(parents=True, exist_ok=True)
    if thin_to_vendor:
        target.mkdir(parents=True, exist_ok=True)
    else:
        target.mkdir()  # exclusive ownership: fails if another installer created it
    for source in sorted((ROOT / 'framework').rglob('*')):
        if _is_ignored_source_file(source):
            continue
        relative = source.relative_to(ROOT / 'framework')
        rel_posix = relative.as_posix()
        dest = target / relative
        if source.is_dir():
            dest.mkdir(parents=True, exist_ok=True)
        elif source.is_file():
            if thin_to_vendor and rel_posix in PRESERVED_ON_UPGRADE and dest.exists():
                continue
            with dest.open('xb') as output:
                output.write(source.read_bytes())
    config = target / 'cns_repo_config.yaml'
    if thin_to_vendor and config.is_file():
        cfg_txt = config.read_text(encoding='utf-8')
        cfg_txt = re.sub(
            r'^(\s*runtime\s*:\s*)[\'"]?(?:cli|thin)[\'"]?([ \t]*(?:#[^\r\n]*)?)$',
            r'\1vendored\2',
            cfg_txt,
            flags=re.MULTILINE | re.IGNORECASE,
        )
        cfg_txt = re.sub(
            r'^(\s*tool_path\s*:\s*)[\'"]?(?:cns|swarmcns|~/\.cns/bin/cns|~/\.eos/bin/eos)[\'"]?([ \t]*(?:#[^\r\n]*)?)$',
            r'\1cns/epic.py\2',
            cfg_txt,
            flags=re.MULTILINE,
        )
        config.write_text(cfg_txt, encoding='utf-8')
        _refresh_vendored_rule_blocks(destination, runtime_rel=target.name)
    elif not thin_to_vendor:
        config.write_text(config.read_text().replace('tool_path: framework/epic.py', 'tool_path: cns/epic.py'))
    rules_dest = target / 'CNS_AGENT_RULES.md'
    if not (thin_to_vendor and rules_dest.exists()):
        with rules_dest.open('xb') as output:
            output.write((ROOT / 'instructions/CNS_AGENT_RULES.md').read_bytes())
    disc_src = ROOT / 'instructions/EPIC_DEVELOPMENT_DISCIPLINE.md'
    if disc_src.is_file() and not (thin_to_vendor and (target / 'EPIC_DEVELOPMENT_DISCIPLINE.md').exists()):
        with (target / 'EPIC_DEVELOPMENT_DISCIPLINE.md').open('xb') as output:
            output.write(disc_src.read_bytes())
    guide_bytes = (ROOT / 'instructions/AGENTS.example.md').read_bytes().replace(b'framework/', b'cns/')
    for name in modules:
        guide_bytes = guide_bytes.rstrip(b'\n') + b'\n\n' + MODULE_POINTERS[name].encode('utf-8') + b'\n'
    if not (thin_to_vendor and guide.exists()):
        with guide.open('xb') as output:
            output.write(guide_bytes)
    for name in modules:
        for rel, data in _module_files(name):
            dest = target / 'modules' / name / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open('xb') as output:
                output.write(data)
        enable_module_in_config(config, name)
    if with_starter:
        install_starter_epic(destination)
    _write_manifest(target)
    return target


def _collect_old_manifest_paths(target: Path) -> set[str]:
    """Read file paths listed in pre-existing ``EOS_MANIFEST.json`` / ``CNS_MANIFEST.json``."""
    paths: set[str] = set()
    for name in ("EOS_MANIFEST.json", MANIFEST_FILENAME):
        cand = target / name
        if not cand.is_file() or cand.is_symlink():
            continue
        try:
            data = json.loads(cand.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        fmap = data.get("file_sha256") if isinstance(data, dict) else None
        if isinstance(fmap, dict):
            for rel in fmap:
                if isinstance(rel, str) and rel.strip():
                    paths.add(rel.strip().replace("\\", "/").lstrip("./"))
    return paths


def _is_legacy_shipped_fallback(rel_posix: str, *, include_manifest: bool = False) -> bool:
    if is_legacy_v1_shipped_rel is not None:
        return is_legacy_v1_shipped_rel(rel_posix, include_manifest=include_manifest)
    norm = rel_posix.replace("\\", "/").lstrip("./")
    if include_manifest and norm in ("EOS_MANIFEST.json", "EOS_MANIFEST.json.sig"):
        return True
    if norm in ("EOS_AGENT_RULES.md", "EOS_ASSISTANT_KNOWLEDGE.md", "EOS_DEVELOPMENT_DISCIPLINE.md", "site_assets/eos-widget.js"):
        return True
    if norm.startswith("eos_templates/"):
        return True
    return bool(re.fullmatch(r"eos_[a-z0-9_]+\.py", norm))


def _prune_legacy_shipped_files(
    target: Path,
    old_manifest_paths: set[str],
    current_shipped: set[str],
) -> list[str]:
    """Safely prune obsolete v1.x shipped framework files inside ``target`` while preserving user configs."""
    target_res = target.resolve()
    preserved_configs = (PRESERVED_ON_UPGRADE - {"EOS_MANIFEST.json", "EOS_MANIFEST.json.sig"}) | {"cns_hooks.yaml"}
    pruned: list[str] = []
    for cand in sorted(target.rglob("*")):
        if "__pycache__" in cand.parts or cand.is_symlink() or not cand.is_file():
            continue
        try:
            if not cand.resolve().is_relative_to(target_res):
                continue
        except OSError:
            continue
        rel_posix = cand.relative_to(target).as_posix()
        if rel_posix in current_shipped:
            continue
        if rel_posix == MANIFEST_FILENAME or rel_posix == "CNS_MANIFEST.json.sig":
            continue
        if rel_posix in preserved_configs or rel_posix.startswith("footers/"):
            continue
        is_legacy_manifest = rel_posix in ("EOS_MANIFEST.json", "EOS_MANIFEST.json.sig")
        is_known_legacy = _is_legacy_shipped_fallback(rel_posix, include_manifest=True)
        if not (is_legacy_manifest or is_known_legacy or rel_posix in old_manifest_paths):
            continue
        try:
            cand.unlink()
            pruned.append(rel_posix)
        except OSError:
            pass

    legacy_tpl_dir = target / "eos_templates"
    if legacy_tpl_dir.is_dir() and not legacy_tpl_dir.is_symlink():
        for dirpath, _dirnames, _filenames in os.walk(legacy_tpl_dir, topdown=False, followlinks=False):
            d = Path(dirpath)
            if d.is_symlink():
                continue
            try:
                if d.resolve().is_relative_to(target_res) and not any(d.iterdir()):
                    d.rmdir()
            except OSError:
                pass
    return sorted(pruned)


def upgrade(
    destination,
    *,
    refresh_guide: bool = False,
    include_discipline: bool = True,
    modules=(),
    force: bool = False,
    migrate_legacy: bool = False,
    prune_legacy: bool = True,
    refresh_rule_blocks: bool = True,
):
    """Upgrade an existing ``<destination>/eos`` copy without touching project config or AGENTS.md.

    Refuses loudly unless ``force=True`` if shipped files were locally customized (detected via
    ``CNS_MANIFEST.json`` or pre-manifest git history) or if any non-ledger work card is
    actively ``in_progress``. Valid pre-manifest installs without custom edits (or with
    ``migrate_legacy=True``) migrate cleanly and seed ``CNS_MANIFEST.json``.

    ``modules`` installs and enables optional modules (the only case in which the ``modules:`` line of
    ``cns_repo_config.yaml`` is added or rewritten); modules already in ``eos/modules/`` are refreshed either way.
    """
    modules = _resolve_modules(modules)
    destination = Path(destination).expanduser().resolve()
    if _is_thin_repo(destination):
        raise ValueError(
            f"Refusing --upgrade on Thin Repo {destination} (runtime: cli, no vendored epic.py). "
            "Upgrade the CLI with `pip install -U swarmcns` (or `python3 scripts/install_global.py --upgrade`), "
            "or opt in to vendoring with `python3 scripts/install.py --destination "
            f"{destination} --vendor`."
        )
    if (destination / 'cns' / 'epic.py').is_file() or (
        (destination / 'cns').is_dir() and not (destination / 'eos' / 'epic.py').is_file()
    ):
        target = destination / 'cns'
    else:
        target = destination / 'eos'
    if not target.is_dir() or target.is_symlink():
        raise FileNotFoundError(f'Cannot upgrade: {destination / "cns"} does not exist. Run without --upgrade for a fresh install.')

    from_version = _detect_installed_version(target)
    old_manifest_paths = _collect_old_manifest_paths(target)
    drift_info = {"legacy_pre_manifest": not ((target / MANIFEST_FILENAME).exists() or (target / "EOS_MANIFEST.json").exists())}
    unassigned_in_progress: list[tuple[str, str, str]] = []
    if not force:
        drift_info = _check_manifest_or_git_drift(destination, target, migrate_legacy=migrate_legacy)
        active_cards, unassigned_in_progress = _classify_in_progress_cards(destination)
        if active_cards:
            details = "\n".join(f"  - {epic_name}/{cid} (agent: {agent})" for epic_name, cid, agent in active_cards)
            raise ValueError(
                "Refusing --upgrade while non-ledger work card(s) are actively in_progress:\n"
                + details
                + f"\nWait for active agents to release, run `python3 {target.name}/epic.py reclaim` for abandoned locks, or pass --force."
            )

    updated: list[str] = []
    preserved: list[str] = []

    for source in sorted((ROOT / 'framework').rglob('*')):
        if _is_ignored_source_file(source):
            continue
        relative = source.relative_to(ROOT / 'framework')
        rel_posix = relative.as_posix()
        dest = target / relative
        if source.is_dir():
            dest.mkdir(parents=True, exist_ok=True)
            continue
        if rel_posix in PRESERVED_ON_UPGRADE and dest.exists():
            preserved.append(rel_posix)
            continue
        if rel_posix == 'cns_hooks.yaml' and dest.exists():
            preserved.append(rel_posix)
            continue
        if rel_posix == 'cns_repo_config.yaml' and (target / 'eos_repo_config.yaml').exists():
            if 'eos_repo_config.yaml' not in preserved:
                preserved.append('eos_repo_config.yaml')
            continue
        if rel_posix == 'cns_local_streams.yaml' and (target / 'eos_local_streams.yaml').exists():
            if 'eos_local_streams.yaml' not in preserved:
                preserved.append('eos_local_streams.yaml')
            continue
        # Preserve custom footers; only seed missing footers or update portable.md if unchanged?
        # Keep existing project footers intact when present unless it's not there yet.
        if relative.parts and relative.parts[0] == 'footers' and dest.exists():
            preserved.append(rel_posix)
            continue
        data = source.read_bytes()
        if dest.exists() and dest.read_bytes() == data:
            continue
        _atomic_copy_bytes(dest, data)
        updated.append(rel_posix)

    rules_src = ROOT / 'instructions/CNS_AGENT_RULES.md'
    if rules_src.is_file():
        rules_dest = target / 'CNS_AGENT_RULES.md'
        rules_data = rules_src.read_bytes()
        if not rules_dest.exists() or rules_dest.read_bytes() != rules_data:
            _atomic_copy_bytes(rules_dest, rules_data)
            updated.append('CNS_AGENT_RULES.md')

    # Install/update optional passive EPIC_DEVELOPMENT_DISCIPLINE.md by default on --upgrade
    # (0 always-on context cost; explicit precedence header ensures repo/global rules always win).
    disc_src = ROOT / 'instructions/EPIC_DEVELOPMENT_DISCIPLINE.md'
    disc_dest = target / 'EPIC_DEVELOPMENT_DISCIPLINE.md'
    if disc_src.is_file() and include_discipline:
        disc_data = disc_src.read_bytes()
        if not disc_dest.exists() or disc_dest.read_bytes() != disc_data:
            _atomic_copy_bytes(disc_dest, disc_data)
            updated.append('EPIC_DEVELOPMENT_DISCIPLINE.md')

    updated.extend(_sync_modules(target, modules))
    for name in modules:
        cfg_file = target / 'cns_repo_config.yaml'
        if not cfg_file.is_file() and (target / 'eos_repo_config.yaml').is_file():
            cfg_file = target / 'eos_repo_config.yaml'
        if enable_module_in_config(cfg_file, name):
            updated.append(f'{cfg_file.name} (modules: +{name})')

    for rel_preserved in sorted(PRESERVED_ON_UPGRADE):
        if (target / rel_preserved).exists() and rel_preserved not in preserved:
            preserved.append(rel_preserved)
    if (target / 'cns_hooks.yaml').exists() and 'cns_hooks.yaml' not in preserved:
        preserved.append('cns_hooks.yaml')

    if refresh_guide:
        target_name = target.name
        guide_name = 'AGENTS.eos.example.md' if (target_name == 'eos' and (destination / 'AGENTS.eos.example.md').exists()) else 'AGENTS.cns.example.md'
        guide = destination / guide_name
        guide_data = (ROOT / 'instructions/AGENTS.example.md').read_bytes().replace(b'framework/', f'{target_name}/'.encode('utf-8'))
        for name in MODULES:
            if (target / 'modules' / name).is_dir():
                guide_data = guide_data.rstrip(b'\n') + b'\n\n' + MODULE_POINTERS[name].encode('utf-8') + b'\n'
        _atomic_copy_bytes(guide, guide_data)
        updated.append(guide_name)

    pruned: list[str] = []
    if prune_legacy:
        current_shipped = set(_shipped_rel_paths(target))
        pruned = _prune_legacy_shipped_files(target, old_manifest_paths, current_shipped)

    manifest_path = _write_manifest(target)

    refreshed_rules: list[str] = []
    if refresh_rule_blocks:
        try:
            import cns_doctor  # noqa: PLC0415

            refreshed_rules = cns_doctor.refresh_managed_rule_blocks(destination)
        except Exception:
            refreshed_rules = []

    # Record user-owned modular .cns/rules/*.md files as preserved (never overwritten or deleted).
    preserved_rules: list[str] = []
    dot_cns = destination / '.cns'
    dot_cns_rules = dot_cns / 'rules'
    if dot_cns_rules.is_dir() and not dot_cns.is_symlink() and not dot_cns_rules.is_symlink():
        dest_res = destination.resolve()
        for rp in sorted(dot_cns_rules.rglob('*.md')):
            if rp.is_symlink() or not rp.is_file():
                continue
            try:
                if rp.resolve().is_relative_to(dest_res):
                    preserved_rules.append(rp.relative_to(destination).as_posix())
            except OSError:
                continue

    return {
        'target': target,
        'from_version': from_version,
        'to_version': CNS_VERSION,
        'legacy_migration': bool(drift_info.get('legacy_pre_manifest')),
        'updated': updated,
        'pruned': pruned,
        'refreshed_rules': refreshed_rules,
        'preserved': preserved,
        'preserved_rules': preserved_rules,
        'unassigned_in_progress': unassigned_in_progress,
        'warnings': ([w] if (w := _claude_agents_shadow_warning(destination)) else []),
        'manifest': manifest_path,
    }


_COMMIT_SHA_RE = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")
_ARCHIVE_TOP_DIRS: tuple[str, ...] = ("framework", "instructions", "modules")


def _validate_git_ref_syntax(ref: str) -> str:
    """Validate a git ref string to block option injection and control characters."""
    if not isinstance(ref, str) or not ref or ref != ref.strip():
        raise ValueError(f"Invalid git ref {ref!r}: must be a non-empty string without leading/trailing whitespace.")
    if ref.startswith("-"):
        raise ValueError(f"Invalid git ref {ref!r}: must not start with '-'.")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in ref):
        raise ValueError(f"Invalid git ref {ref!r}: contains whitespace or control characters.")
    return ref


def resolve_install_ref(ref: str | None, released: bool, *, cns_version: str | None = None) -> str | None:
    """Resolve ``--ref`` / ``--released`` CLI options into a validated git ref string (or ``None``)."""
    if ref is not None and released:
        raise ValueError("Cannot combine --ref and --released; pass only one.")
    if released:
        ver = (cns_version if cns_version is not None else CNS_VERSION).strip()
        if not ver:
            raise ValueError("Cannot resolve --released: CNS_VERSION is empty.")
        return _validate_git_ref_syntax(f"refs/tags/v{ver}")
    if ref is not None:
        return _validate_git_ref_syntax(ref)
    return None


def _resolve_git_commit(repo_root: Path, ref: str) -> str:
    """Resolve ``ref`` to an exact commit SHA in ``repo_root``, failing closed if unknown or non-commit."""
    safe_ref = _validate_git_ref_syntax(ref)
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "--verify", f"{safe_ref}^{{commit}}"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        raise ValueError(f"git is required to install from --ref {safe_ref!r}: {exc}") from exc
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise ValueError(f"Cannot resolve git ref {safe_ref!r} in {repo_root}: {err or 'unknown ref'}")
    commit_sha = proc.stdout.strip()
    if not _COMMIT_SHA_RE.fullmatch(commit_sha):
        raise ValueError(f"Unexpected commit hash {commit_sha!r} returned for git ref {safe_ref!r}.")
    return commit_sha


def _safe_extract_tar(archive_path: Path, dest_dir: Path) -> None:
    """Extract regular files and directories from a tar archive, rejecting links and path traversal."""
    dest_res = dest_dir.resolve()
    with tarfile.open(archive_path, mode="r:") as tf:
        for member in tf.getmembers():
            raw_name = member.name
            if member.issym() or member.islnk():
                raise ValueError(f"Refusing git archive entry {raw_name!r}: symlinks and hardlinks are forbidden.")
            if not (member.isfile() or member.isdir()):
                raise ValueError(f"Refusing git archive entry {raw_name!r}: unsupported file type.")
            if "\x00" in raw_name or "\\" in raw_name or raw_name.startswith("/") or re.match(r"^[A-Za-z]:", raw_name):
                raise ValueError(f"Refusing git archive entry {raw_name!r}: unsafe path.")
            parts: list[str] = []
            for part in raw_name.split("/"):
                if part in ("", "."):
                    continue
                if part == "..":
                    raise ValueError(f"Refusing git archive entry {raw_name!r}: path traversal detected.")
                parts.append(part)
            if not parts:
                continue
            target = dest_res.joinpath(*parts)
            if target.is_symlink() or not target.resolve().is_relative_to(dest_res):
                raise ValueError(f"Refusing git archive entry {raw_name!r}: escapes extraction root.")
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.parent.is_symlink() or not target.parent.resolve().is_relative_to(dest_res):
                raise ValueError(f"Refusing git archive entry {raw_name!r}: parent escapes extraction root.")
            stream = tf.extractfile(member)
            if stream is None:
                raise ValueError(f"Refusing git archive entry {raw_name!r}: unreadable file stream.")
            mode = 0o755 if (member.mode & 0o111) else 0o644
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(str(target), flags, mode)
            with os.fdopen(fd, "wb") as out_fh:
                while True:
                    chunk = stream.read(65536)
                    if not chunk:
                        break
                    out_fh.write(chunk)
            try:
                os.chmod(target, stat.S_IMODE(mode))
            except OSError:
                pass


@contextmanager
def git_ref_snapshot(repo_root: Path, ref: str):
    """Archive ``ref`` from ``repo_root`` via ``git archive`` into a safe temporary directory."""
    commit_sha = _resolve_git_commit(repo_root, ref)
    try:
        ls_proc = subprocess.run(
            ["git", "-C", str(repo_root), "ls-tree", "-d", "--name-only", commit_sha],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        raise ValueError(f"git is required to inspect ref {ref!r}: {exc}") from exc
    if ls_proc.returncode != 0:
        err = (ls_proc.stderr or ls_proc.stdout or "").strip()
        raise ValueError(f"Cannot inspect git ref {ref!r} ({commit_sha[:12]}): {err}")
    available_dirs = {line.strip() for line in ls_proc.stdout.splitlines() if line.strip()}
    selected_dirs = [d for d in _ARCHIVE_TOP_DIRS if d in available_dirs]
    if "framework" not in selected_dirs:
        raise ValueError(f"Git ref {ref!r} ({commit_sha[:12]}) does not contain a framework/ directory.")

    with tempfile.TemporaryDirectory(prefix="cns-install-ref-") as tmp_raw:
        tmp_dir = Path(tmp_raw)
        archive_path = tmp_dir / "snapshot.tar"
        snap_dir = tmp_dir / "src"
        snap_dir.mkdir(parents=True, exist_ok=True)
        with archive_path.open("wb") as arc_fh:
            try:
                arc_proc = subprocess.run(
                    ["git", "-C", str(repo_root), "archive", "--format=tar", commit_sha, "--", *selected_dirs],
                    stdout=arc_fh,
                    stderr=subprocess.PIPE,
                    check=False,
                )
            except OSError as exc:
                raise ValueError(f"git archive failed for ref {ref!r}: {exc}") from exc
        if arc_proc.returncode != 0:
            err = arc_proc.stderr.decode("utf-8", errors="replace").strip()
            raise ValueError(f"git archive failed for ref {ref!r} ({commit_sha[:12]}): {err}")
        _safe_extract_tar(archive_path, snap_dir)
        ver_file = snap_dir / "framework" / "cns_version.py"
        eos_ver_file = snap_dir / "framework" / "eos_version.py"
        if not ver_file.is_file() and not eos_ver_file.is_file():
            raise ValueError(
                f"Git ref {ref!r} ({commit_sha[:12]}) is missing framework/cns_version.py (and legacy eos_version.py)."
            )
        yield snap_dir, commit_sha


def _read_version_from_root(source_root: Path) -> str:
    """Read ``CNS_VERSION`` (or legacy ``EOS_VERSION``) from ``source_root`` via pure AST parsing."""
    for rel_path, var_name in (
        ("framework/cns_version.py", "CNS_VERSION"),
        ("framework/cns_version.py", "EOS_VERSION"),
        ("framework/eos_version.py", "EOS_VERSION"),
    ):
        cand = source_root / rel_path
        if not cand.is_file():
            continue
        tree = ast.parse(cand.read_text(encoding="utf-8"))
        for node in tree.body:
            val = None
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == var_name for t in node.targets):
                val = node.value
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == var_name:
                val = node.value
            if isinstance(val, ast.Constant) and isinstance(val.value, str) and val.value.strip():
                return val.value.strip()
    raise ValueError(f"Could not read CNS_VERSION from {source_root / 'framework'}.")


def _ast_load_str_tuple_from_root(source_root: Path, rel_path: str, var_name: str) -> tuple[str, ...]:
    """Pure-stdlib AST loader scoped to an explicit ``source_root``."""
    tree = ast.parse((source_root / rel_path).read_text(encoding="utf-8"))
    for node in tree.body:
        val = None
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == var_name for t in node.targets):
            val = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == var_name:
            val = node.value
        if val is None:
            continue
        if isinstance(val, ast.Call) and isinstance(val.func, ast.Name) and val.func.id in ("frozenset", "set", "tuple", "list") and val.args:
            val = val.args[0]
        if isinstance(val, (ast.Tuple, ast.List, ast.Set)):
            return tuple(e.value for e in val.elts if isinstance(e, ast.Constant) and isinstance(e.value, str))
    raise RuntimeError(f"Could not extract {var_name} from {source_root / rel_path}")


@contextmanager
def _use_source_root(snapshot_root: Path):
    """Temporarily point installer module globals and ``sys.path`` at ``snapshot_root``."""
    global ROOT, CNS_VERSION, KNOWN_MODULES, MODULES, PRESERVED_ON_UPGRADE
    old_root = ROOT
    old_version = CNS_VERSION
    old_known = KNOWN_MODULES
    old_modules = MODULES
    old_preserved = PRESERVED_ON_UPGRADE
    old_sys_path = sys.path[:]
    try:
        ROOT = snapshot_root
        CNS_VERSION = _read_version_from_root(snapshot_root)
        cfg_file = snapshot_root / "framework" / "cns_config.py"
        if cfg_file.is_file():
            try:
                KNOWN_MODULES = _ast_load_str_tuple_from_root(snapshot_root, "framework/cns_config.py", "KNOWN_MODULES")
                MODULES = {name: f"modules/{name}" for name in KNOWN_MODULES}
            except RuntimeError:
                pass
        trust_file = snapshot_root / "framework" / "cns_trust.py"
        if trust_file.is_file():
            try:
                PRESERVED_ON_UPGRADE = frozenset(
                    _ast_load_str_tuple_from_root(snapshot_root, "framework/cns_trust.py", "PRESERVED_UNHASHED_EOS_FILES")
                )
            except RuntimeError:
                pass
        snap_fw = str(snapshot_root / "framework")
        if snap_fw in sys.path:
            sys.path.remove(snap_fw)
        sys.path.insert(0, snap_fw)
        yield CNS_VERSION
    finally:
        ROOT = old_root
        CNS_VERSION = old_version
        KNOWN_MODULES = old_known
        MODULES = old_modules
        PRESERVED_ON_UPGRADE = old_preserved
        sys.path[:] = old_sys_path


def detect_unreleased_checkout_drift(repo_root: Path, cns_version: str) -> str | None:
    """Return a stderr warning if ``repo_root`` has unreleased commits or dirty runtime files vs ``v<cns_version>``."""
    tag_name = f"v{cns_version.strip()}"
    if not cns_version.strip():
        return None
    try:
        head_proc = subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "--verify", "HEAD^{commit}"],
            capture_output=True,
            text=True,
            check=False,
        )
        if head_proc.returncode != 0:
            return None
        tag_proc = subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "--verify", f"refs/tags/{tag_name}^{{commit}}"],
            capture_output=True,
            text=True,
            check=False,
        )
        if tag_proc.returncode != 0:
            return None
        status_proc = subprocess.run(
            ["git", "-C", str(repo_root), "status", "--porcelain", "--", "framework", "modules"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None

    head_sha = head_proc.stdout.strip()
    tag_sha = tag_proc.stdout.strip()
    is_ahead = head_sha != tag_sha
    dirty_lines = [
        line for line in status_proc.stdout.splitlines()
        if line.strip() and "__pycache__" not in line and not line.rstrip().endswith((".pyc", ".pyo"))
    ]
    has_dirty = status_proc.returncode == 0 and bool(dirty_lines)
    if not is_ahead and not has_dirty:
        return None

    reasons: list[str] = []
    if is_ahead:
        reasons.append(f"git HEAD ({head_sha[:12]}) differs from release tag {tag_name} ({tag_sha[:12]})")
    if has_dirty:
        reasons.append("working tree has uncommitted changes under framework/ or modules/")
    detail = " and ".join(reasons)
    return (
        f"WARNING: Installing from unreleased working tree: {detail}. "
        f"Installed files may trigger cns doctor DOC-04 hash drift against OFFICIAL_MANIFEST.json for {tag_name}. "
        f"Pass --released or --ref {tag_name} to install the exact tagged release."
    )


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--destination', type=Path, required=True)
    ref_group = p.add_mutually_exclusive_group()
    ref_group.add_argument('--ref', default=None, metavar='GIT_REF',
                           help='install/upgrade from an exact git tag or commit via git archive (fail-closed if invalid)')
    ref_group.add_argument('--released', action='store_true',
                           help='shorthand for --ref refs/tags/v<CNS_VERSION> so installed hashes match OFFICIAL_MANIFEST.json')
    p.add_argument('--with-starter', action='store_true', help='on fresh install, also scaffold a 4-card onboarding epic at specs/EPIC_000_CNS and specs/CNS_HOME.md')
    p.add_argument('--vendor', action='store_true', help='opt in to vendoring the framework runtime (including upgrading a Thin Repo to vendored mode)')
    p.add_argument('--upgrade', action='store_true', help='atomically upgrade existing <destination>/cns (or legacy eos) while preserving project config and AGENTS.md')
    p.add_argument('--migrate-legacy', dest='migrate_legacy', action='store_true', help='with --upgrade, migrate a valid pre-manifest install cleanly while still protecting active in_progress cards and tampered manifests')
    p.add_argument('--fix-gitignore', dest='fix_gitignore', action='store_true', help='with --upgrade, append missing SwarmCNS local artifact patterns to <destination>/.gitignore')
    p.add_argument('--no-ingest', dest='no_ingest', action='store_true', help='with --upgrade, skip automatic repo-scoped FinOps usage telemetry ingestion')
    p.add_argument('--no-prune-legacy', dest='no_prune_legacy', action='store_true', help='with --upgrade, skip pruning obsolete v1.x shipped framework files inside cns/ (or legacy eos/)')
    p.add_argument('--force', action='store_true', help='with --upgrade, proceed even if shipped files were locally modified or non-ledger cards are in_progress')
    p.add_argument('--refresh-guide', action='store_true', help='with --upgrade, also update AGENTS.cns.example.md (never touches AGENTS.md)')
    p.add_argument('--with-discipline', action='store_true', help='deprecated no-op (EPIC_DEVELOPMENT_DISCIPLINE.md is now installed/updated by default on --upgrade)')
    p.add_argument('--skip-discipline', action='store_true', help='with --upgrade, do not install or update cns/EPIC_DEVELOPMENT_DISCIPLINE.md')
    p.add_argument('--with-module', action='append', default=[], metavar='NAME',
                   help=f"install and enable an optional module (repeatable; available: {', '.join(sorted(MODULES))}). "
                        "Only for repos that need it: `theory` is for repos doing theoretical reasoning, not code-only repos")
    args = p.parse_args()

    def _execute_cli(source_label: str | None = None) -> None:
        if args.upgrade:
            res = upgrade(
                args.destination,
                refresh_guide=args.refresh_guide,
                include_discipline=not args.skip_discipline,
                modules=args.with_module,
                force=args.force,
                migrate_legacy=args.migrate_legacy,
                prune_legacy=not args.no_prune_legacy,
            )
            for n in _resolve_modules(args.with_module):
                print(f"Module {n} installed and enabled. Add this line to the repo's agent instructions "
                      f"(AGENTS.md / CLAUDE.md / .cursor/rules):\n  {MODULE_POINTERS[n]}")
            leg_tag = " [legacy pre-manifest migration -> seeded CNS_MANIFEST.json]" if res.get('legacy_migration') else ""
            src_tag = f" [source: {source_label}]" if source_label else ""
            pruned_list = res.get('pruned') or []
            pruned_tag = f", {len(pruned_list)} legacy pruned" if pruned_list else ""
            refreshed_list = res.get('refreshed_rules') or []
            rules_tag = f", {len(refreshed_list)} managed rule block(s) refreshed" if refreshed_list else ""
            print(
                f"Upgraded {res['target']} ({res['from_version']} -> v{res['to_version']}){leg_tag}{src_tag}: "
                f"{len(res['updated'])} updated{pruned_tag}{rules_tag}, "
                f"{len(res['preserved'])} project files preserved ({', '.join(res['preserved']) or 'none'})."
            )
            for warning in res.get('warnings') or ():
                print(warning)
            unassigned_list = res.get('unassigned_in_progress') or []
            if unassigned_list:
                preview = ", ".join(
                    f"{ep}/{cid} [{kind}]" for ep, cid, kind in unassigned_list[:8]
                )
                extra_n = len(unassigned_list) - 8
                suffix = f", +{extra_n} more" if extra_n > 0 else ""
                print(
                    f"Note: {len(unassigned_list)} unassigned in_progress card(s) skipped (no active agent claim): "
                    f"{preview}{suffix}."
                )
            print(
                f"Reminder: If your local SwarmCNS Dashboard server (`epic.py site serve`) is running, "
                f"restart it and reload your browser tab so the new v{res['to_version']} UI & backend take effect."
            )
            try:
                dest_resolved = Path(args.destination).expanduser().resolve()
                target_epic = Path(res['target']) / 'epic.py'
                print("Running quick post-upgrade check...", flush=True)
                doc_cmd = [sys.executable, str(target_epic), 'doctor', '--no-epics', '--repo', str(dest_resolved)]
                if args.fix_gitignore:
                    doc_cmd.append('--fix-gitignore')
                if res.get('from_version'):
                    doc_cmd.extend(['--from-version', str(res['from_version'])])
                doc_proc = subprocess.run(
                    doc_cmd,
                    cwd=str(dest_resolved),
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=45,
                )
                if doc_proc.stdout.strip():
                    print("")
                    print(doc_proc.stdout.rstrip())
                else:
                    import cns_doctor  # noqa: E402
                    doc_report = cns_doctor.run_doctor(
                        args.destination,
                        include_global=True,
                        check_epics=False,
                        fix_gitignore=args.fix_gitignore,
                        from_version=res['from_version'],
                    )
                    print("")
                    print(cns_doctor.format_doctor_report(doc_report))
                    err_tail = (doc_proc.stderr or '').strip().splitlines()
                    target_label = Path(res['target']).name
                    if err_tail:
                        print(f"Note: target epic validation skipped ({err_tail[-1]}); run `{target_label}/epic.py doctor` with your project's Python.")
                target_label = Path(res['target']).name
                print(f"Tip: Run `python3 {target_label}/epic.py doctor` anytime for full epic-by-epic validation.", flush=True)
            except Exception as exc:  # noqa: BLE001
                target_label = Path(res['target']).name
                print(f"Note: post-upgrade doctor check skipped ({exc}); run `{target_label}/epic.py doctor` manually.")
            if not args.no_ingest and os.environ.get('CNS_SKIP_UPGRADE_INGEST', os.environ.get('EOS_SKIP_UPGRADE_INGEST')) != '1':
                try:
                    dest_resolved = Path(args.destination).expanduser().resolve()
                    target_epic = Path(res['target']) / 'epic.py'
                    print("Refreshing repo-scoped FinOps usage telemetry...", flush=True)
                    ing_proc = subprocess.run(
                        [
                            sys.executable,
                            str(target_epic),
                            'usage',
                            'ingest',
                            '--tool',
                            'all',
                            '--since-hours',
                            '168',
                            '--repo',
                            str(dest_resolved),
                            '--json',
                        ],
                        cwd=str(dest_resolved),
                        capture_output=True,
                        text=True,
                        check=False,
                        timeout=45,
                    )
                    if ing_proc.returncode == 0 and ing_proc.stdout.strip():
                        ing_data = json.loads(ing_proc.stdout)
                        n_ev = int(ing_data.get('ingested_events') or 0)
                        n_files = int(ing_data.get('files_scanned') or 0)
                        tot_cost = sum(
                            float((t_st or {}).get('cost_usd') or 0.0)
                            for t_st in (ing_data.get('by_tool') or {}).values()
                            if isinstance(t_st, dict)
                        )
                        if n_ev > 0:
                            print(
                                f"FinOps telemetry: ingested {n_ev} new event(s) across {n_files} session(s) "
                                f"(${tot_cost:.2f} est., scoped to {dest_resolved.name}; pass --no-ingest to skip)."
                            )
                        else:
                            print(
                                f"FinOps telemetry: up to date ({n_files} session(s) checked, 0 new events; pass --no-ingest to skip)."
                            )
                except Exception as exc:  # noqa: BLE001
                    target_label = Path(res['target']).name
                    print(f"Note: FinOps telemetry refresh skipped ({exc}); run `python3 {target_label}/epic.py usage ingest --tool all` anytime.")
        else:
            result = install(args.destination, with_starter=args.with_starter, modules=args.with_module, vendor=args.vendor)
            extra = ' and starter onboarding epic specs/EPIC_000_CNS' if args.with_starter else ''
            if args.with_module:
                extra += ' and enabled modules ' + ', '.join(f'cns/modules/{n}/' for n in _resolve_modules(args.with_module))
            src_tag = f' [source: {source_label}]' if source_label else ''
            print(f'Installed {result}{extra}{src_tag}; review AGENTS.cns.example.md and cns/CNS_AGENT_RULES.md to wire into project instructions.')
            dest_resolved = Path(args.destination).expanduser().resolve()
            if not any((p / '.git').exists() for p in (dest_resolved, *dest_resolved.parents)):
                print('WARNING: Target directory is not inside a Git repository. SwarmCNS requires Git—run `git init` before using SwarmCNS in production.')
            shadow_warn = _claude_agents_shadow_warning(dest_resolved)
            if shadow_warn:
                print(shadow_warn)
            try:
                import cns_doctor  # noqa: E402
                print(cns_doctor.OPTIONAL_AUTOMATION_TIP)
            except Exception:  # noqa: BLE001
                pass

    try:
        resolved_ref = resolve_install_ref(args.ref, args.released, cns_version=CNS_VERSION)
        if resolved_ref is not None:
            with git_ref_snapshot(ROOT, resolved_ref) as (snap_root, commit_sha):
                with _use_source_root(snap_root):
                    _execute_cli(source_label=f"{resolved_ref} @ {commit_sha[:12]}")
        else:
            unreleased_warning = detect_unreleased_checkout_drift(ROOT, CNS_VERSION)
            if unreleased_warning:
                print(unreleased_warning, file=sys.stderr, flush=True)
            _execute_cli()
    except (OSError, ValueError) as exc:
        p.exit(1, str(exc) + '\n')
