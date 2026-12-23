# -*- coding: utf-8 -*-
"""Small pure helpers shared by handlers."""
from __future__ import annotations

import ipaddress
import json
import os
import random
import re
import time
import urllib.parse
from pathlib import Path

from ..core import osm, route as route_engine
from ..timeutil import CN_TZ, parse_epoch_cn
from .state import OSM_XML_PATH, _OSM_LOCK, _OSM_GRAPH_CACHE, MAX_OSM_CACHE


def _is_loopback_host(host):
    h = str(host or '').strip().lower()
    if h.startswith('[') and h.endswith(']'):
        h = h[1:-1]
    if not h:
        return False
    if h == 'localhost':
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def _parse_seed_value(raw_seed):
    if raw_seed in (None, '', 'auto'):
        return random.randrange(1, 1 << 30)
    if isinstance(raw_seed, bool):
        return 1 if raw_seed else 20261126
    if isinstance(raw_seed, int):
        return raw_seed & 0x7FFFFFFF
    s = str(raw_seed).strip()
    if not s or s.lower() == 'auto':
        return random.randrange(1, 1 << 30)
    if re.fullmatch(r'[+-]?\d+', s):
        return int(s) & 0x7FFFFFFF
    # Deterministic FNV-1a 32-bit hash matching frontend hashSeedStr()
    h = 0x811C9DC5
    for b in s.encode('utf-8'):
        h ^= b
        h = (h * 0x01000193) & 0xFFFFFFFF
    val = h & 0x7FFFFFFF
    return val if val != 0 else 1


def _safe_cli_token(val):
    return str(val or '').replace('\r', '').replace('\n', '').replace('"', '').strip()


def _get_campus_graph(fence):
    key = tuple((round(p[0], 5), round(p[1], 5)) for p in fence)
    with _OSM_LOCK:
        g = _OSM_GRAPH_CACHE.get(key)
        if g is not None:
            _OSM_GRAPH_CACHE.move_to_end(key)
            return g
        g = osm.CampusRoadGraph.from_osm_xml(
            str(OSM_XML_PATH), convert_to_gcj02=True, bounds=fence
        )
        _OSM_GRAPH_CACHE[key] = g
        while len(_OSM_GRAPH_CACHE) > MAX_OSM_CACHE:
            _OSM_GRAPH_CACHE.popitem(last=False)
        return g


def _parse_start_epoch(start_time_str):
    from datetime import datetime
    if start_time_str:
        try:
            return parse_epoch_cn(start_time_str)
        except ValueError:
            pass
    today = datetime.now(CN_TZ).strftime('%Y-%m-%d')
    return parse_epoch_cn(today + ' 07:30:00')


def _build_cli_command(params, seed_val):
    scene = _safe_cli_token(params.get('scene', 'stadium'))
    route = _safe_cli_token(params.get('engine', 'real'))
    ra_type = _safe_cli_token(params.get('ra_type', 'T3'))
    dev_prof = _safe_cli_token(params.get('device_profile', 'honor_kirin'))
    parts = [
        'yunzhi-workbench run --offline',
        f'--route {route}',
        f'--ra-type {ra_type}',
        f'--distance {int(round(float(params.get("distance_m", 2000))))}',
        f'--pace {float(params.get("pace", 6.2)):.2f}',
        f'--cadence {float(params.get("cadence", 155)):.1f}',
        f'--sample-seconds {int(params.get("sample_seconds", 2))}',
        f'--pause-prob {float(params.get("pause_prob", 0.38)):.2f}',
        f'--select-checkpoints {int(params.get("select_checkpoints", 5))}',
        f'--device-profile {dev_prof}',
        f'--seed {int(seed_val)}',
    ]
    sp = route_engine.parse_lonlat_point(params.get('start_point'))
    if sp is not None:
        parts.append(f'--start-point "{sp[0]:.6f},{sp[1]:.6f}"')
    vpts = route_engine.parse_lonlat_list(params.get('via_points'))
    if vpts:
        parts.append('--via-points "%s"' % ';'.join(f'{p[0]:.6f},{p[1]:.6f}' for p in vpts))
    ep = route_engine.parse_lonlat_point(params.get('end_point'))
    if ep is not None:
        parts.append(f'--end-point "{ep[0]:.6f},{ep[1]:.6f}"')
    lm = _safe_cli_token(params.get('lane_mode') or 'balanced').lower()
    if lm not in ('balanced', 'inner', 'outer', 'wide'):
        lm = 'balanced'
    if lm != 'balanced':
        parts.append(f'--lane-mode {lm}')
    wv = params.get('wander')
    if wv is not None and abs(float(wv) - 0.65) > 0.02:
        parts.append(f'--wander {float(wv):.2f}')
    ecv = params.get('cp_eccentricity')
    if ecv is not None and abs(float(ecv) - 0.55) > 0.02:
        parts.append(f'--cp-eccentricity {float(ecv):.2f}')
    tm = _safe_cli_token(params.get('time_mode'))
    if tm == 'finish_now':
        parts.append('--time-mode finish_now')
    elif tm == 'start_now':
        parts.append('--time-mode start_now')
    elif tm == 'realtime':
        parts.append('--realtime')
    elif tm == 'custom' and params.get('start_time'):
        st_fmt = _safe_cli_token(params['start_time']).replace('T', ' ')
        if len(st_fmt) == 16:
            st_fmt += ':00'
        parts.append(f'--time-mode custom --start-time "{st_fmt}"')
    if scene == 'campus_osm':
        parts.extend([
            f'--osm-xml "{OSM_XML_PATH}"',
            '--fence-geojson examples/campus_xc_fence.geojson',
            '--points "117.209729,31.772317;117.211008,31.772021;117.212034,31.774222;117.211321,31.774904"',
            f'--card-range {float(params.get("card_range_m", 25.0)):.0f}',
        ])
    if params.get('strict_no_grass'):
        parts.append('--strict-no-grass')
    parts.append(f'--dump-bundle session_bundle_{int(seed_val)}.json')
    parts.append('--preview route_preview.geojson')
    return ' '.join(parts)


def _build_push_cli_command(seed_val, target_cfg=None):
    tc = target_cfg if isinstance(target_cfg, dict) else {}
    base = _safe_cli_token(tc.get('base')) or 'http://127.0.0.1:8766/m-api/'
    token = _safe_cli_token(tc.get('token')) or 'TEST_SERVER_TOKEN'
    prof = _safe_cli_token(tc.get('key_profile') or 'sandbox')
    anchor = _safe_cli_token(tc.get('time_anchor') or 'server')
    parts = [
        'yunzhi-workbench push',
        f'--bundle session_bundle_{int(seed_val)}.json',
        f'--base "{base}"',
        f'--token "{token}"',
        f'--key-profile {prof}',
        f'--time-anchor {anchor}',
        '--send',
    ]
    return ' '.join(parts)

