#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""校园 OSM 路网解析与建筑/水体避障闭合路径规划器（纯标准库实现）。

功能：
  1. wgs84_to_gcj02(): 将 OSM 原始 WGS-84 坐标解析转换为高德 GCJ-02 坐标系；
  2. CampusRoadGraph: 从 OSM XML 提取步行/校园道路网与建筑/水体多边形障碍物，
     自动细分长路段并桥接路口微缝隙，剔除穿障边；
  3. plan_constrained_loop(): 在围栏 bounds 内、避开所有建筑/水体障碍，求解经过所有打卡点
     （支持 T4 顺序约束与 T1/T3 2-opt TSPN）的闭合巡游参考轨迹。
"""
import heapq
import math
import random
import xml.etree.ElementTree as ET

# 与 route 同一来源：赤道半径导出米/度；经度方向再乘 cos(lat)
EARTH_R_EQUATOR_M = 6378137.0
M_PER_DEG = math.pi * EARTH_R_EQUATOR_M / 180.0
WGS84_LAT_M = M_PER_DEG
WGS84_LON_M = M_PER_DEG


# ---------------------------------------------------------------- 坐标系转换 (WGS-84 -> GCJ-02)
def _out_of_china(lon, lat):
    return not (72.004 <= lon <= 137.8347 and 0.8293 <= lat <= 55.8271)


def _transform_lat(x, y):
    ret = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * math.sqrt(abs(x))
    ret += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(y * math.pi) + 40.0 * math.sin(y / 3.0 * math.pi)) * 2.0 / 3.0
    ret += (160.0 * math.sin(y / 12.0 * math.pi) + 320.0 * math.sin(y * math.pi / 30.0)) * 2.0 / 3.0
    return ret


def _transform_lon(x, y):
    ret = 300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * math.sqrt(abs(x))
    ret += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(x * math.pi) + 40.0 * math.sin(x / 3.0 * math.pi)) * 2.0 / 3.0
    ret += (150.0 * math.sin(x / 12.0 * math.pi) + 300.0 * math.sin(x / 30.0 * math.pi)) * 2.0 / 3.0
    return ret


def wgs84_to_gcj02(lon, lat):
    """WGS-84 (OSM) -> GCJ-02 (高德/云运动)。"""
    if _out_of_china(lon, lat):
        return (lon, lat)
    a = 6378245.0
    ee = 0.00669342162296594323
    dlat = _transform_lat(lon - 105.0, lat - 35.0)
    dlon = _transform_lon(lon - 105.0, lat - 35.0)
    radlat = lat / 180.0 * math.pi
    magic = math.sin(radlat)
    magic = 1.0 - ee * magic * magic
    sqrtmagic = math.sqrt(magic)
    dlat = (dlat * 180.0) / ((a * (1.0 - ee)) / (magic * sqrtmagic) * math.pi)
    dlon = (dlon * 180.0) / (a / sqrtmagic * math.cos(radlat) * math.pi)
    return (lon + dlon, lat + dlat)


# ---------------------------------------------------------------- 基础几何
def dist_m(a, b):
    dlat = (b[1] - a[1]) * WGS84_LAT_M
    dlon = (b[0] - a[0]) * WGS84_LON_M * math.cos(math.radians((a[1] + b[1]) * 0.5))
    return math.hypot(dlat, dlon)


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


def _bbox(ring):
    xs = [p[0] for p in ring]
    ys = [p[1] for p in ring]
    return (min(xs), min(ys), max(xs), max(ys))


def _on_segment(p, q, r):
    return (min(p[0], r[0]) - 1e-12 <= q[0] <= max(p[0], r[0]) + 1e-12
            and min(p[1], r[1]) - 1e-12 <= q[1] <= max(p[1], r[1]) + 1e-12)


def _segments_intersect(a, b, c, d):
    """二维闭线段 ab 与 cd 相交判定（含端点碰线与共线重叠）。"""
    if max(a[0], b[0]) < min(c[0], d[0]) or max(c[0], d[0]) < min(a[0], b[0]):
        return False
    if max(a[1], b[1]) < min(c[1], d[1]) or max(c[1], d[1]) < min(a[1], b[1]):
        return False

    def _ccw(p1, p2, p3):
        return (p2[0] - p1[0]) * (p3[1] - p1[1]) - (p2[1] - p1[1]) * (p3[0] - p1[0])

    d1 = _ccw(c, d, a)
    d2 = _ccw(c, d, b)
    d3 = _ccw(a, b, c)
    d4 = _ccw(a, b, d)
    if ((d1 > 0 and d2 < 0) or (d1 < 0 and d2 > 0)) and ((d3 > 0 and d4 < 0) or (d3 < 0 and d4 > 0)):
        return True
    eps = 1e-14
    if abs(d1) <= eps and _on_segment(c, a, d):
        return True
    if abs(d2) <= eps and _on_segment(c, b, d):
        return True
    if abs(d3) <= eps and _on_segment(a, c, b):
        return True
    if abs(d4) <= eps and _on_segment(a, d, b):
        return True
    return False


def _seg_dist_m(p, a, b):
    k = WGS84_LON_M * math.cos(math.radians(p[1]))
    ax, ay = (a[0] - p[0]) * k, (a[1] - p[1]) * WGS84_LAT_M
    bx, by = (b[0] - p[0]) * k, (b[1] - p[1]) * WGS84_LAT_M
    dx, dy = bx - ax, by - ay
    if dx == 0.0 and dy == 0.0:
        return math.hypot(ax, ay)
    t = max(0.0, min(1.0, -(ax * dx + ay * dy) / (dx * dx + dy * dy)))
    return math.hypot(ax + t * dx, ay + t * dy)


def _polygon_clearance_m(p, ring):
    """点 p 到障碍多边形边界的最近距离（若在内部则 <= 0）。"""
    if point_in_polygon(p, ring):
        return -min(_seg_dist_m(p, ring[i], ring[(i + 1) % len(ring)]) for i in range(len(ring)))
    return min(_seg_dist_m(p, ring[i], ring[(i + 1) % len(ring)]) for i in range(len(ring)))


WALKABLE_HIGHWAYS = {
    'footway', 'pedestrian', 'path', 'steps', 'cycleway', 'service',
    'residential', 'tertiary', 'unclassified', 'living_street', 'track',
}


class CampusRoadGraph:
    """校园 OSM 可通行路网与建筑/水体障碍图。"""

    OBS_GRID_DEG = 0.0008  # ≈80m 网格：障碍物 bbox 预索引，运行时只查邻近格

    def __init__(self, nodes_ll, adj, obstacles, obstacle_bboxes):
        self.nodes = nodes_ll          # [(lon, lat), ...]
        self.adj = adj                 # {u: [(v, dist_m), ...]}
        self.obstacles = obstacles     # [[(lon, lat), ...], ...]
        self.obstacle_bboxes = obstacle_bboxes
        self._obs_grid = {}
        cell = self.OBS_GRID_DEG
        for idx, (x0, y0, x1, y1) in enumerate(obstacle_bboxes):
            for gx in range(int(math.floor(x0 / cell)), int(math.floor(x1 / cell)) + 1):
                for gy in range(int(math.floor(y0 / cell)), int(math.floor(y1 / cell)) + 1):
                    self._obs_grid.setdefault((gx, gy), []).append(idx)

    def _obs_candidates(self, x0, y0, x1, y1):
        """返回与查询 bbox 可能相交的障碍物下标集合（网格索引）。"""
        cell = self.OBS_GRID_DEG
        out = set()
        for gx in range(int(math.floor(x0 / cell)), int(math.floor(x1 / cell)) + 1):
            for gy in range(int(math.floor(y0 / cell)), int(math.floor(y1 / cell)) + 1):
                out.update(self._obs_grid.get((gx, gy), ()))
        return out

    @classmethod
    def from_osm_xml(cls, xml_path, convert_to_gcj02=True, bbox_pad_m=150.0, bounds=None):
        tree = ET.parse(xml_path)
        root = tree.getroot()
        raw_nodes = {}
        for nd in root.findall('node'):
            lon = float(nd.attrib['lon'])
            lat = float(nd.attrib['lat'])
            if convert_to_gcj02:
                lon, lat = wgs84_to_gcj02(lon, lat)
            raw_nodes[nd.attrib['id']] = (lon, lat)

        # 可选空间裁剪框
        clip = None
        if bounds:
            bx0, by0, bx1, by1 = _bbox(bounds)
            pad_lat = bbox_pad_m / WGS84_LAT_M
            pad_lon = bbox_pad_m / (WGS84_LON_M * math.cos(math.radians(0.5 * (by0 + by1))))
            clip = (bx0 - pad_lon, by0 - pad_lat, bx1 + pad_lon, by1 + pad_lat)

        polylines = []
        obstacles = []
        obstacle_bboxes = []
        for way in root.findall('way'):
            tags = {t.attrib['k']: t.attrib['v'] for t in way.findall('tag')}
            pts = [raw_nodes[nd.attrib['ref']] for nd in way.findall('nd') if nd.attrib['ref'] in raw_nodes]
            if len(pts) < 2:
                continue
            if clip is not None:
                wx0, wy0, wx1, wy1 = _bbox(pts)
                if wx1 < clip[0] or wx0 > clip[2] or wy1 < clip[1] or wy0 > clip[3]:
                    continue

            is_obs = (
                ('building' in tags and tags['building'] != 'no')
                or tags.get('natural') in ('water', 'wetland')
                or ('water' in tags)
                or tags.get('landuse') in ('reservoir', 'basin')
            )
            if is_obs and len(pts) >= 3:
                ring = pts[:-1] if pts[0] == pts[-1] else pts
                if len(ring) >= 3:
                    obstacles.append(ring)
                    obstacle_bboxes.append(_bbox(ring))
            elif tags.get('highway') in WALKABLE_HIGHWAYS:
                polylines.append(pts)

        # relation type=multipolygon：建筑天井/带岛水体常以 relation 表达，旧版完全漏解析。
        # 这里按成员 way 拼环：outer 作为障碍环；inner（天井/岛）保守地也按障碍处理（宁绕不漏）。
        way_pts = {}
        for way in root.findall('way'):
            wid = way.attrib.get('id')
            pts_w = [raw_nodes[nd.attrib['ref']] for nd in way.findall('nd') if nd.attrib['ref'] in raw_nodes]
            if wid and len(pts_w) >= 2:
                way_pts[wid] = pts_w
        for rel in root.findall('relation'):
            rtags = {t.attrib['k']: t.attrib['v'] for t in rel.findall('tag')}
            if rtags.get('type') != 'multipolygon':
                continue
            member_rings = []
            for mem in rel.findall('member'):
                if mem.attrib.get('type') != 'way':
                    continue
                pts_m = way_pts.get(mem.attrib.get('ref'))
                if not pts_m:
                    continue
                ring = pts_m[:-1] if pts_m[0] == pts_m[-1] else pts_m
                if len(ring) >= 3:
                    member_rings.append((mem.attrib.get('role') or 'outer', ring))
            for role, ring in member_rings:
                if clip is not None:
                    wx0, wy0, wx1, wy1 = _bbox(ring)
                    if wx1 < clip[0] or wx0 > clip[2] or wy1 < clip[1] or wy0 > clip[3]:
                        continue
                if role == 'outer' or role == 'inner':
                    obstacles.append(ring)
                    obstacle_bboxes.append(_bbox(ring))

        # 构建节点与细分边（步长 <= 10m）
        nodes = []
        node_map = {}
        edges_raw = []

        def _get_or_add(p):
            key = (round(p[0], 7), round(p[1], 7))
            idx = node_map.get(key)
            if idx is None:
                idx = len(nodes)
                nodes.append(p)
                node_map[key] = idx
            return idx

        for pl in polylines:
            sub_pts = [pl[0]]
            for a, b in zip(pl, pl[1:]):
                d = dist_m(a, b)
                if d > 10.0:
                    k = int(math.ceil(d / 10.0))
                    for m in range(1, k):
                        f = m / k
                        sub_pts.append((a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f))
                sub_pts.append(b)
            for a, b in zip(sub_pts, sub_pts[1:]):
                u = _get_or_add(a)
                v = _get_or_add(b)
                if u != v:
                    edges_raw.append((u, v))

        # 空间哈希桥接路口微缝隙（< 4.5m 近邻连接）
        if nodes:
            lat_ref = sum(p[1] for p in nodes) / len(nodes)
            cell_lon = 5.0 / (WGS84_LON_M * math.cos(math.radians(lat_ref)))
            cell_lat = 5.0 / WGS84_LAT_M
            grid = {}
            for idx, (lo, la) in enumerate(nodes):
                gx, gy = int(lo / cell_lon), int(la / cell_lat)
                grid.setdefault((gx, gy), []).append(idx)
            for idx, p in enumerate(nodes):
                gx, gy = int(p[0] / cell_lon), int(p[1] / cell_lat)
                for dx in (-1, 0, 1):
                    for dy in (-1, 0, 1):
                        for j in grid.get((gx + dx, gy + dy), ()):
                            if j > idx and dist_m(p, nodes[j]) <= 4.5:
                                edges_raw.append((idx, j))

        # 构建临接表，过滤落入或穿过障碍的边
        adj = {i: [] for i in range(len(nodes))}
        seen_edge = set()
        valid_node = [not cls._point_in_any_obs(p, obstacles, obstacle_bboxes) for p in nodes]
        for u, v in edges_raw:
            if not (valid_node[u] and valid_node[v]):
                continue
            pair = (min(u, v), max(u, v))
            if pair in seen_edge:
                continue
            seen_edge.add(pair)
            if cls._seg_in_any_obs(nodes[u], nodes[v], obstacles, obstacle_bboxes):
                continue
            d = dist_m(nodes[u], nodes[v])
            adj[u].append((v, d))
            adj[v].append((u, d))
        return cls(nodes, adj, obstacles, obstacle_bboxes)

    @staticmethod
    def _point_in_any_obs(p, obstacles, obstacle_bboxes, pad_deg=0.0):
        x, y = p
        for ring, (x0, y0, x1, y1) in zip(obstacles, obstacle_bboxes):
            if x0 - pad_deg <= x <= x1 + pad_deg and y0 - pad_deg <= y <= y1 + pad_deg:
                if point_in_polygon(p, ring):
                    return True
        return False

    @staticmethod
    def _seg_in_any_obs(a, b, obstacles, obstacle_bboxes):
        x0, x1 = min(a[0], b[0]), max(a[0], b[0])
        y0, y1 = min(a[1], b[1]), max(a[1], b[1])
        mid = (0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1]))
        for ring, (ox0, oy0, ox1, oy1) in zip(obstacles, obstacle_bboxes):
            if x1 < ox0 or x0 > ox1 or y1 < oy0 or y0 > oy1:
                continue
            if point_in_polygon(a, ring) or point_in_polygon(b, ring) or point_in_polygon(mid, ring):
                return True
            n = len(ring)
            for i in range(n):
                if _segments_intersect(a, b, ring[i], ring[(i + 1) % n]):
                    return True
        return False

    def point_hits_obstacle(self, p):
        for idx in self._obs_candidates(p[0], p[1], p[0], p[1]):
            if point_in_polygon(p, self.obstacles[idx]):
                return True
        return False

    def segment_hits_obstacle(self, a, b):
        x0, x1 = min(a[0], b[0]), max(a[0], b[0])
        y0, y1 = min(a[1], b[1]), max(a[1], b[1])
        mid = (0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1]))
        for idx in self._obs_candidates(x0, y0, x1, y1):
            ring = self.obstacles[idx]
            ox0, oy0, ox1, oy1 = self.obstacle_bboxes[idx]
            if x1 < ox0 or x0 > ox1 or y1 < oy0 or y0 > oy1:
                continue
            if (point_in_polygon(a, ring) or point_in_polygon(b, ring)
                    or point_in_polygon(mid, ring)):
                return True
            n = len(ring)
            for i in range(n):
                if _segments_intersect(a, b, ring[i], ring[(i + 1) % n]):
                    return True
        return False

    def _dijkstra(self, start, allowed_nodes, extra_adj=None, goal=None):
        dist = {start: 0.0}
        prev = {}
        pq = [(0.0, start)]
        while pq:
            d, u = heapq.heappop(pq)
            if d > dist[u]:
                continue
            if goal is not None and u == goal:
                break
            nbrs = list(self.adj.get(u, ()))
            if extra_adj and u in extra_adj:
                nbrs.extend(extra_adj[u])
            for v, w in nbrs:
                if v not in allowed_nodes:
                    continue
                nd = d + w
                if nd < dist.get(v, 1e18):
                    dist[v] = nd
                    prev[v] = u
                    heapq.heappush(pq, (nd, v))
        return dist, prev

    @staticmethod
    def _reconstruct(prev, start, goal):
        if start == goal:
            return [start]
        if goal not in prev:
            return None
        path = [goal]
        cur = goal
        while cur != start:
            cur = prev[cur]
            path.append(cur)
        path.reverse()
        return path

    def plan_constrained_loop(self, bounds, checkpoints, target_m, card_range_m=20.0,
                              ordered=False, seed=0, route_diversity=0.65,
                              cp_eccentricity=0.55, via_points=None, end_point=None):
        """在围栏 bounds 内规划无穿墙的多圈差异化巡游路线（支持跨圈异路排斥、打卡偏心擦边、途经点与收尾终点）。"""
        if len(checkpoints) < 2:
            raise ValueError('至少需要 2 个打卡点规划路网闭环')
        allowed = {
            i for i, p in enumerate(self.nodes)
            if self.adj.get(i) and point_in_polygon(p, bounds)
        }
        if len(allowed) < 3:
            raise ValueError('围栏内 OSM 可通行路网节点不足')

        diversity = max(0.0, min(1.0, float(route_diversity)))
        ecc = max(0.0, min(0.85, float(cp_eccentricity)))
        rng = random.Random(int(seed) ^ 0x5A17C3)

        nodes_ext = list(self.nodes)
        extra_adj = {}

        def _snap_or_bridge(pt, prefer_ecc=0.0):
            cands = sorted(allowed, key=lambda idx: dist_m(pt, nodes_ext[idx]))
            anchor = cands[0]
            if dist_m(pt, nodes_ext[anchor]) <= card_range_m * 0.65:
                pool = [u for u in cands if dist_m(pt, nodes_ext[u]) <= max(3.5, card_range_m * 0.78)]
                return anchor, (pool or [anchor])
            cand_links = []
            for u in cands[:8]:
                if not self.segment_hits_obstacle(pt, nodes_ext[u]):
                    cand_links.append((u, dist_m(pt, nodes_ext[u])))
                    if len(cand_links) >= 3:
                        break
            if not cand_links:
                return anchor, [anchor]
            new_idx = len(nodes_ext)
            nodes_ext.append(pt)
            allowed.add(new_idx)
            for u, d in cand_links:
                extra_adj.setdefault(new_idx, []).append((u, d))
                extra_adj.setdefault(u, []).append((new_idx, d))
            return new_idx, [new_idx]

        cp_nodes = []
        cp_pools = []
        for cp in checkpoints:
            anc, pool = _snap_or_bridge(cp, prefer_ecc=ecc)
            cp_nodes.append(anc)
            cp_pools.append(pool)

        via_nodes = []
        for vp in (via_points or []):
            try:
                v_anc, _ = _snap_or_bridge(tuple(map(float, vp[:2])))
                if v_anc not in cp_nodes:
                    via_nodes.append(v_anc)
            except Exception:
                pass

        end_node = None
        if end_point is not None:
            try:
                end_node, _ = _snap_or_bridge(tuple(map(float, end_point[:2])))
            except Exception:
                end_node = None

        def _dijk_weighted(s, edge_usage=None, lap_seed=0, avoid_nodes=None, goal=None):
            dist = {s: 0.0}
            prev = {}
            pq = [(0.0, s)]
            while pq:
                d, u = heapq.heappop(pq)
                if d > dist[u]:
                    continue
                if goal is not None and u == goal:
                    break
                nbrs = list(self.adj.get(u, ())) + extra_adj.get(u, [])
                for v, w in nbrs:
                    if v not in allowed:
                        continue
                    mult = 1.0
                    if diversity > 1e-3:
                        mx = 0.5 * (nodes_ext[u][0] + nodes_ext[v][0])
                        my = 0.5 * (nodes_ext[u][1] + nodes_ext[v][1])
                        wave = math.sin(mx * 14000.0 + (lap_seed % 97) * 0.73) * math.cos(my * 14000.0 + (lap_seed % 53) * 1.13)
                        pair = (min(u, v), max(u, v))
                        used = edge_usage.get(pair, 0) if edge_usage else 0
                        mult = (1.0 + 0.34 * diversity * (0.5 + 0.5 * wave)) * (1.0 + 1.45 * diversity * used)
                    pen = 5000.0 if (avoid_nodes and v in avoid_nodes) else 0.0
                    nd = d + w * mult + pen
                    if nd < dist.get(v, 1e18):
                        dist[v] = nd
                        prev[v] = u
                        heapq.heappush(pq, (nd, v))
            return dist, prev

        # 基础全对最短路，求解基线巡游访问序
        k = len(cp_nodes)
        sp_cache = [_dijk_weighted(cp_nodes[i]) for i in range(k)]
        dmat = [[1e18] * k for _ in range(k)]
        for i in range(k):
            dist_i, _ = sp_cache[i]
            for j in range(k):
                dmat[i][j] = dist_i.get(cp_nodes[j], 1e18)

        if ordered:
            order = list(range(k))
        else:
            best_order = None
            best_cost = float('inf')
            for s0 in range(k):
                rem = set(range(k)) - {s0}
                cur_ord = [s0]
                while rem:
                    nxt = min(rem, key=lambda j: dmat[cur_ord[-1]][j])
                    cur_ord.append(nxt)
                    rem.remove(nxt)
                improved = True
                while improved:
                    improved = False
                    for i in range(1, k - 1):
                        for j in range(i + 1, k):
                            a, b = cur_ord[i - 1], cur_ord[i]
                            c, d = cur_ord[j], cur_ord[(j + 1) % k]
                            if dmat[a][c] + dmat[b][d] + 1e-6 < dmat[a][b] + dmat[c][d]:
                                cur_ord[i:j + 1] = reversed(cur_ord[i:j + 1])
                                improved = True
                cost = sum(dmat[cur_ord[i]][cur_ord[(i + 1) % k]] for i in range(k))
                if cost < best_cost:
                    best_cost = cost
                    best_order = cur_ord
            if best_order is None or not math.isfinite(best_cost) or best_cost >= 1e17:
                raise ValueError('OSM 路网打卡点之间不连通')
            order = best_order
            if seed and len(order) > 1:
                rot_k = rng.randrange(len(order))
                order = order[rot_k:] + order[:rot_k]

        # 计算基线单圈周长以确定循环圈数
        base_loop = []
        for idx_i in range(k):
            u_idx = order[idx_i]
            v_idx = order[(idx_i + 1) % k]
            seg_nodes = self._reconstruct(sp_cache[u_idx][1], cp_nodes[u_idx], cp_nodes[v_idx])
            if seg_nodes is None:
                raise ValueError('OSM 路网在打卡点 %d -> %d 之间不连通或被障碍完全阻隔' % (u_idx, v_idx))
            pts_seg = [nodes_ext[nid] for nid in seg_nodes]
            base_loop.extend(pts_seg[1:] if base_loop else pts_seg)
        if len(base_loop) < 3:
            raise ValueError('OSM 规划单圈节点不足')
        if base_loop[0] != base_loop[-1]:
            base_loop.append(base_loop[0])
        one_len = sum(dist_m(a, b) for a, b in zip(base_loop, base_loop[1:]))
        if one_len < 15.0:
            raise ValueError('OSM 规划单圈周长过短: %.1fm' % one_len)

        # 仅保留与基线主闭环连通的候选点（防止局部孤立院落节点导致多圈规划断连）
        main_comp = set(sp_cache[0][0].keys())
        cp_pools = [([u for u in pool if u in main_comp] or [cp_nodes[i]]) for i, pool in enumerate(cp_pools)]
        via_nodes = [vn for vn in via_nodes if vn in main_comp]
        if end_node is not None and end_node not in main_comp:
            cand_end_main = sorted(main_comp, key=lambda idx: dist_m(end_point, nodes_ext[idx]))
            end_node = cand_end_main[0] if cand_end_main else None

        def _pick_cp_node(cp_idx, cp_ll):
            pool = cp_pools[cp_idx]
            if ecc <= 1e-3 or len(pool) <= 1:
                return cp_nodes[cp_idx]
            tgt_r = ecc * card_range_m * rng.uniform(0.30, 0.72)
            scored = sorted(pool, key=lambda nid: abs(dist_m(cp_ll, nodes_ext[nid]) - tgt_r))
            top_m = max(1, min(len(scored), int(1 + ecc * 4)))
            return rng.choice(scored[:top_m])

        # 逐圈独立规划：累计边使用频次 edge_usage，使多圈主动避开前圈路段，并可安全插入 via_points 与 end_point
        laps = max(1, int(math.ceil((target_m * 1.15) / one_len)))
        edge_usage = {}
        full = []
        full_nodes = []
        prev_exit_node = None
        last_req_cp_idx = 0

        for lap_idx in range(laps):
            lap_seed = (int(seed) + lap_idx * 7919) & 0x7FFFFFFF
            lap_order = list(order)
            if (not ordered) and diversity > 0.25 and lap_idx > 0 and len(lap_order) > 2:
                shift = rng.randrange(len(lap_order))
                lap_order = lap_order[shift:] + lap_order[:shift]
            targets = [_pick_cp_node(idx_c, checkpoints[idx_c]) for idx_c in lap_order]

            # 在首圈插入自定义途经点：复用无向最短路 d_v 计算真实 detour，不损坏 T4 顺序
            if via_nodes and lap_idx == 0:
                sp_via = {vn: _dijk_weighted(vn, lap_seed=lap_seed)[0] for vn in via_nodes}
                for vn in via_nodes:
                    d_v = sp_via[vn]
                    best_pos = len(targets)
                    best_det = float('inf')
                    for pos in range(len(targets)):
                        ua = targets[pos]
                        ub = targets[(pos + 1) % len(targets)]
                        du = d_v.get(ua, 1e18)
                        dv = d_v.get(ub, 1e18)
                        d_ab = dist_m(nodes_ext[ua], nodes_ext[ub])
                        det = du + dv - d_ab
                        if det < best_det:
                            best_det = det
                            best_pos = pos + 1
                    targets.insert(best_pos, vn)

            seq = list(targets) + [targets[0]]
            if prev_exit_node is not None and prev_exit_node != seq[0]:
                seq = [prev_exit_node] + seq

            lap_nodes = []
            for s_i in range(len(seq) - 1):
                u_n, v_n = seq[s_i], seq[s_i + 1]
                avoid_set = None
                if ordered and s_i < len(targets):
                    avoid_set = {t_n for t_n in targets[s_i + 2:]} if (s_i + 2 < len(targets)) else None
                _, prev_map = _dijk_weighted(
                    u_n, edge_usage=edge_usage, lap_seed=lap_seed + s_i * 131,
                    avoid_nodes=avoid_set, goal=v_n,
                )
                seg_n = self._reconstruct(prev_map, u_n, v_n)
                if seg_n is None:
                    _, prev_fb = _dijk_weighted(u_n, goal=v_n)
                    seg_n = self._reconstruct(prev_fb, u_n, v_n)
                if seg_n is None:
                    raise ValueError('OSM 路网多圈规划路径不连通')
                lap_nodes.extend(seg_n[1:] if lap_nodes else seg_n)
                if lap_idx == 0 and s_i < len(targets) - 1:
                    last_req_cp_idx = max(last_req_cp_idx, len(lap_nodes) - 1)
                for a_n, b_n in zip(seg_n, seg_n[1:]):
                    pair = (min(a_n, b_n), max(a_n, b_n))
                    edge_usage[pair] = edge_usage.get(pair, 0) + 1

            prev_exit_node = lap_nodes[-1]
            add_nodes = lap_nodes[1:] if full_nodes else lap_nodes
            full_nodes.extend(add_nodes)
            full.extend(nodes_ext[nid] for nid in add_nodes)

        # 若因某圈抽样较短导致总长未达标，再补一圈以确保足够覆盖里程与终点引线
        extra_lap = 0
        while sum(dist_m(a_p, b_p) for a_p, b_p in zip(full, full[1:])) < target_m * 1.12 and extra_lap < 3:
            extra_lap += 1
            lap_seed = (int(seed) + (laps + extra_lap) * 7919) & 0x7FFFFFFF
            targets = [_pick_cp_node(idx_c, checkpoints[idx_c]) for idx_c in order]
            seq = ([prev_exit_node] if (prev_exit_node is not None and prev_exit_node != targets[0]) else []) + targets + [targets[0]]
            lap_nodes = []
            for s_i in range(len(seq) - 1):
                _, prev_map = _dijk_weighted(seq[s_i], edge_usage=edge_usage, lap_seed=lap_seed + s_i * 131, goal=seq[s_i + 1])
                seg_n = self._reconstruct(prev_map, seq[s_i], seq[s_i + 1])
                if seg_n is None:
                    _, prev_fb = _dijk_weighted(seq[s_i], goal=seq[s_i + 1])
                    seg_n = self._reconstruct(prev_fb, seq[s_i], seq[s_i + 1])
                if seg_n is None:
                    break
                lap_nodes.extend(seg_n[1:] if lap_nodes else seg_n)
            if not lap_nodes:
                break
            prev_exit_node = lap_nodes[-1]
            full_nodes.extend(lap_nodes[1:])
            full.extend(nodes_ext[nid] for nid in lap_nodes[1:])

        # 若未固定终点，收尾连回首节点形成无跳变真闭环
        if end_node is None and full_nodes and full_nodes[-1] != full_nodes[0]:
            _, prev_close = self._dijkstra(full_nodes[-1], allowed, extra_adj=extra_adj, goal=full_nodes[0])
            seg_close = self._reconstruct(prev_close, full_nodes[-1], full_nodes[0])
            if seg_close and len(seg_close) >= 2:
                full_nodes.extend(seg_close[1:])
                full.extend(nodes_ext[nid] for nid in seg_close[1:])

        # 若指定收尾终点 end_point：在覆盖全部打卡点且全长接近 target_m 时精确截断并接入无障碍终点路网引线
        if end_node is not None and len(full) >= 4:
            dist_from_end, _ = self._dijkstra(end_node, allowed, extra_adj=extra_adj)
            cum_f = [0.0]
            for a_p, b_p in zip(full, full[1:]):
                cum_f.append(cum_f[-1] + dist_m(a_p, b_p))
            best_cand = None
            target_osm_s = target_m * 0.99
            min_ci = min(last_req_cp_idx, len(full) - 1)
            for ci in range(min_ci, len(full)):
                if cum_f[ci] < max(one_len * 0.45, target_m * 0.50) or cum_f[ci] > target_m * 1.05:
                    continue
                u_cut = full_nodes[ci]
                d_to_e = dist_from_end.get(u_cut, 1e18)
                if d_to_e >= 1e17:
                    continue
                tot_est = cum_f[ci] + d_to_e
                if tot_est >= target_osm_s - 12.0:
                    score = abs(tot_est - (target_osm_s + 8.0))
                    if best_cand is None or score < best_cand[0]:
                        best_cand = (score, ci, u_cut)
            if best_cand is not None:
                _, cut_idx, u_cut = best_cand
                _, prev_end = self._dijkstra(u_cut, allowed, extra_adj=extra_adj, goal=end_node)
                seg_end = self._reconstruct(prev_end, u_cut, end_node)
                if seg_end:
                    tail_pts = [nodes_ext[nid] for nid in seg_end]
                    end_ll = tuple(map(float, end_point[:2]))
                    if dist_m(tail_pts[-1], end_ll) > 1.5 and point_in_polygon(end_ll, bounds):
                        if not self.segment_hits_obstacle(tail_pts[-1], end_ll):
                            tail_pts.append(end_ll)
                    full = full[:cut_idx + 1] + tail_pts[1:]

        # 安全弯角圆角光顺（绝不产生穿障边）
        for _ in range(2):
            sm = [full[0]]
            for i in range(1, len(full) - 1):
                a, b, c = full[i - 1], full[i], full[i + 1]
                cand = (0.20 * a[0] + 0.60 * b[0] + 0.20 * c[0],
                        0.20 * a[1] + 0.60 * b[1] + 0.20 * c[1])
                if (point_in_polygon(cand, bounds)
                        and not self.point_hits_obstacle(cand)
                        and not self.segment_hits_obstacle(sm[-1], cand)
                        and not self.segment_hits_obstacle(cand, c)):
                    sm.append(cand)
                else:
                    sm.append(b)
            sm.append(full[-1])
            full = sm

        return full

    def plan_lead_in(self, start_ll, loop_ll, bounds, avoid_cps=None, card_range_m=20.0):
        """从任意起跑点 start_ll 沿无障碍校园路网寻路汇入闭合环路 loop_ll，返回 (lead_in_ll, join_arc_s)。"""
        if not loop_ll or len(loop_ll) < 2:
            return None, 0.0
        allowed = {i for i, p in enumerate(self.nodes) if point_in_polygon(p, bounds)}
        if len(allowed) < 3:
            return None, 0.0

        # 预计算 loop_ll 各顶点累计弧长，并抽取汇入候选点
        loop_cum = [0.0]
        for i in range(1, len(loop_ll)):
            loop_cum.append(loop_cum[-1] + dist_m(loop_ll[i - 1], loop_ll[i]))

        # 若需避让 T4 后续打卡点，仅允许在环路首点附近汇入并对其余节点加惩罚
        search_indices = [0] if avoid_cps else range(0, len(loop_ll) - 1, max(1, (len(loop_ll) - 1) // 48))
        loop_targets = {}
        for li in search_indices:
            lp = loop_ll[li]
            u_near = min(allowed, key=lambda idx: dist_m(lp, self.nodes[idx]))
            d_near = dist_m(lp, self.nodes[u_near])
            if d_near <= 25.0:
                if (u_near not in loop_targets) or d_near < loop_targets[u_near][0]:
                    loop_targets[u_near] = (d_near, li)
        if not loop_targets:
            u_fallback = min(allowed, key=lambda idx: dist_m(loop_ll[0], self.nodes[idx]))
            loop_targets[u_fallback] = (dist_m(loop_ll[0], self.nodes[u_fallback]), 0)

        # 从所有环路接入点执行反向多源 Dijkstra，确保仅从与主网连通的可达节点中挑选起跑接入点
        dist = {}
        next_hop = {}
        target_of = {}
        pq = []
        for u_t in loop_targets:
            dist[u_t] = 0.0
            target_of[u_t] = u_t
            heapq.heappush(pq, (0.0, u_t))

        while pq:
            d, u = heapq.heappop(pq)
            if d > dist[u]:
                continue
            for v, w in self.adj.get(u, ()):
                if v not in allowed:
                    continue
                pen = 0.0
                if avoid_cps:
                    pv = self.nodes[v]
                    if any(dist_m(pv, cp) <= card_range_m + 3.0 for cp in avoid_cps):
                        pen = 5000.0
                nd = d + w + pen
                if nd < dist.get(v, 1e18):
                    dist[v] = nd
                    next_hop[v] = u
                    target_of[v] = target_of[u]
                    heapq.heappush(pq, (nd, v))

        if not dist:
            return None, 0.0

        reachable = sorted(dist.keys(), key=lambda idx: dist_m(start_ll, self.nodes[idx]))
        u_start = next(
            (idx for idx in reachable[:12] if not self.segment_hits_obstacle(start_ll, self.nodes[idx])),
            reachable[0],
        )
        lead_nodes = [u_start]
        cur = u_start
        seen = {cur}
        while cur in next_hop:
            cur = next_hop[cur]
            if cur in seen:
                break
            seen.add(cur)
            lead_nodes.append(cur)

        lead_ll = [self.nodes[nid] for nid in lead_nodes]
        if (dist_m(start_ll, lead_ll[0]) > 1.5
                and point_in_polygon(start_ll, bounds)
                and (not self.point_hits_obstacle(start_ll))
                and (not self.segment_hits_obstacle(start_ll, lead_ll[0]))):
            lead_ll = [start_ll] + lead_ll
        join_li = loop_targets[target_of[u_start]][1]
        join_pt = loop_ll[join_li]
        if dist_m(lead_ll[-1], join_pt) > 0.8 and (not self.segment_hits_obstacle(lead_ll[-1], join_pt)):
            lead_ll.append(join_pt)
        return lead_ll, loop_cum[join_li]
