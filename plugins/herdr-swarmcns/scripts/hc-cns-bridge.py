#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Herdr Core (hc) protocol bridge for SwarmCNS (pure Python 3 stdlib).

Implements:
  - OSC 7577 authenticated resume frames matching herdr-core resume/protocol.rs
    (osc7577-emit, osc7577-clear, osc7577-verify)
  - OSC 7501 program status frames (osc7501-status)
  - hc orchestration helpers (spawn-worker, launch-race, relay-board,
    sync-labels, snapshot) with PRIV-06 fail-closed filtering by default.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
from pathlib import Path
from typing import Any

OSC7577_MAX_BYTES = 8192
OSC7577_MAX_ARGS = 64
OSC7577_MAX_SKEW_SECONDS = 60
OSC7577_PREFIX = "\x1b]7577;"
OSC7577_ST = "\x1b\\"

OSC7501_PREFIX = "\x1b]7501;"
OSC7501_ST = "\x1b\\"
OSC7501_STATES = frozenset({"idle", "working", "done", "blocked", "error", "clear"})
OSC7501_KINDS = frozenset({"permission", "question", "auth"})

_HEX64_LOWER_RE = re.compile(r"^[0-9a-f]{64}$")
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SAFE_SLUG_RE = re.compile(r"[^a-z0-9-]+")
_SAFE_TOKEN_VAL_RE = re.compile(r"^[A-Za-z0-9._/@:+-]+$")
_SAFE_LABEL_KEY_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")
_PRIVATE_VISIBILITY_VALUES = frozenset({"private", "local_private", "repo_private", "internal", "confidential"})
_YAML_FM_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---(?:\r?\n|\Z)", re.DOTALL)
_DEFAULT_PORT_SPAN = 10


class BridgeError(ValueError):
    """Raised when protocol validation or orchestration inputs are invalid."""


# ---------------------------------------------------------------------------
# String / Base64 / Frontmatter helpers
# ---------------------------------------------------------------------------


def _has_control_chars(value: str) -> bool:
    for ch in value:
        code = ord(ch)
        if code < 0x20 or code == 0x7F:
            return True
        if unicodedata.category(ch).startswith("C"):
            return True
    return False


def _encode_b64_utf8(value: str, *, field_name: str, reject_control: bool = True) -> str:
    if reject_control and _has_control_chars(value):
        raise BridgeError(f"{field_name} must not contain control characters")
    raw = value.encode("utf-8", errors="strict")
    return base64.b64encode(raw).decode("ascii")


def _decode_b64_utf8_canonical(encoded: str, *, field_name: str, reject_control: bool = True) -> str:
    if not encoded:
        raise BridgeError(f"{field_name} base64 value must not be empty")
    if any(ch.isspace() for ch in encoded):
        raise BridgeError(f"{field_name} base64 value must not contain whitespace")
    try:
        raw = base64.b64decode(encoded.encode("ascii"), validate=True)
    except (UnicodeEncodeError, binascii.Error) as exc:
        raise BridgeError(f"{field_name} is not valid standard base64") from exc
    if base64.b64encode(raw).decode("ascii") != encoded:
        raise BridgeError(f"{field_name} is not canonical base64")
    try:
        text = raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise BridgeError(f"{field_name} decoded bytes are not valid UTF-8") from exc
    if reject_control and _has_control_chars(text):
        raise BridgeError(f"{field_name} must not contain control characters")
    return text


def _validate_argv0(argv0: str) -> None:
    if not argv0:
        raise BridgeError("argv[0] must not be empty")
    if _has_control_chars(argv0):
        raise BridgeError("argv[0] must not contain control characters")
    if argv0.startswith("-"):
        raise BridgeError("argv[0] must not start with '-'")
    if argv0.startswith("/"):
        return
    if "/" in argv0 or "\\" in argv0:
        raise BridgeError("argv[0] must be an absolute path or a bare executable name")


def _validate_abs_cwd(cwd: str) -> None:
    if not cwd:
        raise BridgeError("cwd must not be empty")
    if _has_control_chars(cwd):
        raise BridgeError("cwd must not contain control characters")
    if not cwd.startswith("/"):
        raise BridgeError("cwd must be an absolute path")


def _validate_pid(pid: int) -> int:
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        raise BridgeError(f"pid must be a positive integer (got {pid!r})")
    return pid


def _validate_epoch(epoch: int) -> int:
    if isinstance(epoch, bool) or not isinstance(epoch, int) or epoch < 0:
        raise BridgeError(f"time must be a non-negative integer Unix epoch (got {epoch!r})")
    return epoch


def _slugify(value: str, fallback: str = "worker") -> str:
    cleaned = _SAFE_SLUG_RE.sub("-", value.lower()).strip("-")
    return cleaned[:48] or fallback


def _validate_safe_id(value: str, field_name: str) -> str:
    clean = str(value or "").strip()
    if not _SAFE_ID_RE.match(clean) or ".." in clean:
        raise BridgeError(f"Invalid {field_name}: {value!r}")
    return clean


def _parse_scalar(raw: str) -> Any:
    val = raw.strip()
    if not val or val in ("null", "Null", "NULL", "~"):
        return None
    if val in ("true", "True", "TRUE"):
        return True
    if val in ("false", "False", "FALSE"):
        return False
    if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
        if len(val) >= 2:
            inner = val[1:-1]
            if val[0] == '"':
                try:
                    return json.loads(val)
                except ValueError:
                    return inner
            return inner
    if val.startswith("[") and val.endswith("]"):
        try:
            parsed = json.loads(val)
            if isinstance(parsed, list):
                return parsed
        except ValueError:
            pass
        inner = val[1:-1].strip()
        if not inner:
            return []
        return [item.strip().strip('"').strip("'") for item in inner.split(",") if item.strip()]
    if re.match(r"^-?\d+$", val):
        try:
            return int(val)
        except ValueError:
            return val
    return val


_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{25,}\b"),
)


def _redact_secrets(text: str) -> str:
    out = str(text)
    for pat in _SECRET_PATTERNS:
        out = pat.sub("[REDACTED]", out)
    return out


def _is_truthy_flag(val: Any) -> bool:
    if val is True:
        return True
    if isinstance(val, str) and val.strip().lower() == "true":
        return True
    return False


