#!/usr/bin/env python3
"""Pure-stdlib Lean 4 soundness, anti-vacuity, unused-premise, and dead-branch auditor.

Implements `EPIC_010_LEN` (`S1-02`):
1. Soundness & cheat scanner: comment/string-stripped static bans on `sorry`, `admit`,
   `sorryAx`, custom `axiom`, `native_decide`, `unsafe`, `@[implemented_by]`, `@[extern]`,
   `partial` in proof-relevant defs, `Lean.ofReduceBool`, and untrusted `elab`/`macro`
   outside allowlisted tactic/library directories.
2. Optional sandboxed `lake env lean --stdin` `#print axioms <Goal>` check asserting
   `axioms <= {propext, Classical.choice, Quot.sound}` (gracefully skipped when `lake` is absent).
3. Vacuity & tautology hunter: `False -> P` / `Empty -> P`, conclusion syntactically
   identical to a binder hypothesis, contradictory literal hypotheses (`P` & `¬P`,
   `x = y` & `x ≠ y`), unsatisfiable `Nat` bounds (`n < 0`), trivial `True` goals,
   and signature drift against frozen `*Stmt.lean` interfaces.
4. Load-bearing reachability & non-destructive dead-branch pruner (`prune_dead_branches`).
5. Static unused named hypothesis detection.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

try:
    from . import lean_dag  # noqa: E402
except ImportError:
    import lean_dag  # noqa: E402
import cns_trust  # noqa: E402

STANDARD_AXIOMS: frozenset[str] = frozenset({"propext", "Classical.choice", "Quot.sound"})
DEFAULT_ALLOW_TACTIC_DIRS: tuple[str, ...] = ("Tactics", "Lib/Tactics", "Macro")

_GUILLEMET_IDENT_RE = re.compile(r"«([^\s»\n]+)»")
_GUILLEMET_SPACED_RE = re.compile(r"«[^»\n]*\s[^»\n]*»")

_SOUNDNESS_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("sorry", "Uses `sorry` placeholder", re.compile(r"(?<![A-Za-z0-9_'])sorry(?![A-Za-z0-9_'])")),
    ("admit", "Uses `admit` tactic", re.compile(r"(?<![A-Za-z0-9_'])admit(?![A-Za-z0-9_'])")),
    ("sorryAx", "References `sorryAx` directly", re.compile(r"(?<![A-Za-z0-9_'])(?:Lean\.)?sorryAx(?![A-Za-z0-9_'])")),
    ("custom_axiom", "Declares custom `axiom`", re.compile(r"(?<![A-Za-z0-9_'.])axiom(?![A-Za-z0-9_'])")),
    ("native_decide", "Uses unverified `native_decide` compiler shortcut", re.compile(r"(?<![A-Za-z0-9_'])native_decide(?![A-Za-z0-9_'])")),
    ("unsafe", "Uses `unsafe` escape hatch", re.compile(r"(?<![A-Za-z0-9_'])unsafe(?![A-Za-z0-9_'])")),
    ("implemented_by", "Uses `@[implemented_by]` runtime override", re.compile(r"(?:@\[|attribute\s+\[)[^\]]*\bimplemented_by\b")),
    ("extern", "Uses `@[extern]` FFI escape", re.compile(r"(?:@\[|attribute\s+\[)[^\]]*\bextern\b")),
    ("csimp", "Uses `@[csimp]` compiler-only lemma substitution", re.compile(r"(?:@\[|attribute\s+\[)[^\]]*\bcsimp\b")),
    ("partial_def", "Uses `partial` in proof-relevant declaration", re.compile(r"(?<![A-Za-z0-9_'])partial\s+(?:def|abbrev|instance|theorem|lemma|opaque)\b")),
    (
        "ofReduceBool",
        "References `Lean.ofReduceBool` / `trustCompiler` native reduction axiom",
        re.compile(r"(?<![A-Za-z0-9_'])(?:Lean\.)?(?:ofReduceBool|reduceBool|trustCompiler)(?![A-Za-z0-9_'])"),
    ),
    ("run_cmd", "Uses compile-time `run_cmd` execution", re.compile(r"(?<![A-Za-z0-9_'])run_cmd(?![A-Za-z0-9_'])")),
    ("run_meta", "Uses compile-time `run_meta` execution", re.compile(r"(?<![A-Za-z0-9_'])run_meta(?![A-Za-z0-9_'])")),
    ("hash_eval", "Uses `#eval` compile-time evaluation", re.compile(r"(?<![A-Za-z0-9_'])#eval(?![A-Za-z0-9_'])")),
    (
        "initialize",
        "Uses `initialize` / `builtin_initialize` side-effect block",
        re.compile(r"(?<![A-Za-z0-9_'])(?:builtin_)?initialize(?![A-Za-z0-9_'])"),
    ),
    ("init_attr", "Uses `@[init]` startup hook attribute", re.compile(r"(?:@\[|attribute\s+\[)[^\]]*\binit\b")),
    (
        "skip_kernel_tc",
        "Disables kernel type-checking via `debug.skipKernelTC`",
        re.compile(r"(?<![A-Za-z0-9_'])debug\.skipKernelTC(?![A-Za-z0-9_'])"),
    ),
    ("io_process", "Accesses `IO.Process` subprocess API", re.compile(r"(?<![A-Za-z0-9_'])IO\.Process(?![A-Za-z0-9_'])")),
    ("io_fs", "Accesses `IO.FS` filesystem API", re.compile(r"(?<![A-Za-z0-9_'])IO\.FS(?![A-Za-z0-9_'])")),
    (
        "max_heartbeats_zero",
        "Disables heartbeat limit via `maxHeartbeats 0`",
        re.compile(r"(?<![A-Za-z0-9_'])maxHeartbeats\s+0(?![0-9])"),
    ),
)

_METAPROG_BYPASS_RULES: frozenset[str] = frozenset(
    {
        "untrusted_elab_macro",
        "syntax_extension",
        "unsafe",
        "implemented_by",
        "extern",
        "csimp",
        "partial_def",
        "run_cmd",
        "run_meta",
        "hash_eval",
        "initialize",
        "init_attr",
        "skip_kernel_tc",
        "io_process",
        "io_fs",
        "max_heartbeats_zero",
    }
)

_UNTRUSTED_MACRO_RE = re.compile(r"(?<![A-Za-z0-9_'])(?:elab|elab_rules|macro|macro_rules)(?![A-Za-z0-9_'])")
_STRICT_SYNTAX_RE = re.compile(r"(?<![A-Za-z0-9_'])(?:declare_syntax_cat|syntax)(?![A-Za-z0-9_'])")
_OPEN_IO_RE = re.compile(r"(?<![A-Za-z0-9_'.])open\s+(?:[A-Za-z0-9_.']+\s+)*IO(?![A-Za-z0-9_'.])")
_BARE_IO_PROCESS_RE = re.compile(r"(?<![A-Za-z0-9_'.])Process(?![A-Za-z0-9_'])")
_BARE_IO_FS_RE = re.compile(r"(?<![A-Za-z0-9_'.])FS(?![A-Za-z0-9_'])")
_PRINT_AXIOMS_DEPENDS_RE = re.compile(r"'([^']+)'\s+depends\s+on\s+axioms:\s*\[([^\]]*)\]")
_PRINT_AXIOMS_NONE_RE = re.compile(r"'([^']+)'\s+does\s+not\s+depend\s+on\s+any\s+axioms")


def _normalize_expr(expr: str) -> str:
    """Normalize whitespace and redundant outer parentheses for syntactic comparison."""
    s = re.sub(r"\s+", " ", str(expr or "")).strip()
    while len(s) >= 2 and s[0] == "(" and s[-1] == ")":
        depth = 0
        wraps = True
        for idx, ch in enumerate(s):
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0 and idx < len(s) - 1:
                    wraps = False
                    break
        if wraps and depth == 0:
            s = s[1:-1].strip()
        else:
            break
    # Canonicalize unicode/ascii arrows & spaces around binary ops
    s = s.replace("->", "→").replace("!=", "≠")
    s = re.sub(r"\s*([=≠<>≤≥→])\s*", r" \1 ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _split_top_level_char(text: str, targets: tuple[str, ...]) -> list[str]:
    """Split ``text`` at top-level occurrences of any token in ``targets`` (longest match first)."""
    parts: list[str] = []
    paren = bracket = brace = 0
    last = 0
    i = 0
    n = len(text)
    sorted_targets = sorted(targets, key=len, reverse=True)
    while i < n:
        ch = text[i]
        if ch in ("(", "⦃"):
            paren += 1
        elif ch in (")", "⦄") and paren > 0:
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
            matched = None
            for tok in sorted_targets:
                if text.startswith(tok, i):
                    matched = tok
                    break
            if matched is not None:
                parts.append(text[last:i].strip())
                i += len(matched)
                last = i
                continue
        i += 1
    parts.append(text[last:].strip())
    return parts


def _find_top_level_colon(text: str) -> int:
    """Return index of first top-level ``:`` that is not ``:=`` (or -1)."""
    paren = bracket = brace = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in ("(", "⦃"):
            paren += 1
        elif ch in (")", "⦄") and paren > 0:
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
            if ch == ":" and (i + 1 >= n or text[i + 1] != "="):
                return i
        i += 1
    return -1


def _strip_binder_default(typ: str) -> str:
    """Strip trailing top-level ``:= default`` from a binder type."""
    paren = bracket = brace = 0
    for i in range(len(typ) - 1):
        ch = typ[i]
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
        elif paren == 0 and bracket == 0 and brace == 0 and typ[i : i + 2] == ":=":
            return typ[:i].strip()
    return typ.strip()


def _parse_theorem_signature(sig: str) -> dict[str, Any]:
    """Parse a Lean 4 ``theorem``/``lemma`` signature into binders, arrow antecedents, and conclusion."""
    s = re.sub(r"\s+", " ", str(sig or "")).strip()
    # Strip leading modifiers + theorem/lemma keyword + name + optional universe params .{...}
    m_hdr = re.match(
        r"^(?:(?:private|protected|noncomputable|unsafe|partial|scoped|local)\s+)*"
        r"(?:theorem|lemma)\s+(?:«[^»]+»|[A-Za-z0-9_'.?!\u0370-\u03ff\u1f00-\u1fff]+)"
        r"(?:\s*\.\{[^}]*\})?\s*(.*)$",
        s,
    )
    rest = m_hdr.group(1).strip() if m_hdr else s

    colon_idx = _find_top_level_colon(rest)
    if colon_idx < 0:
        return {"binders": [], "antecedents": [], "conclusion": "", "raw_return": rest}

    binder_zone = rest[:colon_idx].strip()
    ret_zone = rest[colon_idx + 1 :].strip()

    binders: list[tuple[str, str, str]] = []  # (name, type, open_delim)
    i = 0
    nz = len(binder_zone)
    while i < nz:
        ch = binder_zone[i]
        if ch in ("(", "{", "[", "⦃"):
            close = { "(": ")", "{": "}", "[": "]", "⦃": "⦄" }[ch]
            depth = 1
            j = i + 1
            while j < nz and depth > 0:
                if binder_zone[j] == ch:
                    depth += 1
                elif binder_zone[j] == close:
                    depth -= 1
                j += 1
            inner = binder_zone[i + 1 : j - 1].strip() if depth == 0 else binder_zone[i + 1 :].strip()
            c_idx = _find_top_level_colon(inner)
            if c_idx >= 0:
                names_part = inner[:c_idx].strip()
                typ_part = _strip_binder_default(inner[c_idx + 1 :].strip())
                for nm in names_part.split():
                    binders.append((nm, typ_part, ch))
            elif inner:
                binders.append(("_", inner, ch))
            i = j
            continue
        i += 1

    # Handle leading `∀ ... ,` / `forall ... ,` in return type
    forall_match = re.match(r"^(?:∀|forall)\s+(.+?)\s*,\s*(.+)$", ret_zone)
    while forall_match:
        f_binders = forall_match.group(1).strip()
        ret_zone = forall_match.group(2).strip()
        # Either `(x : T)` groups or `x : T`
        if any(f_binders.startswith(d) for d in ("(", "{", "[", "⦃")):
            sub = _parse_theorem_signature(f"theorem _ {f_binders} : {ret_zone}")
            binders.extend(sub["binders"])
        else:
            c_idx = _find_top_level_colon(f_binders)
            if c_idx >= 0:
                typ_part = _strip_binder_default(f_binders[c_idx + 1 :].strip())
                for nm in f_binders[:c_idx].split():
                    binders.append((nm, typ_part, "("))
        forall_match = re.match(r"^(?:∀|forall)\s+(.+?)\s*,\s*(.+)$", ret_zone)

    arrow_parts = [p for p in _split_top_level_char(ret_zone, ("→", "->")) if p]
    if arrow_parts:
        antecedents = arrow_parts[:-1]
        conclusion = arrow_parts[-1]
    else:
        antecedents = []
        conclusion = ret_zone

    return {
        "binders": binders,
        "antecedents": antecedents,
        "conclusion": conclusion,
        "raw_return": ret_zone,
    }


def _strip_negation(expr: str) -> tuple[bool, str]:
    norm = _normalize_expr(expr)
    if norm.startswith("¬"):
        return True, _normalize_expr(norm[1:])
    if norm.startswith("Not ") or norm.startswith("Not("):
        return True, _normalize_expr(norm[3:])
    return False, norm


def _canonical_eq_or_ne(expr: str) -> tuple[str, str, str] | None:
    """If ``expr`` is ``a = b`` or ``a ≠ b``, return ``(op, lhs_norm, rhs_norm)``."""
    norm = _normalize_expr(expr)
    is_neg, inner = _strip_negation(norm)
    if is_neg:
        parts = _split_top_level_char(inner, ("=",))
        if len(parts) == 2:
            return ("≠", _normalize_expr(parts[0]), _normalize_expr(parts[1]))
        return None
    ne_parts = _split_top_level_char(norm, ("≠", "!="))
    if len(ne_parts) == 2:
        return ("≠", _normalize_expr(ne_parts[0]), _normalize_expr(ne_parts[1]))
    eq_parts = _split_top_level_char(norm, ("=",))
    if len(eq_parts) == 2:
        return ("=", _normalize_expr(eq_parts[0]), _normalize_expr(eq_parts[1]))
    return None


def _is_allowlisted_tactic_path(rel_path: str, allow_dirs: tuple[str, ...] | list[str]) -> bool:
    norm = lean_dag._normalize_rel(rel_path)
    parts = norm.split("/")
    for d in allow_dirs:
        clean_d = lean_dag._normalize_rel(str(d))
        if not clean_d:
            continue
        if norm == clean_d or norm.startswith(clean_d + "/") or f"/{clean_d}/" in f"/{norm}" or clean_d in parts[:-1]:
            return True
    return False


def scan_lean_soundness(
    file_info: lean_dag.LeanFileInfo,
    *,
    allow_tactic_dirs: tuple[str, ...] | list[str] | None = None,
    strict_metaprog: bool = False,
) -> list[dict[str, Any]]:
    """Run comment- and string-stripped static soundness/cheat checks on a parsed ``LeanFileInfo``.

    Scans normalized multiline text so multi-line attributes (``@[\\n extern ...]``),
    ``partial\\ndef``, and ``set_option\\n maxHeartbeats\\n 0`` cannot evade line-based regexes.
    """
    findings: list[dict[str, Any]] = []
    allow_dirs = tuple(allow_tactic_dirs) if allow_tactic_dirs is not None else DEFAULT_ALLOW_TACTIC_DIRS
    allow_tactics = (not strict_metaprog) and _is_allowlisted_tactic_path(file_info.path, allow_dirs)

    def _enclosing_decl(lineno: int) -> str | None:
        for d in file_info.decls:
            if d.line <= lineno <= d.end_line:
                return d.qualname
        return None

    norm_full = _GUILLEMET_SPACED_RE.sub("_guillemet_ident_", _GUILLEMET_IDENT_RE.sub(r"\1", file_info.stripped_text))

    def _line_of(offset: int) -> int:
        return norm_full.count("\n", 0, offset) + 1

    for rule, desc, pat in _SOUNDNESS_PATTERNS:
        for m in pat.finditer(norm_full):
            lineno = _line_of(m.start())
            decl_name = _enclosing_decl(lineno)
            findings.append(
                {
                    "file": file_info.path,
                    "line": lineno,
                    "decl": decl_name,
                    "rule": rule,
                    "severity": "error",
                    "message": f"{file_info.path}:{lineno}: {desc}" + (f" in `{decl_name}`" if decl_name else ""),
                }
            )

    if not allow_tactics:
        for m in _UNTRUSTED_MACRO_RE.finditer(norm_full):
            kw = m.group(0)
            lineno = _line_of(m.start())
            decl_name = _enclosing_decl(lineno)
            findings.append(
                {
                    "file": file_info.path,
                    "line": lineno,
                    "decl": decl_name,
                    "rule": "untrusted_elab_macro",
                    "severity": "error",
                    "message": (
                        f"{file_info.path}:{lineno}: untrusted `{kw}` outside allowlisted tactic/library "
                        f"directories ({', '.join(allow_dirs)})"
                    ),
                }
            )

    if strict_metaprog:
        for m in _STRICT_SYNTAX_RE.finditer(norm_full):
            kw = m.group(0)
            lineno = _line_of(m.start())
            decl_name = _enclosing_decl(lineno)
            findings.append(
                {
                    "file": file_info.path,
                    "line": lineno,
                    "decl": decl_name,
                    "rule": "syntax_extension",
                    "severity": "error",
                    "message": f"{file_info.path}:{lineno}: forbidden `{kw}` syntax extension in strict_metaprog mode",
                }
            )

    if _OPEN_IO_RE.search(norm_full):
        for rule, desc, pat in (
            ("io_process", "Accesses `Process` API after `open IO`", _BARE_IO_PROCESS_RE),
            ("io_fs", "Accesses `FS` API after `open IO`", _BARE_IO_FS_RE),
        ):
            for m in pat.finditer(norm_full):
                lineno = _line_of(m.start())
                decl_name = _enclosing_decl(lineno)
                findings.append(
                    {
                        "file": file_info.path,
                        "line": lineno,
                        "decl": decl_name,
                        "rule": rule,
                        "severity": "error",
                        "message": f"{file_info.path}:{lineno}: {desc}" + (f" in `{decl_name}`" if decl_name else ""),
                    }
                )

    return findings


def scan_vacuity(
    file_info: lean_dag.LeanFileInfo,
    *,
    stmt_signatures: dict[str, str] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Hunt vacuous/tautological theorems, signature drift, and unused named premises in ``file_info``."""
    vacuity: list[dict[str, Any]] = []
    unused_premises: list[dict[str, Any]] = []

    for d in file_info.decls:
        if d.kind not in ("theorem", "lemma"):
            continue
        parsed = _parse_theorem_signature(d.signature)
        binders = parsed["binders"]
        antecedents = parsed["antecedents"]
        conclusion = parsed["conclusion"]
        norm_conc = _normalize_expr(conclusion)

        hyps: list[tuple[str, str, str]] = [
            (nm, typ, kind) for nm, typ, kind in binders if kind != "["
        ] + [("_", ant, "->") for ant in antecedents]

        nat_vars: set[str] = {
            nm for nm, typ, _k in binders if _normalize_expr(typ) in ("Nat", "ℕ") and nm != "_"
        }

        # 1. Trivial True goal
        if norm_conc == "True":
            vacuity.append(
                {
                    "file": d.file,
                    "line": d.line,
                    "decl": d.qualname,
                    "rule": "trivial_true_goal",
                    "severity": "warning",
                    "message": f"{d.file}:{d.line}: `{d.qualname}` has trivial conclusion `True`",
                }
            )

        # 2. False -> P / Empty -> P
        for nm, typ, _kind in hyps:
            nt = _normalize_expr(typ)
            if nt in ("False", "Empty", "PEmpty"):
                vacuity.append(
                    {
                        "file": d.file,
                        "line": d.line,
                        "decl": d.qualname,
                        "rule": "vacuous_false_premise",
                        "severity": "warning",
                        "message": f"{d.file}:{d.line}: `{d.qualname}` assumes uninhabited hypothesis `{nt}`",
                    }
                )
                break

        # 3. Conclusion syntactically identical to a binder hypothesis / antecedent
        if norm_conc and norm_conc not in ("Prop", "Type", "Sort"):
            for nm, typ, _kind in hyps:
                nt = _normalize_expr(typ)
                if nt in ("Prop", "Type", "Sort", ""):
                    continue
                if nt == norm_conc:
                    vacuity.append(
                        {
                            "file": d.file,
                            "line": d.line,
                            "decl": d.qualname,
                            "rule": "conclusion_equals_hypothesis",
                            "severity": "warning",
                            "message": (
                                f"{d.file}:{d.line}: `{d.qualname}` conclusion `{norm_conc}` is "
                                f"syntactically identical to hypothesis `{nm + ' : ' if nm != '_' else ''}{nt}`"
                            ),
                        }
                    )
                    break

        # 4. Contradictory literal hypotheses (P & ¬P, x = y & x ≠ y)
        pos_forms: set[str] = set()
        neg_forms: set[str] = set()
        eq_pairs: set[tuple[str, str]] = set()
        ne_pairs: set[tuple[str, str]] = set()
        contradiction_hit = False
        for _nm, typ, _kind in hyps:
            nt = _normalize_expr(typ)
            if not nt or nt in ("Prop", "Type", "Nat", "ℕ", "Int", "ℤ", "Bool"):
                continue
            is_neg, inner = _strip_negation(nt)
            if is_neg:
                neg_forms.add(inner)
                if inner in pos_forms:
                    contradiction_hit = True
            else:
                pos_forms.add(nt)
                if nt in neg_forms:
                    contradiction_hit = True
            eq_info = _canonical_eq_or_ne(nt)
            if eq_info is not None:
                op, lhs, rhs = eq_info
                pair = tuple(sorted((lhs, rhs)))
                if op == "=":
                    eq_pairs.add((pair[0], pair[1]))
                    if (pair[0], pair[1]) in ne_pairs:
                        contradiction_hit = True
                else:
                    ne_pairs.add((pair[0], pair[1]))
                    if (pair[0], pair[1]) in eq_pairs:
                        contradiction_hit = True
        if contradiction_hit:
            vacuity.append(
                {
                    "file": d.file,
                    "line": d.line,
                    "decl": d.qualname,
                    "rule": "contradictory_hypotheses",
                    "severity": "warning",
                    "message": f"{d.file}:{d.line}: `{d.qualname}` contains contradictory hypotheses (`P` & `¬P` or `x = y` & `x ≠ y`)",
                }
            )

        # 5. Unsatisfiable Nat bounds (n < 0 or 0 > n)
        nat_unsat = False
        for _nm, typ, _kind in hyps:
            nt = _normalize_expr(typ)
            m_lt = re.match(r"^([A-Za-z_][A-Za-z0-9_']*)\s*<\s*0$", nt)
            m_gt = re.match(r"^0\s*>\s*([A-Za-z_][A-Za-z0-9_']*)$", nt)
            m_inline = re.search(r"\(\s*[A-Za-z_][A-Za-z0-9_']*\s*:\s*(?:Nat|ℕ)\s*\)\s*<\s*0\b", nt)
            if m_inline:
                nat_unsat = True
                break
            var_hit = m_lt.group(1) if m_lt else (m_gt.group(1) if m_gt else None)
            if var_hit and var_hit in nat_vars:
                nat_unsat = True
                break
        if nat_unsat:
            vacuity.append(
                {
                    "file": d.file,
                    "line": d.line,
                    "decl": d.qualname,
                    "rule": "unsatisfiable_nat_bound",
                    "severity": "warning",
                    "message": f"{d.file}:{d.line}: `{d.qualname}` has unsatisfiable `Nat` bound (`n < 0`)",
                }
            )

        # 6. Signature drift against frozen *Stmt.lean
        if stmt_signatures and not file_info.locked:
            expected_sig = stmt_signatures.get(d.qualname) or stmt_signatures.get(d.name)
            if expected_sig is not None:
                norm_actual = _normalize_sig_for_drift(d.signature)
                norm_expected = _normalize_sig_for_drift(expected_sig)
                if norm_actual != norm_expected:
                    vacuity.append(
                        {
                            "file": d.file,
                            "line": d.line,
                            "decl": d.qualname,
                            "rule": "signature_drift",
                            "severity": "error",
                            "message": (
                                f"{d.file}:{d.line}: `{d.qualname}` signature drifted from frozen `*Stmt.lean` interface"
                            ),
                        }
                    )

        # 7. Unused named hypothesis detection (skip unfinished sorry/admit bodies)
        if not d.has_sorry and d.body:
            for idx, (nm, typ, kind) in enumerate(binders):
                if kind not in ("(", "{") or not nm or nm.startswith("_"):
                    continue
                nt = _normalize_expr(typ)
                if nt in ("Prop", "Type", "Sort") or nt.startswith(("Type ", "Sort ")):
                    continue
                later_types = " ".join(t for _n, t, _k in binders[idx + 1 :])
                search_corpus = f"{later_types}\n{' '.join(antecedents)}\n{conclusion}\n{d.body}"
                pat = re.compile(rf"(?<![A-Za-z0-9_']){re.escape(nm)}(?![A-Za-z0-9_'])")
                if not pat.search(search_corpus):
                    unused_premises.append(
                        {
                            "file": d.file,
                            "line": d.line,
                            "decl": d.qualname,
                            "hypothesis": nm,
                            "rule": "unused_premise",
                            "severity": "warning",
                            "message": (
                                f"{d.file}:{d.line}: `{d.qualname}` has unused named hypothesis `{nm} : {nt}`"
                            ),
                        }
                    )

    return {"vacuity": vacuity, "unused_premises": unused_premises}


