#!/usr/bin/env python3
"""Pure-stdlib Lean 4 lexical scanner, import/declaration DAG builder, and EOS card syncer.

Implements the 3-layer Interface-First Lean 4 proof swarm model (`EPIC_010_LEN`):
1. Frozen Interface Layer (`*Defs.lean`, `*Stmt.lean`, or `lean.locked_paths`)
2. Disjoint Leaf Proof Layer (`Proofs/**/*.lean` -> 1:1 `LN-*` cards with exclusive `owns_paths`)
3. Assembly Layer (`Assembly.lean` -> discharges configured `goal_theorems`)

Zero external dependencies (Python 3.10+ stdlib + PyYAML via EOS core only).
Never imports sibling optional modules (`modules/theory`, etc.).
"""

from __future__ import annotations

import fnmatch
import os
import re
import shutil
import subprocess
import sys
import time
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

_HERE = Path(__file__).resolve().parent
for _cand in (_HERE.parent.parent, _HERE.parent.parent / "framework"):
    if (_cand / "epic.py").is_file() and (_cand / "cns_config.py").is_file():
        if str(_cand) not in sys.path:
            sys.path.insert(0, str(_cand))
        break

DEFAULT_LOCKED_PATH_PATTERNS: tuple[str, ...] = (
    "*Defs.lean",
    "*Stmt.lean",
    "**/*Defs.lean",
    "**/*Stmt.lean",
)

_DECL_KEYWORDS = (
    "theorem",
    "lemma",
    "def",
    "abbrev",
    "structure",
    "inductive",
    "class",
    "axiom",
    "opaque",
)
_DECL_KW_SET = frozenset(_DECL_KEYWORDS)
_MODIFIER_WORDS = frozenset({"private", "protected", "noncomputable", "unsafe", "partial", "scoped", "local"})
_TOP_BREAK_WORDS = frozenset(
    {
        "import",
        "namespace",
        "section",
        "end",
        "open",
        "variable",
        "universe",
        "universes",
        "attribute",
        "mutual",
        "instance",
        "example",
        "initialize",
        "builtin_initialize",
        "elab",
        "elab_rules",
        "macro",
        "macro_rules",
        "syntax",
        "infix",
        "infixl",
        "infixr",
        "prefix",
        "postfix",
        "notation",
        "set_option",
        "export",
        "deriving",
    }
    | _DECL_KW_SET
)

_SKIP_SCAN_DIRS = frozenset(
    {
        ".git",
        ".lake",
        ".cns-site",
        ".cns-board",
        ".cns-chat",
        ".cns-local",
        ".eos-site",
        ".eos-board",
        ".eos-chat",
        ".eos-local",
        "__pycache__",
        ".pytest_cache",
        "node_modules",
        "cns",
        "eos",
    }
)

_IDENT_CHAR_RE = re.compile(r"[A-Za-z0-9_'\u0370-\u03ff\u1f00-\u1fff]")
_IDENT_PART = r"(?:«[^»\n]+»|[A-Za-z_\u0370-\u03ff\u1f00-\u1fff][A-Za-z0-9_'?!\u0370-\u03ff\u1f00-\u1fff]*)"
_QUAL_IDENT_RE = re.compile(rf"^{_IDENT_PART}(?:\.{_IDENT_PART})*$")
_IMPORT_LINE_RE = re.compile(r"^(?:(?:public|meta)\s+)*import\s+(.+)$")
_NAMESPACE_LINE_RE = re.compile(rf"^namespace\s+({_IDENT_PART}(?:\.{_IDENT_PART})*)\s*$")
_SECTION_LINE_RE = re.compile(rf"^section(?:\s+({_IDENT_PART}(?:\.{_IDENT_PART})*))?\s*$")
_END_LINE_RE = re.compile(rf"^end(?:\s+({_IDENT_PART}(?:\.{_IDENT_PART})*))?\s*$")
_OPEN_LINE_RE = re.compile(r"^open(?:\s+scoped)?\s+(.+)$")
_SORRY_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_'])(sorry|admit)(?![A-Za-z0-9_'])")
_REF_TOKEN_RE = re.compile(rf"(?<![A-Za-z0-9_']){_IDENT_PART}(?:\.{_IDENT_PART})*(?![A-Za-z0-9_'])")


class LeanDagError(RuntimeError):
    """Base error for Lean DAG parsing and card synchronization."""


class LeanDagCycleError(LeanDagError):
    """Raised when the Lean module import graph or declaration graph contains a cycle."""

    def __init__(self, kind: str, cycles: list[list[str]]) -> None:
        self.kind = kind
        self.cycles = cycles
        preview = "; ".join(" -> ".join(c) for c in cycles[:3])
        super().__init__(f"Lean {kind} DAG contains cycle(s): {preview}")


class LeanLockedInterfaceError(LeanDagError):
    """Raised when a frozen interface file (*Defs.lean / *Stmt.lean / lean.locked_paths) would be mutated."""


class LeanSyncError(LeanDagError):
    """Raised when card sync configuration or goal resolution fails."""


@dataclass
class LeanDecl:
    name: str
    qualname: str
    kind: str
    file: str
    module: str
    line: int
    end_line: int
    namespace: str
    modifiers: list[str] = field(default_factory=list)
    attributes: list[str] = field(default_factory=list)
    signature: str = ""
    body: str = ""
    has_sorry: bool = False
    sorry_lines: list[int] = field(default_factory=list)
    admit_lines: list[int] = field(default_factory=list)
    refs: list[str] = field(default_factory=list)
    open_namespaces: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "qualname": self.qualname,
            "kind": self.kind,
            "file": self.file,
            "module": self.module,
            "line": self.line,
            "end_line": self.end_line,
            "namespace": self.namespace,
            "modifiers": list(self.modifiers),
            "attributes": list(self.attributes),
            "signature": self.signature,
            "has_sorry": self.has_sorry,
            "sorry_lines": list(self.sorry_lines),
            "admit_lines": list(self.admit_lines),
            "refs": list(self.refs),
        }


@dataclass
class LeanFileInfo:
    path: str
    module: str
    imports: list[str] = field(default_factory=list)
    decls: list[LeanDecl] = field(default_factory=list)
    sorry_locations: list[dict[str, Any]] = field(default_factory=list)
    open_namespaces: list[str] = field(default_factory=list)
    locked: bool = False
    raw_text: str = ""
    stripped_text: str = ""
    comment_stripped_text: str = ""

    @property
    def sorry_count(self) -> int:
        return len(self.sorry_locations)

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "module": self.module,
            "imports": list(self.imports),
            "decls": [d.to_dict() for d in self.decls],
            "sorry_locations": list(self.sorry_locations),
            "sorry_count": self.sorry_count,
            "locked": self.locked,
        }


