"""Credential-scrubbed declarative runner registry for opt-in ``modules/autopilot/``.

Pure Python 3.9+ stdlib (+ optional PyYAML via ``cns_autopilot_kernel``).
ZERO LLM SDKs, ZERO network imports, ZERO ``shell=True``, ZERO dynamic ``importlib``,
and ZERO edits to ``framework/``.

Security guarantees:
  - Built-in declarative runners (``dry-run``, ``mock``, ``claude-code``, ``codex``,
    ``antigravity``, ``opencode``) plus ``custom-local`` / custom runners loaded
    STRICTLY from gitignored ``~/.eos/autopilot_profiles/`` or
    ``.eos-local/autopilot_runners.json`` (never from tracked repo files).
  - Child environment strictly scrubbed against
    ``cns_autopilot_kernel.FORBIDDEN_CREDENTIAL_ENVS`` and secret env suffixes.
  - Hard argv validator (``validate_runner_argv``) rejecting autonomous
    ``git push``, ``push --force``, ``--no-verify``, ``rm -rf``, ``reset --hard``,
    and human-only escape flags.
"""

from __future__ import annotations

import errno
import json
import logging
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import uuid
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

_HERE = Path(__file__).resolve().parent
for _cand in (_HERE.parent.parent, _HERE.parent.parent / "framework"):
    if (_cand / "cns_autopilot_kernel.py").is_file():
        if str(_cand) not in sys.path:
            sys.path.insert(0, str(_cand))
        break

import cns_autopilot_kernel  # noqa: E402

try:
    import yaml  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover - optional PyYAML fallback
    try:
        import cns_yaml_fallback as yaml  # type: ignore[no-redef]
    except ImportError:
        yaml = None  # type: ignore[assignment]


class AutopilotRunnerError(RuntimeError):
    """Base error for Autopilot declarative runner loading or launching."""


class AutopilotRunnerValidationError(ValueError, AutopilotRunnerError):
    """Raised when runner config, argv, env, or path validation fails."""


class AutopilotRunnerNotFoundError(FileNotFoundError, AutopilotRunnerError):
    """Raised when a runner executable cannot be found on PATH."""


_LOGGER = logging.getLogger(__name__)


BUILTIN_RUNNER_NAMES: tuple[str, ...] = (
    "dry-run",
    "mock",
    "claude-code",
    "codex",
    "antigravity",
    "opencode",
)
PRESET_RUNNER_NAMES: tuple[str, ...] = (
    "cursor-agent",
    "ollama",
    "antigravity-remote",
    "claude-cloud",
    "codex-cloud",
    "cursor-cloud",
)
VALID_EXECUTION_ENVS: tuple[str, ...] = ("local", "cloud")
VALID_DELIVERY_MODES: tuple[str, ...] = ("worktree_sync", "remote_submit")

FORBIDDEN_HUMAN_ONLY_FLAGS: frozenset[str] = cns_autopilot_kernel.FORBIDDEN_HUMAN_ONLY_FLAGS

_FORBIDDEN_EXECUTABLES: frozenset[str] = frozenset({"sudo", "su", "doas"})
_FORBIDDEN_SHELL_WRAPPERS: frozenset[str] = frozenset(
    {"sh", "bash", "zsh", "dash", "ksh", "fish", "cmd", "cmd.exe", "powershell", "pwsh"}
)
_FORBIDDEN_ENV_SUFFIXES: tuple[str, ...] = (
    "_TOKEN",
    "_SECRET",
    "_API_KEY",
    "_PASSWORD",
    "_PRIVATE_KEY",
    "_CREDENTIALS",
)
SAFE_EOS_INTERNAL_ENV_KEYS: frozenset[str] = frozenset({"CNS_RUN_TOKEN"})
SAFE_PROXY_URL_ENV_KEYS: frozenset[str] = frozenset(
    {
        "OPENAI_BASE_URL",
        "OPENAI_API_BASE",
        "ANTHROPIC_BASE_URL",
        "CNS_LLM_PROXY_URL",
    }
)
SAFE_PERSONA_MODEL_ENV_KEYS: frozenset[str] = frozenset(
    {
        "CNS_PERSONA",
        "CNS_PERSONA_CAN_EDIT_CODE",
        "CNS_MODEL_PROFILE",
        "CNS_MODEL_PROVIDER",
        "CNS_MODEL_ID",
        "CNS_MODEL_FAMILY",
    }
)
SAFE_WORKER_ENVELOPE_ENV_KEYS: frozenset[str] = frozenset(
    {
        "CNS_ATTEMPT_TIMEOUT_SECONDS",
        "CNS_CAMPAIGN_ELAPSED_SECONDS",
        "CNS_CAMPAIGN_WALL_CAP_SECONDS",
        "CNS_SPEND_BAND",
    }
)
# Never expose per-turn token countdowns or cross-scope global spend to worker children.
_FORBIDDEN_WORKER_ENVELOPE_ENV_KEYS: frozenset[str] = frozenset(
    {
        "CNS_REMAINING_TOKENS",
        "CNS_TOKENS_REMAINING",
        "CNS_TOKEN_COUNTDOWN",
        "CNS_TOKENS_LEFT",
        "CNS_TOKEN_BUDGET_REMAINING",
        "CNS_SPENT_USD_24H",
        "CNS_GLOBAL_SPENT_USD",
        "CNS_GLOBAL_SPENT_USD_24H",
        "SPENT_USD_24H",
    }
)


def normalize_worker_spend_band(spend_band: str | None) -> str:
    """Clamp spend band to worker-facing ``green`` | ``yellow`` | ``red`` (fail-closed)."""
    raw = str(spend_band or "").strip().lower()
    if raw == "green":
        return "green"
    if raw in ("yellow", "amber", "orange"):
        return "yellow"
    return "red"


def _format_wall_clock_env_value(raw: float | int | None) -> str | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val) or val < 0.0:
        return None
    if val == int(val):
        return str(int(val))
    return f"{val:.1f}"

