# -*- coding: utf-8 -*-
"""On-demand LAN HTTP auto-capture proxy for plain-HTTP `/m-api/` requests.

Designed specifically for novice HFUT users on the same Wi-Fi LAN:
  - Disabled by default; starts only when user clicks "开启自动抓包".
  - Sniffs only plain HTTP requests containing a `token` header matching `/m-api/`
    (or Yunzhi `isApp: app` / `platform: android`).
  - HTTPS `CONNECT` tunnels are passed through blindly without MITM decryption.
  - Guards upstream connections against loopback / link-local SSRF unless explicitly
    allowed in unit tests (`allow_loopback_upstream=True`).
  - Keeps captured data in memory only (never written to disk), and auto-stops
    immediately after capturing one valid credential or after `timeout_s` seconds.
"""
from __future__ import annotations

import ipaddress
import select
import socket
import socketserver
import threading
import time
import urllib.parse

from ..timeutil import format_epoch_cn

MAX_HEADER_BYTES = 64 * 1024
MAX_BODY_BYTES = 5 * 1024 * 1024
RELAY_IDLE_TIMEOUT_S = 30.0


def detect_lan_ips() -> list[str]:
    """Return usable non-loopback IPv4 LAN addresses, primary interface first."""
    candidates: list[str] = []
    # Primary route probe via UDP connect (does not transmit any packet)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(('223.5.5.5', 80))
            ip = s.getsockname()[0]
            if ip:
                candidates.append(ip)
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and ip not in candidates:
                candidates.append(ip)
    except OSError:
        pass

    result: list[str] = []
    for ip in candidates:
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if addr.version != 4 or addr.is_loopback or addr.is_link_local or addr.is_unspecified:
            continue
        if ip not in result:
            result.append(ip)

    # Prefer RFC1918 LAN addresses (192.168.*, 10.*, 172.16-31.*) ahead of virtual/TUN IPs (e.g. 198.18.* Clash fake-IP)
    def _ip_rank(ip_s: str) -> tuple[int, int]:
        a = ipaddress.ip_address(ip_s)
        oct0 = int(ip_s.split('.')[0])
        if ip_s.startswith('192.168.'):
            return (0, candidates.index(ip_s))
        if oct0 == 10 or (oct0 == 172 and 16 <= int(ip_s.split('.')[1]) <= 31):
            return (1, candidates.index(ip_s))
        if oct0 == 198 and int(ip_s.split('.')[1]) in (18, 19):
            return (3, candidates.index(ip_s))
        if a.is_private:
            return (2, candidates.index(ip_s))
        return (4, candidates.index(ip_s))

    result.sort(key=_ip_rank)
    return result


def _is_forbidden_upstream_host(host: str, allow_loopback: bool) -> bool:
    h = str(host or '').strip().strip('[]').lower()
    if not h:
        return True
    if allow_loopback:
        return False
    if h == 'localhost' or h.endswith('.localhost'):
        return True
    try:
        addr = ipaddress.ip_address(h)
    except ValueError:
        return False
    return addr.is_loopback or addr.is_link_local or addr.is_unspecified or addr.is_multicast


def _mask_token(token: str) -> str:
    t = str(token or '')
    if len(t) > 10:
        return t[:4] + '…' + t[-4:]
    return '*' * len(t)


def _read_http_head(conn: socket.socket) -> tuple[bytes, bytes]:
    buf = b''
    while b'\r\n\r\n' not in buf:
        chunk = conn.recv(4096)
        if not chunk:
            break
        buf += chunk
        if len(buf) > MAX_HEADER_BYTES:
            raise ValueError('HTTP request header too large')
    if b'\r\n\r\n' not in buf:
        return buf, b''
    head, rest = buf.split(b'\r\n\r\n', 1)
    return head, rest


def _read_exact(conn: socket.socket, initial: bytes, needed: int) -> bytes:
    if needed <= 0:
        return b''
    if needed > MAX_BODY_BYTES:
        raise ValueError('HTTP request body too large')
    buf = initial
    while len(buf) < needed:
        chunk = conn.recv(min(16384, needed - len(buf)))
        if not chunk:
            break
        buf += chunk
    return buf[:needed]


def _relay_bidirectional(client: socket.socket, upstream: socket.socket) -> None:
    sockets = [client, upstream]
    try:
        while True:
            readable, _, exceptional = select.select(sockets, [], sockets, RELAY_IDLE_TIMEOUT_S)
            if exceptional or not readable:
                break
            for src in readable:
                data = src.recv(16384)
                if not data:
                    return
                dst = upstream if src is client else client
                dst.sendall(data)
    except OSError:
        return