@dataclass
class LeanProjectDAG:
    repo_root: str
    lean_root: str
    files: dict[str, LeanFileInfo] = field(default_factory=dict)
    module_to_file: dict[str, str] = field(default_factory=dict)
    module_imports: dict[str, list[str]] = field(default_factory=dict)
    external_imports: dict[str, list[str]] = field(default_factory=dict)
    module_cycles: list[list[str]] = field(default_factory=list)
    decls: dict[str, LeanDecl] = field(default_factory=dict)
    decl_deps: dict[str, list[str]] = field(default_factory=dict)
    decl_rdeps: dict[str, list[str]] = field(default_factory=dict)
    decl_cycles: list[list[str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "repo_root": self.repo_root,
            "lean_root": self.lean_root,
            "files": {k: v.to_dict() for k, v in sorted(self.files.items())},
            "module_to_file": dict(sorted(self.module_to_file.items())),
            "module_imports": {k: list(v) for k, v in sorted(self.module_imports.items())},
            "external_imports": {k: list(v) for k, v in sorted(self.external_imports.items())},
            "module_cycles": [list(c) for c in self.module_cycles],
            "decl_deps": {k: list(v) for k, v in sorted(self.decl_deps.items())},
            "decl_rdeps": {k: list(v) for k, v in sorted(self.decl_rdeps.items())},
            "decl_cycles": [list(c) for c in self.decl_cycles],
        }


def _strip_lean_lexical(text: str, *, strip_strings: bool) -> str:
    """Strip nested ``/- ... -/`` and ``--`` comments (and optionally string/char literals).

    Preserves exact newline positions so line numbers match the original source 1:1.
    """
    n = len(text)
    if n == 0:
        return ""
    out: list[str] = []
    i = 0
    block_depth = 0
    in_string = False
    in_interp_string = False
    interp_brace_stack: list[int] = []

    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""

        if block_depth > 0:
            if ch == "/" and nxt == "-":
                block_depth += 1
                out.append("  ")
                i += 2
                continue
            if ch == "-" and nxt == "/":
                block_depth -= 1
                out.append("  ")
                i += 2
                continue
            out.append("\n" if ch == "\n" else " ")
            i += 1
            continue

        if in_string:
            if ch == "\\" and i + 1 < n:
                esc_ch = text[i + 1]
                if strip_strings:
                    out.append(" ")
                    out.append("\n" if esc_ch == "\n" else " ")
                else:
                    out.append("\\" + esc_ch)
                i += 2
                continue
            if in_interp_string and ch == "{":
                interp_brace_stack.append(0)
                in_string = False
                in_interp_string = False
                out.append(" " if strip_strings else "{")
                i += 1
                continue
            if ch == '"':
                in_string = False
                in_interp_string = False
                out.append(" " if strip_strings else '"')
                i += 1
                continue
            out.append("\n" if ch == "\n" else (" " if strip_strings else ch))
            i += 1
            continue

        # Outside comments and strings
        if interp_brace_stack:
            if ch == "{":
                interp_brace_stack[-1] += 1
                out.append("{")
                i += 1
                continue
            if ch == "}":
                if interp_brace_stack[-1] == 0:
                    interp_brace_stack.pop()
                    in_string = True
                    in_interp_string = True
                    out.append(" " if strip_strings else "}")
                    i += 1
                    continue
                interp_brace_stack[-1] -= 1
                out.append("}")
                i += 1
                continue
        if ch == "/" and nxt == "-":
            block_depth = 1
            out.append("  ")
            i += 2
            continue
        if ch == "-" and nxt == "-":
            while i < n and text[i] != "\n":
                out.append(" ")
                i += 1
            continue
        if ch == "r":
            prev_ch = text[i - 1] if i > 0 else ""
            if not (prev_ch and (_IDENT_CHAR_RE.match(prev_ch) or prev_ch == "»")):
                j = i + 1
                while j < n and text[j] == "#":
                    j += 1
                if j < n and text[j] == '"':
                    hash_count = j - (i + 1)
                    close_seq = '"' + ("#" * hash_count)
                    open_span = text[i : j + 1]
                    out.append((" " * len(open_span)) if strip_strings else open_span)
                    i = j + 1
                    while i < n:
                        if text.startswith(close_seq, i):
                            out.append((" " * len(close_seq)) if strip_strings else close_seq)
                            i += len(close_seq)
                            break
                        rc = text[i]
                        out.append("\n" if rc == "\n" else (" " if strip_strings else rc))
                        i += 1
                    continue
        if ch == '"':
            in_string = True
            in_interp_string = i > 0 and text[i - 1] == "!" and (i == 1 or text[i - 2] != "\\")
            out.append(" " if strip_strings else '"')
            i += 1
            continue
        if ch == "'":
            # Distinguish Lean char literals ('a', '\n', '\"', '\x41', '\u0041') from primed identifiers (x')
            prev_ch = text[i - 1] if i > 0 else ""
            if not (prev_ch and (_IDENT_CHAR_RE.match(prev_ch) or prev_ch == "»")):
                if nxt == "\\" and i + 2 < n and text[i + 2] != "\n":
                    # Scan escaped char literal up to closing ' on same line
                    j = i + 2
                    if text[j] == "x" and j + 2 < n:
                        j += 3
                    elif text[j] == "u" and j + 4 < n:
                        j += 5
                    else:
                        j += 1
                    if j < n and text[j] == "'":
                        span = text[i : j + 1]
                        out.append((" " * len(span)) if strip_strings else span)
                        i = j + 1
                        continue
                elif nxt not in ("", "'", "\n") and i + 2 < n and text[i + 2] == "'":
                    span = text[i : i + 3]
                    out.append((" " * 3) if strip_strings else span)
                    i += 3
                    continue

        out.append(ch)
        i += 1

    return "".join(out)


def strip_lean_comments_and_strings(text: str) -> str:
    """Strip nested ``/- ... -/`` and ``--`` comments plus string/char literals, keeping line numbers exact."""
    return _strip_lean_lexical(text, strip_strings=True)


def strip_lean_comments(text: str) -> str:
    """Strip nested ``/- ... -/`` and ``--`` comments while preserving string literals and line numbers."""
    return _strip_lean_lexical(text, strip_strings=False)


def _strip_guillemets(ident: str) -> str:
    parts = [p[1:-1] if p.startswith("«") and p.endswith("»") else p for p in ident.split(".")]
    return ".".join(parts)


def _split_top_level_decl(decl_text: str) -> tuple[str, str]:
    """Split a declaration's stripped text into ``(signature, body)`` at top-level ``:=`` or ``where``."""
    n = len(decl_text)
    paren = 0
    bracket = 0
    brace = 0
    i = 0
    while i < n:
        ch = decl_text[i]
        if ch == "(":
            paren += 1
        elif ch == ")" and paren > 0:
            paren -= 1
        elif ch == "[":
            bracket += 1
        elif ch == "]" and bracket > 0:
            bracket -= 1
        elif ch == "{":
            brace += 1
        elif ch == "}" and brace > 0:
            brace -= 1
        elif paren == 0 and bracket == 0 and brace == 0:
            if ch == ":" and i + 1 < n and decl_text[i + 1] == "=":
                return decl_text[:i].strip(), decl_text[i + 2 :].strip()
            if decl_text.startswith("where", i):
                before_ok = i == 0 or not _IDENT_CHAR_RE.match(decl_text[i - 1])
                after_ok = i + 5 >= n or not _IDENT_CHAR_RE.match(decl_text[i + 5])
                if before_ok and after_ok:
                    return decl_text[:i].strip(), decl_text[i + 5 :].strip()
        i += 1
    return decl_text.strip(), ""


def _parse_attr_and_mods_prefix(tokens: list[str]) -> tuple[list[str], list[str], int]:
    """Consume leading ``@[...]`` attributes and declaration modifiers, returning ``(attrs, mods, next_idx)``."""
    attrs: list[str] = []
    mods: list[str] = []
    idx = 0
    while idx < len(tokens):
        tok = tokens[idx]
        if tok.startswith("@["):
            buf = [tok]
            while idx + 1 < len(tokens) and "]" not in buf[-1]:
                idx += 1
                buf.append(tokens[idx])
            attrs.append(" ".join(buf))
            idx += 1
            continue
        if tok in _MODIFIER_WORDS:
            mods.append(tok)
            idx += 1
            continue
        break
    return attrs, mods, idx


def _extract_attr_blocks(text: str, start_pos: int = 0) -> tuple[list[str], int]:
    """Consume any balanced ``@[...]`` attributes from the beginning of a line."""
    attrs: list[str] = []
    s = text[start_pos:].lstrip()
    consumed = len(text[start_pos:]) - len(s)
    while s.startswith("@["):
        depth = 0
        end_idx = None
        for idx, ch in enumerate(s):
            if ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
                if depth == 0:
                    end_idx = idx
                    break
        if end_idx is None:
            break
        attrs.append(s[: end_idx + 1].strip())
        rest = s[end_idx + 1 :]
        ws = len(rest) - len(rest.lstrip())
        consumed += (end_idx + 1) + ws
        s = rest.lstrip()
    return attrs, start_pos + consumed


def _is_top_break_line(stripped_line: str, indent: int, in_mutual: bool) -> bool:
    s = stripped_line.strip()
    if not s:
        return False
    if s.startswith(("#check", "#eval", "#print", "#reduce", "#synth", "#guard_msgs")):
        return indent == 0
    if s.startswith("@["):
        return indent <= (2 if in_mutual else 0)
    first_tok = s.split(None, 1)[0]
    if first_tok in _MODIFIER_WORDS:
        return indent <= (2 if in_mutual else 0)
    if first_tok in _TOP_BREAK_WORDS:
        if first_tok == "end" and indent > 2:
            return False
        if first_tok in _DECL_KW_SET:
            return indent <= (2 if in_mutual else 0)
        return indent == 0 or (in_mutual and indent <= 2)
    return False


def _find_decl_header(lines: list[str], start_idx: int) -> tuple[list[str], list[str], str, str, int] | None:
    """If ``lines[start_idx]`` begins a top-level declaration (possibly with ``@[...]`` / modifiers), parse header.

    Returns ``(attrs, mods, kind, decl_name, decl_keyword_line_idx)`` or ``None``.
    """
    attrs: list[str] = []
    mods: list[str] = []
    idx = start_idx
    n = len(lines)

    while idx < n:
        raw_l = lines[idx]
        s = raw_l.strip()
        if not s:
            if attrs or mods:
                idx += 1
                continue
            return None
        if s.startswith("@["):
            line_attrs, end_pos = _extract_attr_blocks(s, 0)
            if line_attrs:
                attrs.extend(line_attrs)
                s = s[end_pos:].strip()
                if not s:
                    idx += 1
                    continue
            else:
                # Multi-line attribute block
                buf = [s]
                depth = s.count("[") - s.count("]")
                while depth > 0 and idx + 1 < n:
                    idx += 1
                    buf.append(lines[idx].strip())
                    depth += lines[idx].count("[") - lines[idx].count("]")
                attrs.append(" ".join(buf))
                idx += 1
                continue

        parts = s.split()
        p_idx = 0
        while p_idx < len(parts) and parts[p_idx] in _MODIFIER_WORDS:
            mods.append(parts[p_idx])
            p_idx += 1
        if p_idx >= len(parts):
            idx += 1
            continue
        kw = parts[p_idx]
        if kw not in _DECL_KW_SET:
            return None
        name = ""
        if p_idx + 1 < len(parts):
            cand_name = parts[p_idx + 1]
            # Strip trailing ':' if written `theorem foo: P`
            if cand_name.endswith(":") and len(cand_name) > 1:
                cand_name = cand_name[:-1]
            if _QUAL_IDENT_RE.match(cand_name):
                name = cand_name
        elif idx + 1 < n:
            nxt_parts = lines[idx + 1].strip().split()
            if nxt_parts:
                cand_name = nxt_parts[0].rstrip(":")
                if _QUAL_IDENT_RE.match(cand_name):
                    name = cand_name
        if not name:
            return None
        return attrs, mods, kw, name, idx
    return None


def parse_lean_source(
    text: str,
    *,
    file_path: str = "<memory>.lean",
    module_name: str = "",
    locked: bool = False,
) -> LeanFileInfo:
    """Parse a single Lean 4 source string into imports, namespaces, declarations, and ``sorry`` sites."""
    comment_stripped = strip_lean_comments(text)
    stripped = strip_lean_comments_and_strings(text)
    lines = stripped.split("\n")
    n = len(lines)

    imports: list[str] = []
    decls: list[LeanDecl] = []
    sorry_locations: list[dict[str, Any]] = []
    file_opens: list[str] = []

    scope_stack: list[tuple[str, str]] = []  # ("namespace"|"section", segment)
    open_stack: list[list[str]] = [[]]  # opens per scope level
    in_mutual = False

    def _current_namespace() -> str:
        segs = [val for kind, val in scope_stack if kind == "namespace" and val]
        return ".".join(segs)

    def _active_opens() -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for lvl in open_stack:
            for ns in lvl:
                if ns not in seen:
                    seen.add(ns)
                    out.append(ns)
        return out

    i = 0
    while i < n:
        line = lines[i]
        s = line.strip()
        indent = len(line) - len(line.lstrip())
        if not s:
            i += 1
            continue

        # Imports (only at top level / column 0)
        if indent == 0:
            m_imp = _IMPORT_LINE_RE.match(s)
            if m_imp:
                for tok in m_imp.group(1).split():
                    clean_mod = _strip_guillemets(tok.strip())
                    if clean_mod and clean_mod not in imports:
                        imports.append(clean_mod)
                i += 1
                continue

            m_ns = _NAMESPACE_LINE_RE.match(s)
            if m_ns:
                for seg in m_ns.group(1).split("."):
                    scope_stack.append(("namespace", _strip_guillemets(seg)))
                    open_stack.append([])
                i += 1
                continue

            m_sec = _SECTION_LINE_RE.match(s)
            if m_sec:
                sec_name = _strip_guillemets(m_sec.group(1)) if m_sec.group(1) else ""
                scope_stack.append(("section", sec_name))
                open_stack.append([])
                i += 1
                continue

            m_end = _END_LINE_RE.match(s)
            if m_end:
                if in_mutual and not m_end.group(1):
                    in_mutual = False
                    i += 1
                    continue
                target_raw = m_end.group(1)
                if not target_raw:
                    if scope_stack:
                        scope_stack.pop()
                        if len(open_stack) > 1:
                            open_stack.pop()
                else:
                    segs = [_strip_guillemets(x) for x in target_raw.split(".")]
                    for seg in reversed(segs):
                        while scope_stack:
                            k, v = scope_stack.pop()
                            if len(open_stack) > 1:
                                open_stack.pop()
                            if v == seg:
                                break
                i += 1
                continue

            if s == "mutual" or s.startswith("mutual "):
                in_mutual = True
                i += 1
                continue

            m_open = _OPEN_LINE_RE.match(s)
            if m_open:
                rest = m_open.group(1)
                # Stop before `in` (one-decl scoped open) or `hiding` / `renaming` / `(`
                tokens = rest.split()
                if "in" not in tokens:
                    for tok in tokens:
                        if tok in ("hiding", "renaming") or tok.startswith("("):
                            break
                        clean_ns = _strip_guillemets(tok)
                        if _QUAL_IDENT_RE.match(clean_ns):
                            open_stack[-1].append(clean_ns)
                            if clean_ns not in file_opens:
                                file_opens.append(clean_ns)
                    i += 1
                    continue

        # Check for top-level declaration
        if indent <= (2 if in_mutual else 0):
            hdr = _find_decl_header(lines, i)
            if hdr is not None:
                attrs, mods, kind, raw_name, kw_idx = hdr
                start_line = i + 1
                j = kw_idx + 1
                while j < n:
                    nxt_line = lines[j]
                    nxt_s = nxt_line.strip()
                    nxt_indent = len(nxt_line) - len(nxt_line.lstrip())
                    if nxt_s and _is_top_break_line(nxt_line, nxt_indent, in_mutual):
                        break
                    j += 1
                end_line = j
                while end_line > kw_idx + 1 and not lines[end_line - 1].strip():
                    end_line -= 1
                decl_text = "\n".join(lines[kw_idx:end_line])
                sig_text, body_text = _split_top_level_decl(decl_text)

                clean_name = _strip_guillemets(raw_name)
                cur_ns = _current_namespace()
                if clean_name.startswith("_root_."):
                    qualname = clean_name[len("_root_.") :]
                    short_name = qualname.rsplit(".", 1)[-1]
                else:
                    qualname = f"{cur_ns}.{clean_name}" if cur_ns else clean_name
                    short_name = clean_name.rsplit(".", 1)[-1]

                decls.append(
                    LeanDecl(
                        name=short_name,
                        qualname=qualname,
                        kind=kind,
                        file=file_path,
                        module=module_name,
                        line=start_line,
                        end_line=end_line,
                        namespace=cur_ns,
                        modifiers=mods,
                        attributes=attrs,
                        signature=sig_text,
                        body=body_text,
                        open_namespaces=_active_opens(),
                    )
                )
                i = max(end_line, kw_idx + 1)
                continue

        i += 1

    # Scan sorry / admit locations on stripped text and attach to enclosing declarations
    for line_idx, line in enumerate(lines, start=1):
        for m in _SORRY_TOKEN_RE.finditer(line):
            tok = m.group(1)
            col = m.start() + 1
            enc_decl: LeanDecl | None = None
            for d in decls:
                if d.line <= line_idx <= d.end_line:
                    enc_decl = d
                    break
            if enc_decl is not None:
                enc_decl.has_sorry = True
                if tok == "sorry":
                    enc_decl.sorry_lines.append(line_idx)
                else:
                    enc_decl.admit_lines.append(line_idx)
            sorry_locations.append(
                {
                    "file": file_path,
                    "line": line_idx,
                    "col": col,
                    "kind": tok,
                    "decl": enc_decl.qualname if enc_decl else None,
                }
            )

    return LeanFileInfo(
        path=file_path,
        module=module_name,
        imports=imports,
        decls=decls,
        sorry_locations=sorry_locations,
        open_namespaces=file_opens,
        locked=locked,
        raw_text=text,
        stripped_text=stripped,
        comment_stripped_text=comment_stripped,
    )


def _normalize_rel(path: str) -> str:
    s = str(path or "").strip().replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    s = re.sub(r"/+", "/", s)
    return s.rstrip("/") if s not in ("", "/", ".") else s


def is_locked_lean_path(rel_path: str, locked_patterns: tuple[str, ...] | list[str] | None = None) -> bool:
    """Return True iff ``rel_path`` matches any configured ``lean.locked_paths`` or ``*Defs.lean``/``*Stmt.lean``."""
    norm = _normalize_rel(rel_path)
    if not norm:
        return False
    patterns = tuple(locked_patterns) if locked_patterns is not None else DEFAULT_LOCKED_PATH_PATTERNS
    p_obj = PurePosixPath(norm)
    for raw_pat in patterns:
        pat = _normalize_rel(str(raw_pat))
        if not pat:
            continue
        if pat.endswith("/**"):
            prefix = pat[:-3]
            if prefix and (norm == prefix or norm.startswith(prefix + "/")):
                return True
        if fnmatch.fnmatchcase(norm, pat):
            return True
        try:
            if p_obj.match(pat):
                return True
        except ValueError:
            pass
    return False


def _load_lean_config(repo_root: Path) -> dict[str, Any]:
    try:
        import cns_config
    except ImportError:
        return {}
    cfg = cns_config.load_repo_config(repo_root=repo_root)
    if not cfg:
        try:
            cfg = cns_config.load_config()
        except Exception:
            cfg = {}
    lean_cfg = cfg.get("lean") if isinstance(cfg, dict) else None
    return dict(lean_cfg) if isinstance(lean_cfg, dict) else {}


def configured_locked_patterns(repo_root: Path, override: list[str] | tuple[str, ...] | None = None) -> tuple[str, ...]:
    """Return merged default + configured ``lean.locked_paths`` patterns."""
    if override is not None:
        return tuple(dict.fromkeys([*DEFAULT_LOCKED_PATH_PATTERNS, *[str(x) for x in override if str(x).strip()]]))
    lean_cfg = _load_lean_config(repo_root)
    raw = lean_cfg.get("locked_paths")
    extra = [str(x).strip() for x in raw] if isinstance(raw, list) else []
    return tuple(dict.fromkeys([*DEFAULT_LOCKED_PATH_PATTERNS, *[x for x in extra if x]]))


def detect_lean_root(repo_root: Path, lean_root: Path | None = None) -> Path:
    """Determine the Lean project root directory containing ``lakefile.lean``/``lakefile.toml`` or ``*.lean`` files."""
    root = Path(repo_root).expanduser().resolve()
    if lean_root is not None:
        cand = Path(lean_root).expanduser()
        return (cand if cand.is_absolute() else (root / cand)).resolve()

    lean_cfg = _load_lean_config(root)
    cfg_root = str(lean_cfg.get("root") or "").strip()
    if cfg_root:
        cand = (root / cfg_root).resolve()
        if cand.is_dir():
            return cand

    for lf in ("lakefile.lean", "lakefile.toml"):
        if (root / lf).is_file():
            return root

    # Look for nested lakefile (e.g. formal/lean/lakefile.lean)
    candidates: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_SCAN_DIRS and d != "examples")
        if "lakefile.lean" in filenames or "lakefile.toml" in filenames:
            candidates.append(Path(dirpath).resolve())
    if len(candidates) == 1:
        return candidates[0]
    if candidates:
        # Prefer formal/lean or lean/ if present
        for c in candidates:
            if c.name == "lean":
                return c
        return sorted(candidates)[0]
    return root


