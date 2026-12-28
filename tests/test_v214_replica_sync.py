# SPDX-License-Identifier: FSL-1.1-Apache-2.0
"""Tests for client-side encrypted S3/R2 off-host replica & checkpoint sync (S5-05)."""

from __future__ import annotations

import argparse
import ast
from datetime import datetime, timezone
import gzip
import hashlib
import hmac
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
from typing import Any
import urllib.error

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRAMEWORK_DIR = REPO_ROOT / "framework"
if str(FRAMEWORK_DIR) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_DIR))

import cns_replica  # noqa: E402


FAST_ITERS = 1_000  # Fast unit-test floor (>= MIN_PBKDF2_ITERATIONS)


def _init_git_repo(repo: Path, *, with_config: str = "", with_commit: bool = True) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test Bot"], check=True, capture_output=True)
    if with_config:
        cfg_dir = repo / "cns"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        (cfg_dir / "cns_repo_config.yaml").write_text(with_config, encoding="utf-8")
    (repo / "README.md").write_text("# Sample Repo\n", encoding="utf-8")
    if with_commit:
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)
        head = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        return head
    return ""


class _FakeHTTPResponse:
    def __init__(self, status: int, body: bytes = b"", headers: dict[str, str] | None = None) -> None:
        self.status = status
        self._body = body
        self.headers = headers or {}
        self.closed = False

    def getcode(self) -> int:
        return self.status

    def read(self, amt: int = -1) -> bytes:
        if amt is None or amt < 0:
            return self._body
        return self._body[:amt]

    def close(self) -> None:
        self.closed = True


class _FakeS3Opener:
    """In-memory zero-socket S3/R2 opener supporting PUT/GET/HEAD/ListObjectsV2."""

    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, dict[str, str]]] = {}
        self.requests: list[dict[str, Any]] = []

    def open(self, req: Any, timeout: float = 10.0) -> _FakeHTTPResponse:
        import urllib.parse

        method = req.get_method().upper()
        url = req.full_url
        parsed = urllib.parse.urlsplit(url)
        headers = {k.lower(): v for k, v in req.header_items()}
        data = req.data if isinstance(req.data, (bytes, bytearray)) else b""
        self.requests.append(
            {
                "method": method,
                "url": url,
                "headers": headers,
                "data": bytes(data),
                "timeout": timeout,
            }
        )
        assert headers.get("authorization", "").startswith("AWS4-HMAC-SHA256 ")
        assert "x-amz-date" in headers
        assert "x-amz-content-sha256" in headers

        if method == "PUT":
            etag = hashlib.md5(bytes(data)).hexdigest()  # noqa: S324 - test mock ETag
            self.objects[parsed.path] = (
                bytes(data),
                {
                    "ETag": f'"{etag}"',
                    "Content-Length": str(len(data)),
                    "Last-Modified": "Sun, 28 Dec 2026 02:00:00 GMT",
                },
            )
            return _FakeHTTPResponse(200, b"", {"ETag": f'"{etag}"'})

        if method == "HEAD":
            entry = self.objects.get(parsed.path)
            if entry is None:
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO(b""))
            _raw, meta = entry
            return _FakeHTTPResponse(200, b"", meta)

        if method == "GET":
            qs = urllib.parse.parse_qs(parsed.query)
            if qs.get("list-type") == ["2"]:
                bucket_prefix = parsed.path.rstrip("/") + "/"
                key_prefix = qs.get("prefix", [""])[0]
                xml_rows: list[str] = []
                for obj_path, (raw, meta) in sorted(self.objects.items()):
                    if not obj_path.startswith(bucket_prefix):
                        continue
                    rel_key = obj_path[len(bucket_prefix) :]
                    if key_prefix and not rel_key.startswith(key_prefix):
                        continue
                    xml_rows.append(
                        "<Contents>"
                        f"<Key>{rel_key}</Key>"
                        f"<Size>{len(raw)}</Size>"
                        f"<ETag>{meta.get('ETag', '')}</ETag>"
                        f"<LastModified>{meta.get('LastModified', '')}</LastModified>"
                        "</Contents>"
                    )
                payload = (
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                    + "".join(xml_rows)
                    + "</ListBucketResult>"
                ).encode("utf-8")
                return _FakeHTTPResponse(200, payload, {"Content-Type": "application/xml"})

            entry = self.objects.get(parsed.path)
            if entry is None:
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO(b""))
            raw, meta = entry
            return _FakeHTTPResponse(200, raw, meta)

        raise AssertionError(f"Unexpected method {method}")