_RUNNER_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _build_minimal_safe_path(home: Path | str | None = None) -> str:
    """Build fallback PATH including user CLI bin (~/.local/bin) and standard system dirs."""
    base_home = Path(home).expanduser() if home else Path.home()
    entries = (
        str(base_home / ".local" / "bin"),
        "/opt/homebrew/bin",
        "/usr/local/bin",
        "/usr/bin",
        "/bin",
    )
    deduped: list[str] = []
    for entry in entries:
        if entry and entry not in deduped:
            deduped.append(entry)
    return os.pathsep.join(deduped)


_MINIMAL_SAFE_PATH = _build_minimal_safe_path()


def _has_control_chars(value: str, *, allow_whitespace_controls: bool = False) -> bool:
    return cns_autopilot_kernel._has_control_chars(
        value, allow_whitespace_controls=allow_whitespace_controls
    )


def _global_eos_dir() -> Path:
    try:
        return cns_autopilot_kernel._ensure_safe_global_eos_dir(create=False)
    except cns_autopilot_kernel.AutopilotPolicyError as exc:
        raise AutopilotRunnerValidationError(str(exc)) from exc


def validate_runner_name(name: str) -> str:
    """Validate a runner identifier against traversal, whitespace, and control chars."""
    clean = str(name or "").strip()
    if not clean:
        raise AutopilotRunnerValidationError("Runner name must not be empty")
    if "\x00" in clean or "/" in clean or "\\" in clean or ".." in clean or _has_control_chars(clean):
        raise AutopilotRunnerValidationError(f"Unsafe runner name {name!r}")
    if not _RUNNER_NAME_RE.fullmatch(clean):
        raise AutopilotRunnerValidationError(f"Invalid runner name {name!r}")
    return clean


def _assert_safe_gitignored_file(
    candidate: Path,
    *,
    boundary_root: Path,
    label: str,
    strict_permissions: bool = False,
) -> Path:
    if os.path.islink(str(boundary_root)) or boundary_root.is_symlink():
        raise AutopilotRunnerValidationError(f"Refusing symlinked directory for {label}: {boundary_root}")
    real_boundary = Path(os.path.realpath(str(boundary_root)))
    cur = candidate
    for _ in range(32):
        if os.path.islink(str(cur)) or cur.is_symlink():
            raise AutopilotRunnerValidationError(f"Refusing symlinked {label} path: {cur}")
        if cur == boundary_root:
            break
        real_cur = Path(os.path.realpath(str(cur)))
        if not (real_cur == real_boundary or real_cur.is_relative_to(real_boundary)):
            raise AutopilotRunnerValidationError(f"Refusing {label} path escaping boundary: {candidate}")
        parent = cur.parent
        if parent == cur:
            break
        cur = parent
    real_cand = Path(os.path.realpath(str(candidate)))
    if not (real_cand == real_boundary or real_cand.is_relative_to(real_boundary)):
        raise AutopilotRunnerValidationError(f"Refusing {label} path escaping boundary: {candidate}")
    if strict_permissions and candidate.exists() and os.name != "nt":
        mode_bits = stat.S_IMODE(candidate.stat().st_mode)
        if mode_bits & 0o077:
            raise AutopilotRunnerValidationError(
                f"Unsafe permissions 0o{mode_bits:03o} on {label} ({candidate}); expected 0o600"
            )
    return real_cand


def validate_runner_argv(
    argv: Sequence[str],
    *,
    prompt_arg_indices: Sequence[int] = (),
) -> tuple[str, ...]:
    """Validate runner argv list, rejecting autonomous git push, rm -rf, reset --hard, and escape flags."""
    ok, parts, err = cns_autopilot_kernel.validate_command_argv_safety(
        argv, prompt_arg_indices=prompt_arg_indices
    )
    if not ok:
        raise AutopilotRunnerValidationError(err)
    return parts


def _classify_forbidden_env_key(key: str) -> str:
    """Return the stripping rule name for a forbidden env key, or '' if allowed."""
    clean = str(key or "").strip()
    if not clean or not _ENV_KEY_RE.fullmatch(clean):
        return "INVALID_ENV_KEY"
    upper = clean.upper()
    if upper in SAFE_EOS_INTERNAL_ENV_KEYS:
        return ""
    if upper in cns_autopilot_kernel.FORBIDDEN_CREDENTIAL_ENVS:
        return "FORBIDDEN_CREDENTIAL_ENVS"
    for sfx in _FORBIDDEN_ENV_SUFFIXES:
        if upper.endswith(sfx):
            return f"_FORBIDDEN_ENV_SUFFIXES:{sfx}"
    return ""


def _emit_stripped_allow_env_warning(
    stripped: Sequence[dict[str, str]],
    *,
    context: str,
) -> None:
    """Log and warn with structured metadata when allow_env keys are scrubbed."""
    if not stripped:
        return
    summary = ", ".join(f"{item['key']} ({item['rule']})" for item in stripped)
    diag_payload = {
        "event": "allow_env_forbidden_keys_stripped",
        "context": context,
        "stripped": list(stripped),
        "hint": (
            "Secret scrubbing remains enforced; authenticate CLI runners via $HOME session state "
            "or a local unauthenticated endpoint instead of passing credential env vars in allow_env."
        ),
    }
    msg = (
        f"[autopilot.runners] {context}: stripped forbidden allow_env key(s): {summary}; "
        f"secret scrubbing remains enforced (details={json.dumps(diag_payload, sort_keys=True)})"
    )
    _LOGGER.warning(msg)
    warnings.warn(msg, UserWarning, stacklevel=3)


def is_forbidden_env_key(key: str) -> bool:
    """Return True if environment variable ``key`` carries forbidden credentials or secrets."""
    return bool(_classify_forbidden_env_key(key))


