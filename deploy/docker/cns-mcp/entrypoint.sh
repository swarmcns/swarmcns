#!/usr/bin/env sh
set -eu

REPO_ROOT="${CNS_REPO_ROOT:-/var/lib/swarmcns/repo}"
SECRET_SRC="${CNS_MCP_TOKENS_SECRET_PATH:-/etc/swarmcns/secrets/mcp_http_tokens.json}"
INTERNAL_PORT="${CNS_MCP_INTERNAL_PORT:-18766}"
MCP_PROFILE="${CNS_MCP_PROFILE:-readonly}"
MCP_RATE_LIMIT="${CNS_MCP_RATE_LIMIT:-60}"
MCP_AGENT="${CNS_MCP_AGENT:-cns-mcp}"

# Stage the read-only mounted Kubernetes Secret into an ephemeral in-memory
# emptyDir as a regular 0600 file (resolving kubelet ..data symlinks on read,
# never creating symlinks at the destination, and never logging secret contents).
python3 - "$SECRET_SRC" "$REPO_ROOT" <<'PY'
import json
import os
import stat
import sys
import tempfile

secret_src = sys.argv[1]
repo_root = sys.argv[2]

if not os.path.exists(secret_src):
    sys.stderr.write(f"ERROR: Secret token store not found at {secret_src}\n")
    sys.exit(2)

try:
    with open(secret_src, "rb") as fh:
        raw = fh.read()
except OSError as exc:
    sys.stderr.write(f"ERROR: Failed reading secret token store: {exc}\n")
    sys.exit(2)

if not raw.strip():
    sys.stderr.write("ERROR: Secret token store is empty\n")
    sys.exit(2)

try:
    parsed = json.loads(raw.decode("utf-8"))
except (UnicodeDecodeError, json.JSONDecodeError):
    sys.stderr.write("ERROR: Secret token store is not valid UTF-8 JSON\n")
    sys.exit(2)

if not isinstance(parsed, dict) or not isinstance(parsed.get("tokens"), dict):
    sys.stderr.write("ERROR: Secret token store schema invalid (expected object with 'tokens' dict)\n")
    sys.exit(2)

local_dir = os.path.join(repo_root, ".cns-local")
if os.path.islink(local_dir):
    sys.stderr.write("ERROR: Refusing symlinked .cns-local directory\n")
    sys.exit(2)
os.makedirs(local_dir, mode=0o700, exist_ok=True)
try:
    os.chmod(local_dir, 0o700)
except OSError:
    pass

target = os.path.join(local_dir, "mcp_http_tokens.json")
if os.path.islink(target):
    sys.stderr.write("ERROR: Refusing symlinked mcp_http_tokens.json destination\n")
    sys.exit(2)

fd, tmp_path = tempfile.mkstemp(prefix=".mcp_tokens_", suffix=".tmp", dir=local_dir)
try:
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "wb") as out_fh:
        out_fh.write(raw)
        out_fh.flush()
        os.fsync(out_fh.fileno())
    os.replace(tmp_path, target)
except Exception as exc:
    try:
        os.unlink(tmp_path)
    except OSError:
        pass
    sys.stderr.write(f"ERROR: Failed staging token store: {exc}\n")
    sys.exit(2)

st = os.lstat(target)
if not stat.S_ISREG(st.st_mode) or (stat.S_IMODE(st.st_mode) & 0o077):
    sys.stderr.write("ERROR: Staged token store failed regular-file 0600 invariant\n")
    sys.exit(2)
PY

if [ "${1:-}" = "--stage-only" ]; then
    exit 0
fi

MCP_PID=""
PROXY_PID=""

cleanup() {
    trap - TERM INT
    if [ -n "$PROXY_PID" ]; then
        kill -TERM "$PROXY_PID" 2>/dev/null || true
    fi
    if [ -n "$MCP_PID" ]; then
        kill -TERM "$MCP_PID" 2>/dev/null || true
    fi
    wait 2>/dev/null || true
}

on_signal() {
    cleanup
    exit 0
}

trap on_signal TERM INT

cns mcp serve \
    --repo "$REPO_ROOT" \
    --transport http \
    --host 127.0.0.1 \
    --port "$INTERNAL_PORT" \
    --profile "$MCP_PROFILE" \
    --rate-limit "$MCP_RATE_LIMIT" \
    --agent "$MCP_AGENT" &
MCP_PID=$!

# Wait for loopback cns-mcp health before exposing proxy.
python3 - "$INTERNAL_PORT" "$MCP_PID" <<'PY'
import os
import sys
import time
import urllib.request

port = sys.argv[1]
mcp_pid = int(sys.argv[2])
url = f"http://127.0.0.1:{port}/health"
deadline = time.monotonic() + 20.0
while time.monotonic() < deadline:
    try:
        os.kill(mcp_pid, 0)
    except ProcessLookupError:
        sys.stderr.write("ERROR: loopback cns-mcp exited before becoming healthy\n")
        sys.exit(1)
    try:
        with urllib.request.urlopen(url, timeout=2) as resp:
            if resp.status == 200:
                sys.exit(0)
    except Exception:
        time.sleep(0.2)
sys.stderr.write("ERROR: timed out waiting for loopback cns-mcp /health\n")
sys.exit(1)
PY

python3 /usr/local/bin/k8s_pod_proxy.py &
PROXY_PID=$!

# Exit if either process terminates so Kubernetes restarts the pod cleanly.
while true; do
    if ! kill -0 "$MCP_PID" 2>/dev/null; then
        cleanup
        exit 1
    fi
    if ! kill -0 "$PROXY_PID" 2>/dev/null; then
        cleanup
        exit 1
    fi
    sleep 1
done
