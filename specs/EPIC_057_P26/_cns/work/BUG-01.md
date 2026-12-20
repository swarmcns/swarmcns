---
id: BUG-01
title: "Fix find_repo_root() returning <repo>/internal when specs_root is internal/specs with internal/specs/EOS_HOME.md"
kind: bug
severity: P1
stage: BUG
lane: null
gate: null
status: todo
owner: null
owns_paths: ["framework/epic.py", "tests/test_v262_find_repo_root.py"]
depends_on: []
decisions: []
spec: []
evidence: []
tags: [bug]
created: "2026-12-20"
created_by: owner
updated: "2026-12-20"
---

# BUG-01 — Fix find_repo_root() returning <repo>/internal when specs_root is internal/specs with internal/specs/EOS_HOME.md

## Scope

Reported from Novalist (agent-exchange) on v2.6.1: find_repo_root() Pass 1 checks .git and specs/CNS_HOME.md|EOS_HOME.md in the same innermost-to-outermost loop, so a Git repo with specs_root: internal/specs and internal/specs/EOS_HOME.md resolves Epic.repo_root to <repo>/internal instead of <repo>, breaking cns verify cwd, Owned Files SHA-256, and Epic.display() relative paths. Split Pass 1 into Pass 1a (authoritative .git or explicit cns/eos/framework repo config markers) and Pass 1b (non-git specs/CNS_HOME.md|EOS_HOME.md fallback), sweep any sibling repo-root finders, and add unit tests.

## Acceptance

find_repo_root, Epic.repo_root, Epic.display, and cns verify resolve <repo> (not <repo>/internal) when specs_root: internal/specs has internal/specs/EOS_HOME.md or CNS_HOME.md; non-git workspaces with specs/CNS_HOME.md still resolve via Pass 1b; tests/test_v262_find_repo_root.py passes.

## Key facts

<Numbers, commits, paths, agent ids this work depends on or produced.>

## History

- 2026-12-20 15:20 ET — created (todo).

## Remaining

<What is left; 'none' when done.>