def scrub_forbidden_env(env: Mapping[str, str]) -> dict[str, str]:
    """Return a copy of ``env`` with all forbidden credential keys removed."""
    cleaned: dict[str, str] = {}
    for raw_k, raw_v in env.items():
        k = str(raw_k or "").strip()
        if not k or is_forbidden_env_key(k):
            continue
        cleaned[k] = str(raw_v)
    for forbidden in cns_autopilot_kernel.FORBIDDEN_CREDENTIAL_ENVS:
        cleaned.pop(forbidden, None)
    return cleaned


def build_runner_env(
    *,
    allow_env: Sequence[str] = (),
    extra_env: Mapping[str, str] | None = None,
    base_env: Mapping[str, str] | None = None,
    repo_root: Path | str | None = None,
    worktree_path: Path | str | None = None,
    run_token: str | None = None,
    llm_proxy_env: Mapping[str, str] | None = None,
    attempt_timeout_seconds: float | int | None = None,
    campaign_elapsed_seconds: float | int | None = None,
    campaign_wall_cap_seconds: float | int | None = None,
    spend_band: str | None = None,
    diagnostics: list[dict[str, Any]] | None = None,
) -> dict[str, str]:
    """Build a strictly credential-scrubbed child environment for Autopilot runners.

    Always strips ``cns_autopilot_kernel.FORBIDDEN_CREDENTIAL_ENVS`` (including
    ``GH_TOKEN``, ``GITHUB_TOKEN``, ``SSH_AUTH_SOCK``, ``AWS_SECRET_ACCESS_KEY``,
    etc.) and ``_TOKEN`` / ``_SECRET`` / ``_API_KEY`` / ``_PASSWORD`` / ``_PRIVATE_KEY``
    variables, while preserving essential runtime vars like ``PATH``, ``HOME``,
    ``TMPDIR``, and ``PYTHONPATH`` when present.
    """
    src = os.environ if base_env is None else base_env
    safe_tmp = str(src.get("TMPDIR") or tempfile.gettempdir())
    safe_home = str(src.get("HOME") or str(Path.home()))
    env: dict[str, str] = {
        "PATH": str(src.get("PATH") or _build_minimal_safe_path(safe_home)),
        "HOME": safe_home,
        "TMPDIR": safe_tmp,
        "TMP": safe_tmp,
        "TEMP": safe_tmp,
        "LANG": str(src.get("LANG") or "C.UTF-8"),
        "LC_ALL": str(src.get("LC_ALL") or "C.UTF-8"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONUNBUFFERED": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "NO_COLOR": "1",
    }
    if src.get("PYTHONPATH"):
        env["PYTHONPATH"] = str(src["PYTHONPATH"])
    if repo_root is not None:
        env["CNS_REPO_ROOT"] = str(Path(repo_root).expanduser().resolve())
    if worktree_path is not None:
        env["CNS_WORKTREE_PATH"] = str(Path(worktree_path).expanduser().resolve())

    stripped_allow_env: list[dict[str, str]] = []
    for raw_key in allow_env or ():
        key = str(raw_key or "").strip()
        if not key:
            continue
        reason = _classify_forbidden_env_key(key)
        if reason:
            safe_key = cns_autopilot_kernel.scrub_secrets(key).replace("\x00", "")
            diag_entry = {
                "code": "allow_env_forbidden_key_stripped",
                "key": safe_key,
                "rule": reason,
            }
            stripped_allow_env.append(diag_entry)
            if diagnostics is not None:
                diagnostics.append(dict(diag_entry))
            continue
        if key in src:
            env[key] = str(src[key])
    _emit_stripped_allow_env_warning(stripped_allow_env, context="build_runner_env")

    if extra_env:
        for raw_key, raw_val in extra_env.items():
            key = str(raw_key or "").strip()
            if not key or is_forbidden_env_key(key):
                continue
            if key.upper() in _FORBIDDEN_WORKER_ENVELOPE_ENV_KEYS:
                continue
            val_str = str(raw_val)
            if key in SAFE_PERSONA_MODEL_ENV_KEYS:
                val_str = cns_autopilot_kernel.scrub_secrets(val_str).replace("\x00", "").strip()
            elif key == "CNS_SPEND_BAND":
                val_str = normalize_worker_spend_band(val_str)
            elif key in SAFE_WORKER_ENVELOPE_ENV_KEYS:
                fmt_val = _format_wall_clock_env_value(val_str)
                if fmt_val is None:
                    continue
                val_str = fmt_val
            env[key] = val_str

    for env_key, raw_val in (
        ("CNS_ATTEMPT_TIMEOUT_SECONDS", attempt_timeout_seconds),
        ("CNS_CAMPAIGN_ELAPSED_SECONDS", campaign_elapsed_seconds),
        ("CNS_CAMPAIGN_WALL_CAP_SECONDS", campaign_wall_cap_seconds),
    ):
        fmt_val = _format_wall_clock_env_value(raw_val)
        if fmt_val is not None:
            env[env_key] = fmt_val
    if spend_band is not None:
        env["CNS_SPEND_BAND"] = normalize_worker_spend_band(spend_band)

    if llm_proxy_env:
        for raw_key, raw_val in llm_proxy_env.items():
            key = str(raw_key or "").strip()
            if not key or is_forbidden_env_key(key):
                continue
            if key not in SAFE_PROXY_URL_ENV_KEYS and key not in SAFE_EOS_INTERNAL_ENV_KEYS and key != "NO_PROXY":
                continue
            val_str = str(raw_val or "").strip()
            if not val_str:
                continue
            if key in SAFE_PROXY_URL_ENV_KEYS and not val_str.startswith("http://127.0.0.1:"):
                raise AutopilotRunnerValidationError(
                    f"Refusing non-loopback proxy URL for {key}: {val_str!r}"
                )
            env[key] = val_str

    eff_token = str(run_token or env.get("CNS_RUN_TOKEN") or "").strip()
    if not eff_token:
        eff_token = uuid.uuid4().hex
    env["CNS_RUN_TOKEN"] = eff_token

    return scrub_forbidden_env(env)


@dataclass(frozen=True)
class RunnerSpec:
    """Immutable declarative runner specification."""

    name: str
    command: tuple[str, ...]
    prompt_mode: str = "stdin"
    prompt_flag: str = ""
    timeout_seconds: float = 300.0
    allow_env: tuple[str, ...] = ()
    enabled: bool = True
    source: str = "builtin"
    description: str = ""
    idle_timeout_seconds: float | None = None
    repeat_output_threshold: int | None = None
    repeat_output_window_seconds: float | None = None
    execution_env: str = "local"
    cloud_provider: str = ""
    delivery_mode: str = "worktree_sync"
    required_vars: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "name": self.name,
            "command": list(self.command),
            "prompt_mode": self.prompt_mode,
            "prompt_flag": self.prompt_flag,
            "timeout_seconds": self.timeout_seconds,
            "allow_env": list(self.allow_env),
            "enabled": self.enabled,
            "source": self.source,
            "description": self.description,
            "execution_env": self.execution_env,
            "cloud_provider": self.cloud_provider,
            "delivery_mode": self.delivery_mode,
            "required_vars": list(self.required_vars),
        }
        if self.idle_timeout_seconds is not None:
            out["idle_timeout_seconds"] = self.idle_timeout_seconds
        if self.repeat_output_threshold is not None:
            out["repeat_output_threshold"] = self.repeat_output_threshold
        if self.repeat_output_window_seconds is not None:
            out["repeat_output_window_seconds"] = self.repeat_output_window_seconds
        return out


