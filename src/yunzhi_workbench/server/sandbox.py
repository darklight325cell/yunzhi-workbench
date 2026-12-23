# -*- coding: utf-8 -*-
"""Sandbox / read-only endpoints (loopback-only)."""
from __future__ import annotations

import json

from ..core import push, query, session
from .state import MOCK_ENGINE, ONECLICK_LOCK
from .generation import handle_generate


def _entry_target_guard(params, port):
    """沙箱/测试接口入口：拒绝任何非回环目标（含 capture_json 解析出的 base）。"""
    tc = params.get('target') if isinstance(params.get('target'), dict) else (params or {})
    try:
        cfg, _ = _resolve_target_cfg(port, target_cfg=tc)
    except Exception as exc:
        return '目标配置非法：%s' % exc
    if not session.host_is_loopback(cfg['base']) and not cfg.get('allow_non_test_target'):
        return ('目标 %s 不是回环地址；沙箱/测试接口只允许本机沙盒。'
                '外部目标请走「推送到生产」或显式 allow_non_test_target 的 CLI。' % cfg['base'])
    return None


def _resolve_target_cfg(port, target_cfg=None, device_name=None, sys_version=None):
    tc = dict(target_cfg) if isinstance(target_cfg, dict) else {}
    cap_fields = {}
    cap_raw = tc.get('capture_json')
    if cap_raw:
        if isinstance(cap_raw, str):
            cap_txt = cap_raw.strip()
            if not cap_txt.startswith('{'):
                raise ValueError('capture_json 仅支持 JSON 对象文本，不允许读取本机文件路径')
            cap_obj = json.loads(cap_txt)
        elif isinstance(cap_raw, dict):
            cap_obj = cap_raw
        else:
            raise ValueError('capture_json 必须是 JSON 对象或 JSON 对象字符串')
        if not isinstance(cap_obj, dict):
            raise ValueError('capture_json 根节点必须是 JSON 对象')
        cap_fields = push.parse_capture_request(cap_obj, use_capture_url=bool(tc.get('use_capture_url', False)))
    raw_base = str(tc.get('base') or cap_fields.get('base') or '').strip()
    is_builtin = (not raw_base) or (raw_base == f'http://127.0.0.1:{int(port)}/m-api/')
    overrides = {
        'base': raw_base or f'http://127.0.0.1:{int(port)}/m-api/',
        'token': str(tc.get('token') or cap_fields.get('token') or '').strip() or ('SANDBOX_WEB_TOKEN' if is_builtin else 'TEST_SERVER_TOKEN'),
        'key_profile': tc.get('key_profile') or 'sandbox',
        'pub_key': tc.get('pub_key') or '',
        'auth_key': tc.get('auth_key') or '',
        'check_api': tc.get('check_api') or 'run/getHomeRunInfo',
        'time_anchor': tc.get('time_anchor') or 'server',
        'pace_mode': tc.get('pace_mode') or ('burst' if is_builtin else 'realtime'),
        'interval_sec': tc.get('interval_sec'),
        'allow_non_test_target': bool(tc.get('allow_non_test_target', False)),
        'device_id': tc.get('device_id') or cap_fields.get('device_id') or '',
        'device_name': tc.get('device_name') or cap_fields.get('device_name') or device_name or '',
        'sys_version': tc.get('sys_version') or cap_fields.get('sys_version') or sys_version or '',
        'app_version': tc.get('app_version') or cap_fields.get('app_version') or '',
        'user_agent': tc.get('user_agent') or cap_fields.get('user_agent') or 'okhttp/4.9.1',
    }
    return push.load_push_config(overrides=overrides), is_builtin


def handle_sandbox_check(port, target_cfg=None):
    """通过独立 push 客户端对本机沙箱或可控测试服务器执行只读 run/getHomeRunInfo 收发测试。"""
    cfg, is_builtin = _resolve_target_cfg(port, target_cfg=target_cfg)
    res = push.check_target(cfg)
    res['is_builtin'] = is_builtin
    res['sandbox'] = MOCK_ENGINE.status_summary()
    return res