# ---------------------------------------------------------------------------
# 1. Static hygiene invariants (zero top-level net/sqlite, zero bare urlopen, zero raw IO)
# ---------------------------------------------------------------------------

def test_static_invariants_zero_top_level_network_raw_io_and_bare_urlopen() -> None:
    src_path = FRAMEWORK_DIR / "cns_replica.py"
    source = src_path.read_text(encoding="utf-8")
    tree = ast.parse(source, str(src_path))

    banned_top = {"urllib", "http", "socket", "ssl", "sqlite3", "xml", "requests", "httpx"}
    for stmt in tree.body:
        if isinstance(stmt, ast.Import):
            for alias in stmt.names:
                assert alias.name.split(".")[0] not in banned_top, f"top-level import {alias.name}"
        elif isinstance(stmt, ast.ImportFrom) and stmt.module:
            assert stmt.module.split(".")[0] not in banned_top, f"top-level from-import {stmt.module}"

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute) and node.func.attr == "urlopen":
                pytest.fail(f"Forbidden bare urlopen() at line {node.lineno}")
            if isinstance(node.func, ast.Name) and node.func.id == "urlopen":
                pytest.fail(f"Forbidden bare urlopen() at line {node.lineno}")
            if isinstance(node.func, ast.Attribute) and node.func.attr in ("run", "Popen"):
                for kw in node.keywords:
                    if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                        pytest.fail(f"Forbidden shell=True at line {node.lineno}")

    # Check repo invariant checker raw-IO & atomic-bypass functions directly
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    import check_cns_invariants as inv  # noqa: E402

    raw_io_count = 0
    atomic_count = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if inv._is_raw_io_call(node):
                raw_io_count += 1
            if inv._is_atomic_write_call(node):
                atomic_count += 1
    assert raw_io_count == 0, f"Expected 0 raw IO calls in cns_replica.py, got {raw_io_count}"
    assert atomic_count == 0, f"Expected 0 direct atomic_write_* calls in cns_replica.py, got {atomic_count}"


# ---------------------------------------------------------------------------
# 2. AWS SigV4 canonical signing vectors
# ---------------------------------------------------------------------------

def test_sigv4_matches_aws_official_s3_get_vector() -> None:
    # AWS S3 SigV4 docs example: GET Object with Range header
    now = datetime(2013, 5, 24, 0, 0, 0, tzinfo=timezone.utc)
    url = "https://examplebucket.s3.amazonaws.com/test.txt"
    hdrs = cns_replica.build_sigv4_headers(
        "GET",
        url,
        access_key="AKIAIOSFODNN7EXAMPLE",
        secret_key="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
        region="us-east-1",
        service="s3",
        payload=b"",
        headers={"Range": "bytes=0-9"},
        now=now,
    )
    assert hdrs["X-Amz-Date"] == "20130524T000000Z"
    assert hdrs["X-Amz-Content-Sha256"] == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    expected_auth = (
        "AWS4-HMAC-SHA256 "
        "Credential=AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request, "
        "SignedHeaders=host;range;x-amz-content-sha256;x-amz-date, "
        "Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"
    )
    assert hdrs["Authorization"] == expected_auth


