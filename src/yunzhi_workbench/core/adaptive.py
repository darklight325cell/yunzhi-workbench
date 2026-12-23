#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""拉取 → 统计 → 规划：自适应闭环（07 项目版，直接复用 v4 引擎与 wire 载荷口径）。

链路
----
1. **拉取 fetch**：只读。本地历史（``history.py`` 保存的 ``tasks_else/tasklist_*.json``，
   即 ``crsReocordInfo`` 原样响应），或 ``fetch`` 子命令在线拉取（只调 3 个只读接口）。
2. **统计 stats**：把记录的 ``data.pointsList`` 归一化成特征（配速/步频/步幅/采样间隔/
   节奏变异/走跑比例/弦长比/平滑残差/朝向角速度），聚合成画像（分位 + 步频-配速回归）。
3. **规划 plan**：画像 + 任务约束 → ``route.synth_points_real`` 的参数
   （pace / cadence / sample_seconds / seed / 打卡点抽取数）。
4. **自适应 loop**：生成 → 用 ``session.build_batch_payload`` 转成**与上传一致的 wire 点列**
   复测 → 与真实画像逐项比 → 模式搜索调参，直到收敛；产物含完整会话 bundle，
   可直接交给 ``push.py --bundle``（本模块本身**不上传**）。

安全边界
--------
* 只有 ``fetch`` 会联网，且仅调用 ``getHomeRunInfo`` / ``crsReocordInfoList`` /
  ``crsReocordInfo`` 三个只读接口；本模块没有 ``--upload`` / ``--send`` 参数。
* 生成、统计、闭环全部本地完成；产物写入 ``--out`` 目录。

用法
----
    python adaptive.py demo  --out work_dir/adaptive_demo        # 离线演示（合成历史）
    python adaptive.py stats --history-dir tasks_else --out work_dir/profile.json
    python adaptive.py plan  --profile work_dir/profile.json
    python adaptive.py loop  --history-dir tasks_else --out work_dir/adaptive_run
    python adaptive.py fetch --limit 3 --out tasks_else --dry-run
    python adaptive.py selfcheck