def handle_sandbox_push(params, port, target_cfg=None):
    """生成轨迹并委托独立 push 模块推送至本机 127.0.0.1 沙箱或指定可控测试服务器。"""
    tc = target_cfg if isinstance(target_cfg, dict) else (params.get('target') if isinstance(params.get('target'), dict) else None)
    gen_res = handle_generate(params)
    bundle = gen_res['bundle']
    summary = gen_res['summary']
    cfg, is_builtin = _resolve_target_cfg(
        port, target_cfg=tc,
        device_name=summary.get('device_name', 'HONOR(XXX-AN10)'),
        sys_version=summary.get('sys_version', '17'),
    )
    res = push.push_session_bundle(bundle, cfg)
    res['is_builtin'] = is_builtin
    res['sandbox'] = MOCK_ENGINE.status_summary()
    return res


def handle_oneclick(params, port):
    """一键：离线生成轨迹 → 推送到内置 127.0.0.1 国密沙箱 → 返回回执+沙箱状态。

    安全硬约束：目标地址固定为内置回环沙箱（忽略前端 target / 抓包 URL），
    不访问任何生产/外部服务器；push 的 guard_target_base 再兜底一次。
    并发保护：同一时刻只允许一个一键会话，避免 MOCK_ENGINE.reset() 抹掉在途会话。
    """
    if not ONECLICK_LOCK.acquire(blocking=False):
        return {'ok': False, 'error': '已有一次一键收发生在途，请等待完成后再试'}
    try:
        return _handle_oneclick_impl(params, port)
    finally:
        ONECLICK_LOCK.release()


def _handle_oneclick_impl(params, port):
    MOCK_ENGINE.reset()
    gen_res = handle_generate(params)
    bundle = gen_res['bundle']
    summary = gen_res['summary']
    target = {
        'base': 'http://127.0.0.1:%d/m-api/' % int(port),
        'token': 'SANDBOX_WEB_TOKEN',
        'key_profile': 'sandbox',
        'time_anchor': 'server',
        'pace_mode': 'burst',
        'allow_non_test_target': False,
        'check_api': 'run/getHomeRunInfo',
    }
    cfg, is_builtin = _resolve_target_cfg(
        port, target_cfg=target,
        device_name=summary.get('device_name', 'HONOR(XXX-AN10)'),
        sys_version=summary.get('sys_version', '17'),
    )
    res = push.push_session_bundle(bundle, cfg)
    res['oneclick'] = True
    res['is_builtin'] = is_builtin
    res['sandbox'] = MOCK_ENGINE.status_summary()
    res['received'] = {
        'sandbox': res['sandbox'],
        'last_request': MOCK_ENGINE.get_last_capture_request(),
    }
    # 把生成侧结果一并带回，前端可同时刷新地图/参数/校验面板
    for k in ('seed', 'summary', 'points', 'fence', 'checkpoints', 'card_range_m', 'obstacles',
              'validation', 'geojson', 'bundle', 'constrained_cfg', 'start_point_info',
              'route_customization', 'via_points', 'end_point', 'time_mode',
              'time_alignment', 'dispatch_schedule', 'cli_command', 'push_cli_command'):
        if k in gen_res:
            res[k] = gen_res[k]
    return res


def _readonly_client(port):
    """构造指向内置回环沙箱的只读查询客户端（不访问外部/生产）。"""
    base = 'http://127.0.0.1:%d/m-api/' % int(port)
    return session.Client(base, 'SANDBOX_WEB_TOKEN', pub_key=session.SANDBOX_PUBLIC_KEY)


def handle_rules_query(port, params):
    """只读：拉取跑步规则（getHomeRunInfo）。"""
    cli = _readonly_client(port)
    res = query.fetch_rules(cli, (params or {}).get('ra_id'))
    return {'ok': (res.get('http') == 200), 'rules': {k: v for k, v in res.items() if k != 'raw'}}


def handle_history_query(port, params):
    """只读：拉取账号统计/历史列表/单条详情。"""
    cli = _readonly_client(port)
    detail = (params or {}).get('detail')
    if detail:
        det = query.fetch_record_detail(cli, detail)
        return {'ok': (det.get('http') == 200),
                'detail': {k: v for k, v in det.items() if k != 'raw'}}
    st = query.fetch_stats(cli)
    lst = query.fetch_history_list(cli)
    return {'ok': (st.get('http') == 200),
            'stats': {k: v for k, v in st.items() if k != 'raw'},
            'list': {k: v for k, v in lst.items() if k != 'raw'}}

