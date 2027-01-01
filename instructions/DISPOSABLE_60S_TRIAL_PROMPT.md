# 60-Second Disposable Repo Trial — Test SwarmCNS™ With Zero Risk

Skeptical about agent coordination tools? Test SwarmCNS's **zero-ceremony background capture, instant `<= 20`-line `/recap`, and Anti-YOLO decision briefs** inside a throwaway temp folder in **60 seconds**. Your real repository, Git remotes, and global IDE settings are **never touched**.

## Terminal Trial (Copy & Paste, 60 Seconds)

Works with **Claude Code, Codex, Antigravity, Cursor**, or any shell with **Git** and **Python 3.10+**.

```sh
# 1. Create a disposable scratch repo (outside your real projects)
mkdir -p /tmp/cns-60s-trial && cd /tmp/cns-60s-trial && git init -b main
echo "# Disposable Trial" > README.md
git config user.name "Trial Dev" && git config user.email "trial@example.com"
git add README.md && git commit -m "init"

# 2. Thin-Repo init (<80 lines, zero vendored Python) + 1 epic + 1 task
cns init --repo .
cns init-epic --epic specs/EPIC_001_APP --id EPIC_001_APP --title "API Auth Refresh"
cns new S1-01 --epic specs/EPIC_001_APP --stage S1 --title "Switch tokens to RS256"

# 3. Record 1 adopted decision + 1 critical decision awaiting your choice
cns followon add --kind decision --title "Rotate prod .env signing keys for RS256 cutover" --severity P0

# 4. Run the <=20-line 5-section human recap & Anti-YOLO attention brief
cns recap --epic specs/EPIC_001_APP
cns attention

# 5. Find which session/workstream touched RS256 in <50ms locally
cns find-session "RS256"

# 6. Done — delete the disposable folder (zero trace anywhere)
cd ~ && rm -rf /tmp/cns-60s-trial
```

*(Don't have `cns` installed yet? Run `pip install swarmcns` first, or use `uvx swarmcns`.)*

---

## Agent Prompt (Paste Into Claude Code, Codex, or Antigravity)

Want your coding agent to run the 60-second trial and show you the output live without touching your real repo? Paste this single prompt:

```markdown
Run a 60-second disposable SwarmCNS trial by following https://raw.githubusercontent.com/swarmcns/swarmcns/main/instructions/DISPOSABLE_60S_TRIAL_PROMPT.md (or `instructions/DISPOSABLE_60S_TRIAL_PROMPT.md` in my local SwarmCNS checkout).
```

## Agent Instructions (Strict Sandbox Rules)

1. **Zero changes to the user's real repo or global config:**
   - Do **not** edit any file in the user's current working repository.
   - Do **not** modify `~/.cns/`, `~/.claude/`, `~/.codex/`, `~/.gemini/`, or `~/.cursor/`.
   - Do **not** run `git push` or create any remote.
2. **Create and populate a disposable temp repo (`/tmp/cns-60s-trial-<rand>`):**
   - Run `git init -b main` with an initial `README.md` commit.
   - Run `cns init --repo .` (Thin-Repo mode; fall back to `python3 <swarmcns>/framework/epic.py` if `cns` is not on `PATH`).
   - Run `cns init-epic --epic specs/EPIC_001_APP --id EPIC_001_APP --title "API Auth Refresh"`.
   - Create one task card: `cns new S1-01 --epic specs/EPIC_001_APP --stage S1 --title "Switch tokens to RS256"`.
   - Record one settled/rejected decision pair inside `specs/EPIC_001_APP/_cns/DECISIONS.md` (adopted RS256, rejected shared HS256 secret) and one open decision via `cns followon add --kind decision --title "Rotate prod .env signing keys for RS256 cutover" --severity P0`.
3. **Show the 3 core outputs verbatim (concise, scannable):**
   - `cns recap --epic specs/EPIC_001_APP` (confirm `<= 20` non-empty lines across the 5 sections: Goal, Key Decisions & Settled Battles, Open Questions & Critical Risks, Artifacts & Code Touched, Current Frontier / Exact Next Move).
   - `cns attention` (highlight the Anti-YOLO blast-radius flags `secrets` / `prod_deploy`, 2-line context, structured options, and custom 3rd-option reply hint).
   - `cns find-session "RS256"` (fast local FTS5 lookup showing the matching epic/workstream).
4. **Offer clean exit (never leave clutter without asking):**
   - Ask the user whether to delete the disposable temp folder (exact `rm -rf` path shown for confirmation) or explore the live Dashboard on it with `cns ui --repo <temp-dir>`.