def _find_cycles(adj: dict[str, list[str]]) -> list[list[str]]:
    """Deterministic 3-color DFS cycle detector returning simple cycles."""
    state: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
    stack: list[str] = []
    cycles: list[list[str]] = []
    seen_sigs: set[tuple[str, ...]] = set()

    def _dfs(node: str) -> None:
        state[node] = 1
        stack.append(node)
        for nxt in sorted(adj.get(node, ())):
            if nxt not in adj:
                continue
            st = state.get(nxt, 0)
            if st == 1:
                idx = stack.index(nxt)
                cyc = stack[idx:] + [nxt]
                # Canonical rotation for deduplication
                core = cyc[:-1]
                if core:
                    min_pos = min(range(len(core)), key=lambda i: core[i])
                    sig = tuple(core[min_pos:] + core[:min_pos])
                    if sig not in seen_sigs:
                        seen_sigs.add(sig)
                        cycles.append(cyc)
            elif st == 0:
                _dfs(nxt)
        stack.pop()
        state[node] = 2

    for start in sorted(adj):
        if state.get(start, 0) == 0:
            _dfs(start)
    return cycles


def _module_name_for_file(lean_file: Path, lean_root: Path) -> str:
    try:
        rel = lean_file.resolve().relative_to(lean_root.resolve())
    except ValueError:
        rel = Path(lean_file.name)
    parts = list(rel.with_suffix("").parts)
    return ".".join(parts)


