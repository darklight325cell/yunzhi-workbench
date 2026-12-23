#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""本地回环国密沙箱服务端（仅监听 127.0.0.1，用于无风险加密收发与完整推送联调）。"""
import argparse
import base64
import copy
import functools
import gzip
import hashlib
import hmac
import json
import os
import sys
import threading
import time
import zlib
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from gmssl import sm2
from gmssl.sm4 import CryptSM4, SM4_DECRYPT, SM4_ENCRYPT

from ..paths import WEBUI_DIR
from ..timeutil import format_epoch_cn, parse_epoch_cn
from . import route, validator

AUTH_KEY = 'pie0hDSfMRINRXc7s1UIXfkE'
PLATFORM = 'android'
SANDBOX_PRIVATE_KEY_B64 = 'P3s0+rMuY4Nt5cUWuOCjMhDzVNdom+W0RvdV6ngM+/E='
SANDBOX_PUBLIC_KEY_B64 = 'BL7JvEAV7Wci0h5YAysN0BPNVdcUhuyJszJLRwnurav0CGftcrVcvrWeCPBIjIIBF371teRbrCS9V1Wyq7i3Arc='
MAX_BODY_BYTES = 5 * 1024 * 1024
MAX_DECOMP_BYTES = 16 * 1024 * 1024
MAX_RECORDS = 200

DEFAULT_FENCE = [
    (117.206886, 31.7745), (117.206886, 31.774373), (117.206887, 31.774274),
    (117.206887, 31.774155), (117.206882, 31.774023), (117.206898, 31.773946),
    (117.206898, 31.773836), (117.206895, 31.773638), (117.2069, 31.773369),
    (117.206858, 31.773256), (117.206795, 31.773102), (117.206677, 31.773054),
    (117.206516, 31.773026), (117.206403, 31.773026), (117.20621, 31.773054),
    (117.206033, 31.773113), (117.205876, 31.773196), (117.205823, 31.773501),
    (117.205822, 31.773709), (117.20582, 31.773938), (117.205825, 31.77412),
    (117.205825, 31.774334), (117.205858, 31.77454), (117.205986, 31.77465),
    (117.206129, 31.774724), (117.206234, 31.774747), (117.206331, 31.774744),
    (117.206452, 31.774755), (117.206539, 31.774737), (117.206636, 31.77471),
    (117.206711, 31.774678), (117.206812, 31.774654),
]
DEFAULT_POINTS = [
    (117.205977, 31.774414), (117.205982, 31.773944), (117.205992, 31.773411),
    (117.206644, 31.773429), (117.206636, 31.773926), (117.206652, 31.774397),
]
CAMPUS_FENCE = [
    (117.2065, 31.7720), (117.2145, 31.7720),
    (117.2145, 31.7775), (117.2065, 31.7775),
]
CAMPUS_POINTS = [
    (117.209729, 31.772317), (117.211008, 31.772021),
    (117.212034, 31.774222), (117.211321, 31.774904),
]


def _make_sm2_server(priv_key_b64=SANDBOX_PRIVATE_KEY_B64, pub_key_b64=SANDBOX_PUBLIC_KEY_B64):
    priv_h = base64.b64decode(priv_key_b64).hex()
    pub_raw = base64.b64decode(pub_key_b64)
    pub_h = (pub_raw[1:] if len(pub_raw) == 65 and pub_raw[0] == 4 else pub_raw).hex()
    return sm2.CryptSM2(public_key=pub_h, private_key=priv_h, mode=1)


def _norm_headers(headers):
    return {str(k).lower(): str(v) for k, v in (headers or {}).items()}


def _parse_clock_arg(val):
    if val is None or val == '':
        return None
    if isinstance(val, (int, float)):
        return int(val)
    s = str(val).strip().replace('T', ' ')
    try:
        return parse_epoch_cn(s)
    except ValueError:
        return int(s)


