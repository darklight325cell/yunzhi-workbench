# -*- coding: utf-8 -*-
"""Loopback sandbox integration: encrypted check + push through the web API."""
import json
import threading
import urllib.request

from yunzhi_workbench.server import create_server
from yunzhi_workbench.server.state import MOCK_ENGINE


def _post(base, path, payload, timeout=90):
    req = urllib.request.Request(base + path, data=json.dumps(payload).encode('utf-8'),
                                 headers={'Content-Type': 'application/json'}, method='POST')
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode('utf-8'))


def test_sandbox_loopback_check_and_push():
    original = MOCK_ENGINE.fixed_clock_epoch
    original_window = getattr(MOCK_ENGINE, 'utc_window_s', None)
    MOCK_ENGINE.fixed_clock_epoch = 1795762800  # fixed daytime sandbox clock
    MOCK_ENGINE.utc_window_s = 10 ** 9  # test runs on any wall-clock date
    srv = create_server('127.0.0.1', 0)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = 'http://127.0.0.1:%d' % port
        out_c = _post(base, '/api/sandbox/check', {})
        assert out_c['ok'] is True
        assert out_c['response']['code'] == 200

        out_p = _post(base, '/api/sandbox/push', {
            'scene': 'stadium', 'ra_type': 'T3', 'distance_m': 2000, 'pace': 6.2,
            'start_point': '117.20586,31.77376', 'time_mode': 'custom',
            'start_time': '2026-11-27T15:00', 'seed': 31337,
        })
        assert out_p['ok'] is True
        assert out_p.get('qualified') == 'Y', out_p
        assert out_p['audit']['tier1']['passed'] is True
        assert out_p['audit']['tier2']['passed'] is True
    finally:
        MOCK_ENGINE.fixed_clock_epoch = original
        if original_window is not None:
            MOCK_ENGINE.utc_window_s = original_window
        MOCK_ENGINE.reset()
        srv.shutdown()
        srv.server_close()
        t.join(timeout=3)
