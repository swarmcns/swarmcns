# S2-02 Evidence — GitHub OAuth PKCE, Edge AppSec & RS256 OIDC Attestation Pipeline

**Card:** `S2-02` (`EPIC_065_HUB`)  
**Companion Repo:** `swarmcns-hub` (`Apache-2.0`, local worktree branch — **nothing pushed**)

## Delivered Modules (`swarmcns-hub`)

- **`src/types.ts`**: Added `STAGING_GATE_KEY`, `AccountState`, `EligibilityTier`, `AuthenticatedUser`, `AuthenticatedSession`, and `VerifiedOidcClaims` bindings/types.
- **`src/lib/crypto.ts`**: Shared pure Web Crypto helpers (`sha256Bytes`, `sha256Hex`, `hmacSha256Hex`, `base64UrlEncode`/`Decode`, `base64Decode`, `randomBytesBase64Url`, `constantTimeEqual`).
- **`src/lib/hubFetch.ts`**: Frozen 5-host HTTPS SSRF allowlist (`api.github.com`, `token.actions.githubusercontent.com`, `challenges.cloudflare.com`, `export.arxiv.org`, `api.crossref.org`), blocks IPv4/IPv6/numeric IP literals, embedded creds, non-443 ports, `redirect: "manual"` with fail-closed `3xx` rejection, 10s AbortSignal timeout, streaming `<= 2 MiB` response cap, dedicated pinned `exchangeGitHubOAuthCode()` (`POST https://github.com/login/oauth/access_token` only, `<= 64 KiB` cap), and `setTestHubFetch()` honored strictly when `HUB_ENV === "test"`.
- **`src/lib/auth.ts`**:
  - GitHub OAuth PKCE (`S256`, `scope=read:user` only, immutable `github_id` anchor).
  - AES-256-GCM sealed `__Host-cns_oauth_pkce` cookie + atomic single-use D1 `webhook_deliveries` (`oauth_state:<sha256>`) replay protection.
  - Shadow-user auto-upsert (`shadow_unclaimed`) and first-login claim (`shadow_unclaimed -> active`, setting `claimed_at`) with non-destructive rename-collision safety (`<handle>-gh<github_id>`).
  - D1 SHA-256 sessions (`__Host-cns_hub_sid`, `HttpOnly; Secure; SameSite=Lax`, 7d TTL, logout revocation) + HMAC-derived per-session `csrf_token` stored hashed (`csrf_secret_hash`).
  - Fail-closed human mutation guard (`verifyHumanMutation`): exact `Origin`, strict `Sec-Fetch-Site: same-origin`, constant-time `X-Hub-CSRF`, and Turnstile siteverify via `hubFetch` (`HUB_TURNSTILE_TEST_MODE="true"` honored strictly outside `production`).
  - Staging gate middleware (`checkStagingGate`): when `HUB_STAGING_GATE_REQUIRED === "true"`, exempts only `/api/v1/health`, requiring `Cf-Access-Jwt-Assertion` (3-part JWT) or constant-time `X-Hub-Staging-Key`.
  - Per-request CSP nonce header generator (`script-src 'self' 'nonce-...'`, `img-src 'self' https://avatars.githubusercontent.com`).
- **`src/lib/oidc.ts`**:
  - Gzip-safe streaming request reader (`readBoundedAttestationBody`): enforces `<= 256 KiB` compressed wire cap and `<= 768 KiB` decompressed cap via `DecompressionStream("gzip")`, aborting mid-stream (`413`) to defeat gzip bombs.
  - Pure Web Crypto RS256 OIDC JWT verifier (`verifyGitHubOidcJwt`): strictly `alg === "RS256"` (checked before empty-signature segment check so `alg: "none"` returns `401 invalid_oidc_alg`), non-empty `kid`, JWKS fetched via `hubFetch` with 1h isolate cache (`<= 1` forced refresh/60s), exact `iss`/`aud === HUB_ORIGIN`, `exp`, `nbf`, and `now - iat <= 300s`.
