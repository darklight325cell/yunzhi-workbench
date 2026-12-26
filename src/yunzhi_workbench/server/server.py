# -*- coding: utf-8 -*-
"""HTTP server (handler + routing + entry main)."""
from __future__ import annotations

import argparse
import functools
import json
import os
import sys
import threading
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from ..core import push
from ..paths import WEBUI_DIR
from .state import ALLOWED_STATIC_FILES, CAPTURE_MANAGER, MOCK_ENGINE, MAX_BODY_BYTES
from .utils import _is_loopback_host
from .generation import handle_generate, handle_ping, handle_quick_parse
from .prod import handle_prod_push, handle_prod_status
from .sandbox import (_entry_target_guard, handle_history_query,
                      handle_oneclick, handle_rules_query, handle_sandbox_check,
                      handle_sandbox_push)


class StudioHandler(SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def list_directory(self, path):
        self.send_error(HTTPStatus.NOT_FOUND, 'File not found')
        return None

    def send_header(self, keyword, value):
        if keyword.lower() == 'cache-control':
            self._has_cache_control = True
        return super().send_header(keyword, value)

    def end_headers(self):
        if not getattr(self, '_has_cache_control', False):
            self.send_header('Cache-Control', 'no-store')
        self._has_cache_control = False
        return super().end_headers()

    def _send_json(self, code, payload):
        raw = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(raw)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(raw)

    def _send_text(self, code, txt):
        raw = txt.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'text/plain; charset=utf-8')
        self.send_header('Content-Length', str(len(raw)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(raw)

    def _check_loopback_headers(self):
        host_hdr = str(self.headers.get('Host') or '').strip()
        if host_hdr:
            parsed_host = urllib.parse.urlparse('//' + host_hdr).hostname
            if not _is_loopback_host(parsed_host):
                return False, '非法 Host 请求头'
        origin_hdr = str(self.headers.get('Origin') or '').strip()
        if origin_hdr:
            if origin_hdr.lower() == 'null':
                return False, '非回环 Origin 请求被拒绝'
            parsed_origin = urllib.parse.urlparse(origin_hdr).hostname
            if not _is_loopback_host(parsed_origin):
                return False, '非回环 Origin 请求被拒绝'
        return True, ''

    def do_HEAD(self):
        path_only = self.path.split('?', 1)[0]
        if path_only == '/favicon.ico':
            self.send_response(HTTPStatus.NO_CONTENT)
            self.end_headers()
            return
        if path_only == '/':
            self.path = '/quick.html'
            path_only = '/quick.html'
        if path_only not in ALLOWED_STATIC_FILES:
            self.send_error(HTTPStatus.NOT_FOUND, 'File not found')
            return
        return super().do_HEAD()

    def do_GET(self):
        path_only = self.path.split('?', 1)[0]
        if path_only == '/api/ping':
            self._send_json(HTTPStatus.OK, handle_ping())
            return
        if path_only in ('/api/push/prod/status', '/api/push/status'):
            # 生产推送是后台任务，前端用 GET 轮询；此前只在 do_POST 注册，GET 会落到
            # 静态文件 404（旧进程更会返回 HTML 错误页，触发前端 JSON 解析失败）。
            from urllib.parse import parse_qs
            qs = parse_qs(urllib.parse.urlparse(self.path).query)
            params = {'id': (qs.get('id') or qs.get('job_id') or [''])[0]}
            self._send_json(HTTPStatus.OK, handle_prod_status(params))
            return
        if path_only == '/api/sandbox/status':
            self._send_json(HTTPStatus.OK, MOCK_ENGINE.status_summary())
            return
        if path_only == '/api/sandbox/last-request':
            self._send_json(HTTPStatus.OK, MOCK_ENGINE.get_last_capture_request())
            return
        if path_only == '/api/capture/status':
            self._send_json(HTTPStatus.OK, CAPTURE_MANAGER.status())
            return
        if path_only == '/favicon.ico':
            self.send_response(HTTPStatus.NO_CONTENT)
            self.end_headers()
            return
        if path_only == '/':
            self.path = '/quick.html'
            path_only = '/quick.html'
        if path_only not in ALLOWED_STATIC_FILES:
            self._send_json(HTTPStatus.NOT_FOUND, {'ok': False, 'error': 'not found'})
            return
        return super().do_GET()

    def do_POST(self):
        ok_hdr, hdr_msg = self._check_loopback_headers()
        if not ok_hdr:
            self._send_json(HTTPStatus.FORBIDDEN, {'ok': False, 'error': hdr_msg})
            return
        path_only = self.path.split('?', 1)[0]
        try:
            nbytes = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {'ok': False, 'error': 'invalid Content-Length'})
            return
        if nbytes < 0 or nbytes > MAX_BODY_BYTES:
            self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {'ok': False, 'error': 'request body too large'})
            return
        body = self.rfile.read(nbytes) if nbytes > 0 else b''
        if path_only.startswith('/m-api/'):
            try:
                sub = path_only[len('/m-api/'):]
                code, resp_txt, _ = MOCK_ENGINE.handle_mapi(sub, self.headers, body)
                self._send_text(code, resp_txt)
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {'ok': False, 'error': str(exc)})
            return
        if body.strip():
            ctype = str(self.headers.get('Content-Type') or '').lower()
            if 'application/json' not in ctype:
                self._send_json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {'ok': False, 'error': 'Content-Type must be application/json'})
                return
        try:
            params = json.loads(body.decode('utf-8')) if body.strip() else {}
            if not isinstance(params, dict):
                self._send_json(HTTPStatus.BAD_REQUEST, {'ok': False, 'error': 'JSON body must be an object'})
                return
            srv_port = self.server.server_address[1]
            if path_only == '/api/generate':
                self._send_json(HTTPStatus.OK, handle_generate(params))
                return
            if path_only == '/api/quick/parse':
                self._send_json(HTTPStatus.OK, handle_quick_parse(params))
                return
            if path_only in ('/api/sandbox/check', '/api/push/check'):
                guard_err = _entry_target_guard(params, srv_port)
                if guard_err:
                    self._send_json(HTTPStatus.BAD_REQUEST, {'ok': False, 'error': guard_err})
                    return
                self._send_json(HTTPStatus.OK, handle_sandbox_check(srv_port, target_cfg=params.get('target') or params))
                return
            if path_only in ('/api/sandbox/push', '/api/push/send'):
                guard_err = _entry_target_guard(params, srv_port)
                if guard_err:
                    self._send_json(HTTPStatus.BAD_REQUEST, {'ok': False, 'error': guard_err})
                    return
                tc = params.get('target') if isinstance(params.get('target'), dict) else {}
                raw_base = str((tc or {}).get('base') or '').strip()
                host = ''
                try:
                    host = (urllib.parse.urlparse(raw_base).hostname or '').lower()
                except Exception:
                    host = ''
                if host in push.PRODUCTION_BLOCKLIST_HOSTS:
                    self._send_json(HTTPStatus.BAD_REQUEST, {
                        'ok': False,
                        'error': '生产地址请使用页面「推送到生产」按钮（需勾选确认），此接口仅用于沙箱/可控测试服',
                    })
                    return
                self._send_json(HTTPStatus.OK, handle_sandbox_push(params, srv_port, target_cfg=params.get('target')))
                return
            if path_only in ('/api/oneclick', '/api/sandbox/oneclick'):
                self._send_json(HTTPStatus.OK, handle_oneclick(params, srv_port))
                return
            if path_only == '/api/push/prod':
                self._send_json(HTTPStatus.OK, handle_prod_push(params, srv_port))
                return
            if path_only in ('/api/push/prod/status', '/api/push/status'):
                self._send_json(HTTPStatus.OK, handle_prod_status(params))
                return
            if path_only == '/api/rules':
                self._send_json(HTTPStatus.OK, handle_rules_query(srv_port, params))
                return
            if path_only == '/api/history':
                self._send_json(HTTPStatus.OK, handle_history_query(srv_port, params))
                return
            if path_only == '/api/sandbox/reset':
                MOCK_ENGINE.reset()
                self._send_json(HTTPStatus.OK, MOCK_ENGINE.status_summary())
                return
            if path_only == '/api/capture/start':
                st = CAPTURE_MANAGER.start(
                    port=params.get('port', 8888),
                    timeout_s=params.get('timeout_s', 180),
                )
                self._send_json(HTTPStatus.OK if st.get('ok') else HTTPStatus.BAD_REQUEST, st)
                return
            if path_only == '/api/capture/stop':
                self._send_json(HTTPStatus.OK, CAPTURE_MANAGER.stop())
                return
            if path_only == '/api/capture/clear':
                self._send_json(HTTPStatus.OK, CAPTURE_MANAGER.clear())
                return
            self._send_json(HTTPStatus.NOT_FOUND, {'ok': False, 'error': 'unknown endpoint'})
        except Exception as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {'ok': False, 'error': str(exc)})


