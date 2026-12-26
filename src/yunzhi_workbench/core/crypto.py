# -*- coding: utf-8 -*-
"""Pure-Python SM2/SM4 cryptographic engine for Yunzhi Workbench.

Replaces the external Java/Hutool subprocess bridge by default with byte-compatible
pure-Python `gmssl` primitives:
  - SM2 ciphertext: `0x04 || C1(64B) || C3(32B) || C2(len)` Base64 (Hutool mode=1).
  - SM4 ciphertext: SM4-ECB with PKCS7/PKCS5 padding Base64 (optional gzip first).
  - Randomness: `secrets` CSPRNG (immune to `random.seed()`).

Set `YZ_CRYPTO_BACKEND=java` to fall back to the legacy `YzCrypto` Java bridge
when JRE + `assets/jars/` are available.
"""
from __future__ import annotations

import base64
import gzip
import os
import secrets
import subprocess

from gmssl import sm2, sm3
from gmssl.sm4 import CryptSM4, SM4_DECRYPT, SM4_ENCRYPT


def get_crypto_backend() -> str:
    backend = os.environ.get('YZ_CRYPTO_BACKEND', 'python').strip().lower() or 'python'
    if backend not in ('python', 'java'):
        raise ValueError('不支持的 YZ_CRYPTO_BACKEND=%r（可选 python / java）' % backend)
    return backend


def _decode_sm2_public_key_hex(pub_key_b64: str) -> str:
    try:
        pub_raw = base64.b64decode(str(pub_key_b64 or '').strip(), validate=True)
    except (ValueError, TypeError) as exc:
        raise ValueError('SM2 公钥不是合法 Base64: %s' % exc) from exc
    if len(pub_raw) == 65 and pub_raw[0] == 4:
        pub_raw = pub_raw[1:]
    if len(pub_raw) != 64:
        raise ValueError('SM2 公钥长度非法（期望 64 或 65 字节，实际 %d）' % len(pub_raw))
    return pub_raw.hex()


def sm2_encrypt_c1c3c2_b64(data: bytes, pub_key_b64: str) -> str:
    """Encrypt bytes with SM2 using Hutool-compatible `0x04 || C1 || C3 || C2` Base64."""
    if not data:
        raise ValueError('SM2 加密明文不能为空')
    pub_h = _decode_sm2_public_key_hex(pub_key_b64)
    c = sm2.CryptSM2(public_key=pub_h, private_key='', mode=1)
    n = int(c.ecc_table['n'], 16)
    msg_hex = data.hex()
    ml = len(msg_hex)
    byte_len = len(data)
    form = '%%0%dx' % ml

    for _ in range(16):
        k = secrets.randbelow(n - 1) + 1
        c1 = c._kg(k, c.ecc_table['g'])
        xy = c._kg(k, c.public_key)
        if not c1 or not xy:
            continue
        x2 = xy[0:c.para_len]
        y2 = xy[c.para_len:2 * c.para_len]
        t = sm3.sm3_kdf(xy.encode('utf-8'), byte_len)
        if not t or int(t, 16) == 0:
            continue
        c2 = form % (int(msg_hex, 16) ^ int(t, 16))
        c3 = sm3.sm3_hash(list(bytes.fromhex('%s%s%s' % (x2, msg_hex, y2))))
        cipher_bytes = bytes([4]) + bytes.fromhex('%s%s%s' % (c1, c3, c2))
        return base64.b64encode(cipher_bytes).decode('ascii')
    raise RuntimeError('SM2 加密重试 16 次仍失败（KDF 全零）')


def sm4_encrypt_ecb_b64(raw: bytes, key: bytes) -> str:
    if len(key) not in (16, 24, 32):
        raise ValueError('SM4 key 长度非法（%d bytes）' % len(key))
    c = CryptSM4()
    c.set_key(key, SM4_ENCRYPT)
    return base64.b64encode(c.crypt_ecb(raw)).decode('ascii')


def sm4_decrypt_ecb_b64(key_b64: str, data_b64: str) -> bytes:
    c = CryptSM4()
    c.set_key(base64.b64decode(key_b64), SM4_DECRYPT)
    return c.crypt_ecb(base64.b64decode(data_b64))


def encrypt_payload_python(plain: str, gz: bool, pub_key_b64: str) -> dict[str, str]:
    """Encrypt JSON payload in pure Python (no JVM startup, CSPRNG keys)."""
    key = secrets.token_bytes(16)
    key_b64 = base64.b64encode(key).decode('ascii')
    raw = plain.encode('utf-8')
    if gz:
        raw = gzip.compress(raw)
    content_b64 = sm4_encrypt_ecb_b64(raw, key)
    cipher_b64 = sm2_encrypt_c1c3c2_b64(key_b64.encode('utf-8'), pub_key_b64)
    return {
        'CONTENT': content_b64,
        'CIPHER': cipher_b64,
        'KEY': key_b64,
    }


def encrypt_payload_java(
    plain: str,
    gz: bool,
    pub_key_b64: str,
    priv_key_b64: str,
    java_exe: str,
    cp: str,
    jar_dir: str,
) -> dict[str, str]:
    """Legacy Java/Hutool stdin encryption bridge (`YZ_CRYPTO_BACKEND=java`)."""
    cmd = [java_exe, '-cp', cp, 'YzCrypto', pub_key_b64, priv_key_b64, '-']
    if gz:
        cmd.append('gzip')
    try:
        r = subprocess.run(
            cmd,
            cwd=jar_dir,
            input=plain.encode('utf-8'),
            capture_output=True,
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError('Java 加密桥启动失败（检查 JAVA_EXE / jars/）: %s' % exc) from exc
    stdout = (r.stdout or b'').decode('utf-8', 'replace')
    stderr = (r.stderr or b'').decode('utf-8', 'replace')
    out: dict[str, str] = {}
    for line in stdout.splitlines():
        if '=' in line:
            k, v = line.split('=', 1)
            out[k] = v
    if 'CONTENT' not in out:
        raise RuntimeError('Hutool YzCrypto 加密失败:\n' + stdout + stderr)
    return out


def encrypt_payload(
    plain: str,
    gz: bool,
    pub_key_b64: str,
    priv_key_b64: str = '',
    *,
    java_exe: str | None = None,
    cp: str | None = None,
    jar_dir: str | None = None,
    backend: str | None = None,
) -> dict[str, str]:
    """Dispatch payload encryption to pure Python (default) or legacy Java."""
    chosen = (backend or get_crypto_backend()).strip().lower()
    if chosen == 'java':
        if not (java_exe and cp and jar_dir):
            raise RuntimeError('YZ_CRYPTO_BACKEND=java 需要提供 java_exe / cp / jar_dir')
        return encrypt_payload_java(plain, gz, pub_key_b64, priv_key_b64, java_exe, cp, jar_dir)
    if chosen == 'python':
        return encrypt_payload_python(plain, gz, pub_key_b64)
    raise ValueError('不支持的 crypto backend=%r（可选 python / java）' % chosen)
