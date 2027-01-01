"""Database-free federated CNS queries, lexical source inventory, and provenance coverage.
Scientific claims and legacy documents remain owned by their source repository.
"""
from __future__ import annotations

import argparse
import collections
from collections.abc import Mapping
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import time
from typing import Any
from zoneinfo import ZoneInfo

try:
    import claim_store as cs
except ImportError:  # pragma: no cover - package-relative fallback
    from . import claim_store as cs  # type: ignore[no-redef]

try:
    import cns_board
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_board  # type: ignore[no-redef]

try:
    import cns_config
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_config  # type: ignore[no-redef]

try:
    import cns_mcp
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_mcp  # type: ignore[no-redef]

try:
    import cns_privacy
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_privacy  # type: ignore[no-redef]

try:
    import cns_tree_index as _cns_tree_index
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_tree_index as _cns_tree_index  # type: ignore[no-redef]

try:
    import cns_review
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_review  # type: ignore[no-redef]

try:
    import cns_security
except ImportError:  # pragma: no cover - package-relative fallback
    from . import cns_security  # type: ignore[no-redef]

try:
    import epic as epic_mod
except ImportError:  # pragma: no cover - package-relative fallback
    from . import epic as epic_mod  # type: ignore[no-redef]

VERSION = "1.0.0"
_ET_TZ = ZoneInfo("America/New_York")
_OUTPUT_DONE_STATUSES = frozenset({"done", "complete", "shipped"})
_OUTPUT_CARD_KINDS = frozenset({"claim", "ledger"})
_EXCLUDED_CARD_STATUSES = frozenset({"dropped", "rejected", "archived", "trashed"})
_EXCLUDED_DECISION_STATUSES = frozenset({
    "dropped",
    "rejected",
    "superseded",
    "failed",
    "deprecated",
    "withdrawn",
    "archived",
    "trashed",
})
_STALE_FLAG_TOKENS = frozenset({"SOURCE_CHANGED", "SOURCE_MISSING", "NEEDS_REVIEW"})
_PRIVATE_VISIBILITIES = frozenset({"private", "local_private", "repo_private", "tracked"})
_SEVERITY_RANK = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
_TIER_DONE_DECISION_UNLINKED = 0
_TIER_STALE_BINDING = 1
_TIER_OPEN_CLAIM = 2
_TIER_LABELS = {
    _TIER_DONE_DECISION_UNLINKED: "done_or_decision_unlinked",
    _TIER_STALE_BINDING: "stale_binding",
    _TIER_OPEN_CLAIM: "open_claim",
}
_EMPTY_VALUES = frozenset({"", "none", "null", "n/a", "na", "-", "[]", "{}"})
_COVERAGE_SKIP_DIRS = (
    frozenset(_cns_tree_index.COMMON_SCAN_SKIP_DIRS)
    | frozenset(cns_board._SCAN_SKIP_DIRS)
    | {"examples", "_cns", "_eos"}
)
_EPIC_DIR_RE = re.compile(r"^EPIC_\d+(?:_|$)", re.IGNORECASE)
def hashfile(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()
def dump(p,d):
    p=Path(p);p.parent.mkdir(parents=True,exist_ok=True);tmp=p.with_name(p.name+'.pending')
    with tmp.open('w') as f:json.dump(d,f,ensure_ascii=False,indent=2);f.write('\n');f.flush();os.fsync(f.fileno())
    os.replace(tmp,p)
def inventory(root,out,include):
    root=Path(root).resolve();out=Path(out);out.mkdir(parents=True,exist_ok=True)
    rows=[];links=[];errors=[];start=time.monotonic();suffixes={'.tex','.md','.lean','.py','.bib','.mdc'}
    skip = frozenset(_cns_tree_index.COMMON_SCAN_SKIP_DIRS) | frozenset({
        '_private','_build','generated','generations',
        '.cns-local','.cns-board','.cns-chat','.cns-site',
        '.eos-local','.eos-board','.eos-chat','.eos-site','.private-provenance',
    })
    for name in include:
        source=root/name
        if source.is_symlink():errors.append({'path':name,'reason':'external/symlink root excluded; requires explicit audited source registration'});continue
        if not source.exists():errors.append({'path':name,'reason':'missing configured root'});continue
        walk = [(str(source.parent),[],[source.name])] if source.is_file() else os.walk(source,followlinks=False)
        for base,dirs,files in walk:
            dirs[:]=sorted(d for d in dirs if d not in skip and not (Path(base)/d).is_symlink())
            for f in sorted(files):
                p=Path(base)/f
                if p.suffix not in suffixes or p.is_symlink():continue
                rel=str(p.relative_to(root));before=p.stat();sha=hashfile(p)
                row={'id':'file/'+rel,'path':rel,'sha256':sha,'bytes':before.st_size,'kind':'file','coverage':'indexed-not-audited'}
                rows.append(row)
                if before.st_size>2*1024**2:
                    errors.append({'path':rel,'reason':'large file indexed but lexical extraction skipped'});continue
                text=p.read_text(errors='replace')
                if p.suffix=='.lean':
                    # Lexical inventory only; no inference about kernel verification.
                    for m in re.finditer(r'(?m)^\s*(?:private\s+|protected\s+|noncomputable\s+)*(theorem|lemma|def|axiom|structure|class|inductive)\s+([^\s:(\[{]+)',text):
                        rows.append({'id':'decl/'+rel+':'+str(text.count('\n',0,m.start())+1),'kind':'declaration','name':m[2],'declaration_kind':m[1],'path':rel,'line':text.count('\n',0,m.start())+1,'source_sha256':sha,'coverage':'lexical-not-kernel-checked'})
                    for m in re.finditer(r'(?m)^\s*import\s+([^\n]+)',text):links.append({'from':'file/'+rel,'rel':'lexical_import','target_text':m[1].strip(),'resolved':False})
                if p.suffix=='.tex':
                    for m in re.finditer(r'\\(cite\w*|ref|eqref|label)\s*(?:\[[^\]]*\]\s*)?\{([^}]+)\}',text):
                        links.append({'from':'file/'+rel,'rel':'lexical_'+m[1],'target_text':m[2],'resolved':False})
                after=p.stat()
                if (before.st_mtime_ns,before.st_size)!=(after.st_mtime_ns,after.st_size) or hashfile(p)!=sha:raise ValueError('source changed during inventory: '+rel)
            if time.monotonic()-start>180:raise TimeoutError('inventory deadline')
    # Fixed-size generated shards, never editable authorities; manifest chooses active set.
    generation='inventory-'+str(time.time_ns());folder=out/generation;folder.mkdir()
    files=[]
    for label,data in [('nodes',rows),('edges',links)]:
        for k in range(0,len(data),1000):
            p=folder/f'{label}-{k//1000:05}.jsonl';p.write_text(''.join(json.dumps(x,ensure_ascii=False)+'\n' for x in data[k:k+1000]));files.append({'path':str(p.relative_to(out)),'sha256':hashfile(p)})
    manifest={'schema':1,'core':VERSION,'root':str(root),'include':include,'nodes':len(rows),'files_count':sum(r['kind']=='file' for r in rows),'declarations':sum(r['kind']=='declaration' for r in rows),'edges':len(links),'coverage':'lexical inventory only; no scientific or kernel audit','exclusions':errors,'shards':files}
    dump(out/'CURRENT.json',manifest);return manifest

def load(config):
    config=Path(config);d=cs.parse(config.read_text());records={};edges=[];problems=[];legacy_count=0;source_cache={};section_cache={};file_cache={}
    for repo in d['repositories']:
        root=Path(repo['root']);name=repo['id'];ep=root/repo['epic']
        if not root.is_dir():problems.append({'repo':name,'status':'UNAVAILABLE'});continue
        if repo.get('claims'):
            reg=cs.read_registry(ep)
            for c in reg['claims']:
                cid=name+'/claim/'+c['id'];binding=[]
                for ref in c['refs']:
                    try:
                        path=cs.safe(ep,ref['path']);key=(str(path),ref['heading'])
                        if key not in section_cache:
                            if str(path) not in source_cache:source_cache[str(path)]=path.read_bytes().decode()
                            section_cache[key]=cs.sha(cs.section(source_cache[str(path)],ref['heading']).encode())
                        if section_cache[key]!=ref['sha256']:binding.append('stale: '+ref['path']+' / '+ref['heading'])
                    except (OSError,ValueError,KeyError) as ex:binding.append(str(ex))
                r={'id':cid,'kind':'claim','owner_repo':name,'title':c['title'],'verdict':c['verdict'],'resolution':c['resolution'],'summary':c['summary'],'reuse':c['reuse'],'remaining':c['remaining'],'papers':c['papers'],'owners':c['owners'],'refs':c['refs'],'source':str(ep),'fingerprint':cs.sha(cs.yaml.safe_dump(c,sort_keys=True).encode())}
                r['historical_verdict']=r['verdict'];r['binding_status']='NEEDS_REVIEW' if binding else 'CURRENT';r['binding_problems']=binding
                if binding:r['verdict']=None;problems.append({'id':cid,'status':'NEEDS_REVIEW','reasons':binding})
                records[cid]=r
                for target in c['depends_on']:edges.append({'from':cid,'to':name+'/claim/'+target,'rel':'legacy_review_context'});legacy_count+=1
        index=repo.get('inventory')
        if index:
            base=root/index
            try:manifest=json.loads((base/'CURRENT.json').read_text())
            except OSError:problems.append({'repo':name,'status':'INVENTORY_MISSING'});continue
            for shard in manifest['shards']:
                p=cs.safe(base,shard['path'])
                if hashfile(p)!=shard['sha256']:raise ValueError('inventory shard corrupt')
                if '/nodes-' not in shard['path']:
                    for line in p.read_text().splitlines():
                        item=json.loads(line);target=name+'/unresolved/'+cs.sha(item['target_text'].encode())[:24]
                        records.setdefault(target,{'id':target,'kind':'unresolved_reference','owner_repo':name,'text':item['target_text'],'coverage':'lexical-unresolved'})
                        edges.append({'from':name+'/'+item['from'],'to':target,'rel':item['rel'],'resolved':False})
                    continue
                for line in p.read_text().splitlines():
                    item=json.loads(line);cid=name+'/'+item['id']
                    source=cs.safe(root,item['path'])
                    if str(source) not in file_cache:
                        file_cache[str(source)]=hashfile(source) if source.is_file() else None
                    current=file_cache[str(source)];expected=item.get('sha256',item.get('source_sha256'))
                    item['index_status']='CURRENT_INDEX' if current==expected else 'SOURCE_CHANGED' if current else 'SOURCE_MISSING'
                    if item['kind']=='file' and current!=expected:problems.append({'id':cid,'status':item['index_status']})
                    item['actual_source_sha256']=current
                    records[cid]={**item,'id':cid,'owner_repo':name,'source_root':str(root),'fingerprint':current}
        work_dir = cns_config.resolve_epic_subdir(ep, 'work')
        for card in sorted(work_dir.glob('*.md')):
            meta=cs.front(card.read_bytes());cid=name+'/card/'+meta['id']
            records[cid]={'id':cid,'kind':'card','owner_repo':name,'title':meta.get('title'),'status':meta.get('status'),'source':str(card),'fingerprint':hashfile(card)}
    for relfile in d.get('relation_files',[]):
        p=(config.parent/relfile).resolve()
        relations=cs.parse(p.read_text())
        edges.extend(relations.get('edges',[]))
    notices=[]
    for x in edges:
        if x['from'] not in records or x['to'] not in records:notices.append({'edge':x,'status':'MISSING_SOURCE'});continue
        if x['rel']=='legacy_review_context':continue
        if records[x['to']].get('binding_status')=='NEEDS_REVIEW' or records[x['to']].get('index_status') in {'SOURCE_CHANGED','SOURCE_MISSING'}:notices.append({'edge':x,'status':'SOURCE_REVIEW_REQUIRED'})
        if x.get('observed') and x['observed']!=records[x['to']]['fingerprint']:notices.append({'edge':x,'status':'CONTEXT_CHANGED' if x['rel']=='review_context' else 'REVIEW_REQUIRED'})
        if x['rel'] in {'mathematical_premise','physical_premise'} and x.get('accepted')!=records[x['to']]['fingerprint']:notices.append({'edge':x,'status':'REVIEW_REQUIRED'})
    return {'records':records,'edges':edges,'problems':problems,'notices':notices,'legacy_unversioned_review_context':legacy_count,'caution':'Context links are not proof implications; inventory is not an audit. No publication approval.'}

def impact(graph,roots):
    reverse=collections.defaultdict(list)
    for x in graph['edges']:reverse[x['to']].append(x['from'])
    seen=set(roots);q=collections.deque(roots)
    while q:
        for n in reverse[q.popleft()]:
            if n not in seen:seen.add(n);q.append(n)
    return sorted(seen)

def brief(g,query,offset=0,limit=10):
    matched=[r for r in g['records'].values() if query.casefold() in json.dumps(r,ensure_ascii=False).casefold()]
    matched.sort(key=lambda r:r['id']);rows=matched[offset:offset+limit]
    return {'caution':g['caution'],'matches':len(matched),'shown':len(rows),'offset':offset,'next_offset':offset+len(rows) if offset+len(rows)<len(matched) else None,'records':rows,'problem_count':len(g['problems']),'problems':g['problems'][:20],'problems_truncated':len(g['problems'])>20,'targeted_notices':[n for n in g['notices'] if any(n['edge']['from']==r['id'] for r in rows)],'legacy_context_notice':f"{g['legacy_unversioned_review_context']} preserved unversioned review links; no inferred logical dependency or blanket review failure."}

def _truthy(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    return str(val or "").strip().lower() in ("true", "yes", "1")


def _clean_nonempty(val: Any) -> str:
    s = str(val or "").strip().strip("*_`")
    return "" if s.lower() in _EMPTY_VALUES else s


def _norm_sha256_prefixed(raw: Any) -> str:
    s = str(raw or "").strip().lower()
    if s.startswith("sha256:"):
        return s
    if re.fullmatch(r"[0-9a-f]{64}", s):
        return f"sha256:{s}"
    return s


def _parse_output_epoch(raw: Any, *, fallback: float = 0.0) -> float:
    if raw is None:
        return fallback
    s = str(raw).strip().strip("*_`")
    if not s:
        return fallback
    tz_match = re.search(r"\s+(ET|EST|EDT|UTC)$", s, flags=re.IGNORECASE)
    tz_tag = tz_match.group(1).upper() if tz_match else ""
    s_norm = s[: tz_match.start()].strip() if tz_match else s
    if s_norm.endswith("Z"):
        s_norm = s_norm[:-1] + "+00:00"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s_norm):
        try:
            d = datetime.strptime(s_norm, "%Y-%m-%d")
            return datetime(d.year, d.month, d.day, 0, 0, 0, tzinfo=_ET_TZ).timestamp()
        except ValueError:
            return fallback
    for candidate in (s_norm, s_norm[:19], s_norm[:16]):
        if not candidate:
            continue
        try:
            dt = datetime.fromisoformat(candidate)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc if tz_tag == "UTC" else _ET_TZ)
            return dt.timestamp()
        except ValueError:
            pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            dt = datetime.strptime(s_norm[:19], fmt)
            dt = dt.replace(tzinfo=timezone.utc if tz_tag == "UTC" else _ET_TZ)
            return dt.timestamp()
        except ValueError:
            continue
    return fallback


