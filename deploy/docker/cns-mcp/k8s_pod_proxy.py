#!/usr/bin/env python3
"""In-pod reverse proxy for SwarmCNS Streamable-HTTP MCP in Kubernetes.

Forwards strictly validated in-cluster requests on ``:<listen_port>/mcp`` to
the unmodified loopback ``framework/cns_mcp_http.py`` server running on
``127.0.0.1:<internal_port>``.

Security invariants:
1. Fails closed unless ``KUBERNETES_SERVICE_HOST`` is set and non-empty.
2. Enforces a strict ``Host`` header allowlist (``localhost``, ``127.0.0.1``,
   ``::1``, ``POD_IP``, ``<service>.<namespace>.svc.cluster.local`` forms, and
   explicitly configured DNS hostnames).
3. Serves ``/health`` (liveness) and ``/readyz`` (upstream ``/health`` +
   ``token_store_valid`` check); proxies only ``/mcp`` to loopback upstream.
4. Never logs ``Authorization`` headers or secret material.
5. Uses pure Python 3.9+ standard library only.
"""

from __future__ import annotations

import http.client
import http.server
import ipaddress
import json
import os
import re
import socketserver
import sys
import threading
import urllib.parse
from typing import Mapping, Optional, Sequence

MAX_BODY_BYTES = 4 * 1024 * 1024
CLIENT_SOCKET_TIMEOUT_SECONDS = 30.0
MAX_CONCURRENT_REQUESTS = 128
UPSTREAM_TIMEOUT_SECONDS = 30.0
READYZ_TIMEOUT_SECONDS = 3.0
ALLOWED_MCP_METHODS = frozenset({"POST", "GET", "DELETE", "PATCH"})
HOP_BY_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)
FORWARDED_REQUEST_HEADERS = (
    "authorization",
    "content-type",
    "accept",
    "mcp-session-id",
    "mcp-protocol-version",
    "last-event-id",
    "user-agent",
)
_DNS_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_HOSTNAME_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$"
)


def _has_ctl_chars(value: str) -> bool:
    """Return True if value contains CR, LF, or any other ASCII control character."""
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)


def _normalize_host_entry(raw: str) -> Optional[str]:
    candidate = str(raw or "").strip().lower()
    if not candidate or any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in candidate):
        return None
    if "*" in candidate or "/" in candidate or "@" in candidate or "://" in candidate:
        return None
    if candidate.startswith("[") and candidate.endswith("]"):
        inner = candidate[1:-1]
        try:
            return str(ipaddress.ip_address(inner))
        except ValueError:
            return None
    try:
        return str(ipaddress.ip_address(candidate))
    except ValueError:
        pass
    stripped = candidate.rstrip(".")
    if len(stripped) > 253 or not _HOSTNAME_RE.match(stripped):
        return None
    return stripped


def _parse_host_header(host_header: str) -> Optional[str]:
    raw = str(host_header or "").strip()
    if not raw or any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw):
        return None
    if "/" in raw or "@" in raw or "?" in raw or "#" in raw or "\\" in raw:
        return None
    if raw.startswith("["):
        end = raw.find("]")
        if end <= 1:
            return None
        host_part = raw[1:end]
        rest = raw[end + 1 :]
        if rest:
            if not rest.startswith(":") or not rest[1:].isdigit():
                return None
            port_num = int(rest[1:])
            if port_num < 1 or port_num > 65535:
                return None
        try:
            return str(ipaddress.ip_address(host_part))
        except ValueError:
            return None
    if raw.count(":") > 1:
        # Unbracketed IPv6 literal is ambiguous with port in Host headers.
        return None
    if ":" in raw:
        host_part, port_str = raw.split(":", 1)
        if not port_str.isdigit():
            return None
        port_num = int(port_str)
        if port_num < 1 or port_num > 65535:
            return None
    else:
        host_part = raw
    return _normalize_host_entry(host_part)


