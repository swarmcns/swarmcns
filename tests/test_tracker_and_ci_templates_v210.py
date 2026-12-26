"""Offline regression tests for Dual-MCP recipe, Jira/Linear CI templates, and GitLab/Bitbucket PR Proof gates."""
from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]

DUAL_MCP_RECIPE = ROOT / "examples" / "integrations" / "dual-mcp-jira-linear.md"
JIRA_WF = ROOT / "examples" / "integrations" / "jira-jql-cns-sync.yml"
LINEAR_WF = ROOT / "examples" / "integrations" / "linear-graphql-cns-sync.yml"
GITLAB_CI = ROOT / "examples" / "ci" / "gitlab-ci-cns-proof.yml"
BITBUCKET_CI = ROOT / "examples" / "ci" / "bitbucket-pipelines-cns-proof.yml"

ALL_YAML_TEMPLATES = (JIRA_WF, LINEAR_WF, GITLAB_CI, BITBUCKET_CI)
ALL_NEW_FILES = (DUAL_MCP_RECIPE, *ALL_YAML_TEMPLATES)

SHA40_USES_RE = re.compile(r"^[^@\s]+@[0-9a-f]{40}$")
LEGACY_EOS_TOKEN_RE = re.compile(
    r"(?:\bEOS\b|eos/epic\.py|eos-ready|eos-tracker|eos-jira|eos-linear|eos\(trackers\)|epicos\.dev)",
    re.IGNORECASE,
)
INLINE_EVENT_EXPR_RE = re.compile(r"\$\{\{\s*(?:github\.event\.|inputs\.)")
INTERNAL_ID_RE = re.compile(r"\b(?:S3-0[567]|EPIC_065_HUB|EPIC_065)\b")
MD_LINK_RE = re.compile(r"\]\(([^)#\s]+)(?:#[^)\s]*)?\)")


def _iter_steps(doc: dict[str, Any]) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = []
    for job in (doc.get("jobs") or {}).values():
        if isinstance(job, dict):
            for st in job.get("steps") or []:
                if isinstance(st, dict):
                    steps.append(st)
    return steps


def _extract_embedded_python_blocks(run_script: str) -> list[str]:
    blocks: list[str] = []
    marker = "python3 - <<'PY'\n"
    idx = 0
    while True:
        start = run_script.find(marker, idx)
        if start == -1:
            break
        body_start = start + len(marker)
        end = run_script.find("\nPY", body_start)
        assert end != -1, "Unterminated python3 heredoc in workflow step"
        blocks.append(run_script[body_start:end])
        idx = end + 3
    return blocks


def test_all_four_tracker_and_ci_yaml_files_parse_cleanly() -> None:
    for path in ALL_YAML_TEMPLATES:
        assert path.is_file(), f"Missing template: {path}"
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert isinstance(doc, dict), f"Expected YAML mapping in {path.name}"


def test_zero_legacy_eos_tokens_and_zero_internal_ids_in_new_templates() -> None:
    for path in ALL_NEW_FILES:
        text = path.read_text(encoding="utf-8")
        legacy_hits = LEGACY_EOS_TOKEN_RE.findall(text)
        assert not legacy_hits, f"Legacy EOS token(s) in {path.name}: {legacy_hits}"
        internal_hits = INTERNAL_ID_RE.findall(text)
        assert not internal_hits, f"Internal ID leak in {path.name}: {internal_hits}"


def test_jira_and_linear_workflows_thin_repo_sha_pinned_doc13_clean_and_opt_in_writeback() -> None:
    cases = [
        (JIRA_WF, "jira-working-set-sync", "maxResults=25", "jira-adf", "jira"),
        (LINEAR_WF, "linear-working-set-sync", "first: 25", "linear-graphql", "linear"),
    ]
    for path, job_key, query_cap, export_fmt, provider in cases:
        raw = path.read_text(encoding="utf-8")
        doc = yaml.safe_load(raw)
        assert doc.get("permissions") == {}, f"{path.name} must set top-level permissions: {{}}"
        assert "python3 cns/epic.py" not in raw, f"{path.name} must use Thin-Repo `cns` CLI"

        job = doc["jobs"][job_key]
        assert job["concurrency"]["cancel-in-progress"] is False
        assert query_cap in raw, f"{path.name} missing working-set cap {query_cap!r}"
        assert f"cns sync plan --provider {provider}" in raw
        assert f"cns sync import --provider {provider}" in raw
        assert "--limit 25" in raw
        assert f"cns sync export-status --provider {provider}" in raw
        assert f"--format {export_fmt}" in raw
        assert "SHA-256" in raw

        # Default-off POST_PROOF_COMMENTS contract
        on_cfg = doc.get("on") or doc.get(True) or {}
        dispatch_inputs = (on_cfg.get("workflow_dispatch") or {}).get("inputs") or {}
        assert dispatch_inputs["post_proof_comments"]["default"] is False
        post_env = str((job.get("env") or {}).get("POST_PROOF_COMMENTS") or "")
        assert "'false'" in post_env, f"{path.name} POST_PROOF_COMMENTS must default to 'false'"

        steps = _iter_steps(doc)
        opt_in_steps = [st for st in steps if "env.POST_PROOF_COMMENTS == 'true'" in str(st.get("if") or "")]
        assert len(opt_in_steps) == 1, f"{path.name} must have exactly one opt-in POST_PROOF_COMMENTS step"

        # 40-char SHA pinning, DOC-13 cleanliness, and embedded Python syntax
        for step in steps:
            if "uses" in step:
                assert SHA40_USES_RE.fullmatch(str(step["uses"])), (
                    f"Unpinned action in {path.name}: {step['uses']!r}"
                )
            run_script = str(step.get("run") or "")
            if run_script:
                assert not INLINE_EVENT_EXPR_RE.search(run_script), (
                    f"DOC-13 inline event/input interpolation in `run:` of {path.name}"
                )
                for py_block in _extract_embedded_python_blocks(run_script):
                    ast.parse(py_block, filename=f"{path.name}:{step.get('name', 'step')}")