def _is_safe_path_in_root(cand: Path | None, *, root: Path, real_root: Path) -> bool:
    if cand is None:
        return False
    try:
        cur = cand
        for _ in range(64):
            if os.path.islink(str(cur)) or cur.is_symlink():
                return False
            if cur == root:
                break
            parent = cur.parent
            if parent == cur:
                break
            cur = parent
        resolved = Path(os.path.realpath(str(cand)))
        return resolved == real_root or resolved.is_relative_to(real_root)
    except OSError:
        return False


def _rel_matches_private_prefix(rel_path: str, priv_rels: list[str], policy: dict[str, Any]) -> bool:
    norm = cns_board.normalize_owned_path(rel_path)
    if not norm:
        return False
    priv_storage = cns_board.normalize_owned_path(
        str(policy.get("private_storage_root") or cns_privacy.DEFAULT_PRIVATE_STORAGE_ROOT)
    )
    prefixes = [*priv_rels, priv_storage, ".cns-local/streams", ".cns-local/private", ".eos-local/streams", ".eos-local/private", "internal/founder-private"]
    for pref in prefixes:
        p = cns_board.normalize_owned_path(pref)
        if p and (norm == p or norm.startswith(p + "/")):
            return True
    return False


def _discover_epics_for_coverage(root: Path, real_root: Path, priv_dirs: set[Path], priv_rels: list[str], all_streams: list[dict[str, Any]]) -> list[Any]:
    epics: list[Any] = []
    seen: set[Path] = set()

    def _has_epic_content(ep_dir: Path) -> bool:
        for m in ("_cns", "_eos"):
            md = ep_dir / m
            if not md.is_dir():
                continue
            if (md / "work").is_dir() or (md / "DECISIONS.md").is_file() or (md / "audit" / "claims.yaml").is_file() or (md / "audit" / "AUTHORITY.json").is_file():
                return True
        return False

    def _try_add(ep_dir: Path) -> None:
        if os.path.islink(str(ep_dir)) or ep_dir.is_symlink() or not ep_dir.is_dir():
            return
        if not _is_safe_path_in_root(ep_dir, root=root, real_root=real_root):
            return
        res = Path(os.path.realpath(str(ep_dir)))
        if res in seen or not _has_epic_content(res):
            return
        try:
            ep = epic_mod.load_epic(res, repo_root=root)
        except Exception:  # noqa: BLE001
            return
        seen.add(res)
        epics.append(ep)

    if _has_epic_content(root):
        _try_add(root)

    try:
        for ep in epic_mod._iter_repo_epics_for_board(root):
            _try_add(ep.root)
    except Exception:  # noqa: BLE001
        pass

    for pdir in sorted(priv_dirs):
        _try_add(pdir)

    scan_bases: list[Path] = []
    rel_cands: list[str] = ["specs", "internal/specs", *priv_rels]
    for st_def in all_streams:
        if isinstance(st_def, dict):
            rel_cands.extend(cns_privacy._stream_paths(st_def, root))
    try:
        with os.scandir(str(root)) as it:
            for de in it:
                if de.is_dir(follow_symlinks=False) and _EPIC_DIR_RE.match(de.name):
                    rel_cands.append(de.name)
    except OSError:
        pass
    for rel in rel_cands:
        norm = str(rel or "").replace("\\", "/").strip("/")
        if not norm or ".." in norm.split("/"):
            continue
        base = root / norm
        if base.is_dir() and not base.is_symlink() and _is_safe_path_in_root(base, root=root, real_root=real_root):
            if base not in scan_bases:
                scan_bases.append(base)
    for base in scan_bases:
        for dirpath, dirnames, _files in os.walk(str(base), followlinks=False):
            cur = Path(dirpath)
            if _has_epic_content(cur):
                _try_add(cur)
            dirnames[:] = [
                d for d in sorted(dirnames)
                if d not in _COVERAGE_SKIP_DIRS and not (cur / d).is_symlink()
            ]

    epics.sort(key=lambda ep: str(ep.root))
    return epics


def _epic_is_private(
    root: Path,
    ep: Any,
    *,
    policy: dict[str, Any],
    all_streams: list[dict[str, Any]],
    priv_names: set[str],
    priv_dirs: set[Path],
    priv_rels: list[str],
) -> bool:
    ep_real = Path(os.path.realpath(str(ep.root)))
    real_root = Path(os.path.realpath(str(root)))
    try:
        ep_rel = ep_real.relative_to(real_root).as_posix()
    except ValueError:
        ep_rel = ep.name
    owning_stream = cns_privacy._resolve_stream_for_epic(ep.root, root, all_streams)
    owning_vis_raw = (owning_stream or {}).get("_normalized_visibility")
    if owning_vis_raw is None:
        owning_vis_raw = (owning_stream or {}).get("visibility")
    owning_vis = "private" if owning_vis_raw is True else str(owning_vis_raw or "").strip().lower()
    owning_is_lp = (
        _truthy((owning_stream or {}).get("private"))
        or _truthy((owning_stream or {}).get("is_private"))
        or _truthy((owning_stream or {}).get("local_private"))
        or owning_vis in _PRIVATE_VISIBILITIES
    )
    ep_fm = cns_config._read_epic_front_matter(ep.root)
    ep_vis_raw = ep_fm.get("visibility")
    ep_vis = "private" if ep_vis_raw is True else str(ep_vis_raw or "").strip().lower()
    return bool(
        ep_real in priv_dirs
        or ep.name in priv_names
        or owning_is_lp
        or ep_vis in _PRIVATE_VISIBILITIES
        or _truthy(ep_fm.get("private"))
        or _truthy(ep_fm.get("is_private"))
        or _truthy(ep_fm.get("local_private"))
        or _rel_matches_private_prefix(ep_rel, priv_rels, policy)
        or cns_privacy.is_epic_in_private_stream(root, ep.root, policy=policy, configured_streams=all_streams)
    )


def _import_cns_storage_git() -> Any:
    try:
        import cns_storage_git as _cs_git
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_storage_git as _cs_git  # type: ignore[no-redef]
    return _cs_git


def _norm_scope_preserving_conflict(raw_val: Any, cs_git_mod: Any) -> str:
    """Normalize a scope string while preserving ``_SCOPE_CONFLICT`` verbatim."""
    if raw_val == cs_git_mod._SCOPE_CONFLICT:
        return cs_git_mod._SCOPE_CONFLICT
    raw_s = str(raw_val or "").strip()
    if raw_s == cs_git_mod._SCOPE_CONFLICT:
        return cs_git_mod._SCOPE_CONFLICT
    return cs_git_mod.normalize_scope_id(raw_s.lower())


def _viewer_can_see_scope(viewer: Any, scope_id: str | None, cs_git_mod: Any) -> bool:
    """Return False for ``None`` or ``_SCOPE_CONFLICT``; never expose boundary conflicts."""
    if not scope_id or scope_id == cs_git_mod._SCOPE_CONFLICT:
        return False
    return bool(viewer.can_see(scope_id))


