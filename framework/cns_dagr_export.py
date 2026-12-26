# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""PRIV-06-safe ``herdr-dagr`` Schema v3 JSON exporter for SwarmCNS.

Pure Python 3.10+ stdlib + sibling SwarmCNS modules only. Projects epics, cards,
``depends_on`` edges, stage/gate join nodes, and SHA-256 verification evidence
tiers onto a ``herdr-dagr`` v3 DAG run payload without coupling to Herdr
internals.

Privacy boundary (PRIV-06, fail closed):
- ``include_private=False`` (default) excludes every private/``local_private``
  epic, card, symlinked entry, unreadable front matter file, and dangling edge
  referencing an excluded card.
- ``include_private=True`` refuses writing to any Git-tracked, staged, or
  non-gitignored path inside any Git repository, and refuses symlinked output
  paths.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Mapping

try:
    import cns_config
    import cns_privacy
    import cns_version
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_config, cns_privacy, cns_version


def _storage_spi() -> Any:
    """Lazy-load pure-stdlib ``cns_storage`` (+ default ``git_plain`` factory)."""
    try:
        import cns_storage as _cs
        import cns_storage_git as _csg  # noqa: F401
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_storage as _cs  # type: ignore[no-redef]
        from . import cns_storage_git as _csg  # type: ignore[no-redef,F401]
    return _cs


def _spi_read_bytes(path: Path, *, repo_root: Path) -> bytes:
    """Read artifact bytes fail-closed via ``ArtifactStoreProvider`` + ``unwrap_readable``."""
    cs = _storage_spi()
    target = path.resolve()
    base = repo_root.resolve()
    if not target.is_relative_to(base):
        base = target.parent
    reg = cs.StoreRegistry.for_repo(base)
    ref = reg.to_ref(target, repo_root=base, for_write=False)
    provider = reg.get_provider(ref.mount)
    readable = cs.unwrap_readable(provider.read(ref, viewer=cs.ViewerContext.local_cli()))
    content = readable.content
    return content if isinstance(content, bytes) else content.encode(readable.encoding)


def _spi_read_text(path: Path, *, repo_root: Path) -> str:
    """Read UTF-8 artifact text strictly via ``ArtifactStoreProvider``."""
    return _spi_read_bytes(path, repo_root=repo_root).decode("utf-8", errors="strict")


def _spi_write_json(path: Path, payload: Any, *, repo_root: Path, include_private: bool) -> Any:
    """Atomically write JSON export via ``ArtifactStoreProvider.write_cas()``."""
    cs = _storage_spi()
    target = path.resolve()
    base = repo_root.resolve()
    if not target.is_relative_to(base):
        base = target.parent
    reg = cs.StoreRegistry.for_repo(base)
    ref = reg.to_ref(target, repo_root=base, for_write=True)
    provider = reg.get_provider(ref.mount)
    serialized = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    scope_id = cs.SCOPE_LOCAL_PRIVATE if include_private else cs.SCOPE_PUBLIC
    mode = 0o600 if include_private else 0o644
    return provider.write_cas(
        ref,
        serialized,
        expected_version=cs.UNCONDITIONAL,
        scope_id=scope_id,
        mode=mode,
    )

DAGR_SCHEMA_VERSION = 3
DAGR_SCHEMA_TAG = "herdr-dagr/v3"

VALID_EVIDENCE_TIERS: tuple[str, ...] = ("verified", "reported", "heuristic", "asserted")

_TIER_RANK: dict[str, int] = {
    "asserted": 0,
    "heuristic": 1,
    "reported": 2,
    "verified": 3,
}

_DONE_STATUSES: frozenset[str] = frozenset({"done", "complete", "completed", "shipped", "verified"})
_WORKING_STATUSES: frozenset[str] = frozenset({"in_progress", "working", "active", "running", "claimed"})
_CANCELED_STATUSES: frozenset[str] = frozenset({"cancelled", "canceled", "archived", "dropped", "superseded"})
_SHA256_HEX_RE = re.compile(r"^(?:sha256:)?([0-9a-fA-F]{64})$")


class DagrExportError(RuntimeError):
    """Base error for ``herdr-dagr`` export failures."""


class DagrExportPrivacyError(DagrExportError):
    """Raised when a ``herdr-dagr`` export violates PRIV-06 privacy boundaries."""


