# SwarmCNS `$0.00` Scale Simulation Receipt (`cns sim-scale`)

- **Generated (UTC):** `2026-12-27T06:15:52Z`
- **Seed:** `42`
- **Cost:** `$0.00` (zero LLM calls, zero network/TCP binds)
- **Overall Verdict:** `PASS`
- **Total Wall Time:** `41.497s`

## Tier Summary

| Plane | Verdict | Agents | Wall (s) | Target (s) | Key Metrics |
|---|---|---|---|---|---|
| **Tier A** (OS Procs + POSIX Pipe Barrier) | PASS | `100` (`100` PIDs) | `14.849` | `<= 45.0` | double_claims=`0`, lost_criticals=`0`, corrupt=`0`, indexed p99=`5.488ms` (spike=`63.373ms`), plain p99=`301.228ms`, flood_quarantined=`6` |
| **Tier B** (Pool `32` Procs) | PASS | `1000` virtual | `7.862` | `<= 120.0` | busy=`0`, card p95=`0.239ms`, page p95=`0.075ms`, merge_train landed=`7/8` rollback=`0.125`, digest_tokens=`194`, leaks=`0` |
| **Tier C** (Discrete-Event Slope) | PASS | `10000` | `0.484` | `<= 20.0` | cpu_slope=`0.879`, mem_slope=`0.977`, trie p99=`0.046ms`, root_tokens=`87`, leaks=`0` |

## Chaos Crash & Collision Fuzzing (`--chaos`)

| Sub-Plane | Verdict | Key Observations |
|---|---|---|
| Multi-`SIGKILL` + `cns index rebuild` | PASS | killed=`6`, cards_indexed=`10`, dup_uids=`0` |
| Clock-Skew Boundary (`60s` grace) | PASS | premature_steals=`0`, grace=`60s` |
| Corrupt JSONL Tail Truncation | PASS | valid_and_critical_preserved=`True`, partial_dropped_cleanly=`True`, corrupt_lines_reported=`0` |
| `100x` CAS Herd + Critical Flood | PASS | contenders=`100`, winners=`1`, owner_intact=`True`, overflow=`16` |

## Tier C Scaling Sweep Points

| `N` Agents | Events | CPU (s) | Peak Mem (MB) | Trie Overlap p99 (ms) | Root Tokens | `PRIV-06` Leaks |
|---|---|---|---|---|---|---|
| `100` | `104` | `0.0074` | `0.135` | `0.068` | `77` | `0` |
| `1000` | `1055` | `0.0436` | `1.128` | `0.055` | `82` | `0` |
| `10000` | `10504` | `0.4239` | `12.122` | `0.046` | `87` | `0` |