def _parse_frontmatter(text: str) -> tuple[dict[str, Any], str, bool]:
    normalized = text.replace("\r\n", "\n")
    if not normalized.startswith("---\n") and normalized != "---":
        return {}, normalized, True
    match = _YAML_FM_RE.match(normalized)
    if not match:
        return {}, "", False
    fm_text = match.group(1)
    body = normalized[match.end():]
    data: dict[str, Any] = {}
    current_list_key: str | None = None
    for raw_line in fm_text.splitlines():
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            continue
        if raw_line.startswith((" ", "\t")) or (
            current_list_key is not None and raw_line.startswith("- ")
        ):
            stripped = raw_line.strip()
            if current_list_key is not None and stripped.startswith("- "):
                data.setdefault(current_list_key, []).append(_parse_scalar(stripped[2:]))
            continue
        current_list_key = None
        if ":" not in raw_line:
            return {}, "", False
        key, rest = raw_line.split(":", 1)
        key = key.strip()
        if not key or not re.match(r"^[A-Za-z_][A-Za-z0-9_-]*$", key):
            return {}, "", False
        rest_stripped = rest.strip()
        if rest_stripped == "":
            data[key] = []
            current_list_key = key
        else:
            if (rest_stripped.startswith("[") and not rest_stripped.endswith("]")) or (
                rest_stripped.startswith("{") and not rest_stripped.endswith("}")
            ):
                return {}, "", False
            data[key] = _parse_scalar(rest_stripped)
    return data, body, True


def _is_private_meta(meta: dict[str, Any]) -> bool:
    if not isinstance(meta, dict):
        return True
    if any(_is_truthy_flag(meta.get(k)) for k in ("private", "local_private", "is_private")):
        return True
    for key in ("visibility", "privacy_tier", "sensitivity"):
        val = str(meta.get(key) or "").strip().lower()
        if val and val != "public":
            return True
    scope_id = str(meta.get("scope_id") or "").strip().lower()
    if scope_id and scope_id != "public":
        return True
    return False


# ---------------------------------------------------------------------------
# OSC 7577 Authenticated Resume Protocol (herdr-core resume/protocol.rs)
# ---------------------------------------------------------------------------


def _compute_osc7577_mac(body: str, token: str) -> str:
    payload = f"{body}:{token}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def build_osc7577_set_frame(
    *,
    pid: int,
    epoch: int,
    argv: list[str],
    token: str,
    cwd: str | None = None,
) -> str:
    """Build an OSC 7577 resume-set frame matching herdr-core protocol.rs."""
    if not token:
        raise BridgeError("OSC7577_TOKEN must be non-empty")
    clean_pid = _validate_pid(pid)
    clean_time = _validate_epoch(epoch)
    if not argv:
        raise BridgeError("argv must contain at least one element")
    if len(argv) > OSC7577_MAX_ARGS:
        raise BridgeError(f"argv exceeds maximum of {OSC7577_MAX_ARGS} arguments")
    _validate_argv0(argv[0])
    encoded_args = [_encode_b64_utf8(arg, field_name=f"argv[{i}]") for i, arg in enumerate(argv)]
    parts = [f"pid={clean_pid}", f"time={clean_time}", f"argv={','.join(encoded_args)}"]
    if cwd is not None and cwd != "":
        _validate_abs_cwd(cwd)
        parts.append(f"cwd={_encode_b64_utf8(cwd, field_name='cwd')}")
    body = ":".join(parts)
    mac = _compute_osc7577_mac(body, token)
    frame = f"{OSC7577_PREFIX}{body}:mac={mac}{OSC7577_ST}"
    if len(frame.encode("utf-8")) > OSC7577_MAX_BYTES:
        raise BridgeError(f"OSC 7577 frame exceeds {OSC7577_MAX_BYTES} bytes")
    return frame


def build_osc7577_clear_frame(*, pid: int, epoch: int, token: str) -> str:
    """Build an OSC 7577 resume-clear frame matching herdr-core protocol.rs."""
    if not token:
        raise BridgeError("OSC7577_TOKEN must be non-empty")
    clean_pid = _validate_pid(pid)
    clean_time = _validate_epoch(epoch)
    body = f"pid={clean_pid}:time={clean_time}:clear=1"
    mac = _compute_osc7577_mac(body, token)
    frame = f"{OSC7577_PREFIX}{body}:mac={mac}{OSC7577_ST}"
    if len(frame.encode("utf-8")) > OSC7577_MAX_BYTES:
        raise BridgeError(f"OSC 7577 frame exceeds {OSC7577_MAX_BYTES} bytes")
    return frame


def verify_osc7577_frame(
    frame: str,
    *,
    token: str,
    now: int | None = None,
    max_skew: int = OSC7577_MAX_SKEW_SECONDS,
) -> dict[str, Any]:
    """Authenticate and parse an OSC 7577 frame per herdr-core protocol.rs."""
    if not token:
        raise BridgeError("OSC7577_TOKEN must be non-empty")
    if len(frame.encode("utf-8")) > OSC7577_MAX_BYTES:
        raise BridgeError(f"OSC 7577 frame exceeds {OSC7577_MAX_BYTES} bytes")
    if not frame.startswith(OSC7577_PREFIX):
        raise BridgeError("Frame missing OSC 7577 prefix")
    if not frame.endswith(OSC7577_ST):
        raise BridgeError("Frame missing OSC 7577 ST terminator")
    payload = frame[len(OSC7577_PREFIX):-len(OSC7577_ST)]
    if not payload:
        raise BridgeError("Frame payload is empty")

    # Separate body from trailing :mac=<hex>.
    mac_marker = ":mac="
    mac_idx = payload.rfind(mac_marker)
    if mac_idx <= 0:
        raise BridgeError("Frame missing trailing :mac=<hex> field")
    body = payload[:mac_idx]
    provided_mac = payload[mac_idx + len(mac_marker):]
    if not _HEX64_LOWER_RE.match(provided_mac):
        raise BridgeError("Frame mac must be 64 lowercase hex characters")

    # Parse body fields and reject duplicates before/after MAC check.
    fields: dict[str, str] = {}
    for seg in body.split(":"):
        if "=" not in seg:
            raise BridgeError(f"Malformed OSC 7577 field: {seg!r}")
        key, val = seg.split("=", 1)
        if not key:
            raise BridgeError("OSC 7577 field key must not be empty")
        if key in fields or key == "mac":
            raise BridgeError(f"Duplicate OSC 7577 field: {key!r}")
        fields[key] = val

    expected_mac = _compute_osc7577_mac(body, token)
    if not hmac.compare_digest(provided_mac, expected_mac):
        raise BridgeError("OSC 7577 MAC verification failed")

    allowed_keys = {"pid", "time", "argv", "cwd", "clear"}
    unknown = set(fields.keys()) - allowed_keys
    if unknown:
        raise BridgeError(f"Unknown OSC 7577 field(s): {', '.join(sorted(unknown))}")

    if "pid" not in fields or "time" not in fields:
        raise BridgeError("OSC 7577 frame requires pid and time fields")
    if not re.match(r"^[1-9][0-9]*$", fields["pid"]):
        raise BridgeError(f"Invalid pid field: {fields['pid']!r}")
    if not re.match(r"^[0-9]+$", fields["time"]):
        raise BridgeError(f"Invalid time field: {fields['time']!r}")
    pid = int(fields["pid"])
    epoch = int(fields["time"])

    ref_now = int(time.time()) if now is None else int(now)
    if abs(ref_now - epoch) > max_skew:
        raise BridgeError(f"OSC 7577 timestamp outside ±{max_skew}s window (delta={epoch - ref_now}s)")

    if "clear" in fields:
        if fields["clear"] != "1":
            raise BridgeError("OSC 7577 clear field must equal '1'")
        if "argv" in fields or "cwd" in fields:
            raise BridgeError("OSC 7577 clear frame must not include argv or cwd")
        return {"ok": True, "action": "clear", "pid": pid, "time": epoch}

    if "argv" not in fields:
        raise BridgeError("OSC 7577 set frame requires argv field")
    raw_items = fields["argv"].split(",")
    if not raw_items or len(raw_items) > OSC7577_MAX_ARGS:
        raise BridgeError(f"OSC 7577 argv count must be in 1..{OSC7577_MAX_ARGS}")
    argv = [_decode_b64_utf8_canonical(item, field_name=f"argv[{i}]") for i, item in enumerate(raw_items)]
    _validate_argv0(argv[0])

    cwd: str | None = None
    if "cwd" in fields:
        cwd = _decode_b64_utf8_canonical(fields["cwd"], field_name="cwd")
        _validate_abs_cwd(cwd)

    return {"ok": True, "action": "set", "pid": pid, "time": epoch, "argv": argv, "cwd": cwd}


