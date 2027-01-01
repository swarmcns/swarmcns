---
description: Govern SwarmCNS v1.9.1 Constitution (Layer 0.5), 3-Choice Policy Studio mandates, DEC-* resolution/rollback, cns guard /freeze, and wait-human/archive/trash lifecycle.
---

# /cns-govern — Governance, Mandates, Decisions & Lifecycle

**CLI resolution:** `tool_path` (`cns/cns_repo_config.yaml`) -> `~/.cns/bin/cns` -> `python3 cns/epic.py` fallback. Non-interactive shells may skip `~/.zshrc`; run `~/.cns/bin/cns --version` directly — do not list or glob `~/.cns/bin`.

Target governance scope / decision / card: `$ARGUMENTS`

1. **Inspect Constitution (`Layer 0.5`) & effective governance (`L0..L4`):**
   ```sh
   cns mandate constitution
   cns mandate show
   cns mandate templates
   ```
   *(Substitute `framework/epic.py` inside the SwarmCNS source repo, or `~/.cns/bin/cns --repo <path> ...` for external/`multi_user` repos.)*
2. **3-Choice Policy Studio (`cns/mandates.yaml`):** Lint, simulate, and propose amendments without auto-activating (`mandate activate` and `mandate steer` are strictly human-only with TOCTOU SHA-256 confirmation):
   ```sh
   cns mandate lint --file cns/mandates.yaml
   cns mandate simulate --file cns/mandates.yaml --scenarios scenarios.json
   cns mandate propose-amendment --title "<title>" --layer L2 --patch patch.json --rationale "<why>"
   cns mandate activate --file cns/mandates.yaml --expected-sha256 <sha256> --confirm
   ```
3. **`DEC-*` decisions & causal rollback:** Run `--dry-run` first to inspect blast radius and obtain `preview_sha256`:
   ```sh
   cns decide list
   cns decide resolve <DEC_ID> --resolution "<summary>"
   cns decide rollback <DEC_ID> --dry-run
   cns decide rollback <DEC_ID> --confirm-sha <preview_sha256> --reason "<why>"
   ```
4. **Emergency freeze, `cns guard` / `/freeze`, cool-off & canary unlock:**
   ```sh
   cns autopilot status
   cns guard status
   cns guard freeze <path> --reason "<why>"
   cns autopilot freeze --reason "<why>"
   cns autopilot unfreeze --reason "<why>"
   cns autopilot canary-unlock --reason "<why>"
   ```
5. **Human-wait & reversible archive/trash lifecycle:**
   ```sh
   cns wait-human <CARD_ID> --epic <EPIC_DIR> --kind permission --reason "<what is needed>"
   cns resume-human <CARD_ID> --epic <EPIC_DIR> --note "<human approval>"
   cns archive <CARD_ID> --epic <EPIC_DIR> --reason "<why>"
   cns trash <CARD_ID> --epic <EPIC_DIR> --reason "<why>"
   cns purge <CARD_ID> --epic <EPIC_DIR> --confirm-purge
   ```
   *(Keep `resume-human`, `mandate activate|steer`, `decide rollback`, `autopilot freeze|unfreeze|canary-unlock`, and `purge` strictly human-only.)*