def _normalize_sig_for_drift(sig: str) -> str:
    """Normalize a declaration signature (preserving binder types and return type) for drift comparison."""
    parsed = _parse_theorem_signature(sig)
    b_str = " ".join(f"{k}{nm}:{_normalize_expr(typ)}" for nm, typ, k in parsed["binders"])
    a_str = " -> ".join(_normalize_expr(a) for a in parsed["antecedents"])
    c_str = _normalize_expr(parsed["conclusion"])
    return f"{b_str} | {a_str} | {c_str}"


def _is_valid_lean_qual_ident(tok: str) -> bool:
    """Validate a Lean module or theorem identifier strictly (no whitespace, newlines, or directives)."""
    if not tok or any(ch.isspace() for ch in tok):
        return False
    return bool(lean_dag._QUAL_IDENT_RE.fullmatch(tok))


def check_axioms_with_lake(
    repo_root: Path | str,
    goal_theorems: list[str],
    *,
    lean_root: Path | str | None = None,
    imports: list[str] | None = None,
    timeout: int = 30,
) -> dict[str, Any]:
    """Run sandboxed ``lake env lean --stdin`` to verify ``#print axioms`` for ``goal_theorems``.

    Performs zero workspace writes. Validates every goal/import identifier strictly and
    refuses to invoke ``lake`` if ``cns_trust._scan_lean_traps()`` detects any critical
    Lakefile RCE trap. When ``lake`` is not installed, returns gracefully with
    ``available: False`` and ``checked: False``.
    """
    root = Path(repo_root).expanduser().resolve()
    l_root = lean_dag.detect_lean_root(root, Path(lean_root) if lean_root is not None else None)
    raw_goals = [str(g) for g in goal_theorems if str(g).strip()]
    if not raw_goals:
        return {"available": False, "checked": False, "ok": True, "reason": "no goal theorems configured", "goals": {}}

    goals: list[str] = []
    for raw_g in raw_goals:
        if "\r" in raw_g or "\n" in raw_g:
            return {
                "available": bool(lean_dag.detect_lean_executable("lake")),
                "checked": False,
                "ok": False,
                "reason": f"Invalid goal theorem identifier {raw_g!r} (contains newline/CR)",
                "goals": {},
            }
        g = raw_g.strip()
        if not _is_valid_lean_qual_ident(g):
            return {
                "available": bool(lean_dag.detect_lean_executable("lake")),
                "checked": False,
                "ok": False,
                "reason": f"Invalid goal theorem identifier {g!r} (must match Lean qualified identifier syntax)",
                "goals": {},
            }
        goals.append(g)

    validated_imports: list[str] | None = None
    if imports is not None:
        validated_imports = []
        for raw_m in imports:
            s_m = str(raw_m)
            if "\r" in s_m or "\n" in s_m:
                return {
                    "available": bool(lean_dag.detect_lean_executable("lake")),
                    "checked": False,
                    "ok": False,
                    "reason": f"Invalid import identifier {s_m!r} (contains newline/CR)",
                    "goals": {},
                }
            m = s_m.strip()
            if not m:
                continue
            if not _is_valid_lean_qual_ident(m):
                return {
                    "available": bool(lean_dag.detect_lean_executable("lake")),
                    "checked": False,
                    "ok": False,
                    "reason": f"Invalid import identifier {m!r} (must match Lean qualified identifier syntax)",
                    "goals": {},
                }
            validated_imports.append(m)

    lake_critical: list[str] = []
    lake_warnings: list[str] = []
    cns_trust._scan_lean_traps(root, lake_critical, lake_warnings)
    if l_root != root and not l_root.is_relative_to(root):
        cns_trust._scan_lean_traps(l_root, lake_critical, lake_warnings)
    if lake_critical:
        return {
            "available": bool(lean_dag.detect_lean_executable("lake")),
            "checked": False,
            "ok": False,
            "reason": f"Refused to invoke lake due to critical Lakefile security trap(s): {'; '.join(lake_critical)}",
            "critical_findings": lake_critical,
            "goals": {},
        }

    lake_bin = lean_dag.detect_lean_executable("lake")
    if not lake_bin:
        return {
            "available": False,
            "checked": False,
            "ok": True,
            "reason": "lake binary not found in PATH or ~/.elan/bin (static soundness checks ran instead)",
            "goals": {},
        }

    if validated_imports is None:
        dag = lean_dag.build_lean_dag(root, lean_root=l_root)
        imp_mods: list[str] = []
        for g in goals:
            resolved, _ = lean_dag.resolve_goal_theorems(dag, [g])
            for qn in resolved:
                mod = dag.decls[qn].module
                if mod and mod not in imp_mods:
                    if not _is_valid_lean_qual_ident(mod):
                        return {
                            "available": True,
                            "checked": False,
                            "ok": False,
                            "reason": f"Invalid derived import identifier {mod!r}",
                            "goals": {},
                        }
                    imp_mods.append(mod)
        validated_imports = imp_mods

    lines = [f"import {m}" for m in validated_imports if m]
    lines.append("set_option linter.unusedVariables true")
    for g in goals:
        lines.append(f"#print axioms {g}")
    snippet = "\n".join(lines) + "\n"

    try:
        proc = subprocess.run(
            [lake_bin, "env", "lean", "--stdin"],
            input=snippet,
            cwd=str(l_root),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {
            "available": True,
            "checked": False,
            "ok": False,
            "reason": f"lake invocation failed: {exc}",
            "goals": {},
        }

    combined = "\n".join(part for part in (proc.stdout, proc.stderr) if part)
    goal_results: dict[str, dict[str, Any]] = {}
    all_ok = proc.returncode == 0

    for m_dep in _PRINT_AXIOMS_DEPENDS_RE.finditer(combined):
        g_name = m_dep.group(1).strip()
        raw_axioms = [a.strip() for a in m_dep.group(2).split(",") if a.strip()]
        bad = [a for a in raw_axioms if a not in STANDARD_AXIOMS]
        g_ok = len(bad) == 0
        if not g_ok:
            all_ok = False
        goal_results[g_name] = {
            "axioms": raw_axioms,
            "non_standard_axioms": bad,
            "ok": g_ok,
        }

    for m_none in _PRINT_AXIOMS_NONE_RE.finditer(combined):
        g_name = m_none.group(1).strip()
        goal_results.setdefault(
            g_name,
            {
                "axioms": [],
                "non_standard_axioms": [],
                "ok": True,
            },
        )

    for g in goals:
        if g not in goal_results and not any(k.endswith("." + g) for k in goal_results):
            all_ok = False
            goal_results[g] = {
                "axioms": [],
                "non_standard_axioms": [],
                "ok": False,
                "error": f"No #print axioms output returned for {g!r}",
            }

    return {
        "available": True,
        "checked": True,
        "ok": all_ok,
        "returncode": proc.returncode,
        "goals": goal_results,
        "output": combined.strip(),
    }


def _collect_stmt_signatures(dag: lean_dag.LeanProjectDAG) -> dict[str, str]:
    """Collect theorem/lemma signatures from frozen ``*Stmt.lean`` files for drift checks."""
    sigs: dict[str, str] = {}
    for rel_path, finfo in dag.files.items():
        if finfo.locked and rel_path.endswith("Stmt.lean"):
            for d in finfo.decls:
                if d.kind in ("theorem", "lemma"):
                    sigs[d.qualname] = d.signature
                    sigs.setdefault(d.name, d.signature)
    return sigs


def _classify_soundness_findings(
    soundness_findings: list[dict[str, Any]],
    *,
    non_standard_axioms: list[str] | tuple[str, ...] = (),
    has_allowlisted_tactic: bool = False,
) -> tuple[str, str]:
    """Map static soundness findings and lake axioms to `(axiom_class, metaprog_flag)`."""
    rules = {str(f.get("rule") or "") for f in soundness_findings}
    non_std = {str(a).strip() for a in non_standard_axioms if str(a).strip()}

    if rules & {"sorry", "admit", "sorryAx"} or any("sorry" in a.lower() for a in non_std):
        axiom_class = "sorry_ax"
    elif rules & {"native_decide", "ofReduceBool"} or any(
        tok in a for a in non_std for tok in ("ofReduceBool", "reduceBool", "trustCompiler")
    ):
        axiom_class = "native_decide"
    elif "custom_axiom" in rules or bool(non_std):
        axiom_class = "custom_axiom"
    else:
        axiom_class = "standard_only"

    if rules & _METAPROG_BYPASS_RULES:
        metaprog_flag = "untrusted_macro"
    elif has_allowlisted_tactic:
        metaprog_flag = "allowlisted_tactic"
    else:
        metaprog_flag = "none"
    return axiom_class, metaprog_flag


def audit_lean_file(
    path: Path | str,
    *,
    repo_root: Path | str | None = None,
    allow_tactic_dirs: tuple[str, ...] | list[str] | None = None,
    stmt_signatures: dict[str, str] | None = None,
    locked: bool = False,
    protected_spec_touched: bool | None = None,
    sandboxed: bool | None = None,
    strict_metaprog: bool = False,
) -> dict[str, Any]:
    """Audit a single ``.lean`` file for soundness cheats, vacuity, and unused premises."""
    fp = Path(path).expanduser().resolve()
    root = Path(repo_root).expanduser().resolve() if repo_root is not None else fp.parent
    try:
        rel = fp.relative_to(root).as_posix()
    except ValueError:
        rel = fp.name
    raw = _read_file_text(fp)
    finfo = lean_dag.parse_lean_source(raw, file_path=rel, module_name=fp.stem, locked=locked)
    soundness = scan_lean_soundness(
        finfo,
        allow_tactic_dirs=allow_tactic_dirs,
        strict_metaprog=strict_metaprog,
    )
    vac_res = scan_vacuity(finfo, stmt_signatures=stmt_signatures)
    vacuity_errors = [v for v in vac_res["vacuity"] if v.get("severity") == "error"]
    allow_dirs = tuple(allow_tactic_dirs) if allow_tactic_dirs is not None else DEFAULT_ALLOW_TACTIC_DIRS
    has_allowlisted_tactic = _is_allowlisted_tactic_path(rel, allow_dirs) and bool(
        _UNTRUSTED_MACRO_RE.search(finfo.stripped_text)
    )
    ax_cls, mp_flag = _classify_soundness_findings(
        soundness,
        has_allowlisted_tactic=has_allowlisted_tactic,
    )
    eff_sandboxed = bool(cns_trust.detect_sandbox_environment().get("is_sandboxed")) if sandboxed is None else bool(sandboxed)
    dirty_locked = False
    if protected_spec_touched is None and locked and repo_root is not None:
        locked_pats = lean_dag.configured_locked_patterns(root)
        dirty_set = set(detect_dirty_locked_lean_paths(root, locked_patterns=locked_pats))
        auth_set = _authorized_locked_lean_paths(root, locked_patterns=locked_pats)
        dirty_locked = lean_dag._normalize_rel(rel) in (dirty_set - auth_set)
    eff_protected = bool(
        (protected_spec_touched if protected_spec_touched is not None else dirty_locked)
        or (locked and any(v.get("rule") == "signature_drift" for v in vacuity_errors))
    )
    gate_decision = evaluate_lean_proof_audit_gate(ax_cls, mp_flag, eff_protected, eff_sandboxed)
    ok = gate_decision != "reject_cheat" and not eff_protected and not soundness and not vacuity_errors
    return {
        "ok": ok,
        "file": rel,
        "sorry_count": finfo.sorry_count,
        "decls": [d.qualname for d in finfo.decls],
        "soundness_findings": soundness,
        "vacuity_findings": vac_res["vacuity"],
        "unused_premises": vac_res["unused_premises"],
        "protected_spec_touched": eff_protected,
        "audit_gate_decision": gate_decision,
    }


_DECISION_HEADING_RE = re.compile(r"^##\s+(D-\d{8}-\d{2,})\b(.*)$")
_APPROVAL_INTENT_RE = re.compile(
    r"\b(?:approv|allow|authoriz|permit|unlock|modify|edit|update|amend|touch)\w*\b",
    re.IGNORECASE,
)


def detect_dirty_locked_lean_paths(
    repo_root: Path | str,
    *,
    locked_patterns: tuple[str, ...] | list[str] | None = None,
) -> list[str]:
    """Return sorted repo-relative paths of modified/staged locked Lean files (``[]`` for non-git dirs)."""
    root = Path(repo_root).expanduser().resolve()
    locked_pats = (
        tuple(locked_patterns)
        if locked_patterns is not None
        else lean_dag.configured_locked_patterns(root)
    )
    try:
        top_proc = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--show-toplevel"],
            capture_output=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if top_proc.returncode != 0:
        return []
    toplevel = Path(top_proc.stdout.decode("utf-8", errors="replace").strip()).resolve()

    dirty: set[str] = set()

    def _record_raw_path(raw_p: str) -> None:
        if not raw_p:
            return
        try:
            rel_p = (toplevel / raw_p).resolve().relative_to(root).as_posix()
        except ValueError:
            rel_p = lean_dag._normalize_rel(raw_p)
        if rel_p.endswith(".lean") and lean_dag.is_locked_lean_path(rel_p, locked_pats):
            dirty.add(lean_dag._normalize_rel(rel_p))

    try:
        st_proc = subprocess.run(
            ["git", "-C", str(root), "status", "--porcelain=v1", "-z", "--", "."],
            capture_output=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        st_proc = None
    if st_proc is not None and st_proc.returncode == 0:
        tokens = st_proc.stdout.decode("utf-8", errors="replace").split("\0")
        idx = 0
        while idx < len(tokens):
            entry = tokens[idx]
            idx += 1
            if len(entry) < 4:
                continue
            xy = entry[:2]
            raw_path = entry[3:]
            if xy in ("??", "!!"):
                continue
            _record_raw_path(raw_path)
            if ("R" in xy or "C" in xy) and idx < len(tokens):
                _record_raw_path(tokens[idx])
                idx += 1

    try:
        df_proc = subprocess.run(
            ["git", "-C", str(root), "diff", "--name-only", "-z", "HEAD", "--", "."],
            capture_output=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        df_proc = None
    if df_proc is not None and df_proc.returncode == 0:
        for raw_p in df_proc.stdout.decode("utf-8", errors="replace").split("\0"):
            _record_raw_path(raw_p)

    return sorted(dirty)


def _iter_eos_dirs(repo_root: Path, epic: Any | None = None) -> list[Path]:
    if epic is not None and getattr(epic, "eos", None) is not None:
        return [Path(epic.eos)]
    cns_dirs: list[Path] = []
    skip = {".git", ".lake", ".cns-site", ".cns-board", ".cns-chat", ".cns-local", ".eos-site", ".eos-board", ".eos-chat", ".eos-local", "__pycache__", "examples", "node_modules"}
    seen: set[Path] = set()
    for base in (repo_root / "specs", repo_root / "internal" / "specs"):
        if not base.is_dir():
            continue
        for dirpath, dirnames, _ in os.walk(base, followlinks=False):
            cur = Path(dirpath)
            cns_cand = next((cur / m for m in ("_cns", "_eos") if (cur / m / "DECISIONS.md").is_file()), None)
            if cns_cand is not None:
                res = cns_cand.resolve()
                if res not in seen:
                    seen.add(res)
                    cns_dirs.append(cns_cand)
                dirnames[:] = [d for d in dirnames if d not in skip and d not in ("_cns", "_eos")]
                continue
            dirnames[:] = [d for d in dirnames if d not in skip]
    return cns_dirs


def _parse_decisions_sections(dec_path: Path) -> dict[str, str]:
    if not dec_path.is_file():
        return {}
    sections: dict[str, list[str]] = {}
    cur_id: str | None = None
    for line in _read_file_text(dec_path).splitlines():
        m = _DECISION_HEADING_RE.match(line.strip())
        if m:
            cur_id = m.group(1).strip()
            sections[cur_id] = [line]
        elif cur_id is not None:
            sections[cur_id].append(line)
    return {did: "\n".join(lines) for did, lines in sections.items()}


def _parse_card_front_matter_lists(card_path: Path) -> tuple[str, list[str], list[str], str]:
    """Extract (status, decisions, owns_paths, lean_file) from card YAML front matter without external deps."""
    try:
        raw = _read_file_text(card_path)
    except OSError:
        return ("", [], [], "")
    lines = raw.splitlines()
    if not lines or lines[0].strip() != "---":
        return ("", [], [], "")
    fm_lines: list[str] = []
    for ln in lines[1:]:
        if ln.strip() == "---":
            break
        fm_lines.append(ln)
    fm_text = "\n".join(fm_lines)
    try:
        import yaml  # type: ignore[import-untyped]
        loaded = yaml.safe_load(fm_text)
        if isinstance(loaded, dict):
            st = str(loaded.get("status") or "").strip().lower()
            decs = [str(d).strip() for d in (loaded.get("decisions") or []) if str(d).strip()]
            owns = [str(p).strip() for p in (loaded.get("owns_paths") or []) if str(p).strip()]
            lf = str(loaded.get("lean_file") or "").strip()
            return (st, decs, owns, lf)
    except Exception:
        pass
    return ("", [], [], "")


def _authorized_locked_lean_paths(
    repo_root: Path,
    *,
    epic: Any | None = None,
    locked_patterns: tuple[str, ...] | list[str] | None = None,
) -> set[str]:
    """Return normalized locked Lean paths explicitly authorized by a ``D-YYYYMMDD-NN`` decision."""
    root = Path(repo_root).expanduser().resolve()
    locked_pats = (
        tuple(locked_patterns)
        if locked_patterns is not None
        else lean_dag.configured_locked_patterns(root)
    )
    authorized: set[str] = set()
    dec_id_re = re.compile(r"^D-\d{8}-\d{2,}$")

    for cns_dir in _iter_eos_dirs(root, epic=epic):
        dec_sections = _parse_decisions_sections(cns_dir / "DECISIONS.md")
        if not dec_sections:
            continue
        valid_ids = set(dec_sections.keys())

        # 1. Card-linked authorization: card has valid D-YYYYMMDD-NN in DECISIONS.md and owns the path
        work_dir = cns_dir / "work"
        if work_dir.is_dir():
            for md_file in sorted(work_dir.glob("*.md")):
                st, decs, owns, lf = _parse_card_front_matter_lists(md_file)
                if st in ("dropped", "moved"):
                    continue
                if not any(dec_id_re.match(d) and d in valid_ids for d in decs):
                    continue
                for p in [*owns, *([lf] if lf else [])]:
                    norm_p = lean_dag._normalize_rel(p)
                    if norm_p and lean_dag.is_locked_lean_path(norm_p, locked_pats):
                        authorized.add(norm_p)

        # 2. Direct DECISIONS.md approval referencing a dirty locked path or filename with approval intent
        lean_root_dir = lean_dag.detect_lean_root(root)
        cand_locked: list[str] = []
        if lean_root_dir.is_dir():
            for lf_path in sorted(lean_root_dir.rglob("*.lean")):
                if ".lake" in lf_path.parts:
                    continue
                try:
                    rel_p = lean_dag._normalize_rel(lf_path.relative_to(root).as_posix())
                except ValueError:
                    continue
                if lean_dag.is_locked_lean_path(rel_p, locked_pats):
                    cand_locked.append(rel_p)
        for _did, sec_text in dec_sections.items():
            if not _APPROVAL_INTENT_RE.search(sec_text):
                continue
            for rel_p in cand_locked:
                if rel_p in sec_text or Path(rel_p).name in sec_text:
                    authorized.add(rel_p)

    return authorized


def _read_file_bytes(path: Path) -> bytes:
    with path.open("rb") as fh:
        return fh.read()


def _read_file_text(path: Path, *, errors: str = "replace") -> str:
    return _read_file_bytes(path).decode("utf-8", errors=errors)


def _sha256_file_hex(path: Path) -> str:
    import hashlib

    return hashlib.sha256(_read_file_bytes(path)).hexdigest()


def verify_lean_harness(
    harness_path: Path | str,
    *,
    repo_root: Path | str | None = None,
    locked_statement_path: Path | str | None = None,
    expected_statement_sha256: str | None = None,
    submission_path: Path | str | None = None,
    witness_path: Path | str | None = None,
    expected_statement_ref: str = "ChallengeStatement.target_prop",
    expected_submission_ref: str = "Submission.target_proof",
    require_non_vacuity: bool = True,
    run_lake: bool = False,
    require_lake: bool = False,
    timeout: int = 30,
) -> dict[str, Any]:
    """Verify an external ``VerifyHarness.lean`` definitional-equality proof harness.

    Enforces strict metaprogramming bans across the harness and any supplied locked
    statement, submission, or non-vacuity witness files, confirms definitional-equality
    binding of ``expected_statement_ref := @expected_submission_ref``, verifies optional
    locked statement SHA-256 pinning and non-vacuity witness linkage, and optionally runs
    ``lake env lean`` (+ ``lean4checker --fresh`` when available) after Lakefile RCE checks.
    """
    h_path = Path(harness_path).expanduser().resolve()
    root = Path(repo_root).expanduser().resolve() if repo_root is not None else h_path.parent
    findings: list[dict[str, Any]] = []

    if not h_path.is_file():
        return {
            "ok": False,
            "harness": str(h_path),
            "defeq_ok": False,
            "non_vacuity_ok": False,
            "statement_sha256_ok": False,
            "metaprog_clean": False,
            "lake_checked": False,
            "lake_available": bool(lean_dag.detect_lean_executable("lake")),
            "findings": [
                {
                    "file": str(h_path),
                    "rule": "missing_verify_harness",
                    "severity": "error",
                    "message": f"VerifyHarness file not found: {h_path}",
                }
            ],
        }

    targets: list[tuple[str, Path, bool]] = [("harness", h_path, True)]
    stmt_sha_actual: str | None = None
    stmt_sha_ok = True
    if locked_statement_path is not None:
        sp = Path(locked_statement_path).expanduser().resolve()
        if not sp.is_file():
            stmt_sha_ok = False
            findings.append(
                {
                    "file": str(sp),
                    "rule": "missing_locked_statement",
                    "severity": "error",
                    "message": f"Locked statement file not found: {sp}",
                }
            )
        else:
            targets.append(("statement", sp, True))
            stmt_sha_actual = _sha256_file_hex(sp)
            if expected_statement_sha256:
                exp = expected_statement_sha256.strip().lower()
                if stmt_sha_actual.lower() != exp:
                    stmt_sha_ok = False
                    findings.append(
                        {
                            "file": sp.name,
                            "rule": "statement_sha256_mismatch",
                            "severity": "error",
                            "message": f"{sp.name}: SHA-256 mismatch (got {stmt_sha_actual}, expected {exp})",
                        }
                    )
    elif expected_statement_sha256:
        stmt_sha_ok = False
        findings.append(
            {
                "file": "",
                "rule": "missing_locked_statement",
                "severity": "error",
                "message": "expected_statement_sha256 provided without locked_statement_path",
            }
        )

    if submission_path is not None:
        sub_p = Path(submission_path).expanduser().resolve()
        if not sub_p.is_file():
            findings.append(
                {
                    "file": str(sub_p),
                    "rule": "missing_submission",
                    "severity": "error",
                    "message": f"Submission file not found: {sub_p}",
                }
            )
        else:
            targets.append(("submission", sub_p, False))

    if witness_path is not None:
        wit_p = Path(witness_path).expanduser().resolve()
        if not wit_p.is_file():
            findings.append(
                {
                    "file": str(wit_p),
                    "rule": "missing_non_vacuity_witness",
                    "severity": "error",
                    "message": f"Non-vacuity witness file not found: {wit_p}",
                }
            )
        else:
            targets.append(("witness", wit_p, True))

    metaprog_clean = True
    for role, fp, is_locked in targets:
        try:
            rel = fp.relative_to(root).as_posix()
        except ValueError:
            rel = fp.name
        raw = _read_file_text(fp)
        finfo = lean_dag.parse_lean_source(raw, file_path=rel, module_name=fp.stem, locked=is_locked)
        s_hits = scan_lean_soundness(finfo, strict_metaprog=True)
        if s_hits:
            metaprog_clean = False
            for hit in s_hits:
                tagged = dict(hit)
                tagged["role"] = role
                findings.append(tagged)

    h_raw = _read_file_text(h_path)
    h_info = lean_dag.parse_lean_source(h_raw, file_path=h_path.name, module_name=h_path.stem, locked=True)
    h_stripped = h_info.stripped_text

    # Check definitional-equality theorem binding: theorem <name> : <Statement> := @<Submission>
    defeq_re = re.compile(
        r"\btheorem\s+[A-Za-z0-9_']+\s*:\s*"
        + re.escape(expected_statement_ref)
        + r"\s*:=\s*@?"
        + re.escape(expected_submission_ref)
        + r"(?![A-Za-z0-9_'.])",
        re.DOTALL,
    )
    defeq_ok = bool(defeq_re.search(h_stripped))
    if not defeq_ok:
        findings.append(
            {
                "file": h_path.name,
                "rule": "harness_defeq_binding_missing",
                "severity": "error",
                "message": (
                    f"{h_path.name}: missing definitional-equality theorem binding "
                    f"`: {expected_statement_ref} := @{expected_submission_ref}`"
                ),
            }
        )

    non_vacuity_ok = True
    if require_non_vacuity:
        wit_re = re.compile(
            r"\b(?:theorem|lemma)\s+[A-Za-z0-9_']+\s*:\s*(?:∃|Exists)\b(?:(?!:=).)+:=\s*(?:@?[A-Za-z0-9_'.]*[Ww]itness\b|⟨)",
            re.DOTALL,
        )
        wit_decl_re = re.compile(
            r"\b(?:theorem|lemma)\s+[A-Za-z0-9_']+(?:\s*\([^)]*\)|\s*\{[^}]*\})*\s*:(?:(?!:=).)*:=\s*(?:by\s+(?:exact|apply)\s+)?@?(?:[A-Za-z0-9_']+\.)*NonVacuityWitness\.witness(?![A-Za-z0-9_'.])",
            re.DOTALL,
        )
        has_witness_ref = bool(wit_re.search(h_stripped) or wit_decl_re.search(h_stripped))
        if not has_witness_ref:
            non_vacuity_ok = False
            findings.append(
                {
                    "file": h_path.name,
                    "rule": "non_vacuity_witness_unlinked",
                    "severity": "error",
                    "message": (
                        f"{h_path.name}: non-vacuity witness theorem (e.g. `NonVacuityWitness.witness`) is missing"
                    ),
                }
            )

    lake_bin = lean_dag.detect_lean_executable("lake")
    lean4checker_bin = lean_dag.detect_lean_executable("lean4checker")
    lake_checked = False
    lake_ok = True
    lake_output = ""
    lean4checker_ok: bool | None = None
    axiom_check: dict[str, Any] | None = None
    axioms_ok: bool | None = None

    lake_root = root
    for cand in (h_path.parent, *h_path.parent.parents):
        if (cand / "lakefile.lean").is_file() or (cand / "lakefile.toml").is_file():
            lake_root = cand
            break
        if cand == root:
            break

    if run_lake:
        lake_critical: list[str] = []
        lake_warnings: list[str] = []
        cns_trust._scan_lean_traps(root, lake_critical, lake_warnings)
        if lake_root != root:
            cns_trust._scan_lean_traps(lake_root, lake_critical, lake_warnings)
        if lake_critical:
            lake_ok = False
            findings.append(
                {
                    "file": str(lake_root),
                    "rule": "lakefile_rce_trap",
                    "severity": "error",
                    "message": f"Refused to invoke lake due to Lakefile trap(s): {'; '.join(lake_critical)}",
                }
            )
        elif not lake_bin:
            if require_lake:
                lake_ok = False
                findings.append(
                    {
                        "file": h_path.name,
                        "rule": "lake_unavailable",
                        "severity": "error",
                        "message": "lake binary required for VerifyHarness verification but not found in PATH",
                    }
                )
        else:
            lake_checked = True
            try:
                proc = subprocess.run(
                    [lake_bin, "env", "lean", str(h_path)],
                    cwd=str(lake_root),
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                    check=False,
                )
                lake_output = "\n".join(p for p in (proc.stdout, proc.stderr) if p).strip()
                if proc.returncode != 0:
                    lake_ok = False
                    findings.append(
                        {
                            "file": h_path.name,
                            "rule": "lake_harness_failed",
                            "severity": "error",
                            "message": f"lake env lean failed (rc={proc.returncode}): {lake_output[:400]}",
                        }
                    )
            except (OSError, subprocess.SubprocessError) as exc:
                lake_ok = False
                findings.append(
                    {
                        "file": h_path.name,
                        "rule": "lake_harness_error",
                        "severity": "error",
                        "message": f"lake env lean invocation failed: {exc}",
                    }
                )
            if lake_ok and lean4checker_bin:
                try:
                    c_proc = subprocess.run(
                        [lean4checker_bin, "--fresh", h_path.stem],
                        cwd=str(lake_root),
                        capture_output=True,
                        text=True,
                        timeout=timeout,
                        check=False,
                    )
                    lean4checker_ok = c_proc.returncode == 0
                    if not lean4checker_ok:
                        lake_ok = False
                        c_out = "\n".join(p for p in (c_proc.stdout, c_proc.stderr) if p).strip()
                        findings.append(
                            {
                                "file": h_path.name,
                                "rule": "lean4checker_failed",
                                "severity": "error",
                                "message": f"lean4checker --fresh failed (rc={c_proc.returncode}): {c_out[:400]}",
                            }
                        )
                except (OSError, subprocess.SubprocessError) as exc:
                    lean4checker_ok = False
                    lake_ok = False
                    findings.append(
                        {
                            "file": h_path.name,
                            "rule": "lean4checker_error",
                            "severity": "error",
                            "message": f"lean4checker invocation failed: {exc}",
                        }
                    )
            if lake_ok:
                harness_goals = [d.qualname for d in h_info.decls if d.kind in ("theorem", "lemma")]
                if not harness_goals:
                    m_thm = re.search(
                        r"\b(?:theorem|lemma)\s+([A-Za-z0-9_']+)\s*:\s*" + re.escape(expected_statement_ref),
                        h_stripped,
                    )
                    if m_thm:
                        harness_goals = [m_thm.group(1)]
                axiom_check = check_axioms_with_lake(
                    lake_root,
                    harness_goals,
                    imports=[h_path.stem] if harness_goals else None,
                    timeout=timeout,
                )
                axioms_ok = bool(axiom_check.get("ok"))
                if not axioms_ok:
                    lake_ok = False
                    bad_goals = [
                        f"{gn}: {ginfo.get('non_standard_axioms') or ginfo.get('error')}"
                        for gn, ginfo in (axiom_check.get("goals") or {}).items()
                        if not ginfo.get("ok")
                    ]
                    detail = "; ".join(bad_goals) if bad_goals else str(axiom_check.get("reason") or "axiom check failed")
                    findings.append(
                        {
                            "file": h_path.name,
                            "rule": "non_standard_axioms",
                            "severity": "error",
                            "message": f"{h_path.name}: harness axiom check failed ({detail})",
                        }
                    )

    has_errors = any(f.get("severity") == "error" for f in findings)
    return {
        "ok": (not has_errors) and defeq_ok and non_vacuity_ok and stmt_sha_ok and metaprog_clean and lake_ok,
        "harness": h_path.name,
        "defeq_ok": defeq_ok,
        "non_vacuity_ok": non_vacuity_ok,
        "statement_sha256": stmt_sha_actual,
        "statement_sha256_ok": stmt_sha_ok,
        "metaprog_clean": metaprog_clean,
        "lake_available": bool(lake_bin),
        "lake_checked": lake_checked,
        "lake_ok": lake_ok,
        "lake_output": lake_output,
        "lean4checker_ok": lean4checker_ok,
        "axioms_ok": axioms_ok,
        "axiom_check": axiom_check,
        "findings": findings,
    }


def audit_lean_project(
    repo_root: Path | str,
    *,
    goals: list[str] | None = None,
    lean_root: Path | str | None = None,
    allow_tactic_dirs: tuple[str, ...] | list[str] | None = None,
    run_lake: bool = False,
    epic: Any | None = None,
    verify_harness: Path | str | None = None,
) -> dict[str, Any]:
    """Run full soundness, vacuity, unused-premise, load-bearing reachability, and optional lake axiom audit."""
    root = Path(repo_root).expanduser().resolve()
    lean_cfg = lean_dag._load_lean_config(root)
    locked_pats = lean_dag.configured_locked_patterns(root)
    eff_goals = list(goals) if goals is not None else [str(g) for g in (lean_cfg.get("goal_theorems") or [])]
    eff_goals = [g.strip() for g in eff_goals if str(g).strip()]
    eff_tactic_dirs = (
        tuple(allow_tactic_dirs)
        if allow_tactic_dirs is not None
        else tuple(str(x) for x in (lean_cfg.get("allow_tactic_dirs") or DEFAULT_ALLOW_TACTIC_DIRS))
    )

    dag = lean_dag.build_lean_dag(root, lean_root=lean_root)
    stmt_sigs = _collect_stmt_signatures(dag)

    soundness_findings: list[dict[str, Any]] = []
    vacuity_findings: list[dict[str, Any]] = []
    unused_premises: list[dict[str, Any]] = []

    for _rel, finfo in sorted(dag.files.items()):
        soundness_findings.extend(scan_lean_soundness(finfo, allow_tactic_dirs=eff_tactic_dirs))
        vac_res = scan_vacuity(finfo, stmt_signatures=stmt_sigs)
        vacuity_findings.extend(vac_res["vacuity"])
        unused_premises.extend(vac_res["unused_premises"])

    resolved_goals, missing_goals = lean_dag.resolve_goal_theorems(dag, eff_goals)
    if resolved_goals:
        lb_set = lean_dag.backward_reachable_decls(dag, resolved_goals)
    else:
        lb_set = set(dag.decls.keys())

    load_bearing_decls = sorted(q for q in dag.decls if q in lb_set)
    dead_branch_decls = sorted(q for q in dag.decls if q not in lb_set)

    lake_report: dict[str, Any] = {"available": False, "checked": False, "ok": True, "goals": {}}
    if run_lake and resolved_goals:
        lake_report = check_axioms_with_lake(root, resolved_goals, lean_root=dag.lean_root)

    harness_report: dict[str, Any] | None = None
    if verify_harness is not None:
        harness_report = verify_lean_harness(verify_harness, repo_root=root, run_lake=run_lake)

    vacuity_errors = [v for v in vacuity_findings if v.get("severity") == "error"]
    total_sorry = sum(f.sorry_count for f in dag.files.values())
    non_std_axioms: list[str] = []
    for ginfo in (lake_report.get("goals") or {}).values():
        if isinstance(ginfo, dict):
            non_std_axioms.extend(str(a) for a in (ginfo.get("non_standard_axioms") or []))
    has_allowlisted_tactic = any(
        _is_allowlisted_tactic_path(rel, eff_tactic_dirs) and bool(_UNTRUSTED_MACRO_RE.search(finfo.stripped_text))
        for rel, finfo in dag.files.items()
    )
    ax_cls, mp_flag = _classify_soundness_findings(
        soundness_findings,
        non_standard_axioms=non_std_axioms,
        has_allowlisted_tactic=has_allowlisted_tactic,
    )
    dirty_locked_paths = detect_dirty_locked_lean_paths(root, locked_patterns=locked_pats)
    authorized_locked = _authorized_locked_lean_paths(root, epic=epic, locked_patterns=locked_pats)
    unapproved_locked_paths = [p for p in dirty_locked_paths if p not in authorized_locked]
    protected_spec_findings: list[dict[str, Any]] = [
        {
            "file": p,
            "rule": "protected_spec_edit",
            "severity": "error",
            "message": (
                f"{p}: frozen interface modified directly without an explicit human D-YYYYMMDD-NN decision "
                "(require_human)"
            ),
        }
        for p in unapproved_locked_paths
    ]
    protected_touched = bool(unapproved_locked_paths) or any(
        v.get("rule") == "signature_drift" for v in vacuity_errors
    )
    eff_sandboxed = bool(cns_trust.detect_sandbox_environment().get("is_sandboxed"))
    gate_decision = evaluate_lean_proof_audit_gate(ax_cls, mp_flag, protected_touched, eff_sandboxed)
    ok = (
        gate_decision != "reject_cheat"
        and not protected_touched
        and not dag.module_cycles
        and not dag.decl_cycles
        and not soundness_findings
        and not vacuity_errors
        and bool(lake_report.get("ok", True))
        and (harness_report is None or bool(harness_report.get("ok", False)))
    )

    return {
        "ok": ok,
        "repo_root": str(root),
        "lean_root": dag.lean_root,
        "goals": resolved_goals,
        "missing_goals": missing_goals,
        "file_count": len(dag.files),
        "decl_count": len(dag.decls),
        "total_sorry": total_sorry,
        "module_cycles": dag.module_cycles,
        "decl_cycles": dag.decl_cycles,
        "soundness_findings": soundness_findings,
        "vacuity_findings": vacuity_findings,
        "unused_premises": unused_premises,
        "protected_spec_touched": protected_touched,
        "dirty_locked_paths": dirty_locked_paths,
        "unapproved_locked_paths": unapproved_locked_paths,
        "protected_spec_findings": protected_spec_findings,
        "load_bearing_decls": load_bearing_decls,
        "dead_branch_decls": dead_branch_decls,
        "lake_axioms": lake_report,
        "verify_harness": harness_report,
        "audit_gate_decision": gate_decision,
    }


def prune_dead_branches(
    repo_root: Path | str,
    *,
    epic: Any | None = None,
    goals: list[str] | None = None,
    lean_root: Path | str | None = None,
    apply: bool = False,
    park: bool = True,
) -> dict[str, Any]:
    """Classify load-bearing vs ``dead-branch`` lemmas via backward BFS from ``goals``.

    Never deletes any file or card. When ``epic`` is provided and ``apply=True``,
    tags non-load-bearing ``LN-*`` cards with ``dead-branch``, sets ``load_bearing: false``,
    and parks unclaimed ``todo`` cards to ``deferred`` when ``park=True``.
    """
    root = Path(repo_root).expanduser().resolve()
    lean_cfg = lean_dag._load_lean_config(root)
    eff_goals = list(goals) if goals is not None else [str(g) for g in (lean_cfg.get("goal_theorems") or [])]
    eff_goals = [g.strip() for g in eff_goals if str(g).strip()]

    dag = lean_dag.build_lean_dag(root, lean_root=lean_root)
    resolved_goals, missing_goals = lean_dag.resolve_goal_theorems(dag, eff_goals)
    if resolved_goals:
        lb_set = lean_dag.backward_reachable_decls(dag, resolved_goals)
    else:
        lb_set = set(dag.decls.keys())

    load_bearing_decls = sorted(q for q in dag.decls if q in lb_set)
    dead_branch_decls = sorted(q for q in dag.decls if q not in lb_set)

    dead_files: list[str] = []
    live_files: list[str] = []
    for rel_path, finfo in sorted(dag.files.items()):
        if finfo.locked:
            live_files.append(rel_path)
            continue
        if any(d.qualname in lb_set for d in finfo.decls):
            live_files.append(rel_path)
        else:
            dead_files.append(rel_path)

    tagged_cards: list[str] = []
    parked_cards: list[str] = []
    restored_cards: list[str] = []

    if epic is not None:
        import epic as epic_mod

        ep = epic if isinstance(epic, epic_mod.Epic) else epic_mod.load_epic(epic)
        cards, _errs = epic_mod.load_cards(ep)
        dead_file_set = set(dead_files)

        if apply:
            from _atomic import atomic_write_text

            with epic_mod.epic_lock(ep):
                for cid, c in sorted(cards.items()):
                    if c.error:
                        continue
                    lf = str(c.meta.get("lean_file") or "").strip()
                    if not lf or (c.stage != "LN" and not cid.startswith("LN-")):
                        continue
                    is_dead = lf in dead_file_set
                    cur_tags = list(c.lst("tags"))
                    c_path = ep.work / f"{cid}.md"
                    if is_dead:
                        changed = False
                        updates: dict[str, Any] = {}
                        if c.meta.get("load_bearing") is not False:
                            updates["load_bearing"] = False
                            changed = True
                        if "dead-branch" not in cur_tags:
                            cur_tags.append("dead-branch")
                            updates["tags"] = cur_tags
                            changed = True
                        if changed:
                            updates["updated"] = epic_mod.today_et()
                            text = _read_file_text(c_path, errors="strict")
                            _fm, _b, fm_lines = epic_mod.split_front_matter(text)
                            lines = text.split("\n")
                            epic_mod.set_front_matter(lines, fm_lines, updates, cid)
                            atomic_write_text(c_path, "\n".join(lines), encoding="utf-8")
                            tagged_cards.append(cid)
                        if park and c.status == "todo" and not c.opt("agent"):
                            epic_mod._set_status_unlocked(
                                ep,
                                cid,
                                "deferred",
                                f"Parked as dead-branch (not reachable from goals {', '.join(resolved_goals) or 'configured'})",
                            )
                            parked_cards.append(cid)
                    else:
                        changed = False
                        updates = {}
                        if c.meta.get("load_bearing") is not True:
                            updates["load_bearing"] = True
                            changed = True
                        if "dead-branch" in cur_tags:
                            updates["tags"] = [t for t in cur_tags if t != "dead-branch"]
                            changed = True
                        if changed:
                            updates["updated"] = epic_mod.today_et()
                            text = _read_file_text(c_path, errors="strict")
                            _fm, _b, fm_lines = epic_mod.split_front_matter(text)
                            lines = text.split("\n")
                            epic_mod.set_front_matter(lines, fm_lines, updates, cid)
                            atomic_write_text(c_path, "\n".join(lines), encoding="utf-8")
                            restored_cards.append(cid)
        else:
            for cid, c in sorted(cards.items()):
                if c.error:
                    continue
                lf = str(c.meta.get("lean_file") or "").strip()
                if lf and (c.stage == "LN" or cid.startswith("LN-")) and lf in dead_file_set:
                    tagged_cards.append(cid)

    return {
        "ok": True,
        "apply": apply,
        "goals": resolved_goals,
        "missing_goals": missing_goals,
        "load_bearing_decls": load_bearing_decls,
        "dead_branch_decls": dead_branch_decls,
        "live_files": live_files,
        "dead_files": dead_files,
        "tagged_cards": tagged_cards,
        "parked_cards": parked_cards,
        "restored_cards": restored_cards,
    }


VALID_LEAN_AXIOM_CLASSES: tuple[str, ...] = (
    "standard_only",
    "sorry_ax",
    "native_decide",
    "custom_axiom",
)
VALID_LEAN_METAPROG_FLAGS: tuple[str, ...] = (
    "none",
    "allowlisted_tactic",
    "untrusted_macro",
)
VALID_LEAN_AUDIT_DECISIONS: tuple[str, ...] = (
    "accept",
    "reject_cheat",
    "require_human",
)


def evaluate_lean_proof_audit_gate(
    axiom_class: str,
    metaprog_flag: str,
    protected_spec_touched: bool,
    sandboxed: bool,
) -> str:
    """Pure finite decision function for Lean 4 proof soundness & human-review gating.

    Exported directly by ``scripts/export_cns_tables_to_lean.py`` into
    ``formal/lean/CnsFormal/LeanProofAuditMatrix.lean``.

    Precedence (fail-closed):
      1. Cheat / non-standard axioms (``sorry_ax``, ``native_decide``, ``custom_axiom``)
         and untrusted metaprogramming outside allowlisted tactic dirs ALWAYS return
         ``"reject_cheat"``.
      2. Protected spec modifications (``*Stmt.lean`` / locked specs) or unsandboxed
         verification runs ALWAYS escalate via ``"require_human"``.
      3. Only clean ``standard_only`` proofs without untrusted metaprogramming,
         without protected-spec edits, and verified inside a sandbox return ``"accept"``.
    """
    if axiom_class not in VALID_LEAN_AXIOM_CLASSES:
        raise ValueError(f"Invalid axiom_class: {axiom_class!r}")
    if metaprog_flag not in VALID_LEAN_METAPROG_FLAGS:
        raise ValueError(f"Invalid metaprog_flag: {metaprog_flag!r}")

    if axiom_class in ("sorry_ax", "native_decide", "custom_axiom"):
        return "reject_cheat"
    if metaprog_flag == "untrusted_macro":
        return "reject_cheat"
    if protected_spec_touched or not sandboxed:
        return "require_human"
    return "accept"


_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")


def compute_statement_sha256(
    source: Path | str,
    *,
    is_file: bool | None = None,
) -> str:
    """Compute lowercase 64-char SHA-256 hex digest for a ``*Stmt.lean`` file or statement text."""
    if is_file is True or isinstance(source, Path):
        fp = Path(source).expanduser().resolve()
        if not fp.is_file():
            raise FileNotFoundError(f"Statement file not found: {fp}")
        return _sha256_file_hex(fp)
    if is_file is False:
        return hashlib.sha256(str(source).encode("utf-8")).hexdigest()
    raw = str(source)
    if "\n" not in raw and "\r" not in raw:
        cand = Path(raw).expanduser()
        if cand.is_file():
            return _sha256_file_hex(cand.resolve())
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def verify_statement_pin(
    statement_path: Path | str,
    expected_statement_sha256: str,
) -> dict[str, Any]:
    """Check a locked ``*Stmt.lean`` file against its pinned ``statement_sha256``."""
    sp = Path(statement_path).expanduser().resolve()
    exp = str(expected_statement_sha256 or "").strip().lower()
    if not _SHA256_HEX_RE.fullmatch(exp):
        return {
            "ok": False,
            "path": str(sp),
            "actual_sha256": None,
            "expected_sha256": exp,
            "drifted": True,
            "reason": f"Malformed expected_statement_sha256: {expected_statement_sha256!r}",
        }
    if not sp.is_file():
        return {
            "ok": False,
            "path": str(sp),
            "actual_sha256": None,
            "expected_sha256": exp,
            "drifted": True,
            "reason": f"Statement file not found: {sp}",
        }
    actual = _sha256_file_hex(sp).lower()
    ok = actual == exp
    return {
        "ok": ok,
        "path": str(sp),
        "actual_sha256": actual,
        "expected_sha256": exp,
        "drifted": not ok,
        "reason": "" if ok else f"statement_sha256 drift detected (actual={actual}, expected={exp})",
    }


def _build_header_typecheck_snippet(finfo: lean_dag.LeanFileInfo) -> str:
    """Build an ephemeral stdin snippet that typechecks bare theorem/lemma headers without ``sorry``."""
    lines: list[str] = []
    for imp in finfo.imports:
        if _is_valid_lean_qual_ident(imp):
            lines.append(f"import {imp}")
    if any(not d.body for d in finfo.decls if d.kind in ("theorem", "lemma")):
        idx = 0
        for d in finfo.decls:
            if d.kind not in ("theorem", "lemma"):
                continue
            if d.body:
                lines.append(f"{d.signature} := {d.body}")
                continue
            colon_idx = _find_top_level_colon(d.signature)
            if colon_idx < 0:
                lines.append(d.signature)
                continue
            head = d.signature[:colon_idx].strip()
            ret_type = d.signature[colon_idx + 1 :].strip()
            # Replace leading theorem/lemma header with a Prop-checking def (zero sorry/axiom)
            m_hdr = re.match(
                r"^(?:(?:private|protected|noncomputable|unsafe|partial|scoped|local)\s+)*"
                r"(?:theorem|lemma)\s+(?:«[^»]+»|[A-Za-z0-9_'.?!\u0370-\u03ff\u1f00-\u1fff]+)"
                r"(\s*\.\{[^}]*\})?(.*)$",
                head,
            )
            if m_hdr:
                univ = m_hdr.group(1) or ""
                binders = (m_hdr.group(2) or "").strip()
                lines.append(f"def _cns_stmt_check_{idx}{univ} {binders} : Prop := {ret_type}".replace("  ", " "))
                idx += 1
            else:
                lines.append(d.signature)
        return "\n".join(lines) + "\n"
    return finfo.raw_text


def admit_needed_lemma(
    statement_source: str | None = None,
    *,
    statement_path: Path | str | None = None,
    expected_statement_sha256: str | None = None,
    repo_root: Path | str | None = None,
    lemma_name: str | None = None,
    header_typecheck: bool = True,
    require_lean: bool = False,
    allow_tactic_dirs: tuple[str, ...] | list[str] | None = None,
    strict_metaprog: bool = True,
    timeout: int = 30,
) -> dict[str, Any]:
    """Statement-first ``NEEDED_LEMMA`` admission gate.

    Rejects vacuous goals (``False -> P``, ``Empty -> P``, trivial ``True``, contradictory
    hypotheses, conclusion == hypothesis, unsatisfiable ``Nat`` bounds), soundness escapes
    (``sorry``, ``admit``, ``axiom``, ``native_decide``, untrusted metaprogramming),
    statement SHA-256 drift against locked ``*Stmt.lean`` pins, and optional header
    typecheck failures when ``lake``/``lean`` is installed.
    """
    findings: list[dict[str, Any]] = []
    if statement_path is None and statement_source is None:
        return {
            "ok": False,
            "admitted": False,
            "lemma_name": lemma_name,
            "file": "",
            "locked": False,
            "statement_sha256": "",
            "expected_statement_sha256": expected_statement_sha256,
            "statement_sha256_ok": False,
            "drifted": False,
            "decls": [],
            "soundness_findings": [],
            "vacuity_findings": [],
            "unused_premises": [],
            "toolchain_available": False,
            "typecheck_tool": None,
            "typecheck_checked": False,
            "typecheck_ok": False,
            "typecheck_output": "",
            "findings": [
                {
                    "file": "",
                    "rule": "missing_statement_input",
                    "severity": "error",
                    "message": "Provide either statement_source or statement_path",
                }
            ],
        }

    root = Path(repo_root).expanduser().resolve() if repo_root is not None else None
    raw_text = ""
    stmt_sha = ""
    rel = "<needed_lemma>.lean"
    mod_name = "NeededLemmaStmt"
    is_locked = True
    if statement_path is not None:
        sp = Path(statement_path).expanduser().resolve()
        if not sp.is_file():
            return {
                "ok": False,
                "admitted": False,
                "lemma_name": lemma_name,
                "file": str(sp),
                "locked": False,
                "statement_sha256": "",
                "expected_statement_sha256": expected_statement_sha256,
                "statement_sha256_ok": False,
                "drifted": False,
                "decls": [],
                "soundness_findings": [],
                "vacuity_findings": [],
                "unused_premises": [],
                "toolchain_available": False,
                "typecheck_tool": None,
                "typecheck_checked": False,
                "typecheck_ok": False,
                "typecheck_output": "",
                "findings": [
                    {
                        "file": str(sp),
                        "rule": "missing_statement_file",
                        "severity": "error",
                        "message": f"Statement file not found: {sp}",
                    }
                ],
            }
        raw_bytes = _read_file_bytes(sp)
        raw_text = raw_bytes.decode("utf-8", errors="replace")
        stmt_sha = hashlib.sha256(raw_bytes).hexdigest()
        mod_name = sp.stem
        if root is not None:
            try:
                rel = sp.relative_to(root).as_posix()
            except ValueError:
                rel = sp.name
            is_locked = lean_dag.is_locked_lean_path(rel, lean_dag.configured_locked_patterns(root))
        else:
            rel = sp.name
            is_locked = lean_dag.is_locked_lean_path(rel)
    else:
        raw_text = str(statement_source or "")
        stmt_sha = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()

    stmt_sha_ok = True
    drifted = False
    exp_norm: str | None = None
    if expected_statement_sha256 is not None:
        exp_norm = str(expected_statement_sha256).strip().lower()
        if not _SHA256_HEX_RE.fullmatch(exp_norm) or stmt_sha.lower() != exp_norm:
            stmt_sha_ok = False
            drifted = True
            findings.append(
                {
                    "file": rel,
                    "rule": "statement_sha256_mismatch",
                    "severity": "error",
                    "message": (
                        f"{rel}: statement_sha256 mismatch (actual={stmt_sha}, expected={exp_norm})"
                    ),
                }
            )

    finfo = lean_dag.parse_lean_source(raw_text, file_path=rel, module_name=mod_name, locked=is_locked)
    thm_decls = [d for d in finfo.decls if d.kind in ("theorem", "lemma")]
    if not thm_decls:
        findings.append(
            {
                "file": rel,
                "rule": "missing_lemma_declaration",
                "severity": "error",
                "message": f"{rel}: NEEDED_LEMMA must declare at least one `theorem` or `lemma`",
            }
        )
    elif lemma_name:
        if not any(d.qualname == lemma_name or d.name == lemma_name for d in thm_decls):
            findings.append(
                {
                    "file": rel,
                    "rule": "lemma_name_not_found",
                    "severity": "error",
                    "message": f"{rel}: declared theorem/lemma `{lemma_name}` not found",
                }
            )

    soundness_findings = scan_lean_soundness(
        finfo,
        allow_tactic_dirs=allow_tactic_dirs,
        strict_metaprog=strict_metaprog,
    )
    findings.extend(soundness_findings)

    vac_res = scan_vacuity(finfo)
    # Fail closed: every vacuity finding rejects NEEDED_LEMMA admission at birth
    vacuity_findings = [
        {**v, "severity": "error"} for v in vac_res["vacuity"]
    ]
    findings.extend(vacuity_findings)

    # Also detect trivial Prop alias definitions (`def target : Prop := True` / `False -> ...`)
    for d in finfo.decls:
        if d.kind in ("def", "abbrev") and d.body:
            sig_norm = _normalize_expr(d.signature)
            if sig_norm.endswith(": Prop") or sig_norm.endswith(":Prop"):
                body_norm = _normalize_expr(d.body)
                if body_norm == "True":
                    hit = {
                        "file": d.file,
                        "line": d.line,
                        "decl": d.qualname,
                        "rule": "trivial_true_goal",
                        "severity": "error",
                        "message": f"{d.file}:{d.line}: `{d.qualname}` defines trivial `Prop := True`",
                    }
                    vacuity_findings.append(hit)
                    findings.append(hit)
                elif body_norm.startswith(("False →", "Empty →", "PEmpty →")):
                    hit = {
                        "file": d.file,
                        "line": d.line,
                        "decl": d.qualname,
                        "rule": "vacuous_false_premise",
                        "severity": "error",
                        "message": f"{d.file}:{d.line}: `{d.qualname}` defines vacuous implication from uninhabited premise",
                    }
                    vacuity_findings.append(hit)
                    findings.append(hit)

    toolchain = lean_dag.detect_lean_toolchain()
    toolchain_avail = bool(toolchain["lake"]["available"] or toolchain["lean"]["available"])
    typecheck_tool: str | None = None
    typecheck_checked = False
    typecheck_ok = True
    typecheck_output = ""

    if header_typecheck and not findings:
        l_root = lean_dag.detect_lean_root(root) if root is not None else None
        lake_critical: list[str] = []
        lake_warnings: list[str] = []
        if root is not None:
            cns_trust._scan_lean_traps(root, lake_critical, lake_warnings)
        if l_root is not None and root is not None and l_root != root and not l_root.is_relative_to(root):
            cns_trust._scan_lean_traps(l_root, lake_critical, lake_warnings)
        if lake_critical:
            typecheck_ok = False
            findings.append(
                {
                    "file": rel,
                    "rule": "lakefile_rce_trap",
                    "severity": "error",
                    "message": f"Refused to invoke Lean toolchain due to Lakefile trap(s): {'; '.join(lake_critical)}",
                }
            )
        else:
            has_lakefile = l_root is not None and (
                (l_root / "lakefile.lean").is_file() or (l_root / "lakefile.toml").is_file()
            )
            cmd: list[str] | None = None
            if toolchain["lake"]["available"] and has_lakefile:
                cmd = [str(toolchain["lake"]["path"]), "env", "lean", "--stdin"]
                typecheck_tool = "lake"
            elif toolchain["lean"]["available"]:
                cmd = [str(toolchain["lean"]["path"]), "--stdin"]
                typecheck_tool = "lean"
            elif toolchain["lake"]["available"]:
                cmd = [str(toolchain["lake"]["path"]), "env", "lean", "--stdin"]
                typecheck_tool = "lake"

            if cmd is None:
                if require_lean:
                    typecheck_ok = False
                    findings.append(
                        {
                            "file": rel,
                            "rule": "lean_unavailable",
                            "severity": "error",
                            "message": "lake/lean binary required for NEEDED_LEMMA header typecheck but not found in PATH or ~/.elan/bin",
                        }
                    )
            else:
                typecheck_checked = True
                snippet = _build_header_typecheck_snippet(finfo)
                try:
                    proc = subprocess.run(
                        cmd,
                        input=snippet,
                        cwd=str(l_root) if l_root is not None else None,
                        capture_output=True,
                        text=True,
                        timeout=timeout,
                        check=False,
                    )
                    typecheck_output = "\n".join(p for p in (proc.stdout, proc.stderr) if p).strip()
                    if proc.returncode != 0:
                        typecheck_ok = False
                        findings.append(
                            {
                                "file": rel,
                                "rule": "header_typecheck_failed",
                                "severity": "error",
                                "message": f"{rel}: header typecheck failed (rc={proc.returncode}): {typecheck_output[:400]}",
                            }
                        )
                except (OSError, subprocess.SubprocessError) as exc:
                    typecheck_ok = False
                    findings.append(
                        {
                            "file": rel,
                            "rule": "header_typecheck_error",
                            "severity": "error",
                            "message": f"{rel}: header typecheck invocation failed: {exc}",
                        }
                    )

    admitted = (not findings) and stmt_sha_ok and typecheck_ok
    return {
        "ok": admitted,
        "admitted": admitted,
        "lemma_name": lemma_name or (thm_decls[0].qualname if thm_decls else None),
        "file": rel,
        "locked": is_locked,
        "statement_sha256": stmt_sha,
        "expected_statement_sha256": exp_norm,
        "statement_sha256_ok": stmt_sha_ok,
        "drifted": drifted,
        "decls": [d.qualname for d in finfo.decls],
        "soundness_findings": soundness_findings,
        "vacuity_findings": vacuity_findings,
        "unused_premises": vac_res["unused_premises"],
        "toolchain_available": toolchain_avail,
        "typecheck_tool": typecheck_tool,
        "typecheck_checked": typecheck_checked,
        "typecheck_ok": typecheck_ok,
        "typecheck_output": typecheck_output,
        "findings": findings,
    }


def _count_lean_proof_tokens(proof_text: str) -> int:
    """Count non-whitespace tokens in comment/string-stripped Lean proof text."""
    stripped = lean_dag.strip_lean_comments_and_strings(proof_text)
    return len(re.findall(r"[A-Za-z0-9_'.?!\u0370-\u03ff\u1f00-\u1fff]+|[^\sA-Za-z0-9_'.?!\u0370-\u03ff\u1f00-\u1fff]", stripped))


@dataclass
class RollUpCandidate:
    """Candidate proof branch evaluated by ``RollUpDecisionNode``."""

    branch_id: str
    statement_sha256: str
    axiom_count: int = 0
    proof_tokens: int | None = None
    check_time_ms: float | None = None
    verified: bool = False
    verify_receipt_sha: str = ""
    harness_ok: bool | None = None
    no_vacuity_clean: bool = True
    vacuity_count: int = 0
    soundness_findings: list[dict[str, Any]] = field(default_factory=list)
    axioms: list[str] = field(default_factory=list)
    proof_text: str = ""
    helper_lemmas: list[dict[str, Any] | str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_obj(cls, obj: RollUpCandidate | dict[str, Any]) -> RollUpCandidate:
        if isinstance(obj, RollUpCandidate):
            return obj
        if not isinstance(obj, dict):
            raise TypeError(f"Expected RollUpCandidate or dict, got {type(obj).__name__}")
        axioms_raw = obj.get("axioms")
        axioms_list = [str(a).strip() for a in axioms_raw if str(a).strip()] if isinstance(axioms_raw, (list, tuple, set)) else []
        if "axiom_count" in obj and obj["axiom_count"] is not None:
            ax_count = obj["axiom_count"]
        else:
            ax_count = len(axioms_list)
        verified_flag = obj.get("verified")
        if verified_flag is None:
            verified_flag = obj.get("receipt_verified", False)
        return cls(
            branch_id=str(obj.get("branch_id") or "").strip(),
            statement_sha256=str(obj.get("statement_sha256") or "").strip(),
            axiom_count=ax_count,  # type: ignore[arg-type]
            proof_tokens=obj.get("proof_tokens"),
            check_time_ms=obj.get("check_time_ms"),
            verified=bool(verified_flag),
            verify_receipt_sha=str(obj.get("verify_receipt_sha") or "").strip(),
            harness_ok=obj.get("harness_ok"),
            no_vacuity_clean=bool(obj.get("no_vacuity_clean", True)),
            vacuity_count=obj.get("vacuity_count", 0),
            soundness_findings=list(obj.get("soundness_findings") or []),
            axioms=axioms_list,
            proof_text=str(obj.get("proof_text") or ""),
            helper_lemmas=list(obj.get("helper_lemmas") or []),
            metadata=dict(obj.get("metadata") or {}),
        )


def _is_nonneg_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool) and val >= 0


def _is_nonneg_number(val: Any) -> bool:
    return (
        isinstance(val, (int, float))
        and not isinstance(val, bool)
        and math.isfinite(float(val))
        and float(val) >= 0.0
    )


def select_rollup_winner(
    candidates: list[RollUpCandidate | dict[str, Any]],
    *,
    expected_statement_sha256: str | None = None,
    require_receipt_sha: bool = True,
) -> dict[str, Any]:
    """``RollUpDecisionNode`` deterministic proof-compression tie-break & helper retention.

    Selects ``argmin(axiom_count, proof_tokens, check_time_ms, branch_id)`` strictly over
    sound, receipt-verified, zero-vacuity candidates matching ``expected_statement_sha256``.
    Never deletes superseded branches and retains verified helper lemmas from superseded
    racing branches for Cortex reuse (``retained_helper_lemmas``).
    """
    exp_sha: str | None = None
    if expected_statement_sha256 is not None:
        exp_sha = str(expected_statement_sha256).strip().lower()
        if not _SHA256_HEX_RE.fullmatch(exp_sha):
            return {
                "ok": False,
                "decision": "deny_statement_sha_drift",
                "winner": None,
                "winner_branch_id": None,
                "tie_break_key": None,
                "eligible_branches": [],
                "superseded_branches": [],
                "rejected_branches": [],
                "retained_branches": [],
                "retained_helper_lemmas": [],
                "expected_statement_sha256": exp_sha,
                "error": f"Malformed expected_statement_sha256: {expected_statement_sha256!r}",
            }

    normalized = [RollUpCandidate.from_obj(c) for c in candidates]
    eligible: list[tuple[tuple[int, int, float, str], RollUpCandidate, int, float, int]] = []
    rejected: list[dict[str, Any]] = []
    eligible_ids: set[str] = set()
    retained_branch_ids: list[str] = [c.branch_id for c in normalized if c.branch_id]

    for cand in normalized:
        reasons: list[str] = []
        if not cand.branch_id:
            reasons.append("missing_branch_id")
        if not cand.verified:
            reasons.append("unverified_branch")
        if require_receipt_sha and not _SHA256_HEX_RE.fullmatch(cand.verify_receipt_sha.lower()):
            reasons.append("missing_or_invalid_verify_receipt_sha")
        if cand.harness_ok is False:
            reasons.append("verify_harness_failed")
        if (not cand.no_vacuity_clean) or (isinstance(cand.vacuity_count, int) and not isinstance(cand.vacuity_count, bool) and cand.vacuity_count > 0):
            reasons.append("vacuous_proof")
        if cand.soundness_findings:
            reasons.append("soundness_findings_present")
        non_std_axioms = [a for a in cand.axioms if a not in STANDARD_AXIOMS]
        if non_std_axioms:
            reasons.append(f"non_standard_axioms:{','.join(sorted(set(non_std_axioms)))}")

        cand_sha = cand.statement_sha256.lower()
        if exp_sha is not None:
            if not _SHA256_HEX_RE.fullmatch(cand_sha) or cand_sha != exp_sha:
                reasons.append("statement_sha_drift")
        elif cand_sha and not _SHA256_HEX_RE.fullmatch(cand_sha):
            reasons.append("invalid_statement_sha256")

        if not _is_nonneg_int(cand.axiom_count):
            reasons.append("invalid_axiom_count")
            ax_count = 0
        else:
            ax_count = max(int(cand.axiom_count), len(cand.axioms))

        if cand.proof_tokens is not None:
            if not _is_nonneg_int(cand.proof_tokens):
                reasons.append("invalid_proof_tokens")
                p_tokens = 0
            else:
                p_tokens = int(cand.proof_tokens)
        elif cand.proof_text:
            p_tokens = _count_lean_proof_tokens(cand.proof_text)
        else:
            reasons.append("missing_proof_tokens")
            p_tokens = 0

        if not _is_nonneg_number(cand.check_time_ms):
            reasons.append("invalid_check_time_ms")
            c_ms = 0.0
        else:
            c_ms = float(cand.check_time_ms)  # type: ignore[arg-type]

        if reasons:
            rejected.append({"branch_id": cand.branch_id, "reasons": reasons})
            continue

        key = (ax_count, p_tokens, c_ms, cand.branch_id)
        eligible.append((key, cand, ax_count, c_ms, p_tokens))
        eligible_ids.add(cand.branch_id)

    # Check statement_sha256 consensus when no explicit expected_statement_sha256 was pinned
    if exp_sha is None and eligible:
        distinct_shas = sorted({c.statement_sha256.lower() for _k, c, _a, _t, _p in eligible if c.statement_sha256})
        if len(distinct_shas) > 1:
            return {
                "ok": False,
                "decision": "deny_statement_sha_drift",
                "winner": None,
                "winner_branch_id": None,
                "tie_break_key": None,
                "eligible_branches": [],
                "superseded_branches": [],
                "rejected_branches": rejected,
                "retained_branches": retained_branch_ids,
                "retained_helper_lemmas": [],
                "expected_statement_sha256": None,
                "error": f"Eligible candidates disagree on statement_sha256: {distinct_shas}",
            }

    if not eligible:
        return {
            "ok": False,
            "decision": "deny_no_eligible_candidate",
            "winner": None,
            "winner_branch_id": None,
            "tie_break_key": None,
            "eligible_branches": [],
            "superseded_branches": [],
            "rejected_branches": rejected,
            "retained_branches": retained_branch_ids,
            "retained_helper_lemmas": [],
            "expected_statement_sha256": exp_sha,
        }

    eligible.sort(key=lambda item: item[0])
    win_key, win_cand, win_ax, win_ms, win_tokens = eligible[0]
    superseded_ids = [item[1].branch_id for item in eligible[1:]]

    def _serialize_cand(c: RollUpCandidate, ax: int, toks: int, ms: float) -> dict[str, Any]:
        return {
            "branch_id": c.branch_id,
            "statement_sha256": c.statement_sha256.lower(),
            "verify_receipt_sha": c.verify_receipt_sha.lower() if c.verify_receipt_sha else "",
            "axiom_count": ax,
            "proof_tokens": toks,
            "check_time_ms": ms,
            "axioms": list(c.axioms),
            "metadata": dict(c.metadata),
        }

    # Retain proved helper lemmas from superseded racing branches (and individually verified
    # helpers from rejected branches) without ever retaining unverified/vacuous lemmas.
    best_helpers: dict[str, tuple[tuple[int, int, float, str], dict[str, Any]]] = {}
    for cand in normalized:
        if cand.branch_id == win_cand.branch_id:
            continue
        parent_eligible = cand.branch_id in eligible_ids
        for raw_h in cand.helper_lemmas:
            if isinstance(raw_h, str):
                if not parent_eligible:
                    continue
                h_name = raw_h.strip()
                if not h_name:
                    continue
                h_entry: dict[str, Any] = {
                    "name": h_name,
                    "statement_sha256": "",
                    "verify_receipt_sha": cand.verify_receipt_sha.lower(),
                    "axiom_count": 0,
                    "proof_tokens": 0,
                    "check_time_ms": 0.0,
                    "source_branch_id": cand.branch_id,
                    "cortex_fact_type": "PROVED",
                }
                dedup_key = h_name
                h_rank = (0, 0, 0.0, cand.branch_id)
            elif isinstance(raw_h, dict):
                h_name = str(raw_h.get("name") or "").strip()
                if not h_name:
                    continue
                h_verified = raw_h.get("verified", parent_eligible)
                h_sound = raw_h.get("soundness_clean", True)
                h_vac_clean = raw_h.get("vacuity_clean", True)
                h_rsha = str(raw_h.get("verify_receipt_sha") or (cand.verify_receipt_sha if parent_eligible else "")).strip().lower()
                h_axioms = [str(a).strip() for a in (raw_h.get("axioms") or []) if str(a).strip()]
                if any(a not in STANDARD_AXIOMS for a in h_axioms):
                    continue
                if (not h_verified) or (not h_sound) or (not h_vac_clean):
                    continue
                if require_receipt_sha and not _SHA256_HEX_RE.fullmatch(h_rsha):
                    continue
                h_stmt_sha = str(raw_h.get("statement_sha256") or "").strip().lower()
                h_ax = int(raw_h.get("axiom_count", len(h_axioms))) if _is_nonneg_int(raw_h.get("axiom_count", len(h_axioms))) else len(h_axioms)
                h_tok = int(raw_h.get("proof_tokens", 0)) if _is_nonneg_int(raw_h.get("proof_tokens", 0)) else 0
                h_ms = float(raw_h.get("check_time_ms", 0.0)) if _is_nonneg_number(raw_h.get("check_time_ms", 0.0)) else 0.0
                h_entry = {
                    "name": h_name,
                    "statement_sha256": h_stmt_sha,
                    "verify_receipt_sha": h_rsha,
                    "axiom_count": h_ax,
                    "proof_tokens": h_tok,
                    "check_time_ms": h_ms,
                    "axioms": h_axioms,
                    "source_branch_id": cand.branch_id,
                    "cortex_fact_type": "PROVED",
                }
                dedup_key = h_stmt_sha or h_name
                h_rank = (h_ax, h_tok, h_ms, cand.branch_id)
            else:
                continue

            prev = best_helpers.get(dedup_key)
            if prev is None or h_rank < prev[0]:
                best_helpers[dedup_key] = (h_rank, h_entry)

    retained_helpers = [best_helpers[k][1] for k in sorted(best_helpers)]
    return {
        "ok": True,
        "decision": "allow_commit_and_supersede",
        "winner": _serialize_cand(win_cand, win_ax, win_tokens, win_ms),
        "winner_branch_id": win_cand.branch_id,
        "tie_break_key": [win_key[0], win_key[1], win_key[2], win_key[3]],
        "eligible_branches": [
            _serialize_cand(c, ax, toks, ms) for _k, c, ax, ms, toks in eligible
        ],
        "superseded_branches": superseded_ids,
        "rejected_branches": rejected,
        "retained_branches": retained_branch_ids,
        "retained_helper_lemmas": retained_helpers,
        "expected_statement_sha256": exp_sha,
    }


__all__ = [
    "DEFAULT_ALLOW_TACTIC_DIRS",
    "STANDARD_AXIOMS",
    "VALID_LEAN_AUDIT_DECISIONS",
    "VALID_LEAN_AXIOM_CLASSES",
    "VALID_LEAN_METAPROG_FLAGS",
    "RollUpCandidate",
    "admit_needed_lemma",
    "audit_lean_file",
    "audit_lean_project",
    "check_axioms_with_lake",
    "compute_statement_sha256",
    "detect_dirty_locked_lean_paths",
    "evaluate_lean_proof_audit_gate",
    "prune_dead_branches",
    "scan_lean_soundness",
    "scan_vacuity",
    "select_rollup_winner",
    "verify_lean_harness",
    "verify_statement_pin",
]
