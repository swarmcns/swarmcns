"""Regression tests for repo_private recall scoping and framework/ PII email hygiene."""

from __future__ import annotations

from pathlib import Path
import sqlite3
import subprocess
import sys

_REPO_ROOT = Path(__file__).resolve().parent.parent
_FW = _REPO_ROOT / "framework"
if str(_FW) not in sys.path:
    sys.path.insert(0, str(_FW))

import cns_privacy  # noqa: E402
import cns_recall  # noqa: E402
import cns_secret_patterns  # noqa: E402
import cns_storage  # noqa: E402


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)


def _make_mixed_visibility_repo(root: Path) -> None:
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Test Operator")
    _git(root, "config", "user.email", "test@localhost")
    _git(root, "config", "commit.gpgsign", "false")

    _write(root / ".gitignore", ".cns-local/\n.cns-board/\n.cns-site/\n")
    _write(
        root / "cns" / "cns_repo_config.yaml",
        """repo_id: mixed-vis-test
privacy:
  repo_posture: private_team
streams:
  - id: team_stream
    title: Team Stream
    kind: epic_stream
    path: specs/EPIC_001_REP
    visibility: repo_private
  - id: pub_stream
    title: Public Stream
    kind: epic_stream
    path: specs/EPIC_002_PUB
    visibility: public
  - id: flagged_stream
    title: Flagged Local Stream
    kind: epic_stream
    path: specs/EPIC_003_FLG
    visibility: repo_private
    private: true
""",
    )

    # repo_private epic with NO explicit visibility on EPIC.md or child artifacts
    _write(
        root / "specs" / "EPIC_001_REP" / "_cns" / "EPIC.md",
        "---\nepic_id: EPIC_001_REP\ntitle: Team Stream Epic\nstatus: active\n---\n\n# Team Stream Epic\n",
    )
    _write(
        root / "specs" / "EPIC_001_REP" / "_cns" / "work" / "REP-01.md",
        "---\nid: REP-01\ntitle: Team Runbook Card\nstatus: done\n---\n\n"
        "Unique token: REPO_PRIV_CARD_TOK_991.\n",
    )
    _write(
        root / "specs" / "EPIC_001_REP" / "_cns" / "work" / "REP-02.md",
        "---\nid: REP-02\ntitle: Clamped Public Card\nstatus: done\nvisibility: public\n---\n\n"
        "Unique token: REPO_PRIV_CLAMPED_PUB_TOK_992.\n",
    )
    _write(
        root / "specs" / "EPIC_001_REP" / "_cns" / "work" / "REP-03.md",
        "---\nid: REP-03\ntitle: Explicit Local Card\nstatus: done\nvisibility: local_private\n---\n\n"
        "Unique token: LOCAL_PRIV_CHILD_CARD_TOK_993.\n",
    )
    _write(
        root / "specs" / "EPIC_001_REP" / "_cns" / "DECISIONS.md",
        "# Decisions\n\n"
        "## D-20261231-01 — Inherited Repo Private Decision\n"
        "- **date/time (ET):** 2026-12-31 09:00\n"
        "- **status:** accepted\n"
        "- **by:** maintainer\n"
        "- **decision:** Keep REPO_PRIV_DEC_TOK_994 scoped to the repository team.\n\n"
        "## D-20261231-02 — Explicit Local Private Decision\n"
        "- **date/time (ET):** 2026-12-31 09:05\n"
        "- **status:** accepted\n"
        "- **private:** true\n"
        "- **by:** owner\n"
        "- **decision:** Keep LOCAL_PRIV_CHILD_DEC_TOK_995 local only.\n",
    )
    _write(
        root / "specs" / "EPIC_001_REP" / "001_REP_GUIDE.md",
        "---\ntitle: Team Spec Guide\nstatus: active\n---\n\n"
        "# Team Spec Guide\n\nUnique token: REPO_PRIV_SPEC_TOK_996.\n",
    )
    _write(
        root / "specs" / "EPIC_001_REP" / "002_REP_LOCAL.md",
        "---\ntitle: Local Spec Note\nstatus: active\nvisibility: local_private\n---\n\n"
        "# Local Spec Note\n\nUnique token: LOCAL_PRIV_CHILD_SPEC_TOK_997.\n",
    )

    # public epic
    _write(
        root / "specs" / "EPIC_002_PUB" / "_cns" / "EPIC.md",
        "---\nepic_id: EPIC_002_PUB\ntitle: Public Epic\nstatus: active\n---\n\n# Public Epic\n",
    )
    _write(
        root / "specs" / "EPIC_002_PUB" / "_cns" / "work" / "PUB-01.md",
        "---\nid: PUB-01\ntitle: Public Card\nstatus: done\nvisibility: public\n---\n\n"
        "Unique token: PUBLIC_CARD_TOK_998.\n",
    )

    # visibility: repo_private + private: true MUST stay fail-closed local_private
    _write(
        root / "specs" / "EPIC_003_FLG" / "_cns" / "EPIC.md",
        "---\nepic_id: EPIC_003_FLG\ntitle: Flagged Local Epic\nstatus: active\n---\n\n# Flagged Local Epic\n",
    )
    _write(
        root / "specs" / "EPIC_003_FLG" / "_cns" / "work" / "FLG-01.md",
        "---\nid: FLG-01\ntitle: Flagged Local Card\nstatus: done\n---\n\n"
        "Unique token: FLAGGED_LOCAL_TOK_999.\n",
    )

    # gitignored local_private epic MUST stay fail-closed local_private
    _write(
        root / ".cns-local" / "private" / "EPIC_004_LOC" / "_cns" / "EPIC.md",
        "---\nepic_id: EPIC_004_LOC\ntitle: Ignored Local Epic\nstatus: active\n---\n\n# Ignored Local Epic\n",
    )
    _write(
        root / ".cns-local" / "private" / "EPIC_004_LOC" / "_cns" / "work" / "LOC-01.md",
        "---\nid: LOC-01\ntitle: Ignored Local Card\nstatus: done\n---\n\n"
        "Unique token: IGNORED_LOCAL_TOK_1000.\n",
    )