def _detect_forced_cloud_runner(argv: Sequence[str]) -> bool:
    """Return True if ``argv`` invokes a cloud/remote agent flag that forces ``execution_env='cloud'``."""
    if not argv:
        return False
    tokens = [str(t or "").strip() for t in argv]
    for tok in tokens:
        if tok in ("--remote-agent", "--cloud") or tok.startswith("--remote-agent=") or tok.startswith("--cloud="):
            return True
    exe_name = Path(tokens[0]).name.lower()
    if exe_name == "codex" and len(tokens) >= 2 and tokens[1].lower() == "cloud":
        return True
    return False


def _infer_cloud_provider(name: str, argv: Sequence[str]) -> str:
    low_name = str(name or "").strip().lower()
    for pfx in ("antigravity", "claude", "codex", "cursor", "copilot", "devin", "openhands"):
        if pfx in low_name:
            return pfx
    if argv:
        exe = Path(str(argv[0])).name.lower()
        if exe == "agy":
            return "antigravity"
        if exe == "cursor-agent":
            return "cursor"
        if exe in ("claude", "codex"):
            return exe
    return ""


def builtin_runners() -> dict[str, RunnerSpec]:
    """Return built-in declarative runner specifications."""
    py = sys.executable or "python3"
    return {
        "dry-run": RunnerSpec(
            name="dry-run",
            command=(py, "-c", "import sys; print('eos-autopilot dry-run ok')"),
            prompt_mode="none",
            timeout_seconds=30.0,
            source="builtin",
            description="Safe local no-op runner for dry-run verification.",
        ),
        "mock": RunnerSpec(
            name="mock",
            command=(py, "-c", "import sys; _ = sys.stdin.read(); print('eos-autopilot mock ok')"),
            prompt_mode="stdin",
            timeout_seconds=30.0,
            source="builtin",
            description="Deterministic local Python mock runner.",
        ),
        "claude-code": RunnerSpec(
            name="claude-code",
            command=("claude", "--print", "--permission-mode", "acceptEdits"),
            prompt_mode="stdin",
            timeout_seconds=600.0,
            source="builtin",
            description="Local Claude Code CLI runner.",
        ),
        "codex": RunnerSpec(
            name="codex",
            command=("codex", "exec", "-s", "workspace-write"),
            prompt_mode="stdin",
            timeout_seconds=600.0,
            source="builtin",
            description="Local Codex CLI runner.",
        ),
        "antigravity": RunnerSpec(
            name="antigravity",
            command=("agy", "--print", "--output-format", "json"),
            prompt_mode="stdin",
            timeout_seconds=600.0,
            source="builtin",
            description="Local Antigravity CLI runner.",
        ),
        "opencode": RunnerSpec(
            name="opencode",
            command=("opencode", "run"),
            prompt_mode="stdin",
            timeout_seconds=600.0,
            source="builtin",
            description="Local OpenCode CLI runner.",
        ),
    }


def preset_runners() -> dict[str, RunnerSpec]:
    """Return verified preset cross-IDE/local runner specs (``cursor-agent``, ``ollama``)."""
    return {
        "cursor-agent": RunnerSpec(
            name="cursor-agent",
            command=("cursor-agent", "--print", "--output-format", "json"),
            prompt_mode="stdin",
            timeout_seconds=600.0,
            source="preset",
            description="Local Cursor Agent headless CLI runner (never GUI cursor launcher).",
        ),
        "ollama": RunnerSpec(
            name="ollama",
            command=("codex", "exec", "--oss", "--local-provider", "ollama", "-s", "workspace-write"),
            prompt_mode="stdin",
            timeout_seconds=600.0,
            source="preset",
            description="Local $0 Ollama coding runner via Codex OSS local provider.",
        ),
        "antigravity-remote": RunnerSpec(
            name="antigravity-remote",
            command=("agy", "--remote-agent", "--print", "--output-format", "json"),
            prompt_mode="stdin",
            timeout_seconds=600.0,
            source="preset",
            description="Google Antigravity Remote Agents cloud runner (opt-in via autopilot.allow_cloud_runners).",
            execution_env="cloud",
            cloud_provider="antigravity",
            delivery_mode="remote_submit",
        ),
        "claude-cloud": RunnerSpec(
            name="claude-cloud",
            command=("claude", "--cloud"),
            prompt_mode="arg",
            timeout_seconds=600.0,
            source="preset",
            description="Anthropic Claude Code Cloud runner (opt-in via autopilot.allow_cloud_runners).",
            execution_env="cloud",
            cloud_provider="claude",
            delivery_mode="remote_submit",
        ),
        "codex-cloud": RunnerSpec(
            name="codex-cloud",
            command=("codex", "cloud", "exec", "--env", "<ENV_ID>"),
            prompt_mode="arg",
            timeout_seconds=600.0,
            source="preset",
            description="OpenAI Codex Cloud runner; requires codex_env_id (opt-in via autopilot.allow_cloud_runners).",
            execution_env="cloud",
            cloud_provider="codex",
            delivery_mode="remote_submit",
            required_vars=("codex_env_id",),
        ),
        "cursor-cloud": RunnerSpec(
            name="cursor-cloud",
            command=("cursor-agent", "--cloud"),
            prompt_mode="stdin",
            timeout_seconds=600.0,
            enabled=False,
            source="preset",
            description=(
                "Disabled by default: Cursor Cloud Agents use an interactive composer picker; "
                "configure a non-interactive wrapper in .cns-local/autopilot_runners.json to enable."
            ),
            execution_env="cloud",
            cloud_provider="cursor",
            delivery_mode="remote_submit",
        ),
    }