class MockMapiEngine:
    """线程安全的国密 m-api 沙箱/可控测试服务端引擎（真实执行 SM2+SM4+Gzip+MD5 验签与四级体检）。"""

    def __init__(self, auth_key=AUTH_KEY, pub_key_b64=SANDBOX_PUBLIC_KEY_B64,
                 priv_key_b64=SANDBOX_PRIVATE_KEY_B64, fixed_clock_epoch=None):
        self._lock = threading.Lock()
        self.utc_window_s = int(os.environ.get('YZ_SANDBOX_UTC_WINDOW', '300'))
        self.auth_key = str(auth_key or AUTH_KEY)
        self.pub_key_b64 = str(pub_key_b64 or SANDBOX_PUBLIC_KEY_B64)
        self.priv_key_b64 = str(priv_key_b64 or SANDBOX_PRIVATE_KEY_B64)
        self.fixed_clock_epoch = _parse_clock_arg(fixed_clock_epoch)
        self._sm2 = _make_sm2_server(self.priv_key_b64, self.pub_key_b64)
        self.reset()

    def _now_epoch(self):
        return int(self.fixed_clock_epoch) if self.fixed_clock_epoch is not None else int(time.time())

    def reset(self):
        with self._lock:
            self._seq = 0
            self.total_distance_km = 0.0
            self.valid_count = 0
            self.records = {}
            self.recent_logs = []
            self.last_capture_request = None
            self._seen_uuids = {}

    def _append_log(self, entry):
        self.recent_logs.append(entry)
        if len(self.recent_logs) > 80:
            self.recent_logs = self.recent_logs[-80:]

    def get_last_capture_request(self):
        with self._lock:
            return copy.deepcopy(self.last_capture_request) if self.last_capture_request else {}

    def verify_headers(self, headers):
        h = _norm_headers(headers)
        token = h.get('token', '').strip()
        if not token:
            return False, '缺少 token 请求头'
        if h.get('isapp', '') != 'app' or h.get('platform', '') != PLATFORM:
            return False, 'isApp/platform 非法'
        utc = h.get('utc', '')
        uid = h.get('uuid', '').upper()
        sign = h.get('sign', '').lower()
        if not utc or not uid or not sign:
            return False, '缺少 utc/uuid/sign 签名头'
        try:
            utc_val = int(utc)
        except ValueError:
            return False, 'utc 不是整数秒'
        now = self._now_epoch()
        if abs(now - utc_val) > self.utc_window_s:
            return False, 'utc 超出允许窗口（偏差 %ds > %ds）' % (abs(now - utc_val), self.utc_window_s)
        expected = hashlib.md5(
            ('platform=%s&utc=%s&uuid=%s&appsecret=%s' % (PLATFORM, utc, uid, self.auth_key)).encode('utf-8')
        ).hexdigest().lower()
        if not hmac.compare_digest(sign, expected):
            return False, 'MD5 sign 验签不匹配'
        with self._lock:
            if uid in self._seen_uuids:
                return False, 'uuid 重放（该 uuid 已在窗口内使用过）'
            self._seen_uuids[uid] = utc_val
            cutoff = now - self.utc_window_s
            for key in [k for k, v in self._seen_uuids.items() if v < cutoff]:
                self._seen_uuids.pop(key, None)
        return True, h

    def decrypt_request(self, raw_body):
        raw_bytes = raw_body.encode('utf-8') if isinstance(raw_body, str) else bytes(raw_body)
        if len(raw_bytes) > MAX_BODY_BYTES:
            raise ValueError('请求体超过大小限制 (%d bytes)' % MAX_BODY_BYTES)
        envelope = json.loads(raw_bytes.decode('utf-8'))
        if not isinstance(envelope, dict):
            raise ValueError('请求信封必须是 JSON 对象')
        cipher_b64 = envelope.get('cipherKey')
        content_b64 = envelope.get('content')
        if not isinstance(cipher_b64, str) or not isinstance(content_b64, str):
            raise ValueError('缺少有效的 cipherKey/content 字符串字段')

        try:
            cipher_raw = base64.b64decode(cipher_b64)
        except (ValueError, TypeError) as exc:
            raise ValueError('cipherKey 不是合法 Base64: %s' % exc)
        cipher_body = cipher_raw[1:] if len(cipher_raw) > 1 and cipher_raw[0] == 4 else cipher_raw
        if len(cipher_body) < 97:  # C1(65) + C3(32) + 至少 1 字节 C2
            raise ValueError('cipherKey 密文长度不足（%d bytes）' % len(cipher_body))
        try:
            key_b64 = self._sm2.decrypt(cipher_body).decode('utf-8').strip()
        except Exception as exc:  # gmssl 在 C3 摘要不符/密文损坏时抛错
            raise ValueError('SM2 解密失败（C3 摘要/密文损坏）: %s' % exc)
        try:
            sm4_key = base64.b64decode(key_b64)
        except (ValueError, TypeError) as exc:
            raise ValueError('SM2 解出的 SM4 key 不是合法 Base64: %s' % exc)
        if len(sm4_key) not in (16, 24, 32):
            raise ValueError('SM4 key 长度非法（%d bytes）' % len(sm4_key))
        try:
            content_raw = base64.b64decode(content_b64)
        except (ValueError, TypeError) as exc:
            raise ValueError('content 不是合法 Base64: %s' % exc)
        if not content_raw or len(content_raw) % 16 != 0:
            raise ValueError('SM4 密文长度必须非空且为 16 的倍数（当前 %d）' % len(content_raw))

        sm4 = CryptSM4()
        sm4.set_key(sm4_key, SM4_DECRYPT)
        try:
            dec = sm4.crypt_ecb(content_raw)  # gmssl 会校验 PKCS5 填充并在非法时抛错
        except Exception as exc:
            raise ValueError('SM4 解密/去填充失败（密文或 key 不匹配）: %s' % exc)
        if not dec:
            raise ValueError('SM4 解密结果为空')
        is_gzip = len(dec) >= 2 and dec[0] == 0x1F and dec[1] == 0x8B
        if is_gzip:
            dobj = zlib.decompressobj(16 + zlib.MAX_WBITS)
            plain_bytes = dobj.decompress(dec, MAX_DECOMP_BYTES + 1)
            if len(plain_bytes) > MAX_DECOMP_BYTES or dobj.unconsumed_tail:
                raise ValueError('gzip 解压体积超过上限 (%d bytes)' % MAX_DECOMP_BYTES)
            plain_bytes += dobj.flush(MAX_DECOMP_BYTES + 1 - len(plain_bytes))
            if len(plain_bytes) > MAX_DECOMP_BYTES:
                raise ValueError('gzip 解压体积超过上限 (%d bytes)' % MAX_DECOMP_BYTES)
        else:
            plain_bytes = dec
        payload = json.loads(plain_bytes.decode('utf-8', 'replace'))
        if not isinstance(payload, dict):
            raise ValueError('解密后的载荷必须是 JSON 对象')
        meta_info = {
            'cipher_len': len(cipher_b64),
            'content_len': len(content_b64),
            'gzip': is_gzip,
            'plain_bytes': len(plain_bytes),
        }
        return key_b64, payload, meta_info

    def encrypt_response(self, key_b64, obj, gz=False):
        raw = json.dumps(obj, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
        if gz:
            raw = gzip.compress(raw)
        sm4 = CryptSM4()
        sm4.set_key(base64.b64decode(key_b64), SM4_ENCRYPT)
        enc = sm4.crypt_ecb(raw)
        return base64.b64encode(enc).decode('ascii')

    def _in_window(self, epoch_s):
        from datetime import datetime
        from ..timeutil import CN_TZ
        return 6 <= datetime.fromtimestamp(int(epoch_s), CN_TZ).hour < 22

    def _history_summary_data_locked(self):
        rows = []
        total = 0.0
        month_map = {}
        for rid, rec in self.records.items():
            fin = rec.get('finish_payload') or {}
            if not fin:
                continue
            dist = float(fin.get('recordMileage') or 0.0)
            if rec.get('status') == 'qualified':
                total += dist
            start_t = str(fin.get('recordStartTime') or rec.get('recordStartTime') or '')
            ym = start_t[:7] if len(start_t) >= 7 else '----'
            row = {
                'id': rid,
                'endTime': (fin.get('recordEndTime') or rec.get('recordStartTime') or '')[-5:],
                'recordStartTime': fin.get('recordStartTime') or rec.get('recordStartTime'),
                'recordEndTime': fin.get('recordEndTime') or rec.get('recordStartTime'),
                'recordMileage': dist,
                'recodePace': fin.get('recodePace'),
                'recodeCadence': fin.get('recodeCadence'),
                'recodeDislikes': fin.get('recodeDislikes'),
                'duration': fin.get('duration'),
                'isQualified': '1' if rec.get('status') == 'qualified' else '2',
                'effectiveNum': '1' if rec.get('status') == 'qualified' else '0',
                'raName': '沙箱测试跑',
                'runYearMonth': ym,
            }
            rows.append(row)
            month_map.setdefault(ym, []).append(row)
        rank = []
        for ym, items in sorted(month_map.items(), reverse=True):
            rank.append({
                'year': ym[:4],
                'month': ym[5:7] if len(ym) >= 7 else '',
                'monthKm': round(sum(float(x['recordMileage'] or 0) for x in items), 2),
                'rankList': items,
            })
        return {
            'isLiveStatus': 'N',
            'sumKm': round(total, 2),
            'sumNumber': str(len(rows)),
            'isMorning': 'N',
            'rank': rank,
        }

    def handle_mapi(self, subpath, headers, raw_body, remote_addr=None):
        """处理单个加密 m-api 请求，返回 (http_status, response_text, audit_entry)。"""
        t_start = time.time()
        path = str(subpath).lstrip('/')
        raw_hdr_dict = {str(k): str(v) for k, v in (headers or {}).items()}
        ok_hdr, h_or_msg = self.verify_headers(headers)
        if not ok_hdr:
            err = {'code': 401, 'msg': h_or_msg}
            with self._lock:
                self._append_log({'path': path, 'status': 401, 'error': h_or_msg})
            return 401, json.dumps(err, ensure_ascii=False), {'path': path, 'code': 401, 'error': h_or_msg}

        try:
            key_b64, body, io_meta = self.decrypt_request(raw_body)
        except Exception as exc:
            err = {'code': 400, 'msg': '国密 SM2/SM4 解密失败: %s' % exc}
            with self._lock:
                self._append_log({'path': path, 'status': 400, 'error': str(exc)})
            return 400, json.dumps(err, ensure_ascii=False), {'path': path, 'code': 400, 'error': str(exc)}

        now_ep = self._now_epoch()
        gz_resp = False

        try:
            with self._lock:
                if path == 'AppSysMsgApi/getHaveReadNum':
                    resp_obj = {
                        'code': 200,
                        'msg': '操作成功',
                        'data': {'haveReadNum': 0, 'noReadNum': 0, 'totalNum': 0},
                    }

                elif path == 'run/getHomeRunInfo':
                    fence_str = '|'.join('%.6f,%.6f' % (p[0], p[1]) for p in DEFAULT_FENCE)
                    pts_str = '|'.join('%.6f,%.6f' % (p[0], p[1]) for p in DEFAULT_POINTS)
                    resp_obj = {
                        'code': 200,
                        'msg': '操作成功',
                        'data': {
                            'distance': round(self.total_distance_km, 2),
                            'validCount': self.valid_count,
                            'cralist': [{
                                'id': 36,
                                'raType': 'T3',
                                'raRunArea': 'school:run:task:100:2:R0:1:1:36',
                                'raDislikes': 5,
                                'cardRange': 20.0,
                                'raSingleMileageMin': 2.0,
                                'fence': fence_str,
                                'points': pts_str,
                            }],
                        },
                    }

                elif path in ('run/myInfoCrsRunInfo', 'run/crsReocordInfoList'):
                    resp_obj = {
                        'code': 200,
                        'msg': '操作成功',
                        'data': self._history_summary_data_locked(),
                    }

                elif path == 'run/crsReocordInfo':
                    rid = str(body.get('id') or '')
                    rec = self.records.get(rid)
                    if rec is None:
                        resp_obj = {'code': 500, 'msg': '服务异常，请稍后重试！'}
                    else:
                        fin = rec.get('finish_payload') or {}
                        pts = []
                        for b in rec.get('batches') or []:
                            for pt in b.get('cardPointList') or []:
                                pts.append(pt)
                        resp_obj = {
                            'code': 200, 'msg': '操作成功',
                            'data': {
                                'id': rid,
                                'recordStartTime': fin.get('recordStartTime') or rec.get('recordStartTime'),
                                'recordEndTime': fin.get('recordEndTime'),
                                'recordMileage': float(fin.get('recordMileage') or 0.0),
                                'recodePace': fin.get('recodePace'),
                                'recodeCadence': fin.get('recodeCadence'),
                                'recodeDislikes': fin.get('recodeDislikes'),
                                'duration': fin.get('duration'),
                                'isQualified': '1' if rec.get('status') == 'qualified' else '2',
                                'pointsList': pts,
                                'manageList': fin.get('manageList') or [],
                            },
                        }

                elif path == 'run/start':
                    while len(self.records) >= MAX_RECORDS:
                        oldest_key = next(iter(self.records))
                        self.records.pop(oldest_key, None)
                    self._seq += 1
                    rec_id = 'SBX_%d_%03d' % (now_ep, self._seq)
                    rec_start_str = format_epoch_cn(now_ep)
                    warn_msg = '' if self._in_window(now_ep) else '跑步不在每天规定时间 06:00 到 22:00 内'
                    self.records[rec_id] = {
                        'id': rec_id,
                        'created_epoch': now_ep,
                        'recordStartTime': rec_start_str,
                        'headers': h_or_msg,
                        'start_payload': body,
                        'batches': [],
                        'warnContent': warn_msg,
                        'status': 'running',
                        'audit': None,
                    }
                    resp_obj = {
                        'code': 200,
                        'msg': '操作成功',
                        'data': {
                            'id': rec_id,
                            'recordStartTime': rec_start_str,
                            'passPointNum': 60,
                            'warnContent': warn_msg,
                            'raSingleMileageMin': 2.0,
                            'raSingleMileageMax': 15.0,
                        },
                    }

                elif path == 'run/splitPointCheating':
                    rec_id = str(body.get('crsRunRecordId') or '')
                    rec = self.records.get(rec_id)
                    if rec is None:
                        resp_obj = {'code': 404, 'msg': '记录不存在: %s' % rec_id}
                    elif rec.get('status') != 'running':
                        resp_obj = {'code': 409, 'msg': '记录已结算，禁止继续追加批次: %s' % rec_id}
                    else:
                        cl = body.get('cardPointList') or []
                        if not isinstance(cl, list):
                            raise ValueError('cardPointList 必须是数组')
                        rec['batches'].append(body)
                        mock_hit = any(isinstance(p, dict) and str(p.get('isRunMock', '0')) != '0' for p in cl)
                        if mock_hit:
                            resp_obj = {
                                'code': 200,
                                'msg': '操作成功',
                                'data': {'code': '0', 'msg': '沙箱检测到模拟定位标记(isRunMock=1)', 'type': 'MOCK'},
                            }
                        else:
                            resp_obj = {
                                'code': 200,
                                'msg': '操作成功',
                                'data': {'code': '1', 'msg': '正常', 'batchIndex': len(rec['batches'])},
                            }

                elif path == 'run/isStandard':
                    dist_km = float(body.get('recordMileage') or 0.0)
                    pace = float(body.get('recodePace') or 0.0)
                    cad = float(body.get('recodeCadence') or 0.0)
                    marks = int(body.get('recodeDislikes') or 0)
                    rec_id = str(body.get('id') or '')
                    rec = self.records.get(rec_id)
                    if rec is not None:
                        rec['is_standard_payload'] = body
                    checks = {
                        'mileage': dist_km >= 2.0,
                        'cadence': 40.0 <= cad <= 300.0,
                        'pace': 3.0 <= pace <= 10.0,
                        'checkpoints': marks >= 3,
                    }
                    is_std = 'Y' if all(checks.values()) else 'N'
                    resp_obj = {
                        'code': 200,
                        'msg': '操作成功',
                        'data': {
                            'isStandard': is_std,
                            'list': [{'rule': k, 'qualified': 'Y' if v else 'N'} for k, v in checks.items()],
                        },
                    }

                elif path == 'run/finish':
                    rec_id = str(body.get('id') or '')
                    rec = self.records.get(rec_id)
                    if rec is None:
                        resp_obj = {'code': 404, 'msg': '记录不存在: %s' % rec_id}
                    elif rec.get('status') != 'running':
                        cached = rec.get('audit') or {}
                        resp_obj = {
                            'code': 409,
                            'msg': '记录已结算，拒绝重复提交 run/finish: %s' % rec_id,
                            'data': {
                                'id': rec_id,
                                'qualified': 'Y' if rec.get('status') == 'qualified' else 'N',
                                'totalDistanceKm': self.total_distance_km,
                                'validCount': self.valid_count,
                                'sandboxAudit': cached,
                            },
                        }
                    else:
                        dist_km = float(body.get('recordMileage') or 0.0)
                        pace = float(body.get('recodePace') or 0.0)
                        cad = float(body.get('recodeCadence') or 0.0)
                        marks = int(body.get('recodeDislikes') or 0)

                        bundle = {
                            'headers': {
                                'deviceName': h_or_msg.get('devicename', ''),
                                'sysVersion': h_or_msg.get('sysversion', ''),
                                'version': h_or_msg.get('version', ''),
                            },
                            'batches': rec['batches'],
                            'is_standard_payload': rec.get('is_standard_payload') or {
                                k: v for k, v in body.items() if k != 'recordEndTime'
                            },
                            'finish_payload': body,
                        }
                        chk_fence, chk_pts, chk_rng = DEFAULT_FENCE, DEFAULT_POINTS, 20.0
                        if rec['batches'] and rec['batches'][0].get('cardPointList'):
                            p0_str = rec['batches'][0]['cardPointList'][0].get('point', '')
                            try:
                                lon0_p, lat0_p = (float(x) for x in p0_str.split(',')[:2])
                                if (not route.point_in_polygon((lon0_p, lat0_p), DEFAULT_FENCE)
                                        and route.point_in_polygon((lon0_p, lat0_p), CAMPUS_FENCE)):
                                    chk_fence, chk_pts, chk_rng = CAMPUS_FENCE, CAMPUS_POINTS, 25.0
                            except Exception:
                                pass
                        t1 = validator.check_tier1_protocol(
                            bundle, chk_pts, card_range_m=chk_rng
                        ) if rec['batches'] else {
                            'passed': False, 'issues': ['未收到任何 splitPointCheating 轨迹批次'],
                        }
                        t2 = validator.check_tier2_physics(
                            bundle, chk_fence, chk_pts, card_range_m=chk_rng
                        ) if rec['batches'] else {'passed': False, 'issues': ['无轨迹点']}
                        t_align = validator.check_time_alignment(bundle)

                        rec['finish_payload'] = body
                        rules_ok = (dist_km >= 2.0 and 40.0 <= cad <= 300.0 and 3.0 <= pace <= 10.0 and marks >= 3)
                        mock_ok = not any(
                            str(pt.get('isRunMock', '0')) != '0'
                            for b in rec['batches'] for pt in b.get('cardPointList', [])
                        )
                        passed = bool(rules_ok and mock_ok and t1['passed'] and t2['passed'] and t_align['in_school_window'])
                        if passed:
                            rec['status'] = 'qualified'
                            self.total_distance_km = round(self.total_distance_km + dist_km, 2)
                            self.valid_count += 1
                            fin_msg = '恭喜你当前跑步成绩合格，加油^_^'
                        else:
                            rec['status'] = 'rejected'
                            fin_msg = '很抱歉你当前跑步成绩不合格，别灰心'

                        audit = {
                            'recordId': rec_id,
                            'rules_ok': rules_ok,
                            'mock_clean': mock_ok,
                            'in_school_window': t_align['in_school_window'],
                            'tier1': t1,
                            'tier2': t2,
                            'validCount': self.valid_count,
                            'totalDistanceKm': self.total_distance_km,
                        }
                        rec['audit'] = audit
                        resp_obj = {
                            'code': 200,
                            'msg': fin_msg,
                            'data': {
                                'id': rec_id,
                                'qualified': 'Y' if passed else 'N',
                                'totalDistanceKm': self.total_distance_km,
                                'validCount': self.valid_count,
                                'sandboxAudit': audit,
                            },
                        }
                else:
                    resp_obj = {'code': 404, 'msg': '未知沙箱接口: %s' % path}

                log_entry = {
                    'path': path,
                    'code': resp_obj.get('code'),
                    'cipher_len': io_meta['cipher_len'],
                    'content_len': io_meta['content_len'],
                    'gzip': io_meta['gzip'],
                    'plain_bytes': io_meta['plain_bytes'],
                    'detail': resp_obj.get('msg') or json.dumps(resp_obj.get('data'), ensure_ascii=False)[:120],
                }
                self._append_log(log_entry)
                host_hdr = h_or_msg.get('host', '127.0.0.1:8766')
                if remote_addr and len(remote_addr) >= 2:
                    rem_ip, rem_port = str(remote_addr[0]), int(remote_addr[1])
                elif ':' in host_hdr:
                    hp, pp = host_hdr.rsplit(':', 1)
                    rem_ip = hp
                    rem_port = int(pp) if pp.isdigit() else 8766
                else:
                    rem_ip, rem_port = host_hdr, 80
                elapsed_ms = max(0, int(round((time.time() - t_start) * 1000.0)))
                self.last_capture_request = {
                    'app': 'com.yunzhi.tiyu',
                    'duration': '%dms' % elapsed_ms,
                    'headers': raw_hdr_dict,
                    'method': 'POST',
                    'protocol': 'HTTP/1.1',
                    'remoteIp': rem_ip,
                    'remotePort': rem_port,
                    'sessionId': h_or_msg.get('uuid', ''),
                    'time': format_epoch_cn(time.time()),
                    'url': 'http://%s/m-api/%s' % (host_hdr, path),
                }

            enc_text = self.encrypt_response(key_b64, resp_obj, gz=gz_resp)
            return 200, enc_text, log_entry
        except Exception as exc:
            err = {'code': 400, 'msg': '请求处理异常: %s' % exc}
            with self._lock:
                self._append_log({'path': path, 'status': 400, 'error': str(exc)})
            return 400, json.dumps(err, ensure_ascii=False), {'path': path, 'code': 400, 'error': str(exc)}

    def status_summary(self):
        with self._lock:
            return {
                'ok': True,
                'sandbox_pub_key': self.pub_key_b64,
                'total_distance_km': self.total_distance_km,
                'valid_count': self.valid_count,
                'record_count': len(self.records),
                'records': [
                    {
                        'id': r['id'],
                        'recordStartTime': r['recordStartTime'],
                        'batches': len(r['batches']),
                        'status': r['status'],
                        'distance_km': float((r.get('finish_payload') or {}).get('recordMileage') or 0.0),
                        'pace': (r.get('finish_payload') or {}).get('recodePace'),
                        'audit_ok': bool((r.get('audit') or {}).get('tier1', {}).get('passed')
                                         and (r.get('audit') or {}).get('tier2', {}).get('passed')),
                    }
                    for r in list(self.records.values())[-10:]
                ],
                'recent_logs': list(self.recent_logs[-20:]),
            }


class MockMapiHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, engine=None, **kwargs):
        self.engine = engine
        super().__init__(*args, **kwargs)

    def log_message(self, format, *args):
        pass

    def _send_text(self, code, txt, ctype='text/plain; charset=utf-8'):
        raw = txt.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(raw)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(raw)

    def do_HEAD(self):
        self.send_response(HTTPStatus.METHOD_NOT_ALLOWED)
        self.send_header('Allow', 'GET, POST')
        self.send_header('Content-Length', '0')
        self.end_headers()

    def do_GET(self):
        path_only = self.path.split('?', 1)[0]
        if path_only == '/api/sandbox/status':
            self._send_text(HTTPStatus.OK, json.dumps(self.engine.status_summary(), ensure_ascii=False),
                            'application/json; charset=utf-8')
            return
        if path_only == '/api/sandbox/last-request':
            self._send_text(HTTPStatus.OK, json.dumps(self.engine.get_last_capture_request(), ensure_ascii=False),
                            'application/json; charset=utf-8')
            return
        self._send_text(HTTPStatus.NOT_FOUND, '{"code":404,"msg":"not found"}', 'application/json; charset=utf-8')

    def do_POST(self):
        path_only = self.path.split('?', 1)[0]
        try:
            nbytes = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            self._send_text(HTTPStatus.BAD_REQUEST, '{"code":400,"msg":"invalid Content-Length"}',
                            'application/json; charset=utf-8')
            return
        if nbytes < 0 or nbytes > MAX_BODY_BYTES:
            self._send_text(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, '{"code":413,"msg":"body too large"}',
                            'application/json; charset=utf-8')
            return
        body = self.rfile.read(nbytes) if nbytes > 0 else b''
        if path_only == '/api/sandbox/reset':
            self.engine.reset()
            self._send_text(HTTPStatus.OK, json.dumps({'ok': True}), 'application/json; charset=utf-8')
            return
        if path_only.startswith('/m-api/'):
            sub = path_only[len('/m-api/'):]
            host_hdr = self.headers.get('Host') or f'{self.server.server_address[0]}:{self.server.server_address[1]}'
            r_port = self.server.server_address[1]
            r_ip = host_hdr.rsplit(':', 1)[0] if ':' in host_hdr else self.server.server_address[0]
            code, resp_txt, _ = self.engine.handle_mapi(sub, self.headers, body, remote_addr=(r_ip, r_port))
            self._send_text(code, resp_txt)
            return
        self._send_text(HTTPStatus.NOT_FOUND, '{"code":404,"msg":"unknown path"}', 'application/json; charset=utf-8')