def build_lean_dag(
    repo_root: Path | str,
    *,
    lean_root: Path | str | None = None,
    locked_paths: list[str] | tuple[str, ...] | None = None,
) -> LeanProjectDAG:
    """Scan ``*.lean`` files under ``lean_root`` and build both module import and declaration DAGs."""
    root = Path(repo_root).expanduser().resolve()
    l_root = detect_lean_root(root, Path(lean_root) if lean_root is not None else None)
    locked_pats = configured_locked_patterns(root, locked_paths)

    lean_files: list[Path] = []
    if l_root.is_dir():
        for dirpath, dirnames, filenames in os.walk(l_root, followlinks=False):
            cur = Path(dirpath)
            # Never walk into EOS internals, .lake, .git, or examples unless lean_root itself is there
            dirnames[:] = sorted(
                d
                for d in dirnames
                if d not in _SKIP_SCAN_DIRS
                and (l_root != root or d != "examples")
            )
            for fn in sorted(filenames):
                if not fn.endswith(".lean") or fn == "lakefile.lean":
                    continue
                fp = cur / fn
                if fp.is_symlink():
                    continue
                try:
                    if not fp.resolve().is_relative_to(root):
                        continue
                except OSError:
                    continue
                lean_files.append(fp)

    dag = LeanProjectDAG(repo_root=str(root), lean_root=str(l_root))
    for fp in sorted(lean_files):
        rel_posix = fp.resolve().relative_to(root).as_posix()
        mod_name = _module_name_for_file(fp, l_root)
        locked = is_locked_lean_path(rel_posix, locked_pats)
        raw = fp.read_text(encoding="utf-8", errors="replace")
        finfo = parse_lean_source(raw, file_path=rel_posix, module_name=mod_name, locked=locked)
        dag.files[rel_posix] = finfo
        if mod_name:
            dag.module_to_file[mod_name] = rel_posix

    # Module import DAG (local modules vs external stdlib/mathlib imports)
    for rel_posix, finfo in sorted(dag.files.items()):
        mod = finfo.module
        local_imps: list[str] = []
        ext_imps: list[str] = []
        for imp in finfo.imports:
            if imp in dag.module_to_file and imp != mod:
                if imp not in local_imps:
                    local_imps.append(imp)
            elif imp == mod:
                local_imps.append(imp)
            else:
                if imp not in ext_imps:
                    ext_imps.append(imp)
        dag.module_imports[mod] = local_imps
        dag.external_imports[mod] = ext_imps

    dag.module_cycles = _find_cycles(dag.module_imports)

    # Index declarations globally and by short name
    by_short: dict[str, list[str]] = defaultdict(list)
    for rel_posix, finfo in sorted(dag.files.items()):
        for d in finfo.decls:
            dag.decls[d.qualname] = d
            by_short[d.name].append(d.qualname)
            dag.decl_deps.setdefault(d.qualname, [])
            dag.decl_rdeps.setdefault(d.qualname, [])

    # Transitive module imports per module for scoped identifier resolution
    def _reachable_modules(start_mod: str) -> set[str]:
        seen = {start_mod}
        q = deque([start_mod])
        while q:
            m = q.popleft()
            for dep in dag.module_imports.get(m, ()):
                if dep not in seen:
                    seen.add(dep)
                    q.append(dep)
        return seen

    mod_reach_cache: dict[str, set[str]] = {m: _reachable_modules(m) for m in dag.module_imports}

    # Declaration reference DAG
    for rel_posix, finfo in sorted(dag.files.items()):
        allowed_mods = mod_reach_cache.get(finfo.module, {finfo.module})
        for d in finfo.decls:
            search_text = f"{d.signature}\n{d.body}"
            deps: list[str] = []
            seen_deps: set[str] = set()
            for m in _REF_TOKEN_RE.finditer(search_text):
                raw_tok = _strip_guillemets(m.group(0))
                if not raw_tok or raw_tok == d.qualname or raw_tok == d.name:
                    continue
                resolved: str | None = None
                if raw_tok in dag.decls:
                    resolved = raw_tok
                else:
                    # Try current namespace + open namespaces
                    cands: list[str] = []
                    if d.namespace:
                        parts = d.namespace.split(".")
                        for k in range(len(parts), 0, -1):
                            cands.append(".".join(parts[:k]) + "." + raw_tok)
                    for ons in d.open_namespaces:
                        cands.append(f"{ons}.{raw_tok}")
                    for cand in cands:
                        if cand in dag.decls and cand != d.qualname:
                            resolved = cand
                            break
                    if resolved is None and "." not in raw_tok:
                        short_hits = [
                            qname
                            for qname in by_short.get(raw_tok, ())
                            if qname != d.qualname and dag.decls[qname].module in allowed_mods
                        ]
                        if len(short_hits) == 1:
                            resolved = short_hits[0]
                        elif len(short_hits) > 1:
                            same_file = [q for q in short_hits if dag.decls[q].file == d.file]
                            if len(same_file) == 1:
                                resolved = same_file[0]
                if resolved and resolved != d.qualname and resolved not in seen_deps:
                    # Restrict cross-file edges to imported modules (while keeping same-file edges)
                    target_decl = dag.decls[resolved]
                    if target_decl.file == d.file or target_decl.module in allowed_mods:
                        seen_deps.add(resolved)
                        deps.append(resolved)
            d.refs = deps
            dag.decl_deps[d.qualname] = deps
            for target in deps:
                dag.decl_rdeps.setdefault(target, [])
                if d.qualname not in dag.decl_rdeps[target]:
                    dag.decl_rdeps[target].append(d.qualname)

    dag.decl_cycles = _find_cycles(dag.decl_deps)
    return dag


def resolve_goal_theorems(dag: LeanProjectDAG, goals: list[str] | None) -> tuple[list[str], list[str]]:
    """Resolve goal theorem names (qualname or unique short name) against ``dag.decls``.

    Returns ``(resolved_qualnames, missing_goals)``.
    """
    resolved: list[str] = []
    missing: list[str] = []
    for raw_g in goals or []:
        g = str(raw_g or "").strip()
        if not g:
            continue
        if g in dag.decls:
            if g not in resolved:
                resolved.append(g)
            continue
        short_matches = [qn for qn, d in dag.decls.items() if d.name == g or qn.endswith("." + g)]
        if len(short_matches) == 1:
            if short_matches[0] not in resolved:
                resolved.append(short_matches[0])
        elif len(short_matches) > 1:
            # Prefer non-locked Assembly/final theorem if unique, else include deterministically sorted first
            resolved.extend(m for m in sorted(short_matches) if m not in resolved)
        else:
            missing.append(g)
    return resolved, missing


def backward_reachable_decls(dag: LeanProjectDAG, goal_qualnames: list[str]) -> set[str]:
    """Return all declaration qualnames reachable via backward BFS from ``goal_qualnames``."""
    visited: set[str] = set()
    q: deque[str] = deque()
    for g in goal_qualnames:
        if g in dag.decls and g not in visited:
            visited.add(g)
            q.append(g)
    while q:
        cur = q.popleft()
        for dep in dag.decl_deps.get(cur, ()):
            if dep in dag.decls and dep not in visited:
                visited.add(dep)
                q.append(dep)
    return visited


def _sanitize_card_slug(rel_path: str) -> str:
    stem = Path(rel_path).with_suffix("").as_posix()
    tokens = [re.sub(r"[^A-Za-z0-9]+", "", part) for part in stem.split("/") if part]
    tokens = [t for t in tokens if t]
    if not tokens:
        return "Leaf"
    slug = "-".join(tokens[-2:]) if len(tokens) > 1 else tokens[0]
    return slug[:36].strip("-") or "Leaf"


def _toposort_modules(module_imports: dict[str, list[str]]) -> list[str]:
    """Return modules ordered dependencies-first (Kahn's algorithm; assumes acyclic)."""
    in_deg: dict[str, int] = {m: 0 for m in module_imports}
    rev: dict[str, list[str]] = defaultdict(list)
    for m, deps in module_imports.items():
        for d in deps:
            if d in module_imports and d != m:
                in_deg[m] += 1
                rev[d].append(m)
    q = deque(sorted(m for m, deg in in_deg.items() if deg == 0))
    order: list[str] = []
    while q:
        cur = q.popleft()
        order.append(cur)
        for nxt in sorted(rev.get(cur, ())):
            in_deg[nxt] -= 1
            if in_deg[nxt] == 0:
                q.append(nxt)
    for m in sorted(module_imports):
        if m not in order:
            order.append(m)
    return order