def test_sigv4_r2_auto_region_query_sorting_and_session_token() -> None:
    now = datetime(2026, 12, 28, 2, 0, 0, tzinfo=timezone.utc)
    url = "https://acct123.r2.cloudflarestorage.com/my-bucket?prefix=cns%2F&list-type=2"
    hdrs = cns_replica.build_sigv4_headers(
        "GET",
        url,
        access_key="AKID_TEST",
        secret_key="SECRET_TEST_VALUE",
        region="auto",
        session_token="TOK_123",
        now=now,
    )
    assert hdrs["X-Amz-Security-Token"] == "TOK_123"
    assert "20261228/auto/s3/aws4_request" in hdrs["Authorization"]
    assert "SignedHeaders=host;x-amz-content-sha256;x-amz-date;x-amz-security-token" in hdrs["Authorization"]
    assert "SECRET_TEST_VALUE" not in hdrs["Authorization"]

    # Verify independent recomputation matches query-sorted canonical request
    canonical_request = "\n".join([
        "GET",
        "/my-bucket",
        "list-type=2&prefix=cns%2F",
        "host:acct123.r2.cloudflarestorage.com\n"
        f"x-amz-content-sha256:{hdrs['X-Amz-Content-Sha256']}\n"
        "x-amz-date:20261228T020000Z\n"
        "x-amz-security-token:TOK_123\n",
        "host;x-amz-content-sha256;x-amz-date;x-amz-security-token",
        hdrs["X-Amz-Content-Sha256"],
    ])
    sts = "\n".join([
        "AWS4-HMAC-SHA256",
        "20261228T020000Z",
        "20261228/auto/s3/aws4_request",
        hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
    ])
    k = hmac.new(b"AWS4SECRET_TEST_VALUE", b"20261228", hashlib.sha256).digest()
    k = hmac.new(k, b"auto", hashlib.sha256).digest()
    k = hmac.new(k, b"s3", hashlib.sha256).digest()
    k = hmac.new(k, b"aws4_request", hashlib.sha256).digest()
    sig = hmac.new(k, sts.encode("utf-8"), hashlib.sha256).hexdigest()
    assert hdrs["Authorization"].endswith(f"Signature={sig}")


# ---------------------------------------------------------------------------
# 3. SSRF rejection
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "bad_url",
    [
        "http://s3.amazonaws.com/bucket",
        "file:///etc/passwd",
        "ftp://example.com/file",
        "https://user:pass@s3.amazonaws.com/bucket",
        "https://127.0.0.1/bucket",
        "https://[::1]/bucket",
        "https://localhost/bucket",
        "https://169.254.169.254/latest/meta-data/",
        "https://metadata.google.internal/computeMetadata/v1/",
        "https://10.0.0.1/bucket",
        "https://172.16.0.5/bucket",
        "https://192.168.1.10/bucket",
        "https://[::ffff:127.0.0.1]/bucket",
        "https://[::ffff:169.254.169.254]/bucket",
        "https://0.0.0.0/bucket",
    ],
)
def test_ssrf_blocks_unsafe_endpoints_by_default(bad_url: str) -> None:
    with pytest.raises(cns_replica.ReplicaSSRFError):
        cns_replica.validate_replica_endpoint(bad_url, allow_local_endpoint=False, resolve_dns=False)


def test_ssrf_allow_local_endpoint_permits_only_loopback() -> None:
    url, ips = cns_replica.validate_replica_endpoint(
        "http://127.0.0.1:9000",
        allow_local_endpoint=True,
        resolve_dns=False,
    )
    assert url == "http://127.0.0.1:9000"
    assert ips == ["127.0.0.1"]

    for blocked in (
        "http://169.254.169.254/latest/meta-data/",
        "https://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1:9000",
        "https://10.0.0.1:9000",
        "https://192.168.1.1/bucket",
        "http://example.com/bucket",
    ):
        with pytest.raises(cns_replica.ReplicaSSRFError):
            cns_replica.validate_replica_endpoint(blocked, allow_local_endpoint=True, resolve_dns=False)


# ---------------------------------------------------------------------------
# 4. Config validation & secret rejection
# ---------------------------------------------------------------------------