def _utc_now_iso() -> str:
    return _dt.datetime.now(tz=_dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _norm_sha256(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    m = _SHA256_HEX_RE.match(value.strip())
    if not m:
        return None
    return f"sha256:{m.group(1).lower()}"


def _sha256_file_prefixed(path: Path, *, repo_root: Path) -> str:
    data = _spi_read_bytes(path, repo_root=repo_root)
    return f"sha256:{hashlib.sha256(data).hexdigest()}"


def _parse_front_matter(path: Path, *, repo_root: Path) -> tuple[dict[str, Any] | None, str]:
    """Parse YAML front matter from a Markdown file; return ``(None, "")`` on error."""
    if path.is_symlink() or not path.is_file():
        return None, ""
    try:
        text = _spi_read_text(path, repo_root=repo_root)
    except Exception:  # noqa: BLE001 - fail closed on IO/decode/storage errors
        return None, ""
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return {}, text
    end_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return None, ""
    raw_yaml = "".join(lines[1:end_idx])
    body = "".join(lines[end_idx + 1 :])
    if not raw_yaml.strip():
        return {}, body
    try:
        parsed = cns_config.yaml_safe_load(raw_yaml)
    except Exception:  # noqa: BLE001 - fail closed on malformed YAML
        return None, ""
    if not isinstance(parsed, dict):
        return None, ""
    return parsed, body


def _load_verify_receipts_index(repo_root: Path) -> tuple[dict[str, list[dict[str, Any]]], bool]:
    """Safely load verification receipt mirror rows keyed by normalized ``sha256:<hex>``."""
    by_sha: dict[str, list[dict[str, Any]]] = {}
    try:
        import cns_proof
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_proof  # type: ignore[no-redef]

    try:
        _present, raw_rows, err = cns_proof._load_verify_receipts_mirror_safe(repo_root)
    except Exception:  # noqa: BLE001 - fail closed (zero verified badges)
        return {}, True

    if err:
        return {}, True
    for raw_sha, row in raw_rows.items():
        norm_sha = _norm_sha256(raw_sha) or _norm_sha256(row.get("receipt_sha256") if isinstance(row, Mapping) else None)
        if not norm_sha or not isinstance(row, Mapping):
            continue
        item = dict(row)
        item["receipt_sha256"] = norm_sha
        by_sha.setdefault(norm_sha, []).append(item)
    return by_sha, False


def _resolve_safe_receipt_file(root: Path, ep_dir: Path, raw_ref: str) -> Path | None:
    clean = str(raw_ref or "").strip().replace("\\", "/")
    if not clean or clean.startswith("/") or ".." in clean.split("/"):
        return None
    real_root = Path(os.path.realpath(str(root)))
    candidates = (ep_dir / clean, ep_dir / "evidence" / clean, root / clean)
    for cand in candidates:
        try:
            if cand.is_symlink() or not cand.is_file():
                continue
            resolved = Path(os.path.realpath(str(cand)))
            if resolved.is_relative_to(real_root):
                return resolved
        except (OSError, ValueError):
            continue
    return None


def _evaluate_card_evidence(
    *,
    card_meta: Mapping[str, Any],
    epic_id: str,
    card_id: str,
    card_status: str,
    receipts_by_sha: Mapping[str, list[dict[str, Any]]],
    root: Path,
    ep_dir: Path,
) -> dict[str, Any]:
    """Map a card's status and SHA-256 verify receipt to a ``herdr-dagr`` evidence tier."""
    ev_hashes_raw = card_meta.get("evidence_hashes")
    ev_hashes: dict[str, str] = {}
    if isinstance(ev_hashes_raw, Mapping):
        for k, v in ev_hashes_raw.items():
            norm_sha = _norm_sha256(v)
            if k is not None and norm_sha:
                ev_hashes[str(k).strip().replace("\\", "/")] = norm_sha

    card_uid = str(card_meta.get("uid") or "").strip() or f"{epic_id}:{card_id}"
    verified_sha: str | None = None
    verified_by: str | None = None

    for ref_key, expected_sha in ev_hashes.items():
        rows = receipts_by_sha.get(expected_sha)
        if not rows:
            continue
        for row in rows:
            r_uid = str(row.get("card_uid") or "").strip()
            r_cid = str(row.get("card_id") or "").strip()
            r_epic = str(row.get("epic") or "").strip()
            id_ok = (r_uid == card_uid) if r_uid else (r_cid == card_id and (not r_epic or r_epic == epic_id))
            if not id_ok:
                continue
            if str(row.get("status") or "").strip().upper() != "PASS":
                continue
            if row.get("exit_code") is not None:
                try:
                    if int(row["exit_code"]) != 0:
                        continue
                except (TypeError, ValueError):
                    continue
            disk_path = _resolve_safe_receipt_file(root, ep_dir, ref_key)
            if disk_path is None and row.get("receipt_path"):
                disk_path = _resolve_safe_receipt_file(root, ep_dir, str(row["receipt_path"]))
            if disk_path is not None:
                try:
                    if _sha256_file_prefixed(disk_path, repo_root=root) != expected_sha:
                        continue
                except Exception:  # noqa: BLE001 - fail closed on unreadable receipt
                    continue
            verified_sha = expected_sha
            verified_by = str(row.get("verifier") or row.get("agent") or "").strip() or None
            break
        if verified_sha is not None:
            break

    status_low = card_status.strip().lower()
    if verified_sha is not None:
        tier = "verified"
    elif status_low in _DONE_STATUSES:
        tier = "reported"
    elif status_low in _WORKING_STATUSES:
        tier = "heuristic"
    else:
        tier = "asserted"

    return {
        "tier": tier,
        "has_receipt": verified_sha is not None,
        "receipt_sha256": verified_sha,
        "verified_by": verified_by,
    }


def _map_task_state_and_attempts(
    *,
    task_id: str,
    card_status: str,
    evidence: Mapping[str, Any],
    owner: str | None,
) -> tuple[str, list[dict[str, Any]]]:
    status_low = card_status.strip().lower()
    tier = str(evidence.get("tier") or "asserted")
    if status_low in _DONE_STATUSES:
        attempt_state = "done" if tier == "verified" else "settled_unverified"
        return attempt_state, [
            {
                "id": f"{task_id}#a1",
                "state": attempt_state,
                "owner": owner,
                "evidence_tier": tier,
                "receipt_sha256": evidence.get("receipt_sha256"),
            }
        ]
    if status_low in _WORKING_STATUSES:
        return "working", [
            {
                "id": f"{task_id}#a1",
                "state": "working",
                "owner": owner,
                "evidence_tier": tier,
            }
        ]
    if status_low in _CANCELED_STATUSES:
        return "canceled", []
    return "queued", []


def _normalize_dep_id(raw_dep: Any, owning_epic_id: str) -> str | None:
    dep = str(raw_dep or "").strip()
    if not dep:
        return None
    if ":" in dep:
        return dep
    if "/" in dep:
        left, right = dep.split("/", 1)
        if left.strip() and right.strip():
            return f"{left.strip()}:{right.strip()}"
    return f"{owning_epic_id}:{dep}"


def _discover_epic_dirs(
    root: Path,
    configured_streams: list[dict[str, Any]],
    policy: dict[str, Any],
) -> list[Path]:
    found: list[Path] = []
    seen: set[Path] = set()

    def _add(cand: Path) -> None:
        try:
            if cand.is_symlink() or not cand.is_dir():
                return
            res = cand.resolve()
            if not res.is_relative_to(root):
                return
            if res in seen:
                return
            for meta_name in ("_cns", "_eos"):
                meta_dir = res / meta_name
                if meta_dir.is_symlink():
                    continue
                if (meta_dir / "EPIC.md").is_file() and (meta_dir / "work").is_dir():
                    seen.add(res)
                    found.append(res)
                    return
        except (OSError, ValueError):
            return

    _add(root)
    try:
        discovered = cns_privacy._discover_epic_dirs_for_privacy(root, configured_streams, policy)
    except Exception:  # noqa: BLE001
        discovered = []
    for cand in discovered:
        _add(Path(cand))

    return sorted(found, key=lambda p: p.as_posix())


def _nearest_existing_dir(path: Path) -> Path:
    cur = path if path.is_dir() else path.parent
    while not cur.is_dir() and cur != cur.parent:
        cur = cur.parent
    return cur


def _git_toplevel_for(path: Path) -> Path | None:
    probe_dir = _nearest_existing_dir(path)
    try:
        proc = subprocess.run(
            ["git", "-C", str(probe_dir), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    raw = proc.stdout.strip()
    if not raw:
        return None
    try:
        return Path(raw).resolve()
    except OSError:
        return None


def _check_out_path_privacy(out_path: Path, *, include_private: bool) -> Path:
    """Validate ``out_path`` against symlinks and (when ``include_private=True``) Git tracking."""
    expanded = out_path.expanduser()
    # Reject symlink on target or any existing ancestor component within the immediate path chain.
    if expanded.is_symlink():
        raise DagrExportPrivacyError(f"Refusing symlinked export destination: {expanded}")
    check_cur = expanded
    while check_cur != check_cur.parent:
        if check_cur.is_symlink():
            raise DagrExportPrivacyError(f"Refusing export destination traversing symlink: {check_cur}")
        if check_cur.exists():
            break
        check_cur = check_cur.parent

    resolved = expanded.resolve()
    if not include_private:
        return resolved

    git_root = _git_toplevel_for(resolved)
    if git_root is None:
        return resolved

    try:
        rel_posix = resolved.relative_to(git_root).as_posix()
    except ValueError:
        return resolved

    is_git, tracked, staged = cns_privacy._git_tracked_and_staged_files(git_root)
    if not is_git:
        return resolved

    if rel_posix in tracked or rel_posix in staged:
        raise DagrExportPrivacyError(
            f"PRIV-06 violation: refusing to write private herdr-dagr export to Git-tracked or staged path '{rel_posix}'."
        )

    ignored_set, ignore_err = cns_privacy._git_check_ignored_with_error(git_root, [rel_posix])
    if ignore_err is not None or rel_posix not in ignored_set:
        raise DagrExportPrivacyError(
            f"PRIV-06 violation: refusing to write private herdr-dagr export to non-gitignored path '{rel_posix}' inside Git repository."
        )
    return resolved


def _infer_task_kind(card_meta: Mapping[str, Any]) -> str:
    raw = str(card_meta.get("kind") or "").strip().lower()
    if raw in ("impl", "review", "gate", "question", "verify", "docs"):
        return raw
    if str(card_meta.get("gate") or "").strip():
        return "impl"
    return "impl"


def _weakest_evidence_tier(tiers: list[str]) -> str:
    if not tiers:
        return "asserted"
    return min(tiers, key=lambda t: _TIER_RANK.get(t, 0))


def _gate_state_from_inputs(input_states: list[str]) -> str:
    if not input_states:
        return "queued"
    if all(s == "done" for s in input_states):
        return "done"
    if all(s in ("done", "settled_unverified") for s in input_states):
        return "settled_unverified"
    if any(s == "working" for s in input_states):
        return "working"
    if all(s == "canceled" for s in input_states):
        return "canceled"
    return "queued"


def export_herdr_dagr(
    repo_root: Path | str,
    epic: str | None = None,
    include_private: bool = False,
    out_path: Path | str | None = None,
) -> dict[str, Any]:
    """Export SwarmCNS epics/cards as a PRIV-06-safe ``herdr-dagr`` Schema v3 DAG run dict.

    Args:
        repo_root: Repository or single-epic root directory to scan.
        epic: Optional epic ID or directory name filter.
        include_private: When ``False`` (default), fail-closed exclusion of all
            private/``local_private`` epics and cards. When ``True``, writing to
            any tracked, staged, or non-gitignored Git path is refused.
        out_path: Optional destination file path written atomically as JSON.

    Returns:
        Validated ``herdr-dagr`` Schema v3 dictionary.
    """
    raw_root = Path(repo_root).expanduser()
    if raw_root.is_symlink():
        raise DagrExportPrivacyError(f"Refusing symlinked repository root: {raw_root}")
    root = raw_root.resolve()
    if not root.is_dir():
        raise DagrExportError(f"Repository root does not exist or is not a directory: {root}")

    checked_out: Path | None = None
    if out_path is not None:
        checked_out = _check_out_path_privacy(Path(out_path), include_private=bool(include_private))

    excluded_private_epics = 0
    excluded_private_cards = 0
    projects: list[dict[str, Any]] = []
    tasks: list[dict[str, Any]] = []
    raw_deps_by_task: dict[str, list[str]] = {}
    excluded_task_ids: set[str] = set()
    gates_index: dict[tuple[str, str], list[dict[str, Any]]] = {}

    epic_filter = str(epic).strip() if epic is not None and str(epic).strip() else None
    matched_filter = False

    with cns_privacy.repo_scan_scope():
        policy = cns_privacy.load_privacy_policy(root)
        configured_streams = cns_privacy._load_all_configured_streams(root)
        receipts_by_sha, _receipts_err = _load_verify_receipts_index(root)
        epic_dirs = _discover_epic_dirs(root, configured_streams, policy)

        for ep_dir in epic_dirs:
            try:
                meta_dir = cns_config.resolve_epic_meta_dir(ep_dir)
            except Exception:  # noqa: BLE001 - fail closed
                excluded_private_epics += 1
                continue
            ep_md = meta_dir / "EPIC.md"
            work_dir = meta_dir / "work"
            if ep_md.is_symlink() or work_dir.is_symlink() or not work_dir.is_dir():
                excluded_private_epics += 1
                continue

            ep_fm, _ep_body = _parse_front_matter(ep_md, repo_root=root)
            if ep_fm is None:
                # Unreadable or malformed EPIC.md fails closed.
                excluded_private_epics += 1
                continue

            epic_id = str(ep_fm.get("id") or ep_dir.name).strip()
            if epic_filter is not None and epic_filter not in (epic_id, ep_dir.name):
                continue
            matched_filter = True

            is_priv_epic = cns_privacy.is_epic_meta_private(ep_dir) or cns_privacy.is_epic_in_private_stream(
                root, ep_dir, policy=policy, configured_streams=configured_streams
            )
            if is_priv_epic and not include_private:
                if epic_filter is not None:
                    raise DagrExportPrivacyError(
                        f"PRIV-06 violation: epic '{epic_id}' is private and excluded unless --include-private is explicitly set."
                    )
                excluded_private_epics += 1
                continue

            ep_title = str(ep_fm.get("title") or epic_id).strip()
            ep_status = str(ep_fm.get("status") or "active").strip()
            ep_owner = str(ep_fm.get("owner") or "").strip() or None
            projects.append(
                {
                    "id": epic_id,
                    "title": ep_title,
                    "status": ep_status,
                    "owner": ep_owner,
                    "private": bool(is_priv_epic),
                }
            )

            for card_path in sorted(work_dir.glob("*.md"), key=lambda p: p.name):
                if card_path.is_symlink() or not card_path.is_file():
                    excluded_private_cards += 1
                    continue
                try:
                    if not card_path.resolve().is_relative_to(work_dir.resolve()):
                        excluded_private_cards += 1
                        continue
                except (OSError, ValueError):
                    excluded_private_cards += 1
                    continue

                card_fm, _card_body = _parse_front_matter(card_path, repo_root=root)
                if card_fm is None:
                    excluded_private_cards += 1
                    continue

                card_id = str(card_fm.get("id") or card_path.stem).strip()
                task_id = f"{epic_id}:{card_id}"

                is_priv_card = is_priv_epic or cns_privacy.card_has_local_private_policy(
                    card_fm,
                    root,
                    epic_root=ep_dir,
                    policy=policy,
                ) or cns_privacy.card_matches_private_policy(
                    card_meta=card_fm,
                    policy=policy,
                    repo_root=root,
                )
                if is_priv_card and not include_private:
                    excluded_private_cards += 1
                    excluded_task_ids.add(task_id)
                    continue

                card_title = str(card_fm.get("title") or card_id).strip()
                card_status = str(card_fm.get("status") or "todo").strip()
                card_stage = str(card_fm.get("stage") or "").strip() or None
                card_gate = str(card_fm.get("gate") or "").strip() or None
                card_owner = str(card_fm.get("agent") or card_fm.get("owner") or "").strip() or None

                evidence = _evaluate_card_evidence(
                    card_meta=card_fm,
                    epic_id=epic_id,
                    card_id=card_id,
                    card_status=card_status,
                    receipts_by_sha=receipts_by_sha,
                    root=root,
                    ep_dir=ep_dir,
                )
                task_state, attempts = _map_task_state_and_attempts(
                    task_id=task_id,
                    card_status=card_status,
                    evidence=evidence,
                    owner=card_owner,
                )

                raw_deps = card_fm.get("depends_on")
                norm_deps: list[str] = []
                if isinstance(raw_deps, list):
                    for d in raw_deps:
                        nd = _normalize_dep_id(d, epic_id)
                        if nd and nd != task_id and nd not in norm_deps:
                            norm_deps.append(nd)
                raw_deps_by_task[task_id] = norm_deps

                task_node: dict[str, Any] = {
                    "id": task_id,
                    "card_id": card_id,
                    "epic": epic_id,
                    "project": epic_id,
                    "title": card_title,
                    "kind": _infer_task_kind(card_fm),
                    "stage": card_stage,
                    "gate": card_gate,
                    "status": card_status,
                    "state": task_state,
                    "owner": card_owner,
                    "deps": [],
                    "depends_on": [],
                    "evidence_tier": evidence["tier"],
                    "evidence": evidence,
                    "attempts": attempts,
                }
                tasks.append(task_node)
                if card_gate:
                    gates_index.setdefault((epic_id, card_gate), []).append(task_node)

    if epic_filter is not None and not matched_filter:
        raise DagrExportError(f"Epic not found: {epic_filter}")

    included_ids = {t["id"] for t in tasks}
    for task_node in tasks:
        filtered_deps = sorted(
            d for d in raw_deps_by_task.get(task_node["id"], [])
            if d in included_ids and d not in excluded_task_ids
        )
        task_node["deps"] = filtered_deps
        task_node["depends_on"] = filtered_deps

    gates_summary: list[dict[str, Any]] = []
    for (epic_id, gate_name), input_nodes in sorted(gates_index.items()):
        gate_task_id = f"{epic_id}:gate:{gate_name}"
        input_ids = sorted(n["id"] for n in input_nodes)
        input_states = [str(n["state"]) for n in input_nodes]
        input_tiers = [str(n["evidence_tier"]) for n in input_nodes]
        gate_state = _gate_state_from_inputs(input_states)
        gate_tier = _weakest_evidence_tier(input_tiers)
        gate_attempts: list[dict[str, Any]] = []
        if gate_state in ("done", "settled_unverified", "working"):
            gate_attempts.append(
                {
                    "id": f"{gate_task_id}#a1",
                    "state": gate_state,
                    "owner": None,
                    "evidence_tier": gate_tier,
                }
            )
        gate_node = {
            "id": gate_task_id,
            "card_id": f"gate:{gate_name}",
            "epic": epic_id,
            "project": epic_id,
            "title": f"Gate {gate_name}",
            "kind": "gate",
            "stage": None,
            "gate": gate_name,
            "status": gate_state,
            "state": gate_state,
            "owner": None,
            "deps": input_ids,
            "depends_on": input_ids,
            "evidence_tier": gate_tier,
            "evidence": {
                "tier": gate_tier,
                "has_receipt": gate_tier == "verified",
                "receipt_sha256": None,
                "verified_by": None,
            },
            "attempts": gate_attempts,
        }
        tasks.append(gate_node)
        gates_summary.append(
            {
                "id": gate_task_id,
                "project": epic_id,
                "gate": gate_name,
                "inputs": input_ids,
                "state": gate_state,
                "evidence_tier": gate_tier,
            }
        )

    now_iso = _utc_now_iso()
    run_id = f"swarmcns-{root.name}" + (f"-{epic_filter}" if epic_filter else "")
    run_title = f"{root.name}: {epic_filter}" if epic_filter else root.name

    payload: dict[str, Any] = {
        "dagr": DAGR_SCHEMA_VERSION,
        "schema": DAGR_SCHEMA_TAG,
        "generator": "swarmcns",
        "generator_version": cns_version.CNS_VERSION,
        "run": {
            "id": run_id,
            "title": run_title,
            "started_at": now_iso,
        },
        "generated_at": now_iso,
        "privacy": {
            "priv06_enforced": True,
            "include_private": bool(include_private),
            "excluded_private_epics": excluded_private_epics,
            "excluded_private_cards": excluded_private_cards,
        },
        "projects": projects,
        "tasks": tasks,
        "gates": gates_summary,
        "events": [],
    }

    if checked_out is not None:
        _spi_write_json(checked_out, payload, repo_root=root, include_private=bool(include_private))

    return payload


__all__ = [
    "DAGR_SCHEMA_TAG",
    "DAGR_SCHEMA_VERSION",
    "DagrExportError",
    "DagrExportPrivacyError",
    "VALID_EVIDENCE_TIERS",
    "export_herdr_dagr",
]