# ---------------------------------------------------------------------------
# OSC 7501 Program Status Protocol
# ---------------------------------------------------------------------------


def build_osc7501_frame(
    *,
    state: str,
    status_id: str | None = None,
    kind: str | None = None,
    progress: int | None = None,
    app: str | None = None,
    title: str | None = None,
    msg: str | None = None,
) -> str:
    """Build an OSC 7501 program status escape frame."""
    clean_state = str(state or "").strip().lower()
    if clean_state not in OSC7501_STATES:
        raise BridgeError(f"Invalid OSC 7501 state {state!r}; expected one of {sorted(OSC7501_STATES)}")
    parts = [f"state={clean_state}"]
    if status_id:
        if _has_control_chars(status_id) or not _SAFE_TOKEN_VAL_RE.match(status_id):
            raise BridgeError(f"Invalid OSC 7501 id: {status_id!r}")
        parts.append(f"id={status_id}")
    if kind:
        clean_kind = kind.strip().lower()
        if clean_kind not in OSC7501_KINDS:
            raise BridgeError(f"Invalid OSC 7501 kind {kind!r}; expected one of {sorted(OSC7501_KINDS)}")
        parts.append(f"kind={clean_kind}")
    if progress is not None:
        if isinstance(progress, bool) or not isinstance(progress, int) or progress < 0 or progress > 100:
            raise BridgeError(f"OSC 7501 progress must be 0..100 (got {progress!r})")
        parts.append(f"progress={progress}")
    if app:
        if _has_control_chars(app) or not _SAFE_TOKEN_VAL_RE.match(app):
            raise BridgeError(f"Invalid OSC 7501 app: {app!r}")
        parts.append(f"app={app}")
    if title is not None:
        parts.append(f"title={_encode_b64_utf8(title, field_name='title')}")
    if msg is not None:
        parts.append(f"msg={_encode_b64_utf8(msg, field_name='msg')}")
    return f"{OSC7501_PREFIX}{':'.join(parts)}{OSC7501_ST}"


# ---------------------------------------------------------------------------
# Standalone repo parsing (PRIV-06 fail-closed)
# ---------------------------------------------------------------------------


def _find_meta_dir(epic_dir: Path) -> Path | None:
    for name in ("_cns", "_eos"):
        candidate = epic_dir / name
        if candidate.is_dir() and not candidate.is_symlink():
            return candidate
    return None