def _build_capture_payload(headers_orig: list[tuple[str, str]], full_url: str, origin_path: str) -> dict | None:
    h_low: dict[str, str] = {}
    hdr_dict: dict[str, str] = {}
    for k, v in headers_orig:
        lk = k.lower()
        if lk in ('proxy-connection', 'proxy-authorization'):
            continue
        hdr_dict[k] = v
        h_low[lk] = v.strip()
    token = h_low.get('token', '')
    if not token:
        return None
    is_yunzhi = (
        '/m-api/' in origin_path.lower()
        or '/m-api/' in full_url.lower()
        or h_low.get('isapp', '').lower() == 'app'
        or h_low.get('platform', '').lower() == 'android'
    )
    if not is_yunzhi:
        return None

    cap_base = ''
    idx = full_url.lower().find('/m-api/')
    if idx >= 0:
        cap_base = full_url[:idx + len('/m-api/')]

    capture_json = {
        'headers': hdr_dict,
        'url': full_url,
    }
    return {
        'has_token': True,
        'token': token,
        'token_masked': _mask_token(token),
        'device_id': h_low.get('deviceid', ''),
        'device_name': h_low.get('devicename', ''),
        'app_version': h_low.get('version', ''),
        'sys_version': h_low.get('sysversion', ''),
        'user_agent': h_low.get('user-agent', ''),
        'capture_url': full_url,
        'capture_base': cap_base,
        'captured_at': format_epoch_cn(time.time()),
        'capture_json': capture_json,
    }


def _parse_host_port(raw: str, default_port: int) -> tuple[str, int]:
    parsed = urllib.parse.urlparse('//' + raw.strip())
    host = parsed.hostname or ''
    port = parsed.port or default_port
    if not host or not (1 <= port <= 65535):
        raise ValueError('invalid host:port')
    return host, port