def _derive_coverage_scope(
    *,
    explicit_scope: Any = None,
    visibility: Any = None,
    is_local_private: bool = False,
    parent_scope: str = "public",
) -> str:
    cs_git = _import_cns_storage_git()
    conflict = cs_git._SCOPE_CONFLICT
    vis_is_true = visibility is True
    vis = "private" if vis_is_true else str(visibility or "").strip().lower()
    raw = str(explicit_scope or "").strip()
    raw_low = raw if raw == conflict else raw.lower()
    parent_clean = str(parent_scope or "").strip() if parent_scope is not None else ""
    parent_low = parent_clean if parent_clean == conflict else parent_clean.lower()
    if raw_low == conflict or vis == conflict or parent_low == conflict:
        return conflict
    vis_is_lp = vis_is_true or vis in ("private", "local_private", "internal", "true", "yes", "1")
    vis_is_iso = vis.startswith(("mount:", "tenant:", "stream:"))
    vis_is_unknown = bool(vis) and not vis_is_lp and not vis_is_iso and vis not in ("public", "repo_private", "tracked")
    lp = bool(is_local_private or vis_is_lp or vis_is_unknown)
    scope = "public"
    if raw_low:
        scope = cs_git._clamp_boundary_scope(scope, _norm_scope_preserving_conflict(raw_low, cs_git))
    if vis_is_iso:
        scope = cs_git._clamp_boundary_scope(scope, _norm_scope_preserving_conflict(vis, cs_git))
    elif vis in ("repo_private", "tracked"):
        scope = cs_git._clamp_boundary_scope(scope, "repo_private")
    if lp:
        scope = cs_git._clamp_boundary_scope(scope, "local_private")
    if parent_low and parent_low != "public":
        scope = cs_git._clamp_boundary_scope(
            _norm_scope_preserving_conflict(parent_low, cs_git), scope
        )
    return scope


def _sidecar_scope_lookup(sidecar_scope_map: Mapping[str, str] | None, rel_posix: str) -> str | None:
    """Look up ``rel_posix`` (and ``_cns/`` <-> ``_eos/`` alternate) preserving conflicts."""
    if not sidecar_scope_map or not rel_posix:
        return None
    cs_git = _import_cns_storage_git()

    if not isinstance(rel_posix, str) or not rel_posix.strip() or "\x00" in rel_posix:
        return cs_git._SCOPE_CONFLICT
    norm = rel_posix.replace("\\", "/").strip("/")
    if not norm or any(seg in ("", ".", "..") for seg in norm.split("/")):
        return cs_git._SCOPE_CONFLICT
    hit = sidecar_scope_map.get(norm)
    alt: str | None = None
    if "/_cns/" in norm:
        alt = sidecar_scope_map.get(norm.replace("/_cns/", "/_eos/", 1))
    elif "/_eos/" in norm:
        alt = sidecar_scope_map.get(norm.replace("/_eos/", "/_cns/", 1))
    if hit and alt:
        return cs_git._clamp_boundary_scope(
            _norm_scope_preserving_conflict(hit, cs_git),
            _norm_scope_preserving_conflict(alt, cs_git),
        )
    raw = hit or alt
    return _norm_scope_preserving_conflict(raw, cs_git) if raw else None


def _narrow_epic_scope_with_sidecar(
    real_root: Path,
    ep: Any,
    ep_rel: str,
    ep_scope: str,
    sidecar_scope_map: Mapping[str, str] | None,
) -> str:
    """Monotonically narrow ``ep_scope`` against epic-level sidecar entries preserving conflicts."""
    if not sidecar_scope_map:
        return ep_scope
    cs_git = _import_cns_storage_git()
    conflict = cs_git._SCOPE_CONFLICT
    if ep_scope == conflict:
        return conflict

    eff_scope = ep_scope
    rel_cands: list[str] = []
    seen_rels: set[str] = set()

    def _add_rel(raw: str) -> None:
        norm = raw.replace("\\", "/").strip("/")
        if norm and norm not in seen_rels:
            seen_rels.add(norm)
            rel_cands.append(norm)

    _add_rel(ep_rel)
    _add_rel(f"{ep_rel}/_cns/EPIC.md")
    _add_rel(f"{ep_rel}/_eos/EPIC.md")
    _add_rel(f"{ep_rel}/EPIC.md")
    meta_dir = getattr(ep, "meta_dir", None)
    if meta_dir is not None:
        try:
            md_real = Path(os.path.realpath(str(meta_dir / "EPIC.md")))
            if md_real.is_relative_to(real_root):
                _add_rel(md_real.relative_to(real_root).as_posix())
        except OSError:
            return conflict
    for rel_posix in rel_cands:
        try:
            sc_val = _sidecar_scope_lookup(sidecar_scope_map, rel_posix)
        except Exception:  # noqa: BLE001 — fail closed on invalid sidecar scope token
            return conflict
        if sc_val:
            eff_scope = cs_git._clamp_boundary_scope(eff_scope, sc_val)
    return eff_scope


def _load_mount_scope_roots(root: Path) -> tuple[bool, list[tuple[Path, str]]]:
    """Return ``(ok, [(resolved_mount_root, default_scope), ...])`` for non-public configured mounts.

    Skips implicit unconfigured default-mount ``repo_private`` so unconfigured repos
    incur near-zero overhead. Fails closed ``(False, [])`` on invalid mount/scope config.
    """
    try:
        cfg_doc = cns_config.load_repo_config(repo_root=root)
    except Exception:  # noqa: BLE001 — fail closed on unreadable/corrupt repo config
        return False, []
    if not isinstance(cfg_doc, Mapping):
        return True, []
    storage_cfg = cfg_doc.get("storage")
    if not isinstance(storage_cfg, Mapping):
        return True, []
    try:
        import cns_storage as _cs_st
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_storage as _cs_st  # type: ignore[no-redef]
    out: list[tuple[Path, str]] = []
    raw_def_sc = str(storage_cfg.get("default_scope") or "").strip()
    if raw_def_sc:
        try:
            norm_def_sc = _cs_st.validate_scope_id(raw_def_sc)
        except Exception:  # noqa: BLE001
            return False, []
        if norm_def_sc != _cs_st.SCOPE_PUBLIC:
            out.append((root, norm_def_sc))
    if not storage_cfg.get("mounts"):
        return True, out
    try:
        mounts_cfg = cns_config.load_storage_mounts_config(cfg_doc, repo_root=root)
    except Exception:  # noqa: BLE001 — fail closed on invalid storage.mounts config
        return False, []
    for mspec in mounts_cfg.values():
        if not isinstance(mspec, Mapping):
            continue
        raw_ms = str(mspec.get("default_scope") or "").strip()
        if not raw_ms:
            continue
        try:
            norm_ms = _cs_st.validate_scope_id(raw_ms)
        except Exception:  # noqa: BLE001
            return False, []
        if norm_ms == _cs_st.SCOPE_PUBLIC:
            continue
        raw_p = mspec.get("path") or mspec.get("root")
        if not isinstance(raw_p, str) or not raw_p.strip():
            continue
        mp = Path(raw_p.strip()).expanduser()
        if not mp.is_absolute():
            mp = root / mp
        try:
            out.append((Path(os.path.realpath(str(mp))), norm_ms))
        except OSError:
            return False, []
    return True, out


def _narrow_epic_scope_with_mounts(
    ep_real: Path,
    ep_scope: str,
    mount_scope_roots: list[tuple[Path, str]] | None,
    *,
    repo_root: Path | None = None,
) -> str:
    """Monotonically narrow ``ep_scope`` against configured mount ``default_scope`` floors."""
    if not mount_scope_roots:
        return ep_scope
    cs_git = _import_cns_storage_git()
    conflict = cs_git._SCOPE_CONFLICT
    if ep_scope == conflict:
        return conflict
    repo_res: Path | None = None
    if repo_root is not None:
        try:
            repo_res = Path(os.path.realpath(str(repo_root)))
        except OSError:
            return conflict

    eff_scope = ep_scope
    for mr, m_scope in mount_scope_roots:
        try:
            mr_res = Path(os.path.realpath(str(mr)))
        except OSError:
            return conflict
        if ep_real == mr_res or ep_real.is_relative_to(mr_res):
            if repo_res is not None and mr_res == repo_res and ep_real.is_relative_to(repo_res):
                rel_posix = ep_real.relative_to(repo_res).as_posix()
                if (
                    cs_git._is_local_private_rel(rel_posix)
                    or rel_posix.startswith("internal/founder-private/")
                    or rel_posix == "internal/founder-private"
                ):
                    continue
            norm_ms = _norm_scope_preserving_conflict(m_scope, cs_git)
            eff_scope = cs_git._clamp_boundary_scope(eff_scope, norm_ms)
    return eff_scope


def _epic_scope_for_coverage(
    root: Path,
    ep: Any,
    *,
    policy: dict[str, Any],
    all_streams: list[dict[str, Any]],
    priv_names: set[str],
    priv_dirs: set[Path],
    priv_rels: list[str],
    sidecar_scope_map: Mapping[str, str] | None = None,
    mount_scope_roots: list[tuple[Path, str]] | None = None,
) -> tuple[bool, str]:
    ep_real = Path(os.path.realpath(str(ep.root)))
    real_root = Path(os.path.realpath(str(root)))
    try:
        ep_rel = ep_real.relative_to(real_root).as_posix()
    except ValueError:
        ep_rel = ep.name
    owning_stream = cns_privacy._resolve_stream_for_epic(ep.root, root, all_streams)
    owning_vis_raw = (owning_stream or {}).get("_normalized_visibility")
    if owning_vis_raw is None:
        owning_vis_raw = (owning_stream or {}).get("visibility")
    owning_vis = str(owning_vis_raw or "").strip().lower() if owning_vis_raw is not True else "private"
    owning_scope_raw = str((owning_stream or {}).get("scope_id") or "").strip()
    owning_is_lp = (
        _truthy((owning_stream or {}).get("private"))
        or _truthy((owning_stream or {}).get("is_private"))
        or _truthy((owning_stream or {}).get("local_private"))
        or owning_vis in ("private", "local_private")
    )
    ep_fm = cns_config._read_epic_front_matter(ep.root)
    ep_vis_raw = ep_fm.get("visibility")
    ep_vis = str(ep_vis_raw or "").strip().lower() if ep_vis_raw is not True else "private"
    ep_is_lp = bool(
        ep_real in priv_dirs
        or ep.name in priv_names
        or owning_is_lp
        or ep_vis in ("private", "local_private")
        or _truthy(ep_fm.get("private"))
        or _truthy(ep_fm.get("is_private"))
        or _truthy(ep_fm.get("local_private"))
        or _rel_matches_private_prefix(ep_rel, priv_rels, policy)
        or cns_privacy.is_epic_in_private_stream(root, ep.root, policy=policy, configured_streams=all_streams)
    )
    stream_scope = _derive_coverage_scope(
        explicit_scope=owning_scope_raw or None,
        visibility=owning_vis or None,
        is_local_private=owning_is_lp,
    )
    ep_scope = _derive_coverage_scope(
        explicit_scope=ep_fm.get("scope_id") or None,
        visibility=ep_vis or None,
        is_local_private=ep_is_lp,
        parent_scope=stream_scope,
    )
    if mount_scope_roots:
        ep_scope = _narrow_epic_scope_with_mounts(
            ep_real, ep_scope, mount_scope_roots, repo_root=real_root
        )
    if sidecar_scope_map:
        ep_scope = _narrow_epic_scope_with_sidecar(
            real_root, ep, ep_rel, ep_scope, sidecar_scope_map
        )
    if ep_scope in ("public", "repo_private") and ep_fm:
        try:
            ep_pol_lp = bool(
                cns_privacy.card_has_local_private_policy(
                    ep_fm,
                    root,
                    epic_root=ep.root,
                    policy=policy,
                )
            )
        except Exception:  # noqa: BLE001 — fail closed on privacy policy check errors
            ep_pol_lp = True
        if ep_pol_lp:
            ep_scope = "local_private"
            ep_is_lp = True
    ep_priv = bool(ep_is_lp or ep_scope != "public")
    return ep_priv, ep_scope