def _card_has_decision(meta: dict[str, Any]) -> bool:
    decs = meta.get("decisions")
    if not isinstance(decs, list):
        return False
    return any(bool(re.match(r"^D-\d{8}-\d{2,}$", str(d).strip())) for d in decs)


def sync_lean_cards(
    epic: Any,
    goals: list[str] | None = None,
    *,
    repo_root: Path | str | None = None,
    lean_root: Path | str | None = None,
    locked_paths: list[str] | tuple[str, ...] | None = None,
    two_stage: bool = True,
    dry_run: bool = False,
    allow_missing_goals: bool = False,
) -> dict[str, Any]:
    """Synchronize Lean 4 proof files into ``LN-*`` EOS cards with disjoint ``owns_paths`` and exact ``depends_on``.

    Enforces:
    - Acyclic module import and declaration dependency graphs (raises ``LeanDagCycleError`` on cycles).
    - Frozen interface protection for ``lean.locked_paths`` / ``*Defs.lean`` / ``*Stmt.lean``
      (never generates prover cards owning locked paths; raises ``LeanLockedInterfaceError`` if a locked file has ``sorry``/``admit``).
    - 2-stage Fast-Prover (``lean-sorry-fill``, ``prover_tier: fast``) -> Smart-Reviewer (``lean-audit``, ``prover_tier: smart``) pipeline.
    """
    import epic as epic_mod

    ep = epic if isinstance(epic, epic_mod.Epic) else epic_mod.load_epic(epic)
    root = Path(repo_root).expanduser().resolve() if repo_root is not None else (ep.repo_root or ep.root).resolve()

    lean_cfg = _load_lean_config(root)
    eff_goals = list(goals) if goals is not None else [str(g) for g in (lean_cfg.get("goal_theorems") or [])]
    eff_goals = [g.strip() for g in eff_goals if str(g).strip()]

    dag = build_lean_dag(
        root,
        lean_root=lean_root,
        locked_paths=locked_paths,
    )
    if dag.module_cycles:
        raise LeanDagCycleError("module import", dag.module_cycles)
    if dag.decl_cycles:
        raise LeanDagCycleError("declaration dependency", dag.decl_cycles)

    locked_files: list[str] = []
    for rel_path, finfo in sorted(dag.files.items()):
        if finfo.locked:
            locked_files.append(rel_path)
            if finfo.sorry_count > 0:
                raise LeanLockedInterfaceError(
                    f"Frozen interface file {rel_path!r} contains {finfo.sorry_count} sorry/admit location(s); "
                    "move proofs into disjoint leaf files under Proofs/ or unlock via a human D-YYYYMMDD-NN decision."
                )

    resolved_goals, missing_goals = resolve_goal_theorems(dag, eff_goals)
    if missing_goals and not allow_missing_goals:
        raise LeanSyncError(f"Configured goal theorem(s) not found in Lean project: {', '.join(missing_goals)}")

    if resolved_goals:
        load_bearing_set = backward_reachable_decls(dag, resolved_goals)
    else:
        load_bearing_set = set(dag.decls.keys())

    # Partition non-locked proof files in topological module order
    existing_cards, load_errs = epic_mod.load_cards(ep)
    if load_errs:
        raise LeanSyncError(f"Cannot sync Lean cards due to card load errors: {'; '.join(load_errs)}")

    # Index existing LN-* cards by (lean_file, prover_tier)
    existing_by_file_tier: dict[tuple[str, str], Any] = {}
    used_ids: set[str] = set(existing_cards.keys())
    for cid, c in existing_cards.items():
        lf = str(c.meta.get("lean_file") or "").strip()
        tier = str(c.meta.get("prover_tier") or "fast").strip().lower()
        if lf and (c.stage == "LN" or cid.startswith("LN-")):
            existing_by_file_tier[(lf, tier)] = c

    # Ensure existing cards don't violate locked interface invariant (all prover tiers)
    locked_pats = configured_locked_patterns(root, locked_paths)
    for cid, c in existing_cards.items():
        if c.error or c.status in ("dropped", "moved"):
            continue
        for op in c.lst("owns_paths"):
            if is_locked_lean_path(op, locked_pats) and not _card_has_decision(c.meta):
                raise LeanLockedInterfaceError(
                    f"Card {cid} owns frozen interface path {op!r} without a human D-YYYYMMDD-NN decision"
                )

    mod_order = _toposort_modules(dag.module_imports)
    proof_files: list[LeanFileInfo] = []
    for mod in mod_order:
        rel_path = dag.module_to_file.get(mod)
        if not rel_path:
            continue
        finfo = dag.files[rel_path]
        if finfo.locked:
            continue
        if not finfo.decls and finfo.sorry_count == 0:
            continue
        proof_files.append(finfo)

    def _alloc_id(prefix: str, rel_path: str) -> str:
        base = f"{prefix}-{_sanitize_card_slug(rel_path)}"
        cand = base
        idx = 2
        while cand in used_ids:
            cand = f"{base}-{idx}"
            idx += 1
        used_ids.add(cand)
        return cand

    # First pass: determine card IDs for every proof file
    prover_id_for_file: dict[str, str] = {}
    reviewer_id_for_file: dict[str, str] = {}
    for finfo in proof_files:
        p_card = existing_by_file_tier.get((finfo.path, "fast"))
        p_id = p_card.id if p_card is not None else _alloc_id("LN-P", finfo.path)
        prover_id_for_file[finfo.path] = p_id
        if two_stage:
            a_card = existing_by_file_tier.get((finfo.path, "smart"))
            a_id = a_card.id if a_card is not None else _alloc_id("LN-A", finfo.path)
            reviewer_id_for_file[finfo.path] = a_id

    # Second pass: compute exact depends_on, owns_paths, and metadata
    planned_cards: list[dict[str, Any]] = []
    for finfo in proof_files:
        decl_names = [d.qualname for d in finfo.decls]
        is_lb = any(d.qualname in load_bearing_set for d in finfo.decls) if finfo.decls else False
        upstream_deps: list[str] = []
        for imp_mod in dag.module_imports.get(finfo.module, ()):
            imp_file = dag.module_to_file.get(imp_mod)
            if not imp_file or imp_file == finfo.path:
                continue
            if dag.files[imp_file].locked:
                continue
            dep_cid = reviewer_id_for_file.get(imp_file) if two_stage else prover_id_for_file.get(imp_file)
            if dep_cid and dep_cid not in upstream_deps:
                upstream_deps.append(dep_cid)

        # Also honor cross-file decl dependencies if an import was indirect or same-dir
        for d in finfo.decls:
            for ref in d.refs:
                ref_decl = dag.decls.get(ref)
                if not ref_decl or ref_decl.file == finfo.path or dag.files[ref_decl.file].locked:
                    continue
                dep_cid = reviewer_id_for_file.get(ref_decl.file) if two_stage else prover_id_for_file.get(ref_decl.file)
                if dep_cid and dep_cid not in upstream_deps:
                    upstream_deps.append(dep_cid)

        summary_label = ", ".join(d.name for d in finfo.decls[:3])
        if len(finfo.decls) > 3:
            summary_label += f" (+{len(finfo.decls) - 3})"
        if not summary_label:
            summary_label = Path(finfo.path).stem

        p_id = prover_id_for_file[finfo.path]
        p_tags = ["lean", "proof", "fast-prover"] + ([] if is_lb else ["dead-branch"])
        planned_cards.append(
            {
                "id": p_id,
                "action": "update" if (finfo.path, "fast") in existing_by_file_tier else "create",
                "title": f"Prove {summary_label} ({Path(finfo.path).name})",
                "stage": "LN",
                "owns_paths": [finfo.path],
                "depends_on": upstream_deps,
                "tags": p_tags,
                "scope": (
                    f"Prove declarations [{', '.join(decl_names) or Path(finfo.path).stem}] in `{finfo.path}` "
                    "importing only frozen `*Defs.lean`/`*Stmt.lean` interfaces and audited upstream leaves. "
                    "Discharge all `sorry` goals without custom `axiom`, `admit`, `native_decide`, `unsafe`, or `@[extern]`."
                ),
                "acceptance": (
                    f"`{finfo.path}` passes `epic.py lean audit` with 0 `sorry`, 0 vacuity findings, "
                    "and untouched frozen interface files."
                ),
                "extra_meta": {
                    "lean_file": finfo.path,
                    "lean_decls": decl_names,
                    "sorry_count": finfo.sorry_count,
                    "axioms_checked": False,
                    "load_bearing": bool(is_lb),
                    "prover_tier": "fast",
                },
            }
        )

        if two_stage:
            a_id = reviewer_id_for_file[finfo.path]
            a_tags = ["lean", "audit", "smart-reviewer"] + ([] if is_lb else ["dead-branch"])
            planned_cards.append(
                {
                    "id": a_id,
                    "action": "update" if (finfo.path, "smart") in existing_by_file_tier else "create",
                    "title": f"Audit {summary_label} ({Path(finfo.path).name})",
                    "stage": "LN",
                    "owns_paths": [],
                    "depends_on": [p_id],
                    "tags": a_tags,
                    "scope": (
                        f"Smart-reviewer soundness & anti-vacuity audit for `{finfo.path}` "
                        f"([{', '.join(decl_names) or Path(finfo.path).stem}]): verify zero `sorry`/cheats, "
                        "`#print axioms <= {propext, Classical.choice, Quot.sound}`, zero vacuity, and load-bearing reachability."
                    ),
                    "acceptance": (
                        f"`epic.py lean audit` passes cleanly on `{finfo.path}` with standard axioms only "
                        "and `axioms_checked: true`."
                    ),
                    "extra_meta": {
                        "lean_file": finfo.path,
                        "lean_decls": decl_names,
                        "sorry_count": finfo.sorry_count,
                        "axioms_checked": False,
                        "load_bearing": bool(is_lb),
                        "prover_tier": "smart",
                    },
                }
            )

    # Verify card dependency graph is cycle-free before writing anything
    card_adj: dict[str, list[str]] = {c["id"]: list(c["depends_on"]) for c in planned_cards}
    card_cycles = _find_cycles(card_adj)
    if card_cycles:
        raise LeanDagCycleError("card dependency", card_cycles)

    created: list[str] = []
    updated: list[str] = []
    if not dry_run:
        from _atomic import atomic_write_text

        with epic_mod.epic_lock(ep):
            for spec in planned_cards:
                cid = spec["id"]
                if spec["action"] == "create":
                    c_path = epic_mod.new_card(
                        ep,
                        cid,
                        spec["title"],
                        spec["stage"],
                        depends_on=spec["depends_on"],
                        evidence=[spec["extra_meta"]["lean_file"]],
                        scope=spec["scope"],
                        tags=spec["tags"],
                        owns_paths=spec["owns_paths"],
                        acceptance=spec["acceptance"],
                        extra_meta=spec["extra_meta"],
                        _locked=True,
                    )
                    # Persist module CARD_SCHEMA keys (epic.card_text only emits FRONT_MATTER_ORDER keys)
                    text = c_path.read_text(encoding="utf-8")
                    _fm, _body, fm_lines = epic_mod.split_front_matter(text)
                    lines = text.split("\n")
                    epic_mod.set_front_matter(lines, fm_lines, dict(spec["extra_meta"]), cid)
                    atomic_write_text(c_path, "\n".join(lines), encoding="utf-8")
                    created.append(cid)
                else:
                    c_path = ep.work / f"{cid}.md"
                    card_obj = epic_mod.parse_card(c_path)
                    if card_obj.error:
                        continue
                    # Preserve active agent claims; only update non-destructive sync metadata
                    text = c_path.read_text(encoding="utf-8")
                    _fm, _body, fm_lines = epic_mod.split_front_matter(text)
                    lines = text.split("\n")
                    updates: dict[str, Any] = {
                        "depends_on": spec["depends_on"],
                        "lean_file": spec["extra_meta"]["lean_file"],
                        "lean_decls": spec["extra_meta"]["lean_decls"],
                        "sorry_count": spec["extra_meta"]["sorry_count"],
                        "load_bearing": spec["extra_meta"]["load_bearing"],
                        "updated": epic_mod.today_et(),
                    }
                    if "axioms_checked" not in card_obj.meta:
                        updates["axioms_checked"] = spec["extra_meta"]["axioms_checked"]
                    if "prover_tier" not in card_obj.meta:
                        updates["prover_tier"] = spec["extra_meta"]["prover_tier"]
                    # Sync dead-branch tag cleanly
                    cur_tags = list(card_obj.lst("tags"))
                    if not spec["extra_meta"]["load_bearing"] and "dead-branch" not in cur_tags:
                        cur_tags.append("dead-branch")
                        updates["tags"] = cur_tags
                    elif spec["extra_meta"]["load_bearing"] and "dead-branch" in cur_tags:
                        cur_tags = [t for t in cur_tags if t != "dead-branch"]
                        updates["tags"] = cur_tags
                    epic_mod.set_front_matter(lines, fm_lines, updates, cid)
                    atomic_write_text(c_path, "\n".join(lines), encoding="utf-8")
                    updated.append(cid)

    return {
        "ok": True,
        "dry_run": dry_run,
        "repo_root": str(root),
        "lean_root": str(dag.lean_root),
        "goals": resolved_goals,
        "missing_goals": missing_goals,
        "locked_files": locked_files,
        "module_count": len(dag.module_to_file),
        "decl_count": len(dag.decls),
        "created": created,
        "updated": updated,
        "cards": planned_cards,
    }


