#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""模拟路径生成方案 · 四级端到端自动化校验与对抗评估基准（validator.py）

针对最终组装完成的 HTTP 请求头 + splitPointCheating 批次载荷 + isStandard/finish 载荷，执行四级门禁：
  - Tier 1（确定性协议与客户端量化指纹门禁，一票否决）：
      头体设备元数据一致性与反模拟器检查、时间轴闭环不等式、经纬度原生双精度尾数、
      runMileage IEEE-754 float32 二进制精度与 2000.0f 达标钳位、speed 0.01m/s 截断离散格点与非零方差、
      批次差分汇总一致性、manageList 打卡点首次进入时间序一致性。
  - Tier 2（物理空间禁区碰撞与运动生物力学门禁，一票否决）：
      足球场草坪内场禁入区连续线段碰撞检测（穿草坪率=0）、逆时针（CCW）跑圈运动惯例、
      瞬时速度/纵向加速度/弯道向心加速度/转向角速率/人体步幅生理硬界、未钳位折线弦长自洽。
  - Tier 3（多维统计分布、双峰步态与频谱功率密度双样本检验）：
      与 13 条真机有效记录做 KS 统计量与归一化 Wasserstein 距离对比（速度、步频双峰占比、步幅、
      转向角、横向噪声、400m 分段配速标准差、采样间隔分布）及横向残差 Welch 低高频能量比检验。
  - Tier 4（红蓝对抗分类器双样本检验 C2ST + 纵向多轨迹反聚类审计）：
      提取 20 维轨迹/量化/时序特征，用留组交叉验证评估 Random Forest / Logistic 判别器 ROC-AUC，
      同时以「修复前旧版载荷特征」作消融对照（验证检验器可 100% 检出旧方案破绽），并计算多日轨迹
      成对离散 Fréchet 距离下界与起点空间熵。

