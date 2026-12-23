#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""云运动轨迹合成引擎（v3：物理流形 + 跑走切换生物力学 + GNSS 滤波 + 客户端单精度因果链）。

包含两套生成器：
  1. synth_points_real（默认）：
     - 场地几何：自动识别/拟合标准 400m 田径场流形（84.39m 直道 + 半圆弯道 + Clothoid 回旋线过渡，
       强制逆时针绕圈与足球场草坪内场禁入区），非标准场地自动回退至 C² 周期样条光顺闭环；
     - 生物力学：跑—走两态半马尔可夫切换（Run-Walk HSMM，复现真实跑态 ~165spm / 走态 ~113spm 双峰结构）
       + 弯道向心加速度减速耦合 + 锁相切弯（Apex cutting）+ 换道与低频主观漂移；
     - GNSS 与传感器链路：起跑搜星冷启动收敛 + 西看台空间相关多路径偏置 + α-β 卡尔曼平滑滤波；
     - 客户端正向因果序：观测点经 IEEE-754 float32 Haversine 逐步累加得到 runMileage，越过目标里程
       （2000.0f）触发客户端钳位；逐点 speed 按高德 0.01m/s 多普勒速度向下截断量化为两位小数配速；
     - 时间轴闭环：支持非均匀采样间隔（2s 占 97.5%、1s 占 2.0%）与可选真实中途暂停（冻结 runTime，
       同步顺延 ts 与 end_epoch），并复现真机 duration = last_runTime + 2s 的停表特征；
     - 动态打卡序列：实时记录首次进入打卡半径的时间顺序，供组装真实顺序的 manageList。
  2. synth_points（旧版 deform 平滑闭环）：保留用于对照实验与向后兼容。