def _elan_bin_candidates() -> list[Path]:
    """Return candidate ``elan`` bin directories without hardcoding user-specific paths."""
    cands: list[Path] = []
    elan_home = str(os.environ.get("ELAN_HOME") or "").strip()
    if elan_home:
        cands.append(Path(elan_home).expanduser() / "bin")
    home_elan = Path.home() / ".elan" / "bin"
    if home_elan not in cands:
        cands.append(home_elan)
    return cands


def detect_lean_executable(name: str, *, include_elan: bool = True) -> str | None:
    """Resolve a Lean toolchain executable across ``PATH`` and ``~/.elan/bin`` (or ``$ELAN_HOME/bin``).

    Uses ``shutil.which`` for candidate checks so tests monkeypatching ``shutil.which``
    keep full deterministic control.
    """
    clean = str(name or "").strip()
    if not clean:
        return None
    found = shutil.which(clean)
    if found:
        return found
    if include_elan:
        exe_name = clean
        if os.name == "nt" and not exe_name.lower().endswith(".exe"):
            exe_name = f"{exe_name}.exe"
        for bin_dir in _elan_bin_candidates():
            cand = bin_dir / exe_name
            hit = shutil.which(str(cand))
            if hit:
                return hit
    return None


def detect_lean_toolchain(*, include_elan: bool = True) -> dict[str, Any]:
    """Detect ``lake``, ``lean``, and ``lean4checker`` across ``PATH`` and ``~/.elan/bin``."""
    def _probe(exe: str) -> dict[str, Any]:
        in_path = shutil.which(exe)
        if in_path:
            return {"available": True, "path": in_path, "source": "path"}
        if include_elan:
            in_elan = detect_lean_executable(exe, include_elan=True)
            if in_elan:
                return {"available": True, "path": in_elan, "source": "elan"}
        return {"available": False, "path": None, "source": None}

    lake_info = _probe("lake")
    lean_info = _probe("lean")
    checker_info = _probe("lean4checker")
    elan_bin_found: str | None = None
    for cand in _elan_bin_candidates():
        try:
            if cand.is_dir():
                elan_bin_found = str(cand)
                break
        except OSError:
            continue
    return {
        "available": bool(lake_info["available"] and lean_info["available"]),
        "lake": lake_info,
        "lean": lean_info,
        "lean4checker": checker_info,
        "elan_bin": elan_bin_found,
    }


def compute_antichain_levels(module_imports: dict[str, list[str]]) -> list[list[str]]:
    """Decompose an acyclic module import graph into parallelizable topological antichain levels.

    Dependencies appear in strictly earlier levels than dependents, so every module within
    a given level is mutually independent and safe to verify concurrently. Raises
    ``LeanDagCycleError`` (fail-closed) when any import cycle or self-loop is present.
    """
    adj: dict[str, list[str]] = {
        m: [d for d in deps if d in module_imports]
        for m, deps in module_imports.items()
    }
    cycles = _find_cycles(adj)
    if cycles:
        raise LeanDagCycleError("module import", cycles)

    if not adj:
        return []

    memo: dict[str, int] = {}

    def _level(mod: str) -> int:
        if mod in memo:
            return memo[mod]
        deps = adj.get(mod, ())
        lvl = 0 if not deps else (1 + max(_level(d) for d in deps))
        memo[mod] = lvl
        return lvl

    buckets: dict[int, list[str]] = defaultdict(list)
    for mod in sorted(adj):
        buckets[_level(mod)].append(mod)
    return [sorted(buckets[k]) for k in sorted(buckets)]


_LEAN_BUILD_CONFIG_BASENAMES: frozenset[str] = frozenset(
    {"lakefile.lean", "lakefile.toml", "lean-toolchain", "lake-manifest.json"}
)


def _is_lean_build_config_path(raw_tok: str) -> bool:
    norm = _normalize_rel(raw_tok)
    base = Path(norm).name.lower()
    return base in _LEAN_BUILD_CONFIG_BASENAMES or base.startswith("lakefile.")