_DEC_FIELD_LINE_RE = re.compile(r"^\s*[-*]\s+\*\*(?P<k>[^*]+?):\*\*\s*(?P<v>.*)$")
_DEC_BULLET_LINE_RE = re.compile(r"^\s*[-*]\s+(.+)$")
_DEC_BULLET_PREFIX_RE = re.compile(r"^\s*[-*]\s+")


def _strip_md_scalar(raw: Any) -> str:
    return str(raw or "").strip().strip("*_`\"'")


def _split_decision_tags(raw: str) -> list[str]:
    out: list[str] = []
    for tok in re.split(r"[,\s]+", _strip_md_scalar(raw).strip("[]")):
        clean = _strip_md_scalar(tok)
        if clean:
            out.append(clean)
    return out


def _is_md_fence(line: str) -> bool:
    return line.lstrip().startswith(("```", "~~~"))


def _more_restrictive_decision_scope(a: str, b: str) -> str:
    """Monotonically combine two raw decision ``scope_id`` values, preserving conflicts."""
    a_clean = str(a or "").strip()
    b_clean = str(b or "").strip()
    if not a_clean:
        return b_clean
    if not b_clean or a_clean == b_clean:
        return a_clean
    cs_git = _import_cns_storage_git()

    return cs_git._clamp_boundary_scope(
        _norm_scope_preserving_conflict(a_clean.lower(), cs_git),
        _norm_scope_preserving_conflict(b_clean.lower(), cs_git),
    )


def _more_restrictive_decision_visibility(a: str, b: str) -> str:
    """Monotonically combine two raw decision ``visibility`` values, preserving conflicts."""
    a_low = str(a or "").strip().lower()
    b_low = str(b or "").strip().lower()
    if not a_low:
        return b_low
    if not b_low or a_low == b_low:
        return a_low

    cs_git = _import_cns_storage_git()
    if a_low == cs_git._SCOPE_CONFLICT or b_low == cs_git._SCOPE_CONFLICT:
        return cs_git._SCOPE_CONFLICT

    def _vis_bucket(v: str) -> str:
        if v == "public":
            return "public"
        if v in ("repo_private", "tracked"):
            return "repo_private"
        if v.startswith(("mount:", "tenant:", "stream:")):
            return v
        return "local_private"

    ba = _vis_bucket(a_low)
    bb = _vis_bucket(b_low)
    merged = cs_git._clamp_boundary_scope(
        _norm_scope_preserving_conflict(ba, cs_git),
        _norm_scope_preserving_conflict(bb, cs_git),
    )
    if merged == cs_git._SCOPE_CONFLICT:
        return cs_git._SCOPE_CONFLICT
    if merged == ba:
        return a_low
    if merged == bb:
        return b_low
    return merged


def _extract_decision_meta(dec: Any) -> dict[str, Any]:
    """Extract monotonic scalar privacy/scope metadata and bullet-stopping ``tags`` from a Decision.

    Parses ``dec.text`` directly so blank lines, fences, headings, and indentation
    terminate multiline continuations before trailing prose. Falls back to
    ``dec.fields`` / ``dec.full`` when ``dec.text`` is unavailable.
    """
    scalars: dict[str, str] = {}
    streams_seen: list[str] = []
    depts_seen: list[str] = []
    scope_ids_seen: list[str] = []
    vis_seen: list[str] = []
    tags: list[str] = []

    def _record_scalar(key_norm: str, clean_val: str) -> None:
        if not clean_val:
            return
        if key_norm in ("private", "is_private", "local_private"):
            prev = scalars.get(key_norm, "")
            if not prev or _truthy(clean_val):
                scalars[key_norm] = clean_val
        elif key_norm == "stream":
            if clean_val not in streams_seen:
                streams_seen.append(clean_val)
            scalars.setdefault("stream", clean_val)
        elif key_norm == "department":
            if clean_val not in depts_seen:
                depts_seen.append(clean_val)
            scalars.setdefault("department", clean_val)
        elif key_norm == "scope_id":
            if clean_val not in scope_ids_seen:
                scope_ids_seen.append(clean_val)
            scalars["scope_id"] = _more_restrictive_decision_scope(scalars.get("scope_id", ""), clean_val)
        elif key_norm == "visibility":
            vis_low = clean_val.lower()
            if vis_low not in vis_seen:
                vis_seen.append(vis_low)
            scalars["visibility"] = _more_restrictive_decision_visibility(scalars.get("visibility", ""), vis_low)

    raw_text = str(getattr(dec, "text", "") or "")
    lines = raw_text.splitlines() if raw_text else []
    parsed_from_text = False
    if lines:
        in_fence = False
        pending_key: str | None = None
        reading_tag_bullets = False
        start_idx = 1 if lines[0].lstrip().startswith("#") else 0
        for raw_ln in lines[start_idx:]:
            if _is_md_fence(raw_ln):
                in_fence = not in_fence
                pending_key = None
                reading_tag_bullets = False
                continue
            if in_fence:
                continue
            if not raw_ln.strip() or raw_ln.lstrip().startswith("#"):
                pending_key = None
                reading_tag_bullets = False
                continue
            fm = _DEC_FIELD_LINE_RE.match(raw_ln)
            if fm:
                parsed_from_text = True
                reading_tag_bullets = False
                key_norm = fm.group("k").strip().lower().replace(" ", "_")
                val_raw = fm.group("v").strip()
                if key_norm == "tags":
                    if val_raw:
                        tags.extend(_split_decision_tags(val_raw))
                        pending_key = None
                    else:
                        pending_key = "tags"
                elif key_norm in ("visibility", "stream", "department", "scope_id", "private", "is_private", "local_private"):
                    if val_raw:
                        _record_scalar(key_norm, _strip_md_scalar(val_raw))
                        pending_key = None
                    else:
                        pending_key = key_norm
                else:
                    pending_key = None
                continue
            if reading_tag_bullets:
                bm = _DEC_BULLET_LINE_RE.match(raw_ln)
                if bm:
                    tags.extend(_split_decision_tags(bm.group(1)))
                    continue
                reading_tag_bullets = False
                pending_key = None
                continue
            if pending_key is not None:
                if pending_key == "tags":
                    bm = _DEC_BULLET_LINE_RE.match(raw_ln)
                    if bm:
                        tags.extend(_split_decision_tags(bm.group(1)))
                        reading_tag_bullets = True
                        pending_key = None
                    elif raw_ln[:1].isspace():
                        tags.extend(_split_decision_tags(raw_ln))
                        pending_key = None
                    else:
                        pending_key = None
                else:
                    if raw_ln[:1].isspace():
                        cand_raw = _DEC_BULLET_PREFIX_RE.sub("", raw_ln)
                        _record_scalar(pending_key, _strip_md_scalar(cand_raw))
                    pending_key = None

    if not parsed_from_text:
        full_map = getattr(dec, "full", None) or {}
        fields_map = getattr(dec, "fields", None) or {}

        def _fallback_first_lines(name: str) -> list[str]:
            want = name.lower().replace(" ", "_")
            out_lines: list[str] = []
            for src in (fields_map, full_map):
                for fk, fv in src.items():
                    if str(fk).lower().replace(" ", "_") == want:
                        lns = [ln for ln in str(fv or "").splitlines() if ln.strip()]
                        if lns:
                            out_lines.append(lns[0])
            return out_lines

        for sk in ("visibility", "stream", "department", "scope_id", "private", "is_private", "local_private"):
            for fl in _fallback_first_lines(sk):
                cand_raw = _DEC_BULLET_PREFIX_RE.sub("", fl)
                _record_scalar(sk, _strip_md_scalar(cand_raw))
        f_tags = ""
        for fk, fv in fields_map.items():
            if str(fk).lower().replace(" ", "_") == "tags":
                f_tags = str(fv or "").strip()
                break
        if f_tags:
            tags.extend(_split_decision_tags(f_tags))
        else:
            for fk, fv in full_map.items():
                if str(fk).lower().replace(" ", "_") == "tags":
                    for ln in str(fv or "").splitlines():
                        bm = _DEC_BULLET_LINE_RE.match(ln)
                        if bm:
                            tags.extend(_split_decision_tags(bm.group(1)))
                        else:
                            break
                    break
    return {
        "visibility": scalars.get("visibility", "").lower(),
        "stream": streams_seen[0] if streams_seen else None,
        "streams": streams_seen,
        "department": depts_seen[0] if depts_seen else None,
        "departments": depts_seen,
        "scope_id": scalars.get("scope_id", "") or None,
        "scope_ids": scope_ids_seen,
        "visibilities": vis_seen,
        "private": scalars.get("private", ""),
        "is_private": scalars.get("is_private", ""),
        "local_private": scalars.get("local_private", ""),
        "tags": tags,
    }


def _extract_str_list(val: Any) -> list[str]:
    if isinstance(val, list):
        return [str(x).strip() for x in val if x is not None and str(x).strip()]
    if isinstance(val, str):
        clean = val.strip()
        return [clean] if clean else []
    return []


def _epic_matches_filter(ep: Any, ep_rel: str, epic_filter: str | None) -> bool:
    if not epic_filter:
        return True
    flt = str(epic_filter).strip().replace("\\", "/").strip("/")
    if not flt:
        return True
    flt_low = flt.lower()
    return (
        ep.name.lower() == flt_low
        or ep.root.name.lower() == flt_low
        or ep_rel.lower() == flt_low
        or ep_rel.lower().endswith("/" + flt_low)
    )


def _card_stale_reasons(card: Any, ep: Any, *, root: Path, real_root: Path) -> list[str]:
    reasons: list[str] = []
    for key in ("binding_status", "index_status", "provenance_status"):
        val = str(card.opt(key) or "").strip().upper()
        if val in _STALE_FLAG_TOKENS:
            reasons.append(f"{key}:{val}")
    if _truthy(card.meta.get("stale")):
        reasons.append("stale_flag")
    for tag in card.lst("tags"):
        tu = str(tag).strip().upper()
        if tu in _STALE_FLAG_TOKENS:
            reasons.append(f"tag:{tu}")
    for raw_ref, expected_sha in (card.evidence_hashes or {}).items():
        cand = epic_mod.parse_evidence_ref(str(raw_ref))
        if not cand:
            reasons.append(f"SOURCE_MISSING:{raw_ref}")
            continue
        resolved = epic_mod.resolve_evidence_path(ep, cand, repo_root=root)
        if resolved is None or not _is_safe_path_in_root(resolved, root=root, real_root=real_root):
            reasons.append(f"SOURCE_MISSING:{cand}")
            continue
        try:
            actual = epic_mod.hash_evidence_target(resolved).lower()
        except OSError:
            reasons.append(f"SOURCE_MISSING:{cand}")
            continue
        if actual != _norm_sha256_prefixed(expected_sha):
            reasons.append(f"SOURCE_CHANGED:{cand}")
    return reasons


def _owns_path_resolves(
    pat: str,
    *,
    root: Path,
    real_root: Path,
    exclude_private: bool,
    priv_rels: list[str],
    policy: dict[str, Any],
) -> bool:
    norm = cns_board.normalize_owned_path(pat)
    if not norm or norm in (".", "*", "**"):
        return False
    if exclude_private and _rel_matches_private_prefix(norm, priv_rels, policy):
        return False
    has_glob = any(ch in norm for ch in ("*", "?", "["))
    if not has_glob:
        cand = root / norm
        return _is_safe_path_in_root(cand, root=root, real_root=real_root) and cand.exists()
    static_parts: list[str] = []
    for seg in norm.split("/"):
        if any(ch in seg for ch in ("*", "?", "[")):
            break
        if seg:
            static_parts.append(seg)
    if static_parts:
        prefix = "/".join(static_parts)
        if exclude_private and _rel_matches_private_prefix(prefix, priv_rels, policy):
            return False
        base = root / prefix
        if not _is_safe_path_in_root(base, root=root, real_root=real_root):
            return False
    try:
        for hit in root.glob(norm):
            if not _is_safe_path_in_root(hit, root=root, real_root=real_root):
                continue
            try:
                rel_hit = Path(os.path.realpath(str(hit))).relative_to(real_root).as_posix()
            except ValueError:
                continue
            if exclude_private and _rel_matches_private_prefix(rel_hit, priv_rels, policy):
                continue
            return True
    except OSError:
        return False
    return False