def _anchor_ids(res: dict) -> set[str]:
    return {str(a.get("doc_id") or "") for a in (res.get("anchors") or [])}


def test_repo_private_stream_visible_to_repo_private_viewer_and_isolated_fail_closed(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _make_mixed_visibility_repo(repo)

    cns_recall.build_or_refresh_recall_index(repo, force=True)
    idx_res = cns_recall.refresh_card_index(repo, force=True)
    assert int(idx_res.get("cards_scanned") or 0) == 6

    # Verify card_index + epic_index persist repo_private (not over-clamped to local_private)
    _, db_path, _ = cns_recall._validate_recall_db_paths(repo, create_dir=False)
    with sqlite3.connect(str(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        ep_scopes = {
            str(r["epic_id"]): str(r["scope_id"])
            for r in conn.execute("SELECT epic_id, scope_id FROM epic_index").fetchall()
        }
        card_scopes = {
            str(r["card_id"]): str(r["scope_id"])
            for r in conn.execute("SELECT card_id, scope_id FROM card_index").fetchall()
        }

    assert ep_scopes["EPIC_001_REP"] == cns_storage.SCOPE_REPO_PRIVATE
    assert ep_scopes["EPIC_002_PUB"] == cns_storage.SCOPE_PUBLIC
    assert ep_scopes["EPIC_003_FLG"] == cns_storage.SCOPE_LOCAL_PRIVATE
    assert ep_scopes["EPIC_004_LOC"] == cns_storage.SCOPE_LOCAL_PRIVATE

    assert card_scopes["REP-01"] == cns_storage.SCOPE_REPO_PRIVATE
    assert card_scopes["REP-02"] == cns_storage.SCOPE_REPO_PRIVATE
    assert card_scopes["REP-03"] == cns_storage.SCOPE_LOCAL_PRIVATE
    assert card_scopes["PUB-01"] == cns_storage.SCOPE_PUBLIC
    assert card_scopes["FLG-01"] == cns_storage.SCOPE_LOCAL_PRIVATE
    assert card_scopes["LOC-01"] == cns_storage.SCOPE_LOCAL_PRIVATE

    v_public = cns_storage.ViewerContext.create(visible=frozenset({cns_storage.SCOPE_PUBLIC}))
    v_repo_priv = cns_storage.ViewerContext.create(
        visible=frozenset({cns_storage.SCOPE_PUBLIC, cns_storage.SCOPE_REPO_PRIVATE})
    )
    v_local_cli = cns_storage.ViewerContext.local_cli()

    # (a) repo_private stream/epic IS visible to a repo_private viewer
    for tok, expected_doc in (
        ("REPO_PRIV_CARD_TOK_991", "card:EPIC_001_REP/REP-01"),
        ("REPO_PRIV_CLAMPED_PUB_TOK_992", "card:EPIC_001_REP/REP-02"),
        ("REPO_PRIV_DEC_TOK_994", "decision:EPIC_001_REP/D-20261231-01"),
        ("REPO_PRIV_SPEC_TOK_996", "spec:specs/EPIC_001_REP/001_REP_GUIDE.md"),
        ("PUBLIC_CARD_TOK_998", "card:EPIC_002_PUB/PUB-01"),
    ):
        res_rp = cns_recall.query_recall(repo, tok, viewer=v_repo_priv, exclude_private=False, refresh=False)
        assert expected_doc in _anchor_ids(res_rp), f"{expected_doc} missing for repo_private viewer on {tok}: {res_rp}"

    # (b) repo_private stream/epic is NOT visible to a public (exclude_private=True) viewer
    for tok in (
        "REPO_PRIV_CARD_TOK_991",
        "REPO_PRIV_CLAMPED_PUB_TOK_992",
        "REPO_PRIV_DEC_TOK_994",
        "REPO_PRIV_SPEC_TOK_996",
        "LOCAL_PRIV_CHILD_CARD_TOK_993",
        "LOCAL_PRIV_CHILD_DEC_TOK_995",
        "LOCAL_PRIV_CHILD_SPEC_TOK_997",
        "FLAGGED_LOCAL_TOK_999",
        "IGNORED_LOCAL_TOK_1000",
    ):
        res_exc = cns_recall.query_recall(repo, tok, exclude_private=True, refresh=False)
        assert not _anchor_ids(res_exc), f"{tok} leaked to exclude_private=True: {res_exc}"
        res_pub = cns_recall.query_recall(repo, tok, viewer=v_public, exclude_private=False, refresh=False)
        assert not _anchor_ids(res_pub), f"{tok} leaked to public viewer: {res_pub}"

    # (c) local_private stream/epic/child artifacts are NOT visible to a repo_private viewer
    for tok, expected_doc in (
        ("LOCAL_PRIV_CHILD_CARD_TOK_993", "card:EPIC_001_REP/REP-03"),
        ("LOCAL_PRIV_CHILD_DEC_TOK_995", "decision:EPIC_001_REP/D-20261231-02"),
        ("LOCAL_PRIV_CHILD_SPEC_TOK_997", "spec:specs/EPIC_001_REP/002_REP_LOCAL.md"),
        ("FLAGGED_LOCAL_TOK_999", "card:EPIC_003_FLG/FLG-01"),
        ("IGNORED_LOCAL_TOK_1000", "card:EPIC_004_LOC/LOC-01"),
    ):
        res_rp = cns_recall.query_recall(repo, tok, viewer=v_repo_priv, exclude_private=False, refresh=False)
        assert not _anchor_ids(res_rp), f"{tok} leaked to repo_private viewer: {res_rp}"
        res_cli = cns_recall.query_recall(repo, tok, viewer=v_local_cli, exclude_private=False, refresh=False)
        assert expected_doc in _anchor_ids(res_cli), f"{expected_doc} missing for local_cli on {tok}: {res_cli}"


def test_epic_base_scope_fail_closed_matrix(tmp_path: Path) -> None:
    repo = tmp_path / "matrix"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    ep = repo / "specs" / "EPIC_001_TST"
    (ep / "_cns").mkdir(parents=True)
    policy = cns_privacy.load_privacy_policy(repo)

    assert (
        cns_recall._epic_base_scope(
            repo,
            ep,
            "EPIC_001_TST",
            ep_is_private=False,
            owning_stream=None,
            policy=policy,
            all_streams=[],
            priv_names=set(),
            priv_dirs=set(),
        )
        == cns_storage.SCOPE_PUBLIC
    )
    assert (
        cns_recall._epic_base_scope(
            repo,
            ep,
            "EPIC_001_TST",
            ep_is_private=True,
            owning_stream={"visibility": "repo_private"},
            policy=policy,
            all_streams=[],
            priv_names=set(),
            priv_dirs=set(),
        )
        == cns_storage.SCOPE_REPO_PRIVATE
    )
    assert (
        cns_recall._epic_base_scope(
            repo,
            ep,
            "EPIC_001_TST",
            ep_is_private=True,
            owning_stream={"visibility": "tracked"},
            policy=policy,
            all_streams=[],
            priv_names=set(),
            priv_dirs=set(),
        )
        == cns_storage.SCOPE_REPO_PRIVATE
    )
    # Fail-closed cases -> local_private
    for kwargs in (
        {"owning_stream": {"visibility": "repo_private", "private": True}},
        {"owning_stream": {"visibility": "repo_private", "_visibility_invalid": True}},
        {"owning_stream": {"visibility": "internal_unknown"}},
        {"owning_stream": None},
        {"owning_stream": {"visibility": "repo_private"}, "priv_names": {"EPIC_001_TST"}},
        {"owning_stream": {"visibility": "repo_private"}, "priv_dirs": {ep.resolve()}},
    ):
        got = cns_recall._epic_base_scope(
            repo,
            ep,
            "EPIC_001_TST",
            ep_is_private=True,
            policy=policy,
            all_streams=[],
            priv_names=kwargs.get("priv_names", set()),
            priv_dirs=kwargs.get("priv_dirs", set()),
            owning_stream=kwargs.get("owning_stream"),
        )
        assert got == cns_storage.SCOPE_LOCAL_PRIVATE, f"expected local_private for {kwargs}, got {got}"


def test_framework_files_have_no_false_positive_email_pii() -> None:
    allowed_protocol_tokens = {
        ("cns_board.py", "sk-ssh-ed25519@openssh.com"),
    }
    allowed_emails = {e.lower() for e in cns_privacy.DEFAULT_PUBLIC_ROLE_EMAILS}
    unexpected: list[str] = []
    skip_suffixes = {".pyc", ".png", ".jpg", ".jpeg", ".gif", ".ico", ".woff", ".woff2", ".ttf", ".svg"}

    for path in sorted(_FW.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts or path.suffix.lower() in skip_suffixes:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        rel = path.relative_to(_FW).as_posix()
        for lineno, line in enumerate(text.splitlines(), 1):
            for match in cns_secret_patterns._EMAIL_RE.finditer(line):
                raw = match.group(0)
                if raw.lower() in allowed_emails:
                    continue
                if (rel, raw) in allowed_protocol_tokens:
                    continue
                unexpected.append(f"{rel}:{lineno}: {raw}")

    assert not unexpected, "Unexpected literal email strings in framework/:\n" + "\n".join(unexpected)