def compute_forward_cone(
    dag_or_imports: LeanProjectDAG | dict[str, list[str]],
    changed_modules: Iterable[str],
) -> list[str]:
    """Compute incremental forward cone ``Reach+(G_mod, delta_F)`` of modules impacted by changes.

    Accepts either a ``LeanProjectDAG`` (allowing module names or absolute/repo/lean-root
    relative ``.lean`` paths in ``changed_modules``) or a raw ``module_imports`` dict.
    Falls back fail-safely to the full module set whenever ``lakefile.*`` / ``lean-toolchain``
    / ``lake-manifest.json`` changes or when a ``.lean`` / module entry cannot be mapped.
    """
    lean_root_res: Path | None = None
    repo_root_res: Path | None = None
    if isinstance(dag_or_imports, LeanProjectDAG):
        module_imports = dag_or_imports.module_imports
        file_to_mod: dict[str, str] = {}
        lean_root = Path(dag_or_imports.lean_root)
        repo_root = Path(dag_or_imports.repo_root)
        try:
            lean_root_res = lean_root.expanduser().resolve()
        except OSError:
            lean_root_res = None
        try:
            repo_root_res = repo_root.expanduser().resolve()
        except OSError:
            repo_root_res = None
        for mod, rel_path in dag_or_imports.module_to_file.items():
            norm_rel = _normalize_rel(rel_path)
            file_to_mod[norm_rel] = mod
            if repo_root_res is not None and lean_root_res is not None:
                try:
                    lr_rel = (repo_root_res / norm_rel).resolve().relative_to(lean_root_res).as_posix()
                    file_to_mod[_normalize_rel(lr_rel)] = mod
                except (OSError, ValueError):
                    pass
    else:
        module_imports = dag_or_imports
        file_to_mod = {}

    reverse_adj: dict[str, list[str]] = defaultdict(list)
    for mod, deps in module_imports.items():
        for dep in deps:
            if dep in module_imports:
                reverse_adj[dep].append(mod)

    visited: set[str] = set()
    q: deque[str] = deque()
    saw_non_empty = False
    for raw in changed_modules:
        tok = str(raw or "").strip()
        if not tok:
            continue
        saw_non_empty = True
        if _is_lean_build_config_path(tok):
            return sorted(module_imports.keys())

        candidate_rels: list[str] = []
        raw_path = Path(tok).expanduser()
        if raw_path.is_absolute():
            try:
                abs_res = raw_path.resolve()
            except OSError:
                abs_res = raw_path
            for base_res in (lean_root_res, repo_root_res):
                if base_res is not None:
                    try:
                        rel_str = _normalize_rel(abs_res.relative_to(base_res).as_posix())
                        if rel_str and rel_str not in candidate_rels:
                            candidate_rels.append(rel_str)
                    except ValueError:
                        pass
            if any(_is_lean_build_config_path(r) for r in candidate_rels):
                return sorted(module_imports.keys())
        else:
            candidate_rels.append(_normalize_rel(tok))

        resolved: str | None = None
        if tok in module_imports:
            resolved = tok
        else:
            for norm_tok in candidate_rels:
                if norm_tok in file_to_mod:
                    resolved = file_to_mod[norm_tok]
                    break
                if norm_tok.endswith(".lean"):
                    stem_mod = norm_tok[:-5].replace("/", ".")
                    if stem_mod in module_imports:
                        resolved = stem_mod
                        break

        if resolved is None:
            is_lean_input = tok.endswith(".lean") or bool(_QUAL_IDENT_RE.fullmatch(tok))
            if is_lean_input:
                return sorted(module_imports.keys())
            continue

        if resolved not in visited:
            visited.add(resolved)
            q.append(resolved)

    if saw_non_empty and not visited:
        return sorted(module_imports.keys())

    while q:
        cur = q.popleft()
        for consumer in reverse_adj.get(cur, ()):
            if consumer not in visited:
                visited.add(consumer)
                q.append(consumer)

    return sorted(visited)


def seed_cow_lake_cache(
    src_lake_build: Path | str,
    dst_lake_build: Path | str,
    *,
    allow_fallback: bool = True,
) -> dict[str, Any]:
    """Seed a target ``.lake/build`` directory via single-shot recursive CoW clone.

    Reuses ``cns_worktree._audit_cow_directory`` and ``cns_worktree._cow_copy_directory``
    when available, refusing symlinks/escapes before ``.resolve()`` and never mutating
    an existing target.
    """
    raw_src = Path(src_lake_build).expanduser()
    raw_dst = Path(dst_lake_build).expanduser()
    if os.path.islink(str(raw_src)) or raw_src.is_symlink():
        return {
            "ok": False,
            "seeded": False,
            "mode": "audit_rejected",
            "src": str(raw_src),
            "dst": str(raw_dst),
            "reason": f"Refusing symlinked warm .lake/build cache source: {raw_src}",
        }
    if (
        os.path.islink(str(raw_dst))
        or raw_dst.is_symlink()
        or os.path.islink(str(raw_dst.parent))
        or raw_dst.parent.is_symlink()
    ):
        return {
            "ok": False,
            "seeded": False,
            "mode": "audit_rejected",
            "src": str(raw_src),
            "dst": str(raw_dst),
            "reason": f"Refusing symlinked target .lake/build path: {raw_dst}",
        }
    if raw_dst.exists():
        return {"ok": True, "seeded": False, "mode": "existing", "src": str(raw_src), "dst": str(raw_dst)}
    src = raw_src.resolve()
    if not src.is_dir():
        return {
            "ok": False,
            "seeded": False,
            "mode": "missing_source",
            "src": str(src),
            "dst": str(raw_dst),
            "reason": f"Warm .lake/build cache not found: {src}",
        }

    try:
        import cns_worktree  # noqa: PLC0415
    except ImportError:
        cns_worktree = None  # type: ignore[assignment]

    if cns_worktree is not None and hasattr(cns_worktree, "_audit_cow_directory") and hasattr(cns_worktree, "_cow_copy_directory"):
        audit = cns_worktree._audit_cow_directory(src, src, src)
        if audit.get("has_dirty") or audit.get("blocked_secrets"):
            return {
                "ok": False,
                "seeded": False,
                "mode": "audit_rejected",
                "src": str(src),
                "dst": str(raw_dst),
                "reason": "Warm .lake/build cache failed symlink/secret hygiene audit",
                "skipped": list(audit.get("skipped") or []),
            }
        mode, copied_ok = cns_worktree._cow_copy_directory(src, raw_dst, allow_fallback=allow_fallback)
        return {
            "ok": bool(copied_ok),
            "seeded": bool(copied_ok),
            "mode": mode,
            "src": str(src),
            "dst": str(raw_dst),
        }

    # Minimal stdlib fallback when cns_worktree is unavailable (zero shutil raw file IO)
    for dirpath, dirnames, filenames in os.walk(src, followlinks=False):
        dp = Path(dirpath)
        if dp.is_symlink():
            return {"ok": False, "seeded": False, "mode": "audit_rejected", "src": str(src), "dst": str(raw_dst), "reason": "symlink in warm cache"}
        for name in [*dirnames, *filenames]:
            p = dp / name
            if p.is_symlink():
                return {"ok": False, "seeded": False, "mode": "audit_rejected", "src": str(src), "dst": str(raw_dst), "reason": f"symlink in warm cache: {p.name}"}
    raw_dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["cp", "-cR", "--", str(src), str(raw_dst)] if sys.platform == "darwin" else [
        "cp", "-a", "--reflink=auto" if allow_fallback else "--reflink=always", "--", str(src), str(raw_dst),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False, shell=False, timeout=120.0)
        if proc.returncode == 0:
            return {"ok": True, "seeded": True, "mode": "cow", "src": str(src), "dst": str(raw_dst)}
    except (OSError, subprocess.SubprocessError):
        pass
    if allow_fallback:
        try:
            fb_proc = subprocess.run(
                ["cp", "-R", "--", str(src), str(raw_dst)],
                capture_output=True,
                text=True,
                check=False,
                shell=False,
                timeout=120.0,
            )
            if fb_proc.returncode == 0:
                return {"ok": True, "seeded": True, "mode": "fallback", "src": str(src), "dst": str(raw_dst)}
        except (OSError, subprocess.SubprocessError):
            pass
    return {"ok": False, "seeded": False, "mode": "failed", "src": str(src), "dst": str(raw_dst)}


