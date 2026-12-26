#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""云运动可控测试服务器独立推送程序（仅负责协议封装、时间锚定与分批加密上传）。

职责边界：
  - 本程序**不做轨迹合成**，专门读取导出的 `session_bundle.json`（来自 `studio.html`、`session.py --dump-bundle`
    或 `11-上传准备/upload_payload_preview.json`），结合目标测试服务器配置完成 SM2+SM4+Gzip+MD5 推送。
  - **安全默认**：
    1. `--base` 默认指向本机测试沙箱 `http://127.0.0.1:8766/m-api/`，绝不默认连向外部生产地址；
    2. 未传 `--check` 或 `--send` 时仅做离线预检（dry-run），零网络请求；
    3. 命中已知生产域名/IP（已知生产地址）时默认拦截，除非显式传 `--allow-non-test-target`。
"""
import argparse
import copy
import gzip
import json
import os
import re
import sys
import time

import requests
from pathlib import Path
from urllib.parse import urlparse

from . import route  # noqa: E402
from . import session  # noqa: E402
from ..timeutil import format_epoch_cn, parse_epoch_cn

DEFAULT_TEST_BASE = 'http://127.0.0.1:8766/m-api/'
PRODUCTION_BLOCKLIST_HOSTS = frozenset({'210.45.246.53', 'sports.aiyyd.com'})

KEY_PROFILES = {
    'sandbox': session.SANDBOX_PUBLIC_KEY,
    'official': session.PUBLIC_KEY,
}

DEFAULT_CONFIG = {
    'base': os.environ.get('YZ_PUSH_BASE', DEFAULT_TEST_BASE),
    'token': os.environ.get('YZ_PUSH_TOKEN', 'TEST_SERVER_TOKEN'),
    'key_profile': os.environ.get('YZ_PUSH_KEY_PROFILE', 'sandbox'),
    'pub_key': os.environ.get('YZ_PUSH_PUB_KEY', ''),
    'priv_key': os.environ.get('YZ_PUSH_PRIV_KEY', session.PRIVATE_KEY),
    'auth_key': os.environ.get('YZ_PUSH_AUTH_KEY', session.AUTH_KEY),
    'timeout': 30.0,
    'proxy': os.environ.get('YZ_PUSH_PROXY', ''),
    'extra_headers': {},
    'time_anchor': 'server',   # server | bundle | now
    'pace_mode': 'realtime',   # burst | interval | realtime（非回环目标强制 realtime）
    'interval_sec': 0.15,
    'no_finish': False,
    'abort_on_cheat': False,
    'allow_non_test_target': False,
    'ra_id': '',
    'ra_run_area': '',
    'ra_type': '',
    'user_name': '',
    'school_id': '',
    'device_id': '',
    'device_name': '',
    'sys_version': '',
    'app_version': '',
    'user_agent': 'okhttp/4.9.1',
    'check_api': 'AppSysMsgApi/getHaveReadNum',
    'batch_size': None,
}


def _norm_base_url(base_url):
    u = str(base_url or '').strip()
    if not u:
        u = DEFAULT_TEST_BASE
    if not u.endswith('/'):
        u += '/'
    return u


def guard_target_base(base_url, allow_non_test_target=False):
    """校验目标地址格式并阻断误向已知生产服务器推送。"""
    u = _norm_base_url(base_url)
    parsed = urlparse(u)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        raise ValueError('非法目标 URL（须为 http/https 且包含主机名）: %s' % u)
    host = parsed.hostname.lower()
    if host in PRODUCTION_BLOCKLIST_HOSTS and not allow_non_test_target:
        raise ValueError(
            '安全护栏拦截：目标 %s 属于已知生产地址，禁止默认推送测试会话；'
            '如确需对授权受控目标执行，请显式传入 --allow-non-test-target' % u
        )
    if (not session.host_is_loopback(u)) and not allow_non_test_target:
        raise ValueError(
            '安全护栏拦截：目标 %s 不是本机回环地址；访问任何外部/可控测试服务器都必须'
            '显式 --allow-non-test-target（同时请确认节奏护栏要求 realtime）' % u
        )
    return u


def resolve_keypair(cfg):
    """根据 key_profile 与自定义密钥字段解析推送使用的 SM2 公私钥。"""
    profile = str(cfg.get('key_profile') or 'sandbox').strip().lower()
    if profile not in ('sandbox', 'official', 'custom'):
        raise ValueError('不支持的 key_profile=%s（可选 sandbox / official / custom）' % profile)
    custom_pub = str(cfg.get('pub_key') or '').strip()
    if profile == 'custom':
        if not custom_pub:
            raise ValueError('key_profile=custom 时必须提供 pub_key（Base64 SM2 公钥）')
        pub_key = custom_pub
    else:
        pub_key = custom_pub or KEY_PROFILES[profile]
    priv_key = str(cfg.get('priv_key') or '').strip() or session.PRIVATE_KEY
    return profile, pub_key, priv_key


def _parse_epoch(ts_str):
    return parse_epoch_cn(ts_str)


def _fmt_epoch(ep):
    return format_epoch_cn(ep)


def _java_encrypt(plain, gz, pub_key, priv_key):
    import subprocess
    # 明文经 stdin 传给 Java：绕开 Windows argv ~32KB 上限，也避免明文/私钥暴露在进程参数表
    cmd = [session.JAVA, '-cp', session.CP, 'YzCrypto', pub_key, priv_key, '-']
    if gz:
        cmd.append('gzip')
    try:
        r = subprocess.run(cmd, cwd=session.JAR_DIR, input=plain.encode('utf-8'),
                           capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError('Java 加密桥启动失败（检查 JAVA_EXE / jars/）: %s' % exc)
    stdout = (r.stdout or b'').decode('utf-8', 'replace')
    stderr = (r.stderr or b'').decode('utf-8', 'replace')
    out = {}
    for line in stdout.splitlines():
        if '=' in line:
            k, v = line.split('=', 1)
            out[k] = v
    if 'CONTENT' not in out:
        raise RuntimeError('Hutool YzCrypto 加密失败:\n' + stdout + stderr)
    return out


def build_capture_record(url, headers, body_bytes, elapsed_ms, session_id=None, app_id='com.yunzhi.tiyu'):
    """按真机抓包工具（HttpCanary / Reqable）同构 schema 生成请求记录字典。"""
    parsed = urlparse(str(url))
    host = parsed.hostname or ''
    port = parsed.port or (443 if parsed.scheme == 'https' else 80)
    host_hdr = parsed.netloc or (f'{host}:{port}' if port else host)
    hdr_out = dict(headers or {})
    hdr_out['Content-Length'] = str(len(body_bytes or b''))
    hdr_out.setdefault('Host', host_hdr)
    hdr_out.setdefault('Connection', 'Keep-Alive')
    hdr_out.setdefault('Accept-Encoding', 'gzip')
    hdr_out.setdefault('User-Agent', 'okhttp/4.9.1')
    return {
        'app': app_id,
        'duration': '%dms' % max(0, int(round(elapsed_ms))),
        'headers': hdr_out,
        'method': 'POST',
        'protocol': 'HTTP/1.1',
        'remoteIp': host,
        'remotePort': int(port),
        'sessionId': str(session_id or ''),
        'time': format_epoch_cn(time.time()),
        'url': str(url),
    }


def parse_capture_request(raw_input, use_capture_url=False):
    """解析真机抓包 JSON（文件路径 / JSON 文本 / dict），提取身份与设备头。

    安全默认：use_capture_url=False 时仅提取 headers 中的 token/设备指纹，绝不用抓包里的生产 URL 覆盖测试目标 --base。
    """
    if isinstance(raw_input, (str, Path)):
        text = str(raw_input).strip()
        p = Path(text)
        if not text.startswith('{') and p.is_file():
            obj = json.loads(p.read_text(encoding='utf-8-sig'))
        else:
            obj = json.loads(text)
    elif isinstance(raw_input, dict):
        obj = raw_input
    else:
        raise ValueError('抓包输入必须为 JSON 文件路径、JSON 字符串或 dict')

    if not isinstance(obj, dict):
        raise ValueError('抓包 JSON 根节点必须为对象')

    raw_hdrs = obj.get('headers') if isinstance(obj.get('headers'), dict) else obj
    h_low = {str(k).lower(): str(v).strip() for k, v in raw_hdrs.items() if v is not None}

    out = {}
    key_map = {
        'token': 'token',
        'deviceid': 'device_id',
        'devicename': 'device_name',
        'version': 'app_version',
        'sysversion': 'sys_version',
        'user-agent': 'user_agent',
    }
    for src_k, dst_k in key_map.items():
        if h_low.get(src_k):
            out[dst_k] = h_low[src_k]

    cap_url = str(obj.get('url') or '').strip()
    if cap_url:
        out['capture_url'] = cap_url
        marker = '/m-api/'
        idx = cap_url.find(marker)
        if idx >= 0:
            cap_base = cap_url[:idx + len(marker)]
            cap_api = cap_url[idx + len(marker):].lstrip('/')
            out['capture_base'] = cap_base
            if cap_api:
                out['capture_api'] = cap_api
            if use_capture_url:
                out['base'] = cap_base
    return out


def parse_capture_text(raw):
    """Parse beginner-friendly capture input.

    Accepts: full request.json JSON, cURL command, raw request-header text,
    or a single ACCESS_TOKEN key. Returns the same fields as parse_capture_request.
    """
    text = str(raw or '').strip()
    if not text:
        raise ValueError('抓包内容为空：请粘贴 request.json、cURL、请求头，或只填 ACCESS_TOKEN')
    if text.startswith('{'):
        try:
            obj = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError('抓包 JSON 解析失败: %s' % exc)
        if not isinstance(obj, dict):
            raise ValueError('抓包 JSON 根节点必须为对象')
        return parse_capture_request(obj)
    headers = {}
    for m in re.finditer(r"(?:-H|--header)\s+(?:'([^']*)'|\"([^\"]*)\")", text):
        line = m.group(1) if m.group(1) is not None else (m.group(2) or '')
        if ':' in line:
            k, v = line.split(':', 1)
            headers[k.strip()] = v.strip()
    if not headers:
        for line in text.splitlines():
            if ':' in line:
                k, v = line.split(':', 1)
                k = k.strip()
                if k.lower() in ('token', 'deviceid', 'devicename', 'version', 'sysversion', 'user-agent'):
                    headers[k] = v.strip().strip('\'"')
    if headers:
        obj = {'headers': headers}
        m = re.search(r"https?://[^\s'\"\\]+", text)
        if m:
            obj['url'] = m.group(0)
        return parse_capture_request(obj)
    parts = text.split()
    if len(parts) == 1 and len(text) >= 8:
        return {'token': text.strip('\'"')}
    raise ValueError('无法识别抓包内容：请粘贴 request.json / cURL / 请求头，或只填 ACCESS_TOKEN')


class PushClient:
    """独立可配置国密传输客户端（支持自定义公钥、签名密钥、网关代理、附加头与抓包格式落盘）。"""

    def __init__(self, base, token, device_id=session.DEFAULT_DEVICE_ID,
                 device_name=session.DEFAULT_DEVICE_NAME, version=session.DEFAULT_VERSION,
                 sys_version=session.DEFAULT_SYS, timeout=30.0, pub_key=session.SANDBOX_PUBLIC_KEY,
                 priv_key=session.PRIVATE_KEY, auth_key=session.AUTH_KEY,
                 proxy=None, extra_headers=None, user_agent='okhttp/4.9.1', session_id=None):
        import hashlib
        import requests
        import uuid
        self._hashlib = hashlib
        self._requests = requests
        self._uuid = uuid
        self.base = _norm_base_url(base)
        self.token = str(token or '')
        self.device_id = str(device_id or session.DEFAULT_DEVICE_ID)
        self.device_name = str(device_name or session.DEFAULT_DEVICE_NAME)
        self.version = str(version or session.DEFAULT_VERSION)
        self.sys_version = str(sys_version or session.DEFAULT_SYS)
        self.timeout = float(timeout or 30.0)
        self.pub_key = pub_key
        self.priv_key = priv_key or session.PRIVATE_KEY
        self.auth_key = str(auth_key or session.AUTH_KEY)
        self.proxies = {'http': proxy, 'https': proxy} if proxy else None
        self.extra_headers = dict(extra_headers or {})
        self.user_agent = str(user_agent or 'okhttp/4.9.1')
        self.session_id = str(session_id or uuid.uuid4())
        self.captured_requests = []

    def make_headers(self, utc=None, req_uuid=None):
        utc_s = str(int(utc if utc is not None else time.time()))
        u = (req_uuid or str(self._uuid.uuid4())).upper()
        sign = self._hashlib.md5(
            ('platform=%s&utc=%s&uuid=%s&appsecret=%s' % (session.PLATFORM, utc_s, u, self.auth_key)).encode('utf-8')
        ).hexdigest()
        parsed = urlparse(self.base)
        hdrs = {
            'token': self.token,
            'isApp': 'app',
            'deviceId': self.device_id,
            'deviceName': self.device_name,
            'version': self.version,
            'sysVersion': self.sys_version,
            'platform': session.PLATFORM,
            'uuid': u,
            'utc': utc_s,
            'sign': sign,
            'Content-Type': 'application/json; charset=utf-8',
            'Host': parsed.netloc,
            'Connection': 'Keep-Alive',
            'Accept-Encoding': 'gzip',
            'User-Agent': self.user_agent,
        }
        for k, v in self.extra_headers.items():
            hdrs[str(k)] = str(v)
        return hdrs

    def call(self, path, payload, gz=False, gz_resp=False, timeout=None, utc_override=None):
        plain = payload if isinstance(payload, str) else json.dumps(payload, separators=(',', ':'), ensure_ascii=False)
        d = _java_encrypt(plain, gz, self.pub_key, self.priv_key)
        body = json.dumps({'content': d['CONTENT'], 'cipherKey': d['CIPHER']}, separators=(',', ':'))
        body_bytes = body.encode('utf-8')
        headers = self.make_headers(utc=utc_override)
        url = self.base + str(path).lstrip('/')
        t_start = time.time()
        try:
            r = self._requests.post(
                url, data=body_bytes, headers=headers,
                timeout=timeout or self.timeout, proxies=self.proxies,
                allow_redirects=False,  # 不跟随 307/308，避免把加密体转发到未授权目标
            )
        except requests.RequestException as exc:
            return {'http': None, 'plain': '', 'error': '请求失败: %s' % exc}
        elapsed_ms = (time.time() - t_start) * 1000.0
        self.captured_requests.append(
            build_capture_record(url, headers, body_bytes, elapsed_ms, session_id=self.session_id)
        )
        if 300 <= r.status_code < 400:
            return {'http': r.status_code, 'plain': r.text or '',
                    'error': '收到重定向 HTTP %s → %s，拒绝跟随'
                             % (r.status_code, r.headers.get('Location', ''))}
        text = (r.text or '').strip()
        if text.startswith('{') or text.startswith('['):
            try:
                return {'http': r.status_code, 'json': json.loads(text), 'plain': text}
            except ValueError:
                return {'http': r.status_code, 'plain': text, 'error': '明文响应不是合法 JSON'}
        if not text or text.startswith('<'):
            return {'http': r.status_code, 'plain': text,
                    'error': '非加密响应（HTTP %s），可能是网关/错误页' % r.status_code}
        try:
            dec = session._sm4_decrypt(d['KEY'], text)
        except Exception as exc:
            return {'http': r.status_code, 'plain': text, 'error': 'SM4 解密失败: %s' % exc}
        if gz_resp:
            try:
                dec = gzip.decompress(dec)
            except Exception:
                pass
        if not dec:
            return {'http': r.status_code, 'plain': '', 'error': '空响应体'}
        try:
            return {'http': r.status_code, 'json': json.loads(dec.decode('utf-8', 'replace'))}
        except ValueError:
            pad = dec[-1]
            if 0 < pad <= 16 and len(dec) > pad:
                try:
                    return {'http': r.status_code,
                            'json': json.loads(dec[:-pad].decode('utf-8', 'replace'))}
                except ValueError:
                    pass
            return {'http': r.status_code, 'plain': dec.decode('utf-8', 'replace'),
                    'error': '响应不是 JSON'}


def load_push_config(overrides=None, config_path=None, request_json=None, use_capture_url=False):
    """合并默认值 -> JSON 配置文件 -> 抓包 request.json -> 显式覆盖参数，返回完整配置字典。"""
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if config_path:
        raw = json.loads(Path(config_path).read_text(encoding='utf-8-sig'))
        if not isinstance(raw, dict):
            raise ValueError('配置文件根节点必须为 JSON 对象: %s' % config_path)
        for k, v in raw.items():
            if v is not None and (k != 'extra_headers' or isinstance(v, dict)):
                cfg[k] = v
    if request_json:
        cap_fields = parse_capture_request(request_json, use_capture_url=use_capture_url)
        for k, v in cap_fields.items():
            if v is not None and v != '':
                cfg[k] = v
    bool_keys = ('no_finish', 'abort_on_cheat', 'allow_non_test_target')
    if overrides:
        for k, v in overrides.items():
            if k == 'extra_headers' and isinstance(v, dict):
                merged = dict(cfg.get('extra_headers') or {})
                merged.update(v)
                cfg['extra_headers'] = merged
            elif k in bool_keys:
                if v is not None:  # 布尔键必须先判类型：False 也要生效
                    cfg[k] = bool(v)
            elif v is not None and v != '':
                cfg[k] = v
    cfg['base'] = _norm_base_url(cfg.get('base'))
    cfg['timeout'] = float(cfg.get('timeout') or 30.0)
    cfg['interval_sec'] = max(0.0, float(cfg.get('interval_sec') if cfg.get('interval_sec') is not None else 0.15))
    return cfg


def _rebuild_batch_from_cards(cards, record_id, user_name, school_id):
    if not cards:
        raise ValueError('_rebuild_batch_from_cards 收到空 cards（重切片逻辑不能产生空批）')
    run_time = int(cards[-1]['runTime']) - int(cards[0]['runTime'])
    mileage = float(cards[-1]['runMileage']) - float(cards[0]['runMileage'])
    step_num = int(cards[-1]['runStep']) - int(cards[0]['runStep'])
    return {
        'StepNumber': step_num,
        'a': 0,
        'b': None,
        'c': None,
        'cardPointList': cards,
        'crsRunRecordId': str(record_id),
        'mileage': round(mileage, 2),
        'orientationNum': 0,
        'runSteps': round(step_num / (run_time / 60.0), 2) if run_time > 0 else 0.0,
        'schoolId': school_id,
        'simulateNum': 0,
        'speeds': round((run_time / 60.0) / (mileage / 1000.0), 2) if run_time > 0 and mileage > 0 else 0.0,
        'strides': round(mileage / step_num, 3) if step_num > 0 else 0.0,
        'times': run_time,
        'userName': user_name,
    }


def normalize_bundle(raw_bundle, cfg=None):
    """将标准 session_bundle / api_generate 包装体 / studio offline_js_preview 统一规范化为标准可推会话包。"""
    if not isinstance(raw_bundle, dict):
        raise ValueError('Bundle 必须为 JSON 对象')
    if 'bundle' in raw_bundle and isinstance(raw_bundle['bundle'], dict) and 'batches' not in raw_bundle:
        raw_bundle = raw_bundle['bundle']

    cfg = cfg or {}
    if 'batches' in raw_bundle and raw_bundle['batches']:
        bundle = copy.deepcopy(raw_bundle)
    elif 'points' in raw_bundle and raw_bundle['points']:
        # 兼容 studio.html 纯前端 file:// 导出的 offline_js_preview 格式
        raw_pts = raw_bundle['points']
        summary = raw_bundle.get('summary') or {}
        pts = []
        for row in raw_pts:
            if isinstance(row, dict):
                lng = float(row['lng'])
                lat = float(row['lat'])
                t_val = int(round(row.get('t', 0)))
                pace_val = float(row.get('pace', 6.5))
                dist_val = float(row.get('dist', 0.0))
                step_val = int(row.get('step', 0))
                ep_val = int(row.get('epoch', int(time.time())))
                cad_val = float(row.get('cadence', summary.get('cadence', 155.0)))
            else:
                lng, lat, t_val, pace_val, dist_val, step_val, ep_val = (
                    float(row[0]), float(row[1]), int(round(row[2])),
                    float(row[3]), float(row[4]), int(row[5]), int(row[6]),
                )
                cad_val = float(row[7]) if len(row) > 7 else float(summary.get('cadence', 155.0))
            spd_mps = 1000.0 / (max(0.5, pace_val) * 60.0)
            spd_str, _ = route.speed_mps_to_pace_str(spd_mps)
            pts.append({
                'lng': lng,
                'lat': lat,
                't': t_val,
                'pace': pace_val,
                'speed_str': spd_str,
                'dist': route.f32(dist_val),
                'step': step_val,
                'epoch': ep_val,
                'cadence': cad_val,
                'runStatus': '1',
                'fence': 'Y',
            })
        start_ep = (
            _parse_epoch(summary['start_time'])
            if summary.get('start_time')
            else (pts[0]['epoch'] - pts[0]['t'])
        )
        end_ep = (
            _parse_epoch(summary['end_time'])
            if summary.get('end_time')
            else (pts[-1]['epoch'] + 4)
        )
        dur_s = int(summary.get('duration_s') or max(1, pts[-1]['t'] + 2))
        dist_m = float(summary.get('distance_m') or pts[-1]['dist'])
        cps = [tuple(map(float, p[:2])) for p in (raw_bundle.get('checkpoints') or session.DEFAULT_POINTS)]
        meta = {
            'n': len(pts),
            'distance_m': round(dist_m, 2),
            'duration': dur_s,
            'pace': round((dur_s / 60.0) / max(0.01, dist_m / 1000.0), 2),
            'cadence': round(pts[-1]['step'] * 60.0 / max(1, dur_s), 1),
            'end_epoch': max(end_ep, int(pts[-1]['epoch']) + 4, start_ep + 1),
            'manage_order': list(summary.get('manage_order') or range(len(cps))),
        }
        bundle = session.assemble_session_bundle(
            pts, meta, cps, start_ep,
            record_id=str(raw_bundle.get('record_id') or 'STUDIO_OFFLINE_001'),
            batch_size=int(cfg.get('batch_size') or 60),
        )
    else:
        raise ValueError('无法识别的 Bundle 结构：缺少 batches 或 points 字段')

    batches = bundle.get('batches') or []
    if not batches:
        raise ValueError('bundle 没有 batches：至少需要 1 个批次（检查导出或 --batch-size 重切片）')
    if not (batches[0].get('cardPointList') or []):
        raise ValueError('bundle.batches[0].cardPointList 为空，拒绝推送')
    hdrs = bundle.setdefault('headers', {})
    st_pay = bundle.setdefault('start_payload', {})
    std_pay = bundle.setdefault('is_standard_payload', {})
    fin_pay = bundle.setdefault('finish_payload', {})

    dev_id = cfg.get('device_id') or hdrs.get('deviceId') or session.DEFAULT_DEVICE_ID
    dev_name = cfg.get('device_name') or hdrs.get('deviceName') or fin_pay.get('deviceName') or session.DEFAULT_DEVICE_NAME
    raw_sys = str(cfg.get('sys_version') or hdrs.get('sysVersion') or session.DEFAULT_SYS).replace('Android_', '')
    app_ver = str(cfg.get('app_version') or hdrs.get('version') or fin_pay.get('appEdition') or session.DEFAULT_VERSION)

    hdrs['deviceId'] = dev_id
    hdrs['deviceName'] = dev_name
    hdrs['sysVersion'] = raw_sys
    hdrs['version'] = app_ver

    ra_id = str(cfg.get('ra_id') or st_pay.get('raId') or fin_pay.get('raId') or session.DEFAULT_RA_ID)
    ra_area = str(cfg.get('ra_run_area') or st_pay.get('raRunArea') or fin_pay.get('raRunArea') or session.DEFAULT_RA_RUN_AREA)
    ra_type = str(cfg.get('ra_type') or st_pay.get('raType') or fin_pay.get('raType') or session.DEFAULT_RA_TYPE)
    st_pay.update({'raId': ra_id, 'raRunArea': ra_area, 'raType': ra_type})

    for p_obj in (std_pay, fin_pay):
        if p_obj:
            p_obj['deviceName'] = dev_name
            p_obj['sysEdition'] = 'Android_' + raw_sys
            p_obj['appEdition'] = app_ver
            p_obj['raId'] = int(ra_id) if str(ra_id).isdigit() else ra_id
            p_obj['raRunArea'] = ra_area
            p_obj['raType'] = ra_type

    first_batch = bundle['batches'][0]
    user_name = str(cfg.get('user_name') or first_batch.get('userName') or session.DEFAULT_USER_NAME)
    school_id = str(cfg.get('school_id') or first_batch.get('schoolId') or session.DEFAULT_SCHOOL_ID)
    rec_id = str(fin_pay.get('id') or first_batch.get('crsRunRecordId') or 'PUSH_SESSION_001')

    req_bs = int(cfg['batch_size']) if cfg.get('batch_size') else None
    if req_bs and req_bs >= 2:
        flat_cards = [pt for b in bundle['batches'] for pt in (b.get('cardPointList') or [])]
        new_batches = []
        for idx in range(0, len(flat_cards), req_bs):
            chunk = flat_cards[idx:idx + req_bs]
            if len(chunk) < 2 and new_batches:
                chunk = flat_cards[max(0, idx - req_bs):idx + 1]
                new_batches[-1] = _rebuild_batch_from_cards(chunk, rec_id, user_name, school_id)
                break
            new_batches.append(_rebuild_batch_from_cards(chunk, rec_id, user_name, school_id))
        if not new_batches:
            raise ValueError('重切片后没有批次（batch_size=%s, cards=%d）' % (req_bs, len(flat_cards)))
        bundle['batches'] = new_batches
        # 重切片后必须重建发送时刻表，否则 realtime 仍按旧批次末点等待
        try:
            st_ep = _parse_epoch(fin_pay.get('recordStartTime'))
            if fin_pay.get('recordEndTime'):
                ed_ep = _parse_epoch(fin_pay['recordEndTime'])
            else:
                ed_ep = st_ep + int(fin_pay.get('duration') or 0) + 2
            bundle['dispatch_schedule'] = session.build_dispatch_schedule(new_batches, st_ep, ed_ep)
        except (ValueError, KeyError, TypeError):
            bundle['dispatch_schedule'] = []
    else:
        for b in bundle['batches']:
            b['userName'] = user_name
            b['schoolId'] = school_id
    return bundle


def reanchor_bundle(bundle, target_start_epoch, server_start_str=None):
    """无损平移 Bundle 内所有点的 ts、recordStartTime 与 recordEndTime 至目标 T0。"""
    fin = bundle['finish_payload']
    std = bundle['is_standard_payload']
    orig_start_ep = _parse_epoch(fin['recordStartTime'])
    if fin.get('recordEndTime'):
        orig_end_ep = _parse_epoch(fin['recordEndTime'])
    else:
        orig_end_ep = orig_start_ep + int(fin.get('duration') or 0)
    if orig_end_ep <= orig_start_ep:
        orig_end_ep = orig_start_ep + max(1, int(fin.get('duration') or 1))

    delta = int(target_start_epoch) - orig_start_ep
    new_start_str = server_start_str or _fmt_epoch(int(target_start_epoch))
    new_end_ep = int(orig_end_ep + delta)
    new_end_str = _fmt_epoch(new_end_ep)

    if delta != 0:
        for b in bundle.get('batches') or []:
            for pt in b.get('cardPointList') or []:
                pt['ts'] = str(int(pt['ts']) + delta)
        for row in bundle.get('dispatch_schedule') or []:
            row['emit_epoch'] = int(row['emit_epoch']) + delta
            row['emit_time'] = _fmt_epoch(row['emit_epoch'])
            row['header_utc'] = str(row['emit_epoch'])

    if std is not None:
        std['recordStartTime'] = new_start_str
    fin['recordStartTime'] = new_start_str
    fin['recordEndTime'] = new_end_str
    if 'headers' in bundle:
        bundle['headers']['utc'] = str(new_end_ep)
    if isinstance(bundle.get('meta'), dict):
        bundle['meta']['end_epoch'] = new_end_ep
    return new_start_str, new_end_str, delta


def _sync_record_id(bundle, record_id):
    rid = str(record_id)
    for b in bundle.get('batches') or []:
        b['crsRunRecordId'] = rid
    if bundle.get('is_standard_payload'):
        bundle['is_standard_payload']['id'] = rid
    if bundle.get('finish_payload'):
        bundle['finish_payload']['id'] = rid


def inspect_bundle(bundle, cfg):
    """离线预检 Bundle 摘要（零网络 I/O）。"""
    batches = bundle.get('batches') or []
    cards = [pt for b in batches for pt in (b.get('cardPointList') or [])]
    fin = bundle.get('finish_payload') or {}
    hdrs = bundle.get('headers') or {}
    profile, pub_key, _ = resolve_keypair(cfg)
    sched = bundle.get('dispatch_schedule') or session.build_dispatch_schedule(
        batches,
        _parse_epoch(fin['recordStartTime']),
        _parse_epoch(fin.get('recordEndTime') or fin['recordStartTime']),
    )
    return {
        'ok': True,
        'mode': 'dry_run',
        'target_base': cfg['base'],
        'key_profile': profile,
        'pub_key_prefix': pub_key[:18] + '...',
        'points': len(cards),
        'batches': len(batches),
        'distance_km': float(fin.get('recordMileage') or 0.0),
        'duration_s': int(fin.get('duration') or 0),
        'pace': fin.get('recodePace'),
        'cadence': fin.get('recodeCadence'),
        'record_start_time': fin.get('recordStartTime'),
        'record_end_time': fin.get('recordEndTime'),
        'device_name': hdrs.get('deviceName'),
        'sys_version': hdrs.get('sysVersion'),
        'dispatch_steps': len(sched),
    }


def _build_client(cfg, bundle=None):
    _, pub_key, priv_key = resolve_keypair(cfg)
    hdrs = (bundle or {}).get('headers') or {}
    return PushClient(
        base=cfg['base'],
        token=cfg['token'],
        device_id=cfg.get('device_id') or hdrs.get('deviceId') or session.DEFAULT_DEVICE_ID,
        device_name=cfg.get('device_name') or hdrs.get('deviceName') or session.DEFAULT_DEVICE_NAME,
        version=cfg.get('app_version') or hdrs.get('version') or session.DEFAULT_VERSION,
        sys_version=cfg.get('sys_version') or hdrs.get('sysVersion') or session.DEFAULT_SYS,
        timeout=cfg.get('timeout', 30.0),
        pub_key=pub_key,
        priv_key=priv_key,
        auth_key=cfg.get('auth_key') or session.AUTH_KEY,
        proxy=cfg.get('proxy') or None,
        extra_headers=cfg.get('extra_headers') or {},
        user_agent=cfg.get('user_agent') or 'okhttp/4.9.1',
    )


def check_target(cfg, api_path=None):
    """只读执行 AppSysMsgApi/getHaveReadNum 或 run/getHomeRunInfo，校验加密/验签双向收发并保留同构抓包记录。"""
    guard_target_base(cfg['base'], allow_non_test_target=bool(cfg.get('allow_non_test_target')))
    profile, _, _ = resolve_keypair(cfg)
    cli = _build_client(cfg)
    endpoint = str(api_path or cfg.get('check_api') or 'AppSysMsgApi/getHaveReadNum').lstrip('/')
    t0 = time.time()
    r = cli.call(endpoint, {})
    elapsed_ms = round((time.time() - t0) * 1000.0, 1)
    j = r.get('json') or {}
    return {
        'ok': r.get('http') == 200 and j.get('code') == 200,
        'http': r.get('http'),
        'elapsed_ms': elapsed_ms,
        'target_base': cli.base,
        'check_api': endpoint,
        'key_profile': profile,
        'response': j,
        'plain': r.get('plain') if not j else None,
        'last_request_capture': cli.captured_requests[-1] if cli.captured_requests else None,
        'captured_requests': list(cli.captured_requests),
    }


def push_session_bundle(raw_bundle, cfg, progress_cb=None):
    """将已组装（或预览导出）的会话包走完整国密协议分批推送到目标可控测试服务器。"""
    guard_target_base(cfg['base'], allow_non_test_target=bool(cfg.get('allow_non_test_target')))
    profile, _, _ = resolve_keypair(cfg)
    bundle = normalize_bundle(raw_bundle, cfg=cfg)
    cli = _build_client(cfg, bundle=bundle)

    time_anchor = str(cfg.get('time_anchor') or 'server').lower()
    if time_anchor not in ('server', 'bundle', 'now'):
        raise ValueError('不支持的 time_anchor=%s（可选 server / bundle / now）' % time_anchor)
    pace_mode = str(cfg.get('pace_mode') or 'realtime').lower()
    if pace_mode not in ('burst', 'interval', 'realtime'):
        raise ValueError('不支持的 pace_mode=%s（可选 burst / interval / realtime）' % pace_mode)
    # 节奏护栏：非回环目标必须 realtime，否则 start→finish 的收包间隔与 duration/ts 矛盾。
    session.enforce_upload_pacing(cfg['base'], pace_mode=pace_mode)

    t0 = time.time()
    reanchored = False
    anchor_delta_s = 0
    if time_anchor == 'now':
        _, _, d_now = reanchor_bundle(bundle, int(time.time()))
        reanchored = True
        anchor_delta_s = d_now

    steps = []
    # 1) run/start
    r_st = cli.call('run/start', bundle['start_payload'])
    j_st = r_st.get('json') or {}
    if r_st.get('http') != 200 or j_st.get('code') != 200:
        return {
            'ok': False,
            'target_base': cli.base,
            'key_profile': profile,
            'error': 'run/start 失败: %s' % json.dumps(r_st, ensure_ascii=False)[:400],
            'start_response': r_st,
            'steps': steps,
            'last_request_capture': cli.captured_requests[-1] if cli.captured_requests else None,
            'captured_requests': list(cli.captured_requests),
        }

    st_data = j_st.get('data') or {}
    record_id = str(st_data.get('id') or bundle['finish_payload'].get('id') or 'PUSH_%d' % int(t0))
    _sync_record_id(bundle, record_id)

    srv_start_str = st_data.get('recordStartTime')
    if time_anchor == 'server' and srv_start_str:
        srv_ep = _parse_epoch(srv_start_str)
        _, _, d_srv = reanchor_bundle(bundle, srv_ep, server_start_str=srv_start_str)
        reanchored = True
        anchor_delta_s = d_srv

    rec_start_time = bundle['finish_payload']['recordStartTime']
    rec_end_time = bundle['finish_payload']['recordEndTime']
    steps.append({
        'stage': 'run/start',
        'http': r_st.get('http'),
        'code': j_st.get('code'),
        'detail': 'id=%s | T0=%s' % (record_id, rec_start_time),
    })

    # 2) run/splitPointCheating (Gzip + SM4)
    interval_sec = float(cfg.get('interval_sec') if cfg.get('interval_sec') is not None else 0.15)
    batches = bundle['batches']
    aborted = False
    aborted_reason = ''
    batch_errors = []
    sent_batches = 0
    for b_idx, b_pay in enumerate(batches):
        utc_ov = None
        if pace_mode == 'realtime':
            emit_ep = int(b_pay['cardPointList'][-1]['ts'])
            wait_s = max(0.0, emit_ep - time.time())
            if wait_s > 0.0:
                time.sleep(wait_s)
            utc_ov = emit_ep
        r_b = cli.call('run/splitPointCheating', b_pay, gz=True, utc_override=utc_ov)
        j_b = r_b.get('json') or {}
        d_b = j_b.get('data') if isinstance(j_b.get('data'), dict) else {}
        step_row = {
            'stage': 'batch_%d' % (b_idx + 1),
            'http': r_b.get('http'),
            'code': d_b.get('code') if d_b else j_b.get('code'),
            'points': len(b_pay.get('cardPointList') or []),
            'detail': d_b.get('msg') or j_b.get('msg', ''),
        }
        steps.append(step_row)
        if progress_cb:
            progress_cb(b_idx + 1, len(batches), step_row)
        sent_batches += 1
        # HTTP 层失败/重定向/解密失败：必须中断，不能继续发 finish 掩盖数据缺失
        if r_b.get('error') or r_b.get('http') != 200:
            step_row['error'] = r_b.get('error') or ('HTTP %s' % r_b.get('http'))
            batch_errors.append(step_row)
            aborted = True
            aborted_reason = '批次 %d 请求失败：%s' % (b_idx + 1, step_row['error'])
            break
        # 业务码异常（真机放行是 "1"）：计错；abort_on_cheat 或 code=="0" 时中止
        if step_row['code'] is not None and str(step_row['code']) not in ('1', '200'):
            step_row['business_error'] = True
            batch_errors.append(step_row)
            if cfg.get('abort_on_cheat') or str(step_row['code']) == '0':
                aborted = True
                aborted_reason = '批次 %d 业务码异常：%s' % (b_idx + 1, step_row['code'])
                break
        if pace_mode == 'interval' and interval_sec > 0 and b_idx + 1 < len(batches):
            time.sleep(interval_sec)

    if aborted or cfg.get('no_finish'):
        return {
            'ok': (not aborted),
            'target_base': cli.base,
            'key_profile': profile,
            'elapsed_ms': round((time.time() - t0) * 1000.0, 1),
            'record_id': record_id,
            'time_anchor': time_anchor,
            'reanchored': reanchored,
            'anchor_delta_s': anchor_delta_s,
            'record_start_time': rec_start_time,
            'record_end_time': rec_end_time,
            'aborted_on_cheat': aborted,
            'aborted_reason': aborted_reason or ('作弊标记拦截' if aborted else ''),
            'no_finish': bool(cfg.get('no_finish')),
            'finish_msg': (('已提前中止：' + aborted_reason) if aborted
                           else '已按 --no-finish 跳过结算'),
            'qualified': None,
            'audit': None,
            'steps': steps,
            'batch_errors': batch_errors,
            'sent_batches': sent_batches,
            'start_data': st_data,
            'last_request_capture': cli.captured_requests[-1] if cli.captured_requests else None,
            'captured_requests': list(cli.captured_requests),
        }

    fin_utc_ov = None
    if pace_mode == 'realtime':
        end_ep = _parse_epoch(rec_end_time)
        wait_fin = max(0.0, end_ep - time.time())
        if wait_fin > 0.0:
            time.sleep(wait_fin)
        fin_utc_ov = int(time.time())

    # 3) run/isStandard & run/finish
    r_std = cli.call('run/isStandard', bundle['is_standard_payload'], utc_override=fin_utc_ov)
    j_std = r_std.get('json') or {}
    d_std = j_std.get('data') if isinstance(j_std.get('data'), dict) else {}
    steps.append({
        'stage': 'run/isStandard',
        'http': r_std.get('http'),
        'code': j_std.get('code'),
        'detail': 'isStandard=%s' % d_std.get('isStandard'),
    })

    r_fin = cli.call('run/finish', bundle['finish_payload'], utc_override=fin_utc_ov)
    j_fin = r_fin.get('json') or {}
    d_fin = j_fin.get('data') if isinstance(j_fin.get('data'), dict) else {}
    steps.append({
        'stage': 'run/finish',
        'http': r_fin.get('http'),
        'code': j_fin.get('code'),
        'detail': j_fin.get('msg', ''),
    })

    return {
        'ok': r_fin.get('http') == 200 and j_fin.get('code') == 200,
        'target_base': cli.base,
        'key_profile': profile,
        'elapsed_ms': round((time.time() - t0) * 1000.0, 1),
        'record_id': record_id,
        'time_anchor': time_anchor,
        'reanchored': reanchored,
        'anchor_delta_s': anchor_delta_s,
        'record_start_time': rec_start_time,
        'record_end_time': rec_end_time,
        'finish_msg': j_fin.get('msg', ''),
        'qualified': d_fin.get('qualified'),
        'audit': d_fin.get('sandboxAudit'),
        'steps': steps,
        'start_data': st_data,
        'is_standard_response': j_std,
        'finish_response': j_fin,
        'batch_errors': batch_errors,
        'sent_batches': sent_batches,
        'last_request_capture': cli.captured_requests[-1] if cli.captured_requests else None,
        'captured_requests': list(cli.captured_requests),
    }


_SENSITIVE_KEYS = ('token', 'cookie', 'authorization', 'set-cookie', 'sign', 'cipherkey')


def _redact_capture(obj):
    """落盘前脱敏：headers 里的 token/cookie/sign 等一律替换，避免 --dump-requests 泄露凭据。"""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if str(k).lower() in _SENSITIVE_KEYS and v not in (None, ''):
                out[k] = '***REDACTED***'
            else:
                out[k] = _redact_capture(v)
        return out
    if isinstance(obj, list):
        return [_redact_capture(x) for x in obj]
    return obj


def _parse_kv_headers(items):
    out = {}
    for raw in items or []:
        if '=' not in raw:
            raise ValueError('--extra-header 格式应为 KEY=VAL: %s' % raw)
        k, v = raw.split('=', 1)
        out[k.strip()] = v.strip()
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(prog='yunzhi-workbench push', description='云运动可控测试服务器独立推送程序（SM2+SM4+Gzip+MD5）')
    ap.add_argument('--config', default=None, help='可选：JSON 推送目标配置文件路径')
    ap.add_argument('--request-json', '--from-capture', dest='request_json', default=None,
                    help='可选：导入抓包 request.json（自动提取 token/deviceId/deviceName/version/sysVersion/User-Agent，默认不覆盖 --base）')
    ap.add_argument('--use-capture-url', action='store_true',
                    help='显式允许从 --request-json 中的 url 提取 /m-api/ 基地址（仍受生产地址安全护栏校验）')
    ap.add_argument('--bundle', default=None, help='待推送会话包 JSON（session --dump-bundle 或 studio 导出）')
    ap.add_argument('--base', default=None, help='目标测试服 m-api 基地址（默认 http://127.0.0.1:8766/m-api/）')
    ap.add_argument('--token', default=None, help='目标测试服 ACCESS_TOKEN')
    ap.add_argument('--key-profile', choices=['sandbox', 'official', 'custom'], default=None,
                    help='SM2 公钥档位：sandbox=测试沙箱公钥；official=APK Release公钥；custom=配合 --pub-key')
    ap.add_argument('--pub-key', default=None, help='自定义 SM2 公钥（Base64）')
    ap.add_argument('--priv-key', default=None, help='可选：自定义 SM2 私钥（Base64，满足 Hutool 构造）')
    ap.add_argument('--auth-key', default=None, help='Header MD5 sign 的 appsecret（默认官方逆向值）')
    ap.add_argument('--proxy', default=None, help='可选：HTTP 代理地址，如 http://127.0.0.1:8080')
    ap.add_argument('--timeout', type=float, default=None, help='单次请求超时（秒）')
    ap.add_argument('--extra-header', action='append', default=None, help='可选：额外请求头 KEY=VAL（可多次）')
    ap.add_argument('--device-id', default=None)
    ap.add_argument('--device-name', default=None)
    ap.add_argument('--sys-version', default=None)
    ap.add_argument('--app-version', default=None)
    ap.add_argument('--user-name', default=None)
    ap.add_argument('--school-id', default=None)
    ap.add_argument('--ra-id', default=None)
    ap.add_argument('--ra-run-area', default=None)
    ap.add_argument('--ra-type', default=None)
    ap.add_argument('--batch-size', type=int, default=None, help='可选：按新批大小重切片（例如 40 或 60）')
    ap.add_argument('--clear', nargs='+', default=None, metavar='KEY',
                    help='显式清空配置字段（如 --clear token proxy）；空字符串视为"未提供"，不能用于清空')
    ap.add_argument('--time-anchor', choices=['server', 'bundle', 'now'], default=None,
                    help='时间锚定策略：server=按 run/start 返回 T0 自动平移（推荐）；bundle=保持原 ts；now=对齐本机当前时间')
    ap.add_argument('--keep-bundle-ts', action='store_true', help='--time-anchor bundle 的别名（保留原时间戳做异常测试）')
    ap.add_argument('--pace-mode', choices=['burst', 'interval', 'realtime'], default=None,
                    help='分批节奏：realtime=1:1 实时伴随（默认，非回环目标强制）；'
                         'burst=无间隔 / interval=固定间隔（仅 127.0.0.1 沙盒）')
    ap.add_argument('--interval-sec', type=float, default=None, help='interval 模式下批次间隔秒数（默认 0.15）')
    ap.add_argument('--no-finish', action='store_true', help='只上传轨迹批次，不调用 isStandard/finish')
    ap.add_argument('--abort-on-cheat', action='store_true', help='若 splitPointCheating 返回 code="0" 则立即中止')
    ap.add_argument('--allow-non-test-target', action='store_true', help='显式确认允许访问非内置白名单/疑似生产地址')
    ap.add_argument('--check', action='store_true', help='只读：向目标测试服发送只读探测校验连通与加密')
    ap.add_argument('--check-api', default=None,
                    help='配合 --check 指定只读接口路径（默认 AppSysMsgApi/getHaveReadNum，可选 run/getHomeRunInfo）')
    ap.add_argument('--probe', action='store_true',
                    help='快捷探针：等价于 --check --check-api AppSysMsgApi/getHaveReadNum（加密 {} 仅 217B）')
    ap.add_argument('--send', action='store_true', help='执行实际会话推送（需配合 --bundle）')
    ap.add_argument('--out-receipt', default=None, help='推送完成后保存结构化回执 JSON 到指定路径')
    ap.add_argument('--dump-requests', default=None,
                    help='按抓包 request.json 同构格式保存本次实际发出的 HTTP 报文记录')
    args = ap.parse_args(argv)

    if args.probe:
        args.check = True
        args.check_api = 'AppSysMsgApi/getHaveReadNum'

    overrides = {
        'base': args.base,
        'token': args.token,
        'key_profile': args.key_profile,
        'pub_key': args.pub_key,
        'priv_key': args.priv_key,
        'auth_key': args.auth_key,
        'proxy': args.proxy,
        'timeout': args.timeout,
        'extra_headers': _parse_kv_headers(args.extra_header),
        'device_id': args.device_id,
        'device_name': args.device_name,
        'sys_version': args.sys_version,
        'app_version': args.app_version,
        'check_api': args.check_api,
        'user_name': args.user_name,
        'school_id': args.school_id,
        'ra_id': args.ra_id,
        'ra_run_area': args.ra_run_area,
        'ra_type': args.ra_type,
        'batch_size': args.batch_size,
        'time_anchor': 'bundle' if args.keep_bundle_ts else args.time_anchor,
        'pace_mode': args.pace_mode,
        'interval_sec': args.interval_sec,
        'no_finish': True if args.no_finish else None,
        'abort_on_cheat': True if args.abort_on_cheat else None,
        'allow_non_test_target': True if args.allow_non_test_target else None,
    }

    try:
        cfg = load_push_config(
            overrides=overrides,
            config_path=args.config,
            request_json=args.request_json,
            use_capture_url=bool(args.use_capture_url),
        )
        if args.clear:
            for key in args.clear:
                if key not in cfg:
                    print('[!] --clear 未知字段：%s（已忽略）' % key)
                    continue
                cfg[key] = False if isinstance(cfg[key], bool) else ''
            print('[*] 已清空配置字段:', ', '.join(args.clear))
        guard_target_base(cfg['base'], allow_non_test_target=bool(cfg.get('allow_non_test_target')))
        resolve_keypair(cfg)
    except Exception as exc:
        print('[!] 配置校验失败:', exc)
        sys.exit(2)

    all_captured = []

    def _flush_captured():
        if args.dump_requests and all_captured:
            dp = Path(args.dump_requests)
            dp.parent.mkdir(parents=True, exist_ok=True)
            out_obj = all_captured[0] if len(all_captured) == 1 else all_captured
            dp.write_text(json.dumps(_redact_capture(out_obj), ensure_ascii=False, indent=2),
                          encoding='utf-8')
            print('[*] 抓包同构请求记录已写入（token/cookie 已脱敏）:', dp)

    if args.check:
        res = check_target(cfg)
        all_captured.extend(res.get('captured_requests') or [])
        print('[*] 只读收发自检 (%s -> %s, profile=%s): ok=%s HTTP=%s 耗时=%.1fms' % (
            res['target_base'], res.get('check_api'), res['key_profile'],
            res['ok'], res['http'], res['elapsed_ms']))
        print(json.dumps(res['response'] or {'plain': res['plain']}, ensure_ascii=False)[:600])
        if not res['ok']:
            _flush_captured()
            sys.exit(3)
        if not args.send:
            _flush_captured()
            return

    if not args.bundle:
        print('[!] 未指定 --bundle <session_bundle.json>；若仅做连通测试请加 --check 或 --probe')
        sys.exit(2)

    raw_bundle = json.loads(Path(args.bundle).read_text(encoding='utf-8-sig'))
    bundle = normalize_bundle(raw_bundle, cfg=cfg)

    if not args.send:
        info = inspect_bundle(bundle, cfg)
        print('[*] 离线预检完成（未加 --send，零网络请求）：')
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return

    print('[*] 开始向可控测试服推送: base=%s | key_profile=%s | anchor=%s | pace=%s' % (
        cfg['base'], cfg['key_profile'], cfg['time_anchor'], cfg['pace_mode']))

    def _on_batch(idx, total, row):
        print('    batch %d/%d -> HTTP %s code=%s (%s点) %s' % (
            idx, total, row['http'], row['code'], row['points'], row['detail']))

    try:
        receipt = push_session_bundle(bundle, cfg, progress_cb=_on_batch)
    except ValueError as exc:
        print('[!] 推送被拒绝：', exc)
        sys.exit(2)
    all_captured.extend(receipt.get('captured_requests') or [])
    print('[*] 推送结束: ok=%s | record_id=%s | qualified=%s | reanchored=%s (Δ=%ss) | msg=%s' % (
        receipt.get('ok'), receipt.get('record_id'), receipt.get('qualified'),
        receipt.get('reanchored'), receipt.get('anchor_delta_s'), receipt.get('finish_msg')))
    if receipt.get('audit'):
        aud = receipt['audit']
        print('[*] 测试服审计回执: Tier1=%s | Tier2=%s | 窗口=%s | 累计=%s 次 / %.2f km' % (
            aud.get('tier1', {}).get('passed'), aud.get('tier2', {}).get('passed'),
            aud.get('in_school_window'), aud.get('validCount'), float(aud.get('totalDistanceKm', 0.0))))

    _flush_captured()
    if args.out_receipt:
        out_p = Path(args.out_receipt)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding='utf-8')
        print('[*] 推送回执已写入:', out_p)

    if not receipt.get('ok'):
        sys.exit(4)


if __name__ == '__main__':
    main()
