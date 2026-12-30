# Herdr v2 Native Mod, Layout, Link Handler & HC Protocol Bridge — Plan

Stages, gates and fixed times only. Work items are cards in `work/`; refer to them by id and keep their detail out of this file. Sequencing is dependency order (`depends_on` on the cards) unless a fixed time below says otherwise.

## Stages

| Stage | Goal | Entry Condition | Exit Gate |
| :--- | :--- | :--- | :--- |
| `S1` | Native `herdr-app` mod/layout/link handler (`S1-01`) and `herdr-core` `hc` bridge/templates/installer (`S1-02`) | `INB-20261230-003` promoted and `v2.16.1` tagged on `main` | Verified receipts for `S1-01` and `S1-02` |
| `S2` | Docs, handbook, integration guide, and full offline test suite (`S2-01`) | `S1-01` and `S1-02` done | Offline pytest + `check_cns_invariants.py` PASS |
| `S3` | Cold Cross-Model `@verifier` gate, mirror sync prep, PR draft, and closeout (`S3-01`) | `S2-01` done | Cold `@verifier` `PASS (0 P0/P1/P2)` and `validate --strict` PASS |

## Gates

| Gate | Meaning (exit condition) | Cards |
| :--- | :--- | :--- |
| None | Stage completion tracked directly via card verification receipts and Cold Cross-Model `@verifier` sign-off | `S1-01`, `S1-02`, `S2-01`, `S3-01` |

## Fixed times (the only times in this plan)

| Item | Time | Rule |
| :--- | :--- | :--- |
| None | — | No external fixed deadlines |