def create_mock_server(host='127.0.0.1', port=8766, engine=None, allow_lan=False):
    """创建国密 m-api 可控测试/沙箱服务器（默认仅限本机回环，传 allow_lan=True 可绑定局域网/0.0.0.0）。"""
    if (not allow_lan) and host not in ('127.0.0.1', 'localhost', '::1'):
        raise ValueError('默认只允许监听本机回环地址；若部署为局域网可控测试服请显式传 --allow-lan / allow_lan=True (host=%s)' % host)
    eng = engine or MockMapiEngine()
    handler = functools.partial(MockMapiHandler, engine=eng, directory=str(WEBUI_DIR))
    return ThreadingHTTPServer((host, int(port)), handler), eng


def main(argv=None):
    ap = argparse.ArgumentParser(prog='yunzhi-workbench mock', description='云运动国密 SM2/SM4 m-api 可控测试/沙箱服务端（默认 127.0.0.1）')
    ap.add_argument('--host', default='127.0.0.1', help='监听地址（配合 --allow-lan 可设为 0.0.0.0 供局域网/容器联调）')
    ap.add_argument('--port', type=int, default=8766)
    ap.add_argument('--allow-lan', action='store_true', help='允许绑定非回环地址（用于可控测试服务器部署）')
    ap.add_argument('--auth-key', default=AUTH_KEY, help='自定义 Header MD5 验签 appsecret')
    ap.add_argument('--clock', default=None, help='可选：固定模拟服务端时钟（如 "2026-11-27 15:00:00"），便于跨时段测试')
    args = ap.parse_args(argv)
    eng = MockMapiEngine(auth_key=args.auth_key, fixed_clock_epoch=args.clock)
    srv, _ = create_mock_server(host=args.host, port=args.port, engine=eng, allow_lan=args.allow_lan)
    actual_port = srv.server_address[1]
    disp_host = '127.0.0.1' if args.host == '0.0.0.0' else args.host
    print('[*] 国密可控测试/沙箱服务端已启动: http://%s:%d/m-api/ (bind=%s:%d)' % (
        disp_host, actual_port, args.host, actual_port))
    print('[*] 独立推送自检: yunzhi-workbench push --base http://%s:%d/m-api/ --check' % (
        disp_host, actual_port))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print('\n[*] 已停止本地沙箱服务端')
    finally:
        srv.shutdown()
        srv.server_close()


if __name__ == '__main__':
    main()
