"""Pytest session isolation for EOS tests.

Prevents the developer's live host ``~/.eos/master_policy.yaml`` or global
registry from leaking into isolated test repositories unless a test explicitly
configures ``CNS_GLOBAL_HOME`` or ``CNS_MASTER_POLICY_PATH``.
"""

from __future__ import annotations

import importlib.metadata
import sys
from pathlib import Path
from typing import Any, Iterator

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_CNS_EP_GROUPS = frozenset({"swarmcns.plugins", "cns_extensions"})


@pytest.fixture(autouse=True)
def _isolate_eos_global_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    isolated_home = tmp_path / ".cns_test_global_home"
    isolated_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("CNS_GLOBAL_HOME", str(isolated_home))
    monkeypatch.delenv("EOS_GLOBAL_HOME", raising=False)
    monkeypatch.delenv("CNS_MASTER_POLICY_PATH", raising=False)
    monkeypatch.delenv("CNS_NO_PORTFOLIO_REGISTER", raising=False)
    # Isolate developer-installed external SwarmCNS plugins (e.g., swarmcns-enclaves)
    # from Core unit tests unless the test explicitly patches entry_points itself.
    _real_entry_points = importlib.metadata.entry_points

    def _isolated_entry_points(*args: Any, **kwargs: Any) -> Any:
        group = kwargs.get("group")
        if group in _CNS_EP_GROUPS:
            return ()
        res = _real_entry_points(*args, **kwargs)
        if group is not None:
            return res
        select = getattr(res, "select", None)
        if callable(select):
            class _FilteredEntryPoints:
                def select(self, **sel_kw: Any) -> Any:
                    if sel_kw.get("group") in _CNS_EP_GROUPS:
                        return ()
                    return select(**sel_kw)

                def get(self, key: str, default: Any = ()) -> Any:
                    if key in _CNS_EP_GROUPS:
                        return ()
                    return tuple(select(group=key))

                def __iter__(self) -> Any:
                    return (ep for ep in res if getattr(ep, "group", None) not in _CNS_EP_GROUPS)

            return _FilteredEntryPoints()
        if isinstance(res, dict):
            return {k: v for k, v in res.items() if k not in _CNS_EP_GROUPS}
        return res

    monkeypatch.setattr(importlib.metadata, "entry_points", _isolated_entry_points)
    cns_ext = sys.modules.get("cns_extensions")
    if cns_ext is not None and hasattr(cns_ext, "clear_extension_cache"):
        cns_ext.clear_extension_cache()
    # Prevent temporary installed-repo copies (`tmp_path/.../cns`) from staying
    # prepended to sys.path across tests under pytest-xdist `--dist worksteal`.
    orig_sys_path = list(sys.path)
    try:
        yield
    finally:
        cns_ext_end = sys.modules.get("cns_extensions")
        if cns_ext_end is not None and hasattr(cns_ext_end, "clear_extension_cache"):
            cns_ext_end.clear_extension_cache()
        tmp_prefix = str(tmp_path.resolve())
        cleaned = [p for p in sys.path if not str(p).startswith(tmp_prefix)]
        # Preserve any newly added repo-local paths while restoring original order
        for p in orig_sys_path:
            if p not in cleaned:
                cleaned.append(p)
        sys.path[:] = cleaned
        # Ensure live repo framework/ never gets shadowed by stale entries
        fw = str(_REPO_ROOT / "framework")
        if fw in sys.path and sys.path[0] != fw:
            sys.path.remove(fw)
            sys.path.insert(0, fw)