def _parse_runner_entry(name: str, raw: Mapping[str, Any], *, source: str) -> RunnerSpec:
    clean_name = validate_runner_name(name)
    raw_cmd = raw.get("command")
    argv = validate_runner_argv(raw_cmd)  # type: ignore[arg-type]

    prompt_mode = str(raw.get("prompt_mode") or "stdin").strip().lower()
    if prompt_mode not in ("stdin", "arg", "env", "none"):
        raise AutopilotRunnerValidationError(
            f"Runner {clean_name!r} invalid prompt_mode {prompt_mode!r}; expected stdin|arg|env|none"
        )
    prompt_flag = str(raw.get("prompt_flag") or "").strip()
    if prompt_flag and (_has_control_chars(prompt_flag) or prompt_flag in FORBIDDEN_HUMAN_ONLY_FLAGS):
        raise AutopilotRunnerValidationError(f"Runner {clean_name!r} has unsafe prompt_flag {prompt_flag!r}")

    raw_timeout = raw.get("timeout_seconds", 300.0)
    if isinstance(raw_timeout, bool):
        raise AutopilotRunnerValidationError(f"Runner {clean_name!r} timeout_seconds must be numeric")
    try:
        timeout = float(raw_timeout)
    except (TypeError, ValueError) as exc:
        raise AutopilotRunnerValidationError(f"Runner {clean_name!r} timeout_seconds must be numeric") from exc
    if timeout <= 0.0:
        raise AutopilotRunnerValidationError(f"Runner {clean_name!r} timeout_seconds must be > 0")

    idle_timeout_seconds: float | None = None
    if "idle_timeout_seconds" in raw and raw["idle_timeout_seconds"] is not None:
        raw_idle = raw["idle_timeout_seconds"]
        if isinstance(raw_idle, bool):
            raise AutopilotRunnerValidationError(f"Runner {clean_name!r} idle_timeout_seconds must be numeric")
        try:
            idle_val = float(raw_idle)
        except (TypeError, ValueError) as exc:
            raise AutopilotRunnerValidationError(f"Runner {clean_name!r} idle_timeout_seconds must be numeric") from exc
        if not math.isfinite(idle_val) or idle_val < 0.0:
            raise AutopilotRunnerValidationError(f"Runner {clean_name!r} idle_timeout_seconds must be >= 0")
        idle_timeout_seconds = idle_val

    repeat_output_threshold: int | None = None
    if "repeat_output_threshold" in raw and raw["repeat_output_threshold"] is not None:
        raw_rep = raw["repeat_output_threshold"]
        if isinstance(raw_rep, bool) or not isinstance(raw_rep, int) or raw_rep < 0:
            raise AutopilotRunnerValidationError(
                f"Runner {clean_name!r} repeat_output_threshold must be an integer >= 0"
            )
        repeat_output_threshold = int(raw_rep)

    repeat_output_window_seconds: float | None = None
    if "repeat_output_window_seconds" in raw and raw["repeat_output_window_seconds"] is not None:
        raw_win = raw["repeat_output_window_seconds"]
        if isinstance(raw_win, bool):
            raise AutopilotRunnerValidationError(
                f"Runner {clean_name!r} repeat_output_window_seconds must be numeric"
            )
        try:
            win_val = float(raw_win)
        except (TypeError, ValueError) as exc:
            raise AutopilotRunnerValidationError(
                f"Runner {clean_name!r} repeat_output_window_seconds must be numeric"
            ) from exc
        if not math.isfinite(win_val) or win_val <= 0.0:
            raise AutopilotRunnerValidationError(
                f"Runner {clean_name!r} repeat_output_window_seconds must be > 0"
            )
        repeat_output_window_seconds = win_val

    raw_allow_env = raw.get("allow_env") or []
    if not isinstance(raw_allow_env, (list, tuple)):
        raise AutopilotRunnerValidationError(f"Runner {clean_name!r} allow_env must be a list of strings")
    kept_allow_env: list[str] = []
    stripped_allow_env: list[dict[str, str]] = []
    for raw_k in raw_allow_env:
        key = str(raw_k or "").strip()
        if not key:
            continue
        reason = _classify_forbidden_env_key(key)
        if reason:
            stripped_allow_env.append(
                {
                    "code": "allow_env_forbidden_key_stripped",
                    "key": cns_autopilot_kernel.scrub_secrets(key).replace("\x00", ""),
                    "rule": reason,
                }
            )
            continue
        kept_allow_env.append(key)
    _emit_stripped_allow_env_warning(stripped_allow_env, context=f"runner:{clean_name}")
    allow_env = tuple(kept_allow_env)

    raw_exec_env = str(raw.get("execution_env") or "local").strip().lower() or "local"
    if raw_exec_env not in VALID_EXECUTION_ENVS:
        raise AutopilotRunnerValidationError(
            f"Runner {clean_name!r} invalid execution_env {raw_exec_env!r}; expected local|cloud"
        )
    # Monotonic cloud enforcement: cloud CLI flags cannot be spoofed as local.
    execution_env = "cloud" if (raw_exec_env == "cloud" or _detect_forced_cloud_runner(argv)) else "local"

    raw_delivery = str(raw.get("delivery_mode") or "worktree_sync").strip().lower() or "worktree_sync"
    if raw_delivery not in VALID_DELIVERY_MODES:
        raise AutopilotRunnerValidationError(
            f"Runner {clean_name!r} invalid delivery_mode {raw_delivery!r}; expected worktree_sync|remote_submit"
        )

    cloud_provider = str(raw.get("cloud_provider") or "").strip().lower()
    if execution_env == "cloud" and not cloud_provider:
        cloud_provider = _infer_cloud_provider(clean_name, argv)

    raw_req_vars = raw.get("required_vars") or ()
    if not isinstance(raw_req_vars, (list, tuple)):
        raise AutopilotRunnerValidationError(f"Runner {clean_name!r} required_vars must be a list of strings")
    required_vars = tuple(str(v).strip() for v in raw_req_vars if str(v).strip())

    desc = cns_autopilot_kernel.scrub_secrets(str(raw.get("description") or "")).strip()[:240]
    return RunnerSpec(
        name=clean_name,
        command=argv,
        prompt_mode=prompt_mode,
        prompt_flag=prompt_flag,
        timeout_seconds=timeout,
        allow_env=allow_env,
        enabled=bool(raw.get("enabled", True)),
        source=source,
        description=desc,
        idle_timeout_seconds=idle_timeout_seconds,
        repeat_output_threshold=repeat_output_threshold,
        repeat_output_window_seconds=repeat_output_window_seconds,
        execution_env=execution_env,
        cloud_provider=cloud_provider,
        delivery_mode=raw_delivery,
        required_vars=required_vars,
    )


