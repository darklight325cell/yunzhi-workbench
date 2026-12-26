# -*- coding: utf-8 -*-
"""Production push job manager + status endpoint."""
from __future__ import annotations

import os
import threading
import time
import urllib.parse

from ..core import push, session
from .state import (PROD_CONFIRM_PHRASE, _PROD_JOBS, _PROD_JOBS_LOCK, _PROD_JOB_TTL_S)
from .generation import handle_generate
from .sandbox import _resolve_target_cfg


def handle_prod_push(params, port):
    """生产推送（仅由用户在 Web 页面显式勾选+确认后触发）。

    安全设计：
      - 必须带 confirm（默认口令，可用 YZ_PROD_CONFIRM 覆盖），否则拒绝（不生成、不发包）；
      - 目标必须是显式填写、scheme 合法的**非回环**地址；capture_json 解析出的 base 也会复核；
      - 强制 allow_non_test_target=True 与 official 公钥档位；节奏强制 realtime（push 内护栏）；
      - 推送在后台线程执行并返回 job_id：realtime 节奏约 12 分钟，同步阻塞会让 HTTP 超时且不可取消。
      - 本函数仅在页面按钮点击时调用；Agent 不会主动调用。
    """
    confirm = str(params.get('confirm') or '')
    if confirm != PROD_CONFIRM_PHRASE:
        return {'ok': False,
                'error': '生产推送被拒绝：缺少显式确认（confirm=%s）' % PROD_CONFIRM_PHRASE}
    tc = params.get('target') if isinstance(params.get('target'), dict) else {}
    base = str(tc.get('base') or '').strip()
    if not base:
        return {'ok': False, 'error': '生产推送被拒绝：未填写目标 --base'}
    parsed = urllib.parse.urlparse(base)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        return {'ok': False, 'error': '生产推送被拒绝：目标必须是 http(s) 且有主机名'}
    if session.host_is_loopback(base):
        return {'ok': False,
                'error': '生产推送被拒绝：目标是回环地址，请用「一键生成+收发」测沙箱'}
    if not str(tc.get('token') or '').strip():
        return {'ok': False, 'error': '生产推送被拒绝：未填写 ACCESS_TOKEN'}

    prod_tc = dict(tc)
    prod_tc['allow_non_test_target'] = True
    prod_tc.setdefault('key_profile', 'official')
    prod_tc.setdefault('time_anchor', 'server')
    prod_tc.setdefault('pace_mode', 'realtime')
    try:
        gen_res = handle_generate(params)
        cfg, _ = _resolve_target_cfg(
            port, target_cfg=prod_tc,
            device_name=gen_res['summary'].get('device_name', 'HONOR(XXX-AN10)'),
            sys_version=gen_res['summary'].get('sys_version', '17'),
        )
    except Exception as exc:
        return {'ok': False, 'error': '生产推送准备失败：%s' % exc}

    # capture_json/use_capture_url 可能把 base 换成别的地址，最终目标再复核一次
    if session.host_is_loopback(cfg['base']) or not cfg.get('allow_non_test_target'):
        return {'ok': False,
                'error': '生产推送被拒绝：解析后的目标 %s 不是允许的外部地址' % cfg['base']}

    total_batches = len(gen_res['bundle'].get('batches') or [])
    estimated_duration_s = int(gen_res['summary'].get('duration_s') or 720)
    job_id = 'prod-%d-%s' % (int(time.time() * 1000), os.urandom(4).hex())
    with _PROD_JOBS_LOCK:
        _PROD_JOBS[job_id] = {
            'done': False,
            'started': time.time(),
            'result': None,
            'progress': {
                'stage': 'starting',
                'completed_batches': 0,
                'total_batches': total_batches,
                'estimated_duration_s': estimated_duration_s,
                'last_step': None,
            },
        }
        _prune_prod_jobs_locked()

    def _on_progress(done_idx, total_cnt, step_row):
        with _PROD_JOBS_LOCK:
            job = _PROD_JOBS.get(job_id)
            if job is not None:
                job['progress'] = {
                    'stage': step_row.get('stage') or ('batch_%d' % done_idx),
                    'completed_batches': int(done_idx),
                    'total_batches': int(total_cnt),
                    'estimated_duration_s': estimated_duration_s,
                    'last_step': dict(step_row),
                }

    def _worker():
        try:
            res = push.push_session_bundle(gen_res['bundle'], cfg, progress_cb=_on_progress)
        except Exception as exc:  # 后台线程异常必须落回 job，不能静默丢
            res = {'ok': False, 'error': '生产推送失败：%s' % exc}
        res['production'] = True
        for k in ('seed', 'summary', 'points', 'fence', 'checkpoints', 'card_range_m',
                  'obstacles', 'validation', 'geojson', 'constrained_cfg', 'start_point_info',
                  'route_customization', 'via_points', 'end_point', 'time_mode',
                  'time_alignment', 'dispatch_schedule', 'cli_command', 'push_cli_command'):
            if k in gen_res:
                res[k] = gen_res[k]
        res['bundle'] = gen_res['bundle']  # 供页面「⬇ 会话 Bundle」下载
        with _PROD_JOBS_LOCK:
            job = _PROD_JOBS[job_id]
            prog = dict(job.get('progress') or {})
            prog['stage'] = 'done'
            prog['completed_batches'] = int(res.get('sent_batches', prog.get('completed_batches', 0)))
            job.update({'done': True, 'result': res, 'progress': prog, 'ts': time.time()})

    threading.Thread(target=_worker, daemon=True).start()
    return {'ok': True, 'started': True, 'job_id': job_id,
            'target_base': cfg['base'],
            'total_batches': total_batches,
            'estimated_duration_s': estimated_duration_s,
            'note': '生产推送已在后台启动（realtime 节奏约 %d 分钟）；轮询 /api/push/prod/status?id=%s'
                    % (max(1, round(estimated_duration_s / 60)), job_id)}


def _prune_prod_jobs_locked():
    """清理超过 TTL 的已完成任务（调用方需持有 _PROD_JOBS_LOCK）。"""
    now = time.time()
    stale = [k for k, v in _PROD_JOBS.items()
             if v.get('done') and now - v.get('ts', now) > _PROD_JOB_TTL_S]
    for k in stale:
        _PROD_JOBS.pop(k, None)


def handle_prod_status(params):
    """查询后台生产推送任务状态；完成后返回完整回执（含 bundle）。"""
    job_id = str(params.get('id') or params.get('job_id') or '')
    if not job_id:
        return {'ok': False, 'error': '缺少 job_id'}
    with _PROD_JOBS_LOCK:
        job = _PROD_JOBS.get(job_id)
        if not job:
            return {'ok': False, 'error': '未知/已过期的 job_id'}
        progress = dict(job.get('progress') or {})
        if not job.get('done'):
            return {'ok': True, 'done': False, 'job_id': job_id,
                    'elapsed_ms': round((time.time() - job['started']) * 1000.0, 1),
                    'progress': progress}
        return {'ok': True, 'done': True, 'job_id': job_id,
                'progress': progress, 'result': job.get('result')}

