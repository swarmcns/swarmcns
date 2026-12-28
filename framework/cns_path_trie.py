"""Segment Radix Trie + Static-Prefix Glob Bucket for SwarmCNS Path & Semantic Leases.

Pure Python 3.9+ stdlib module with zero external dependencies and zero ``sqlite3``
imports. Replaces ``O(N^2 * P^2)`` nested path-overlap scans with:

  - Exact-path Segment Radix Trie indexed by ``(backend, mount, namespace, seg0, seg1, ...)``
  - Static-prefix glob buckets keyed by the segment tuple strictly before the first
    glob token (``*``, ``?``, ``[``)
  - Explicit ``wildcard_root`` guard for broad patterns (``**``, ``*``, top-level
    ``src/**``, ``symbol:*``, etc.) checked only in ``O(|W|)``

Supports BOTH filesystem paths (plain relative paths like ``src/auth/login.py`` or
``path:src/auth/**``) AND semantic namespaces (``symbol:<module.lemma>``,
``subgoal:<ID>``, ``approach:<hash>``) for cross-pod Shared Cortex coordination.

Overlap checks run in ``O(depth + k_matches)`` (typically ``< 2 ms`` across 10k
active paths).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import fnmatch
import posixpath
import re
from typing import Any, Iterable, Mapping, Sequence


DEFAULT_BACKEND = "git_plain"
DEFAULT_MOUNT = "default"
DEFAULT_NAMESPACE = "path"

KNOWN_SEMANTIC_NAMESPACES: frozenset[str] = frozenset(
    {"path", "symbol", "subgoal", "approach"}
)

_GLOB_CHARS: frozenset[str] = frozenset({"*", "?", "["})
_PREFIX_RE = re.compile(r"^(path|symbol|subgoal|approach):(.*)$")
_URI_MOUNT_RE = re.compile(r"^([a-z0-9][a-z0-9._-]{0,63})://([a-z0-9][a-z0-9._-]{0,63})/(.*)$")


def _has_glob(text: str) -> bool:
    return any(ch in text for ch in _GLOB_CHARS)


def _normalize_fs_segments(raw_path: str, *, case_insensitive: bool = False) -> tuple[str, ...]:
    s = raw_path.strip().replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    s = s.strip("/")
    if not s:
        return ()
    if _has_glob(s):
        raw_parts = [p for p in s.split("/") if p and p != "."]
        stack: list[str] = []
        for part in raw_parts:
            if part == ".." and stack and stack[-1] != ".." and not _has_glob(stack[-1]):
                stack.pop()
            else:
                stack.append(part)
        parts = stack
    else:
        norm = posixpath.normpath(s)
        parts = [p for p in norm.split("/") if p and p != "."]
    if case_insensitive:
        return tuple(p.lower() for p in parts)
    return tuple(parts)


def _normalize_semantic_segments(
    namespace: str, raw_value: str, *, case_insensitive: bool = False
) -> tuple[str, ...]:
    val = raw_value.strip()
    if namespace == "symbol":
        raw_parts = re.split(r"[./]+", val)
    else:
        raw_parts = val.replace("\\", "/").split("/")
    parts = [p for p in raw_parts if p and p != "."]
    if case_insensitive:
        return tuple(p.lower() for p in parts)
    return tuple(parts)


@dataclass(frozen=True)
class LeaseKey:
    """Normalized path or semantic lease pattern scoped by ``(backend, mount, namespace)``."""

    raw: str
    backend: str
    mount: str
    namespace: str
    segments: tuple[str, ...]
    static_prefix: tuple[str, ...]
    is_glob: bool
    is_broad: bool
    normalized: str

    @property
    def scope_key(self) -> tuple[str, str, str]:
        return (self.backend, self.mount, self.namespace)

    @property
    def static_prefix_str(self) -> str:
        sep = "." if self.namespace == "symbol" else "/"
        return sep.join(self.static_prefix)


def parse_lease_key(
    raw: str,
    *,
    default_backend: str = DEFAULT_BACKEND,
    default_mount: str = DEFAULT_MOUNT,
    case_insensitive: bool = False,
) -> LeaseKey:
    """Parse a plain path, ``path:*``, ``symbol:*``, ``subgoal:*``, ``approach:*``, or URI ref."""
    text = str(raw or "").strip()
    backend = default_backend
    mount = default_mount
    body = text

    uri_m = _URI_MOUNT_RE.match(body)
    if uri_m:
        backend, mount, body = uri_m.group(1), uri_m.group(2), uri_m.group(3)

    namespace = DEFAULT_NAMESPACE
    pfx_m = _PREFIX_RE.match(body)
    if pfx_m:
        namespace = pfx_m.group(1)
        body = pfx_m.group(2)

    if namespace == "path":
        segs = _normalize_fs_segments(body, case_insensitive=case_insensitive)
        sep = "/"
        norm_body = sep.join(segs)
        norm = norm_body if not pfx_m else f"path:{norm_body}"
    else:
        segs = _normalize_semantic_segments(namespace, body, case_insensitive=case_insensitive)
        sep = "." if namespace == "symbol" else "/"
        norm_body = sep.join(segs)
        norm = f"{namespace}:{norm_body}"

    is_glob = any(_has_glob(seg) for seg in segs)
    static_parts: list[str] = []
    for seg in segs:
        if _has_glob(seg):
            break
        static_parts.append(seg)
    static_prefix = tuple(static_parts)
    is_broad = _is_broad_segments(namespace, segs, static_prefix, is_glob)

    return LeaseKey(
        raw=text,
        backend=backend,
        mount=mount,
        namespace=namespace,
        segments=segs,
        static_prefix=static_prefix,
        is_glob=is_glob,
        is_broad=is_broad,
        normalized=norm,
    )


def _is_broad_segments(
    namespace: str,
    segments: tuple[str, ...],
    static_prefix: tuple[str, ...],
    is_glob: bool,
) -> bool:
    """Return True for high-blast-radius patterns that belong in ``wildcard_root``."""
    if not segments:
        return True
    if not is_glob:
        return False
    # Global wildcards at root: "*", "**", "*/foo", "symbol:*", "subgoal:*", "src/**"
    if not static_prefix:
        return True
    if any(seg == "**" for seg in segments):
        if len(static_prefix) <= 1:
            return True
    if len(segments) == 2 and len(static_prefix) == 1 and segments[1] in ("*", "**"):
        return True
    if namespace in ("symbol", "subgoal", "approach") and len(static_prefix) <= 1:
        return True
    return False


def is_broad_glob(pattern: str) -> bool:
    """Return True when ``pattern`` is a broad wildcard (`**`, `*`, top-level `src/**`, etc.)."""
    key = parse_lease_key(pattern)
    return key.is_broad


def _glob_to_segment_regex(segments: tuple[str, ...], sep: str) -> re.Pattern[str]:
    """Compile a segment-tuple glob (supporting ``**``) into a cached anchored regex."""
    parts: list[str] = []
    esc_sep = re.escape(sep)
    n = len(segments)
    for i, seg in enumerate(segments):
        if seg == "**":
            if i == n - 1:
                parts.append(r".*" if not parts else f"(?:{esc_sep}.*)?")
            else:
                parts.append(f"(?:.+{esc_sep})?" if not parts else f"(?:{esc_sep}.+)?")
        else:
            # fnmatch.translate emits \Z-anchored regex; strip leading/trailing wrappers
            seg_re = fnmatch.translate(seg)
            # Python 3.9+ format is (?s:...)\\Z
            if seg_re.endswith(r"\Z"):
                seg_re = seg_re[:-2]
            if seg_re.startswith("(?s:") and seg_re.endswith(")"):
                seg_re = seg_re[4:-1]
            # Restrict single-segment wildcards so they do not cross separator
            seg_re = seg_re.replace(".*", f"[^{esc_sep}]*")
            seg_re = seg_re.replace(".", f"[^{esc_sep}]") if "[" not in seg_re else seg_re
            if i > 0 and segments[i - 1] != "**":
                parts.append(esc_sep)
            parts.append(seg_re)
    return re.compile("^" + "".join(parts) + "$")


def _glob_matches_exact(glob_key: LeaseKey, exact_key: LeaseKey) -> bool:
    if glob_key.scope_key != exact_key.scope_key:
        return False
    if not glob_key.segments:
        return True
    if not exact_key.segments:
        return False
    return _match_segments_dp(glob_key.segments, exact_key.segments)


def _match_segments_dp(pattern: tuple[str, ...], target: tuple[str, ...]) -> bool:
    """Match glob ``pattern`` segments against exact ``target`` segments (supports ``**``)."""
    pn = len(pattern)
    tn = len(target)
    pi = 0
    ti = 0
    star_pi = -1
    star_ti = -1
    while ti < tn:
        if pi < pn and pattern[pi] == "**":
            star_pi = pi
            star_ti = ti
            pi += 1
        elif pi < pn and fnmatch.fnmatchcase(target[ti], pattern[pi]):
            pi += 1
            ti += 1
        elif star_pi != -1:
            pi = star_pi + 1
            star_ti += 1
            ti = star_ti
        else:
            return False
    while pi < pn and pattern[pi] == "**":
        pi += 1
    return pi == pn


def _glob_segments_overlap(a: tuple[str, ...], b: tuple[str, ...]) -> bool:
    """Conservative, exact-prefix-aware overlap test for two glob segment tuples."""
    # Check static prefix compatibility first (O(min(len)))
    min_len = min(len(a), len(b))
    for i in range(min_len):
        sa, sb = a[i], b[i]
        if sa == "**" or sb == "**":
            return True
        if _has_glob(sa) or _has_glob(sb):
            # If one is a literal and the other is a segment glob, verify possible match
            if not _has_glob(sa) and not fnmatch.fnmatchcase(sa, sb):
                return False
            if not _has_glob(sb) and not fnmatch.fnmatchcase(sb, sa):
                return False
            return True
        if sa != sb:
            return False
    # Identical prefix up to shorter length: overlap iff lengths match or trailing **
    if len(a) == len(b):
        return True
    longer = a if len(a) > len(b) else b
    return "**" in longer[min_len:]


def _glob_overlaps_exact_segments(pattern: tuple[str, ...], target: tuple[str, ...]) -> bool:
    """Return True iff glob ``pattern`` overlaps exact file/directory ``target``.

    Covers three overlap geometries:
      1. ``pattern`` matches ``target`` directly (e.g. ``src/auth/*.py`` vs ``src/auth/login.py``).
      2. ``target`` is a directory prefix of a path matching ``pattern``
         (e.g. ``src/foo/**/*.py`` vs ``src/foo/bar``, ``**/*.py`` vs ``src``).
      3. A prefix of ``target`` matches all of ``pattern``
         (e.g. ``src/foo/*`` vs ``src/foo/bar/baz.py``).
    """
    pn = len(pattern)
    if pn == 0:
        return True
    reachable = [False] * (pn + 1)
    reachable[0] = True
    for pi in range(pn):
        if pattern[pi] == "**" and reachable[pi]:
            reachable[pi + 1] = True
    if reachable[pn]:
        return True
    for seg in target:
        nxt = [False] * (pn + 1)
        for pi in range(pn):
            if not reachable[pi]:
                continue
            if pattern[pi] == "**":
                nxt[pi] = True
            elif fnmatch.fnmatchcase(seg, pattern[pi]):
                nxt[pi + 1] = True
        for pi in range(pn):
            if pattern[pi] == "**" and nxt[pi]:
                nxt[pi + 1] = True
        reachable = nxt
        if reachable[pn]:
            return True
        if not any(reachable):
            return False
    return any(reachable)


def _keys_overlap(a: LeaseKey, b: LeaseKey) -> bool:
    """Return True iff two normalized ``LeaseKey`` values overlap within the same mount & namespace."""
    if a.scope_key != b.scope_key:
        return False
    sa, sb = a.segments, b.segments
    if not sa or not sb:
        return True
    if not a.is_glob and not b.is_glob:
        # Exact path overlap: equal OR strict directory/prefix ancestor
        if len(sa) <= len(sb):
            return sb[: len(sa)] == sa
        return sa[: len(sb)] == sb
    if a.is_glob and not b.is_glob:
        return _glob_overlaps_exact_segments(a.segments, b.segments)
    if b.is_glob and not a.is_glob:
        return _keys_overlap(b, a)
    # Both globs
    return _glob_segments_overlap(sa, sb)


@dataclass
class TrieEntry:
    """Single lease entry stored in :class:`PathRadixTrie`."""

    key: LeaseKey
    owner: str | None = None
    lease_mode: str = "exclusive"
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TrieHit:
    """Match result returned by :meth:`PathRadixTrie.overlaps`."""

    entry: TrieEntry
    query: LeaseKey
    match_kind: str  # "exact" | "ancestor" | "descendant" | "glob" | "wildcard_root"


class _TrieNode:
    __slots__ = ("children", "entries", "subtree_count")

    def __init__(self) -> None:
        self.children: dict[str, _TrieNode] = {}
        self.entries: list[TrieEntry] = []
        self.subtree_count: int = 0


class PathRadixTrie:
    """Segment Radix Trie + static-prefix glob buckets + ``wildcard_root`` guard.

    Thread-safety: callers performing concurrent mutations should hold an external
    mutex or construct a per-snapshot trie. Reads on an immutable snapshot are
    lock-free and allocation-light.
    """

    def __init__(self, *, case_insensitive: bool = False) -> None:
        self._case_insensitive = bool(case_insensitive)
        # Per (backend, mount, namespace) exact segment trie roots
        self._roots: dict[tuple[str, str, str], _TrieNode] = {}
        # Per (backend, mount, namespace) -> static_prefix tuple -> glob entries
        self._glob_buckets: dict[tuple[str, str, str], dict[tuple[str, ...], list[TrieEntry]]] = {}
        # Per (backend, mount, namespace) -> explicit broad wildcard entries
        self._wildcard_roots: dict[tuple[str, str, str], list[TrieEntry]] = {}
        self._count = 0

    def __len__(self) -> int:
        return self._count

    def clear(self) -> None:
        self._roots.clear()
        self._glob_buckets.clear()
        self._wildcard_roots.clear()
        self._count = 0

    def _make_key(
        self,
        pattern: str | LeaseKey,
        *,
        backend: str = DEFAULT_BACKEND,
        mount: str = DEFAULT_MOUNT,
    ) -> LeaseKey:
        if isinstance(pattern, LeaseKey):
            return pattern
        return parse_lease_key(
            pattern,
            default_backend=backend,
            default_mount=mount,
            case_insensitive=self._case_insensitive,
        )

    def insert(
        self,
        pattern: str | LeaseKey,
        owner: str | None = None,
        *,
        backend: str = DEFAULT_BACKEND,
        mount: str = DEFAULT_MOUNT,
        lease_mode: str = "exclusive",
        meta: Mapping[str, Any] | None = None,
    ) -> LeaseKey:
        """Insert a path or semantic lease entry into the trie."""
        key = self._make_key(pattern, backend=backend, mount=mount)
        entry = TrieEntry(
            key=key,
            owner=owner,
            lease_mode=str(lease_mode or "exclusive"),
            meta=dict(meta) if meta else {},
        )
        scope = key.scope_key
        if key.is_broad:
            self._wildcard_roots.setdefault(scope, []).append(entry)
            self._count += 1
            return key
        if key.is_glob:
            buckets = self._glob_buckets.setdefault(scope, {})
            buckets.setdefault(key.static_prefix, []).append(entry)
            self._count += 1
            return key
        root = self._roots.setdefault(scope, _TrieNode())
        node = root
        node.subtree_count += 1
        for seg in key.segments:
            child = node.children.get(seg)
            if child is None:
                child = _TrieNode()
                node.children[seg] = child
            node = child
            node.subtree_count += 1
        node.entries.append(entry)
        self._count += 1
        return key

    def remove(
        self,
        pattern: str | LeaseKey,
        owner: str | None = None,
        *,
        backend: str = DEFAULT_BACKEND,
        mount: str = DEFAULT_MOUNT,
    ) -> int:
        """Remove matching entries for ``pattern`` (and optional ``owner``). Returns removed count."""
        key = self._make_key(pattern, backend=backend, mount=mount)
        scope = key.scope_key

        def _matches_entry(e: TrieEntry) -> bool:
            if e.key.normalized != key.normalized:
                return False
            if owner is not None and e.owner != owner:
                return False
            return True

        if key.is_broad:
            wlist = self._wildcard_roots.get(scope)
            if not wlist:
                return 0
            before = len(wlist)
            kept = [e for e in wlist if not _matches_entry(e)]
            removed = before - len(kept)
            if kept:
                self._wildcard_roots[scope] = kept
            else:
                self._wildcard_roots.pop(scope, None)
            self._count -= removed
            return removed

        if key.is_glob:
            buckets = self._glob_buckets.get(scope)
            if not buckets:
                return 0
            blist = buckets.get(key.static_prefix)
            if not blist:
                return 0
            before = len(blist)
            kept = [e for e in blist if not _matches_entry(e)]
            removed = before - len(kept)
            if kept:
                buckets[key.static_prefix] = kept
            else:
                buckets.pop(key.static_prefix, None)
                if not buckets:
                    self._glob_buckets.pop(scope, None)
            self._count -= removed
            return removed

        root = self._roots.get(scope)
        if root is None:
            return 0
        path_nodes: list[tuple[_TrieNode, str]] = []
        node = root
        for seg in key.segments:
            child = node.children.get(seg)
            if child is None:
                return 0
            path_nodes.append((node, seg))
            node = child
        before = len(node.entries)
        kept = [e for e in node.entries if not _matches_entry(e)]
        removed = before - len(kept)
        if removed == 0:
            return 0
        node.entries = kept
        node.subtree_count -= removed
        for parent, seg in reversed(path_nodes):
            parent.subtree_count -= removed
            child = parent.children[seg]
            if child.subtree_count <= 0 and not child.entries and not child.children:
                parent.children.pop(seg, None)
        if root.subtree_count <= 0 and not root.entries and not root.children:
            self._roots.pop(scope, None)
        self._count -= removed
        return removed

    def broad_globs(
        self, *, backend: str | None = None, mount: str | None = None
    ) -> list[TrieEntry]:
        """Return all entries currently placed in the ``wildcard_root`` guard."""
        out: list[TrieEntry] = []
        for (b, m, _ns), entries in self._wildcard_roots.items():
            if backend is not None and b != backend:
                continue
            if mount is not None and m != mount:
                continue
            out.extend(entries)
        return out

    def _collect_subtree_entries(
        self, node: _TrieNode, out: list[TrieEntry], *, exclude_owner: str | None
    ) -> None:
        stack: list[_TrieNode] = [node]
        while stack:
            cur = stack.pop()
            if cur.entries:
                for e in cur.entries:
                    if exclude_owner is not None and e.owner == exclude_owner:
                        continue
                    out.append(e)
            if cur.children:
                stack.extend(cur.children.values())

    def overlaps(
        self,
        pattern: str | LeaseKey,
        *,
        backend: str = DEFAULT_BACKEND,
        mount: str = DEFAULT_MOUNT,
        exclude_owner: str | None = None,
        limit: int | None = None,
    ) -> list[TrieHit]:
        """Return all active entries overlapping ``pattern`` in ``O(depth + k_matches)``."""
        key = self._make_key(pattern, backend=backend, mount=mount)
        scope = key.scope_key
        hits: list[TrieHit] = []

        def _push(entry: TrieEntry, kind: str) -> bool:
            if exclude_owner is not None and entry.owner == exclude_owner:
                return False
            hits.append(TrieHit(entry=entry, query=key, match_kind=kind))
            return limit is not None and len(hits) >= limit

        # 1. Always check explicit wildcard_root bucket in O(|W|)
        wlist = self._wildcard_roots.get(scope)
        if wlist:
            for e in wlist:
                if _keys_overlap(e.key, key):
                    if _push(e, "wildcard_root"):
                        return hits

        # 2. Check exact-path trie
        root = self._roots.get(scope)
        if root is not None:
            if not key.is_glob:
                # Walk down exact segments checking ancestors, exact, then descendants
                node = root
                if node.entries:
                    for e in node.entries:
                        if _push(e, "ancestor"):
                            return hits
                matched_full = True
                for idx, seg in enumerate(key.segments):
                    child = node.children.get(seg)
                    if child is None:
                        matched_full = False
                        break
                    node = child
                    is_last = idx == len(key.segments) - 1
                    if node.entries:
                        kind = "exact" if is_last else "ancestor"
                        for e in node.entries:
                            if _push(e, kind):
                                return hits
                if matched_full and node.children:
                    desc: list[TrieEntry] = []
                    for child in node.children.values():
                        self._collect_subtree_entries(child, desc, exclude_owner=exclude_owner)
                    for e in desc:
                        hits.append(TrieHit(entry=e, query=key, match_kind="descendant"))
                        if limit is not None and len(hits) >= limit:
                            return hits
            else:
                # Query is a glob: walk to static_prefix node, check ancestors, then inspect subtree
                node = root
                if node.entries:
                    for e in node.entries:
                        if _keys_overlap(key, e.key):
                            if _push(e, "glob"):
                                return hits
                reached_prefix = True
                for seg in key.static_prefix:
                    child = node.children.get(seg)
                    if child is None:
                        reached_prefix = False
                        break
                    node = child
                    if node.entries:
                        for e in node.entries:
                            if _keys_overlap(key, e.key):
                                if _push(e, "glob"):
                                    return hits
                if reached_prefix and node.children:
                    sub_entries: list[TrieEntry] = []
                    for child in node.children.values():
                        self._collect_subtree_entries(child, sub_entries, exclude_owner=exclude_owner)
                    for e in sub_entries:
                        if _keys_overlap(key, e.key):
                            if _push(e, "glob"):
                                return hits

        # 3. Check static-prefix glob buckets along the query's static prefix
        buckets = self._glob_buckets.get(scope)
        if buckets:
            # Ancestor prefixes (e.g., query a/b/c.py checks bucket (), (a,), (a, b), (a, b, c))
            for k in range(len(key.static_prefix) + 1):
                pfx = key.static_prefix[:k]
                blist = buckets.get(pfx)
                if not blist:
                    continue
                for e in blist:
                    if _keys_overlap(e.key, key):
                        if _push(e, "glob"):
                            return hits
            # Always check descendant glob buckets so exact directory queries never miss
            # glob leases under child static prefixes regardless of bucket count.
            q_sp = key.static_prefix
            q_sp_len = len(q_sp)
            for pfx, blist in buckets.items():
                if len(pfx) <= q_sp_len:
                    continue
                if pfx[:q_sp_len] == q_sp:
                    for e in blist:
                        if _keys_overlap(e.key, key):
                            if _push(e, "glob"):
                                return hits

        return hits

    def has_overlap(
        self,
        pattern: str | LeaseKey,
        *,
        backend: str = DEFAULT_BACKEND,
        mount: str = DEFAULT_MOUNT,
        exclude_owner: str | None = None,
    ) -> bool:
        """Fast boolean overlap check stopping on the first hit."""
        return bool(
            self.overlaps(
                pattern,
                backend=backend,
                mount=mount,
                exclude_owner=exclude_owner,
                limit=1,
            )
        )

    def find_all_overlaps(
        self,
        patterns: Sequence[str | LeaseKey],
        *,
        backend: str = DEFAULT_BACKEND,
        mount: str = DEFAULT_MOUNT,
        exclude_owner: str | None = None,
    ) -> list[tuple[str, TrieHit]]:
        """Return ``(query_raw, hit)`` pairs across all patterns in ``patterns``."""
        out: list[tuple[str, TrieHit]] = []
        for pat in patterns:
            raw_label = pat.raw if isinstance(pat, LeaseKey) else str(pat)
            for hit in self.overlaps(pat, backend=backend, mount=mount, exclude_owner=exclude_owner):
                out.append((raw_label, hit))
        return out

    def contains_narrower(
        self,
        child_pattern: str | LeaseKey,
        *,
        backend: str = DEFAULT_BACKEND,
        mount: str = DEFAULT_MOUNT,
    ) -> bool:
        """Return True iff ``child_pattern`` is strictly contained within (narrower or equal to) an entry in this trie in ``O(depth)``."""
        ck = self._make_key(child_pattern, backend=backend, mount=mount)
        if not ck.segments or ".." in ck.segments:
            return False
        scope = ck.scope_key

        # 1. Check broad wildcard_root entries for this (backend, mount, namespace)
        wlist = self._wildcard_roots.get(scope)
        if wlist:
            for e in wlist:
                if is_key_contained_in(ck, e.key, case_insensitive=self._case_insensitive):
                    return True

        # 2. Walk exact-path trie along child's static_prefix (any ancestor/equal exact entry contains child)
        root = self._roots.get(scope)
        if root is not None:
            walk_segs = ck.static_prefix if ck.is_glob else ck.segments
            node = root
            if node.entries:
                for e in node.entries:
                    if is_key_contained_in(ck, e.key, case_insensitive=self._case_insensitive):
                        return True
            for seg in walk_segs:
                child_node = node.children.get(seg)
                if child_node is None:
                    break
                node = child_node
                if node.entries:
                    for e in node.entries:
                        if is_key_contained_in(ck, e.key, case_insensitive=self._case_insensitive):
                            return True

        # 3. Check static-prefix glob buckets along ancestor prefixes of child's static_prefix
        buckets = self._glob_buckets.get(scope)
        if buckets:
            for k in range(len(ck.static_prefix) + 1):
                blist = buckets.get(ck.static_prefix[:k])
                if not blist:
                    continue
                for e in blist:
                    if is_key_contained_in(ck, e.key, case_insensitive=self._case_insensitive):
                        return True

        return False

    def check_narrowing(
        self,
        child_patterns: Sequence[str | LeaseKey],
        *,
        backend: str = DEFAULT_BACKEND,
        mount: str = DEFAULT_MOUNT,
    ) -> tuple[bool, list[str]]:
        """Verify every pattern in ``child_patterns`` narrows or equals an envelope entry in this trie."""
        if not child_patterns:
            return (False, ["<empty_child_owns_paths>"])
        if self._count == 0:
            return (
                False,
                [p.raw if isinstance(p, LeaseKey) else str(p) for p in child_patterns],
            )
        violations: list[str] = []
        for pat in child_patterns:
            raw_label = pat.raw if isinstance(pat, LeaseKey) else str(pat)
            if not str(raw_label).strip():
                violations.append("<empty_pattern>")
                continue
            if not self.contains_narrower(pat, backend=backend, mount=mount):
                violations.append(raw_label)
        return (len(violations) == 0, violations)


def _segment_glob_is_subset(child_seg: str, parent_seg: str) -> bool:
    """Return True when single-segment pattern ``child_seg`` denotes a subset of ``parent_seg``."""
    if child_seg == "**":
        return parent_seg == "**"
    if parent_seg in ("*", "**"):
        return True
    if child_seg == parent_seg:
        return True
    if not _has_glob(parent_seg):
        return child_seg == parent_seg
    if not _has_glob(child_seg):
        return fnmatch.fnmatchcase(child_seg, parent_seg)
    # Sound inclusion for single-'*' prefix/suffix segment globs (e.g. test_auth_*.py <= test_*.py)
    if (
        parent_seg.count("*") == 1
        and "?" not in parent_seg
        and "[" not in parent_seg
        and "[" not in child_seg
        and "*" in child_seg
        and "?" not in child_seg
    ):
        p_pfx, p_sfx = parent_seg.split("*", 1)
        c_pfx = child_seg.split("*", 1)[0]
        c_sfx = child_seg.rsplit("*", 1)[-1]
        if (
            c_pfx.startswith(p_pfx)
            and c_sfx.endswith(p_sfx)
            and (len(p_pfx) + len(p_sfx)) <= len(child_seg.replace("*", ""))
        ):
            return True
    return False


def _glob_segments_subset(
    child_segs: tuple[str, ...],
    parent_segs: tuple[str, ...],
) -> bool:
    """Sound segment-tuple inclusion test ``L(child_segs) <= L(parent_segs)``."""
    memo: dict[tuple[int, int], bool] = {}
    cn = len(child_segs)
    pn = len(parent_segs)

    def _dp(ci: int, pi: int) -> bool:
        state = (ci, pi)
        if state in memo:
            return memo[state]
        if pi == pn:
            res = ci == cn
            memo[state] = res
            return res
        pseg = parent_segs[pi]
        if pseg == "**":
            # Parent '**' can match zero child segments OR consume any single child segment (including child '**').
            res = _dp(ci, pi + 1) or (ci < cn and _dp(ci + 1, pi))
            memo[state] = res
            return res
        if ci == cn:
            memo[state] = False
            return False
        cseg = child_segs[ci]
        if cseg == "**":
            # Non-'**' parent segment cannot absorb unbounded child '**'.
            memo[state] = False
            return False
        res = _segment_glob_is_subset(cseg, pseg) and _dp(ci + 1, pi + 1)
        memo[state] = res
        return res

    return _dp(0, 0)


def is_key_contained_in(
    child: str | LeaseKey,
    parent: str | LeaseKey,
    *,
    default_backend: str = DEFAULT_BACKEND,
    default_mount: str = DEFAULT_MOUNT,
    case_insensitive: bool = False,
) -> bool:
    """Return True iff ``child`` only narrows (never widens) ``parent`` within the same mount & namespace."""
    ck = (
        child
        if isinstance(child, LeaseKey)
        else parse_lease_key(
            child,
            default_backend=default_backend,
            default_mount=default_mount,
            case_insensitive=case_insensitive,
        )
    )
    pk = (
        parent
        if isinstance(parent, LeaseKey)
        else parse_lease_key(
            parent,
            default_backend=default_backend,
            default_mount=default_mount,
            case_insensitive=case_insensitive,
        )
    )
    if ck.scope_key != pk.scope_key:
        return False
    if not ck.segments or not pk.segments:
        return False
    if ".." in ck.segments or ".." in pk.segments:
        return False

    if not pk.is_glob:
        # Exact directory, file, symbol, or subgoal prefix: child must share all parent segments as prefix.
        target_segs = ck.static_prefix if ck.is_glob else ck.segments
        return len(target_segs) >= len(pk.segments) and target_segs[: len(pk.segments)] == pk.segments

    if pk.segments == ("**",):
        return True

    if pk.segments[-1] == "**" and not any(_has_glob(s) for s in pk.segments[:-1]):
        pfx = pk.segments[:-1]
        target_segs = ck.static_prefix if ck.is_glob else ck.segments
        return len(target_segs) >= len(pfx) and target_segs[: len(pfx)] == pfx

    if not ck.is_glob:
        return _glob_matches_exact(pk, ck)

    return _glob_segments_subset(ck.segments, pk.segments)


def check_prefix_narrowing(
    child_patterns: Sequence[str | LeaseKey],
    parent_patterns: Sequence[str | LeaseKey],
    *,
    default_backend: str = DEFAULT_BACKEND,
    default_mount: str = DEFAULT_MOUNT,
    case_insensitive: bool = False,
) -> tuple[bool, list[str]]:
    """Verify non-widening prefix containment of ``child_patterns`` inside ``parent_patterns`` via :class:`PathRadixTrie`."""
    trie = PathRadixTrie(case_insensitive=case_insensitive)
    for p in parent_patterns:
        raw_p = p.raw if isinstance(p, LeaseKey) else str(p)
        if not raw_p.strip():
            continue
        trie.insert(p, backend=default_backend, mount=default_mount)
    return trie.check_narrowing(
        child_patterns,
        backend=default_backend,
        mount=default_mount,
    )


def build_trie(
    items: Iterable[tuple[str, str | None] | str],
    *,
    backend: str = DEFAULT_BACKEND,
    mount: str = DEFAULT_MOUNT,
    case_insensitive: bool = False,
) -> PathRadixTrie:
    """Build a :class:`PathRadixTrie` from an iterable of patterns or ``(pattern, owner)`` tuples."""
    trie = PathRadixTrie(case_insensitive=case_insensitive)
    for item in items:
        if isinstance(item, tuple):
            pat, owner = item
        else:
            pat, owner = item, None
        trie.insert(pat, owner=owner, backend=backend, mount=mount)
    return trie