def build_allowed_hosts(
    *,
    service_name: str = "",
    namespace: str = "",
    pod_ip: str = "",
    extra_hosts: Sequence[str] = (),
) -> frozenset[str]:
    """Construct the strict normalized Host header allowlist for this pod."""
    allowed = {"localhost", "127.0.0.1", "::1"}
    norm_pod_ip = _normalize_host_entry(pod_ip)
    if norm_pod_ip:
        allowed.add(norm_pod_ip)
    svc = str(service_name or "").strip().lower()
    ns = str(namespace or "").strip().lower()
    if svc and _DNS_LABEL_RE.match(svc):
        allowed.add(svc)
        if ns and _DNS_LABEL_RE.match(ns):
            allowed.add(f"{svc}.{ns}")
            allowed.add(f"{svc}.{ns}.svc")
            allowed.add(f"{svc}.{ns}.svc.cluster.local")
    for item in extra_hosts:
        norm = _normalize_host_entry(item)
        if norm:
            allowed.add(norm)
    return frozenset(allowed)


def is_allowed_host_header(host_header: str, allowed_hosts: frozenset[str]) -> bool:
    """Return True iff the HTTP Host header parses cleanly and matches ``allowed_hosts``."""
    parsed = _parse_host_header(host_header)
    if parsed is None:
        return False
    return parsed in allowed_hosts


def check_in_cluster_env(env: Optional[Mapping[str, str]] = None) -> str:
    """Require ``KUBERNETES_SERVICE_HOST`` so the proxy never runs outside Kubernetes."""
    source = os.environ if env is None else env
    k8s_host = str(source.get("KUBERNETES_SERVICE_HOST") or "").strip()
    if not k8s_host:
        raise RuntimeError(
            "KUBERNETES_SERVICE_HOST is required; refusing to start in-pod proxy outside Kubernetes."
        )
    return k8s_host


def _probe_upstream_ready(internal_port: int, timeout: float = READYZ_TIMEOUT_SECONDS) -> tuple[bool, dict]:
    conn: Optional[http.client.HTTPConnection] = None
    try:
        conn = http.client.HTTPConnection("127.0.0.1", internal_port, timeout=timeout)
        conn.request("GET", "/health", headers={"Host": f"127.0.0.1:{internal_port}"})
        resp = conn.getresponse()
        body = resp.read(65536)
        if resp.status != 200:
            return False, {"ok": False, "upstream_status": resp.status}
        data = json.loads(body.decode("utf-8"))
        ready = bool(isinstance(data, dict) and data.get("ok") is True and data.get("token_store_valid") is True)
        return ready, {
            "ok": ready,
            "service": "cns-mcp-k8s-proxy",
            "upstream_ok": bool(isinstance(data, dict) and data.get("ok") is True),
            "token_store_valid": bool(isinstance(data, dict) and data.get("token_store_valid") is True),
        }
    except Exception:
        return False, {"ok": False, "service": "cns-mcp-k8s-proxy", "reason": "upstream_unavailable"}
    finally:
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass


class _ThreadingProxyHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def create_proxy_server(
    *,
    listen_host: str = "0.0.0.0",
    listen_port: int = 8766,
    internal_port: int = 18766,
    allowed_hosts: frozenset[str],
    env: Optional[Mapping[str, str]] = None,
    upstream_timeout: float = UPSTREAM_TIMEOUT_SECONDS,
    client_timeout: float = CLIENT_SOCKET_TIMEOUT_SECONDS,
    max_concurrent_requests: int = MAX_CONCURRENT_REQUESTS,
) -> _ThreadingProxyHTTPServer:
    """Create the configured in-pod reverse proxy server (fails closed outside K8s)."""
    check_in_cluster_env(env)
    upstream_host_hdr = f"127.0.0.1:{int(internal_port)}"
    concurrency_sem = threading.BoundedSemaphore(max(1, int(max_concurrent_requests)))

    class _ProxyHandler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def setup(self) -> None:
            super().setup()
            try:
                self.request.settimeout(float(client_timeout))
            except OSError:
                pass

        def _run_bounded(self, fn, *, head_only: bool = False) -> None:
            if not concurrency_sem.acquire(blocking=False):
                self._send_json(
                    503,
                    {"error": "service_unavailable", "message": "Proxy concurrency limit reached."},
                    head_only=head_only,
                )
                return
            try:
                fn()
            finally:
                concurrency_sem.release()

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            # Minimal structured metadata only; never log headers or auth tokens.
            sys.stderr.write(f"cns-mcp-proxy: {format % args}\n")

        def _send_json(self, status: int, payload: dict, *, head_only: bool = False) -> None:
            raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Connection", "close")
            self.end_headers()
            if not head_only:
                self.wfile.write(raw)
                self.wfile.flush()
            self.close_connection = True

        def _validate_host(self, *, head_only: bool = False) -> bool:
            host_hdrs = self.headers.get_all("Host") or []
            if len(host_hdrs) != 1:
                self._send_json(
                    400,
                    {"error": "invalid_host_header", "message": "Exactly one Host header is required."},
                    head_only=head_only,
                )
                return False
            host_hdr = str(host_hdrs[0] or "")
            if not is_allowed_host_header(host_hdr, allowed_hosts):
                self._send_json(
                    403,
                    {"error": "deny_invalid_host_header", "message": "Host header not in pod allowlist."},
                    head_only=head_only,
                )
                return False
            return True

        def _handle_health_or_ready(self, path: str, *, head_only: bool) -> bool:
            if path == "/health":
                self._send_json(
                    200,
                    {"ok": True, "service": "cns-mcp-k8s-proxy", "in_cluster": True},
                    head_only=head_only,
                )
                return True
            if path == "/readyz":
                ready, payload = _probe_upstream_ready(int(internal_port))
                self._send_json(200 if ready else 503, payload, head_only=head_only)
                return True
            return False

        def _proxy_mcp(self, method: str) -> None:
            if method not in ALLOWED_MCP_METHODS:
                self._send_json(405, {"error": "method_not_allowed"})
                return
            split = urllib.parse.urlsplit(self.path or "/")
            if split.path != "/mcp":
                self._send_json(404, {"error": "not_found"})
                return

            te_hdrs = self.headers.get_all("Transfer-Encoding") or []
            if te_hdrs:
                self._send_json(
                    411,
                    {"error": "length_required", "message": "Transfer-Encoding is not supported; send Content-Length."},
                )
                return

            cl_hdrs = self.headers.get_all("Content-Length") or []
            if len(cl_hdrs) > 1:
                self._send_json(400, {"error": "duplicate_content_length"})
                return

            body: Optional[bytes] = None
            if len(cl_hdrs) == 1:
                cl_raw = str(cl_hdrs[0]).strip()
                if not cl_raw or not all("0" <= ch <= "9" for ch in cl_raw):
                    self._send_json(400, {"error": "invalid_content_length"})
                    return
                content_length = int(cl_raw)
                if content_length > MAX_BODY_BYTES:
                    self._send_json(413, {"error": "payload_too_large"})
                    return
                if content_length > 0:
                    body = self.rfile.read(content_length)
                    if len(body) != content_length:
                        self._send_json(400, {"error": "incomplete_request_body"})
                        return
            elif method == "POST":
                body = b""

            target = f"{split.path}?{split.query}" if split.query else split.path
            fwd_headers = {"Host": upstream_host_hdr}
            for hdr_name in FORWARDED_REQUEST_HEADERS:
                vals = self.headers.get_all(hdr_name) or []
                if not vals:
                    continue
                for val in vals:
                    if _has_ctl_chars(str(val)):
                        self._send_json(400, {"error": "invalid_header_value"})
                        return
                if hdr_name == "accept" and len(vals) > 1:
                    fwd_headers[hdr_name] = ", ".join(str(v) for v in vals)
                else:
                    fwd_headers[hdr_name] = str(vals[0])
            if body is not None:
                fwd_headers["Content-Length"] = str(len(body))

            conn: Optional[http.client.HTTPConnection] = None
            headers_sent = False
            try:
                conn = http.client.HTTPConnection("127.0.0.1", int(internal_port), timeout=upstream_timeout)
                conn.request(method, target, body=body, headers=fwd_headers)
                resp = conn.getresponse()

                content_type = str(resp.getheader("Content-Type") or "")
                is_sse = "text/event-stream" in content_type.lower()

                if is_sse:
                    sock = getattr(conn, "sock", None)
                    if sock is None:
                        raw_fp = getattr(getattr(resp, "fp", None), "raw", None)
                        sock = getattr(raw_fp, "_sock", None)
                    if sock is not None:
                        try:
                            sock.settimeout(None)
                        except OSError:
                            pass
                    self.send_response(resp.status, resp.reason)
                    for key, val in resp.getheaders():
                        low = key.lower()
                        if low in HOP_BY_HOP_HEADERS or low in ("content-length", "server", "date"):
                            continue
                        self.send_header(key, val)
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    headers_sent = True
                    while True:
                        chunk = resp.read1(4096) if hasattr(resp, "read1") else resp.read(4096)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        self.wfile.flush()
                else:
                    resp_body = resp.read(MAX_BODY_BYTES + 1)
                    if len(resp_body) > MAX_BODY_BYTES:
                        self._send_json(
                            502,
                            {
                                "error": "bad_gateway",
                                "message": "Upstream response exceeded maximum allowed size.",
                            },
                        )
                        return
                    self.send_response(resp.status, resp.reason)
                    for key, val in resp.getheaders():
                        low = key.lower()
                        if low in HOP_BY_HOP_HEADERS or low in ("content-length", "server", "date"):
                            continue
                        self.send_header(key, val)
                    if resp.status not in (204, 304):
                        self.send_header("Content-Length", str(len(resp_body)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    headers_sent = True
                    if resp_body and resp.status not in (204, 304):
                        self.wfile.write(resp_body)
                        self.wfile.flush()
                self.close_connection = True
            except Exception:
                if not headers_sent:
                    try:
                        self._send_json(502, {"error": "bad_gateway", "message": "Loopback MCP server unreachable."})
                    except OSError:
                        pass
                self.close_connection = True
            finally:
                if conn is not None:
                    try:
                        conn.close()
                    except OSError:
                        pass

        def do_HEAD(self) -> None:  # noqa: N802
            def _handle() -> None:
                if not self._validate_host(head_only=True):
                    return
                path = urllib.parse.urlsplit(self.path or "/").path or "/"
                if self._handle_health_or_ready(path, head_only=True):
                    return
                self._send_json(404, {"error": "not_found"}, head_only=True)

            self._run_bounded(_handle, head_only=True)

        def do_GET(self) -> None:  # noqa: N802
            def _handle() -> None:
                if not self._validate_host():
                    return
                path = urllib.parse.urlsplit(self.path or "/").path or "/"
                if self._handle_health_or_ready(path, head_only=False):
                    return
                self._proxy_mcp("GET")

            self._run_bounded(_handle)

        def do_POST(self) -> None:  # noqa: N802
            def _handle() -> None:
                if not self._validate_host():
                    return
                self._proxy_mcp("POST")

            self._run_bounded(_handle)

        def do_DELETE(self) -> None:  # noqa: N802
            def _handle() -> None:
                if not self._validate_host():
                    return
                self._proxy_mcp("DELETE")

            self._run_bounded(_handle)

        def do_PATCH(self) -> None:  # noqa: N802
            def _handle() -> None:
                if not self._validate_host():
                    return
                self._proxy_mcp("PATCH")

            self._run_bounded(_handle)

    return _ThreadingProxyHTTPServer((listen_host, int(listen_port)), _ProxyHandler)


def main() -> int:
    try:
        check_in_cluster_env()
    except RuntimeError as exc:
        sys.stderr.write(f"ERROR: {exc}\n")
        return 2

    listen_host = os.environ.get("CNS_MCP_LISTEN_HOST", "0.0.0.0").strip() or "0.0.0.0"
    listen_port = int(os.environ.get("CNS_MCP_LISTEN_PORT", "8766"))
    internal_port = int(os.environ.get("CNS_MCP_INTERNAL_PORT", "18766"))
    service_name = os.environ.get("CNS_MCP_SERVICE_NAME", "swarmcns-cns-mcp")
    namespace = os.environ.get("CNS_NAMESPACE") or os.environ.get("POD_NAMESPACE") or "swarmcns"
    pod_ip = os.environ.get("POD_IP", "")
    extra_raw = os.environ.get("CNS_MCP_EXTRA_ALLOWED_HOSTS", "")
    extra_hosts = [item.strip() for item in extra_raw.split(",") if item.strip()]

    allowed_hosts = build_allowed_hosts(
        service_name=service_name,
        namespace=namespace,
        pod_ip=pod_ip,
        extra_hosts=extra_hosts,
    )
    server = create_proxy_server(
        listen_host=listen_host,
        listen_port=listen_port,
        internal_port=internal_port,
        allowed_hosts=allowed_hosts,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