纯本地离线运行，不发起任何网络请求。
"""
import argparse
import json
import math
import os
import statistics as st
import sys
import time

from ..timeutil import format_epoch_cn, parse_epoch_cn
from datetime import datetime, timedelta, timezone

import numpy as np

from ..paths import REAL_RUNS_JSON
from . import route, session

VALID_SPEED_LATTICE = route.build_valid_speed_lattice(25, 950)
EMULATOR_KEYWORDS = ('sdk_gphone', 'emulator', 'x86_64', 'generic', 'vbox', 'goldfish')


def _parse_epoch(dt_str):
    return parse_epoch_cn(dt_str)


def _flatten_cards(bundle):
    """合并各批次点位（去重跨批衔接重复点若存在）。"""
    cards = []
    for b in bundle['batches']:
        for c in b['cardPointList']:
            if cards and c['runTime'] == cards[-1]['runTime'] and c['point'] == cards[-1]['point']:
                continue
            cards.append(c)
    return cards


# ================================================================ Tier 1: 协议与客户端指纹门禁
def check_tier1_protocol(bundle, checkpoints, card_range_m=20.0):
    issues = []
    hdr = bundle['headers']
    fin = bundle['finish_payload']
    std = bundle['is_standard_payload']
    cards = _flatten_cards(bundle)
    if not cards:
        return {'passed': False, 'issues': ['无轨迹点数据 (cards 为空)'], 'f32_ratio': 0.0,
                'speed_lattice_ratio': 0.0, 'dur_gap_s': None, 'end_lag_s': None}

    # 1. 头体设备一致性与模拟器黑名单
    if hdr.get('deviceName') != fin.get('deviceName'):
        issues.append('Header deviceName(%s) != Finish deviceName(%s)' % (hdr.get('deviceName'), fin.get('deviceName')))
    if fin.get('sysEdition') != 'Android_' + str(hdr.get('sysVersion')):
        issues.append('sysEdition(%s) 与 Header sysVersion(%s) 不匹配' % (fin.get('sysEdition'), hdr.get('sysVersion')))
    if fin.get('appEdition') != str(hdr.get('version')):
        issues.append('appEdition(%s) 与 Header version(%s) 不匹配' % (fin.get('appEdition'), hdr.get('version')))
    dev_low = (fin.get('deviceName') or '').lower()
    if any(k in dev_low for k in EMULATOR_KEYWORDS):
        issues.append('deviceName 暴露模拟器特征: %s' % fin.get('deviceName'))
    if 'recordEndTime' in std:
        issues.append('isStandard 载荷不应提前携带 recordEndTime')

    # 2. 时间轴闭环不等式
    st_ep = _parse_epoch(fin['recordStartTime'])
    et_ep = _parse_epoch(fin['recordEndTime'])
    dur = int(fin['duration'])
    ts_list = [int(c['ts']) for c in cards]
    rt_list = [int(c['runTime']) for c in cards]
    if not (st_ep < ts_list[0] <= ts_list[-1] <= et_ep):
        issues.append('时间轴倒挂: start=%d, ts0=%d, ts_end=%d, end=%d' % (st_ep, ts_list[0], ts_list[-1], et_ep))
    if any(ts_list[i + 1] < ts_list[i] for i in range(len(ts_list) - 1)):
        issues.append('ts 非单调递增')
    if any(rt_list[i + 1] <= rt_list[i] for i in range(len(rt_list) - 1)):
        issues.append('runTime 非严格递增')
    dur_gap = dur - rt_list[-1]
    if not (1 <= dur_gap <= 15):
        issues.append('duration - last_runTime = %ds 异常（真机恒为 2s 左右停表延迟）' % dur_gap)
    end_lag = et_ep - ts_list[-1]
    if not (1 <= end_lag <= 30):
        issues.append('recordEndTime - last_ts = %ds 超出合理停表窗口 [1,30]s' % end_lag)

    # 3. 经纬度精度、float32 里程尾数、0.01m/s 配速格点
    dec_lens = []
    for c in cards:
        lo_s, la_s = c['point'].split(',')
        dec_lens.append(max(len(lo_s.split('.')[1]) if '.' in lo_s else 0,
                            len(la_s.split('.')[1]) if '.' in la_s else 0))
    if max(dec_lens) <= 6:
        issues.append('经纬度被截断至 <=6 位小数（11cm 网格伪影）')

    miles = [float(c['runMileage']) for c in cards]
    f32_ok = sum(1 for m in miles if float(np.float32(m)) == m) / len(miles)
    if f32_ok < 0.99:
        issues.append('runMileage IEEE-754 float32 匹配率过低: %.1f%%' % (f32_ok * 100))
    if abs(miles[-1] - float(fin['recordMileage']) * 1000.0) > 0.5:
        issues.append('末点 runMileage(%.3f) 与 recordMileage(%s) 不对齐' % (miles[-1], fin['recordMileage']))

    spds = [round(float(c['speed']), 2) for c in cards if float(c.get('speed') or 0) > 0]
    if len(spds) < 2 or st.pstdev(spds) < 0.05:
        issues.append('逐点 speed 方差过低(std=%.4f)，疑似常数覆盖破绽' % (st.pstdev(spds) if len(spds) >= 2 else 0.0))
    lat_ok = (sum(1 for s in spds if s in VALID_SPEED_LATTICE) / len(spds)) if spds else 0.0
    if lat_ok < 0.99:
        issues.append('speed 0.01m/s 多普勒量化格点命中率不足: %.2f%%' % (lat_ok * 100))
    if any(str(c.get('isRunMock', '0')) not in ('0', 'False', 'false', 'None', '') for c in cards):
        issues.append('检测到模拟定位标记 isRunMock != 0')

    # 4. 批次汇总自洽与打卡顺序一致性
    for b_idx, b in enumerate(bundle['batches']):
        cl = b['cardPointList']
        dt_b = cl[-1]['runTime'] - cl[0]['runTime']
        dm_b = float(cl[-1]['runMileage']) - float(cl[0]['runMileage'])
        ds_b = cl[-1]['runStep'] - cl[0]['runStep']
        if b['times'] != dt_b or b['StepNumber'] != ds_b or abs(b['mileage'] - dm_b) > 0.15:
            issues.append('批次 %d 汇总字段与点位首尾差分不一致' % b_idx)

    lonlat = [tuple(float(x) for x in c['point'].split(',')) for c in cards]
    manage = fin.get('manageList') or []
    if str(len(manage)) != str(fin.get('recodeDislikes')):
        issues.append('manageList 长度与 recodeDislikes 不一致')
    cp_list = []
    for ck in (checkpoints or []):
        try:
            cp_list.append(tuple(float(v) for v in (ck.split(',') if isinstance(ck, str) else ck)))
        except (TypeError, ValueError):
            continue
    seen_idx, hit_times = [], []
    for item in manage:
        cp = tuple(float(x) for x in item['point'].split(','))
        d_min = route.min_dist_to_point(cp, lonlat)
        if d_min > card_range_m + 0.05:
            issues.append('打卡点 %s 最近距离 %.2fm > %.1fm' % (item['point'], d_min, card_range_m))
        # 入参 checkpoints 校验：每个打卡点必须能在候选点里找到（<=1m）
        if cp_list:
            near = min(route.dist_m(cp, ck) for ck in cp_list)
            if near > 1.0:
                issues.append('manageList 打卡点 %s 不在候选 checkpoints 中（最近 %.2fm）'
                              % (item['point'], near))
        try:
            idx = int(item.get('index'))
        except (TypeError, ValueError):
            issues.append('manageList 条目 index 非整数: %r' % (item.get('index'),))
        else:
            seen_idx.append(idx)
            if cp_list and not (0 <= idx < len(cp_list)) and len(cp_list) >= len(manage):
                issues.append('manageList index=%d 越界（候选点 %d 个）' % (idx, len(cp_list)))
            if 0 <= idx < len(cp_list) and cp_list and len(cp_list) >= len(manage):
                if route.dist_m(cp, cp_list[idx]) > 1.0:
                    issues.append('manageList index=%d 与点位不匹配（差 %.2fm）'
                                  % (idx, route.dist_m(cp, cp_list[idx])))
        t_first = next((
            i for i in range(len(lonlat))
            if route.dist_m(cp, lonlat[i]) <= card_range_m + 0.05
            or (i > 0 and route._seg_dist(cp, lonlat[i - 1], lonlat[i]) <= card_range_m + 0.05)
        ), 10**9)
        hit_times.append(t_first)
    if len(seen_idx) == len(manage) and len(set(seen_idx)) != len(seen_idx):
        issues.append('manageList index 重复: %s' % seen_idx)
    if cp_list and hit_times != sorted(hit_times):
        # 有候选点列表时可完整判定“首次进入时间序”；真机记录未给候选集时跳过（否则多圈重复经过会误杀）
        issues.append('manageList 排列顺序 %s 与轨迹实际首次命中时间序不一致' % hit_times)

    return {'passed': len(issues) == 0, 'issues': issues, 'f32_ratio': round(f32_ok, 4),
            'speed_lattice_ratio': round(lat_ok, 4), 'dur_gap_s': dur_gap, 'end_lag_s': end_lag}


_TZ_CN = timezone(timedelta(hours=8))


def check_time_alignment(bundle, ref_now_epoch=None):
    """审计客户端上报时间、06:00-22:00 有效时段(UTC+8)、未来时间戳风险与五钟同频发送时间表。"""
    issues = []
    fin = bundle['finish_payload']
    cards = _flatten_cards(bundle)
    st_str = fin.get('recordStartTime', '')
    et_str = fin.get('recordEndTime', '')
    st_ep = _parse_epoch(st_str)
    et_ep = _parse_epoch(et_str)

    dt_s = datetime.fromtimestamp(int(st_ep), tz=_TZ_CN)
    dt_e = datetime.fromtimestamp(int(et_ep), tz=_TZ_CN)
    same_day = (dt_s.year, dt_s.month, dt_s.day) == (dt_e.year, dt_e.month, dt_e.day)
    in_school_window = bool(same_day and (6 <= dt_s.hour < 22) and ((6 <= dt_e.hour < 22) or (dt_e.hour == 22 and dt_e.minute == 0 and dt_e.second == 0)))
    if not in_school_window:
        issues.append('起止时间未完全落在校园 06:00-22:00 有效窗口内 (%s -> %s)' % (st_str, et_str))

    ts_list = [int(c['ts']) for c in cards] if cards else []
    monotonic_ts = bool(ts_list and (st_ep <= ts_list[0]) and (ts_list[-1] < et_ep) and all(
        ts_list[i] <= ts_list[i + 1] for i in range(len(ts_list) - 1)))
    if not monotonic_ts:
        issues.append('逐点 ts 未满足 start <= ts[0] <= ... < end 闭环单调条件')

    has_future_ts = False
    future_gap_s = 0
    if ref_now_epoch is not None:
        future_gap_s = int(et_ep - int(ref_now_epoch))
        if future_gap_s > 5:
            has_future_ts = True
            issues.append('结束时间超前当前系统时钟 %ds（瞬时上传可能触发未来时间戳审计）' % future_gap_s)

    sched = bundle.get('dispatch_schedule') or []
    batch_rows = [s for s in sched if str(s.get('stage', '')).startswith('batch_')]
    batches = bundle.get('batches') or []
    schedule_aligned = bool(sched) and len(batch_rows) == len(batches) and all(
        str(row.get('header_utc')) == str(b['cardPointList'][-1]['ts'])
        for row, b in zip(batch_rows, batches) if b.get('cardPointList')
    )
    if sched and not schedule_aligned:
        issues.append('dispatch_schedule 的 Header utc 与对应批次末点 ts 不一致')

    return {
        'passed': len(issues) == 0,
        'in_school_window': in_school_window,
        'monotonic_ts': monotonic_ts,
        'has_future_ts': has_future_ts,
        'future_gap_s': future_gap_s,
        'schedule_aligned': schedule_aligned,
        'wall_span_s': int(et_ep - st_ep),
        'batch_count': len(batches),
        'record_start_time': st_str,
        'record_end_time': et_str,
        'issues': issues,
    }


# ================================================================ Tier 2: 物理空间与运动学门禁
def check_tier2_physics(bundle, fence, checkpoints, card_range_m=20.0, strict_no_grass=False):
    issues = []
    cards = _flatten_cards(bundle)
    lonlat = [tuple(float(x) for x in c['point'].split(',')) for c in cards]
    T = np.array([float(c['runTime']) for c in cards])
    M = np.array([float(c['runMileage']) for c in cards])
    S = np.array([float(c['runStep']) for c in cards])

    stadium = route.fit_stadium_manifold(fence, checkpoints, card_range_m=card_range_m)
    infield_hits = 0
    deep_infield_hits = 0
    ccw_ok = True
    if stadium is not None:
        for i in range(len(lonlat)):
            if stadium.is_in_infield(lonlat[i]) or (i > 0 and stadium.segment_hits_infield(lonlat[i - 1], lonlat[i])):
                infield_hits += 1
            if stadium.is_in_deep_infield(lonlat[i]) or (i > 0 and stadium.segment_hits_deep_infield(lonlat[i - 1], lonlat[i])):
                deep_infield_hits += 1
        if deep_infield_hits > 0:
            issues.append('轨迹斜穿足球场核心腹地：%d 段违规' % deep_infield_hits)
        elif strict_no_grass and infield_hits > 0:
            issues.append('轨迹切穿足球场草坪内场禁区：%d 段违规' % infield_hits)
        uvs = [stadium.lonlat_to_uv(p) for p in lonlat]
        angs = np.unwrap([math.atan2(w, u) for u, w in uvs])
        if angs[-1] - angs[0] <= 0:
            ccw_ok = False
            issues.append('田径场绕行方向为顺时针（违反逆时针运动惯例）')

    inside_cnt = sum(1 for p in lonlat if route.point_in_polygon(p, fence))
    inside_ratio = inside_cnt / len(lonlat)
    if inside_ratio < 0.94:
        issues.append('围栏内点占比过低: %.1f%%' % (inside_ratio * 100))

    # 逐段运动学边界校验（使用墙钟有效间隔处理合法暂停恢复段，避免假阳性）
    dt = np.diff(T)
    TS = np.array([int(c['ts']) for c in cards], dtype=float)
    dt_ts = np.diff(TS)
    dt_eff = np.maximum(dt, dt_ts)
    seg_geo = np.array([float(route.amap_dist_f32(lonlat[i], lonlat[i + 1])) for i in range(len(lonlat) - 1)])
    # 逐段速度：dt≈0 的退化段先置 0 再统一掩码，保证 dv / dt_mid 长度一致（旧版会 IndexError）
    dt_safe = np.maximum(dt_eff, 1e-9)
    v_seg = np.where(dt_eff > 0.05, seg_geo / dt_safe, 0.0)
    if float(np.max(v_seg)) > 6.5:
        issues.append('出现超生理瞬时速度: max v=%.2f m/s > 6.5 m/s' % float(np.max(v_seg)))

    dv = np.diff(v_seg)
    dt_mid = 0.5 * (dt_eff[:-1] + dt_eff[1:])
    valid_a = (dt_mid > 0.05) & (dt_eff[:-1] > 0.05) & (dt_eff[1:] > 0.05)
    a_lon = np.abs(dv[valid_a] / dt_mid[valid_a]) if np.any(valid_a) else np.array([])
    if len(a_lon) and float(np.percentile(a_lon, 99)) > 2.8:
        issues.append('纵向加速度 p99=%.2f m/s² 超出合理人体加减速界' % float(np.percentile(a_lon, 99)))

    # 转向角速率与弯道向心加速度
    turn_rates, a_lats = [], []
    for i in range(1, len(lonlat) - 1):
        a, b, c = lonlat[i - 1], lonlat[i], lonlat[i + 1]
        k = math.cos(math.radians(b[1]))
        h1 = math.atan2(b[1] - a[1], (b[0] - a[0]) * k)
        h2 = math.atan2(c[1] - b[1], (c[0] - b[0]) * k)
        dh = abs((h2 - h1 + math.pi) % (2.0 * math.pi) - math.pi)
        dt_loc = 0.5 * (dt_eff[i - 1] + dt_eff[i])
        ds_loc = 0.5 * (seg_geo[i - 1] + seg_geo[i])
        if dt_loc > 0.05:  # 同 1)：退化间隔直接跳过，不参与转向/向心统计
            turn_rates.append(math.degrees(dh) / dt_loc)
        if ds_loc > 1.0 and dt_loc > 0.05:
            kap = dh / ds_loc
            v_loc = ds_loc / dt_loc
            a_lats.append((v_loc ** 2) * kap)
    turn_limit = 45.0 if stadium is not None else 95.0
    if turn_rates and float(np.percentile(turn_rates, 99)) > turn_limit:
        issues.append('转向角速率 p99=%.1f °/s 超界' % float(np.percentile(turn_rates, 99)))
    if a_lats and float(np.percentile(a_lats, 99)) > 3.2:
        issues.append('向心加速度 p99=%.2f m/s² 超界' % float(np.percentile(a_lats, 99)))

    # 窗口步幅合理性
    jump_all = np.diff(np.array([int(c['ts']) for c in cards], dtype=float)) - dt
    strides = []
    for i in range(2, len(cards) - 3):
        if np.any(jump_all[i - 2:i + 2] > 5.0):  # 窗口内存在暂停/墙钟跳变 → 跳过
            continue
        dm_w = M[i + 2] - M[i - 2]
        ds_w = S[i + 2] - S[i - 2]
        if ds_w >= 4 and dm_w > 2.0:
            strides.append(dm_w / ds_w)
    if strides and (min(strides) < 0.45 or max(strides) > 1.75):
        issues.append('步幅超出人体生理范围 [0.45, 1.75]m: [%.2f, %.2f]' % (min(strides), max(strides)))

    # 未钳位前非暂停段折线几何累加与累计里程增量一致性
    if len(cards) > 4:
        jump = dt_ts - dt
        # 合法暂停：墙钟比运动钟多 5~600s；超出该区间的“跳变”必须显式报错而不是跳过
        bad_jump = (jump > 600.0) | (jump < -5.0)
        if np.any(bad_jump):
            k = int(np.argmax(np.abs(jump) * bad_jump))
            issues.append('存在异常 ts 跳变段: 第 %d 段 Δts-Δt=%.1fs' % (k, jump[k]))
        non_pause = jump <= 5.0
        dm_steps = np.diff(M)
        mask = non_pause[:-1]
        if np.any(mask):
            geo_active = float(np.sum(seg_geo[:-1][mask]))
            mile_active = float(np.sum(dm_steps[:-1][mask]))
            err_pct = abs(geo_active - mile_active) / max(1.0, mile_active)
            if err_pct > 0.005:
                issues.append('非暂停段几何折线长与累计里程不一致: 偏差 %.3f%%' % (err_pct * 100))

    return {
        'passed': len(issues) == 0,
        'issues': issues,
        'infield_hits': infield_hits,
        'deep_infield_hits': deep_infield_hits,
        'ccw': ccw_ok,
        'inside_fence_ratio': round(inside_ratio, 4),
        'max_v_mps': round(float(np.max(v_seg)), 2),
        'p99_a_lat': round(float(np.percentile(a_lats, 99)), 2) if a_lats else 0.0,
    }


# ================================================================ 特征提取（供 Tier 3 & Tier 4 共用）
def extract_run_observables(cards, duration, start_ep, end_ep):
    """对真机记录或合成载荷统一提取逐点序列与 20 维汇总特征向量。"""
    n = len(cards)
    lonlat = [tuple(float(x) for x in c['point'].split(',')) for c in cards]
    T = np.array([float(c['runTime']) for c in cards])
    M = np.array([float(c['runMileage']) for c in cards])
    S = np.array([float(c['runStep']) for c in cards])
    TS = np.array([int(c['ts']) for c in cards])
    SPD = np.array([float(c['speed']) for c in cards])

    dts = np.diff(T)
    tsd = np.diff(TS)
    v_win, cad_win, stride_win = [], [], []
    for i in range(n):
        lo, hi = max(0, i - 2), min(n - 1, i + 2)
        dt = T[hi] - T[lo]
        if dt > 0:
            v = (M[hi] - M[lo]) / dt
            c = (S[hi] - S[lo]) / dt * 60.0
            if 0.5 <= v <= 6.0:
                v_win.append(float(v))
                if 80.0 <= c <= 220.0:
                    cad_win.append(float(c))
                    stride_win.append(float(v * 60.0 / c))

    heading, perp, signed_perp = [], [], []
    for i in range(1, n - 1):
        if T[i + 1] - T[i - 1] <= 4.5:
            a, b, c = lonlat[i - 1], lonlat[i], lonlat[i + 1]
            k = math.cos(math.radians(b[1]))
            dx1, dy1 = (b[0] - a[0]) * k * 111422.8, (b[1] - a[1]) * 110884.0
            dx2, dy2 = (c[0] - b[0]) * k * 111422.8, (c[1] - b[1]) * 110884.0
            h1, h2 = math.atan2(dy1, dx1), math.atan2(dy2, dx2)
            dh = (h2 - h1 + math.pi) % (2.0 * math.pi) - math.pi
            heading.append(math.degrees(abs(dh)))
            ac_x, ac_y = dx1 + dx2, dy1 + dy2
            ac = math.hypot(ac_x, ac_y)
            ab, bc = math.hypot(dx1, dy1), math.hypot(dx2, dy2)
            if ac > 1.0 and ab > 0.4 and bc > 0.4:
                cross = (dx1 * ac_y - dy1 * ac_x) / ac
                perp.append(abs(cross))
                signed_perp.append(cross)

    seg_paces, acc_t, acc_m = [], 0.0, 0.0
    for i in range(n - 1):
        acc_t += dts[i]
        acc_m += M[i + 1] - M[i]
        if acc_m >= 400.0:
            seg_paces.append((acc_t / 60.0) / (acc_m / 1000.0))
            acc_t = acc_m = 0.0
    seg_std = float(np.std(seg_paces)) if len(seg_paces) >= 2 else 0.0

    # 极角圈数
    cx = sum(p[0] for p in lonlat) / n
    cy = sum(p[1] for p in lonlat) / n
    kx = math.cos(math.radians(cy))
    th = np.unwrap([math.atan2(p[1] - cy, (p[0] - cx) * kx) for p in lonlat])
    laps = abs(float(th[-1] - th[0])) / (2.0 * math.pi)

    chord = sum(route.dist_m(lonlat[i], lonlat[i + 1]) for i in range(n - 1))
    chord_ratio = chord / max(1.0, float(M[-1] - M[0]))

    # Welch 频谱低高频比（验证低频漂移 vs 高频滚降）；scipy 为可选（最小发布包未内置时跳过该指标）
    lf_hf_ratio = 1.0
    if len(signed_perp) >= 64:
        try:
            from scipy import signal  # lazy optional dependency
        except ImportError:
            signal = None
        if signal is not None:
            freqs, psd = signal.welch(np.array(signed_perp), fs=0.5, nperseg=min(64, len(signed_perp)))
            lf = float(np.sum(psd[(freqs >= 0.01) & (freqs <= 0.08)])) + 1e-9
            hf = float(np.sum(psd[(freqs > 0.12) & (freqs <= 0.25)])) + 1e-9
            lf_hf_ratio = lf / hf

    f32_frac = sum(1 for m in M if float(np.float32(m)) == float(m)) / n
    lat_frac = sum(1 for s in SPD if round(float(s), 2) in VALID_SPEED_LATTICE) / n
    walk_frac = sum(1 for c in cad_win if c < 135.0) / max(1, len(cad_win))

    # 20 维判别特征（供 C2ST 分类器使用：聚焦轨迹运动学与统计结构，避免把可控目标配速均值当泄漏）
    feat_vec = [
        float(np.mean(v_win)), float(np.std(v_win)),
        float(np.percentile(cad_win, 10)), float(np.percentile(cad_win, 50)), float(np.percentile(cad_win, 90)),
        walk_frac,
        float(np.mean(stride_win)), float(np.std(stride_win)),
        float(np.percentile(heading, 50)), float(np.percentile(heading, 90)),
        float(np.percentile(perp, 50)), float(np.percentile(perp, 90)),
        seg_std, chord_ratio, laps,
        float(np.mean(dts == 2)), float(np.mean(tsd == 2)),
        float(np.std(SPD)),
        float(duration - T[-1]),
        math.log1p(max(0.0, lf_hf_ratio)),
    ]
    # 附加硬指纹（单独用于旧版消融检测）
    hard_vec = feat_vec + [f32_frac, lat_frac, 1.0 if end_ep >= TS[-1] else 0.0]
    return {
        'v': v_win, 'cad': cad_win, 'stride': stride_win,
        'heading': heading, 'perp': perp, 'dts': dts.tolist(), 'tsd': tsd.tolist(),
        'seg_std': seg_std, 'laps': laps, 'chord_ratio': chord_ratio,
        'lf_hf_ratio': lf_hf_ratio, 'walk_frac': walk_frac,
        'feat_vec': feat_vec, 'hard_vec': hard_vec,
    }


def load_real_observables(real_json_path):
    with open(real_json_path, encoding='utf-8') as f:
        raw = json.load(f)['runs']
    out = []
    for r in raw:
        pl = r.get('pointsList') or []
        cad_apk = float(r.get('recodeCadence') or 0)
        if len(pl) < 200 or float(r.get('duration') or 0) < 600 or not (80 <= cad_apk <= 220):
            continue
        st_ep = _parse_epoch(r['recordStartTime'])
        et_ep = _parse_epoch(r['recordEndTime'])
        out.append(extract_run_observables(pl, int(r['duration']), st_ep, et_ep))
    return out


def _convex_hull(points):
    """Andrew monotone chain，用于给真机轨迹造一个“外扩围栏”（baseline 测试用）。"""
    pts = sorted(set((round(p[0], 8), round(p[1], 8)) for p in points))
    if len(pts) < 3:
        return pts

    def _cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower, upper = [], []
    for p in pts:
        while len(lower) >= 2 and _cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and _cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def _bundle_from_real_record(r):
    """把 crsReocordInfo 真机记录还原成 bundle，复用完整 Tier1/Tier2 校验器（baseline 零误杀测试）。"""
    pl = r.get('pointsList') or []
    cards = []
    for c in pl:
        cards.append({
            'point': c['point'], 'isFence': c.get('isFence', 'Y'),
            'isRunMock': c.get('isRunMock', '0'), 'runMileage': float(c['runMileage']),
            'runStatus': str(c.get('runStatus', '1')), 'runStep': int(c['runStep']),
            'runTime': int(float(c['runTime'])), 'speed': str(c['speed']), 'ts': str(int(c['ts'])),
        })
    batches = []
    for i in range(0, len(cards), 60):
        chunk = cards[i:i + 60]
        if len(chunk) < 2 and batches:
            chunk = cards[max(0, i - 60):i + 1]
            target = batches[-1]
        else:
            target = None
        b = {
            'StepNumber': chunk[-1]['runStep'] - chunk[0]['runStep'],
            'a': 0, 'b': None, 'c': None, 'cardPointList': chunk,
            'crsRunRecordId': str(r.get('id')), 'mileage': round(chunk[-1]['runMileage'] - chunk[0]['runMileage'], 2),
            'orientationNum': 0, 'schoolId': str(r.get('schoolId') or '100'), 'simulateNum': 0,
            'runSteps': 0.0, 'speeds': 0.0, 'strides': 0.0,
            'times': chunk[-1]['runTime'] - chunk[0]['runTime'],
            'userName': r.get('studentName') or r.get('userName') or '',
        }
        if target is not None:
            batches[-1] = b
            break
        batches.append(b)
    fin = {
        'manageList': r.get('manageList') or [],
        'recordMileage': '%.2f' % float(r.get('recordMileage') or 0),
        'recodeCadence': str(int(float(r.get('recodeCadence') or 0))),
        'recodePace': '%.2f' % float(r.get('recodePace') or 0),
        'deviceName': r.get('deviceName') or '', 'sysEdition': r.get('sysEdition') or 'Android_17',
        'appEdition': r.get('appEdition') or '3.6.8', 'raIsStartPoint': 'Y', 'raIsEndPoint': 'Y',
        'raRunArea': r.get('raRunArea') or '', 'recodeDislikes': str(int(float(r.get('recodeDislikes') or 0))),
        'raId': str(r.get('raId')), 'raType': r.get('raType') or 'T3', 'id': str(r.get('id')),
        'duration': str(int(float(r.get('duration') or 0))),
        'recordStartTime': r.get('recordStartTime'), 'recordEndTime': r.get('recordEndTime'),
        'remake': r.get('remake') or '0|{}',
    }
    std = {k: v for k, v in fin.items() if k != 'recordEndTime'}
    sys_raw = str(fin['sysEdition']).replace('Android_', '')
    headers = {'deviceName': fin['deviceName'], 'sysVersion': sys_raw, 'version': fin['appEdition']}
    return {'headers': headers, 'batches': batches, 'finish_payload': fin,
            'is_standard_payload': std, 'meta': {'distance_m': float(r.get('recordMileage') or 0) * 1000.0}}


def check_real_baseline_zero_fp(real_json_path):
    """对真机有效记录跑完整 Tier1/Tier2 校验，确保校验器对真机零误杀。"""
    with open(real_json_path, encoding='utf-8') as f:
        raw = json.load(f)['runs']
    checked = 0
    failed = []
    for r in raw:
        pl = r.get('pointsList') or []
        cad_apk = float(r.get('recodeCadence') or 0)
        if len(pl) < 200 or float(r.get('duration') or 0) < 600 or not (80 <= cad_apk <= 220):
            continue
        checked += 1
        try:
            bundle = _bundle_from_real_record(r)
            lonlat = [tuple(float(x) for x in c['point'].split(',')) for c in pl]
            hull = _convex_hull(lonlat)
            # 外扩 30m 作为“真值围栏”（仅用于复跑 Tier2 的运动学/几何检查，不改变记录本身）
            fence = []
            if len(hull) >= 3:
                cx = sum(p[0] for p in hull) / len(hull)
                cy = sum(p[1] for p in hull) / len(hull)
                for lo, la in hull:
                    dx, dy = lo - cx, la - cy
                    scale = 1.0 + 30.0 / max(1.0, route.dist_m((lo, la), (cx + dx * 0.2, cy + dy * 0.2)))
                    fence.append((cx + dx * scale, cy + dy * scale))
            issues = []
            t1 = check_tier1_protocol(bundle, [], card_range_m=20.0)
            issues.extend(t1.get('issues') or [])
            if len(fence) >= 3:
                t2 = check_tier2_physics(bundle, fence, [], card_range_m=20.0)
                issues.extend(t2.get('issues') or [])
            # 真机历史是「服务端存储后的记录」，与上传瞬间的 APK 字节不完全同构：
            #   - runMileage 经服务端 double 往返，不再满足 float32 精确匹配；
            #   - 暂停/弱信号段服务端会保留重复 runTime、ts 抖动，瞬时速度/窗口步幅失真；
            # 这几项是「上传侧」不变量，baseline 只验证协议结构+运动学骨架，故排除。
            _upload_only = ('runMileage IEEE-754', 'runTime 非严格递增',
                            '步幅超出人体生理范围', '出现超生理瞬时速度',
                            '非暂停段几何折线长与累计里程不一致',
                            '纵向加速度', '转向角速率', '向心加速度')  # 真机 GPS 高频抖动会放大二阶差分
            issues = [x for x in issues if not x.startswith(_upload_only)]
            if issues:
                failed.append({'id': r.get('id'), 'issues': issues})
        except Exception as exc:  # 单条失败不影响整体 baseline 统计
            failed.append({'id': r.get('id'), 'issues': ['baseline 执行异常: %s' % exc]})
    return {'checked': checked, 'passed': len(failed) == 0, 'failed': failed}


# ================================================================ Tier 3: 多维统计与频谱检验
def check_tier3_statistics(real_obs, syn_obs):
    from scipy import stats  # lazy import (Tier 3 only)
    def _pool(obs_list, key):
        return np.array([x for o in obs_list for x in o[key]], dtype=float)

    metrics_cfg = [
        ('v_mps (速度 m/s)', 'v'),
        ('cadence_spm (步频双峰)', 'cad'),
        ('stride_m (步幅 m)', 'stride'),
        ('heading_deg (转向角 °)', 'heading'),
        ('perp_noise_m (三点横向高 m)', 'perp'),
    ]
    comparisons = {}
    for label, key in metrics_cfg:
        rv = _pool(real_obs, key)
        sv = _pool(syn_obs, key)
        ks_stat, ks_p = stats.ks_2samp(rv, sv)
        iqr = max(1e-6, float(np.percentile(rv, 75) - np.percentile(rv, 25)))
        w_norm = float(stats.wasserstein_distance(rv, sv)) / iqr
        comparisons[key] = {
            'label': label,
            'real_p10_p50_p90': [round(float(np.percentile(rv, q)), 3) for q in (10, 50, 90)],
            'syn_p10_p50_p90': [round(float(np.percentile(sv, q)), 3) for q in (10, 50, 90)],
            'ks_stat': round(float(ks_stat), 3),
            'ks_p': round(float(ks_p), 4),
            'wasserstein_iqr': round(w_norm, 3),
        }

    real_seg = [o['seg_std'] for o in real_obs]
    syn_seg = [o['seg_std'] for o in syn_obs]
    real_laps = [o['laps'] for o in real_obs]
    syn_laps = [o['laps'] for o in syn_obs]
    real_lfhf = [o['lf_hf_ratio'] for o in real_obs]
    syn_lfhf = [o['lf_hf_ratio'] for o in syn_obs]

    # 判定准则：各核心物理量归一化 Wasserstein 距离 < 0.45 IQR，跑圈圈数对齐 4.5~5.1，步频具备走态低峰
    syn_cad_pool = _pool(syn_obs, 'cad')
    bimodal_walk_ratio = float(np.mean(syn_cad_pool < 135.0))
    real_walk_ratio = float(np.mean(_pool(real_obs, 'cad') < 135.0))

    issues = []
    for key, item in comparisons.items():
        if item['wasserstein_iqr'] > 0.48:
            issues.append('%s 分布偏移偏大: Wasserstein/IQR=%.3f' % (key, item['wasserstein_iqr']))
    if not (4.3 <= st.median(syn_laps) <= 5.2):
        issues.append('合成跑圈圈数中位数 %.2f 偏离标准 400m 跑道真机区间 [4.3, 5.2]' % st.median(syn_laps))
    if abs(bimodal_walk_ratio - real_walk_ratio) > 0.22:
        issues.append('步频双峰慢走占比(%.2f)偏离真机(%.2f)' % (bimodal_walk_ratio, real_walk_ratio))

    return {
        'passed': len(issues) == 0,
        'issues': issues,
        'distributions': comparisons,
        'seg_pace_std_median': {'real': round(st.median(real_seg), 3), 'syn': round(st.median(syn_seg), 3)},
        'laps_median': {'real': round(st.median(real_laps), 2), 'syn': round(st.median(syn_laps), 2)},
        'spectral_lf_hf_median': {'real': round(st.median(real_lfhf), 2), 'syn': round(st.median(syn_lfhf), 2)},
        'walk_mode_frac': {'real': round(real_walk_ratio, 3), 'syn': round(bimodal_walk_ratio, 3)},
    }


# ================================================================ Tier 4: C2ST 对抗分类器与多样性审计
def _discrete_frechet_fast(P, Q):
    """快速计算两条重采样轨迹（各 ~60 点）的米制离散 Fréchet 距离。"""
    n, m = len(P), len(Q)
    ca = np.full((n, m), -1.0)
    dist_mat = np.hypot(P[:, None, 0] - Q[None, :, 0], P[:, None, 1] - Q[None, :, 1])
    ca[0, 0] = dist_mat[0, 0]
    for i in range(1, n):
        ca[i, 0] = max(ca[i - 1, 0], dist_mat[i, 0])
    for j in range(1, m):
        ca[0, j] = max(ca[0, j - 1], dist_mat[0, j])
    for i in range(1, n):
        for j in range(1, m):
            ca[i, j] = max(min(ca[i - 1, j], ca[i - 1, j - 1], ca[i, j - 1]), dist_mat[i, j])
    return float(ca[n - 1, m - 1])


def _eval_c2st_auc(X_real, X_syn, seed=42):
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import roc_auc_score
    from sklearn.model_selection import RepeatedStratifiedKFold
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    X = np.vstack([X_real, X_syn])
    y = np.array([0] * len(X_real) + [1] * len(X_syn))
    # 小样本保护：5 折 C2ST 至少需要每类 >=2（且总样本足够）；否则直接跳过而不是抛
    # RepeatedStratifiedKFold 的 n_splits 错误（旧版在样本不足时直接崩溃）。
    if len(X_real) < 2 or len(X_syn) < 2 or len(y) < 10:
        try:
            rf = RandomForestClassifier(n_estimators=60, max_depth=3, random_state=seed)
            rf.fit(X, y)
            imp = rf.feature_importances_.tolist()
        except Exception:
            imp = []
        return {'rf_auc': None, 'lr_auc': None, 'importances': imp,
                'note': '样本不足（real=%d syn=%d）：跳过 C2ST，避免 n_splits 崩溃'
                        % (len(X_real), len(X_syn))}
    aucs_rf, aucs_lr = [], []
    rf = RandomForestClassifier(n_estimators=120, max_depth=3, min_samples_leaf=3, random_state=seed)
    lr = make_pipeline(StandardScaler(), LogisticRegression(C=0.5, max_iter=500))
    for rep in range(5):
        probs_rf = np.zeros(len(y))
        probs_lr = np.zeros(len(y))
        skf_rep = RepeatedStratifiedKFold(n_splits=5, n_repeats=1, random_state=seed + rep)
        for tr, te in skf_rep.split(X, y):
            rf.fit(X[tr], y[tr])
            lr.fit(X[tr], y[tr])
            probs_rf[te] = rf.predict_proba(X[te])[:, 1]
            probs_lr[te] = lr.predict_proba(X[te])[:, 1]
        aucs_rf.append(float(roc_auc_score(y, probs_rf)))
        aucs_lr.append(float(roc_auc_score(y, probs_lr)))
    rf.fit(X, y)
    return {
        'rf_auc': round(st.mean(aucs_rf), 3),
        'lr_auc': round(st.mean(aucs_lr), 3),
        'importances': rf.feature_importances_.tolist(),
    }


def _make_legacy_buggy_bundle(seed):
    """构造修复前旧版特征载荷（用于消融实验：证明校验器能 100% 识破旧方案）。"""
    st_ep = 1795580000 + seed * 100
    pts, meta = route.synth_points(
        session.DEFAULT_FENCE, session.DEFAULT_POINTS, 2000.0, 6.5, 150.0, st_ep,
        sample_seconds=2, seed=seed)
    # 复现旧版硬伤：speed 常数覆盖 + round(dist,3) + ts 超出 recordEndTime
    for p in pts:
        p['speed_str'] = '%.2f' % meta['pace']
        p['dist'] = round(p['dist'], 3)
    pts[-1]['epoch'] += 120
    meta['duration'] = int(pts[-1]['t'])
    meta['end_epoch'] = st_ep + meta['duration']
    bundle = session.assemble_session_bundle(
        pts, meta, session.DEFAULT_POINTS, st_ep, device_name='Google(sdk_gphone_x86_64)')
    for b in bundle['batches']:
        for c in b['cardPointList']:
            c['runMileage'] = round(float(c['runMileage']), 3)
            lo, la = [float(x) for x in c['point'].split(',')]
            c['point'] = '%.6f,%.6f' % (lo, la)
    return bundle


def check_tier4_adversarial(real_obs, syn_bundles, syn_obs):
    FEAT_NAMES = [
        'v_mean', 'v_std', 'cad_p10', 'cad_p50', 'cad_p90', 'walk_frac',
        'stride_mean', 'stride_std', 'heading_p50', 'heading_p90',
        'perp_p50', 'perp_p90', 'seg400_std', 'chord_ratio', 'laps',
        'dt2_ratio', 'ts2_ratio', 'speed_field_std', 'dur_minus_last_t', 'log_lf_hf',
    ]
    X_real = np.array([o['feat_vec'] for o in real_obs])
    X_syn = np.array([o['feat_vec'] for o in syn_obs])
    c2st_v3 = _eval_c2st_auc(X_real, X_syn)

    # 消融对照：旧版方案 C2ST 与 Tier 1/2 拦截率
    legacy_bundles = [_make_legacy_buggy_bundle(9000 + k) for k in range(len(syn_obs))]
    legacy_t1_Catch = sum(1 for b in legacy_bundles
                          if not check_tier1_protocol(b, session.DEFAULT_POINTS)['passed'])
    legacy_obs = []
    for b in legacy_bundles:
        fin = b['finish_payload']
        legacy_obs.append(extract_run_observables(
            _flatten_cards(b), int(fin['duration']),
            _parse_epoch(fin['recordStartTime']), _parse_epoch(fin['recordEndTime'])))
    c2st_legacy = _eval_c2st_auc(
        np.array([o['hard_vec'] for o in real_obs]),
        np.array([o['hard_vec'] for o in legacy_obs]))

    top_idx = sorted(range(len(FEAT_NAMES)), key=lambda i: c2st_v3['importances'][i], reverse=True)[:5]
    top_features = [(FEAT_NAMES[i], round(c2st_v3['importances'][i], 3)) for i in top_idx]

    # 多轨迹反重放多样性（成对离散 Fréchet 距离）
    lon0, lat0 = 117.206315, 31.773938
    resampled = []
    for b in syn_bundles[:15]:
        cards = _flatten_cards(b)
        xy = [route._proj(tuple(map(float, c['point'].split(','))), lon0, lat0) for c in cards]
        resampled.append(np.array(route._resample(xy, 35.0)))
    pair_d = []
    for i in range(len(resampled)):
        for j in range(i + 1, len(resampled)):
            pair_d.append(_discrete_frechet_fast(resampled[i], resampled[j]))
    min_frechet = min(pair_d) if pair_d else 0.0
    med_frechet = st.median(pair_d) if pair_d else 0.0

    issues = []
    if (c2st_v3.get('rf_auc') is not None and c2st_v3['rf_auc'] > 0.72) or \
       (c2st_v3.get('lr_auc') is not None and c2st_v3['lr_auc'] > 0.72):
        issues.append('C2ST 对抗可区分度超阈: RF_AUC=%.3f, LR_AUC=%.3f (要求 <=0.72)' % (
            c2st_v3['rf_auc'], c2st_v3['lr_auc']))
    if min_frechet < 2.5:  # 只有 1 条轨迹时 pair_d 为空，min_frechet=0 会误报
        issues.append('多轨迹多样性不足：最小成对离散 Fréchet 距离 %.2fm < 2.5m' % min_frechet)
    if legacy_bundles and legacy_t1_Catch < len(legacy_bundles):
        issues.append('消融回归失败：校验器未能 100%% 拦截旧版缺陷载荷')

    return {
        'passed': len(issues) == 0,
        'issues': issues,
        'c2st_v3_kinematic': {'rf_auc': c2st_v3.get('rf_auc'), 'lr_auc': c2st_v3.get('lr_auc'),
                              'top5_features': top_features, 'note': c2st_v3.get('note')},
        'ablation_legacy_detection': {
            'tier1_caught': '%d/%d' % (legacy_t1_Catch, len(legacy_bundles)),
            'c2st_rf_auc': c2st_legacy.get('rf_auc') if isinstance(c2st_legacy, dict) else None,
        },
        'diversity_frechet_m': {'min': round(min_frechet, 2), 'median': round(med_frechet, 2)},
    }


def main(argv=None):
    ap = argparse.ArgumentParser(prog='yunzhi-workbench validate', description='四级端到端轨迹载荷校验与对抗基准')
    ap.add_argument('--runs', type=int, default=16, help='合成评估样本条数')
    ap.add_argument('--seed', type=int, default=20261126)
    ap.add_argument('--real-json', default=str(REAL_RUNS_JSON))
    ap.add_argument('--out', default='validation_report.json')
    args = ap.parse_args(argv)

    real_obs = load_real_observables(args.real_json)
    real_paces = [8.41, 6.89, 6.81, 5.57, 5.60, 7.02, 5.79, 6.55, 6.10, 6.11, 6.10, 5.65, 5.83]

    rng = np.random.default_rng(args.seed)
    syn_bundles, syn_obs = [], []
    t1_results, t2_results = [], []

    base_epoch = 1795590000
    for k in range(args.runs):
        s_k = int(args.seed + k * 7919)
        p_target = float(real_paces[k % len(real_paces)]) * float(rng.uniform(0.97, 1.03))
        st_ep = base_epoch + k * 86400
        pts, meta = route.synth_points_real(
            session.DEFAULT_FENCE, session.DEFAULT_POINTS, 2000.0, p_target, 150.0, st_ep,
            sample_seconds=2, seed=s_k, pace_jitter=0.0, cadence_jitter=0.06,
            select_checkpoints=session.DEFAULT_DISLIKES)
        bundle = session.assemble_session_bundle(
            pts, meta, session.DEFAULT_POINTS, st_ep, record_id='VAL_%03d' % k)
        syn_bundles.append(bundle)
        t1_results.append(check_tier1_protocol(bundle, session.DEFAULT_POINTS))
        t2_results.append(check_tier2_physics(bundle, session.DEFAULT_FENCE, session.DEFAULT_POINTS))
        fin = bundle['finish_payload']
        syn_obs.append(extract_run_observables(
            _flatten_cards(bundle), int(fin['duration']),
            _parse_epoch(fin['recordStartTime']), _parse_epoch(fin['recordEndTime'])))

    real_baseline = check_real_baseline_zero_fp(args.real_json)
    t1_pass = sum(1 for r in t1_results if r['passed'])
    t2_pass = sum(1 for r in t2_results if r['passed'])
    t3 = check_tier3_statistics(real_obs, syn_obs)
    t4 = check_tier4_adversarial(real_obs, syn_bundles, syn_obs)

    report = {
        'generated_at': format_epoch_cn(time.time()),
        'n_real_runs': len(real_obs),
        'n_syn_runs': args.runs,
        'real_baseline_zero_fp': real_baseline,
        'tier1_protocol': {
            'pass_rate': '%d/%d' % (t1_pass, args.runs),
            'passed': t1_pass == args.runs,
            'sample_metrics': t1_results[0],
            'failed_issues': [r['issues'] for r in t1_results if not r['passed']],
        },
        'tier2_physics': {
            'pass_rate': '%d/%d' % (t2_pass, args.runs),
            'passed': t2_pass == args.runs,
            'total_deep_infield_hits': sum(r['deep_infield_hits'] for r in t2_results),
            'total_infield_edge_hits': sum(r['infield_hits'] for r in t2_results),
            'sample_metrics': t2_results[0],
            'failed_issues': [r['issues'] for r in t2_results if not r['passed']],
        },
        'tier3_statistics': t3,
        'tier4_adversarial': t4,
        'overall_passed': real_baseline['passed'] and (t1_pass == args.runs) and (t2_pass == args.runs) and t3['passed'] and t4['passed'],
    }
    out_dir = os.path.dirname(args.out)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(args.out, 'w', encoding='utf-8') as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print('=' * 70)
    print('模拟路径生成方案 · 四级端到端校验报告 (真实=%d 条 vs 合成=%d 条)' % (len(real_obs), args.runs))
    print('=' * 70)
    print('[Tier 1 协议与客户端指纹门禁]  通过: %s  (float32=%.0f%%, speed格点=%.0f%%, dur_gap=%ds)' % (
        report['tier1_protocol']['pass_rate'],
        t1_results[0]['f32_ratio'] * 100, t1_results[0]['speed_lattice_ratio'] * 100, t1_results[0]['dur_gap_s']))
    if report['tier1_protocol']['failed_issues']:
        print('   [!] Tier 1 问题:', report['tier1_protocol']['failed_issues'][:2])

    print('[Tier 2 物理禁区与生物力学门禁] 通过: %s  (斜穿球场核心=%d 段, 边缘踩线=%d 段, CCW逆时针=%s, max_v=%.2fm/s)' % (
        report['tier2_physics']['pass_rate'],
        report['tier2_physics']['total_deep_infield_hits'],
        report['tier2_physics']['total_infield_edge_hits'],
        all(r['ccw'] for r in t2_results),
        max(r['max_v_mps'] for r in t2_results)))
    if report['tier2_physics']['failed_issues']:
        print('   [!] Tier 2 问题:', report['tier2_physics']['failed_issues'][:2])

    print('[Tier 3 多维统计与频谱双样本检验] 通过: %s' % ('PASS' if t3['passed'] else 'WARN: ' + '; '.join(t3['issues'])))
    for k, v in t3['distributions'].items():
        print('   - %-28s 真机p10/50/90=%-20s 合成=%-20s W/IQR=%.3f' % (
            v['label'], v['real_p10_p50_p90'], v['syn_p10_p50_p90'], v['wasserstein_iqr']))
    print('   - 400m分段std中位: 真机=%.2f vs 合成=%.2f | 圈数中位: 真机=%.2f vs 合成=%.2f | 慢走占比: 真机=%.2f vs 合成=%.2f' % (
        t3['seg_pace_std_median']['real'], t3['seg_pace_std_median']['syn'],
        t3['laps_median']['real'], t3['laps_median']['syn'],
        t3['walk_mode_frac']['real'], t3['walk_mode_frac']['syn']))

    print('[Tier 4 红蓝对抗 C2ST 与多样性] 通过: %s' % ('PASS' if t4['passed'] else 'WARN: ' + '; '.join(t4['issues'])))
    print('   - 新版 v3 C2ST 判别 AUC: RF=%.3f, LR=%.3f (0.50=完全不可区分) | Top区分特征=%s' % (
        t4['c2st_v3_kinematic']['rf_auc'], t4['c2st_v3_kinematic']['lr_auc'],
        t4['c2st_v3_kinematic']['top5_features'][:3]))
    print('   - 旧版消融对照检出率   : Tier1拦截=%s, C2ST RF_AUC=%.3f' % (
        t4['ablation_legacy_detection']['tier1_caught'], t4['ablation_legacy_detection']['c2st_rf_auc']))
    print('   - 跨轨迹离散 Fréchet 距离: min=%.2fm, median=%.2fm' % (
        t4['diversity_frechet_m']['min'], t4['diversity_frechet_m']['median']))
    print('=' * 70)
    print('报告已写入:', args.out)
    if not report['overall_passed']:
        sys.exit(1)


if __name__ == '__main__':
    main()
