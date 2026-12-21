# Universal Cloud & Remote Agents Pack (Antigravity Remote, Claude Cloud, Codex Cloud, Cursor Cloud, Copilot Agent, Devin & OpenHands) — Decisions

Append-only. One entry per ruling, newest last: `## D-YYYYMMDD-NN — title`, then the seven fields below. Record a decision here before or with the chat reply that announces it. Never edit or remove an entry; to change one, append a new entry with `Supersedes: D-...` (`epic.py validate` checks this against git). The title names the decision (a date alone is not a title), and `decision` states it.

```markdown
## D-YYYYMMDD-NN — Short title that names the decision

- **date/time (ET):** YYYY-MM-DD HH:MM
- **by:** Project Owner | Orchestrator | <agent id>
- **decision:** What was decided, in full.
- **verbatim:** Project Owner's exact words, or `none recorded`.
- **rationale:** Why.
- **supersedes:** [] or D-YYYYMMDD-NN
- **amends:** [] or D-YYYYMMDD-NN (a partial correction; the earlier entry stays)
- **standing:** true when this is a freeze, an approved architecture, or a spending line that belongs under STANDING RULINGS OF PROJECT OWNER in STATE.md
- **reviewed_by_owner:** yes when Project Owner has explicitly accepted a delegated ruling that amends or supersedes a standing one
- **source:** Where it came from (chat time, spec section, evidence file).
```

Optional fields, written the same way: `amends`, `standing: true` (a freeze, an approved architecture, or a spending line) and `reviewed_by_owner: yes` (Project Owner has accepted a delegated change to a standing ruling). Before appending by hand, read the real last lines of the file and add after the final line; searching for the last `## D-` heading and inserting after its last matched field splits the previous entry and reads as an edit of a committed decision.

Open questions for a person are not entries here: put them on the card they block (`awaiting: owner` and a `question` line), where `STATE.md` shows them.

## D-20261220-01 — Mode B cloud_worker Strict 14-Tool Allowlist & Card-Only Cloud PR Mode

- **date/time (ET):** 2026-12-20 23:14
- **by:** Orchestrator
- **decision:** Enforce Card-Only / No-STATE-Mutation Cloud PR Mode (cloud branches commit only `owns_paths` + `_cns/work/<CARD_ID>.md` + `<epic>/evidence/verify-<CARD_ID>.log`; never `cns state`/`render`/`checkpoint`) and restrict the `cloud_worker` HTTP MCP profile to a strict 14-tool allowlist (10 viewer-scoped reads + 4 gitignored coordination/telemetry writes: `cns_board_post`, `cns_followon_add`, `cns_usage_record`, `cns_request_human_permission`), excluding `HUMAN_ONLY_ESCAPE_TOOLS`, host `_cns/work/*` mutators, `cns_inbox_add`, `cns_new_card`/`cns_bug`, `cns_checkpoint`, `cns_extensions`, and `prompts/get`, while keeping `CORE_PROFILE_TOOLS` strictly at `20` tools (`88` total).
- **verbatim:** none recorded
- **rationale:** Phase 0 Crucible (`@crucible-sec`, `@crucible-git`) proved that GitHub ignores `.gitattributes` custom merge drivers and that host HTTP MCP `cns_claim`/`cns_release` mutates the host laptop's `_cns/work/<ID>.md`, creating split-brain conflicts against the cloud VM's Git PR branch.
- **supersedes:** []
- **amends:** []
- **standing:** false
- **source:** Phase 0 Crucible board #6, #8, #10; `059_001_CLD` §2.1–§2.2

## D-20261220-02 — Monotonic HTTP Profile Ceiling Clamping, 2-Layer Token Auto-Revocation & Solo-Mode Fencing

