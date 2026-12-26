# -*- coding: utf-8 -*-
"""Core regression tests ported from the legacy validation suite."""
import pytest

from yunzhi_workbench.core import route, session, validator, osm
from yunzhi_workbench.paths import OSM_XML_PATH, REAL_RUNS_JSON


def test_real_baseline_zero_false_positives():
    res = validator.check_real_baseline_zero_fp(str(REAL_RUNS_JSON))
    assert res['checked'] == 13
    assert res['passed'] is True
    assert res['failed'] == []


def test_tier1_and_tier2_pass_on_synthetic_with_pauses():
    for idx, seed in enumerate((101, 202, 303)):
        st_ep = 1795590000 + idx * 86400
        pts, meta = route.synth_points_real(
            session.DEFAULT_FENCE, session.DEFAULT_POINTS, 2000.0, 6.3, 155.0, st_ep,
            sample_seconds=2, seed=seed, pause_prob=1.0, pace_jitter=0.0,
            cadence_jitter=0.06, select_checkpoints=session.DEFAULT_DISLIKES,
        )
        assert meta['pause_seconds'] >= 14
        bundle = session.assemble_session_bundle(
            pts, meta, session.DEFAULT_POINTS, st_ep, record_id='PAUSE_%03d' % seed
        )
        t1 = validator.check_tier1_protocol(bundle, session.DEFAULT_POINTS)
        t2 = validator.check_tier2_physics(bundle, session.DEFAULT_FENCE, session.DEFAULT_POINTS)
        assert t1['passed'] is True, 'seed=%d Tier1 failed: %s' % (seed, t1['issues'])
        assert t2['passed'] is True, 'seed=%d Tier2 failed: %s' % (seed, t2['issues'])
        assert t2['deep_infield_hits'] == 0


def test_ordered_checkpoints_t4_sequence():
    st_ep = 1795600000
    pts, meta = route.synth_points_real(
        session.DEFAULT_FENCE, session.DEFAULT_POINTS, 2000.0, 6.2, 155.0, st_ep,
        sample_seconds=2, seed=2026, ordered_checkpoints=True,
    )
    bundle = session.assemble_session_bundle(
        pts, meta, session.DEFAULT_POINTS, st_ep, ra_type='T4', record_id='TEST_T4_ORDER'
    )
    assert meta['manage_order'] == list(range(len(session.DEFAULT_POINTS)))
    t1 = validator.check_tier1_protocol(bundle, session.DEFAULT_POINTS)
    assert t1['passed'] is True, 'Tier1 T4 failed: %s' % t1['issues']


def test_manage_list_index_matches_checkpoint_for_subset():
    """Regression: T3 subset (6 choose 5) index must keep the original checkpoint slot."""
    st_ep = 1795600000
    for seed in (1, 2, 3, 4):
        pts, meta = route.synth_points_real(
            session.DEFAULT_FENCE, session.DEFAULT_POINTS, 2000.0, 6.1, 162.0, st_ep,
            sample_seconds=2, seed=seed, select_checkpoints=5, card_range_m=20.0,
        )
        bundle = session.assemble_session_bundle(
            pts, meta, session.DEFAULT_POINTS, st_ep, record_id='WEB_%d' % seed
        )
        for m in bundle['finish_payload']['manageList']:
            cp = session.DEFAULT_POINTS[m['index']]
            assert m['point'] == '%.6f,%.6f' % (cp[0], cp[1])


def test_osm_road_graph_obstacle_avoidance():
    campus_fence = [(117.2065, 31.7720), (117.2145, 31.7720),
                    (117.2145, 31.7775), (117.2065, 31.7775)]
    checkpoints = [
        (117.20972877161526, 31.77231700724795),
        (117.21100774943659, 31.772021358964615),
        (117.21203411704623, 31.774221643649206),
        (117.2113211720631, 31.77490427396413),
    ]
    graph = osm.CampusRoadGraph.from_osm_xml(
        str(OSM_XML_PATH), convert_to_gcj02=True, bounds=campus_fence
    )
    pts, meta = route.synth_points_real(
        campus_fence, checkpoints, 2000.0, 6.2, 155.0, 1795600000,
        sample_seconds=2, card_range_m=25.0, osm_env=graph, seed=42,
    )
    assert meta['manifold'] == 'osm_road_graph'
    assert max(meta['active_card_min_dist_m']) <= 25.0
    assert all(not graph.point_hits_obstacle((p['lng'], p['lat'])) for p in pts)


