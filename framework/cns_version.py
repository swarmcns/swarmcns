"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.15.1"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "Stream-Aware GraphRAG Recall, Federated Enclave Recall Hook & Opt-In Git-Synced CRDT Hebbian Memory",
    "highlights": [
        "Stream-Aware Recall & Ownership Scanning: _active_card_search_roots() now includes configured streams: paths (streams/*, projects/*) from cns_repo_config.yaml, fixing cns recall (GraphRAG + PPR + Hebbian + --semantic RAG) and cross-epic owns_paths checks on stream-layout repos that also contain specs/.",
        "Federated Encrypted Recall Hook: query_recall() now invokes trusted register_recall_shard_providers extensions (such as SwarmCNS Enclaves v0.3.0) when authorized on non-public, non-static queries, merging decrypted enclave hits with untrusted framing while enforcing defense-in-depth exclusion of index_mode=none vaults.",
        "Opt-In Git-Synced CRDT Hebbian Memory (cns recall --sync-hebbian & recall.hebbian_sync: true): conflict-free per-device G-Counter JSONL logs under .cns-hebbian/{public,shared}/<device>.jsonl routed through ArtifactStoreProvider, off by default for local-only repos and strictly privacy-partitioned by repo_posture.",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
