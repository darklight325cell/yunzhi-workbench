# -*- coding: utf-8 -*-
"""Pure-Python SM2/SM4 crypto engine tests + Java Hutool cross-decrypt interop."""
import base64
import json
import os
import random
import shutil
import subprocess
from pathlib import Path

import pytest

from yunzhi_workbench.core import crypto, mock_server, session
from yunzhi_workbench.paths import JARS_DIR


def _java_major_version(exe: str) -> int:
    try:
        out = subprocess.run([exe, '-version'], capture_output=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return 0
    text = (out.stderr or out.stdout or b'').decode('utf-8', 'replace')
    import re
    m = re.search(r'version\s+"(\d+)(?:\.(\d+))?', text)
    if not m:
        return 0
    major = int(m.group(1))
    if major == 1 and m.group(2):
        return int(m.group(2))
    return major


def _has_java_and_jars() -> bool:
    exe = session.JAVA
    java_ok = bool(shutil.which(exe) or Path(exe).is_file()) and _java_major_version(exe) >= 17
    jars_ok = (JARS_DIR / 'hutool-all-5.8.16.jar').is_file() and (JARS_DIR / 'bcprov-jdk18on-1.78.jar').is_file()
    return java_ok and jars_ok


def test_python_crypto_roundtrip_mock_server():
    eng = mock_server.MockMapiEngine()
    samples = [
        '{}',
        '{"a":1}',
        '{"exact16":12345}',
        '{"pad17":"123456"}',
        '{"中文":"云运动测试🏃","n":32}',
        json.dumps({'pad': 'x' * 40000}),
    ]
    for plain in samples:
        for gz in (False, True):
            enc = crypto.encrypt_payload_python(plain, gz, session.SANDBOX_PUBLIC_KEY)
            envelope = json.dumps({'cipherKey': enc['CIPHER'], 'content': enc['CONTENT']})
            key_b64, payload, meta = eng.decrypt_request(envelope)
            assert key_b64 == enc['KEY']
            assert payload == json.loads(plain)
            assert meta['gzip'] is gz


def test_python_crypto_uses_csprng_independent_of_random_seed():
    random.seed(12345)
    enc1 = crypto.encrypt_payload_python('{"k":1}', False, session.SANDBOX_PUBLIC_KEY)
    random.seed(12345)
    enc2 = crypto.encrypt_payload_python('{"k":1}', False, session.SANDBOX_PUBLIC_KEY)
    assert enc1['KEY'] != enc2['KEY']
    assert enc1['CIPHER'] != enc2['CIPHER']


@pytest.mark.skipif(not _has_java_and_jars(), reason='Java or legacy jars not installed')
def test_python_crypto_decrypted_by_java_hutool(tmp_path):
    java_src = """
import cn.hutool.core.codec.Base64;
import cn.hutool.core.util.ZipUtil;
import cn.hutool.crypto.SmUtil;
import cn.hutool.crypto.asymmetric.KeyType;
import cn.hutool.crypto.asymmetric.SM2;
import cn.hutool.crypto.symmetric.SymmetricCrypto;

public class VerifyHutool {
    public static void main(String[] args) throws Exception {
        String pub = args[0], priv = args[1], cipher = args[2], content = args[3];
        boolean gz = "gzip".equals(args[4]);
        SM2 sm2 = SmUtil.sm2(priv, pub);
        String keyB64 = sm2.decryptStr(cipher, KeyType.PrivateKey);
        SymmetricCrypto sm4 = SmUtil.sm4(Base64.decode(keyB64));
        byte[] raw = sm4.decrypt(content);
        if (gz) raw = ZipUtil.unGzip(raw);
        System.out.println("KEY=" + keyB64);
        System.out.println("PLAIN_B64=" + Base64.encode(raw));
    }
}
"""
    jfile = tmp_path / 'VerifyHutool.java'
    jfile.write_text(java_src, encoding='utf-8')
    cp = os.pathsep.join([
        str(JARS_DIR / 'hutool-all-5.8.16.jar'),
        str(JARS_DIR / 'bcprov-jdk18on-1.78.jar'),
    ])
    for plain in ('{"a":1}', '{"exact16":12345}', '{"中文":"云运动测试🏃"}', json.dumps({'pad': 'x' * 500})):
        for gz in (False, True):
            enc = crypto.encrypt_payload_python(plain, gz, session.SANDBOX_PUBLIC_KEY)
            r = subprocess.run(
                [session.JAVA, '-Dfile.encoding=UTF-8', '-cp', cp, str(jfile),
                 session.SANDBOX_PUBLIC_KEY, session.PRIVATE_KEY,
                 enc['CIPHER'], enc['CONTENT'], 'gzip' if gz else 'plain'],
                capture_output=True, text=True, encoding='utf-8', timeout=45,
            )
            assert r.returncode == 0, r.stderr
            out = dict(line.split('=', 1) for line in r.stdout.splitlines() if '=' in line)
            assert out['KEY'] == enc['KEY']
            decoded = base64.b64decode(out['PLAIN_B64']).decode('utf-8')
            assert decoded == plain