def test_load_replica_config_rejects_raw_secret_keys(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(
        repo,
        with_config=(
            "repo_id: demo\n"
            "replica:\n"
            "  endpoint: https://acct.r2.cloudflarestorage.com\n"
            "  bucket: demo-bucket\n"
            "  secret_key: MUST_NEVER_BE_HERE\n"
        ),
    )
    with pytest.raises(cns_replica.ReplicaConfigError, match="secret_key"):
        cns_replica.load_replica_config(repo)


def test_load_replica_config_reads_env_var_names_only(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(
        repo,
        with_config=(
            "repo_id: demo\n"
            "privacy:\n"
            "  repo_posture: local_only\n"
            "replica:\n"
            "  endpoint: https://acct.r2.cloudflarestorage.com\n"
            "  bucket: demo-bucket\n"
            "  region: auto\n"
            "  prefix: backups/v1\n"
            "  cipher: stdlib-aead\n"
            "  passphrase_env: MY_REPLICA_PASS\n"
            "  include_local_checkpoints: true\n"
        ),
    )
    cfg = cns_replica.load_replica_config(repo)
    assert cfg["repo_id"] == "demo"
    assert cfg["repo_posture"] == "local_only"
    assert cfg["passphrase_env"] == "MY_REPLICA_PASS"
    assert cfg["include_local_checkpoints"] is True
    assert cfg["bucket"] == "demo-bucket"


# ---------------------------------------------------------------------------
# 5. stdlib AEAD encrypt/decrypt, tamper rejection & age CLI fallback
# ---------------------------------------------------------------------------

def test_stdlib_aead_roundtrip_and_tamper_rejection() -> None:
    pt = b"SwarmCNS deterministic payload " * 128
    ct1 = cns_replica.encrypt_bundle_bytes(pt, cipher="stdlib-aead", passphrase="correct horse battery", iterations=FAST_ITERS)
    ct2 = cns_replica.encrypt_bundle_bytes(pt, cipher="stdlib-aead", passphrase="correct horse battery", iterations=FAST_ITERS)
    assert ct1.startswith(cns_replica.AEAD_MAGIC)
    assert cns_replica.is_encrypted_bundle(ct1)
    assert cns_replica.detect_bundle_cipher(ct1) == "stdlib-aead"
    assert ct1 != ct2  # Random salt + nonce per call

    assert cns_replica.decrypt_bundle_bytes(ct1, passphrase="correct horse battery") == pt

    # Wrong key fails MAC
    with pytest.raises(cns_replica.ReplicaCryptoError, match="MAC verification failed"):
        cns_replica.decrypt_bundle_bytes(ct1, passphrase="wrong passphrase")

    # Single bit-flip in header, ciphertext, and tag all fail MAC
    for flip_pos in (cns_replica.AEAD_HEADER_LEN - 1, cns_replica.AEAD_HEADER_LEN + 5, len(ct1) - 1):
        tampered = bytearray(ct1)
        tampered[flip_pos] ^= 0x01
        with pytest.raises(cns_replica.ReplicaCryptoError):
            cns_replica.decrypt_bundle_bytes(bytes(tampered), passphrase="correct horse battery")

    # Truncation / trailing byte rejected
    with pytest.raises(cns_replica.ReplicaCryptoError):
        cns_replica.decrypt_bundle_bytes(ct1[:-1], passphrase="correct horse battery")
    with pytest.raises(cns_replica.ReplicaCryptoError):
        cns_replica.decrypt_bundle_bytes(ct1 + b"\x00", passphrase="correct horse battery")

    # AAD binding enforced
    ct_aad = cns_replica.encrypt_bundle_bytes(
        pt, cipher="stdlib-aead", passphrase="pw", iterations=FAST_ITERS, aad=b"repo=alpha"
    )
    assert cns_replica.decrypt_bundle_bytes(ct_aad, passphrase="pw", aad=b"repo=alpha") == pt
    with pytest.raises(cns_replica.ReplicaCryptoError, match="MAC verification failed"):
        cns_replica.decrypt_bundle_bytes(ct_aad, passphrase="pw", aad=b"repo=beta")


def test_age_cipher_missing_binary_and_mocked_roundtrip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cns_replica.shutil, "which", lambda _name: None)
    assert cns_replica.age_cli_available() is False
    with pytest.raises(cns_replica.ReplicaCryptoError, match="age CLI is not installed"):
        cns_replica.encrypt_bundle_bytes(b"data", cipher="age", recipient="age1testrecipient")

    # Mocked age subprocess round-trip
    ident = tmp_path / "id.txt"
    ident.write_text("AGE-SECRET-KEY-TEST\n", encoding="utf-8")
    monkeypatch.setattr(cns_replica.shutil, "which", lambda _name: "/usr/local/bin/age")

    def _fake_run(cmd: list[str], input: bytes = b"", **_kw: Any) -> subprocess.CompletedProcess[bytes]:
        if "--encrypt" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout=cns_replica.AGE_HEADER_PREFIX + b"\n" + input[::-1], stderr=b"")
        if "--decrypt" in cmd:
            body = input[len(cns_replica.AGE_HEADER_PREFIX) + 1 :]
            return subprocess.CompletedProcess(cmd, 0, stdout=body[::-1], stderr=b"")
        raise AssertionError(cmd)

    monkeypatch.setattr(cns_replica.subprocess, "run", _fake_run)
    enc = cns_replica.encrypt_bundle_bytes(b"hello-age", cipher="age", recipient="age1example")
    assert cns_replica.detect_bundle_cipher(enc) == "age"
    dec = cns_replica.decrypt_bundle_bytes(enc, identity_file=ident)
    assert dec == b"hello-age"