def verify_lean_dag_parallel(
    repo_root: Path | str,
    *,
    lean_root: Path | str | None = None,
    changed_modules: Iterable[str] | None = None,
    goal_theorems: list[str] | None = None,
    max_workers: int = 4,
    warm_lake_build: Path | str | None = None,
    allow_cow_fallback: bool = True,
    run_axiom_check: bool = True,
    run_lean4checker: bool = False,
    timeout: int = 60,
) -> dict[str, Any]:
    """Verify a Lean 4 project concurrently across topological import-DAG antichain levels.

    Features:
    - Computes strict antichain levels from ``LeanProjectDAG.module_imports`` (fail-closed on cycles).
    - Restricts work to the incremental forward cone ``Reach+(G_mod, delta_F)`` when
      ``changed_modules`` is supplied.
    - Seeds ``.lake/build`` via recursive CoW clone when ``warm_lake_build`` is supplied.
    - Auto-detects ``lake``, ``lean``, and ``lean4checker`` across ``PATH`` and ``~/.elan/bin``.
    - Refuses to execute ``lake`` / ``lean4checker`` if ``cns_trust._scan_lean_traps`` flags a trap.
    - Runs batched ``#print axioms`` and optional ``lean4checker --fresh`` checks at roll-up roots.
    """
    t0 = time.monotonic()
    root = Path(repo_root).expanduser().resolve()
    l_root = detect_lean_root(root, Path(lean_root) if lean_root is not None else None)
    lean_cfg = _load_lean_config(root)
    eff_goals = [
        str(g).strip()
        for g in (goal_theorems if goal_theorems is not None else (lean_cfg.get("goal_theorems") or []))
        if str(g).strip()
    ]

    dag = build_lean_dag(root, lean_root=l_root)
    if dag.module_cycles:
        return {
            "ok": False,
            "available": False,
            "checked": False,
            "repo_root": str(root),
            "lean_root": str(l_root),
            "module_cycles": dag.module_cycles,
            "levels": [],
            "levels_planned": [],
            "forward_cone": [],
            "error": f"Lean module import DAG contains cycle(s): {dag.module_cycles}",
        }

    all_levels = compute_antichain_levels(dag.module_imports)
    forward_cone: list[str] | None = None
    if changed_modules is not None:
        forward_cone = compute_forward_cone(dag, changed_modules)
        cone_set = set(forward_cone)
        levels_to_verify = [[m for m in lvl if m in cone_set] for lvl in all_levels]
        levels_to_verify = [lvl for lvl in levels_to_verify if lvl]
    else:
        levels_to_verify = [list(lvl) for lvl in all_levels if lvl]

    cow_cache: dict[str, Any] | None = None
    if warm_lake_build is not None:
        dst_build = l_root / ".lake" / "build"
        cow_cache = seed_cow_lake_cache(warm_lake_build, dst_build, allow_fallback=allow_cow_fallback)

    toolchain = detect_lean_toolchain()
    lake_bin = toolchain["lake"]["path"]
    checker_bin = toolchain["lean4checker"]["path"]

    if cow_cache is not None and not cow_cache.get("ok"):
        return {
            "ok": False,
            "available": bool(lake_bin),
            "checked": False,
            "repo_root": str(root),
            "lean_root": str(l_root),
            "toolchain": toolchain,
            "cow_cache": cow_cache,
            "module_cycles": [],
            "levels": all_levels,
            "levels_planned": levels_to_verify,
            "forward_cone": forward_cone if forward_cone is not None else sorted(dag.module_imports),
            "error": str(cow_cache.get("reason") or "Failed to seed warm .lake/build cache"),
        }

    # Fail closed on Lakefile RCE traps before invoking lake or lean4checker
    import cns_trust  # noqa: PLC0415

    lake_critical: list[str] = []
    lake_warnings: list[str] = []
    cns_trust._scan_lean_traps(root, lake_critical, lake_warnings)
    if l_root != root and not l_root.is_relative_to(root):
        cns_trust._scan_lean_traps(l_root, lake_critical, lake_warnings)
    if lake_critical:
        return {
            "ok": False,
            "available": bool(lake_bin),
            "checked": False,
            "repo_root": str(root),
            "lean_root": str(l_root),
            "toolchain": toolchain,
            "cow_cache": cow_cache,
            "module_cycles": [],
            "levels": all_levels,
            "levels_planned": levels_to_verify,
            "forward_cone": forward_cone if forward_cone is not None else sorted(dag.module_imports),
            "critical_findings": lake_critical,
            "error": f"Refused to invoke lake due to critical Lakefile security trap(s): {'; '.join(lake_critical)}",
        }

    if not lake_bin:
        return {
            "ok": True,
            "available": False,
            "checked": False,
            "repo_root": str(root),
            "lean_root": str(l_root),
            "toolchain": toolchain,
            "cow_cache": cow_cache,
            "module_cycles": [],
            "levels": all_levels,
            "levels_planned": levels_to_verify,
            "forward_cone": forward_cone if forward_cone is not None else sorted(dag.module_imports),
            "level_results": [],
            "module_results": {},
            "skipped_levels": [],
            "max_parallel_width": max((len(lvl) for lvl in levels_to_verify), default=0),
            "reason": "lake binary not found in PATH or ~/.elan/bin",
        }

    eff_workers = max(1, int(max_workers or 1))
    module_results: dict[str, dict[str, Any]] = {}
    level_results: list[dict[str, Any]] = []
    skipped_levels: list[list[str]] = []
    build_ok = True

    def _build_wave_batched(wave_mods: Sequence[str]) -> tuple[bool, dict[str, dict[str, Any]], float]:
        invalid_mods = [m for m in wave_mods if not _QUAL_IDENT_RE.fullmatch(m)]
        if invalid_mods:
            res_map = {
                m: {
                    "module": m,
                    "ok": m not in invalid_mods,
                    "returncode": -1 if m in invalid_mods else 0,
                    "duration_ms": 0.0,
                    "output": f"Invalid Lean module identifier: {m!r}" if m in invalid_mods else "",
                }
                for m in wave_mods
            }
            return (False, res_map, 0.0)

        mt0 = time.monotonic()
        try:
            proc = subprocess.run(
                [lake_bin, "build", *wave_mods],
                cwd=str(l_root),
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
            dur_ms = round((time.monotonic() - mt0) * 1000.0, 2)
            out = "\n".join(p for p in (proc.stdout, proc.stderr) if p).strip()
            wave_ok = proc.returncode == 0
            res_map = {
                m: {
                    "module": m,
                    "ok": wave_ok,
                    "returncode": proc.returncode,
                    "duration_ms": dur_ms,
                    "output": out,
                }
                for m in wave_mods
            }
            return (wave_ok, res_map, dur_ms)
        except (OSError, subprocess.SubprocessError) as exc:
            dur_ms = round((time.monotonic() - mt0) * 1000.0, 2)
            err_str = str(exc)
            res_map = {
                m: {
                    "module": m,
                    "ok": False,
                    "returncode": -1,
                    "duration_ms": dur_ms,
                    "output": err_str,
                }
                for m in wave_mods
            }
            return (False, res_map, dur_ms)

    max_observed_width = 0
    for lvl_idx, lvl in enumerate(levels_to_verify):
        if not build_ok:
            skipped_levels.append(list(lvl))
            continue
        width = min(eff_workers, len(lvl))
        max_observed_width = max(max_observed_width, width)
        lvl_ok, lvl_res_map, dur_ms = _build_wave_batched(lvl)
        failed_mods = sorted(m for m, r in lvl_res_map.items() if not r["ok"])
        module_results.update(lvl_res_map)
        level_results.append(
            {
                "level": lvl_idx,
                "modules": list(lvl),
                "parallel_width": width,
                "batched": True,
                "ok": lvl_ok,
                "failed_modules": failed_mods,
                "duration_ms": dur_ms,
            }
        )
        if not lvl_ok:
            build_ok = False

    # Identify roll-up root modules (goal modules when provided, else sinks of planned DAG)
    rollup_roots: list[str] = []
    if eff_goals:
        resolved_goals, _missing = resolve_goal_theorems(dag, eff_goals)
        for qn in resolved_goals:
            mod = dag.decls[qn].module
            if mod and mod not in rollup_roots:
                rollup_roots.append(mod)
    else:
        resolved_goals = []
        imported_by_any: set[str] = set()
        for _m, deps in dag.module_imports.items():
            imported_by_any.update(deps)
        planned_set = {m for lvl in levels_to_verify for m in lvl}
        rollup_roots = sorted(m for m in planned_set if m not in imported_by_any)

    axiom_report: dict[str, Any] | None = None
    axioms_ok = True
    if build_ok and run_axiom_check and resolved_goals:
        import lean_audit  # noqa: PLC0415

        axiom_report = lean_audit.check_axioms_with_lake(
            root,
            resolved_goals,
            lean_root=l_root,
            timeout=timeout,
        )
        axioms_ok = bool(axiom_report.get("ok", True))

    checker_report: dict[str, Any] | None = None
    checker_ok = True
    if build_ok and run_lean4checker:
        if not checker_bin:
            checker_report = {
                "available": False,
                "checked": False,
                "ok": True,
                "roots": rollup_roots,
                "reason": "lean4checker binary not found in PATH or ~/.elan/bin",
            }
        else:
            root_results: dict[str, dict[str, Any]] = {}
            for r_mod in rollup_roots:
                if not _QUAL_IDENT_RE.fullmatch(r_mod):
                    checker_ok = False
                    root_results[r_mod] = {"ok": False, "returncode": -1, "output": f"Invalid module name: {r_mod!r}"}
                    continue
                try:
                    c_proc = subprocess.run(
                        [checker_bin, "--fresh", r_mod],
                        cwd=str(l_root),
                        capture_output=True,
                        text=True,
                        timeout=timeout,
                        check=False,
                    )
                    c_out = "\n".join(p for p in (c_proc.stdout, c_proc.stderr) if p).strip()
                    r_ok = c_proc.returncode == 0
                    if not r_ok:
                        checker_ok = False
                    root_results[r_mod] = {"ok": r_ok, "returncode": c_proc.returncode, "output": c_out}
                except (OSError, subprocess.SubprocessError) as exc:
                    checker_ok = False
                    root_results[r_mod] = {"ok": False, "returncode": -1, "output": str(exc)}
            checker_report = {
                "available": True,
                "checked": True,
                "ok": checker_ok,
                "roots": rollup_roots,
                "results": root_results,
            }

    return {
        "ok": build_ok and axioms_ok and checker_ok,
        "available": True,
        "checked": True,
        "repo_root": str(root),
        "lean_root": str(l_root),
        "toolchain": toolchain,
        "cow_cache": cow_cache,
        "module_cycles": [],
        "levels": all_levels,
        "levels_planned": levels_to_verify,
        "forward_cone": forward_cone if forward_cone is not None else sorted(dag.module_imports),
        "level_results": level_results,
        "module_results": module_results,
        "skipped_levels": skipped_levels,
        "rollup_roots": rollup_roots,
        "max_parallel_width": max_observed_width,
        "axiom_check": axiom_report,
        "lean4checker": checker_report,
        "duration_ms": round((time.monotonic() - t0) * 1000.0, 2),
    }


__all__ = [
    "DEFAULT_LOCKED_PATH_PATTERNS",
    "LeanDagCycleError",
    "LeanDagError",
    "LeanDecl",
    "LeanFileInfo",
    "LeanLockedInterfaceError",
    "LeanProjectDAG",
    "LeanSyncError",
    "backward_reachable_decls",
    "build_lean_dag",
    "compute_antichain_levels",
    "compute_forward_cone",
    "configured_locked_patterns",
    "detect_lean_executable",
    "detect_lean_root",
    "detect_lean_toolchain",
    "is_locked_lean_path",
    "parse_lean_source",
    "resolve_goal_theorems",
    "seed_cow_lake_cache",
    "strip_lean_comments",
    "strip_lean_comments_and_strings",
    "sync_lean_cards",
    "verify_lean_dag_parallel",
]