"""
import bisect
import functools
import hashlib
import json
import math
import os
import random
import struct
import time

# 地球换算唯一来源：赤道半径 → 米/度；局部投影经纬同尺度（经度再乘 cos(lat)）。
# 旧版把 111320.0 / 110884.0 / 111422.8 三个互不相同的尺度混用，会让经度方向系统性偏 0.09%。
EARTH_R_EQUATOR_M = 6378137.0
M_PER_DEG = math.pi * EARTH_R_EQUATOR_M / 180.0     # 111319.49 m/deg
EARTH_M = M_PER_DEG                                  # 兼容旧名（此前是死变量）
WGS84_LAT_M = M_PER_DEG
WGS84_LON_M = M_PER_DEG
# 高德 SDK 单步弧长校准半径：比 WGS84 半径大 0.09%，用于让 chord_ratio 落在真机区间；
# 这是唯一的“非 WGS84”常数，单独命名避免与上面三个尺度混淆。
AMAP_EARTH_R = 6376800.0

DEFAULT_PROFILE = {
    'spacing_m': 5.5,
    'lane_sigma_m': 2.8,
    'lane_tau_m': 280.0,
    'max_lane_m': 5.0,
    'drift_sigma_m': 4.2,
    'drift_tau_m': 200.0,
    'jump_sigma_m': 14.0,
    'jump_rate_per_km': 1.2,
    'jump_decay': 0.90,
}

REAL_NONSTADIUM_PROFILE = {
    'spacing_m': 5.0,
    'lane_sigma_m': 0.85,
    'lane_tau_m': 160.0,
    'max_lane_m': 2.6,
    'drift_sigma_m': 1.15,
    'drift_tau_m': 140.0,
    'jump_sigma_m': 1.8,
    'jump_rate_per_km': 0.4,
    'jump_decay': 0.82,
}


# ---------------------------------------------------------------- 数值与客户端量化工具
def f32(val):
    """IEEE-754 单精度 float32 截断（复刻 Android Java float 累加尾数指纹）。"""
    return struct.unpack('<f', struct.pack('<f', float(val)))[0]


def amap_dist_f32(a, b):
    """复刻高德 AMapUtils.calculateLineDistance(LatLng, LatLng) -> float32 米。"""
    lon1, lat1 = math.radians(a[0]), math.radians(a[1])
    lon2, lat2 = math.radians(b[0]), math.radians(b[1])
    dlon = lon2 - lon1
    dlat = lat2 - lat1
    h = math.sin(dlat * 0.5) ** 2 + math.cos(lat1) * math.cos(lat2) * (math.sin(dlon * 0.5) ** 2)
    d = 2.0 * AMAP_EARTH_R * math.asin(min(1.0, math.sqrt(max(0.0, h))))
    return f32(d)


def speed_mps_to_pace_str(v_mps):
    """复刻客户端逐点 speed 字段量化：0.01 m/s 步长 + BigDecimal 两位小数向下截断。

    真机 4916 个点中 99.98% 严格落在该离散格点集合上。
    """
    v_hund = max(35, min(850, int(round(float(v_mps) * 100.0))))
    v_q = v_hund / 100.0
    pace_raw = 1000.0 / (60.0 * v_q)
    pace_trunc = math.floor(pace_raw * 100.0 + 1e-9) / 100.0
    return '%.2f' % pace_trunc, pace_trunc


def build_valid_speed_lattice(min_hund=30, max_hund=900):
    """返回客户端所有可能输出的合法两位小数 speed 数值集合（供校验器使用）。"""
    out = set()
    for k in range(min_hund, max_hund + 1):
        v_q = k / 100.0
        p = math.floor((1000.0 / (60.0 * v_q)) * 100.0 + 1e-9) / 100.0
        out.add(round(p, 2))
    return out


# ---------------------------------------------------------------- 基础平面几何
def _proj(p, lon0, lat0):
    return ((p[0] - lon0) * WGS84_LON_M * math.cos(math.radians(lat0)),
            (p[1] - lat0) * WGS84_LAT_M)


def _inv(x, y, lon0, lat0):
    return (lon0 + x / (WGS84_LON_M * math.cos(math.radians(lat0))),
            lat0 + y / WGS84_LAT_M)


def dist_m(a, b):
    """(lon,lat) 两点平面近似距离（米）。"""
    dlat = (b[1] - a[1]) * WGS84_LAT_M
    dlon = (b[0] - a[0]) * WGS84_LON_M * math.cos(math.radians((a[1] + b[1]) * 0.5))
    return math.hypot(dlat, dlon)


def _cum(xy):
    out = [0.0]
    for a, b in zip(xy, xy[1:]):
        out.append(out[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
    return out


def _point_at(xy, lengths, s):
    if s <= 0:
        return xy[0]
    if s >= lengths[-1]:
        return xy[-1]
    j = max(1, min(len(xy) - 1, bisect.bisect_left(lengths, s)))
    a, b = xy[j - 1], xy[j]
    den = lengths[j] - lengths[j - 1]
    f = 0.0 if den <= 1e-12 else (s - lengths[j - 1]) / den
    return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)


def _resample(xy, spacing):
    lengths = _cum(xy)
    total = lengths[-1]
    # 用 round 而不是 floor：floor 在 total 略小于 spacing*(n-1) 时会少 1 个点，
    # 导致调用方期望的 n 与实际输出长度偶发差 1。
    n = max(8, int(round(total / max(0.2, spacing))) + 1)
    return [_point_at(xy, lengths, total * i / (n - 1)) for i in range(n)]


def _chaikin(points, iterations=2):
    pts = list(points)
    for _ in range(iterations):
        out = []
        for i in range(len(pts)):
            a = pts[i]
            b = pts[(i + 1) % len(pts)]
            out.append((0.75 * a[0] + 0.25 * b[0], 0.75 * a[1] + 0.25 * b[1]))
            out.append((0.25 * a[0] + 0.75 * b[0], 0.25 * a[1] + 0.75 * b[1]))
        pts = out
    return pts


def _order_ring(points):
    cx = sum(p[0] for p in points) / len(points)
    cy = sum(p[1] for p in points) / len(points)
    return sorted(points, key=lambda p: math.atan2(p[1] - cy, p[0] - cx))


def build_base_loop(points, target_len_m, seed=0, smooth=2):
    """打卡点 -> 圆滑闭环 -> 重复到目标长度（旧版引擎使用）。"""
    ring = _order_ring(points)
    if seed:
        rng = random.Random(seed)
        k = rng.randrange(len(ring))
        ring = ring[k:] + ring[:k]
    loop = _chaikin(ring, iterations=smooth)
    loop.append(loop[0])
    one_len = sum(dist_m(a, b) for a, b in zip(loop, loop[1:]))
    if one_len <= 1:
        raise ValueError('打卡点环路长度异常')
    laps = max(1, int(math.ceil(target_len_m / one_len)))
    path = []
    for _ in range(laps):
        path.extend(loop[:-1])
    path.append(loop[0])
    return path


def _ou(rng, s_values, tau_m, sigma_m):
    if sigma_m <= 0:
        return [0.0] * len(s_values)
    x = 0.0
    out = []
    prev = s_values[0]
    for s in s_values:
        ds = max(0.0, s - prev)
        prev = s
        phi = math.exp(-ds / max(tau_m, 1e-6))
        x = phi * x + rng.gauss(0.0, sigma_m * math.sqrt(max(0.0, 1.0 - phi * phi)))
        out.append(x)
    return out


def _tangent_normal(xy, i):
    a, b = xy[max(0, i - 2)], xy[min(len(xy) - 1, i + 2)]
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = math.hypot(dx, dy)
    if n < 1e-9:
        return (1.0, 0.0), (0.0, 1.0)
    return (dx / n, dy / n), (-dy / n, dx / n)


# ---------------------------------------------------------------- 围栏 / 障碍 / 打卡判定
def point_in_polygon(p, ring):
    x, y = p
    inside = False
    n = len(ring)
    for i in range(n):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            if x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
                inside = not inside
    return inside


def _seg_dist_xy(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    if dx == 0 and dy == 0:
        return math.hypot(px - ax, py - ay), ax, ay
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    qx, qy = ax + t * dx, ay + t * dy
    return math.hypot(px - qx, py - qy), qx, qy


def _seg_dist(p, a, b):
    lat0 = p[1]
    kx = WGS84_LON_M * math.cos(math.radians(lat0))
    ax, ay = (a[0] - p[0]) * kx, (a[1] - p[1]) * WGS84_LAT_M
    bx, by = (b[0] - p[0]) * kx, (b[1] - p[1]) * WGS84_LAT_M
    d, _, _ = _seg_dist_xy(0.0, 0.0, ax, ay, bx, by)
    return d


def min_dist_to_point(p, route):
    if len(route) < 2:
        return dist_m(p, route[0])
    return min(_seg_dist(p, a, b) for a, b in zip(route, route[1:]))


def polygon_signed_distance_xy(px, py, ring_xy):
    """平面点到多边形边界的有符号距离（内部为正，外部为负）。"""
    n = len(ring_xy)
    best_d = 1e18
    for i in range(n):
        ax, ay = ring_xy[i]
        bx, by = ring_xy[(i + 1) % n]
        d, _, _ = _seg_dist_xy(px, py, ax, ay, bx, by)
        if d < best_d:
            best_d = d
    inside = point_in_polygon((px, py), ring_xy)
    return best_d if inside else -best_d


def project_inside_polygon_xy(px, py, ring_xy, margin_m=0.8):
    """若点距离多边形内壁不足 margin_m 或越界，沿最近边界内法线平滑推回内部。"""
    inside = point_in_polygon((px, py), ring_xy)
    n = len(ring_xy)
    best_d = 1e18
    best_q = (px, py)
    for i in range(n):
        ax, ay = ring_xy[i]
        bx, by = ring_xy[(i + 1) % n]
        d, qx, qy = _seg_dist_xy(px, py, ax, ay, bx, by)
        if d < best_d:
            best_d = d
            best_q = (qx, qy)
    if inside and best_d >= margin_m:
        return px, py
    qx, qy = best_q
    vx, vy = px - qx, py - qy
    vn = math.hypot(vx, vy)
    if vn < 1e-9:
        cx = sum(p[0] for p in ring_xy) / n
        cy = sum(p[1] for p in ring_xy) / n
        vx, vy = cx - qx, cy - qy
        vn = math.hypot(vx, vy) or 1.0
    if not inside:
        # 指向内部方向，逐步缩短步长以避免在凹角穿透对侧边界
        step_m = max(margin_m, 0.5)
        for _ in range(4):
            tx = qx - vx / vn * step_m
            ty = qy - vy / vn * step_m
            if point_in_polygon((tx, ty), ring_xy):
                return tx, ty
            step_m *= 0.5
        cx = sum(p[0] for p in ring_xy) / n
        cy = sum(p[1] for p in ring_xy) / n
        dx, dy = cx - qx, cy - qy
        dn = math.hypot(dx, dy) or 1.0
        for scale in (margin_m, margin_m * 0.5, 0.2):
            tx, ty = qx + dx / dn * scale, qy + dy / dn * scale
            if point_in_polygon((tx, ty), ring_xy):
                return tx, ty
        return qx, qy
    # 在内部但太贴边
    step_m = margin_m
    for _ in range(4):
        tx, ty = qx + vx / vn * step_m, qy + vy / vn * step_m
        if point_in_polygon((tx, ty), ring_xy):
            return tx, ty
        step_m *= 0.5
    return px, py


# ---------------------------------------------------------------- 标准 400m 田径场物理流形
class StadiumManifold:
    """标准 400m 田径场参数化流形（含 Clothoid 曲率平滑过渡 + 内场足球草坪禁区）。"""

    def __init__(self, lon0, lat0, cu, cw, theta_rad, straight_m=84.39, r_inner_m=36.50):
        self.lon0 = lon0
        self.lat0 = lat0
        self.cu = cu
        self.cw = cw
        self.theta = theta_rad  # 长轴相对正北的顺时针偏角（弧度，正北为 0）
        self.straight_m = straight_m
        self.half_s = straight_m * 0.5
        self.r_inner = r_inner_m
        self.r_infield = r_inner_m - 1.7  # 足球场草坪禁区外缘（严禁穿入）
        self._build_reference_loop(r_ref=r_inner_m + 0.30)  # 第 1 道实跑线基准

    def _uv_to_xy(self, u, w):
        # 局部坐标：u 向东偏转，w 沿跑道直道向北偏转
        c, s = math.cos(self.theta), math.sin(self.theta)
        x = (self.cu + u) * c + (self.cw + w) * s
        y = -(self.cu + u) * s + (self.cw + w) * c
        return x, y

    def xy_to_uv(self, x, y):
        c, s = math.cos(self.theta), math.sin(self.theta)
        u = x * c - y * s - self.cu
        w = x * s + y * c - self.cw
        return u, w

    def lonlat_to_uv(self, p):
        x, y = _proj(p, self.lon0, self.lat0)
        return self.xy_to_uv(x, y)

    def uv_to_lonlat(self, u, w):
        x, y = self._uv_to_xy(u, w)
        return _inv(x, y, self.lon0, self.lat0)

    def is_in_infield(self, p):
        """判断点是否落入跑道内侧足球场草坪边缘（r < r_inner - 1.7m）。"""
        u, w = self.lonlat_to_uv(p)
        if abs(w) <= self.half_s:
            return abs(u) < self.r_infield
        dw = abs(w) - self.half_s
        return math.hypot(u, dw) < self.r_infield

    def segment_hits_infield(self, a, b, steps=6):
        for k in range(steps + 1):
            f = k / steps
            p = (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)
            if self.is_in_infield(p):
                return True
        return False

    def is_in_deep_infield(self, p, margin_m=12.0):
        """判断点是否深穿足球场核心腹地（默认 r < r_inner - 12.0m = 24.5m，兼容真实边缘踩线）。"""
        r_core = max(8.0, self.r_inner - margin_m)
        u, w = self.lonlat_to_uv(p)
        if abs(w) <= self.half_s:
            return abs(u) < r_core
        dw = abs(w) - self.half_s
        return math.hypot(u, dw) < r_core

    def segment_hits_deep_infield(self, a, b, margin_m=12.0, steps=6):
        for k in range(steps + 1):
            f = k / steps
            p = (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)
            if self.is_in_deep_infield(p, margin_m=margin_m):
                return True
        return False

    def _raw_oval_uv(self, s, r):
        """逆时针（CCW）跑道中心线：东直道北上 -> 北半圆 -> 西直道南下 -> 南半圆。"""
        arc = math.pi * r
        perim = 2.0 * self.straight_m + 2.0 * arc
        s = s % perim
        if s < self.straight_m:
            return r, -self.half_s + s
        s -= self.straight_m
        if s < arc:
            ang = s / r  # 0 -> pi: (+r, +half_s) 逆时针到 (-r, +half_s)
            return r * math.cos(ang), self.half_s + r * math.sin(ang)
        s -= arc
        if s < self.straight_m:
            return -r, self.half_s - s
        s -= self.straight_m
        ang = s / r  # 0 -> pi: (-r, -half_s) 逆时针到 (+r, -half_s)
        return -r * math.cos(ang), -self.half_s - r * math.sin(ang)

    def _build_reference_loop(self, r_ref, n_pts=400):
        """采样并施加周期滑动核（等价于直弯交界处 ~7m Clothoid 回旋线平滑，保证 G² 连续）。"""
        perim0 = 2.0 * self.straight_m + 2.0 * math.pi * r_ref
        pts = [self._raw_oval_uv(perim0 * i / n_pts, r_ref) for i in range(n_pts)]
        # 3 次周期 [1,2,1]/4 平滑核（尺度 ~6.5m），消除直弯交界处曲率阶跃
        for _ in range(4):
            pts = [((pts[(i - 1) % n_pts][0] + 2.0 * pts[i][0] + pts[(i + 1) % n_pts][0]) * 0.25,
                    (pts[(i - 1) % n_pts][1] + 2.0 * pts[i][1] + pts[(i + 1) % n_pts][1]) * 0.25)
                   for i in range(n_pts)]
        self.ref_uv = pts + [pts[0]]
        self.ref_s = _cum(self.ref_uv)
        self.lap_len = self.ref_s[-1]
        # 计算逐点切向量、外法向量（指向外道）与离散曲率 κ(s)
        self.tangents = []
        self.out_normals = []
        self.curvatures = []
        for i in range(n_pts):
            p_prev = pts[(i - 1) % n_pts]
            p_cur = pts[i]
            p_next = pts[(i + 1) % n_pts]
            du, dw = p_next[0] - p_prev[0], p_next[1] - p_prev[1]
            dn = math.hypot(du, dw) or 1.0
            tu, tw = du / dn, dw / dn
            # CCW 绕行时，右手法向量 (tw, -tu) 指向跑道外侧（第 1 道 -> 第 8 道）
            nu, nw = tw, -tu
            h1 = math.atan2(p_cur[1] - p_prev[1], p_cur[0] - p_prev[0])
            h2 = math.atan2(p_next[1] - p_cur[1], p_next[0] - p_cur[0])
            dh = (h2 - h1 + math.pi) % (2.0 * math.pi) - math.pi
            ds = 0.5 * (math.hypot(p_cur[0] - p_prev[0], p_cur[1] - p_prev[1]) +
                        math.hypot(p_next[0] - p_cur[0], p_next[1] - p_cur[1]))
            self.tangents.append((tu, tw))
            self.out_normals.append((nu, nw))
            self.curvatures.append(abs(dh) / max(ds, 1e-4))

    def query(self, phase_s, outward_offset_m):
        """给定基准圈弧长位置 phase_s 与向外道偏移量（米），返回 (u, w, tu, tw, kappa)。"""
        n_pts = len(self.tangents)
        s_mod = phase_s % self.lap_len
        j = max(1, min(len(self.ref_s) - 1, bisect.bisect_left(self.ref_s, s_mod)))
        den = self.ref_s[j] - self.ref_s[j - 1]
        f = 0.0 if den <= 1e-12 else (s_mod - self.ref_s[j - 1]) / den
        i0 = (j - 1) % n_pts
        i1 = j % n_pts
        u0 = self.ref_uv[i0][0] * (1.0 - f) + self.ref_uv[i1][0] * f
        w0 = self.ref_uv[i0][1] * (1.0 - f) + self.ref_uv[i1][1] * f
        nu = self.out_normals[i0][0] * (1.0 - f) + self.out_normals[i1][0] * f
        nw = self.out_normals[i0][1] * (1.0 - f) + self.out_normals[i1][1] * f
        nn = math.hypot(nu, nw) or 1.0
        nu, nw = nu / nn, nw / nn
        tu, tw = -nw, nu
        kap = self.curvatures[i0] * (1.0 - f) + self.curvatures[i1] * f
        # 外道有效曲率随半径增大略减
        kap_eff = kap / max(0.7, 1.0 + kap * outward_offset_m)
        return u0 + nu * outward_offset_m, w0 + nw * outward_offset_m, tu, tw, kap_eff

    def project_lonlat(self, p):
        """将任意经纬度点投影至 400m 跑道基准环，返回 (s_proj_m, outward_offset_m, u, w)。"""
        su, sw = self.lonlat_to_uv(p)
        best_d2 = 1e18
        best_s = 0.0
        for i in range(len(self.ref_uv) - 1):
            ax, ay = self.ref_uv[i]
            bx, by = self.ref_uv[i + 1]
            dx, dy = bx - ax, by - ay
            if dx == 0.0 and dy == 0.0:
                t = 0.0
                qx, qy = ax, ay
            else:
                t = max(0.0, min(1.0, ((su - ax) * dx + (sw - ay) * dy) / (dx * dx + dy * dy)))
                qx, qy = ax + t * dx, ay + t * dy
            d2 = (su - qx) ** 2 + (sw - qy) ** 2
            if d2 < best_d2:
                best_d2 = d2
                best_s = self.ref_s[i] + t * (self.ref_s[i + 1] - self.ref_s[i])
        s_proj = best_s % self.lap_len
        u_ref, w_ref, tu, tw, _ = self.query(s_proj, 0.0)
        nu, nw = tw, -tu
        out_off = (su - u_ref) * nu + (sw - w_ref) * nw
        return s_proj, out_off, su, sw


def parse_lonlat_point(val):
    """解析 'lon,lat' 字符串或 [lon, lat] 序列为 (lon, lat) 元组；无效/空值返回 None。"""
    if val is None or val == '' or val == 'auto':
        return None
    if isinstance(val, str):
        parts = [x.strip() for x in val.split(',') if x.strip()]
        if len(parts) >= 2:
            return (float(parts[0]), float(parts[1]))
        return None
    if isinstance(val, (list, tuple)) and len(val) >= 2:
        return (float(val[0]), float(val[1]))
    return None


def parse_lonlat_list(val):
    """解析多个经纬度坐标：支持 'lon,lat;lon,lat' 字符串或 [[lon, lat], ...] 列表。"""
    if not val:
        return []
    if isinstance(val, str):
        out = []
        for seg in val.replace('|', ';').split(';'):
            pt = parse_lonlat_point(seg.strip())
            if pt is not None:
                out.append(pt)
        return out
    if isinstance(val, (list, tuple)):
        if len(val) == 2 and all(isinstance(x, (int, float)) for x in val):
            return [(float(val[0]), float(val[1]))]
        out = []
        for item in val:
            pt = parse_lonlat_point(item)
            if pt is not None:
                out.append(pt)
        return out
    return []


def reanchor_session_time(pts, meta, target_start_epoch=None, target_end_epoch=None):
    """无损重锚定整段轨迹时间戳（保持各点 dt_ts 间隔、预热偏移与暂停顺延秒数严格不变）。"""
    if not pts:
        return int(target_start_epoch or time.time())
    orig_start = int(meta.get('start_epoch', int(pts[0]['epoch']) - int(round(pts[0]['t']))))
    orig_end = int(meta.get('end_epoch', int(pts[-1]['epoch']) + 4))
    if target_end_epoch is not None:
        delta = int(target_end_epoch) - orig_end
    elif target_start_epoch is not None:
        delta = int(target_start_epoch) - orig_start
    else:
        return orig_start
    if delta != 0:
        for p in pts:
            p['epoch'] = int(p['epoch']) + delta
        meta['start_epoch'] = orig_start + delta
        meta['end_epoch'] = orig_end + delta
    else:
        meta['start_epoch'] = orig_start
        meta['end_epoch'] = orig_end
    return int(meta['start_epoch'])


_STADIUM_TEMPLATE = None


def _get_stadium_template_ring():
    global _STADIUM_TEMPLATE
    if _STADIUM_TEMPLATE is None:
        ref = StadiumManifold(0.0, 0.0, 0.0, 0.0, 0.0)
        uv = [ref.query(ref.lap_len * k / 48.0, 2.2)[:2] for k in range(48)]
        _STADIUM_TEMPLATE = uv
    return _STADIUM_TEMPLATE


@functools.lru_cache(maxsize=32)
def _fit_stadium_manifold_cached(bounds_key, cps_key, card_range_r):
    bounds = list(bounds_key)
    checkpoints = list(cps_key)
    card_range_m = float(card_range_r)
    if len(bounds) < 4 or len(checkpoints) < 3:
        return None
    lon0 = sum(p[0] for p in bounds) / len(bounds)
    lat0 = sum(p[1] for p in bounds) / len(bounds)
    bxy = [_proj(p, lon0, lat0) for p in bounds]
    cxy = [_proj(p, lon0, lat0) for p in checkpoints]

    # PCA 估计围栏主轴方向，并将 theta0 规范到 (-pi/2, pi/2] 消除 180° 符号歧义
    mx = sum(p[0] for p in bxy) / len(bxy)
    my = sum(p[1] for p in bxy) / len(bxy)
    cxx = sum((p[0] - mx) ** 2 for p in bxy) / len(bxy)
    cyy = sum((p[1] - my) ** 2 for p in bxy) / len(bxy)
    cxy_cov = sum((p[0] - mx) * (p[1] - my) for p in bxy) / len(bxy)
    ang_x = 0.5 * math.atan2(2.0 * cxy_cov, cxx - cyy)
    var1 = cxx * math.cos(ang_x) ** 2 + 2 * cxy_cov * math.cos(ang_x) * math.sin(ang_x) + cyy * math.sin(ang_x) ** 2
    var2 = cxx + cyy - var1
    major_ang = ang_x if var1 >= var2 else (ang_x + math.pi * 0.5)
    theta0 = math.pi * 0.5 - major_ang
    while theta0 > math.pi * 0.5:
        theta0 -= math.pi
    while theta0 <= -math.pi * 0.5:
        theta0 += math.pi

    c0, s0 = math.cos(theta0), math.sin(theta0)
    us = [p[0] * c0 - p[1] * s0 for p in bxy]
    ws = [p[0] * s0 + p[1] * c0 for p in bxy]
    width_m = max(us) - min(us)
    height_m = max(ws) - min(ws)
    if not (78.0 <= width_m <= 145.0 and 160.0 <= height_m <= 245.0):
        return None

    box_u = 0.5 * (max(us) + min(us))
    box_w = 0.5 * (max(ws) + min(ws))
    cp_u = sum(p[0] * c0 - p[1] * s0 for p in cxy) / len(cxy)
    cp_w = sum(p[0] * s0 + p[1] * c0 for p in cxy) / len(cxy)

    anchor_u, anchor_w = box_u, box_w
    cp_anchor = False
    if len(cxy) >= 4 and math.hypot(cp_u - box_u, cp_w - box_w) <= 25.0:
        anchor_u, anchor_w = cp_u, cp_w
        cp_anchor = True

    tmpl_uv = _get_stadium_template_ring()

    def _search(center_u, center_w, du_step, dw_step, prefer_anchor):
        nonlocal best
        for dth_deg in (-1.0, 0.0, 1.0):
            th = theta0 + math.radians(dth_deg)
            cth, sth = math.cos(th), math.sin(th)
            for du in du_step:
                cu = center_u + du
                for dw in dw_step:
                    cw = center_w + dw
                    sxy = [
                        ((cu + u) * cth + (cw + w) * sth, -(cu + u) * sth + (cw + w) * cth)
                        for u, w in tmpl_uv
                    ]
                    if any(not point_in_polygon(pt_xy, bxy) for pt_xy in sxy):
                        continue
                    sxy_closed = sxy + [sxy[0]]
                    clo = round(min(polygon_signed_distance_xy(px, py, bxy) for px, py in sxy), 2)
                    if clo < 1.0:
                        continue
                    d_cp = [
                        min(_seg_dist_xy(cx_p, cy_p, a[0], a[1], b[0], b[1])[0]
                            for a, b in zip(sxy_closed, sxy_closed[1:]))
                        for cx_p, cy_p in cxy
                    ]
                    if max(d_cp) > card_range_m - 2.2:
                        continue
                    if prefer_anchor:
                        score = (-round(math.hypot(du, dw), 2), clo, -max(d_cp))
                    else:
                        score = (clo, -abs(du) - 0.5 * abs(dw), -max(d_cp))
                    if best is None or score > best[0]:
                        best = (score, (cu, cw, th))

    best = None
    if cp_anchor:
        _search(anchor_u, anchor_w,
                (-3.0, -2.0, -1.0, 0.0, 1.0, 2.0, 3.0),
                (-4.0, -2.0, 0.0, 2.0, 4.0), prefer_anchor=True)
    if best is None:
        _search(box_u, box_w,
                (-4.5, -3.0, -1.5, 0.0, 1.5, 3.0),
                (-6.0, -3.0, 0.0, 3.0, 6.0), prefer_anchor=False)
    if not best:
        return None
    cu, cw, th = best[1]
    return StadiumManifold(lon0, lat0, cu, cw, th)


def fit_stadium_manifold(bounds, checkpoints, card_range_m=20.0):
    """若围栏与打卡点符合标准 400m 田径场尺度，自动拟合跑道中心与朝向；否则返回 None。"""
    if len(bounds) < 4 or len(checkpoints) < 3:
        return None
    b_key = tuple((round(float(p[0]), 6), round(float(p[1]), 6)) for p in bounds)
    c_key = tuple((round(float(p[0]), 6), round(float(p[1]), 6)) for p in checkpoints)
    return _fit_stadium_manifold_cached(b_key, c_key, round(float(card_range_m), 2))


# ---------------------------------------------------------------- 旧版形变（保留向后兼容）
def _checkpoint_weights(route, points, core_m=12.0, soft_m=25.0):
    out = []
    for p in route:
        near = min(dist_m(p, cp) for cp in points)
        if near <= core_m:
            out.append(0.25)
        elif near <= soft_m:
            out.append(0.25 + 0.75 * (near - core_m) / (soft_m - core_m))
        else:
            out.append(1.0)
    return out


def deform(route, seed=31337, profile=None, checkpoints=None):
    """沿基础轨迹做二维形变，返回 (lon,lat) 列表。"""
    cfg = dict(DEFAULT_PROFILE)
    if profile:
        cfg.update(profile)
    lon0, lat0 = route[0]
    xy = _resample([_proj(p, lon0, lat0) for p in route], cfg['spacing_m'])
    ss = _cum(xy)
    rng = random.Random(int(seed) ^ 0x8FFF)
    lane = _ou(rng, ss, cfg['lane_tau_m'], cfg['lane_sigma_m'])
    dx = _ou(rng, ss, cfg['drift_tau_m'], cfg['drift_sigma_m'])
    dy = _ou(rng, ss, cfg['drift_tau_m'], cfg['drift_sigma_m'])
    jump_p = max(0.0, cfg['jump_rate_per_km']) / 1000.0
    jx = jy = 0.0
    comp = []
    prev_s = ss[0]
    for i, s in enumerate(ss):
        _, nrm = _tangent_normal(xy, i)
        lane_i = max(-cfg['max_lane_m'], min(cfg['max_lane_m'], lane[i]))
        ds = max(0.0, s - prev_s)
        prev_s = s
        if cfg['jump_sigma_m'] > 0 and rng.random() < 1.0 - math.exp(-jump_p * ds):
            ang = rng.uniform(0, 2 * math.pi)
            mag = abs(rng.gauss(0, cfg['jump_sigma_m']))
            jx += mag * math.cos(ang)
            jy += mag * math.sin(ang)
        jx *= cfg['jump_decay']
        jy *= cfg['jump_decay']
        comp.append((nrm[0] * lane_i + dx[i] + jx, nrm[1] * lane_i + dy[i] + jy))
    lonlat = [_inv(x, y, lon0, lat0) for x, y in xy]
    weights = _checkpoint_weights(lonlat, checkpoints) if checkpoints else None
    out = []
    for i, ((x, y), (u, v)) in enumerate(zip(xy, comp)):
        w = weights[i] if weights else 1.0
        out.append(_inv(x + u * w, y + v * w, lon0, lat0))
    return out


def deform_constrained(route, bounds, checkpoints, seed=31337, profile=None,
                       card_range_m=20.0, tries=10, shrink=0.7):
    scale = 1.0
    best = None
    base_prof = dict(DEFAULT_PROFILE)
    if profile:
        base_prof.update(profile)
    for attempt in range(tries):
        prof = dict(base_prof)
        for k in ('lane_sigma_m', 'drift_sigma_m', 'jump_sigma_m', 'max_lane_m'):
            prof[k] = base_prof[k] * scale
        pts = deform(route, seed=seed + attempt * 1000003, profile=prof, checkpoints=checkpoints)
        outside = sum(0 if point_in_polygon(p, bounds) else 1 for p in pts)
        dmin = [min_dist_to_point(cp, pts) for cp in checkpoints]
        score = (outside, round(max(dmin), 1))
        if best is None or score < best[0]:
            best = (score, pts)
        if outside == 0 and max(dmin) <= card_range_m:
            return pts, {'outside': 0, 'card_min_dist_m': [round(x, 1) for x in dmin],
                         'attempt': attempt, 'scale': round(scale, 3)}
        scale *= shrink
    raise ValueError('轨迹形变未满足围栏/打卡约束: outside=%d, 打卡点最大最近距离=%.1fm' % best[0])


def _cut_route(route, length_m, start_s):
    lon0, lat0 = route[0]
    xy = [_proj(p, lon0, lat0) for p in route]
    lengths = _cum(xy)
    total = lengths[-1]
    if length_m >= total:
        return route
    start_s = max(0.0, min(start_s, total - length_m))
    n = max(2, int(length_m / 2.0) + 1)
    out = []
    for i in range(n):
        s_ = start_s + length_m * i / (n - 1)
        x, y = _point_at(xy, lengths, s_)
        out.append(_inv(x, y, lon0, lat0))
    return out


def _compute_checkpoint_hit_order(lonlat_pts, checkpoints, card_range_m):
    """按轨迹点/线段首次进入各打卡点半径的先后顺序返回索引列表（未命中点补在末尾）。"""
    hits = []
    for idx, cp in enumerate(checkpoints):
        hit_t = None
        for i in range(len(lonlat_pts)):
            if dist_m(cp, lonlat_pts[i]) <= card_range_m:
                hit_t = float(i)
                break
            if i > 0 and _seg_dist(cp, lonlat_pts[i - 1], lonlat_pts[i]) <= card_range_m:
                hit_t = i - 0.5
                break
        hits.append((hit_t if hit_t is not None else 1e9 + idx, idx))
    hits.sort(key=lambda x: x[0])
    return [idx for _, idx in hits]


def synth_points(bounds, checkpoints, min_distance_m, pace, cadence, start_epoch,
                 sample_seconds=1, seed=None, profile=None, card_range_m=20.0,
                 pace_jitter=0.0, cadence_jitter=0.0, length_jitter=0.0,
                 start_point=None, max_tries=12):
    """旧版平滑形变生成器（保留对照）。"""
    seed = seed if seed is not None else random.randrange(1 << 30)
    rng = random.Random(seed)
    req_start_ll = parse_lonlat_point(start_point)
    pace = pace * (1.0 + rng.uniform(-pace_jitter, pace_jitter)) if pace_jitter else pace
    cadence = cadence * (1.0 + rng.uniform(-cadence_jitter, cadence_jitter)) if cadence_jitter else cadence
    speed = 1000.0 / (pace * 60.0)
    L_target = max(min_distance_m * 1.02 * (1.0 + (rng.uniform(0, length_jitter) if length_jitter else 0.0)),
                   min_distance_m * 1.02)

    last_err = None
    for _ in range(max_tries):
        route = build_base_loop(checkpoints, min_distance_m * 1.06, seed=rng.randrange(1 << 30))
        try:
            geo_pts, _ = deform_constrained(route, bounds, checkpoints,
                                            seed=rng.randrange(1 << 30), profile=profile,
                                            card_range_m=card_range_m)
        except ValueError as e:
            last_err = str(e)
            continue
        geo = sum(dist_m(a, b) for a, b in zip(geo_pts, geo_pts[1:]))
        if geo < L_target + 5:
            continue
        for _ in range(8):
            if req_start_ll is not None:
                lon_r, lat_r = geo_pts[0]
                xy_g = [_proj(p, lon_r, lat_r) for p in geo_pts]
                s_g = _cum(xy_g)
                best_i = min(
                    range(len(geo_pts)),
                    key=lambda idx: dist_m(req_start_ll, geo_pts[idx]) if s_g[idx] <= geo - L_target - 1 else 1e18,
                )
                start_s = s_g[best_i]
            else:
                start_s = rng.uniform(0, max(0.0, geo - L_target - 1))
            sub = _cut_route(geo_pts, L_target, start_s)
            outside = sum(0 if point_in_polygon(p, bounds) else 1 for p in sub)
            dmin = [min_dist_to_point(cp, sub) for cp in checkpoints]
            if outside == 0 and max(dmin) <= card_range_m:
                break
        else:
            last_err = '截取后不满足围栏/打卡约束'
            continue

        L = sum(dist_m(a, b) for a, b in zip(sub, sub[1:]))
        n = max(10, int(round(L / (speed * sample_seconds))) + 1)
        lon0, lat0 = sub[0]
        xy = _resample([_proj(p, lon0, lat0) for p in sub], L / (n - 1))
        out = []
        speed_str, pace_q = speed_mps_to_pace_str(speed)
        for i, (x, y) in enumerate(xy):
            lon, lat = _inv(x, y, lon0, lat0)
            t = i * sample_seconds
            out.append({
                'lat': lat, 'lng': lon, 'dist': f32(i * (L / (n - 1))),
                't': t, 'epoch': int(start_epoch + t),
                'step': int(round(t * cadence / 60.0)),
                'pace': pace_q, 'speed_str': speed_str, 'cadence': round(cadence, 1),
                'fence': 'Y' if point_in_polygon((lon, lat), bounds) else 'N',
            })
        duration = (n - 1) * sample_seconds + 2
        lonlat = [(p['lng'], p['lat']) for p in out]
        geo_actual = sum(dist_m(a, b) for a, b in zip(lonlat, lonlat[1:]))
        hit_order = _compute_checkpoint_hit_order(lonlat, checkpoints, card_range_m)
        return out, {
            'distance_m': round(geo_actual, 1),
            'pace': round((duration / 60.0) / (geo_actual / 1000.0), 2),
            'cadence': round(cadence, 1),
            'duration': duration,
            'start_epoch': int(start_epoch),
            'end_epoch': int(out[-1]['epoch'] + 4),
            'n': n,
            'card_min_dist_m': [round(x, 1) for x in dmin],
            'manage_order': hit_order,
            'outside': 0,
            'start_point_info': {
                'mode': 'custom' if req_start_ll is not None else 'auto',
                'requested': [round(req_start_ll[0], 6), round(req_start_ll[1], 6)] if req_start_ll else None,
                'actual': [round(out[0]['lng'], 6), round(out[0]['lat'], 6)],
                'adjusted_reason': None,
            },
            'seed': seed,
        }
    raise ValueError('无法生成满足围栏/打卡/里程约束的轨迹: %s' % last_err)


# ---------------------------------------------------------------- v3 真实物理与生理合成器
def _build_g2_nonstadium_loop(bounds, checkpoints, card_range_m, seed, ordered=False, via_points=None):
    """非标准田径场任务的 C² 平滑参考环：经过所有打卡点（支持 T4 顺序及途经点）且严格留有围栏安全边距。"""
    lon0 = sum(p[0] for p in bounds) / len(bounds)
    lat0 = sum(p[1] for p in bounds) / len(bounds)
    bxy = [_proj(p, lon0, lat0) for p in bounds]
    ring = list(checkpoints) if ordered else _order_ring(checkpoints)
    if via_points:
        ring = list(ring)
        for vp in via_points:
            vpt = (float(vp[0]), float(vp[1]))
            best_i = min(range(len(ring)), key=lambda idx: dist_m(ring[idx], vpt))
            ring.insert(best_i + 1, vpt)
    xy = [_proj(p, lon0, lat0) for p in ring]
    # 细分 + 多次周期平滑构造 G² 低曲率环，同时拉向打卡圆盘并投影到围栏内部
    pts = _chaikin(xy, iterations=4)
    n = len(pts)
    for _ in range(6):
        pts = [((pts[(i - 1) % n][0] + 2.0 * pts[i][0] + pts[(i + 1) % n][0]) * 0.25,
                (pts[(i - 1) % n][1] + 2.0 * pts[i][1] + pts[(i + 1) % n][1]) * 0.25)
               for i in range(n)]
    cxy = [_proj(cp, lon0, lat0) for cp in checkpoints]
    for cp in cxy:
        dists = [math.hypot(p[0] - cp[0], p[1] - cp[1]) for p in pts]
        i0 = min(range(n), key=lambda j: dists[j])
        if dists[i0] > card_range_m * 0.45:
            need = dists[i0] - card_range_m * 0.30
            win = max(4, n // 10)
            for off in range(-win, win + 1):
                k = (i0 + off) % n
                w = (1.0 - abs(off) / (win + 1.0)) ** 2
                dx, dy = cp[0] - pts[k][0], cp[1] - pts[k][1]
                dk = math.hypot(dx, dy) or 1.0
                f = min(1.0, need * w / dk)
                pts[k] = (pts[k][0] + dx * f, pts[k][1] + dy * f)
    pts = [project_inside_polygon_xy(p[0], p[1], bxy, margin_m=2.2) for p in pts]
    pts = _resample(pts + [pts[0]], 1.5)
    return lon0, lat0, bxy, pts


def _sample_ms_clock_steps(rng, count, base_dt=2):
    """模拟 GNSS 2000ms PPS 定位上报间隔（墙钟 Δts 主导为 2s，偶发回调抖动）。"""
    if base_dt != 2:
        return [base_dt * 1000] * count
    out_ms = []
    carry = 0.0
    glitch_prob = 0.006 if rng.random() < 0.25 else 0.0
    for _ in range(count):
        u = rng.random()
        if glitch_prob > 0.0 and u < glitch_prob:
            step = rng.choice([1000.0, 3000.0, 4000.0]) + rng.gauss(0.0, 12.0)
        else:
            step = 2000.0 - 0.65 * carry + rng.gauss(0.0, 5.5)
            carry = carry + step - 2000.0
        out_ms.append(max(900.0, step))
    return out_ms


def _build_hsmm_gait_plan(rng, target_m, P0, cadence_hint, cadence_jitter):
    """构造「跑—走两态半马尔可夫模型（Run-Walk HSMM）」参数与区间计划。

    返回 dict：v_run, v_walk, cad_run_base, cad_walk_base, walk_windows [(s_start, s_end), ...]
    """
    v_target = 1000.0 / (P0 * 60.0)
    # 贴合 13 条真机实测规律：约 90% 样本包含跑走交替或恢复慢走段，仅 ~10% 全程纯跑
    pure_run = (P0 <= 5.95 and rng.random() < 0.14) or (P0 <= 6.25 and rng.random() < 0.10)
    if pure_run:
        v_run = max(2.55, min(3.78, v_target * rng.uniform(0.99, 1.02)))
        v_walk = rng.uniform(1.42, 1.64)
        walk_windows = []
    else:
        if P0 < 6.0:
            mult = rng.uniform(1.07, 1.18)
            v_run = max(min(3.60, v_target * mult), min(3.35, v_target + 0.20))
        elif P0 < 6.5:
            mult = rng.uniform(1.11, 1.24)
            v_run = max(min(3.62, v_target * mult), min(3.38, v_target + 0.26))
        else:
            mult = rng.uniform(1.20, 1.36)
            v_run = max(min(3.60, v_target * mult), min(3.36, v_target + 0.32))
        v_walk = rng.uniform(1.40, 1.62)
        denom = (1.0 / v_walk) - (1.0 / v_run)
        walk_dist_frac = ((1.0 / v_target) - (1.0 / v_run)) / max(denom, 1e-6)
        walk_dist_frac = max(0.03, min(0.58, walk_dist_frac))
        walk_m = target_m * walk_dist_frac
        if walk_m < 85.0:
            n_bouts = 1
        elif walk_m < 230.0 or P0 >= 6.7:
            n_bouts = 2 if rng.random() < 0.70 else 3
        else:
            n_bouts = 3 if rng.random() < 0.58 else 2
        walk_windows = []
        if n_bouts == 1:
            s0 = target_m * rng.uniform(0.28, max(0.32, 0.90 - walk_dist_frac))
            walk_windows.append((s0, min(target_m - 16.0, s0 + walk_m)))
        elif n_bouts == 2:
            r1 = rng.uniform(0.38, 0.62)
            w1, w2 = walk_m * r1, walk_m * (1.0 - r1)
            s1 = target_m * rng.uniform(0.20, 0.42)
            s2 = max(s1 + w1 + 160.0, target_m * rng.uniform(0.60, max(0.64, 0.93 - w2 / target_m)))
            walk_windows.append((s1, min(target_m * 0.62, s1 + w1)))
            walk_windows.append((s2, min(target_m - 14.0, s2 + w2)))
        else:
            r1, r2 = rng.uniform(0.26, 0.38), rng.uniform(0.28, 0.38)
            w1, w2, w3 = walk_m * r1, walk_m * r2, walk_m * (1.0 - r1 - r2)
            s1 = target_m * rng.uniform(0.16, 0.28)
            s2 = max(s1 + w1 + 120.0, target_m * rng.uniform(0.45, 0.56))
            s3 = max(s2 + w2 + 120.0, target_m * rng.uniform(0.74, max(0.78, 0.94 - w3 / target_m)))
            walk_windows.append((s1, min(target_m * 0.42, s1 + w1)))
            walk_windows.append((s2, min(target_m * 0.72, s2 + w2)))
            walk_windows.append((s3, min(target_m - 12.0, s3 + w3)))

    cad_scale = (cadence_jitter / 0.06) if cadence_jitter else 1.0
    cad_delta = max(-22.0, min(25.0, float(cadence_hint) - 150.0))
    # 真机实测默认跑态步频锁定在 ~169 spm 附近，同时允许 cadence_hint 与优化器调控目标步频
    cad_run_base = max(142.0, min(195.0, 169.6 + cad_delta + 4.5 * (v_run - 3.25) + rng.gauss(0.0, 4.8 * max(0.4, cad_scale))))
    cad_walk_base = max(96.0, min(132.0, 112.5 + 0.35 * cad_delta + 11.0 * (v_walk - 1.50) + rng.gauss(0.0, 4.5 * max(0.4, cad_scale))))
    if cadence_jitter == 0 and not walk_windows and 130 <= cadence_hint <= 195:
        cad_run_base = float(cadence_hint)
    return {
        'v_run': v_run,
        'v_walk': v_walk,
        'cad_run_base': cad_run_base,
        'cad_walk_base': cad_walk_base,
        'walk_windows': walk_windows,
    }


def _gait_blend_at_dist(s_m, walk_windows, ramp_m=16.0):
    """返回跑态权重 blend ∈ [0, 1]（1=纯跑，0=纯走，对称余弦 C¹ 平滑过渡）。"""
    blend = 1.0
    for a, b in walk_windows:
        if b <= a:
            continue
        hr = min(0.5 * ramp_m, 0.49 * (b - a))
        if hr <= 1e-6:
            if a <= s_m <= b:
                return 0.0
            continue
        if s_m <= a - hr or s_m >= b + hr:
            continue
        if a + hr <= s_m <= b - hr:
            return 0.0
        if s_m < a + hr:
            u = (s_m - (a - hr)) / (2.0 * hr)
            w = 0.5 * (1.0 + math.cos(math.pi * u))
        else:
            u = (s_m - (b - hr)) / (2.0 * hr)
            w = 0.5 * (1.0 - math.cos(math.pi * u))
        blend = min(blend, w)
    return max(0.0, min(1.0, blend))


DEVICE_PROFILES = {
    'honor_kirin': {
        'gps_sigma_m': 0.72,
        'gps_tau_m': 17.0,
        'white_sigma_m': 0.065,
        'alpha_kf': 0.50,
        'beta_kf': 0.19,
        'ui_rate_range': (0.985, 0.995),
    },
    'xiaomi_snapdragon': {
        'gps_sigma_m': 0.58,
        'gps_tau_m': 15.0,
        'white_sigma_m': 0.055,
        'alpha_kf': 0.54,
        'beta_kf': 0.21,
        'ui_rate_range': (0.988, 0.997),
    },
    'huawei_harmony': {
        'gps_sigma_m': 0.66,
        'gps_tau_m': 20.0,
        'white_sigma_m': 0.058,
        'alpha_kf': 0.46,
        'beta_kf': 0.17,
        'ui_rate_range': (0.986, 0.995),
    },
    'bbk_dimensity': {
        'gps_sigma_m': 0.80,
        'gps_tau_m': 18.5,
        'white_sigma_m': 0.075,
        'alpha_kf': 0.52,
        'beta_kf': 0.20,
        'ui_rate_range': (0.983, 0.994),
    },
}


def synth_points_real(bounds, checkpoints, min_distance_m, pace, cadence, start_epoch,
                      sample_seconds=2, seed=None, profile=None, card_range_m=20.0,
                      pace_jitter=0.10, cadence_jitter=0.06, length_jitter=0.0,
                      gps_sigma_m=0.62, gps_tau_m=17.0, warmup_pct=0.06, finish_pct=0.05,
                      pause_prob=0.42, select_checkpoints=None, osm_env=None,
                      ordered_checkpoints=False, strict_no_grass=False,
                      device_profile=None, start_point=None,
                      wander=0.65, lane_mode='balanced', cp_eccentricity=0.55,
                      via_points=None, end_point=None, exit_tail_m=None,
                      max_tries=10):
    """v4 真实物理流形 / OSM 避障规划 / 跑走切换 / 宽道漫游与可调途经终点轨迹合成引擎。"""
    seed = seed if seed is not None else random.randrange(1 << 30)
    rng = random.Random(seed)
    req_start_ll = parse_lonlat_point(start_point)
    req_end_ll = parse_lonlat_point(end_point)
    via_pts = parse_lonlat_list(via_points)
    wander_val = max(0.0, min(1.2, float(wander if wander is not None else 0.65)))
    lane_mode_eff = str(lane_mode or 'balanced').strip().lower()
    if lane_mode_eff not in ('balanced', 'inner', 'outer', 'wide'):
        lane_mode_eff = 'balanced'
    ecc_val = max(0.0, min(0.85, float(cp_eccentricity if cp_eccentricity is not None else 0.55)))
    dev_cfg = DEVICE_PROFILES.get(device_profile) if device_profile else None
    if dev_cfg is not None:
        gps_sigma_m = dev_cfg['gps_sigma_m']
        gps_tau_m = dev_cfg['gps_tau_m']
        white_sigma_m = dev_cfg['white_sigma_m']
        alpha_kf_val = dev_cfg['alpha_kf']
        beta_kf_val = dev_cfg['beta_kf']
        ui_rate_lo, ui_rate_hi = dev_cfg['ui_rate_range']
    else:
        white_sigma_m = 0.056
        alpha_kf_val = 0.48
        beta_kf_val = 0.18
        ui_rate_lo, ui_rate_hi = 0.985, 0.995

    # 若指定打卡点抽取数（如 T3 任务 6 选 5），按种子确定性抽取子集并保留原始 index
    indexed_cps = list(enumerate(checkpoints))
    if (not ordered_checkpoints) and select_checkpoints and 0 < select_checkpoints < len(indexed_cps):
        chosen = sorted(rng.sample(indexed_cps, int(select_checkpoints)), key=lambda x: x[0])
    else:
        chosen = indexed_cps
    active_cp_indices = [idx for idx, _ in chosen]
    active_cps = [cp for _, cp in chosen]

    P0 = max(4.3, min(8.9, pace * (1.0 + rng.uniform(-pace_jitter, pace_jitter)) if pace_jitter else pace))
    target_m = min_distance_m * (1.0 + (rng.uniform(0.0, length_jitter) if length_jitter else 0.0))
    target_m = float(f32(max(target_m, min_distance_m)))

    # 优先使用 OSM 路网环境（若显式传入），否则自动检测标准 400m 田径场流形，再否则回退 C² 样条
    stadium = None if osm_env is not None else fit_stadium_manifold(bounds, checkpoints, card_range_m=card_range_m)
    end_s_corr = 0.0
    end_lane_corr = 0.0
    corr_tries = 0

    for attempt in range(max_tries):
        arng = random.Random((seed + (attempt - corr_tries) * 1000003) & 0x7FFFFFFF)
        gait = _build_hsmm_gait_plan(arng, target_m, P0, cadence, cadence_jitter)

        # 首点 GPS 搜星预热偏移（真机 4/6/8/10s）
        t_offset = arng.choice([4, 6, 6, 8, 8, 10])
        v_init = arng.uniform(1.85, min(2.95, gait['v_run']))
        mile_0 = f32(v_init * t_offset * arng.uniform(0.82, 1.04))

        entry_lat_off = None
        entry_L = 24.0
        lead_xy = None
        lead_s = None
        lead_len = 0.0
        join_arc_s = 0.0
        entry_vec = None
        entry_L_ns = 18.0
        start_adjusted_reason = None

        if stadium is not None:
            lap_len = stadium.lap_len
            lat_floor = 0.20 if strict_no_grass else -10.5
            lane_hi_cap = max(3.0, float(card_range_m) - 3.2)
            if ordered_checkpoints:
                # T4 顺序打卡：起点落于 checkpoints[0] 之前约 15m，顺流逆时针依次命中
                u0, w0 = stadium.lonlat_to_uv(active_cps[0])
                ang0 = math.atan2(w0, u0)
                best_s = 0.0
                best_da = 1e9
                for kk in range(200):
                    sk = lap_len * kk / 200.0
                    uk, wk = stadium.query(sk, 1.0)[:2]
                    da = abs((math.atan2(wk, uk) - ang0 + math.pi) % (2.0 * math.pi) - math.pi)
                    if da < best_da:
                        best_da = da
                        best_s = sk
                s_phase = (best_s - arng.uniform(8.0, 22.0)) % lap_len
            else:
                hot_starts = [
                    arng.gauss(0.0, 14.0),
                    arng.gauss(lap_len * 0.28, 16.0),
                    arng.gauss(lap_len * 0.62, 18.0),
                    arng.gauss(lap_len * 0.88, 15.0),
                    arng.uniform(0.0, lap_len),
                ]
                s_phase = hot_starts[arng.randrange(len(hot_starts))] % lap_len

            if lane_mode_eff == 'inner':
                base_lane = arng.triangular(0.18, min(2.5, lane_hi_cap), 0.65)
                lap_sigma = 0.55 * max(0.30, wander_val)
                lane_lo, lane_hi = 0.20, min(5.8, lane_hi_cap)
            elif lane_mode_eff == 'outer':
                base_lane = arng.triangular(3.6, min(8.6, max(4.5, lane_hi_cap)), 5.8)
                lap_sigma = 1.15 * max(0.35, wander_val)
                lane_lo, lane_hi = 2.8, min(9.8, max(5.0, lane_hi_cap))
            elif lane_mode_eff == 'wide':
                base_lane = arng.uniform(0.35, min(9.2, max(4.0, lane_hi_cap)))
                lap_sigma = 1.75 * max(0.35, wander_val)
                lane_lo, lane_hi = 0.25, min(10.8, max(5.0, lane_hi_cap))
            else:
                # balanced: 对齐 13 条真机实测内/中道双峰分布(76% 偏内 1~2 道含自然切内沿, 24% 中道 2~4 道)与中位圈数(4.75圈)
                if arng.random() < 0.76:
                    base_lane = arng.triangular(-0.15, min(1.85, lane_hi_cap), 0.32)
                else:
                    base_lane = arng.triangular(0.45, min(3.6, lane_hi_cap), 1.20)
                lap_sigma = 0.62 * max(0.30, wander_val)
                lane_lo, lane_hi = (-0.10 if strict_no_grass else -0.35), min(5.6, lane_hi_cap)

            n_lap_buf = max(24, int(math.ceil(target_m / max(50.0, lap_len))) + 8)
            lap_shifts = [max(lane_lo, min(lane_hi, base_lane + arng.gauss(0.0, lap_sigma))) for _ in range(n_lap_buf)]
            lap_change_fracs = [arng.uniform(0.14, 0.88) for _ in range(n_lap_buf)]
            lap_trans_w = [arng.uniform(0.08, 0.16) for _ in range(n_lap_buf)]
            bxy = [_proj(p, stadium.lon0, stadium.lat0) for p in bounds]
            lon0, lat0 = stadium.lon0, stadium.lat0

            if req_start_ll is not None:
                if ordered_checkpoints and attempt >= 1:
                    start_adjusted_reason = 'T4 顺序打卡需从 1 号点上游起跑，已自动对齐至 1 号点前侧'
                else:
                    sx_r, sy_r = _proj(req_start_ll, lon0, lat0)
                    sd_fence = polygon_signed_distance_xy(sx_r, sy_r, bxy)
                    if sd_fence < -8.0:
                        sx_r, sy_r = project_inside_polygon_xy(sx_r, sy_r, bxy, margin_m=0.8)
                        sp_eff_ll = _inv(sx_r, sy_r, lon0, lat0)
                        start_adjusted_reason = '所选起跑点超出围栏过多，已自动拉回围栏边沿'
                    else:
                        sp_eff_ll = req_start_ll
                    s_proj, out_off, _, _ = stadium.project_lonlat(sp_eff_ll)
                    if out_off < lat_floor and not start_adjusted_reason:
                        start_adjusted_reason = '所选起跑点落入足球场深层腹地，已外推至内道边缘'
                    out_off_clamped = max(lat_floor, min(26.0, out_off))
                    s_phase = s_proj
                    entry_lat_off = out_off_clamped
                    entry_L = max(26.0, abs(out_off_clamped - lap_shifts[0]) * 2.5)
            elif (not ordered_checkpoints) and wander_val > 0.15 and arng.random() < 0.30 * min(1.0, wander_val + 0.1):
                # 适度复现真机从看台/外围进场斜切入道特征
                entry_lat_off = arng.uniform(1.2, min(4.2, max(2.5, lane_hi_cap)))
                entry_L = arng.uniform(22.0, 34.0)

            # 预投影途经点（田径场流形下分散到各圈平滑牵引）
            via_anchors = []
            est_laps_cnt = max(1, int(math.ceil(target_m / lap_len)))
            for idx_v, vp in enumerate(via_pts):
                sv, ov, _, _ = stadium.project_lonlat(vp)
                ov_c = max(-2.5 if strict_no_grass else -9.5, min(11.0, ov))
                tgt_lap = idx_v % est_laps_cnt
                rel_s = tgt_lap * lap_len + ((sv - s_phase) % lap_len)
                if rel_s < 28.0:
                    rel_s += lap_len
                via_anchors.append((rel_s, ov_c))

            # 预投影收尾终点 / 自然退场尾段
            end_anchor = None
            if req_end_ll is not None:
                ex_r, ey_r = _proj(req_end_ll, lon0, lat0)
                ex_r, ey_r = project_inside_polygon_xy(ex_r, ey_r, bxy, margin_m=0.8)
                sp_e_ll = _inv(ex_r, ey_r, lon0, lat0)
                es, eo, _, _ = stadium.project_lonlat(sp_e_ll)
                eo_c = max(lat_floor, min(14.0, eo))
                end_anchor = (es, eo_c, ex_r, ey_r)
                # 若未固定起跑点且非 T4 强起点约束：反推起跑弧位，使跑完 target_m 后顺流抵达指定终点附近而不斜穿草坪
                if req_start_ll is None and (not ordered_checkpoints):
                    avg_lane_est = sum(lap_shifts[:5]) / 5.0
                    eff_ratio = lap_len / max(lap_len, lap_len + 2.0 * math.pi * avg_lane_est)
                    s_phase = (es - max(0.0, target_m - float(mile_0)) * eff_ratio * 0.982 + end_s_corr) % lap_len
                    for idx_v, (old_s, ov_c) in enumerate(via_anchors):
                        sv_orig = via_pts[idx_v]
                        sv_p = stadium.project_lonlat(sv_orig)[0]
                        tgt_lap = idx_v % max(1, est_laps_cnt)
                        rs = tgt_lap * lap_len + ((sv_p - s_phase) % lap_len)
                        via_anchors[idx_v] = (rs + lap_len if rs < 28.0 else rs, ov_c)
                else:
                    avg_lane_est = sum(lap_shifts[:est_laps_cnt]) / max(1, est_laps_cnt)
                    d_run_eff = max(120.0, (target_m - float(mile_0)) * 0.982)
                    ds_mod = (es - s_phase) % lap_len
                    best_l_delta = None
                    k_center = max(1, int(round(d_run_eff / lap_len)))
                    for k_lap in (k_center - 1, k_center, k_center + 1):
                        if k_lap < 0:
                            continue
                        s_tot_cand = k_lap * lap_len + ds_mod
                        if s_tot_cand < 80.0:
                            continue
                        l_req = (d_run_eff * lap_len / s_tot_cand - lap_len) / (2.0 * math.pi)
                        if max(-0.4, lat_floor) <= l_req <= min(9.8, max(5.5, lane_hi_cap)):
                            dl = l_req - avg_lane_est
                            if best_l_delta is None or abs(dl) < abs(best_l_delta):
                                best_l_delta = dl
                    tot_l_shift = (best_l_delta or 0.0) + end_lane_corr
                    if abs(tot_l_shift) > 1e-3:
                        l_cap_hi = min(10.2, max(6.0, lane_hi_cap))
                        l_cap_lo = max(-0.4, lat_floor)
                        lap_shifts = [max(l_cap_lo, min(l_cap_hi, ls + tot_l_shift)) for ls in lap_shifts]
        else:
            via_anchors = []
            end_anchor = None
            if osm_env is not None:
                lon0 = sum(p[0] for p in bounds) / len(bounds)
                lat0 = sum(p[1] for p in bounds) / len(bounds)
                bxy = [_proj(p, lon0, lat0) for p in bounds]
                osm_ll = osm_env.plan_constrained_loop(
                    bounds, active_cps, target_m, card_range_m=card_range_m,
                    ordered=ordered_checkpoints, seed=arng.randrange(1 << 30),
                    route_diversity=wander_val, cp_eccentricity=ecc_val,
                    via_points=via_pts, end_point=req_end_ll)
                ref_loop_xy = _resample([_proj(p, lon0, lat0) for p in osm_ll], 1.5)
            else:
                lon0, lat0, bxy, ref_loop_xy = _build_g2_nonstadium_loop(
                    bounds, active_cps, card_range_m, arng.randrange(1 << 30),
                    ordered=ordered_checkpoints, via_points=via_pts)
            ref_loop_s = _cum(ref_loop_xy)
            lap_len = ref_loop_s[-1]
            s_phase = 0.0 if (ordered_checkpoints or via_pts or req_end_ll) else arng.uniform(0.0, lap_len * 0.25)
            lat_sig_ns = (0.75 * max(0.3, wander_val)) if osm_env is not None else (0.95 * max(0.3, wander_val))
            n_lap_buf = max(24, int(math.ceil(target_m / max(50.0, lap_len))) + 8)
            lap_shifts = [arng.gauss(0.0, lat_sig_ns) for _ in range(n_lap_buf)]
            lap_change_fracs = [arng.uniform(0.15, 0.85) for _ in range(n_lap_buf)]
            lap_trans_w = [0.10] * n_lap_buf
            if req_start_ll is not None:
                if ordered_checkpoints and attempt >= 1:
                    start_adjusted_reason = 'T4 顺序打卡需从 1 号点顺序起点出发，已自动复位至起点'
                else:
                    sx_r, sy_r = _proj(req_start_ll, lon0, lat0)
                    if not point_in_polygon(req_start_ll, bounds):
                        sx_r, sy_r = project_inside_polygon_xy(sx_r, sy_r, bxy, margin_m=1.5)
                        start_adjusted_reason = '所选起跑点超出围栏，已吸附至围栏内安全边沿'
                    sp_eff_ll = _inv(sx_r, sy_r, lon0, lat0)
                    if osm_env is not None and osm_env.point_hits_obstacle(sp_eff_ll):
                        cand_allowed = [nd for nd in osm_env.nodes if point_in_polygon(nd, bounds)]
                        if cand_allowed:
                            sp_eff_ll = min(cand_allowed, key=lambda nd: dist_m(sp_eff_ll, nd))
                            sx_r, sy_r = _proj(sp_eff_ll, lon0, lat0)
                            start_adjusted_reason = start_adjusted_reason or '所选起跑点位于建筑/水体障碍内，已吸附至最近可通行道路'
                    best_d2 = 1e18
                    best_s_proj = 0.0
                    near_px = ref_loop_xy[0]
                    for ri in range(len(ref_loop_xy) - 1):
                        d_seg, qx_r, qy_r = _seg_dist_xy(
                            sx_r, sy_r, ref_loop_xy[ri][0], ref_loop_xy[ri][1],
                            ref_loop_xy[ri + 1][0], ref_loop_xy[ri + 1][1])
                        if d_seg * d_seg < best_d2:
                            best_d2 = d_seg * d_seg
                            seg_ds = ref_loop_s[ri + 1] - ref_loop_s[ri]
                            seg_frac = math.hypot(qx_r - ref_loop_xy[ri][0], qy_r - ref_loop_xy[ri][1]) / max(1e-6, seg_ds)
                            best_s_proj = (ref_loop_s[ri] + seg_frac * seg_ds) % lap_len
                            near_px = (qx_r, qy_r)
                    d_loop = math.sqrt(best_d2)
                    if osm_env is not None and d_loop > 14.0 and attempt < 3:
                        avoid = active_cps[1:] if (ordered_checkpoints and len(active_cps) > 1) else None
                        lead_ll, join_arc_s = osm_env.plan_lead_in(
                            sp_eff_ll, osm_ll, bounds, avoid_cps=avoid, card_range_m=card_range_m)
                        if lead_ll and len(lead_ll) >= 2:
                            lead_xy = _resample([_proj(p, lon0, lat0) for p in lead_ll], 1.5)
                            lead_s = _cum(lead_xy)
                            lead_len = lead_s[-1]
                            s_phase = 0.0
                    if lead_xy is None:
                        s_phase = best_s_proj
                        if d_loop > 1.0:
                            entry_vec = (sx_r - near_px[0], sy_r - near_px[1])
                            entry_L_ns = max(18.0, min(48.0, d_loop * 2.2))

        # 随机过程状态、直道绕人凸起与退场尾段计划
        eff_tail_m = float(exit_tail_m) if exit_tail_m is not None else (
            30.0 if end_anchor is not None else (
                arng.uniform(18.0, 32.0) if (wander_val > 0.1 and arng.random() < 0.42) else 0.0
            )
        )
        auto_exit_off = (
            arng.uniform(1.0, 3.6)
            if (strict_no_grass or arng.random() < 0.68)
            else arng.uniform(-1.6, -0.5)
        )
        passing_bumps = []
        if wander_val > 0.05:
            n_bumps = max(1, int(round((target_m / 650.0) * (0.5 + 0.8 * wander_val))))
            for _ in range(n_bumps):
                passing_bumps.append((
                    arng.uniform(65.0, max(85.0, target_m - 65.0)),
                    arng.uniform(22.0, 36.0),
                    arng.choice([-1.0, 1.0]) * arng.uniform(0.42, 1.05) * wander_val,
                ))
        bend_cut_n = arng.uniform(0.25, 1.00) * max(0.5, wander_val)

        # 随机过程状态与同源毫秒时钟初始化
        n_step_buf = max(1600, int(math.ceil(target_m / max(0.5, 0.70 * sample_seconds))) + 250)
        dt_ms_seq = _sample_ms_clock_steps(arng, n_step_buf, base_dt=sample_seconds)
        ou_speed = 0.0
        ou_cad = 0.0
        ou_lat_drift = 0.0
        ou_mp_x = 0.0
        ou_mp_y = 0.0
        ou_doppler = 0.0
        ou_sway = 0.0
        sway_s = 0.0

        # 中途暂停事件（冻结 runTime/runMileage，慢走位移并顺延 ts 与 recordEndTime）
        has_pause = (pause_prob > 0.0) and (arng.random() < pause_prob)
        pause_at_mile = target_m * arng.uniform(0.32, 0.78) if has_pause else 1e12
        pause_duration_s = arng.randint(14, 95) if has_pause else 0
        pause_done = False

        # 双时钟物理解耦：GNSS 定位回调墙钟 wall_ms (PPS 2000ms) vs Android UI 秒表 ui_ms (Handler 约 0.5%~1.5% 滞后)
        boundary_mode = (arng.random() < 0.24)
        if boundary_mode:
            wall_sub = arng.choice([arng.uniform(975.0, 999.0), arng.uniform(0.0, 25.0)])
            ts_nudge_sigma = 32.0
        else:
            wall_sub = arng.uniform(160.0, 840.0)
            ts_nudge_sigma = 10.0
        wall_ms = float((t_offset + arng.choice([1, 2, 2, 3])) * 1000) + wall_sub
        ui_ms = float(t_offset * 1000) + arng.uniform(180.0, 820.0)
        ui_rate = arng.uniform(ui_rate_lo, ui_rate_hi) if sample_seconds == 2 else 1.0
        cur_t = int(ui_ms // 1000)
        cur_cum_pause = 0
        ts_prev = int(start_epoch + int(wall_ms // 1000))
        ou_mp_s_x = 0.0
        ou_mp_s_y = 0.0

        # 初始真实位置与 α-β 卡尔曼滤波器状态
        def _query_polyline_xy(poly_xy, poly_s, s_val, allow_lat=True):
            j = max(1, min(len(poly_s) - 1, bisect.bisect_left(poly_s, s_val)))
            p0 = poly_xy[j - 1]
            p1 = poly_xy[min(len(poly_xy) - 1, j)]
            p2 = poly_xy[min(len(poly_xy) - 1, j + 1)]
            dx, dy = p2[0] - p0[0], p2[1] - p0[1]
            dn = math.hypot(dx, dy) or 1.0
            nx, ny = -dy / dn, dx / dn
            h1 = math.atan2(p1[1] - p0[1], p1[0] - p0[0])
            h2 = math.atan2(p2[1] - p1[1], p2[0] - p1[0])
            dh = abs((h2 - h1 + math.pi) % (2.0 * math.pi) - math.pi)
            kap_loc = min(0.22, dh / max(0.5, 0.5 * dn))
            if not allow_lat:
                return p1[0], p1[1], kap_loc
            return p1[0], p1[1], nx, ny, kap_loc

        def _true_xy_and_kappa(phase_val, walk_extra_lane=0.0, elapsed_s=0.0, prog_m=None):
            nonlocal ou_lat_drift
            lap_idx = int(phase_val // lap_len)
            frac = (phase_val % lap_len) / lap_len
            idx_l0 = min(lap_idx, len(lap_shifts) - 1)
            idx_l1 = min(lap_idx + 1, len(lap_shifts) - 1)
            l0 = lap_shifts[idx_l0]
            l1 = lap_shifts[idx_l1]
            c_frac = lap_change_fracs[idx_l0]
            tr_w = lap_trans_w[idx_l0]
            if frac >= c_frac + tr_w:
                lane_now = l1
            elif frac >= c_frac:
                w_tr = 0.5 * (1.0 - math.cos(math.pi * (frac - c_frac) / tr_w))
                lane_now = l0 * (1.0 - w_tr) + l1 * w_tr
            else:
                lane_now = l0

            bump_off = 0.0
            for sb, hwb, ampb in passing_bumps:
                if abs(elapsed_s - sb) < hwb:
                    bump_off += ampb * 0.5 * (1.0 + math.cos(math.pi * (elapsed_s - sb) / hwb))

            if stadium is not None:
                # 切弯幅度按真实曲率给：旧版用 sin(2π·frac)²，峰值落在 frac=0.25/0.75，
                # 而 400m 跑道弯道顶点并不在这些位置，导致“在直道中段切内、到弯顶却回正”。
                _, _, _, _, kap_probe = stadium.query(phase_val, lane_now)
                bend_w = min(1.0, max(0.0, kap_probe / 0.0274)) ** 2  # 0.0274 ≈ 1/36.5m 弯道曲率
                bend_cut = -(0.52 + 0.22 * bend_cut_n) * bend_w
                straight_w = 0.22 + 0.78 * (1.0 - bend_w)
                lat_min = 0.15 if strict_no_grass else -0.95
                base_lat = max(lat_min, min(10.8, lane_now + walk_extra_lane + bump_off + bend_cut + ou_lat_drift + sway_s * straight_w))

                for rel_s_v, ov_v in via_anchors:
                    if abs(elapsed_s - rel_s_v) < 36.0:
                        wv = 0.5 * (1.0 + math.cos(math.pi * (elapsed_s - rel_s_v) / 36.0))
                        base_lat = base_lat * (1.0 - wv) + ov_v * wv

                if entry_lat_off is not None and elapsed_s < entry_L:
                    w_m = 0.5 * (1.0 + math.cos(math.pi * (elapsed_s / entry_L)))
                    lat_total = entry_lat_off * w_m + base_lat * (1.0 - w_m)
                    stand_scale = 1.0 - w_m
                else:
                    lat_total = base_lat
                    stand_scale = 1.0

                tail_blend = 0.0
                tail_prog = max(elapsed_s, float(prog_m)) if (end_anchor is not None and prog_m is not None) else elapsed_s
                if eff_tail_m > 1.0 and tail_prog > max(12.0, target_m - eff_tail_m):
                    tail_u = min(1.0, (tail_prog - (target_m - eff_tail_m)) / eff_tail_m)
                    tail_blend = 0.5 * (1.0 - math.cos(math.pi * tail_u))
                    tgt_exit = end_anchor[1] if end_anchor is not None else auto_exit_off
                    lat_total = lat_total * (1.0 - tail_blend) + tgt_exit * tail_blend

                u, w, tu, tw, kap = stadium.query(phase_val, lat_total)
                mp_stand_u = (-0.42 * math.exp(-((u + 39.0) / 8.0) ** 2) * stand_scale) if u < -20.0 else 0.0
                x, y = stadium._uv_to_xy(u + mp_stand_u, w)
                if end_anchor is not None and tail_blend > 0.0:
                    d_end_xy = math.hypot(end_anchor[2] - x, end_anchor[3] - y)
                    if d_end_xy <= 36.0:
                        w_e = 0.65 * tail_blend * (1.0 - d_end_xy / 42.0)
                        cand_x = x * (1.0 - w_e) + end_anchor[2] * w_e
                        cand_y = y * (1.0 - w_e) + end_anchor[3] * w_e
                        if not stadium.is_in_deep_infield(_inv(cand_x, cand_y, lon0, lat0)):
                            x, y = cand_x, cand_y
                if lat_total > 6.5 or tail_blend > 0.0:
                    x, y = project_inside_polygon_xy(x, y, bxy, margin_m=0.8)
                return x, y, kap
            else:
                if lead_xy is not None and phase_val < lead_len:
                    x, y, kap = _query_polyline_xy(lead_xy, lead_s, phase_val, allow_lat=False)
                    x, y = project_inside_polygon_xy(x, y, bxy, margin_m=1.2)
                    return x, y, kap
                raw_s = (join_arc_s + (phase_val - lead_len)) if lead_xy is not None else phase_val
                if req_end_ll is not None and osm_env is not None:
                    s_mod = max(0.0, min(lap_len - 0.5, raw_s))
                else:
                    s_mod = raw_s % lap_len
                bx, by, nx, ny, kap = _query_polyline_xy(ref_loop_xy, ref_loop_s, s_mod, allow_lat=True)
                lat_scale = (0.35 + 0.55 * wander_val) if osm_env is not None else (0.55 + 0.45 * wander_val)
                x = bx + nx * (lane_now + bump_off * 0.6 + ou_lat_drift * lat_scale)
                y = by + ny * (lane_now + bump_off * 0.6 + ou_lat_drift * lat_scale)
                if entry_vec is not None and elapsed_s < entry_L_ns:
                    w_m = 0.5 * (1.0 + math.cos(math.pi * (elapsed_s / entry_L_ns)))
                    x += w_m * entry_vec[0]
                    y += w_m * entry_vec[1]
                x, y = project_inside_polygon_xy(x, y, bxy, margin_m=1.2)
                if osm_env is not None and osm_env.point_hits_obstacle(_inv(x, y, lon0, lat0)):
                    x, y = project_inside_polygon_xy(bx, by, bxy, margin_m=1.2)
                return x, y, kap

        s_elapsed = 0.0
        x0, y0, kap0 = _true_xy_and_kappa(s_phase, elapsed_s=0.0)
        if req_start_ll is not None:
            kf_x, kf_y = x0, y0
        else:
            kf_x = x0 + arng.gauss(0.0, 0.35)
            kf_y = y0 + arng.gauss(0.0, 0.35)
        kf_vx = 0.0
        kf_vy = 0.0

        p0_ll = _inv(kf_x, kf_y, lon0, lat0)
        if stadium is not None and (stadium.is_in_infield(p0_ll) if strict_no_grass else stadium.is_in_deep_infield(p0_ll)):
            kf_x, kf_y = x0, y0
            p0_ll = _inv(kf_x, kf_y, lon0, lat0)
        elif osm_env is not None and osm_env.point_hits_obstacle(p0_ll):
            kf_x, kf_y = x0, y0
            p0_ll = _inv(kf_x, kf_y, lon0, lat0)

        step_acc = t_offset * (gait['cad_run_base'] * 0.86) / 60.0
        step_prev = max(4, int(round(step_acc)))
        spd0_str, spd0_val = speed_mps_to_pace_str(v_init * arng.uniform(0.88, 1.02))

        pts = [{
            'lat': p0_ll[1],
            'lng': p0_ll[0],
            'dist': float(mile_0),
            't': float(cur_t),
            'epoch': int(ts_prev),
            'step': step_prev,
            'pace': spd0_val,
            'speed_str': spd0_str,
            'cadence': round(gait['cad_run_base'] * 0.88, 1),
            'fence': 'Y' if point_in_polygon(p0_ll, bounds) else 'N',
        }]

        cum_m = float(mile_0)
        prev_ll = p0_ll
        prev_true_x, prev_true_y = x0, y0
        cur_v = v_init

        for step_idx in range(len(dt_ms_seq)):
            if cum_m >= target_m - 1e-5:
                break
            dt_ms = dt_ms_seq[step_idx]
            prev_t = cur_t
            wall_ms += dt_ms
            ui_ms += dt_ms * ui_rate + arng.gauss(0.0, 2.5)
            gps_ts_nudge_ms = arng.gauss(0.0, ts_nudge_sigma)
            ts_next_est = int(start_epoch + cur_cum_pause + int((wall_ms + gps_ts_nudge_ms) // 1000))
            cur_t = int(ui_ms // 1000)
            if cur_t <= prev_t:
                ui_ms = float((prev_t + 1) * 1000 + 20.0)
                cur_t = prev_t + 1
            # 防止 2000ms 物理步内 UI 滞后与墙钟整秒翻转同拍叠出 dt=dt_ts=1 假高速
            if dt_ms > 1500.0 and (cur_t - prev_t) == 1 and (ts_next_est - ts_prev) <= 1:
                ui_ms = float((prev_t + 2) * 1000 + 15.0)
                cur_t = prev_t + 2
            dt = cur_t - prev_t
            dt_phys = dt_ms * 0.001

            # 1) 跑走状态与生理速度演化（速度起伏主要由步幅调节）
            blend = _gait_blend_at_dist(cum_m, gait['walk_windows'], ramp_m=18.0)
            v_gait = blend * gait['v_run'] + (1.0 - blend) * gait['v_walk']
            warm_f = 1.0 - 0.12 * math.exp(-cum_m / max(18.0, warmup_pct * 450.0))
            frac_done = min(1.0, cum_m / max(1.0, target_m))
            spurt_f = 1.0 + blend * finish_pct * (max(0.0, (frac_done - 0.86) / 0.14) ** 2)

            phi_v = math.exp(-(cur_v * dt_phys) / 95.0)
            ou_speed = phi_v * ou_speed + arng.gauss(0.0, 0.115 * math.sqrt(max(0.0, 1.0 - phi_v * phi_v)))

            walk_lane_shift = (1.0 - blend) * (0.65 + 0.55 * wander_val)
            _, _, kap_now = _true_xy_and_kappa(s_phase, walk_extra_lane=walk_lane_shift, elapsed_s=s_elapsed, prog_m=cum_m)
            curve_slow = 1.0 / math.sqrt(1.0 + 0.08 * (v_gait ** 2) * kap_now)
            v_des = max(1.05, min(5.20, v_gait * warm_f * spurt_f * curve_slow * (1.0 + ou_speed)))
            max_dv = 1.35 * dt_phys
            cur_v = cur_v + max(-max_dv, min(max_dv, v_des - cur_v))

            ds_true = cur_v * dt_phys
            if stadium is not None:
                li_est = min(int(s_phase // lap_len), len(lap_shifts) - 1)
                lat_est = lap_shifts[li_est] + walk_lane_shift
                if lat_est > 2.0:
                    s_phase += ds_true / max(0.7, 1.0 + kap_now * lat_est)
                else:
                    s_phase += ds_true
            else:
                s_phase += ds_true
            s_elapsed += ds_true

            # 检查是否在本拍触发中途暂停（优先在直道段，保留真实慢走空间位移但不累加 runMileage）
            resumed_from_pause = False
            if (not pause_done) and cum_m >= pause_at_mile and cum_m < target_m - 35.0:
                on_straight = True
                if stadium is not None:
                    _, w_cur = stadium.lonlat_to_uv(prev_ll)
                    on_straight = abs(w_cur) <= stadium.half_s * 0.80
                if on_straight or cum_m >= pause_at_mile + 55.0:
                    cur_cum_pause += pause_duration_s
                    pause_done = True
                    resumed_from_pause = True
                    max_pw = (min(48.0, pause_duration_s * arng.uniform(0.36, 0.74))
                              if (stadium is not None and on_straight)
                              else min(14.0, pause_duration_s * 0.28))
                    pw = max_pw
                    while pw > 0.5:
                        tx_pw, ty_pw, _ = _true_xy_and_kappa(
                            s_phase + pw, walk_extra_lane=(1.0 - blend) * 1.15, elapsed_s=s_elapsed + pw)
                        cand_ll = _inv(tx_pw, ty_pw, lon0, lat0)
                        ok_pw = point_in_polygon(cand_ll, bounds)
                        if ok_pw and stadium is not None:
                            if strict_no_grass:
                                ok_pw = (not stadium.is_in_infield(cand_ll)) and (not stadium.segment_hits_infield(prev_ll, cand_ll))
                            else:
                                ok_pw = (not stadium.is_in_deep_infield(cand_ll)) and (not stadium.segment_hits_deep_infield(prev_ll, cand_ll))
                        if ok_pw and osm_env is not None:
                            ok_pw = (not osm_env.point_hits_obstacle(cand_ll)) and (not osm_env.segment_hits_obstacle(prev_ll, cand_ll))
                        if ok_pw:
                            s_phase += pw
                            s_elapsed += pw
                            kf_x, kf_y = tx_pw, ty_pw
                            prev_true_x, prev_true_y = tx_pw, ty_pw
                            break
                        pw *= 0.5

            # 2) 横向主观低频漂移（约 25s 尺度，支撑真实 LF/HF 频谱能量）
            phi_lat = math.exp(-ds_true / 55.0)
            ou_lat_drift = phi_lat * ou_lat_drift + arng.gauss(
                0.0, 1.45 * math.sqrt(max(0.0, 1.0 - phi_lat * phi_lat)))
            ou_lat_drift = max(-1.25, min(2.1, ou_lat_drift))
            phi_sw = math.exp(-ds_true / 8.5)
            ou_sway = phi_sw * ou_sway + arng.gauss(0.0, 0.44 * math.sqrt(max(0.0, 1.0 - phi_sw * phi_sw)))
            sway_s = 0.50 * sway_s + 0.50 * ou_sway

            tx, ty, _ = _true_xy_and_kappa(s_phase, walk_extra_lane=(1.0 - blend) * (0.65 + 0.55 * wander_val), elapsed_s=s_elapsed, prog_m=cum_m)

            # 3) 二阶平滑有色 GNSS 多路径误差 + 起跑收敛 + α-β 卡尔曼平滑（-40dB/dec 高频滚降）
            phi_g = math.exp(-ds_true / max(4.0, gps_tau_m))
            ou_mp_x = phi_g * ou_mp_x + arng.gauss(0.0, gps_sigma_m * math.sqrt(max(0.0, 1.0 - phi_g * phi_g)))
            ou_mp_y = phi_g * ou_mp_y + arng.gauss(0.0, gps_sigma_m * math.sqrt(max(0.0, 1.0 - phi_g * phi_g)))
            ou_mp_s_x = 0.52 * ou_mp_s_x + 0.48 * ou_mp_x
            ou_mp_s_y = 0.52 * ou_mp_s_y + 0.48 * ou_mp_y
            warmup_extra = 0.45 * math.exp(-cur_t / 8.0)
            meas_x = tx + ou_mp_s_x + arng.gauss(0.0, white_sigma_m + warmup_extra)
            meas_y = ty + ou_mp_s_y + arng.gauss(0.0, white_sigma_m + warmup_extra)
            if arng.random() < 0.0008:
                ang_sp = arng.uniform(0.0, 2.0 * math.pi)
                mag_sp = arng.uniform(0.45, 0.95)
                meas_x += mag_sp * math.cos(ang_sp)
                meas_y += mag_sp * math.sin(ang_sp)

            if step_idx == 0 or resumed_from_pause:
                kf_vx = (tx - prev_true_x) / dt_phys
                kf_vy = (ty - prev_true_y) / dt_phys
            pred_x = kf_x + kf_vx * dt_phys
            pred_y = kf_y + kf_vy * dt_phys
            rx, ry = meas_x - pred_x, meas_y - pred_y
            alpha_kf, beta_kf = alpha_kf_val, beta_kf_val
            kf_x = pred_x + alpha_kf * rx
            kf_y = pred_y + alpha_kf * ry
            kf_vx = kf_vx + (beta_kf / dt_phys) * rx
            kf_vy = kf_vy + (beta_kf / dt_phys) * ry
            prev_true_x, prev_true_y = tx, ty

            cur_ll = _inv(kf_x, kf_y, lon0, lat0)
            # 保护核心腹地与 OSM 建筑/水体障碍（默认允许真实跑步中的内道草坪自然踩线）
            hit_grass = (
                stadium.is_in_infield(cur_ll) or stadium.segment_hits_infield(prev_ll, cur_ll)
                if strict_no_grass else
                stadium.is_in_deep_infield(cur_ll) or stadium.segment_hits_deep_infield(prev_ll, cur_ll)
            ) if stadium is not None else False
            if stadium is not None and hit_grass:
                r_guard = (stadium.r_inner + 0.35) if strict_no_grass else (stadium.r_inner - 10.5)
                u_fix, w_fix = stadium.lonlat_to_uv(cur_ll)
                if abs(w_fix) <= stadium.half_s:
                    u_fix = math.copysign(max(abs(u_fix), r_guard), u_fix if abs(u_fix) > 1e-3 else 1.0)
                else:
                    dw_fix = abs(w_fix) - stadium.half_s
                    rn = math.hypot(u_fix, dw_fix) or 1.0
                    scale_r = r_guard / rn
                    u_fix *= scale_r
                    w_fix = math.copysign(stadium.half_s + dw_fix * scale_r, w_fix)
                cur_ll = stadium.uv_to_lonlat(u_fix, w_fix)
                kf_x, kf_y = _proj(cur_ll, lon0, lat0)
                kf_vx *= 0.5
                kf_vy *= 0.5
            elif osm_env is not None and (osm_env.point_hits_obstacle(cur_ll) or osm_env.segment_hits_obstacle(prev_ll, cur_ll)):
                # 回退至路网参考中心线上无穿障点
                cand_ll = _inv(tx, ty, lon0, lat0)
                if (not osm_env.point_hits_obstacle(cand_ll)) and (not osm_env.segment_hits_obstacle(prev_ll, cand_ll)):
                    cur_ll = cand_ll
                    kf_x, kf_y = tx, ty
                else:
                    # 沿参考折线取无碰撞安全点
                    cur_ll = prev_ll
                    kf_x, kf_y = _proj(prev_ll, lon0, lat0)
                kf_vx *= 0.5
                kf_vy *= 0.5
            elif stadium is None and not point_in_polygon(cur_ll, bounds):
                kf_x, kf_y = project_inside_polygon_xy(kf_x, kf_y, bxy, margin_m=0.6)
                cur_ll = _inv(kf_x, kf_y, lon0, lat0)
                # 回推进围栏只保证“在围栏内”，可能把点推进建筑/水体：二次检查，必要时退回上一点
                if osm_env is not None and (osm_env.point_hits_obstacle(cur_ll)
                                            or osm_env.segment_hits_obstacle(prev_ll, cur_ll)):
                    cur_ll = prev_ll
                    kf_x, kf_y = _proj(cur_ll, lon0, lat0)
                kf_vx *= 0.5
                kf_vy *= 0.5

            # 4) 正向客户端 IEEE-754 float32 距离累加 + 2000.0f 达标钳位（暂停慢走位移不计入里程）
            if resumed_from_pause:
                step_d_f32 = f32(cur_v * dt_phys)
            else:
                step_d_f32 = amap_dist_f32(prev_ll, cur_ll)
            next_cum = f32(cum_m + step_d_f32)
            if next_cum >= target_m:
                next_cum = f32(target_m)
            cum_m = float(next_cum)
            prev_ll = cur_ll

            # 5) 双模态步频耦合 + 计步器整数量化相位
            phi_c = math.exp(-dt_phys / 24.0)
            ou_cad = phi_c * ou_cad + arng.gauss(0.0, 4.3 * math.sqrt(max(0.0, 1.0 - phi_c * phi_c)))
            cad_run_now = gait['cad_run_base'] + 3.2 * (cur_v - gait['v_run'])
            cad_walk_now = gait['cad_walk_base'] + 12.0 * (cur_v - gait['v_walk'])
            cad_inst = max(92.0, min(208.0, blend * cad_run_now + (1.0 - blend) * cad_walk_now + ou_cad))
            ds_step_min = (float(step_d_f32) / 1.42) if (not resumed_from_pause and float(step_d_f32) > 1.5) else 0.0
            raw_step_inc = max(cad_inst * dt_phys / 60.0, ds_step_min)
            if osm_env is not None and (not resumed_from_pause) and float(step_d_f32) < 2.1:
                raw_step_inc = min(raw_step_inc, max(0.0, float(step_d_f32) / 0.56))
            step_acc += raw_step_inc
            phase_jit = -0.48 if arng.random() < 0.018 else arng.uniform(-0.18, 0.18)
            step_int = max(step_prev, int(round(step_acc + phase_jit)))
            step_prev = step_int

            # 6) 墙上时钟 ts（GNSS PPS 墙钟导出）
            ts_cand = int(start_epoch + cur_cum_pause + int((wall_ms + gps_ts_nudge_ms) // 1000))
            if ts_cand < ts_prev:
                ts_cand = ts_prev
            ts_prev = ts_cand

            # 7) 高德多普勒速度 -> 0.01m/s 截断配速字符串
            phi_d = math.exp(-dt / 5.0)
            ou_doppler = phi_d * ou_doppler + arng.gauss(0.0, 0.070 * math.sqrt(max(0.0, 1.0 - phi_d * phi_d)))
            v_doppler = max(0.45, cur_v * (1.0 + ou_doppler) * 0.992)
            spd_str, spd_val = speed_mps_to_pace_str(v_doppler)

            pts.append({
                'lat': cur_ll[1],
                'lng': cur_ll[0],
                'dist': cum_m,
                't': float(cur_t),
                'epoch': int(ts_prev),
                'step': step_int,
                'pace': spd_val,
                'speed_str': spd_str,
                'cadence': round(cad_inst, 1),
                'fence': 'Y' if point_in_polygon(cur_ll, bounds) else 'N',
            })

        lonlat = [(p['lng'], p['lat']) for p in pts]
        dmin_active = [min_dist_to_point(cp, lonlat) for cp in active_cps]
        inside_ratio = sum(1 for p in pts if p['fence'] == 'Y') / len(pts)
        if cum_m >= target_m - 1e-3 and max(dmin_active) <= card_range_m and inside_ratio >= 0.94:
            if stadium is not None and end_anchor is not None and corr_tries < 2 and attempt + 1 < max_tries:
                d_end_chk = dist_m(req_end_ll, lonlat[-1])
                if d_end_chk > 18.0:
                    s_act_end = stadium.project_lonlat(lonlat[-1])[0]
                    err_s = (end_anchor[0] - s_act_end + 0.5 * lap_len) % lap_len - 0.5 * lap_len
                    if req_start_ll is None and (not ordered_checkpoints):
                        end_s_corr += err_s
                    else:
                        end_lane_corr += max(-2.5, min(3.5, -err_s / max(6.28, est_laps_cnt * 2.0 * math.pi)))
                    corr_tries += 1
                    continue
            # 防止某个打卡点首圈擦边恰好落在 [card_range_m - 0.1, card_range_m + 0.1] 引起浮点边界顺位歧义
            ambig = any(
                (card_range_m - 0.12 < min_dist_to_point(cp, lonlat[:40]) <= card_range_m + 0.12)
                for cp in active_cps
            )
            if ambig and attempt + 1 < max_tries:
                corr_tries = 0
                end_s_corr = 0.0
                end_lane_corr = 0.0
                continue
            duration = int(round(pts[-1]['t'])) + 2
            end_lag_s = arng.randint(2, 8)
            end_epoch = int(pts[-1]['epoch'] + end_lag_s)
            local_hit_order = _compute_checkpoint_hit_order(lonlat, active_cps, card_range_m)
            if ordered_checkpoints and local_hit_order != list(range(len(active_cps))):
                corr_tries = 0
                end_s_corr = 0.0
                end_lane_corr = 0.0
                continue
            manage_order = [active_cp_indices[i] for i in local_hit_order]
            dmin_all = [min_dist_to_point(cp, lonlat) for cp in checkpoints]
            avg_cad = pts[-1]['step'] * 60.0 / max(1, duration)
            manifold_name = 'osm_road_graph' if osm_env is not None else ('stadium_400m' if stadium is not None else 'g2_spline')
            return pts, {
                'card_min_dist_m': [round(x, 1) for x in dmin_all],
                'active_card_min_dist_m': [round(x, 1) for x in dmin_active],
                'manage_order': manage_order,
                'distance_m': round(pts[-1]['dist'], 3),
                'pace': round((duration / 60.0) / (pts[-1]['dist'] / 1000.0), 2),
                'cadence': round(avg_cad, 1),
                'duration': duration,
                'start_epoch': int(start_epoch),
                'end_epoch': end_epoch,
                'pause_seconds': cur_cum_pause,
                'n': len(pts),
                'total_steps': int(pts[-1]['step']),
                'inside_fence_ratio': round(inside_ratio, 4),
                'manifold': manifold_name,
                'start_point_info': {
                    'mode': ('t4_aligned' if (req_start_ll is not None and start_adjusted_reason and ordered_checkpoints)
                             else ('custom' if req_start_ll is not None else ('t4_anchor' if ordered_checkpoints else 'auto'))),
                    'requested': [round(req_start_ll[0], 6), round(req_start_ll[1], 6)] if req_start_ll else None,
                    'actual': [round(pts[0]['lng'], 6), round(pts[0]['lat'], 6)],
                    'lead_in_m': round(
                        lead_len if lead_xy is not None else (
                            entry_L if entry_lat_off is not None else (entry_L_ns if entry_vec is not None else 0.0)
                        ), 1),
                    'adjusted_reason': start_adjusted_reason,
                },
                'realism': {
                    'pace_target': round(P0, 2),
                    'v_run_mps': round(gait['v_run'], 3),
                    'v_walk_mps': round(gait['v_walk'], 3),
                    'walk_windows_m': [(round(a, 1), round(b, 1)) for a, b in gait['walk_windows']],
                    'sample_seconds': sample_seconds,
                    'first_point_offset_s': t_offset,
                    'pause_seconds': cur_cum_pause,
                    'strict_no_grass': bool(strict_no_grass),
                    'device_profile': device_profile or 'honor_kirin',
                },
                'route_customization': {
                    'lane_mode': lane_mode_eff,
                    'wander': round(wander_val, 3),
                    'cp_eccentricity': round(ecc_val, 3),
                    'via_points': [[round(p[0], 6), round(p[1], 6)] for p in via_pts],
                    'end_point': [round(req_end_ll[0], 6), round(req_end_ll[1], 6)] if req_end_ll else None,
                    'exit_tail_m': round(eff_tail_m, 1),
                },
                'seed': seed,
            }
        corr_tries = 0
        end_s_corr = 0.0
        end_lane_corr = 0.0

    raise ValueError('realistic v4 轨迹生成失败：无法同时满足目标里程、打卡半径、顺序与围栏约束')


# ---------------------------------------------------------------- 纵向多日跑者画像与防重放序列
def _discrete_frechet_m(P, Q):
    """平面坐标列表之间的离散 Fréchet 距离（米）。"""
    n, m = len(P), len(Q)
    ca = [[-1.0] * m for _ in range(n)]
    ca[0][0] = math.hypot(P[0][0] - Q[0][0], P[0][1] - Q[0][1])
    for i in range(1, n):
        ca[i][0] = max(ca[i - 1][0], math.hypot(P[i][0] - Q[0][0], P[i][1] - Q[0][1]))
    for j in range(1, m):
        ca[0][j] = max(ca[0][j - 1], math.hypot(P[0][0] - Q[j][0], P[0][1] - Q[j][1]))
    for i in range(1, n):
        pi0, pi1 = P[i]
        for j in range(1, m):
            d = math.hypot(pi0 - Q[j][0], pi1 - Q[j][1])
            ca[i][j] = max(min(ca[i - 1][j], ca[i - 1][j - 1], ca[i][j - 1]), d)
    return ca[n - 1][m - 1]


class RunnerPersona:
    """单一账号的纵向多日跑者画像：固定机型指纹、体能基准与防聚类 Fréchet 多样性保证。"""

    DEVICE_POOL = [
        ('HONOR(XXX-AN10)', '17', 'honor_kirin'),
        ('Xiaomi(2211133C)', '14', 'xiaomi_snapdragon'),
        ('HUAWEI(ALN-AL00)', '12', 'huawei_harmony'),
        ('OPPO(PGEM10)', '14', 'bbk_dimensity'),
        ('vivo(V2324A)', '14', 'bbk_dimensity'),
        ('Redmi(23117RK66C)', '14', 'xiaomi_snapdragon'),
    ]

    def __init__(self, persona_id='student_default', seed=None):
        h = int(hashlib.sha256(str(persona_id).encode('utf-8')).hexdigest()[:12], 16)
        self.persona_id = str(persona_id)
        self.base_seed = int(seed if seed is not None else (h & 0x7FFFFFFF))
        rng = random.Random(self.base_seed)
        if persona_id == 'student_default':
            self.device_name, self.sys_version, self.device_profile = self.DEVICE_POOL[0]
        else:
            self.device_name, self.sys_version, self.device_profile = rng.choice(self.DEVICE_POOL)
        self.device_id = hashlib.sha256(('yz_dev:' + self.persona_id).encode('utf-8')).hexdigest()
        self.base_pace = round(rng.uniform(5.65, 7.20), 2)
        self.cad_bias = round(rng.uniform(-6.0, 6.0), 1)
        self.morning_prob = 0.35

    def generate_series(self, bounds, checkpoints, n_runs=5, distance_m=2000.0,
                        base_date='2026-11-15', min_frechet_m=10.0, card_range_m=20.0,
                        select_checkpoints=5, osm_env=None, ordered_checkpoints=False):
        """生成同一跑者跨多日的轨迹序列，保证每条新轨迹与历史集合离散 Fréchet 距离 >= min_frechet_m。"""
        rng = random.Random(self.base_seed ^ 0x4C11DB7)
        from ..timeutil import parse_epoch_cn
        base_day_ep = parse_epoch_cn(base_date + ' 00:00:00')
        lon0 = sum(p[0] for p in bounds) / len(bounds)
        lat0 = sum(p[1] for p in bounds) / len(bounds)

        history_xy = []
        series = []
        day_cursor = 0
        for run_idx in range(n_runs):
            day_cursor += rng.choice([1, 1, 2, 2, 3])
            if rng.random() < self.morning_prob:
                hh = 6 if rng.random() < 0.35 else 7
                mm = rng.randint(50, 59) if hh == 6 else rng.randint(0, 35)
            else:
                hh = rng.choice([16, 17, 17, 18, 19, 20])
                mm = rng.randint(25, 59) if hh == 16 else (rng.randint(0, 30) if hh == 20 else rng.randint(0, 59))
            ss = rng.randint(0, 59)
            start_ep = base_day_ep + day_cursor * 86400 + hh * 3600 + mm * 60 + ss

            # 日间配速波动 ±6% + 轻微体能进步趋势
            trend = -0.025 * run_idx
            pace_day = max(4.8, min(8.6, self.base_pace * (1.0 + rng.uniform(-0.06, 0.06)) + trend))
            cad_day = max(125.0, min(185.0, 155.0 + self.cad_bias))

            best_cand = None
            best_min_d = -1.0
            for retry in range(8):
                s_try = (self.base_seed + run_idx * 10007 + retry * 9973) & 0x7FFFFFFF
                pts, meta = synth_points_real(
                    bounds, checkpoints, distance_m, pace_day, cad_day, start_ep,
                    sample_seconds=2, seed=s_try, card_range_m=card_range_m,
                    pace_jitter=0.0, cadence_jitter=0.04,
                    select_checkpoints=select_checkpoints, osm_env=osm_env,
                    ordered_checkpoints=ordered_checkpoints, device_profile=self.device_profile)
                xy_res = _resample([_proj((p['lng'], p['lat']), lon0, lat0) for p in pts], 35.0)
                if not history_xy:
                    min_d = 999.0
                else:
                    min_d = min(_discrete_frechet_m(xy_res, h_xy) for h_xy in history_xy)
                if min_d > best_min_d:
                    best_min_d = min_d
                    best_cand = (pts, meta, xy_res, start_ep)
                if min_d >= min_frechet_m:
                    break

            pts, meta, xy_res, start_ep = best_cand
            history_xy.append(xy_res)
            meta['persona'] = {
                'persona_id': self.persona_id,
                'device_name': self.device_name,
                'sys_version': self.sys_version,
                'device_profile': self.device_profile,
                'device_id': self.device_id,
                'start_epoch': start_ep,
                'min_frechet_vs_history_m': round(best_min_d, 2) if run_idx > 0 else None,
            }
            series.append({'points': pts, 'meta': meta, 'start_epoch': start_ep})
        return series


def load_source_points(path):
    """加载来源轨迹（用于把真实运动纹理叠加到合成轨迹上）。

    支持：GeoJSON LineString/MultiLineString/FeatureCollection、任务打点
    （{"data": {"pointsList": [{"point": "lon,lat"}, ...]}}）、裸坐标列表
    （[[lon,lat], ...] 或 ["lon,lat", ...]）。
    """
    import json as _json
    with open(path, encoding='utf-8-sig') as f:
        raw = _json.load(f)
    out = []

    def _push(p):
        if isinstance(p, (list, tuple)) and len(p) >= 2:
            try:
                out.append((float(p[0]), float(p[1])))
            except (TypeError, ValueError):
                pass
        elif isinstance(p, str) and ',' in p:
            try:
                a, b = p.split(',')[:2]
                out.append((float(a), float(b)))
            except ValueError:
                pass

    def _walk_geo(obj):
        if not isinstance(obj, dict):
            return
        t = obj.get('type')
        if t == 'FeatureCollection':
            for f in obj.get('features') or []:
                _walk_geo(f)
        elif t == 'Feature':
            _walk_geo(obj.get('geometry'))
        elif t == 'GeometryCollection':
            for g in obj.get('geometries') or []:
                _walk_geo(g)
        elif t in ('LineString', 'MultiLineString'):
            coords = obj.get('coordinates') or []
            if t == 'LineString':
                for c in coords:
                    _push(c)
            else:
                for line in coords:
                    for c in line:
                        _push(c)

    if isinstance(raw, dict) and raw.get('type'):
        _walk_geo(raw)
    elif isinstance(raw, dict):
        pts = ((raw.get('data') or {}).get('pointsList')
               or raw.get('pointsList') or raw.get('points') or [])
        for item in pts:
            _push(item.get('point') if isinstance(item, dict) else item)
    elif isinstance(raw, list):
        for item in raw:
            _push(item)
    return out


def _loop_phase(xy):
    """极角 unwrap：返回 (phase∈[0,1), q=连续圈坐标, xy, 中心)。"""
    cx = sum(p[0] for p in xy) / len(xy)
    cy = sum(p[1] for p in xy) / len(xy)
    th = [math.atan2(p[1] - cy, p[0] - cx) for p in xy]
    un = [th[0]]
    for v in th[1:]:
        d = v - un[-1]
        while d > math.pi:
            d -= 2 * math.pi
        while d < -math.pi:
            d += 2 * math.pi
        un.append(un[-1] + d)
    q = [(u - un[0]) / (2 * math.pi) for u in un]
    if q[-1] < 0:
        q = [-v for v in q]
    phase = [(ang / (2 * math.pi)) % 1.0 for ang in th]
    return phase, q, xy, (cx, cy)


def _smooth_list(arr, win=5, periodic=True):
    n = len(arr)
    if n < 3:
        return arr[:]
    w = max(3, int(win) | 1)
    half = w // 2
    out = []
    for i in range(n):
        if periodic:
            vals = [arr[(i + k) % n] for k in range(-half, half + 1)]
        else:
            vals = [arr[min(n - 1, max(0, i + k))] for k in range(-half, half + 1)]
        out.append(sum(vals) / len(vals))
    return out


def _source_residual_laps(source_ll):
    """把来源轨迹拆成「按圈相位基准圈形 + 每圈残差表」，返回 (lap_tables, n_laps, anchor)。"""
    lon0, lat0 = source_ll[0]
    xy = [_proj(p, lon0, lat0) for p in source_ll]
    phase, q, xy, _ = _loop_phase(xy)
    n_laps = max(1, int(math.ceil(q[-1])))
    bins = 96
    bx = [0.0] * bins
    by = [0.0] * bins
    cnt = [0] * bins
    for (x, y), ph in zip(xy, phase):
        b = int(ph * bins) % bins
        bx[b] += x
        by[b] += y
        cnt[b] += 1
    good = [b for b in range(bins) if cnt[b]]
    if len(good) < 8:
        return [], 0, (lon0, lat0)
    for b in range(bins):
        if cnt[b]:
            bx[b] /= cnt[b]
            by[b] /= cnt[b]
    for b in range(bins):
        if not cnt[b]:
            lo = max([g for g in good if g < b], default=good[-1] - bins)
            hi = min([g for g in good if g > b], default=good[0] + bins)
            f = (b - lo) / max(1e-9, (hi - lo))
            bx[b] = bx[lo % bins] + (bx[hi % bins] - bx[lo % bins]) * f
            by[b] = by[lo % bins] + (by[hi % bins] - by[lo % bins]) * f
    # 每圈残差
    lap_tables = [[] for _ in range(n_laps)]
    for (x, y), ph, qq in zip(xy, phase, q):
        k = min(n_laps - 1, max(0, int(math.floor(qq))))
        b = int(ph * bins) % bins
        lap_tables[k].append((ph, x - bx[b], y - by[b]))
    for k, tab in enumerate(lap_tables):
        tab.sort(key=lambda t: t[0])
        if len(tab) >= 5:
            ph = [t[0] for t in tab]
            rx = _smooth_list([t[1] for t in tab], 5, periodic=False)
            ry = _smooth_list([t[2] for t in tab], 5, periodic=False)
            lap_tables[k] = list(zip(ph, rx, ry))
    return lap_tables, n_laps, (lon0, lat0)


def _interp_lap(tab, ph):
    """在单圈残差表上按相位插值（首尾用端点值，避免跨圈跳变）。"""
    if not tab:
        return 0.0, 0.0
    ph = min(1.0, max(0.0, ph))
    if ph <= tab[0][0]:
        return tab[0][1], tab[0][2]
    if ph >= tab[-1][0]:
        return tab[-1][1], tab[-1][2]
    lo, hi = 0, len(tab) - 1
    while lo < hi - 1:
        mid = (lo + hi) // 2
        if tab[mid][0] <= ph:
            lo = mid
        else:
            hi = mid
    a, b = tab[lo], tab[hi]
    span = b[0] - a[0]
    f = 0.0 if span <= 1e-9 else (ph - a[0]) / span
    return a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f


def apply_source_texture(points, source_ll, scale=1.0, window=5):
    """把来源真实轨迹的「逐圈换道/切弯 + GPS 抖动」按圈相位叠加到合成轨迹。

    - 残差 = 来源点 - 其自身按相位中位基准圈形（保留每圈车道差与圈内漂移）；
    - 目标第 k 圈对齐来源第 round(k*源圈数/目标圈数) 圈，避免跨圈跳变；
    - 只改经纬度，不改 runTime/runStep/runMileage。
    """
    if not points or len(source_ll) < 8 or scale <= 0:
        return points
    lap_tables, n_src_laps, (slon0, slat0) = _source_residual_laps(source_ll)
    if not lap_tables:
        return points
    lon0, lat0 = points[0]['lng'], points[0]['lat']
    P = [_proj((p['lng'], p['lat']), lon0, lat0) for p in points]
    phase, q, _, _ = _loop_phase(P)
    n_tgt_laps = max(1, int(math.ceil(q[-1])))
    out = []
    for i, p in enumerate(points):
        tk = min(n_tgt_laps - 1, max(0, int(math.floor(q[i]))))
        sk = min(n_src_laps - 1, max(0, int(round(tk * n_src_laps / float(n_tgt_laps)))))
        rx, ry = _interp_lap(lap_tables[sk], phase[i])
        rx = max(-8.0, min(8.0, rx))
        ry = max(-8.0, min(8.0, ry))
        out.append(dict(
            p, lng=_inv(P[i][0] + scale * rx, P[i][1] + scale * ry, lon0, lat0)[0],
            lat=_inv(P[i][0] + scale * rx, P[i][1] + scale * ry, lon0, lat0)[1]))
    return out


def to_geojson(points, path):
    coords = [[p['lng'], p['lat']] for p in points]
    gj = {'type': 'FeatureCollection', 'features': [{
        'type': 'Feature', 'properties': {},
        'geometry': {'type': 'LineString', 'coordinates': coords}}]}
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(gj, f, ensure_ascii=False)
