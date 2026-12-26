# SwarmCNS Hub — Fork-Safe OIDC Reporter (`Apache-2.0`)

This composite GitHub Action reports verified pull request proof packets and evaluation scores to **SwarmCNS Hub** without using `pull_request_target` or exposing secrets to fork code.

It runs in **Stage 2 (`workflow_run`)** on your repository's default branch after a zero-secret **Stage 1 (`pull_request`)** job uploads short-lived artifacts (`retention-days: 1`).

## Key Guarantees

- **Zero external dependencies:** `report.py` uses Python 3.9+ standard library only.
- **No `pull_request_target` or shell interpolation:** Never interpolates `${{ github.event.* }}` or `${{ inputs.* }}` inside `run:` blocks.
- **Strict identity & SHA binding:** Anchors contributor identity strictly to live `pr.user.id` (never `workflow_run.actor_id`), verifies `triggering_run.event == "pull_request"`, `triggering_run.path`, `base.ref == default_branch`, `workflow_run.head_sha == packet.head_sha`, and zero protected-path diffs.
- **Dual-read, clean v1 output:** Reads `cns-proof-packet.json` (preferred) or legacy `eos-proof-packet.json`, scrubbing legacy names, secrets, local paths, BiDi characters, and `PRIV-06` markers before writing `cns-hub-attestation.json`.
- **Hard size caps:** Enforces `<= 10 MiB` ZIP archive, `<= 2 MiB` per entry, `<= 768 KiB` raw JSON, and `<= 256 KiB` gzipped POST (`Content-Encoding: gzip`).
- **Sigstore provenance & CAS auto-merge:** Emits canonical `cns-hub-attestation.json` for `actions/attest-build-provenance`, checks `GET <hub-url>/api/v1/runtime-status` (`auto_merge_paused == false`) and `CNS_AUTO_MERGE_PAUSED`, enforces `bots/u<pr.user.id>/` (`100644`-only) when `auto_merge_mode: author_slot_dir`, and squash-merges strictly with `"sha": evaluated_head_sha`.

## Reference Workflow

Copy [cns-hub-report.yml](../../examples/ci/cns-hub-report.yml) to `.github/workflows/cns-hub-report.yml` and pin every third-party action to a 40-character commit SHA.

## Local Smoke Test

```bash
python3 actions/cns-hub-report/report.py --help
```

To target a staging Hub instance, pass `--hub-url` or set `CNS_HUB_URL`. Loopback `http://127.0.0.1` URLs are rejected unless `--allow-local-hub` is passed explicitly.

## License

Licensed under the [Apache License, Version 2.0](LICENSE).