- **date/time (ET):** 2026-12-20 23:14
- **by:** Orchestrator
- **decision:** Replace strict `entry_profile == server_profile` equality in `cns_mcp_http.py` with monotonic ceiling clamping (`cloud_worker <= core <= cos <= full`), require `60 <= ttl_seconds <= 86400` (default `4h`) + `repo_root_sha256` + mandatory non-empty `allowed_scopes` + canonical `(epic, card_id)` binding on `cloud_worker` tokens, enforce 2-layer auto-revocation (O(1) read-time card-status check on `verify_mcp_http_bearer()` + write-time hooks outside `epic_lock` in `release_card`/`run_checkpoint`/`archive`/`trash`), and force `trust_tier="unverified_peer"` / `<untrusted_cloud_worker>` XML fencing (`tool="mcp-cloud-worker"`) and `untrusted_runner_stdout` on cloud board/follow-on writes even in `solo` mode.
- **verbatim:** none recorded
- **rationale:** Phase 0 Crucible (`@crucible-sec`) found that default `--profile core` HTTP servers would reject `cloud_worker` tokens with `403`, merged cloud PRs bypass local `cns release`, and solo-mode `compute_trust_tier()` otherwise marks cloud board posts `local_self`.
- **supersedes:** []
- **amends:** []
- **standing:** false
- **source:** Phase 0 Crucible board #8, #10; `059_001_CLD` §2.1

## D-20261220-03 — Static Packaged `cns_templates/cloud/cloud_setup.sh`, Storage SPI I/O & Air-Gapped YAML Parity

- **date/time (ET):** 2026-12-20 23:14
- **by:** Orchestrator
- **decision:** Ship the portable POSIX `#!/bin/sh` bootstrap script at `framework/cns_templates/cloud/cloud_setup.sh` inside `REQUIRED_PACKAGED_RUNTIME_ASSETS` (hashed into v2.7.0 `CNS_MANIFEST.json`, NOT `CORE_REQUIRED_EOS_FILES`, preserving pre-v2.7.0 repo compatibility); default `cns cloud init` to runtime `$HOME` (`0600`) Mode B MCP registration (writing repo MCP configs only with explicit `--write-repo-mcp --mcp-url https://...` and refining `cns_trust.py` for pure `https://` env-var-only entries); route all `cns_cloud.py` / `cns_cloud_brief.py` I/O through `cns_storage.StoreRegistry`; and add `MarkedYAMLError` + `safe_load_all` to `cns_yaml_fallback.py` for PyYAML-free Mode A containers.
- **verbatim:** none recorded
- **rationale:** Phase 0 Crucible (`@crucible-adapters`, `@crucible-qa-ux`) proved an un-manifested `cns/cloud_setup.sh` trips `DOC-04`, adding it to `CORE_REQUIRED_EOS_FILES` breaks pre-v2.7.0 repos, `cns_privacy.py:3753` crashes without `MarkedYAMLError` when `PyYAML` is absent, and `check_storage_spi_persistence_ratchet` enforces `0` raw/atomic writes on new modules.
- **supersedes:** []
- **amends:** []
- **standing:** false
- **source:** Phase 0 Crucible board #5, #7, #11; `059_001_CLD` §2.3

## D-20261220-04 — Real CLI Runner Presets, `CLOUD_DISPATCHED` Terminal Journal Phase & Cloud FinOps Floor

- **date/time (ET):** 2026-12-20 23:14
- **by:** Orchestrator
- **decision:** Fix local `antigravity` builtin runner from invalid `("agy", "run")` to `("agy", "--print", "--output-format", "json")`; wire opt-in (`autopilot.allow_cloud_runners: false` default) cloud presets matching probed live CLIs (`antigravity-remote`, `claude-cloud`, `codex-cloud` using `codex cloud exec --env <ENV_ID>`, and `cursor-cloud` disabled by default pending non-interactive wrapper); monotonically force `execution_env="cloud"` on cloud CLI flags; add `CLOUD_DISPATCHED` to `JOURNAL_PHASES` + `JOURNAL_TERMINAL_PHASES` so async remote submits hold `in_progress` + remote CAS leases without false `empty_diff` or crash-reconciler rewinds; and apply `$2.00` cloud reservation floor + `max_cloud_dispatches_per_hour=4` with `execution_env`/`cloud_provider` FinOps plumbing.
- **verbatim:** none recorded
- **rationale:** Live CLI probes (`agy 1.5.31`, `claude 2.1.325`, `codex 0.166.0`, `cursor-agent 2026.01.23`) and Phase 0 Crucible (`@crucible-adapters`, `@crucible-qa-ux`) caught invalid CLI flags, the `empty_diff` rewind loop, and crash-reconciler false rewinds on remote job submission.
- **supersedes:** []
- **amends:** []
- **standing:** false
- **source:** Local CLI probes; Phase 0 Crucible board #5, #7, #11, #13; `059_001_CLD` §1, §2.3