def compute_provenance_coverage(
    repo_root: Path | str,
    *,
    epic_filter: str | None = None,
    exclude_private: bool = False,
    viewer: Any = None,
    limit: int = 20,
    _load_cards_fn: Any = None,
    _load_decisions_fn: Any = None,
) -> dict[str, Any]:
    """Compute output provenance linkage coverage across cards, decisions, and knowledge claims.

    Enforces ``PRIV-06``: when ``exclude_private=True`` or ``viewer`` is supplied,
    epics, cards, decisions, claims, and targets outside clearance are stripped BEFORE
    computing counts, percentages, downstream impact, or ``unlinked_tail``.
    """
    with cns_privacy.repo_scan_scope():
        return _compute_provenance_coverage_impl(
            repo_root,
            epic_filter=epic_filter,
            exclude_private=exclude_private,
            viewer=viewer,
            limit=limit,
            _load_cards_fn=_load_cards_fn,
            _load_decisions_fn=_load_decisions_fn,
        )


def _compute_provenance_coverage_impl(
    repo_root: Path | str,
    *,
    epic_filter: str | None = None,
    exclude_private: bool = False,
    viewer: Any = None,
    limit: int = 20,
    _load_cards_fn: Any = None,
    _load_decisions_fn: Any = None,
) -> dict[str, Any]:
    started = time.perf_counter()
    root = Path(repo_root).expanduser().resolve()
    real_root = Path(os.path.realpath(str(root)))
    eff_limit = max(0, int(limit))
    eff_viewer = viewer
    if eff_viewer is None and exclude_private:
        try:
            import cns_storage as _cns_st
        except ImportError:  # pragma: no cover - package-relative fallback
            from . import cns_storage as _cns_st  # type: ignore[no-redef]
        eff_viewer = _cns_st.ViewerContext.public_only()
    eff_excl_private = bool(
        exclude_private
        or (
            eff_viewer is not None
            and (getattr(eff_viewer, "is_static_export", False) or not eff_viewer.can_see("local_private"))
        )
    )
    use_viewer = eff_viewer is not None
    mount_scope_ok = True
    mount_scope_roots: list[tuple[Path, str]] = []
    if use_viewer or eff_excl_private:
        mount_scope_ok, mount_scope_roots = _load_mount_scope_roots(root)
    # Monotonically merge .eos-local/ and .cns-local/ sidecar scope maps; fail closed on symlink/corrupt sidecar.
    cs_git_cov = _import_cns_storage_git() if (use_viewer or eff_excl_private) else None
    sidecar_ok = True
    sidecar_scope_map: dict[str, str] = {}
    if use_viewer or eff_excl_private:
        try:
            _cs_git_sc = cs_git_cov

            merged_sc: dict[str, str] = {}
            sc_targets: list[tuple[Path, str, tuple[str, ...]]] = [
                (real_root, "", ("storage_scopes_default.json",)),
            ]
            try:
                try:
                    import cns_storage as _cns_st_sc
                except ImportError:  # pragma: no cover - package-relative fallback
                    from . import cns_storage as _cns_st_sc  # type: ignore[no-redef]
                _sc_reg = _cns_st_sc.StoreRegistry.for_repo(root)
                for _mid in sorted(_sc_reg.list_mounts()):
                    if _mid == _cns_st_sc.DEFAULT_MOUNT:
                        continue
                    _prov = _sc_reg.get_provider(_mid)
                    if not _prov.capabilities().posix_path_backed:
                        continue
                    _mroot = getattr(_prov, "mount_root", None) or getattr(_prov, "repo_root", None)
                    if _mroot is None:
                        continue
                    _mreal = Path(os.path.realpath(str(_mroot)))
                    _m_files = ("storage_scopes_default.json", f"storage_scopes_{_mid}.json")
                    if _mreal == real_root:
                        sc_targets.append((_mreal, "", _m_files))
                    elif _mreal.is_relative_to(real_root):
                        sc_targets.append((_mreal, _mreal.relative_to(real_root).as_posix().strip("/"), _m_files))
            except Exception:  # noqa: BLE001 — fail closed on unreadable mount config
                sidecar_ok = False
            for base_dir, key_prefix, sc_filenames in sc_targets:
                if not sidecar_ok:
                    break
                for dname in (".eos-local", ".cns-local"):
                    ldir = base_dir / dname
                    if os.path.islink(str(ldir)):
                        sidecar_ok = False
                        break
                    if not ldir.is_dir():
                        continue
                    for sc_fname in sc_filenames:
                        sc_p = ldir / sc_fname
                        if os.path.islink(str(sc_p)):
                            sidecar_ok = False
                            break
                        if not sc_p.exists():
                            continue
                        if not sc_p.is_file():
                            sidecar_ok = False
                            break
                        raw_bytes, _st = _cs_git_sc._read_regular_nofollow(
                            sc_p,
                            max_bytes=16 * 1024 * 1024,
                            ref_uri=f"cns://git_plain/default/{dname}/{sc_fname}",
                        )
                        decoded = json.loads(raw_bytes.decode("utf-8"))
                        if not isinstance(decoded, dict):
                            sidecar_ok = False
                            break
                        raw_entries = (
                            decoded["scopes"]
                            if (
                                "scopes" in decoded
                                and isinstance(decoded.get("scopes"), dict)
                                and set(decoded.keys()) <= {"version", "scopes"}
                            )
                            else decoded
                        )
                        for k, v in raw_entries.items():
                            if not isinstance(k, str) or not k.strip() or "\x00" in k:
                                sidecar_ok = False
                                break
                            norm_k = k.replace("\\", "/").strip("/")
                            if not norm_k or any(seg in ("", ".", "..") for seg in norm_k.split("/")):
                                sidecar_ok = False
                                break
                            if not isinstance(v, str) or not v.strip():
                                sidecar_ok = False
                                break
                            v_low = v.strip().lower()
                            if not _cs_git_sc.is_valid_scope_id(v_low):
                                sidecar_ok = False
                                break
                            norm_v = v_low
                            full_k = f"{key_prefix}/{norm_k}" if key_prefix else norm_k
                            prev = merged_sc.get(full_k)
                            merged_sc[full_k] = (
                                _cs_git_sc._clamp_boundary_scope(prev, norm_v) if prev else norm_v
                            )
                        if not sidecar_ok:
                            break
                    if not sidecar_ok:
                        break
            if sidecar_ok:
                sidecar_scope_map = merged_sc
        except Exception:  # noqa: BLE001 — fail closed on unreadable/corrupt/symlinked sidecar
            sidecar_ok = False
            sidecar_scope_map = {}

    policy = cns_privacy.load_privacy_policy(root)
    all_streams = list(cns_privacy._load_all_configured_streams(root))
    try:
        priv_names, priv_rels, priv_dirs_list = cns_mcp._collect_private_epic_scope(root)
    except Exception:  # noqa: BLE001
        priv_names, priv_rels, priv_dirs_list = set(), [], []
    priv_dirs = {Path(os.path.realpath(str(p))) for p in priv_dirs_list}
    priv_rels_list = list(priv_rels)
    priv_names_set = set(priv_names)

    epics = _discover_epics_for_coverage(root, real_root, priv_dirs, priv_rels_list, all_streams)

    # Pass 1: discover non-excluded epics, cards, decisions, claims, and resolution maps (PRIV-06 upfront strip).
    allowed_epics: list[tuple[Any, str, bool]] = []
    allowed_card_uids: set[str] = set()
    allowed_card_ids_global: dict[str, set[str]] = collections.defaultdict(set)
    allowed_decision_uids: set[str] = set()
    allowed_decision_ids_global: dict[str, set[str]] = collections.defaultdict(set)
    allowed_claim_uids: set[str] = set()
    allowed_claim_ids_global: dict[str, set[str]] = collections.defaultdict(set)
    private_spec_paths: set[Path] = set()

    epic_payloads: list[dict[str, Any]] = []
    if (use_viewer or eff_excl_private) and (not sidecar_ok or not mount_scope_ok):
        epics = []
    for ep in epics:
        ep_real = Path(os.path.realpath(str(ep.root)))
        try:
            ep_rel = ep_real.relative_to(real_root).as_posix()
        except ValueError:
            ep_rel = ep.name
        if use_viewer:
            ep_priv, ep_scope = _epic_scope_for_coverage(
                root,
                ep,
                policy=policy,
                all_streams=all_streams,
                priv_names=priv_names_set,
                priv_dirs=priv_dirs,
                priv_rels=priv_rels_list,
                sidecar_scope_map=sidecar_scope_map,
                mount_scope_roots=mount_scope_roots,
            )
            if exclude_private and ep_priv:
                continue
            if not _viewer_can_see_scope(eff_viewer, ep_scope, cs_git_cov):
                continue
        else:
            ep_priv = _epic_is_private(
                root,
                ep,
                policy=policy,
                all_streams=all_streams,
                priv_names=priv_names_set,
                priv_dirs=priv_dirs,
                priv_rels=priv_rels_list,
            )
            ep_scope = "local_private" if ep_priv else "public"
            if exclude_private and ep_priv:
                continue

        allowed_epics.append((ep, ep_rel, ep_priv))
        matches_filter = _epic_matches_filter(ep, ep_rel, epic_filter)

        cards_loader = _load_cards_fn if callable(_load_cards_fn) else epic_mod.load_cards
        decs_loader = _load_decisions_fn if callable(_load_decisions_fn) else epic_mod.load_decisions
        try:
            raw_cards, _errs = cards_loader(ep, viewer=eff_viewer) if use_viewer else cards_loader(ep)
        except Exception:  # noqa: BLE001
            raw_cards = {}
        try:
            raw_decisions, _dec_errs = decs_loader(ep, viewer=eff_viewer) if use_viewer else decs_loader(ep)
        except Exception:  # noqa: BLE001
            raw_decisions = []

        kept_cards: list[tuple[Any, str, bool]] = []
        for _cid, card in sorted(raw_cards.items()):
            if getattr(card, "error", None):
                continue
            if str(getattr(card, "read_state", "readable") or "readable") in ("locked", "redacted"):
                continue
            card_path = getattr(card, "path", None)
            if card_path is None:
                card_uri = str(getattr(card, "uri", None) or "")
                card_rel = card_uri or f"{ep_rel}/{card.id}"
            else:
                if not _is_safe_path_in_root(card_path, root=root, real_root=real_root):
                    continue
                try:
                    card_rel = Path(os.path.realpath(str(card_path))).relative_to(real_root).as_posix()
                except ValueError:
                    card_rel = card_path.name
            card_vis_raw = str(card.opt("visibility") or "").strip().lower()
            vis_raw = card_vis_raw or ("private" if ep_priv else "public")
            is_priv = bool(
                ep_priv
                or vis_raw in _PRIVATE_VISIBILITIES
                or _truthy(card.meta.get("private"))
                or _truthy(card.meta.get("is_private"))
                or _truthy(card.meta.get("local_private"))
                or _rel_matches_private_prefix(card_rel, priv_rels_list, policy)
                or cns_privacy.card_matches_private_policy(
                    visibility=card.opt("visibility"),
                    stream_id=card.opt("stream"),
                    tags=card.lst("tags"),
                    card_meta=card.meta,
                    policy=policy,
                    repo_root=root,
                )
            )
            if use_viewer:
                c_explicit_lp = bool(
                    ep_scope == "local_private"
                    or _truthy(card.meta.get("private"))
                    or _truthy(card.meta.get("is_private"))
                    or _truthy(card.meta.get("local_private"))
                    or card_vis_raw in ("private", "local_private", "internal")
                    or _rel_matches_private_prefix(card_rel, priv_rels_list, policy)
                )
                c_explicit_scope = getattr(card, "scope_id", None) or card.meta.get("scope_id")
                c_meta_scope = card.meta.get("scope_id")
                c_sidecar = _sidecar_scope_lookup(sidecar_scope_map, card_rel)
                c_scope = _derive_coverage_scope(
                    explicit_scope=c_explicit_scope,
                    visibility=card.opt("visibility"),
                    is_local_private=c_explicit_lp,
                    parent_scope=ep_scope,
                )
                if c_meta_scope and c_explicit_scope:
                    c_meta_raw = str(c_meta_scope).strip()
                    c_exp_raw = str(c_explicit_scope).strip()
                    c_meta_low = c_meta_raw if c_meta_raw == cs_git_cov._SCOPE_CONFLICT else c_meta_raw.lower()
                    c_exp_low = c_exp_raw if c_exp_raw == cs_git_cov._SCOPE_CONFLICT else c_exp_raw.lower()
                    if c_meta_low != c_exp_low:
                        c_scope = cs_git_cov._clamp_boundary_scope(
                            c_scope, _norm_scope_preserving_conflict(c_meta_low, cs_git_cov)
                        )
                if c_sidecar:
                    c_scope = cs_git_cov._clamp_boundary_scope(
                        c_scope, _norm_scope_preserving_conflict(c_sidecar, cs_git_cov)
                    )
                if c_scope in ("public", "repo_private"):
                    try:
                        c_pol_lp = bool(
                            cns_privacy.card_has_local_private_policy(
                                card.meta,
                                root,
                                epic_root=ep.root,
                                stream_id=card.opt("stream"),
                                tags=card.lst("tags"),
                                policy=policy,
                            )
                        )
                    except Exception:  # noqa: BLE001 — fail closed on privacy policy check errors
                        c_pol_lp = True
                    if c_pol_lp:
                        c_scope = "local_private"
                    elif is_priv and c_scope == "public":
                        c_scope = "repo_private"
                if (exclude_private and is_priv) or not _viewer_can_see_scope(eff_viewer, c_scope, cs_git_cov):
                    continue
                is_priv = bool(is_priv or c_scope != "public")
            else:
                if exclude_private and is_priv:
                    continue
            if _truthy(card.meta.get("archived")) or _truthy(card.meta.get("trashed")):
                continue
            uid = f"{ep.name}/{card.id}"
            allowed_card_uids.add(uid)
            allowed_card_ids_global[card.id].add(uid)
            kept_cards.append((card, card_rel, is_priv))

        superseded_dec_ids: set[str] = set()
        for dec in raw_decisions:
            for sid in dec.supersedes():
                superseded_dec_ids.add(sid)

        kept_decisions: list[tuple[Any, str, str, bool]] = []
        dec_path = ep.eos / "DECISIONS.md"
        if dec_path.exists():
            try:
                dec_rel = Path(os.path.realpath(str(dec_path))).relative_to(real_root).as_posix()
            except ValueError:
                dec_rel = f"{ep_rel}/_cns/DECISIONS.md"
        else:
            dec_rel = f"{ep_rel}/_cns/DECISIONS.md"
        for dec in raw_decisions:
            dec_meta = _extract_decision_meta(dec)
            dec_vis_raw = dec_meta["visibility"]
            vis_raw = dec_vis_raw or ("private" if ep_priv else "public")
            dec_priv_flag = _truthy(dec_meta["private"])
            dec_is_priv_flag = _truthy(dec_meta["is_private"])
            dec_local_priv_flag = _truthy(dec_meta.get("local_private"))
            dec_any_priv = dec_priv_flag or dec_is_priv_flag or dec_local_priv_flag
            dec_tags = dec_meta["tags"]
            dec_stream = dec_meta["stream"]
            dec_streams = dec_meta.get("streams") or ([dec_stream] if dec_stream else [])
            dec_dept = dec_meta["department"]
            dec_depts = dec_meta.get("departments") or ([dec_dept] if dec_dept else [])
            dec_scope_raw = dec_meta["scope_id"]
            dec_vis_conflict = bool(cs_git_cov is not None and dec_vis_raw == cs_git_cov._SCOPE_CONFLICT)
            dec_scope_conflict = bool(cs_git_cov is not None and dec_scope_raw == cs_git_cov._SCOPE_CONFLICT)
            dec_vis_for_policy = "" if dec_vis_conflict else dec_vis_raw
            dec_meta_dict: dict[str, Any] = {
                "visibility": dec_vis_for_policy,
                "tags": dec_tags,
                "stream": dec_stream,
                "department": dec_dept,
                "private": dec_priv_flag,
                "is_private": dec_is_priv_flag,
                "local_private": dec_local_priv_flag,
                "scope_id": dec_scope_raw,
            }
            _st_dp_pairs: list[tuple[str | None, str | None]] = [(dec_stream, dec_dept)]
            for _extra_st in dec_streams[1:]:
                _st_dp_pairs.append((_extra_st, dec_dept))
            for _extra_dp in dec_depts[1:]:
                _st_dp_pairs.append((dec_stream, _extra_dp))
            is_priv = bool(
                ep_priv
                or dec_vis_conflict
                or dec_scope_conflict
                or vis_raw in _PRIVATE_VISIBILITIES
                or dec_any_priv
                or _rel_matches_private_prefix(dec_rel, priv_rels_list, policy)
                or any(
                    cns_privacy.card_matches_private_policy(
                        visibility=dec_vis_for_policy,
                        stream_id=_st,
                        department=_dp,
                        tags=dec_tags,
                        card_meta={**dec_meta_dict, "stream": _st, "department": _dp},
                        policy=policy,
                        repo_root=root,
                    )
                    for _st, _dp in _st_dp_pairs
                )
            )
            if use_viewer:
                d_explicit_lp = bool(
                    ep_scope == "local_private"
                    or dec_any_priv
                    or dec_vis_raw in ("private", "local_private", "internal")
                    or _rel_matches_private_prefix(dec_rel, priv_rels_list, policy)
                )
                d_scope = _derive_coverage_scope(
                    explicit_scope=dec_scope_raw,
                    visibility=dec_vis_raw,
                    is_local_private=d_explicit_lp,
                    parent_scope=ep_scope,
                )
                d_sidecar = _sidecar_scope_lookup(sidecar_scope_map, dec_rel)
                if d_sidecar:
                    d_scope = cs_git_cov._clamp_boundary_scope(
                        d_scope, _norm_scope_preserving_conflict(d_sidecar, cs_git_cov)
                    )
                if d_scope in ("public", "repo_private"):
                    try:
                        d_pol_lp = any(
                            cns_privacy.card_has_local_private_policy(
                                {**dec_meta_dict, "stream": _st, "department": _dp},
                                root,
                                epic_root=ep.root,
                                stream_id=_st,
                                department=_dp,
                                tags=dec_tags,
                                policy=policy,
                            )
                            for _st, _dp in _st_dp_pairs
                        )
                    except Exception:  # noqa: BLE001 — fail closed on privacy policy check errors
                        d_pol_lp = True
                    if d_pol_lp:
                        d_scope = "local_private"
                    elif is_priv and d_scope == "public":
                        d_scope = "repo_private"
                if (exclude_private and is_priv) or not _viewer_can_see_scope(eff_viewer, d_scope, cs_git_cov):
                    continue
                is_priv = bool(is_priv or d_scope != "public")
            else:
                if exclude_private and is_priv:
                    continue
            if dec.flag("archived") or dec.flag("trashed"):
                continue
            raw_st = dec.field_norm("status").strip().lower()
            eff_st = "superseded" if (dec.id in superseded_dec_ids and raw_st not in _EXCLUDED_DECISION_STATUSES) else (raw_st or ("standing" if dec.flag("standing") else "active"))
            duid = f"{ep.name}/{dec.id}"
            allowed_decision_uids.add(duid)
            allowed_decision_ids_global[dec.id].add(duid)
            kept_decisions.append((dec, dec_rel, eff_st, is_priv))

        # Audit / knowledge.py claims.yaml
        audit_dir = cs.layout(ep.root)
        claims_file = audit_dir / "claims.yaml"
        auth_file = audit_dir / "AUTHORITY.json"
        kept_claims: list[tuple[dict[str, Any], str, bool]] = []
        if claims_file.is_file() or auth_file.is_file():
            try:
                reg = cs.read_registry(ep.root)
            except Exception:  # noqa: BLE001
                reg = {}
            reg_updated = reg.get("updated") if isinstance(reg, dict) else ""
            raw_claims = reg.get("claims") if isinstance(reg, dict) else None
            if isinstance(raw_claims, list):
                try:
                    aud_rel = Path(os.path.realpath(str(claims_file if claims_file.is_file() else auth_file))).relative_to(real_root).as_posix()
                except ValueError:
                    aud_rel = str(claims_file)
                for raw_c in raw_claims:
                    if not isinstance(raw_c, dict) or not raw_c.get("id"):
                        continue
                    c_vis_raw = str(raw_c.get("visibility") or "").strip().lower()
                    c_vis = c_vis_raw or ("private" if ep_priv else "public")
                    c_tags = _extract_str_list(raw_c.get("tags"))
                    c_priv = bool(
                        ep_priv
                        or c_vis in _PRIVATE_VISIBILITIES
                        or _truthy(raw_c.get("private"))
                        or _truthy(raw_c.get("is_private"))
                        or _truthy(raw_c.get("local_private"))
                        or _rel_matches_private_prefix(aud_rel, priv_rels_list, policy)
                        or cns_privacy.card_matches_private_policy(
                            visibility=c_vis_raw,
                            stream_id=str(raw_c.get("stream") or "") or None,
                            tags=c_tags,
                            card_meta=raw_c,
                            policy=policy,
                            repo_root=root,
                        )
                    )
                    if use_viewer:
                        cl_explicit_lp = bool(
                            ep_scope == "local_private"
                            or _truthy(raw_c.get("private"))
                            or _truthy(raw_c.get("is_private"))
                            or _truthy(raw_c.get("local_private"))
                            or c_vis_raw in ("private", "local_private", "internal")
                            or _rel_matches_private_prefix(aud_rel, priv_rels_list, policy)
                        )
                        cl_scope = _derive_coverage_scope(
                            explicit_scope=raw_c.get("scope_id") or None,
                            visibility=raw_c.get("visibility"),
                            is_local_private=cl_explicit_lp,
                            parent_scope=ep_scope,
                        )
                        cl_sidecar = _sidecar_scope_lookup(sidecar_scope_map, aud_rel)
                        if cl_sidecar:
                            cl_scope = cs_git_cov._clamp_boundary_scope(
                                cl_scope, _norm_scope_preserving_conflict(cl_sidecar, cs_git_cov)
                            )
                        if cl_scope in ("public", "repo_private"):
                            try:
                                cl_pol_lp = bool(
                                    cns_privacy.card_has_local_private_policy(
                                        raw_c,
                                        root,
                                        epic_root=ep.root,
                                        tags=c_tags,
                                        policy=policy,
                                    )
                                )
                            except Exception:  # noqa: BLE001 — fail closed on privacy policy check errors
                                cl_pol_lp = True
                            if cl_pol_lp:
                                cl_scope = "local_private"
                            elif c_priv and cl_scope == "public":
                                cl_scope = "repo_private"
                        if (exclude_private and c_priv) or not _viewer_can_see_scope(eff_viewer, cl_scope, cs_git_cov):
                            continue
                        c_priv = bool(c_priv or cl_scope != "public")
                    else:
                        if exclude_private and c_priv:
                            continue
                    if _truthy(raw_c.get("archived")) or _truthy(raw_c.get("trashed")):
                        continue
                    c_copy = dict(raw_c)
                    if not c_copy.get("updated") and reg_updated:
                        c_copy["_registry_updated"] = reg_updated
                    cuid = f"{ep.name}/claim/{c_copy['id']}"
                    allowed_claim_uids.add(cuid)
                    allowed_claim_ids_global[str(c_copy["id"])].add(cuid)
                    kept_claims.append((c_copy, aud_rel, c_priv))

        epic_payloads.append(
            {
                "ep": ep,
                "ep_rel": ep_rel,
                "ep_priv": ep_priv,
                "matches_filter": matches_filter,
                "cards": kept_cards,
                "decisions": kept_decisions,
                "dec_path": dec_path,
                "claims": kept_claims,
                "audit_dir": audit_dir,
            }
        )

    def _resolve_card_or_claim_uid(raw_ref: str, src_epic: str) -> str | None:
        clean = str(raw_ref or "").strip()
        if not clean:
            return None
        if "/" in clean:
            if clean in allowed_card_uids:
                return clean
            if clean in allowed_claim_uids:
                return clean
            parts = clean.split("/")
            if len(parts) == 2:
                ep_p, id_p = parts[0].strip(), parts[1].strip()
                if f"{ep_p}/{id_p}" in allowed_card_uids:
                    return f"{ep_p}/{id_p}"
                if f"{ep_p}/claim/{id_p}" in allowed_claim_uids:
                    return f"{ep_p}/claim/{id_p}"
        if f"{src_epic}/{clean}" in allowed_card_uids:
            return f"{src_epic}/{clean}"
        if f"{src_epic}/claim/{clean}" in allowed_claim_uids:
            return f"{src_epic}/claim/{clean}"
        cands = sorted(allowed_card_ids_global.get(clean, ()))
        if len(cands) == 1:
            return cands[0]
        cl_cands = sorted(allowed_claim_ids_global.get(clean, ()))
        if len(cl_cands) == 1:
            return cl_cands[0]
        return None

    def _resolve_decision_uid(raw_ref: str, src_epic: str) -> str | None:
        clean = str(raw_ref or "").strip()
        if not clean:
            return None
        if "/" in clean and clean in allowed_decision_uids:
            return clean
        if f"{src_epic}/{clean}" in allowed_decision_uids:
            return f"{src_epic}/{clean}"
        cands = sorted(allowed_decision_ids_global.get(clean, ()))
        return cands[0] if len(cands) == 1 else None

    def _spec_path_is_allowed_public(spec_path: Path) -> bool:
        if not eff_excl_private:
            return True
        if not _is_safe_path_in_root(spec_path, root=root, real_root=real_root):
            return False
        res = Path(os.path.realpath(str(spec_path)))
        if res in private_spec_paths:
            return False
        try:
            rel = res.relative_to(real_root).as_posix()
        except ValueError:
            return False
        if _rel_matches_private_prefix(rel, priv_rels_list, policy):
            private_spec_paths.add(res)
            return False
        try:
            fm_txt, _b, _n = epic_mod.split_front_matter(spec_path.read_text(encoding="utf-8", errors="replace"))
            if fm_txt:
                loaded = cns_config.yaml_safe_load(fm_txt)
                if isinstance(loaded, dict):
                    svis = str(loaded.get("visibility") or "").strip().lower()
                    if (
                        svis in _PRIVATE_VISIBILITIES
                        or _truthy(loaded.get("private"))
                        or _truthy(loaded.get("is_private"))
                        or _truthy(loaded.get("local_private"))
                    ):
                        private_spec_paths.add(res)
                        return False
                    stags = _extract_str_list(loaded.get("tags"))
                    if cns_privacy.card_matches_private_policy(
                        visibility=svis or None,
                        stream_id=str(loaded.get("stream") or "") or None,
                        tags=stags,
                        card_meta=loaded,
                        policy=policy,
                        repo_root=root,
                    ):
                        private_spec_paths.add(res)
                        return False
        except Exception:  # noqa: BLE001
            pass
        return True

    # Pass 2: build reverse dependency graph across ALL allowed records for downstream_impact_count.
    reverse_edges: dict[str, set[str]] = collections.defaultdict(set)
    for ep_data in epic_payloads:
        ep = ep_data["ep"]
        for card, _rel, _priv in ep_data["cards"]:
            src_uid = f"{ep.name}/{card.id}"
            for ref in (*card.lst("depends_on"), *card.lst("derives_from"), *card.lst("supports"), *card.lst("supersedes")):
                target = _resolve_card_or_claim_uid(ref, ep.name)
                if target and target != src_uid:
                    reverse_edges[target].add(src_uid)
            for did in card.lst("decisions"):
                target_d = _resolve_decision_uid(did, ep.name)
                if target_d and target_d != src_uid:
                    reverse_edges[target_d].add(src_uid)
            for gref in card.lst("governs"):
                target_g = _resolve_card_or_claim_uid(gref, ep.name)
                if target_g and target_g != src_uid:
                    reverse_edges[src_uid].add(target_g)
        for dec, _drel, _eff_st, _priv in ep_data["decisions"]:
            d_uid = f"{ep.name}/{dec.id}"
            for sid in (*dec.supersedes(), *dec.amends()):
                target_d = _resolve_decision_uid(sid, ep.name)
                if target_d and target_d != d_uid:
                    reverse_edges[target_d].add(d_uid)
        for claim, _crel, _priv in ep_data["claims"]:
            c_uid = f"{ep.name}/claim/{claim['id']}"
            for dep in _extract_str_list(claim.get("depends_on")):
                target_c = _resolve_card_or_claim_uid(dep, ep.name)
                if target_c and target_c != c_uid:
                    reverse_edges[target_c].add(c_uid)

    def _downstream_impact_count(uid: str) -> int:
        seen = {uid}
        q = collections.deque([uid])
        while q:
            cur = q.popleft()
            for nxt in reverse_edges.get(cur, ()):
                if nxt not in seen:
                    seen.add(nxt)
                    q.append(nxt)
        return max(0, len(seen) - 1)

    # Pass 3: evaluate Outputs O inside epic_filter scope.
    outputs_total = 0
    linked_count = 0
    stale_links = 0
    excluded_drafts = 0
    unlinked_items: list[dict[str, Any]] = []
    by_kind: dict[str, dict[str, int]] = {
        k: {"total": 0, "linked": 0, "unlinked": 0}
        for k in ("card", "ledger", "decision", "claim")
    }
    section_cache: dict[tuple[str, str], str] = {}
    source_cache: dict[str, str] = {}

    for ep_data in epic_payloads:
        if not ep_data["matches_filter"]:
            continue
        ep = ep_data["ep"]

        # (a) Cards & ledger/claim cards
        for card, card_rel, is_priv in ep_data["cards"]:
            status = (card.status or "todo").strip().lower()
            kind = (card.opt("kind") or "").strip().lower()
            if not kind and epic_mod.is_ledger_card(card, repo_root=root):
                kind = "ledger"
            norm_meta = dict(card.meta)
            norm_meta["status"] = status
            rev_status = cns_review.normalize_review_status(norm_meta)

            if rev_status == "draft" or status == "draft" or kind in ("draft", "draft_note"):
                excluded_drafts += 1
                continue
            if status in _EXCLUDED_CARD_STATUSES:
                continue

            is_output = (status in _OUTPUT_DONE_STATUSES) or (kind in _OUTPUT_CARD_KINDS)
            if not is_output:
                continue

            kind_bucket = "ledger" if kind == "ledger" else ("claim" if kind == "claim" else "card")
            outputs_total += 1
            by_kind[kind_bucket]["total"] += 1
            uid = f"{ep.name}/{card.id}"

            stale_reasons = _card_stale_reasons(card, ep, root=root, real_root=real_root)
            has_nonempty_evidence = bool([e for e in card.lst("evidence") if _clean_nonempty(e)]) or bool(card.evidence_hashes)
            has_resolving_edge = False
            if not has_nonempty_evidence:
                for sref in card.lst("spec"):
                    doc_part, _sec = epic_mod.parse_spec_ref(sref)
                    if not doc_part:
                        continue
                    cand_p, err = epic_mod.resolve_doc(ep, doc_part)
                    if err is None and cand_p is not None and _spec_path_is_allowed_public(cand_p):
                        has_resolving_edge = True
                        break
            if not has_nonempty_evidence and not has_resolving_edge:
                for did in card.lst("decisions"):
                    if _resolve_decision_uid(did, ep.name):
                        has_resolving_edge = True
                        break
            if not has_nonempty_evidence and not has_resolving_edge:
                for rel_key in ("derives_from", "supports"):
                    for ref in card.lst(rel_key):
                        if _resolve_card_or_claim_uid(ref, ep.name):
                            has_resolving_edge = True
                            break
                    if has_resolving_edge:
                        break
            if not has_nonempty_evidence and not has_resolving_edge:
                for op in cns_board.normalize_owned_paths(card.lst("owns_paths")):
                    if _owns_path_resolves(
                        op,
                        root=root,
                        real_root=real_root,
                        exclude_private=eff_excl_private,
                        priv_rels=priv_rels_list,
                        policy=policy,
                    ):
                        has_resolving_edge = True
                        break

            is_linked = bool((has_nonempty_evidence or has_resolving_edge) and not stale_reasons)
            if is_linked:
                linked_count += 1
                by_kind[kind_bucket]["linked"] += 1
                continue

            by_kind[kind_bucket]["unlinked"] += 1
            if stale_reasons:
                stale_links += 1
                tier_rank = _TIER_STALE_BINDING
                reasons = stale_reasons
            elif status in _OUTPUT_DONE_STATUSES:
                tier_rank = _TIER_DONE_DECISION_UNLINKED
                reasons = ["no_provenance_anchor"]
            else:
                tier_rank = _TIER_OPEN_CLAIM
                reasons = ["open_claim_unlinked"]

            if card.path is None:
                fallback_ep = 0.0
            else:
                try:
                    fallback_ep = card.path.stat().st_mtime
                except OSError:
                    fallback_ep = 0.0
            updated_epoch = _parse_output_epoch(
                card.opt("updated") or card.opt("completed") or card.opt("claimed_at") or card.opt("started") or card.opt("created"),
                fallback=fallback_ep,
            )
            sev = (epic_mod.bug_severity(card) or "").strip().upper()
            unlinked_items.append(
                {
                    "uid": uid,
                    "kind": kind_bucket,
                    "epic_id": ep.name,
                    "id": card.id,
                    "title": " ".join((card.title or card.id).split()),
                    "status": status,
                    "severity": sev,
                    "severity_rank": _SEVERITY_RANK.get(sev, 4),
                    "tier": _TIER_LABELS[tier_rank],
                    "tier_rank": tier_rank,
                    "reasons": reasons,
                    "downstream_impact_count": _downstream_impact_count(uid),
                    "updated_epoch": float(updated_epoch),
                    "path": card_rel,
                    "private": bool(is_priv),
                }
            )

        # (b) Standing / active decisions
        dec_path = ep_data["dec_path"]
        try:
            dec_fallback_ep = dec_path.stat().st_mtime if dec_path.exists() else 0.0
        except OSError:
            dec_fallback_ep = 0.0

        for dec, dec_rel, eff_st, is_priv in ep_data["decisions"]:
            dec_rev = dec.field_norm("review_status").strip().strip("*_`").lower()
            if dec_rev == "draft" or eff_st == "draft":
                excluded_drafts += 1
                continue
            if eff_st in _EXCLUDED_DECISION_STATUSES:
                continue

            outputs_total += 1
            by_kind["decision"]["total"] += 1
            duid = f"{ep.name}/{dec.id}"

            stale_reasons: list[str] = []
            for fkey in ("binding_status", "index_status", "provenance_status"):
                fval = dec.field_norm(fkey).strip().strip("*_`").upper()
                if fval in _STALE_FLAG_TOKENS:
                    stale_reasons.append(f"{fkey}:{fval}")
            if dec.flag("stale"):
                stale_reasons.append("stale_flag")
            dec_tags = [t.strip().upper() for t in re.split(r"[,\s]+", dec.field_norm("tags").strip("[]")) if t.strip()]
            for dt in dec_tags:
                if dt in _STALE_FLAG_TOKENS:
                    stale_reasons.append(f"tag:{dt}")

            has_ev_or_src = bool(_clean_nonempty(dec.field_norm("evidence")) or _clean_nonempty(dec.field_norm("source")))
            has_edge = any(_resolve_decision_uid(ref, ep.name) for ref in (*dec.supersedes(), *dec.amends()))
            is_linked = bool((has_ev_or_src or has_edge) and not stale_reasons)
            if is_linked:
                linked_count += 1
                by_kind["decision"]["linked"] += 1
                continue

            by_kind["decision"]["unlinked"] += 1
            if stale_reasons:
                stale_links += 1
                tier_rank = _TIER_STALE_BINDING
                reasons = stale_reasons
            else:
                tier_rank = _TIER_DONE_DECISION_UNLINKED
                reasons = ["no_provenance_anchor"]

            updated_epoch = _parse_output_epoch(
                dec.field_norm("date/time (ET)") or dec.field_norm("date/time") or dec.field_norm("date") or dec.field_norm("updated") or dec.field_norm("created"),
                fallback=dec_fallback_ep,
            )
            sev = dec.field_norm("severity").strip().strip("*_`").upper()
            unlinked_items.append(
                {
                    "uid": duid,
                    "kind": "decision",
                    "epic_id": ep.name,
                    "id": dec.id,
                    "title": " ".join((dec.title or dec.id).split()),
                    "status": eff_st,
                    "severity": sev if sev in _SEVERITY_RANK else "",
                    "severity_rank": _SEVERITY_RANK.get(sev, 4),
                    "tier": _TIER_LABELS[tier_rank],
                    "tier_rank": tier_rank,
                    "reasons": reasons,
                    "downstream_impact_count": _downstream_impact_count(duid),
                    "updated_epoch": float(updated_epoch),
                    "path": dec_rel,
                    "private": bool(is_priv),
                }
            )

        # (c) knowledge.py claim records (claims.yaml / AUTHORITY.json)
        claims_file = ep_data["audit_dir"] / "claims.yaml"
        try:
            claim_fallback_ep = claims_file.stat().st_mtime if claims_file.exists() else 0.0
        except OSError:
            claim_fallback_ep = 0.0

        for claim, aud_rel, is_priv in ep_data["claims"]:
            c_status = str(claim.get("status") or "").strip().lower()
            c_verdict = str(claim.get("verdict") or "").strip().lower()
            c_rev = str(claim.get("review_status") or "").strip().lower()
            if c_rev == "draft" or c_status == "draft":
                excluded_drafts += 1
                continue
            if c_status in _EXCLUDED_CARD_STATUSES or c_verdict in ("dropped", "rejected"):
                continue

            outputs_total += 1
            by_kind["claim"]["total"] += 1
            cid = str(claim["id"])
            cuid = f"{ep.name}/claim/{cid}"

            refs = claim.get("refs") if isinstance(claim.get("refs"), list) else []
            binding_problems: list[str] = []
            for ref in refs:
                if not isinstance(ref, dict):
                    binding_problems.append("NEEDS_REVIEW:invalid_ref")
                    continue
                try:
                    rpath = cs.safe(ep.root, ref["path"])
                    key = (str(rpath), ref["heading"])
                    if key not in section_cache:
                        if str(rpath) not in source_cache:
                            source_cache[str(rpath)] = rpath.read_bytes().decode("utf-8")
                        section_cache[key] = cs.sha(cs.section(source_cache[str(rpath)], ref["heading"]).encode("utf-8"))
                    if section_cache[key] != ref["sha256"]:
                        binding_problems.append(f"NEEDS_REVIEW:stale:{ref['path']}/{ref['heading']}")
                except (OSError, ValueError, KeyError) as exc:
                    binding_problems.append(f"NEEDS_REVIEW:{exc}")

            explicit_bs = str(claim.get("binding_status") or "").strip().upper()
            if explicit_bs == "NEEDS_REVIEW" and not binding_problems:
                binding_problems.append("NEEDS_REVIEW:explicit")

            binding_status = "NEEDS_REVIEW" if binding_problems else "CURRENT"
            is_linked = len(refs) > 0 and binding_status == "CURRENT"
            if is_linked:
                linked_count += 1
                by_kind["claim"]["linked"] += 1
                continue

            by_kind["claim"]["unlinked"] += 1
            if binding_problems:
                stale_links += 1
                tier_rank = _TIER_STALE_BINDING
                reasons = binding_problems
            else:
                tier_rank = _TIER_OPEN_CLAIM
                reasons = ["no_claim_refs"]

            updated_epoch = _parse_output_epoch(
                claim.get("updated") or claim.get("_registry_updated"),
                fallback=claim_fallback_ep,
            )
            sev = str(claim.get("severity") or "").strip().upper()
            unlinked_items.append(
                {
                    "uid": cuid,
                    "kind": "claim",
                    "epic_id": ep.name,
                    "id": cid,
                    "title": " ".join(str(claim.get("title") or cid).split()),
                    "status": c_verdict or c_status or "open",
                    "severity": sev if sev in _SEVERITY_RANK else "",
                    "severity_rank": _SEVERITY_RANK.get(sev, 4),
                    "tier": _TIER_LABELS[tier_rank],
                    "tier_rank": tier_rank,
                    "reasons": reasons,
                    "downstream_impact_count": _downstream_impact_count(cuid),
                    "updated_epoch": float(updated_epoch),
                    "path": aud_rel,
                    "private": bool(is_priv),
                }
            )

    unlinked_items.sort(
        key=lambda item: (
            int(item["tier_rank"]),
            int(item["severity_rank"]),
            -int(item["downstream_impact_count"]),
            -float(item["updated_epoch"]),
            str(item["uid"]),
        )
    )
    unlinked_total = len(unlinked_items)
    coverage_pct = 100.0 if outputs_total == 0 else round(100.0 * linked_count / outputs_total, 2)
    unlinked_tail = [
        {k: v for k, v in item.items() if k not in ("severity_rank", "tier_rank")}
        for item in unlinked_items[:eff_limit]
    ]

    return {
        "ok": True,
        "repo": str(root),
        "epic_filter": epic_filter,
        "exclude_private": bool(exclude_private),
        "outputs_total": outputs_total,
        "linked_count": linked_count,
        "unlinked_total": unlinked_total,
        "stale_links": stale_links,
        "excluded_drafts": excluded_drafts,
        "coverage_pct": coverage_pct,
        "limit": eff_limit,
        "truncated": unlinked_total > eff_limit,
        "unlinked_tail": unlinked_tail,
        "by_kind": by_kind,
        "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 2),
    }