def _load_epics_and_cards(repo: Path, *, include_private: bool = False) -> tuple[list[dict[str, Any]], dict[str, int]]:
    epics: list[dict[str, Any]] = []
    counts = {"excluded_private_epics": 0, "excluded_private_cards": 0}
    specs_dir = repo / "specs"
    if not specs_dir.is_dir():
        return epics, counts

    for ep_dir in sorted(specs_dir.iterdir()):
        if not ep_dir.is_dir() or ep_dir.is_symlink() or not ep_dir.name.startswith("EPIC_"):
            continue
        meta_dir = _find_meta_dir(ep_dir)
        if meta_dir is None:
            continue
        epic_md = meta_dir / "EPIC.md"
        epic_meta: dict[str, Any] = {}
        epic_ok = True
        if epic_md.is_file() and not epic_md.is_symlink():
            try:
                epic_meta, _, epic_ok = _parse_frontmatter(epic_md.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
        if not include_private and (not epic_ok or _is_private_meta(epic_meta)):
            counts["excluded_private_epics"] += 1
            continue

        state_summary: dict[str, Any] = {}
        state_md = meta_dir / "STATE.md"
        if state_md.is_file() and not state_md.is_symlink():
            try:
                state_meta, _, state_ok = _parse_frontmatter(state_md.read_text(encoding="utf-8", errors="replace"))
                if state_ok:
                    state_summary = {
                        k: state_meta[k]
                        for k in ("phase", "status", "updated", "checkpoint")
                        if k in state_meta
                    }
            except OSError:
                pass

        cards: list[dict[str, Any]] = []
        work_dir = meta_dir / "work"
        if work_dir.is_dir() and not work_dir.is_symlink():
            for card_path in sorted(work_dir.glob("*.md")):
                if card_path.is_symlink() or not card_path.is_file():
                    continue
                try:
                    cmeta, _, cok = _parse_frontmatter(card_path.read_text(encoding="utf-8", errors="replace"))
                except OSError:
                    continue
                if not include_private and (not cok or _is_private_meta(cmeta)):
                    counts["excluded_private_cards"] += 1
                    continue
                card_id = str(cmeta.get("id") or card_path.stem)
                owns = cmeta.get("owns_paths")
                if not isinstance(owns, list):
                    owns = []
                deps = cmeta.get("depends_on")
                if not isinstance(deps, list):
                    deps = []
                cards.append(
                    {
                        "id": card_id,
                        "title": _redact_secrets(str(cmeta.get("title") or card_id)),
                        "stage": cmeta.get("stage"),
                        "status": str(cmeta.get("status") or "todo"),
                        "agent": cmeta.get("agent"),
                        "owner": cmeta.get("owner"),
                        "gate": cmeta.get("gate"),
                        "depends_on": [str(d) for d in deps],
                        "owns_paths": [str(p) for p in owns],
                        "rel_path": card_path.relative_to(repo).as_posix(),
                    }
                )

        status_counts: dict[str, int] = {}
        for c in cards:
            st = c["status"]
            status_counts[st] = status_counts.get(st, 0) + 1

        epics.append(
            {
                "id": str(epic_meta.get("id") or ep_dir.name),
                "title": _redact_secrets(str(epic_meta.get("title") or ep_dir.name)),
                "status": str(epic_meta.get("status") or "active"),
                "meta_dir": meta_dir.name,
                "state": state_summary,
                "card_counts": status_counts,
                "cards": cards,
            }
        )
    return epics, counts


def _find_race_manifest(repo: Path, race_id: str) -> Path | None:
    safe_id = _validate_safe_id(race_id, "race_id")
    for base in (".cns-local", ".eos-local"):
        candidate = repo / base / "worktree_races" / f"{safe_id}.json"
        if candidate.is_file() and not candidate.is_symlink():
            return candidate
    return None


def _build_private_index(repo: Path) -> tuple[set[str], set[tuple[str | None, str]]]:
    priv_epics: set[str] = set()
    priv_cards: set[tuple[str | None, str]] = set()
    specs_dir = repo / "specs"
    if not specs_dir.is_dir():
        return priv_epics, priv_cards
    for ep_dir in specs_dir.iterdir():
        if not ep_dir.is_dir() or ep_dir.is_symlink() or not ep_dir.name.startswith("EPIC_"):
            continue
        meta_dir = _find_meta_dir(ep_dir)
        if meta_dir is None:
            continue
        epic_md = meta_dir / "EPIC.md"
        ep_id = ep_dir.name
        if epic_md.is_file() and not epic_md.is_symlink():
            try:
                emeta, _, eok = _parse_frontmatter(epic_md.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
            ep_id = str(emeta.get("id") or ep_dir.name)
            if not eok or _is_private_meta(emeta):
                priv_epics.add(ep_id)
                priv_epics.add(ep_dir.name)
                continue
        work_dir = meta_dir / "work"
        if work_dir.is_dir() and not work_dir.is_symlink():
            for card_path in work_dir.glob("*.md"):
                if card_path.is_symlink() or not card_path.is_file():
                    continue
                try:
                    cmeta, _, cok = _parse_frontmatter(card_path.read_text(encoding="utf-8", errors="replace"))
                except OSError:
                    continue
                if not cok or _is_private_meta(cmeta):
                    cid = str(cmeta.get("id") or card_path.stem)
                    priv_cards.add((ep_id, cid))
                    priv_cards.add((None, cid))
                    priv_cards.add((ep_id, card_path.stem))
                    priv_cards.add((None, card_path.stem))
    return priv_epics, priv_cards


def _load_races(repo: Path, *, include_private: bool = False) -> tuple[list[dict[str, Any]], int]:
    races: list[dict[str, Any]] = []
    excluded = 0
    seen: set[str] = set()
    priv_epics, priv_cards = (set(), set()) if include_private else _build_private_index(repo)

    for base in (".cns-local", ".eos-local"):
        rdir = repo / base / "worktree_races"
        if not rdir.is_dir() or rdir.is_symlink():
            continue
        for path in sorted(rdir.glob("*.json")):
            if path.is_symlink() or not path.is_file():
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(data, dict):
                continue
            rid = str(data.get("race_id") or path.stem)
            if rid in seen:
                continue
            epic_id = str(data.get("epic") or "").strip() or None
            card_id = str(data.get("card_id") or "").strip() or None
            is_priv = _is_private_meta(data)
            if not include_private:
                if is_priv or (epic_id and epic_id in priv_epics):
                    excluded += 1
                    continue
                if card_id and ((epic_id, card_id) in priv_cards or (None, card_id) in priv_cards):
                    excluded += 1
                    continue
            seen.add(rid)
            races.append(data)
    return races, excluded


def _load_board_messages(
    repo: Path,
    *,
    limit: int = 20,
    include_private: bool = False,
) -> tuple[list[dict[str, Any]], int]:
    messages: list[dict[str, Any]] = []
    excluded = 0
    msg_path: Path | None = None
    for base in (".cns-board", ".eos-board"):
        candidate = repo / base / "messages.jsonl"
        if candidate.is_file() and not candidate.is_symlink():
            msg_path = candidate
            break
    if msg_path is None:
        return messages, excluded
    try:
        lines = msg_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return messages, excluded
    priv_epics, priv_cards = (set(), set()) if include_private else _build_private_index(repo)
    for raw in lines:
        if not raw.strip():
            continue
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        row_epic = str(row.get("epic") or "").strip() or None
        row_card = str(row.get("card") or row.get("card_id") or "").strip() or None
        refs_private = bool(
            (row_epic and row_epic in priv_epics)
            or (row_card and ((row_epic, row_card) in priv_cards or (None, row_card) in priv_cards))
        )
        if not include_private and (_is_private_meta(row) or refs_private):
            excluded += 1
            continue
        sanitized = dict(row)
        for text_key in ("message", "body", "text"):
            if isinstance(sanitized.get(text_key), str):
                sanitized[text_key] = _redact_secrets(sanitized[text_key])
        messages.append(sanitized)
    if limit > 0:
        messages = messages[-limit:]
    return messages, excluded


# ---------------------------------------------------------------------------
# hc invocation & correlation helpers
# ---------------------------------------------------------------------------


def _resolve_hc_bin(hc_bin: str | None) -> str | None:
    if hc_bin:
        if os.path.isfile(hc_bin) and os.access(hc_bin, os.X_OK):
            return hc_bin
        found = shutil.which(hc_bin)
        return found
    env_bin = os.environ.get("HC_BIN", "").strip()
    if env_bin:
        if os.path.isfile(env_bin) and os.access(env_bin, os.X_OK):
            return env_bin
        return shutil.which(env_bin)
    return shutil.which("hc")


def _run_hc(
    args: list[str],
    *,
    hc_bin: str | None = None,
    dry_run: bool = False,
    timeout: int = 15,
) -> dict[str, Any]:
    resolved = _resolve_hc_bin(hc_bin)
    cmd = [resolved or (hc_bin or "hc"), *args]
    if dry_run:
        return {"ok": True, "dry_run": True, "cmd": cmd, "returncode": 0, "stdout": "", "stderr": ""}
    if not resolved:
        raise BridgeError("herdr-core CLI ('hc') not found on PATH (pass --hc-bin or set HC_BIN)")
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    return {
        "ok": proc.returncode == 0,
        "dry_run": False,
        "cmd": cmd,
        "returncode": proc.returncode,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
    }


def _hc_list_terminals(*, hc_bin: str | None = None) -> tuple[bool, list[dict[str, Any]], str | None]:
    resolved = _resolve_hc_bin(hc_bin)
    if not resolved:
        return False, [], "hc_not_found"
    try:
        proc = subprocess.run([resolved, "ls", "--json"], capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, [], str(exc)
    if proc.returncode != 0:
        return False, [], (proc.stderr.strip() or f"hc ls exited {proc.returncode}")
    try:
        parsed = json.loads(proc.stdout)
    except ValueError as exc:
        return False, [], f"invalid JSON from hc ls --json: {exc}"
    if isinstance(parsed, list):
        return True, [t for t in parsed if isinstance(t, dict)], None
    if isinstance(parsed, dict):
        for key in ("terminals", "items", "sessions"):
            val = parsed.get(key)
            if isinstance(val, list):
                return True, [t for t in val if isinstance(t, dict)], None
    return True, [], None


def _terminal_addr(term: dict[str, Any]) -> str | None:
    for key in ("addr", "id", "terminal_id", "name"):
        val = term.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _terminal_labels(term: dict[str, Any]) -> dict[str, str]:
    raw = term.get("labels")
    if isinstance(raw, dict):
        return {str(k): str(v) for k, v in raw.items()}
    return {}


def _terminal_is_blocked(term: dict[str, Any]) -> bool:
    for key in ("status", "state", "program_state"):
        val = str(term.get(key) or "").strip().lower()
        if val in ("blocked", "waiting_permission", "permission", "auth"):
            return True
    if term.get("blocked") is True:
        return True
    return False


def _norm_path(raw: str | None) -> str | None:
    if not raw or not str(raw).strip():
        return None
    try:
        return str(Path(str(raw)).expanduser().resolve())
    except OSError:
        return str(Path(str(raw)).expanduser())


def _parse_git_worktrees(repo: Path) -> list[dict[str, str]]:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), "worktree", "list", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0:
        return []
    entries: list[dict[str, str]] = []
    cur: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        if not line.strip():
            if cur:
                entries.append(cur)
                cur = {}
            continue
        if line.startswith("worktree "):
            cur["path"] = line[len("worktree "):].strip()
        elif line.startswith("branch "):
            cur["branch"] = line[len("branch "):].strip()
        elif line.startswith("HEAD "):
            cur["head"] = line[len("HEAD "):].strip()
    if cur:
        entries.append(cur)
    return entries


# ---------------------------------------------------------------------------
# Subcommand handlers
# ---------------------------------------------------------------------------


def _emit_json(obj: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj, indent=2, ensure_ascii=False) + "\n")


def _cmd_osc7577_emit(args: argparse.Namespace) -> int:
    token = args.token if args.token is not None else os.environ.get("OSC7577_TOKEN", "")
    if not token:
        if args.strict:
            sys.stderr.write("Error: OSC7577_TOKEN is not set.\n")
            return 2
        sys.stderr.write("Info: OSC7577_TOKEN is unset; skipping OSC 7577 resume emit.\n")
        return 0
    argv = list(args.argv)
    if argv and argv[0] == "--":
        argv = argv[1:]
    epoch = int(time.time()) if args.time is None else int(args.time)
    frame = build_osc7577_set_frame(pid=args.pid, epoch=epoch, argv=argv, token=token, cwd=args.cwd)
    if args.json:
        _emit_json({"ok": True, "action": "set", "bytes": len(frame.encode("utf-8")), "frame": frame})
    else:
        sys.stdout.write(frame)
        sys.stdout.flush()
    return 0


def _cmd_osc7577_clear(args: argparse.Namespace) -> int:
    token = args.token if args.token is not None else os.environ.get("OSC7577_TOKEN", "")
    if not token:
        if args.strict:
            sys.stderr.write("Error: OSC7577_TOKEN is not set.\n")
            return 2
        sys.stderr.write("Info: OSC7577_TOKEN is unset; skipping OSC 7577 resume clear.\n")
        return 0
    epoch = int(time.time()) if args.time is None else int(args.time)
    frame = build_osc7577_clear_frame(pid=args.pid, epoch=epoch, token=token)
    if args.json:
        _emit_json({"ok": True, "action": "clear", "bytes": len(frame.encode("utf-8")), "frame": frame})
    else:
        sys.stdout.write(frame)
        sys.stdout.flush()
    return 0


def _cmd_osc7577_verify(args: argparse.Namespace) -> int:
    token = args.token if args.token is not None else os.environ.get("OSC7577_TOKEN", "")
    if not token:
        sys.stderr.write("Error: OSC7577_TOKEN (or --token) is required for osc7577-verify.\n")
        return 2
    frame = args.frame if args.frame is not None else sys.stdin.read()
    res = verify_osc7577_frame(frame, token=token, now=args.now, max_skew=args.max_skew)
    _emit_json(res)
    return 0


def _cmd_osc7501_status(args: argparse.Namespace) -> int:
    frame = build_osc7501_frame(
        state=args.state,
        status_id=args.id,
        kind=args.kind,
        progress=args.progress,
        app=args.app,
        title=args.title,
        msg=args.msg,
    )
    if args.json:
        _emit_json({"ok": True, "state": args.state.lower(), "frame": frame})
    else:
        sys.stdout.write(frame)
        sys.stdout.flush()
    return 0


def _build_spawn_args(
    *,
    name: str,
    cwd: str,
    epic: str,
    card: str,
    command: list[str],
    port_base: int | None = None,
    port_span: int | None = None,
    parent: str | None = None,
    space: str | None = None,
    tab: str | None = None,
    race: str | None = None,
    slot: str | None = None,
    extra_labels: list[str] | None = None,
    bg: bool = True,
    keep: bool = True,
) -> list[str]:
    clean_name = _slugify(name, fallback="cns-worker")
    clean_epic = _validate_safe_id(epic, "epic")
    clean_card = _validate_safe_id(card, "card")
    clean_cwd = str(Path(cwd).expanduser().resolve())
    cmd_tail = list(command)
    if cmd_tail and cmd_tail[0] == "--":
        cmd_tail = cmd_tail[1:]
    if not cmd_tail:
        raise BridgeError("spawn-worker requires a command after '--'")

    hc_args = ["run"]
    if bg:
        hc_args.append("--bg")
    if keep:
        hc_args.append("--keep")
    hc_args.extend(["--name", clean_name, "--cwd", clean_cwd])
    hc_args.extend(["--label", f"cns.epic={clean_epic}"])
    hc_args.extend(["--label", f"cns.card={clean_card}"])
    if port_base is not None:
        hc_args.extend(["--label", f"cns.port_base={int(port_base)}"])
    if race:
        hc_args.extend(["--label", f"cns.race={_validate_safe_id(race, 'race')}"])
    if slot:
        hc_args.extend(["--label", f"cns.slot={_slugify(slot, fallback='slot')}"])
    eff_parent = parent if parent is not None else os.environ.get("HC_TERMINAL_ID", "").strip()
    if eff_parent:
        hc_args.extend(["--label", f"cns.parent={eff_parent}"])
    if space:
        hc_args.extend(["--label", f"herdr.space={space}"])
    if tab:
        hc_args.extend(["--label", f"herdr.tab={tab}"])
    for lbl in extra_labels or []:
        if "=" not in lbl:
            raise BridgeError(f"Invalid label (expected key=value): {lbl!r}")
        k, _v = lbl.split("=", 1)
        if not _SAFE_LABEL_KEY_RE.match(k):
            raise BridgeError(f"Invalid label key: {k!r}")
        hc_args.extend(["--label", lbl])

    hc_args.append("--")
    if port_base is not None:
        span = int(port_span) if port_span is not None else _DEFAULT_PORT_SPAN
        port_end = int(port_base) + max(span, 1) - 1
        hc_args.extend(
            [
                "env",
                f"CNS_WORKTREE_PORT_BASE={int(port_base)}",
                f"CNS_WORKTREE_PORT_SPAN={span}",
                f"CNS_WORKTREE_PORT_END={port_end}",
            ]
        )
    hc_args.extend(cmd_tail)
    return hc_args


def _cmd_spawn_worker(args: argparse.Namespace) -> int:
    hc_args = _build_spawn_args(
        name=args.name or f"{args.epic}-{args.card}",
        cwd=args.cwd,
        epic=args.epic,
        card=args.card,
        command=args.command,
        port_base=args.port_base,
        port_span=args.port_span,
        parent=args.parent,
        space=args.space,
        tab=args.tab,
        race=args.race,
        slot=args.slot,
        extra_labels=args.label,
        bg=not args.foreground,
        keep=not args.no_keep,
    )
    res = _run_hc(hc_args, hc_bin=args.hc_bin, dry_run=args.dry_run)
    _emit_json({"action": "spawn-worker", **res})
    return 0 if res["ok"] else (res["returncode"] or 1)


def _cmd_launch_race(args: argparse.Namespace) -> int:
    repo = Path(args.repo).expanduser().resolve()
    manifest_path = _find_race_manifest(repo, args.race_id)
    if manifest_path is None:
        raise BridgeError(f"Worktree race manifest not found: {args.race_id!r}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise BridgeError(f"Race manifest must be a JSON object: {manifest_path}")
    include_private = bool(getattr(args, "include_private", False))
    if not include_private:
        priv_epics, priv_cards = _build_private_index(repo)
        m_epic = str(manifest.get("epic") or args.epic or "").strip() or None
        m_card = str(manifest.get("card_id") or args.card or "").strip() or None
        refs_priv = bool(
            _is_private_meta(manifest)
            or (m_epic and m_epic in priv_epics)
            or (m_card and ((m_epic, m_card) in priv_cards or (None, m_card) in priv_cards))
        )
        if refs_priv:
            raise BridgeError(
                f"PRIV-06 refused launching private race manifest {args.race_id!r} without --include-private."
            )
    race_id = str(manifest.get("race_id") or args.race_id)
    epic = str(manifest.get("epic") or args.epic or "UNSPECIFIED")
    card_id = str(manifest.get("card_id") or args.card or "UNSPECIFIED")
    slots = manifest.get("slots")
    if not isinstance(slots, list) or not slots:
        raise BridgeError(f"Race manifest has no slots: {manifest_path}")

    cmd_tail = list(args.command)
    if cmd_tail and cmd_tail[0] == "--":
        cmd_tail = cmd_tail[1:]
    if not cmd_tail:
        cmd_tail = ["sh"]

    parent = args.parent if args.parent is not None else os.environ.get("HC_TERMINAL_ID", "").strip()
    callback_note = (
        f"Report back to parent terminal via: hc send {parent} \"<summary>\""
        if parent
        else "Report back to coordinator via: cns board post"
    )

    launched: list[dict[str, Any]] = []
    ok_all = True
    for slot in slots:
        if not isinstance(slot, dict):
            continue
        wt = slot.get("worktree_path")
        if not wt:
            launched.append({"slot": slot.get("label"), "skipped": True, "reason": "missing_worktree_path"})
            continue
        label = str(slot.get("label") or f"slot-{slot.get('slot', 0)}")
        port_base = slot.get("port_base")
        port_span = slot.get("port_span") or _DEFAULT_PORT_SPAN
        slot_name = f"race-{race_id}-{label}"
        hc_args = _build_spawn_args(
            name=slot_name,
            cwd=str(wt),
            epic=epic,
            card=card_id,
            command=cmd_tail,
            port_base=int(port_base) if isinstance(port_base, int) else None,
            port_span=int(port_span) if isinstance(port_span, int) else _DEFAULT_PORT_SPAN,
            parent=parent or None,
            space=args.space,
            race=race_id,
            slot=label,
        )
        res = _run_hc(hc_args, hc_bin=args.hc_bin, dry_run=args.dry_run)
        if not res["ok"]:
            ok_all = False
        launched.append(
            {
                "slot": label,
                "name": _slugify(slot_name),
                "worktree_path": str(wt),
                "port_base": port_base,
                "port_span": port_span,
                "callback": callback_note,
                **res,
            }
        )

    _emit_json(
        {
            "ok": ok_all,
            "action": "launch-race",
            "race_id": race_id,
            "epic": epic,
            "card_id": card_id,
            "parent": parent or None,
            "callback_instruction": callback_note,
            "dry_run": bool(args.dry_run),
            "launched": launched,
        }
    )
    return 0 if ok_all else 1


def _format_board_notice(msg: dict[str, Any]) -> str:
    seq = msg.get("seq", "?")
    sender = msg.get("from") or msg.get("from_agent") or msg.get("agent") or "unknown"
    kind = msg.get("kind") or msg.get("priority") or "note"
    text = _redact_secrets(
        str(msg.get("message") or msg.get("body") or msg.get("text") or "")
    ).replace("\r", " ").replace("\n", " ").strip()
    if len(text) > 280:
        text = text[:277] + "..."
    return f"[CNS board #{seq} {kind} from {sender}] {text}"


def _cmd_relay_board(args: argparse.Namespace) -> int:
    repo = Path(args.repo).expanduser().resolve()
    messages, excluded_private = _load_board_messages(
        repo,
        limit=args.limit,
        include_private=bool(args.include_private),
    )
    if args.since is not None:
        filtered: list[dict[str, Any]] = []
        for m in messages:
            seq = m.get("seq")
            if isinstance(seq, int) and seq > args.since:
                filtered.append(m)
            elif not isinstance(seq, int):
                filtered.append(m)
        messages = filtered

    hc_ok, terminals, hc_err = _hc_list_terminals(hc_bin=args.hc_bin)
    targets: list[dict[str, Any]] = []
    if args.target:
        for t in args.target:
            matched = next((x for x in terminals if _terminal_addr(x) == t), None)
            targets.append(matched or {"addr": t, "labels": {}, "status": "unknown"})
    else:
        for term in terminals:
            labels = _terminal_labels(term)
            if args.label_filter:
                if "=" not in args.label_filter:
                    raise BridgeError(f"Invalid --label-filter (expected key=value): {args.label_filter!r}")
                lk, lv = args.label_filter.split("=", 1)
                if labels.get(lk) != lv:
                    continue
            elif not any(k.startswith("cns.") for k in labels):
                continue
            targets.append(term)

    delivered: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    ok_all = True

    for msg in messages:
        notice = _format_board_notice(msg)
        for term in targets:
            addr = _terminal_addr(term)
            if not addr:
                continue
            if _terminal_is_blocked(term) and not args.force:
                skipped.append({"target": addr, "seq": msg.get("seq"), "reason": "terminal_blocked"})
                continue
            res = _run_hc(["send", addr, notice], hc_bin=args.hc_bin, dry_run=args.dry_run)
            if not res["ok"]:
                ok_all = False
            delivered.append({"target": addr, "seq": msg.get("seq"), "notice": notice, **res})

    _emit_json(
        {
            "ok": ok_all,
            "action": "relay-board",
            "hc_available": hc_ok,
            "hc_error": hc_err,
            "dry_run": bool(args.dry_run),
            "messages_selected": len(messages),
            "excluded_private_messages": excluded_private,
            "delivered": delivered,
            "skipped": skipped,
        }
    )
    return 0 if ok_all else 1


def _cmd_sync_labels(args: argparse.Namespace) -> int:
    repo = Path(args.repo).expanduser().resolve()
    epics, _counts = _load_epics_and_cards(repo, include_private=False)
    races, _excluded_races = _load_races(repo, include_private=False)
    worktrees = _parse_git_worktrees(repo)

    # Index worktree paths -> race slot metadata
    wt_meta: dict[str, dict[str, str]] = {}
    for race in races:
        rid = str(race.get("race_id") or "")
        epic = str(race.get("epic") or "")
        card = str(race.get("card_id") or "")
        for slot in race.get("slots") or []:
            if not isinstance(slot, dict):
                continue
            wt_norm = _norm_path(slot.get("worktree_path"))
            if not wt_norm:
                continue
            info: dict[str, str] = {}
            if epic:
                info["cns.epic"] = epic
            if card:
                info["cns.card"] = card
            if rid:
                info["cns.race"] = rid
            if slot.get("label"):
                info["cns.slot"] = str(slot["label"])
            if isinstance(slot.get("port_base"), int):
                info["cns.port_base"] = str(slot["port_base"])
            wt_meta[wt_norm] = info

    # Index active claimed cards by agent name
    agent_claims: dict[str, dict[str, str]] = {}
    for ep in epics:
        for card in ep.get("cards") or []:
            if card.get("status") == "in_progress" and card.get("agent"):
                agent_claims[str(card["agent"])] = {
                    "cns.epic": str(ep["id"]),
                    "cns.card": str(card["id"]),
                }

    # Index git worktree paths
    known_wts = {_norm_path(w.get("path")): w for w in worktrees if _norm_path(w.get("path"))}

    hc_ok, terminals, hc_err = _hc_list_terminals(hc_bin=args.hc_bin)
    updates: list[dict[str, Any]] = []
    ok_all = True
    for term in terminals:
        addr = _terminal_addr(term)
        if not addr:
            continue
        cwd_norm = _norm_path(term.get("cwd"))
        desired: dict[str, str] = {}
        if cwd_norm and cwd_norm in wt_meta:
            desired.update(wt_meta[cwd_norm])
        labels = _terminal_labels(term)
        term_name = str(term.get("name") or "")
        if not desired and term_name in agent_claims:
            desired.update(agent_claims[term_name])
        if cwd_norm and cwd_norm in known_wts and known_wts[cwd_norm].get("branch"):
            branch = known_wts[cwd_norm]["branch"]
            if branch.startswith("refs/heads/"):
                branch = branch[len("refs/heads/"):]
            desired.setdefault("cns.branch", branch)
        diff = {k: v for k, v in desired.items() if labels.get(k) != v}
        if not diff:
            continue
        hc_args = ["label", addr]
        for k, v in sorted(diff.items()):
            hc_args.append(f"{k}={v}")
        res = _run_hc(hc_args, hc_bin=args.hc_bin, dry_run=args.dry_run)
        if not res["ok"]:
            ok_all = False
        updates.append({"target": addr, "cwd": cwd_norm, "labels": diff, **res})

    _emit_json(
        {
            "ok": ok_all,
            "action": "sync-labels",
            "hc_available": hc_ok,
            "hc_error": hc_err,
            "dry_run": bool(args.dry_run),
            "worktrees_found": len(known_wts),
            "terminals_scanned": len(terminals),
            "updates": updates,
        }
    )
    return 0 if ok_all else 1


def _cmd_snapshot(args: argparse.Namespace) -> int:
    repo = Path(args.repo).expanduser().resolve()
    include_private = bool(args.include_private)
    epics, ep_counts = _load_epics_and_cards(repo, include_private=include_private)
    races, excluded_races = _load_races(repo, include_private=include_private)
    messages, excluded_messages = _load_board_messages(
        repo,
        limit=args.board_limit,
        include_private=include_private,
    )
    hc_ok, terminals, hc_err = _hc_list_terminals(hc_bin=args.hc_bin)

    # Correlate terminals with epics/cards/races via cns.* labels or cwd
    wt_to_race: dict[str, str] = {}
    for race in races:
        rid = str(race.get("race_id") or "")
        for slot in race.get("slots") or []:
            if isinstance(slot, dict):
                wtn = _norm_path(slot.get("worktree_path"))
                if wtn:
                    wt_to_race[wtn] = rid

    correlated: list[dict[str, Any]] = []
    for term in terminals:
        labels = _terminal_labels(term)
        cwd_norm = _norm_path(term.get("cwd"))
        correlated.append(
            {
                "addr": _terminal_addr(term),
                "name": term.get("name"),
                "cwd": cwd_norm,
                "status": term.get("status") or term.get("state") or "unknown",
                "labels": labels,
                "matched_epic": labels.get("cns.epic"),
                "matched_card": labels.get("cns.card"),
                "matched_race": labels.get("cns.race") or (wt_to_race.get(cwd_norm) if cwd_norm else None),
                "port_base": labels.get("cns.port_base"),
            }
        )

    payload = {
        "ok": True,
        "schema": "cns-herdr-snapshot/v1",
        "repo_root": str(repo),
        "privacy": {
            "priv06_enforced": not include_private,
            "include_private": include_private,
            "excluded_private_epics": ep_counts["excluded_private_epics"],
            "excluded_private_cards": ep_counts["excluded_private_cards"],
            "excluded_private_races": excluded_races,
            "excluded_private_messages": excluded_messages,
        },
        "hc": {
            "available": hc_ok,
            "error": hc_err,
            "terminal_count": len(correlated),
            "terminals": correlated,
        },
        "epics": epics,
        "races": races,
        "board_tail": messages,
    }
    _emit_json(payload)
    return 0


# ---------------------------------------------------------------------------
# CLI entrypoint
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hc-cns-bridge.py",
        description="SwarmCNS bridge for herdr-core (hc) OSC 7577/7501 protocols and orchestration.",
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)

    # osc7577-emit
    p_emit = sub.add_parser("osc7577-emit", help="Emit an authenticated OSC 7577 resume-set frame.")
    p_emit.add_argument("--pid", type=int, default=os.getpid())
    p_emit.add_argument("--time", type=int, default=None, help="Unix epoch override (defaults to now).")
    p_emit.add_argument("--cwd", default=None, help="Absolute working directory.")
    p_emit.add_argument("--token", default=None, help="Token override (defaults to OSC7577_TOKEN env var).")
    p_emit.add_argument("--strict", action="store_true", help="Exit non-zero when OSC7577_TOKEN is unset.")
    p_emit.add_argument("--json", action="store_true")
    p_emit.add_argument("argv", nargs=argparse.REMAINDER)
    p_emit.set_defaults(func=_cmd_osc7577_emit)

    # osc7577-clear
    p_clr = sub.add_parser("osc7577-clear", help="Emit an authenticated OSC 7577 resume-clear frame.")
    p_clr.add_argument("--pid", type=int, default=os.getpid())
    p_clr.add_argument("--time", type=int, default=None)
    p_clr.add_argument("--token", default=None)
    p_clr.add_argument("--strict", action="store_true")
    p_clr.add_argument("--json", action="store_true")
    p_clr.set_defaults(func=_cmd_osc7577_clear)

    # osc7577-verify
    p_ver = sub.add_parser("osc7577-verify", help="Verify an OSC 7577 frame per herdr-core protocol.rs.")
    p_ver.add_argument("--frame", default=None, help="Frame string (reads stdin when omitted).")
    p_ver.add_argument("--token", default=None)
    p_ver.add_argument("--now", type=int, default=None, help="Reference epoch for skew check.")
    p_ver.add_argument("--max-skew", type=int, default=OSC7577_MAX_SKEW_SECONDS)
    p_ver.set_defaults(func=_cmd_osc7577_verify)

    # osc7501-status
    p_st = sub.add_parser("osc7501-status", help="Emit an OSC 7501 program status frame.")
    p_st.add_argument("--state", required=True, choices=sorted(OSC7501_STATES))
    p_st.add_argument("--id", default=None)
    p_st.add_argument("--kind", default=None, choices=sorted(OSC7501_KINDS))
    p_st.add_argument("--progress", type=int, default=None)
    p_st.add_argument("--app", default=None)
    p_st.add_argument("--title", default=None)
    p_st.add_argument("--msg", default=None)
    p_st.add_argument("--json", action="store_true")
    p_st.set_defaults(func=_cmd_osc7501_status)

    # spawn-worker
    p_sp = sub.add_parser("spawn-worker", help="Launch a labeled persistent hc worker terminal.")
    p_sp.add_argument("--epic", required=True)
    p_sp.add_argument("--card", required=True)
    p_sp.add_argument("--cwd", required=True)
    p_sp.add_argument("--name", default=None)
    p_sp.add_argument("--port-base", type=int, default=None)
    p_sp.add_argument("--port-span", type=int, default=_DEFAULT_PORT_SPAN)
    p_sp.add_argument("--parent", default=None)
    p_sp.add_argument("--space", default=None)
    p_sp.add_argument("--tab", default=None)
    p_sp.add_argument("--race", default=None)
    p_sp.add_argument("--slot", default=None)
    p_sp.add_argument("--label", action="append", default=[])
    p_sp.add_argument("--foreground", action="store_true")
    p_sp.add_argument("--no-keep", action="store_true")
    p_sp.add_argument("--dry-run", action="store_true")
    p_sp.add_argument("--hc-bin", default=None)
    p_sp.add_argument("command", nargs=argparse.REMAINDER)
    p_sp.set_defaults(func=_cmd_spawn_worker)

    # launch-race
    p_lr = sub.add_parser("launch-race", help="Launch one labeled hc terminal per worktree race slot.")
    p_lr.add_argument("--repo", default=".")
    p_lr.add_argument("--race-id", required=True)
    p_lr.add_argument("--epic", default=None)
    p_lr.add_argument("--card", default=None)
    p_lr.add_argument("--parent", default=None)
    p_lr.add_argument("--space", default=None)
    p_lr.add_argument("--include-private", action="store_true")
    p_lr.add_argument("--dry-run", action="store_true")
    p_lr.add_argument("--hc-bin", default=None)
    p_lr.add_argument("command", nargs=argparse.REMAINDER)
    p_lr.set_defaults(func=_cmd_launch_race)

    # relay-board
    p_rb = sub.add_parser("relay-board", help="Relay PRIV-06-filtered .cns-board messages via hc send.")
    p_rb.add_argument("--repo", default=".")
    p_rb.add_argument("--limit", type=int, default=10)
    p_rb.add_argument("--since", type=int, default=None)
    p_rb.add_argument("--target", action="append", default=[])
    p_rb.add_argument("--label-filter", default=None)
    p_rb.add_argument("--force", action="store_true", help="Send even if target terminal reports blocked.")
    p_rb.add_argument("--include-private", action="store_true")
    p_rb.add_argument("--dry-run", action="store_true")
    p_rb.add_argument("--hc-bin", default=None)
    p_rb.set_defaults(func=_cmd_relay_board)

    # sync-labels
    p_sl = sub.add_parser("sync-labels", help="Correlate hc ls --json terminals with worktrees and apply cns.* labels.")
    p_sl.add_argument("--repo", default=".")
    p_sl.add_argument("--dry-run", action="store_true")
    p_sl.add_argument("--hc-bin", default=None)
    p_sl.set_defaults(func=_cmd_sync_labels)

    # snapshot
    p_sn = sub.add_parser("snapshot", help="Emit standalone PRIV-06-filtered JSON snapshot + hc correlation.")
    p_sn.add_argument("--repo", default=".")
    p_sn.add_argument("--board-limit", type=int, default=20)
    p_sn.add_argument("--include-private", action="store_true")
    p_sn.add_argument("--hc-bin", default=None)
    p_sn.set_defaults(func=_cmd_snapshot)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except BridgeError as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
