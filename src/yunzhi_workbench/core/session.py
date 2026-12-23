#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""云运动（合工大 m-api）服务端跑步数据构造/上报工具（v3 真实物理与载荷对齐版）

功能：
  1. 复刻 App 的加密/签名（SM4 + SM2 + MD5 sign），可按原生协议组装完整会话请求；
  2. 轨迹合成（默认 real v3）：标准 400m 田径场流形 + 跑走两态生物力学 + GNSS 卡尔曼滤波 +
     IEEE-754 float32 里程累加 + 0.01m/s 截断配速格点 + 动态时间序打卡表；
  3. 端到端一致性：HTTP 请求头与消息体设备元数据一致、pause 时长与 recordEndTime 闭环对齐。

【安全默认】本脚本**默认不上传任何记录**：只做离线轨迹合成/载荷校验（+ 可选只读查询）。
真实上传必须显式加 `--upload`，且会打印警告——合工大后端未实现删除接口（404），创建后无法删除。
"""
import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import gzip
import ipaddress
import uuid
from pathlib import Path
from urllib.parse import urlparse

import requests

try:
    from . import route
except Exception as e:  # pragma: no cover
    print('[!] 无法导入 route.py:', e)
    raise

# ---------------- 固定素材（从 3.6.7/3.6.8 APK 逆向得到） ----------------
from ..paths import JARS_DIR
from ..timeutil import format_epoch_cn, parse_epoch_cn

JAR_DIR = str(JARS_DIR)
_JAR_FILES = ('hutool-all-5.8.16.jar', 'bcprov-jdk18on-1.78.jar')


def find_java():
    """定位 java：JAVA_EXE 环境变量 > 打包内置 runtime > PATH > 常见 JDK 目录。"""
    env = os.environ.get('JAVA_EXE', '').strip().strip('"')
    if env and os.path.isfile(env):
        return env
    # Windows 发布包：runtime/bin/java.exe 位于 exe 同级（或 PyInstaller 的 _MEIPASS 内）
    java_name = 'java.exe' if os.name == 'nt' else 'java'
    bases = [Path(sys.executable).resolve().parent]
    meipass = getattr(sys, '_MEIPASS', None)
    if meipass:
        bases.append(Path(meipass))
    for base in bases:
        for sub in ('runtime', 'jre'):
            cand = base / sub / 'bin' / java_name
            if cand.is_file():
                return str(cand)
    found = shutil.which('java')
    if found:
        return found
    for root in (r'C:\Program Files\Microsoft', r'C:\Program Files\Java',
                 r'C:\Program Files\Eclipse Adoptium', '/usr/lib/jvm'):
        if not os.path.isdir(root):
            continue
        for name in sorted(os.listdir(root), reverse=True):
            cand = os.path.join(root, name, 'bin', 'java.exe' if os.name == 'nt' else 'java')
            if os.path.isfile(cand):
                return cand
    return 'java'


JAVA = find_java()
CP = os.pathsep.join(['.'] + [f for f in _JAR_FILES if os.path.isfile(os.path.join(JAR_DIR, f))])

# 协议/设备默认值均可被环境变量覆盖；源码里不再新增个人身份信息。
PUBLIC_KEY = os.environ.get('YZ_PUBLIC_KEY', 'BDdKFsuBf51UObke1pEgfER17biBg/5r8slqE4s8oOa8lVesWgIUxsRc+AmZ72GcuJ56f7avnyJe3CJY4n00LU4=')
SANDBOX_PUBLIC_KEY = os.environ.get('YZ_SANDBOX_PUBLIC_KEY', 'BL7JvEAV7Wci0h5YAysN0BPNVdcUhuyJszJLRwnurav0CGftcrVcvrWeCPBIjIIBF371teRbrCS9V1Wyq7i3Arc=')
PRIVATE_KEY = os.environ.get('YZ_PRIVATE_KEY', 'P3s0+rMuY4Nt5cUWuOCjMhDzVNdom+W0RvdV6ngM+/E=')
AUTH_KEY = os.environ.get('YZ_AUTH_KEY', 'pie0hDSfMRINRXc7s1UIXfkE')

HFUT_BASE = 'http://210.45.246.53:8088/m-api/'
APP_LAYER_BASE = 'https://sports.aiyyd.com:9011/api/'
DEFAULT_BASE = os.environ.get('YZ_BASE', HFUT_BASE)
DEFAULT_DEVICE_ID = os.environ.get('YZ_DEVICE_ID', '0000000000000000000000000000000000000000000000000000000000000000')
# 对齐真机实测机型，消除旧版 Google(sdk_gphone_x86_64) 模拟器指纹泄露
DEFAULT_DEVICE_NAME = os.environ.get('YZ_DEVICE_NAME', 'HONOR(XXX-AN10)')
DEFAULT_VERSION = os.environ.get('YZ_APP_VERSION', '3.6.8')
DEFAULT_SYS = os.environ.get('YZ_SYS_VERSION', '17')
PLATFORM = 'android'

LOOPBACK_HOSTS = frozenset({'localhost'})


def host_is_loopback(base_url):
    """目标是否本机回环：localhost 或 IP 解析后属于回环网段（127.0.0.0/8、::1）。

    用 ipaddress 而不是 startswith('127.')，避免 127.example.com 这类域名被误判。
    """
    try:
        host = (urlparse(str(base_url or '')).hostname or '').strip('[]').lower()
    except ValueError:
        return False
    if not host:
        return False
    if host in LOOPBACK_HOSTS:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def enforce_upload_pacing(base_url, realtime=None, pace_mode=None):
    """上传节奏护栏：非回环目标必须 1:1 实时，否则拒绝。

    快传（burst/interval）会把 run/start → run/finish 的**服务器收包间隔**压缩到几秒，
    而我们声明的 duration 是几分钟、批次 ts 跨几分钟——服务端只做时间减法就能发现，
    与有没有风控模型无关。故 burst/interval 仅允许 127.0.0.1 沙盒。
    """
    if host_is_loopback(base_url):
        return
    if pace_mode is not None and str(pace_mode).lower() != 'realtime':
        raise ValueError(
            '上传节奏护栏：非回环目标 %s 必须 pace_mode=realtime（当前 %s）。'
            ' 快传只允许 127.0.0.1 沙盒：否则服务端收包间隔远小于 duration 与批次 ts 跨度。'
            % (base_url, pace_mode))
    if realtime is False:
        raise ValueError(
            '上传节奏护栏：非回环目标 %s 必须 --realtime（1:1 实时伴随），--no-realtime 只允许回环沙盒。'
            % (base_url,))


DEFAULT_RA_ID = '36'
DEFAULT_RA_RUN_AREA = 'school:run:task:100:2:R0:1:1:36'
DEFAULT_RA_TYPE = 'T3'
DEFAULT_SCHOOL_ID = '100'
DEFAULT_USER_NAME = os.environ.get('YZ_USER_NAME', '')  # 姓名不再硬编码进源码

# 兜底：翡翠湖校区任务围栏/打卡点（GCJ02）；联网时从 getHomeRunInfo 动态读取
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
DEFAULT_DISLIKES = 5  # 真机 raId=36 (T3) 每次从 6 个候选点中抽取 5 个打卡点


# ---------------- 加解密 ----------------
def _java_encrypt(plain, gz, pub_key=None):
    # 明文经 stdin 传给 Java：绕开 Windows argv ~32KB 上限，也避免明文/私钥暴露在进程参数表
    cmd = [JAVA, '-cp', CP, 'YzCrypto', pub_key or PUBLIC_KEY, PRIVATE_KEY, '-']
    if gz:
        cmd.append('gzip')
    try:
        r = subprocess.run(cmd, cwd=JAR_DIR, input=plain.encode('utf-8'),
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
        raise RuntimeError('Hutool 加密失败（检查 jars/ 与 JAVA_EXE）:\n' + stdout + stderr)
    return out


def _sm4_decrypt(key_b64, data_b64):
    from gmssl.sm4 import CryptSM4, SM4_DECRYPT
    c = CryptSM4()
    c.set_key(base64.b64decode(key_b64), SM4_DECRYPT)
    return c.crypt_ecb(base64.b64decode(data_b64))


class Client:
    def __init__(self, base, token, device_id=DEFAULT_DEVICE_ID, device_name=DEFAULT_DEVICE_NAME,
                 version=DEFAULT_VERSION, sys_version=DEFAULT_SYS, timeout=30, pub_key=None):
        self.base = str(base or '')
        if self.base and not self.base.endswith('/'):
            self.base += '/'  # 缺斜杠会拼出 hostrun/start 这类坏 URL
        self.token = token
        self.device_id = device_id
        self.device_name = device_name
        self.version = version
        self.sys_version = sys_version
        self.timeout = timeout
        self.pub_key = pub_key or PUBLIC_KEY

    def make_headers(self, utc=None, req_uuid=None):
        utc = str(int(utc if utc is not None else time.time()))
        u = (req_uuid or str(uuid.uuid4())).upper()
        sign = hashlib.md5(
            ('platform=%s&utc=%s&uuid=%s&appsecret=%s' % (PLATFORM, utc, u, AUTH_KEY)).encode()
        ).hexdigest()
        return {
            'Content-Type': 'application/json', 'token': self.token, 'isApp': 'app',
            'deviceId': self.device_id, 'deviceName': self.device_name,
            'version': self.version, 'sysVersion': self.sys_version,
            'platform': PLATFORM, 'uuid': u, 'utc': utc, 'sign': sign,
        }

    def call(self, path, payload, gz=False, gz_resp=False, timeout=None, utc_override=None):
        plain = payload if isinstance(payload, str) else json.dumps(payload, separators=(',', ':'), ensure_ascii=False)
        d = _java_encrypt(plain, gz, pub_key=self.pub_key)
        body = json.dumps({'content': d['CONTENT'], 'cipherKey': d['CIPHER']}, separators=(',', ':'))
        headers = self.make_headers(utc=utc_override)
        try:
            r = requests.post(self.base + path, data=body.encode(), headers=headers,
                              timeout=timeout or self.timeout, allow_redirects=False)
        except requests.RequestException as exc:
            return {'http': None, 'plain': '', 'error': '请求失败: %s' % exc}
        text = (r.text or '').strip()
        if text.startswith('{') or text.startswith('['):
            try:  # 明文 JSON（成功或业务错误）：补 'json' 键，调用方无需再二次解析
                return {'http': r.status_code, 'json': json.loads(text), 'plain': text}
            except ValueError:
                return {'http': r.status_code, 'plain': text, 'error': '明文响应不是合法 JSON'}
        if not text or text.startswith('<'):
            # 404/502/网关 HTML 错误页：不能再送进 SM4 解密
            return {'http': r.status_code, 'plain': text,
                    'error': '非加密响应（HTTP %s），可能是网关/错误页' % r.status_code}
        try:
            dec = _sm4_decrypt(d['KEY'], text)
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
            pad = dec[-1]  # 已判空，避免 IndexError
            if 0 < pad <= 16 and len(dec) > pad:
                try:
                    return {'http': r.status_code,
                            'json': json.loads(dec[:-pad].decode('utf-8', 'replace'))}
                except ValueError:
                    pass
            return {'http': r.status_code, 'plain': dec.decode('utf-8', 'replace'),
                    'error': '响应不是 JSON'}


# ---------------- 上报数据组装 ----------------
def _fmt_coord_double(val):
    """对齐 Android Double.toString(latLng.longitude) 原生精度（13~16 位小数，不截断为 %.6f）。"""
    s = repr(float(val))
    if '.' not in s:
        s += '.0'
    return s


def build_batch_payload(record_id, chunk, is_fence=None, is_run_mock='0', run_status='1',
                        user_name=DEFAULT_USER_NAME, school_id=DEFAULT_SCHOOL_ID):
    """构造单批 splitPointCheating 载荷：保留逐点多普勒配速、float32 里程与真实围栏标记。"""
    if not chunk:
        raise ValueError('build_batch_payload 需要至少 1 个点（chunk 为空会导致 IndexError）')
    card = []
    for p in chunk:
        spd_str = p.get('speed_str')
        if not spd_str:
            spd_str, _ = route.speed_mps_to_pace_str(1000.0 / (float(p.get('pace', 6.5)) * 60.0))
        fence_flag = is_fence if is_fence in ('Y', 'N') else p.get('fence', 'Y')
        card.append({
            # 真机 UpPointModel Gson 声明序：isFence,isRunMock,point,runMileage,runStatus,runStep,runTime,speed,ts
            'isFence': fence_flag,
            'isRunMock': is_run_mock,
            'point': '%s,%s' % (_fmt_coord_double(p['lng']), _fmt_coord_double(p['lat'])),
            'runMileage': route.f32(p['dist']),  # 保持 IEEE-754 float32 精度，不做 round(3)
            'runStatus': str(p.get('runStatus', run_status)),
            'runStep': int(p['step']),
            'runTime': int(round(p['t'])),
            'speed': spd_str,
            'ts': str(int(p['epoch'])),
        })
    run_time = card[-1]['runTime'] - card[0]['runTime']
    mileage = float(card[-1]['runMileage']) - float(card[0]['runMileage'])
    step_num = card[-1]['runStep'] - card[0]['runStep']
    # 真机 UpPointsModel Gson 声明序：StepNumber,a,b,c,cardPointList,crsRunRecordId,
    # mileage,orientationNum,runSteps,schoolId,simulateNum,speeds,strides,times,userName
    # b/c 在真机 serializeNulls 下显式为 null（b=Y/N 包体标记，c=假定位App列表）
    return {
        'StepNumber': step_num,
        'a': 0,
        'b': None,
        'c': None,
        'cardPointList': card,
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


def build_finish_payload(record_id, record_start, points, meta, checkpoints,
                         ra_id, ra_run_area, ra_type, report_mileage=None,
                         device_name=DEFAULT_DEVICE_NAME, sys_version=DEFAULT_SYS,
                         app_version=DEFAULT_VERSION, include_end_time=False, start_epoch=None):
    """构造 isStandard / finish 载荷：与请求头设备字段保持严格一致，打卡表按真实命中序排列。"""
    total_t = int(meta['duration'])
    distance_m = report_mileage * 1000.0 if report_mileage else float(meta['distance_m'])
    pace = (total_t / 60.0) / (distance_m / 1000.0) if distance_m > 0 else 0.0
    cadence = points[-1]['step'] * 60.0 / max(1, total_t)

    order = meta.get('manage_order')
    if not order:
        order = list(range(len(checkpoints)))
    # manageList index must keep the ORIGINAL slot in the task points array:
    # point is taken from checkpoints[orig_idx]; remapping a subset to 0..k-1 makes
    # index and point disagree (server would resolve the wrong checkpoint, Tier1 fails).
    manage = [{'point': '%.6f,%.6f' % (checkpoints[orig_idx][0], checkpoints[orig_idx][1]),
               'marked': 'Y', 'index': int(orig_idx)}
              for orig_idx in order]

    extra = json.dumps({'shkScore': '0', 'shkName': '{}', 'devEnable': '0',
                        'rootEnable': '0', 'emulatorName': ''}, ensure_ascii=False)
    out = {
        'manageList': manage,
        'recordMileage': '%.2f' % (distance_m / 1000.0),
        'recodeCadence': str(int(round(cadence))),
        'recodePace': '%.2f' % pace,
        'deviceName': device_name,
        'sysEdition': 'Android_' + str(sys_version),
        'appEdition': str(app_version),
        'raIsStartPoint': 'Y',
        'raIsEndPoint': 'Y',
        'raRunArea': ra_run_area,
        'recodeDislikes': str(len(manage)),
        'raId': str(ra_id),
        'raType': ra_type,
        'id': str(record_id),
        'duration': str(total_t),
        'recordStartTime': record_start,
        'remake': '0|{}',
        'extra': extra,
    }
    if include_end_time:
        end_ep = meta.get('end_epoch')
        if end_ep is None:
            base_ep = start_epoch if start_epoch is not None else int(points[0]['epoch'] - points[0]['t'])
            end_ep = max(int(points[-1]['epoch']) + 3, int(base_ep + total_t))
        out['recordEndTime'] = format_epoch_cn(int(end_ep))
    return out


def build_dispatch_schedule(batches, start_epoch, end_epoch):
    """构建真机伴随 1:1 实时分批发送时间表（服务端建表 -> 每批末点 ts -> 结算结束）。"""
    st_ep = int(start_epoch)
    ed_ep = int(end_epoch)
    sched = [{
        'stage': 'start',
        'api': 'run/start',
        'emit_epoch': st_ep,
        'emit_time': format_epoch_cn(st_ep),
        'header_utc': str(st_ep),
        'offset_s': 0,
        'wait_s': 0,
        'points': 0,
        'run_time_s': 0,
        'mileage_m': 0.0,
    }]
    prev_ep = st_ep
    for b_idx, b in enumerate(batches):
        cl = b.get('cardPointList') or []
        if not cl:
            continue
        last_pt = cl[-1]
        emit_ep = int(last_pt['ts'])
        sched.append({
            'stage': 'batch_%d' % (b_idx + 1),
            'api': 'run/splitPointCheating',
            'emit_epoch': emit_ep,
            'emit_time': format_epoch_cn(emit_ep),
            'header_utc': str(emit_ep),
            'offset_s': int(emit_ep - st_ep),
            'wait_s': max(0, int(emit_ep - prev_ep)),
            'points': len(cl),
            'run_time_s': int(last_pt['runTime']),
            'mileage_m': round(float(last_pt['runMileage']), 2),
        })
        prev_ep = emit_ep
    last_rt = int(batches[-1]['cardPointList'][-1]['runTime']) if batches and batches[-1].get('cardPointList') else 0
    last_ml = round(float(batches[-1]['cardPointList'][-1]['runMileage']), 2) if batches and batches[-1].get('cardPointList') else 0.0
    sched.append({
        'stage': 'finish',
        'api': 'run/isStandard + run/finish',
        'emit_epoch': ed_ep,
        'emit_time': format_epoch_cn(ed_ep),
        'header_utc': str(ed_ep),
        'offset_s': int(ed_ep - st_ep),
        'wait_s': max(0, int(ed_ep - prev_ep)),
        'points': 0,
        'run_time_s': last_rt,
        'mileage_m': last_ml,
    })
    return sched


def assemble_session_bundle(points, meta, checkpoints, start_epoch, record_id='SIM_RECORD_001',
                            batch_size=60, ra_id=DEFAULT_RA_ID, ra_run_area=DEFAULT_RA_RUN_AREA,
                            ra_type=DEFAULT_RA_TYPE, user_name=DEFAULT_USER_NAME,
                            school_id=DEFAULT_SCHOOL_ID, device_id=DEFAULT_DEVICE_ID,
                            device_name=DEFAULT_DEVICE_NAME, sys_version=DEFAULT_SYS,
                            app_version=DEFAULT_VERSION, force_fence=None, is_mock='0',
                            report_mileage=None):
    """纯离线组装一次完整跑步会话的请求头、分批上点载荷、达标载荷与结束载荷（供四级校验器使用）。"""
    points = list(points or [])
    if len(points) < 2:
        raise ValueError('assemble_session_bundle 至少需要 2 个点（当前 %d）' % len(points))
    try:
        batch_size = int(batch_size)
    except (TypeError, ValueError):
        raise ValueError('batch_size 必须是 >=2 的整数，收到 %r' % (batch_size,))
    if batch_size < 2:
        raise ValueError('batch_size 必须 >=2，收到 %d（每批 1 点会产生空批/无差分）' % batch_size)
    cli = Client(DEFAULT_BASE, 'OFFLINE_TOKEN', device_id=device_id, device_name=device_name,
                 version=app_version, sys_version=sys_version)
    record_start = format_epoch_cn(int(start_epoch))
    batches = []
    for idx in range(0, len(points), batch_size):
        chunk = points[idx:idx + batch_size]
        if len(chunk) < 2:
            if batches and len(chunk) == 1:
                # 末尾孤立单点并入上一批，避免丢失 2000.0 钳位末点
                merged = points[max(0, idx - batch_size):idx + 1]
                batches[-1] = build_batch_payload(
                    record_id, merged, is_fence=force_fence, is_run_mock=is_mock,
                    user_name=user_name, school_id=school_id)
            break
        batches.append(build_batch_payload(
            record_id, chunk, is_fence=force_fence, is_run_mock=is_mock,
            user_name=user_name, school_id=school_id))

    if not batches:
        raise ValueError('会话没有任何批次（points=%d，batch_size=%d）'
                         % (len(points), batch_size))
    is_std = build_finish_payload(
        record_id, record_start, points, meta, checkpoints,
        ra_id, ra_run_area, ra_type, report_mileage=report_mileage,
        device_name=device_name, sys_version=sys_version, app_version=app_version,
        include_end_time=False, start_epoch=start_epoch)
    finish = dict(is_std)
    end_ep = int(meta.get('end_epoch') or (int(points[-1]['epoch']) + 4))
    end_ep = max(end_ep, int(start_epoch) + 1)  # 时序自检：recordEndTime 必须晚于 recordStartTime
    finish['recordEndTime'] = format_epoch_cn(end_ep)
    headers = cli.make_headers(utc=end_ep)
    return {
        'headers': headers,
        'start_payload': {'raId': str(ra_id), 'raRunArea': ra_run_area, 'raType': ra_type},
        'batches': batches,
        'is_standard_payload': is_std,
        'finish_payload': finish,
        'dispatch_schedule': build_dispatch_schedule(batches, start_epoch, end_ep),
        'meta': meta,
    }


def load_task(cli, ra_id):
    """从 getHomeRunInfo 读取任务围栏/打卡点/里程要求；失败则回退默认值。"""
    r = cli.call('run/getHomeRunInfo', {})
    fence, points = DEFAULT_FENCE, DEFAULT_POINTS
    task = None
    dislikes = DEFAULT_DISLIKES
    try:
        cralist = r['json']['data']['cralist']
        for t in cralist:
            if str(t.get('id')) == str(ra_id):
                task = t
                break
        if task:
            if task.get('fence'):
                fence = [tuple(float(x) for x in seg.split(',')) for seg in task['fence'].split('|') if seg]
            if task.get('points'):
                points = [tuple(float(x) for x in seg.split(',')) for seg in task['points'].split('|') if seg]
            if task.get('raDislikes'):
                dislikes = int(task['raDislikes'])
    except Exception:
        pass
    card_range = float(task.get('cardRange') or 20.0) if task else 20.0
    min_km = float(task.get('raSingleMileageMin') or 2.0) if task else 2.0
    return r, fence, points, card_range, min_km * 1000.0 if min_km < 50 else min_km, dislikes


def _parse_lonlat_seq(raw):
    segs = [s.strip() for s in re.split(r'[;|]', str(raw)) if s.strip()]
    out = []
    for seg in segs:
        parts = [p.strip() for p in seg.split(',')]
        if len(parts) < 2:
            raise ValueError('坐标格式应为 lon,lat;lon,lat;... : %s' % seg)
        out.append((float(parts[0]), float(parts[1])))
    return out


def _load_fence_arg(raw):
    if os.path.isfile(raw):
        with open(raw, encoding='utf-8-sig') as f:
            obj = json.loads(f.read())
        if obj.get('type') == 'FeatureCollection':
            obj = obj['features'][0]['geometry']
        elif obj.get('type') == 'Feature':
            obj = obj['geometry']
        if obj.get('type') != 'Polygon' or not obj.get('coordinates'):
            raise ValueError('GeoJSON 必须为 Polygon: %s' % raw)
        ring = [(float(p[0]), float(p[1])) for p in obj['coordinates'][0]]
        if len(ring) >= 2 and ring[0] == ring[-1]:
            ring.pop()
        return ring
    return _parse_lonlat_seq(raw)


def main(argv=None):
    ap = argparse.ArgumentParser(prog='yunzhi-workbench run', description='云运动服务端跑步数据构造器（v4 物理双时钟与多机型传感对齐版）')
    ap.add_argument('--base', default=DEFAULT_BASE)
    ap.add_argument('--token', default=os.environ.get('YZ_TOKEN', ''))
    ap.add_argument('--device-id', default=DEFAULT_DEVICE_ID)
    ap.add_argument('--device-name', default=DEFAULT_DEVICE_NAME)
    ap.add_argument('--sys-version', default=DEFAULT_SYS)
    ap.add_argument('--app-version', default=DEFAULT_VERSION)
    ap.add_argument('--ra-id', default=DEFAULT_RA_ID)
    ap.add_argument('--ra-run-area', default=DEFAULT_RA_RUN_AREA)
    ap.add_argument('--ra-type', default=DEFAULT_RA_TYPE)
    ap.add_argument('--school-id', default=DEFAULT_SCHOOL_ID)
    ap.add_argument('--user-name', default=DEFAULT_USER_NAME)
    ap.add_argument('--pace', type=float, default=6.5, help='目标配速 min/km')
    ap.add_argument('--distance', type=float, default=2000.0, help='目标里程（米）')
    ap.add_argument('--cadence', type=float, default=150.0, help='步频基准 步/分钟')
    ap.add_argument('--route', choices=['real', 'deform'], default='real',
                    help='轨迹引擎：real=v4 物理双时钟+二阶 GNSS+流形/OSM（默认）；deform=旧平滑形变')
    ap.add_argument('--sample-seconds', type=int, default=2, help='点位间隔（秒），真机 97.5%% 为 2')
    ap.add_argument('--seed', type=int, default=None, help='随机种子（默认随机；固定可复现）')
    ap.add_argument('--pace-jitter', type=float, default=0.0, help='配速随机幅度（0.1 表示 ±10%%）')
    ap.add_argument('--cadence-jitter', type=float, default=0.06)
    ap.add_argument('--length-jitter', type=float, default=0.0)
    ap.add_argument('--pause-prob', type=float, default=0.38, help='中途短暂休息概率（含慢走位移与时间顺延）')
    ap.add_argument('--select-checkpoints', type=int, default=DEFAULT_DISLIKES,
                    help='T3 随机点任务抽取的打卡点数（0 表示使用全部候选点）')
    ap.add_argument('--source-json', default=None,
                    help='可选：真实轨迹来源（GeoJSON/tasklist/裸坐标），把真机换道/切弯/GPS 纹理叠加到合成轨迹上')
    ap.add_argument('--source-scale', type=float, default=1.0,
                    help='来源纹理强度倍数（0~1.5，默认 1.0；越大越贴近来源轨迹纹理）')
    ap.add_argument('--osm-xml', default=None, help='可选：校园 OSM XML 路网文件，启用非田径场避障规划')
    ap.add_argument('--fence-geojson', default=None, help='可选：离线自定义围栏 GeoJSON 路径或 "lon,lat;..."')
    ap.add_argument('--points', default=None, help='可选：离线自定义打卡点列表 "lon,lat;lon,lat;..."')
    ap.add_argument('--card-range', type=float, default=None, help='可选：打卡半径（米），默认读取任务或 20.0')
    ap.add_argument('--device-profile', choices=sorted(route.DEVICE_PROFILES.keys()), default=None,
                    help='可选：传感器噪声与时钟滞后机型画像')
    ap.add_argument('--strict-no-grass', action='store_true',
                    help='严格禁止踩入田径场草坪边缘（默认关闭以贴合真机自然切内实况）')
    ap.add_argument('--series-preview', default=None, help='纯离线：批量生成多日跑者画像 GeoJSON 到指定目录')
    ap.add_argument('--series-count', type=int, default=5, help='多日序列条数（配合 --series-preview）')
    ap.add_argument('--report-mileage', type=float, default=None,
                    help='finish/isStandard 里上报的里程(km)，默认用末点累计里程')
    ap.add_argument('--start-point', default=None, help='可选：自定义起跑点 "lon,lat"')
    ap.add_argument('--via-points', default=None, help='可选：自定义途经点列表 "lon,lat;lon,lat"')
    ap.add_argument('--end-point', default=None, help='可选：自定义收尾终点 "lon,lat"')
    ap.add_argument('--lane-mode', choices=['balanced', 'inner', 'outer', 'wide'], default='balanced',
                    help='跑道/空间道次模式：balanced=均衡真实(1~6道+进退场)；inner=内道(1~3道)；outer=外圈(4~8道)；wide=全场大环')
    ap.add_argument('--wander', type=float, default=0.65,
                    help='空间随机漫游自由度 (0.0~1.2，控制跨圈异路排斥、任意相位换道与直道绕人幅度)')
    ap.add_argument('--cp-eccentricity', type=float, default=0.55,
                    help='打卡圆盘内偏心擦边度 (0.0~0.85，越大越不机械踩圆心)')
    ap.add_argument('--exit-tail', type=float, default=None,
                    help='可选：收尾退场自然偏移过渡长度（米），默认自动 22~42m，传 0 关闭')
    ap.add_argument('--start-time', default=None, help='指定 recordStartTime（服务器 06:00-22:00 窗口内）')
    ap.add_argument('--time-mode', choices=['start_now', 'finish_now', 'custom'], default=None,
                    help='实时时间对齐模式：start_now=此刻起跑；finish_now=以此刻为终点倒推起跑；custom=手动 --start-time')
    ap.add_argument('--realtime', dest='realtime', action='store_true', default=None,
                    help='1:1 实时伴随分批发送（默认开启；非回环目标强制，逐批等到墙钟再发）')
    ap.add_argument('--no-realtime', dest='realtime', action='store_false',
                    help='关闭实时节奏（只允许 127.0.0.1 沙盒；非回环目标会被节奏护栏拒绝）')
    ap.add_argument('--mock', action='store_true', help='测试项：点位强制标 isRunMock=1')
    ap.add_argument('--fence', dest='bad_fence', action='store_true', help='测试项：点位强制标 isFence=N')
    ap.add_argument('--batch', type=int, default=None, help='每批点位数（默认用服务端 passPointNum 或 60）')
    ap.add_argument('--preview', default=None, help='只生成轨迹 GeoJSON 预览，不上报')
    ap.add_argument('--dump-bundle', default=None,
                    help='将完整会话 Bundle JSON 导出到指定路径（配合独立推送程序 push.py 使用）')
    ap.add_argument('--rules', action='store_true',
                    help='只读：拉取跑步规则（getHomeRunInfo：任务/围栏/打卡点/里程/打卡数）')
    ap.add_argument('--history', action='store_true',
                    help='只读：拉取账号统计 + 历史记录列表（myInfoCrsRunInfo/crsReocordInfoList）')
    ap.add_argument('--history-detail', default=None,
                    help='只读：拉取指定记录详情（crsReocordInfo，含逐点轨迹）')
    ap.add_argument('--out', default=None, help='配合 --rules/--history 将结果保存为 JSON 文件')
    ap.add_argument('--check', action='store_true', help='只读：验证加密/签名/token')
    ap.add_argument('--upload', action='store_true',
                    help='[WARN] 真实上传（创建服务端记录；该校后端无法删除，默认关闭）')
    ap.add_argument('--offline', action='store_true', help='完全离线：不读任务信息，用内置围栏/打卡点')
    ap.add_argument('--sandbox', action='store_true',
                    help='安全本地沙箱：强制限定 127.0.0.1 回环接口，使用沙箱 SM2 密钥完成真实加解密收发测试')
    ap.add_argument('--pub-key', default=None, help='可选：覆盖 SM2 公钥（Base64）')
    ap.add_argument('--no-finish', action='store_true', help='只上点，不结束')
    args = ap.parse_args(argv)
    if args.batch is not None and int(args.batch) < 2:
        print('[!] --batch 必须 >=2（收到 %s）；每批 1 点无法计算批内里程/步频' % args.batch)
        sys.exit(2)
    if args.realtime is None:
        args.realtime = True  # 默认实时节奏；非回环目标由 enforce_upload_pacing 强制

    if args.sandbox:
        from urllib.parse import urlparse
        if args.base == DEFAULT_BASE:
            args.base = 'http://127.0.0.1:8766/m-api/'  # 与 mock_server.py 默认端口一致
        host = (urlparse(args.base).hostname or '').lower()
        if host not in ('127.0.0.1', 'localhost', '::1'):
            print('[!] --sandbox 安全约束：--base 必须指向 127.0.0.1/localhost 回环地址，拒绝访问 %s' % args.base)
            sys.exit(2)
        if not args.token:
            args.token = 'SANDBOX_LOCAL_TOKEN'
        pub_key = args.pub_key or SANDBOX_PUBLIC_KEY
    else:
        pub_key = args.pub_key or PUBLIC_KEY

    queries = bool(args.rules or args.history or args.history_detail)
    if queries and (args.offline or not args.token or args.token == 'SANDBOX_LOCAL_TOKEN'):
        if not args.sandbox:
            print('[!] --rules/--history/--history-detail 是只读联网查询，需要有效 token'
                  '（--token 或环境变量 YZ_TOKEN）；不会静默退化为离线生成。')
            sys.exit(2)
    need_net = (not args.offline) and (args.sandbox or args.upload or args.check
                                        or bool(args.token) or queries)
    if args.upload and not args.token:
        print('[!] --upload 需要 token：从 App shared_prefs/Campus.xml 的 ACCESS_TOKEN 读取，'
              '或用 --token/环境变量 YZ_TOKEN')
        sys.exit(2)
    if not args.upload:
        print('[*] 安全默认：本次不会上传任何记录（%s）。' % ('本地沙箱只读校验' if args.sandbox else '离线合成/只读校验'))
        if not args.sandbox:
            print('    如需真实上传，请显式加 --upload（[WARN] 该校后端无法删除记录）。')

    if args.upload:
        try:
            enforce_upload_pacing(args.base, realtime=args.realtime)
        except ValueError as exc:
            print('[!] %s' % exc)
            sys.exit(2)

    cli = None
    fence, checkpoints, card_range, min_m, dislikes = (
        DEFAULT_FENCE, DEFAULT_POINTS, 20.0, 2000.0, args.select_checkpoints)
    if need_net:
        cli = Client(args.base, args.token, args.device_id, args.device_name,
                     version=args.app_version, sys_version=args.sys_version, pub_key=pub_key)
        print('[*] 读取任务信息/校验 token（只读）...')
        home, fence, checkpoints, card_range, min_m, dislikes = load_task(cli, args.ra_id)
        if 'json' not in home or home['json'].get('code') != 200:
            print('[!] getHomeRunInfo 失败:', json.dumps(home, ensure_ascii=False)[:300])
            if args.upload or args.check:
                sys.exit(3)
            print('[*] 退回内置围栏/打卡点继续离线生成')
            fence, checkpoints, card_range, min_m, dislikes = (
                DEFAULT_FENCE, DEFAULT_POINTS, 20.0, 2000.0, args.select_checkpoints)
        else:
            print('[*] 围栏 %d 点 / 候选打卡点 %d 个（需命中 %d） / 打卡半径 %.0fm / 最小里程 %.0fm'
                  % (len(fence), len(checkpoints), dislikes, card_range, min_m))
    if args.check:
        print('[*] 加密/签名/token 校验通过（未写入任何数据）')
        return

    # ---------------- 只读查询：跑步规则 / 历史记录（不写任何数据） ----------------
    if cli is not None and (args.rules or args.history or args.history_detail):
        from . import query
        out = {}
        if args.rules:
            res = query.fetch_rules(cli, args.ra_id)
            print(query.format_rules(res))
            out['rules'] = {k: v for k, v in res.items() if k != 'raw'}
        if args.history or args.history_detail:
            st = query.fetch_stats(cli)
            print(query.format_stats(st))
            out['stats'] = {k: v for k, v in st.items() if k != 'raw'}
            if not args.history_detail:
                lst = query.fetch_history_list(cli, raw=st.get('raw'))  # 复用同一次请求
                print('历史记录列表：')
                print(query.format_list(lst.get('records') or []))
                out['history_list'] = {k: v for k, v in lst.items() if k != 'raw'}
        if args.history_detail:
            det = query.fetch_record_detail(cli, args.history_detail)
            print(query.format_detail(det))
            out['detail'] = {k: v for k, v in det.items() if k != 'raw'}
        if args.out:
            query.save_json(args.out, out)
            print('[*] 查询结果已保存:', args.out)
        print('[*] 只读查询结束（未写入/未上传任何数据）')
        return

    if args.fence_geojson:
        fence = _load_fence_arg(args.fence_geojson)
    if args.points:
        checkpoints = _parse_lonlat_seq(args.points)
        if not args.fence_geojson and args.select_checkpoints == DEFAULT_DISLIKES:
            dislikes = len(checkpoints)
        elif args.fence_geojson:
            dislikes = min(dislikes, len(checkpoints)) if args.select_checkpoints else len(checkpoints)
    if args.card_range is not None:
        card_range = float(args.card_range)

    osm_env = None
    if args.osm_xml:
        from . import osm
        osm_env = osm.CampusRoadGraph.from_osm_xml(args.osm_xml, convert_to_gcj02=True, bounds=fence)
        print('[*] 已加载 OSM 路网: %d 节点 / %d 障碍物' % (len(osm_env.nodes), len(osm_env.obstacles)))

    if args.series_preview:
        os.makedirs(args.series_preview, exist_ok=True)
        persona = route.RunnerPersona(persona_id=args.user_name or 'student_default', seed=args.seed)
        series = persona.generate_series(
            fence, checkpoints, n_runs=args.series_count, distance_m=max(args.distance, min_m),
            card_range_m=card_range, select_checkpoints=(dislikes if args.ra_type == 'T3' else 0),
            osm_env=osm_env, ordered_checkpoints=(args.ra_type == 'T4'))
        for idx_s, item in enumerate(series):
            gj_path = os.path.join(args.series_preview, 'run_%02d.geojson' % (idx_s + 1))
            route.to_geojson(item['points'], gj_path)
            pm = item['meta']['persona']
            print('[*] 多日序列 %d/%d: %s -> %.1fm, pace=%.2f, frechet_vs_hist=%sm'
                  % (idx_s + 1, len(series), gj_path, item['meta']['distance_m'],
                     item['meta']['pace'], pm['min_frechet_vs_history_m']))
        return

    time_mode = args.time_mode or ('custom' if args.start_time else 'start_now')
    start_epoch = int(time.time())
    if args.start_time and time_mode == 'custom':
        start_epoch = parse_epoch_cn(args.start_time)
    target_dist = max(args.distance, min_m)
    ordered_cp = (args.ra_type == 'T4')
    if args.points and osm_env is not None:
        sel_cp = 0 if args.select_checkpoints == DEFAULT_DISLIKES else args.select_checkpoints
    else:
        sel_cp = dislikes if (args.ra_type == 'T3' and args.select_checkpoints > 0) else 0
    print('[*] 合成轨迹（engine=%s, seed=%s, pace=%s, cadence=%s, 间隔 %ss）...'
          % (args.route, args.seed, args.pace, args.cadence, args.sample_seconds))
    if args.route == 'real':
        pts, meta = route.synth_points_real(
            fence, checkpoints, target_dist, args.pace, args.cadence, start_epoch,
            sample_seconds=args.sample_seconds, seed=args.seed, card_range_m=card_range,
            pace_jitter=args.pace_jitter, cadence_jitter=args.cadence_jitter,
            length_jitter=args.length_jitter, pause_prob=args.pause_prob,
            select_checkpoints=sel_cp, osm_env=osm_env, ordered_checkpoints=ordered_cp,
            strict_no_grass=args.strict_no_grass, device_profile=args.device_profile,
            start_point=args.start_point, wander=args.wander, lane_mode=args.lane_mode,
            cp_eccentricity=args.cp_eccentricity, via_points=args.via_points,
            end_point=args.end_point, exit_tail_m=args.exit_tail)
    else:
        pts, meta = route.synth_points(
            fence, checkpoints, target_dist, args.pace, args.cadence, start_epoch,
            sample_seconds=args.sample_seconds, seed=args.seed, card_range_m=card_range,
            pace_jitter=args.pace_jitter, cadence_jitter=args.cadence_jitter,
            length_jitter=args.length_jitter, start_point=args.start_point)
    if time_mode == 'finish_now' and not (args.upload and args.realtime):
        start_epoch = route.reanchor_session_time(pts, meta, target_end_epoch=int(time.time()))
    sp_info = meta.get('start_point_info') or {}
    print('[*] 轨迹: %d 点 / %.1fm / duration=%ds / 配速 %.2f / 步频 %.1f / 流形=%s / 打卡命中序=%s'
          % (meta['n'], meta['distance_m'], meta['duration'], meta['pace'],
             meta['cadence'], meta.get('manifold', 'deform'), meta.get('manage_order')))
    if sp_info.get('mode') and sp_info['mode'] != 'auto':
        print('[*] 起跑点[%s]: actual=%s%s' % (
            sp_info['mode'], sp_info.get('actual'),
            (' (%s)' % sp_info['adjusted_reason']) if sp_info.get('adjusted_reason') else ''))

    # 可选：把真实来源轨迹的运动纹理叠加到合成轨迹上（增强真实性）
    if args.source_json:
        try:
            src_pts = route.load_source_points(args.source_json)
        except Exception as exc:
            src_pts = []
            print('[!] 来源轨迹加载失败：%s' % exc)
        if src_pts:
            best = None
            scales = [args.source_scale, args.source_scale * 0.7,
                      args.source_scale * 0.5, args.source_scale * 0.3]
            for sc in scales:
                cand = route.apply_source_texture(pts, src_pts, scale=max(0.0, sc))
                outside = sum(1 for p in cand
                              if not route.point_in_polygon((p['lng'], p['lat']), fence))
                if outside:
                    continue
                dmin = [route.min_dist_to_point(cp, [(p['lng'], p['lat']) for p in cand])
                        for cp in checkpoints]
                if max(dmin) > card_range:
                    continue
                best = (sc, cand, dmin)
                break
            if best:
                sc, pts, dmin = best
                print('[*] 已叠加真实来源纹理：%s（scale=%.2f，%d 点，围栏内 0 越界，打卡最近距离 %s）'
                      % (args.source_json, sc, len(pts), [round(x, 1) for x in dmin]))
            else:
                print('[!] 来源纹理叠加会破坏围栏/打卡约束，已跳过（保持原轨迹）')

    if args.preview:
        route.to_geojson(pts, args.preview)
        print('[*] 预览已写入:', args.preview)
        if not args.upload and not args.dump_bundle:
            return

    force_fence = 'N' if args.bad_fence else None
    is_mock = '1' if args.mock else '0'

    if not args.upload:
        bundle = assemble_session_bundle(
            pts, meta, checkpoints, start_epoch, batch_size=(args.batch or 60),
            ra_id=args.ra_id, ra_run_area=args.ra_run_area, ra_type=args.ra_type,
            user_name=args.user_name, school_id=args.school_id,
            device_id=args.device_id, device_name=args.device_name,
            sys_version=args.sys_version, app_version=args.app_version,
            force_fence=force_fence, is_mock=is_mock, report_mileage=args.report_mileage)
        print('[*] dry-run 完成（未上传、未创建记录）')
        print('    预计批次: %d 批 | recordStartTime=%s -> recordEndTime=%s (pause=%ds)'
              % (len(bundle['batches']), bundle['finish_payload']['recordStartTime'],
                 bundle['finish_payload']['recordEndTime'], meta.get('pause_seconds', 0)))
        if args.realtime or time_mode == 'finish_now':
            sched = bundle.get('dispatch_schedule') or []
            print('    实时时钟[%s] 五钟对齐时间表 (%d 步):' % (
                'realtime_1x' if args.realtime else time_mode, len(sched)))
            for row in sched:
                print('      - %-8s @ %s (utc=%s, +%4ds, wait=%3ds, pts=%2d, m=%.1fm)' % (
                    row['stage'], row['emit_time'], row['header_utc'],
                    row['offset_s'], row['wait_s'], row['points'], row['mileage_m']))
        if bundle['batches']:
            print('    首批样例(前2点):', json.dumps(bundle['batches'][0]['cardPointList'][:2], ensure_ascii=False))
        else:
            print('    首批样例: (无批次)')
        print('    finish 摘要:', json.dumps({
            k: bundle['finish_payload'][k] for k in (
                'recordMileage', 'recodePace', 'recodeCadence', 'duration',
                'deviceName', 'sysEdition', 'recodeDislikes', 'recordStartTime', 'recordEndTime')
        }, ensure_ascii=False))
        if args.dump_bundle:
            dump_dir = os.path.dirname(os.path.abspath(args.dump_bundle))
            if dump_dir:
                os.makedirs(dump_dir, exist_ok=True)
            with open(args.dump_bundle, 'w', encoding='utf-8') as f_b:
                json.dump(bundle, f_b, ensure_ascii=False, indent=2)
            print('[*] 会话 Bundle 已导出:', args.dump_bundle)
            print('    独立推送命令: yunzhi-workbench push --bundle "%s" --base http://127.0.0.1:8766/m-api/ --send' % args.dump_bundle)
        return

    # 2) run/start（仅显式 --upload 会执行）
    print('=' * 60)
    if args.sandbox:
        print('[SANDBOX] 即将推送至本机 127.0.0.1 国密沙箱服务端（零外部请求）...')
    else:
        print('[WARN] 即将真实上传：会在学校服务器创建一条跑步记录。')
        print('[WARN] 合工大后端未实现删除接口（404），创建后无法通过 API 删除。')
    print('=' * 60)
    r = cli.call('run/start', {'raId': args.ra_id, 'raRunArea': args.ra_run_area, 'raType': args.ra_type})
    if 'json' not in r or r['json'].get('code') != 200:
        print('[!] run/start 失败:', json.dumps(r, ensure_ascii=False)[:400])
        sys.exit(4)
    data = r['json']['data']
    record_id = data['id']
    # 服务端以 run/start 的实际时刻作为 recordStartTime（客户端 --start-time 不会落库），
    # 因此统一以服务端时间为 T0 无损重锚定轨迹 ts，保证 recordEndTime = T0 + duration > recordStartTime。
    record_start = data['recordStartTime']
    srv_ep = parse_epoch_cn(record_start)
    if not args.realtime:
        start_epoch = route.reanchor_session_time(pts, meta, target_start_epoch=srv_ep)
        if args.start_time:
            print('[*] 注意：--start-time=%s 服务端不落库，已改用服务端 recordStartTime=%s 重锚定'
                  % (args.start_time, record_start))
    print('[*] record_id=%s recordStartTime=%s' % (record_id, record_start))
    if data.get('warnContent'):
        print('[*] 服务端提示:', data['warnContent'])

    batch = args.batch
    if not batch:
        try:
            ppn = int(data.get('passPointNum') or 0)
            batch = ppn if ppn >= 10 else 60
        except Exception:
            batch = 60

    bundle = assemble_session_bundle(
        pts, meta, checkpoints, start_epoch, record_id=record_id, batch_size=batch,
        ra_id=args.ra_id, ra_run_area=args.ra_run_area, ra_type=args.ra_type,
        user_name=args.user_name, school_id=args.school_id,
        device_id=args.device_id, device_name=args.device_name,
        sys_version=args.sys_version, app_version=args.app_version,
        force_fence=force_fence, is_mock=is_mock, report_mileage=args.report_mileage)

    if not bundle['batches']:
        print('[!] 会话没有任何批次，拒绝继续上传（检查 --batch/轨迹点数）')
        sys.exit(4)
    for b_idx, payload in enumerate(bundle['batches']):
        utc_ov = None
        if args.realtime:
            emit_ep = int(payload['cardPointList'][-1]['ts'])
            wait_s = max(0.0, emit_ep - time.time())
            if wait_s > 0.0:
                print('[*] realtime 等待 %.1fs 对齐 batch %d 墙钟 ts=%d...' % (wait_s, b_idx + 1, emit_ep))
                time.sleep(wait_s)
            utc_ov = emit_ep
        rr = cli.call('run/splitPointCheating', payload, gz=True, utc_override=utc_ov)
        if rr.get('error') or rr.get('http') != 200:
            print('[!] batch %d 上传失败，中止：%s %s'
                  % (b_idx + 1, rr.get('http'), rr.get('error') or rr.get('plain', '')[:200]))
            sys.exit(4)
        dj = rr.get('json') or {}
        print('[*] batch %d/%d (t=%ds) -> %s %s'
              % (b_idx + 1, len(bundle['batches']), payload['cardPointList'][-1]['runTime'],
                 dj.get('code'), json.dumps(dj.get('data'), ensure_ascii=False)))
        if not args.realtime:
            time.sleep(0.2)

    if args.no_finish:
        print('[*] 已跳过 isStandard/finish，记录 id=%s' % record_id)
        return

    fin_utc_ov = None
    if args.realtime:
        end_ep = int(meta.get('end_epoch') or (int(pts[-1]['epoch']) + 4))
        wait_fin = max(0.0, end_ep - time.time())
        if wait_fin > 0.0:
            print('[*] realtime 等待 %.1fs 至停表结算时刻 %d...' % (wait_fin, end_ep))
            time.sleep(wait_fin)
        fin_utc_ov = int(time.time())

    s_std = bundle['is_standard_payload']
    s_std['recordStartTime'] = record_start
    rr = cli.call('run/isStandard', s_std, utc_override=fin_utc_ov)
    if rr.get('error'):
        print('[!] isStandard 请求失败：%s' % rr.get('error'))
    print('[*] isStandard:', json.dumps(rr.get('json'), ensure_ascii=False)[:600])

    s_fin = bundle['finish_payload']
    s_fin['recordStartTime'] = record_start
    rr = cli.call('run/finish', s_fin, utc_override=fin_utc_ov)
    if rr.get('error'):
        print('[!] finish 请求失败：%s' % rr.get('error'))
    fin_json = rr.get('json') or {}
    print('[*] finish:', json.dumps(fin_json, ensure_ascii=False)[:600])
    audit = (fin_json.get('data') or {}).get('sandboxAudit')
    if audit:
        print('[SANDBOX] 服务端四级审计: Tier1=%s | Tier2=%s | 窗口=%s | 累计=%s 次 / %.2f km' % (
            audit.get('tier1', {}).get('passed'), audit.get('tier2', {}).get('passed'),
            audit.get('in_school_window'), audit.get('validCount'), float(audit.get('totalDistanceKm', 0.0))))


if __name__ == '__main__':
    main()