"""
import argparse
import json
import math
import os
import random
import re
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from . import route
from . import session
from . import query

EARTH_M_PER_DEG = 111320.0
HISTORY_FILE_RE = re.compile(r'tasklist_(\d+)\.json$')
DEMO_START_EPOCH = 1793433600  # 2026-11-30 16:00:00 +08，演示固定起点（可复现）

# 画像参与比对的指标：权重与"人类正常波动"容差（绝对量）
COST_WEIGHTS = {
    'pace_min_km': (3.0, 0.15),
    'cadence_spm': (2.0, 3.0),
    'stride_m': (2.0, 0.04),
    'pace_cv': (1.5, 0.06),
    'walk_frac': (1.5, 0.06),
    'interval_s': (1.0, 0.5),
    'chord_ratio': (0.5, 0.01),
    'perp_sigma_m': (0.5, 0.4),
    'heading_p90_deg': (0.5, 6.0),
}
PENALTY_FENCE = 50.0
PENALTY_CARD = 20.0
PENALTY_DISTANCE = 20.0

SCALAR_KEYS = tuple(COST_WEIGHTS) + ('interval_cv', 'speed_field_median')


# ---------------------------------------------------------------- 小工具
def _num(value, default=None):
    if value is None or value == '':
        return default
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    return out if math.isfinite(out) else default


def parse_lonlat(value):
    if isinstance(value, str):
        parts = value.replace(' ', '').split(',')
        if len(parts) != 2:
            raise ValueError('坐标格式应为 lon,lat：%r' % (value,))
        return float(parts[0]), float(parts[1])
    if isinstance(value, dict):
        if 'point' in value:
            return parse_lonlat(value['point'])
        return float(value.get('lng', value.get('lon'))), float(value.get('lat'))
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return float(value[0]), float(value[1])
    raise ValueError('无法解析坐标：%r' % (value,))


def local_xy(points):
    n = len(points)
    lon0 = sum(p[0] for p in points) / n
    lat0 = sum(p[1] for p in points) / n
    kx = EARTH_M_PER_DEG * math.cos(math.radians(lat0))
    return [((p[0] - lon0) * kx, (p[1] - lat0) * EARTH_M_PER_DEG) for p in points]


def _percentile(sorted_values, q):
    if not sorted_values:
        raise ValueError('空序列没有分位数')
    if q <= 0:
        return float(sorted_values[0])
    if q >= 1:
        return float(sorted_values[-1])
    pos = (len(sorted_values) - 1) * q
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(sorted_values) - 1)
    frac = pos - lo
    return float(sorted_values[lo] * (1 - frac) + sorted_values[hi] * frac)


def describe(values):
    vals = sorted(float(v) for v in values if v is not None)
    if not vals:
        return None
    return {'n': len(vals), 'p10': _percentile(vals, 0.10), 'p50': _percentile(vals, 0.50),
            'p90': _percentile(vals, 0.90), 'mean': statistics.fmean(vals),
            'std': statistics.pstdev(vals) if len(vals) > 1 else 0.0}


def _fence_ok(value):
    if value is None:
        return True
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().upper() in ('Y', '1', 'TRUE', 'YES', 'T')


def _smooth_xy(xy, radius=4):
    n = len(xy)
    if radius <= 0 or n < 3:
        return list(xy)
    out = []
    for i in range(n):
        lo, hi = max(0, i - radius), min(n, i + radius + 1)
        cnt = hi - lo
        out.append((sum(xy[j][0] for j in range(lo, hi)) / cnt,
                    sum(xy[j][1] for j in range(lo, hi)) / cnt))
    return out


def _heading_p90(xy):
    angles = []
    for i in range(1, len(xy)):
        dx, dy = xy[i][0] - xy[i - 1][0], xy[i][1] - xy[i - 1][1]
        if math.hypot(dx, dy) < 2.0:
            continue
        angles.append(math.degrees(math.atan2(dy, dx)))
    if len(angles) < 3:
        return None
    deltas = [abs((angles[i] - angles[i - 1] + 180.0) % 360.0 - 180.0)
              for i in range(1, len(angles))]
    return _percentile(sorted(deltas), 0.90)


def _chunk_paces(times, mileage_m, window_s=30.0, min_chunk_m=5.0):
    paces, t0, m0 = [], times[0], mileage_m[0]
    for i in range(1, len(times)):
        if times[i] - t0 < window_s and i != len(times) - 1:
            continue
        dt, dm = times[i] - t0, mileage_m[i] - m0
        if dt > 0 and dm >= min_chunk_m:
            paces.append(dt * 1000.0 / (60.0 * dm))
        t0, m0 = times[i], mileage_m[i]
    return paces


# ---------------------------------------------------------------- 特征（与仓库分支同口径）
def record_data(detail):
    if not isinstance(detail, dict):
        raise ValueError('记录必须是 JSON 对象')
    data = detail.get('data') if isinstance(detail.get('data'), dict) else detail
    if not isinstance(data.get('pointsList'), list):
        raise ValueError('记录缺少 data.pointsList')
    return data


def extract_features(detail):
    """把一条记录（真实历史 / 生成任务表 / wire 点列）归一化成可比对的特征。"""
    data = record_data(detail)
    rows = [r for r in data['pointsList'] if isinstance(r, dict)]
    if len(rows) < 3:
        raise ValueError('轨迹点不足 3 个')
    points, mileage, times, steps, speeds, fences = [], [], [], [], [], []
    for row in rows:
        t, m = _num(row.get('runTime')), _num(row.get('runMileage'))
        if t is None or m is None:
            continue
        points.append(parse_lonlat(row.get('point')))
        times.append(t)
        mileage.append(m)
        steps.append(_num(row.get('runStep')))
        speeds.append(_num(row.get('speed')))
        fences.append(_fence_ok(row.get('isFence')))
    if len(points) < 3:
        raise ValueError('有效轨迹点不足 3 个')
    for i in range(1, len(times)):
        if times[i] <= times[i - 1]:
            raise ValueError('runTime 非严格递增（第 %d 点）' % (i + 1))
    duration_s = times[-1] - times[0]
    if duration_s <= 0:
        raise ValueError('总时长为 0')

    raw_dist = mileage[-1] - mileage[0]
    record_km = _num(data.get('recordMileage'))
    unit = 1.0
    if raw_dist > 0:
        if record_km and record_km > 0:
            unit = 1.0 if raw_dist / (record_km * 1000.0) > 0.5 else 1000.0
        else:
            unit = 1000.0 if raw_dist < 100.0 else 1.0
    dist_m = raw_dist * unit
    if dist_m <= 0:
        raise ValueError('总里程为 0')
    # v4 引擎首点带 GPS 搜星预热位移（首点 runMileage 不从 0 开始），
    # 真实历史也可能首点非零；与 recordMileage 差 <5% 时以"上报里程"为准，
    # 这样 pace/stride 与 finish 体里的 recordMileage 口径一致。
    if record_km and record_km > 0:
        reported = record_km * 1000.0
        if abs(reported - dist_m) / reported < 0.05:
            dist_m = reported
    mileage_m = [(m - mileage[0]) * unit for m in mileage]

    step_vals = [s for s in steps if s is not None]
    n_steps = int(step_vals[-1] - step_vals[0]) if len(step_vals) >= 2 and step_vals[-1] > step_vals[0] else None
    cadence = n_steps * 60.0 / duration_s if n_steps else None
    stride = dist_m / n_steps if n_steps else None

    diffs_t = [times[i] - times[i - 1] for i in range(1, len(times))]
    interval = _percentile(sorted(diffs_t), 0.50)
    interval_cv = statistics.pstdev(diffs_t) / statistics.fmean(diffs_t) if len(diffs_t) > 1 else 0.0

    xy = local_xy(points)
    chord = sum(math.hypot(xy[i][0] - xy[i - 1][0], xy[i][1] - xy[i - 1][1])
                for i in range(1, len(xy)))
    smoothed = _smooth_xy(xy)
    residuals = sorted(math.hypot(xy[i][0] - smoothed[i][0], xy[i][1] - smoothed[i][1])
                       for i in range(len(xy)))
    perp_sigma = 1.4826 * _percentile(residuals, 0.50) if residuals else None

    chunk_paces = _chunk_paces(times, mileage_m)
    pace_cv = walk_frac = None
    if len(chunk_paces) >= 3:
        sorted_cp = sorted(chunk_paces)
        run_ref = _percentile(sorted_cp, 0.25)
        if run_ref > 0:
            pace_cv = statistics.pstdev(chunk_paces) / statistics.fmean(chunk_paces)
            walk_thresh = max(8.2, 1.35 * run_ref)
            walk_frac = sum(1 for p in chunk_paces if p > walk_thresh) / len(chunk_paces)
    speed_vals = [s for s in speeds if s is not None and s > 0]

    return {
        'distance_m': dist_m, 'duration_s': duration_s,
        'pace_min_km': (duration_s / 60.0) / (dist_m / 1000.0),
        'cadence_spm': cadence, 'stride_m': stride,
        'interval_s': interval, 'interval_cv': interval_cv,
        'pace_cv': pace_cv, 'walk_frac': walk_frac,
        'chord_m': chord, 'chord_ratio': chord / dist_m if dist_m else None,
        'perp_sigma_m': perp_sigma, 'heading_p90_deg': _heading_p90(xy),
        'speed_field_median': _percentile(sorted(speed_vals), 0.50) if speed_vals else None,
        'n_points': len(points),
        'fence_bad': sum(0 if ok else 1 for ok in fences),
        'start_time': data.get('recordStartTime'), 'end_time': data.get('recordEndTime'),
        'record_id': data.get('id'),
    }


def fit_cadence_model(features):
    pairs = [(f['pace_min_km'], f['cadence_spm']) for f in features
             if f.get('pace_min_km') and f.get('cadence_spm')]
    if len(pairs) < 3:
        return {'n': len(pairs), 'slope': None, 'intercept': None, 'r': None,
                'note': '样本不足 3 条，不做回归，取步频中位数'}
    xs, ys = [p[0] for p in pairs], [p[1] for p in pairs]
    if max(xs) - min(xs) < 0.15:
        return {'n': len(pairs), 'slope': None, 'intercept': None, 'r': None,
                'note': '配速跨度 <0.15 min/km，回归不可辨识'}
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    sxy = sum((x - mx) * (y - my) for x, y in pairs)
    syy = sum((y - my) ** 2 for y in ys)
    slope = sxy / sxx
    return {'n': len(pairs), 'slope': slope, 'intercept': my - slope * mx,
            'r': sxy / math.sqrt(sxx * syy) if syy > 0 else 0.0, 'note': ''}


def aggregate_features(features, source=None):
    features = [f for f in features if f]
    if not features:
        raise ValueError('没有可统计的记录')
    profile = {
        'n_runs': len(features),
        'total_km': sum(f['distance_m'] for f in features) / 1000.0,
        'generated_at': datetime.now(timezone.utc).astimezone().isoformat(timespec='seconds'),
        'source': source or {'kind': 'memory'},
        'metrics': {},
        'features': [],
    }
    for key in SCALAR_KEYS:
        node = describe([f.get(key) for f in features])
        if node:
            profile['metrics'][key] = node
    profile['cadence_model'] = fit_cadence_model(features)
    for f in features:
        profile['features'].append({
            'record_id': f.get('record_id'), 'start_time': f.get('start_time'),
            'distance_km': round(f['distance_m'] / 1000.0, 3),
            'duration_min': round(f['duration_s'] / 60.0, 2),
            'pace_min_km': round(f['pace_min_km'], 3),
            'cadence_spm': round(f['cadence_spm'], 2) if f.get('cadence_spm') else None,
            'stride_m': round(f['stride_m'], 3) if f.get('stride_m') else None,
            'interval_s': round(f['interval_s'], 2),
            'pace_cv': round(f['pace_cv'], 4) if f.get('pace_cv') is not None else None,
            'walk_frac': round(f['walk_frac'], 4) if f.get('walk_frac') is not None else None,
            'chord_ratio': round(f['chord_ratio'], 5) if f.get('chord_ratio') else None,
            'perp_sigma_m': round(f['perp_sigma_m'], 3) if f.get('perp_sigma_m') else None,
            'heading_p90_deg': round(f['heading_p90_deg'], 2) if f.get('heading_p90_deg') else None,
            'n_points': f['n_points'], 'fence_bad': f['fence_bad'],
        })
    return profile


def _metric(profile, key):
    node = (profile.get('metrics') or {}).get(key)
    return node['p50'] if isinstance(node, dict) else None


def predict_cadence(profile, pace):
    model = profile.get('cadence_model') or {}
    cadence = None
    if model.get('slope') is not None and (model.get('n') or 0) >= 3:
        cadence = model['slope'] * pace + model['intercept']
    if cadence is None:
        cadence = _metric(profile, 'cadence_spm')
    if cadence is None:
        cadence = 150.0
    return max(120.0, min(200.0, float(cadence)))


# ---------------------------------------------------------------- 任务与生成
def build_task(args):
    """任务约束：默认用 session 内置的翡翠湖 T3 围栏/打卡点（离线可用），支持命令行覆盖。"""
    bounds = (session._load_fence_arg(args.fence_geojson) if args.fence_geojson
              else [(float(p[0]), float(p[1])) for p in session.DEFAULT_FENCE])
    checkpoints = (session._parse_lonlat_seq(args.points) if args.points
                   else [(float(p[0]), float(p[1])) for p in session.DEFAULT_POINTS])
    distance = args.distance if args.distance else 2000.0
    select = args.select_checkpoints if args.select_checkpoints is not None else session.DEFAULT_DISLIKES
    return {
        'bounds': bounds,
        'checkpoints': checkpoints,
        'card_range_m': float(args.card_range or 20.0),
        'distance_m': float(distance),
        'select_checkpoints': int(select),
        'strict_no_grass': bool(args.strict_no_grass),
        'start_epoch': int(getattr(args, 'start_epoch', 0) or DEMO_START_EPOCH),
    }


def generate_run(params, task):
    """按参数跑一次 v4 引擎，并用上传路径的 build_batch_payload 转成 wire 点列复测。"""
    pts, meta = route.synth_points_real(
        task['bounds'], task['checkpoints'], float(params['distance_m']),
        float(params['pace_min_km']), float(params['cadence_spm']),
        int(task['start_epoch']), sample_seconds=int(params['sample_seconds']),
        seed=int(params['seed']), card_range_m=float(task['card_range_m']),
        pace_jitter=0.0, cadence_jitter=0.06,
        select_checkpoints=int(task.get('select_checkpoints') or 0),
        strict_no_grass=bool(task.get('strict_no_grass')),
    )
    batch = session.build_batch_payload('SIM_RECORD_001', pts)
    card = batch['cardPointList']
    obj = {
        'code': 200,
        'data': {
            'pointsList': card,
            'recordMileage': round(float(meta['distance_m']) / 1000.0, 4),
            'duration': int(meta['duration']),
        },
        'metadata': {
            'card_min_dist_m': list(meta.get('active_card_min_dist_m') or meta['card_min_dist_m']),
            'card_range_m': float(task['card_range_m']),
            'target_m': round(float(params['distance_m']), 3),
            'n_points': int(meta['n']),
            'inside_fence_ratio': meta['inside_fence_ratio'],
            'manifold': meta['manifold'],
            'seed': meta['seed'],
        },
    }
    return {'obj': obj, 'pts': pts, 'meta': meta}


def _targets(profile):
    targets = {}
    for key, (weight, scale) in COST_WEIGHTS.items():
        value = _metric(profile, key)
        if value is not None:
            targets[key] = {'value': float(value), 'scale': float(scale), 'weight': float(weight)}
    if not targets:
        raise ValueError('画像里没有可用于比对的统计量')
    return targets


def evaluate(generated, profile):
    obj = generated['obj']
    features = extract_features(obj)
    meta = obj.get('metadata') or {}
    deviations, cost = {}, 0.0
    for key, target in _targets(profile).items():
        actual = features.get(key)
        if actual is None:
            deviations[key] = {'target': round(target['value'], 5), 'actual': None, 'cost': None}
            continue
        norm = abs(float(actual) - target['value']) / target['scale']
        part = target['weight'] * norm
        cost += part
        deviations[key] = {'target': round(target['value'], 5), 'actual': round(float(actual), 5),
                           'norm': round(norm, 4), 'weight': target['weight'],
                           'cost': round(part, 4)}
    penalties = {}
    if features['fence_bad']:
        penalties['fence'] = PENALTY_FENCE * features['fence_bad']
    card_dmin = meta.get('card_min_dist_m') or []
    card_range = float(meta.get('card_range_m') or 20.0)
    miss = sum(1 for d in card_dmin if d is not None and d > card_range)
    if miss:
        penalties['card'] = PENALTY_CARD * miss
    distance_error = None
    target_m = _num(meta.get('target_m'))
    if target_m:
        # 生成器按构造会把 recordMileage 钉到目标值，真正要查的是"画出来的几何里程"
        # 是否也对得上（防止上报 2km、实际画出 1km）；GPS 噪声会让弦长偏长，容差放 3%。
        distance_error = abs(features['chord_m'] - target_m) / target_m
        if distance_error > 0.03:
            penalties['distance'] = PENALTY_DISTANCE * distance_error / 0.03
    return {'cost': cost + sum(penalties.values()), 'stat_cost': cost,
            'penalties': penalties, 'deviations': deviations, 'features': features,
            'distance_error': distance_error,
            'constraints': {'fence_bad': features['fence_bad'], 'card_miss': miss,
                            'card_range_m': card_range, 'target_m': target_m}}


def plan_params(profile, task, pace=None, cadence=None, seed=None, deadline_s=None):
    distance = float(task['distance_m'])
    use_pace = pace if pace is not None else (_metric(profile, 'pace_min_km') or 6.5)
    if deadline_s:
        use_pace = min(use_pace, (float(deadline_s) / 60.0) / (distance / 1000.0))
    if not 2.0 <= use_pace <= 15.0:
        raise ValueError('规划配速 %.2f min/km 超出 2.0～15.0' % use_pace)
    use_cadence = cadence if cadence is not None else predict_cadence(profile, use_pace)
    interval_hint = _metric(profile, 'interval_s')
    interval = max(1, min(5, int(round(interval_hint)) if interval_hint else 2))
    return {
        'distance_m': round(distance, 1),
        'pace_min_km': round(float(use_pace), 3),
        'cadence_spm': round(float(use_cadence), 2),
        'sample_seconds': interval,
        'seed': int(seed if seed is not None else 31337),
    }


def adaptive_plan(profile, task, max_iter=12, seed=31337, pace_step=0.12,
                  cadence_step=6.0, pace_bounds=(4.3, 8.9), cadence_bounds=(130.0, 195.0),
                  deadline_s=None, on_iter=None):
    """生成 → 复测 → 调参（同种子对比模式搜索，连续 3 轮无改进收敛）。"""
    targets = _targets(profile)
    pace = float(_metric(profile, 'pace_min_km') or 6.5)
    if deadline_s:
        pace = min(pace, (float(deadline_s) / 60.0) / (float(task['distance_m']) / 1000.0))
    cadence = predict_cadence(profile, pace)

    def clamp(values):
        return (round(min(max(values[0], pace_bounds[0]), pace_bounds[1]), 3),
                round(min(max(values[1], cadence_bounds[0]), cadence_bounds[1]), 2))

    def run_once(p, c, s):
        params = plan_params(profile, task, pace=p, cadence=c, seed=s, deadline_s=deadline_s)
        try:
            generated = generate_run(params, task)
        except ValueError as exc:
            return {'params': params, 'error': str(exc), 'cost': float('inf')}
        evaluation = evaluate(generated, profile)
        return {'params': params, 'generated': generated, 'evaluation': evaluation,
                'cost': evaluation['cost']}

    current = clamp((pace, cadence))
    best, stagnant, trace = None, 0, []
    stop_reason = 'max_iter'
    for it in range(1, max_iter + 1):
        iter_seed = int(seed) + (it - 1) * 7919
        candidates = [(current[0], current[1]), (current[0] + pace_step, current[1]),
                      (current[0] - pace_step, current[1]), (current[0], current[1] + cadence_step),
                      (current[0], current[1] - cadence_step)]
        results = []
        seen_cands = {}
        for raw in candidates:
            pc = clamp(raw)
            if pc in seen_cands:
                results.append(seen_cands[pc])
            else:
                res = run_once(pc[0], pc[1], iter_seed)
                seen_cands[pc] = res
                results.append(res)
        feasible = [r for r in results if r['cost'] < float('inf')]
        if not feasible:
            trace.append({'iter': it, 'seed': iter_seed, 'cost': None,
                          'errors': [r.get('error') for r in results]})
            stop_reason = 'generate_failed'
            break
        chosen = min(feasible, key=lambda r: r['cost'])
        base_res = results[0]
        moved = (base_res['cost'] == float('inf')) or (chosen['cost'] < base_res['cost'] - 1e-9)
        improved = best is None or chosen['cost'] < best['cost'] - 1e-9
        if improved or moved:
            current = clamp((chosen['params']['pace_min_km'], chosen['params']['cadence_spm']))
        if improved:
            best = {'cost': chosen['cost'], 'params': chosen['params'],
                    'evaluation': chosen['evaluation'], 'generated': chosen['generated'],
                    'iter': it, 'seed': iter_seed}
            stagnant = 0
            stop_reason = 'max_iter'
        elif moved:
            stagnant = 0
            stop_reason = 'max_iter'
        else:
            stagnant += 1
            pace_step = max(pace_step * 0.5, 0.005)
            cadence_step = max(cadence_step * 0.5, 0.25)
            stop_reason = 'stagnant'
        trace.append({'iter': it, 'seed': iter_seed, 'pace_min_km': current[0],
                      'cadence_spm': current[1], 'step_pace': round(pace_step, 4),
                      'step_cadence': round(cadence_step, 3), 'cost': round(best['cost'], 4),
                      'iter_best_cost': round(chosen['cost'], 4), 'improved': improved})
        if on_iter:
            on_iter(trace[-1])
        if stagnant >= 3:
            stop_reason = 'converged'
            break

    if best is None:
        raise ValueError('自适应闭环没有生成出满足约束的轨迹：%s'
                         % (trace[-1].get('errors') if trace else '无迭代'))
    final = run_once(best['params']['pace_min_km'], best['params']['cadence_spm'], best['seed'])
    if final['cost'] < float('inf'):
        best = {'cost': final['cost'], 'params': final['params'],
                'evaluation': final['evaluation'], 'generated': final['generated'],
                'iter': best['iter'], 'seed': best['seed']}
    return {'stop_reason': stop_reason, 'converged': stop_reason == 'converged',
            'iterations': len([t for t in trace if t.get('cost') is not None]),
            'seed': int(seed), 'task': {k: v for k, v in task.items() if k != 'start_epoch'},
            'targets': {k: round(v['value'], 4) for k, v in targets.items()},
            'best': best, 'trace': trace}


# ---------------------------------------------------------------- 拉取
def load_local_history(directory=None, files=None):
    paths = [Path(p) for p in files] if files else []
    if not paths:
        base = Path(directory)
        if not base.is_dir():
            raise FileNotFoundError('历史目录不存在：%s' % base)
        paths = sorted((p for p in base.iterdir()
                        if p.is_file() and HISTORY_FILE_RE.search(p.name)),
                       key=lambda p: int(HISTORY_FILE_RE.search(p.name).group(1)))
    if not paths:
        raise FileNotFoundError('没有找到 tasklist_*.json；先用 session --history-detail --out 导出')
    details, sources = [], []
    for path in paths:
        try:
            obj = json.loads(path.read_text(encoding='utf-8-sig'))
            record_data(obj)
        except (ValueError, OSError) as exc:
            print('[warn] 跳过无效历史文件 %s: %s' % (path, exc), file=sys.stderr)
            continue
        details.append(obj)
        sources.append(str(path))
    if not details:
        raise ValueError('目录里的 tasklist 文件都不含有效的 data.pointsList')
    return details, sources


def fetch_readonly(token, limit=3, out_dir=None, dry_run=False):
    """只读拉取：crsReocordInfoList → crsReocordInfo（不调用任何写接口）。"""
    print('[*] 只读接口：run/crsReocordInfoList、run/crsReocordInfo（getHomeRunInfo 未使用）')
    if dry_run:
        print('[dry-run] 不发任何请求；确认后去掉 --dry-run 再执行。')
        return []
    if not token:
        raise ValueError('需要 --token 或环境变量 YZ_TOKEN（App shared_prefs 的 ACCESS_TOKEN）')
    cli = session.Client(session.DEFAULT_BASE, token, device_name=session.DEFAULT_DEVICE_NAME,
                        version=session.DEFAULT_VERSION, sys_version=session.DEFAULT_SYS)
    history = query.fetch_history_list(cli)
    records = history.get('records') or []
    if not records:
        raise ValueError('服务端没有返回历史记录')
    records.sort(key=lambda r: str(r.get('endTime') or ''), reverse=True)
    out_path = Path(out_dir) if out_dir else None
    if out_path:
        out_path.mkdir(parents=True, exist_ok=True)
    details = []
    for rec in records[:max(1, int(limit))]:
        detail = query.fetch_record_detail(cli, rec['id'])
        if not detail.get('points'):
            continue
        obj = {'code': 200, 'data': detail['record']}
        details.append(obj)
        if out_path:
            index = 0
            for existing in out_path.iterdir():
                m = HISTORY_FILE_RE.search(existing.name)
                if m:
                    index = max(index, int(m.group(1)) + 1)
            target = out_path / ('tasklist_%d.json' % index)
            target.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf-8')
            print('[*] 已保存', target)
    if not details:
        raise ValueError('没有成功拉取到任何记录详情')
    return details


def demo_history(task, n_runs=3, seed=20261201):
    """演示用"场地一致"历史：同一 v4 引擎、不同配速与 seed（合成样本，非真实账号）。"""
    details = []
    for i, pace in enumerate((5.9, 6.1, 6.3)[:max(1, n_runs)]):
        params = plan_params({'metrics': {}, 'cadence_model': {}}, task,
                             pace=pace, cadence=max(140.0, -15.5 * pace + 250.9),
                             seed=seed + i)
        details.append(generate_run(params, task)['obj'])
    return details


# ---------------------------------------------------------------- 输出
def save_outputs(report, task, out_dir, force=False):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    best = report['best']
    pts, meta = best['generated']['pts'], best['generated']['meta']
    plan_path = out / 'plan.json'
    route_path = out / 'route.geojson'
    bundle_path = out / 'bundle.json'
    report_path = out / 'adaptive_report.json'
    if not force and any(p.exists() for p in (plan_path, route_path, bundle_path, report_path)):
        raise FileExistsError('%s 下已有产物；换目录或加 --force' % out)
    plan_path.write_text(json.dumps(best['params'], ensure_ascii=False, indent=2), encoding='utf-8')
    route.to_geojson(pts, str(route_path))
    bundle = None
    try:
        bundle = session.assemble_session_bundle(pts, meta, task['checkpoints'],
                                                int(task['start_epoch']),
                                                select_checkpoints=None)
    except TypeError:
        bundle = session.assemble_session_bundle(pts, meta, task['checkpoints'],
                                                int(task['start_epoch']))
    bundle_path.write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding='utf-8')
    report_path.write_text(json.dumps({
        'stop_reason': report['stop_reason'], 'converged': report['converged'],
        'iterations': report['iterations'], 'seed': report['seed'],
        'task': report['task'], 'targets': report['targets'], 'trace': report['trace'],
        'best': {'cost': round(best['cost'], 4), 'iter': best['iter'], 'seed': best['seed'],
                 'params': best['params'], 'penalties': best['evaluation']['penalties'],
                 'deviations': best['evaluation']['deviations'],
                 'features': best['evaluation']['features'],
                 'manifold': meta.get('manifold')},
        'note': '离线统计结论，不代表服务端接受或成绩有效；本模块无上传入口，bundle 需自行用 push.py 发送。',
    }, ensure_ascii=False, indent=2), encoding='utf-8')
    return {'plan': plan_path, 'route': route_path, 'bundle': bundle_path, 'report': report_path}


def print_profile(profile):
    print('记录数 %d ／ 总里程 %.2f km ／ 来源 %s'
          % (profile['n_runs'], profile['total_km'],
             (profile.get('source') or {}).get('kind', '?')))
    print('%-16s %8s %8s %8s' % ('指标', 'p10', 'p50', 'p90'))
    for key in SCALAR_KEYS:
        node = profile['metrics'].get(key)
        if node:
            print('%-16s %8.3f %8.3f %8.3f' % (key, node['p10'], node['p50'], node['p90']))
    model = profile.get('cadence_model') or {}
    if model.get('slope') is not None:
        print('步频回归：cadence = %.3f × pace + %.3f（r=%.2f, n=%d）'
              % (model['slope'], model['intercept'], model['r'], model['n']))
    else:
        print('步频回归：%s' % (model.get('note') or '不可用，回退中位数'))


def print_report(report):
    best = report['best']
    params = best['params']
    print('停止原因：%s ／ 迭代 %d 次 ／ 最佳代价 %.3f'
          % (report['stop_reason'], report['iterations'], best['cost']))
    print('最佳参数：pace=%.2f min/km  cadence=%.1f spm  interval=%ss  seed=%d'
          % (params['pace_min_km'], params['cadence_spm'], params['sample_seconds'], params['seed']))
    print('%-16s %10s %10s %8s' % ('指标', '目标', '生成', '代价'))
    for key, dev in best['evaluation']['deviations'].items():
        print('%-16s %10s %10s %8s'
              % (key,
                 '%.3f' % dev['target'],
                 '%.3f' % dev['actual'] if dev.get('actual') is not None else '-',
                 '%.3f' % dev['cost'] if dev.get('cost') is not None else '-'))
    print('硬约束惩罚：%s' % (json.dumps(best['evaluation']['penalties'], ensure_ascii=False)
                          if best['evaluation']['penalties'] else '无（围栏/打卡点/里程均满足）'))
    print('说明：离线统计对拍，不代表服务端接受；本模块不上传，bundle 需自行交给 push.py。')


# ---------------------------------------------------------------- CLI
def _profile_from_args(args):
    if getattr(args, 'profile', None):
        profile = json.loads(Path(args.profile).read_text(encoding='utf-8'))
        if not isinstance(profile, dict) or 'metrics' not in profile:
            raise ValueError('%s 不是画像 JSON' % args.profile)
        return profile
    if getattr(args, 'demo_history', False):
        details = demo_history(build_task(args))
        return aggregate_features([extract_features(d) for d in details],
                                  source={'kind': 'synthetic_v4',
                                          'note': '演示用合成样本，非真实账号'})
    if getattr(args, 'history_dir', None):
        details, sources = load_local_history(directory=args.history_dir)
        return aggregate_features([extract_features(d) for d in details],
                                  source={'kind': 'local_history', 'files': sources})
    raise ValueError('需要 --history-dir / --profile / --demo-history 之一')


def cmd_stats(args):
    profile = _profile_from_args(args)
    print_profile(profile)
    if args.out:
        path = Path(args.out)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and not args.force:
            raise FileExistsError('%s 已存在；加 --force' % path)
        path.write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding='utf-8')
        print('画像已写入', path)
    return 0


def cmd_plan(args):
    profile = _profile_from_args(args)
    params = plan_params(profile, build_task(args), deadline_s=args.deadline)
    print(json.dumps(params, ensure_ascii=False, indent=2))
    return 0


def cmd_loop(args):
    profile = _profile_from_args(args)
    task = build_task(args)
    report = adaptive_plan(profile, task, max_iter=args.iterations, seed=args.seed,
                           deadline_s=args.deadline)
    print_report(report)
    paths = save_outputs(report, task, args.out, force=args.force)
    for name, path in paths.items():
        print('%-8s %s' % (name, path))
    return 0


def cmd_demo(args):
    args.demo_history = True
    task = build_task(args)
    details = demo_history(task)
    profile = aggregate_features([extract_features(d) for d in details],
                                 source={'kind': 'synthetic_v4',
                                         'note': '演示用合成样本，非真实账号'})
    print_profile(profile)
    report = adaptive_plan(profile, task, max_iter=args.iterations, seed=args.seed)
    print_report(report)
    paths = save_outputs(report, task, args.out, force=args.force)
    for name, path in paths.items():
        print('%-8s %s' % (name, path))
    return 0


def cmd_fetch(args):
    token = args.token or os.environ.get('YZ_TOKEN', '')
    details = fetch_readonly(token, limit=args.limit, out_dir=args.out, dry_run=args.dry_run)
    if args.dry_run or not details:
        return 0
    profile = aggregate_features([extract_features(d) for d in details],
                                 source={'kind': 'live_readonly', 'base': session.DEFAULT_BASE})
    print_profile(profile)
    if args.out:
        path = Path(args.out) / 'run_profile.json'
        if path.exists() and not args.force:
            raise FileExistsError('%s 已存在；加 --force' % path)
        path.write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding='utf-8')
        print('画像已写入', path)
    return 0


def cmd_selfcheck(args):
    """无网自检：生成两条合成历史 → 画像 → 2 轮闭环 → 校验约束与产物。"""
    task = build_task(args)
    details = demo_history(task, n_runs=2, seed=424242)
    profile = aggregate_features([extract_features(d) for d in details],
                                 source={'kind': 'selfcheck'})
    report = adaptive_plan(profile, task, max_iter=2, seed=1234)
    evaluation = report['best']['evaluation']
    assert not evaluation['penalties'], evaluation['penalties']
    assert evaluation['constraints']['card_miss'] == 0
    paths = save_outputs(report, task, args.out, force=True)
    print('[selfcheck] OK  cost=%.3f  pace=%.2f  cadence=%.1f  -> %s'
          % (report['best']['cost'], report['best']['params']['pace_min_km'],
             report['best']['params']['cadence_spm'], paths['report']))
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog='yunzhi-workbench adaptive', description='拉取 → 统计 → 规划 自适应闭环（07 项目版，只读/离线）')
    sub = ap.add_subparsers(dest='cmd')

    def add_common(p):
        p.add_argument('--history-dir', help='本地历史目录（tasklist_*.json）')
        p.add_argument('--profile', help='已有画像 JSON')
        p.add_argument('--demo-history', action='store_true', help='用引擎合成历史代替真实历史')
        p.add_argument('--force', action='store_true', help='允许覆盖输出')
        p.add_argument('--distance', type=float, default=None, help='任务里程（米），默认 2000')
        p.add_argument('--card-range', type=float, default=None, help='打卡半径（米），默认 20')
        p.add_argument('--select-checkpoints', type=int, default=None, help='打卡点抽取数，默认 5')
        p.add_argument('--fence-geojson', default=None, help='自定义围栏 GeoJSON 或 "lon,lat;..."')
        p.add_argument('--points', default=None, help='自定义打卡点 "lon,lat;lon,lat;..."')
        p.add_argument('--strict-no-grass', action='store_true', help='严格禁止踩草坪边缘')
        p.add_argument('--deadline', type=float, default=None, help='时限（秒），用于压配速')
        return p

    p = add_common(sub.add_parser('stats', help='只统计：产出画像'))
    p.add_argument('--out', help='画像输出 JSON')
    p.set_defaults(func=cmd_stats)

    p = add_common(sub.add_parser('plan', help='只规划：画像 → v4 引擎参数'))
    p.set_defaults(func=cmd_plan)

    p = add_common(sub.add_parser('loop', help='自适应闭环：生成→复测→调参'))
    p.add_argument('--out', default='work_dir/adaptive_run')
    p.add_argument('--iterations', type=int, default=12)
    p.add_argument('--seed', type=int, default=31337)
    p.set_defaults(func=cmd_loop)

    p = add_common(sub.add_parser('demo', help='离线演示：合成历史 + 闭环'))
    p.add_argument('--out', default='work_dir/adaptive_demo')
    p.add_argument('--iterations', type=int, default=6)
    p.add_argument('--seed', type=int, default=31337)
    p.set_defaults(func=cmd_demo)

    p = sub.add_parser('fetch', help='只读拉取历史并统计')
    p.add_argument('--token', default=None, help='或环境变量 YZ_TOKEN')
    p.add_argument('--limit', type=int, default=3)
    p.add_argument('--out', default=None, help='保存目录（延续 tasklist_N.json 编号）')
    p.add_argument('--dry-run', action='store_true', help='只打印计划，不发请求')
    p.add_argument('--force', action='store_true')
    p.set_defaults(func=cmd_fetch, history_dir=None, profile=None, demo_history=False,
                   distance=None, card_range=None, select_checkpoints=None,
                   fence_geojson=None, points=None, strict_no_grass=False, deadline=None)

    p = add_common(sub.add_parser('selfcheck', help='无网自检（供启动器调用）'))
    p.add_argument('--out', default='work_dir/selfcheck')
    p.set_defaults(func=cmd_selfcheck)
    return ap


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, 'cmd', None):
        parser.print_help()
        return 2
    if not hasattr(args, 'deadline'):
        args.deadline = None
    try:
        return args.func(args)
    except (ValueError, FileNotFoundError, FileExistsError) as exc:
        print('[error] %s' % exc)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
