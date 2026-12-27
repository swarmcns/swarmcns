# AWS Strands Swarm Adapter for SwarmCNS

Connects an **AWS Strands peer-to-peer swarm** to SwarmCNS using least-privilege `stdio` MCP sessions inside an isolated linked Git worktree.

## Highlights

- **Isolated worktree check:** Refuses primary checkouts when `require_linked_worktree=True`.
- **Distinct `Writer != Auditor` peers:** Pairs a `core` builder (`strands-builder`) with a `readonly` auditor (`strands-auditor`) and filters out human-only escape tools.
- **Policy-safe handoffs:** Parses `structuredContent` and halts on `needs_human` or `refused` instead of retrying or bypassing `cns/action_policy.yaml`.
- **Zero core dependencies:** Helper functions and `--dry-run` / `--self-test` run with Python stdlib only.

## Offline Verification

```sh
python3 examples/integrations/agent-frameworks/aws_strands/swarmcns_strands_swarm.py --self-test
```

```sh
python3 examples/integrations/agent-frameworks/aws_strands/swarmcns_strands_swarm.py --worktree /path/to/repo-wt-S1-01 --dry-run
```

## Optional Runtime Setup

Install AWS Strands only in your external worker environment:

```sh
pip install strands-agents mcp
```

Pair with the isolated worktree runner for secret scrubbing and `cns verify` receipt capture:

```sh
python3 examples/integrations/agent-frameworks/autopilot_worktree_runner_example.py \
  --worktree /path/to/repo-wt-S1-01 \
  --epic specs/EPIC_001_APP \
  --card S1-01 \
  --agent strands-builder \
  -- python3 examples/integrations/agent-frameworks/aws_strands/swarmcns_strands_swarm.py --worktree /path/to/repo-wt-S1-01
```