class ExclusiveThreadingHTTPServer(ThreadingHTTPServer):
    """禁止端口复用：旧进程没退出时，第二次启动必须失败而不是“双开”。

    Windows 下只把 allow_reuse_address=False 还不够（旧 socket 可能已设 SO_REUSEADDR），
    再补 SO_EXCLUSIVEADDRUSE，确保占用的端口不能被第二个进程静默共享。
    """
    allow_reuse_address = False
    allow_reuse_port = False

    def server_bind(self):
        try:
            import socket as _socket
            if hasattr(_socket, 'SO_EXCLUSIVEADDRUSE'):
                self.socket.setsockopt(_socket.SOL_SOCKET, _socket.SO_EXCLUSIVEADDRUSE, 1)
        except OSError:
            pass
        return super().server_bind()


def create_server(host='127.0.0.1', port=8765):
    """创建并绑定仅限本地回环的 Web 服务实例（端口独占）。"""
    if not _is_loopback_host(host):
        raise ValueError('工作台服务仅允许绑定本机回环地址 (host=%s)' % host)
    handler = functools.partial(StudioHandler, directory=str(WEBUI_DIR))
    try:
        return ExclusiveThreadingHTTPServer((host, int(port)), handler)
    except OSError as exc:
        raise OSError(
            '端口 %s:%s 已被占用（很可能是旧的工作台进程还在运行）。\n'
            '本服务不会“双开”；请先结束旧进程再启动，否则页面会混用旧代码：\n'
            '  Windows: netstat -ano | findstr :%s   然后 taskkill /PID <pid> /F\n'
            '原始错误: %s' % (host, port, port, exc)
        ) from exc


def main(argv=None):
    ap = argparse.ArgumentParser(prog='yunzhi-workbench web',
                                 description='云运动 v4 图形化参数工作台本地服务（严格离线）')
    ap.add_argument('--host', default='127.0.0.1', help='监听地址（默认仅本地 127.0.0.1）')
    ap.add_argument('--port', type=int, default=8765, help='监听端口（默认 8765）')
    ap.add_argument('--no-browser', action='store_true', help='不自动打开浏览器')
    args = ap.parse_args(argv)

    try:
        srv = create_server(host=args.host, port=args.port)
    except OSError as exc:
        print('[!] 启动失败：%s' % exc, file=sys.stderr)
        raise SystemExit(2)
    url = f'http://{args.host}:{srv.server_address[1]}/'
    studio_url = f'http://{args.host}:{srv.server_address[1]}/studio.html'
    print('[*] 云运动工作台已启动（仅监听本机回环）:')
    print(f'    一键上传页: {url}')
    print(f'    高级工作台: {studio_url}')
    print('[*] 按 Ctrl+C 停止服务')
    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print('\n[*] 已停止工作台服务')
    finally:
        CAPTURE_MANAGER.stop()
        srv.shutdown()
        srv.server_close()

