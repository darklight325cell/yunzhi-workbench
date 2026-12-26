# -*- coding: utf-8 -*-
"""HTTP integration tests for the local workbench server (loopback only)."""
import json
import threading
import urllib.error
import urllib.request

import pytest

from yunzhi_workbench.server import create_server


@pytest.fixture(scope='module')
def base_url():
    srv = create_server('127.0.0.1', 0)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield 'http://127.0.0.1:%d' % port
    srv.shutdown()
    srv.server_close()


def _req(base, path, data=None, timeout=90):
    body = None
    headers = {}
    if data is not None:
        body = json.dumps(data).encode('utf-8')
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(base + path, data=body, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.headers.get('Content-Type', ''), r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get('Content-Type', ''), e.read()


def test_root_serves_quick_page(base_url):
    st, ct, body = _req(base_url, '/')
    assert st == 200 and 'text/html' in ct
    html = body.decode('utf-8')
    assert 'quick.css' in html and 'quick.js' in html
    assert '一键上传' in html


def test_studio_page_served(base_url):
    st, ct, body = _req(base_url, '/studio.html')
    assert st == 200 and 'text/html' in ct
    html = body.decode('utf-8')
    assert 'studio.css' in html and 'studio.js' in html


@pytest.mark.parametrize('path,ctype_part,min_len', [
    ('/theme.css', 'text/css', 6000),
    ('/shared.js', 'javascript', 4000),
    ('/quick.html', 'text/html', 4000),
    ('/quick.css', 'text/css', 4000),
    ('/quick.js', 'javascript', 4000),
    ('/studio.html', 'text/html', 15000),
    ('/studio.css', 'text/css', 8000),
    ('/studio_fallback.js', 'javascript', 6000),
    ('/studio_canvas.js', 'javascript', 6000),
    ('/studio_api.js', 'javascript', 1000),
    ('/studio.js', 'javascript', 10000),
    ('/index.html', 'text/html', 70000),
    ('/map_adapter.js', 'javascript', 30000),
    ('/mapdata.js', 'javascript', 30000),
    ('/presets.js', 'javascript', 100000),
])
def test_static_assets_served(base_url, path, ctype_part, min_len):
    st, ct, body = _req(base_url, path)
    assert st == 200, path
    assert ctype_part in ct, (path, ct)
    assert len(body) >= min_len, (path, len(body))


def test_static_assets_disable_stale_cache(base_url):
    for path in ('/', '/index.html', '/studio.html', '/shared.js', '/theme.css'):
        with urllib.request.urlopen(base_url + path, timeout=10) as r:
            assert r.status == 200, path
            cc_headers = r.headers.get_all('Cache-Control') or []
            assert len(cc_headers) == 1, (path, cc_headers)
            assert 'no-store' in cc_headers[0].lower(), (path, cc_headers)


def test_prod_status_exposes_progress():
    from yunzhi_workbench.server import prod, state
    job_id = 'test-progress-probe'
    with state._PROD_JOBS_LOCK:
        state._PROD_JOBS[job_id] = {
            'done': False,
            'started': 1.0,
            'result': None,
            'progress': {
                'stage': 'batch_2',
                'completed_batches': 2,
                'total_batches': 7,
                'estimated_duration_s': 740,
                'last_step': {'stage': 'batch_2', 'http': 200, 'code': 1, 'points': 60},
            },
        }
    try:
        st = prod.handle_prod_status({'id': job_id})
        assert st['ok'] is True and st['done'] is False
        prog = st['progress']
        assert prog['stage'] == 'batch_2'
        assert prog['completed_batches'] == 2
        assert prog['total_batches'] == 7
        assert prog['estimated_duration_s'] == 740
    finally:
        with state._PROD_JOBS_LOCK:
            state._PROD_JOBS.pop(job_id, None)


def test_frontend_cli_uses_canonical_command_name():
    from pathlib import Path
    webui = Path(__file__).resolve().parents[1] / 'src' / 'yunzhi_workbench' / 'webui'
    for name in ('studio_fallback.js', 'studio_api.js'):
        text = (webui / name).read_text(encoding='utf-8')
        assert 'yunzhi-workbench' in text, name
        assert 'yz-workbench' not in text, name


def test_api_ping_has_process_fingerprint(base_url):
    st, ct, body = _req(base_url, '/api/ping')
    assert st == 200 and 'application/json' in ct
    d = json.loads(body)
    assert d['ok'] is True
    assert isinstance(d.get('pid'), int)
    assert d.get('code_mtime') and d.get('mode') == 'python_v4'


def test_get_prod_status_is_json(base_url):
    st, ct, body = _req(base_url, '/api/push/prod/status?id=probe')
    assert st == 200 and 'application/json' in ct
    d = json.loads(body)
    assert d['ok'] is False and 'job_id' in d['error']


def test_unknown_get_is_json_404(base_url):
    st, ct, body = _req(base_url, '/api/__probe__')
    assert st == 404 and 'application/json' in ct
    assert json.loads(body)['ok'] is False


def test_generate_bundle_and_manage_list_index(base_url):
    payload = {
        'scene': 'stadium', 'engine': 'real', 'ra_type': 'T3',
        'distance_m': 2000, 'pace': 6.1, 'cadence': 162,
        'select_checkpoints': 5, 'card_range_m': 20, 'seed': '1',
    }
    st, ct, body = _req(base_url, '/api/generate', data=payload)
    assert st == 200, body[:300]
    d = json.loads(body)
    assert d['ok'] is True
    assert d['validation']['tier1']['passed'] is True, d['validation']['tier1'].get('issues')
    checkpoints = d['checkpoints']
    manage = d['bundle']['finish_payload']['manageList']
    assert len(manage) == 5
    for m in manage:
        idx = m['index']
        cp = checkpoints[idx]
        expected = '%.6f,%.6f' % (cp[0], cp[1])
        assert m['point'] == expected, (m, idx, expected)


def test_sandbox_status_readonly(base_url):
    st, ct, body = _req(base_url, '/api/sandbox/status')
    assert st == 200 and 'application/json' in ct
    assert json.loads(body)


def test_non_loopback_host_header_rejected(base_url):
    req = urllib.request.Request(base_url + '/api/generate', data=b'{}', headers={
        'Content-Type': 'application/json', 'Host': 'evil.example.com'})
    try:
        urllib.request.urlopen(req, timeout=10)
        assert False, 'expected 403'
    except urllib.error.HTTPError as e:
        assert e.code == 403
        assert json.loads(e.read())['ok'] is False


def test_quick_parse_json_capture(base_url):
    capture = {
        'headers': {
            'token': '11111111-1111-1111-1111-111111111111',
            'deviceId': 'a' * 64,
            'deviceName': 'Xiaomi(2211133C)',
            'version': '3.6.8',
            'sysVersion': '14',
            'User-Agent': 'okhttp/4.9.1',
        },
        'url': 'http://210.45.246.53:8088/m-api/run/getHomeRunInfo',
    }
    st, ct, body = _req(base_url, '/api/quick/parse', data={'input': json.dumps(capture)})
    assert st == 200 and 'application/json' in ct
    d = json.loads(body)
    assert d['ok'] is True and d['has_token'] is True
    assert d['token'] == capture['headers']['token']
    assert d['device_id'] == 'a' * 64
    assert d['device_name'] == 'Xiaomi(2211133C)'
    assert d['sys_version'] == '14' and d['app_version'] == '3.6.8'
    assert d['token_masked'] != d['token']


def test_quick_parse_curl(base_url):
    curl = ("curl 'http://210.45.246.53:8088/m-api/run/getHomeRunInfo' "
            "-H 'token: 22222222-2222-2222-2222-222222222222' "
            "-H 'deviceId: bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb' "
            "-H \"deviceName: HUAWEI(ALN-AL00)\" -H 'sysVersion: 12'")
    st, ct, body = _req(base_url, '/api/quick/parse', data={'input': curl})
    d = json.loads(body)
    assert d['ok'] is True and d['has_token'] is True
    assert d['token'] == '22222222-2222-2222-2222-222222222222'
    assert d['device_name'] == 'HUAWEI(ALN-AL00)' and d['sys_version'] == '12'


def test_quick_parse_single_token(base_url):
    token = '33333333-3333-3333-3333-333333333333'
    st, ct, body = _req(base_url, '/api/quick/parse', data={'input': token})
    d = json.loads(body)
    assert d['ok'] is True and d['has_token'] is True and d['token'] == token
    assert d['device_id'] == '' and d['device_name'] == ''


def test_quick_parse_invalid(base_url):
    st, ct, body = _req(base_url, '/api/quick/parse', data={'input': 'not a capture at all !!!'})
    d = json.loads(body)
    assert d['ok'] is False and 'error' in d