- **`src/routes/attestations.ts`** (`POST /api/v1/attestations`):
  - Enforces `repository_visibility === "public"` (or staging-only `HUB_ALLOW_PRIVATE_REPOS === "true"` for `HUB_ALLOWED_ORGS`).
  - Cross-binds OIDC claims to canonical envelope, checks registered swarm `github_repo_id` and pinned `job_workflow_sha`.
  - Server-side `api.github.com` cross-check via `hubFetch` (with pure Web Crypto RS256 GitHub App JWT exchange when `GITHUB_APP_ID` / `GITHUB_APP_PRIVATE_KEY` are set): Stage 2 `in_progress` on `default_branch` (`workflow_run`), Stage 1 `completed`/`success` (`pull_request`, matching workflow path & `head_sha`), live PR `base.ref === default_branch`, `head.sha`, zero protected-path diffs (bounded pagination), and GitHub Artifact Attestations API DSSE provenance (`subject.sha256`, `run_id`, `head_sha`, `job_workflow_sha`).
  - Downgrades `self-hosted` runners to `unranked_self_hosted` (`0` Cred); supports `provisional_window_days > 0` -> `provisional`.
  - Anchors contributor strictly to live `pr.user.id` (`shadow_unclaimed` auto-upsert), writes sanitized proof to R2 `ARTIFACTS`, and executes atomic `DB.batch([...])` inserting `oidc:<jti>` into `webhook_deliveries` FIRST (`200 idempotent_replay` on duplicate; `409 attestation_conflict` on conflicting metrics).
- **`src/index.ts`**: Wired `/auth/github/start`, `/auth/github/callback`, `/auth/logout`, `/auth/me`, `POST /api/v1/attestations`, `checkStagingGate()`, and per-request nonce CSP on HTML asset responses.
- **`tests/auth_oidc.test.ts`**: Full unit + real Miniflare (ephemeral RSA-2048 keypair, `outboundService` mocking, D1 + R2) test suite covering the full OIDC, DSSE, gzip-bomb, replay/conflict, visibility/staging-gate, OAuth PKCE, shadow claim, rename collision, CSRF, Turnstile, CSP nonce, and `hubFetch` SSRF matrix.

## Sandbox Verification Results

| Check | Result |
| :--- | :--- |
| `./node_modules/.bin/tsc --noEmit` | Exit `0` (0 errors) |
| `./node_modules/.bin/tsc --noEmit --strict ... tests/auth_oidc.test.ts` | Exit `0` (0 errors) |
| `node scripts/lint-invariants.mjs` | `PASS (9 file(s) scanned, 0 violations)` |
| `esbuild` bundle (`src/index.ts`, browser ESM) | Exit `0` (`93.3kb`) |
| `esbuild` bundle (`tests/auth_oidc.test.ts`, node ESM) | Exit `0` (`54.6kb`) |
| Pure-Node Web Crypto + `node:sqlite` (`0001_init.sql`, `PRAGMA foreign_keys = ON`) end-to-end matrix | `S2-02 SANDBOX VERIFICATION: ALL ASSERTIONS PASSED` |

## Pending Coordinator Checks & Follow-On Note

- Live Miniflare TCP Vitest execution (`npm test`) is deferred to the coordinator immediately upon merge (sandboxed worker avoided loopback TCP binds and `npm install`).
- **Pre-existing cross-repo note (`actions/cns-hub-report/report.py`):** `check_runtime_status_auto_merge_allowed` reads top-level `data.get("auto_merge_paused")`, whereas `GET /api/v1/runtime-status` (from `S2-01`) returns `flags.auto_merge_paused`. Coordinator should align one side before Wave 3 end-to-end auto-merge tests.
- **Bug caught during sandbox matrix:** `verifyGitHubOidcJwt` initially rejected `alg: "none"` empty-signature JWTs as `malformed_oidc_jwt` before checking `header.alg`; fixed to verify `header.alg === "RS256"` first so it returns `401 invalid_oidc_alg`.