def test_gitlab_and_bitbucket_templates_use_non_shallow_checkout_and_strict_check_pr() -> None:
    gitlab_raw = GITLAB_CI.read_text(encoding="utf-8")
    gitlab_doc = yaml.safe_load(gitlab_raw)
    assert str((gitlab_doc.get("variables") or {}).get("GIT_DEPTH")) == "0"
    assert "cns check-pr" in gitlab_raw and "--strict" in gitlab_raw
    assert "CI_MERGE_REQUEST_TARGET_BRANCH_NAME" in gitlab_raw
    assert "cns-proof-packet.json" in gitlab_raw

    bitbucket_raw = BITBUCKET_CI.read_text(encoding="utf-8")
    bitbucket_doc = yaml.safe_load(bitbucket_raw)
    assert (bitbucket_doc.get("clone") or {}).get("depth") == "full"
    assert "pull-requests" in (bitbucket_doc.get("pipelines") or {})
    assert "cns check-pr" in bitbucket_raw and "--strict" in bitbucket_raw
    assert "BITBUCKET_PR_DESTINATION_BRANCH" in bitbucket_raw
    assert "cns-proof-packet.json" in bitbucket_raw


def test_dual_mcp_recipe_content_and_cross_links() -> None:
    recipe = DUAL_MCP_RECIPE.read_text(encoding="utf-8")
    for required in (
        "Atlassian Remote MCP",
        "Linear MCP",
        "SwarmCNS MCP",
        "<= 25",
        "<untrusted_external>",
        "SHA-256",
        "cns sync import",
        "cns sync export-status",
        "cns_new_card",
        "cns://proof-packets",
        "zero hosted sync servers",
        "zero third-party OAuth keys",
    ):
        assert required.lower() in recipe.lower(), f"Dual-MCP recipe missing {required!r}"

    # Verify required cross-links across docs, handbooks, FAQ, and assistant knowledge
    link_expectations = [
        (ROOT / "examples" / "integrations" / "README.md", ("dual-mcp-jira-linear.md", "jira-jql-cns-sync.yml", "linear-graphql-cns-sync.yml")),
        (ROOT / "docs" / "handbooks" / "TRACKER_AND_CRM_BRIDGE_HANDBOOK.md", ("dual-mcp-jira-linear.md", "jira-jql-cns-sync.yml", "linear-graphql-cns-sync.yml")),
        (ROOT / "docs" / "COMPARISON_MATRIX.md", ("dual-mcp-jira-linear.md", "gitlab-ci-cns-proof.yml", "bitbucket-pipelines-cns-proof.yml")),
        (ROOT / "docs" / "FAQ.md", ("dual-mcp-jira-linear.md", "jira-jql-cns-sync.yml", "linear-graphql-cns-sync.yml")),
        (ROOT / "framework" / "CNS_ASSISTANT_KNOWLEDGE.md", ("dual-mcp-jira-linear.md", "jira-jql-cns-sync.yml", "linear-graphql-cns-sync.yml", "gitlab-ci-cns-proof.yml", "bitbucket-pipelines-cns-proof.yml")),
        (ROOT / "examples" / "ci" / "README.md", ("gitlab-ci-cns-proof.yml", "bitbucket-pipelines-cns-proof.yml")),
        (ROOT / "docs" / "handbooks" / "PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md", ("gitlab-ci-cns-proof.yml", "bitbucket-pipelines-cns-proof.yml")),
        (ROOT / "docs" / "handbooks" / "IDE_PLUGINS_AND_GITHUB_BRIDGE_HANDBOOK.md", ("gitlab-ci-cns-proof.yml", "bitbucket-pipelines-cns-proof.yml")),
    ]
    for doc_path, targets in link_expectations:
        text = doc_path.read_text(encoding="utf-8")
        for target in targets:
            assert target in text, f"{doc_path.relative_to(ROOT)} missing reference to {target}"
        if doc_path.suffix == ".md":
            for rel_link in MD_LINK_RE.findall(text):
                if rel_link.startswith(("http://", "https://", "mailto:", "#")):
                    continue
                if any(t in rel_link for t in ("dual-mcp-jira-linear.md", "jira-jql-cns-sync.yml", "linear-graphql-cns-sync.yml", "gitlab-ci-cns-proof.yml", "bitbucket-pipelines-cns-proof.yml")):
                    resolved = (doc_path.parent / rel_link).resolve()
                    assert resolved.is_file(), f"Broken link {rel_link!r} in {doc_path.relative_to(ROOT)}"
