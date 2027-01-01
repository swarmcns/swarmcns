---
description: File a BUG-* card, claim it, fix root cause + sweep sibling surfaces + add regression test, record epic.py verify receipt, and release.
---

# /cns-bug — File, Fix & Verify Bug Card

**CLI resolution:** `tool_path` (`cns/cns_repo_config.yaml`) -> `~/.cns/bin/cns` -> `python3 cns/epic.py` fallback. Non-interactive shells may skip `~/.zshrc`; run `~/.cns/bin/cns --version` directly — do not list or glob `~/.cns/bin`.

Bug description / repro: `$ARGUMENTS`

1. **File & claim `BUG-*` card** (1 `< 1s` call; `--epic` optional, never auto-picks a `status: complete` epic; cross-repo 1-liner `cns bug --repo <path> --title "..." --severity P0 --scope "..."`; quick drops get `fast_filed: true` until `epic.py triage <BUG_ID> --epic <EPIC_DIR> --acceptance "..."`):
   ```sh
   cns bug --epic <EPIC_DIR> --title "<bug summary>" --severity <P0|P1|P2|P3> --owns-paths <paths...> --scope "<repro, expected vs actual>"
   cns claim <BUG_ID> --agent <agent-id> --epic <EPIC_DIR> --owns-paths <paths...>
   ```
2. **Fix root cause & sweep:** Diagnose root cause (never mask errors), fix cleanly, sweep all sibling modules/surfaces for the same defect class, and add a focused regression test.
3. **Verify receipt, release & checkpoint:**
   ```sh
   cns verify <BUG_ID> --epic <EPIC_DIR> -- <regression-test-command>
   cns release <BUG_ID> --agent <agent-id> --status done --note "Root cause fixed + regression test verified" --epic <EPIC_DIR>
   cns checkpoint --epic <EPIC_DIR>
   ```
