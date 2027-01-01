---
name: cns-plan
description: Turn a goal into a numbered SwarmCNS Epic (EPIC_<EEE>_<XXX>) with Master Orchestration, child specs, DAG-wired cards, and validate --strict.
license: Apache-2.0
---

# /cns-plan — Plan Numbered SwarmCNS Epic & DAG

**CLI resolution:** `tool_path` (`cns/cns_repo_config.yaml`) -> `~/.cns/bin/cns` -> `python3 cns/epic.py` fallback. Non-interactive shells may skip `~/.zshrc`; run `~/.cns/bin/cns --version` directly — do not list or glob `~/.cns/bin`.

Convert a high-level goal into a numbered SwarmCNS epic with specs, DAG-wired cards, and strict validation.

## 1. Premise Interrogation (`/office-hours` Mode) & Unique Epic ID

For new product bets or ambiguous goals, run a brief `/office-hours` premise interrogation first (who is the user, what evidence proves the need, what is the simplest viable wedge, what happens if we skip it) before locking specs. Then check active and completed specs (`specs/`, `specs/COMPLETE/`) to choose the next unused `EPIC_<EEE>_<XXX>` directory and unique 3-char `<XXX>` suffix.

## 2. Bootstrap Epic & Write Specs

```sh
cns init-epic --epic specs/EPIC_<EEE>_<XXX> --id EPIC_<EEE>_<XXX> --title "<title>" --scope "<1-line scope>"
```
1. Write `<EEE>_000_<XXX>_MASTER_ORCHESTRATION.md` (architecture, gates, scope; keep live card status only in `_cns/`).
2. Write numbered child spec(s) `<EEE>_<NNN>_<XXX>_<NAME>.md` for distinct subsystems.

## 3. Create DAG-Wired Work Cards

Create compact, non-overlapping cards (or apply a blueprint via `epic.py blueprint apply <name> --epic specs/EPIC_<EEE>_<XXX>`):
```sh
cns new <CARD_ID> --epic specs/EPIC_<EEE>_<XXX> --title "<title>" --stage <STAGE> --depends-on <IDS...> --owns-paths <PATHS...> --scope "<scope + acceptance>"
```
Ensure every card has explicit `depends_on`, disjoint `owns_paths`, and testable `## Acceptance` criteria.

Before locking cards into an Epic/Spec, check for `fast_filed: true` cards (**Fast-filed · Needs Triage**; list with `epic.py backlog hygiene`): give each a deeper root-cause/Acceptance/`owns_paths` triage pass, then `epic.py triage <ID> --epic <EPIC_DIR> --acceptance "..."` (or `epic.py promote`, which clears the stamp).

## 4. Render & Validate Strictly

```sh
cns render --epic specs/EPIC_<EEE>_<XXX>
cns validate --strict --epic specs/EPIC_<EEE>_<XXX>
```
Update `specs/CNS_HOME.md` with the new epic pointer and summarize the DAG and first ready cards.
