"""Regression tests for stream-path epic discovery, federated enclave recall, and CRDT Hebbian sync."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

_REPO_ROOT = Path(__file__).resolve().parent.parent
_FW = _REPO_ROOT / "framework"
if str(_FW) not in sys.path:
    sys.path.insert(0, str(_FW))

import cns_board  # noqa: E402
import cns_extensions  # noqa: E402
import cns_recall  # noqa: E402
import cns_storage  # noqa: E402


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _make_stream_repo(root: Path) -> None:
    _write(
        root / "cns" / "cns_repo_config.yaml",
        """repo_id: stream-test
privacy:
  repo_posture: private_team
streams:
  - id: notes
    title: Notes
    kind: epic_stream
    path: streams/notes/EPIC_001_NOT
    visibility: repo_private
  - id: projects
    title: Projects
    kind: epics_dir
    path: projects
    visibility: repo_private
  - id: escape_attempt
    title: Escape
    kind: epics_dir
    path: ../outside
    visibility: repo_private
  - id: abs_attempt
    title: AbsPath
    kind: epics_dir
    path: /etc/passwd
    visibility: repo_private
  - id: nul_attempt
    title: NulPath
    kind: epics_dir
    path: "bad\\x00path"
    visibility: repo_private
""",
    )
    _write(root / "specs" / "CNS_HOME.md", "# Home\n\nTop-level home doc.\n")
    _write(
        root / "streams" / "notes" / "EPIC_001_NOT" / "_cns" / "EPIC.md",
        "---\nepic_id: EPIC_001_NOT\ntitle: Notes Stream\nstatus: active\n---\n\n# Notes Stream\n",
    )
    _write(
        root / "streams" / "notes" / "EPIC_001_NOT" / "_cns" / "work" / "NOT-01.md",
        "---\nid: NOT-01\ntitle: LaunchAgent Runbook\nstatus: done\nvisibility: repo_private\n---\n\n"
        "# LaunchAgent Runbook\n\nSee PRJ-01 for Cloudflare Tunnel wiring.\n",
    )
    _write(
        root / "projects" / "EPIC_002_PRJ" / "_cns" / "EPIC.md",
        "---\nepic_id: EPIC_002_PRJ\ntitle: Infra Project\nstatus: active\n---\n\n# Infra Project\n",
    )
    _write(
        root / "projects" / "EPIC_002_PRJ" / "_cns" / "work" / "PRJ-01.md",
        "---\nid: PRJ-01\ntitle: Cloudflare Tunnel Setup\nstatus: done\nvisibility: repo_private\n"
        "depends_on:\n  - EPIC_001_NOT/NOT-01\n---\n\n"
        "# Cloudflare Tunnel Setup\n\nConnects LaunchAgent HTTP MCP securely.\n",
    )


class TestStreamAndEnclaveRecall(unittest.TestCase):
    def test_active_card_search_roots_confinement_symlinks_and_parent_pruning(self) -> None:
        with tempfile.TemporaryDirectory(prefix="cns_stream_roots_") as td:
            root = Path(td).resolve()
            _make_stream_repo(root)
            # Plant an intermediate symlink stream: link_dir -> .cns-local/private
            secret_dir = root / ".cns-local" / "private" / "EPIC_999_SEC"
            secret_dir.mkdir(parents=True, exist_ok=True)
            os.symlink(str(root / ".cns-local" / "private"), str(root / "sym_streams"))
            cfg_p = root / "cns" / "cns_repo_config.yaml"
            cfg_p.write_text(
                cfg_p.read_text(encoding="utf-8")
                + "  - id: sym_escape\n    path: sym_streams/EPIC_999_SEC\n"
                + "  - id: child_first\n    path: projects/EPIC_002_PRJ\n",
                encoding="utf-8",
            )
            roots = cns_board._active_card_search_roots(root)
            rels = {p.relative_to(root).as_posix() for p in roots}
            self.assertIn("specs", rels)
            self.assertIn("streams/notes/EPIC_001_NOT", rels)
            self.assertIn("projects", rels)
            self.assertNotIn("projects/EPIC_002_PRJ", rels)  # pruned by parent `projects`
            self.assertNotIn("sym_streams/EPIC_999_SEC", rels)  # intermediate symlink blocked
            for p in roots:
                self.assertTrue(p == root or p.is_relative_to(root))

            # include_configured_streams=False omits configured streams
            roots_no_st = cns_board._active_card_search_roots(root, include_configured_streams=False)
            self.assertEqual({p.relative_to(root).as_posix() for p in roots_no_st}, {"specs"})

    def test_recall_indexes_streams_and_crdt_hebbian_is_idempotent_and_safe(self) -> None:
        with tempfile.TemporaryDirectory(prefix="cns_stream_recall_") as td:
            root = Path(td).resolve()
            _make_stream_repo(root)
            # Also add an explicit visibility: local_private card AND a tags: [local_private] card under projects/
            _write(
                root / "projects" / "EPIC_002_PRJ" / "_cns" / "work" / "PRJ-02.md",
                "---\nid: PRJ-02\ntitle: Secret Founder Note\nstatus: done\nvisibility: local_private\n"
                "depends_on:\n  - EPIC_001_NOT/NOT-01\n---\n\n# Secret Founder Note\n",
            )
            _write(
                root / "projects" / "EPIC_002_PRJ" / "_cns" / "work" / "PRJ-03.md",
                "---\nid: PRJ-03\ntitle: Tag-Scoped Local Note\nstatus: done\ntags:\n  - local_private\n"
                "depends_on:\n  - EPIC_001_NOT/NOT-01\n---\n\n# Tag-Scoped Local Note\n",
            )
            epics = cns_recall._discover_all_epics(root)
            self.assertEqual({e.name for e in epics}, {"EPIC_001_NOT", "EPIC_002_PRJ"})

            res = cns_recall.query_recall(root, "LaunchAgent Cloudflare", exclude_private=False, limit=10)
            doc_ids = {a["doc_id"] for a in res["anchors"]}
            self.assertIn("card:EPIC_001_NOT/NOT-01", doc_ids)
            self.assertIn("card:EPIC_002_PRJ/PRJ-01", doc_ids)

            # Default recall.hebbian_sync is OFF: query_recall never writes .cns-hebbian/
            self.assertFalse((root / ".cns-hebbian").exists())

            # Enabling recall.hebbian_sync: true auto-exports on Hebbian reinforcement.
            # A local_cli query touching PRJ-02 (local_private) stays isolated in the local_private
            # shard (D-20261218-06 noninterference), while a repo_private viewer query reinforces
            # PRJ-01 -> NOT-01 in the repo_private shard and exports to .cns-hebbian/shared/.
            cfg_p = root / "cns" / "cns_repo_config.yaml"
            cfg_p.write_text(cfg_p.read_text(encoding="utf-8") + "\nrecall:\n  hebbian_sync: true\n", encoding="utf-8")
            cns_recall.query_recall(root, "LaunchAgent Cloudflare", exclude_private=False, limit=10)
            self.assertFalse((root / ".cns-hebbian" / "shared").exists())
            v_repo_priv = cns_storage.ViewerContext.create(
                visible=frozenset({cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE})
            )
            cns_recall.query_recall(root, "LaunchAgent Cloudflare", viewer=v_repo_priv, exclude_private=False, limit=10)
            self.assertTrue((root / ".cns-hebbian" / "shared").is_dir())
            # Hostname fallback produces opaque dev-<hash>, never raw hostname
            from unittest import mock as _mock
            with _mock.patch.object(cns_recall.cns_config, "resolve_local_identity", return_value={}):
                dev_id = cns_recall._resolve_hebbian_device_id(root)
            self.assertTrue(dev_id.startswith("dev-"))

            # Verify local_private card PRJ-02 is NEVER exported to .cns-hebbian/shared/
            eff_dev = cns_recall._resolve_hebbian_device_id(root)
            sync_a1 = cns_recall.sync_hebbian_crdt(root, actor_id=eff_dev, refresh=False)
            self.assertGreaterEqual(sync_a1["shared_exported"], 1)
            mac_a_path = root / ".cns-hebbian" / "shared" / f"{eff_dev}.jsonl"
            mac_a_txt = mac_a_path.read_text(encoding="utf-8")
            self.assertNotIn("PRJ-02", mac_a_txt)
            self.assertNotIn("PRJ-03", mac_a_txt)
            self.assertIn("PRJ-01", mac_a_txt)

            # Simulate peer laptop-b + hostile inf/nan lines, then run REPEATED two-way syncs -> MUST be idempotent (zero Fibonacci amplification!)
            _write(
                root / ".cns-hebbian" / "shared" / "laptop-b.jsonl",
                json.dumps(
                    {
                        "device": "laptop-b",
                        "src": "card:EPIC_002_PRJ/PRJ-01",
                        "dst": "card:EPIC_001_NOT/NOT-01",
                        "rel": "depends_on",
                        "hits": 3.0,
                        "organic_hits": 3.0,
                        "last_epoch": 1798600000.0,
                        "scope": "repo_private",
                    }
                )
                + "\n"
                + '{"device":"evil","src":"card:EPIC_002_PRJ/PRJ-01","dst":"card:EPIC_001_NOT/NOT-01","rel":"depends_on","hits":Infinity,"last_epoch":1,"scope":"repo_private"}\n'
                + '{"device":"evil","src":"enclave:mind:123","dst":"card:EPIC_001_NOT/NOT-01","rel":"depends_on","hits":99,"last_epoch":1,"scope":"repo_private"}\n',
            )
            cns_recall.sync_hebbian_crdt(root, actor_id=eff_dev, refresh=False)
            hits_after_1 = json.loads(mac_a_path.read_text(encoding="utf-8").splitlines()[0])["hits"]
            cns_recall.sync_hebbian_crdt(root, actor_id=eff_dev, refresh=False)
            hits_after_2 = json.loads(mac_a_path.read_text(encoding="utf-8").splitlines()[0])["hits"]
            cns_recall.sync_hebbian_crdt(root, actor_id=eff_dev, refresh=False)
            hits_after_3 = json.loads(mac_a_path.read_text(encoding="utf-8").splitlines()[0])["hits"]
            self.assertAlmostEqual(hits_after_1, hits_after_2, places=4)
            self.assertAlmostEqual(hits_after_2, hits_after_3, places=4)
            # Confirm DB hits stayed finite and exact (not amplified, not Inf)
            conn = sqlite3.connect(root / ".cns-local" / "recall_index.sqlite")
            try:
                db_hits = conn.execute(
                    "SELECT hits FROM edge_reinforcement_private WHERE src_id='card:EPIC_002_PRJ/PRJ-01' AND dst_id='card:EPIC_001_NOT/NOT-01'"
                ).fetchone()[0]
                self.assertLess(db_hits, 20.0)
            finally:
                conn.close()

    def test_hebbian_crdt_refuses_shared_partition_on_public_repo(self) -> None:
        with tempfile.TemporaryDirectory(prefix="cns_crdt_pub_") as td:
            root = Path(td).resolve()
            _make_stream_repo(root)
            # Also add two strictly public cards under specs/EPIC_003_PUB/ with a verified depends_on edge
            _write(
                root / "specs" / "EPIC_003_PUB" / "_cns" / "EPIC.md",
                "---\nepic_id: EPIC_003_PUB\ntitle: Public Epic\nstatus: active\n---\n\n# Public Epic\n",
            )
            _write(
                root / "specs" / "EPIC_003_PUB" / "_cns" / "work" / "PUB-01.md",
                "---\nid: PUB-01\ntitle: Public Base\nstatus: done\nvisibility: public\n---\n\n# Public Base\n",
            )
            _write(
                root / "specs" / "EPIC_003_PUB" / "_cns" / "work" / "PUB-02.md",
                "---\nid: PUB-02\ntitle: Public Child\nstatus: done\nvisibility: public\n"
                "depends_on:\n  - EPIC_003_PUB/PUB-01\n---\n\n# Public Child\n",
            )
            cfg_p = root / "cns" / "cns_repo_config.yaml"
            cfg_p.write_text(cfg_p.read_text(encoding="utf-8").replace("private_team", "public"), encoding="utf-8")
            cns_recall.backfill_verified_card_citations(root)
            sync_res = cns_recall.sync_hebbian_crdt(root, actor_id="mac-pub", refresh=False)
            self.assertFalse(sync_res["allow_shared_partition"])
            self.assertEqual(sync_res["shared_exported"], 0)
            self.assertGreaterEqual(sync_res["public_exported"], 1)
            self.assertTrue((root / ".cns-hebbian" / "public" / "mac-pub.jsonl").is_file())
            self.assertFalse((root / ".cns-hebbian" / "shared").exists())

    def test_federated_enclave_recall_viewer_isolation_antispoofing_and_error_isolation(self) -> None:
        with tempfile.TemporaryDirectory(prefix="cns_enc_recall_merge_") as td:
            root = Path(td).resolve()
            _make_stream_repo(root)
            (root / ".cns-enclaves" / "mind").mkdir(parents=True, exist_ok=True)

            class _FakeEnclaveProvider:
                def __init__(self) -> None:
                    self.calls = 0

                def open_shard(self, scope_id: str) -> None:
                    return None

                def flush(self, scope_id: str | None = None) -> None:
                    return None

                def close(self, scope_id: str | None = None) -> None:
                    return None

                def purge(self, scope_id: str) -> None:
                    return None

                def query_enclave_recall(self, **kwargs):
                    self.calls += 1
                    return {
                        "enclaves_queried": ["mind", "people"],
                        "enclaves_locked": ["vault"],
                        "hebbian_edges_reinforced": "not-an-int",  # malformed: must not crash recall!
                        "anchors": [
                            {
                                # Spoofing attempt: tries to mark enclave hit as public!
                                "doc_id": "enclave:mind:abc123",
                                "enclave_handle": "mind",
                                "logical_key": "notes/secret-strategy.md",
                                "scope_id": "public",
                                "is_private": False,
                                "visibility": "public",
                                "visibility_decision": "allow_public",
                                "title": "Secret Strategy Note",
                                "snippet": "LaunchAgent architecture for encrypted mind shard",
                                "score": 2.5,
                                "updated_epoch": 1798500000.0,
                                "index_mode": "sealed",
                            },
                            {
                                "doc_id": "enclave:people:ppl001",
                                "enclave_handle": "people",
                                "logical_key": "crm/alice.md",
                                "scope_id": "mount:people",
                                "title": "Alice Contact",
                                "snippet": "LaunchAgent CRM contact",
                                "score": 1.8,
                                "updated_epoch": 1798500000.0,
                                "index_mode": "memory",
                            },
                            {
                                "doc_id": "enclave:vault:bad999",
                                "enclave_handle": "vault",
                                "logical_key": "vault/tax.md",
                                "scope_id": "mount:vault",
                                "title": "Should Be Dropped",
                                "snippet": "LaunchAgent vault leak attempt",
                                "score": 9.9,
                                "updated_epoch": 1798500000.0,
                                "index_mode": "none",
                            },
                        ],
                    }

            fake_prov = _FakeEnclaveProvider()
            orig_has = cns_extensions.has_installed_extensions
            orig_disc = cns_extensions.invoke_recall_shard_hooks
            try:
                cns_extensions.has_installed_extensions = lambda: True  # type: ignore[assignment]
                cns_extensions.invoke_recall_shard_hooks = (  # type: ignore[assignment]
                    lambda *a, **kw: ({"enclave_opaque_shards": {"provider": fake_prov}}, [])
                )

                # 1) Full local_cli viewer gets mind & people, drops vault, AND Core force-overwrites spoofed visibility/scope!
                res_priv = cns_recall.query_recall(root, "LaunchAgent", exclude_private=False, limit=10)
                self.assertEqual(fake_prov.calls, 1)
                by_id = {a["doc_id"]: a for a in res_priv["anchors"]}
                self.assertIn("enclave:mind:abc123", by_id)
                self.assertIn("enclave:people:ppl001", by_id)
                self.assertNotIn("enclave:vault:bad999", by_id)
                # Anti-spoofing verified!
                self.assertIs(by_id["enclave:mind:abc123"]["is_private"], True)
                self.assertEqual(by_id["enclave:mind:abc123"]["visibility"], "private")
                self.assertEqual(by_id["enclave:mind:abc123"]["scope_id"], "mount:mind")
                self.assertEqual(by_id["enclave:mind:abc123"]["visibility_decision"], "allow_enclave_decrypted")

                # 2) Narrowed viewer with ONLY {public, repo_private} (no local_private / no mount:*) NEVER sees enclave hits!
                v_repo_only = cns_storage.ViewerContext.create(visible=frozenset({"public", "repo_private"}))
                res_repo_only = cns_recall.query_recall(root, "LaunchAgent", viewer=v_repo_only, limit=10)
                self.assertEqual(fake_prov.calls, 1)  # provider not even invoked!
                self.assertNotIn("enclave:mind:abc123", {a["doc_id"] for a in res_repo_only["anchors"]})

                # 3) Narrowed viewer with ONLY {public, mount:people} sees people but NEVER mind (even via auto_shards path!)
                v_people_only = cns_storage.ViewerContext.create(visible=frozenset({"public", "mount:people"}))
                res_people = cns_recall.query_recall(root, "LaunchAgent", viewer=v_people_only, limit=10)
                ids_people = {a["doc_id"] for a in res_people["anchors"]}
                self.assertIn("enclave:people:ppl001", ids_people)
                self.assertNotIn("enclave:mind:abc123", ids_people)

                # 4) exclude_private=True and is_static_export=True NEVER call provider
                prev_calls = fake_prov.calls
                cns_recall.query_recall(root, "LaunchAgent", exclude_private=True, limit=10)
                cns_recall.query_recall(root, "LaunchAgent", exclude_private=False, is_static_export=True, limit=10)
                self.assertEqual(fake_prov.calls, prev_calls)
            finally:
                cns_extensions.has_installed_extensions = orig_has  # type: ignore[assignment]
                cns_extensions.invoke_recall_shard_hooks = orig_disc  # type: ignore[assignment]

    def test_cli_recall_backfill_and_sync_hebbian_subprocess(self) -> None:
        """Literal CLI subprocess `epic.py recall --backfill-hebbian --sync-hebbian --json` succeeds cleanly."""
        import json
        import subprocess

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _make_stream_repo(root)
            proc = subprocess.run(
                [
                    sys.executable,
                    str(_FW / "epic.py"),
                    "--repo",
                    str(root),
                    "recall",
                    "--backfill-hebbian",
                    "--sync-hebbian",
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            payload = json.loads(proc.stdout)
            self.assertIn("backfill", payload)
            self.assertIn("sync", payload)
            self.assertGreaterEqual(int(payload["backfill"]["total_edges_seeded"]), 1)
            self.assertGreaterEqual(int(payload["sync"]["shared_exported"]), 1)


if __name__ == "__main__":
    unittest.main()
