# -*- coding: utf-8 -*-
"""Ping + trajectory generation / bundle assembly handlers (pure local)."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from ..core import push, route, session
from ..core import validator
from .state import (CAMPUS_FENCE, CAMPUS_POINTS, OSM_XML_PATH, PROFILE_DEVICES,
                    _SERVER_STARTED)
from .utils import (_build_cli_command, _build_push_cli_command, _get_campus_graph,
                    _parse_seed_value, _parse_start_epoch)


def handle_ping():
    # 进程/代码指纹：用于识别“端口上还是旧进程”的情况（旧版本没有这些字段）。
    # PyInstaller 打包后 __file__ 可能不在磁盘上（源码编译进归档），此时退化为启动时间。
    try:
        _st = Path(__file__).stat()
        _code_mtime, _code_size = int(_st.st_mtime), _st.st_size
    except OSError:
        _code_mtime, _code_size = int(_SERVER_STARTED), 0
    return {
        'ok': True,
        'mode': 'python_v4',
        'targets': {'hfut': session.HFUT_BASE, 'app_layer': session.APP_LAYER_BASE, 'sandbox': 'http://127.0.0.1:8766/m-api/'},
        'pid': os.getpid(),
        'started_at': int(_SERVER_STARTED),
        'code_mtime': _code_mtime,
        'code_size': _code_size,
        'device_profiles': sorted(route.DEVICE_PROFILES.keys()),
        'profile_devices': PROFILE_DEVICES,
        'amap_env': {
            'key': os.environ.get('AMAP_WEB_KEY', ''),
            'security_code': os.environ.get('AMAP_SECURITY_CODE', ''),
        },
        'scenes': {
            'stadium': {
                'label': '400m 标准田径场（翡翠湖操场）',
                'fence': [list(p) for p in session.DEFAULT_FENCE],
                'checkpoints': [list(p) for p in session.DEFAULT_POINTS],
                'card_range_m': 20.0,
                'start_presets': [
                    {'label': '🎲 随种子自动', 'point': None},
                    {'label': '🚪 西门看台入口', 'point': [117.20586, 31.77376]},
                    {'label': '🏃 北弯道入口', 'point': [117.20636, 31.77458]},
                    {'label': '🏁 东直道南侧', 'point': [117.20666, 31.77355]},
                ],
            },
            'campus_osm': {
                'label': '翡翠湖校园越野（OSM 建筑/水体避障）',
                'fence': [list(p) for p in CAMPUS_FENCE],
                'checkpoints': [list(p) for p in CAMPUS_POINTS],
                'card_range_m': 25.0,
                'osm_available': OSM_XML_PATH.is_file(),
                'start_presets': [
                    {'label': '🎲 随种子自动', 'point': None},
                    {'label': '🚶 西南路口', 'point': [117.20815, 31.77265]},
                    {'label': '🏛 教学区中段', 'point': [117.210618, 31.773469]},
                    {'label': '🌊 北侧环湖路', 'point': [117.21165, 31.77525]},
                ],
            },
        },
    }


def handle_generate(params):
    scene = params.get('scene', 'stadium')
    engine = params.get('engine', 'real')
    ra_type = params.get('ra_type', 'T3')
    if ra_type not in ('T1', 'T3', 'T4'):
        ra_type = 'T3'

    if scene == 'campus_osm':
        def_fence, def_cps, def_range = CAMPUS_FENCE, CAMPUS_POINTS, 25.0
    else:
        def_fence, def_cps, def_range = session.DEFAULT_FENCE, session.DEFAULT_POINTS, 20.0

    raw_fence = params.get('fence')
    fence = [tuple(map(float, p[:2])) for p in raw_fence] if raw_fence else list(def_fence)
    raw_cps = params.get('checkpoints')
    checkpoints = [tuple(map(float, p[:2])) for p in raw_cps] if raw_cps else list(def_cps)
    card_range_m = float(params.get('card_range_m', def_range))

    distance_m = max(400.0, min(15000.0, float(params.get('distance_m', 2000.0))))
    length_jitter = max(0.0, min(0.35, float(params.get('length_jitter', 0.0))))
    pace = max(4.3, min(8.9, float(params.get('pace', 6.2))))
    pace_jitter = max(0.0, min(0.25, float(params.get('pace_jitter', 0.08))))
    cadence = max(100.0, min(210.0, float(params.get('cadence', 150.0))))
    cadence_jitter = max(0.0, min(0.25, float(params.get('cadence_jitter', 0.06))))
    pause_prob = max(0.0, min(1.0, float(params.get('pause_prob', 0.42))))
    sample_seconds = int(params.get('sample_seconds', 2))
    if sample_seconds not in (1, 2, 3):
        sample_seconds = 2

    device_profile = params.get('device_profile') or 'honor_kirin'
    if device_profile not in route.DEVICE_PROFILES:
        device_profile = 'honor_kirin'
    dev_name, sys_ver = PROFILE_DEVICES.get(device_profile, ('HONOR(XXX-AN10)', '17'))
    strict_no_grass = bool(params.get('strict_no_grass', False))

    raw_seed = params.get('seed', 'auto')
    seed_val = _parse_seed_value(raw_seed)

    req_start_pt = route.parse_lonlat_point(params.get('start_point'))
    req_via_pts = route.parse_lonlat_list(params.get('via_points'))
    req_end_pt = route.parse_lonlat_point(params.get('end_point'))
    lane_mode = str(params.get('lane_mode') or 'balanced').strip().lower()
    wander = max(0.0, min(1.2, float(params.get('wander', 0.65))))
    cp_ecc = max(0.0, min(0.85, float(params.get('cp_eccentricity', 0.55))))
    exit_tail_m = params.get('exit_tail_m')
    time_mode = params.get('time_mode')
    if time_mode not in ('finish_now', 'start_now', 'realtime', 'custom'):
        time_mode = 'custom' if params.get('start_time') else 'finish_now'
    now_ep = int(time.time())
    if time_mode == 'custom':
        start_ep = _parse_start_epoch(params.get('start_time'))
    else:
        start_ep = now_ep
    ordered_cp = (ra_type == 'T4')
    sel_cp = int(params.get('select_checkpoints', 5 if scene == 'stadium' else 0))
    if ra_type == 'T1' or ordered_cp:
        sel_cp = 0

    osm_env = None
    obstacles = []
    if scene == 'campus_osm' and OSM_XML_PATH.is_file():
        osm_env = _get_campus_graph(fence)
        obstacles = [
            [[round(pt[0], 6), round(pt[1], 6)] for pt in ring]
            for ring in osm_env.obstacles
            if any(route.point_in_polygon(pt, fence) for pt in ring)
        ]

    if engine == 'deform':
        pts, meta = route.synth_points(
            fence, checkpoints, distance_m, pace, cadence, start_ep,
            sample_seconds=sample_seconds, seed=seed_val, card_range_m=card_range_m,
            pace_jitter=pace_jitter, cadence_jitter=cadence_jitter, length_jitter=length_jitter,
            start_point=req_start_pt,
        )
    else:
        pts, meta = route.synth_points_real(
            fence, checkpoints, distance_m, pace, cadence, start_ep,
            sample_seconds=sample_seconds, seed=seed_val, card_range_m=card_range_m,
            pace_jitter=pace_jitter, cadence_jitter=cadence_jitter, length_jitter=length_jitter,
            pause_prob=pause_prob, select_checkpoints=sel_cp, osm_env=osm_env,
            ordered_checkpoints=ordered_cp, strict_no_grass=strict_no_grass,
            device_profile=device_profile, start_point=req_start_pt,
            wander=wander, lane_mode=lane_mode, cp_eccentricity=cp_ecc,
            via_points=req_via_pts, end_point=req_end_pt, exit_tail_m=exit_tail_m,
        )

    if time_mode == 'finish_now':
        start_ep = route.reanchor_session_time(pts, meta, target_end_epoch=now_ep)

    bundle = session.assemble_session_bundle(
        pts, meta, checkpoints, start_ep, record_id='WEB_%d' % seed_val,
        ra_type=ra_type, device_name=dev_name, sys_version=sys_ver,
    )
    t1 = validator.check_tier1_protocol(bundle, checkpoints, card_range_m=card_range_m)
    t2 = validator.check_tier2_physics(
        bundle, fence, checkpoints, card_range_m=card_range_m, strict_no_grass=strict_no_grass
    )
    t_align = validator.check_time_alignment(
        bundle, ref_now_epoch=(None if time_mode in ('custom', 'realtime') else now_ep)
    )
    fin = bundle['finish_payload']
    cards = validator._flatten_cards(bundle)
    obs = validator.extract_run_observables(
        cards, int(fin['duration']),
        validator._parse_epoch(fin['recordStartTime']),
        validator._parse_epoch(fin['recordEndTime']),
    )

    packed_pts = [
        [
            round(float(p['lng']), 8),
            round(float(p['lat']), 8),
            int(round(p['t'])),
            round(float(p['pace']), 2),
            round(float(p['dist']), 3),
            int(p['step']),
            int(p['epoch']),
            round(float(p.get('cadence', cadence)), 1),
        ]
        for p in pts
    ]

    geojson = {
        'type': 'FeatureCollection',
        'features': [{
            'type': 'Feature',
            'properties': {
                'distance_m': meta['distance_m'],
                'duration_s': meta['duration'],
                'pace': meta['pace'],
                'cadence': meta['cadence'],
                'manifold': meta.get('manifold', 'deform'),
                'device_profile': device_profile,
                'seed': seed_val,
                'start_time': fin['recordStartTime'],
            },
            'geometry': {
                'type': 'LineString',
                'coordinates': [[round(p['lng'], 8), round(p['lat'], 8)] for p in pts],
            },
        }],
    }

    constrained_cfg = {
        'engine': 'constrained',
        'mode': 'realistic' if engine == 'real' else 'uniform',
        'coordinate_system': 'GCJ-02',
        'card_points': '|'.join('%.6f,%.6f' % (cp[0], cp[1]) for cp in checkpoints),
        'allowed_polygon_geojson': 'examples/campus_xc_fence.geojson' if scene == 'campus_osm' else 'fence.geojson',
        'card_range_m': card_range_m,
        'distance_m': round(distance_m, 1),
        'pace_min_km': round(pace, 2),
        'cadence_spm': round(cadence, 1),
        'sample_seconds': sample_seconds,
        'ordered_checkpoints': ordered_cp,
        'select_checkpoints': sel_cp,
        'strict_no_grass': strict_no_grass,
        'seed': seed_val,
    }
    if scene == 'campus_osm':
        constrained_cfg['osm_xml'] = OSM_XML_PATH.as_posix()

    return {
        'ok': True,
        'seed': seed_val,
        'summary': {
            'distance_km': round(meta['distance_m'] / 1000.0, 4),
            'distance_m': meta['distance_m'],
            'pace': meta['pace'],
            'duration_s': meta['duration'],
            'cadence': round(float(meta['cadence']), 1),
            'pause_seconds': int(meta.get('pause_seconds', 0)),
            'n': meta['n'],
            'manifold': meta.get('manifold', 'deform'),
            'device_name': dev_name,
            'sys_version': sys_ver,
            'device_profile': device_profile,
            'strict_no_grass': strict_no_grass,
            'start_time': fin['recordStartTime'],
            'end_time': fin['recordEndTime'],
            'manage_order': meta.get('manage_order', []),
            'grade': (4.2 <= meta['pace'] <= 8.6),
        },
        'points': packed_pts,
        'fence': [[round(p[0], 6), round(p[1], 6)] for p in fence],
        'checkpoints': [[round(p[0], 6), round(p[1], 6)] for p in checkpoints],
        'card_range_m': card_range_m,
        'obstacles': obstacles,
        'validation': {
            'tier1': t1,
            'tier2': t2,
            'tier3_metrics': {
                'walk_frac': round(float(obs['walk_frac']), 3),
                'seg400_std': round(float(obs['seg_std']), 3),
                'laps': round(float(obs['laps']), 2),
                'lf_hf_ratio': round(float(obs['lf_hf_ratio']), 2),
                'dt2_ratio': round(float(obs['feat_vec'][15]), 4),
                'ts2_ratio': round(float(obs['feat_vec'][16]), 4),
            },
        },
        'geojson': geojson,
        'bundle': bundle,
        'constrained_cfg': constrained_cfg,
        'start_point_info': meta.get('start_point_info'),
        'route_customization': meta.get('route_customization'),
        'via_points': (meta.get('route_customization') or {}).get('via_points', []),
        'end_point': (meta.get('route_customization') or {}).get('end_point'),
        'time_mode': time_mode,
        'time_alignment': t_align,
        'dispatch_schedule': bundle.get('dispatch_schedule', []),
        'cli_command': _build_cli_command(params, seed_val),
        'push_cli_command': _build_push_cli_command(seed_val),
    }


def handle_quick_parse(params):
    """Parse pasted capture text (JSON / cURL / headers / single token) for the quick page."""
    text = str((params or {}).get('input') or '')
    try:
        parsed = push.parse_capture_text(text)
    except Exception as exc:  # noqa: BLE001
        return {'ok': False, 'error': str(exc)}
    token = parsed.get('token') or ''
    if len(token) > 10:
        masked = token[:4] + '…' + token[-4:]
    else:
        masked = '*' * len(token)
    return {
        'ok': True,
        'has_token': bool(token),
        'token': token,
        'token_masked': masked,
        'device_id': parsed.get('device_id') or '',
        'device_name': parsed.get('device_name') or '',
        'app_version': parsed.get('app_version') or '',
        'sys_version': parsed.get('sys_version') or '',
        'user_agent': parsed.get('user_agent') or '',
        'capture_base': parsed.get('capture_base') or '',
    }
