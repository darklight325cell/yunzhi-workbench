#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""只读查询：跑步规则拉取 + 历史记录获取（不调用任何写接口，不上传任何数据）。

接口（均为 GET/POST 只读业务查询）：
  - run/getHomeRunInfo      任务列表/围栏/打卡点/里程与打卡规则
  - run/myInfoCrsRunInfo    账号统计（sumKm/sumNumber/排名列表）
  - run/crsReocordInfoList  历史记录列表
  - run/crsReocordInfo      单条记录详情（含逐点轨迹，需 tableName=crs_run_record）
"""
import json
import os

READ_ONLY_PATHS = (
    'run/getHomeRunInfo',
    'run/myInfoCrsRunInfo',
    'run/crsReocordInfoList',
    'run/crsReocordInfo',
)


def _resp_ok(res):
    """HTTP 200 且业务 code==200（明文/加密响应都检查）；用于格式化前拦截错误页。"""
    if not isinstance(res, dict) or res.get('http') != 200:
        return False
    raw = res.get('raw') or {}
    code = (raw.get('json') or {}).get('code') if isinstance(raw, dict) else None
    return code in (None, 200, '200')


def _parse_fence(raw):
    out = []
    for seg in str(raw or '').split('|'):
        seg = seg.strip()
        if not seg:
            continue
        try:
            lon, lat = seg.split(',')[:2]
            out.append([float(lon), float(lat)])
        except ValueError:
            continue
    return out


def _parse_points(raw):
    return _parse_fence(raw)


def _num(value, default=None):
    try:
        f = float(value)
        return f
    except (TypeError, ValueError):
        return default


def task_view(task):
    """把 cralist 中的任务整理成可读规则。"""
    return {
        'id': task.get('id'),
        'raName': task.get('raName') or task.get('name') or '',
        'raType': task.get('raType'),
        'raRunArea': task.get('raRunArea'),
        'min_distance_km': _num(task.get('raSingleMileageMin')),
        'max_distance_km': _num(task.get('raSingleMileageMax')),
        'card_range_m': _num(task.get('cardRange'), 20.0),
        'checkpoints_required': task.get('raDislikes'),
        'face_status': task.get('runFaceStatus'),
        'time_window': task.get('runTimeWindow') or task.get('timeWindow') or '06:00-22:00（服务端校验）',
        'fence': _parse_fence(task.get('fence')),
        'points': _parse_points(task.get('points')),
        'raw_keys': sorted(task.keys()),
    }


def fetch_rules(cli, ra_id=None):
    """拉取任务规则（只读）。返回 {'http','raw','tasks','selected'}。"""
    r = cli.call('run/getHomeRunInfo', {})
    result = {'http': r.get('http'), 'raw': r, 'tasks': [], 'selected': None}
    data = (r.get('json') or {}).get('data') or {}
    cralist = data.get('cralist') or []
    for t in cralist:
        result['tasks'].append(task_view(t))
    if ra_id is not None:
        for t in result['tasks']:
            if str(t.get('id')) == str(ra_id):
                result['selected'] = t
                break
    if result['selected'] is None and result['tasks']:
        result['selected'] = result['tasks'][0]
    return result


def _parse_history_payload(r):
    """解析 crsReocordInfoList 响应：data.rank[].rankList 为月度记录。"""
    data = (r.get('json') or {}).get('data') or {}
    records = []
    for month in data.get('rank') or []:
        for x in month.get('rankList') or []:
            records.append({
                'id': x.get('id'),
                'endTime': (x.get('endTime') or '').strip(),
                'recordStartTime': x.get('recordStartTime'),
                'recordEndTime': x.get('recordEndTime'),
                'recordMileage': x.get('recordMileage'),
                'recodePace': x.get('recodePace'),
                'recodeCadence': x.get('recodeCadence'),
                'recodeDislikes': x.get('recodeDislikes'),
                'duration': x.get('duration'),
                'isQualified': x.get('isQualified'),
                'effectiveNum': x.get('effectiveNum'),
                'raName': x.get('raName'),
                'runMonth': x.get('runYearMonth'),
            })
    return {
        'http': r.get('http'),
        'sumKm': data.get('sumKm'),
        'sumNumber': data.get('sumNumber'),
        'isLiveStatus': data.get('isLiveStatus'),
        'isMorning': data.get('isMorning'),
        'records': records,
    }


def fetch_history(cli):
    """一次请求拿「账号统计 + 月度历史列表」（crsReocordInfoList，只读）。

    备注：myInfoCrsRunInfo 只返回当前任务口径的 sumKm/sumNumber（无历史列表），
    历史列表实际由 crsReocordInfoList 返回（data.rank[].rankList）。
    """
    r = cli.call('run/crsReocordInfoList', {'tableName': ''})
    out = _parse_history_payload(r)
    out['raw'] = r
    return out


def fetch_stats(cli, raw=None):
    """账号统计 + 月度历史记录；raw 可传入 fetch_history() 的结果避免重复请求。"""
    if raw is not None:
        out = _parse_history_payload(raw)
        out['raw'] = raw
        return out
    return fetch_history(cli)


def fetch_history_list(cli, raw=None):
    """历史记录列表（复用 fetch_history 的月度 rankList，避免同一接口请求两次）。"""
    if raw is not None:
        out = _parse_history_payload(raw)
        out['raw'] = raw
        return out
    return fetch_history(cli)


def fetch_record_detail(cli, record_id):
    """单条历史记录详情（crsReocordInfo，只读；响应为 gzip+SM4）。"""
    r = cli.call('run/crsReocordInfo',
                 {'id': str(record_id), 'tableName': 'crs_run_record'}, gz_resp=True)
    data = (r.get('json') or {}).get('data') or {}
    return {'http': r.get('http'), 'raw': r, 'record': data,
            'points': data.get('pointsList') or []}


def _qual(v):
    s = str(v).strip()
    if s in ('1', 'Y', 'y', 'true', 'True'):
        return '合格'
    if s in ('0', '2', 'N', 'n', 'false', 'False'):
        return '不合格'
    return s or '-'


def format_rules(res):
    lines = []
    lines.append('=' * 72)
    lines.append('跑步规则（run/getHomeRunInfo，只读）')
    lines.append('=' * 72)
    if not _resp_ok(res):
        lines.append('拉取失败：%s' % json.dumps((res.get('raw') or {}), ensure_ascii=False)[:300])
        return '\n'.join(lines)
    for i, t in enumerate(res.get('tasks') or []):
        mark = ' ★当前任务' if t is res.get('selected') else ''
        lines.append('')
        lines.append('[%d] 任务 id=%s  %s%s' % (i + 1, t.get('id'), t.get('raName') or '', mark))
        lines.append('   类型: %-4s  围栏点: %d  打卡点: %d 个（需命中 %s）  打卡半径: %sm'
                     % (t.get('raType'), len(t.get('fence') or []), len(t.get('points') or []),
                        t.get('checkpoints_required'), t.get('card_range_m')))
        lines.append('   里程: %s ~ %s km；时间窗口: %s；人脸: %s'
                     % (t.get('min_distance_km'), t.get('max_distance_km'),
                        t.get('time_window'), t.get('face_status') or '-'))
        lines.append('   raRunArea: %s' % (t.get('raRunArea') or '-'))
    sel = res.get('selected') or {}
    if sel:
        lines.append('')
        lines.append('当前任务规则摘要：')
        lines.append('   至少 %s km；打卡 %s 个（半径 %s m）；配速/步频由服务端 isStandard 校验'
                     % (sel.get('min_distance_km'), sel.get('checkpoints_required'),
                        sel.get('card_range_m')))
    return '\n'.join(lines)


def format_stats(st):
    lines = []
    lines.append('=' * 72)
    lines.append('账号统计与历史记录（只读）')
    lines.append('=' * 72)
    if not _resp_ok(st):
        lines.append('拉取失败：%s' % json.dumps((st.get('raw') or {}), ensure_ascii=False)[:300])
        return '\n'.join(lines)
    lines.append('累计里程: %s km    累计次数: %s    在跑状态: %s'
                 % (st.get('sumKm'), st.get('sumNumber'), st.get('isLiveStatus')))
    rows = st.get('records') or []
    if rows:
        lines.append('')
        lines.append('  记录ID                  结束时间            里程(km)  配速   步频   时长(s)  结果')
        for x in rows:
            lines.append('  %-22s %-19s %-8s %-6s %-6s %-7s %s' % (
                x.get('id'), (x.get('recordEndTime') or x.get('endTime') or '')[:19],
                x.get('recordMileage'), x.get('recodePace'), x.get('recodeCadence'),
                x.get('duration'), _qual(x.get('isQualified'))))
    return '\n'.join(lines)


def format_list(rows):
    if not rows:
        return '（历史列表为空或接口未返回列表）'
    lines = ['  记录ID                  结束时间            里程(km)  结果',
             '  （列表接口的配速/步频为 0 占位，真实值需查 --history-detail）']
    for x in rows:
        lines.append('  %-22s %-19s %-8s %s' % (
            x.get('id'), (x.get('recordEndTime') or x.get('endTime') or '')[:19],
            x.get('recordMileage'), _qual(x.get('isQualified'))))
    return '\n'.join(lines)


def format_detail(detail):
    if not _resp_ok(detail):
        return '拉取失败：%s' % json.dumps((detail.get('raw') or {}), ensure_ascii=False)[:300]
    rec = detail.get('record') or {}
    pts = detail.get('points') or []
    lines = []
    lines.append('=' * 72)
    lines.append('记录详情 %s（%d 个点）' % (rec.get('id') or '-', len(pts)))
    lines.append('=' * 72)
    lines.append('开始/结束: %s / %s' % (rec.get('recordStartTime'), rec.get('recordEndTime')))
    lines.append('里程: %s km  配速: %s  步频: %s  打卡数: %s  时长: %s s  结果: %s'
                 % (rec.get('recordMileage'), rec.get('recodePace'), rec.get('recodeCadence'),
                    rec.get('recodeDislikes'), rec.get('duration'), _qual(rec.get('isQualified'))))
    if pts:
        p0, p1 = pts[0], pts[-1]
        lines.append('首点: %s  末点: %s' % (p0.get('point'), p1.get('point')))
        lines.append('首点里程/时间: %s / %s；末点里程/时间: %s / %s'
                     % (p0.get('runMileage'), p0.get('runTime'),
                        p1.get('runMileage'), p1.get('runTime')))
    return '\n'.join(lines)


def save_json(path, obj):
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    return path