# ---------------------------------------------------------------------------
# 6. PRIV-06 enforcement & deterministic bundle creation
# ---------------------------------------------------------------------------

def test_priv06_refuses_unencrypted_local_private_and_filters_secrets(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    local_dir = repo / ".cns-local" / "checkpoints"
    local_dir.mkdir(parents=True)
    (local_dir / "cp-001.json").write_text('{"checkpoint": 1}\n', encoding="utf-8")
    # Sensitive files that must NEVER be bundled even when encrypted
    (repo / ".cns-local" / ".env").write_text("API_KEY=nope\n", encoding="utf-8")
    (repo / ".cns-local" / "mcp_http_tokens.json").write_text('{"t":"nope"}\n', encoding="utf-8")
    (repo / ".cns-local" / "webhooks.yaml").write_text("secret: nope\n", encoding="utf-8")
    (repo / ".cns-local" / "id_ed25519").write_text("PRIVATE\n", encoding="utf-8")
    (repo / ".cns-local" / "tls.key").write_text("KEY\n", encoding="utf-8")
    (repo / ".cns-local" / "passphrase.txt").write_text("PASS\n", encoding="utf-8")
    # Symlink must be skipped
    outside = tmp_path / "outside.txt"
    outside.write_text("escape\n", encoding="utf-8")
    (local_dir / "escape.txt").symlink_to(outside)

    # Unencrypted local checkpoints refused unconditionally
    with pytest.raises(cns_replica.ReplicaPrivacyError, match="PRIV-06"):
        cns_replica.build_replica_bundle(
            repo,
            include_local_checkpoints=True,
            encrypted=False,
            has_encryption_key=False,
        )
    # Encrypted flag WITHOUT key still refused
    with pytest.raises(cns_replica.ReplicaPrivacyError, match="PRIV-06"):
        cns_replica.build_replica_bundle(
            repo,
            include_local_checkpoints=True,
            encrypted=True,
            has_encryption_key=False,
        )
    # sync_replica with --allow-unencrypted STILL refuses include_local_checkpoints
    with pytest.raises(cns_replica.ReplicaPrivacyError, match="PRIV-06"):
        cns_replica.sync_replica(
            repo,
            bundle_out=tmp_path / "bad.tar.gz",
            cipher="none",
            allow_unencrypted=True,
            include_local_checkpoints=True,
        )
    # Extra local_private entries refused unencrypted
    with pytest.raises(cns_replica.ReplicaPrivacyError, match="PRIV-06"):
        cns_replica.build_replica_bundle(
            repo,
            include_local_checkpoints=False,
            encrypted=False,
            has_encryption_key=False,
            extra_local_private_entries=[("internal/private/secret.md", b"confidential")],
        )

    # Encrypted with key succeeds and collects ONLY safe checkpoint file
    archive_1, manifest_1 = cns_replica.build_replica_bundle(
        repo,
        include_local_checkpoints=True,
        encrypted=True,
        has_encryption_key=True,
    )
    archive_2, manifest_2 = cns_replica.build_replica_bundle(
        repo,
        include_local_checkpoints=True,
        encrypted=True,
        has_encryption_key=True,
    )
    assert archive_1 == archive_2  # Deterministic output!
    assert manifest_1["archive_sha256"] == manifest_2["archive_sha256"]
    entry_paths = [e["path"] for e in manifest_1["entries"]]
    assert entry_paths == [".cns-local/checkpoints/cp-001.json"]


def test_build_bundle_fails_loudly_on_unborn_repo(tmp_path: Path) -> None:
    empty_repo = tmp_path / "empty"
    _init_git_repo(empty_repo, with_commit=False)
    with pytest.raises(cns_replica.ReplicaError, match="no valid HEAD commit"):
        cns_replica.build_replica_bundle(empty_repo)


# ---------------------------------------------------------------------------
# 7. Local --bundle-out / file:// sync & non-destructive restore
# ---------------------------------------------------------------------------

def test_local_bundle_roundtrip_dry_run_and_nondestructive_restore(tmp_path: Path) -> None:
    repo = tmp_path / "source_repo"
    head_oid = _init_git_repo(repo, with_config="repo_id: alpha-repo\n")
    cp_dir = repo / ".cns-local" / "checkpoints"
    cp_dir.mkdir(parents=True)
    (cp_dir / "state.json").write_text('{"seq": 42}\n', encoding="utf-8")

    bundle_path = tmp_path / "exports" / "alpha.cnsrep"
    secret = "super-secret-passphrase-xyz"
    env = {"CNS_REPLICA_PASSPHRASE": secret}

    # Dry run writes nothing
    dry = cns_replica.sync_replica(
        repo,
        bundle_out=bundle_path,
        include_local_checkpoints=True,
        dry_run=True,
        iterations=FAST_ITERS,
        env=env,
    )
    assert dry["dry_run"] is True
    assert dry["written"] is False
    assert not bundle_path.exists()
    assert secret not in json.dumps(dry)

    # Real sync writes 0o600 encrypted bundle
    res = cns_replica.sync_replica(
        repo,
        bundle_out=bundle_path,
        include_local_checkpoints=True,
        iterations=FAST_ITERS,
        env=env,
    )
    assert res["written"] is True
    assert res["encrypted"] is True
    assert bundle_path.is_file()
    assert (os.stat(bundle_path).st_mode & 0o777) == 0o600
    assert secret not in json.dumps(res)
    # No stray .cns-local/storage_scopes.json in export directory!
    assert not (bundle_path.parent / ".cns-local").exists()

    # Wrong expected_sha256 rejected before decryption
    with pytest.raises(cns_replica.ReplicaIntegrityError, match="SHA-256 mismatch"):
        cns_replica.restore_replica_bundle(
            bundle_path,
            tmp_path / "never_created",
            expected_sha256="0" * 64,
            env=env,
        )
    assert not (tmp_path / "never_created").exists()

    # Restore into empty dir via file:// URI
    fresh_target = tmp_path / "restored_fresh"
    restored = cns_replica.restore_replica_bundle(
        bundle_path.as_uri(),
        fresh_target,
        restore_local_checkpoints=True,
        expected_sha256=res["bundle_sha256"],
        env=env,
    )
    assert restored["git_action"] == "cloned"
    assert restored["head_oid"] == head_oid
    assert restored["restored_local_files"] == [".cns-local/checkpoints/state.json"]
    assert (fresh_target / "README.md").read_text(encoding="utf-8") == "# Sample Repo\n"
    cp_restored = fresh_target / ".cns-local" / "checkpoints" / "state.json"
    assert cp_restored.read_text(encoding="utf-8") == '{"seq": 42}\n'
    assert (os.stat(cp_restored).st_mode & 0o777) == 0o600

    # Non-destructive restore into existing repo preserves local edits & files
    (fresh_target / "README.md").write_text("# Local Uncommitted Edit\n", encoding="utf-8")
    cp_restored.write_text('{"seq": 99}\n', encoding="utf-8")
    r2 = cns_replica.restore_replica_bundle(
        bundle_path,
        fresh_target,
        restore_local_checkpoints=True,
        overwrite=False,
        env=env,
    )
    assert r2["git_action"] == "fetched_into_replica_refs"
    assert r2["restored_local_files"] == []
    assert r2["skipped_existing_files"] == [".cns-local/checkpoints/state.json"]
    assert (fresh_target / "README.md").read_text(encoding="utf-8") == "# Local Uncommitted Edit\n"
    assert cp_restored.read_text(encoding="utf-8") == '{"seq": 99}\n'


def test_restore_rejects_malicious_archive_members(tmp_path: Path) -> None:
    def _pack(members: list[tuple[str, bytes, int]]) -> bytes:
        buf = io.BytesIO()
        with gzip.GzipFile(filename="", mode="wb", fileobj=buf, mtime=0) as gz:
            with tarfile.open(fileobj=gz, mode="w") as tf:
                for name, data, mtype in members:
                    ti = tarfile.TarInfo(name=name)
                    if mtype == tarfile.SYMTYPE:
                        ti.type = tarfile.SYMTYPE
                        ti.linkname = "/etc/passwd"
                        tf.addfile(ti)
                    else:
                        ti.size = len(data)
                        tf.addfile(ti, io.BytesIO(data))
        return buf.getvalue()

    manifest = json.dumps({"format": cns_replica.BUNDLE_FORMAT, "entries": []}).encode("utf-8")
    bad_traversal = tmp_path / "trav.tar.gz"
    bad_traversal.write_bytes(_pack([("manifest.json", manifest, tarfile.REGTYPE), ("../evil.txt", b"x", tarfile.REGTYPE)]))
    with pytest.raises(cns_replica.ReplicaIntegrityError, match="Traversal"):
        cns_replica.restore_replica_bundle(bad_traversal, tmp_path / "out1")

    bad_sym = tmp_path / "sym.tar.gz"
    bad_sym.write_bytes(_pack([("manifest.json", manifest, tarfile.REGTYPE), ("link", b"", tarfile.SYMTYPE)]))
    with pytest.raises(cns_replica.ReplicaIntegrityError, match="non-regular"):
        cns_replica.restore_replica_bundle(bad_sym, tmp_path / "out2")


# ---------------------------------------------------------------------------
# 8. Mocked S3/R2 HTTP PUT/GET/HEAD/ListObjectsV2 flow
# ---------------------------------------------------------------------------

def test_mocked_s3_r2_sync_status_and_restore_flow(tmp_path: Path) -> None:
    repo = tmp_path / "s3_repo"
    head_oid = _init_git_repo(
        repo,
        with_config=(
            "repo_id: r2-demo\n"
            "replica:\n"
            "  endpoint: https://acct999.r2.cloudflarestorage.com\n"
            "  bucket: cns-backups\n"
            "  region: auto\n"
            "  prefix: pods\n"
            "  cipher: stdlib-aead\n"
            "  include_local_checkpoints: true\n"
        ),
    )
    cp_dir = repo / ".cns-local" / "pods"
    cp_dir.mkdir(parents=True)
    (cp_dir / "pod-a.json").write_text('{"pod":"a","ok":true}\n', encoding="utf-8")

    fake_opener = _FakeS3Opener()
    env = {
        "AWS_ACCESS_KEY_ID": "AKID_MOCK_1234",
        "AWS_SECRET_ACCESS_KEY": "SECRET_MOCK_MUST_NOT_LEAK",
        "CNS_REPLICA_PASSPHRASE": "PASSPHRASE_MOCK_MUST_NOT_LEAK",
    }

    sync_res = cns_replica.sync_replica(
        repo,
        iterations=FAST_ITERS,
        opener=fake_opener,
        env=env,
    )
    assert sync_res["uploaded"] is True
    assert sync_res["target_type"] == "s3"
    assert sync_res["bucket"] == "cns-backups"
    assert sync_res["object_key"].startswith("pods/r2-demo/")
    serialized_sync = json.dumps(sync_res)
    assert "SECRET_MOCK_MUST_NOT_LEAK" not in serialized_sync
    assert "PASSPHRASE_MOCK_MUST_NOT_LEAK" not in serialized_sync
    assert "AKID_MOCK_1234" not in serialized_sync

    # HEAD hit & miss
    head_hit = cns_replica.s3_head_object(
        "https://acct999.r2.cloudflarestorage.com",
        "cns-backups",
        sync_res["object_key"],
        access_key=env["AWS_ACCESS_KEY_ID"],
        secret_key=env["AWS_SECRET_ACCESS_KEY"],
        opener=fake_opener,
    )
    assert head_hit is not None and head_hit["exists"] is True
    head_miss = cns_replica.s3_head_object(
        "https://acct999.r2.cloudflarestorage.com",
        "cns-backups",
        "pods/r2-demo/does-not-exist.cnsrep",
        access_key=env["AWS_ACCESS_KEY_ID"],
        secret_key=env["AWS_SECRET_ACCESS_KEY"],
        opener=fake_opener,
    )
    assert head_miss is None

    # Status checks remote cleanly without exposing credentials
    st = cns_replica.replica_status(repo, check_remote=True, opener=fake_opener, env=env)
    assert st["remote"]["reachable"] is True
    assert st["remote"]["object_count"] == 1
    assert st["credentials_env"]["secret_key_set"] is True
    assert "SECRET_MOCK_MUST_NOT_LEAK" not in json.dumps(st)

    # Restore directly from s3:// URI
    restored_dir = tmp_path / "restored_from_r2"
    r_res = cns_replica.restore_replica_bundle(
        f"s3://cns-backups/{sync_res['object_key']}",
        restored_dir,
        restore_local_checkpoints=True,
        opener=fake_opener,
        env=env,
        repo_root_for_config=repo,
    )
    assert r_res["head_oid"] == head_oid
    assert r_res["git_action"] == "cloned"
    assert (restored_dir / ".cns-local" / "pods" / "pod-a.json").read_text(encoding="utf-8") == '{"pod":"a","ok":true}\n'


def test_list_objects_xml_rejects_dtd_entity_bomb() -> None:
    malicious_xml = b'<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><ListBucketResult/>'
    with pytest.raises(cns_replica.ReplicaIntegrityError, match="DTD/ENTITY"):
        cns_replica._parse_list_objects_xml(malicious_xml)


def test_s3_dry_run_rejects_ssrf_before_network() -> None:
    with pytest.raises(cns_replica.ReplicaSSRFError):
        cns_replica.sync_replica(
            REPO_ROOT,
            endpoint="https://169.254.169.254",
            bucket="bad-bucket",
            cipher="none",
            allow_unencrypted=True,
            dry_run=True,
        )


# ---------------------------------------------------------------------------
# 9. CLI parser & handler contract (zero secret flags on argv)
# ---------------------------------------------------------------------------

def test_cli_subparser_and_handler_roundtrip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo = tmp_path / "cli_repo"
    _init_git_repo(repo, with_config="repo_id: cli-demo\n")

    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    cns_replica.register_replica_subparser(sub)

    # Confirm secret flags are NOT exposed on argv
    with pytest.raises(SystemExit):
        ap.parse_args(["replica", "sync", "--passphrase", "leak"])
    capsys.readouterr()

    monkeypatch.setenv("CNS_REPLICA_PASSPHRASE", "cli-test-passphrase-123")
    # Status JSON
    args_st = ap.parse_args(["replica", "status", "--repo", str(repo), "--json"])
    assert cns_replica.cmd_replica(args_st) == 0
    st_json = json.loads(capsys.readouterr().out)
    assert st_json["repo_id"] == "cli-demo"
    assert st_json["credentials_env"]["passphrase_set"] is True
    assert "cli-test-passphrase-123" not in json.dumps(st_json)

    # Sync JSON (local bundle-out)
    bundle_out = tmp_path / "cli.cnsrep"
    args_sy = ap.parse_args(["replica", "sync", "--repo", str(repo), "--bundle-out", str(bundle_out), "--json"])
    assert cns_replica.cmd_replica(args_sy) == 0
    sy_json = json.loads(capsys.readouterr().out)
    assert sy_json["written"] is True
    assert bundle_out.is_file()

    # Restore JSON
    target_dir = tmp_path / "cli_restored"
    args_rs = ap.parse_args(["replica", "restore", "--from", str(bundle_out), "--target-dir", str(target_dir), "--json"])
    assert cns_replica.cmd_replica(args_rs) == 0
    rs_json = json.loads(capsys.readouterr().out)
    assert rs_json["git_action"] == "cloned"
    assert (target_dir / "README.md").is_file()