def test_runner_persona_longitudinal_diversity():
    persona = route.RunnerPersona('student_01', seed=2026)
    series = persona.generate_series(
        session.DEFAULT_FENCE, session.DEFAULT_POINTS, n_runs=4,
        distance_m=2000.0, min_frechet_m=10.0, select_checkpoints=5,
    )
    assert len(series) == 4
    epochs = [item['start_epoch'] for item in series]
    assert epochs == sorted(epochs) and len(set(epochs)) == 4
    assert all(item['meta']['distance_m'] >= 2000.0 for item in series)


def test_upload_pacing_guard_blocks_burst_to_non_loopback():
    session.enforce_upload_pacing('http://127.0.0.1:8766/m-api/', pace_mode='burst', realtime=False)
    for kwargs in ({'pace_mode': 'burst'}, {'pace_mode': 'interval'}, {'realtime': False}):
        try:
            session.enforce_upload_pacing('http://10.1.2.3:8080/m-api/', **kwargs)
        except ValueError as exc:
            assert '节奏护栏' in str(exc)
        else:
            raise AssertionError('non-loopback fast pacing was not rejected: %r' % (kwargs,))


def test_capture_device_fields_override_generated_defaults():
    from yunzhi_workbench.server.sandbox import _resolve_target_cfg
    cfg, is_builtin = _resolve_target_cfg(
        8765,
        target_cfg={
            'base': 'http://210.45.246.53:8088/m-api/', 'token': 'USER_TOKEN',
            'key_profile': 'official', 'allow_non_test_target': True,
            'device_id': 'd' * 64, 'device_name': 'Xiaomi(2211133C)',
            'sys_version': '14', 'app_version': '3.6.8', 'user_agent': 'okhttp/4.9.1',
        },
        device_name='HONOR(XXX-AN10)', sys_version='17',
    )
    assert is_builtin is False
    assert cfg['base'] == 'http://210.45.246.53:8088/m-api/'
    assert cfg['device_id'] == 'd' * 64
    assert cfg['device_name'] == 'Xiaomi(2211133C)'
    assert cfg['sys_version'] == '14'
    assert cfg['token'] == 'USER_TOKEN'


def test_parse_capture_text_supports_json_curl_headers_and_token():
    from yunzhi_workbench.core import push
    tok = '33333333-3333-3333-3333-333333333333'
    assert push.parse_capture_text(tok)['token'] == tok
    hdr = 'token: %s\ndeviceId: %s\ndeviceName: HUAWEI(ALN-AL00)\n' % (tok, 'b' * 64)
    r = push.parse_capture_text(hdr)
    assert r['token'] == tok and r['device_id'] == 'b' * 64
    curl = "curl 'http://example/m-api/x' -H 'token: %s' -H \"deviceName: HONOR(XXX-AN10)\"" % tok
    assert push.parse_capture_text(curl)['token'] == tok


def test_push_java_encrypt_handles_large_payload_via_stdin():
    import json
    import re
    import shutil
    import subprocess
    from pathlib import Path
    from yunzhi_workbench.core import push, session
    if not (shutil.which(session.JAVA) or Path(session.JAVA).is_file()):
        pytest.skip('Java not installed (optional legacy fallback)')
    try:
        ver_proc = subprocess.run([session.JAVA, '-version'], capture_output=True, timeout=15)
        ver_txt = (ver_proc.stderr or ver_proc.stdout or b'').decode('utf-8', 'replace')
    except (OSError, subprocess.SubprocessError):
        pytest.skip('Java check failed')
    m = re.search(r'version\s+"(\d+)(?:\.(\d+))?', ver_txt)
    major = int(m.group(2)) if (m and int(m.group(1)) == 1 and m.group(2)) else (int(m.group(1)) if m else 0)
    if major < 17:
        pytest.skip('Java 17+ required for legacy YzCrypto.class (found %s)' % major)
    payload = json.dumps({'pad': 'x' * 40000})
    out = push._java_encrypt(payload, True, session.SANDBOX_PUBLIC_KEY, session.PRIVATE_KEY)
    assert isinstance(out.get('CONTENT'), str) and len(out['CONTENT']) > 0
    assert isinstance(out.get('CIPHER'), str) and len(out['CIPHER']) > 0
    assert isinstance(out.get('KEY'), str) and len(out['KEY']) > 0
