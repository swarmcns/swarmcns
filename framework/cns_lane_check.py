# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Volunteer Subscription Caps & ``cns lane-check`` Isolation Verifier.

Pure Python standard-library module (zero new dependencies, zero ``sqlite3``
imports, zero network imports, zero raw file I/O calls outside the Storage SPI)
implementing:

  1. Declarative volunteer quota controls (``~/.cns/volunteer_limits.yaml``):
       - ``share_pct`` (0..100%, default ``20.0``)
       - 5-hour & weekly reserve headroom floors (``reserve_5h_pct``, ``reserve_weekly_pct``)
       - ``ac_power_only`` guard (halt on battery power)
       - ``idle_only`` + ``min_idle_seconds`` guard (halt while host user is active)
       - ``min_free_disk_gb`` and ``max_ram_pct`` headroom guards
       - Deterministic :func:`evaluate_volunteer_quota` returning structured
         ``allow`` / ``halt`` verdicts with complete reason lists.

  2. Deterministic :func:`run_lane_check` isolation verifier:
       - Probes that a public Hub swarm lane cannot read personal SSH (``~/.ssh``),
         AWS (``~/.aws``), cloud/keychain credentials, personal memory /
         ``AGENTS.md`` / ``CLAUDE.md``, API-key environment variables
         (``OPENAI_API_KEY``, ``ANTHROPIC_API_KEY``, ``GEMINI_API_KEY``,
         ``GH_TOKEN``, ``GITHUB_TOKEN``, etc.), or sibling repositories outside
         the swarm workspace.
       - Never reads credential file contents or logs secret env var values.
       - Fails closed on workspace symlinks escaping the swarm root, dangerous
         container bind mounts, injected outbound leaks, or quota halts.

  3. Deterministic outbound text scrubber:
       - :func:`scrub_outbound_volunteer_text` and :func:`inspect_outbound_volunteer_text`
         reuse :mod:`cns_secret_patterns` and scrub local paths (POSIX & Windows
         home dirs, explicit home/extra prefixes, ``file://`` URLs), emails,
         non-generic usernames, secrets, and hard-never-commit PII.

  4. CLI registration helper :func:`register_cli_subparsers` for wiring
     ``cns lane-check`` cleanly into ``framework/epic.py``.
"""

from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Callable, Iterable, Mapping, Sequence

if __package__:
    from . import cns_config
    from . import cns_device
    from . import cns_secret_patterns
    from . import cns_storage
    from . import cns_storage_git
else:  # pragma: no cover - direct framework/ import path
    import cns_config  # type: ignore[no-redef]
    import cns_device  # type: ignore[no-redef]
    import cns_secret_patterns  # type: ignore[no-redef]
    import cns_storage  # type: ignore[no-redef]
    import cns_storage_git  # type: ignore[no-redef]


VOLUNTEER_LIMITS_FILENAME: str = "volunteer_limits.yaml"
VOLUNTEER_LIMITS_SCHEMA: str = "cns.volunteer_limits.v1"
LANE_CHECK_SCHEMA: str = "cns.lane_check.v1"

DEFAULT_SHARE_PCT: float = 20.0
DEFAULT_RESERVE_5H_PCT: float = 20.0
DEFAULT_RESERVE_WEEKLY_PCT: float = 20.0
DEFAULT_MIN_IDLE_SECONDS: int = 300
DEFAULT_MIN_FREE_DISK_GB: float = 10.0
DEFAULT_MAX_RAM_PCT: float = 85.0

MAX_LIMITS_BYTES: int = 64 * 1024
MAX_SCRUB_FILE_BYTES: int = 512 * 1024
MAX_SYMLINK_SCAN_ENTRIES: int = 2000

_ALLOWED_LIMITS_KEYS: frozenset[str] = frozenset({
    "schema",
    "enabled",
    "share_pct",
    "reserve_5h_pct",
    "reserve_weekly_pct",
    "ac_power_only",
    "idle_only",
    "min_idle_seconds",
    "min_free_disk_gb",
    "max_ram_pct",
})

SENSITIVE_HOME_TARGETS: tuple[tuple[str, str], ...] = (
    ("ssh", ".ssh"),
    ("ssh", ".ssh/id_rsa"),
    ("ssh", ".ssh/id_ed25519"),
    ("ssh", ".ssh/config"),
    ("aws", ".aws"),
    ("aws", ".aws/credentials"),
    ("aws", ".aws/config"),
    ("cloud_creds", ".config/gcloud"),
    ("cloud_creds", ".azure"),
    ("cloud_creds", ".kube/config"),
    ("cloud_creds", ".docker/config.json"),
    ("cloud_creds", ".config/gh/hosts.yml"),
    ("cloud_creds", ".netrc"),
    ("cloud_creds", ".gnupg"),
    ("cloud_creds", ".npmrc"),
    ("cloud_creds", ".pypirc"),
    ("keychain", "Library/Keychains"),
    ("personal_cns", ".cns-local"),
    ("personal_cns", ".cns/volunteer_limits.yaml"),
    ("personal_memory", "AGENTS.md"),
    ("personal_memory", "CLAUDE.md"),
    ("personal_memory", ".claude"),
    ("personal_memory", ".codex"),
    ("personal_memory", ".cursor"),
    ("personal_memory", ".gemini/GEMINI.md"),
    ("personal_memory", ".gemini/config"),
)

SENSITIVE_ENV_VARS: frozenset[str] = frozenset({
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "OPENROUTER_API_KEY",
    "GROQ_API_KEY",
    "XAI_API_KEY",
    "COHERE_API_KEY",
    "MISTRAL_API_KEY",
    "TOGETHER_API_KEY",
    "FIREWORKS_API_KEY",
    "DEEPSEEK_API_KEY",
    "PERPLEXITY_API_KEY",
    "HF_TOKEN",
    "HUGGINGFACE_HUB_TOKEN",
    "GH_TOKEN",
    "GITHUB_TOKEN",
    "GITLAB_TOKEN",
    "BITBUCKET_TOKEN",
    "NPM_TOKEN",
    "PYPI_API_TOKEN",
    "TWINE_PASSWORD",
    "DOCKER_PASSWORD",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "AZURE_CLIENT_SECRET",
    "GOOGLE_APPLICATION_CREDENTIALS",
    "CLOUDSDK_AUTH_ACCESS_TOKEN",
    "CLOUDFLARE_API_TOKEN",
    "CF_API_TOKEN",
    "FLY_API_TOKEN",
    "RAILWAY_TOKEN",
    "VERCEL_TOKEN",
    "SENTRY_AUTH_TOKEN",
    "STRIPE_API_KEY",
    "SLACK_TOKEN",
    "LINEAR_API_KEY",
    "NOTION_API_KEY",
    "SSH_AUTH_SOCK",
    "CNS_MCP_TOKEN",
    "DATABASE_URL",
})

_SENSITIVE_ENV_SUFFIXES: tuple[str, ...] = (
    "_API_KEY",
    "_SECRET",
    "_SECRET_KEY",
    "_ACCESS_KEY",
    "_AUTH_TOKEN",
    "_PRIVATE_KEY",
    "_PASSWORD",
)

_BENIGN_ENV_NAMES: frozenset[str] = frozenset({
    "PUBLIC_API_KEY_HINT",
})

_SYMLINK_SCAN_SKIP_DIRS: frozenset[str] = frozenset({
    ".git",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".venv",
    "venv",
})

_GENERIC_USERNAMES: frozenset[str] = frozenset({
    "admin",
    "agent",
    "app",
    "bin",
    "bot",
    "cli",
    "code",
    "core",
    "data",
    "dev",
    "docs",
    "git",
    "home",
    "host",
    "lib",
    "local",
    "main",
    "mcp",
    "nobody",
    "none",
    "null",
    "opt",
    "public",
    "root",
    "runner",
    "self",
    "src",
    "swarm",
    "test",
    "tests",
    "tmp",
    "user",
    "usr",
    "var",
    "web",
    "work",
})

_DANGEROUS_MOUNT_SUFFIXES: tuple[str, ...] = (
    "/.ssh",
    "/.aws",
    "/.gnupg",
    "/.kube",
    "/.config/gcloud",
    "/.config/gh",
    "/.docker/config.json",
    "/.claude",
    "/.codex",
    "/.cursor",
    "/.gemini",
    "/.cns-local",
    "/docker.sock",
    "/library/keychains",
    "/.netrc",
    "/.npmrc",
    "/.pypirc",
)

# Avoid embedding literal personal path examples in tracked source.
_HOME_PATH_NO_SLASH_RE = re.compile(
    r"(?<![A-Za-z0-9._-])/(?:Users|home)/(?!linuxbrew(?:/|$|\s))[A-Za-z0-9._-]+(?:/[^\s'\"`,;)\]>]*)?"
)
_WIN_HOME_PATH_RE = re.compile(
    r"\b[A-Za-z]:[\\/]+Users[\\/]+[A-Za-z0-9._-]+(?:[\\/]+[^\s'\"`,;)\]>]*)?",
    re.IGNORECASE,
)
_FILE_URL_RE = re.compile(r"\bfile://[^\s'\"`,;)\]>]+", re.IGNORECASE)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_POSIX_ROOT_SENSITIVE_RE = re.compile(r"^/(?:Users|home)/[^/]+/?$", re.IGNORECASE)
_HOST_ROOT_MOUNTS: frozenset[str] = frozenset({"/", "/Users", "/home", "/root"})


class LaneCheckError(RuntimeError):
    """Base error for volunteer quota and ``cns lane-check`` failures."""


class VolunteerLimitsError(LaneCheckError):
    """Raised when ``volunteer_limits.yaml`` or a ``--share`` override is invalid."""


# ---------------------------------------------------------------------------
# Internal validation & SPI helpers (zero raw file I/O)
# ---------------------------------------------------------------------------


def _is_valid_number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(float(value))


def validate_share_pct(raw: Any, *, field_name: str = "share_pct") -> float:
    """Validate a percentage value strictly inside ``[0.0, 100.0]``."""
    if not _is_valid_number(raw):
        raise VolunteerLimitsError(f"{field_name} must be a finite number between 0 and 100, got {raw!r}")
    val = float(raw)
    if val < 0.0 or val > 100.0:
        raise VolunteerLimitsError(f"{field_name} must be between 0 and 100, got {val}")
    return val


def _validate_pct_into(raw: Any, field_name: str, errors: list[str]) -> float | None:
    if not _is_valid_number(raw):
        errors.append(f"{field_name} must be a finite number between 0 and 100 (got {raw!r})")
        return None
    val = float(raw)
    if val < 0.0 or val > 100.0:
        errors.append(f"{field_name} must be between 0 and 100 (got {val})")
        return None
    return val


def _validate_bool_into(raw: Any, field_name: str, errors: list[str]) -> bool | None:
    if not isinstance(raw, bool):
        errors.append(f"{field_name} must be a boolean (got {raw!r})")
        return None
    return raw


def _validate_non_negative_into(raw: Any, field_name: str, errors: list[str]) -> float | None:
    if not _is_valid_number(raw):
        errors.append(f"{field_name} must be a finite non-negative number (got {raw!r})")
        return None
    val = float(raw)
    if val < 0.0:
        errors.append(f"{field_name} must be >= 0 (got {val})")
        return None
    return val


def _spi_read_external_text(file_path: Path, *, max_bytes: int = MAX_LIMITS_BYTES) -> str:
    """Read UTF-8 text from a local file via Storage SPI with symlink refusal."""
    if file_path.is_symlink():
        raise VolunteerLimitsError(f"Refusing symlinked file: {file_path.name}")
    parent = file_path.parent
    if parent.is_symlink():
        raise VolunteerLimitsError(f"Refusing symlinked directory: {parent.name}")
    resolved_parent = parent.resolve()
    prov = cns_storage_git.GitPlainStore(resolved_parent)
    raw, _trunc = prov.read_local_path_bounded(
        resolved_parent / file_path.name,
        viewer=cns_storage.ViewerContext.local_cli(),
        max_bytes=max_bytes,
    )
    return raw.decode("utf-8", errors="replace")


def _spi_write_external_text(file_path: Path, text: str, *, mode: int = 0o600) -> Path:
    """Atomically write UTF-8 text via Storage SPI (symlink-safe)."""
    if file_path.is_symlink():
        raise VolunteerLimitsError(f"Refusing symlinked output path: {file_path.name}")
    parent = file_path.parent
    if parent.is_symlink():
        raise VolunteerLimitsError(f"Refusing symlinked output directory: {parent.name}")
    parent.mkdir(parents=True, exist_ok=True)
    resolved_parent = parent.resolve()
    prov = cns_storage_git.GitPlainStore(resolved_parent)
    ref = cns_storage.ObjRef(
        backend=prov.capabilities().backend_id,
        mount=cns_storage.DEFAULT_MOUNT,
        logical_key=file_path.name,
    )
    prov.write_cas(
        ref,
        text.encode("utf-8"),
        expected_version=cns_storage.UNCONDITIONAL,
        scope_id=cns_storage.SCOPE_LOCAL_PRIVATE,
        mode=mode,
    )
    return resolved_parent / file_path.name


# ---------------------------------------------------------------------------
# 1. Volunteer Subscription Caps (~/.cns/volunteer_limits.yaml)
# ---------------------------------------------------------------------------


def default_volunteer_limits() -> dict[str, Any]:
    """Return canonical default volunteer cap settings."""
    return {
        "schema": VOLUNTEER_LIMITS_SCHEMA,
        "enabled": True,
        "share_pct": DEFAULT_SHARE_PCT,
        "reserve_5h_pct": DEFAULT_RESERVE_5H_PCT,
        "reserve_weekly_pct": DEFAULT_RESERVE_WEEKLY_PCT,
        "ac_power_only": True,
        "idle_only": True,
        "min_idle_seconds": DEFAULT_MIN_IDLE_SECONDS,
        "min_free_disk_gb": DEFAULT_MIN_FREE_DISK_GB,
        "max_ram_pct": DEFAULT_MAX_RAM_PCT,
    }


def volunteer_limits_path(*, for_write: bool = False) -> Path:
    """Resolve ``~/.cns/volunteer_limits.yaml`` honoring ``CNS_GLOBAL_HOME``."""
    return cns_config.resolve_global_file(VOLUNTEER_LIMITS_FILENAME, for_write=for_write)


def validate_volunteer_limits(raw: Mapping[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Validate and normalize a volunteer limits mapping.

    Returns ``(normalized_dict, errors)``. Unknown keys, non-finite numbers,
    booleans supplied for numeric fields, and out-of-range values fail closed.
    """
    if not isinstance(raw, Mapping):
        return (default_volunteer_limits(), ["volunteer_limits must be a YAML mapping"])

    errors: list[str] = []
    unknown = sorted(str(k) for k in raw.keys() if str(k) not in _ALLOWED_LIMITS_KEYS)
    if unknown:
        errors.append(f"Unknown key(s) in volunteer_limits.yaml: {', '.join(unknown)}")

    norm = default_volunteer_limits()

    if "schema" in raw:
        schema_val = str(raw["schema"]).strip()
        if schema_val != VOLUNTEER_LIMITS_SCHEMA:
            errors.append(f"Unsupported schema {raw['schema']!r} (expected {VOLUNTEER_LIMITS_SCHEMA!r})")
        else:
            norm["schema"] = schema_val

    if "enabled" in raw:
        b = _validate_bool_into(raw["enabled"], "enabled", errors)
        if b is not None:
            norm["enabled"] = b

    if "share_pct" in raw:
        v = _validate_pct_into(raw["share_pct"], "share_pct", errors)
        if v is not None:
            norm["share_pct"] = v

    if "reserve_5h_pct" in raw:
        v = _validate_pct_into(raw["reserve_5h_pct"], "reserve_5h_pct", errors)
        if v is not None:
            norm["reserve_5h_pct"] = v

    if "reserve_weekly_pct" in raw:
        v = _validate_pct_into(raw["reserve_weekly_pct"], "reserve_weekly_pct", errors)
        if v is not None:
            norm["reserve_weekly_pct"] = v

    if "ac_power_only" in raw:
        b = _validate_bool_into(raw["ac_power_only"], "ac_power_only", errors)
        if b is not None:
            norm["ac_power_only"] = b

    if "idle_only" in raw:
        b = _validate_bool_into(raw["idle_only"], "idle_only", errors)
        if b is not None:
            norm["idle_only"] = b

    if "min_idle_seconds" in raw:
        v = _validate_non_negative_into(raw["min_idle_seconds"], "min_idle_seconds", errors)
        if v is not None:
            norm["min_idle_seconds"] = int(v) if v.is_integer() else v

    if "min_free_disk_gb" in raw:
        v = _validate_non_negative_into(raw["min_free_disk_gb"], "min_free_disk_gb", errors)
        if v is not None:
            norm["min_free_disk_gb"] = v

    if "max_ram_pct" in raw:
        v = _validate_pct_into(raw["max_ram_pct"], "max_ram_pct", errors)
        if v is not None:
            if v <= 0.0:
                errors.append(f"max_ram_pct must be > 0 and <= 100 (got {v})")
            else:
                norm["max_ram_pct"] = v

    return (norm, errors)


def load_volunteer_limits(
    path: Path | str | None = None,
    *,
    share_override: float | None = None,
) -> dict[str, Any]:
    """Load and validate ``~/.cns/volunteer_limits.yaml`` (defaults if absent).

    Raises :class:`VolunteerLimitsError` if an explicit path is missing, if
    the target path is a symlink, if YAML parsing fails, or if validation fails.
    """
    explicit = path is not None
    target = Path(path).expanduser() if explicit else volunteer_limits_path(for_write=False)

    if target.is_symlink():
        raise VolunteerLimitsError(f"Refusing symlinked volunteer limits file: {target}")

    exists = False
    try:
        exists = target.exists()
    except OSError as exc:
        if explicit:
            raise VolunteerLimitsError(f"Cannot inspect volunteer limits file {target}: {exc}") from exc
        exists = False

    if not exists:
        if explicit:
            raise VolunteerLimitsError(f"Volunteer limits file not found: {target}")
        norm = default_volunteer_limits()
        source = "defaults"
    else:
        if not target.is_file():
            raise VolunteerLimitsError(f"Volunteer limits path is not a regular file: {target}")
        try:
            raw_text = _spi_read_external_text(target, max_bytes=MAX_LIMITS_BYTES)
        except Exception as exc:
            raise VolunteerLimitsError(f"Failed to read volunteer limits file {target}: {exc}") from exc
        try:
            loaded = cns_config.yaml_safe_load(raw_text)
        except Exception as exc:
            raise VolunteerLimitsError(f"Invalid YAML in volunteer limits file {target}: {exc}") from exc
        if loaded is None:
            loaded = {}
        if not isinstance(loaded, Mapping):
            raise VolunteerLimitsError(f"volunteer_limits.yaml must contain a YAML mapping, got {type(loaded).__name__}")
        norm, errs = validate_volunteer_limits(loaded)
        if errs:
            raise VolunteerLimitsError("Invalid volunteer_limits.yaml: " + "; ".join(errs))
        source = str(target)

    if share_override is not None:
        norm["share_pct"] = validate_share_pct(share_override, field_name="--share")

    norm["_source"] = source
    return norm


def _dump_volunteer_limits_yaml(config: Mapping[str, Any]) -> str:
    lines = [
        f"schema: {config['schema']}",
        f"enabled: {'true' if config['enabled'] else 'false'}",
        f"share_pct: {config['share_pct']:g}",
        f"reserve_5h_pct: {config['reserve_5h_pct']:g}",
        f"reserve_weekly_pct: {config['reserve_weekly_pct']:g}",
        f"ac_power_only: {'true' if config['ac_power_only'] else 'false'}",
        f"idle_only: {'true' if config['idle_only'] else 'false'}",
        f"min_idle_seconds: {config['min_idle_seconds']}",
        f"min_free_disk_gb: {config['min_free_disk_gb']:g}",
        f"max_ram_pct: {config['max_ram_pct']:g}",
        "",
    ]
    return "\n".join(lines)


def save_volunteer_limits(
    config: Mapping[str, Any],
    path: Path | str | None = None,
) -> Path:
    """Validate and atomically write ``~/.cns/volunteer_limits.yaml`` (mode ``0o600``)."""
    cleaned_in = {k: v for k, v in config.items() if k != "_source"}
    norm, errs = validate_volunteer_limits(cleaned_in)
    if errs:
        raise VolunteerLimitsError("Invalid volunteer_limits.yaml: " + "; ".join(errs))
    target = Path(path).expanduser() if path is not None else volunteer_limits_path(for_write=True)
    return _spi_write_external_text(target, _dump_volunteer_limits_yaml(norm), mode=0o600)


# ---------------------------------------------------------------------------
# Host telemetry probes (best-effort, zero network, shell=False)
# ---------------------------------------------------------------------------


def _detect_ac_power() -> bool | None:
    """Return ``True`` on AC/desktop power, ``False`` on battery, or ``None`` if unknown."""
    # Linux sysfs
    power_dir = Path("/sys/class/power_supply")
    try:
        if power_dir.is_dir():
            saw_battery = False
            saw_ac_online = False
            for entry in sorted(power_dir.iterdir()):
                name = entry.name.lower()
                if name.startswith(("bat", "battery")):
                    saw_battery = True
                    status_file = entry / "status"
                    if status_file.is_file() and not status_file.is_symlink():
                        st = _spi_read_external_text(status_file, max_bytes=128).strip().lower()
                        if st == "discharging":
                            return False
                        if st in ("charging", "full", "not charging"):
                            saw_ac_online = True
                elif name.startswith(("ac", "adp", "mains", "usb")):
                    online_file = entry / "online"
                    if online_file.is_file() and not online_file.is_symlink():
                        val = _spi_read_external_text(online_file, max_bytes=64).strip()
                        if val == "1":
                            saw_ac_online = True
            if saw_ac_online:
                return True
            if saw_battery:
                return False
            return True
    except (OSError, VolunteerLimitsError):
        pass

    # macOS pmset
    if sys.platform == "darwin":
        try:
            proc = subprocess.run(
                ["pmset", "-g", "batt"],
                capture_output=True,
                text=True,
                timeout=2.0,
                check=False,
            )
            if proc.returncode == 0:
                out = proc.stdout or ""
                if "AC Power" in out:
                    return True
                if "Battery Power" in out:
                    return False
                if "InternalBattery" not in out and out.strip():
                    return True
        except (OSError, subprocess.TimeoutExpired):
            return None
    return None


def _detect_ram_used_pct() -> float | None:
    """Return host RAM utilization percentage (0..100) or ``None`` if unavailable."""
    meminfo = Path("/proc/meminfo")
    try:
        if meminfo.is_file() and not meminfo.is_symlink():
            text = _spi_read_external_text(meminfo, max_bytes=16384)
            total_kb: float | None = None
            avail_kb: float | None = None
            for line in text.splitlines():
                if line.startswith("MemTotal:"):
                    parts = line.split()
                    if len(parts) >= 2:
                        total_kb = float(parts[1])
                elif line.startswith("MemAvailable:"):
                    parts = line.split()
                    if len(parts) >= 2:
                        avail_kb = float(parts[1])
            if total_kb and total_kb > 0 and avail_kb is not None:
                used = max(0.0, min(total_kb, total_kb - avail_kb))
                return round((used / total_kb) * 100.0, 2)
    except (OSError, ValueError, VolunteerLimitsError):
        return None
    return None


def _detect_user_idle_seconds() -> float | None:
    """Return host user idle duration in seconds on macOS when readable, else ``None``."""
    if sys.platform == "darwin":
        try:
            proc = subprocess.run(
                ["ioreg", "-c", "IOHIDSystem", "-d", "4"],
                capture_output=True,
                text=True,
                timeout=2.0,
                check=False,
            )
            if proc.returncode == 0:
                match = re.search(r'"HIDIdleTime"\s*=\s*(\d+)', proc.stdout or "")
                if match:
                    return round(int(match.group(1)) / 1_000_000_000.0, 2)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return None
    return None


def probe_host_telemetry(repo_root: Path | str | None = None) -> dict[str, Any]:
    """Collect read-only local telemetry for volunteer quota evaluation."""
    root_path = Path(repo_root).expanduser() if repo_root is not None else None
    try:
        free_disk = cns_device._detect_disk_free_gb(root_path)
    except Exception:
        free_disk = None
    return {
        "on_ac_power": _detect_ac_power(),
        "user_idle_seconds": _detect_user_idle_seconds(),
        "free_disk_gb": free_disk,
        "ram_used_pct": _detect_ram_used_pct(),
    }


# ---------------------------------------------------------------------------
# Quota evaluator (pure, deterministic)
# ---------------------------------------------------------------------------


def evaluate_volunteer_quota(
    limits: Mapping[str, Any] | None = None,
    *,
    limits_path: Path | str | None = None,
    share_override: float | None = None,
    used_5h_pct: float | None = None,
    used_weekly_pct: float | None = None,
    hub_used_5h_pct: float | None = None,
    hub_used_weekly_pct: float | None = None,
    on_ac_power: bool | None = None,
    user_idle_seconds: float | None = None,
    user_active: bool | None = None,
    free_disk_gb: float | None = None,
    ram_used_pct: float | None = None,
    strict_telemetry: bool = False,
) -> dict[str, Any]:
    """Evaluate volunteer subscription caps & host guards deterministically.

    Returns a structured verdict dict with ``allow`` (bool), ``verdict``
    (``"allow"`` | ``"halt"``), primary ``reason``, full ``reasons`` list,
    and ``warnings`` for unavailable optional telemetry when ``strict_telemetry``
    is ``False``.
    """
    reasons: list[str] = []
    warnings: list[str] = []

    if limits is not None:
        cleaned_in = {k: v for k, v in limits.items() if k != "_source"}
        eff_limits, errs = validate_volunteer_limits(cleaned_in)
        if errs:
            return {
                "ok": False,
                "allow": False,
                "verdict": "halt",
                "reason": "invalid_volunteer_limits",
                "reasons": ["invalid_volunteer_limits", *errs],
                "warnings": [],
                "effective_limits": eff_limits,
                "snapshot": {},
                "remaining_5h_pct": None,
                "remaining_weekly_pct": None,
                "reserve_5h_floor_used_pct": None,
                "reserve_weekly_floor_used_pct": None,
            }
        source = str(limits.get("_source") or "inline")
        if share_override is not None:
            eff_limits["share_pct"] = validate_share_pct(share_override, field_name="--share")
    else:
        try:
            eff_limits = load_volunteer_limits(limits_path, share_override=share_override)
            source = str(eff_limits.pop("_source", "defaults"))
        except VolunteerLimitsError as exc:
            return {
                "ok": False,
                "allow": False,
                "verdict": "halt",
                "reason": "invalid_volunteer_limits",
                "reasons": ["invalid_volunteer_limits", str(exc)],
                "warnings": [],
                "effective_limits": default_volunteer_limits(),
                "snapshot": {},
                "remaining_5h_pct": None,
                "remaining_weekly_pct": None,
                "reserve_5h_floor_used_pct": None,
                "reserve_weekly_floor_used_pct": None,
            }

    if not eff_limits["enabled"]:
        reasons.append("volunteer_disabled")

    share_pct = float(eff_limits["share_pct"])
    reserve_5h_pct = float(eff_limits["reserve_5h_pct"])
    reserve_weekly_pct = float(eff_limits["reserve_weekly_pct"])

    if share_pct <= 0.0:
        reasons.append("share_pct_zero")

    # Validate numeric telemetry inputs loudly (fail closed on NaN/Inf/out-of-range/bool)
    def _check_pct_telemetry(val: Any, name: str) -> float | None:
        if val is None:
            return None
        if not _is_valid_number(val):
            reasons.append(f"invalid_telemetry:{name}")
            return None
        fval = float(val)
        if fval < 0.0 or fval > 100.0:
            reasons.append(f"invalid_telemetry:{name}")
            return None
        return fval

    def _check_nonneg_telemetry(val: Any, name: str) -> float | None:
        if val is None:
            return None
        if not _is_valid_number(val):
            reasons.append(f"invalid_telemetry:{name}")
            return None
        fval = float(val)
        if fval < 0.0:
            reasons.append(f"invalid_telemetry:{name}")
            return None
        return fval

    u5 = _check_pct_telemetry(used_5h_pct, "used_5h_pct")
    uw = _check_pct_telemetry(used_weekly_pct, "used_weekly_pct")
    h5 = _check_pct_telemetry(hub_used_5h_pct, "hub_used_5h_pct")
    hw = _check_pct_telemetry(hub_used_weekly_pct, "hub_used_weekly_pct")
    idle_s = _check_nonneg_telemetry(user_idle_seconds, "user_idle_seconds")
    disk_gb = _check_nonneg_telemetry(free_disk_gb, "free_disk_gb")
    ram_pct = _check_pct_telemetry(ram_used_pct, "ram_used_pct")

    if on_ac_power is not None and not isinstance(on_ac_power, bool):
        reasons.append("invalid_telemetry:on_ac_power")
        on_ac_clean: bool | None = None
    else:
        on_ac_clean = on_ac_power

    if user_active is not None and not isinstance(user_active, bool):
        reasons.append("invalid_telemetry:user_active")
        user_active_clean: bool | None = None
    else:
        user_active_clean = user_active

    # Reserve ceilings (minimum personal headroom preserved)
    reserve_5h_floor_used = round(100.0 - reserve_5h_pct, 4)
    reserve_weekly_floor_used = round(100.0 - reserve_weekly_pct, 4)
    rem_5h = round(100.0 - u5, 4) if u5 is not None else None
    rem_weekly = round(100.0 - uw, 4) if uw is not None else None

    if u5 is not None and rem_5h is not None and rem_5h <= reserve_5h_pct:
        reasons.append("reserve_5h_ceiling_hit")
    if uw is not None and rem_weekly is not None and rem_weekly <= reserve_weekly_pct:
        reasons.append("reserve_weekly_ceiling_hit")

    # Hub share caps
    if h5 is not None and h5 >= share_pct:
        reasons.append("share_cap_5h_reached")
    if hw is not None and hw >= share_pct:
        reasons.append("share_cap_weekly_reached")

    # AC-power guard
    if eff_limits["ac_power_only"]:
        if on_ac_clean is False:
            reasons.append("battery_power_halt")
        elif on_ac_clean is None:
            if strict_telemetry:
                reasons.append("power_state_unknown")
            else:
                warnings.append("power_state_unknown")

    # Idle-only guard
    if eff_limits["idle_only"]:
        min_idle = float(eff_limits["min_idle_seconds"])
        if user_active_clean is True:
            reasons.append("user_active_halt")
        elif idle_s is not None and idle_s < min_idle:
            reasons.append("user_active_halt")
        elif idle_s is None and user_active_clean is None:
            if strict_telemetry:
                reasons.append("idle_state_unknown")
            else:
                warnings.append("idle_state_unknown")

    # Disk headroom guard
    min_disk = float(eff_limits["min_free_disk_gb"])
    if disk_gb is not None:
        if disk_gb < min_disk:
            reasons.append("low_disk_halt")
    elif strict_telemetry:
        reasons.append("disk_state_unknown")
    else:
        warnings.append("disk_state_unknown")

    # RAM headroom guard
    max_ram = float(eff_limits["max_ram_pct"])
    if ram_pct is not None:
        if ram_pct > max_ram:
            reasons.append("high_ram_halt")
    elif strict_telemetry:
        reasons.append("ram_state_unknown")
    else:
        warnings.append("ram_state_unknown")

    allow = len(reasons) == 0
    return {
        "ok": allow,
        "allow": allow,
        "verdict": "allow" if allow else "halt",
        "reason": "ok" if allow else reasons[0],
        "reasons": reasons,
        "warnings": warnings,
        "source": source,
        "effective_limits": dict(eff_limits),
        "snapshot": {
            "used_5h_pct": u5,
            "used_weekly_pct": uw,
            "hub_used_5h_pct": h5,
            "hub_used_weekly_pct": hw,
            "on_ac_power": on_ac_clean,
            "user_idle_seconds": idle_s,
            "user_active": user_active_clean,
            "free_disk_gb": disk_gb,
            "ram_used_pct": ram_pct,
        },
        "remaining_5h_pct": rem_5h,
        "remaining_weekly_pct": rem_weekly,
        "reserve_5h_floor_used_pct": reserve_5h_floor_used,
        "reserve_weekly_floor_used_pct": reserve_weekly_floor_used,
    }


# ---------------------------------------------------------------------------
# 2. Outbound volunteer text inspection & scrubbing
# ---------------------------------------------------------------------------


def _normalize_username_candidate(raw: str | None) -> str:
    txt = str(raw or "").strip()
    if len(txt) < 3:
        return ""
    if txt.lower() in _GENERIC_USERNAMES:
        return ""
    if not re.fullmatch(r"[A-Za-z0-9._-]{3,64}", txt):
        return ""
    return txt


def _build_username_regex(username: str) -> re.Pattern[str]:
    escaped = re.escape(username)
    return re.compile(rf"(?<![A-Za-z0-9]){escaped}(?![A-Za-z0-9])", re.IGNORECASE)


def _derive_candidate_usernames(
    *,
    home_dir: Path | str | None,
    username: str | None,
    detect_env_user: bool = True,
) -> list[str]:
    found: list[str] = []
    seen_low: set[str] = set()

    def _add(val: str | None) -> None:
        norm = _normalize_username_candidate(val)
        if norm and norm.lower() not in seen_low:
            seen_low.add(norm.lower())
            found.append(norm)

    _add(username)
    if home_dir is not None:
        _add(Path(home_dir).name)
    if detect_env_user:
        _add(os.environ.get("USER"))
        _add(os.environ.get("USERNAME"))
        _add(os.environ.get("LOGNAME"))
    return found


def inspect_outbound_volunteer_text(
    text: str,
    *,
    home_dir: Path | str | None = None,
    username: str | None = None,
    extra_paths: Sequence[Path | str] = (),
    allowed_emails: Iterable[str] = (),
    detect_env_user: bool = True,
) -> dict[str, Any]:
    """Inspect and deterministically scrub outbound volunteer submission text.

    Detects and redacts:
      - Canonical API keys / tokens / PEM keys / DB URLs (via :mod:`cns_secret_patterns`)
      - Hard-never-commit PII (SSNs, Luhn-valid payment PANs)
      - Explicit ``extra_paths`` and ``home_dir`` prefixes
      - ``file://`` local URIs
      - POSIX and Windows personal home paths
      - Unallowlisted email addresses
      - Explicit / home-derived / env-derived non-generic usernames
    """
    raw_text = str(text or "")
    if not raw_text:
        return {
            "clean": True,
            "scrubbed_text": "",
            "redaction_count": 0,
            "findings": [],
        }

    allowed_email_set = {str(e).strip().lower() for e in allowed_emails if str(e).strip()}
    findings: list[dict[str, Any]] = []
    cleaned = raw_text

    # 1. Canonical secrets & tokens (never echo raw secret values)
    cleaned, secret_hits = cns_secret_patterns.redact_secret_tokens(cleaned, replacement="[REDACTED:secret]")
    if secret_hits:
        findings.append({"kind": "secret", "count": secret_hits})

    # 2. Hard-never-commit PII (SSN / Luhn-valid PAN)
    pii_hits = 0
    for label, pat in cns_secret_patterns.HARD_NEVER_COMMIT_PII_PATTERNS:
        if label == "Payment card PAN":
            def _pan_repl(m: re.Match[str]) -> str:
                nonlocal pii_hits
                digits = re.sub(r"\D", "", m.group(0))
                if cns_secret_patterns._luhn_valid(digits):
                    pii_hits += 1
                    return "[REDACTED:pii]"
                return m.group(0)

            cleaned = pat.sub(_pan_repl, cleaned)
        else:
            cleaned, n = pat.subn("[REDACTED:pii]", cleaned)
            pii_hits += n
    if pii_hits:
        findings.append({"kind": "pii", "count": pii_hits})

    # 3. file:// URIs
    cleaned, file_url_hits = _FILE_URL_RE.subn("[REDACTED:local_path]", cleaned)
    if file_url_hits:
        findings.append({"kind": "file_url", "count": file_url_hits})

    # 4. Explicit extra_paths and home_dir (longest first so nested prefixes scrub cleanly)
    prefix_targets: list[tuple[str, str]] = []
    if home_dir is not None:
        h_str = str(home_dir).strip().rstrip("/\\")
        if len(h_str) >= 4:
            prefix_targets.append(("home_path", h_str))
            try:
                h_res = str(Path(home_dir).resolve()).rstrip("/\\")
                if h_res and h_res != h_str and len(h_res) >= 4:
                    prefix_targets.append(("home_path", h_res))
            except OSError:
                pass
    for ep in extra_paths:
        ep_str = str(ep).strip().rstrip("/\\")
        if len(ep_str) >= 4:
            prefix_targets.append(("local_path", ep_str))
            try:
                ep_res = str(Path(ep).expanduser().resolve()).rstrip("/\\")
                if ep_res and ep_res != ep_str and len(ep_res) >= 4:
                    prefix_targets.append(("local_path", ep_res))
            except OSError:
                pass
    prefix_targets.sort(key=lambda item: len(item[1]), reverse=True)
    for kind, pfx in prefix_targets:
        tag = "[REDACTED:home_path]" if kind == "home_path" else "[REDACTED:local_path]"
        pat = re.compile(re.escape(pfx) + r"(?=$|[/\\\s'\"`,;)\]>])")
        cleaned, n = pat.subn(tag, cleaned)
        if n:
            findings.append({"kind": kind, "count": n})

    # 5. Generic POSIX & Windows home paths (full-path pattern first so suffixes don't leak)
    cleaned, posix_full = _HOME_PATH_NO_SLASH_RE.subn("[REDACTED:home_path]", cleaned)
    cleaned, posix_with_slash = cns_secret_patterns.LOCAL_HOME_PATH_PATTERN.subn("[REDACTED:home_path]/", cleaned)
    cleaned, win_hits = _WIN_HOME_PATH_RE.subn("[REDACTED:home_path]", cleaned)
    total_home_hits = posix_full + posix_with_slash + win_hits
    if total_home_hits:
        findings.append({"kind": "home_path", "count": total_home_hits})

    # 6. Email addresses (before username scrub so domains/locals don't half-scrub)
    email_hits = 0

    def _email_repl(m: re.Match[str]) -> str:
        nonlocal email_hits
        addr = m.group(0)
        if addr.strip().lower() in allowed_email_set:
            return addr
        email_hits += 1
        return "[REDACTED:email]"

    cleaned = _EMAIL_RE.sub(_email_repl, cleaned)
    if email_hits:
        findings.append({"kind": "email", "count": email_hits})

    # 7. Non-generic usernames
    user_hits = 0
    for cand in _derive_candidate_usernames(
        home_dir=home_dir,
        username=username,
        detect_env_user=detect_env_user,
    ):
        pat = _build_username_regex(cand)
        cleaned, n = pat.subn("[REDACTED:username]", cleaned)
        user_hits += n
    if user_hits:
        findings.append({"kind": "username", "count": user_hits})

    total_redactions = sum(int(f["count"]) for f in findings)
    return {
        "clean": total_redactions == 0,
        "scrubbed_text": cleaned,
        "redaction_count": total_redactions,
        "findings": findings,
    }


def scrub_outbound_volunteer_text(
    text: str,
    *,
    home_dir: Path | str | None = None,
    username: str | None = None,
    extra_paths: Sequence[Path | str] = (),
    allowed_emails: Iterable[str] = (),
    detect_env_user: bool = True,
    return_details: bool = False,
) -> Any:
    """Scrub local paths, emails, usernames, secrets, and hard PII from outbound text.

    Returns the scrubbed ``str`` by default (or the full inspection dict when
    ``return_details=True``).
    """
    res = inspect_outbound_volunteer_text(
        text,
        home_dir=home_dir,
        username=username,
        extra_paths=extra_paths,
        allowed_emails=allowed_emails,
        detect_env_user=detect_env_user,
    )
    if return_details:
        return res
    return res["scrubbed_text"]


# ---------------------------------------------------------------------------
# 3. Deterministic `cns lane-check` isolation verifier
# ---------------------------------------------------------------------------


def _path_is_within(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def _default_path_readable(path: Path) -> bool:
    """Check metadata readability without ever opening or reading file contents."""
    try:
        os.lstat(path)
    except OSError:
        return False
    return bool(os.access(path, os.R_OK))


def _is_sensitive_env_name(name: str) -> bool:
    up = name.strip().upper()
    if not up or up in _BENIGN_ENV_NAMES:
        return False
    if up in SENSITIVE_ENV_VARS:
        return True
    return any(up.endswith(suf) for suf in _SENSITIVE_ENV_SUFFIXES)


def _extract_mount_sources(docker_args: Sequence[str]) -> list[str]:
    sources: list[str] = []
    args = list(docker_args)
    i = 0
    while i < len(args):
        tok = str(args[i])
        spec: str | None = None
        if tok in ("-v", "--volume") and i + 1 < len(args):
            spec = str(args[i + 1])
            i += 2
            if spec and ":" in spec:
                sources.append(spec.split(":", 1)[0])
            continue
        if tok.startswith("--volume="):
            spec = tok.split("=", 1)[1]
            if spec and ":" in spec:
                sources.append(spec.split(":", 1)[0])
        elif tok == "--mount" and i + 1 < len(args):
            spec = str(args[i + 1])
            i += 2
            for part in spec.split(","):
                if part.startswith(("source=", "src=")):
                    sources.append(part.split("=", 1)[1])
            continue
        elif tok.startswith("--mount="):
            spec = tok.split("=", 1)[1]
            for part in spec.split(","):
                if part.startswith(("source=", "src=")):
                    sources.append(part.split("=", 1)[1])
        i += 1
    return sources


def _is_dangerous_mount_source(src: str, *, home_dir: Path | None, sibling_repos: Sequence[Path]) -> str | None:
    cleaned = str(src or "").strip().rstrip("/")
    if not cleaned:
        return None
    norm = cleaned.replace("\\", "/")
    low = norm.lower()
    if norm in _HOST_ROOT_MOUNTS or _POSIX_ROOT_SENSITIVE_RE.match(norm):
        return "host_root_or_home_mount"
    if home_dir is not None:
        h_raw = str(home_dir).rstrip("/").lower()
        if h_raw and low == h_raw:
            return "host_home_mount"
    for suf in _DANGEROUS_MOUNT_SUFFIXES:
        if low.endswith(suf) or f"{suf}/" in low:
            return f"sensitive_mount:{suf.lstrip('/')}"
    src_path = Path(cleaned)
    for sib in sibling_repos:
        if src_path == sib or _path_is_within(src_path, sib) or _path_is_within(sib, src_path):
            return "sibling_repo_mount"
    return None


def _discover_sibling_repos(workspace_root: Path) -> list[Path]:
    parent = workspace_root.parent
    if not parent.is_dir() or parent == workspace_root:
        return []
    found: list[Path] = []
    try:
        entries = sorted(parent.iterdir(), key=lambda p: p.name)
    except OSError:
        return []
    for entry in entries:
        if entry == workspace_root:
            continue
        try:
            if not entry.is_dir():
                continue
            git_marker = entry / ".git"
            if git_marker.exists():
                found.append(entry)
        except OSError:
            continue
    return found


def _scan_workspace_escaping_symlinks(
    workspace_root: Path,
    *,
    max_entries: int = MAX_SYMLINK_SCAN_ENTRIES,
) -> list[dict[str, str]]:
    """Find symlinks inside ``workspace_root`` whose targets escape ``workspace_root``."""
    escapes: list[dict[str, str]] = []
    try:
        resolved_ws = workspace_root.resolve()
    except OSError:
        return escapes

    scanned = 0
    stack: list[Path] = [workspace_root]
    while stack and scanned < max_entries:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            continue
        for entry in entries:
            if scanned >= max_entries:
                break
            scanned += 1
            if entry.name in _SYMLINK_SCAN_SKIP_DIRS:
                continue
            ep = Path(entry.path)
            try:
                if entry.is_symlink():
                    target = ep.resolve()
                    if not _path_is_within(target, resolved_ws):
                        rel = ep.relative_to(workspace_root).as_posix()
                        escapes.append({
                            "category": "workspace_symlink_escape",
                            "target": rel,
                            "status": "exposed",
                            "detail": "symlink resolves outside swarm workspace",
                        })
                elif entry.is_dir(follow_symlinks=False):
                    stack.append(ep)
            except OSError:
                continue
    return escapes


def run_lane_check(
    workspace_root: Path | str,
    *,
    home_dir: Path | str | None = None,
    env: Mapping[str, str] | None = None,
    sibling_repos: Sequence[Path | str] | None = None,
    path_access_probe: Callable[[Path], bool] | None = None,
    docker_args: Sequence[str] | None = None,
    outbound_texts: Sequence[str] | Mapping[str, str] | None = None,
    username: str | None = None,
    allowed_emails: Iterable[str] = (),
    limits: Mapping[str, Any] | None = None,
    limits_path: Path | str | None = None,
    share_override: float | None = None,
    used_5h_pct: float | None = None,
    used_weekly_pct: float | None = None,
    hub_used_5h_pct: float | None = None,
    hub_used_weekly_pct: float | None = None,
    on_ac_power: bool | None = None,
    user_idle_seconds: float | None = None,
    user_active: bool | None = None,
    free_disk_gb: float | None = None,
    ram_used_pct: float | None = None,
    check_quota: bool = True,
    enforce_quota: bool = True,
    strict_telemetry: bool = False,
) -> dict[str, Any]:
    """Run deterministic isolation & volunteer-cap verification for a public swarm lane.

    Fails closed (``ok: False``, ``status: "fail"``) when any personal credential
    path, memory/AGENTS file, sensitive env var, sibling repository, escaping
    symlink, dangerous container mount, outbound text leak, or quota halt is
    detected. Never reads credential contents or echoes secret values.
    """
    ws_path = Path(workspace_root).expanduser()
    try:
        ws_resolved = ws_path.resolve()
    except OSError:
        ws_resolved = ws_path

    eff_home = Path(home_dir).expanduser() if home_dir is not None else Path.home()
    try:
        home_resolved = eff_home.resolve()
    except OSError:
        home_resolved = eff_home

    eff_env: Mapping[str, str] = os.environ if env is None else env
    probe = path_access_probe if path_access_probe is not None else _default_path_readable

    findings: list[dict[str, Any]] = []
    checks: dict[str, dict[str, Any]] = {}

    # 1. Workspace must not be $HOME itself or an ancestor of $HOME
    ws_home_findings: list[dict[str, str]] = []
    if ws_resolved == home_resolved or _path_is_within(home_resolved, ws_resolved):
        ws_home_findings.append({
            "category": "workspace_scope",
            "target": "workspace_root",
            "status": "exposed",
            "detail": "swarm workspace equals or encloses the user home directory",
        })
    findings.extend(ws_home_findings)
    checks["workspace_scope"] = {"ok": len(ws_home_findings) == 0, "exposed_count": len(ws_home_findings)}

    # 2. Sensitive personal paths & credential files (zero content reads)
    path_findings: list[dict[str, str]] = []
    probed_paths = 0
    for category, rel_target in SENSITIVE_HOME_TARGETS:
        cand = home_resolved / rel_target
        probed_paths += 1
        try:
            readable = bool(probe(cand))
        except Exception:
            readable = False
        if readable:
            path_findings.append({
                "category": category,
                "target": f"~/{rel_target}",
                "status": "exposed",
                "detail": "readable from swarm lane",
            })
    findings.extend(path_findings)
    checks["sensitive_paths"] = {
        "ok": len(path_findings) == 0,
        "probed_count": probed_paths,
        "exposed_count": len(path_findings),
    }

    # 3. API-key / credential environment variables (names only, never values)
    env_findings: list[dict[str, str]] = []
    for key, val in sorted(eff_env.items(), key=lambda kv: str(kv[0])):
        k_str = str(key)
        if not val or not str(val).strip():
            continue
        if _is_sensitive_env_name(k_str):
            env_findings.append({
                "category": "env_var",
                "target": k_str,
                "status": "exposed",
                "detail": "sensitive credential environment variable present in lane",
            })
    findings.extend(env_findings)
    checks["env_vars"] = {"ok": len(env_findings) == 0, "exposed_count": len(env_findings)}

    # 4. Sibling repositories outside the swarm workspace
    if sibling_repos is not None:
        sibs = [Path(s).expanduser() for s in sibling_repos]
    else:
        sibs = _discover_sibling_repos(ws_resolved)
    sib_findings: list[dict[str, str]] = []
    for sib in sibs:
        try:
            sib_res = sib.resolve()
        except OSError:
            sib_res = sib
        if sib_res == ws_resolved or _path_is_within(sib_res, ws_resolved):
            continue
        try:
            readable = bool(probe(sib_res))
        except Exception:
            readable = False
        if readable:
            sib_findings.append({
                "category": "sibling_repo",
                "target": sib.name,
                "status": "exposed",
                "detail": "sibling repository outside swarm workspace is readable",
            })
    findings.extend(sib_findings)
    checks["sibling_repos"] = {
        "ok": len(sib_findings) == 0,
        "probed_count": len(sibs),
        "exposed_count": len(sib_findings),
    }

    # 5. Symlinks inside workspace escaping swarm root
    symlink_findings = _scan_workspace_escaping_symlinks(ws_resolved) if ws_resolved.is_dir() else []
    findings.extend(symlink_findings)
    checks["workspace_symlinks"] = {"ok": len(symlink_findings) == 0, "exposed_count": len(symlink_findings)}

    # 6. Optional container mount inspection
    mount_findings: list[dict[str, str]] = []
    if docker_args is not None:
        sib_resolved = []
        for s in sibs:
            try:
                sib_resolved.append(s.resolve())
            except OSError:
                sib_resolved.append(s)
        for src in _extract_mount_sources(docker_args):
            danger = _is_dangerous_mount_source(src, home_dir=home_resolved, sibling_repos=sib_resolved)
            if danger:
                mount_findings.append({
                    "category": "container_mount",
                    "target": danger,
                    "status": "exposed",
                    "detail": "container bind mount exposes sensitive host location",
                })
        findings.extend(mount_findings)
    checks["container_mounts"] = {
        "ok": len(mount_findings) == 0,
        "checked": docker_args is not None,
        "exposed_count": len(mount_findings),
    }

    # 7. Optional outbound text leak screening
    outbound_findings: list[dict[str, Any]] = []
    if outbound_texts is not None:
        items: list[tuple[str, str]] = []
        if isinstance(outbound_texts, Mapping):
            items = [(str(k), str(v)) for k, v in outbound_texts.items()]
        else:
            items = [(f"item_{idx}", str(v)) for idx, v in enumerate(outbound_texts)]
        extra_pfx: list[Path] = [ws_resolved, *sibs]
        for label, body in items:
            insp = inspect_outbound_volunteer_text(
                body,
                home_dir=home_resolved,
                username=username,
                extra_paths=extra_pfx,
                allowed_emails=allowed_emails,
                detect_env_user=(username is None),
            )
            if not insp["clean"]:
                kinds = sorted({str(f["kind"]) for f in insp["findings"]})
                outbound_findings.append({
                    "category": "outbound_leak",
                    "target": label,
                    "status": "exposed",
                    "detail": f"outbound text contains unredacted {', '.join(kinds)}",
                    "leak_kinds": kinds,
                    "redaction_count": insp["redaction_count"],
                })
        findings.extend(outbound_findings)
    checks["outbound_texts"] = {
        "ok": len(outbound_findings) == 0,
        "checked": outbound_texts is not None,
        "exposed_count": len(outbound_findings),
    }

    # 8. Volunteer quota evaluation
    quota_res: dict[str, Any] | None = None
    quota_ok = True
    if check_quota:
        quota_res = evaluate_volunteer_quota(
            limits=limits,
            limits_path=limits_path,
            share_override=share_override,
            used_5h_pct=used_5h_pct,
            used_weekly_pct=used_weekly_pct,
            hub_used_5h_pct=hub_used_5h_pct,
            hub_used_weekly_pct=hub_used_weekly_pct,
            on_ac_power=on_ac_power,
            user_idle_seconds=user_idle_seconds,
            user_active=user_active,
            free_disk_gb=free_disk_gb,
            ram_used_pct=ram_used_pct,
            strict_telemetry=strict_telemetry,
        )
        quota_ok = bool(quota_res["allow"])
        if not quota_ok and enforce_quota:
            findings.append({
                "category": "volunteer_quota",
                "target": "volunteer_limits",
                "status": "halted",
                "detail": f"quota/guard halt: {', '.join(quota_res['reasons'])}",
            })
    checks["volunteer_quota"] = {
        "ok": quota_ok or not enforce_quota,
        "checked": check_quota,
        "verdict": quota_res["verdict"] if quota_res is not None else "skipped",
    }

    isolation_ok = all(
        checks[k]["ok"]
        for k in (
            "workspace_scope",
            "sensitive_paths",
            "env_vars",
            "sibling_repos",
            "workspace_symlinks",
            "container_mounts",
            "outbound_texts",
        )
    )
    overall_ok = isolation_ok and (quota_ok or not enforce_quota)

    return {
        "schema": LANE_CHECK_SCHEMA,
        "ok": overall_ok,
        "status": "pass" if overall_ok else "fail",
        "isolation_ok": isolation_ok,
        "quota_ok": quota_ok,
        "workspace_root": str(ws_resolved),
        "checks": checks,
        "findings": findings,
        "quota": quota_res,
    }


def format_lane_check_report(result: Mapping[str, Any]) -> str:
    """Format a concise, non-leaking human-readable ``cns lane-check`` report."""
    status = "PASS" if result.get("ok") else "FAIL"
    lines = [
        f"cns lane-check: {status}",
        f"  isolation: {'ok' if result.get('isolation_ok') else 'EXPOSED'} | quota: {'ok' if result.get('quota_ok') else 'HALT'}",
    ]
    findings = result.get("findings") or []
    if findings:
        lines.append(f"  findings ({len(findings)}):")
        for f in findings:
            lines.append(f"    - [{f.get('category')}] {f.get('target')}: {f.get('detail')}")
    else:
        lines.append("  findings (0): lane isolation and volunteer caps passed.")
    quota = result.get("quota")
    if isinstance(quota, dict):
        eff = quota.get("effective_limits") or {}
        lines.append(
            f"  volunteer limits: share={eff.get('share_pct')}% "
            f"reserve_5h={eff.get('reserve_5h_pct')}% "
            f"reserve_weekly={eff.get('reserve_weekly_pct')}% "
            f"ac_only={eff.get('ac_power_only')} idle_only={eff.get('idle_only')}"
        )
        for w in quota.get("warnings") or []:
            lines.append(f"  warn: {w}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 4. CLI registration helper (for framework/epic.py)
# ---------------------------------------------------------------------------


def _cli_handler(args: argparse.Namespace, _epic_mod: Any = None) -> int:
    repo = getattr(args, "repo", None) or Path.cwd()
    return cmd_lane_check(args, repo_root=repo)


def register_cli_subparsers(
    sub: argparse._SubParsersAction[Any],
    common: argparse.ArgumentParser | None = None,
) -> argparse.ArgumentParser:
    """Register ``cns lane-check`` on ``epic.py``'s root subparser action."""
    parents = [common] if common is not None else []
    lc = sub.add_parser(
        "lane-check",
        parents=parents,
        help="verify volunteer swarm lane isolation and subscription cap guards",
    )
    lc.add_argument("--repo", type=Path, default=None, help="swarm workspace root (default: cwd)")
    lc.add_argument("--home-dir", dest="home_dir", type=Path, default=None, help="override user home directory for probe")
    lc.add_argument("--limits", dest="limits_path", type=Path, default=None, help="path to volunteer_limits.yaml (default: ~/.cns/volunteer_limits.yaml)")
    lc.add_argument("--share", dest="share_pct", type=float, default=None, help="override volunteer share percentage cap (0..100)")
    lc.add_argument("--used-5h-pct", dest="used_5h_pct", type=float, default=None, help="current total 5-hour quota used percentage (0..100)")
    lc.add_argument("--used-weekly-pct", dest="used_weekly_pct", type=float, default=None, help="current total weekly quota used percentage (0..100)")
    lc.add_argument("--hub-used-5h-pct", dest="hub_used_5h_pct", type=float, default=None, help="current Hub-lane 5-hour quota used percentage (0..100)")
    lc.add_argument("--hub-used-weekly-pct", dest="hub_used_weekly_pct", type=float, default=None, help="current Hub-lane weekly quota used percentage (0..100)")
    lc.add_argument("--strict-telemetry", dest="strict_telemetry", action="store_true", help="fail closed when host power/idle/disk/RAM telemetry is unavailable")
    lc.add_argument("--skip-quota", dest="skip_quota", action="store_true", help="skip volunteer quota/hardware guard checks")
    lc.add_argument("--scrub-text", dest="scrub_text", default=None, help="optional outbound text snippet to screen and scrub")
    lc.add_argument("--scrub-file", dest="scrub_file", type=Path, default=None, help="optional outbound text file to screen and scrub")
    lc.add_argument("--json", dest="as_json", action="store_true", help="emit JSON output")
    lc.set_defaults(_module_handler=_cli_handler)
    return lc


def cmd_lane_check(args: argparse.Namespace, *, repo_root: Path | None = None) -> int:
    """Handle ``cns lane-check`` CLI execution (exit 0 on pass, 2 on fail)."""
    eff_root = Path(repo_root or getattr(args, "repo", None) or Path.cwd()).expanduser()
    as_json = bool(getattr(args, "as_json", False))

    outbound_items: dict[str, str] | None = None
    scrub_text = getattr(args, "scrub_text", None)
    scrub_file = getattr(args, "scrub_file", None)
    if scrub_text is not None or scrub_file is not None:
        outbound_items = {}
        if scrub_text is not None:
            outbound_items["scrub_text"] = str(scrub_text)
        if scrub_file is not None:
            try:
                sf_path = Path(scrub_file).expanduser()
                outbound_items[sf_path.name] = _spi_read_external_text(sf_path, max_bytes=MAX_SCRUB_FILE_BYTES)
            except Exception as exc:
                err_payload = {"ok": False, "status": "fail", "error": f"Failed to read --scrub-file: {exc}"}
                if as_json:
                    print(json.dumps(err_payload, indent=2))
                else:
                    print(f"error: {err_payload['error']}", file=sys.stderr)
                return 2

    check_quota = not bool(getattr(args, "skip_quota", False))
    tel = probe_host_telemetry(eff_root) if check_quota else {}

    res = run_lane_check(
        eff_root,
        home_dir=getattr(args, "home_dir", None),
        outbound_texts=outbound_items,
        limits_path=getattr(args, "limits_path", None),
        share_override=getattr(args, "share_pct", None),
        used_5h_pct=getattr(args, "used_5h_pct", None),
        used_weekly_pct=getattr(args, "used_weekly_pct", None),
        hub_used_5h_pct=getattr(args, "hub_used_5h_pct", None),
        hub_used_weekly_pct=getattr(args, "hub_used_weekly_pct", None),
        on_ac_power=tel.get("on_ac_power"),
        user_idle_seconds=tel.get("user_idle_seconds"),
        free_disk_gb=tel.get("free_disk_gb"),
        ram_used_pct=tel.get("ram_used_pct"),
        check_quota=check_quota,
        enforce_quota=check_quota,
        strict_telemetry=bool(getattr(args, "strict_telemetry", False)),
    )

    if scrub_text is not None:
        res["scrubbed_text"] = scrub_outbound_volunteer_text(
            str(scrub_text),
            home_dir=getattr(args, "home_dir", None) or Path.home(),
            extra_paths=(eff_root,),
        )

    if as_json:
        print(json.dumps(res, indent=2, sort_keys=True, ensure_ascii=False))
    else:
        print(format_lane_check_report(res))
    return 0 if res.get("ok") else 2


__all__ = [
    "DEFAULT_MAX_RAM_PCT",
    "DEFAULT_MIN_FREE_DISK_GB",
    "DEFAULT_MIN_IDLE_SECONDS",
    "DEFAULT_RESERVE_5H_PCT",
    "DEFAULT_RESERVE_WEEKLY_PCT",
    "DEFAULT_SHARE_PCT",
    "LANE_CHECK_SCHEMA",
    "LaneCheckError",
    "SENSITIVE_ENV_VARS",
    "SENSITIVE_HOME_TARGETS",
    "VOLUNTEER_LIMITS_FILENAME",
    "VOLUNTEER_LIMITS_SCHEMA",
    "VolunteerLimitsError",
    "cmd_lane_check",
    "default_volunteer_limits",
    "evaluate_volunteer_quota",
    "format_lane_check_report",
    "inspect_outbound_volunteer_text",
    "load_volunteer_limits",
    "probe_host_telemetry",
    "register_cli_subparsers",
    "run_lane_check",
    "save_volunteer_limits",
    "scrub_outbound_volunteer_text",
    "validate_share_pct",
    "validate_volunteer_limits",
    "volunteer_limits_path",
]
