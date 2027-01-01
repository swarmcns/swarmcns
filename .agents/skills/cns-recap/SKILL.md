---
name: cns-recap
description: Universal <=20-line 5-section human context recap (/recap) covering Goal, Key Decisions & Settled Battles, Open Questions & Critical Risks, Artifacts & Code Touched, and Current Frontier / Exact Next Move.
license: Apache-2.0
---

# /recap — Human Context-Reloading Brief

Reload full working context for a repo, epic, or session in under 15 seconds without walls of noise.

## 1. Fetch Live Recap

Call the read-only `cns_recap` MCP tool when available, or run:

```sh
cns recap
```

Scope to a specific epic, session, or workstream when requested:

```sh
cns recap --epic <EPIC_ID>
cns recap --session <SESSION_ID>
cns recap --workstream <NAME>
cns recap --full
```

*(Non-interactive shells may skip `~/.zshrc`; run `~/.cns/bin/cns --version` directly — do not list or glob `~/.cns/bin`. In external repos use `~/.cns/bin/cns --repo <path> recap ...`; add `--exclude-private` when sharing externally.)*

## 2. Present Cleanly (Strict `<= 20` Non-Empty Lines)

Display the recap directly in **5 concise sections** (do not bloat with raw logs or extra checklists):
1. **Goal** — north star and current status.
2. **Key Decisions & Settled Battles** — adopted choices plus rejected/superseded/rewound paths and why.
3. **Open Questions & Critical Risks** — open owner decisions, `wait-human` items, blocked cards, and high-severity risks.
4. **Artifacts & Code Touched** — grouped key paths and latest verification receipt.
5. **Current Frontier / Exact Next Move** — active/ready card(s) and next command, plus compact drill-down links.

Offer `--full` only if the user asks to expand details.