class _CaptureTCPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class CaptureProxyManager:
    """Thread-safe controller for the temporary LAN HTTP auto-capture proxy."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._server: _CaptureTCPServer | None = None
        self._thread: threading.Thread | None = None
        self._timer: threading.Timer | None = None
        self._active = False
        self._port = 0
        self._bind_host = '0.0.0.0'
        self._started_at = 0.0
        self._timeout_s = 180
        self._requests_seen = 0
        self._captured: dict | None = None
        self._error = ''
        self._allow_loopback_upstream = False

    def _status_locked(self) -> dict:
        lan_ips = detect_lan_ips()
        remaining = 0
        if self._active:
            remaining = max(0, int(round(self._timeout_s - (time.time() - self._started_at))))
        return {
            'ok': True,
            'active': self._active,
            'port': self._port if self._active else 0,
            'bind_host': self._bind_host,
            'lan_ips': lan_ips,
            'primary_ip': lan_ips[0] if lan_ips else '127.0.0.1',
            'timeout_s': self._timeout_s,
            'remaining_s': remaining,
            'requests_seen': self._requests_seen,
            'captured': dict(self._captured) if self._captured else None,
            'error': self._error,
        }

    def status(self) -> dict:
        with self._lock:
            return self._status_locked()

    def start(
        self,
        port: int = 8888,
        timeout_s: int = 180,
        bind_host: str = '0.0.0.0',
        allow_loopback_upstream: bool = False,
    ) -> dict:
        with self._lock:
            if self._active:
                return self._status_locked()
            clamped_timeout = max(15, min(300, int(timeout_s or 180)))
            req_port = int(port if port is not None else 8888)
            candidates = [0] if req_port == 0 else [req_port, req_port + 1, req_port + 2, req_port + 3, 0]
            handler_cls = self._make_handler_class()
            srv = None
            last_exc: Exception | None = None
            for cand in candidates:
                try:
                    srv = _CaptureTCPServer((bind_host, cand), handler_cls)
                    break
                except OSError as exc:
                    last_exc = exc
            if srv is None:
                self._error = '无法启动抓包代理：%s' % (last_exc or '端口不可用')
                st = self._status_locked()
                st['ok'] = False
                return st

            self._server = srv
            self._port = int(srv.server_address[1])
            self._bind_host = str(bind_host)
            self._started_at = time.time()
            self._timeout_s = clamped_timeout
            self._requests_seen = 0
            self._captured = None
            self._error = ''
            self._allow_loopback_upstream = bool(allow_loopback_upstream)
            self._active = True

            t = threading.Thread(target=self._serve_loop, args=(srv,), daemon=True)
            self._thread = t
            t.start()

            timer = threading.Timer(clamped_timeout, self.stop)
            timer.daemon = True
            self._timer = timer
            timer.start()
            return self._status_locked()

    def _serve_loop(self, srv: _CaptureTCPServer) -> None:
        try:
            srv.serve_forever(poll_interval=0.25)
        except Exception:  # noqa: BLE001
            pass

    def stop(self) -> dict:
        with self._lock:
            srv = self._server
            timer = self._timer
            self._server = None
            self._thread = None
            self._timer = None
            self._active = False
            self._port = 0
            st = self._status_locked()
        if timer is not None:
            timer.cancel()
        if srv is not None:
            try:
                srv.shutdown()
            except OSError:
                pass
            try:
                srv.server_close()
            except OSError:
                pass
        return st

    def clear(self) -> dict:
        with self._lock:
            self._captured = None
            self._requests_seen = 0
            self._error = ''
            return self._status_locked()

    def _record_request(self, captured: dict | None) -> bool:
        """Increment counter; return True if this request captured a credential (should auto-stop)."""
        with self._lock:
            self._requests_seen += 1
            if captured and self._captured is None:
                self._captured = captured
                return True
        return False

    def _make_handler_class(self):
        manager = self

        class _ProxyHandler(socketserver.BaseRequestHandler):
            def handle(self) -> None:
                conn = self.request
                conn.settimeout(15.0)
                try:
                    head_bytes, rest = _read_http_head(conn)
                    if not head_bytes or b'\r\n' not in head_bytes and b' ' not in head_bytes:
                        return
                    lines = head_bytes.decode('latin-1', errors='replace').split('\r\n')
                    req_line = lines[0].strip()
                    parts = req_line.split(' ')
                    if len(parts) < 3:
                        return
                    method, target, version = parts[0].upper(), parts[1], parts[2]
                    headers_orig: list[tuple[str, str]] = []
                    h_low: dict[str, str] = {}
                    for line in lines[1:]:
                        if ':' not in line:
                            continue
                        k, v = line.split(':', 1)
                        ks, vs = k.strip(), v.strip()
                        headers_orig.append((ks, vs))
                        h_low[ks.lower()] = vs

                    with manager._lock:
                        allow_lb = manager._allow_loopback_upstream

                    if method == 'CONNECT':
                        try:
                            host, port = _parse_host_port(target, 443)
                        except ValueError:
                            conn.sendall(b'HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n')
                            return
                        if _is_forbidden_upstream_host(host, allow_lb):
                            conn.sendall(b'HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n')
                            return
                        try:
                            upstream = socket.create_connection((host, port), timeout=10.0)
                        except OSError:
                            conn.sendall(b'HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n')
                            return
                        with upstream:
                            upstream.settimeout(RELAY_IDLE_TIMEOUT_S)
                            conn.settimeout(RELAY_IDLE_TIMEOUT_S)
                            conn.sendall(b'HTTP/1.1 200 Connection Established\r\n\r\n')
                            _relay_bidirectional(conn, upstream)
                        return

                    # Plain HTTP request forwarding + sniffing
                    parsed = urllib.parse.urlsplit(target)
                    if parsed.scheme and parsed.netloc:
                        host = parsed.hostname or ''
                        port = parsed.port or (443 if parsed.scheme.lower() == 'https' else 80)
                        origin_path = parsed.path or '/'
                        if parsed.query:
                            origin_path += '?' + parsed.query
                        full_url = target
                    else:
                        host_hdr = h_low.get('host', '')
                        try:
                            host, port = _parse_host_port(host_hdr, 80)
                        except ValueError:
                            conn.sendall(b'HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n')
                            return
                        origin_path = target if target.startswith('/') else ('/' + target)
                        full_url = 'http://%s%s' % (host_hdr, origin_path)

                    content_len = 0
                    if 'content-length' in h_low:
                        try:
                            content_len = max(0, int(h_low['content-length']))
                        except ValueError:
                            conn.sendall(b'HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n')
                            return
                    body = _read_exact(conn, rest, content_len) if content_len > 0 else b''

                    captured = _build_capture_payload(headers_orig, full_url, origin_path)
                    should_stop = manager._record_request(captured)

                    if _is_forbidden_upstream_host(host, allow_lb):
                        conn.sendall(b'HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n')
                    else:
                        out_lines = [f'{method} {origin_path} {version}']
                        for k, v in headers_orig:
                            lk = k.lower()
                            if lk in ('proxy-connection', 'proxy-authorization', 'connection'):
                                continue
                            out_lines.append(f'{k}: {v}')
                        out_lines.append('Connection: close')
                        req_raw = ('\r\n'.join(out_lines) + '\r\n\r\n').encode('latin-1', errors='replace') + body
                        try:
                            with socket.create_connection((host, port), timeout=10.0) as upstream:
                                upstream.settimeout(15.0)
                                upstream.sendall(req_raw)
                                while True:
                                    chunk = upstream.recv(16384)
                                    if not chunk:
                                        break
                                    conn.sendall(chunk)
                        except OSError:
                            try:
                                conn.sendall(b'HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n')
                            except OSError:
                                pass

                    if should_stop:
                        threading.Thread(target=manager.stop, daemon=True).start()
                except (OSError, ValueError):
                    return

        return _ProxyHandler
