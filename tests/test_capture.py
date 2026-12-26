# -*- coding: utf-8 -*-
"""Tests for the on-demand LAN HTTP auto-capture proxy and /api/capture/* routes."""
import json
import socket
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from yunzhi_workbench.server import create_server
from yunzhi_workbench.server.capture import CaptureProxyManager


class _EchoHTTPHandler(BaseHTTPRequestHandler):
    received = []

    def log_message(self, format, *args):
        pass

    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0)
        body = self.rfile.read(n) if n > 0 else b''
        self.__class__.received.append({
            'path': self.path,
            'token': self.headers.get('token'),
            'body': body.decode('utf-8', 'replace'),
        })
        resp = b'{"code":200,"msg":"ok"}'
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(resp)))
        self.end_headers()
        self.wfile.write(resp)


def test_capture_proxy_sniffs_mapi_forwards_and_autostops():
    _EchoHTTPHandler.received = []
    upstream = ThreadingHTTPServer(('127.0.0.1', 0), _EchoHTTPHandler)
    up_port = upstream.server_address[1]
    ut = threading.Thread(target=upstream.serve_forever, daemon=True)
    ut.start()

    mgr = CaptureProxyManager()
    st = mgr.start(port=0, timeout_s=30, bind_host='127.0.0.1', allow_loopback_upstream=True)
    assert st['ok'] is True and st['active'] is True
    proxy_port = st['port']
    try:
        tok = '44444444-4444-4444-4444-444444444444'
        dev_id = 'c' * 64
        payload = b'{"probe":1}'
        req = (
            f'POST http://127.0.0.1:{up_port}/m-api/run/getHomeRunInfo HTTP/1.1\r\n'
            f'Host: 127.0.0.1:{up_port}\r\n'
            f'token: {tok}\r\n'
            f'deviceId: {dev_id}\r\n'
            f'deviceName: HONOR(XXX-AN10)\r\n'
            f'version: 3.6.8\r\n'
            f'sysVersion: 17\r\n'
            f'User-Agent: okhttp/4.9.1\r\n'
            f'Content-Length: {len(payload)}\r\n'
            f'Connection: close\r\n\r\n'
        ).encode('latin-1') + payload

        with socket.create_connection(('127.0.0.1', proxy_port), timeout=5) as sock:
            sock.sendall(req)
            resp = b''
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                resp += chunk

        assert b'200 OK' in resp and b'"code":200' in resp
        assert len(_EchoHTTPHandler.received) == 1
        assert _EchoHTTPHandler.received[0]['path'] == '/m-api/run/getHomeRunInfo'
        assert _EchoHTTPHandler.received[0]['token'] == tok

        # Auto-stop runs on a daemon thread right after forwarding finishes
        deadline = time.time() + 3.0
        cur = mgr.status()
        while cur['active'] and time.time() < deadline:
            time.sleep(0.05)
            cur = mgr.status()
        assert cur['active'] is False
        cap = cur['captured']
        assert cap and cap['has_token'] is True
        assert cap['token'] == tok
        assert cap['token_masked'] != tok
        assert cap['device_id'] == dev_id
        assert cap['device_name'] == 'HONOR(XXX-AN10)'
        assert cap['app_version'] == '3.6.8'
        assert cap['sys_version'] == '17'
        assert cap['user_agent'] == 'okhttp/4.9.1'
        assert cap['capture_base'] == f'http://127.0.0.1:{up_port}/m-api/'
    finally:
        mgr.stop()
        upstream.shutdown()
        upstream.server_close()


def test_capture_proxy_connect_tunnel_passthrough():
    srv_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv_sock.bind(('127.0.0.1', 0))
    srv_sock.listen(1)
    echo_port = srv_sock.getsockname()[1]

    def _echo_once():
        conn, _ = srv_sock.accept()
        with conn:
            data = conn.recv(1024)
            conn.sendall(b'ECHO:' + data)
        srv_sock.close()

    et = threading.Thread(target=_echo_once, daemon=True)
    et.start()

    mgr = CaptureProxyManager()
    st = mgr.start(port=0, timeout_s=30, bind_host='127.0.0.1', allow_loopback_upstream=True)
    try:
        with socket.create_connection(('127.0.0.1', st['port']), timeout=5) as cli:
            cli.sendall(f'CONNECT 127.0.0.1:{echo_port} HTTP/1.1\r\nHost: 127.0.0.1:{echo_port}\r\n\r\n'.encode())
            head = cli.recv(1024)
            assert b'200 Connection Established' in head
            cli.sendall(b'tls-opaque-bytes')
            echoed = cli.recv(1024)
            assert echoed == b'ECHO:tls-opaque-bytes'
    finally:
        mgr.stop()
        et.join(timeout=2)


def test_capture_proxy_blocks_loopback_upstream_by_default():
    mgr = CaptureProxyManager()
    st = mgr.start(port=0, timeout_s=30, bind_host='127.0.0.1', allow_loopback_upstream=False)
    try:
        with socket.create_connection(('127.0.0.1', st['port']), timeout=5) as cli:
            cli.sendall(b'GET http://127.0.0.1:1/m-api/test HTTP/1.1\r\nHost: 127.0.0.1:1\r\n\r\n')
            resp = cli.recv(1024)
            assert b'403 Forbidden' in resp
    finally:
        mgr.stop()


def test_capture_web_api_lifecycle():
    srv = create_server('127.0.0.1', 0)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    base = f'http://127.0.0.1:{port}'

    def _call(path, data=None):
        body = json.dumps(data).encode('utf-8') if data is not None else None
        headers = {'Content-Type': 'application/json'} if data is not None else {}
        req = urllib.request.Request(base + path, data=body, headers=headers)
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read().decode('utf-8'))

    try:
        st0 = _call('/api/capture/status')
        assert st0['ok'] is True and st0['active'] is False

        st1 = _call('/api/capture/start', {'port': 0, 'timeout_s': 30})
        assert st1['ok'] is True and st1['active'] is True and st1['port'] > 0

        st2 = _call('/api/capture/stop', {})
        assert st2['ok'] is True and st2['active'] is False

        st3 = _call('/api/capture/clear', {})
        assert st3['ok'] is True and st3['captured'] is None
    finally:
        _call('/api/capture/stop', {})
        srv.shutdown()
        srv.server_close()


def test_detect_lan_ips_prefers_rfc1918_over_fake_ip(monkeypatch):
    import socket as _sock
    from yunzhi_workbench.server import capture

    class _FakeUDP:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def connect(self, addr): pass
        def getsockname(self): return ('198.18.0.1', 12345)

    monkeypatch.setattr(_sock, 'socket', lambda *a, **kw: _FakeUDP())
    monkeypatch.setattr(
        _sock, 'getaddrinfo',
        lambda *a, **kw: [
            (0, 0, 0, '', ('198.18.0.1', 0)),
            (0, 0, 0, '', ('172.24.16.1', 0)),
            (0, 0, 0, '', ('192.168.1.23', 0)),
        ],
    )
    ips = capture.detect_lan_ips()
    assert ips[0] == '192.168.1.23'
    assert ips[-1] == '198.18.0.1'