def format_provenance_coverage_text(report: dict[str, Any]) -> str:
    """Format a ``compute_provenance_coverage()`` report for clean CLI display."""
    cov = float(report.get("coverage_pct", 100.0))
    linked = int(report.get("linked_count", 0))
    total = int(report.get("outputs_total", 0))
    stale = int(report.get("stale_links", 0))
    drafts = int(report.get("excluded_drafts", 0))
    unlinked_total = int(report.get("unlinked_total", 0))
    scope_parts: list[str] = []
    if report.get("epic_filter"):
        scope_parts.append(f"epic={cns_security.sanitize_untrusted_text(str(report['epic_filter']))}")
    if report.get("exclude_private"):
        scope_parts.append("exclude_private=true")
    scope_suffix = f" ({', '.join(scope_parts)})" if scope_parts else ""
    lines = [
        f"cns knowledge coverage{scope_suffix}: {cov:.2f}% ({linked}/{total} linked · "
        f"unlinked={unlinked_total} · stale_links={stale} · excluded_drafts={drafts})"
    ]
    by_kind = report.get("by_kind") or {}
    kind_parts = [
        f"{k}={int(v.get('linked', 0))}/{int(v.get('total', 0))}"
        for k, v in by_kind.items()
        if isinstance(v, dict) and int(v.get("total", 0)) > 0
    ]
    if kind_parts:
        lines.append("By kind: " + " | ".join(kind_parts))

    tail = report.get("unlinked_tail") or []
    if not tail:
        lines.append("All outputs have valid provenance links.")
        return "\n".join(lines)

    lines.append(f"Top unlinked outputs ({len(tail)} of {unlinked_total}):")
    for item in tail:
        uid = cns_security.sanitize_untrusted_text(str(item.get("uid") or ""))
        kind = cns_security.sanitize_untrusted_text(str(item.get("kind") or ""))
        tier = cns_security.sanitize_untrusted_text(str(item.get("tier") or ""))
        sev = cns_security.sanitize_untrusted_text(str(item.get("severity") or "-"))
        impact_n = int(item.get("downstream_impact_count", 0))
        title = " ".join(cns_security.sanitize_untrusted_text(str(item.get("title") or "")).split())
        if len(title) > 64:
            title = title[:61].rstrip() + "..."
        reasons = ", ".join(
            cns_security.sanitize_untrusted_text(str(r)) for r in (item.get("reasons") or [])
        )
        lines.append(
            f"- {uid} [{kind} | {tier} | sev={sev} | impact={impact_n}] {title}"
            + (f" ({reasons})" if reasons else "")
        )
    if report.get("truncated"):
        lines.append(f"... ({unlinked_total - len(tail)} more unlinked item(s); pass --limit to show more)")
    return "\n".join(lines)


def main():
    p=argparse.ArgumentParser();p.add_argument('command',choices=['inventory','query','impact','validate']);p.add_argument('--config');p.add_argument('--root');p.add_argument('--out');p.add_argument('--include',nargs='*');p.add_argument('--query',default='');p.add_argument('--offset',type=int,default=0);p.add_argument('--limit',type=int,default=10);a=p.parse_args()
    if a.offset<0 or not 1<=a.limit<=50:raise ValueError('offset >= 0 and limit 1..50 required')
    if a.command=='inventory':r=inventory(a.root,a.out,a.include)
    else:
        g=load(a.config)
        if a.command=='query':r=brief(g,a.query,a.offset,a.limit)
        elif a.command=='impact':r={'affected':impact(g,[a.query]),'caution':g['caution']}
        else:r={'records':len(g['records']),'edges':len(g['edges']),'problems':g['problems'],'notices':g['notices'],'legacy_context_links':g['legacy_unversioned_review_context']}
    print(json.dumps(r,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
