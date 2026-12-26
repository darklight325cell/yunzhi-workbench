# -*- coding: utf-8 -*-
"""Environment self-check for Yunzhi Workbench (read-only; no network)."""
from __future__ import annotations

import argparse
import importlib.util
import os
import platform
import shutil
import subprocess
import sys

from .core.crypto import get_crypto_backend
from .paths import JARS_DIR, WEBUI_DIR

MIN_PYTHON = (3, 9)
REQUIRED_MODULES = ('requests', 'gmssl', 'numpy', 'scipy', 'sklearn')
JARS = ('YzCrypto.class', 'hutool-all-5.8.16.jar', 'bcprov-jdk18on-1.78.jar')
RULE = '=' * 60
SUB = '-' * 60


def _has_module(name):
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _java_version():
    exe = os.environ.get('JAVA_EXE', '').strip().strip('"') or shutil.which('java')
    if not exe:
        return None
    try:
        out = subprocess.run([exe, '-version'], capture_output=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    text = (out.stderr or out.stdout or b'').decode('utf-8', 'replace')
    first = text.strip().splitlines()[0] if text.strip() else ''
    return first or 'found'


def check(stream=None):
    """Print environment status. Returns 0=ready, 1=python too old, 2=missing deps."""
    out = stream or sys.stdout
    version_ok = sys.version_info >= MIN_PYTHON
    missing = [name for name in REQUIRED_MODULES if not _has_module(name)]
    try:
        backend = get_crypto_backend()
    except ValueError as exc:
        backend = 'invalid (%s)' % exc
    java = _java_version()
    jars_missing = [name for name in JARS if not (JARS_DIR / name).is_file()]
    crypto_ok = (backend == 'python' and _has_module('gmssl')) or (
        backend == 'java' and bool(java) and not jars_missing
    )
    token = os.environ.get('YZ_TOKEN', '')
    token_view = 'set (redacted)' if token else 'not set (only needed for online read-only queries)'
    print(RULE, file=out)
    print('  Yunzhi Workbench environment check', file=out)
    print(RULE, file=out)
    print('  Python : %s%s' % (platform.python_version(), '' if version_ok else '  (need 3.9+)'), file=out)
    print('  deps   : %s' % ('ok' if not missing else 'missing %s -> pip install requests gmssl numpy scipy scikit-learn' % ', '.join(missing)), file=out)
    if backend == 'python':
        crypto_msg = 'pure-Python gmssl (ok; Java not required)' if crypto_ok else 'pure-Python gmssl (missing gmssl)'
    elif backend == 'java':
        crypto_msg = 'legacy Java bridge (%s)' % ('ok' if crypto_ok else 'missing Java or jars')
    else:
        crypto_msg = backend
    print('  Crypto : %s' % crypto_msg, file=out)
    print('  Java   : %s' % ((java + ' (optional legacy fallback)') if java else 'not found (optional legacy fallback; not required)'), file=out)
    if not jars_missing:
        jars_msg = 'ok'
    elif backend == 'java':
        jars_msg = 'missing %s' % ', '.join(jars_missing)
    else:
        jars_msg = 'not bundled (optional; pure-Python crypto active)'
    print('  jars   : %s' % jars_msg, file=out)
    print('  webui  : %s' % ('ok' if (WEBUI_DIR / 'studio.html').is_file() else 'missing studio.html'), file=out)
    print('  Token  : %s' % token_view, file=out)
    print(SUB, file=out)
    print('  Read-only check: no network, no upload, no config changes.', file=out)
    if not version_ok:
        return 1
    if missing:
        return 2
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog='yunzhi-workbench doctor', description='Environment self-check (read-only)')
    ap.add_argument('--json', action='store_true', help='output JSON instead of text')
    argv = list(sys.argv[1:] if argv is None else argv)
    args = ap.parse_args(argv)
    if args.json:
        import json
        rc = check(stream=open(os.devnull, 'w'))
        try:
            backend = get_crypto_backend()
        except ValueError:
            backend = 'invalid'
        java = _java_version()
        jars_missing = [n for n in JARS if not (JARS_DIR / n).is_file()]
        crypto_ok = (backend == 'python' and _has_module('gmssl')) or (
            backend == 'java' and bool(java) and not jars_missing
        )
        data = {
            'python': platform.python_version(),
            'ok_python': sys.version_info >= MIN_PYTHON,
            'missing': [n for n in REQUIRED_MODULES if not _has_module(n)],
            'crypto_backend': backend,
            'crypto_ok': crypto_ok,
            'java': java,
            'jars_missing': jars_missing,
            'webui': (WEBUI_DIR / 'studio.html').is_file(),
        }
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return rc
    return check()


if __name__ == '__main__':
    raise SystemExit(main())