def _load_structured_file(path: Path) -> Any:
    raw = path.read_text(encoding="utf-8")
    if not raw.strip():
        return {}
    if path.suffix.lower() == ".json":
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise AutopilotRunnerValidationError(f"Invalid JSON in runner file {path}: {exc}") from exc
    if yaml is not None:
        try:
            return yaml.safe_load(raw)
        except Exception as exc:
            raise AutopilotRunnerValidationError(f"Invalid YAML in runner file {path}: {exc}") from exc
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AutopilotRunnerValidationError(
            f"PyYAML not installed and runner file {path} is not valid JSON: {exc}"
        ) from exc


def _ingest_runner_mapping(
    registry: dict[str, RunnerSpec],
    doc: Any,
    *,
    source: str,
    default_name: str | None = None,
) -> None:
    if doc is None or doc == {}:
        return
    if not isinstance(doc, dict):
        raise AutopilotRunnerValidationError(f"Runner config ({source}) must be a mapping")

    if "command" in doc and default_name is not None:
        spec = _parse_runner_entry(str(doc.get("name") or default_name), doc, source=source)
        registry[spec.name] = spec
        return

    runners_block = doc.get("runners")
    if runners_block is None:
        runners_block = doc.get("custom_runners")
    if runners_block is None and all(isinstance(v, dict) and "command" in v for v in doc.values()):
        runners_block = doc

    if runners_block is None:
        return
    if isinstance(runners_block, list):
        for entry in runners_block:
            if not isinstance(entry, dict):
                raise AutopilotRunnerValidationError(f"Runner entry in {source} must be an object")
            rname = str(entry.get("name") or "").strip()
            spec = _parse_runner_entry(rname, entry, source=source)
            registry[spec.name] = spec
        return
    if isinstance(runners_block, dict):
        for rname, entry in runners_block.items():
            if not isinstance(entry, dict):
                raise AutopilotRunnerValidationError(f"Runner {rname!r} in {source} must be an object")
            spec = _parse_runner_entry(str(rname), entry, source=source)
            registry[spec.name] = spec
        return
    raise AutopilotRunnerValidationError(f"'runners' field in {source} must be a mapping or list")