## D-20261220-05 — Squash/Rebase v2 Receipt Equivalence & Opt-In CLI Remote CAS Lease Wiring

- **date/time (ET):** 2026-12-20 23:14
- **by:** Orchestrator
- **decision:** Upgrade `_check_git_head_drift()` in `framework/cns_proof.py` (zero Lean signature churn) to accept newly introduced v2 receipts whose `Owned Files SHA-256` at `receipt_commit` matches byte-for-byte with zero post-commit edits to `owns_paths`, preventing GitHub Squash/Rebase false failures on parallel cloud PRs; wire `RemoteGitCasLeaseAdapter` into `epic.py claim/release` strictly on explicit `--remote-lease` or `leases.auto_acquire_on_claim: true` (preserving 0 regressions on offline `multi_user` fixtures); default cloud lease TTL to `14400s` (`4h`); and split `EPIC_059_CLD` into 8 pairwise-disjoint cards (`S1-01`..`S1-04`, `S2-01`..`S2-03`, `S3-01`) resolving the `S1-02`/`S1-03` `cns_cloud.py` overlap.
- **verbatim:** none recorded
- **rationale:** Phase 0 Crucible (`@crucible-git`, `@crucible-qa-ux`) proved GitHub Squash-Merge fails `parent_sha == rec_sha` on parallel cloud PRs and that unconditional `multi_user` remote-lease wiring would break ~25 offline test suites.
- **supersedes:** []
- **amends:** []
- **standing:** false
- **source:** Phase 0 Crucible board #5, #6, #12, #13; `059_001_CLD` §2.2, §3

## D-20261220-06 — Project Owner Approval of v2.7.0 Blueprint, Unconditional `local_private` Cloud Ban & Dashboard/Autopilot Defaults

- **date/time (ET):** 2026-12-20 23:45
- **by:** Project Owner
- **decision:** Approve SwarmCNS `v2.7.0` minor release and the 8-card pairwise-disjoint DAG (`S1-01`..`S1-04`, `S2-01`..`S2-03`, `S3-01`, including `S1-04` Squash/Rebase `Owned Files SHA-256` receipt equivalence); unconditionally forbid `local_private` on `cloud_worker` HTTP MCP tokens across both Mode A and Mode B (7-boolean 128-state `CloudWorkerTokenGateMatrix.lean`); keep Dashboard `Settings -> Cloud Agents` strictly metadata/status/revoke/copy-CLI-command with zero plaintext tokens in HTTP/DOM; keep `autopilot.allow_cloud_runners: false` by default (`CLOUD_DISPATCHED` terminal journal phase + `$2.00` cloud reservation floor + `max_cloud_dispatches_per_hour=4`), `cns cloud init` defaulting to runtime `$HOME` (`0600`) Mode B registration, and `cns brief --cloud` read-only by default (`--acquire-lease` opt-in).
- **verbatim:** "Okay, fantastic. Good work. All decisions are approved."
- **rationale:** Keeps `local_private` 100% machine-local across all cloud surfaces, prevents plaintext bearer tokens from ever touching browser DOM/HTTP, and ensures safe opt-in cloud automation defaults.
- **supersedes:** []
- **amends:** []
- **standing:** true
- **reviewed_by_owner:** yes
- **source:** Chat 2026-12-20 23:45 ET; Phase 0 Crucible blueprint approval