def load_runner_registry(
    repo_root: Path | str | None = None,
    *,
    strict_permissions: bool = False,
    include_presets: bool = False,
) -> dict[str, RunnerSpec]:
    """Load built-in runners merged with custom runners ONLY from gitignored local locations.

    Sources (never tracked repo files):
      1. Built-in declarative runners (``dry-run``, ``mock``, ``claude-code``, ``codex``,
         ``antigravity``, ``opencode``), plus optional verified presets (``cursor-agent``, ``ollama``)
         when ``include_presets=True``.
      2. Global gitignored ``~/.eos/autopilot_profiles/runners.json`` (or ``.yaml``) and
         ``~/.eos/autopilot_profiles/*.json`` / ``*.yaml`` that declare ``command`` or ``runners``.
      3. Repo-local gitignored ``<repo_root>/.eos-local/autopilot_runners.json``.
    """
    registry = builtin_runners()
    if include_presets:
        for pname, pspec in preset_runners().items():
            registry.setdefault(pname, pspec)

    global_profiles_dir = _global_eos_dir() / "autopilot_profiles"
    if global_profiles_dir.is_symlink():
        raise AutopilotRunnerValidationError(f"Refusing symlinked autopilot_profiles directory: {global_profiles_dir}")
    if global_profiles_dir.is_dir():
        for cand in sorted(global_profiles_dir.iterdir()):
            if cand.suffix.lower() not in (".json", ".yaml", ".yml"):
                continue
            _assert_safe_gitignored_file(
                cand,
                boundary_root=global_profiles_dir,
                label="global runner profile",
                strict_permissions=strict_permissions,
            )
            if not cand.is_file():
                continue
            doc = _load_structured_file(cand)
            fallback_name = "custom-local" if cand.stem == "custom-local" else (
                cand.stem if isinstance(doc, dict) and "command" in doc else None
            )
            _ingest_runner_mapping(registry, doc, source="global_profile", default_name=fallback_name)

    if repo_root is not None:
        root = Path(repo_root).expanduser().resolve()
        for cand_name in (".cns-local", ".eos-local"):
            cand = root / cand_name
            if cand.is_symlink():
                raise AutopilotRunnerValidationError(f"Refusing symlinked {cand_name} directory: {cand}")
        local_dirs: list[Path] = []
        eos_local = root / ".eos-local"
        mg_local = root / ".cns-local"
        if eos_local.exists():
            local_dirs.append(eos_local)
        if mg_local.exists():
            local_dirs.append(mg_local)
        for local_dir in local_dirs:
            for fname in ("autopilot_runners.json", "autopilot_runners.yaml", "autopilot_runners.yml"):
                repo_runners = local_dir / fname
                if repo_runners.exists() or repo_runners.is_symlink():
                    _assert_safe_gitignored_file(
                        repo_runners,
                        boundary_root=local_dir,
                        label=f"repo-local {fname}",
                        strict_permissions=strict_permissions,
                    )
                    if not repo_runners.is_file():
                        raise AutopilotRunnerValidationError(f"Runner path is not a regular file: {repo_runners}")
                    doc = _load_structured_file(repo_runners)
                    _ingest_runner_mapping(registry, doc, source="repo_local", default_name="custom-local")

    return registry


def resolve_runner(
    name: str,
    *,
    repo_root: Path | str | None = None,
    strict_permissions: bool = False,
) -> RunnerSpec:
    """Resolve a declarative runner by name (fails closed if unknown, disabled, or undeclared)."""
    clean_name = validate_runner_name(name)
    registry = load_runner_registry(
        repo_root=repo_root,
        strict_permissions=strict_permissions,
        include_presets=True,
    )
    spec = registry.get(clean_name)
    if spec is None:
        if clean_name == "custom-local":
            raise AutopilotRunnerValidationError(
                "Runner 'custom-local' is not declared in ~/.cns/autopilot_profiles/ (~/.eos/autopilot_profiles/) "
                "or .cns-local/autopilot_runners.json (.eos-local/autopilot_runners.json)"
            )
        raise AutopilotRunnerValidationError(
            f"Unknown Autopilot runner {clean_name!r}; available: {', '.join(sorted(registry))}"
        )
    if not spec.enabled:
        raise AutopilotRunnerValidationError(f"Autopilot runner {clean_name!r} is disabled")
    validate_runner_argv(spec.command)
    return spec


def list_runners(
    repo_root: Path | str | None = None,
    *,
    include_presets: bool = False,
) -> list[dict[str, Any]]:
    """Return declarative runner summaries safe for CLI/JSON status output."""
    registry = load_runner_registry(repo_root=repo_root, include_presets=include_presets)
    return [registry[k].to_dict() for k in sorted(registry)]


def _missing_runner_binary_message(exe: str, search_path: str) -> str:
    """Build a structured, secret-safe spawn diagnostic for a missing runner binary."""
    exe_name = Path(exe).name.lower()
    safe_path = cns_autopilot_kernel.scrub_secrets(search_path or "<unset>")
    diag: dict[str, Any] = {
        "event": "runner_binary_not_found",
        "executable": exe,
        "searched_path": safe_path,
    }
    if exe_name == "agy":
        diag["runner"] = "antigravity"
        diag["hint"] = (
            "Antigravity CLI binary 'agy' is absent on PATH (e.g. ~/.local/bin, /opt/homebrew/bin, /usr/local/bin). "
            "Desktop Antigravity bundles (agy-node/agentapi) do not provide an 'agy' CLI executable; "
            "install 'agy' on PATH, configure a custom-local runner, or select another runner "
            "(claude-code, codex, opencode, mock, dry-run)."
        )
        return (
            f"Autopilot runner 'antigravity' failed to spawn: binary {exe!r} not found on PATH "
            f"(searched PATH={safe_path!r}). {diag['hint']} "
            f"(details={json.dumps(diag, sort_keys=True)})"
        )
    diag["hint"] = (
        f"Install {exe!r} on PATH (e.g. ~/.local/bin, /opt/homebrew/bin, /usr/local/bin) "
        "or configure a working runner command in ~/.cns/autopilot_profiles/ or .cns-local/autopilot_runners.json."
    )
    return (
        f"Autopilot runner failed to spawn: binary {exe!r} not found on PATH "
        f"(searched PATH={safe_path!r}). {diag['hint']} "
        f"(details={json.dumps(diag, sort_keys=True)})"
    )


def launch_runner(
    argv: Sequence[str],
    *,
    cwd: Path | str,
    env: Mapping[str, str] | None = None,
    stdin_pipe: bool = False,
    repo_root: Path | str | None = None,
    prompt_arg_indices: Sequence[int] = (),
) -> subprocess.Popen[bytes]:
    """Spawn a runner strictly with ``shell=False``, ``start_new_session=True``, and scrubbed env."""
    clean_argv = validate_runner_argv(argv, prompt_arg_indices=prompt_arg_indices)
    work_dir = Path(cwd).expanduser().resolve()
    if not work_dir.is_dir():
        raise AutopilotRunnerValidationError(f"Runner cwd does not exist or is not a directory: {work_dir}")
    safe_env = (
        scrub_forbidden_env(env)
        if env is not None
        else build_runner_env(repo_root=repo_root, worktree_path=work_dir)
    )
    if not str(safe_env.get("CNS_RUN_TOKEN") or "").strip():
        safe_env["CNS_RUN_TOKEN"] = uuid.uuid4().hex
    exe = clean_argv[0]
    has_path = "PATH" in safe_env
    search_path = str(safe_env.get("PATH") or "")
    resolved = shutil.which(exe, path=search_path) if has_path else shutil.which(exe)
    if resolved is None:
        msg = _missing_runner_binary_message(exe, search_path if has_path else "<default>")
        _LOGGER.warning(msg)
        raise AutopilotRunnerNotFoundError(errno.ENOENT, msg, exe)
    try:
        return subprocess.Popen(
            list(clean_argv),
            cwd=str(work_dir),
            env=safe_env,
            stdin=subprocess.PIPE if stdin_pipe else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
            start_new_session=True,
        )
    except FileNotFoundError as exc:
        msg = _missing_runner_binary_message(exe, search_path if has_path else "<default>")
        _LOGGER.warning(msg)
        raise AutopilotRunnerNotFoundError(errno.ENOENT, msg, exe) from exc


MAX_PARSED_RUNNER_COST_USD = 10000.0
_COST_KEYVAL_RE = re.compile(
    r"(?:^|[\s,;])(?:total_cost_usd|cost_usd)\s*[:=]\s*\$?\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+|nan|inf)(?:[eE][+-]?\d+)?)\b",
    re.IGNORECASE,
)
_COST_HUMAN_LINE_RE = re.compile(
    r"^\s*(?:total\s+cost|session\s+cost|api\s+cost)(?:\s*\([^)]*\))?\s*[:=]\s*\$\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+|nan|inf)(?:[eE][+-]?\d+)?)\b",
    re.IGNORECASE,
)


def _coerce_valid_cost_usd(raw: Any) -> float | None:
    """Validate and round parsed USD cost; reject bool, negative, NaN/Inf, or bogus huge numbers."""
    if raw is None or isinstance(raw, bool):
        return None
    try:
        if isinstance(raw, str):
            cleaned = raw.strip().lstrip("$").replace(",", "")
            if not cleaned:
                return None
            val = float(cleaned)
        else:
            val = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val) or val < 0.0 or val > MAX_PARSED_RUNNER_COST_USD:
        return None
    return round(val, 6)


def _extract_cost_from_json_obj(obj: Any) -> tuple[bool, float | None]:
    """Return ``(saw_cost_field, valid_cost)`` from a parsed JSON telemetry object."""
    if isinstance(obj, list):
        for item in reversed(obj):
            saw, val = _extract_cost_from_json_obj(item)
            if saw:
                return True, val
        return False, None
    if not isinstance(obj, Mapping):
        return False, None
    for key in ("total_cost_usd", "totalCostUsd", "cost_usd", "costUsd"):
        if key in obj and obj[key] is not None:
            return True, _coerce_valid_cost_usd(obj[key])
    for nested_key in ("usage", "result", "metrics", "stats"):
        nested = obj.get(nested_key)
        if isinstance(nested, Mapping):
            for key in ("total_cost_usd", "totalCostUsd", "cost_usd", "costUsd", "total_cost", "cost"):
                if key in nested and nested[key] is not None:
                    return True, _coerce_valid_cost_usd(nested[key])
    return False, None


def _parse_cost_from_text_blob(text: str) -> tuple[bool, float | None]:
    raw = str(text or "")
    if not raw.strip():
        return False, None
    stripped = raw.strip()
    if stripped.startswith("{") or stripped.startswith("["):
        try:
            parsed = json.loads(stripped)
            saw, val = _extract_cost_from_json_obj(parsed)
            if saw:
                return True, val
        except json.JSONDecodeError:
            pass
    lines = raw.splitlines()
    for line in reversed(lines):
        s = line.strip()
        if not s:
            continue
        if s.startswith("{"):
            try:
                parsed_line = json.loads(s)
                saw, val = _extract_cost_from_json_obj(parsed_line)
                if saw:
                    return True, val
            except json.JSONDecodeError:
                pass
        m_kv = _COST_KEYVAL_RE.search(s)
        if m_kv:
            return True, _coerce_valid_cost_usd(m_kv.group(1))
        m_hm = _COST_HUMAN_LINE_RE.match(s)
        if m_hm:
            return True, _coerce_valid_cost_usd(m_hm.group(1))
    return False, None


def parse_runner_cost_usd(stdout: str | None, stderr: str | None = None) -> float | None:
    """Safely parse USD cost telemetry from runner stdout/stderr without trusting bogus values.

    Supports JSON/NDJSON ``total_cost_usd`` / ``cost_usd`` / ``usage`` fields and explicit
    ``cost_usd=X`` / ``Total cost: $X`` telemetry lines. Rejects negative, NaN/Inf, and
    implausibly huge numbers (> ``MAX_PARSED_RUNNER_COST_USD``).
    """
    for blob in (stdout, stderr):
        if not blob:
            continue
        saw, val = _parse_cost_from_text_blob(blob)
        if saw:
            return val
    return None


__all__ = [
    "AutopilotRunnerError",
    "AutopilotRunnerNotFoundError",
    "AutopilotRunnerValidationError",
    "BUILTIN_RUNNER_NAMES",
    "FORBIDDEN_HUMAN_ONLY_FLAGS",
    "MAX_PARSED_RUNNER_COST_USD",
    "PRESET_RUNNER_NAMES",
    "RunnerSpec",
    "SAFE_EOS_INTERNAL_ENV_KEYS",
    "SAFE_PERSONA_MODEL_ENV_KEYS",
    "SAFE_PROXY_URL_ENV_KEYS",
    "SAFE_WORKER_ENVELOPE_ENV_KEYS",
    "build_runner_env",
    "builtin_runners",
    "is_forbidden_env_key",
    "launch_runner",
    "list_runners",
    "load_runner_registry",
    "normalize_worker_spend_band",
    "parse_runner_cost_usd",
    "preset_runners",
    "resolve_runner",
    "scrub_forbidden_env",
    "validate_runner_argv",
    "validate_runner_name",
]
